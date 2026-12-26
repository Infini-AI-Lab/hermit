"""SWE-bench Pro V2's patch (utils/patches.py:locked_protocol), which `python -m hermit.harbor.dataset prepare` runs
on every download, and the files that pin the task set (registry.json, the lock, the splits). The task directories are
built under tmp_path in the published form (task.toml and tests/test.sh as the release ships them, reduced to what the
patch reads). The collect command and the verifier's apply step run here as the trial runs them, on git repositories
under tmp_path standing in for the agent's container and a fresh one of the same image (their /app and
/logs/artifacts rewritten to tmp_path, git's global config a file of its own). No network, no Harbor, no Docker."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

import pytest

UTILS = Path(__file__).resolve().parents[1]

TOML = '''schema_version = "1.4"
artifacts = []

[task]
name = "swebench-pro/{name}"
version = "1.0.0"

[verifier]
network_mode = "public"
timeout_sec = 3000.0
collect = []

[verifier.env]

[agent]
network_mode = "no-network"
timeout_sec = 3000.0

[environment]
network_mode = "public"
docker_image = "ghcr.io/scaleapi/swe-bench_pro-v2:{name}"
cpus = 1
memory_mb = 4096

[environment.env]

[solution.env]
'''
# the published verifier's frame around its step into the repository; the step after it is this stand-in's own: the
# tree it grades, written where the test reads it
TEST_SH = ('#!/bin/bash\nset -uo pipefail\n\n# Change to /app or /testbed depending on what exists\n'
           'cd /app 2>/dev/null || cd /testbed 2>/dev/null || { echo "ERROR: Neither /app nor /testbed exists"; exit 1; }\n'
           '\nfind . -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true\n')


def load():
    spec = importlib.util.spec_from_file_location("swebench_pro_v2_patches", UTILS / "patches.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def task(root: Path, name: str, toml: str = TOML, test_sh: str = TEST_SH) -> Path:
    path = root / name
    (path / "tests").mkdir(parents=True)
    (path / "task.toml").write_text(toml.format(name=name))
    (path / "tests" / "test.sh").write_text(test_sh)
    return path


def test_the_patch_grades_every_task_in_a_fresh_container_from_the_collected_change_and_runs_once(tmp_path):
    patches = load()
    for name in ("instance_a", "instance_b"):
        task(tmp_path, name)
    said = patches.locked_protocol(tmp_path)
    assert said.endswith("2 patched, 0 already patched")
    config = tomllib.loads((tmp_path / "instance_a" / "task.toml").read_text())
    verifier = config["verifier"]
    assert verifier["environment_mode"] == "separate" and verifier["timeout_sec"] == 3000.0
    assert verifier["network_mode"] == "public" and verifier["env"] == {}
    assert [c["command"] for c in verifier["collect"]] == [patches.COLLECT]
    assert config["artifacts"] == [patches.PATCH]
    assert config["agent"] == {"network_mode": "no-network", "timeout_sec": 3000.0}          # the rest as published
    test_sh = (tmp_path / "instance_a" / "tests" / "test.sh").read_text()
    assert test_sh.index(patches.CD) < test_sh.index(patches.APPLY) < test_sh.index("find . -name")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert patches.locked_protocol(tmp_path).endswith("0 patched, 2 already patched")       # a reuse: as it is
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("toml, test_sh, why", [
    (TOML.replace("collect = []\n", ""), TEST_SH, "collect = []"),
    (TOML.replace("[verifier]\n", '[verifier]\nenvironment_mode = "shared"\n'), TEST_SH, "verifier environment"),
    (TOML, TEST_SH.replace("cd /app 2>/dev/null", "cd /src 2>/dev/null"), "step into the repository"),
])
def test_a_task_in_neither_form_is_refused_and_no_task_is_changed(tmp_path, toml, test_sh, why):
    patches = load()
    good = task(tmp_path, "instance_a")
    task(tmp_path, "instance_b", toml, test_sh)
    before = (good / "task.toml").read_text()
    with pytest.raises(ValueError, match=re.escape(why)):
        patches.locked_protocol(tmp_path)
    assert (good / "task.toml").read_text() == before                   # refused before any task is written
    with pytest.raises(ValueError, match="not SWE-bench Pro V2's tasks"):
        patches.locked_protocol(tmp_path / "empty")


def git(repo: Path, *args: str, env: dict) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout


@pytest.fixture
def git_env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return {**os.environ, "HOME": str(home), "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
            "GIT_CEILING_DIRECTORIES": str(tmp_path)}                     # never a repository above tmp_path


def image(root: Path, env: dict) -> Path:
    """The task's image: a repository with history, its own CLAUDE.md, and an empty reflog (as the images inspected ship
    it)."""
    repo = root / "app"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main", env=env)
    (repo / "src.py").write_text("def f():\n    return 1\n")
    (repo / "CLAUDE.md").write_text("the project's own notes\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_f.py").write_text("from src import f\n")
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-qm", "base", env=env)
    shutil.rmtree(repo / ".git" / "logs")
    (repo / ".git" / "logs").mkdir()
    (repo / ".git" / "logs" / "HEAD").write_text("")
    return repo


def run(command: str, repo: Path, artifacts: Path, env: dict) -> subprocess.CompletedProcess:
    """A command of the patch as the trial runs it, with /app, /logs/artifacts, /logs/verifier and the capture's own
    index under /tmp the stand-ins' (all beside `artifacts`, under tmp_path)."""
    command = (command.replace("/logs/artifacts", str(artifacts))
               .replace("/logs/verifier", str(artifacts.parent / "verifier"))
               .replace("/tmp/hermit-collect-index", str(artifacts.parent / "hermit-collect-index"))
               .replace("/testbed", str(repo.parent / "none")).replace("/app", str(repo)))
    return subprocess.run(["bash", "-c", command], cwd=repo, capture_output=True, text=True, env=env)


