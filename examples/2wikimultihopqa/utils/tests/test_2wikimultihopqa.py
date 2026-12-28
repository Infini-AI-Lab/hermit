"""A made-up 2Wiki row tests the public context, alias expansion and v1.1 answer metrics."""
from importlib import import_module
from types import SimpleNamespace

import pytest

from examples.reading_qa.prepare import write

prepare = import_module("examples.2wikimultihopqa.utils.benchmark.prepare")
judge = import_module("examples.2wikimultihopqa.utils.benchmark.judge")


def test_the_prompt_has_every_paragraph_and_only_training_feedback_identifies_support(tmp_path, monkeypatch):
    row = {"_id": "q", "question": "Where?", "answer": "West Land", "answer_id": "Q7", "type": "inference",
           "context": [["A", ["One.", "Two."]], ["B", ["Three."]]], "supporting_facts": [["A", 1]]}
    tid, prompt, gold = prepare.example(row, {"Q7": ["West-Land", "Westerner"]})
    assert prompt == "## Paragraphs\n\n### A\nOne. Two.\n\n### B\nThree.\n\n## Question\n\nWhere?"
    write(tmp_path, {"train": [tid], "val": ["v"], "test": ["t"]},
          [(i, prompt, gold) for i in ("q", "v", "t")])
    monkeypatch.setattr(judge, "__file__", str(tmp_path / "judge.py"))

    def score(text, task="q"):
        return judge.score({"id": task}, SimpleNamespace(output=text))

    correct = score("Use <answer> tags. <answer>wrong</answer> <answer>The Westerner!</answer>")
    assert correct["score"] == correct["f1"] == 1
    assert correct["tagged"] and correct["type"] == "inference"
    assert correct["feedback"].endswith("A | Two.")
    assert score("WESTLAND")["score"] == 1
    assert score("West")["f1"] == pytest.approx(2 / 3)
    assert score(None)["score"] == score("")["score"] == 0
    for split in ("v", "t"):
        assert score("wrong", split)["feedback"] == "Incorrect."


@pytest.mark.parametrize("word", ["yes", "no", "noanswer"])
def test_closed_answers_never_get_partial_credit(tmp_path, monkeypatch, word):
    ref = {"answer": word, "answers": [word], "type": "comparison"}
    write(tmp_path, {"test": ["q"]}, [("q", "Question?", ref)])
    monkeypatch.setattr(judge, "__file__", str(tmp_path / "judge.py"))
    result = judge.score({"id": "q"}, SimpleNamespace(output=word + " indeed"))
    assert result["score"] == result["f1"] == 0
