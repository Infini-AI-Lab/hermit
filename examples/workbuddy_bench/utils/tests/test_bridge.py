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
