"""Freehand 0.1.3 through the acting agent, its real bash runtime and a loopback chat server.
A temporary directory stands in for the Harbor task filesystem and receives the same credential descriptor.
"""
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from threading import Thread
import time
from types import SimpleNamespace

import pytest

from hermit.agent.acting.agent import load_agent
from hermit.agent.base.interface import LoginFailed, make
from hermit.agent.base.trajectory import FREEHAND_STREAM, log_steps
from hermit.agent.model.usage import Ledger
from hermit.config import Config
from hermit.environment.base import ExecResult, Unsupported


class TaskEnvironment:
    isolation = "remote"
    instruction = "Write the requested marker."

    def __init__(self, tmp_path):
        self.workspace = tmp_path / "work"
        self.workspace.mkdir()
        self.session = tmp_path / "session"

    def upload(self, source, target):
        shutil.copytree(source, self.session)
        self.target = target

    def exec(self, command, *, env=None, stream=None, by_fd=None, track_bash_groups=False):
        if command == ["id", "-un"]:
            return ExecResult(0, "test-user\n")
        assert command == ["python3", "-I", self.target + "/run.py"]
        assert stream == FREEHAND_STREAM and track_bash_groups
        assert env["FREEHAND_SESSION"] == self.target
        (secret_name, descriptor_name), = by_fd.items()
        read_fd, write_fd = os.pipe()
        with os.fdopen(write_fd, "w") as writer:
            writer.write(env[secret_name] + "\n")
        with os.fdopen(read_fd) as descriptor:
            child = {"PATH": os.defpath, "HOME": str(self.workspace.parent), "FREEHAND_SESSION": str(self.session),
                     descriptor_name: str(descriptor.fileno())}
            run = subprocess.run([sys.executable, "-I", str(self.session / "run.py")], cwd=self.workspace, env=child,
                                 pass_fds=(descriptor.fileno(),), capture_output=True, text=True, timeout=20)
        return ExecResult(run.returncode, run.stdout + run.stderr)


