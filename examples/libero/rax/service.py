"""RAX's trusted side as a host service, for the sessions in the task sandbox (the RAX task functions:
hermit/agent/evolver/methods/rax/actor.py).

The task sandbox has no GPU and must not see RAX's session directories, so RAX's frontend (the agent's robot, episode,
bundle and Gemini tools), its supervisor and the LIBERO simulators run here, as RAX's own launcher runs them
(robot-agent-exploration/rax libero-pro/native 1767412, on its host environment's Python). The service trusts nothing a
session sends but its workspace and its task's id: the session's settings are the task row's (--tasks, read here) and
the launcher's, and only the one workspace the framework makes for a rollout registers:
<workspaces>/<role>/<task id>-<hex>/workspaces/<task id>-<hex>/work, where <workspaces>/<role>/<task id>-<hex> is the
rollout's directory, made outside the sandbox and named for its task.

    POST /register  {workspace, task}   by the task's `prepare`, before the agent starts. RAX's operator script makes
                    the session's configuration (scripts/configure_auto_research.py: the row's task, exploration
                    layouts and episodes, and its formal layouts, which the judge plays after the session); RAX's
                    prepare_workspace makes its directory and workspace under RAX's artifact root, outside every
                    sandbox; the workspace comes back as a tar for `prepare` to write. RAX's frontend starts on a socket
                    in the run's own directory (<run>/rax/sock), with the session's run tree (which the frontend
                    writes and the agent reads) bound from <state>/run-trees/<random> onto <session>/published in the
                    frontend's own mount namespace (bubblewrap; the rest of its view is the host's). The trees are
                    outside every sandbox: the task sandbox shows <state>/run-trees read-only, a directory that can be
                    passed through but not listed, so a session reads its own tree (the reply names it) and writes
                    none, as RAX's agent reads and never writes its run tree. A rollout has one session: a workspace
                    registers again (Hermit's retry of the call, or a request of the session's own: the service cannot
                    tell them apart) only while its session has spent nothing, MAX_REGISTRATIONS times in all, and
                    then starts afresh on the same row (the same layouts, seeds and budget).
    POST /lease     {workspace, session}   by the task's `prepare`, once the session is wired: the connection stays
                    open while the process that runs the session lives (the task sandbox's worker). When the
                    workspace's last open lease closes before /finish ended its session (the CLI failed before its
                    session, the call was stopped, and `collect` never ran), the session is ended (`abandoned` in the
                    ledger): the one leased, or one the workspace registered since without a lease of its own.
    POST /explored  {workspace, session}   by the session's Stop hook: whether its exploration is closed, by RAX's
                    launcher's own rule on the session's directory (services/agent_formal/checkpoint.py
                    exploration_closed), never by asking the frontend, which a long call can keep busy.
    POST /finish    {workspace}   by the task's `collect` (and the judge): RAX's frontend stopped, as RAX's launcher
                    stops it when the agent ends; the session's state read from its directory.
    GET  /health

One service a state directory (a lock in it). A service started where an earlier one ended without stopping its
sessions (killed) ends them first: their frontends, if still running, stopped (`abandoned` in the ledger).

The ledger (each workspace's session and its state) is kept in --state, outside every sandbox; the judge reads it.
Every refusal is a 200 with {ok: false, error}. Started by launch.sh:

    $RAX_ROOT/runtime/envs/host/bin/python service.py --port 8130 --rax-root $RAX_ROOT --tasks tasks \
        --workspaces <agent.params.logs> --state <dir> --sim-gpu 0 [--key-file <OpenRouter key>]
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
import tomllib
import uuid

# The service runs under RAX's Python. These two Hermit helpers use the standard library only.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from hermit.agent.evolver.methods.rax import library  # noqa: E402
from hermit.redact import key_values, redact_tree  # noqa: E402

HOME_NAME = "agent-home"       # RAX's CLI home of the session, unused here (the CLI is Hermit's)
STOP_SECONDS = 120             # RAX's SERVER_STOP_SECONDS
MAX_REGISTRATIONS = 3          # a workspace's registrations in all: Hermit's default attempts of a call (retries: 3)
SOCKET = "robot.sock"
PUBLISHED_PARTS = ("runs", "episode_reviews")   # RAX's PUBLISHED_PARTS
TREES = "run-trees"            # <state>/run-trees/<random>: the sessions' run trees (environment.read in the configs)
NANODOLLARS = 1_000_000_000    # RAX's billing unit (services/controller/billing.py)


def rows_of(tasks: Path) -> dict[str, dict]:
    """Every task's row by id: a task directory's task.toml [metadata] (rows.py writes them), with its id."""
    rows = {}
    for toml in sorted(Path(tasks).glob("*/task.toml")):
        data = tomllib.loads(toml.read_text())
        rows[toml.parent.name] = {"id": toml.parent.name, **(data.get("metadata") or {})}
    return rows


def _json(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def gemini_usd(state: dict) -> float:
    """What a session's Gemini calls cost, as RAX's supervisor reports it (gemini_spend, in nanodollars): RAX's
    frontend makes them on the host, outside the framework's model layer."""
    return round(int((state.get("gemini_spend") or {}).get("reported") or 0) / NANODOLLARS, 6)


