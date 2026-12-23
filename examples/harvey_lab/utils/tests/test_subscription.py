"""Exercise subscription budgets and isolation with a mock Direct client and optional Docker LAB grader."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from examples.harvey_lab.utils.subscription import (
    SUBSCRIPTION_MODEL, JudgeSession, container_boundary, failure_kind, private_loopback, regrade, score,
    subscription_client,
)
from examples.harvey_lab.utils.prepare import convert, task_id
from examples.harvey_lab.utils.tests.test_grading import formal_config
from examples.harvey_lab.utils.tests.test_trial import MATTER, TRIAL, matter  # noqa: F401 - shared pytest matter fixture
from hermit.agent.model.usage import Usage
from hermit.agent.model.llm import ChatHTTPError
from hermit.common import RunOutput
from hermit.environment.harbor import HarborEnvironments
from hermit.task.directory import tasks_of
from hermit.task.verify import Unscored

MODEL = "mock-subscription"
MARKER = "private-subscription-reason"


class MockClient:
    def __init__(self, *, finish="stop", model=MODEL, invalid=False, error=False, fail_first=False):
        self.calls = 0
        self.finish, self.model, self.invalid, self.error = finish, model, invalid, error
        self.match_calls = 0
        self.match_name = "answer.txt"
        self.fail_first = fail_first

    def chat(self, messages, **settings):
        assert len(messages) == 1 and messages[0]["role"] == "user"
        abort = settings.pop("abort", None)
        assert abort is None or not abort.is_set()
        assert settings == {"return_response": True}
        self.calls += 1
        if self.error:
            raise RuntimeError(MARKER)
        prompt = messages[0]["content"]
        if "## Unresolved Deliverables" in prompt:
            schema = json.loads(prompt.splitlines()[-1])
            assert schema["required"] == ["expected.docx"] and not schema["additionalProperties"]
            self.match_calls += 1
            response = {"expected.docx": self.match_name}
        else:
            assert "Mock" in prompt or "Hello" in prompt
            response = {"verdict": "fail" if self.fail_first and self.calls == 1 else "pass", "reasoning": MARKER}
        return {
            "content": "bad response " + MARKER if self.invalid else json.dumps(response),
            "finish_reason": self.finish, "_response": {"model": self.model},
        }, Usage(self.model, input_tokens=100, output_tokens=10, calls=1)


def request(prompt="Hello"):
    return {"kind": "prompt", "purpose": "criterion", "prompt": prompt}


def test_session_budget_and_stateless_requests():
    client = MockClient()
    # Keep the byte budget above four prompts so it cannot mask a broken call limit.
    session = JudgeSession(client, MODEL, max_calls=2, max_prompt_bytes=100)
    assert "text" in session.answer(request())
    assert "text" in session.answer(request())
    assert "error" in session.answer(request())
    assert "error" in session.answer(request())
    report = session.report({"reward": 1}, simulated=True)
    assert report["rewards"] == {"judge_error": 1}
    assert report["requests"] == client.calls == 2
    assert report["input_tokens"] == 200 and report["output_tokens"] == 20
    assert MARKER not in json.dumps(report)


def test_prompt_byte_limit_prevents_request():
    client = MockClient()
    session = JudgeSession(client, MODEL, max_calls=1, max_prompt_bytes=2)
    assert "error" in session.answer(request("你好"))
    assert client.calls == 0


@pytest.mark.parametrize("settings", [{"finish": "length"}, {"model": "wrong"}, {"error": True}])
def test_bad_model_response_abstains_without_retry(settings):
    client = MockClient(**settings)
    session = JudgeSession(client, MODEL, max_calls=2, max_prompt_bytes=100)
    assert session.answer(request()) == {"error": "judge unavailable"}
    assert session.answer(request()) == {"error": "judge unavailable"}
    assert client.calls == 1
    assert MARKER not in json.dumps(session.report({}, simulated=True))


@pytest.mark.parametrize("status,category", [
    (429, "rate_limit_or_plan_refusal"), (503, "provider_unavailable"),
    (504, "session_timeout"), (502, "cli_no_reply_or_exception"),
    (400, "request_rejected"), (401, "login_failure"),
])
def test_endpoint_failure_diagnostics_are_sanitized(status, category):
    class FailedClient:
        def chat(self, messages, **kwargs):
            raise ChatHTTPError(status, MARKER.encode(), {})

    session = JudgeSession(FailedClient(), MODEL, max_calls=2, max_prompt_bytes=100)
    assert session.answer(request()) == {"error": "judge unavailable"}
    report = session.report({}, simulated=True)
    assert report["failure_kind"] == f"http_{status}:{category}"
    assert report["failed_request"] == 1 and report["failure_wall_s"] >= 0
    assert MARKER not in json.dumps(report)


def test_transport_exception_is_distinguished_without_exposing_details():
    assert failure_kind(RuntimeError("chat/completions failed: URLError: " + MARKER)) == "transport:URLError"


def test_a_typical_rubric_fits_the_prompt_budget(tmp_path, monkeypatch):
    """Each criterion's prompt repeats the deliverables: 55 prompts of 40 KB were past the former fixed 1 MB."""
    from contextlib import nullcontext
    from examples.harvey_lab.utils import subscription

    spec = tmp_path / "task.json"
    spec.write_text(json.dumps({"criteria": [{}] * 55}))
    monkeypatch.setenv("LAB_SUBSCRIPTION_INCLUDED_USAGE", "1")
    monkeypatch.delenv("LAB_SUBSCRIPTION_MAX_CALLS", raising=False)
    monkeypatch.setattr(subscription, "captured_submission", lambda task, output: (spec, tmp_path))
    monkeypatch.setattr(subscription, "subscription_client",
                        lambda model, paths, *, isolation: nullcontext(MockClient(model=model)))

    def regrade(task, output, session, *, simulated):
        assert all("text" in session.answer(request("Hello" * 8000)) for _ in range(55))
        return session.report({"reward": 1, "criterion_rate": 1, "criteria": 55, "judges": 1}, simulated=simulated)

    monkeypatch.setattr(subscription, "regrade", regrade)
    assert score({}, RunOutput(output={}, extra={})).score == 1


