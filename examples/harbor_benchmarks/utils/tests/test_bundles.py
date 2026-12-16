"""Harbor research splits and frozen bundles.
Small synthetic groupings and encoded LiveCodeBench records cover the converters offline.
Optional tests consume prepared, local samples through the example's bundle checker.
"""
import base64
import json
import os
from pathlib import Path
import pickle
import zlib

import pytest

from examples.harbor_benchmarks.adapters.upstream.convert import check_private_cases
from examples.harbor_benchmarks.bench import grouped_split, ROOT, INFO
from examples.harbor_benchmarks.check import check


class TestResearch:
    def test_livecodebench_rejects_missing_or_malformed_private_cases(self):
        cases = [{"input": "1", "output": "2"}]
        encoded = base64.b64encode(zlib.compress(pickle.dumps(json.dumps(cases), protocol=4))).decode()
        for value in (cases, json.dumps(cases), encoded):
            check_private_cases(value, "example")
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


SMOKE = Path(os.environ.get("HARBOR_BENCHMARK_SMOKE", ROOT / "build/smoke"))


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
            assert private["private_test_cases"]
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
