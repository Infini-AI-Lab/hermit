"""Check LAB runtime profiles, Docker permissions and hermit eval with four local matters and a mock verifier."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from examples.harvey_lab.utils.prepare import HERE, PROFILES, convert, task_id
from hermit.common import RunOutput
from hermit.config import Config
from hermit.task.directory import task_config

PROBE = HERE / "tests/trial/probe.py"
MATTERS = ("corporate-ma/review-data-room-red-flag-review", "real-estate/extract-psa-key-terms/scenario-01",
           "contracts/banking/account-control-agreement-term-negotiation", "firm-knowledge/tasks/001")


def run(task, adapter, environment):
    assert adapter is None and environment.started["verifier_mode"] == "separate"
    environment.upload(PROBE, "/tmp/probe.py")
    command = ["python", "/tmp/probe.py"]
    if environment.started["agent_network"] == "allowlist":
        command.append("versions")
    result = environment.exec(command, stdin=task["instruction"], timeout=75)
    if result.code:
        raise RuntimeError(result.output)
    return RunOutput(output=json.loads(result.output), cost_usd=0, tokens=0)


@pytest.fixture(autouse=True)
def documents_other_users_can_read():
    before = os.umask(0o022)
    yield
    os.umask(before)


def small_matter(root, criteria=1):
    source = root / "estate/review"
    (source / "documents/leases").mkdir(parents=True)
    (source / "documents/leases/lease.txt").write_text("input")
    (source / "task.json").write_text(json.dumps({
        "title": "Lease", "instructions": "Review", "deliverables": {"memo.md": "memo.md"},
        "criteria": [{"id": str(i), "title": "Test", "match_criteria": "private"} for i in range(criteria)]}))
    return source


@pytest.mark.parametrize("hidden, mode", [("documents", 0o700), ("documents/leases", 0o700),
                                          ("documents/leases/lease.txt", 0o600), ("documents", 0o705)])
def test_documents_the_containers_agent_cannot_read_are_refused(tmp_path, hidden, mode):
    """Bind mounts keep the checkout's modes: under umask 077 the agent would see nothing and be graded for it."""
    source = small_matter(tmp_path / "lab")
    (source / hidden).chmod(mode)
    (tmp_path / "out").mkdir()
    with pytest.raises(ValueError, match="chmod"):
        convert(source, "estate/review", tmp_path / "out", profile="codex", judge="single")


@pytest.mark.parametrize("criteria, judge, seconds", [(55, "dual", 1800), (504, "single", 5040), (504, "dual", 10080),
                                                      (1114, "single", 11140), (1114, "dual", 22280),
                                                      (504, "subscription", 1800)])
def test_a_large_rubric_gets_the_time_its_judge_calls_need(tmp_path, criteria, judge, seconds):
    source = small_matter(tmp_path / "lab", criteria)
    (tmp_path / "out").mkdir()
    convert(source, "estate/review", tmp_path / "out", profile="codex", judge=judge)
    assert task_config(tmp_path / "out" / task_id("estate/review"))["verifier"]["timeout_sec"] == seconds


@pytest.mark.parametrize("profile", ["claude", "codex"])
def test_cli_profiles_limit_model_hosts_and_share_only_the_read_only_dms(tmp_path, profile):
    baseline = Config.load(HERE.parent / f"baseline/{profile}.yaml")
    assert baseline["agent"]["params"]["login"] == ("claude" if profile == "claude" else "chatgpt")
    firm = tmp_path / "firm-knowledge"
    shared = firm / "dms"
    shared.mkdir(parents=True)
    (shared / "file").write_text("input")
    for number in ("001", "002"):
        source = firm / "tasks" / number
        source.mkdir(parents=True)
        spec = {"title": "DMS", "instructions": "Search", "docs_dir": "../../dms",
                "criteria": [{"id": "1", "title": "Test", "match_criteria": "private"}],
                "deliverables": {"result.md": "result.md"}}
        (source / "task.json").write_text(json.dumps(spec))
        name = f"firm-knowledge/tasks/{number}"
        convert(source, name, tmp_path, profile=profile)
        target = tmp_path / task_id(name)
        config = task_config(target)
        assert config["agent"]["user"] == "10001"
        assert config["agent"]["allowed_hosts"] == PROFILES[profile]
        assert config["environment"]["network_mode"] == "no-network"
        assert config["verifier"]["environment_mode"] == "separate"
        assert not (target / "environment/documents").exists()
        compose = json.loads((target / "environment/docker-compose.yaml").read_text())
        mount, = compose["services"]["main"]["volumes"]
        assert mount["source"] == str(shared.resolve()) and mount["read_only"]