def test_no_unconfined_cli_fallback(monkeypatch):
    monkeypatch.setattr("examples.harvey_lab.utils.subscription.shutil.which", lambda name: None)
    with pytest.raises(RuntimeError, match="strict Hermit CLI sandbox"):
        with subscription_client("gpt-5.6-luna", []):
            pytest.fail("unexpected CLI launch")


def test_private_loopback_rejects_ambient_proxy(monkeypatch):
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"http": "http://proxy.invalid:8888"})
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
    assert not private_loopback()
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: host == "127.0.0.1")
    assert private_loopback()


def test_cli_factory_requires_subscription_and_closes_resources(monkeypatch, tmp_path):
    from unittest.mock import Mock

    box, proxy, client = Mock(), Mock(), Mock()
    sandbox = Mock(return_value=(box, proxy))
    model = Mock(return_value=client)
    monkeypatch.setattr("examples.harvey_lab.utils.subscription.shutil.which", lambda name: name)
    monkeypatch.setattr("examples.harvey_lab.utils.subscription.private_loopback", lambda: True)
    monkeypatch.setattr("hermit.agent.base.login.problems_of", lambda login: [])
    monkeypatch.setattr("hermit.isolate.cli_sandbox", sandbox)
    monkeypatch.setattr("hermit.agent.base.endpoint.cli_model", model)
    with subscription_client("test-model", [tmp_path]) as returned:
        assert returned is client and returned.max_retries == 0
    spec = model.call_args.args[0]
    assert spec["login"] == "chatgpt" and spec["isolation"] == "sandbox"
    assert spec["usage_credits"] is False and spec["plan_rerun"] is False
    assert spec["web_search"] is False and spec["plan_max_wait_s"] == 0
    assert spec["effort"] == "low" and "shell_tool" in spec["args"]
    assert "binding" not in spec and sandbox.call_args.kwargs["enforce"] == "required"
    assert tmp_path in sandbox.call_args.kwargs["probe_absent"]
    for resource in (client, box, proxy):
        resource.close.assert_called_once()


