"""Check WorkBuddy release partitions, public scoring and paired-run failure handling offline."""
import json
from types import SimpleNamespace

import pytest
import yaml

from hermit.task.verify import Unscored
from examples.workbuddy_bench.code.utils.judge import score
from examples.workbuddy_bench.utils.compare import compare
from examples.workbuddy_bench.utils.grouped import partition
from examples.workbuddy_bench.utils.prepare import BASE, RELEASE, prepare, shared_digest


@pytest.mark.parametrize("subset", RELEASE)
def test_each_release_has_complete_disjoint_partitions(subset):
    folder = BASE / subset / "utils"
    benchmark = yaml.safe_load((folder / "benchmark.yaml").read_text())
    assert benchmark["verifier"]["import_path"] == "hermit_workbuddy:WorkBuddyVerifier"
    tasks = set(json.loads((folder / "dataset.lock").read_text())["tasks"])
    assert len(tasks) == RELEASE[subset][0]
    splits = folder / "splits"
    for prefix in (["", "repo_"] if subset == "code" else [""]):
        parts = [(splits / f"{prefix}{s}.txt").read_text().splitlines() for s in ("train", "val", "test")]
        assert [len(p) for p in parts] == [len(tasks) * k // 10 for k in (2, 1, 7)]
        assert set().union(*parts) == tasks
        if not prefix:
            for line in (splits / "smoke.txt").read_text().splitlines():
                assert line.removesuffix("#0") in parts[0]


@pytest.mark.parametrize("value", [0, .37, 1])
def test_score_preserves_partial_credit_and_hides_private_feedback(value):
    result = SimpleNamespace(extra={"verified": {"status": "ok", "reward": value, "feedback": "private",
        "verifier_dir": "/private/tests", "exception": {"message": "private"},
        "rewards": {"reward": value, "private_counter": 4}}})
    actual = score({}, result)
    assert actual["score"] == value
    assert "private" not in str(actual)
    assert 'private' not in str(result.extra)


@pytest.mark.parametrize("status,value", [("infra", 0), ("agent_error", 0), ("ok", -1),
                                          ("ok", None), ("ok", float("nan")), ("ok", 1.5)])
def test_invalid_verifier_results_have_no_score(status, value):
    with pytest.raises(Unscored):
        score({}, SimpleNamespace(extra={"verified": {"status": status, "reward": value}}))


def test_a_corrupt_archive_is_refused_before_extraction(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    archive.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="checksum"):
        prepare("code", tmp_path, archive)
    assert not (tmp_path / "wb-bench-code-v1.0").exists()


def test_changed_plugins_and_links_cannot_match_the_release(tmp_path):
    plugin = tmp_path / "shared/plugin.py"
    plugin.parent.mkdir()
    plugin.write_text("a")
    first = shared_digest(tmp_path)
    plugin.write_text("b")
    assert first != shared_digest(tmp_path)
    (tmp_path / "link").symlink_to(plugin)
    with pytest.raises(ValueError, match="symlink"):
        shared_digest(tmp_path)


def test_repository_aliases_stay_in_the_same_partition():
    rows = [{"id": str(i), "metadata": {"repo": str(i // 2) if i % 2 else f"owner/{i // 2}"}} for i in range(80)]
    parts = partition(rows)
    assert parts == partition(reversed(rows))
    assert all(str(int(i) ^ 1) in group for group in parts.values() for i in group)


def test_paired_comparison_reports_regressions_and_refuses_missing_trials(tmp_path):
    val, old, new = [tmp_path / k for k in ("val", "old", "new")]
    val.write_text("a\nb\n")

    def write(path, items):
        path.write_text("".join(json.dumps({"id": k, "status": "ok", "repeat": 0,
                                           "judge": {"score": v}}) + "\n" for k, v in items))

    write(old, [("a", 1), ("b", 0)])
    write(new, [("b", 1), ("a", .8)])
    report = compare(old, new, val)
    assert report["mean_delta"] == pytest.approx(.4)
    assert report["lost_full_credit"] == ["a"]
    for bad in [[("a", 1)], [("a", 1), ("a", 1)], [("a", 1), ("test", 1)]]:
        write(new, bad)
        with pytest.raises(ValueError):
            compare(old, new, val)


def test_comparison_rejects_failed_agent_with_valid_reward(tmp_path):
    from examples.workbuddy_bench.utils.compare import scores
    path = tmp_path / 'results.jsonl'
    path.write_text(json.dumps({'id': 'a', 'repeat': 1, 'status': 'ok',
                               'outcome': {'status': 'agent_error', 'exit_code': 1},
                               'judge': {'score': 0.5}}) + '\n')
    with pytest.raises(ValueError, match='failed trial'):
        scores(path)
