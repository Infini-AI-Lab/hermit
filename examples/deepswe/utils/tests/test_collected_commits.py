"""DeepSWE's patch (utils/patches.py:exclude_deployment), which `python -m hermit.harbor.dataset prepare` runs on every
download, and the files that pin the task set (the lock, the splits). The task directories are built under tmp_path in the published form (task.toml as DeepSWE ships it,
reduced to what the patch reads). The collect command runs here as the trial runs it, on a git repository under
tmp_path standing in for the agent's container (its /app and /logs/artifacts rewritten to tmp_path, git's global config
a file of its own). No network, no Harbor, no Docker."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

import pytest

UTILS = Path(__file__).resolve().parents[1]
BASE = "cb1b3b671d0ee9fa9da9f7b02f86967953ffd10a"
COMMAND = ("cd /app && mkdir -p /logs/artifacts && git config --global --add safe.directory /app && git diff --binary "
           "{base} HEAD > /logs/artifacts/model.patch")
TOML = '''schema_version = "1.3"
artifacts = ["/logs/artifacts/model.patch"]
[task]
name = "datacurve/{name}"
[verifier]
network_mode = "no-network"
environment_mode = "separate"
timeout_sec = 1800.0

[verifier.env]
[verifier.environment]
cpus = 2

[[verifier.collect]]
command = "{command}"
timeout_sec = 300.0

[agent]
network_mode = "no-network"
timeout_sec = 5400.0
'''


def load():
    spec = importlib.util.spec_from_file_location("deepswe_patches", UTILS / "patches.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def task(root: Path, name: str, base: str = BASE, toml: str = TOML, command: str = COMMAND) -> Path:
    path = root / name
    path.mkdir(parents=True)
    (path / "task.toml").write_text(toml.format(name=name, command=command.format(base=base)))
    return path


def test_the_patch_leaves_hermits_deployment_out_of_the_collected_commits_and_runs_once(tmp_path):
    patches = load()
    task(tmp_path, "abs-module-cache-flags")
    task(tmp_path, "short-base", base="68dafce")                      # three tasks name their base by a short id
    assert patches.exclude_deployment(tmp_path).endswith("2 patched, 0 already patched")
    config = tomllib.loads((tmp_path / "abs-module-cache-flags" / "task.toml").read_text())
    [collect] = config["verifier"]["collect"]
    assert collect["command"] == COMMAND.format(base=BASE).replace(" > /logs", patches.EXCLUDE + " > /logs")
    assert collect["timeout_sec"] == 300.0 and config["verifier"]["environment_mode"] == "separate"
    assert config["artifacts"] == ["/logs/artifacts/model.patch"] and config["agent"]["timeout_sec"] == 5400.0
    before = {p: p.read_bytes() for p in tmp_path.rglob("task.toml")}
    assert patches.exclude_deployment(tmp_path).endswith("0 patched, 2 already patched")    # a reuse: as it is
    assert {p: p.read_bytes() for p in tmp_path.rglob("task.toml")} == before


@pytest.mark.parametrize("toml, command, why", [
    (TOML, COMMAND.replace("git diff --binary", "git diff"), "the published command"),
    (TOML + '\n[[verifier.collect]]\ncommand = "true"\n', COMMAND, "not one [[verifier.collect]]"),
])
def test_a_task_in_neither_form_is_refused_and_no_task_is_changed(tmp_path, toml, command, why):
    patches = load()
    good = task(tmp_path, "a-good-one")
    task(tmp_path, "b-other", toml=toml, command=command)
    before = (good / "task.toml").read_text()
    with pytest.raises(ValueError, match=re.escape(why)):
        patches.exclude_deployment(tmp_path)
    assert (good / "task.toml").read_text() == before
    with pytest.raises(ValueError, match="not DeepSWE's tasks"):
        patches.exclude_deployment(tmp_path / "empty")


def git(repo: Path, *args: str, env: dict) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout


def test_an_agent_that_commits_everything_is_graded_on_its_own_change_alone(tmp_path):
    """The agent works on a branch, as the instruction asks, and commits everything with `git add -A`, Hermit's
    deployment (the adapter's folder, its context in AGENTS.md, the CLI's settings) included. The patched collect
    command's model.patch holds the agent's change, and none of Hermit's files."""
    patches = load()
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", env=env)
    (repo / "lib.go").write_text("package lib\n")
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-qm", "base", env=env)
    base = git(repo, "rev-parse", "HEAD", env=env).strip()
    git(repo, "checkout", "-q", "-b", "feature", env=env)
    (repo / "lib.go").write_text("package lib\n\nfunc F() int { return 1 }\n")
    (repo / "lib_extra.go").write_text("package lib\n")
    for path in ("hermit/ahe/ADAPTER.md", "AGENTS.md", ".codex/config.toml", ".mcp.json", "tool-calls.jsonl",
                 ".hermit-deploy.json", ".hermit-hooks/hook-calls.jsonl"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("Hermit's\n")
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-qm", "done", env=env)
    task(tmp_path / "tasks", "t", base=base)
    patches.exclude_deployment(tmp_path / "tasks")
    [collect] = tomllib.loads((tmp_path / "tasks" / "t" / "task.toml").read_text())["verifier"]["collect"]
    command = collect["command"].replace("/logs/artifacts", str(tmp_path / "artifacts")).replace("/app", str(repo))
    subprocess.run(["bash", "-c", command], check=True, env=env)
    patch = (tmp_path / "artifacts" / "model.patch").read_text()
    changed = re.findall(r"^diff --git a/(\S+) ", patch, flags=re.M)
    assert changed == ["lib.go", "lib_extra.go"]


def test_every_path_a_deployment_writes_at_the_repositorys_root_is_left_out(tmp_path, monkeypatch):
    """What the run uploads into the task's working directory, the repository, is the staging folder of a remote
    deployment (hermit.agent.acting.workspace._deploy with remote=True, each top-level entry uploaded): deployed here for
    Codex and Claude Code from AHE's template (the adapter of the transfer arm, with hooks), every entry must be in
    DEPLOYED, and so must the folder where an adapter's hooks keep their audit and state in that directory
    (hook_runner.LOGS_DIR). A path a host deployer adds later fails here instead of reaching the graded commits."""
    from hermit.agent.acting import workspace
    patches = load()
    root = Path(__file__).resolve().parents[4]
    ahe = root / "hermit" / "adapter" / "templates" / "ahe"
    # the exports are rendered by `python3` on PATH: this interpreter's, which has the framework's packages
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    for backend in ("codex", "claude"):
        work = tmp_path / backend
        workspace._deploy({"id": "t"}, ahe, work, backend, {}, remote=True)
        written = {entry.name for entry in work.iterdir()}
        assert written and written <= set(patches.DEPLOYED), (backend, written - set(patches.DEPLOYED))
    spec = importlib.util.spec_from_file_location("ahe_hook_runner", ahe / "hook_runner.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    assert runner.LOGS_DIR in patches.DEPLOYED


def lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def test_the_locked_tasks_are_the_hubs_113_and_every_one_is_a_test_task():
    """The lock pins the patch by its file's digest: prepare refuses the tasks of a patches.py edited without a new
    lock, which this catches before anyone's prepare does."""
    lock = json.loads((UTILS / "dataset.lock").read_text())
    tasks = sorted(lock["tasks"])
    assert len(tasks) == 113 and lock["source"]["ref"] == "datacurve/deep-swe-1-1@1"
    assert lock["source"]["patch"]["hook"] == "patches.py:exclude_deployment"
    assert lock["source"]["patch"]["sha256"] == hashlib.sha256((UTILS / "patches.py").read_bytes()).hexdigest()
    assert lines(UTILS / "splits" / "test.txt") == tasks
    smoke = lines(UTILS / "splits" / "smoke.txt")
    assert len(smoke) == 2 and {row.removesuffix("#0") for row in smoke} <= set(tasks)
    assert not set(smoke) & set(tasks)                                   # a smoke trial is never an eval trial's row

