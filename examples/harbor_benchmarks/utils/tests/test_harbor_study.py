"""Study plans and paired reports using synthetic partitions and hermit.evaluate's single-repeat schema."""
import json

import pytest

from examples.harbor_benchmarks.checks.protocol import plan, report


def bundle(tmp_path, name, sizes, limit=None, protocol="adapter split"):
    source = dict(name=name, limit=limit, protocol=protocol)
    (tmp_path / "dataset.lock").write_text(json.dumps({"source": source}))
    splits = {s: [f"{s}-{i}" for i in range(n)] for s, n in zip(("train", "val", "test"), sizes)}
    return dict(source, counts=dict(zip(splits, sizes)), evolver="opro"), splits


@pytest.mark.parametrize("limit", [None, 3])
def test_a_partial_export_cannot_be_frozen_even_without_a_limit(tmp_path, limit):
    manifest, splits = bundle(tmp_path, "alfworld", (1, 1, 1), limit)
    with pytest.raises(ValueError):
        plan(tmp_path, manifest, splits)


def test_google_mbpp_checks_membership_even_when_counts_match(tmp_path):
    manifest, splits = bundle(tmp_path, "mbpp", (374, 90, 500))
    with pytest.raises(ValueError, match="Google MBPP"):
        plan(tmp_path, manifest, splits)


def test_docvqa_needs_the_original_training_population_before_document_removal(tmp_path):
    manifest, splits = bundle(tmp_path, "docvqa", (1, 1, 5349))
    with pytest.raises(ValueError, match="coverage"):
        plan(tmp_path, manifest, splits)


def evaluation(tmp_path, adapter, rows):
    folder = tmp_path / "eval" / adapter
    folder.mkdir(parents=True)
    summary = dict(adapter=adapter, tasks=2, repeats=1, errors=0, commit=None if adapter == "none" else "abc",
                   mean_score=0.5)
    (folder / "summary.json").write_text(json.dumps(summary))
    with (folder / "results.jsonl").open("w") as f:
        for key, score, status in rows:
            judge = dict(score=score, extra=dict(status=status, rewards={"reward": score}))
            print(json.dumps(dict(id=key, repeat=1, judge=judge, status="ok", outcome=dict(status=status))), file=f)


def comparison(tmp_path, rows, commit="abc"):
    evaluation(tmp_path, "none", [("a", 0, "ok"), ("b", 1, "ok")])
    evaluation(tmp_path, "final", rows)
    return report(tmp_path, dict(benchmark="mbpp", protocol="adapter split", counts={"test": 2}, evolver="opro"),
                  ["a", "b"], commit)


def test_pairing_uses_task_identity_even_when_eval_order_changes(tmp_path):
    result = comparison(tmp_path, [("b", 0, "ok"), ("a", 1, "ok")])
    assert (result["wins"], result["ties"], result["losses"], result["paired_delta"]) == (1, 0, 1, 0)


@pytest.mark.parametrize("bad", [[("a", 0, "ok")], [("a", 0, "ok"), ("a", 1, "ok")],
                                 [("a", 0, "ok"), ("c", 1, "ok")], [("a", 0, "infra"), ("b", 1, "ok")],
                                 [("a", False, "ok"), ("b", 1, "ok")], [("a", 1, "ok"), ("b", 1, "ok")]])
def test_incomplete_or_inconsistent_pairs_do_not_produce_a_score(tmp_path, bad):
    with pytest.raises(ValueError):
        comparison(tmp_path, bad)


def test_a_result_from_another_final_adapter_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        comparison(tmp_path, [("b", 0, "ok"), ("a", 1, "ok")], "different")
