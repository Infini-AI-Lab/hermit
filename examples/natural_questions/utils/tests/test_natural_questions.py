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
    assert gold == {"long": [1], "short": [[[8, 9]]], "num_candidates": 2, "num_tokens": 12}


@pytest.fixture
def score(tmp_path, monkeypatch):
    rows = {"single": annotation([0], [0]), "empty": annotation([1, -1, -1, -1, -1], [1, -1, -1, -1, -1]),
            "val_null": annotation([-1], [-1]), "val_yes": annotation([1], [1]),
            "duplicate": annotation([1, 1, -1, -1, -1], [[(2, 4), (2, 4)], [(2, 4)], -1, -1, -1]),
            "multiple": annotation([0, 1, -1, -1, -1], [[(2, 4), (8, 9)], [(5, 7)], -1, -1, -1]),
            "passage": annotation([0, 0, -1, -1, -1], [1, -1, -1, -1, -1])}
    write(tmp_path, {"train": ["single"], "val": ["val_null", "val_yes"],
                     "test": ["empty", "multiple", "passage", "duplicate"]},
          ((k, "question", dict(prepare.references(v), num_candidates=2, num_tokens=9)) for k, v in rows.items()))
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


def test_spans_are_sets_within_each_annotation_but_votes_count_annotators(score):
    gold = prepare.references(annotation([0, 1], [[(2, 4), (2, 4)], [(5, 7)]]))
    assert gold["short"] == [[[2, 4]], [[5, 7]]]
    assert not prepare.references(annotation([0, -1], [[(2, 4), (2, 4)], -1]))["short"]
    assert score("duplicate", {"long": 1, "short": [[2, 4]]})["short"]["hit"]
    assert score("multiple", {"long": 0, "short": [[8, 9], [2, 4], [8, 9]]})["score"] == 1


def test_validation_returns_only_the_score_for_every_outcome(score):
    for tid, reply, expected in [
        ("val_null", {"long": None, "short": None}, 1),
        ("val_yes", {"long": None, "short": "yes"}, 0.5),
        ("val_yes", "broken", 0),
    ]:
        assert score(tid, reply) == {"score": expected}
    assert "Reference" in score("single", "")["feedback"]
    assert score("empty", {"long": None, "short": None})["long"]["gold"] is False


@pytest.mark.parametrize("answer", ["", "no answer", {}, {"short": None}, {"long": False, "short": None},
                                    {"long": None, "short": []}, {"long": None, "short": [[4, 4]]},
                                    {"long": 2, "short": None}, {"long": None, "short": [[8, 10]]}])
def test_invalid_replies_do_not_earn_credit_for_abstaining(score, answer):
    result = score("empty", answer)
    assert not result["valid"] and result["score"] == 0


def test_corpus_f1_counts_positive_matches_and_excludes_true_negatives(score):
    decisions = [score("multiple", {"long": 0, "short": [[5, 7]]}), score("empty", {"long": None, "short": None}),
                 score("passage", {"long": None, "short": "yes"})]
    rows = [{"id": str(i), "repeat": 1, "status": "ok", "judge": {"extra": v}} for i, v in enumerate(decisions)]
    summary = {"tasks": 3, "repeats": 1, "errors": 0}
    results = report.report(rows, summary)
    assert results["long"] == {"precision": 1, "recall": 0.5, "f1": pytest.approx(2 / 3)}
    assert results["short"] == {"precision": 0.5, "recall": 1, "f1": pytest.approx(2 / 3)}
    with pytest.raises(ValueError, match="failed evaluation"):
        report.report([dict(rows[0], status="error")], summary)
    with pytest.raises(ValueError, match="failed evaluation"):
        report.report(rows, dict(summary, errors=1))


def test_f1_requires_a_complete_evaluation_with_one_row_per_task_and_repeat(tmp_path, score):
    decision = score("multiple", {"long": 0, "short": [[5, 7]]})
    rows = [{"id": tid, "repeat": repeat, "status": "ok", "judge": {"extra": decision}}
            for tid in ("a", "b") for repeat in (1, 2)]
    path = tmp_path / "results.jsonl"

    def read(records):
        path.write_text("".join(json.dumps(row) + "\n" for row in records))
        return report.report_file(path)

    with pytest.raises(FileNotFoundError, match="summary.json"):
        read(rows)
    (tmp_path / "summary.json").write_text(json.dumps({"tasks": 2, "repeats": 2, "errors": 0}))
    result = read(reversed(rows))
    assert (result["questions"], result["repeats"], result["long"]["f1"]) == (2, 2, 1)
    for incomplete in ([], rows[:1], rows[:-1], [*rows[:-1], dict(rows[-1], id="c")]):
        with pytest.raises(ValueError, match="Expected 2 tasks"):
            read(incomplete)
    with pytest.raises(ValueError, match="Duplicate"):
        read([*rows[:-1], rows[0]])
    with pytest.raises(ValueError, match="Invalid repeat"):
        read([*rows[:-1], dict(rows[-1], repeat=3)])


def test_stale_private_data_fails_closed_instead_of_disclosing_validation_labels(tmp_path, monkeypatch):
    private = tmp_path / "data/.private"
    private.mkdir(parents=True)
    (private / "old.json").write_text(json.dumps({"training": False, "long": [], "short": []}))
    monkeypatch.setattr(judge, "__file__", str(tmp_path / "judge.py"))
    with pytest.raises(ValueError, match="prepare.py"):
        judge.score({"id": "old"}, SimpleNamespace(output=""))
