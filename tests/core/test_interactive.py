"""Interactive CLI. Stand-ins replay Codex 0.180 notifications and Claude Code 2.1.34 / Copilot 1.0.129 hooks
(observed with a loopback model), including the older Stop payload without last_assistant_message."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from hermit.cli import main


STAND = r'''
import json, os, shlex, subprocess, sys
from pathlib import Path
host = Path(sys.argv[0]).name
args = sys.argv[1:]
if "--help" in args or os.getenv("PLAIN"):
    print(json.dumps(args))
    sys.exit(0)
print(json.dumps(args[2:]))
print(input(), file=sys.stderr)
thread = "01a2c3ae-4d62-74a0-9667-429709ad8936"
Path("result").write_text("first")
if host == "codex":
    assert args[0] == "-c"
    command = json.loads(args[1].removeprefix("notify="))
    folder = Path(os.environ["CODEX_HOME"]) / "sessions/2026/01/01"
    folder.mkdir(parents=True)
    path = folder / ("rollout-date-" + thread + ".jsonl")
    with path.open("w") as stream:
        for turn in ("older", "one"):
            for kind, item in (("turn_context", {"turn_id":turn}),
                               ("response_item", {"type":"function_call", "name":"shell", "arguments":turn}),
                               ("response_item", {"type":"function_call_output", "output":"ok"})):
                print(json.dumps({"type": kind, "payload": item}), file=stream)
    title = "Generate a concise, single-line task title of at most 36 characters.\n\nUser prompt:\nformat"
    for turn, prompt in (("title", title), ("one", "format"), ("two", "fix it")):
        subprocess.run([*command, json.dumps({"type":"agent-turn-complete", "thread-id":thread,
            "turn-id":turn, "input-messages":[prompt], "last-assistant-message":"done"})], check=True)
else:
    path = Path("transcript").resolve()
    if host == "copilot":
        assert args[0] == "--plugin-dir"
        hooks = json.loads((Path(args[1]) / "hooks.json").read_text())["hooks"]
        path.write_text('{"type":"user.message","data":{"content":"format"}}\n'
                        '{"type":"assistant.message","data":{"content":"done"}}\n')
    else:
        assert args[0] == "--settings"
        hooks = json.loads(args[1])["hooks"]
        path.write_text('{"type":"user","message":{"content":"format"}}\n'
                        '{"type":"assistant","message":{"content":[{"type":"text","text":"done"}]}}\n')
    for name, data in (("UserPromptSubmit", {"prompt":"format"}),
                       ("PostToolUse", {"tool_name":"Bash","tool_input":{"command":"format"},"tool_response":"ok"}),
                       ("Stop", {"transcript_path":str(path)})):
        entry = hooks[name][0]
        command = shlex.split((entry if host == "copilot" else entry["hooks"][0])["command"])
        subprocess.run(command, input=json.dumps(dict(data, session_id=thread, hook_event_name=name)),
                       text=True, check=True)
Path("result").write_text("final")
sys.exit(17)
'''


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("codex", "claude", "copilot"):
        path = tmp_path / name
        path.write_text(f"#!{sys.executable}\n" + STAND)
        path.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("HERMIT_SESSIONS", str(tmp_path / "my sessions"))
    monkeypatch.delenv("PLAIN", raising=False)
    return tmp_path / "my sessions"


@pytest.mark.parametrize("host", ["codex", "claude", "copilot"])
def test_a_native_session_keeps_its_streams_arguments_and_exit_code_and_records_selected_files(host, session, capsys):
    Path("input").write_text("original")
    Path("skip").symlink_to("input")
    args = ["--model", "a b", "literal $(echo test)", "--", "-h"]
    result = subprocess.run([sys.executable, "-m", "hermit", host, "--record-file", "input",
                             "--record-file", "result", "--record-file", "skip", *args],
                            input="typed\n", text=True, capture_output=True)
    assert result.returncode == 17, result.stderr
    assert json.loads(result.stdout) == args and "typed\n" in result.stderr
    folder, = session.iterdir()
    assert (folder.stat().st_mode & 0o077) == 0
    meta = json.loads((folder / "session.json").read_text())
    assert meta["exit_code"] == 17 and meta["agent"] == host and meta["cwd"] == str(Path.cwd())
    rows = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    assert [r["text"] for r in rows if r["kind"] == "user"] == (["format", "fix it"] if host == "codex" else ["format"])
    reply = next(r for r in rows if r["kind"] == "assistant")
    assert reply["text"] == "done" and (folder / reply["snapshot"] / "result").read_text() == "first"
    assert "older" not in str(rows)
    assert any(r["kind"] == "tool" for r in rows) and any(r.get("output") == "ok" for r in rows)
    assert (folder / "before/input").read_text() == "original"
    assert not (folder / "before/skip").exists()
    assert (folder / "after/result").read_text() == "final"
    assert main(["sessions"]) == 0
    assert folder.name in capsys.readouterr().out


def test_native_help_and_existing_notification_settings_are_preserved(session, capfd, monkeypatch):
    assert main(["codex", "--help"]) == 0
    assert json.loads(capfd.readouterr().out) == ["--help"]
    Path("config.toml").write_text('notify = ["personal"]')
    monkeypatch.setenv("PLAIN", "1")
    for command in (["codex", "--model", "m"], ["claude", "--settings", "my settings"]):
        assert main(command) == 0
        out, err = capfd.readouterr()
        assert json.loads(out) == command[1:] and "recording disabled" in err
    assert not session.exists()


def test_outside_paths_and_missing_hosts_are_reported_before_recording(session, capsys):
    assert main(["claude", "--record-file", "../private"]) == 2
    Path("claude").unlink()
    assert main(["claude"]) == 127
    assert "PATH" in capsys.readouterr().err
    assert not session.exists()