def tree(repo: Path) -> dict:
    return {str(p.relative_to(repo)): p.read_bytes() for p in sorted(repo.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(repo).parts}


def test_the_agents_change_committed_or_not_reaches_the_fresh_container_and_hermits_deployment_does_not(
        tmp_path, git_env):
    """The agent changes a file and commits it on a branch of its own, then changes another, adds a new file and a
    binary one, and removes one, none of them committed; Hermit's deployment wrote the adapter's folder, prepended its
    context to the project's CLAUDE.md and put the CLI's settings beside them. The fresh container (a clone of the
    image) holds, after the verifier's apply step, the agent's whole change and the project's own CLAUDE.md."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)                                        # the same image, never touched by the agent
    git(agent, "checkout", "-q", "-b", "work", env=git_env)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    git(agent, "commit", "-qam", "fix", env=git_env)
    (agent / "src.py").write_text("def f():\n    return 3\n")
    (agent / "new.py").write_text("X = 1\n")
    (agent / "logo.bin").write_bytes(bytes(range(256)))
    (agent / "tests" / "test_f.py").unlink()
    expected = tree(agent)
    for path, text in (("hermit/ahe/ADAPTER.md", "be thorough\n"), (".codex/config.toml", "x = 1\n"),
                       (".claude/settings.json", "{}\n"), (".mcp.json", "{}\n"), ("tool-calls.jsonl", ""),
                       (".hermit-deploy.json", '{"workspace": "/home/someone/run"}\n'),
                       (".hermit-hooks/hook-calls.jsonl", "{}\n")):
        (agent / path).parent.mkdir(parents=True, exist_ok=True)
        (agent / path).write_text(text)
    (agent / "CLAUDE.md").write_text("Hermit's context\n\nthe project's own notes\n")
    (agent / "AGENTS.md").write_text("Hermit's context\n")
    collected = run(patches.COLLECT, agent, tmp_path / "artifacts", git_env)
    assert collected.returncode == 0, collected.stderr
    patch = (tmp_path / "artifacts" / "model.patch").read_text()
    assert int(collected.stdout.split()[-1]) == len(patch.encode()) > 0
    assert "GIT binary patch" in patch and not any(f" b/{p}" in patch for p in patches.DEPLOYED)
    assert git(agent, "diff", "--cached", "--name-only", env=git_env) == ""     # the agent's index left as it was
    head = git(fresh, "rev-parse", "HEAD", env=git_env).strip()
    assert (tmp_path / "artifacts" / "model.base").read_text().strip() == head      # the base the patch is against
    applied = run(patches.APPLY, fresh, tmp_path / "artifacts", git_env)
    assert applied.returncode == 0 and "did not apply" not in applied.stdout + applied.stderr
    assert tree(fresh) == expected                                       # the agent's change, all of it, alone


def test_an_agent_that_changed_nothing_is_graded_on_the_base_state(tmp_path, git_env):
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "AGENTS.md").write_text("Hermit's context\n")              # the deployment alone is no change
    assert run(patches.COLLECT, agent, tmp_path / "artifacts", git_env).returncode == 0
    assert (tmp_path / "artifacts" / "model.patch").read_bytes() == b""
    before = tree(fresh)
    applied = run(patches.APPLY, fresh, tmp_path / "artifacts", git_env)
    assert "model.patch is empty: the agent changed nothing" in applied.stdout and tree(fresh) == before


def test_every_path_a_deployment_writes_at_the_repositorys_root_is_left_out(tmp_path, monkeypatch):
    """What the run uploads into the task's working directory, the repository, is the staging folder of a remote
    deployment (hermit.agent.acting.workspace._deploy with remote=True, each top-level entry uploaded): deployed here for
    Codex and Claude Code from AHE's template (the adapter of the transfer arm, with hooks), every entry must be in
    DEPLOYED, and so must the folder where an adapter's hooks keep their audit and state in that directory
    (hook_runner.LOGS_DIR). A path a host deployer adds later fails here instead of reaching the graded patch."""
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


def test_a_lock_a_git_command_left_on_the_agents_index_does_not_stop_the_capture(tmp_path, git_env):
    """A session ended in the middle of a git command leaves .git/index.lock; the release's capture (`git add -A` on
    the agent's own index) then fails, and with its errors discarded it collected an empty patch, graded as the agent's
    0. The capture stages in an index of its own, so the change is collected and the agent's index is left alone."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    (agent / "new.py").write_text("X = 1\n")
    expected = tree(agent)
    (agent / ".git" / "index.lock").write_text("")
    collected = run(patches.COLLECT, agent, tmp_path / "artifacts", git_env)
    assert collected.returncode == 0, collected.stdout + collected.stderr
    assert not (tmp_path / "artifacts" / "collect-failed").exists()
    assert (agent / ".git" / "index.lock").exists()                    # the agent's index, as the agent left it
    assert run(patches.APPLY, fresh, tmp_path / "artifacts", git_env).returncode == 0
    assert tree(fresh) == expected


@pytest.mark.parametrize("break_it, why", [
    (lambda repo: shutil.rmtree(repo / ".git"), "no git repository"),
    (lambda repo: (repo / ".git" / "logs" / "HEAD").write_text(
        "0" * 40 + " " + "1" * 40 + " t <t@t> 0 +0000\tclone: from somewhere\n"), "names no commit"),
])
def test_a_change_that_cannot_be_collected_is_reported_and_not_graded(tmp_path, git_env, break_it, why):
    """A capture that fails (no repository; a reflog whose first entry is a clone's, so the base the agent started
    from is unknown) writes collect-failed with the reason, and no patch; the verifier then grades nothing and says so
    in reward.json (collect_failed), which the example's judge turns into no score instead of the agent's 0."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    break_it(agent)
    collected = run(patches.COLLECT, agent, tmp_path / "artifacts", git_env)
    assert collected.returncode != 0
    assert why in (tmp_path / "artifacts" / "collect-failed").read_text()
    assert not (tmp_path / "artifacts" / "model.patch").exists()
    before = tree(fresh)
    applied = run(patches.APPLY, fresh, tmp_path / "artifacts", git_env)
    assert applied.returncode != 0 and tree(fresh) == before            # nothing applied, nothing graded
    assert json.loads((tmp_path / "verifier" / "reward.json").read_text()) == {"reward": 0, "collect_failed": 1}



def test_a_capture_stopped_before_it_finished_or_never_run_is_not_graded(tmp_path, git_env):
    """Harbor gives up on a collect command at its timeout_sec, the container stopped under it, or cannot run it, and
    goes on to the verifier (collect commands are best-effort, harbor/trial/trial.py). A capture ended in the middle of
    its diff leaves collect-failed and no patch, and one that never ran leaves neither file: the verifier grades neither
    (before, it graded the base state as the agent's 0, or applied a patch cut short in part)."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    shim = tmp_path / "bin"                               # git, its diff ended as Harbor ends the command
    shim.mkdir()
    (shim / "git").write_text('#!/bin/bash\nfor a in "$@"; do if [ "$a" = diff ]; then '
                              'echo "diff --git a/src.py b/src.py"; kill -KILL $PPID; exit 1; fi; done\n'
                              f'exec {shutil.which("git")} "$@"\n')
    (shim / "git").chmod(0o755)
    shimmed = {**git_env, "PATH": f"{shim}{os.pathsep}{git_env['PATH']}"}
    stopped = run(patches.COLLECT, agent, tmp_path / "artifacts", shimmed)
    assert stopped.returncode == -9
    assert (tmp_path / "artifacts" / "collect-failed").read_text().strip() == "the capture did not finish"
    assert not (tmp_path / "artifacts" / "model.patch").exists()
    before = tree(fresh)
    for artifacts in (tmp_path / "artifacts", tmp_path / "never-collected"):
        applied = run(patches.APPLY, fresh, artifacts, git_env)
        assert applied.returncode != 0 and tree(fresh) == before
        assert json.loads((tmp_path / "verifier" / "reward.json").read_text()) == {"reward": 0, "collect_failed": 1}
        (tmp_path / "verifier" / "reward.json").unlink()



def test_a_patch_against_another_commit_than_the_fresh_containers_head_is_not_graded(tmp_path, git_env):
    """The capture takes its base from the agent's reflog; a base taken wrongly (an image whose reflog was not empty, a
    reflog the agent rewrote) would make a patch against another commit, which the apply step's fallbacks could apply in
    part and grade as the agent's: the verifier compares the recorded base with its own HEAD and grades nothing when
    they differ."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    assert run(patches.COLLECT, agent, tmp_path / "artifacts", git_env).returncode == 0
    (fresh / "other.py").write_text("Y = 1\n")                        # the fresh container at another commit
    git(fresh, "add", "-A", env=git_env)
    git(fresh, "commit", "-qm", "another base", env=git_env)
    before = tree(fresh)
    applied = run(patches.APPLY, fresh, tmp_path / "artifacts", git_env)
    assert applied.returncode != 0 and "not this image's HEAD" in applied.stdout and tree(fresh) == before
    assert json.loads((tmp_path / "verifier" / "reward.json").read_text()) == {"reward": 0, "collect_failed": 1}

def test_the_capture_holds_whatever_the_agent_left_in_git_and_in_the_artifacts_folder(tmp_path, git_env):
    """The repository is the agent's to configure, and /logs/artifacts is writable in its container: with colored
    output, no a/ b/ prefixes, an external diff and an fsmonitor of its own (commands git would run, by then with the
    network Harbor gives the container back), its index removed (a file the repository tracks though .gitignore names
    it beside), and directories at model.patch and collect-failed, the capture is still the agent's whole change, as a
    patch that applies, and runs none of the agent's commands (before: a patch git apply and patch refused, graded as
    the agent's 0, the commands run, the tracked file deleted, no patch at all)."""
    patches = load()
    agent = image(tmp_path / "agent", git_env)
    (agent / ".gitignore").write_text("*.log\n")
    (agent / "kept.log").write_text("tracked though ignored\n")
    git(agent, "add", "-f", ".gitignore", "kept.log", env=git_env)
    git(agent, "commit", "-qm", "tracked log", env=git_env)
    shutil.rmtree(agent / ".git" / "logs")
    fresh = tmp_path / "fresh" / "app"
    shutil.copytree(agent, fresh)
    (agent / "src.py").write_text("def f():\n    return 2\n")
    (agent / "new.py").write_text("X = 1\n")
    expected = tree(agent)
    ran = tmp_path / "ran"
    ran.mkdir()
    for name in ("ext", "fsmonitor"):
        (tmp_path / name).write_text(f"#!/bin/sh\ntouch {ran}/{name}\n")
        (tmp_path / name).chmod(0o755)
    for key, value in (("color.ui", "always"), ("diff.noprefix", "true"), ("diff.external", str(tmp_path / "ext")),
                       ("core.fsmonitor", str(tmp_path / "fsmonitor"))):
        git(agent, "config", key, value, env=git_env)
    (agent / ".git" / "index").unlink()
    for planted in ("model.patch", "collect-failed"):
        (tmp_path / "artifacts" / planted / "x").mkdir(parents=True)
    collected = run(patches.COLLECT, agent, tmp_path / "artifacts", git_env)
    assert collected.returncode == 0, collected.stdout + collected.stderr
    assert (tmp_path / "artifacts" / "model.patch").is_file()
    assert not (tmp_path / "artifacts" / "collect-failed").exists()
    applied = run(patches.APPLY, fresh, tmp_path / "artifacts", git_env)
    assert applied.returncode == 0 and "did not apply" not in applied.stdout + applied.stderr
    assert tree(fresh) == expected and not any(ran.iterdir())


def lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def test_the_registry_names_every_locked_task_at_the_releases_commit_and_the_splits_are_its_tasks():
    lock = json.loads((UTILS / "dataset.lock").read_text())
    tasks = sorted(lock["tasks"])
    assert len(tasks) == 642 and lock["source"]["ref"] == "swebench-pro-v2@2.0.0"
    assert lock["source"]["registry_path"] == "registry.json" and lock["source"]["patch"]["hook"] == \
        "patches.py:locked_protocol"
    # the lock is of this patches.py: prepare refuses tasks a patch of another digest wrote
    assert lock["source"]["patch"]["sha256"] == hashlib.sha256((UTILS / "patches.py").read_bytes()).hexdigest()
    [spec] = json.loads((UTILS / "registry.json").read_text())
    assert f"{spec['name']}@{spec['version']}" == lock["source"]["ref"]
    assert sorted(t["name"] for t in spec["tasks"]) == tasks
    assert {(t["git_url"], t["git_commit_id"]) for t in spec["tasks"]} == {
        ("https://github.com/scaleapi/SWE-bench_Pro-os.git", "66f92766bba642462d4bbe5479e83f91f9211862")}  # v2.0.0
    assert all(t["path"] == f"v2/tasks/{t['name']}" for t in spec["tasks"])
    splits = UTILS / "splits"
    assert lines(splits / "test.txt") == tasks                           # every task is a test task
    hard = lines(splits / "hard51.txt")
    assert len(hard) == len(set(hard)) == 51 and set(hard) <= set(tasks)
    smoke = lines(splits / "smoke.txt")
    assert len(smoke) == 2 and {row.removesuffix("#0") for row in smoke} <= set(tasks) - set(hard)
    assert not set(smoke) & set(tasks)                                   # a smoke trial is never an eval trial's row
