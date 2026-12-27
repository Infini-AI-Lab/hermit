"""Check readiness with synthetic result rows and an optional pinned metadata checkout."""
import os
from pathlib import Path

import pytest

from examples.harvey_lab.utils.prepare import HERE
from examples.harvey_lab.utils.readiness import training_ids, training_scores, workload


def record():
    rewards = {"judges": 2, "criteria": 50, "reward": .5, "criterion_rate": .8}
    return {"id": min(training_ids()), "status": "ok", "output": "private submission",
            "judge": {"feedback": "private explanation", "extra": {"trial_dir": "/private", "rewards": rewards}}}


def test_only_train_aggregate_scores_leave_private_results():
    row = record()
    assert training_scores([row, dict(row, status="judge_error"), dict(row, outcome={"unscored": True})]) == [
        {"id": row["id"], "reward": .5, "criterion_rate": .8}]
    incomplete = dict(row, judge={"score": 0, "extra": {"rewards": {"judge_error": 1}}})
    assert training_scores([incomplete]) == []
    broken = dict(row, judge={"score": 0, "extra": {"rewards": None, "failure_cause": "context_over_limit"}})
    assert training_scores([broken]) == [{"id": row["id"], "reward": 0, "criterion_rate": 0}]    # as summarize counts it
    row["judge"]["extra"]["rewards"]["private"] = 1
    with pytest.raises(ValueError, match="unexpected reward"):
        training_scores([row])


@pytest.mark.parametrize("split", ["val", "test"])
def test_held_out_scores_are_refused(split):
    other = (HERE / "splits" / f"{split}.txt").read_text().splitlines()[0]
    with pytest.raises(ValueError, match="only locked"):
        training_scores([record(), dict(record(), id=other)])


def test_pinned_workload():
    if not os.getenv("HARVEY_LAB_METADATA"):
        pytest.skip("requires pinned metadata checkout")
    result = list(workload(Path(os.environ["HARVEY_LAB_METADATA"])))
    assert [(r["split"], r["tasks"], r["single"], r["dual"]) for r in result] == [
        ("train", 60, 4087, 8174), ("val", 30, 1583, 3166), ("test", 210, 11672, 23344),
        ("all", 2010, 114394, 228788), ("heldout", 1856, 104174, 208348)]
