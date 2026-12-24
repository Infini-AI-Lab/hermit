"""Check LAB sampling with synthetic task families and the published manifests, without network or documents."""
from collections import Counter
import hashlib
import json

import pytest

from examples.harvey_lab.utils.prepare import HERE, LOCK, check_blob, prepare, task_id
from examples.harvey_lab.utils.sampling import area, families, manifests, sample
from hermit.task.directory import tasks_of


def test_proportional_sampling_is_stable_under_reordered_inputs_and_uses_the_seed():
    inputs = {f"{label}/task-{number}": f"{label}-{number}"
              for label, count in (("small", 10), ("large", 30)) for number in range(count)}
    splits = sample(inputs, 20)
    assert splits == sample(dict(reversed(inputs.items())), 20, 42)
    assert splits != sample(inputs, 20, 43)
    assert {key: len(names) for key, names in splits.items()} == {"train": 4, "val": 2, "test": 14}
    selected = [name for names in splits.values() for name in names]
    assert len(set(selected)) == 20
    assert Counter(map(area, selected)) == {"small": 5, "large": 15}


def test_scenario_and_shared_input_links_are_transitive_even_through_an_unsampled_sibling():
    inputs = {"ma/review/scenario-01": "one", "ma/review/scenario-02": "two", "tax/review": "two"}
    related = set(inputs)
    inputs.update({f"other/{number}": str(number) for number in range(37)})
    groups = families(inputs)
    assert len({groups[name] for name in related}) == 1
    for size in (20, 40):
        splits = sample(inputs, size)
        assert sum(bool(related.intersection(names)) for names in splits.values()) == 1


@pytest.mark.parametrize("size", [-10, 0, 9, 30])
def test_an_unrepresentable_size_is_not_silently_rounded(size):
    with pytest.raises(ValueError, match="multiple of 10"):
        sample({str(number): str(number) for number in range(20)}, size)


def test_one_oversized_family_does_not_get_split_to_force_the_ratio():
    with pytest.raises(ValueError, match="whole families"):
        sample({f"firm/{number}": "shared" for number in range(10)}, 10)


def test_locked_ids_cover_the_selection_once_and_keep_scenarios_and_the_shared_dms_together():
    path = HERE / "splits"
    selected = (path / "selected.txt").read_text().splitlines()
    mapping = {task_id(name): name for name in selected}
    assert len(mapping) == len(selected) == LOCK["sample_size"]
    splits = {key: [mapping[uid] for uid in (path / f"{key}.txt").read_text().splitlines()]
              for key in ("train", "val", "test")}
    assert [len(names) for names in splits.values()] == [60, 30, 210]
    assert sorted(name for names in splits.values() for name in names) == selected
    assert len(set(map(area, splits["test"]))) == 27
    groups = families({name: "dms" if area(name) == "firm-knowledge" else name for name in selected})
    owners = {}
    for key, names in splits.items():
        for name in names:
            assert owners.setdefault(groups[name], key) == key
    for name, data in manifests(splits).items():
        assert (path / name).read_bytes() == data
        assert hashlib.sha256(data).hexdigest() == LOCK["split_sha256"][name]


def test_prepare_can_select_a_shared_corpus_without_copying_other_tasks(tmp_path):
    root = tmp_path / "lab"
    firm = root / "tasks/firm-knowledge"
    shared = firm / "dms/matters"
    shared.mkdir(parents=True)
    (shared / "note.txt").write_text("public")
    task = {"title": "Search", "instructions": "Find notes", "docs_dir": "../../dms",
            "deliverables": {"memo": "memo"},
            "criteria": [{"id": "1", "title": "Note", "match_criteria": "private"}]}
    for number in ("001", "002"):
        source = firm / "tasks" / number
        source.mkdir(parents=True)
        (source / "task.json").write_text(json.dumps(task))
    selection = tmp_path / "selected.txt"
    selection.write_text("firm-knowledge/tasks/001\n")
    output = tmp_path / "output"
    assert prepare(root, output, snapshot=True, selection=selection) == 1
    assert next(output.glob("*/environment/documents/matters/note.txt")).read_text() == "public"
    (firm / "tasks/001/task.json").write_text(json.dumps({**task, "docs_dir": "../../private"}))
    with pytest.raises(ValueError, match="docs_dir"):
        prepare(root, output, snapshot=True, selection=selection)


def test_blob_verification_rejects_modified_or_untracked_input():
    expected = hashlib.sha1(b"blob 4\0data").hexdigest()
    check_blob(b"data", expected, "task.json")
    for digest in (None, expected):
        with pytest.raises(ValueError, match="locked release"):
            check_blob(b"edit", digest, "task.json")


def test_contract_instructions_without_a_map_do_not_inherit_rubric_hints(tmp_path):
    root = tmp_path / "lab"
    source = root / "tasks/contracts/banking/draft"
    (source / "documents").mkdir(parents=True)
    task = {"title": "Draft", "instructions": "Draft an agreement.\n### Output:\ndraft.docx",
            "criteria": [{"id": "1", "title": "Review", "match_criteria": "private"}]}
    (source / "task.json").write_text(json.dumps(task))
    output = tmp_path / "output"
    prepare(root, output, snapshot=True)
    converted, = tasks_of(output).values()
    assert converted.public["instruction"].startswith(task["instructions"])
    assert converted.public["metadata"]["deliverables"] == {}
    assert "private" not in json.dumps(converted.given())


def test_duplicate_or_missing_selected_ids_do_not_publish_a_partial_dataset(tmp_path):
    (tmp_path / "tasks").mkdir()
    selection = tmp_path / "selection.txt"
    output = tmp_path / "output"
    for content, message in [("a\na\n", "distinct"), ("missing\n", "missing selected")]:
        selection.write_text(content)
        with pytest.raises(ValueError, match=message):
            prepare(tmp_path, output, snapshot=True, selection=selection)
        assert not output.exists()