@contextmanager
def endpoint(replies):
    """A loopback-only chat-completions endpoint with a fixed sequence of provider outcomes."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get("Authorization"), body))
            status, data = replies[len(received) - 1]
            response = data if isinstance(data, bytes) else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", received
        finally:
            server.shutdown()
            thread.join()


def agent_at(url, tmp_path, **settings):
    model = {"base_url": url, "model": "accounts/fireworks/models/deepseek-v4p1-flash",
             "api_key_env": "FREEHAND_TEST_KEY", "extra_body": {"reasoning_effort": "high"},
             "price": {"input": 1, "cached_input": 0.5, "output": 3}}
    return load_agent("freehand", {"model": model, **settings}, tmp_path)


@pytest.mark.parametrize("custom_workdir", [False, True], ids=["task-workspace", "benchmark-workdir"])
def test_a_freehand_turn_runs_bash_in_the_task_and_records_the_bound_models_usage(tmp_path, monkeypatch, custom_workdir):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "unit-secret-value")
    task = TaskEnvironment(tmp_path)
    workdir = task.workspace / "benchmark" if custom_workdir else task.workspace
    settings = {"workdir": str(workdir)} if custom_workdir else {}
    command = 'test -z "$FREEHAND_TEST_KEY$FREEHAND_MODEL_KEY$HERMIT_FREEHAND_KEY_FD" && echo private-env-ok | tee marker'
    tool = {"id": "call1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command})}}
    final = "Marker\u2028written."
    turns = [("tool_calls", {"role": "assistant", "content": "", "tool_calls": [tool]}),
             ("stop", {"role": "assistant", "content": final})]
    replies = [(200, {"choices": [{"finish_reason": reason, "message": message}],
                      "usage": {"prompt_tokens": 12, "prompt_tokens_details": {"cached_tokens": 4},
                                "completion_tokens": 3}}) for reason, message in turns]
    with endpoint(replies) as (url, requests):
        agent = agent_at(url, tmp_path, **settings)
        out = agent.run({}, None, task)
    assert len(requests) == 2
    path, auth, first = requests[0]
    assert (path, auth) == ("/v1/chat/completions", "Bearer unit-secret-value")
    assert first["model"] == agent.params["model"]["model"] and first["reasoning_effort"] == "high"
    assert not first.get("stream") and "prompt_cache_key" not in first
    assert [tool["function"]["name"] for tool in first["tools"]] == ["bash"]
    assert str(task.session / "transcript.json") in first["messages"][0]["content"]
    assert task.instruction in str(first["messages"][1]["content"])
    assert f"cwd: {workdir} " in str(first["messages"][1]["content"])
    assert (workdir / "marker").read_text() == "private-env-ok\n"
    assert out.output == {"answer": final}
    assert out.extra["finish_reason"] == "done" and out.api_speed["model_calls"] == 2
    assert out.tokens == 30 and out.cost_usd == pytest.approx(38 / 1_000_000)
    steps = log_steps(out.log)
    assert any(s.command == command and "private-env-ok" in s.output for s in steps)
    assert steps[-1].text == final
    assert len(agent.usage_of(out.log)) == 2
    assert "unit-secret-value" not in (out.log / FREEHAND_STREAM).read_text()
    # The prefix Harbor retains if it ends the phase after request two started and before the provider answered.
    lines = (out.log / FREEHAND_STREAM).read_text().splitlines()
    last_start = max(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "request_started")
    (tmp_path / FREEHAND_STREAM).write_text("\n".join(lines[:last_start + 1]) + "\n")
    interrupted = Ledger().add(agent.usage_of(tmp_path))
    assert interrupted.calls() == 2 and interrupted.cost() is None and interrupted.tokens() == 15


@pytest.mark.parametrize(("status", "code", "outcome"), [
    (401, "invalid_api_key", "halt"), (404, "model_not_found", "model_rejected"),
    (429, "billing_hard_limit_reached", "halt"), (400, "content_policy_violation", "session_failed"),
    (429, "quota_exceeded", "halt"), (429, "usage_limit_reached", "halt"),
    (403, "content_policy_violation", "session_failed"), (503, "overloaded", "model_provider_failed"),
    (429, "subscription_sharing_usage_limit_exceeded", "halt"),
])
def test_a_provider_rejection_is_classified_by_its_cause(tmp_path, monkeypatch, status, code, outcome):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    task = TaskEnvironment(tmp_path)
    with endpoint([(status, {"error": {"message": "rejected", "code": code}})]) as (url, requests):
        agent = agent_at(url, tmp_path, request_max_retries=0, stream_max_retries=0)
        if outcome == "halt":
            with pytest.raises(LoginFailed):
                agent.run({}, None, task)
        else:
            out = agent.run({}, None, task)
            if outcome == "session_failed":
                assert out.extra.get("session_failed") and "infra" not in out.extra
            else:
                assert out.extra["infra"] == outcome
                assert bool(out.extra.get("infra_final")) == (outcome == "model_rejected")
    assert len(requests) == 1


def marker_rollout(agent, env):
    from hermit.task import Task
    from hermit.trainer.rollout import environment_rollout

    task = Task(id="marker", public={"id": "marker", "harbor_task": "marker"})
    owner = SimpleNamespace(infra_retries=0, infra_wait_s=0, busy_retries=0, task_dir=lambda task: env.workspace,
                            session=lambda *args: nullcontext(env))
    return environment_rollout(task, task.given(), None, agent.run, owner, time.time())


@pytest.mark.parametrize(("status", "code", "marker"), [
    (503, "overloaded", "correct"), (404, "model_not_found", "wrong"), (401, "invalid_api_key", "correct"),
    (402, "insufficient_quota", "wrong"), (429, "usage_limit_reached", "correct"),
    (429, "subscription_sharing_usage_limit_exceeded", "wrong"),
])
def test_a_later_provider_error_verifies_the_work_and_keeps_its_usage(tmp_path, monkeypatch, status, code, marker):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")

    class MarkerEnvironment(TaskEnvironment):
        def verify(self, *, agent_logs):
            reward = float((self.workspace / "marker").read_text() == "correct")
            return {"status": "ok", "reward": reward, "rewards": {"reward": reward}, "passed": bool(reward)}

    tool = {"id": "c1", "type": "function",
            "function": {"name": "bash", "arguments": json.dumps({"command": f"printf {marker} > marker"})}}
    first = {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [tool]}}],
             "usage": {"prompt_tokens": 12, "prompt_tokens_details": {"cached_tokens": 4}, "completion_tokens": 3}}
    with endpoint([(200, first), (status, {"error": {"code": code, "message": "rejected"}})]) as (url, requests):
        agent = agent_at(url, tmp_path, retry_budget_s=0, request_max_retries=0, stream_max_retries=0)
        out = marker_rollout(agent, MarkerEnvironment(tmp_path))

    assert len(requests) == 2 and "unscored" not in out.extra
    assert out.extra["verified"]["reward"] == float(marker == "correct")
    expected_finish = "stopped_usage_limit" if code == "subscription_sharing_usage_limit_exceeded" else "error"
    assert out.extra["finish_reason"] == expected_finish
    assert out.extra["status"] == "agent_error" and out.tokens == 15
    if status == 503:
        assert out.api_speed["model_calls"] == 2 and out.cost_usd is None
    else:
        assert out.api_speed["model_calls"] == 1 and out.cost_usd == pytest.approx(19 / 1_000_000)
    known = agent.usage_of(out.log)[0]
    assert (known.input_tokens, known.cached_input_tokens, known.output_tokens) == (12, 4, 3)


def test_freehand_requires_the_tasks_own_environment(tmp_path):
    with pytest.raises(Unsupported):
        make("freehand").run("hello", environment=tmp_path)


@pytest.mark.parametrize("progress", ["startup", "request_started", "model_call", "tool_end"])
def test_an_exit_without_a_finish_event_verifies_a_started_session(tmp_path, monkeypatch, progress):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "unit-secret-value")
    events = {"startup": [], "request_started": [{"kind": "request_started", "request": 1}],
              "model_call": [{"kind": "model_call", "request": 1, "input_tokens": 12, "cached_tokens": 0,
                              "output_tokens": 3}], "tool_end": [{"kind": "tool_end", "name": "bash"}]}

    class ExitedEnvironment(TaskEnvironment):
        verified = False

        def exec(self, command, **kwargs):
            if not kwargs.get("stream"):
                return super().exec(command, **kwargs)
            return ExecResult(143, "".join(json.dumps(event) + "\n" for event in events[progress]))

        def verify(self, *, agent_logs):
            self.verified = True
            return {"status": "ok", "reward": 1.0, "rewards": {"reward": 1.0}, "passed": True}

    env = ExitedEnvironment(tmp_path)
    agent = agent_at("http://127.0.0.1:1/v1", tmp_path)
    out = marker_rollout(agent, env)
    if progress in ("model_call", "tool_end"):
        assert env.verified and out.extra["verified"]["reward"] == 1.0
        assert out.extra["status"] == "agent_error" and "unscored" not in out.extra
    else:
        assert not env.verified and out.extra["unscored"] == "session_failed"


def test_freehand_rejects_a_relative_bash_workdir_before_launch(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "unit-secret-value")
    agent = agent_at("http://127.0.0.1:1", tmp_path, workdir="relative")
    with pytest.raises(ValueError, match="absolute path in the task container"):
        agent.run({}, None, TaskEnvironment(tmp_path))


def test_an_unreadable_success_followed_by_a_retry_keeps_the_first_calls_cost_unknown(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    reply = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Done."}}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
    with endpoint([(200, b"{"), (200, reply)]) as (url, requests):
        out = agent_at(url, tmp_path).run({}, None, TaskEnvironment(tmp_path))
    assert len(requests) == out.api_speed["model_calls"] == 2
    assert out.output == {"answer": "Done."} and out.tokens == 12 and out.cost_usd is None


def test_a_refused_connection_before_delivery_records_zero_model_calls_and_cost(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    # Reserving a port without listening makes connect fail before an HTTP request can be delivered.
    with socket.socket() as port:
        port.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{port.getsockname()[1]}/v1"
        out = agent_at(url, tmp_path, retry_budget_s=0, request_max_retries=0,
                       stream_max_retries=0).run({}, None, TaskEnvironment(tmp_path))
    assert out.extra["infra"] == "model_provider_failed"
    assert out.api_speed["model_calls"] == out.tokens == 0 and out.cost_usd == 0.0


@pytest.mark.parametrize("retained", ["file", "absent", "link"])
def test_a_client_timeout_recovers_only_the_regular_live_stream(tmp_path, monkeypatch, retained):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    live = tmp_path / FREEHAND_STREAM
    prefix = [{"kind": "request_started", "request": 1},
              {"kind": "model_call", "request": 1, "input_tokens": 12, "cached_tokens": 4, "output_tokens": 3},
              {"kind": "request_started", "request": 2}]
    data = "".join(json.dumps(event) + "\n" for event in prefix)
    if retained == "file":
        live.write_text(data)
    elif retained == "link":
        outside = tmp_path / "outside"
        outside.write_text(data)
        live.symlink_to(outside)

    class ClientTimeout(TaskEnvironment):
        def exec(self, command, **kwargs):
            if command == ["id", "-un"]:
                return super().exec(command)
            if kwargs.get("stream"):
                return ExecResult(-1, "RuntimeError: Command timed out", timed_out=True)
            assert command == ["python3", "-I", self.target + "/run.py", "--read-stream", f"/logs/agent/{FREEHAND_STREAM}"]
            run = subprocess.run([sys.executable, "-I", str(self.session / "run.py"), "--read-stream", str(live)],
                                 capture_output=True, text=True, timeout=5)
            return ExecResult(run.returncode, run.stdout + run.stderr)

    agent = agent_at("http://127.0.0.1:1/v1", tmp_path)
    out = agent.run({}, None, ClientTimeout(tmp_path))
    assert out.extra["timed_out"] and out.cost_usd is None
    if retained == "file":
        assert out.api_speed["model_calls"] == 2 and out.tokens == 15
        assert (out.log / FREEHAND_STREAM).read_text() == data
    else:
        assert out.tokens is None and out.api_speed is None and not (out.log / FREEHAND_STREAM).exists()


@pytest.mark.parametrize(("limits", "reason"), [({"max_turns": 1}, "stopped_max_turns"),
                                                ({"max_cost_usd": 0.000001}, "stopped_max_cost")])
def test_the_configured_budget_stops_the_loop_after_the_context_tool_receives_the_public_task(tmp_path, monkeypatch,
                                                                                              limits, reason):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    task = TaskEnvironment(tmp_path)
    call = {"id": "first", "type": "function", "function": {"name": "bash", "arguments": '{"command":"true"}'}}
    reply = {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [call]}}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
    adapter = tmp_path / "adapter"
    (adapter / ".hermit").mkdir(parents=True)
    (adapter / ".hermit/adapter.yaml").write_text(
        "template: {id: unit-context, version: '1', contract: '2'}\nplugin-portable: false\n"
        "structure: {learnable: [], fixed: [exports.yaml, context.py]}\n")
    (adapter / "context.py").write_text("def render(query, task):\n    return {'text': 'Context for ' + task['instruction']}\n")
    (adapter / "exports.yaml").write_text(
        "context_tool: render\ntools:\n  - name: render\n    description: Render task context\n"
        "    entrypoint: context.py:render\n    input_schema: {type: object}\n    output_schema: {type: object}\n")
    with endpoint([(200, reply)]) as (url, requests):
        out = agent_at(url, tmp_path, **limits).run({"id": "minimal"}, adapter, task)
    assert len(requests) == 1 and out.extra["finish_reason"] == reason
    assert "Context for " + task.instruction in str(requests[0][2]["messages"][1])


def test_the_harbor_driver_has_no_model_key_and_a_container_cannot_use_the_hosts_loopback(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    from hermit.isolate import task_environments
    monkeypatch.setenv("FIREWORKS_API_KEY", "test-only")
    path = Path(__file__).resolve().parents[2] / "examples/terminal_bench_4_0/baseline/freehand.yaml"
    cfg = Config.load(path)
    # Construct the driver configuration without starting Harbor or requiring a separate installation.
    cfg.data["environment"]["harbor"].update(harbor=sys.executable, jobs_dir=str(tmp_path / "jobs"))
    envs = task_environments(cfg)
    assert "FIREWORKS_API_KEY" in envs.drop_env
    request = envs.start_request(tmp_path, tmp_path, "test")
    assert request["task_image_skills"] and request["task_network_mcp"]
    cfg.data["agent"]["params"]["model"]["base_url"] = "http://127.0.0.1:8000/v1"
    with pytest.raises(ValueError, match="loopback"):
        task_environments(cfg)


def test_bash_can_read_a_registered_task_sidecar_without_a_new_model_tool(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "unit-secret-value")
    env = TaskEnvironment(tmp_path)
    server = {"url": "http://browser:3080/sse", "transport": "sse"}
    env.started = {"task_mcp_servers": {"browser": server}}
    command = ('''python3 -c 'import json, sys; print(json.load(sys.stdin)["mcp_servers"]["browser"]["url"])' '''
               '< "$FREEHAND_SESSION/config.json"')
    tool_call = {"id": "endpoint", "type": "function",
                 "function": {"name": "bash", "arguments": json.dumps({"command": command})}}
    replies = [(200, {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "", "tool_calls": [tool_call]}}]}),
               (200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Done"}}]})]
    with endpoint(replies) as (url, requests):
        agent_at(url, tmp_path).run({}, None, env)
    assert len(requests) == 2
    first, second = [call[2] for call in requests]
    assert [spec["function"]["name"] for spec in first["tools"]] == ["bash"]
    assert server["url"] not in json.dumps(first["messages"])
    assert any(server["url"] in str(message["content"]) for message in second["messages"] if message["role"] == "tool")
    assert json.loads((env.session / "config.json").read_text())["mcp_servers"] == {"browser": server}
