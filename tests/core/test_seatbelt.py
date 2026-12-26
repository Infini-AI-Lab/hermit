"""Native process sandbox selection and macOS enforcement. Only local files, pipes and loopback sockets."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import termios
import threading
import time

import pytest
import yaml

from hermit.config import Config
from hermit.isolate import SandboxedAgent, SandboxedJudge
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
def test_unsupported_limits_are_refused_before_any_call_even_under_best_effort(tmp_path):
    """Refused per call instead, an eval would score every task 0."""
    for options in ({"gpu": [0]}, {"limits": {"memory_mb": 10}}):
        with pytest.raises(ValueError, match="Seatbelt .* cannot enforce"):
            Sandbox(enforce="best_effort", **options)
        Sandbox(enabled=False, **options)                       # nothing is confined, nothing is refused
    box = Sandbox(enforce="best_effort", sockets={1234: "/tmp/example"})
    with pytest.raises(ValueError, match="cannot remap"):
        box.wrap(["true"])
    config = Config.load(make_sandboxed_task(tmp_path), ["environment.resources={memory_mb: 4096}"])
    with pytest.raises(ValueError, match="cannot enforce a memory_mb limit"):
        SandboxedAgent(config, "eval", records=None)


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


@contextlib.contextmanager
def _model(command):
    """A loopback model on both dialects: it runs `command` in the session's shell once, then answers DONE. Yields
    (config overrides naming it, the paths asked, the prompts, the command's outputs)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    paths, prompts, outputs = [], [], []

    def responses(body):
        ran = [str(i["output"]) for i in body["input"] if i.get("type") == "function_call_output"]
        outputs.extend(ran)
        text = {"type": "output_text", "text": "DONE"}
        item = {"id": "m1", "type": "message", "role": "assistant", "content": [text]}
        if not ran:                                  # the shell tool this release offers (0.177: exec_command)
            offered = {tool.get("name") for tool in body["tools"]}
            name = next(n for n in ("exec_command", "shell_command", "shell") if n in offered)
            arguments = {"exec_command": {"cmd": command}, "shell_command": {"command": command},
                         "shell": {"command": ["bash", "-c", command]}}[name]
            item = {"id": "f1", "type": "function_call", "call_id": "c1", "name": name,
                    "arguments": json.dumps(arguments)}
        usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        return [{"type": "response.created", "response": {"id": "r1"}},
                {"type": "response.output_item.done", "item": item},
                {"type": "response.completed", "response": {"id": "r1", "status": "completed", "usage": usage}}]

    def messages(body):
        blocks = [b for m in body["messages"] if isinstance(m["content"], list) for b in m["content"]]
        ran = [str(b.get("content")) for b in blocks if b.get("type") == "tool_result"]
        outputs.extend(ran)
        if ran:
            block, stop = {"type": "text", "text": ""}, "end_turn"
            delta = {"type": "text_delta", "text": "DONE"}
        else:
            block, stop = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}, "tool_use"
            delta = {"type": "input_json_delta", "partial_json": json.dumps({"command": command})}
        return [{"type": "message_start", "message": {
                    "id": "m1", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                    "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
                {"type": "content_block_start", "index": 0, "content_block": block},
                {"type": "content_block_delta", "index": 0, "delta": delta},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                 "usage": {"output_tokens": 1}},
                {"type": "message_stop"}]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            paths.append(self.path)
            prompts.append(json.dumps(body))
            events = responses(body) if self.path.endswith("/responses") else messages(body)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in events:
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield [f"backends={{hermit_smoke: {{base_url: {url}/v1, messages_url: {url}, "
                   "apis: [responses, messages], key_required: false}}"], paths, prompts, outputs
        finally:
            server.shutdown()


def _cli(monkeypatch, name):
    if not shutil.which(name):
        pytest.skip(f"requires the {name} CLI")
    for variable in ("HERMIT_SMOKE_BASE_URL", "HERMIT_SMOKE_API_KEY", "CODEX_CA_CERTIFICATE", "SSL_CERT_FILE"):
        monkeypatch.delenv(variable, raising=False)


@mac
@pytest.mark.integration
@pytest.mark.parametrize("cli, asked", [("codex", "/v1/responses"), ("claude", "/v1/messages")])
def test_a_cli_agent_starts_and_runs_a_command_inside(tmp_path, monkeypatch, cli, asked):
    """--version skips what fails inside a sandbox: Codex's managed preferences at thread/start and its own command
    sandbox, a second Seatbelt profile; the directory Claude Code makes under /tmp whatever TMPDIR says."""
    _cli(monkeypatch, cli)
    with _model("cat > file <<END\nmade\nEND\ncat file") as (model, paths, _, outputs):
        agent = SandboxedAgent(Config.load(make_sandboxed_task(tmp_path), [
            f"agent.name={cli}", f"agent.base={cli}", "agent.model={ref: hermit_smoke/gpt-5.4}",
            f"agent.{cli}={{web_search: false, timeout_s: 40, retries: 1}}", *model]), "eval",
            records=tmp_path / "records")
        try:
            result = agent({"id": "t1", "prompt": "Uppercase a new task. Reply with only the answer."}, None)
        finally:
            agent.close()
    assert [path.partition("?")[0] for path in paths] == [asked] * 2
    assert "made" in outputs[0] and "sandbox_apply" not in outputs[0]
    assert result.output == "DONE"
    record = json.loads((tmp_path / "records/eval-1.json").read_text())
    assert record["enforced"] and record["probe"]["passed"]
    assert record["preferences_sync"] is (cli == "codex")
    if cli == "codex" and Path("/private/etc/ssl/cert.pem").is_file():
        assert "CODEX_CA_CERTIFICATE" in record["environment"]


@mac
@pytest.mark.integration
@pytest.mark.parametrize("cli", ["codex", "claude"])
def test_a_cli_learner_edits_the_adapter(tmp_path, monkeypatch, cli):
    """Its home lies under the workspace's links, its material behind one: a failed session ends its step, not the
    run, which then ends with the adapter it started from."""
    from hermit.trainer.trainer import Trainer
    _cli(monkeypatch, cli)
    look = "find . -type f | wc -l; find material/current/ -type f | wc -l"          # as the prompt says
    with _model(f"{look}; echo noted > output/report.md; cat >> adapter/ADAPTER.md <<END\nlearned\nEND") as (
            model, _, prompts, outputs):
        config = Config.load(make_sandboxed_task(tmp_path), [
            f"evolver.name={cli}", "evolver.params={model: hermit_smoke/gpt-5.4}", "trainer.epochs=1", *model])
        Trainer(config).train()
    steps = [json.loads(line) for line in (tmp_path / "runs/toy-run/steps.jsonl").read_text().splitlines()]
    assert steps and all(step["evolver"]["status"] == "done" for step in steps)
    assert "learned" in (tmp_path / "runs/toy-run/checkout/ADAPTER.md").read_text()
    above, inside = (int(n) for n in outputs[0].split("Output:")[-1].split()[:2])
    assert above == 0 < inside and "find material/current/" in prompts[0]


@mac
@pytest.mark.integration
@pytest.mark.parametrize("cli", ["codex", "claude"])
def test_a_text_session_starts_with_its_log_among_the_runs_records(tmp_path, monkeypatch, cli):
    """node reads the status of its own descriptors at its start, and aborts when the policy refuses one."""
    from hermit.agent.base.endpoint import cli_model
    from hermit.isolate import cli_sandbox
    _cli(monkeypatch, cli)
    with _model("true") as (model, *_):
        spec = Config.load(make_sandboxed_task(tmp_path), [
            f"llm={{cli: {cli}, model: hermit_smoke/gpt-5.4, web_search: false}}", *model]).data["llm"]
        box, _ = cli_sandbox(spec, records=tmp_path / "records")
        client = cli_model(spec, log_dir=tmp_path / "logs", sandbox=box)
        try:
            assert client.chat([{"role": "user", "content": "Say DONE."}])[0]["content"] == "DONE"
        finally:
            client.close()
            box.close()


@mac
def test_an_ancestor_grant_keeps_nested_agent_imports_assets_and_private_logs(tmp_path):
    path = make_sandboxed_task(tmp_path)
    folder = tmp_path / "agent" / "nested"
    folder.mkdir()
    (folder / "asset.txt").write_text("asset")
    (folder / "helper.py").write_text("message = 'helper'")
    (folder / "pipeline.py").write_text("""
from pathlib import Path
from hermit.task import RunOutput
from helper import message

def run(task, adapter):
    here = Path(__file__).parent
    log = here / '.logs' / 'data'
    log.write_text(message)
    return RunOutput(output=here.joinpath('asset.txt').read_text(), log=log)
""")
    agent = SandboxedAgent(Config.load(path, ["agent.name=agent/nested/pipeline.py:run"]), "eval", records=None)
    try:
        out = agent({"id": "nested"}, None)
        assert out.output == "asset" and out.log.read_text() == "helper"
        assert not (folder / ".logs/data").exists()
    finally:
        agent.close()


@mac
def test_mounts_expire_between_calls_without_deleting_replacements(tmp_path):
    from hermit.environment import Limits, Mount, Sandboxed

    work = tmp_path / "work"
    work.mkdir()
    box = Sandbox(env_allow=[])
    target = work / "docs"
    try:
        for name in ("first", "second"):
            data = tmp_path / name
            data.mkdir()
            (data / "value").write_text(name)
            session = Sandboxed(work, Limits(readable=[Mount(data, Path("docs"))]), sandbox=box)
            result = session.exec(["cat", "docs/value"])
            assert result.code == 0 and result.output == name
            assert not target.is_symlink()
        assert session.exec(["sleep", "5"], timeout=0.25).timed_out
        assert not target.is_symlink()
        assert session.exec(["sh", "-c", "unlink docs && echo mine > docs"]).code == 0
        assert target.read_text() == "mine\n"
        assert session.exec(["true"]).code != 0
        assert target.read_text() == "mine\n"
    finally:
        box.close()


@mac
def test_exec_at_the_learner_root_grants_only_the_declared_children(tmp_path):
    from hermit.environment import Sandboxed

    work = tmp_path / "learner"
    work.mkdir()
    (work / "private").write_text("secret")
    (work / "input").write_text("public")
    box = Sandbox(layout=(work, "/w"), binds=[Bind(work / "input", "/w/input"),
                                             Bind(work / "state", "/w/state", True)], env_allow=[])
    try:
        result = Sandboxed(work, sandbox=box).exec([sys.executable, "-c", """
from pathlib import Path
import os
assert Path('input').read_text() == 'public'
assert not os.path.exists(Path('state').resolve().parent / 'private')
assert not os.access('input', os.W_OK)
Path('state/out').write_text('ok')
"""])
        assert result.code == 0, result.output
        assert (work / "state/out").read_text() == "ok"
    finally:
        box.close()


@mac
def test_a_broken_adapter_is_scored_without_charging_for_a_model_call(tmp_path, monkeypatch):
    from hermit.isolate import _run_worker
    from test_session_sandbox import adapter_copy

    root = adapter_copy(tmp_path)
    (root / "tools.py").write_text("raise RuntimeError('broken module')")
    work = tmp_path / "work"
    work.mkdir()
    job = {"kind": "agent", "name": "answer", "base": str(tmp_path), "adapter": str(root),
           "params": {"model": {"base_url": "http://127.0.0.1:1", "model": "unused", "max_retries": 0}},
           "task": {"id": "broken", "prompt": "hello"}}
    box = Sandbox(env_allow=[])
    try:
        out = _run_worker(box, job, work, home=work, readable=[root], timeout=10)["output"]
        assert out["extra"]["adapter_failed"] == "adapter_failed"
        assert "broken module" in out["extra"]["exception_message"]
        assert out["cost_usd"] == out["tokens"] == out["api_speed"]["model_calls"] == 0
        # A genuine infrastructure failure detected by the host still propagates.
        monkeypatch.setattr("hermit.sandbox.sandbox_fault", lambda enforce, **kw: "profile failed to start")
        with pytest.raises(RuntimeError, match="staging_failed: profile failed to start"):
            _run_worker(box, job, work, home=work, readable=[root], timeout=10)
    finally:
        box.close()


@mac
def test_worker_timeout_cancels_in_flight_adapter_work(tmp_path):
    """A sibling tool has its own process and a much longer deadline than the worker."""
    import time
    from hermit.isolate import _run_worker
    from test_session_sandbox import adapter_copy

    root = adapter_copy(tmp_path)
    (root / "tools.py").write_text("""
import os, time
def count_words(text):
    if text == 'pid':
        return {'count':os.getpid()}
    time.sleep(6)
    return {'count':0}
def snoop(path):
    return {'text':path}
""")
    work = tmp_path / "work"
    work.mkdir()
    script = tmp_path / "slow.py"
    script.write_text("""
from pathlib import Path
from hermit import Session
def run(task, adapter):
    with Session(adapter) as session:
        Path('pid').write_text(str(session.call('count_words', {'text':'pid'})['count']))
        session.call('count_words', {'text':'wait'})
""")
    job = {"kind": "agent", "name": "slow.py:run", "base": str(tmp_path), "task": {}, "adapter": str(root)}
    box = Sandbox(env_allow=[])
    try:
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            _run_worker(box, job, work, home=work, readable=[script, root], timeout=3)
        assert time.monotonic() - start < 5
        with pytest.raises(ProcessLookupError):
            os.kill(int((work / "pid").read_text()), 0)
    finally:
        box.close()


@mac
def test_worker_shutdown_disconnects_an_idle_adapter_client(tmp_path):
    """An accepted socket with a partial next request must not hold server_close open."""
    import threading
    from hermit.adapter.sibling import serve

    with socket.socket(socket.AF_UNIX) as client:
        # Backstop for a regression that tries to join the idle handler forever.
        release = threading.Timer(5, lambda: client.shutdown(socket.SHUT_WR))
        try:
            with serve(tmp_path, None) as path:
                client.connect(path)
                client.settimeout(3)
                client.sendall(b'{"op":"probe"}\n{')
                assert json.loads(client.recv(4096)) == {"result": None}
                release.start()
            assert not release.finished.is_set()
            assert client.recv(1) == b""
        finally:
            release.cancel()
            if release.ident:
                release.join()


@mac
def test_worker_shutdown_stops_the_renderer_process(tmp_path, monkeypatch):
    """Stop a real render during adapter import, before its normal 60-second deadline."""
    import threading
    import time
    from hermit.adapter.sibling import serve, Client, ENDPOINT
    from test_session_sandbox import adapter_copy

    root = adapter_copy(tmp_path)
    (root / "tools.py").write_text("import time\ntime.sleep(6)\n")
    started = threading.Event()
    original = subprocess.Popen
    running = []

    def observe(cmd, *args, **kwargs):
        proc = original(cmd, *args, **kwargs)
        if "hermit.adapter.render_context" in cmd:
            running.append(proc)
            started.set()
        return proc

    monkeypatch.setattr(subprocess, "Popen", observe)
    with serve(root, None) as path:
        monkeypatch.setenv(ENDPOINT, path)
        client = Client()
        try:
            client.sock.sendall(b'{"op":"render"}\n')
            assert started.wait(5)
            stop = time.monotonic()
        finally:
            client.close()
    assert time.monotonic() - stop < 3
    assert running[0].poll() is not None


@mac
def test_closing_a_sandbox_reclaims_only_its_own_mounts(tmp_path):
    data, work = tmp_path / "data", tmp_path / "work"
    data.mkdir()
    work.mkdir()
    (work / "existing").symlink_to(data)
    box = Sandbox(env_allow=[])
    try:
        args, env = box.wrap(["true"], writable=[work], binds=[Bind(data, str(work / "docs"))])
        subprocess.run(args, env=env, check=True, timeout=5)
        assert (work / "docs").resolve() == data
    finally:
        box.close()
    assert not (work / "docs").is_symlink()
    assert (work / "existing").readlink() == data


@mac
def test_a_finished_render_does_not_leave_helpers_in_its_process_group(tmp_path, monkeypatch):
    """A helper with redirected stdio can outlive the renderer even when communicate() returned."""
    import socketserver
    import time
    from hermit.adapter.sibling import _Listener
    from hermit.sandbox import run_in_strict_sandbox

    script = """
import subprocess
with open('/dev/null', 'w') as out:
    child = subprocess.Popen(['/bin/sleep', '5'], stdin=subprocess.DEVNULL, stdout=out, stderr=out)
    print(child.pid)
"""
    # A short address, independent of pytest's temporary path length on macOS.
    monkeypatch.chdir(tmp_path)
    with _Listener("render.sock", socketserver.StreamRequestHandler) as listener:
        result = run_in_strict_sandbox([sys.executable, "-c", script], role="render", readable=[],
                                       enforce="required", timeout=10, watch=listener.watch)
        listener.stop_calls()
    assert result.returncode == 0, result.stderr
    pid = int(result.stdout)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(.02)
    pytest.fail("renderer helper survived its owner")


def _confined(tmp_path, code, *argv, box=None, **wrap):
    """Run Python code in a sandbox of its own; its output, or the failure it printed."""
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    box = box or Sandbox(env_allow=[])
    try:
        args, env = box.wrap([sys.executable, "-c", code, *map(str, argv)],
                             **{"writable": [work], "home": work, "chdir": work, **wrap})
        run = subprocess.run(args, env=env, capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr
        return run.stdout.strip()
    finally:
        box.close()


@mac
def test_a_confined_process_cannot_read_another_processes_environment(tmp_path):
    """The Trainer's environment holds the model keys. `(deny default)` leaves process-info* open, and
    sysctl(KERN_PROCARGS2) then returns the environment of every process of this user."""
    code = """
import ctypes, sys
libc = ctypes.CDLL(None)
size, buf = ctypes.c_size_t(1 << 20), ctypes.create_string_buffer(1 << 20)
rc = libc.sysctl((ctypes.c_int * 3)(1, 49, int(sys.argv[1])), 3, buf, ctypes.byref(size), None, 0)
print('read' if rc == 0 and b'planted-' + b'key' in buf.raw[:size.value] else 'denied')
"""
    host = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, env={"MODEL_KEY": "planted-key"})
    try:
        control = [sys.executable, "-c", code, str(host.pid)]
        assert subprocess.run(control, capture_output=True, text=True).stdout.strip() == "read"
        for network in ("no-network", "public"):
            box = Sandbox(env_allow=[], network=network)
            assert _confined(tmp_path, code, host.pid, box=box) == "denied"
    finally:
        host.kill()
        host.wait()


@mac
def test_a_public_network_reaches_addresses_but_no_unix_socket_of_the_host(tmp_path):
    """Docker's socket or the ssh agent's would be a way out of the sandbox, whatever the file rules say."""
    import tempfile

    with tempfile.TemporaryDirectory(dir="/private/tmp") as short, socket.socket(socket.AF_UNIX) as service, \
            socket.socket() as listener:
        service.bind(f"{short}/service.sock")
        service.listen()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        out = _confined(tmp_path, """
import socket, sys
socket.create_connection(('127.0.0.1', int(sys.argv[2])), 2).close()
own = socket.socket(socket.AF_UNIX)
own.bind('own.sock')
own.listen()
socket.socket(socket.AF_UNIX).connect('own.sock')
try:
    socket.socket(socket.AF_UNIX).connect(sys.argv[1])
    print('reached')
except PermissionError:
    print('denied')
""", f"{short}/service.sock", listener.getsockname()[1], box=Sandbox(env_allow=[], network="public"))
        assert out == "denied"


@mac
def test_multiprocessing_works_inside(tmp_path):
    out = _confined(tmp_path, """
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from multiprocessing import shared_memory
fork = multiprocessing.get_context('fork')
with fork.Pool(2) as pool:
    assert pool.map(abs, [-1, -2]) == [1, 2]
with ProcessPoolExecutor(1, mp_context=fork) as pool:
    assert list(pool.map(abs, [-3])) == [3]
with fork.Manager() as manager:
    assert list(manager.list([4])) == [4]
block = shared_memory.SharedMemory(create=True, size=8)
block.close()
block.unlink()
print('ok')
""")
    assert out == "ok"


@mac
def test_a_forwarded_service_answers_by_the_name_localhost(tmp_path):
    """A model server on this machine is configured as http://localhost:8000 as often as by its number."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert _confined(tmp_path, "import socket, sys; socket.create_connection(('localhost', int(sys.argv[1])), 5); "
                         "print('reached')", port, forward=[port]) == "reached"


@mac
def test_the_command_line_tools_run_inside(tmp_path):
    """/usr/bin/git, cc and python3 start the tool of the selected developer directory, Xcode's on some machines."""
    if not Path("/Library/Developer/CommandLineTools/usr/bin/git").is_file():
        pytest.skip("requires the Command Line Tools")
    assert _confined(tmp_path, """
import subprocess
print(subprocess.run(["/bin/sh", "-ec", "git init -q -b main repo && git -C repo status --short --branch; "
    "echo 'int main(void) { return 0; }' > a.c; cc a.c -o a && ./a && echo compiled; /usr/bin/python3 -c 'print(1)'"],
    capture_output=True, text=True))
""").endswith("returncode=0, stdout='## No commits yet on main\\ncompiled\\n1\\n', stderr='')")


@mac
@pytest.mark.parametrize("shell", ["zsh", "bash", "sh"])
def test_everyday_shell_lines_work_and_print_no_error(tmp_path, shell):
    """zsh, which Codex and Claude Code run their commands in, writes here-documents under /tmp whatever TMPDIR says;
    a command started by Python must not go on ignoring a closed pipe."""
    box = Sandbox(env_allow=[])
    try:
        lines = "cat <<END\nhere\nEND\n(yes; echo $? >&2) | head -1; sleep 0 & wait"
        args, env = box.wrap([f"/bin/{shell}", "-c", lines],
                             writable=[tmp_path], home=tmp_path, chdir=tmp_path)
        run = subprocess.run(args, env=env, capture_output=True, text=True, timeout=30)
        assert (run.returncode, run.stdout, run.stderr) == (0, "here\ny\n", "141\n")
    finally:
        box.close()


@mac
def test_a_grant_through_a_linked_directory_and_a_link_in_it_is_readable(tmp_path):
    """Homebrew's python: opt/python -> Cellar/<version>, whose bin/python is itself a link."""
    keg = tmp_path / "Cellar" / "1.0"
    (keg / "bin").mkdir(parents=True)
    (keg / "lib").mkdir()
    (keg / "lib" / "tool").write_text("tool")
    (keg / "bin" / "tool").symlink_to("../lib/tool")
    (tmp_path / "opt").symlink_to(keg)
    (keg / "lib" / "beside").write_text("not granted")
    tool = tmp_path / "opt" / "bin" / "tool"
    out = _confined(tmp_path, """
import os, sys
print(open(sys.argv[1]).read(), os.access(sys.argv[2], os.R_OK))
""", tool, keg / "lib" / "beside", readable=[tool])
    assert out.split() == ["tool", "False"]


def test_codex_leaves_its_own_command_sandbox_off_only_under_seatbelt(tmp_path, monkeypatch):
    from hermit.agent.base.interface import make

    def mode(**settings):
        command = make("codex", {"web_search": False, **settings}).command("prompt", tmp_path, tmp_path / "last")
        return command[command.index("-s") + 1]
    monkeypatch.delenv("HA_SEATBELT", raising=False)
    assert mode() == "workspace-write"
    monkeypatch.setenv("HA_SEATBELT", "1")
    assert mode() == "danger-full-access" and mode(codex_sandbox="read-only") == "read-only"


@mac
def test_a_worker_with_an_adapter_serves_tools_to_several_sessions_at_once(tmp_path):
    """mini-swe-agent, OpenCode and Hermes get an adapter's tools from a server the worker itself starts, one a session:
    a pipeline that runs two together needs two ports."""
    from hermit.isolate import _run_worker
    from test_session_sandbox import adapter_copy

    script = tmp_path / "serve.py"
    script.write_text("""
import json, socket, urllib.request
from hermit import Session
from hermit.agent.base.tool_server import ToolServer
from hermit.task import RunOutput

def run(task, adapter):
    with Session(adapter) as session, ToolServer(session.as_tools()) as one, ToolServer(session.as_tools()) as two:
        said = []
        for server in (one, two):
            request = urllib.request.Request(server.url + '/call/count_words', json.dumps({'text': 'a b'}).encode())
            said.append(json.loads(urllib.request.urlopen(request, timeout=10).read()))
    refused = 0
    for reach in (lambda: socket.create_connection(('127.0.0.1', task['port']), 2),
                  lambda: socket.socket().bind(('127.0.0.1', 0))):
        try:
            reach()
        except PermissionError:
            refused += 1
    return RunOutput(output=[said, refused])
""")
    root, work = adapter_copy(tmp_path), tmp_path / "work"
    work.mkdir()
    box = Sandbox(env_allow=[])
    try:
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            job = {"kind": "agent", "name": "serve.py:run", "base": str(tmp_path), "adapter": str(root),
                   "task": {"port": other.getsockname()[1]}}
            out = _run_worker(box, job, work, home=work, readable=[script, root], timeout=30)["output"]
        assert out["output"] == [[{"result": {"count": 2}}] * 2, 2]
    finally:
        box.close()


@mac
def test_adapter_tools_reach_the_loopback_services_the_run_declares(tmp_path, monkeypatch):
    """ReHarness's and OfficeQA's readers call an embedding relay their environment names (environment.env)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from hermit.isolate import _run_worker
    from test_session_sandbox import adapter_copy

    class Relay(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"embedded")

        def log_message(self, *args):
            pass

    root, work = adapter_copy(tmp_path), tmp_path / "work"
    work.mkdir()
    (root / "tools.py").write_text("""
import json, os, urllib.request
def count_words(text):
    return {'count': 0}
def snoop(path):
    said = urllib.request.urlopen(os.environ['EMBED_URL'], timeout=5).read().decode()
    return {'text': json.dumps([said, 'OTHER_URL' in os.environ, 'EMBED_KEY' in os.environ])}
""")
    script = tmp_path / "ask.py"
    script.write_text("""
import json
from hermit import Session
from hermit.task import RunOutput
def run(task, adapter):
    with Session(adapter) as session:
        return RunOutput(output=json.loads(session.call('snoop', {'path': ''})['text']))
""")
    box = Sandbox(env_allow=["EMBED_*"])
    with ThreadingHTTPServer(("127.0.0.1", 0), Relay) as relay:
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        monkeypatch.setenv("EMBED_URL", f"http://127.0.0.1:{relay.server_port}/")
        monkeypatch.setenv("OTHER_URL", "http://127.0.0.1:9/")       # not declared
        monkeypatch.setenv("EMBED_KEY", "secret")                    # declared, but no loopback address
        job = {"kind": "agent", "name": "ask.py:run", "base": str(tmp_path), "adapter": str(root), "task": {}}
        try:
            out = _run_worker(box, job, work, home=work, readable=[script, root], timeout=30)["output"]
        finally:
            box.close()
            relay.shutdown()
    assert out["output"] == ["embedded", False, False]


@mac
def test_a_writable_root_cannot_be_replaced_and_a_covered_file_stays_covered(tmp_path):
    """The host follows a link left in place of a root with its own rights: the Trainer committed what it led to."""
    hidden = tmp_path / "work/deep/hidden"
    hidden.parent.mkdir(parents=True)
    hidden.write_text("gold")
    own = tmp_path / "work/between/own"                             # a writable root in another
    own.mkdir(parents=True)
    out = _confined(tmp_path, """
import ctypes, os, sys
from pathlib import Path
work, tmp = os.getcwd(), os.environ["TMPDIR"]
swap = ctypes.CDLL(None, use_errno=True).renamex_np
Path("inside").mkdir(); Path(tmp, "other").mkdir()
for step in (lambda: os.rename(work, tmp + "/gone"), lambda: os.rename(tmp, work + "/gone"),
             lambda: os.rename("deep", "moved"), lambda: os.rename("between", "moved"),
             lambda: Path("deep/hidden").read_text()):
    try: step()
    except PermissionError: continue
    raise AssertionError("allowed")
assert swap(work.encode(), (tmp + "/other").encode(), 2) and ctypes.get_errno() == 1        # RENAME_SWAP
Path("deep/file").write_text("x")
os.rename("deep/file", "inside/file")                           # what lies in a root is free
os.remove("inside/file"); os.rmdir("inside")
print("held")
""", box=Sandbox(hide=[hidden], writable=[own], env_allow=[]))
    assert out == "held"


@mac
def test_a_directory_is_not_cloned_with_what_is_covered_in_it(tmp_path):
    """clonefile(2) of a directory copies all of it: a hidden scoring module was read under the clone's name."""
    shown = tmp_path / "Shown"
    (shown / "deep").mkdir(parents=True)
    (shown / "open").mkdir()
    (shown / "deep/hidden").write_text("gold")
    out = _confined(tmp_path, """
import ctypes, os, sys
shown, libc = sys.argv[1], ctypes.CDLL(None)
names = [shown, shown + "/deep", shown.replace("Shown", "sHOWN"), "/System/Volumes/Data" + shown]
print([libc.clonefile(n.encode(), str(i).encode(), 0) for i, n in enumerate([*names, shown + "/open"])], os.listdir())
""", shown, box=Sandbox(hide=[shown / "deep/hidden"], env_allow=[]), readable=[shown])
    assert out == "[-1, -1, -1, -1, 0] ['4']"


@mac
def test_the_certificate_service_reaches_no_host_the_run_does_not_allow(tmp_path):
    """trustd fetches the issuer a certificate names, from outside the sandbox."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_error(404)

        def log_message(self, *args):
            pass
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    other, model = (server.server_port for server in servers)

    (tmp_path / "work").mkdir()
    (tmp_path / "ext").write_text(f"authorityInfoAccess=caIssuers;URI:http://127.0.0.1:{other}/issuer.cer\n")
    try:
        for args in ("req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -subj /CN=ca",
                     "req -new -newkey rsa:2048 -nodes -keyout key -out csr -subj /CN=probe.example",
                     "x509 -req -in csr -CA ca.pem -CAkey ca.key -CAcreateserial -extfile ext -out pem",
                     "x509 -in pem -outform DER -out work/der"):
            subprocess.run(["/usr/bin/openssl", *args.split()], cwd=tmp_path, check=True, capture_output=True)
        out = _confined(tmp_path, """
import ctypes
frameworks = "/System/Library/Frameworks/%s.framework/%s"
cf, sec = (ctypes.CDLL(frameworks % (n, n)) for n in ("CoreFoundation", "Security"))
P, new = ctypes.c_void_p, ctypes.c_void_p()
for f in (cf.CFDataCreate, sec.SecCertificateCreateWithData, sec.SecPolicyCreateBasicX509): f.restype = P
cf.CFDataCreate.argtypes = [P, ctypes.c_char_p, ctypes.c_long]
sec.SecCertificateCreateWithData.argtypes = [P, P]
sec.SecTrustCreateWithCertificates.argtypes = [P, P, P]
sec.SecTrustSetNetworkFetchAllowed.argtypes = [P, ctypes.c_bool]
sec.SecTrustEvaluateWithError.argtypes = [P, P]
der = open("der", "rb").read()
certificate = sec.SecCertificateCreateWithData(None, cf.CFDataCreate(None, der, len(der)))
policy = sec.SecPolicyCreateBasicX509()
assert certificate and not sec.SecTrustCreateWithCertificates(certificate, policy, ctypes.byref(new))
sec.SecTrustSetNetworkFetchAllowed(new, True)
sec.SecTrustEvaluateWithError(new, None)
print("evaluated")
""", forward=[model])
        assert out == "evaluated" and not seen
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


@mac
@pytest.mark.parametrize("to_group, sig", [(True, signal.SIGINT), (False, signal.SIGKILL), (True, signal.SIGKILL)])
def test_a_worker_ends_with_the_process_that_launched_it(tmp_path, to_group, sig):
    """Ctrl-C in a terminal reaches the Trainer's process group; a kill, the Trainer alone or that group. A worker's CLI
    runs in a session of its own, out of reach of both, and would go on calling the model."""
    (make_sandboxed_task(tmp_path).parent / "agent/pipeline.py").write_text("""
import os, subprocess, time

def run(task, adapter):
    beat = "i=0; while [ $i -lt 300 ]; do echo >> $HOME/%s; sleep .05; i=$((i+1)); done"
    subprocess.Popen(["/bin/sh", "-c", beat % "cli.beat"], start_new_session=True)
    subprocess.run(["/bin/sh", "-c", beat % "beat"])
""")
    launcher = subprocess.Popen([sys.executable, "-c", """
import signal, sys, tempfile
from pathlib import Path
from hermit.config import Config
from hermit.isolate import SandboxedAgent
signal.signal(signal.SIGINT, signal.default_int_handler)
mkdtemp = tempfile.mkdtemp
def told(*args, **kwargs):
    print(path := mkdtemp(*args, **kwargs), flush=True)
    return path
tempfile.mkdtemp = told
SandboxedAgent(Config.load(Path(sys.argv[1]), []), "rollout", records=None)({"id": "t"}, None)
""", str(tmp_path / "run.yaml")], start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        for _ in range(200):
            if len(beats := list(tmp_path.glob(".logs/rollout/*/home/*beat"))) == 2:
                break
            time.sleep(0.05)
        (os.killpg if to_group else os.kill)(launcher.pid, sig)
        launcher.wait(5)
        assert len(beats) == 2
        for _ in range(10):                                     # of the 15 s and more they would go on for
            sizes = [beat.stat().st_size for beat in beats]
            time.sleep(0.5)
            if [beat.stat().st_size for beat in beats] == sizes:
                return
        raise AssertionError("still running")
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(launcher.pid, signal.SIGKILL)
        for left in launcher.communicate()[0].splitlines():     # a killed process removes no temporary directory
            shutil.rmtree(left, ignore_errors=True)


@mac
def test_a_command_reads_the_terminal_it_was_started_in_and_ends_with_ctrl_c(tmp_path):
    """As `python -m hermit.sandbox SPEC -- COMMAND` in a shell. A background process group stops at its first read."""
    box = Sandbox(env_allow=[])
    host, terminal = os.openpty()
    settings = termios.tcgetattr(terminal)
    settings[3] &= ~termios.ECHO                                # nobody reads it, and an exit would wait for that
    termios.tcsetattr(terminal, termios.TCSANOW, settings)
    try:
        args, env = box.wrap([sys.executable, "-c", """
import os, subprocess, sys, time
print("got", input(), flush=True)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"], start_new_session=True)
print(os.getpid(), child.pid, flush=True)
time.sleep(15)
"""], writable=[tmp_path], home=tmp_path, chdir=tmp_path)
        shell = """
import fcntl, json, signal, subprocess, sys, termios
signal.signal(signal.SIGINT, signal.default_int_handler)
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
subprocess.run(json.loads(sys.argv[1]))
"""
        with subprocess.Popen([sys.executable, "-c", shell, json.dumps(args)], env=env, start_new_session=True,
                              stdin=terminal, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as run:
            stop = threading.Timer(10, os.killpg, (run.pid, signal.SIGKILL))
            stop.start()
            os.write(host, b"hello\n")
            assert run.stdout.readline() == "got hello\n"
            pids = run.stdout.readline().split()
            assert len(pids) == 2
            os.write(host, b"\x03")
            run.wait(5)
            stop.cancel()
        for _ in range(60):
            if subprocess.run(["/bin/ps", "-p", ",".join(pids)], capture_output=True).returncode:
                return
            time.sleep(0.05)
        raise AssertionError("still running")
    finally:
        os.close(host)
        os.close(terminal)
        box.close()


@mac
def test_only_what_started_since_a_short_command_is_looked_for_at_its_end(monkeypatch):
    """Every number a process can have took 30 ms after each command: with some 60 commands a second those watchers
    piled up by the hundred and took the whole machine."""
    from hermit import sandbox_relay
    first, second = (subprocess.Popen(["/usr/bin/true"]) for _ in range(2))
    first.wait(), second.wait()
    numbers = sandbox_relay._numbers(first.pid, recent=True)
    assert {first.pid, second.pid} <= set(numbers) and len(numbers) < sandbox_relay.PIDS / 4
    every = set(range(2, sandbox_relay.PIDS))
    assert set(sandbox_relay._numbers(first.pid, recent=False)) == every

    def refused():
        raise BlockingIOError
    monkeypatch.setattr(sandbox_relay.os, "fork", refused)              # the user has as many processes as allowed
    assert set(sandbox_relay._numbers(first.pid, recent=True)) == every


@mac
def test_what_a_command_leaves_running_ends_with_it_and_nothing_else_does(tmp_path):
    box, others = Sandbox(env_allow=[]), []
    sleeper = [sys.executable, "-c", "import time; print('up', flush=True); time.sleep(15)"]
    try:
        args, env = box.wrap(sleeper, writable=[tmp_path], home=tmp_path, chdir=tmp_path)     # the same box's next call
        others = [subprocess.Popen(args, env=env, stdout=subprocess.PIPE),
                  subprocess.Popen(sleeper, stdout=subprocess.PIPE)]
        assert [other.stdout.readline() for other in others] == [b"up\n"] * 2
        args, env = box.wrap([sys.executable, "-c", """
import subprocess, sys
for own in (False, True):
    print(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"], stdout=subprocess.DEVNULL,
                           start_new_session=own).pid)
