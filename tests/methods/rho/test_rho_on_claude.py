"""RHO's mutator on the framework's own path, against the stand-in `claude` (tests/claude_stand.py): the Trainer, the
evolver sandbox (bubblewrap) and the Base Agent's Claude Code session on the login's token. The session is launched
with HELIX's one line, finds HELIX's prompt where that line names it from its working directory inside the sandbox,
edits the repository in its workspace and is held to HELIX's turn cap; the Evolver gates the child it leaves. And with
RHO's REaaS, the session runs the simulator from inside the sandbox, on its training seeds only. No model, no network
beyond the loopback: the stand-in replays a stream the real CLI printed, the simulator is the engine's stand-in."""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from claude_stand import bwrap_works, stand  # noqa: F401 (stand: the fixture)

_fakes = importlib.util.spec_from_file_location(
    "cap_fakes", Path(__file__).resolve().parents[3] / "examples" / "cap_harness" / "utils" / "tests" / "cap_fakes.py")
F = importlib.util.module_from_spec(_fakes)
_fakes.loader.exec_module(F)
tmp_path = F.tmp_path        # a fixture (the stand's too): a directory outside /tmp, which bubblewrap shows empty

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "rho"
GROUPS = ("t0", "t1", "t2")
TRAIN = [f"{g}__s{s:03d}" for g in GROUPS for s in (1, 2, 3, 4)]
VAL = [f"{g}__s{s:03d}" for s in (5, 6) for g in GROUPS]
ENGINE = ROOT / "examples" / "cap_harness" / "utils"
needs_sandbox = pytest.mark.skipif(not bwrap_works(), reason="needs a working bubblewrap: the mutator runs in the "
                                                             "evolver sandbox")
needs_helix = pytest.mark.skipif(importlib.util.find_spec("helix") is None,
                                 reason="the rho dependency group (HELIX) is not installed")


def _trainer(tmp_path, **params):
    """A sandboxed run of the rho Evolver on the stand-in world (a repository solves a task when it says so, as in
    test_rho.py), its mutator Claude Code on the login, one generation."""
    from hermit.config import Config
    from hermit.trainer.trainer import Trainer
    rows = [{"id": i, "group": i.split("__")[0], "suite": "s", "task_id": 0, "eval_seeds": i.split("__s")[1]}
            for i in TRAIN + VAL]
    (tmp_path / "tasks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "train.txt").write_text("".join(f"{i}\n" for i in TRAIN))
    (tmp_path / "val.txt").write_text("".join(f"{i}\n" for i in VAL))
    (tmp_path / "objective.md").write_text("Solve every task.\n")
    (tmp_path / "judge.py").write_text(
        "def score(task, output):\n"
        "    program = (output.extra or {}).get('task', {}).get('fix_code') or ''\n"
        "    ok = f\"SOLVES {task['group']}\" in program\n"
        "    return {'score': float(ok), 'feedback': f'{int(ok)}/1', 'side_info': {'task_completed': ok}}\n")
    config = {"data": {"tasks": "tasks.jsonl", "train": "train.txt", "val": "val.txt", "step_size": 2,
                       "shuffle": False},
              "template": str(TEMPLATE),
              "agent": {"name": "hermit.agent.evolver.methods.rho.policy:run", "concurrency": 2},
              "judge": {"path": "judge.py"}, "sandbox": {"enabled": True, "enforce": "required"},
              "evolver": {"name": "rho", "base": "claude",
                          "model": {"name": "claude-haiku-5-5", "login": "claude", "effort": "low"},
                          "claude": {"web_search": False},
                          "params": {"objective": "objective.md", "max_generations": 1, **params}},
              "trainer": {"run_name": "rho-on-claude", "output_dir": "runs", "epochs": 1, "allow_early_stop": True,
                          "call_timeout_min": 10}}
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(config))
    return Trainer(Config.load(tmp_path / "run.yaml"), log=lambda *_: None)


