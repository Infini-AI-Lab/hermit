"""Native process sandbox selection and macOS enforcement. Only local files, pipes and loopback sockets."""
import json
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from hermit.config import Config
from hermit.isolate import SandboxedAgent
from hermit.sandbox import Bind, Sandbox, resolve_backend
from toy_task import make_sandboxed_task


mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt")


def test_auto_and_explicit_backend_in_a_run(tmp_path):
    path = make_sandboxed_task(tmp_path)
    native, other = ("seatbelt", "bwrap") if sys.platform == "darwin" else ("bwrap", "seatbelt")
    assert resolve_backend() == native
    for backend in ("auto", native):
        cfg = Config.load(path, [f"sandbox.backend={backend}"])
        agent = SandboxedAgent(cfg, "check", records=None)
        try:
            assert agent.sandbox.backend == native
        finally:
            agent.close()
    for bad in (other, "docker", "unknown"):
        with pytest.raises(ValueError, match="sandbox.backend"):
            Config.load(path, [f"sandbox.backend={bad}", "sandbox.enforce=best_effort"])


@mac
def test_seatbelt_enforces_grants_and_port_list_in_the_child(tmp_path):
    """A live second listener distinguishes a policy denial from a port with no server."""
    work = tmp_path / 'my "work"'
    work.mkdir()
    hidden = tmp_path / "private"
    hidden.write_text("hidden")
    allowed = tmp_path / "read"
    allowed.write_text("public")
    (work / "escape").symlink_to(hidden)
    code = """
import os, socket, subprocess, sys, tempfile
from pathlib import Path
allowed, secret = map(Path, sys.argv[1:3])
assert allowed.read_text() == 'public' and 'EXTRA' not in os.environ
assert Path(tempfile.gettempdir()) == Path(os.environ['TMPDIR'])
Path('out').write_text('ok')
for operation in [secret.read_text, Path('escape').read_text, lambda: allowed.write_text('no'),
                  lambda:socket.create_connection(('127.0.0.1',int(sys.argv[4])),timeout=1)]:
    try: operation()
    except PermissionError: continue
    raise AssertionError('a forbidden operation succeeded')
assert subprocess.run(['/bin/cat', str(secret)], capture_output=True).returncode != 0
socket.create_connection(('127.0.0.1',int(sys.argv[3])),timeout=1).close()
"""
    box = Sandbox(backend="seatbelt", readable=[allowed], writable=[work], probe_absent=[hidden],
                  env_allow=[], record_dir=tmp_path / "records")
    try:
        with socket.socket() as yes, socket.socket() as no:
            for listener in (yes, no):
                listener.bind(("127.0.0.1", 0))
                listener.listen()
            a, b = yes.getsockname()[1], no.getsockname()[1]
            command = [sys.executable, "-c", code, str(allowed), str(hidden), str(a), str(b)]
            args, env = box.wrap(command, env={"EXTRA": "no"}, chdir=work, forward=[a])
            subprocess.run(args, env=env, check=True, timeout=20)
            record = json.loads(box.last_record.read_text())
            assert record["enforced"] and record["backend"] == "seatbelt" and record["probe"]["passed"]
            assert record["forwarded"] == [a] and record["probe"]["denied"][str(hidden)] == "absent"
            assert (work / "out").read_text() == "ok"
    finally:
        box.close()
    assert not Path(env["TMPDIR"]).exists()


@mac
def test_hidden_module_and_private_learner_layout(tmp_path):
    """The writable learner state is shared with the host. No other file beside it is granted."""
    source, state = tmp_path / "source", tmp_path / "state"
    source.mkdir()
    (source / "read").write_text("ok")
    (source / "scorer.py").write_text("gold")
    (tmp_path / "answers").write_text("private")
    box = Sandbox(binds=[Bind(source, "/w/method"), Bind(state, "/w/state", True)],
                  layout=(tmp_path, "/w"), hide=[source / "scorer.py"], framework=False, env_allow=[])
    try:
        root = Path(box.layout[1])
        assert box.outside(root / "method/read") == source / "read"
        assert box.relative(str(state / "out")) == "state/out"
        args, env = box.wrap([sys.executable, "-c", """
from pathlib import Path
import os
assert Path('method/read').read_text() == 'ok'
assert not os.path.exists('method/scorer.py')
assert not os.path.exists('answers')
Path('state/out').write_text('changed')
"""], chdir=tmp_path)
        subprocess.run(args, env=env, check=True, timeout=20)
        assert (state / "out").read_text() == "changed"
    finally:
        box.close()
    assert not root.exists()


