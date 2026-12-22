"""One task's Harbor trial, served to Hermit: run under Harbor's own interpreter, it imports harbor and the standard
library only (never hermit), and speaks JSON lines on its stdin and stdout.

    <harbor venv>/bin/python -I harbor_driver.py        # hermit.environment.harbor starts it, one per task

Harbor runs the whole trial with its own `Trial.run()`: Harbor's capability check, the environment's start (the
prebuilt image pulled or the Dockerfile built, its build timeout and multiplier, the healthcheck), the agent's setup
(under Harbor's setup timeout, the baseline network policy, the agent user), the agent phase (the task's agent network
policy, its user, its timeout),
the verifier (`[verifier] environment_mode` shared or separate, the tests uploaded only now, its timeout), the
environment's stop, result.json and the scrub of the trial's files.
The agent in it is HermitBridge, a Harbor agent with no logic of its own (an external agent, as Harbor calls one):
its setup installs what Hermit asked for with Harbor's own installers, and its run relays Hermit's agent commands to
the environment until Hermit says it is done, or Harbor's agent timeout or a cancellation ends it; either way it ends
every command it started that still runs before it returns (what a command that ended left running, a server the
task asked for, stays, as the runner's agents left it). Harbor then verifies.

Requests, one JSON object a line: {"id": n, "op": <op>, ...}; each is answered, in any order, by one line
{"id": n, "ok": true, ...} or {"id": n, "ok": false, "error": "<Type>: <message>", "type": "<Type>"}.

    start     {task_dir, trials_dir, trial_name, agent, environment, verifier, trial, installs}
              -> {workdir, user, agent_timeout_sec, setup_timeout_sec, verifier_timeout_sec, trial_dir, instruction,
              agent_network, installed, verifier_mode}: answered once the agent phase began (the environment up, the
              installs done); a trial that ended before it is answered with its exception (its type: Harbor's, or
              UnsupportedTask: a task Harbor runs for none of Hermit's agents)
    exec      {command, cwd, env, timeout_sec, stdin, user, by_fd} -> {code, output, timed_out}: `command` (a shell
              line) in the main container, as the task's agent user unless `user` names another; with a timeout, under
              `timeout` there, and `stdin` given through a file; only during the agent phase
    upload    {source, target}: a file or a folder of this machine to `target`, given to the agent user when it is not
              root (Hermit's provisioning, as the runner's); download {source, target}: the other way
    done      {agent_logs} -> {rewards, exception, verifier_dir, verifier_mode, trial_dir, ...}: the agent phase ends
              (the process group of each command still running killed, the registered credential files removed,
              `agent_logs`, a folder of this machine, copied scrubbed into the trial's agent logs, /logs/agent, which a
              verifier may read), and the trial runs on to its end. For a multi-step task the step is verified and the
              reply carries that step's verdict plus `next` (the following phase's instruction, workspace and budgets)
              when Harbor starts it; the last step carries `steps` and `steps_run` and no `next`
    secret    {paths}: credential files there (a CLI home's sign-in), removed at the agent phase's end
    stop      -> {result}: a trial still running is cancelled (Harbor's own teardown); the driver exits

A variable `exec` passes reaches a local Docker environment's `docker compose exec` by name (`-e NAME`, its value in
the compose client's own environment): never on a command line of this machine. The driver ends with the trial
stopped when its stdin closes (Hermit's process ended); a driver killed by a signal leaves the containers up, which
Hermit takes down by the trial's compose project names (hermit.environment.harbor_docker.compose_down).
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import sys
import tempfile
import time
import traceback
import uuid
from urllib.parse import urlsplit

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.factory import AgentFactory
from harbor.models.agent.name import AgentName
from harbor.models.task.config import TaskConfig as TaskDefinition
from harbor.models.task.verifier_mode import resolve_step_verifier_mode, resolve_task_verifier_mode
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig, TrialConfig, VerifierConfig
from harbor.models.trial.paths import EnvironmentPaths
from harbor.trial.trial import Trial

MODULE = "hermit_harbor_driver"         # this module's name for Harbor's agent import (AgentConfig.import_path)
BRIDGE = f"{MODULE}:HermitBridge"
UNSUPPORTED = ("does not support", "cannot forward HTTP MCP")   # Harbor's capability refusals of an agent
VERSION_BEGIN, VERSION_END = "hermit-version-begin", "hermit-version-end"   # around a mounted binary's --version
# Where TLS clients find the system's CA bundle (the runner's harborside.codex)
CA_BUNDLES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem",
              "/etc/pki/tls/cacert.pem", "/etc/ssl/cert.pem")


def host_ca_bundle() -> Path | None:
    """The CA bundle OpenSSL trusts on this machine, else certifi's; None when there is neither."""
    import ssl
    paths = ssl.get_default_verify_paths()
    for name in (os.environ.get(paths.openssl_cafile_env or ""), paths.cafile, paths.openssl_cafile):
        if name and Path(name).is_file():
            return Path(name).resolve()
    try:
        import certifi
    except ImportError:
        return None
    return Path(certifi.where())

TRIAL_FIELDS = ("verifier_timeout_multiplier", "environment_build_timeout_multiplier", "agent_timeout_multiplier",
                "agent_setup_timeout_multiplier", "timeout_multiplier")
AGENT_FIELDS = ("override_timeout_sec", "override_setup_timeout_sec", "max_timeout_sec", "extra_allowed_hosts")
OWNER_MARK = "hermit-owner:"             # the agent user's uid:gid line (the runner's OWNER_LINE)
WORKDIR_MARK = "hermit-workdir:"         # the line the working directory's probe prints it on (shell noise aside)
KILL_GRACE_S = 10                       # `timeout -k`: after the TERM, the KILL
BACKSTOP_S = 60                         # Harbor's own exec timeout past the command's, should `timeout` not end it
# Debian 11 (bullseye) images: the bullseye pools on deb.debian.org no longer serve the release's packages, so an
# install fails before the CLI starts. Point main and security at archive.debian.org, accept its expired Release files,
# refresh the lists, once per environment; other images are untouched (the Harbor runner's _repair_apt_sources).
APT_REPAIR = ("if grep -qs 'VERSION_CODENAME=bullseye' /etc/os-release && command -v apt-get >/dev/null 2>&1; "
              "then sed -i "
              "-e 's|http://deb.debian.org/debian-security|http://archive.debian.org/debian-security|g' "
              "-e 's|http://security.debian.org/debian-security|http://archive.debian.org/debian-security|g' "
              "-e 's|http://deb.debian.org/debian |http://archive.debian.org/debian |g' /etc/apt/sources.list "
              "/etc/apt/sources.list.d/*.list 2>/dev/null; "
              "echo 'Acquire::Check-Valid-Until \"false\";' > /etc/apt/apt.conf.d/99hermit-archive; "
              "apt-get update; fi")


TOKEN = "hermit-mark-"                  # each agent command's own word on its command line (bash's $0)
PIDS = "/tmp/hermit-pid-"               # where each running command's process group leader is written (the runner's)


