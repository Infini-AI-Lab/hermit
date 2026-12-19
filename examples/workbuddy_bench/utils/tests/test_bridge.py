"""Test the example bridge without installing Harbor in Hermit's interpreter."""
import asyncio
import importlib.util
import json
from pathlib import Path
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


def test_mounted_transfer(bridge, tmp_path):
    async def download_dir(source_dir, target_dir):
        (target_dir / "reward.json").write_text('{"overall":0.75}')

    sync = bridge._Sync(SimpleNamespace(download_dir=download_dir))
    assert not sync.capabilities.mounted
    asyncio.run(sync.download_dir("/logs/verifier", tmp_path))
    assert json.loads((tmp_path / "reward.json").read_text())["overall"] == .75


@pytest.mark.parametrize("status", ["pass", "no_pass", "judge_error", "build_error"])
def test_numeric_result_is_not_enough(bridge, tmp_path, status):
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
def test_no_implicit_judge(bridge, tmp_path, subset):
    verifier = bridge.WorkBuddyVerifier()
    task = tmp_path / f"wb-bench-{subset}-v1.0/tasks/example"
    verifier.task = SimpleNamespace(paths=SimpleNamespace(task_dir=task))
    verifier.verifier_env = verifier.override_env = {}
    with pytest.raises(RuntimeError, match="proxy"):
        asyncio.run(verifier.verify())
