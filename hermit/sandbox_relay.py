#!/usr/bin/env python3
"""Inside a sandbox with its own network namespace: re-create the forwarded ports, check the isolation, then run.

    python -m hermit.sandbox_relay [--forward PORT=SOCKET ...] [--deny PATH ...] [--limit KEY=VALUE ...]
                                   [--report SOCKET] -- COMMAND

The namespace has loopback only. Each `--forward PORT=SOCKET` listens on 127.0.0.1:PORT and relays every connection
to a Unix socket the host side serves (the host bridges it to its own 127.0.0.1:PORT): the run's tool endpoint, the
allowlist proxy, a model meter. Before the command starts the relay checks the isolation: an outside TCP connection
must fail, every forwarded port must answer, every `--deny` path must not exist. The result goes to the host over
`--report` (a socket, not a file the command could later rewrite); the command does not start unless it passed.
Each `--limit` (memory_mb, file_mb, cpu_s) is set on the command before it starts.

Standard library only: it runs under whatever Python the sandbox shows.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import resource
import select
import signal
import socket
import subprocess
import sys
import threading
import time

OUTSIDE = (("1.1.1.1", 443), ("8.8.8.8", 53))
FAILED = 97          # exit code when the isolation check fails


def pipe(a: socket.socket, b: socket.socket) -> None:
    """Copy a -> b until a closes, then shut both down."""
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def listen_forward(port: int, sock_path: str) -> bool:
    """127.0.0.1:port -> the Unix socket at sock_path, for as long as this process lives. A port something inside
    already listens on (a nested launcher forwarding the same port, as the mwm Evolver's does) is left to it; the
    probe still checks that it answers."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(("127.0.0.1", port))
    except OSError as exc:
        server.close()
        if exc.errno == errno.EADDRINUSE:
            return False
        raise
    server.listen(64)

    def serve():
        while True:
            client, _ = server.accept()
            upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                upstream.connect(sock_path)
            except OSError:
                client.close()
                continue
            threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
            threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
    return True


def probe(ports: list[int], deny: list[str] = (), open_network: bool = False) -> dict:
    """The isolation as seen from inside: outside TCP blocked, forwarded ports open, denied paths absent. On an open
    network only the paths are checked."""
    outside = {}
    for host, port in ([] if open_network else OUTSIDE):
        try:
            socket.create_connection((host, port), timeout=3).close()
            outside[f"{host}:{port}"] = "reachable"
        except OSError as exc:
            outside[f"{host}:{port}"] = f"blocked ({type(exc).__name__})"
    forwarded = {}
    for port in ports:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=3).close()
            forwarded[str(port)] = "open"
        except OSError as exc:
            forwarded[str(port)] = f"closed ({type(exc).__name__})"
    denied = {path: ("absent" if not os.path.lexists(path) else "visible") for path in deny}
    passed = (all(v != "reachable" for v in outside.values()) and all(v == "open" for v in forwarded.values())
              and all(v == "absent" for v in denied.values()))
    return {"passed": passed, "outside": outside, "forwarded": forwarded, "denied": denied}


LIMITS = {"memory_mb": (resource.RLIMIT_AS, 1 << 20), "file_mb": (resource.RLIMIT_FSIZE, 1 << 20),
          "cpu_s": (resource.RLIMIT_CPU, 1)}


def _limiter(limits: dict):
    """A preexec function that sets each limit on the command (soft and hard: the command cannot raise it)."""
    def apply():
        for key, value in limits.items():
            which, unit = LIMITS[key]
            resource.setrlimit(which, (value * unit, value * unit))
    return apply


def _report(sock_path: str, result: dict) -> None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(sock_path)
            s.sendall(json.dumps(result).encode())
    except OSError:
        pass                  # the host stops listening after one report; a missing report is itself recorded


def end_with_launcher() -> None:
    """What `--die-with-parent` and the PID namespace do on Linux, for a macOS command (this process, once it execs).
    It gets a process group of its own (a background one could not read its terminal: there it stays in the launcher's),
    and a watcher outside it that kills every process of the sandbox when the launcher is gone or the command has
    ended. A sentinel stays in the launcher's group: what ends that group (Ctrl-C
    in a terminal, a kill) ends it, and the watcher sees its socket close. A command the launcher gave a session needs
    none: such a signal is the launcher's to send, and gives the command the time it takes to end."""
    began, launcher, group, command = time.monotonic(), os.getppid(), os.getpgrp(), os.getpid()
    if launcher == 1:
        raise SystemExit("sandbox_relay: the process that launched it has ended")
    confined = _asked(launcher) is PermissionError       # the policy lets a signal reach this sandbox's own only
    session = group == command
    if not session and not os.isatty(0):
        os.setpgid(0, 0)
    child = os.fork()
    if child:
        if os.waitpid(child, 0)[1]:
            raise SystemExit("sandbox_relay: the process that would end the command's could not start")
        return
    failed = 1
    try:                                                 # neither is a child the command could wait for
        watcher, sentinel = socket.socketpair()
        if not session and os.fork() == 0:
            os.setpgid(0, group)
            _keep_only(sentinel)
            sentinel.recv(1)                             # until the watcher is gone
        elif os.fork() == 0:
            os.setpgid(0, 0)                             # what ends the command's group leaves the watcher its work
            _keep_only(watcher, *([sentinel] if session else []))
            _wait_for_an_end(command, launcher, watcher)
            _end_all(command, confined, began)
        failed = 0
    finally:
        os._exit(failed)


