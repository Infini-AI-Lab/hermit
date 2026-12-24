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
    if subset == "security":
        assert not benchmark.get("verifier", {}).get("import_path")
    else:
        assert benchmark["verifier"]["import_path"] == "hermit_workbuddy:WorkBuddyVerifier"
    tasks = set(json.loads((folder / "dataset.lock").read_text())["tasks"])
    assert len(tasks) == RELEASE[subset][0]
    splits = folder / "splits"
    all_rows = (splits / "all.txt").read_text().splitlines()
    def base(row):
        return row.split("#", 1)[0].split(":", 1)[0]
    for prefix in (["", "repo_"] if subset == "code" else [""]):
        parts = [(splits / f"{prefix}{s}.txt").read_text().splitlines() for s in ("train", "val", "test")]
        by_task = [{base(r) for r in p} for p in parts]
        assert [len(p) for p in by_task] == [len(tasks) * k // 10 for k in (2, 1, 7)]
        assert set().union(*by_task) == tasks
        assert not (by_task[0] & by_task[1]) and not (by_task[0] & by_task[2]) and not (by_task[1] & by_task[2])
        assert set().union(*parts) == set(all_rows)
        if not prefix:
            for line in (splits / "smoke.txt").read_text().splitlines():
                assert line.removesuffix("#0").split(":", 1)[0] in by_task[0]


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


def test_score_accepts_harbor_agent_timeout_and_adapter_failures():
    """Timed-out trials with a finite reward and scored adapter failures remain in the denominator."""
    timed_out = SimpleNamespace(extra={"verified": {"status": "timeout", "failure_cause": "agent_exhausted_budget",
                                                    "reward": 0.4, "feedback": "private"}})
    assert score({}, timed_out)["score"] == 0.4
    assert "private" not in str(timed_out.extra)
    bad_adapter = SimpleNamespace(extra={"adapter_failed": "context_over_limit",
                                         "verified": {"status": "agent_error", "failure_cause": "context_over_limit",
                                                      "reward": None}})
    assert score({}, bad_adapter)["score"] == 0.0


def test_all_workbuddy_configs_load_and_validate_harbor_settings(monkeypatch):
    """Every committed WorkBuddy baseline and SkillOpt config loads cleanly through Hermit's real entry points."""
    from hermit.config import Config
    from hermit.environment.harbor import settings_of
    monkeypatch.setenv("WORKBUDDY_ROOT", "/tmp/wb-test")
    monkeypatch.setenv("WORKBUDDY_OPENCODE_DIR", "/tmp/oc-test")
    configs = [p for p in sorted(BASE.glob("*/*/*.yaml")) if p.parent.name != "utils"]
    assert len(configs) == 13
    for path in configs:
        cfg = Config.load(str(path))
        settings, _ = settings_of(cfg.data["environment"]["harbor"], base=path.parent)
        assert settings.get("tasks_dir") == "tasks"


def test_a_corrupt_archive_is_refused_before_extraction(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    archive.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="checksum"):
        prepare("code", tmp_path, archive)
    assert not (tmp_path / "wb-bench-code-v1.0").exists()


def test_security_preparation_extracts_the_whole_release_and_checks_its_root(tmp_path, monkeypatch):
    """Exercise the real archive reader: the full release is extracted under the expected root."""
    import hashlib
    import tarfile
    from examples.workbuddy_bench.utils import prepare as preparation
    source = tmp_path / "source/wb-bench-sec-v1.0"
    source.mkdir(parents=True)
    (source / "README.md").write_text("Fixture release\n")
    wanted = "dotnet-3stage-rat-loader"
    for name in ("windows-dll-proxy-investigation", wanted):
        task = source / "tasks" / name
        task.mkdir(parents=True)
        (task / "task.toml").write_text('[metadata]\ncategory="triage"\n')
        (task / "instruction.md").write_text("Inspect the supplied incident logs.\n")
    (source / "tasks" / wanted / "steps/find-vuln").mkdir(parents=True)
    (source / "tasks" / wanted / "steps/find-vuln/instruction.md").write_text("Find the defect.\n")
    archive = tmp_path / "release.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(source, arcname=source.name)
    monkeypatch.setattr(preparation, "BASE", tmp_path / "example")
    monkeypatch.setitem(preparation.RELEASE, "security",
                        (2, hashlib.sha256(archive.read_bytes()).hexdigest(), shared_digest(source)))
    target = tmp_path / "wb-bench-security-v1.0"
    preparation.unpack(archive, target, "security")
    assert (target / "tasks" / wanted / "steps/find-vuln/instruction.md").read_bytes() == \
        (source / "tasks" / wanted / "steps/find-vuln/instruction.md").read_bytes()
    assert (target / "tasks/windows-dll-proxy-investigation/instruction.md").read_bytes() == \
        (source / "tasks/windows-dll-proxy-investigation/instruction.md").read_bytes()
    assert (target / "README.md").read_bytes() == (source / "README.md").read_bytes()
    (target / "tasks/extra").mkdir()
    (target / "tasks/extra/task.toml").write_text("")
    with pytest.raises(ValueError, match="expected 2 tasks"):
        preparation.check_tree(target, "security")
    wrong = tmp_path / "wrong.tar.gz"
    with tarfile.open(wrong, "w:gz") as bundle:
        bundle.add(source, arcname="unexpected-root")
    wrong_sha = hashlib.sha256(wrong.read_bytes()).hexdigest()
    monkeypatch.setitem(preparation.RELEASE, "security", (2, wrong_sha, shared_digest(source)))
    with pytest.raises(ValueError, match="unexpected security release archive path"):
        preparation.unpack(wrong, tmp_path / "another", "security")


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


def test_an_infrastructure_exception_never_reaches_workbuddy_learning_material(tmp_path):
    """The trainer copies top-level pipeline fields as well as the nested verifier result."""
    import time
    from hermit.task.task import Task
    from hermit.task.verify import judge_verifier
    from hermit.trainer.material import Material
    from hermit.trainer.rollout import _infra_output, _judged

    task = Task.from_row({"id": "example"})
    out = _infra_output(task, "sandbox_failed", "/private/workspace/error", time.time(), ran=False)
    out.extra["unexpected"] = {"diagnostic": "/private/nested"}
    result = _judged(task, task.given(), out, judge_verifier(score), time.time())
    assert result["status"] == "judge_error"
    assert result["pipeline_extra"]["unscored"] == "sandbox_failed"
    material = Material(tmp_path)
    material.write(1, 1, "example", False, [result], None)
    saved = (material.step_dir(1) / "tasks/example.json").read_text()
    assert "/private/" not in saved
