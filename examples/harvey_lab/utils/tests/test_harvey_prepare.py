"""Exercise LAB preparation with synthetic matters and Hermit's real public/private task reader."""
import json
from pathlib import Path

import pytest

from examples.harvey_lab.utils.prepare import prepare
from hermit.task.directory import task_config, tasks_of


@pytest.fixture
def matter(tmp_path):
    source = tmp_path / "lab/tasks/estate/review/scenario-01"
    documents = source / "documents/contracts"
    documents.mkdir(parents=True)
    (documents / "lease.docx").write_bytes(b"\x00lease\xff")
    (documents / "task.json").write_bytes(b"attachment")
    task = {
        "title": "Lease review",
        "tags": ["estate"],
        "instructions": "Review the lease.",
        "deliverables": {"memo.docx": "memo.docx", "rates.xlsx": "rates.xlsx"},
        "criteria": [{"id": "C-1", "title": "private title", "match_criteria": "private standard",
                      "deliverables": ["memo.docx"]}],
    }
    (source / "task.json").write_text(json.dumps(task))
    return source


def test_only_the_verifier_receives_the_full_rubric(matter, tmp_path):
    output = tmp_path / "output"
    assert prepare(tmp_path / "lab", output, snapshot=True) == 1
    task, = tasks_of(output).values()
    public = task.given()
    assert public["metadata"]["lab_id"] == "estate/review/scenario-01"
    assert public["metadata"]["tags"] == ["estate"]
    assert public["instruction"].startswith("Review the lease.")
    assert all(name in public["instruction"] for name in ("memo.docx", "rates.xlsx"))
    assert "private" not in json.dumps(public)
    assert task.private["verifier"]["environment_mode"] == "separate"
    assert task_config(output / task.id)["artifacts"] == ["/workspace/output"]
    private = Path(task.private["tests"]) / "task.json"
    assert private.read_bytes() == (matter / "task.json").read_bytes()
    documents = output / task.id / "environment/documents"
    assert (documents / "contracts/lease.docx").read_bytes() == b"\x00lease\xff"
    assert not (documents / "contracts/lease.docx").samefile(matter / "documents/contracts/lease.docx")
    assert not (documents / "task.json").exists()


def test_equal_leaf_names_have_distinct_stable_ids_and_changed_outputs_are_not_overwritten(matter, tmp_path):
    root = tmp_path / "lab"
    other = root / "tasks/another/scenario-01"
    (other / "documents").mkdir(parents=True)
    (other / "task.json").write_bytes((matter / "task.json").read_bytes())
    output = tmp_path / "output"
    assert prepare(root, output, snapshot=True) == 2
    before = {path: path.read_bytes() for path in output.rglob("*") if path.is_file()}
    assert prepare(root, output, snapshot=True) == 2
    assert len(tasks_of(output)) == 2
    assert before == {path: path.read_bytes() for path in output.rglob("*") if path.is_file()}
    instruction = next(output.glob("*/instruction.md"))
    instruction.write_text("user change")
    with pytest.raises(FileExistsError):
        prepare(root, output, snapshot=True)
    assert instruction.read_text() == "user change"


@pytest.mark.parametrize("field,value", [
    ("instructions", " "), ("criteria", []), ("tags", "estate"),
    ("criteria", [{"id": "1", "title": "no standard"}]),
    ("criteria", [{"id": "1", "title": "test", "match_criteria": "test", "deliverables": ["other"]}]),
    ("deliverables", {"../memo": "memo"}), ("deliverables", {"memo": "/tmp/memo"}),
    ("deliverables", {"memo": "dir\\memo"}), ("deliverables", {"memo": ".."}),
])
def test_invalid_tasks_are_rejected_before_publishing_any_files(matter, tmp_path, field, value):
    config = matter / "task.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), field: value}))
    with pytest.raises(ValueError, match="estate/review/scenario-01"):
        prepare(tmp_path / "lab", tmp_path / "output", snapshot=True)
    assert not (tmp_path / "output").exists()


def test_a_link_cannot_expose_the_rubric_as_an_attachment(matter, tmp_path):
    (matter / "documents/attachment").symlink_to(matter / "task.json")
    with pytest.raises(ValueError, match="regular file"):
        prepare(tmp_path / "lab", tmp_path / "output", snapshot=True)


def test_a_hard_link_cannot_expose_private_data(matter, tmp_path):
    (matter / "documents/leak").hardlink_to(matter / "task.json")
    with pytest.raises(ValueError, match="hard-linked"):
        prepare(tmp_path / "lab", tmp_path / "output", snapshot=True)


def test_missing_empty_document_directories_are_detected_on_rerun(matter, tmp_path):
    (matter / "documents/empty").mkdir()
    output = tmp_path / "output"
    prepare(tmp_path / "lab", output, snapshot=True)
    next(output.glob("*/environment/documents/empty")).rmdir()
    with pytest.raises(FileExistsError):
        prepare(tmp_path / "lab", output, snapshot=True)


def test_an_export_requires_explicit_snapshot_mode(matter, tmp_path):
    with pytest.raises(ValueError, match="--snapshot"):
        prepare(tmp_path / "lab", tmp_path / "output")


def test_harbor_parses_a_separate_verifier_and_the_submission_artifact(matter, tmp_path):
    config = pytest.importorskip("harbor.models.task.config", reason="requires Harbor's task parser")
    output = tmp_path / "output"
    prepare(tmp_path / "lab", output, snapshot=True)
    task = config.TaskConfig.model_validate_toml(next(output.glob("*/task.toml")).read_text())
    assert task.verifier.environment_mode == "separate"
    assert task.artifacts == ["/workspace/output"]