"""], writable=[tmp_path], home=tmp_path, chdir=tmp_path)
        left = subprocess.run(args, env=env, capture_output=True, text=True, check=True).stdout.split()
        assert len(left) == 2
        for _ in range(60):
            if subprocess.run(["/bin/ps", "-p", ",".join(left)], capture_output=True).returncode:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("still running")
        time.sleep(0.3)
        assert [other.poll() for other in others] == [None, None]
    finally:
        for other in others:
            other.kill()
            other.wait()
            other.stdout.close()
        box.close()


@mac
def test_a_stopped_session_has_the_time_to_write_what_it_has(tmp_path):
    """A CLI's timeout sends its group SIGTERM, and SIGKILL 15 s later."""
    box = Sandbox(env_allow=[])
    try:
        args, env = box.wrap([sys.executable, "-c", """
import signal, sys, time
def save(*_):
    time.sleep(.3)
    print("saved", flush=True)
    sys.exit(3)
signal.signal(signal.SIGTERM, save)
print("up", flush=True)
time.sleep(15)
"""], writable=[tmp_path], home=tmp_path, chdir=tmp_path)
        with subprocess.Popen(args, env=env, stdout=subprocess.PIPE, text=True, start_new_session=True) as run:
            assert run.stdout.readline() == "up\n"
            os.killpg(run.pid, signal.SIGTERM)
            assert (run.stdout.read(), run.wait(10)) == ("saved\n", 3)
    finally:
        box.close()


