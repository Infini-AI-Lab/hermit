"""Entrypoint copied next to Freehand's stdlib runtime inside the task environment (Python 3.9+)."""
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import stat
import sys


def main():
    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root / "src"))
    from agent import Agent

    paths = ssl.get_default_verify_paths()
    if (not os.environ.get("SSL_CERT_FILE") and not os.environ.get("SSL_CERT_DIR") and not paths.cafile
            and not (paths.capath and any(Path(paths.capath).glob("*.0")))):
        # Some benchmark images ship Python/OpenSSL without a system trust store.
        os.environ["SSL_CERT_FILE"] = str(root / "ca-bundle.pem")

    key = None
    key_fd = os.environ.pop("HERMIT_FREEHAND_KEY_FD", None)
    if key_fd:
        with os.fdopen(int(key_fd)) as f:
            key = f.read().rstrip("\n")

    def emit(kind, fields):
        line = json.dumps({"kind": kind, **fields})
        print(line.replace(key, "<MODEL_KEY>") if key else line, flush=True)

    class RecordedAgent(Agent):
        """Mirror the upstream journal to the trial's live agent log, including usage before a timeout."""

        def credentials(self, force_refresh=False):
            # Freehand loads its provider configuration once. Only its HTTP client needs the descriptor's value.
            return (key, "api_key") if key else (None, "none")

        def sending(self, body, key, cache_points=None):
            super().sending(body, key, cache_points)
            emit("request_started", {"request": self._req})

        def _outcome(self, ok, **fields):
            super()._outcome(ok, **fields)
            if not ok:
                status = fields.get("status")
                rejected = isinstance(status, int) and 400 <= status < 500
                # urllib wraps socket and TLS failures in URLError. Freehand calls this hook inside its except block.
                exc = sys.exc_info()[1]
                cause = getattr(exc, "reason", exc)
                before_connect = isinstance(cause, (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError))
                emit("request_failed", {"request": self._req, "unreported": not (rejected or before_connect)})

        def failure_text(self, exc):
            emit("provider_error", {"status": exc.status, "code": exc.code})
            return super().failure_text(exc)

        def journal(self, kind, **fields):
            super().journal(kind, **fields)
            if kind in ("model_call", "assistant", "finish", "transcript_edit"):
                if kind == "finish":
                    fields["summary"] = self.meta["finish_summary"]
                emit(kind, fields)

    agent = RecordedAgent(root)
    agent.log_to_stderr = False

    def observe(kind, data):
        if kind == "tool_end":
            emit(kind, data)

    agent.observer = observe
    return agent.run()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--read-stream"]:
        fd = os.open(sys.argv[2], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                shutil.copyfileobj(source, sys.stdout.buffer)
        sys.exit(0)
    sys.exit(main())
