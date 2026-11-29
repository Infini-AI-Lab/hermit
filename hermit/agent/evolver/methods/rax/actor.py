"""RAX's exploration session (arXiv:2610.22496 §3 and Appendix C.7; robot-agent-exploration/rax libero-pro/native
1767412, pinned by the example's launch.sh) as the acting agent's task functions (agent.params.prompt, prepare,
answer, collect), for Claude Code, the paper's agent on LIBERO. They run in the task sandbox with the session; RAX's
trusted side, its frontend (the robot, episode and bundle tools), supervisor and simulators, runs on the host in the
example's service (examples/libero/rax/service.py), reached at the forwarded 127.0.0.1 port in RAX_SERVICE_URL
(environment.env).

    prepare  registers the session: the service makes RAX's configuration of the task row (scripts/
             configure_auto_research.py) and RAX's workspace for it (harness/codex_cli/auto_research.py
             prepare_workspace), and starts RAX's frontend on a socket in this run's own directory, with RAX's run
             tree (published/) in a directory of the service's that the task sandbox shows read-only
             (environment.read): the session reads it as runtime/autonomous_controller and cannot write it, as RAX's
             agent cannot. Nothing an earlier attempt left is removed before the service has accepted this one (it
             refuses a workspace whose session spent anything: a RAX session is never started again). It writes
             RAX's workspace here beside the deployment and wires the session as RAX's Claude Code launcher does
             (harness/claude_cli/auto_research.py): CLAUDE.md reads AGENTS.md, .claude/skills is .agents/skills, the
             frontend's MCP server through RAX's bridge (harness/mcp_bridge.py), RAX's agent environment for the
             session's commands (harness/agent_host.py `environment`), and RAX's relaunch policy as a Stop hook
             (stop_hook.py, which asks the service whether exploration is closed). With an adapter (the `rax`
             template), it makes the session's library repository of the adapter's files and RAX's clone of it,
             skill-library/, adds RAX's continual-learning skill (library.py) and serves RAX's skill_library_merge
             tool (library_server.py), as RAX's harness does for a workspace with a library. Without one
             (`--adapter none`) the session is RAX's on LIBERO as published. Last, it takes the session's lease
             (`_lease`): a connection to the service this process holds while the session runs, so that a session
             whose worker ends without `collect` (the CLI failed before its session, the call was stopped:
             everything in the task sandbox goes with its worker) is ended by the service.
    prompt   RAX's START_PROMPT.md as its launcher gives it in code mode (`startup_prompt`)
    answer   the agent's last message
    collect  ends the session at the service (RAX's frontend stopped, as RAX stops it when the agent ends) and lets
             its lease go, and returns the session's facts (the judge scores its submitted bundle with RAX's formal
             batch); writes what the session merged into its library (library.export) and the session's notes and
             code into the log, and removes the objects of every git store in the run's directory and the log
             that holds a key's value (library.scrub); what it cannot read is recorded, and the session is judged
             as any other

RAX's own checkout comes from agent.params.rax_root (its START_PROMPT.md, bridge and agent environment must be declared
readable: environment.read). The config gives the Claude Code session RAX's frontend server on the command line
(`claude.args: [--mcp-config, .rax-mcp.json]`, the file `prepare` writes) and RAX's session variables (`claude.env`).
"""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import sys
import tarfile
import urllib.parse
import urllib.request

from hermit.agent.evolver.methods.rax import library

HERE = Path(__file__).resolve().parent
SOCKET_DIR = Path("/tmp/rax")             # in the task sandbox, whose /tmp is its own: the session's socket directory
SOCKET = SOCKET_DIR / "robot.sock"        # (a Unix socket's path is at most 107 bytes)
MCP_SERVER = "auto_research"              # RAX's name of the frontend's MCP server
LIBRARY_SERVER = "skill_library"          # skill_library_merge's server (RAX's frontend serves it with the robot's)
CLAUDE_MCP = ".rax-mcp.json"              # the session's servers (claude.args: --mcp-config .rax-mcp.json)
HOOK_FILE = "hook.json"                   # <run>/rax/hook.json: what the Stop hook asks the service with
NOTES = ("memory", "code")                # the session's notes and controller code, kept in the log
DENIED_TOOLS = ("WebFetch", "WebSearch")  # RAX's Claude Code launcher's
SUBAGENT_TOOLS = ("Agent", "Task")        # ...and these when the session's subagent cap is 0 ('Task': the old name)
PROTECTED = (".claude", ".mcp.json", CLAUDE_MCP)   # RAX's protected(): the workspace's files that configure Claude Code
NOTE_FILE_BYTES = 1_000_000
NOTE_BYTES = 20_000_000
LEASES: dict[str, socket.socket] = {}    # workspace -> the lease this process holds of its session (`_lease`)