@mac
@pytest.mark.parametrize("grant, mode, folder", [
    ("read", "shared", "."), ("read", "separate", "."), ("write", "shared", "."),
    ("read", "shared", "{}/link"), ("read", "shared", "{}/project/../project"),
    ("write", "shared", "{}/link/../project")])
def test_a_grant_of_the_agents_folder_keeps_this_calls_logs_and_no_others(tmp_path, grant, mode, folder):
    """The agent file beside the config: the call's own directory lies in the .logs it may not read or replace. Its
    judge reads the call's log."""
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "link").symlink_to(project)
    config = make_sandboxed_task(project)
    (project / "beside.py").touch()
    (project / "pipeline.py").write_text("""
import os
from pathlib import Path
import beside
from hermit.task import RunOutput

def run(task, adapter):
    log, role = Path(__file__).parent / ".logs/log", Path(task["earlier"]).parents[1]
    log.write_text("this call")
    try:
        os.rename(role, role.with_name("moved"))
    except PermissionError:
        return RunOutput(output=os.path.exists(task["earlier"]), log=log)
""")
    moved = {"data.tasks": "tasks.jsonl", "data.train": "train.txt", "data.val": "val.txt", "data.test": "test.txt",
             "judge.path": "judge.py"}                          # a grant may not cover them
    for name in moved.values():
        (project / name).rename(tmp_path / name)
    (tmp_path / "judge.py").write_text("""
from pathlib import Path

def judge(task, out):
    return {"score": float(Path(out.log).read_text() == "this call")}
""")
    config = Config.load(config, [
        "agent.name=pipeline.py:run", f"environment.{grant}=['{folder.format(tmp_path)}']",
        f"trainer.output_dir={tmp_path / 'runs'}",
        "judge.name=judge", f"judge.mode={mode}", *(["judge.collect=['logs']"] if mode == "separate" else []),
        *(f"{key}={tmp_path / name}" for key, name in moved.items())])
    agent = SandboxedAgent(config, "eval", records=None)
    judge = SandboxedJudge(config, agent)
    try:
        earlier = agent.work_root / "earlier/log"
        earlier.parent.mkdir(parents=True)
        earlier.write_text("another call")
        task = {"id": "t", "earlier": str(earlier)}
        out = agent(task, None)
        assert out.output is False and out.log.read_text() == "this call"
        assert judge(task, out)["score"] == 1.0
    finally:
        agent.close()