def _keep_only(*ends: socket.socket) -> None:
    """Close every other descriptor: a reader of the command's output waits for the last copy of its pipe."""
    for fd in map(int, os.listdir("/dev/fd")):
        if fd not in [end.fileno() for end in ends]:
            try:
                os.close(fd)
            except OSError:
                pass                                     # the listing's own


def _wait_for_an_end(command: int, launcher: int, watcher: socket.socket) -> None:
    """Until the command, the launcher or the sentinel at the other end of `watcher` is gone."""
    queue = select.kqueue()                              # told of an exit at once, before the launcher collects it
    try:
        queue.control([select.kevent(command, select.KQ_FILTER_PROC, select.KQ_EV_ADD, select.KQ_NOTE_EXIT),
                       select.kevent(watcher, select.KQ_FILTER_READ, select.KQ_EV_ADD)], 0)
    except OSError:
        return                                           # the command has ended already
    while not queue.control(None, 1, 0.5) and _asked(launcher) is PermissionError:
        pass


def _asked(pid: int, sig: int = 0):
    """The error of a signal to a process, or None. The policy refuses one to a live process outside the sandbox
    (PermissionError); one that has ended, collected by its parent or not, gives another answer."""
    try:
        os.kill(pid, sig)
    except OSError as exc:
        return type(exc)
    return None


PIDS = 100_000               # macOS numbers processes in order, below this, then from the start again


def _numbers(command: int, recent: bool) -> list[int]:
    """What the processes started since `command` can be numbered. All 100,000 numbers take a Mac 4 s or more to use
    up, and 30 ms to try: after each of many short commands at once that is more than it can do, and they pile up."""
    with contextlib.suppress(OSError):                   # no process to be had: every number, then
        if recent:
            newest = os.fork()
            if not newest:
                os._exit(0)
            os.waitpid(newest, 0)
            return [*range(command, newest)] if command < newest else [*range(command, PIDS), *range(2, newest)]
    return [*range(command, PIDS), *range(2, command)]


def _end_all(command: int, confined: bool, began: float) -> None:
    """Kill the command's group, then every process of the sandbox: one in a session of its own too (a worker's CLI
    session, its shell commands). The policy hides the list of processes, so each number is tried until none answers
    that did not before. `confined`: seen to hold, or this would end the user's."""
    try:
        os.killpg(command, signal.SIGKILL)
    except OSError:
        pass
    ended, new = {os.getpid()}, confined
    while new:
        new = {pid for pid in _numbers(command, recent=time.monotonic() - began < 2)
               if pid not in ended and _asked(pid, signal.SIGKILL) is None}
        ended |= new


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        raise SystemExit("usage: sandbox_relay [--forward PORT=SOCKET] [--deny PATH] [--limit KEY=VALUE] "
                         "[--report SOCKET] -- COMMAND")
    split = argv.index("--")
    parser = argparse.ArgumentParser()
    parser.add_argument("--link", nargs=2, action="append", default=[])
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--port", action="append", type=int, default=[])
    parser.add_argument("--cwd")
    parser.add_argument("--forward", action="append", default=[])
    parser.add_argument("--deny", action="append", default=[])
    parser.add_argument("--limit", action="append", default=[])
    parser.add_argument("--report")
    parser.add_argument("--open-network", action="store_true")
    args = parser.parse_args(argv[:split])
    if args.cleanup:
        for source, target in reversed(args.link):
            if os.path.islink(target) and os.readlink(target) == source:
                os.unlink(target)
        return
    ports = args.port
    for item in args.forward:
        port, _, sock_path = item.partition("=")
        listen_forward(int(port), sock_path)
        ports.append(int(port))
    result = probe(ports, args.deny, open_network=args.open_network)
    if args.report:
        _report(args.report, result)
    if not result["passed"]:
        print(json.dumps({"type": "sandbox.isolation_failed", "probe": result}), file=sys.stderr, flush=True)
        raise SystemExit(FAILED)
    command = argv[split + 1:]
    # The command keeps the descriptors it was started with (a worker's result pipe); the relay's own sockets are
    # created non-inheritable, so nothing of the relay leaks into it.
    limits = {k: int(v) for k, _, v in (item.partition("=") for item in args.limit)}
    unknown = set(limits) - set(LIMITS)
    if unknown:
        raise SystemExit(f"sandbox_relay: unknown limits {sorted(unknown)}")
    if args.native:
        for source, target in args.link:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if not os.path.islink(target) or os.readlink(target) != source:
                os.symlink(source, target)       # refuses any existing unrelated entry
        if args.cwd:
            os.chdir(args.cwd)
        end_with_launcher()
        _limiter(limits)()
        for ignored in (signal.SIGPIPE, signal.SIGXFSZ):         # by Python; subprocess restores them, an exec does not
            signal.signal(ignored, signal.SIG_DFL)
        os.execvpe(command[0], command, os.environ)
    proc = subprocess.Popen(command, close_fds=False, preexec_fn=_limiter(limits) if limits else None)
    # The relay's own copy of a result pipe (a worker's) closes now: only the command holds it.
    if os.environ.get("HA_RESULT_FD", "").isdigit():
        try:
            os.close(int(os.environ["HA_RESULT_FD"]))
        except OSError:
            pass
    try:
        raise SystemExit(proc.wait())
    except KeyboardInterrupt:
        proc.terminate()
        raise SystemExit(proc.wait())


if __name__ == "__main__":
    main()