def _service(params: dict) -> str:
    name = str(params.get("service_env") or "RAX_SERVICE_URL")
    url = os.environ.get(name)
    if not url:
        raise RuntimeError(f"{name} is not set: the RAX service's URL (examples/libero/rax/launch.sh starts it)")
    return url.rstrip("/")


def _post(url: str, body: dict, timeout: float = 1800.0) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        reply = json.loads(response.read())
    if not reply.get("ok"):
        raise RuntimeError(f"RAX service {url.rsplit('/', 1)[-1]}: {reply.get('error')}")
    return reply


def _lease(url: str, workspace: str, session: str, timeout: float = 600.0) -> socket.socket:
    """The session's lease: a connection to the service (POST /lease), held open by this process while the session
    runs. The service ends the session when the connection closes before /finish did: when this process is gone
    (the CLI failed before its session, the call was stopped: everything in the task sandbox goes with its worker).
    A Python socket is not inherited by the processes this one starts (the CLI)."""
    where = urllib.parse.urlsplit(url)
    body = json.dumps({"workspace": workspace, "session": session}).encode()
    lease = socket.create_connection((where.hostname or "127.0.0.1", where.port or 80), timeout=timeout)
    try:
        lease.sendall(b"POST /lease HTTP/1.0\r\nHost: %b\r\nContent-Type: application/json\r\n"
                      b"Content-Length: %d\r\n\r\n%b" % (where.netloc.encode(), len(body), body))
        received = b""
        while b"\r\n\r\n" not in received and len(received) < 65536:
            chunk = lease.recv(4096)
            if not chunk:
                break
            received += chunk
        head, _, data = received.partition(b"\r\n\r\n")
        length = re.search(rb"(?im)^content-length:\s*(\d+)\s*$", head)
        while length and len(data) < int(length.group(1)):
            chunk = lease.recv(4096)
            if not chunk:
                break
            data += chunk
        try:
            reply = json.loads(data[:int(length.group(1))]) if length else {}
        except ValueError:
            reply = {}
        if not reply.get("ok"):
            raise RuntimeError(f"RAX service lease: {reply.get('error') or 'no reply'}")
        lease.settimeout(None)
        return lease
    except BaseException:
        lease.close()
        raise


def rax_root(params: dict) -> Path:
    value = params.get("rax_root")
    if not value:
        raise ValueError("agent.params.rax_root: RAX's checkout (libero-pro/native, examples/libero/rax/launch.sh)")
    return Path(os.path.expandvars(str(value))).expanduser().resolve()


def agent_python(rax: Path) -> Path:
    """RAX's agent Python (its host environment, runtime/envs/host) by its real path, as agent_host.agent_python."""
    return (rax / "runtime" / "envs" / "host" / "bin" / "python").resolve()


def own(work: Path) -> Path:
    """This run's RAX directory beside the workspace (<run>/rax): the socket's directory, the library repository, the
    session's record and the Stop hook's files (its run tree is the service's: `prepare`)."""
    return Path(work).resolve().parent / "rax"


def session_name(work: Path) -> str:
    """The session's name, its library branch's (session/<name>): the run directory's, <task id>-<hex>."""
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(work).resolve().parent.name)[:120].lstrip("._-")
    return name or "session"


# ---------- prompt ----------

def start_prompt(path: Path) -> str:
    """RAX's START_PROMPT.md as its workspace renders it in code mode (agent formal off: its one block left out;
    RAX's renderer drops a false block whole) and `startup_prompt` reads it (stripped)."""
    text = re.sub(r"\{%\s*if agent_formal\s*%\}.*?\{%\s*endif\s*%\}", "", Path(path).read_text(), flags=re.S)
    if any(mark in text for mark in ("{%", "{{", "{#")):
        raise ValueError(f"{path}: a template construct this port does not render (pin RAX at the commit it reads)")
    return text.strip()


def prompt(task: dict, params: dict) -> str:
    return start_prompt(rax_root(params) / "auto_research_agent" / "START_PROMPT.md")


# ---------- prepare ----------