@mac
@pytest.mark.parametrize("option", [
    "trainer.output_dir={}/project/../runs", "trainer.output_dir={}/entry/../runs", "trainer.output_dir={}/runs-link",
    "environment.write=['{}/project/../data']", "environment.write=['{}/entry/../data']",
    "environment.write=['{}/data-link']", "environment.write=['{}/twice']"])
def test_an_absolute_path_with_dots_or_links_in_it_is_usable(tmp_path, option):
    """`trainer.output_dir=$PWD/../runs`: every rollout failed, and the run ended with the adapter it started from."""
    from hermit.trainer.trainer import Trainer
    disk, project = tmp_path / "disk", tmp_path / "project"
    for folder in (project, tmp_path / "data", *(disk / name for name in ("project", "data", "runs"))):
        folder.mkdir(parents=True)
    for name, target in (("entry", "disk/project"), ("data-link", "disk/data"), ("runs-link", "disk/runs"),
                         ("volume", "disk"), ("twice", "volume/data")):
        (tmp_path / name).symlink_to(tmp_path / target)
    key, _, value = option.format(tmp_path).partition("=")
    given = yaml.safe_load(value)
    overrides = {"trainer.output_dir": str(tmp_path / "runs"), "trainer.epochs": 1, key: given}
    config = Config.load(make_sandboxed_task(project), [f"{k}={v}" for k, v in overrides.items()])
    if key == "environment.write":
        pipeline = project / "agent/pipeline.py"
        pipeline.write_text(pipeline.read_text().replace(
            "    return", f"    (Path({given[0]!r}) / task['id']).write_text(answer)\n    return"))
    Trainer(config, log=lambda *_: None).train()
    learned = Path(overrides["trainer.output_dir"]) / "toy-run/learning_material/step_0002/summary.json"
    assert json.loads(learned.read_text())["mean_score"] == 1.0
    if key == "environment.write":
        assert len(os.listdir(given[0])) == 6