def test_real_pilot_keeps_the_locked_split_families_held_out():
    from examples.harvey_lab.utils.pilot import choose

    if not os.getenv("HARVEY_LAB_METADATA"):
        pytest.skip("requires pinned metadata checkout")
    assert choose(Path(os.environ["HARVEY_LAB_METADATA"])) == "lab-f692d7e206483c663928"


def test_real_pilot_refuses_existing_run_directory(monkeypatch, tmp_path):
    from examples.harvey_lab.utils import pilot

    monkeypatch.setattr(pilot, "choose", lambda root: "test")
    monkeypatch.setattr(pilot.login, "held", lambda **kw: "")
    monkeypatch.setattr(pilot.login, "problems_of", lambda name: [])
    with pytest.raises(FileExistsError):
        pilot.run(tmp_path, tmp_path)


def test_subscription_host_judge_rejects_an_official_or_missing_capture(monkeypatch):
    monkeypatch.setattr("examples.harvey_lab.utils.subscription.subscription_client",
                        lambda *a, **kw: pytest.fail("unexpected model call"))
    out = RunOutput(output={}, extra={"verified": {"status": "ok", "rewards": {"reward": 1}}})
    with pytest.raises(Unscored, match="artifact_capture_unavailable"):
        score({}, out)
    assert out.extra["unscored"] == "artifact_capture_unavailable"


def test_subscription_eval_overrides_remove_sdk_credentials_and_network():
    from examples.harvey_lab.utils.prepare import HERE
    from hermit.config import Config
    from hermit.environment.harbor import settings_of

    config = Config.load(HERE.parent / "baseline/codex.yaml", [
        "data.tasks=../utils/runtime/subscription",
        "environment.harbor.tasks_dir=runtime/subscription",
        "environment.harbor.verifier={}",
        "environment.harbor.reward_key=artifact_capture",
        "environment.harbor.pass_reward=null",
        "judge.path=examples.harvey_lab.utils.subscription", "judge.name=score", "judge.mode=host",
        "agent.model.name=gpt-6-luna", "agent.model.effort=low", "agent.codex.usage_credits=false",
    ])
    settings, _ = settings_of(config["environment"]["harbor"], config.base)
    assert settings["verifier"] == {} and settings["reward_key"] == "artifact_capture"
    assert settings["pass_reward"] is None and config["judge"]["mode"] == "host"
    assert config["agent"]["params"]["usage_credits"] is False


@pytest.mark.integration
def test_container_boundary_and_cli_endpoint_without_model_call():
    if not os.getenv("HARVEY_LAB_GRADING"):
        pytest.skip("requires existing LAB tools image")
    from hermit.agent.base.endpoint import cli_model

    with container_boundary() as config:
        model = cli_model({"cli": "codex", "login": "chatgpt", "model": MODEL,
                           "effort": "low", "web_search": False,
                           "isolation": "container", "container": config})
        model.close()
    assert subprocess.run(["docker", "network", "inspect", config["network"]],
                          capture_output=True).returncode != 0