@pytest.mark.integration
def test_eval_checks_runtime_access_and_counts_an_unscored_task_as_an_error(tmp_path):
    if not os.environ.get("HARVEY_LAB_SNAPSHOT") or not os.environ.get("HARVEY_LAB_METADATA"):
        pytest.skip("requires both LAB sample roots")
    profile = os.environ.get("HARVEY_LAB_PROFILE", "offline")
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    for number, name in enumerate(MATTERS):
        root = Path(os.environ["HARVEY_LAB_SNAPSHOT" if number < 2 else "HARVEY_LAB_METADATA"]) / "tasks"
        original = root / name
        source = tmp_path / "inputs" / name
        source.mkdir(parents=True)
        shutil.copyfile(original / "task.json", source / "task.json")
        if name.startswith("firm-knowledge/"):
            relative = "firm-knowledge/dms/matters/1001-00001/Antitrust Analysis/competitor-identification-chart.xlsx"
            sample = tmp_path / "inputs" / relative
            sample.parent.mkdir(parents=True)
            shutil.copyfile(root / relative, sample)
        else:
            shutil.copytree(original / "documents", source / "documents")
        convert(source, name, tasks, profile=profile)
        tests = tasks / task_id(name) / "tests"
        shutil.copyfile(PROBE, tests / "probe.py")
        (tests / "test.sh").write_text("#!/bin/sh\nexec python /tests/probe.py verify\n")
    (tmp_path / "test.txt").write_text("".join(task_id(name) + "\n" for name in MATTERS))
    (tmp_path / "train.txt").write_text("")
    config = {
        "data": {"tasks": "tasks", "train": "train.txt", "test": "test.txt"},
        "agent": {"name": "examples.harvey_lab.utils.tests.test_runtime:run", "concurrency": 1},
        "environment": {"harbor": {"benchmark": str(HERE / "benchmark.yaml"), "tasks_dir": str(tasks),
                                   "harbor": str(Path(sys.executable).with_name("harbor")),
                                   "jobs_dir": str(tmp_path / "jobs"), "infra_retries": 0,
                                   "verifier": {"env": {"LAB_MOCK_KEY": "synthetic-only"}}}},
        "judge": {"path": "hermit.task.verify", "name": "environment"},
        "template": "prompt-only@1.0", "task_info": str(HERE / "task-info"),
        "sandbox": {"enforce": "best_effort"}, "evolver": {"name": "eval-only"},
        "trainer": {"run_name": "probe", "output_dir": "runs"}, "eval": {"repeats": 1},
    }
    path = tmp_path / "probe.yaml"
    path.write_text(yaml.safe_dump(config))
    subprocess.run([sys.executable, "-m", "hermit", "eval", "--config", path, "--adapter", "none"],
                   check=True, timeout=900)
    out = tmp_path / "runs/probe/eval/none"
    summary = json.loads((out / "summary.json").read_text())
    rows = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
    print(out, summary)
    for row in rows:
        print(row["id"], row["status"], row["output"], row["error"])
    assert summary["tasks"] == 4 and summary["errors"] == 1 and summary["mean_score"] == 0.75
    failed, = [row for row in rows if row["status"] != "ok"]
    assert failed["id"] == task_id(MATTERS[-1]) and failed["outcome"]["unscored"]
    assert sorted(row["output"]["files"] for row in rows) == [1, 3, 13, 16]
    for row in rows:
        assert row["output"]["uid"] == 10001
        if profile != "offline":
            assert "0.164.0" in row["output"]["versions"]["codex"]
            assert "2.1.353" in row["output"]["versions"]["claude"]


@pytest.mark.parametrize("profile", ["codex", "claude"])
@pytest.mark.parametrize("overrides", [[], ["judge.path=../utils/subscription.py", "judge.name=score"]])
def test_the_hermit_command_loads_the_judge(tmp_path, profile, overrides):
    """An installed `hermit` has its own folder on the import path, not the repository root: `examples` is no module."""
    import hermit

    script = ("import sys; from hermit.config import Config; from hermit.isolate import judge_for; "
              "judge_for(Config.load(sys.argv[1], sys.argv[2:]), None)")
    (tmp_path / "hermit").symlink_to(Path(hermit.__file__).parent)
    subprocess.run([sys.executable, "-P", "-c", script, HERE.parent / f"baseline/{profile}.yaml", *overrides],
                   check=True, cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(tmp_path)})


@pytest.mark.parametrize("profile", ["codex", "claude"])
def test_sdk_grading_failure_does_not_repeat_the_solver(profile):
    config = Config.load(HERE.parent / f"baseline/{profile}.yaml")
    assert config["environment"]["harbor"]["infra_retries"] == 0


@pytest.mark.parametrize("machine,arch,npm", [("x86_64", "amd64", "x64"), ("aarch64", "arm64", "arm64"),
                                               ("arm64", "arm64", "arm64")])
def test_cli_images_match_the_host_and_the_pinned_archives(tmp_path, monkeypatch, machine, arch, npm):
    import platform
    from examples.harvey_lab.utils.image import build
    from examples.harvey_lab.utils.prepare import runtime

    monkeypatch.setattr(platform, "machine", lambda: machine)
    for profile in ("codex", "claude"):
        folder = tmp_path / profile
        runtime(folder, tmp_path, profile, "subscription")
        main = json.loads((folder / "docker-compose.yaml").read_text())["services"]["main"]
        assert main["build"]["args"]["BASE"] == build.tools_image(arch) == f"hermit-harvey-tools:1.4.0-{arch}"
    archives = build.cli_archives(arch)
    assert len(archives) == 2
    for url, digest in archives:
        assert f"linux-{npm}" in url and len(bytes.fromhex(digest)) == 64
