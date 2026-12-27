"""A task worker on macOS cannot apply another Seatbelt profile. The Trainer starts the
adapter server alongside the worker, with a narrower profile, and relays calls over a private
Unix socket. The worker can request only the frozen adapter's tools and its rendered exports.
No command, host path, interpreter, network grant or environment comes from a socket request.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager, ExitStack, suppress
import json
import os
from pathlib import Path
import signal
import socket
import socketserver
import sys
import tempfile
import threading

from hermit.adapter.remote import LINE_LIMIT, SandboxedServer, ToolError

ENDPOINT = "HA_ADAPTER_SOCKET"


class _Listener(socketserver.ThreadingUnixStreamServer):
    """One worker owns all connections and child process groups, including calls still starting."""
    daemon_threads = True  # never let server_close join a stuck handler without a deadline

    def __init__(self, path, handler):
        super().__init__(path, handler)
        self._condition = threading.Condition()
        self._clients = set()
        self._children = set()
        self._stopping = False

    def process_request_thread(self, request, client_address):
        with self._condition:
            if self._stopping:
                self.shutdown_request(request)
                return
            self._clients.add(request)
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._condition:
                self._clients.remove(request)
                self._condition.notify_all()

    @staticmethod
    def _kill(proc):
        # The leader may have exited while helpers with redirected stdio still own the group.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)

    @contextmanager
    def watch(self, proc):
        with self._condition:
            self._children.add(proc)
            if self._stopping:                     # shutdown raced with the spawn
                self._kill(proc)
        try:
            yield
        finally:
            with self._condition:
                self._children.remove(proc)
                self._kill(proc)

    def stop_calls(self):
        with self._condition:
            self._stopping = True
            for conn in self._clients:
                with suppress(OSError):
                    conn.shutdown(socket.SHUT_RDWR)  # wake idle readers, including partial requests
            for proc in self._children:
                self._kill(proc)
            self._condition.wait_for(lambda: not self._clients, timeout=1)


@contextmanager
def serve(adapter, records, loopback=()):
    """The adapter's server and renderer for one worker. `loopback`: the environment variables that name the loopback
    services its tools may reach."""
    from hermit.sandbox import Sandbox, run_in_strict_sandbox, sandbox_fault

    root = Path(adapter).resolve()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            with suppress(ConnectionError), ExitStack() as stack:
                server = None
                while line := self.rfile.readline(LINE_LIMIT + 1):
                    if len(line) > LINE_LIMIT or not line.endswith(b"\n"):
                        return
                    try:
                        req = json.loads(line)
                        op = req["op"]
                        if op == "probe":
                            # Only the host can test a new profile. No command or path comes from the worker.
                            answer = sandbox_fault("required", watch=listener.watch)
                        elif op == "render":
                            result = run_in_strict_sandbox(
                                [sys.executable, "-m", "hermit.adapter.render_context", "--adapter", str(root)],
                                role="render", readable=[root], enforce="required", timeout=60, watch=listener.watch)
                            if result.returncode:
                                raise ToolError(result.stderr[-1500:])
                            answer = json.loads(result.stdout)
                        elif op == "open" and server is None:
                            box = Sandbox(role="adapter", env_allow=list(loopback), record_dir=records)
                            stack.callback(box.close)
                            server = SandboxedServer(box, root, deployment=req.get("deployment"), watch=listener.watch)
                            stack.callback(server.close)
                            answer = True
                        elif op == "call" and server is not None:
                            answer = asyncio.run(server.acall(req["name"], req["arguments"]))
                        else:
                            raise ToolError("invalid adapter request")
                        reply = {"result": answer}
                    except Exception as exc:
                        reply = {"error": str(exc)}
                    self.wfile.write((json.dumps(reply) + "\n").encode())

    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="ha-adapter-") as tmp:
        path = str(Path(tmp) / "rpc")
        with _Listener(path, Handler) as listener:
            thread = threading.Thread(target=listener.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                yield path
            finally:
                listener.shutdown()
                thread.join()
                listener.stop_calls()


class Client:
    """One connection per Session, also usable by a Session in a subprocess of the worker."""
    def __init__(self):
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(os.environ[ENDPOINT])
        self.stream = self.sock.makefile("rb")

    def request(self, op, **kwargs):
        with self.lock:
            self.sock.sendall((json.dumps({"op": op, **kwargs}) + "\n").encode())
            line = self.stream.readline(LINE_LIMIT + 1)
            if not line.endswith(b"\n"):
                raise ToolError("the sandboxed adapter closed its channel")
            result = json.loads(line)
            if "error" in result:
                raise ToolError(result["error"])
            return result["result"]

    async def acall(self, name, arguments):
        return await asyncio.to_thread(self.request, "call", name=name, arguments=arguments)

    def close(self):
        self.stream.close()
        self.sock.close()