@mac
def test_a_worker_uses_a_separately_confined_adapter_and_renderer(tmp_path):
    """The adapter cannot read a file granted to the acting agent or modify its own code."""
    from test_session_sandbox import adapter_copy
    path = make_sandboxed_task(tmp_path)
    (tmp_path / "agent" / "pipeline.py").write_text("""
import json, sys
from pathlib import Path
from hermit import Session
from hermit.hosts.inputs import render_exports
from hermit.task import RunOutput

def run(task, adapter):
    assert Path(task["path"]).read_text() == 'visible to the worker'
    assert not __import__('os').path.exists(task['older'])
    assert render_exports(adapter, sys.executable)['context']
    with Session(adapter) as session:
        assert session.sandboxed
        seen = json.loads(session.call("snoop", {"path":task["path"]})["text"])
        return RunOutput(output=seen)
""")
    public = tmp_path / "agent" / "public"
    public.write_text("visible to the worker")
    adapter = adapter_copy(tmp_path / "frozen")
    agent = SandboxedAgent(Config.load(path, []), "rollout", records=tmp_path / "records")
    older = public.parent / ".logs/previous"
    older.write_text("earlier call")
    try:
        out = agent({"path": str(public), "older": str(older)}, adapter)
        assert out.output["read"] == "ERR PermissionError" and out.output["write_adapter"] == "ERR PermissionError"
        for role in ("rollout", "adapter"):
            record = json.loads((tmp_path / f"records/{role}-1.json").read_text())
            assert record["probe"]["passed"] and not record["preferences_sync"]
    finally:
        agent.close()


@mac
def test_unsupported_limits_are_refused_even_under_best_effort():
    for options in ({"gpu": [0]}, {"limits": {"memory_mb": 10}}, {"sockets": {1234: "/tmp/example"}}):
        box = Sandbox(enforce="best_effort", **options)
        try:
            with pytest.raises(ValueError, match="Seatbelt cannot enforce"):
                box.wrap(["true"])
        finally:
            box.close()


@mac
def test_python_execution_uses_a_read_only_adapter_and_no_network(tmp_path):
    from hermit.runtime.python_sandbox import PythonSandbox
    root = tmp_path / "adapter"
    tool = root / "tool"
    tool.mkdir(parents=True)
    (tool / "run.py").write_text("""
def run(secret):
    import os
    assert not os.path.exists(secret)
    try:
        open('run.py', 'a')
    except PermissionError:
        return 'confined'
    raise AssertionError('writable code')
""")
    secret = tmp_path / "secret"
    secret.write_text("private")
    box = PythonSandbox(root)
    result = box.invoke("tool", {"secret": str(secret)})
    assert result["passed"] and json.loads(result["stdout"]) == "confined", result
    result = box.run_code("import os; result = os.path.exists(args['path'])", {"path": str(tool)})
    assert result["passed"] and json.loads(result["stdout"]) is False, result


@mac
def test_a_failed_isolation_probe_never_starts_the_command(tmp_path):
    """Simulate a bad grant of a path which Hermit's policy says the sandbox must never see."""
    secret, marker = tmp_path / "secret", tmp_path / "ran"
    secret.write_text("private")
    box = Sandbox(writable=[tmp_path], probe_absent=[secret], record_dir=tmp_path / "records")
    try:
        args, env = box.wrap(["touch", str(marker)], env={})
        result = subprocess.run(args, env=env, timeout=10)
        assert result.returncode == 97 and not marker.exists()
        record = json.loads(box.last_record.read_text())
        assert not record["enforced"] and not record["probe"]["passed"]
    finally:
        box.close()


@mac
def test_copy_from_a_learner_view_preserves_links_without_following_them(tmp_path):
    from hermit.sandbox import copy_command
    ws, dest = tmp_path / "learner", tmp_path / "snapshot"
    adapter = ws / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "ADAPTER.md").write_text("one rule")
    secret = tmp_path / "secret"
    secret.write_text("private")
    (adapter / "link").symlink_to(secret)
    box = Sandbox(binds=[Bind(adapter, "/w/adapter", True)], layout=(ws, "/w"), framework=False)
    try:
        args, env = box.wrap(copy_command(adapter, dest), writable=[dest])
        subprocess.run(args, env=env, check=True, timeout=10)
        assert (dest / "ADAPTER.md").read_text() == "one rule" and (dest / "link").is_symlink()
    finally:
        box.close()