def track_bash_groups(command: str, mark: str) -> str:
    """Register the foreground bash groups a harness creates with setsid. Keep its native per-tool timeout and
    leave services from completed commands alone. The registered leader keeps its unique token in argv until the
    original bash finishes. The model's shell receives its original PATH and arguments."""
    guard = f'''file={PIDS}${{0#{TOKEN}}}
printf '%s\\n' "$$" > "$file" || exit 1
if [ "$PPID" != "$HERMIT_BASH_PARENT_PID" ] || ! kill -0 "$PPID" 2>/dev/null; then exit 1; fi
unset HERMIT_BASH_PARENT_PID
"$@"
rc=$?
rm -f -- "$file"
exit "$rc"'''
    shim = f'''#!/bin/sh
PATH=${{PATH#*:}}
export PATH
real=$(command -v bash) || exit 127
exec "$real" -c {shlex.quote(guard)} "{TOKEN}{mark}-$$" "$real" "$@"'''
    return f'''bin=$(mktemp -d "${{TMPDIR:-/tmp}}/hermit-bash-XXXXXXXX") || exit 1
printf '%s\\n' {shlex.quote(shim)} > "$bin/bash" && chmod 700 "$bin/bash" || exit 1
( export PATH="$bin:$PATH" HERMIT_BASH_PARENT_PID="$BASHPID"; exec {command} )
rc=$?
rm -f -- "$bin/bash"
rmdir -- "$bin"
exit "$rc"'''


def kill_groups(pattern: str) -> str:
    """A shell line (run as root) that kills the process group of each agent command whose pid file `pattern`
    matches, as the runner's _stop_session killed a session's (each command runs under setsid: its group holds what
    it started), the pid taken only when that process's command line holds the command's own word (never another
    process a file names); then one check that no process of those groups is left but as a zombie or dead (exit 1 if
    one is, within 5 s): a container's PID 1 need not reap them. POSIX sh throughout (`kill -KILL -<pgid>`, no `--`,
    which dash's kill reads as a pid), whatever shell runs it."""
    return (f"t='{TOKEN[:-1]}'; groups=''; files=''; for f in {pattern}; do [ -f \"$f\" ] || continue; "
            f"m=${{f#{PIDS}}}; p=$(tr -cd '0-9' < \"$f\"); [ -n \"$p\" ] || {{ rm -f -- \"$f\"; continue; }}; "
            "c=$(tr '\\0' ' ' < /proc/$p/cmdline 2>/dev/null); "
            "case \"$c\" in *\"$t-$m\"*) kill -KILL -$p 2>/dev/null; groups=\"$groups $p\"; "
            "files=\"$files $f\";; *) rm -f -- \"$f\";; esac; done; "
            "[ -n \"$groups\" ] || exit 0; "
            "n=0; while [ $n -lt 25 ]; do left=; for s in /proc/[0-9]*/stat; do IFS= read -r l 2>/dev/null < \"$s\" || continue; "
            "l=${l##*) }; set -- $l; for g in $groups; do [ \"$3\" = \"$g\" ] && [ \"$1\" != Z ] && [ \"$1\" != X ] "
            "&& left=1; done; done; if [ -z \"$left\" ]; then for f in $files; do rm -f -- \"$f\"; done; exit 0; fi; "
            "sleep 0.2; n=$((n+1)); done; exit 1")   # a group not confirmed gone keeps its file: tried again


ENV_PREFIX = "HERMIT_ENV_"
NAME = __import__("re").compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def container_prologue(values: dict, by_fd: dict) -> tuple[str, dict]:
    """(the shell lines that set a command's variables in the container, the variables that carry their values
    there): each value travels under a name of this driver's (HERMIT_ENV_<n>), the lines export it under its own name
    (or, for a secret `by_fd` names, move it into a pipe on a descriptor of its own, its variable naming the
    descriptor, as hermit.environment.docker's by_fd) and unset the carrier, before the command is exec'd: no process
    that outlives the lines (`timeout`, the CLI) holds a by_fd secret in its environment."""
    lines, carried, fd = [], {}, 3
    for i, (name, value) in enumerate(values.items()):
        if not NAME.match(name):
            raise ValueError(f"not a variable name: {name!r}")
        carrier = f"{ENV_PREFIX}{i}"
        carried[carrier] = value
        if name in by_fd:
            if not NAME.match(str(by_fd[name])):
                raise ValueError(f"not a variable name: {by_fd[name]!r}")
            lines.append(f"exec {fd}<<HERMIT_FD\n${{{carrier}}}\nHERMIT_FD\n{by_fd[name]}={fd}; export {by_fd[name]}")
            fd += 1
        else:
            lines.append(f'export {name}="${{{carrier}}}"')
        lines.append(f"unset {carrier}")
    missing = set(by_fd) - set(values)
    if missing:
        raise ValueError(f"by_fd names variables the command is not given: {sorted(missing)}")
    return "".join(line + "\n" for line in lines), carried


def scrubbed(data: bytes, secrets) -> bytes:
    """`data` with each of `secrets` replaced, as Harbor's trial scrubs its files (text only: a binary file is left)."""
    if not secrets or b"\0" in data[:8192]:
        return data
    for secret in sorted(secrets, key=len, reverse=True):
        data = data.replace(secret.encode(), b"[REDACTED]")
    return data


def scrub_tree(root: Path, secrets) -> None:
    """Every regular file under `root` scrubbed of `secrets` (links never followed)."""
    if not secrets:
        return
    for path in root.rglob("*"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
            clean = scrubbed(data, secrets)
            if clean != data:
                path.write_bytes(clean)
        except OSError as exc:
            log(f"scrub: {path}: {exc}")


def safe_copy(source: Path, target: Path, secrets=()) -> None:
    """`source`'s files under `target`, never through a link there, however the agent's environment changes the folder
    it shares with this machine (/logs/agent) meanwhile: every step goes through a directory descriptor opened without
    following a link (O_NOFOLLOW), an entry where a folder goes is moved aside for one of this process's own, and a
    file is written to a fresh name in its folder (O_EXCL) and renamed over the entry there, which replaces a link
    instead of writing through it. `target` itself is this machine's (the trial's folder, the mount's root)."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    def aside(parent: int, name: str) -> None:            # an entry in the way, never followed: renamed away
        with contextlib.suppress(FileNotFoundError):
            os.rename(name, f".hermit-gone-{uuid.uuid4().hex}", src_dir_fd=parent, dst_dir_fd=parent)

    def folder_in(parent: int, name: str) -> int:
        try:
            return os.open(name, flags, dir_fd=parent)
        except OSError:                                  # a link, a file, nothing: a folder of this process's own
            aside(parent, name)
            os.mkdir(name, 0o755, dir_fd=parent)
            return os.open(name, flags, dir_fd=parent)   # replaced meanwhile: raised, nothing followed

    def put(parent: int, name: str, path: Path) -> None:
        temp = f".hermit-{uuid.uuid4().hex}"
        if path.is_symlink():                            # a link is copied as the link it is
            os.symlink(os.readlink(path), temp, dir_fd=parent)
        else:
            # a regular file only, opened without blocking (a named pipe, a device: left out, as the runner's curator
            # left them), never through a link
            try:
                src = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                return
            if not stat.S_ISREG(os.fstat(src).st_mode):
                os.close(src)
                return
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=parent)
            with os.fdopen(fd, "wb") as out, os.fdopen(src, "rb") as given:
                if secrets:                              # the agent's credentials never reach the verifier's folder
                    out.write(scrubbed(given.read(), secrets))
                else:
                    shutil.copyfileobj(given, out)
        try:
            os.rename(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
        except OSError:                                  # a folder in the way
            aside(parent, name)
            os.rename(temp, name, src_dir_fd=parent, dst_dir_fd=parent)

    target.mkdir(parents=True, exist_ok=True)
    root = os.open(str(target), flags)
    try:
        for folder, dirs, files in os.walk(source):
            rel = Path(folder).relative_to(source)
            fds = [root]
            try:
                for part in rel.parts:
                    fds.append(folder_in(fds[-1], part))
                for name in [*files, *(d for d in dirs if (Path(folder) / d).is_symlink())]:
                    put(fds[-1], name, Path(folder) / name)
            finally:
                for fd in fds[1:]:
                    os.close(fd)
    finally:
        os.close(root)


def log(message: str) -> None:
    try:
        print(f"[harbor-driver {time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)
    except OSError:
        pass



# Every Docker client this process starts (Harbor's and its own: asyncio.create_subprocess_exec), with the operation it
# serves: Harbor's collector leaves a client running when its awaiting task is cancelled, so the bridge ends the
# clients of the agent's commands before it returns, and the driver every client before a teardown on Hermit's exit.
CLIENTS: set = set()                     # the Docker clients this process started, each its own process group
_spawn = asyncio.create_subprocess_exec


async def _tracked_spawn(*args, **kwargs):
    kwargs.setdefault("start_new_session", True)       # its own process group: docker and its compose plugin, ended
    process = await _spawn(*args, **kwargs)             # together
    for known in [p for p in CLIENTS if p.returncode is not None and not group_alive(p)]:
        CLIENTS.discard(known)
    CLIENTS.add(process)
    return process

asyncio.create_subprocess_exec = _tracked_spawn
_communicate = asyncio.subprocess.Process.communicate


async def _communicate_or_kill(self, input=None):
    """Process.communicate, the client killed when the wait for it is cancelled (Harbor's collector leaves it
    running): a compose up its build timeout gave up on, a transfer or an exec the phase's end cancelled, never left
    to finish after the teardown or the verifier began."""
    try:
        return await _communicate(self, input)
    except asyncio.CancelledError:
        kill_group(self)
        raise


def kill_group(process) -> None:
    """The client's whole process group killed (docker runs its compose plugin as a child, which would go on with an
    up or a cp after its parent alone was killed)."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, 9)
    with contextlib.suppress(ProcessLookupError):
        process.kill()


