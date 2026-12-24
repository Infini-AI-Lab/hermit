"""Free tests of the official grader with SDK responses substituted only in private test copies."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from examples.harvey_lab.utils.metrics import sdk_environment, summarize
from examples.harvey_lab.utils.prepare import HERE, convert, task_id
from examples.harvey_lab.utils.tests.test_trial import MATTER, TRIAL
from examples.harvey_lab.utils.verifier.grade import aggregate
from hermit.common import RunOutput
from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.task.directory import tasks_of
from hermit.task.verify import Unscored


def run_mock_agent(task, adapter, environment):
    """The real Harbor Agent environment, with a scripted file-producing stand-in."""
    assert adapter is None and environment.started["verifier_mode"] == "separate"
    assert not environment.network_public
    probe = """import os
from pathlib import Path
assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LAB_ANTHROPIC_API_KEY", "LAB_OPENAI_API_KEY",
            "LAB_MOCK_KEY"} & os.environ.keys()
assert not Path("/tests/task.json").exists()
"""
    assert environment.exec(["python", "-c", probe], timeout=30).code == 0
    environment.upload(TRIAL / "agent.py", "/tmp/agent.py")
    result = environment.exec(["python", "/tmp/agent.py", "success"], stdin=environment.instruction, timeout=30)
    assert result.code == 0
    return RunOutput(output={"submitted": True}, cost_usd=0, tokens=0)


def formal_config(tmp_path, identifier, judge, **harbor):
    """One task through the standard CLI entry point, with no adapter or live model."""
    (tmp_path / "test.txt").write_text(identifier + "\n")
    (tmp_path / "train.txt").write_text("")
    config = {
        "data": {"tasks": "tasks", "train": "train.txt", "test": "test.txt"},
        "agent": {"name": "examples.harvey_lab.utils.tests.test_grading:run_mock_agent", "concurrency": 1},
        "environment": {"harbor": {"benchmark": str(HERE / "benchmark.yaml"),
                                   "tasks_dir": str(tmp_path / "tasks"),
                                   "harbor": str(Path(sys.executable).with_name("harbor")),
                                   "jobs_dir": str(tmp_path / "jobs"), "infra_retries": 0,
                                   "busy_retries": 0, **harbor}},
        "judge": judge, "template": "prompt-only@1.0", "task_info": str(HERE / "task-info"),
        "sandbox": {"enforce": "best_effort"}, "evolver": {"name": "eval-only"},
        "trainer": {"run_name": "formal", "output_dir": "runs"}, "eval": {"repeats": 1},
    }
    path = tmp_path / "eval.yaml"
    path.write_text(yaml.safe_dump(config))
    return path


@pytest.mark.integration
def test_sdk_credentials_and_network_are_verifier_only_through_formal_eval(tmp_path, monkeypatch):
    if not os.getenv("HARVEY_LAB_GRADING") or not os.getenv("HARVEY_LAB_SNAPSHOT"):
        pytest.skip("requires existing LAB image and M&A export")
    from harbor.models.task.config import TaskConfig, VerifierEnvironmentMode
    from harbor.models.trial.config import AgentConfig, EnvironmentConfig, VerifierConfig
    from harbor.trial.network_policy import resolve_trial_network_plan
    import tomllib

    tasks = tmp_path / "tasks"
    tasks.mkdir()
    convert(Path(os.environ["HARVEY_LAB_SNAPSHOT"]) / "tasks" / MATTER, MATTER, tasks,
            profile="codex", judge="dual")
    directory = tasks / task_id(MATTER)
    private = directory / "tests"
    script = private / "grade.py"
    script.write_text((TRIAL / "providers.py").read_text() + "\n" + script.read_text())
    verifier = Config.load(HERE.parent / "baseline/codex.yaml")["environment"]["harbor"]["verifier"]
    spec = TaskConfig.model_validate(tomllib.loads((directory / "task.toml").read_text()))
    plan = resolve_trial_network_plan(spec, AgentConfig(name="stand-in"), EnvironmentConfig(type="docker"),
                                      VerifierConfig(**verifier), None, verifier_mode=VerifierEnvironmentMode.SEPARATE)
    assert set(plan.agent_phase.allowed_hosts) == {"chatgpt.com", "auth.openai.com"}
    assert set(plan.verifier_phase.allowed_hosts) == {"api.anthropic.com", "api.openai.com"}
    other = Config.load(HERE.parent / "baseline/claude.yaml")["environment"]["harbor"]["verifier"]
    assert other == verifier
    markers = {"LAB_ANTHROPIC_API_KEY": "synthetic-anthropic-verifier-credential",
               "LAB_OPENAI_API_KEY": "synthetic-openai-verifier-credential"}
    for name, value in markers.items():
        monkeypatch.setenv(name, value)
    verifier = {**verifier, "env": {**verifier["env"], "LAB_MOCK_KEY": "synthetic-verifier-marker",
                                    "LAB_EXPECT_SDK_KEYS": "1", "LAB_CASE": "success"}}
    judge = Config.load(HERE.parent / "baseline/codex.yaml")["judge"]
    judge["path"] = str(HERE.parent / "baseline" / judge["path"])          # this config lies elsewhere
    path = formal_config(tmp_path, task_id(MATTER), judge, verifier=verifier)
    subprocess.run([sys.executable, "-m", "hermit", "eval", "--config", path, "--adapter", "none"],
                   check=True, timeout=300)
    out = tmp_path / "runs/formal/eval/none"
    summary = json.loads((out / "summary.json").read_text())
    assert summary["mean_score"] == .5 and summary["errors"] == 0
    row = json.loads((out / "results.jsonl").read_text())
    assert row["judge"]["extra"]["rewards"] == {"reward": .5, "criterion_rate": .5, "criteria": 50, "judges": 2}
    for folder in (out, tmp_path / "jobs"):
        for file in folder.rglob("*"):
            if file.is_file() and file.suffix in {".json", ".jsonl", ".log", ".txt"}:
                data = file.read_text(errors="replace")
                assert all(value not in data for value in markers.values()), file.name
    print("SDK formal eval", out, summary)


def test_official_dual_uses_mean_not_unanimity():
    first = dict(n_criteria=1, n_passed=1, n_grading_errors=0, all_pass=True, criteria_results=[{"verdict": "pass"}])
    second = dict(first, n_passed=0, all_pass=False, criteria_results=[{"verdict": "fail"}])
    result = dict(per_judge={"a": first, "b": second}, dual_criterion_pass=.5, dual_all_pass_rate=.5, all_pass=False)
    assert aggregate(result, True) == {"reward": .5, "criterion_rate": .5, "judges": 2, "criteria": 1}
    assert aggregate(first, False)["reward"] == 1
    first["n_grading_errors"] = 1
    with pytest.raises(ValueError):
        aggregate(first, False)
    with pytest.raises(ValueError):
        aggregate(result, True)


def test_macro_pooled_coverage_and_unscored():
    def row(rate, n):
        metrics = dict(criterion_rate=rate, criteria=n, judges=1, reward=int(rate == 1))
        return {"status": "ok", "judge": {"extra": {"rewards": metrics}}}

    error = {"status": "judge_error", "judge": {"score": 0}}
    result = summarize([row(1, 2), row(.5, 8), error, {"status": "agent_error"}])
    assert result == dict(attempts=4, scored=2, unscored=2, judge_errors=1, coverage=.5, all_pass=.5,
                          judges=1, criterion_macro=.75, criterion_pooled=.6)
    assert summarize([error])["all_pass"] is None
    assert summarize([])["coverage"] is None


@pytest.mark.integration
@pytest.mark.parametrize("case,mode,expected", [
    ("success", "dual", .5), ("missing", "single", 0), ("wrong", "single", None),
    ("error", "dual", None), ("contracts", "single", 1),
    ("matcher_error", "single", None), ("matcher_error", "dual", None), ("matcher_null", "single", 0),
])
def test_sdk_verifier_scores_submissions_or_abstains_on_grading_errors(tmp_path, case, mode, expected):
    contract = case == "contracts"
    source = os.getenv("HARVEY_LAB_METADATA" if contract else "HARVEY_LAB_SNAPSHOT")
    if not os.getenv("HARVEY_LAB_GRADING") or not source:
        pytest.skip("requires the LAB image, HARVEY_LAB_GRADING=1 and the corresponding task export")
    name = "contracts/banking/account-control-agreement-term-negotiation" if contract else MATTER
    root = Path(source)
    convert(root / "tasks" / name, name, tmp_path, profile="offline", judge=mode)
    directory = tmp_path / task_id(name)
    task, = tasks_of(directory).values()
    private = directory / "tests"
    rubric = json.loads((private / "task.json").read_text())["criteria"]
    marker = rubric[0]["match_criteria"]
    assert marker not in json.dumps(task.given(), ensure_ascii=False)
    script = private / "grade.py"
    script.write_text((TRIAL / "providers.py").read_text() + "\n" + script.read_text())
    jobs = tmp_path / "jobs"
    owner = HarborEnvironments({
        "harbor": str(Path(sys.executable).with_name("harbor")), "tasks_dir": str(tmp_path),
        "jobs_dir": str(jobs), "verifier_timeout": "infra", "disk_gate_wait_s": 5,
        "verifier": {"env": {"LAB_MOCK_KEY": "synthetic-verifier-marker", "LAB_CASE": case}},
    }, base=tmp_path)
    with owner.session(directory) as session:
        assert session.started["verifier_mode"] == "separate" and not session.network_public
        if contract:
            command = ["sh", "-ec", 'test ! -e /tests/task.json; test -z "$LAB_MOCK_KEY"; '
                       'echo Mock > /workspace/output/answer.md']
        else:
            session.upload(TRIAL / "agent.py", "/tmp/agent.py")
            command = ["python", "/tmp/agent.py", case]
        result = session.exec(command, stdin=session.instruction, timeout=30)
        assert result.code == 0
        verdict = session.verify()
    output = RunOutput(output={}, extra={"verified": verdict})
    rewards = verdict["rewards"]
    if expected is None:
        assert rewards == {"judge_error": 1} and verdict["status"] == "infra"
        with pytest.raises(Unscored):
            sdk_environment(task.given(), output)
    else:
        judged = sdk_environment(task.given(), output)
        assert judged.score == expected
        assert set(rewards) == {"reward", "criterion_rate", "criteria", "judges"}
        assert rewards["criteria"] == len(rubric) and rewards["judges"] == (2 if mode == "dual" else 1)
        if case in ("missing", "matcher_null"):
            assert rewards["criterion_rate"] == pytest.approx(48 / 50)
        else:
            assert rewards["criterion_rate"] == expected
    for path in jobs.rglob("*"):
        if path.is_file() and path.suffix in {".json", ".jsonl", ".txt", ".log"}:
            data = path.read_text(errors="replace")
            for secret in (marker, "private-response-marker", "private-provider-exception",
                           "synthetic-verifier-marker", "criteria_results"):
                assert secret not in data, path.name


def test_reject_mixed_aggregation_modes():
    def attempt(count):
        rewards = dict(reward=1, criterion_rate=1, criteria=8, judges=count)
        return {"status": "ok", "judge": {"extra": {"rewards": rewards}}}

    with pytest.raises(ValueError, match="mixed"):
        summarize([attempt(1), attempt(2)])


def test_unsafe_artifact_is_not_graded(tmp_path, monkeypatch):
    from examples.harvey_lab.utils.verifier import grade

    output = tmp_path / "output"
    output.mkdir()
    (output / "memo").symlink_to(tmp_path / "task.json")
    (tmp_path / "task.json").write_text("{}")
    monkeypatch.setattr(grade, "version", lambda name: "1.4.0")
    monkeypatch.setenv("LAB_ROOT", "unused")
    with pytest.raises(ValueError, match="unsafe artifact"):
        grade.evaluate(tmp_path / "lab", tmp_path, output)


def trial(tmp_path, status="ok"):
    """Harbor's record of the submission's transfer (harbor.trial.artifact_handler, 0.25.0)."""
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/manifest.json").write_text(json.dumps([
        {"source": "/workspace/output", "destination": "artifacts/workspace/output", "type": "directory",
         "status": status}]))
    return tmp_path


@pytest.mark.parametrize("status", ["ok", "failed", None])
def test_a_submission_lost_in_transfer_is_unscored_not_missing_work(tmp_path, status):
    """After a failed copy the verifier gets an empty directory, and LAB returns a complete, false 0."""
    rewards = {"reward": 0, "criterion_rate": 0, "criteria": 2, "judges": 1}
    folder = trial(tmp_path, status) if status else tmp_path
    output = RunOutput(output={}, extra={"verified": {"status": "ok", "reward": 0, "rewards": rewards, "passed": False,
                                                      "trial_dir": str(folder)}})
    if status == "ok":
        assert sdk_environment({}, output).score == 0
    else:
        with pytest.raises(Unscored, match="collect"):
            sdk_environment({}, output)


def test_an_adapter_that_cannot_be_deployed_scores_zero(tmp_path):
    """Unscored, it would leave the means and make a broken adapter look better than it is."""
    from hermit.trainer.rollout import _read, run_one

    out = _read(RunOutput(output=None, extra={"adapter_failed": "context_over_limit", "exception_message": "too long"}),
                None, None, 0.0)
    row = run_one({"id": "synthetic"}, None, lambda task, adapter: out, sdk_environment)
    good = {"status": "ok", "judge": {"extra": {"rewards": dict(reward=1, criterion_rate=1, criteria=4, judges=1)}}}
    result = summarize([row, good])
    assert row["status"] == "ok" and row["judge"]["score"] == 0
    assert (result["coverage"], result["all_pass"], result["criterion_macro"], result["criterion_pooled"]) == (1, .5, .5, 1)


def test_the_reward_file_is_readable_by_harbor_under_the_private_umask(tmp_path):
    """Harbor reads it on the host as its own user while the file is still root's. On macOS it always could."""
    from examples.harvey_lab.utils.verifier.grade import publish

    logs, tests = tmp_path / "logs", tmp_path / "tests"
    for folder in (logs, tests, tmp_path / "output"):
        folder.mkdir()
    (tests / "task.json").write_text("{}")
    script = (HERE / "verifier/test.sh").read_text().replace("/logs/verifier", str(logs)).replace("/tests", str(tests))
    script = script.replace("/workspace/output", str(tmp_path / "output"))
    env = {"PATH": os.environ["PATH"]}
    for mode, reward in (("subscription", "artifact_capture"), ("single", "judge_error")):   # no /opt/lab here
        (tests / "mode").write_text(mode + "\n")
        subprocess.run(["sh", "-c", script], check=True, env=env)
        assert reward in json.loads((logs / "reward.json").read_text())
        assert (logs / "reward.json").stat().st_mode & 0o777 == 0o644
        (logs / "reward.json").unlink()
    before = os.umask(0o077)
    try:
        publish({"reward": 1}, logs / "reward.json")
    finally:
        os.umask(before)
    assert (logs / "reward.json").stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("profile", ["codex", "claude"])
