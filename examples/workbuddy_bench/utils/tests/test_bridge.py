"""Test the example bridge without installing Harbor in Hermit's interpreter."""
import asyncio
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def bridge(monkeypatch):
    class Stub:
        async def verify(self):
            return self.result

    monkeypatch.setitem(sys.modules, "workbuddy_bench.judge", SimpleNamespace(CompositeVerifier=Stub))
    path = Path(__file__).resolve().parents[1] / "bridge/hermit_workbuddy.py"
    spec = importlib.util.spec_from_file_location("test_wb_bridge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_verifier_transfer_includes_web_intermediate_evidence(bridge, tmp_path):
    async def download_dir(source_dir, target_dir):
        (target_dir / "reward.json").write_text('{"overall":0.75}')
        (target_dir / "evidence").mkdir()
        (target_dir / "evidence/eval-report.json").write_text('{"items":[]}')
        (target_dir / "raw_reward.json").write_text('{"reward":0.75}')

    sync = bridge._Sync(SimpleNamespace(download_dir=download_dir))
    assert not sync.capabilities.mounted
    asyncio.run(sync.download_dir("/logs/verifier", tmp_path))
    assert json.loads((tmp_path / "reward.json").read_text())["overall"] == .75
    assert (tmp_path / "evidence/eval-report.json").exists()
    assert (tmp_path / "raw_reward.json").exists()


def test_destination_link_is_refused(bridge, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "evidence").symlink_to(outside, target_is_directory=True)

    async def download_dir(source_dir, target_dir):
        (target_dir / "evidence").mkdir()
        (target_dir / "evidence/report.json").write_text('{}')

    sync = bridge._Sync(SimpleNamespace(download_dir=download_dir))
    with pytest.raises(ValueError, match="link"):
        asyncio.run(sync.download_dir('/logs/verifier', dest))
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("status", ["pass", "no_pass", "judge_error", "build_error"])
def test_missing_or_failed_reports_are_rejected_even_with_a_numeric_reward(bridge, tmp_path, status):
    verifier = bridge.WorkBuddyVerifier()
    verifier.task = SimpleNamespace(paths=SimpleNamespace(task_dir=tmp_path / "tasks/example"))
    verifier.trial_paths = SimpleNamespace(verifier_dir=tmp_path)
    env = verifier.environment = object()
    verifier.result = SimpleNamespace(rewards={"reward": 0.0})
    report = tmp_path / "score.json"
    with pytest.raises(FileNotFoundError):
        asyncio.run(verifier.verify())
    report.write_text(json.dumps({"test_status": status}))
    if status == "judge_error":
        with pytest.raises(RuntimeError, match="judge_error"):
            asyncio.run(verifier.verify())
    else:
        assert asyncio.run(verifier.verify()) is verifier.result
        assert bool(verifier.result.rewards.get("wb_build_error")) == (status == "build_error")
    assert verifier.environment is env


@pytest.mark.parametrize("subset", ["web", "office"])
def test_web_and_office_require_an_explicit_judge_route(bridge, tmp_path, subset):
    verifier = bridge.WorkBuddyVerifier()
    task = tmp_path / f"wb-bench-{subset}-v1.0/tasks/example"
    verifier.task = SimpleNamespace(paths=SimpleNamespace(task_dir=task))
    verifier.verifier_env = verifier.override_env = {}
    with pytest.raises(RuntimeError, match="proxy"):
        asyncio.run(verifier.verify())


def test_web_failed_judge_stage_cannot_be_a_zero_score(bridge, tmp_path):
    verifier = bridge.WorkBuddyVerifier()
    verifier.task = SimpleNamespace(paths=SimpleNamespace(task_dir=tmp_path/'tasks/example'))
    verifier.trial_paths = SimpleNamespace(verifier_dir=tmp_path)
    verifier.environment = object()
    verifier.result = SimpleNamespace(rewards={'reward': 0.0})
    (tmp_path/'score.json').write_text(json.dumps({'test_status': 'no_pass', 'diagnostics': {
        'stages': [{'name': 'llm_judge', 'exit_code': 1, 'ignored_nonzero': True}]}}))
    with pytest.raises(RuntimeError, match='model judge failed'):
        asyncio.run(verifier.verify())


@pytest.mark.parametrize('exit_code', [0, 1])
@pytest.mark.parametrize('task,packages', [
    ('bug_fix-medium-incorrect_linenos_on_fstring', 'pytest==8.3.4 pytest-xdist==3.6.1'),
    ('feature-medium-add_support_for_dependencies', 'pytest==7.4.4 anyio==3.7.1 trio==0.22.2'),
])
def test_affected_tasks_restore_compatible_dependencies_before_grading(bridge, tmp_path, exit_code, task, packages):
    calls=[]

    async def execute(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(return_code=exit_code)

    verifier=bridge.WorkBuddyVerifier()
    verifier.task=SimpleNamespace(paths=SimpleNamespace(task_dir=tmp_path/'tasks/black'),
                                  config=SimpleNamespace(metadata={'source_case':task}))
    verifier.environment=SimpleNamespace(exec=execute)
    verifier.trial_paths=SimpleNamespace(verifier_dir=tmp_path)
    verifier.result=SimpleNamespace(rewards={'reward':1.0})
    (tmp_path/'score.json').write_text('{"test_status":"full_pass"}')
    if exit_code:
        with pytest.raises(RuntimeError, match='dependency setup failed'):
            asyncio.run(verifier.verify())
    else:
        assert asyncio.run(verifier.verify()).rewards['reward']==1.0
    assert len(calls)==1 and calls[0][0].endswith(packages)
    assert calls[0][1]['cwd']=='/'


def test_pre_injection_snapshot_preserves_the_submitted_test_changes(bridge, tmp_path):
    """The pinned rule.py prepare command omitted a file its own tests read."""
    workspace = tmp_path / 'workspace'
    logs = tmp_path / 'logs'
    workspace.mkdir()
    logs.mkdir()
    subprocess.run(['git', 'init', '-q', str(workspace)], check=True)
    test_file = workspace / 'tests/test_feature.py'
    test_file.parent.mkdir()
    test_file.write_text('original\n')
    subprocess.run(['git', 'add', '-A'], cwd=workspace, check=True)
    subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                    'commit', '-qm', 'initial'], cwd=workspace, check=True)
    test_file.write_text('submitted test\n')

    async def execute(command, **kwargs):
        command = command.replace('/logs/verifier', str(logs))
        subprocess.run(['bash', '-ec', command], cwd=workspace, check=True, capture_output=True)

    sync = bridge._Sync(SimpleNamespace(exec=execute), snapshot_patch=True)
    asyncio.run(sync.exec('git add -A\n'
                          'git diff --staged > /logs/verifier/agent.patch 2>/dev/null || true\n'
                          'git reset >/dev/null 2>&1 || true'))
    test_file.write_text('injected private test\n')
    snapshot = (logs / 'pre_injected_agent.patch').read_text()
    assert '+submitted test' in snapshot
    assert 'injected private test' not in snapshot
    assert snapshot == (logs / 'agent.patch').read_text()