def group_alive(process) -> bool:
    """Whether a process of the client's group still runs (a zombie, not reaped yet, does not)."""
    try:
        os.killpg(process.pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    for stat_file in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat_file.read_text().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if len(fields) > 2 and fields[2] == str(process.pid) and fields[0] != "Z":   # its state, its group
            return True
    return False

asyncio.subprocess.Process.communicate = _communicate_or_kill
END_PHASE_S = 300                       # the end of the agent phase's own bound


async def end_clients() -> None:
    """Every client still running killed with its process group, and waited for (before a teardown on Hermit's
    exit)."""
    for process in list(CLIENTS):
        if process.returncode is None or group_alive(process):
            kill_group(process)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), 30)
        CLIENTS.discard(process)


class HarborDriverError(RuntimeError):
    """The bridge's own failure in the trial (a command it could not confirm ended, the working directory unread): a
    trial Harbor then records with this exception and does not verify, which Hermit reads as infra (harbor_failed)."""


class Failed(RuntimeError):
    """A request's failure with the type its reply names (`kind`)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


DRIVER: "Driver | None" = None          # the process's one driver, which the bridge reaches


class HermitBridge(BaseAgent):
    """Harbor's agent for a Hermit agent: no logic of its own (module docstring). Its capabilities are Harbor's
    defaults, so Harbor itself refuses a Windows task, a task's skills or MCP servers for it."""

    @staticmethod
    def name() -> str:
        return "hermit"

    def version(self) -> str | None:
        return None

    async def setup(self, environment) -> None:
        await DRIVER.setup(environment)

    async def run(self, instruction: str, environment, context) -> None:
        await DRIVER.phase(instruction, environment)


class TaskImageSkillsBridge(HermitBridge):
    """The agent reads a task image's skills in place with its shell. No agent-level skills are injected."""
    capabilities = AgentCapabilities(skills=True)


class TaskSidecarMCPBridge(TaskImageSkillsBridge):
    """Give the shell runtime the task's registered, headerless HTTP endpoints on its Docker network."""
    capabilities = AgentCapabilities(skills=True, mcp_servers=True)


def task_sidecar_mcp_servers(req: dict) -> dict:
    """Only task-declared Compose sidecars can be exposed through this shell bridge."""
    env = req.get("environment") or {}
    if not (req.get("task_network_mcp") and req.get("task_image_skills")) or env.get("type", "docker") != "docker":
        return {}
    task = Path(req["task_dir"])
    compose = task / "environment" / "docker-compose.yaml"
    if env.get("import_path") or not compose.is_file():
        return {}
    servers = TaskDefinition.model_validate_toml((task / "task.toml").read_text()).environment.mcp_servers
    if not servers:
        return {}
    import yaml
    try:
        document = yaml.safe_load(compose.read_text())
    except yaml.YAMLError:
        return {}
    if not isinstance(document, dict) or not isinstance(document.get("services"), dict):
        return {}
    services = document["services"].keys() - {"main"}
    registered = {}
    for server in servers:
        if server.transport not in ("sse", "streamable-http") or server.headers or server.command or server.args:
            return {}
        try:
            url = urlsplit(server.url or "")
            if (url.scheme not in ("http", "https") or url.hostname not in services or url.username is not None
                    or url.password is not None or url.query or url.fragment or url.port == 0):
                return {}
        except ValueError:
            return {}
        registered[server.name] = {"url": server.url, "transport": server.transport}
    return registered


def copy_verifier_artifact(source: Path, target: Path) -> list[str]:
    """Stage with Harbor's tar filter and retain the submitted directories' group/other read and search bits."""
    from harbor.environments.tar_transfer import copy_via_tar

    refused = copy_via_tar(source, target)
    if source.is_symlink() or not source.is_dir():
        return refused

    # Python's tar data filter discards directory modes, leaving the host umask to decide whether the
    # verifier's unprivileged workers can traverse the submission. Harbor keeps the staging parent private.
    access = {os.path.relpath(path, source): os.fstat(fd).st_mode & 0o077
              for path, _, _, fd in os.fwalk(source, follow_symlinks=False)}
    copied = target / source.name
    for path, _, _, fd in os.fwalk(copied, topdown=False, follow_symlinks=False):
        original = access.get(os.path.relpath(path, copied))
        mode = stat.S_IMODE(os.fstat(fd).st_mode)
        if original is not None:
            # A shared host umask can also give the staged copy write access absent from the submission.
            writable = mode & original & 0o022
            desired = (mode & ~0o077) | (original & 0o055) | writable
            if desired != mode:
                os.fchmod(fd, desired)
    return refused