def _extract(data: str, work: Path) -> list[str]:
    """RAX's workspace (a tar from the service) written into the session's workspace: regular files and directories
    only, inside it; AGENTS.md before the deployment's own, if it wrote one (returned: the files it wrote)."""
    names = []
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(data)), mode="r:") as archive:
        for member in archive.getmembers():
            target = (work / member.name).resolve()
            if not target.is_relative_to(work) or target == work or not (member.isfile() or member.isdir()):
                raise ValueError(f"RAX workspace entry {member.name!r}: not a file or directory inside the workspace")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            content = archive.extractfile(member).read()
            if member.name == "AGENTS.md" and target.is_file() and not target.is_symlink():
                content = content.rstrip(b"\n") + b"\n\n" + target.read_bytes()
            target.unlink(missing_ok=True)
            target.write_bytes(content)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
            names.append(member.name)
    return names


def agent_environment(work: Path, rax: Path, cpus: float, cli: str | None) -> dict:
    """The session's commands' environment as RAX's agent_host.environment gives it, beside what the CLI has: RAX's
    agent Python first on PATH (the agent's scripts run on it), the workspace on PYTHONPATH, the robot socket, offline
    package tools, math-library thread pools sized to the session's CPUs (RAX's training limits)."""
    path = [str(agent_python(rax).parent), *([str(Path(cli).resolve().parent)] if cli else []), "/usr/local/bin",
            "/usr/bin", "/bin"]
    threads = str(max(1, -(-int(float(cpus) * 1000) // 1000)))
    return {"PATH": ":".join(dict.fromkeys(path)), "RAX_MCP_SOCKET": str(SOCKET), "PYTHONPATH": str(work),
            "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INDEX": "1", "HF_HUB_OFFLINE": "1",
            **{k: threads for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                                    "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")}}


def servers(rax: Path, work: Path, with_library: bool) -> dict:
    """The session's MCP servers: RAX's frontend as RAX's launcher names it (its bridge, on the agent's Python in
    isolated mode, to the socket), and, with a library, skill_library_merge's (on the framework's Python)."""
    out = {MCP_SERVER: {"type": "stdio", "command": str(agent_python(rax)),
                        "args": ["-I", str(rax / "harness" / "mcp_bridge.py"), str(SOCKET)]}}
    if with_library:
        from hermit.hosts.inputs import PACKAGE_ROOT
        out[LIBRARY_SERVER] = {"type": "stdio", "command": sys.executable,
                               "args": ["-m", "hermit.agent.evolver.methods.rax.library_server", "--workspace",
                                        str(work)],
                               "env": {"PYTHONPATH": PACKAGE_ROOT}}
    return out


def stop_hook(mine: Path) -> dict:
    """RAX's relaunch policy as the session's Stop hook (stop_hook.py), on the framework's Python in isolated mode,
    given the run's RAX directory (`own`) by its path: Claude Code runs a hook in the shell's current directory, which
    follows the agent's `cd`."""
    return {"type": "command", "timeout": 60,
            "command": " ".join(shlex.quote(str(a)) for a in (sys.executable, "-I", HERE / "stop_hook.py", mine))}


def permissions(work: Path, subagents: int) -> dict:
    """RAX's deny rules of the session (harness/claude_cli/auto_research.py `settings`, `agent_command`): its denied
    tools, the subagent tools when the session's cap is 0, and edits of the files that configure Claude Code (absolute
    paths written //like/this, as RAX writes them). They hold under bypassPermissions too."""
    rule = lambda tool, path: f"{tool}(/{path})"
    guarded = [Path(work).resolve() / name for name in PROTECTED]
    return {"deny": [*DENIED_TOOLS, *(SUBAGENT_TOOLS if subagents == 0 else ()),
                     *(rule("Edit", path) for path in guarded), *(rule("Edit", f"{path}/**") for path in guarded)]}


def wire_claude(work: Path, rax: Path, env: dict, with_library: bool, subagents: int = 0) -> None:
    """RAX's Claude Code workspace (harness/claude_cli/auto_research.py `claude_workspace`: CLAUDE.md reads AGENTS.md,
    .claude/skills is .agents/skills) with the deployment's context after it, and the session's settings: its servers
    in CLAUDE_MCP, and in the project's settings the commands' environment, RAX's deny rules and the Stop hook."""
    claude = work / ".claude"
    claude.mkdir(exist_ok=True)
    context = work / "CLAUDE.md"
    deployed = context.read_text() if context.is_file() and not context.is_symlink() else ""
    context.unlink(missing_ok=True)
    context.write_text("@AGENTS.md\n" + (f"\n{deployed}" if deployed.strip() else ""))
    skills = claude / "skills"
    if skills.is_symlink() or skills.is_file():
        skills.unlink()
    elif skills.is_dir():                       # the deployment's skills (the rax template has none) join RAX's
        for entry in sorted(skills.iterdir()):
            target = work / ".agents" / "skills" / entry.name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(entry), target)
        shutil.rmtree(skills)
    skills.symlink_to("../.agents/skills", target_is_directory=True)
    (work / CLAUDE_MCP).write_text(json.dumps({"mcpServers": servers(rax, work, with_library)}, indent=2) + "\n")
    settings = claude / "settings.json"
    value = json.loads(settings.read_text()) if settings.is_file() and not settings.is_symlink() else {}
    value.setdefault("env", {}).update(env)
    deny = value.setdefault("permissions", {}).setdefault("deny", [])
    deny += [r for r in permissions(work, subagents)["deny"] if r not in deny]
    value.setdefault("hooks", {}).setdefault("Stop", []).append({"hooks": [stop_hook(own(work))]})
    settings.unlink(missing_ok=True)
    settings.write_text(json.dumps(value, indent=2) + "\n")


def prepare(task: dict, work: Path, params: dict) -> list:
    backend = str(params.get("backend") or "")
    if backend != "claude":
        raise ValueError(f"the RAX session runs on Claude Code (agent.base: claude, the paper's agent on LIBERO), "
                         f"not {backend or 'this agent'}")
    work = Path(work).resolve()
    rax, mine = rax_root(params), own(work)
    if SOCKET_DIR.exists() and not SOCKET_DIR.is_symlink():
        # In the task sandbox /tmp is the session's own (an empty tmpfs): anything there but a link of a run before
        # this one is not this session's, and is never removed.
        raise RuntimeError(f"{SOCKET_DIR} exists and is not this session's link: the RAX session runs in the task "
                           "sandbox (sandbox.enabled), whose /tmp is its own")
    (mine / "sock").mkdir(parents=True, exist_ok=True, mode=0o700)
    url = _service(params)
    # The service refuses a workspace whose session spent anything (a RAX session is never started again): nothing an
    # earlier attempt left is removed before it has accepted this one
    reply = _post(url + "/register", {"workspace": str(work), "task": task["id"]})
    try:
        for stale in ("library", "session.json", "relaunches", HOOK_FILE):   # an earlier attempt's, which spent nothing
            path = mine / stale
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        _wire(task, work, params, rax, mine, reply)
        # the Stop hook asks the service whether exploration is closed (stop_hook.py)
        (mine / HOOK_FILE).write_text(json.dumps({"url": url, "workspace": str(work),
                                                  "session": str(reply.get("session") or "")}) + "\n")
        lease = _lease(url, str(work), str(reply.get("session") or ""))
    except BaseException:
        # No session follows (the call fails, and `collect` is not run): RAX's frontend is stopped now
        try:
            _post(url + "/finish", {"workspace": str(work)}, timeout=600.0)
        except Exception:                                   # noqa: BLE001 - the failure that brought us here wins
            pass
        raise
    earlier = LEASES.pop(str(work), None)                  # a retry of the call: its first session's (ended there)
    LEASES[str(work)] = lease
    if earlier is not None:
        earlier.close()
    return []


def _wire(task: dict, work: Path, params: dict, rax: Path, mine: Path, reply: dict) -> None:
    """prepare's part after the registration: RAX's workspace, the run tree, the socket, the library, Claude Code."""
    _extract(reply["workspace"], work)
    expected = start_prompt(rax / "auto_research_agent" / "START_PROMPT.md")
    given = work / "START_PROMPT.md"
    if given.is_file() and given.read_text().strip() != expected:
        raise RuntimeError("RAX's workspace renders START_PROMPT.md otherwise than this port's prompt: re-pin RAX")
    link = work / "runtime" / "autonomous_controller"       # RAX's run tree, as its workspace names it: read-only here
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(Path(reply["tree"]), target_is_directory=True)
    SOCKET_DIR.unlink(missing_ok=True)                      # a link of a run before this one (checked above)
    SOCKET_DIR.parent.mkdir(parents=True, exist_ok=True)
    SOCKET_DIR.symlink_to(mine / "sock", target_is_directory=True)
    record = {"name": session_name(work), "task": task["id"], "service_session": reply.get("session")}
    copy = work / "hermit" / "rax"                          # the adapter, as the deployment copied it
    with_library = copy.is_dir()
    if with_library:
        repository = mine / "library" / library.ROBOT
        record.update(repository=str(repository), base=library.build(copy, repository))
        library.checkout(repository, record["name"], work)
        skill = work / ".agents" / "skills" / "continual-learning" / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(library.continual_learning_skill())
    (mine / "session.json").write_text(json.dumps(record, indent=1) + "\n")
    cli = shutil.which(str(params.get("bin") or "claude"))
    env = agent_environment(work, rax, float(reply.get("cpus") or 4), cli)
    wire_claude(work, rax, env, with_library, int(reply.get("subagents") or 0))


# ---------- answer and collect ----------

def answer(last_message: str, task: dict) -> dict:
    """The agent's last message (RAX's final report); the judge scores the submitted bundle, not this."""
    return {"answer": last_message}


def _keep_notes(work: Path, log: Path) -> dict:
    """The session's notes and code (memory/, code/) in the log: regular files up to NOTE_FILE_BYTES each and
    NOTE_BYTES in all, never through a link, and nothing of a git store (a .git, or any directory git takes for one:
    library.is_store, memory/ or code/ itself included): the learning material is scrubbed of key values as text,
    which git's compressed objects are not."""
    kept, total = 0, 0
    for name in NOTES:
        top = work / name
        if top.is_symlink() or not top.is_dir():
            continue
        for directory, dirs, files in os.walk(top, followlinks=False):
            here = Path(directory)
            if library.is_store(here):
                dirs[:] = []
                continue
            dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and d not in ("__pycache__", ".git"))
            for file in sorted(files):
                path = here / file
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                if size > NOTE_FILE_BYTES or total + size > NOTE_BYTES:
                    continue
                target = log / "session" / path.relative_to(work)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                kept, total = kept + 1, total + size
    return {"files": kept, "bytes": total}