def verify_report(bridge, tmp_path, subset, report):
    """Drive the installed bridge interface with the pinned v1.0 score.json layout."""
    verifier = bridge.WorkBuddyVerifier()
    task = tmp_path / f"wb-bench-{subset}-v1.0/tasks/example"
    verifier.task = SimpleNamespace(paths=SimpleNamespace(task_dir=task))
    verifier.verifier_env = {"WORKBUDDY_VERIFIER_LLM_" + k: "test" for k in ("MODEL", "BASE_URL", "API_KEY")}
    verifier.override_env = {}
    verifier.trial_paths = SimpleNamespace(verifier_dir=tmp_path)
    verifier.environment = object()
    verifier.result = SimpleNamespace(rewards={"reward": 0.0})
    (tmp_path / "score.json").write_text(json.dumps(report))
    return asyncio.run(verifier.verify()).rewards


@pytest.fixture
def web_report():
    return {"test_status": "no_pass", "diagnostics": {
        "plan": {"item_count": 2, "agent_item_count": 1, "llm_item_count": 1, "vlm_item_count": 1},
        "stages": [{"name": "agent_judge", "exit_code": 0}, {"name": "llm_judge", "exit_code": 0}],
        "eval_report": {"dimensions": {"_penalty": {"items": [
            {"id": "a", "judge_type": "agent", "source": "agent_judge", "status": "fail"},
            {"id": "b", "judge_type": "vlm", "source": "vlm", "status": "pass"}]}}}}}


@pytest.mark.parametrize("problem", ["not-submitted", "missing", "duplicate", "missing-stage", "skipped",
                                      "unknown-exit", "missing-plan", "missing-vlm", "bad-status"])
