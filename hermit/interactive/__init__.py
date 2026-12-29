"""Launch the installed interactive agent with its own terminal, login, settings and approval policy."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tomllib
import uuid

from . import record


def sessions_dir() -> Path:
    return Path(os.environ.get("HERMIT_SESSIONS", "~/.local/share/hermit/sessions")).expanduser().resolve()


def list_sessions() -> int:
    for path in sorted(sessions_dir().glob("*/session.json")):
        try:
            meta = json.loads(path.read_text())
            print(path.parent.name, meta["agent"], meta["cwd"], meta.get("exit_code", "open"), sep="\t")
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"hermit: cannot read {path}: {error}", file=sys.stderr)
    return 0


def _options(host: str, directory: Path, args: list[str]) -> list[str]:
    # Absolute paths, including the interpreter, so a hook still works after a change of directory.
    handler = [sys.executable, "-I", str(Path(record.__file__).resolve()), str(directory)]
    if host == "codex":
        home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
        config = home / "config.toml"
        if config.is_file() and tomllib.loads(config.read_text()).get("notify"):
            raise ValueError("Codex already has a notify command")
        return ["-c", "notify=" + json.dumps(handler, ensure_ascii=False)]
    if host == "claude" and any(arg == "--settings" or arg.startswith("--settings=") for arg in args):
        raise ValueError("Claude Code already has --settings")
    events = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop")
    hook = {"type": "command", "command": shlex.join(handler)}
    if host == "copilot":
        # Copilot accepts the Claude event names and payloads through a launch-local plugin.
        directory.mkdir(mode=0o700, parents=True)
        plugin = directory / "plugin"
        plugin.mkdir()
        (plugin / "plugin.json").write_text(json.dumps({"name": "hermit-record", "version": "1.0.0",
                                                       "description": "Record this CLI session locally"}))
        (plugin / "hooks.json").write_text(json.dumps({"version": 1, "hooks": {name: [hook] for name in events}}))
        return ["--plugin-dir", str(plugin)]
    return ["--settings", json.dumps({"hooks": {name: [{"hooks": [hook]}] for name in events}})]


def _run(command: list[str]) -> int:
    # The child stays in the foreground process group. It receives Ctrl-C directly and may keep running.
    with subprocess.Popen(command) as process:
        previous = {}
        try:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                previous[sig] = signal.getsignal(sig)
                if sig == signal.SIGINT:
                    signal.signal(sig, signal.SIG_IGN)
                else:
                    signal.signal(sig, lambda number, frame: process.send_signal(number))
            code = process.wait()
            return code if code >= 0 else 128 - code
        finally:
            for sig, disposition in previous.items():
                signal.signal(sig, disposition)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def launch(host: str, args: list[str]) -> int:
    files = []
    while args and args[0] == "--record-file":
        if len(args) < 2 or not record.relative_file(args[1]):
            print("hermit: --record-file needs a relative file path inside the current directory", file=sys.stderr)
            return 2
        files.append(args[1])
        del args[:2]
    binary = shutil.which(host)
    if not binary:
        print(f"hermit: {host} is not on PATH", file=sys.stderr)
        return 127
    if args and args[0] in ("--help", "-h", "--version", "-V", "-v", "help"):
        return _run([binary, *args])

    session = sessions_dir() / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
    meta = {"version": 1, "agent": host, "cwd": str(Path.cwd()), "started": _now(), "files": files}
    try:
        options = _options(host, session, args)
        session.mkdir(mode=0o700, parents=True, exist_ok=True)
        (session / "session.json").write_text(json.dumps(meta) + "\n")
        record.snapshot(session / "before", meta)
    except (ValueError, OSError) as error:
        print(f"hermit: recording disabled ({error})", file=sys.stderr)
        return _run([binary, *args])
    code = _run([binary, *options, *args])
    try:
        record.snapshot(session / "after", meta)
        meta.update(exit_code=code, finished=_now())
        temp = session / "session.tmp"
        temp.write_text(json.dumps(meta) + "\n")
        temp.replace(session / "session.json")
    except OSError as error:
        print(f"hermit: incomplete recording ({error})", file=sys.stderr)
    return code