@mac
def test_a_grant_in_a_writable_directory_cannot_be_replaced_from_inside(tmp_path):
    """Each call resolves the grants again: the next one would be granted what the link left there leads to."""
    work = tmp_path / "work"
    for folder in (tmp_path / "disk/data", work / "read"):
        folder.mkdir(parents=True)
    (work / "read.txt").write_text("before")
    (work / "volume").symlink_to(tmp_path / "disk")
    (work / "write").symlink_to("volume/data")                        # through a second link
    names = ["read", "read.txt", "volume", "write"]
    box = Sandbox(env_allow=[], readable=[work / "read", work / "read.txt"], writable=[work / "write"])
    assert _confined(tmp_path, """
import os, sys
for name in sys.argv[1:]:
    for change in (os.unlink, os.rmdir, lambda name: os.rename(name, name + "2")):
        try:
            change(name)
        except (PermissionError, NotADirectoryError):
            continue
        print(name, "replaced")
open("write/new", "w").close()
open("read/new", "w").close()
open("read.txt", "w").write("after")
""", *names, box=box) == ""
    assert (tmp_path / "disk/data/new").exists() and (work / "read.txt").read_text() == "after"


@mac
def test_a_writable_directory_is_no_link_but_the_users(tmp_path):
    root = tmp_path / "root"
    root.symlink_to(tmp_path / "disk")
    for path in (root, root / "out"):
        with pytest.raises(ValueError, match="does not exist"):        # a disk that is not there
            Sandbox(env_allow=[], writable=[path])
    root.unlink()
    root.mkdir()
    (tmp_path / "disk").mkdir()
    box = Sandbox(env_allow=[], writable=[root])
    root.rmdir()
    root.symlink_to(tmp_path / "disk")
    for later in (box.view(writable=[root]), box):                     # a method's, made after a session
        with pytest.raises(ValueError, match="symbolic link"):
            _confined(tmp_path, "", box=later)


