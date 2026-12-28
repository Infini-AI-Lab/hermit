"""Synthetic original-NQ annotations cover token offsets, votes, abstentions and corpus scoring."""
import json
from types import SimpleNamespace

import pytest

from examples.natural_questions.utils.benchmark import judge, prepare, report
from examples.reading_qa.prepare import write


def annotation(longs, shorts):
    return {"long_answer": [{"candidate_index": i} for i in longs],
            "yes_no_answer": [s if isinstance(s, int) else -1 for s in shorts],
            "short_answers": [{"start_token": [a for a, _ in s], "end_token": [b for _, b in s]}
                              if isinstance(s, list) else {"start_token": [], "end_token": []} for s in shorts]}


def test_the_whole_document_including_unmarked_text_and_all_candidates_is_numbered_without_gold():
    row = {"document": {"tokens": {"token": "Title <P> v w x y </P> <P> z 1 2 </P>".split()}},
           "long_answer_candidates": {"start_token": [1, 7], "end_token": [7, 12]},
           "question": {"text": "Which?"}, "id": "-42", "annotations": annotation([1], [[(8, 9)]])}
    tid, prompt, gold = prepare.example(row)
    assert tid == "-42"
    assert prompt == ("## Document\n\n[0] Title [C0:1-7] <P> v w x y </P> [C1:7-12] <P> z 1\n"
                      "[10] 2 </P>\n\n## Question\n\nWhich?")
    assert gold == {"long": [1], "short": [[[8, 9]]]}


@pytest.fixture
def score(tmp_path, monkeypatch):
    rows = {"single": annotation([0], [0]), "empty": annotation([1, -1, -1, -1, -1], [1, -1, -1, -1, -1]),
            "multiple": annotation([0, 1, -1, -1, -1], [[(2, 4), (8, 9)], [(5, 7)], -1, -1, -1]),
            "passage": annotation([0, 0, -1, -1, -1], [1, -1, -1, -1, -1])}
    write(tmp_path, {"train": ["single"], "test": ["empty", "multiple", "passage"]},
          ((k, "question", prepare.references(v)) for k, v in rows.items()))
    monkeypatch.setattr(judge, "__file__", str(tmp_path / "judge.py"))

    def run(tid, reply):
        if isinstance(reply, dict):
            reply = "<answer>" + json.dumps(reply) + "</answer>"
        return judge.score({"id": tid}, SimpleNamespace(output=reply))
    return run


def test_votes_are_independent_and_accept_any_complete_span_set(score):
    assert score("single", {"long": 0, "short": "no"})["score"] == 1
    assert score("single", {"long": 0, "short": "yes"})["score"] == 0.5
    assert score("multiple", {"long": 1, "short": [[8, 9], [2, 4]]})["score"] == 1
    assert score("multiple", {"long": 0, "short": [[5, 7]]})["score"] == 1
    assert score("multiple", {"long": 0, "short": [[2, 4]]})["score"] == 0.5
    assert score("passage", {"long": 0, "short": None})["score"] == 1
    assert score("empty", {"long": None, "short": None})["score"] == 1
    assert "Reference" not in score("multiple", "")["feedback"]


@pytest.mark.parametrize("answer", ["", "no answer", {}, {"short": None}, {"long": False, "short": None},
                                    {"long": None, "short": []}, {"long": None, "short": [[4, 4]]}])
def test_invalid_replies_do_not_earn_credit_for_abstaining(score, answer):
    result = score("empty", answer)
    assert not result["valid"] and result["score"] == 0


def test_corpus_f1_counts_positive_matches_and_excludes_true_negatives(score):
    decisions = [score("multiple", {"long": 0, "short": [[5, 7]]}), score("empty", {"long": None, "short": None}),
                 score("passage", {"long": None, "short": "yes"})]
    results = report.report({"status": "ok", "judge": {"extra": v}} for v in decisions)
    assert results["long"] == {"precision": 1, "recall": 0.5, "f1": pytest.approx(2 / 3)}
    assert results["short"] == {"precision": 0.5, "recall": 1, "f1": pytest.approx(2 / 3)}
    with pytest.raises(ValueError, match="failed evaluation"):
        report.report([{"status": "error", "id": "bad"}])