def collect(task: dict, work: Path, log: Path, params: dict) -> dict:
    work, log = Path(work).resolve(), Path(log)
    try:
        reply = _post(_service(params) + "/finish", {"workspace": str(work)})
    except Exception as exc:                                # noqa: BLE001 - the judge ends it from the ledger
        reply = {"finish_error": f"{type(exc).__name__}: {exc}"[:500]}
    lease = LEASES.pop(str(work), None)                    # after /finish: the session is ended, its lease with it
    if lease is not None:
        lease.close()
    facts = {"workspace": str(work), **{k: reply.get(k) for k in ("session", "submitted_bundle", "rehearsals",
                                                                 "exploration_used", "exploration_budget",
                                                                 "gemini_usd", "run_tree")},
             **({"finish_error": reply["finish_error"]} if "finish_error" in reply else {})}
    # The session could write all of <run>/rax and its notes: what it left there that cannot be read is recorded, and
    # the session is judged as any other (the Evolver takes in no export with an error).
    try:
        record_path = own(work) / "session.json"
        record = json.loads(record_path.read_text()) if record_path.is_file() else {}
        if not isinstance(record, dict):
            raise ValueError(f"not an object but {type(record).__name__}")
    except (OSError, ValueError) as exc:
        record = {"error": f"the session's record cannot be read: {type(exc).__name__}: {exc}"[:500]}
    exported = None
    if record.get("error"):
        exported = {"base": None, "head": None, "bundle": None, "error": record["error"]}
    elif record.get("repository") and record.get("base"):
        try:                                                # where prepare made it, whatever the record says
            exported = library.export(own(work) / "library" / library.ROBOT, record["base"], log)
        except Exception as exc:                            # noqa: BLE001 - a repository the agent broke
            (log / library.BUNDLE).unlink(missing_ok=True)
            exported = {"base": record["base"], "head": None, "bundle": None,
                        "error": f"the library cannot be exported: {type(exc).__name__}: {exc}"[:500]}
    if exported is not None:
        exported["name"] = record.get("name")
        (log / library.RECORD).write_text(json.dumps(exported, indent=1) + "\n")
        facts["library"] = {k: exported.get(k) for k in ("base", "head", "bundle", "error")}
    try:
        facts["notes"] = _keep_notes(work, log)
    except OSError as exc:
        facts["notes"] = {"error": f"{type(exc).__name__}: {exc}"[:500]}
    # The run's directory is kept: every git store in it (the session's library repository and clone, and any the agent
    # made) and in the log whose objects hold a key's value loses them, once the export and the notes have been read
    removed, run = {}, work.parent
    try:
        for top in (run, *(() if log.resolve().is_relative_to(run) else (log.resolve(),))):
            for store in library.git_stores(top):
                held = library.scrub(store)
                if held:
                    removed[os.path.relpath(store, run)] = held
    except OSError as exc:
        facts["git_scan_error"] = f"{type(exc).__name__}: {exc}"[:500]
    if removed:
        facts["removed_git"] = removed
    return facts