@needs_sandbox
@needs_helix
@pytest.mark.parametrize("probe", ["scratch", "state"])
def test_a_sandboxed_mutator_reads_helixs_prompt_and_its_child_is_gated(stand, tmp_path, probe):
    stand.play({"case": "reply", "text": "edited", "probe": probe,
                "edit": ["adapter/solver/common.py", "\n# SOLVES t0\n# SOLVES t1\n# SOLVES t2\n"]})
    trainer = _trainer(tmp_path)
    summary = trainer.train()
    steps = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    # what the session saw: the stand-in's folder is read-only in the sandbox, so it is kept in the session's home,
    # the fresh one under scratch/ (no earlier generation's sessions)
    mutator = json.loads((trainer.ws.scratch / "agent_home" / "seen.json").read_text())
    assert mutator["prompt"].strip() == ("Read scratch/agent_task_prompt.md in the current workspace and follow those "
                                         "instructions exactly.")       # HELIX's line, the path as the learner sees it
    if probe == "state":
        assert mutator["probe"]["listing"] == []
    else:
        assert "agent_task_prompt.md" in mutator["probe"]["listing"]
    assert mutator["args"][mutator["args"].index("--max-turns") + 1] == "150"
    assert steps[1]["evolver"]["summary"] == "generation 1: accepted as g1-s1; stopped: max_generations 1 reached"
    assert summary["finalize"].startswith("g1-s1, the best validation mean (1.0000")
    assert (trainer.ws.adapter / "solver" / "common.py").read_text().count("# SOLVES") == 3
    prompt = (trainer.run_dir / "step_0001" / "output" / "mutation_prompt.md").read_text()
    assert "## Diagnostics" in prompt and f"### Example {steps[1]['tasks'][0]}" in prompt
    assert "`adapter/solver/`" in prompt                                  # the repository, as the learner sees it
    records = [json.loads(r.read_text()) for r in (trainer.run_dir / "sandbox").glob("learner-*.json")]
    [session] = [r for r in records if str(r["program"]).endswith("/claude")]   # the session's launch record
    assert session["probe"]["passed"] and session["network"] == "isolated" and session["allow"] == ["api.anthropic.com"]


@needs_sandbox
@needs_helix
def test_the_sandboxed_mutator_runs_its_simulator_on_the_training_seeds_only(stand, tmp_path, monkeypatch):
    """RHO's REaaS on the framework's own path: the Trainer's evolver sandbox, the Base Agent's Claude Code session and
    the engine's simulator service (its stand-in, on the loopback). From inside the sandbox the session finds its
    simulator workspace in HELIX's prompt, bundles the adapter's repository there (bin/bundle: the interpreter and
    the adapter as the sandbox shows them), runs the training seeds through the service (ASPIRE_SIM_URL kept, its port
    forwarded) and is refused any other seed; the workspace is writable at its own path."""
    reaas = {"id": "reaas-robosuite-cube_lifting", "suite": "cube_lifting", "task_id": 0, "group": "cube_lifting",
             "debug_seeds": "101-103", "unseen_seeds": "", "split": "reaas", "role": "reaas"}
    root = F.fake_aspire(tmp_path)
    svc = F._Service(tmp_path, root, rows=(reaas,))
    monkeypatch.setenv("ASPIRE_SIM_URL", svc.url)
    (tmp_path / "reaas.jsonl").write_text(json.dumps(reaas) + "\n")
    stand.play({"case": "reply", "text": "looked", "run": (
        "w=$(awk -F'`' '/^[|] cube_lifting [|]/ {print $2}' scratch/agent_task_prompt.md) && cd \"$w\" && "
        "bin/bundle program.py && touch written-here && "
        "{ bin/sim run-batch --seeds 101-102 --program program.py --output-root runs/a > /dev/null; echo train=$?; "
        "bin/sim run --seed 1 --program program.py --output-root runs/b; echo other=$?; }")})
    try:
        trainer = _trainer(tmp_path, reaas={"engine": str(ENGINE / "agent" / "task.py"), "rows": "reaas.jsonl",
                                            "root": str(svc.sessions), "aspire_root": str(root)})
        trainer.train()
    finally:
        svc.close()
    mutator = json.loads((trainer.ws.scratch / "agent_home" / "seen.json").read_text())
    ran = mutator["ran"]
    assert "train=0" in ran["stdout"] and "other=2" in ran["stdout"], ran
    assert "not assigned to you" in ran["stderr"], ran
    [work] = [w for w in (svc.sessions / "rho-mutator").glob(f"{reaas['id']}-*/work")]
    assert (work / "written-here").is_file()                              # writable at its own path
    bundled = (work / "program.py").read_text()
    assert bundled.rstrip().endswith("result = run(get_task_context())") and "def run(task)" in bundled
    assert f"| cube_lifting | 101-103 | `{work}` |" in \
        (trainer.run_dir / "step_0001" / "output" / "mutation_prompt.md").read_text()
    records = [json.loads(r.read_text()) for r in (trainer.run_dir / "sandbox").glob("learner-*.json")]
    [session] = [r for r in records if str(r["program"]).endswith("/claude")]
    assert session["probe"]["passed"] and session["network"] == "isolated"