class Driver:
    def __init__(self, out):
        # This interpreter serves one trial. Harbor 0.25 stages separate-verifier artifacts through this hook.
        from harbor.trial import artifact_handler
        if os.name == "posix" and hasattr(artifact_handler, "copy_via_tar"):
            artifact_handler.copy_via_tar = copy_verifier_artifact
        self.out = out
        self.trial: Trial | None = None
        self.task_mcp_servers: dict = {}
        self.run_task: asyncio.Task | None = None
        self.installs: list = []
        self.installed: dict = {}
        self.bins: dict = {}                           # cli -> whether its mounted binary serves (setup's word)
        # Resolved when Harbor calls the bridge's run() for the next step; a multi-step trial arms a new one after
        # each step. `done` is replaced at every step's start.
        self.phase_waiter: asyncio.Future = asyncio.get_running_loop().create_future()
        self.done = asyncio.Event()
        self.current_step_index: int | None = None
        self.reported_step_index: int | None = None
        self.pending_phases: dict[int, dict] = {}
        self.step_done_events: dict[int, asyncio.Event] = {}
        self.step_exc_log: list[tuple[int | None, BaseException]] = []
        self.agent_logs: str | None = None
        self.env = None                                # the environment, while the agent phase is on
        self.in_phase = False
        self.user = None
        self.owner: str | None = None                  # the agent user's uid:gid when not root (the runner's _owner)
        self.workdir: str | None = None                # the workspace there (the agent phase's working directory)
        self.has_timeout: bool | None = None
        self.mark = uuid.uuid4().hex                   # this environment's: each command's pid file starts with it
        self.tracks_bash_groups = False
        self.agent_ops: set = set()                    # the agent's operations in flight
        self.transfers = asyncio.Lock()                # a transfer at a time, never beside the phase's end
        self.secrets: set = set()                      # the credentials the agent's commands were given (scrubbed)
        self.secret_files: set = set()                 # files there holding a credential: removed at the phase's end
        self.streams: set = set()                      # the agent logs a command's output is kept in as it runs
        self.exceptions: list = []                     # every exception the trial recorded or skipped, in order
        self.repaired = False
        self.lock = asyncio.Lock()                     # one request that changes the trial's phase at a time

    def reply(self, rid, payload: dict) -> None:
        self.out.write(json.dumps({"id": rid, **payload}, default=str) + "\n")
        self.out.flush()

    # --- the trial ------------------------------------------------------------------------------------------------
    async def start(self, req: dict) -> dict:
        if self.trial is not None:
            raise RuntimeError("the trial is already started")
        agent = {k: v for k, v in (req.get("agent") or {}).items() if k in AGENT_FIELDS and v is not None}
        fields = {k: v for k, v in (req.get("trial") or {}).items() if k in TRIAL_FIELDS and v is not None}
        bridge = f"{MODULE}:TaskImageSkillsBridge" if req.get("task_image_skills") else BRIDGE
        self.task_mcp_servers = task_sidecar_mcp_servers(req)
        if self.task_mcp_servers:
            bridge = f"{MODULE}:TaskSidecarMCPBridge"
        config = TrialConfig(task=TaskConfig(path=Path(req["task_dir"])), trial_name=req["trial_name"],
                             trials_dir=Path(req["trials_dir"]), agent=AgentConfig(import_path=bridge, **agent),
                             environment=EnvironmentConfig(**(req.get("environment") or {})),
                             verifier=VerifierConfig(**(req.get("verifier") or {})), job_id=uuid.uuid4(), **fields)
        try:
            trial = await Trial.create(config)
        except Exception as exc:                         # Harbor's refusal of the task before any trial
            if "windows" in str(exc).lower() and "support" in str(exc).lower():
                raise Failed("UnsupportedTask", str(exc)) from None
            raise
        recorded = trial._record_exception

        def record(exc, _recorded=recorded):             # Harbor keeps the first; the driver keeps them all
            step_idx = (len(trial.result.step_results) - 1
                        if getattr(trial.task, "has_steps", False) and trial.result.step_results else None)
            self._remember_exception(step_idx, exc)
            _recorded(exc)
        trial._record_exception = record
        if getattr(trial.task, "has_steps", False):
            # Harbor 0.25's step runners catch these operations themselves, bypassing _record_exception.
            # In particular, a verifier error after AgentTimeoutError is not stored even in the step result.
            # Observe the operations before those catches, without changing Harbor's first-error policy.
            for name in ("_run_agent_phase", "_run_shared_verifier", "_run_separate_verifier",
                         "_reset_shared_step_verifier_dirs", "_emit"):
                operation = getattr(trial, name)

                async def observed(*args, _operation=operation, **kwargs):
                    step_idx = len(trial.result.step_results) - 1 if trial.result.step_results else None
                    try:
                        return await _operation(*args, **kwargs)
                    except Exception as exc:
                        self._remember_exception(step_idx, exc)
                        raise
                setattr(trial, name, observed)
        self.trial, self.installs = trial, list(req.get("installs") or [])
        self.run_task = asyncio.create_task(trial.run())
        await asyncio.wait({self.run_task, self.phase_waiter}, return_when=asyncio.FIRST_COMPLETED)
        if self.phase_waiter.done() and not self.phase_waiter.cancelled():
            return self.phase_waiter.result()
        with contextlib.suppress(BaseException):        # the trial ended before its agent phase: its exception
            self.run_task.result()
        info = trial.result.exception_info
        kind = getattr(info, "exception_type", None) or "TrialEnded"
        message = getattr(info, "exception_message", None) or "the trial ended before its agent phase"
        if any(word in message for word in UNSUPPORTED):
            kind = "UnsupportedTask"
        raise Failed(kind, message)

    def _remember_exception(self, index: int | None, exc: BaseException) -> None:
        # Nested observed operations and the trial's outer recorder may see the same exception object.
        if not any(sidx == index and seen is exc for sidx, seen in self.step_exc_log):
            self.exceptions.append(exc)
            self.step_exc_log.append((index, exc))

    async def setup(self, environment) -> None:
        """Harbor's agent setup (its timeout, the baseline network policy, the agent user): each CLI Hermit asked
        for, by Harbor's own installed agent of that name (unless its probe finds it there and no version is
        pinned), and the system packages asked for, by Harbor's own installer."""
        for item in self.installs:
            if item.get("home") or item.get("deploy"):   # the bridge's own provisioning, at the phase's start and
                continue                                 # on a deployment's upload
            if item.get("bin"):                          # a binary of this machine the environment mounts
                served = await self._use_mounted(environment, item)
                self.bins[str(item["agent"])] = served
                if served:
                    continue
            elif item.get("probe") and not item.get("version"):
                found = await environment.exec(str(item["probe"]))
                if found.return_code == 0 and (found.stdout or "").strip():
                    continue
            if not self.repaired:
                self.repaired = True
                with contextlib.suppress(Exception):     # a failure here is left to the install to report
                    await environment.exec(APT_REPAIR, user="root")
            if item.get("agent"):
                agent = self._installer(str(item["agent"]), item.get("version"))
                await agent.setup(environment)
                self.installed[str(item["agent"])] = agent.version()
            if item.get("packages"):                     # best effort, as the runner's: the hooks may fail open
                try:
                    await self._installer("codex").ensure_system_dependencies(environment, tuple(item["packages"]))
                    for package in item["packages"]:
                        self.installed[str(package)] = True
                except Exception as exc:                 # noqa: BLE001 - the session runs; its hooks are warned
                    log(f"setup: {', '.join(item['packages'])} could not be installed: {type(exc).__name__}: {exc}")

    async def _use_mounted(self, environment, item: dict) -> bool:
        """The mounted binary, when it runs there as the asked-for version (any, when none is asked for) and the user
        the session runs as may execute it (the runner's _use_mounted): linked onto PATH, and for Codex the release's
        rg when the image has none and a CA bundle when the image has none (its _after_mount); else False, and the
        CLI is installed instead (the session then runs the installed one)."""
        binary, version = str(item["bin"]), item.get("version")
        q = shlex.quote
        got = await environment.exec(f"echo {VERSION_BEGIN}; {q(binary)} --version 2>&1; c=$?; "
                                     f"printf '\\n{VERSION_END}\\n'; exit \"$c\"", user="root")
        text = got.stdout or ""
        said = text.split(VERSION_BEGIN, 1)[-1].split(VERSION_END, 1)[0].strip() if VERSION_BEGIN in text else ""
        found = self._installer(str(item["agent"])).parse_version(said) if got.return_code == 0 and said else None
        if not found or (version and found != version):
            log(f"setup: the mounted {binary} does not run here as {version or 'any version'} ({said[:200]!r}): "
                "installing it")
            return False
        if (await environment.exec(f"test -x {q(binary)}")).return_code != 0:
            log(f"setup: the mounted {binary} may not be executed here by the session's user: installing it")
            return False
        program = str(item.get("program") or Path(binary).name)
        await environment.exec(f"mkdir -p /usr/local/bin && ln -sf {q(binary)} /usr/local/bin/{q(program)}",
                               user="root")
        if item["agent"] == "codex":
            rg = q(str(Path(binary).parent.parent / "codex-path" / "rg"))
            await environment.exec(f"if ! command -v rg >/dev/null 2>&1 && [ -x {rg} ]; then mkdir -p /usr/local/bin "
                                   f"&& ln -sf {rg} /usr/local/bin/rg; fi", user="root")
            await self._ensure_ca_bundle(environment)
        self.installed[str(item["agent"])] = found
        return True

    async def _ensure_ca_bundle(self, environment) -> None:
        """TLS roots for a mounted Codex: the image's own bundle, else this machine's copied to the Debian path (the
        runner's: without them every request fails and the session serves nothing)."""
        check = " || ".join(f"[ -s {path} ]" for path in CA_BUNDLES)
        if (await environment.exec(check, user="root")).return_code == 0:
            return
        source = host_ca_bundle()
        if source is None:
            log("setup: the image has no CA bundle and neither has this machine: Codex may not reach its API")
            return
        target = CA_BUNDLES[0]
        await environment.exec(f"mkdir -p {shlex.quote(str(Path(target).parent))}", user="root")
        await environment.upload_file(source, target)
        await environment.exec(f"chmod 644 {shlex.quote(target)}", user="root")

    def _installer(self, name: str, version=None):
        logs = self.trial.paths.trial_dir / "install" / name
        logs.mkdir(parents=True, exist_ok=True)
        return AgentFactory.create_agent_from_name(AgentName(name), logs_dir=logs, version=version)

    async def phase(self, instruction: str, environment) -> None:
        """The bridge's run: the agent phase, Hermit's commands relayed until `done`, Harbor's timeout or a
        cancellation; the commands still running ended (confirmed: one that is not fails the trial before any
        verifier) and Hermit's logs copied, scrubbed, into the trial's agent logs."""
        self.phase_began = time.time()                   # as Harbor's agent timeout began (it awaits this run)
        trial = self.trial
        step = None
        if getattr(trial.task, "has_steps", False):
            steps = trial.task.config.steps or []
            index = len(trial.result.step_results) - 1
            if not 0 <= index < len(steps):
                raise HarborDriverError(f"the trial's step {index + 1} is not in the task's steps")
            step, self.current_step_index = steps[index], index
        else:
            index = None
            self.current_step_index = None
        find_user = getattr(trial, "_step_agent_user", None)
        self.env, self.user = environment, (find_user(step) if step is not None and find_user is not None
                                           else trial.task.config.agent.user)
        found = await environment.exec(f"printf '{WORKDIR_MARK}%s\\n' \"$PWD\"")
        marked = [line[len(WORKDIR_MARK):] for line in ((found.stdout or "") + (found.stderr or "")).splitlines()
                  if line.startswith(WORKDIR_MARK)]
        if found.return_code != 0 or not marked or not marked[-1].startswith("/"):
            raise HarborDriverError(f"the environment's working directory could not be read: {found.stdout!r}"[:500])
        self.workdir = marked[-1]
        said = await environment.exec(f'echo "{OWNER_MARK}$(id -u):$(id -g)"')   # the user the agent runs as
        owner = [line[len(OWNER_MARK):].strip() for line in ((said.stdout or "") + (said.stderr or "")).splitlines()
                 if line.startswith(OWNER_MARK)]
        if said.return_code != 0 or not owner or not __import__("re").fullmatch(r"\d+:\d+", owner[-1]):
            raise HarborDriverError(f"the task's agent user has no uid:gid here: {said.stdout!r}"[:500])
        self.owner = None if owner[-1].split(":")[0] == "0" else owner[-1]
        plan = trial._network_plan(step)
        phase_timeout = (trial._step_agent_timeout_sec(step) if step is not None else trial.agent_timeout_sec)
        verifier_timeout = (trial._step_verifier_timeout_sec(step) if step is not None
                            else trial.verifier_timeout_sec)
        verifier_timeout = verifier_timeout if verifier_timeout is not None else trial.verifier_timeout_sec
        verifier_mode = (resolve_step_verifier_mode(trial.task.config, step).value if step is not None
                         else resolve_task_verifier_mode(trial.task.config).value)
        done_event = asyncio.Event()
        self.done = done_event
        if index is not None:
            self.step_done_events[index] = done_event
        self.agent_logs = None
        info = {
            "workdir": self.workdir, "user": self.user, "agent_timeout_sec": phase_timeout,
            "setup_timeout_sec": trial.agent_setup_timeout_sec, "verifier_timeout_sec": verifier_timeout,
            "build_timeout_sec": trial.environment_build_timeout_sec,
            # Harbor's timer started as it called this run: the phase's absolute end, on this machine's clock
            "deadline_epoch": self.phase_began + float(phase_timeout) if phase_timeout else None,
            "trial_dir": str(trial.paths.trial_dir), "os": str(trial.task.config.environment.os.value),
            "verifier_mode": verifier_mode, "instruction": instruction,
            "agent_network": str(getattr(plan.agent_phase.network_mode, "value", plan.agent_phase.network_mode)),
            **({"task_mcp_servers": self.task_mcp_servers} if self.task_mcp_servers else {}),
            "installed": self.installed, "bins": self.bins}
        if getattr(trial.task, "has_steps", False):
            info.update({"step": step.name, "step_index": index + 1,
                         "steps": len(trial.task.config.steps or [])})
        if not self.phase_waiter.done():
            self.in_phase = True
            self.reported_step_index = index
            self.phase_waiter.set_result(info)
        elif index is not None and self.reported_step_index is not None and index > self.reported_step_index:
            # Harbor timed out the previous step, verified it and entered this step before Hermit sent `done`
            # for the previous step: hold `in_phase` closed until `done_op` hands this phase over to Hermit.
            self.in_phase = False
            self.pending_phases[index] = info
        else:
            self.in_phase = True
            self.reported_step_index = index
        cancelled = False
        try:
            await done_event.wait()
        except asyncio.CancelledError:                   # Harbor's agent timeout, or the trial cancelled
            cancelled = True
        await self._close_phase(cancelled)

    async def _close_phase(self, cancelled: bool) -> None:
        """The phase's end, a task of its own awaited through any cancellation (Harbor's timeout cancels this run, and
        waits for it): never cut short by the deadline it follows, bounded by its own END_PHASE_S; one that did not
        finish, past its bound or for any other reason, is HarborDriverError (Harbor runs no verifier after it)."""
        self.in_phase = False
        self.done.set()                                # a timed-out phase is closed too, even without Hermit's done
        ending = asyncio.ensure_future(asyncio.wait_for(self._end_phase(), END_PHASE_S))
        while not ending.done():
            try:
                await asyncio.shield(ending)
            except asyncio.CancelledError:
                if ending.cancelled():
                    break
                cancelled = True
            except BaseException:                        # noqa: BLE001 - the end's own outcome, read below
                break
        try:
            ending.result()
        except (asyncio.TimeoutError, asyncio.CancelledError):   # not finished: never a verifier after it
            raise HarborDriverError(f"the agent phase's end did not finish in {END_PHASE_S} s") from None
        except HarborDriverError:
            raise
        except Exception as exc:                         # any other failure of it: infra too, never the agent's 0
            raise HarborDriverError(f"the agent phase's end failed: {type(exc).__name__}: {exc}") from exc
        if cancelled:
            raise asyncio.CancelledError()

    async def _end_phase(self) -> None:
        """The end of the agent phase, at the runner's: the agent's requests in flight cancelled (their Docker
        clients killed with them), no transfer running (they hold the same lock), the process group of each command
        still running killed as root and checked gone (kill_groups), the credential files the agent registered removed
        (each confirmed gone), the commands' streams scrubbed (_scrub_streams), and Hermit's logs copied, scrubbed,
        into the trial's agent logs. A command that ended
        left what it started (a server the task asked for), as the runner's sessions did. A kill or a removal that
        fails is HarborDriverError: Harbor records it and runs no verifier (infra)."""
        for task in list(self.agent_ops):
            task.cancel()
        if self.agent_ops:
            await asyncio.gather(*self.agent_ops, return_exceptions=True)
        async with self.transfers:
            try:
                cleanup = kill_groups(f"{PIDS}{self.mark}-*")
                if self.tracks_bash_groups:
                    # A tool can register while the first sweep stops its parent. Sweep again after the parent is gone.
                    cleanup = f"( {cleanup} ) && ( {cleanup} )"
                killed = await self.env.exec(cleanup, cwd="/", user="root")
                failed = None if killed.return_code == 0 else "an agent command's process group could not be ended"
            except Exception as exc:                     # noqa: BLE001 - the credentials removed all the same
                failed = f"an agent command's process group could not be ended: {type(exc).__name__}: {exc}"
            try:
                await self._remove_credentials()         # however the kill went
            except HarborDriverError as exc:
                failed = failed or str(exc)
            if failed:
                raise HarborDriverError(failed)
            await self._scrub_streams()
            await self._publish_logs()
            self.secret_files.clear()
            self.streams.clear()
            self.agent_logs = None

    async def _remove_credentials(self) -> None:
        if not self.secret_files:
            return
        listed = " ".join(shlex.quote(f) for f in sorted(self.secret_files))
        # as the agent user (the files are its own, given to it at their upload): a path the agent's process named is
        # never removed past that user's permissions; rm's own failure fails, and each must be gone, a link included
        gone = await self.env.exec(f"rm -f -- {listed} || exit 1; for f in {listed}; do "
                                   "if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit 1; fi; done; exit 0", cwd="/")
        if gone.return_code != 0:
            raise HarborDriverError("a credential file could not be removed from the environment: "
                                    f"{((gone.stdout or '') + (gone.stderr or ''))[-300:]}")

    async def _scrub_streams(self) -> None:
        """Each stream a command's output was kept in as it ran (a CLI's, in /logs/agent), scrubbed of the agent's
        credentials before a shared verifier reads it, whether or not Hermit's own logs follow (Harbor's timeout ends
        the phase without them). In a mounted environment (a local Docker one) that folder is the trial's on this
        machine: each stream is read without following a link, scrubbed, and put back through safe_copy when that
        changed it. It is best effort: a stream this machine cannot read or replace is logged and left as it came (as
        before this scrub), never a failure of the phase's end. Elsewhere Harbor carries the stream to its verifier
        as it came, and only the trial's files are scrubbed, after the trial."""
        if not (self.secrets and self.streams and getattr(getattr(self.env, "capabilities", None), "mounted", False)):
            return
        await asyncio.to_thread(self._scrub_stream_files, Path(self.trial.paths.agent_dir))

    def _scrub_stream_files(self, agent_dir: Path) -> None:
        try:
            with tempfile.TemporaryDirectory() as kept:
                for name in sorted(self.streams):
                    staged = Path(kept) / name
                    try:                                 # a link is never followed (O_NOFOLLOW: ELOOP, skipped)
                        fd = os.open(agent_dir / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
                        with os.fdopen(fd, "rb") as given:   # scrubbed before any copy of it is written here
                            if not stat.S_ISREG(os.fstat(given.fileno()).st_mode):
                                continue
                            data = given.read()
                        clean = scrubbed(data, self.secrets)
                        if clean != data:
                            staged.write_bytes(clean)
                    except OSError as exc:
                        with contextlib.suppress(OSError):   # a part written is never put back
                            staged.unlink(missing_ok=True)
                        if exc.errno not in (errno.ENOENT, errno.ELOOP):
                            log(f"scrub: the stream {name} left as it came: {exc}")
                if any(Path(kept).iterdir()):
                    safe_copy(Path(kept), agent_dir)
        except OSError as exc:                           # no room to stage, or the copy failed: left as they came
            log(f"scrub: the streams left as they came: {exc}")

    async def _publish_logs(self) -> None:
        if self.agent_logs and Path(self.agent_logs).is_dir():
            await asyncio.to_thread(safe_copy, Path(self.agent_logs), self.trial.paths.agent_dir, self.secrets)

    def _said(self, kind, message):
        return {"type": kind, "message": scrubbed(str(message or "").encode(), self.secrets).decode()}

    def _step_payload(self, trial, index: int) -> dict:
        """One completed step's verdict and directories, as the single-step reply's fields."""
        steps = trial.task.config.steps or []
        results = trial.result.step_results or []
        step = steps[index] if 0 <= index < len(steps) else None
        done = results[index] if 0 <= index < len(results) else None
        rewards = done.verifier_result.rewards if done is not None and done.verifier_result is not None else None
        info = done.exception_info if done is not None else None
        exception = self._said(info.exception_type, info.exception_message) if info is not None else None
        later = [self._said(type(e).__name__, str(e)) for sidx, e in self.step_exc_log if sidx == index]
        if step is not None:
            agent_dir, verifier_dir = (trial.paths.step_agent_dir(step.name),
                                       trial.paths.step_verifier_dir(step.name))
            mode = resolve_step_verifier_mode(trial.task.config, step).value
        else:
            agent_dir, verifier_dir = trial.paths.agent_dir, trial.paths.verifier_dir
            mode = resolve_task_verifier_mode(trial.task.config).value
        return {"rewards": dict(rewards) if rewards else None, "exception": exception, "later": later,
                "agent_dir": str(agent_dir), "verifier_dir": str(verifier_dir), "verifier_mode": mode,
                "trial_dir": str(trial.paths.trial_dir),
                **({"step": step.name, "step_index": index + 1, "steps": len(steps)}
                   if step is not None else {}),
                **({"steps_run": len(results)} if step is not None else {})}

    async def done_op(self, req: dict) -> dict:
        if self.run_task is None:
            raise RuntimeError("the trial is not started")
        trial = self.trial
        has_steps = getattr(trial.task, "has_steps", False)
        index = self.reported_step_index if self.reported_step_index is not None else self.current_step_index
        if has_steps and self.pending_phases:
            # Harbor already advanced past the timed-out previous step and entered the next phase before
            # Hermit sent `done`: hand the waiting next phase to Hermit without touching its `done` event.
            next_index = min(self.pending_phases)
            next_info = self.pending_phases.pop(next_index)
            self.reported_step_index = next_index
            self.in_phase = (not self.run_task.done() and next_index == self.current_step_index
                             and not self.step_done_events[next_index].is_set())
            payload = self._step_payload(trial, index if index is not None else 0)
            payload["next"] = next_info
            return payload
        target_done = self.step_done_events.get(index) if (has_steps and index is not None) else self.done
        if target_done is not None and not target_done.is_set():
            self.agent_logs = req.get("agent_logs")
            target_done.set()
        self.phase_waiter = asyncio.get_running_loop().create_future()
        await asyncio.wait({self.run_task, self.phase_waiter}, return_when=asyncio.FIRST_COMPLETED)
        if (has_steps and self.phase_waiter.done()
                and not self.phase_waiter.cancelled()):
            # The step ended and Harbor moved on to the next one, verified the step before it and kept the
            # environment: reply with this step's verdict and the next phase's instruction/budget.
            payload = self._step_payload(trial, index if index is not None else 0)
            payload["next"] = self.phase_waiter.result()
            next_index = payload["next"]["step_index"] - 1
            self.in_phase = (not self.run_task.done() and next_index == self.current_step_index
                             and not self.step_done_events[next_index].is_set())
            return payload
        failed = None
        try:
            await asyncio.shield(self.run_task)
        except BaseException as exc:                     # noqa: BLE001 - the trial itself raised (its finalize)
            failed = exc
        if getattr(trial.task, "has_steps", False):
            results = trial.result.step_results or []
            index = index if index is not None else len(results) - 1
            if results and 0 <= index:
                index = min(index, len(results) - 1)
                scrub_tree(trial.paths.trial_dir, self.secrets)
                payload = self._step_payload(trial, index)
                if len(results) > index + 1:
                    next_info = results[index + 1].exception_info or getattr(trial.result, "exception_info", None)
                    if next_info is not None:
                        payload["next_exception"] = self._said(next_info.exception_type, next_info.exception_message)
                elif payload["exception"] is None:
                    info = getattr(trial.result, "exception_info", None)
                    if info is not None:
                        payload["exception"] = self._said(info.exception_type, info.exception_message)
                if failed is not None and not payload["rewards"] and payload["exception"] is None:
                    raise HarborDriverError(f"the trial ended with no verdict: {type(failed).__name__}: {failed}")
                return payload
        scrub_tree(trial.paths.trial_dir, self.secrets)  # Harbor's scrub ran in its trial; the agent's own too
        try:
            result = json.loads(trial.paths.result_path.read_text())
        except (OSError, ValueError):                    # result.json not written (a full volume): the trial's own
            result = json.loads(trial.result.model_dump_json()) if trial.result is not None else {}
        rewards = (result.get("verifier_result") or {}).get("rewards")
        info = result.get("exception_info") or None
        if failed is not None and not rewards and not info:
            raise HarborDriverError(f"the trial ended with no verdict: {type(failed).__name__}: {failed}")

        said = self._said
        exception = said(info.get("exception_type"), info.get("exception_message")) if info else None
        # every exception after the one Harbor kept (it records the first): a verifier that failed after the agent's
        # timeout is read by its own policy
        later = [said(type(e).__name__, str(e)) for e in self.exceptions[1:]]
        return {"rewards": rewards or None, "exception": exception, "later": later,
                "agent_dir": str(trial.paths.agent_dir),
                "verifier_dir": str(trial.paths.verifier_dir),
                "verifier_mode": resolve_task_verifier_mode(trial.task.config).value,
                "trial_dir": str(trial.paths.trial_dir)}

    async def stop(self, req: dict | None = None) -> dict:
        """A trial still running cancelled (Harbor's own teardown: its environment down, result.json written), the
        clients of its start ended first (a compose up never outlives the down); never behind another request."""
        task = self.run_task
        if task is not None and not task.done():
            await end_clients()
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        if not self.phase_waiter.done():                 # a start waiting on it: answered with the stop
            self.phase_waiter.cancel()
        await end_clients()
        if self.trial is not None:
            scrub_tree(self.trial.paths.trial_dir, self.secrets)
            return {"result": str(self.trial.paths.result_path)}
        return {"result": None}

    # --- the agent's operations ---------------------------------------------------------------------------------
    async def _timeout_ok(self) -> bool:
        if self.has_timeout is None:
            found = await self.env.exec("command -v timeout >/dev/null 2>&1 && echo yes", user="root")
            self.has_timeout = "yes" in (found.stdout or "")
        return self.has_timeout

    def _note_secrets(self, req: dict) -> None:
        """The credentials an agent command is given, kept to scrub: a value of a variable Harbor names as a secret,
        or one passed on a descriptor, as Harbor's own scrub reads its agents' env."""
        from harbor.utils.env import is_bool_env_value, is_sensitive_env_key
        by_fd = req.get("by_fd") or {}
        named = set(req.get("secret_env") or [])         # the binding's own key variable, whatever its name
        for key, value in (req.get("env") or {}).items():
            value = str(value or "")
            if value and (key in by_fd or key in named or is_sensitive_env_key(str(key))) and \
                    not is_bool_env_value(value):
                self.secrets.add(value)

    async def exec(self, req: dict) -> dict:
        self._note_secrets(req)
        mark = f"{self.mark}-{uuid.uuid4().hex[:8]}"
        command = str(req["command"])
        if req.get("track_bash_groups"):
            self.tracks_bash_groups = True
            command = track_bash_groups(command, mark)
        return await self._run_command(req, command, req.get("timeout_sec"), req.get("user"), mark)

    async def _run_command(self, req: dict, command: str, timeout, user, mark: str) -> dict:
        """The command under setsid in a process group of its own (the runner's launch), its leader's pid in a file
        until it ends (what the phase's end, or its own timeout, kills the group from), its word on its command
        line; a stream it writes kept as it runs in the agent logs under its name (/logs/agent: the runner's stream
        lived there too)."""
        env = self.env
        staged = None
        if req.get("stdin") is not None:
            staged = f"/tmp/hermit-stdin-{uuid.uuid4().hex}"
            with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
                f.write(req["stdin"])
                local = f.name
            try:
                await env.upload_file(local, staged)
            finally:
                os.unlink(local)
            await env.exec(f"chmod 644 {shlex.quote(staged)}", user="root")
            command = f"( {command} ) < {shlex.quote(staged)}"
        if req.get("stream"):
            self.streams.add(Path(str(req["stream"])).name)
            logged = shlex.quote(f"{EnvironmentPaths.agent_dir}/{Path(str(req['stream'])).name}")
            command = f"set -o pipefail; {{ {command} ; }} | {{ tee {logged} 2>/dev/null; true; }}"
        q, pids = shlex.quote, shlex.quote(f"{PIDS}{mark}")
        # its leader stays this bash (with the word on its command line), never exec'd into the command's last one
        inner = f"bash -c {q(command + chr(10) + 'exit $?')} {TOKEN}{mark}"
        group = (f"if command -v setsid >/dev/null 2>&1; then setsid {inner} & else set -m; {inner} & fi; "
                 f"pid=$!; echo $pid > {pids}; wait $pid; code=$?; rm -f {pids}; exit $code")
        outer = None
        if timeout:
            timeout = max(1, int(float(timeout) + 0.999))
            if await self._timeout_ok():
                group = f"timeout -k {KILL_GRACE_S} {timeout} bash -c {q(group)}"
                outer = timeout + KILL_GRACE_S + BACKSTOP_S
            else:
                outer = timeout
                group = f"bash -c {q(group)}"
        else:
            group = f"bash -c {q(group)}"
        started = time.time()
        try:
            result = await self._exec(group, cwd=req.get("cwd"), env=dict(req.get("env") or {}),
                                      by_fd=req.get("by_fd") or {}, timeout=outer, user=user)
            code = result.return_code
            output = (result.stdout or "") + (result.stderr or "")
        except Exception as exc:                        # Harbor's own client timeout (no `timeout` in the image)
            if not (timeout and time.time() - started >= timeout - 1):
                raise
            code, output = -1, f"{type(exc).__name__}: {exc}"
        finally:
            if staged is not None:
                with contextlib.suppress(Exception):
                    await env.exec(f"rm -f {shlex.quote(staged)}", user="root")
        timed_out = bool(timeout) and (code in (124, 137, -1) and time.time() - started >= timeout - 1)
        if timed_out:                                    # its group ended now (else at the phase's end, from its file)
            with contextlib.suppress(Exception):
                await env.exec(kill_groups(f"{PIDS}{mark}"), cwd="/", user="root")
        return {"code": -1 if timed_out else code, "output": output, "timed_out": timed_out}

    async def _exec(self, command: str, *, cwd, env: dict, by_fd: dict, timeout, user):
        """`command` (a shell line that execs the command: `timeout ...` or `bash -c ...`) in the main container,
        its variables delivered there and nowhere on this machine (container_prologue): no variable the request names
        touches this process's environment or the compose client's own (PATH, DOCKER_HOST stay this machine's), and
        none is on a command line."""
        environment = self.env
        try:
            from harbor.environments.docker.docker import (DockerEnvironment,
                                                           _sanitize_docker_compose_project_name)
        except ImportError:                              # noqa: BLE001
            DockerEnvironment, _sanitize_docker_compose_project_name = (), None
        values = {str(k): str(v) for k, v in ((environment._merge_env(env) or {}) if env else {}).items()}
        prologue, carried = container_prologue(values, by_fd)
        line = prologue + "exec " + command
        if isinstance(environment, DockerEnvironment) and not environment._is_windows_container:
            # DockerEnvironment._compose_exec and _run_docker_compose_command, with the request's variables under
            # names of this driver's own (HERMIT_ENV_<n>), passed by name to `docker compose exec` from a private
            # copy of the client's environment
            workdir = cwd or environment.task_env_config.workdir
            argv = ["exec", *(["-w", str(workdir)] if workdir else [])]
            for name in carried:
                argv += ["-e", name]
            resolved = environment._resolve_user(user)
            if resolved is not None:
                argv += ["-u", str(resolved)]
            argv += ["main", *environment._platform.exec_shell_args(line)]
            runtime = type(environment).runtime()
            full = [*runtime.compose, "--project-name", _sanitize_docker_compose_project_name(environment.session_id)]
            if runtime.supports_compose_project_directory:
                full += ["--project-directory", str(environment.environment_dir.resolve().absolute())]
            for path in environment._docker_compose_paths:
                full += ["-f", str(path.resolve().absolute())]
            client = {**environment._compose_env_vars(include_os_env=True), **carried}
            process = await asyncio.create_subprocess_exec(
                *full, *argv, env=client, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(environment.environment_dir.resolve().absolute()) if environment.environment_dir.is_dir()
                else None)
            return await DockerEnvironment._collect_buffered_output(process, timeout_sec=timeout)
        return await environment.exec(line, cwd=cwd, env=carried or None, timeout_sec=timeout, user=user)

    async def _own(self, target: str) -> None:
        """What Hermit provisioned (an upload lands as root's), the agent user's: its uid:gid as the environment says it
        (an image's own USER too), the chown confirmed (the runner's _owner and its chown)."""
        if self.owner is not None:
            done = await self.env.exec(f"chown -R {shlex.quote(self.owner)} {shlex.quote(target)}", user="root")
            if done.return_code != 0:
                raise RuntimeError(f"{target} could not be given to the agent user {self.owner}: "
                                   f"{(done.stdout or '')[-300:]}")

    async def upload(self, req: dict) -> dict:
        """Hermit's provisioning (the runner's): root's copy, given to the agent user."""
        source, target = Path(req["source"]), str(req["target"])
        async with self.transfers:
            await self.env.exec(f"mkdir -p {shlex.quote(str(Path(target).parent))}", user="root")
            if source.is_dir() and not source.is_symlink():
                await self.env.upload_dir(source, target)
            else:
                await self.env.upload_file(source, target)
            await self._own(target)
        return {}

    async def download(self, req: dict) -> dict:
        source, target = str(req["source"]), Path(req["target"])
        async with self.transfers:
            # never through a link the agent left (a hook audit, its notes): the runner refused one at the notes' folder
            link = await self.env.exec(f"[ -L {shlex.quote(source)} ]", user="root")
            if link.return_code == 0:
                raise Failed("PermissionError", f"{source} is a link: never followed out of the environment")
            target.parent.mkdir(parents=True, exist_ok=True)
            if await self.env.is_dir(source, user="root"):
                await self.env.download_dir(source, target)
            else:
                await self.env.download_file(source, target)
        return {}

    async def handle(self, req: dict) -> None:
        rid, op = req.get("id"), req.get("op")
        try:
            if op == "stop":                             # never behind a start or a done that waits on the trial
                payload = await self.stop(req)
            elif op in ("start", "done"):
                async with self.lock:
                    payload = await getattr(self, "done_op" if op == "done" else op)(req)
            elif op == "secret":                         # a credential file there: removed at the phase's end
                self.secret_files.update(str(p) for p in req.get("paths") or [])
                payload = {}
            elif op in ("exec", "upload", "download"):
                if not self.in_phase:
                    raise Failed("AgentPhaseOver", "the agent's phase is not on (not begun, or ended)")
                task = asyncio.current_task()
                self.agent_ops.add(task)
                try:
                    payload = await getattr(self, op)(req)
                except asyncio.CancelledError:          # the phase ended: done, Harbor's timeout, a cancellation
                    self.reply(rid, {"ok": False, "error": f"AgentPhaseOver: {op}: the agent's phase ended",
                                     "type": "AgentPhaseOver"})
                    return
                finally:
                    self.agent_ops.discard(task)
            else:
                raise ValueError(f"unknown op {op!r}")
            self.reply(rid, {"ok": True, **payload})
        except Exception as exc:                         # noqa: BLE001 - the caller gets the error
            log(f"{op}: {type(exc).__name__}: {exc}\n{traceback.format_exc()[-2000:]}")
            kind = getattr(exc, "kind", None) or type(exc).__name__
            self.reply(rid, {"ok": False, "error": f"{kind}: {exc}"[-4000:], "type": kind})


async def serve(out) -> int:
    global DRIVER
    sys.modules.setdefault(MODULE, sys.modules[__name__])   # Harbor imports the bridge by this name
    driver = DRIVER = Driver(out)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=1 << 30)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    tasks: set[asyncio.Task] = set()
    stopping = None
    while True:
        line = await reader.readline()
        if not line:
            break
        try:
            req = json.loads(line)
        except ValueError:
            continue
        task = asyncio.create_task(driver.handle(req))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        if req.get("op") == "stop":
            stopping = task
            break
    if stopping is not None:
        await stopping
    else:                                               # Hermit went away: the trial is cancelled all the same
        with contextlib.suppress(Exception):
            await driver.stop()
        for task in list(tasks):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    return 0


def main() -> int:
    # The protocol's own stream: a copy of the stdout this process was given. Whatever Harbor or a library prints
    # goes to stderr, never into the replies.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    try:
        return asyncio.run(serve(out))
    except Exception as exc:                            # noqa: BLE001 - the log says why the driver died
        log(f"fatal: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
