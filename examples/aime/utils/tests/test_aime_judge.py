"""AIME's judge (utils/benchmark/judge.py) as the run calls it, `score(task row, output)`: it reads prepare.py's
references once, from a private folder (a temporary one here, since no reference is committed), and scores with the
shared integer comparison."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

JUDGE = Path(__file__).resolve().parents[1] / "benchmark" / "judge.py"


@pytest.fixture
def judge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(JUDGE.parents[3]))
    (tmp_path / "judge.py").write_text(JUDGE.read_text())
    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/train.txt").write_text("")
    (tmp_path / "splits/test.txt").write_text("aime2025-01\n")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private/answers.jsonl").write_text(json.dumps(
        {"id": "aime2025-01", "split": "test", "answer": "70"}) + "\n")
    spec = importlib.util.spec_from_file_location("aime_judge", tmp_path / "judge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_judge_scores_the_boxed_answer_against_prepares_reference(judge):
    right = judge.score({"id": "aime2025-01"}, SimpleNamespace(output={"answer": "070"}))
    wrong = judge.score({"id": "aime2025-01"}, SimpleNamespace(output={"answer": "71"}))
    assert (right["score"], wrong["score"]) == (1.0, 0.0) and "70" not in wrong["feedback"]


@pytest.mark.parametrize("given", [r"70\%", "71=70", "70.0", "7*10"])
def test_aime_requires_a_boxed_integer(judge, given):
    result = judge.score({"id": "aime2025-01"}, SimpleNamespace(output={"answer": given}))
    assert result == {"score": 0.0, "answered": True, "feedback": "incorrect"}