@pytest.mark.integration
@pytest.mark.parametrize("error", [False, True])
def test_subscription_host_judge_grades_the_harbor_capture_through_formal_eval(tmp_path, monkeypatch, error):
    if not os.getenv("HARVEY_LAB_GRADING") or not os.getenv("HARVEY_LAB_SNAPSHOT"):
        pytest.skip("requires existing LAB image and M&A export")
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    convert(Path(os.environ["HARVEY_LAB_SNAPSHOT"]) / "tasks" / MATTER, MATTER, tasks,
            profile="offline", judge="subscription")
    path = formal_config(tmp_path, task_id(MATTER),
                         {"path": "examples.harvey_lab.utils.subscription", "name": "score", "mode": "host"},
                         reward_key="artifact_capture", pass_reward=None, verifier={})
    monkeypatch.setenv("LAB_SUBSCRIPTION_INCLUDED_USAGE", "1")
    monkeypatch.setenv("LAB_TEST_SUBSCRIPTION_ERROR", "1" if error else "0")
    # Substitute only the model client inside the actual hermit CLI invocation.
    # The production host judge, Harbor capture and LAB worker run unchanged.
    bootstrap = """
from contextlib import contextmanager
import os, runpy
from examples.harvey_lab.utils import subscription
from examples.harvey_lab.utils.tests.test_subscription import MockClient

@contextmanager
def model(model, private_paths, *, isolation):
    assert model == subscription.SUBSCRIPTION_MODEL
    yield MockClient(model=model, fail_first=True, error=os.getenv("LAB_TEST_SUBSCRIPTION_ERROR") == "1")

subscription.subscription_client = model
real_regrade = subscription.regrade
def mock_regrade(task, output, session, *, simulated, timeout=None):
    return real_regrade(task, output, session, simulated=True, timeout=timeout)
subscription.regrade = mock_regrade
runpy.run_module("hermit", run_name="__main__")
"""
    subprocess.run([sys.executable, "-c", bootstrap, "eval", "--config", path, "--adapter", "none"],
                   check=True, timeout=300)
    out = tmp_path / "runs/formal/eval/none"
    summary = json.loads((out / "summary.json").read_text())
    row = json.loads((out / "results.jsonl").read_text())
    # The capture marker is 1, but the legal score must come from the host judge.
    assert row["outcome"]["verifier_reward_raw"] == 1
    assert summary["mean_score"] == 0
    if error:
        assert summary["errors"] == 1 and row["status"] == "judge_error"
        assert row["outcome"]["unscored"] and MARKER not in json.dumps(row)
        assert "requests=1, failed_request=1" in row["error"]
    else:
        assert summary["errors"] == 0 and row["status"] == "ok"
        extra = row["judge"]["extra"]
        assert extra["rewards"] == {"reward": 0, "criterion_rate": 49 / 50, "criteria": 50, "judges": 1}
        assert extra["subscription"]["requests"] == 50
        assert extra["subscription"]["reported_models"] == [SUBSCRIPTION_MODEL]
        assert extra["subscription"]["simulated"] is True
        assert MARKER not in json.dumps(row)
    print("Subscription formal eval", out, summary, "status", row["status"])


@pytest.mark.integration
def test_harbor_artifacts_regraded_in_private_docker(matter, tmp_path):
    if not os.getenv("HARVEY_LAB_GRADING"):
        pytest.skip("requires existing LAB image")
    task, = tasks_of(matter).values()
    owner = HarborEnvironments({
        "harbor": str(Path(sys.executable).with_name("harbor")),
        "tasks_dir": str(matter.parent), "jobs_dir": str(tmp_path / "jobs"),
        "verifier_timeout": "infra", "disk_gate_wait_s": 5,
        "verifier": {"env": {"LAB_MOCK_KEY": "synthetic-only", "LAB_CASE": "success"}},
    }, base=tmp_path)
    with owner.session(matter) as environment:
        assert environment.started["verifier_mode"] == "separate"
        environment.upload(TRIAL / "agent.py", "/tmp/agent.py")
        result = environment.exec(["python", "/tmp/agent.py", "success"], stdin=environment.instruction, timeout=30)
        assert result.code == 0
        verdict = environment.verify()
    assert verdict["reward"] == 1
    output = Path(verdict["trial_dir"]) / "artifacts/workspace/output"
    source = Path(task.private["tests"]) / "task.json"
    client = MockClient()
    session = JudgeSession(client, MODEL, max_calls=50, max_prompt_bytes=10_000_000)
    report = regrade(source, output, session, simulated=True)
    assert report["rewards"] == {"reward": 1, "criterion_rate": 1, "criteria": 50, "judges": 1}
    assert report["requests"] == client.calls == 50
    assert report["protocol"] == "lab-subscription-single-v1" and report["simulated"]
    assert MARKER not in json.dumps(report)
    print(report)


