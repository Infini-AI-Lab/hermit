"""macOS process confinement. The host alone writes profiles and creates workspace aliases.

Seatbelt filters access to existing paths. A symlink can supply a convenient name, never authority:
only the canonical sources are granted. A confined child cannot install a second profile.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from hermit.sandbox import SEATBELT, Bind, _Bridges, _copies, _covered, _names, _venv_bases

# Keep kernel process inspection and signalling inside this sandbox. In particular never open all
# kern.proc.* sysctls, all Unix sockets, /System/Volumes/Data, user preferences or arbitrary Mach services.
BASE = """(version 1)
(deny default)
(allow process-exec process-fork)
(allow signal process-info* (target same-sandbox))
(allow sysctl-read (sysctl-name-prefix "hw.") (sysctl-name-prefix "machdep.cpu.")
  (sysctl-name "kern.osrelease") (sysctl-name "kern.osversion") (sysctl-name "kern.osproductversion")
  (sysctl-name "kern.ostype") (sysctl-name "kern.version") (sysctl-name "kern.argmax")
  (sysctl-name "kern.hostname") (sysctl-name "kern.maxfilesperproc") (sysctl-name "kern.usrstack64"))
(allow file-read* file-map-executable
  (subpath "/System/Library") (subpath "/Library/Apple/System/Library")
  (subpath "/usr/lib") (subpath "/usr/share") (subpath "/usr/bin") (subpath "/bin")
  (subpath "/private/var/db/timezone") (subpath "/private/etc/ssl")
  (literal "/") (literal "/dev/urandom") (literal "/dev/random")
  (literal "/private/etc/localtime") (literal "/private/etc/protocols") (literal "/private/etc/services"))
(allow file-read* (literal "/opt/homebrew/etc/openssl@3/openssl.cnf")
  (literal "/usr/local/etc/openssl@3/openssl.cnf") (literal "/opt/homebrew/etc/ca-certificates/cert.pem")
  (literal "/usr/local/etc/ca-certificates/cert.pem"))
