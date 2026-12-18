"""Harbor research splits and frozen bundles.
Small synthetic groupings and encoded LiveCodeBench records cover the converters offline.
Optional tests consume prepared, local samples through the example's bundle checker.
"""
import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
import pickle
import subprocess
import sys
import zlib

import pytest

from hermit.config import Config
from hermit.task.benchmark import Benchmark
from hermit.task import RunOutput
from hermit.task.verify import environment

from examples.harbor_benchmarks.adapters.upstream.convert import check_private_cases, stage_desktop_rewards
from examples.harbor_benchmarks.bench import grouped_split, ROOT, INFO
from examples.harbor_benchmarks.check import check
from examples.harbor_benchmarks.checks.verdict import require_score


class TestResearch:
    def test_livecodebench_rejects_missing_or_malformed_private_cases(self):
        cases = [{"input": "1", "output": "2"}]
        encoded = base64.b64encode(zlib.compress(pickle.dumps(json.dumps(cases), protocol=4))).decode()
        for value in (cases, json.dumps(cases), encoded):
            assert check_private_cases(value, "example") == cases
        for value in (None, "[]", "bad encoding", [{}], encoded[:15]):
            with pytest.raises(ValueError):
                check_private_cases(value, "example")

    def test_a_repository_or_application_never_spans_research_splits(self):
        for name in ("swebench_multilingual", "osworld"):
            groups = {"x": "a", "y": "a", "z": "b", "u": "c", "a": "c"}
            result = grouped_split(groups, name)
            assert all(result.values())
            assert len(result) == 3
            assert any("x" in v and "y" in v for v in result.values())
            assert any("u" in v and "a" in v for v in result.values())

    def test_livecodebench_holds_out_the_latest_contests(self):
        groups = {"late": "2025-03-01", "early": "2025-01-01", "middle": "2025-02-01"}
        assert grouped_split(groups, "livecodebench") == {"train": ["early"], "val": ["middle"], "test": ["late"]}

    def test_a_research_split_requires_three_distinct_groups(self):
        with pytest.raises(ValueError):
            grouped_split({"x": "a", "y": "a", "z": "b"}, "swebench_multilingual")


@pytest.mark.parametrize("status", ["timeout", "agent_error", "ok"])
def test_a_zero_without_an_actual_reward_cannot_pass_a_negative_control(status):
    verdict = {"status": status, "reward": None, "rewards": None}
    judge = environment({}, RunOutput(output=None, extra={"verified": verdict}))
    assert judge.score == 0
    record = {"status": "ok", "judge": asdict(judge), "pipeline_extra": {"status": status}}
    with pytest.raises(AssertionError):
        require_score(record, 0)
    record["judge"]["extra"].update(status="ok", rewards={"reward": 0.0})
    record["pipeline_extra"]["status"] = "ok"
    require_score(record, 0)


@pytest.mark.parametrize("exit_code", [0, 1])
def test_osworld_only_publishes_zero_when_grading_completed(tmp_path, exit_code):
    # The upstream verifier can write a zero before exiting with an error.
    script = tmp_path / "test.sh"
    script.write_text("set -euo pipefail\necho 0 > /logs/verifier/reward.txt\n"
                      "echo '{}' > /logs/verifier/reward.json\n" + ("false\n" if exit_code else "true\n"))
    stage_desktop_rewards(script)
    script.write_text(script.read_text().replace("/logs/verifier/", "./"))
    result = subprocess.run(["bash", script], cwd=tmp_path)
    assert result.returncode == exit_code
    for ext in ("json", "txt"):
        assert (tmp_path / f"reward.{ext}").exists() == (exit_code == 0)


SMOKE = Path(os.environ.get("HARBOR_BENCHMARK_SMOKE", ROOT / "build/smoke"))


@pytest.mark.skipif(not (ROOT / ".local/venv/bin/harbor").is_file(), reason="requires the example's Harbor runtime")
def test_a_partial_export_with_no_validation_stays_evaluation_only(tmp_path):
    source = tmp_path / "manifest.json"
    source.write_text(json.dumps([
        {"env": "reach-v3", "split": "train", "seeds": [1]},
        {"env": "sweep-v3", "split": "test", "seeds": [2]},
    ]))
    out = tmp_path / "generated"
    subprocess.run([sys.executable, ROOT / "bench.py", "metaworld", "--source", source,
                    "--out", out], check=True)
    check(out)
    assert json.loads((out / "manifest.json").read_text())["evolver"] == "eval-only"
    assert (out / "splits/test.txt").read_text().splitlines() == ["metaworld-sweep-v3"]