def gemini_called(state: dict) -> bool:
    """Whether a session made a Gemini call: one its supervisor counted (its usage's calls, RAX's own test of an old
    state's spend), or a cost reported or still reserved (a call in flight, or one whose bill RAX could not read)."""
    usage, spend = state.get("usage"), state.get("gemini_spend") or {}
    counted = isinstance(usage, dict) and any(isinstance(u, dict) and u.get("calls") for u in usage.values())
    return bool(counted or spend.get("reported") or spend.get("reserved"))


def spent(root: Path) -> bool:
    """Whether a RAX session has spent anything: an episode started (or charged in its parallel pool), a bundle
    registered, a result, a submission, a Gemini call."""
    state, pool = _json(Path(root) / "state.json"), _json(Path(root) / "exploration" / "state.json")
    return bool(state.get("exploration_started") or state.get("bundles") or state.get("results")
                or state.get("submission") or pool.get("episodes") or gemini_called(state))


class Ledger:
    """Each workspace's session (its RAX directory, its state), on disk: whole or not at all."""

    def __init__(self, path: Path):
        self.path, self.lock = Path(path), threading.RLock()
        self.data = json.loads(self.path.read_text()) if self.path.is_file() else {}

    def save(self) -> None:
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self.data, indent=1))
        part.replace(self.path)


class Frontend:
    """One session's RAX frontend under bubblewrap: the bwrap process, the frontend's own pid (bwrap's --info-fd) and
    the short link to its socket's directory."""

    def __init__(self, process: subprocess.Popen, pid: int | None, link: Path):
        self.process, self.pid, self.link = process, pid, link

    def stop(self) -> None:
        """RAX's end_process: SIGTERM to the frontend (it stops its episodes and simulators), SIGKILL after
        STOP_SECONDS. The frontend itself gets the signal, never bwrap, which would leave it no time to stop."""
        try:
            if self.process.poll() is None:
                try:
                    os.kill(self.pid or self.process.pid, signal.SIGTERM)
                    self.process.wait(STOP_SECONDS)
                except subprocess.TimeoutExpired:
                    os.killpg(self.process.pid, signal.SIGKILL)
                    self.process.wait(30)
                except ProcessLookupError:
                    self.process.wait(30)
        finally:
            self.link.unlink(missing_ok=True)


def _is_frontend(pid, root: str) -> bool:
    """Whether a process is still RAX's frontend of the session at `root` (its command line names its configuration)."""
    try:
        parts = Path(f"/proc/{int(pid)}/cmdline").read_bytes().decode(errors="replace").split("\0")
    except (OSError, ValueError, TypeError):
        return False
    return "services.controller.frontend" in parts and str(Path(root) / "configuration.json") in parts


