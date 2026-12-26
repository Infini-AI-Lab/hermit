"""Check LAB sampling with synthetic task families, the published manifests and an optional pinned metadata checkout,
without network or documents."""
from collections import Counter
import hashlib
import json
import os
import subprocess
import sys

import pytest

from examples.harvey_lab.utils.prepare import HERE, LOCK, check_blob, prepare, task_id
from examples.harvey_lab.utils.sampling import area, coverage, families, manifests, sample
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


def test_held_out_tasks_share_no_scenario_or_file_with_training_or_validation_even_through_a_third_task():
    """LAB files one matter under two practice areas with some of its documents saved again, so that only a part of
    the files is identical."""
    inputs = {"ma/review/scenario-01": (("lease.docx", "a"),), "ma/review/scenario-02": (("lease.docx", "b"),),
              "tax/review": (("lease.docx", "b"),),
              "tax/memo": (("memo.docx", "c"), ("rates.xlsx", "d")),
              "banking/memo": (("memo.docx", "saved again"), ("old/rates.xlsx", "d")),
              "estate/lease/scenario-01": (("lease.docx", "e"),), "estate/lease/scenario-02": (("lease.docx", "f"),)}
    splits = {"train": ["ma/review/scenario-01"], "val": ["tax/memo"], "test": ["estate/lease/scenario-01"]}
    full = coverage(inputs, splits)
    assert full["all"] == sorted(inputs)
    assert full["heldout"] == ["estate/lease/scenario-01", "estate/lease/scenario-02"]
    files = manifests(splits, full)
    assert files["heldout.txt"].decode().splitlines() == sorted(map(task_id, full["heldout"]))
    assert files["selected.txt"].decode().splitlines() == sorted(name for names in splits.values() for name in names)


def test_locked_full_lists_hold_every_task_once_and_keep_training_and_validation_out_of_the_held_out_one():
    lists = {}
    for name in ("all", "heldout", "train", "val", "test"):
        data = (HERE / "splits" / f"{name}.txt").read_bytes()
        assert hashlib.sha256(data).hexdigest() == LOCK["split_sha256"][f"{name}.txt"]
        ids = data.decode().splitlines()
        lists[name] = set(ids)
        assert len(lists[name]) == len(ids)
    seen = lists["train"] | lists["val"]
    assert (len(lists["all"]), len(lists["heldout"])) == (LOCK["tasks"], 1856)
    assert seen < lists["all"] and lists["test"] < lists["heldout"] < lists["all"]
    assert not seen & lists["heldout"]


def test_the_pinned_release_gives_the_locked_lists_and_another_sample_gets_its_own_held_out_one(tmp_path):
    root = os.getenv("HARVEY_LAB_METADATA")
    if not root:
        pytest.skip("requires pinned metadata checkout")
    command = [sys.executable, "-m", "examples.harvey_lab.utils.sampling", os.path.abspath(root)]
    repo = HERE.parents[2]
    counts = json.loads(subprocess.check_output(command, cwd=repo, text=True))      # a list unlike the lock fails
    assert counts == {"train": 60, "val": 30, "test": 210, "all": 2010, "heldout": 1856}
    other = tmp_path / "other"
    subprocess.run([*command, "--size", "200", "--out", other], cwd=repo, check=True, stdout=subprocess.DEVNULL)
    ids = {path.stem: set(path.read_text().splitlines()) for path in other.iterdir()}
    assert (other / "all.txt").read_bytes() == (HERE / "splits/all.txt").read_bytes()
    assert ids["test"] < ids["heldout"] and not (ids["train"] | ids["val"]) & ids["heldout"]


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