@pytest.mark.skipif(not all((SMOKE / name).is_dir() for name in INFO), reason="needs all eight generated samples")
class TestIntegration:
    @pytest.mark.parametrize("name", INFO)
    def test_the_sample_bundle_matches_its_frozen_manifest(self, name, capsys):
        check(SMOKE / name)
        assert f"{name}:" in capsys.readouterr().out

    def test_private_cases_and_evaluators_stay_out_of_agent_inputs(self):
        for task in (SMOKE / "livecodebench/tasks").iterdir():
            public = json.loads((task / "environment/tests/config.json").read_text())
            private = json.loads((task / "tests/config.json").read_text())
            assert "private_test_cases" not in public
            assert isinstance(private["private_test_cases"], list) and private["private_test_cases"]
            assert public["public_test_cases"] == private["public_test_cases"]
        for task in (SMOKE / "osworld/tasks").iterdir():
            assert "evaluator" not in json.loads(
                (task / "environment/desktop/tests/osworld_task.json").read_text())
            assert "evaluator" in json.loads((task / "tests/osworld_task.json").read_text())

    def test_the_swe_verifier_preserves_python_source_and_checks_grading_completion(self):
        for task in (SMOKE / "swebench_multilingual/tasks").iterdir():
            script = (task / "tests/test.sh").read_text()
            parser = script.split("cat > parser.py <<'EOF'\n", 1)[1].split("\nEOF\n", 1)[0]
            compile(parser, "parser.py", "exec")
            assert "grading did not finish" in script


@pytest.mark.skipif(not (ROOT / ".local/venv/bin/harbor").is_file(), reason="requires the example's Harbor runtime")
def test_a_frozen_plan_cannot_be_overwritten_or_reused_after_a_bundle_edit(tmp_path):
    out = tmp_path / "meta"
    frozen = tmp_path / "plan.json"
    subprocess.run([sys.executable, ROOT / "bench.py", "metaworld", "--source",
                    ROOT / "adapters/metaworld/ml45.json", "--out", out], check=True)
    subprocess.run([sys.executable, ROOT / "check.py", out, "--freeze", frozen], check=True)
    assert json.loads(frozen.read_text())["counts"] == {"train": 40, "val": 5, "test": 5}
    with pytest.raises(FileExistsError):
        check(out, freeze=frozen)
    notes = out / "task-info/notes.txt"
    notes.write_text("Additional learner input")
    with pytest.raises(ValueError, match="task-info"):
        check(out, results=frozen)
    notes.unlink()
    (out / "task-info/README.md").write_text("Changed instructions")
    with pytest.raises(ValueError, match="frozen plan"):
        check(out, results=frozen)


@pytest.mark.skipif(not (ROOT / ".local/venv/bin/harbor").is_file(), reason="requires the example's Harbor runtime")
def test_default_mbpp_panel_freezes_against_all_source_ids_and_detects_replacement(tmp_path):
    source = tmp_path / "google.jsonl"
    source.write_text("".join(json.dumps(dict(task_id=i, text="Set x to one.", code="x = 1",
                                              test_list=["assert x == 1"])) + "\n" for i in range(11, 975)))
    out = tmp_path / "bundle"
    subprocess.run([sys.executable, ROOT / "bench.py", "mbpp", "--source", source, "--out", out], check=True)
    frozen = tmp_path / "plan.json"
    check(out, freeze=frozen)
    record = json.loads(frozen.read_text())
    assert record["protocol"] == "panel-v1 / adapter split"
    assert record["counts"] == {"train": 50, "val": 24, "test": 100}
    assert "splits/full_test.txt" in record["sha256"]
    assert len(list((out / "tasks").iterdir())) == 964
    inventory = out / "splits/full_test.txt"
    pool = inventory.read_text().splitlines()
    assert len(pool) == 500
    cfg = Config.load(out / "run.yaml", ["data.test=splits/full_test.txt", "trainer.run_name=mbpp-full-baseline"])
    assert Benchmark.from_config(cfg).splits["test"] == pool
    assert cfg.run_name() == "mbpp-full-baseline"
    pool.remove((out / "splits/test.txt").read_text().splitlines()[0])
    inventory.write_text("".join(k + "\n" for k in pool))
    with pytest.raises(ValueError, match="panel"):
        check(out, results=frozen)