@pytest.mark.parametrize("rewards,scored", [
    ({"judge_error": 1}, False),
    (None, False),
    ({"reward": 0, "criterion_rate": .5, "criteria": 2, "judges": 1}, True),
])
def test_solver_timeout_requires_a_complete_lab_verdict(tmp_path, profile, rewards, scored):
    from hermit.isolate import judge_for
    from hermit.trainer.rollout import run_one

    owner = object.__new__(HarborEnvironments)
    owner.reward_key, owner.pass_reward = "reward", 1
    owner.verifier_timeout, owner.redactions = "infra", []
    verdict = owner.verdict({"rewards": rewards, "exception": {"type": "AgentTimeoutError", "message": "timeout"}})
    assert verdict["status"] == "timeout"
    verdict["trial_dir"] = str(trial(tmp_path))
    config = Config.load(HERE.parent / f"baseline/{profile}.yaml")
    judge = judge_for(config, None)
    row = run_one({"id": "synthetic"}, None,
                  lambda task, adapter: RunOutput(output={}, extra={"verified": verdict}), judge)
    assert row["status"] == ("ok" if scored else "judge_error")
    metrics = summarize([row])
    assert metrics["coverage"] == int(scored)
    assert metrics["all_pass"] == (0 if scored else None)


def test_legacy_timeout_zero_without_lab_metrics_is_unscored():
    row = {"status": "ok", "judge": {"score": 0, "extra": {"rewards": {"judge_error": 1}}}}
    result = summarize([row])
    assert result["coverage"] == 0 and result["judge_errors"] == 1 and result["all_pass"] is None