@mac
def test_mac_worker_timeout_stops_a_child_in_its_process_group(tmp_path):
    from hermit.isolate import _run_worker

    work = tmp_path / "work"
    work.mkdir()
    tool = tmp_path / "tool.py"
    tool.write_text("""
def run():
    import subprocess, time
    subprocess.Popen(['sh', '-c', 'sleep 2; echo leaked > late'])
    open('started', 'w').close()
    time.sleep(10)
""")
    box = Sandbox(role="tool", env_allow=[])
    try:
        job = {"kind": "tool", "entrypoint": "tool.py:run", "base": str(tmp_path)}
        with pytest.raises(TimeoutError):
            _run_worker(box, job, work, home=work, readable=[tool], timeout=1.5)
        assert (work / "started").is_file()
        import time
        time.sleep(1.5)
        assert not (work / "late").exists()
    finally:
        box.close()


@mac
@pytest.mark.parametrize("overrides", [
    {}, {"CODEX_CA_CERTIFICATE": "/custom/codex.pem"}, {"SSL_CERT_FILE": "/custom/ssl.pem"},
    {"CODEX_CA_CERTIFICATE": "/custom/codex.pem", "SSL_CERT_FILE": "/custom/ssl.pem"},
])
def test_codex_ca_default_preserves_overrides_and_file_grants(tmp_path, monkeypatch, overrides):
    from hermit import seatbelt
    bundle = tmp_path / "cert.pem"
    bundle.touch()
    monkeypatch.setattr(seatbelt, "SYSTEM_CA", bundle)
    box = Sandbox(env_allow=[])
    try:
        args, env = box.wrap(["true"], env=overrides, codex_session=True)
        expected = overrides or {"CODEX_CA_CERTIFICATE": str(bundle)}
        assert {k: env[k] for k in ("CODEX_CA_CERTIFICATE", "SSL_CERT_FILE") if k in env} == expected
        assert "/custom/" not in Path(args[2]).read_text()
        _, other = box.wrap(["true"], env=overrides)
        assert "CODEX_CA_CERTIFICATE" not in other and "SSL_CERT_FILE" not in other
        bundle.unlink()
        _, missing = box.wrap(["true"], env={}, codex_session=True)
        assert "CODEX_CA_CERTIFICATE" not in missing
    finally:
        box.close()


@mac
@pytest.mark.integration
def test_codex_starts_a_real_thread_and_completes_a_local_turn(tmp_path, monkeypatch):
    """--version skips managed preferences. Exercise thread/start using only a loopback Responses API."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import shutil
    import threading

    if not shutil.which("codex"):
        pytest.skip("requires Codex CLI")
    monkeypatch.delenv("HERMIT_SMOKE_BASE_URL", raising=False)
    monkeypatch.delenv("HERMIT_SMOKE_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_CA_CERTIFICATE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    requests = []

    class Responses(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            message = {"id": "m1", "type": "message", "role": "assistant",
                       "content": [{"type": "output_text", "text": "A NEW TASK"}]}
            for event in [{"type": "response.created", "response": {"id": "r1"}},
                          {"type": "response.output_item.done", "item": message},
                          {"type": "response.completed", "response": {"id": "r1", "status": "completed"}}]:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as stub:
        config = Config.load(make_sandboxed_task(tmp_path), [
            "agent.name=codex", "agent.base=codex", "agent.model={ref: hermit_smoke/gpt-5.4}",
            "agent.codex={web_search: false, timeout_s: 15, retries: 1}",
            f"backends={{hermit_smoke: {{base_url: http://127.0.0.1:{stub.server_port}/v1, "
            "apis: [responses], key_required: false}}",
        ])
        agent = SandboxedAgent(config, "eval", records=tmp_path / "records")
        thread = threading.Thread(target=stub.serve_forever, daemon=True)
        thread.start()
        try:
            result = agent({"id": "t1", "prompt": "Uppercase a new task. Reply with only the answer."}, None)
        finally:
            agent.close()
            stub.shutdown()
            thread.join()
    assert requests == ["/v1/responses"]
    assert result.output == "A NEW TASK"
    record = json.loads((tmp_path / "records/eval-1.json").read_text())
    assert record["preferences_sync"] and record["enforced"] and record["probe"]["passed"]
    if Path("/private/etc/ssl/cert.pem").is_file():
        assert "CODEX_CA_CERTIFICATE" in record["environment"]