(allow file-read-metadata (subpath "/opt/homebrew/opt") (subpath "/usr/local/opt"))
(allow file-read* file-map-executable
  (regex #"^/(opt/homebrew|usr/local)/(opt|Cellar)/[^/]+/([^/]+/)?lib/[^/]+[.]dylib$"))
(allow file-read* file-write-data (literal "/dev/null") (literal "/dev/zero"))
(allow file-read-metadata (literal "/tmp") (literal "/var") (literal "/etc"))
"""


SYSTEM_CA = Path("/private/etc/ssl/cert.pem")

# Codex calls CFPreferencesAppSynchronize at thread/start. Give only its process tree
# the synchronization channels, without general preference reads, writes or plist access.
PREFERENCES_SYNC = """(allow ipc-posix-shm-read* (ipc-posix-name-prefix "apple.cfprefs."))
(allow mach-lookup (global-name "com.apple.cfprefsd.agent") (global-name "com.apple.cfprefsd.daemon"))
"""


def _literal(path) -> str:
    # Paths are data. Never let a quote, escape or control character change the policy.
    name = str(path)
    if any(ord(c) < 32 for c in name):
        raise ValueError("a Seatbelt path contains a control character")
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _rule(action, path):
    return f"({action} (subpath {_literal(path)}))"


def _alias(root, target, source):
    """Only create aliases under a host-owned directory, never through an earlier alias."""
    target = Path(target)
    if not target.is_relative_to(root) or ".." in target.parts or target == root:
        raise ValueError(f"Seatbelt cannot mount {source} at {target}")
    for part in target.relative_to(root).parts[:-1]:
        root = root / part
        if root.is_symlink():
            raise ValueError(f"nested Seatbelt alias at {root}")
        root.mkdir(exist_ok=True)
    if target.is_symlink() and target.readlink() == Path(source).absolute():
        return
    target.symlink_to(Path(source).absolute())


def prepare_layout(box):
    """Keep the learner's relative names, with a real, private working directory in place of /w."""
    if not box.layout:
        return
    outside, virtual = box.layout
    box._native = tempfile.TemporaryDirectory(prefix="ha-layout-", dir="/private/tmp")
    root = Path(box._native.name)
    box.layout = (outside, str(root))
    binds = []
    for b in box.binds:
        if not Path(b.target).is_relative_to(virtual):
            raise ValueError(f"Seatbelt requires the mount {b.target} to be under {virtual}")
        target = root / Path(b.target).relative_to(virtual)
        _alias(root, target, b.source)
        binds.append(Bind(b.source, str(target), b.writable))
    box.binds = binds


def wrap(box, command, env, writable, home, forward, readable, binds, chdir, interpreters, env_ports,
         adapter_socket, codex_session):
    """Compile a deny-by-default profile and run the shared probe before exec, with no namespace relay."""
    from hermit.sandbox import PACKAGE, RELAY, _python_paths

    if box.gpu or box.sockets or box.limits.get("memory_mb"):
        raise ValueError("Seatbelt cannot enforce NVIDIA GPU, socket remapping or memory_mb requests")
    if os.environ.get("HA_SEATBELT") == "1":
        raise RuntimeError("macOS cannot nest Seatbelt profiles; launch this sandbox from the Trainer")
    # Sandboxed.exec supplies its workspace as a writable directory. At a layout root the
    # workspace is only a name for the view. Granting the original would expose all its siblings.
    if box.layout:
        original = Path(box.layout[0]).resolve()
        readable = [p for p in readable if Path(p).resolve() != original]
        writable = [p for p in writable if Path(p).resolve() != original]
        if home and Path(home).resolve() == original:
            home = Path(box.layout[1])
    with box._setup:
        if box._bridges is None:
            box._bridges = _Bridges()
        bridges = box._bridges
        if box.layout:
            for p in [*readable, *writable, *([home] if home else [])]:
                if box._in_layout(p) and not any(Path(p).is_relative_to(b.source) for b in box.binds):
                    _alias(Path(box.layout[1]), box.translate(str(p)), p)
    named = box._all_binds(binds)
    tmp = Path(tempfile.mkdtemp(prefix="work-", dir=bridges.dir))
    # A unique, read-only intermediate link identifies exactly this launch's aliases.
    # The relay creates and removes the workspace entries under the same Seatbelt policy.
    aliases = bridges.dir / (tmp.name + "-links")
    links = []
    for b in named:
        target = Path(b.target)
        if target == b.source or (box.layout and b in box.binds):
            continue
        # The restricted launcher creates per-call aliases, never the host in a writable workspace.
        if b.writable or not any(target.is_relative_to(w) for w in writable) or ".." in target.parts:
            raise ValueError(f"Seatbelt cannot bind {b.source} at {b.target}")
        aliases.mkdir(exist_ok=True)
        alias = aliases / str(len(links) // 3)
        alias.symlink_to(b.source.resolve())
        links.extend(["--link", str(alias), str(target)])
    rw = [*box.writable, *writable, tmp, *(b.source for b in named if b.writable)]
    if home and not (box.layout and str(home) == box.layout[1]):
        rw.append(home)
    for path in map(Path, rw):
        if path.is_symlink():
            raise ValueError(f"Seatbelt writable root is a symbolic link: {path}")
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    ro = [*box.visible(command, writable), *readable, *interpreters, *_venv_bases(interpreters, rw),
          *(b.source for b in named if not b.writable)]
    if box.layout:
        ro.append(Path(box.layout[1]))
    if links:
        ro.append(aliases)
    _, sites = _python_paths(box.packages)
    hidden = [*sites, *_covered(box.hide)]
    policy = [BASE]
    if codex_session:
        policy.append(PREFERENCES_SYNC)
        # Codex's native trust lookup can fail inside Seatbelt. The system PEM is already
        # readable under BASE. Respect both supported CA overrides and keep TLS verification on.
        if not (env.get("CODEX_CA_CERTIFICATE") or env.get("SSL_CERT_FILE")) and SYSTEM_CA.is_file():
            env["CODEX_CA_CERTIFICATE"] = str(SYSTEM_CA)
    # Resolve grants before compiling. An allowed directory does not grant the targets of links in it.
    ro = sorted({name for p in ro for name in _names(p)})
    rw = sorted({os.path.realpath(p) for p in rw})
    # realpath(3), Node and symlink traversal stat each parent. Never grant directory listings.
    parents = {p for path in ro + rw for p in Path(path).parents}
    for p in sorted(parents):
        action = "file-read*" if p.is_symlink() else "file-read-metadata"
        policy.append(f"(allow {action} (literal {_literal(p)}))")
    policy.extend(_rule("allow file-read* file-map-executable", p) for p in ro)
    policy.extend(_rule("allow file-read* file-write* file-map-executable", p) for p in rw)
    for b in named:
        if not b.writable and any(b.source.resolve().is_relative_to(w) for w in rw):
            policy.append(_rule("deny file-write*", b.source.resolve()))
    if not box.framework:
        for package in {PACKAGE, *_copies("hermit")}:
            policy.append(_rule("deny file-read* file-map-executable", package))
        # The trusted launcher and explicitly requested helpers remain readable.
        for p in [RELAY, *box.readable, *readable, *(b.source for b in named if not b.writable)]:
            if Path(p).resolve().is_relative_to(PACKAGE):
                policy.append(_rule("allow file-read* file-map-executable", Path(p).resolve()))
    for p in hidden:
        policy.append(_rule("deny file-read* file-write* file-map-executable", Path(p).resolve()))

    if adapter_socket:
        from hermit.adapter.sibling import ENDPOINT
        policy.append(f"(allow network-outbound (literal {_literal(adapter_socket)}))")
        env[ENDPOINT] = adapter_socket
    ports = []
    if box.network == "open":
        policy.append("(allow network*)")
        policy.append('(allow mach-lookup (global-name "com.apple.mDNSResponder"))')
        policy.append('(allow file-read* (literal "/private/etc/resolv.conf"))')
    else:
        ports = box.forwarded_ports(command, env, forward, env_ports)
        for port in ports:
            if type(port) is not int or not 0 < port <= 65535:
                raise ValueError(f"invalid Seatbelt port: {port!r}")
            policy.append(f'(allow network-outbound (remote ip "localhost:{port}"))')
    if box.network == "open" or ports:
        policy.append('(allow mach-lookup (global-name "com.apple.trustd.agent") '
                      '(global-name "com.apple.TrustEvaluationAgent"))')
    if chdir is None:
        cwd = Path.cwd()
        chdir = cwd if any(cwd.is_relative_to(p) for p in rw + ro) else tmp
    if home:
        env["HOME"] = str(home)
    else:
        env["HOME"] = str(box.writable[0] if box.writable else tmp)
    env.update(TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp), HA_SEATBELT="1")
    env = {k: box.translate(str(v), binds) for k, v in env.items()}
    if box.framework:
        # Import the package without opening the checkout to directory scans by Python's finder.
        lib = bridges.dir / (tmp.name + "-lib")
        lib.mkdir()
        (lib / "hermit").symlink_to(PACKAGE)
        policy.append(_rule("allow file-read*", lib))
        env["PYTHONPATH"] = os.pathsep.join([str(lib), *filter(None, [env.get("PYTHONPATH")])])
    command = [box.translate(str(a), binds) for a in command]
    deny = box._absent(ro + rw, binds)
    name = f"{box.role}-{next(box._count)}"
    record = box._record(command, {"backend": "seatbelt", "enforced": False, "network": box.network,
                                  "preferences_sync": codex_session,
                                  "read_only": ro, "read_write": rw, "hidden": list(map(str, hidden)),
                                  "binds": [{"source": str(b.source), "target": b.target, "writable": b.writable}
                                            for b in named],
                                  "forwarded": ports, "proxy": box.proxy_url, "allow": list(box.allow),
                                  "limits": dict(box.limits), "probe": None}, env, name=name)
    report = bridges.report_listener(tmp.name, lambda result: box._probe_result(record, result))
    policy.append(f"(allow network-outbound (literal {_literal(report)}))")
    profile = bridges.dir / f"{tmp.name}.sb"
    profile.write_text("\n".join(policy))
    if links:
        box._mounts[profile] = lambda: cleanup_links(profile, links, aliases)
    # An isolated Python launcher cannot import code from cwd or PYTHONPATH before the probe.
    return [SEATBELT, "-f", str(profile), sys.executable, "-I", "-S", "-B", str(RELAY), "--native", *links,
            *(["--cwd", box.translate(str(chdir), binds)] if chdir else []),
            *[a for port in ports for a in ("--port", str(port))],
            *[a for p in deny for a in ("--deny", p)],
            *[a for k, v in box.limits.items() if v for a in ("--limit", f"{k}={v}")],
            *(["--open-network"] if box.network == "open" else []), "--report", str(report), "--", *command], env


def cleanup_links(profile, links, aliases):
    """Use the launcher's original policy and link list, never the host's authority or the command's argv."""
    from hermit.sandbox import RELAY

    subprocess.run([SEATBELT, "-f", str(profile), sys.executable, "-I", "-S", "-B", str(RELAY),
                    "--cleanup", *links, "--"], env={}, stdin=subprocess.DEVNULL, check=True, timeout=5)
    for alias in aliases.iterdir():
        alias.unlink()
    aliases.rmdir()


@contextmanager
def worker_view(box, job, work, readable, binds):
    """Give a worker the native equivalents of its task-specific mounts for the life of the call."""
    with ExitStack() as stack:
        native = {"chdir": work}
        if job["kind"] == "agent" and job.get("adapter"):
            from hermit.adapter.sibling import serve
            native["adapter_socket"] = stack.enter_context(serve(job["adapter"], box.record_dir))
        logs = [b for b in binds if Path(b.target).name == ".logs"]
        if logs:
            stage = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/private/tmp")))
            for b in logs:
                b.source.mkdir(parents=True, exist_ok=True)
            job = dict(job)
            stage_module(job, stage, [*box.readable, *readable, *box.writable], logs, box.hide)
            readable = [*readable, stage]
            binds = [b for b in binds if b not in logs]
        if job["kind"] == "judge":
            for b in binds:
                if b.source == work / "collected":
                    job = {**job, "output": collected_output(job["output"], b)}
                    binds = [item for item in binds if item != b]
        yield job, readable, binds, native


def stage_module(job, root, grants, logs, hidden):
    """A file agent writes beside __file__ in .logs. Give each call its own read-only view of
    the entry point with a link to that call's logs. Sibling resources still need their own grants.
    Never copy a module the worker wasn't already allowed to read.
    """
    key = "name" if job["kind"] == "agent" else "spec"
    module, _, attr = job[key].partition(":")
    if not module.endswith(".py"):
        return
    src = (Path(job["base"]) / module).resolve()
    if any(src.is_relative_to(Path(p).resolve()) for p in hidden):
        raise ValueError(f"seatbelt cannot stage hidden module {src}")
    if not any(src.is_relative_to(Path(p).resolve()) for p in grants):
        raise ValueError(f"{src} needs to be in environment.read")
    dest = root / src.relative_to("/")
    dest.parent.mkdir(parents=True)
    if not src.is_file():
        raise ValueError(f"the worker module must be a regular file: {src}")
    dest.write_bytes(src.read_bytes())
    # Along the chain of parents, mirror only siblings the policy already admits. Do not traverse
    # the source with a recursive copy (it can include corpora, a run tree, or another call's logs).
    dirs = {src.parent, *(Path(b.target).parent for b in logs)}
    for folder in dirs:
        (root / folder.relative_to("/")).mkdir(parents=True, exist_ok=True)
    for b in logs:
        _alias(root, root / Path(b.target).relative_to("/"), b.source)
    # Include every intermediate directory that staging has already created. A grant of
    # agent/ also covers agent/nested/helper.py, even though agent/nested/ is a real directory here.
    staged = {ancestor for folder in dirs for ancestor in (folder, *folder.parents)}
    for path in map(Path, grants):
        if not path.is_absolute() or path == src or not path.exists():
            continue
        names = [path]
        if path in staged:
            names = (child for folder in staged if folder.is_relative_to(path) for child in folder.iterdir())
        for child in names:
            target = root / child.relative_to("/")
            if child.name != ".logs" and not os.path.lexists(target) and not any(p.is_symlink() for p in target.parents):
                _alias(root, target, child)
    job[key] = f"{dest}:{attr}"


def collected_output(value, bind):
    """Translate absolute workspace paths in a judge's structured input, never grant the original."""
    if isinstance(value, dict):
        return {k: collected_output(v, bind) for k, v in value.items()}
    if isinstance(value, list):
        return [collected_output(v, bind) for v in value]
    if isinstance(value, str) and (value == bind.target or value.startswith(bind.target + "/")):
        return str(bind.source) + value[len(bind.target):]
    return value