@mac
def test_a_writable_path_given_through_links_is_usable_by_that_name(tmp_path):
    real = tmp_path / "real"
    (real / "work").mkdir(parents=True)
    (tmp_path / "one").symlink_to(real)
    (tmp_path / "two").symlink_to(tmp_path / "one")
    for name in ("one", "two"):
        work = tmp_path / name / "work"
        assert _confined(tmp_path, "import sys; open(sys.argv[1] + '/out', 'w'); print('ok')", work,
                         writable=[work], home=work, chdir=work) == "ok"


@mac
def test_the_shells_own_descriptors_open_by_name(tmp_path):
    assert _confined(tmp_path, """
import subprocess
print(subprocess.run(["/bin/bash", "-c", "echo a >/dev/stdout; echo b >/dev/stderr; cat <(echo c)"],
                     capture_output=True, text=True))
""").endswith("stdout='a\\nc\\n', stderr='b\\n')")


@mac
def test_a_program_in_usr_local_is_granted_without_its_neighbours(tmp_path, monkeypatch):
    """node's installer puts node there, npm its links; the profile shows none of /usr/local as the system's."""
    from hermit import sandbox
    program = Path("/usr/local/bin/tool")
    monkeypatch.setattr(sandbox.shutil, "which", lambda name, **_: str(program))
    assert sandbox.program_paths("tool") == [program]
    monkeypatch.setattr(sandbox.shutil, "which", lambda name, **_: "/usr/bin/tool")
    assert sandbox.program_paths("tool") == []


@mac
def test_a_command_may_read_the_status_of_an_output_file_it_cannot_open(tmp_path):
    (tmp_path / "work").mkdir()
    log = tmp_path / "log"
    box = Sandbox(env_allow=[])
    try:
        with open(log, "w") as out:
            args, env = box.wrap([sys.executable, "-c", """
import os, sys
assert os.fstat(1).st_ino == os.stat(sys.argv[1]).st_ino
try: open(sys.argv[1])
except PermissionError: print("status only")
""", str(log)], env={}, chdir=tmp_path / "work", writable=[tmp_path / "work"], outputs=[log])
            subprocess.run(args, env=env, stdout=out, check=True, timeout=20)
        assert log.read_text() == "status only\n"
    finally:
        box.close()