@pytest.mark.integration
@pytest.mark.parametrize("invalid,limit,name,expected", [
    (False, 2, "answer.txt", 1), (True, 2, "answer.txt", None), (False, 1, "answer.txt", None),
    (False, 2, "invented.txt", None), (False, 2, None, 0),
])
def test_filename_match_uses_same_budget_and_fails_closed(tmp_path, invalid, limit, name, expected):
    if not os.getenv("HARVEY_LAB_GRADING"):
        pytest.skip("requires existing LAB image")
    spec = {"title": "Synthetic", "instructions": "Write a note.",
            "criteria": [{"id": "C1", "title": "Greeting", "match_criteria": "Contains Hello.",
                          "deliverables": ["expected.docx"]}]}
    task = tmp_path / "task.json"
    task.write_text(json.dumps(spec))
    output = tmp_path / "output"
    output.mkdir()
    (output / "answer.txt").write_text("Hello.")
    client = MockClient(invalid=invalid)
    client.match_name = name
    session = JudgeSession(client, MODEL, max_calls=limit, max_prompt_bytes=1_000_000)
    report = regrade(task, output, session, simulated=True)
    assert client.match_calls == 1
    assert client.calls == (2 if expected == 1 else 1)
    assert report["rewards"] == ({"reward": expected, "criterion_rate": expected, "criteria": 1, "judges": 1}
                                 if expected is not None else {"judge_error": 1})
    if invalid:
        assert report["failure_kind"] == "filename_match_format_error"
    elif limit == 1:
        assert report["failure_kind"] == "request_budget_exhausted"
    elif expected is None:
        assert report["failure_kind"] == "official_evaluation_error"
    assert MARKER not in json.dumps(report)
    print(report)


@pytest.mark.integration
def test_criterion_format_error_diagnostic(tmp_path):
    if not os.getenv("HARVEY_LAB_GRADING"):
        pytest.skip("requires existing LAB image")
    task = tmp_path / "task.json"
    task.write_text(json.dumps({"title": "Synthetic", "instructions": "Write a note.",
                                "criteria": [{"id": "C1", "title": "Greeting",
                                              "match_criteria": "Contains Hello."}]}))
    output = tmp_path / "output"
    output.mkdir()
    (output / "answer.txt").write_text("Hello.")
    client = MockClient(invalid=True)
    session = JudgeSession(client, MODEL, max_calls=2, max_prompt_bytes=1_000_000)
    report = regrade(task, output, session, simulated=True)
    assert report["rewards"] == {"judge_error": 1}
    assert report["requests"] == 1
    assert report["failure_kind"] == "criterion_format_error"
    assert report["failed_request"] == 1
    assert MARKER not in json.dumps(report)


def test_grading_deadline_aborts_an_inflight_request_and_blocks_later_calls():
    from examples.harvey_lab.utils.pilot import PilotJudge

    class SlowClient:
        def chat(self, messages, *, abort, return_response):
            assert abort.wait(timeout=2)
            raise TimeoutError

    session = PilotJudge(SlowClient(), MODEL, max_calls=2, max_prompt_bytes=100)
    assert "error" in session.answer(request(), deadline=time.monotonic() + 0.1)
    assert session.failure_kind == "grading_timeout"
    assert "error" in session.answer(request())
    assert session.calls == 1
