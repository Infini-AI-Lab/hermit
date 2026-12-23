"""Exercise the host's preparation and judge preflight on synthetic task directories, without downloading data."""
import json

import pytest

from examples.math_grading.benchmark import prepare, references
from hermit.task import Benchmark


def test_public_tasks_exclude_references_and_split_drift_preserves_the_previous_data(tmp_path):
    splits = {"train": ["a"], "test": ["b"]}
    (tmp_path / "splits").mkdir()
    for name, ids in splits.items():
        (tmp_path / f"splits/{name}.txt").write_text(ids[0] + "\n")
    rows = [dict(id=tid, problem="synthetic", answer="private-marker") for tid in ("a", "b")]

    def write(selection):
        prepare(tmp_path, rows, selection, prompt=str, metadata=lambda row: {})

    with pytest.raises(FileNotFoundError, match="prepare.py"):
        references(tmp_path)
    write(splits)
    with pytest.raises(ValueError, match="selection"):
        write({"train": ["b"], "test": ["a"]})
    tasks = Benchmark.load(tmp_path / "tasks").tasks
    assert set(tasks) == {"a", "b"}
    assert all("private-marker" not in str(t.given()) for t in tasks.values())
    answers, train = references(tmp_path)
    assert train == {"a"} and all(answers[k]["answer"] == "private-marker" for k in tasks)
    private = tmp_path / ".private"
    assert private.stat().st_mode & 0o777 == 0o700
    assert (private / "answers.jsonl").stat().st_mode & 0o777 == 0o600


def test_a_session_that_waits_for_the_plan_is_not_ended_by_its_task(tmp_path):
    """A task's own time limit ends the worker, a usage hold included: the run's remaining sessions would score 0."""
    from hermit.isolate import _deadline

    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/test.txt").write_text("a\n")
    prepare(tmp_path, [dict(id="a", problem="synthetic", answer="marker")], {"test": ["a"]}, prompt=str,
            metadata=lambda row: {})
    task, = Benchmark.load(tmp_path / "tasks").tasks.values()
    assert _deadline(None, task.public) is None


@pytest.mark.parametrize("bad", [[], ["a", "a"], ["a", "unknown"], ["a", "b"]])
def test_a_judge_rejects_missing_duplicate_unknown_or_blank_references(tmp_path, bad):
    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/train.txt").write_text("a\nb\n")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private/answers.jsonl").write_text(
        "".join(json.dumps({"id": k, "split": "train", "answer": "" if k == "b" else "marker"}) + "\n" for k in bad))
    with pytest.raises(ValueError, match="prepare.py"):
        references(tmp_path)


@pytest.mark.parametrize("change", ["swap", "missing"])
def test_the_judge_requires_the_original_split_assignments(tmp_path, change):
    splits = {"train": ["a"], "test": ["b"]}
    (tmp_path / "splits").mkdir()
    train, test = tmp_path / "splits/train.txt", tmp_path / "splits/test.txt"
    train.write_text("a\n")
    test.write_text("b\n")
    rows = [dict(id=tid, problem="synthetic", answer="private-marker") for tid in ("a", "b")]
    prepare(tmp_path, rows, splits, prompt=str, metadata=lambda row: {})
    if change == "swap":
        train.write_text("b\n")
        test.write_text("a\n")
    else:
        (tmp_path / ".private/answers.jsonl").write_text(
            "".join(json.dumps({"id": r["id"], "answer": r["answer"]}) + "\n" for r in rows))
    with pytest.raises(ValueError, match="split"):
        references(tmp_path)