def test_a_zero_exit_cannot_hide_an_incomplete_web_judgment(bridge, tmp_path, web_report, problem):
    d = web_report["diagnostics"]
    items = d["eval_report"]["dimensions"]["_penalty"]["items"]
    if problem == "not-submitted":
        items[0].update(source="auto", actual="Not submitted")
    elif problem == "missing":
        items.pop()
    elif problem == "duplicate":
        items[1]["id"] = "a"
    elif problem == "missing-stage":
        d["stages"].pop()
    elif problem == "skipped":
        d["stages"][0]["skipped"] = True
    elif problem == "unknown-exit":
        d["stages"][0].pop("exit_code")
    elif problem == "missing-plan":
        d.pop("plan")
    elif problem == "missing-vlm":
        items[1].update(judge_type="rule", source="rule")
    else:
        items[0]["status"] = "review"
    with pytest.raises(RuntimeError, match="Web"):
        verify_report(bridge, tmp_path, "web", web_report)


def test_a_web_verdict_that_really_failed_stays_scored_even_without_an_optional_stage(bridge, tmp_path, web_report):
    assert verify_report(bridge, tmp_path, "web", web_report) == {"reward": 0.0}
    d = web_report["diagnostics"]
    d["plan"]["agent_item_count"] = 0
    d["eval_report"]["dimensions"]["_penalty"]["items"][0].update(judge_type="rule", source="rule")
    d["stages"].pop(0)
    assert verify_report(bridge, tmp_path, "web", web_report) == {"reward": 0.0}


@pytest.mark.parametrize("problem", ["rule-only", "api-error", "unavailable", "missing", "abstain",
                                     "no-judge", "wrong-score", "judge-error"])
def test_office_needs_the_weighted_judgment_and_every_required_rubric(bridge, tmp_path, problem):
    verdict = {"item_id": "rubric-1", "status": "fail", "score": 0.0, "metadata": {}}
    judge = {"judge_type": "llm_judge", "status": "pass", "verdicts": [verdict],
             "metadata": {"judge_status": "completed", "llm_rubrics_total": 1}}
    merge = {"method": "weighted_sum", "applied": True, "llm_score": 0.0}
    report = {"test_status": "no_pass", "judges": [judge], "metadata": {"score_merge": merge}}
    assert verify_report(bridge, tmp_path, "office", report) == {"reward": 0.0}
    if problem == "rule-only":
        merge.update(applied=False, llm_score=None)
    elif problem == "api-error":
        verdict["metadata"]["error_type"] = "api_error"
    elif problem == "unavailable":
        judge["metadata"]["unavailable"] = True
    elif problem == "missing":
        judge["verdicts"].clear()
    elif problem == "abstain":
        verdict["status"] = "abstain"
    elif problem == "wrong-score":
        merge["llm_score"] = 1.0
    elif problem == "judge-error":
        judge["errors"] = ["unavailable"]
    else:
        report["judges"].clear()
    with pytest.raises(RuntimeError, match="Office"):
        verify_report(bridge, tmp_path, "office", report)


def test_an_office_build_failure_is_still_flagged_for_inspection(bridge, tmp_path):
    report = {"test_status": "build_error"}
    assert verify_report(bridge, tmp_path, "office", report) == {"reward": 0.0, "wb_build_error": 1}


@pytest.mark.parametrize("kind", ["llm", "vlm"])
@pytest.mark.parametrize("metadata", [{"verdict_parse_strategy": "none"},
                                      {"verdict_parse_strategy": "clarifier_unclear"},
                                      {"parse_error": "invalid meta_json"}])
def test_a_model_parse_failure_is_not_a_negative_web_verdict(bridge, tmp_path, web_report, kind, metadata):
    """The native fallback keeps a normal source and records fail even without a parsed verdict."""
    d = web_report["diagnostics"]
    d["plan"]["vlm_item_count"] = int(kind == "vlm")
    item = d["eval_report"]["dimensions"]["_penalty"]["items"][1]
    item.update(source=kind, judge_type=kind, status="fail", judge_meta=metadata)
    with pytest.raises(RuntimeError, match="Web"):
        verify_report(bridge, tmp_path, "web", web_report)
    item["judge_meta"] = {"verdict_parse_strategy": "json_retry"}
    assert verify_report(bridge, tmp_path, "web", web_report) == {"reward": 0.0}
