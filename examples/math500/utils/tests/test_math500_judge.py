"""MATH-500's judge (utils/benchmark/judge.py) as the run calls it, `score(task row, output)`: it reads prepare.py's
references once, from a private folder (a temporary one here, since no reference is committed), and scores with the
shared grader. Math-Verify itself is used, so the test skips without it."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("math_verify", reason="python -m pip install -r examples/math_grading/requirements.txt")

JUDGE = Path(__file__).resolve().parents[1] / "benchmark" / "judge.py"


@pytest.fixture
def judge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(JUDGE.parents[3]))
    (tmp_path / "judge.py").write_text(JUDGE.read_text())
    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/train.txt").write_text("")
    (tmp_path / "splits/test.txt").write_text("test-algebra-1\n")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private/answers.jsonl").write_text(json.dumps(
        {"id": "test-algebra-1", "split": "test", "answer": "\\frac{1}{2}"}) + "\n")
    spec = importlib.util.spec_from_file_location("math500_judge", tmp_path / "judge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_judge_scores_the_boxed_answer_against_prepares_reference(judge):
    right = judge.score({"id": "test-algebra-1"}, SimpleNamespace(output={"answer": "0.5"}))
    wrong = judge.score({"id": "test-algebra-1"}, SimpleNamespace(output={"answer": "0.4"}))
    assert (right["score"], wrong["score"]) == (1.0, 0.0) and "\\frac{1}{2}" not in wrong["feedback"]


def test_a_boxed_false_statement_does_not_match_its_numeric_prefix(judge):
    reply = judge.grade.answer(r"\boxed{0.5\text{ = 9}}", {})
    result = judge.score({"id": "test-algebra-1"}, SimpleNamespace(output=reply))
    assert result["score"] == 0.0


@pytest.mark.parametrize("reference, given", [
    ("0", r"0\quad\text{ or 9}"), ("0", r"0\quad\text{ = 9}"), ("0", r"0\mathsf{ or 9}"),
    (r"8\text{ dollars}", r"8\text{ cents}"), (r"8\text{ km}", r"8\text{ cm}"),
    (r"8\text{ cm}^2", r"8\text{ cm}"), ("0 cm", "0 cm^4"),
])
def test_boxed_alternatives_and_conflicting_measurements_score_zero(judge, reference, given):
    judge._answers["test-algebra-1"]["answer"] = reference
    reply = judge.grade.answer(r"\boxed{" + given + "}", {})
    result = judge.score({"id": "test-algebra-1"}, SimpleNamespace(output=reply))
    assert result["score"] == 0.0


@pytest.mark.parametrize("reference, given, expected", [
    ("5", r"2+3\mathit{m}", 0), ("5", "2+3 m", 0), ("8", r"8\mathit{m}", 0),
    ("0", "0 OR 9", 0), ("0", "0 And 9", 0), ("0 cm", "0 km/h", 0),
    ("0 cm", r"0\,{km}", 0), ("0 cm", "0 cm^{+1}", 1), ("0 cm", "0 cm^{01}", 1),
    ("0", r"\frac{0}{2}", 1), ("0", "1-1", 1), ("2x+2", "2(x+1)", 1), ("0 cm", "x=0 km/h", 0),
])
def test_only_a_numeric_measurement_can_omit_its_unit(judge, reference, given, expected):
    judge._answers["test-algebra-1"]["answer"] = reference
    reply = judge.grade.answer(r"\boxed{" + given + "}", {})
    result = judge.score({"id": "test-algebra-1"}, SimpleNamespace(output=reply))
    assert result["score"] == expected
