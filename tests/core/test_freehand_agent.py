"""Freehand 0.1.3 through the acting agent, its real bash runtime and a loopback chat server.
A temporary directory stands in for the Harbor task filesystem and receives the same credential descriptor.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import shutil
import subprocess
import sys
from threading import Thread

import pytest

from hermit.agent.acting.agent import load_agent
from hermit.agent.base.interface import LoginFailed, make
from hermit.agent.base.trajectory import FREEHAND_STREAM, log_steps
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

    def exec(self, command, *, env=None, stream=None, by_fd=None):
        if command == ["id", "-un"]:
            return ExecResult(0, "test-user\n")
        assert command == ["python3", "-I", self.target + "/run.py"]
        assert stream == FREEHAND_STREAM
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
            response = json.dumps(data).encode()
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


def agent_at(url, tmp_path):
    model = {"base_url": url, "model": "accounts/fireworks/models/deepseek-v4p1-flash",
             "api_key_env": "FREEHAND_TEST_KEY", "extra_body": {"reasoning_effort": "high"},
             "price": {"input": 1, "cached_input": 0.5, "output": 3}}
    return load_agent("freehand", {"model": model}, tmp_path)


def test_a_freehand_turn_runs_bash_in_the_task_and_records_the_bound_models_usage(tmp_path, monkeypatch):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "unit-secret-value")
    task = TaskEnvironment(tmp_path)
    command = 'test -z "$FREEHAND_TEST_KEY$FREEHAND_MODEL_KEY$HERMIT_FREEHAND_KEY_FD" && echo private-env-ok | tee marker'
    tool = {"id": "call1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command})}}
    turns = [("tool_calls", {"role": "assistant", "content": "", "tool_calls": [tool]}),
             ("stop", {"role": "assistant", "content": "Marker written."})]
    replies = [(200, {"choices": [{"finish_reason": reason, "message": message}],
                      "usage": {"prompt_tokens": 12, "prompt_tokens_details": {"cached_tokens": 4},
                                "completion_tokens": 3}}) for reason, message in turns]
    with endpoint(replies) as (url, requests):
        agent = agent_at(url, tmp_path)
        out = agent.run({}, None, task)
    assert len(requests) == 2
    path, auth, first = requests[0]
    assert (path, auth) == ("/v1/chat/completions", "Bearer unit-secret-value")
    assert first["model"] == agent.params["model"]["model"] and first["reasoning_effort"] == "high"
    assert not first.get("stream") and "prompt_cache_key" not in first
    assert [tool["function"]["name"] for tool in first["tools"]] == ["bash"]
    assert str(task.session / "transcript.json") in first["messages"][0]["content"]
    assert task.instruction in str(first["messages"][1]["content"])
    assert (task.workspace / "marker").read_text() == "private-env-ok\n"
    assert out.output == {"answer": "Marker written."}
    assert out.extra["finish_reason"] == "done" and out.api_speed["model_calls"] == 2
    assert out.tokens == 30 and out.cost_usd == pytest.approx(38 / 1_000_000)
    steps = log_steps(out.log)
    assert any(s.command == command and "private-env-ok" in s.output for s in steps)
    assert steps[-1].text == "Marker written."
    assert len(agent.usage_of(out.log)) == 2
    assert "unit-secret-value" not in (out.log / FREEHAND_STREAM).read_text()


@pytest.mark.parametrize("status", [401, 404])
def test_a_provider_rejection_ends_the_session_with_its_infrastructure_cause(tmp_path, monkeypatch, status):
    pytest.importorskip("freehand", reason="requires the freehand extra")
    monkeypatch.setenv("FREEHAND_TEST_KEY", "test-only")
    task = TaskEnvironment(tmp_path)
    with endpoint([(status, {"error": {"message": "rejected"}})]) as (url, requests):
        agent = agent_at(url, tmp_path)
        if status == 401:
            with pytest.raises(LoginFailed):
                agent.run({}, None, task)
        else:
            out = agent.run({}, None, task)
            assert out.extra["infra"] == "model_rejected" and out.extra["infra_final"]
    assert len(requests) == 1


def test_freehand_requires_the_tasks_own_environment(tmp_path):
    with pytest.raises(Unsupported):
        make("freehand").run("hello", environment=tmp_path)
