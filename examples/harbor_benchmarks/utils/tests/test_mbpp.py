"""MBPP and MBPP+ Harbor task preparation and MBPP scoring.
Synthetic doubling problems exercise split selection and the generated verifier's worker.
"""
import gzip
import json

import pytest

from examples.harbor_benchmarks.adapters.mbpp import prepare
from examples.harbor_benchmarks.adapters.mbpp.verify import grade


def original(task_id):
    return {
        "task_id": task_id, "text": "Double an integer.",
        "code": "def twice(x): return x + x\n# private-reference",
        "test_setup_code": "a = 3",
        "test_list": ["assert twice(a) == 6", "assert twice(0) == 0", "assert twice(-1) == -2"],
        "challenge_test_list": ["assert False"],
    }


class TestMBPPTests:
    @pytest.fixture(autouse=True)
    def workspace(self, tmp_path):
        self.root = tmp_path
        self.tasks = self.root / "tasks"
        self.tasks.mkdir()
        self.source = self.root / "google.jsonl"

    def write(self, *ids):
        self.source.write_text("".join(json.dumps(original(i)) + "\n" for i in ids))

    def test_mbpp_uses_official_split_boundaries_and_excludes_prompt_examples(self):
        self.write(1, 10, 11, 510, 511, 600, 601, 974)
        assert prepare(self.source, self.tasks) == {
            "train": ["mbpp-601", "mbpp-974"],
            "val": ["mbpp-511", "mbpp-600"],
            "test": ["mbpp-11", "mbpp-510"],
        }

    def test_an_mbpp_smoke_test_keeps_public_examples_and_hides_the_solution(self):
        self.write(11, 12, 13, 511, 601)
        result = prepare(self.source, self.tasks, limit=3)
        assert list(map(len, result.values())) == [1, 1, 1]
        task = self.tasks / "mbpp-11"
        prompt = (task / "instruction.md").read_text()
        assert "assert twice(a)" in prompt
        assert "a = 3" in prompt
        assert "private-reference" not in prompt
        assert "private-reference" not in (task / "tests/problem.json").read_text()
        assert [x.name for x in (task / "environment").iterdir()] == ["Dockerfile"]

    def test_only_the_complete_correct_mbpp_solution_earns_reward(self):
        self.write(11)
        prepare(self.source, self.tasks)
        task = self.tasks / "mbpp-11"
        logs = self.root / "logs"
        answer = self.root / "answer.py"
        for solution, reward in [
            (None, "0"), ("def twice(x): return 6", "0"), ("exit()", "0"),
            ("raise SystemExit(0)", "0"), ("", "0"), ("not python!", "0"),
            ((task / "solution/reference.py").read_text(), "1"),
        ]:
            if solution is not None:
                answer.write_text(solution)
            grade(task / "tests/problem.json", answer, logs)
            assert (logs / "reward.txt").read_text().strip() == reward, solution

    def test_plus_is_a_distinct_evaluation_suite(self):
        record = {
            "task_id": "Mbpp/793", "entry_point": "twice", "prompt": '"""Double an integer."""\n',
            "canonical_solution": original(11)["code"], "atol": 0,
            "base_input": [[2]], "plus_input": {},
        }
        source = self.root / "plus.jsonl.gz"
        with gzip.open(source, "wt", encoding="utf-8") as handle:
            handle.write(json.dumps(record))
        assert prepare(source, self.tasks) == {
            "train": [], "val": [], "test": ["mbppplus-793"],
        }
        task = self.tasks / "mbppplus-793"
        assert "private-reference" not in (task / "instruction.md").read_text()
        assert json.loads((task / "tests/problem.json").read_text())["plus_input"] == []

    def test_invalid_or_duplicate_mbpp_ids_leave_no_partial_tasks(self):
        for ids in ((1, 2), (975,), (11, 11), ("../unsafe",), ()):
            self.write(*ids)
            with pytest.raises(ValueError):
                prepare(self.source, self.tasks)
        assert list(self.tasks.iterdir()) == []