def clean_session(entry: dict) -> str | None:
    """Clean retained copies after the frontend exits, even if the worker skipped collect.

    Only scan service-owned paths recorded at registration. A changed snapshot can no longer be
    verified against RAX's manifest. Keep the diagnostics, but never score a modified submission.
    """
    if not key_values():
        return None
    changed = failed = False
    # Rehearsals copy the controller, exports and logs into the separate published tree.
    # Hermit already redacts plain files in the rollout. Check compressed Git objects
    # separately in all three places, including repos nested inside a project.
    for name in ("root", "tree", "rollout"):
        if not entry.get(name):
            continue
        top = Path(entry[name])
        try:
            if top.resolve() != top.absolute():
                failed = True
                continue
            for store in library.git_stores(top):
                if library.scrub(store):
                    changed |= name != "rollout"
                    failed |= os.path.lexists(store / "objects")
            if name != "rollout":
                changed |= bool(redact_tree(top))
        except (OSError, RuntimeError):
            failed = True
    if failed:
        return "could not complete cleanup"
    if changed:
        return "cleanup changed a registered project or manifest"
    return None


class Service:
    def __init__(self, args, rows: dict):
        self.args, self.rows = args, rows
        self.rax = args.rax_root.resolve()
        self.workspaces = [w.resolve() for w in args.workspaces]
        # One service a state directory: a second launch on the same runs would share (and end) the first's sessions
        self.held = open(args.state / "service.lock", "a")
        try:
            fcntl.flock(self.held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.held.close()
            raise RuntimeError(f"another RAX service uses {args.state}: one launch at a time on a RAX_OUT") from None
        self.ledger = Ledger(args.state / "ledger.json")
        self.frontends: dict[str, Frontend] = {}
        self.leased: dict[str, int] = {}                   # each workspace's open leases (`lease`)
        self.registering = threading.Lock()                 # serialize registration, session end and shutdown
        self.stopping = False
        self.links = args.socket_links.resolve()
        self.links.mkdir(parents=True, exist_ok=True, mode=0o700)
        # The sessions' run trees, outside every sandbox: the task sandbox shows this directory read-only, and without
        # its read bit no session can list it, only pass through it to its own tree (`register`)
        self.trees = (args.state / TREES).resolve()
        self.trees.mkdir(exist_ok=True)
        self.trees.chmod(0o300)
        sys.path.insert(0, str(self.rax))
        self._reap()

    def _reap(self) -> None:
        """What a service before this one left open (it ended without stopping its sessions: killed, or its machine
        restarted): each unfinished session's frontend, if still running, is stopped (all at once, within STOP_SECONDS
        in all: launch.sh waits that long for the service), and the session ended."""
        left = [entry for entry in self.ledger.data.values() if not entry.get("finished")]
        running = [(int(e["frontend_pid"]), e["root"]) for e in left if _is_frontend(e.get("frontend_pid"), e["root"])]

        def signal_all(sig):
            for pid, root in running:
                try:
                    if _is_frontend(pid, root):
                        os.kill(pid, sig)
                except (ProcessLookupError, PermissionError):   # it ended meanwhile (its pid not ours now)
                    pass
        signal_all(signal.SIGTERM)
        deadline = time.monotonic() + STOP_SECONDS
        while any(_is_frontend(pid, root) for pid, root in running) and time.monotonic() < deadline:
            time.sleep(0.2)
        signal_all(signal.SIGKILL)
        for entry in left:
            self._end(entry, None, abandoned=True)

    def _end(self, entry: dict, frontend: Frontend | None, **mark) -> dict:
        """A session ended: its frontend stopped (RAX's frontend ends its episodes and simulators), its facts read from
        its directory and kept in the ledger."""
        if frontend is not None:
            frontend.stop()
        cleanup_error = clean_session(entry) or entry.get("cleanup_error")
        if cleanup_error:
            mark["cleanup_error"] = cleanup_error
        state = _json(Path(entry["root"]) / "state.json")
        configuration = _json(Path(entry["root"]) / "configuration.json")
        submission = state.get("submission") or {}
        facts = {"session": entry["session"], "submitted_bundle": submission.get("bundle"),
                 "submitted_sha256": submission.get("sha256"),
                 "rehearsals": sum(r.get("mode") == "rehearsal" for r in state.get("results", [])),
                 "exploration_used": state.get("exploration_started", 0),
                 "exploration_budget": len(configuration.get("exploration_seeds") or []),
                 "gemini_usd": gemini_usd(state), "run_tree": entry.get("tree")}
        with self.ledger.lock:
            entry.update(finished=entry.get("finished") or time.time(), **facts, **mark)
            self.ledger.save()
        return facts

    # ----- checks -----

    def _session_dirs(self, body: dict) -> tuple[Path, Path, Path, dict]:
        """(workspace, its RAX directory, its rollout, the task's row) of a registration, or a refusal."""
        given = Path(str(body.get("workspace", "")))
        row = self.rows.get(str(body.get("task")))
        if row is None:
            raise ValueError(f"no task {body.get('task')!r} in this service's tasks")
        workspace = given.resolve()
        # the names the framework gives the rollout (hermit.isolate._safe) and its session in it (acting/workspace.py)
        outer = re.escape(re.sub(r"[^A-Za-z0-9._-]+", "_", row["id"])[:60] or "task") + r"-[0-9a-f]+"
        inner = re.escape(re.sub(r"[^A-Za-z0-9_.-]", "_", row["id"])[:80]) + r"-[0-9a-f]+"
        for served in self.workspaces:
            parts = workspace.relative_to(served).parts if workspace.is_relative_to(served) else ()
            if (len(parts) == 5 and re.fullmatch(outer, parts[1]) and parts[2] == "workspaces"
                    and re.fullmatch(inner, parts[3]) and parts[4] == "work"):
                rollout = served / parts[0] / parts[1]
                break
        else:
            raise ValueError(f"{given} is not the workspace of a rollout of task {row['id']} this service serves")
        if workspace != given.absolute() or not workspace.is_dir():
            raise ValueError(f"{given} is not a directory of its own (no link on its path)")
        mine = workspace.parent / "rax"
        for part in ("", "sock"):
            path = mine / part
            if path.is_symlink() or not path.is_dir():
                raise ValueError(f"{path} must be a directory the task's prepare made")
        return workspace, mine, rollout, row

    # ----- RAX -----

    def _configure(self, row: dict) -> Path:
        """RAX's operator script: a fresh session configuration of the row, its path (operator-input.json)."""
        a = self.args
        command = [sys.executable, "scripts/configure_auto_research.py", "--task", str(row["task"]),
                   "--sim-gpu", str(a.sim_gpu), "--episodes", str(row["episodes"]),
                   "--exploration-collection", str(row.get("exploration_collection", 0)),
                   "--exploration-start-seed", str(row["exploration_start"]),
                   "--exploration-envs", str(a.exploration_envs), "--subagents", str(a.subagents),
                   "--agent-cli", "claude", "--agent-effort", a.agent_effort,
                   "--external-perception", "on" if a.key_file else "off",
                   "--formal-eval-seed", str(row["formal_collection"]), "--formal-seed", str(row["formal_first"]),
                   "--formal-episodes", str(row["formal_episodes"]), "--formal-workers", str(a.formal_workers)]
        done = subprocess.run(command, cwd=self.rax, capture_output=True, text=True, timeout=900,
                              env={**os.environ, "PYTHONPATH": str(self.rax)})
        if done.returncode:
            raise RuntimeError(f"configure_auto_research: {(done.stderr or done.stdout).strip()[-800:]}")
        return Path(done.stdout.strip().splitlines()[-1]).resolve()

    def _workspace(self, operator_input: Path):
        """RAX's prepare_workspace for the configuration: the session's directory, configuration.json, run tree and
        workspace (RAX's template, skills, TASK.md, demonstrations). Returns (config, workspace tar)."""
        from harness.codex_cli.auto_research import prepare_workspace
        from services.controller.frontend import load_configuration
        config = load_configuration(operator_input)
        made = prepare_workspace(config, HOME_NAME)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:") as archive:
            root = Path(made["workspace"])
            for path in sorted(root.rglob("*")):
                relative = path.relative_to(root).as_posix()
                if path.is_symlink() or relative.startswith("runtime/autonomous_controller"):
                    continue                                # the run tree: `prepare` links the agent's own view
                archive.add(path, arcname=relative, recursive=False)
        return config, base64.b64encode(buffer.getvalue()).decode()

    def _tree(self) -> Path:
        """A session's run tree (RAX's published/: the parts its frontend writes), a fresh directory under the trees'
        directory with a name no other session can learn: the task sandbox shows the trees read-only, and none can be
        listed there."""
        tree = self.trees / uuid.uuid4().hex
        tree.mkdir(mode=0o700)
        for part in PUBLISHED_PARTS:
            (tree / part).mkdir(mode=0o700)
        return tree

    def _start_frontend(self, config, workspace: Path, mine: Path, tree: Path) -> Frontend:
        """RAX's start_frontend (harness/codex_cli/auto_research.py), in a mount namespace where the session's run tree
        is `tree` (outside every sandbox), and with the socket in the run's sock/ (reached through a short link: a
        socket's path is at most 107 bytes). No agent pid file: the sandboxed CLI's processes are not this host's to
        pause."""
        link = self.links / uuid.uuid4().hex[:12]
        link.symlink_to(mine / "sock", target_is_directory=True)
        socket = mine / "sock" / SOCKET
        socket.unlink(missing_ok=True)
        info_read, info_write = os.pipe()
        args = ["bwrap", "--dev-bind", "/", "/", "--bind", str(tree), str(config.root / "published"),
                "--info-fd", str(info_write), "--",
                sys.executable, "-m", "services.controller.frontend",
                "--config", str(config.root / "configuration.json"),
                "--workspace", str(workspace), "--socket", str(link / SOCKET)]
        if self.args.key_file:
            args += ["--key-file", str(self.args.key_file)]
        env = {k: v for k, v in os.environ.items() if not k.startswith("RAX_")}
        env["PYTHONPATH"] = str(self.rax)
        with open(config.root / "frontend.log", "ab") as log:
            process = subprocess.Popen(args, cwd=self.rax, env=env, stdout=log, stderr=log, start_new_session=True,
                                       pass_fds=(info_write,))
        os.close(info_write)
        data = b""
        try:                                                # bwrap writes {"child-pid": ...} and closes it
            while select.select([info_read], [], [], 10)[0]:
                chunk = os.read(info_read, 4096)
                if not chunk:
                    break
                data += chunk
        finally:
            os.close(info_read)
        try:
            pid = int(json.loads(data)["child-pid"])
        except (ValueError, KeyError, TypeError):
            pid = None
        frontend = Frontend(process, pid, link)
        deadline = time.monotonic() + self.args.frontend_timeout
        while not socket.exists():
            if process.poll() is not None or pid is None or time.monotonic() >= deadline:
                frontend.stop()
                tail = (config.root / "frontend.log").read_bytes()[-1500:].decode(errors="replace")
                raise RuntimeError(f"RAX's frontend did not start: {tail}")
            time.sleep(0.05)
        return frontend

    # ----- routes -----

    def register(self, body: dict) -> dict:
        workspace, mine, rollout, row = self._session_dirs(body)
        key = str(workspace)
        with self.registering:
            if self.stopping:
                raise ValueError("the RAX service is stopping")
            with self.ledger.lock:
                others = [k for k, e in self.ledger.data.items() if e.get("rollout") == str(rollout) and k != key]
                previous = self.ledger.data.get(key)
            if others:
                raise ValueError(f"the rollout {rollout.name} has a RAX session already")
            if previous is not None and spent(Path(previous["root"])):
                raise ValueError("this workspace's RAX session has started; a session is never started again")
            if previous is not None and len(previous.get("superseded") or []) + 1 >= MAX_REGISTRATIONS:
                raise ValueError(f"this workspace has registered {MAX_REGISTRATIONS} times, as many as Hermit's "
                                 "default attempts of a call: it registers no more")
            if previous is not None:
                with self.ledger.lock:
                    old = self.frontends.pop(key, None)
                if old is not None:
                    self._end(previous, old, abandoned=True)
            operator_input = self._configure(row)
            config, archive = self._workspace(operator_input)
            tree = self._tree()
            try:
                frontend = self._start_frontend(config, workspace, mine, tree)
            except BaseException:
                shutil.rmtree(tree, ignore_errors=True)
                raise
            from services.mcp_contract import Contract
            with self.ledger.lock:
                self.frontends[key] = frontend
                self.ledger.data[key] = {"task": row["id"], "rax_task": row["task"], "rollout": str(rollout),
                                         "root": str(config.root), "session": config.root.name, "tree": str(tree),
                                         "started": time.time(), "finished": None, "frontend_pid": frontend.pid,
                                         "superseded": ([*previous.get("superseded", []), previous["root"]]
                                                        if previous else [])}
                self.ledger.save()
        return {"ok": True, "workspace": archive, "session": config.root.name, "tree": str(tree),
                "cpus": config.training.cpus, "subagents": Contract.from_config(config).subagent_cap}

    def finish(self, body: dict) -> dict:
        key = str(Path(str(body.get("workspace", ""))).resolve())
        with self.registering:
            with self.ledger.lock:
                entry = self.ledger.data.get(key)
                frontend = self.frontends.pop(key, None)
            if entry is None:
                return {"ok": False, "error": "no session registered for this workspace"}
            return {"ok": True, **self._end(entry, frontend)}

    def lease(self, body: dict) -> str:
        """A session's lease (the task's `prepare`, once the session is wired): its workspace's key, or a refusal.
        The handler holds the connection until it closes (`lease_ended`)."""
        key = str(Path(str(body.get("workspace", ""))).resolve())
        session = str(body.get("session") or "")
        with self.ledger.lock:
            entry = self.ledger.data.get(key)
            if entry is None or entry.get("finished") or entry.get("session") != session:
                raise ValueError("no open session of this workspace by that name")
            self.leased[key] = self.leased.get(key, 0) + 1
        return key

    def explored(self, body: dict) -> dict:
        """Whether a session's exploration is closed (its Stop hook asks), by RAX's launcher's rule on the session's
        directory (services/agent_formal/checkpoint.py exploration_closed: the marker RAX's frontend writes once
        exploration is closed, or the submission), never by asking the frontend, which a long call can hold. With
        `relaunch` (the hook continues the session if it is open), also the note RAX's launcher adds to a run's prompt
        (services/exploration/pool.py report_refunds: the episodes that ended uncharged, each told once)."""
        key = str(Path(str(body.get("workspace", ""))).resolve())
        with self.ledger.lock:
            entry = self.ledger.data.get(key)
        if entry is None or entry.get("session") != str(body.get("session") or ""):
            raise ValueError("no session of this workspace by that name")
        from services.agent_formal.checkpoint import exploration_closed
        from services.controller.frontend import load_configuration
        config = load_configuration(Path(entry["root"]) / "configuration.json")
        closed = bool(exploration_closed(config))
        if closed or not body.get("relaunch"):
            return {"ok": True, "closed": closed}
        from services.exploration.pool import report_refunds
        return {"ok": True, "closed": closed, "note": report_refunds(Path(config.root) / "exploration")}

    def lease_ended(self, key: str) -> None:
        """A lease's connection closed: the process that held it is gone. When it was the workspace's last open lease,
        its session (the one it leased, or one the workspace registered since without a lease of its own: the
        session's own request), if `collect` did not end it, is ended now (`abandoned`). A retry of the call takes the
        new session's lease before it lets the first one go (`prepare`)."""
        with self.registering:                              # never while the workspace registers again
            with self.ledger.lock:
                left = self.leased.get(key, 1) - 1
                if left > 0:
                    self.leased[key] = left
                    return
                self.leased.pop(key, None)
                entry = self.ledger.data.get(key)
                if entry is None or entry.get("finished"):
                    return
                frontend = self.frontends.pop(key, None)
            self._end(entry, frontend, abandoned=True)

    def stop(self) -> None:
        """The service's end (launch.sh's trap): every session still open is ended, and the run trees' directory can be
        listed again (a run is removed with `rm -rf`; a service started on the same state hides it again)."""
        # A request thread may already have taken a frontend out of the map. Wait for
        # its cleanup and ledger write before the main thread exits and drops the handlers.
        with self.registering:
            self.stopping = True
            with self.ledger.lock:
                open_ = [(self.ledger.data.get(k), f) for k, f in self.frontends.items()]
                self.frontends.clear()
            try:
                for entry, frontend in open_:
                    if entry is not None:
                        self._end(entry, frontend)
                    else:
                        frontend.stop()
            finally:
                try:
                    self.trees.chmod(0o700)
                except OSError:                                 # removed under it: nothing to show again
                    pass


def handler(service: Service):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):                                   # the nonce: launch.sh knows its own service by it
            self._reply({"ok": self.path == "/health", "nonce": service.args.nonce})

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path == "/lease":
                    held = service.lease(body)
                    try:
                        self._reply({"ok": True})
                        self.wfile.flush()
                        while self.rfile.read(1):                   # nothing comes: it ends with its process
                            pass
                    except OSError:
                        pass
                    finally:
                        service.lease_ended(held)
                    return
                route = {"/register": service.register, "/explored": service.explored,
                         "/finish": service.finish}.get(self.path)
                self._reply(route(body) if route else {"ok": False, "error": f"no route {self.path}"})
            except Exception as exc:  # a bad request is the session's error, not the service's end
                self._reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})

        def log_message(self, *args):
            pass
    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8130)
    ap.add_argument("--rax-root", type=Path, required=True, help="RAX's checkout (libero-pro/native), set up")
    ap.add_argument("--tasks", type=Path, required=True, help="the task directories (rows.py)")
    ap.add_argument("--workspaces", type=Path, action="append", required=True,
                    help="a directory whose rollouts this service serves (agent.params.logs; repeatable)")
    ap.add_argument("--state", type=Path, required=True, help="the ledger's directory, outside every sandbox")
    ap.add_argument("--sim-gpu", required=True, help="the simulators' GPU (ordinal or UUID): RAX's --sim-gpu")
    ap.add_argument("--key-file", type=Path, help="RAX's --key-file: the OpenRouter key of its Gemini router "
                                                  "(gemini_generate, external perception); none: perception off")
    ap.add_argument("--agent-effort", default="xhigh", choices=("xhigh", "max"),
                    help="RAX's --agent-effort (its configuration's; the session's own is the config's)")
    ap.add_argument("--exploration-envs", type=int, default=2, help="RAX's --exploration-envs (the paper's 2)")
    ap.add_argument("--subagents", type=int, default=0, help="RAX's --subagents (0: one per environment)")
    ap.add_argument("--formal-workers", type=int, default=4, help="RAX's --formal-workers")
    ap.add_argument("--socket-links", type=Path, default=Path.home() / ".cache" / "rax-hermit" / "s",
                    help="a directory of short links to the sessions' socket directories")
    ap.add_argument("--frontend-timeout", type=float, default=60.0)
    ap.add_argument("--nonce", default="")
    args = ap.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    if len(str(args.socket_links.resolve() / ("0" * 12) / SOCKET)) > 100:
        sys.exit(f"--socket-links {args.socket_links}: too long for a socket path (at most 107 bytes)")
    try:
        service = Service(args, rows_of(args.tasks))
    except RuntimeError as exc:
        sys.exit(str(exc))

    def _bye(sig, frame):                                   # launch.sh's trap: the sessions go with the service
        signal.signal(signal.SIGTERM, signal.SIG_IGN)       # the launcher may signal again during cleanup
        service.stop()
        sys.exit(0)
    signal.signal(signal.SIGTERM, _bye)
    ThreadingHTTPServer((args.host, args.port), handler(service)).serve_forever()


if __name__ == "__main__":
    main()
