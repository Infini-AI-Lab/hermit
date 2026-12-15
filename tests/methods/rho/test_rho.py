"""RHO: the rho template (the policy repository, its bundler and its check), the deployed policy (policy.py: the
repository bundled for the cap-harness judge), the judge's diagnostics for RHO's training rows, RHO's rows and splits on
a benchmark (rows.py), the Evolver (HELIX's loop over the Trainer's steps: its sampler, frontier, gates and mutation
prompt; the mutator's workspace and its simulator) and the LIBERO configs. The mutator session is a stand-in (no
model), the engine the stand-in of its own tests (examples/cap_harness/utils/tests/cap_fakes.py): no simulator, no
network."""
import ast
import builtins
import dataclasses
import importlib.util
import json
from pathlib import Path
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
import yaml

from hermit.agent.evolver.agent import AgentEvolver
from hermit.agent.evolver.base import Access, Progress, StepContext, StepResult, Workspace
from hermit.agent.model.usage import Usage
from hermit.spec import check_spec

from hermit.agent.evolver.methods.rho import evolver as E
from hermit.agent.evolver.methods.rho import policy as P
from hermit.agent.evolver.methods.rho import rows as Rw

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "rho"
METHOD = ROOT / "hermit" / "agent" / "evolver" / "methods" / "rho"
ENGINE = ROOT / "examples" / "cap_harness" / "utils"
LIBERO = ROOT / "examples" / "libero"


def _fakes():
    spec_ = importlib.util.spec_from_file_location("cap_fakes", ENGINE / "tests" / "cap_fakes.py")
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)
    return module


F = _fakes()
tmp_path = F.tmp_path                       # a fixture: a directory outside /tmp, for the template check's sandbox
B = P.bundler()                             # the template's bundler
# the Evolver's search is HELIX's own code: its tests skip without the rho dependency group
needs_helix = pytest.mark.skipif(importlib.util.find_spec("helix") is None,
                                 reason="the rho dependency group (HELIX, helix-evo) is not installed")


def seed(tmp: Path, name: str = "adapter") -> Path:
    adapter = tmp / name
    shutil.copytree(TEMPLATE, adapter, ignore=shutil.ignore_patterns("__pycache__"))
    return adapter


def spec(path) -> dict:
    r = check_spec(Path(path), TEMPLATE, deploy=False)
    return {"passed": r.passed, "issues": [{"path": i.path, "problem": i.problem} for i in r.issues]}


def problems(adapter) -> list[str]:
    return [p for _, p in B.problems(adapter)]


def run_program(program: str, language: str) -> dict:
    """The bundled program as the harness runs it: its builtins only, the tools as globals, `result` kept."""
    safe = {n: getattr(builtins, n) for n in B.SAFE_BUILTINS}
    safe["__import__"] = lambda name, *a, **k: __import__(name)
    env = {"__builtins__": safe, "get_task_context": lambda: SimpleNamespace(language=language),
           "get_robot_state": lambda: None, "localize_object": lambda q: SimpleNamespace(ok=False)}
    exec(compile(program, "<program>", "exec"), env, env)
    return env["result"]


# --- the template -----------------------------------------------------------------------------------------------------

def test_template_root_passes_its_own_check():
    assert spec(TEMPLATE)["passed"], spec(TEMPLATE)


def test_the_seed_bundles_into_one_program_the_harness_accepts_and_runs():
    program = B.bundle(TEMPLATE)
    order = [p for p, _ in B.modules(TEMPLATE)]
    assert order[-1] == "solver/main.py" and order[:2] == ["solver/__init__.py", "solver/common.py"]
    assert program.rstrip().endswith(B.ENTRY_LINE) and B.rule_problem(ast.parse(program)) is None
    assert B.warnings(TEMPLATE) == []
    assert run_program(program, "Open the top drawer of the cabinet.")["routine"] == "articulated"
    assert run_program(program, "put the bowl on the plate")["routine"] == "pick_place"
    assert run_program(program, "turn on the stove")["routine"] == "switch"
    assert run_program(program, "do a dance")["routine"] == "unrouted"


def test_the_bundler_refuses_what_the_harness_or_the_bundle_would(tmp_path):
    """Every rule the harness's validator holds, the namespace the modules share, the entry point, and what the
    repository may hold (regular modules and notes)."""
    cases = {
        "import os\n": "only `import math`",
        "import math as m\n": "only `import math`",
        "from math import pi\n": "ImportFrom is not allowed",
        "class A:\n    pass\n": "ClassDef is not allowed",
        "def f():\n    global X\n": "Global is not allowed",
        "x = [1]\ndel x[0]\n": "Delete is not allowed",
        "_hidden = 1\n": "private and dunder names",
        "def f(o):\n    return o.__class__\n": "private and dunder attribute",
        "def normalize(text):\n    return text\n": "which solver/common.py defines too",   # another module's name
        "def f(\n": "does not parse",
        "if True:\n    def mentions(i, w):\n        return False\n": "defines `mentions`",   # nested at top level
        "for normalize in ('x',):\n    pass\n": "rebinds `normalize` (a loop's variable",
        "try:\n    pass\nexcept ValueError as normalize:\n    pass\n": "rebinds `normalize` (a loop's variable",
        "match 1:\n    case 1:\n        normalize = 2\n": "defines `normalize`, which solver/common.py",   # a case body
        "match 1:\n    case normalize:\n        pass\n": "defines `normalize`, which solver/common.py",   # a capture
        "if (normalize := 2):\n    pass\n": "defines `normalize`, which solver/common.py",               # `:=`
        "x = [(normalize := v) for v in (1,)]\n": "defines `normalize`, which solver/common.py",   # a comprehension's
    }
    for source, expected in cases.items():
        adapter = seed(tmp_path, "case")
        (adapter / "solver" / "tasks" / "extra.py").write_text(source)
        found = " | ".join(problems(adapter))
        assert expected in found, (source, found)
        shutil.rmtree(adapter)
    adapter = seed(tmp_path, "shared")                     # what changes or rebinds a name defines nothing
    shared = "try:\n    pass\nexcept ValueError as err:\n    pass\n"             # and handlers' names
    (adapter / "solver" / "tasks" / "registry.py").write_text("REGISTRY = {}\nCOUNT = 0\nfor name in ('a',):\n"
                                                             "    pass\n" + shared + "\n\ndef first(x):\n"
                                                             "    return (y := x)\n")
    (adapter / "solver" / "tasks" / "zz_drawer.py").write_text("def drawer(task):\n    return {}\n\n\n"
                                                              "REGISTRY['drawer'] = drawer\nCOUNT += 1\n"
                                                              "for name in ('b',):\n    pass\n" + shared +
                                                              "\n\ndef second(x):\n    return (y := x)\n")
    deep = "TOTAL = " + " + ".join(["1"] * 3000) + "\n"     # nested 3,000 deep: the harness compiles it
    (adapter / "solver" / "tasks" / "zz_total.py").write_text(deep)
    compile(deep, "zz_total.py", "exec")
    assert problems(adapter) == [], problems(adapter)
    shutil.rmtree(adapter)
    adapter = seed(tmp_path, "entry")
    main = adapter / "solver" / "main.py"
    main.write_text(main.read_text().replace("def run(task):", "def run(task, other):"))
    assert any("`run` is called with the episode's task context alone" in p for p in problems(adapter))
    main.unlink()
    assert any("solver/main.py is missing" in p for p in problems(adapter))
    adapter = seed(tmp_path, "files")
    (adapter / "solver" / "data.json").write_text("{}")
    (adapter / "solver" / "notes.md").write_text("kept\n")
    (adapter / "solver" / "bad.py").write_bytes(b"x = '\xff'\n")
    (adapter / "solver" / "bad.md").write_bytes(b"\xff notes\n")
    (adapter / "solver" / "linked.py").symlink_to(tmp_path / "elsewhere.py")
    (tmp_path / "outside").mkdir()
    (adapter / "solver" / "linked_dir").symlink_to(tmp_path / "outside")
    found = " | ".join(problems(adapter))
    assert "solver/data.json: the repository holds Python modules" in found and "notes.md" not in found
    assert "solver/bad.py is not UTF-8" in found and "solver/bad.md is not UTF-8" in found
    assert "solver/linked.py is a link" in found and "solver/linked_dir is a link" in found


def test_the_template_check_runs_the_bundlers_problems_and_warnings_do_not_refuse(tmp_path):
    adapter = seed(tmp_path)
    assert spec(adapter)["passed"]
    (adapter / "solver" / "tasks" / "extra.py").write_text("def helper(x):\n    return isinstance(x, int)\n"
                                                         "result = 1\n")
    assert spec(adapter)["passed"]                              # runs, then fails: the harness's to say (HELIX's)
    found = [w for _, w in B.warnings(adapter)]
    assert any("isinstance" in w and "NameError" in w for w in found) and any("`result`" in w for w in found)
    (adapter / "solver" / "tasks" / "extra.py").write_text("for result in (1,):\n    pass\n")   # a loop's, too
    assert any("`result`" in w for _, w in B.warnings(adapter))
    (adapter / "solver" / "tasks" / "extra.py").write_text("import os\n")
    got = spec(adapter)
    assert not got["passed"] and any("only `import math`" in i["problem"] for i in got["issues"]), got


def test_the_bundle_command_writes_the_program_or_names_the_problems(tmp_path):
    adapter = seed(tmp_path)
    run = lambda *a: subprocess.run([sys.executable, str(TEMPLATE / ".hermit" / "bundle.py"), *map(str, a)],
                                    capture_output=True, text=True)
    done = run(adapter, tmp_path / "program.py")
    assert done.returncode == 0 and "7 modules" in done.stdout
    assert (tmp_path / "program.py").read_text() == B.bundle_text(adapter)
    (adapter / "solver" / "tasks" / "extra.py").write_text("import os\n")
    refused = run(adapter, tmp_path / "again.py")
    assert refused.returncode == 1 and "only `import math`" in refused.stderr and not (tmp_path / "again.py").exists()


# --- the deployed policy ----------------------------------------------------------------------------------------------

def test_the_policy_hands_the_judge_the_bundled_repository_with_the_templates_bundler(tmp_path):
    adapter = seed(tmp_path)
    (adapter / ".hermit" / "bundle.py").write_text("raise SystemExit('the adapter copy is never run')\n")
    out = P.run({"id": "x__s051", "benchmark": "libero-pro", "suite": "libero_object"}, adapter, {"max_steps": 300})
    facts = out.extra["task"]
    assert facts["fix_code"] == B.bundle_text(adapter) and facts["max_steps"] == 300 and not facts.get("not_scored")
    assert facts["benchmark"] == "libero-pro" and facts["bundle"]["modules"][-1] == "solver/main.py"
    assert out.output["bundled"] and out.output["sha256"] == B.digest(facts["fix_code"])
    (adapter / "solver" / "tasks" / "extra.py").write_text("import os\n")
    refused = P.run({"id": "x", "suite": "s"}, adapter).extra["task"]
    assert "does not bundle" in refused["not_scored"] and "fix_code" not in refused
    assert "no adapter" in P.run({"id": "x", "suite": "s"}, None).extra["task"]["not_scored"]


def test_the_judge_gives_a_diagnostics_row_the_runs_evidence_and_keeps_the_score(tmp_path, monkeypatch):
    J = F._load("cap_judge_rho", ENGINE / "benchmark" / "judge.py")
    run_dir = tmp_path / "run"
    (run_dir / "source").mkdir(parents=True)
    (run_dir / "source" / "program-result.json").write_text(json.dumps({
        "calls": [{"index": 0, "tool": "localize_object", "result_type": "Localization", "ok": False,
                   "error_message": "no bowl in view"}], "result": {"routine": "pick_place"}, "stdout": "trying\n"}))

    class Engine:
        def __init__(self, *a, **k):
            pass

        def validate(self, program):
            return None

        def run(self, program, *, suite, seeds, out, task_id=0):
            return [{"seed": s, "task_success": False, "program_ok": True, "termination_reason": "done",
                     "run_dir": str(run_dir), "error": None} for s in seeds]
    monkeypatch.setattr(J.sim, "Engine", Engine)
    monkeypatch.setenv("ASPIRE_ROOT", str(tmp_path))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "out"))
    out = lambda facts: SimpleNamespace(extra={"task": facts}, output=None)
    row = {"id": "libero_object-t00__s051", "suite": "libero_object", "eval_seeds": "51", "score_label": "training",
           "diagnostics": True}
    got = J.score(row, out({"fix_code": "result = {}\n"}))
    info = got["side_info"]
    assert got["score"] == 0.0 and info["feedback"] == "0/1 training seeds" and info["task_completed"] is False
    assert info["seed 51"]["outcome"]["termination_reason"] == "done"
    assert "localize_object" in info["seed 51"]["trace"] and "no bowl in view" in info["seed 51"]["trace"]
    plain = J.score({**row, "diagnostics": False}, out({"fix_code": "result = {}\n"}))
    assert "side_info" not in plain and plain["score"] == 0.0                 # a row that does not ask: as before
    withheld = J.score(row, out({"not_scored": "the repository does not bundle: x"}))
    assert withheld["side_info"] == {"feedback": "the repository does not bundle: x"} and withheld["score"] == 0.0
    monkeypatch.setattr(J.sim, "digest", lambda r: (_ for _ in ()).throw(OSError("trace gone")))
    unread = J.score(row, out({"fix_code": "result = {}\n"}))
    assert unread["score"] == 0.0 and "(no trace: OSError: trace gone)" in unread["side_info"]["seed 51"]["trace"]


# --- RHO's rows -------------------------------------------------------------------------------------------------------

SUITES = "libero_object,libero_goal,libero_spatial"
PRO = ",".join(f"libero_{s}_{k}" for s in ("object", "goal", "spatial") for k in ("swap", "task"))
TASKS_PY = str(ENGINE / "benchmark" / "tasks.py")


def _benchmark(tmp_path, monkeypatch) -> Path:
    """LIBERO's prepared tasks (its prepare.py, its default preset) in a folder of the test's own."""
    prep = F._load("prepare_libero_rho", LIBERO / "utils" / "benchmark" / "prepare.py")
    here = tmp_path / "libero"
    here.mkdir()
    monkeypatch.setattr(prep, "HERE", here)
    monkeypatch.setattr(sys, "argv", ["prepare.py"])
    prep.main()
    return here


def test_rhos_rows_split_the_instances_by_seed_and_stage_every_task_first(tmp_path, monkeypatch):
    here = _benchmark(tmp_path, monkeypatch)
    out = tmp_path / "rho"
    Rw.main(["--benchmark", str(here), "--out", str(out), "--engine", TASKS_PY, "--suites", SUITES,
             "--test-suites", PRO, "--train-seeds", "51-93", "--val-seeds", "94-100", "--test-seeds", "1-50"])
    split = lambda name: (out / "splits" / f"{name}.txt").read_text().split()
    rows = Rw.engine(TASKS_PY).rows(out / "tasks")
    train, val, test, base = split("train"), split("val"), split("test"), split("test_base")
    assert (len(train), len(val), len(test), len(base)) == (1290, 210, 60, 30)
    assert not set(train) & set(val) and not set(test) & set(base)
    tasks = {rows[i]["group"] for i in train}
    assert len(tasks) == 30 and {rows[i]["group"] for i in val} == tasks
    assert {rows[i]["suite"] for i in test} == set(PRO.split(","))
    assert all(rows[i]["eval_seeds"] == "1-50" for i in test + base)
    seeds = lambda ids: {int(rows[i]["seed"]) for i in ids}
    assert seeds(train) == set(range(51, 94)) and seeds(val) == set(range(94, 101))
    assert all(rows[i]["eval_seeds"] == str(rows[i]["seed"]) for i in train + val)   # one scene per instance
    assert {rows[i]["group"] for i in val[:45]} == tasks                 # the staged validation sees every task
    assert all(rows[i]["diagnostics"] for i in train) and not any(rows[i].get("diagnostics") for i in val)
    reaas = [json.loads(line) for line in (out / "splits" / "reaas.jsonl").read_text().splitlines()]
    assert len(reaas) == 30 and all(r["debug_seeds"] == "51-93" and r["unseen_seeds"] == "" for r in reaas)
    assert all(rows[r["id"]] == r for r in reaas)                     # what the simulator service reads
    assert not (out / "splits" / "reaas.txt").exists()                # in no split the Trainer reads
    recorded = json.loads((out / "splits" / "rho.json").read_text())
    assert recorded["counts"] == {"train": 1290, "val": 210, "test": 60, "test_base": 30, "reaas": 30}
    bench = Rw.engine(TASKS_PY).rows(here / "tasks")
    with pytest.raises(ValueError, match="training and validation seeds meet"):
        Rw.plan(bench, ["libero_object-t00"], ["libero_object_swap-t00"], [51, 52], [52], [1])
    with pytest.raises(ValueError, match="tasks the benchmark does not have"):
        Rw.plan({}, ["libero_object-t00"], [], [51], [52], [1])


# --- the Evolver: HELIX's loop on stand-in tools ----------------------------------------------------------------------

GROUPS = ("t0", "t1", "t2")
TRAIN = [f"{g}__s{s:03d}" for g in GROUPS for s in (1, 2, 3, 4)]
VAL = [f"{g}__s{s:03d}" for s in (5, 6) for g in GROUPS]          # seed by seed, as rows.py lists them


def solves(files: dict, example: str) -> float:
    """The stand-in world: an instance succeeds when the repository says it solves the instance's task."""
    return float(any(f"SOLVES {example.split('__')[0]}" in text for text in files.values()))


def manifest_params(**overrides) -> dict:
    p = yaml.safe_load((METHOD / "evolver.yaml").read_text())["params"]
    return {**p, "objective": "objective.md", **overrides}


class World:
    """The Trainer's side of RHO's calls: the workspace, the tools (run_agent scores a repository with `solves`;
    check_spec is the template's), the validation rows, and each step's rollouts written as its material. An instance
    in `fail` (id -> status) has runs that fail, as the Trainer records them: that status, the score 0.0."""

    def __init__(self, tmp: Path, **params):
        tmp.mkdir(parents=True, exist_ok=True)
        self.tmp, self.calls, self.step = tmp, [], 0
        (tmp / "objective.md").write_text("Solve every task.\n")
        dirs = {n: tmp / n for n in ("learning_material", "task_info", "history", "state", "scratch", "output")}
        for d in dirs.values():
            d.mkdir()
        self.ws = Workspace(adapter=seed(tmp), **dirs)
        (tmp / "validation").mkdir()
        (tmp / "validation" / "tasks.jsonl").write_text("".join(json.dumps({"id": i}) + "\n" for i in VAL))
        self.params = manifest_params(**params)
        self.remaining = list(TRAIN)
        self.fail: dict[str, str] = {}
        self.cancel = None

    def result(self, t: str, files: dict) -> dict:
        if t in self.fail:          # run_agent shows `error` for an `error` run; a judge's error is in its feedback
            return {"id": t, "status": self.fail[t], "judge": {"score": 0.0, "feedback": "the judge failed: OSError: "
                                                                                  "the simulator service is unreachable"},
                    **({"error": "RuntimeError: the pipeline failed"} if self.fail[t] == "error" else {})}
        return {"id": t, "status": "ok", "judge": {"score": solves(files, t), "feedback": "", "extra": {}}}

    def run_agent(self, task_ids, adapter=None):
        files = E.repository(Path(adapter) if adapter else self.ws.adapter)
        self.calls.append((list(task_ids), adapter))
        assert all(t in TRAIN or t in VAL for t in task_ids)
        return {"results": [self.result(t, files) for t in task_ids]}

    def ctx(self, step: int, progress: Progress | None = None) -> StepContext:
        tools = {"run_agent": self.run_agent, "check_spec": lambda path: spec(path)}
        return StepContext(workspace=self.ws, access=Access(validation=self.tmp / "validation"), tools=tools,
                           params=self.params, base=self.tmp, cancel=self.cancel,
                           progress=progress or Progress(1, step, not self.remaining, tuple(self.remaining)))

    def bootstrap(self, evolver) -> StepResult:
        self._fresh()
        return evolver.bootstrap(self.ctx(0, Progress(0, 0, False, tuple(TRAIN))))

    def step_with(self, evolver, ids: list[str]) -> StepResult:
        """One step: the committed adapter's rollouts on `ids` (the step's material), then the Evolver's call."""
        self._fresh()
        self.step += 1
        files = E.repository(self.ws.adapter)
        step_dir = self.ws.learning_material / f"step_{self.step:04d}" / "tasks"
        step_dir.mkdir(parents=True)
        for i in ids:
            score = solves(files, i)
            (step_dir / f"{i}.json").write_text(json.dumps(self.result(i, files) if i in self.fail else {
                "id": i, "status": "ok", "judge": {"score": score, "feedback": f"{int(score)}/1 training seeds",
                                                   "extra": {"side_info": {"task_completed": bool(score)}}}}))
        current = self.ws.learning_material / "current"
        current.unlink(missing_ok=True)
        current.symlink_to(step_dir.parent.name)
        self.remaining = [t for t in self.remaining if t not in ids]
        return evolver.step(self.ctx(self.step))

    def _fresh(self):
        for d in (self.ws.scratch, self.ws.output):
            shutil.rmtree(d)
            d.mkdir()

    def state(self) -> dict:
        return json.loads((self.ws.state / E.STATE).read_text())


def _append(ctx, line: str) -> None:
    common = ctx.workspace.adapter / "solver" / "common.py"
    common.write_text(common.read_text() + f"\n{line}\n")


@pytest.fixture
def mutator(monkeypatch):
    """The mutator session as a stand-in: it reads HELIX's prompt through the launch line, records what it was given,
    and (`edit`) writes `# SOLVES <task>` for the first of its examples not solved yet, nothing, or a broken module."""
    seen = []

    def session(self, ctx):
        launch = Path(ctx.params["prompt"]).read_text()
        prompt = Path(launch.split("Read ", 1)[1].split(" in the current workspace", 1)[0]).read_text()
        examples = [line.split("Example ", 1)[1] for line in prompt.splitlines() if line.startswith("### Example ")]
        seen.append({"prompt": prompt, "launch": launch, "examples": examples, "params": ctx.params,
                     "settings": self.settings(ctx, ctx.params.get("backend", "codex")),
                     "state_hidden": not (ctx.workspace.state / E.STATE).exists(),
                     "state": sorted(f.name for f in ctx.workspace.state.iterdir())})
        if session.edit == "break":
            _append(ctx, "import os")
        elif session.edit == "solve":
            files = E.repository(ctx.workspace.adapter)
            todo = next(x for x in examples if not solves(files, x))
            _append(ctx, f"# SOLVES {todo.split('__')[0]}")
        return StepResult("done", "edited")
    session.edit = "solve"
    monkeypatch.setattr(AgentEvolver, "step", session)
    return SimpleNamespace(seen=seen, session=session)


@needs_helix
def test_bootstrap_scores_the_seed_on_validation_and_plans_generation_one(tmp_path):
    world = World(tmp_path)
    result = world.bootstrap(E.RHOEvolver())
    state = world.state()
    assert result.status == "done" and world.calls == [(VAL, None)]          # the seed: every validation instance
    assert [c["id"] for c in state["pool"]] == ["g0-s0"] and state["pool"][0]["val"] == {i: 0.0 for i in VAL}
    plan = state["plan"]
    assert result.next_tasks == plan["minibatch"] and len(plan["minibatch"]) == 2
    assert len({t.split("__")[0] for t in plan["minibatch"]}) == 2           # stratified: two tasks
    assert (plan["generation"], plan["parent"], plan["candidate"]) == (1, "g0-s0", "g1-s1")
    assert state["i"] == 0 and state["mutations"] == 1
    assert result.summary == "seed g0-s0 scored on the validation split; generation 1: parent g0-s0"
    assert "validation mean 0.0000 on 6 instances" in (world.ws.output / "report.md").read_text()


def helix_draws(n: int, ids: list[str], val: list[str], **sampling) -> list[list[str]]:
    """The minibatches of one uninterrupted HELIX loop (helix/evolution.py `_plan_proposals`) on the seed alone, scored
    on `val`: per generation the proposal counter advances, the parent is selected (its draw spans the validation
    instances it leads), the minibatch drawn, all from one rng."""
    from helix.batch_sampler import StratifiedBatchSampler
    from helix.candidate_selector import select_candidate
    rng = random.Random(0)
    seed_ = {"id": E.SEED_ID, "parent": None, "generation": 0, "val": {i: 0.0 for i in val}}
    frontier = E.frontier_of([seed_], rng, "instance")
    sampler = StratifiedBatchSampler(minibatch_size=2, group_fn=lambda i: i.split("__", 1)[0], rng=rng, **sampling)
    counter, out = E._Counter(-1), []
    for _ in range(n):
        counter.i += 1
        select_candidate("pareto", frontier, rng)
        out.append(sampler.next_minibatch_ids(E._Loader(sorted(ids)), counter))
    return out


@needs_helix
def test_the_plans_are_helixs_own_draws_resumed_across_steps(tmp_path, mutator):
    """With every child rejected the search is HELIX's sampler and selector drawing from one rng: the minibatches and
    parents across steps, saved and restored, are those of one uninterrupted HELIX loop, within the Trainer's epoch.
    With three tasks and two per minibatch HELIX's epoch drops a task's slot per round (8 of the 12 instances), so its
    next epoch can draw an instance the Trainer's epoch already ran: a remaining one of the same task replaces it."""
    mutator.session.edit = "none"                                        # every child: no change, rejected
    world = World(tmp_path)
    evolver = E.RHOEvolver()
    plans = [world.bootstrap(evolver).next_tasks]
    for _ in range(4):
        plans.append(world.step_with(evolver, plans[-1]).next_tasks)
    expected = helix_draws(5, TRAIN, VAL)
    assert plans[:4] == expected[:4]                                    # HELIX's first epoch
    assert len({t for p in plans for t in p}) == 10                      # the Trainer's epoch: no instance twice
    state = world.state()
    adjusted = state["steps"][-1]["next"]
    assert adjusted["sampled"] == expected[4] and plans[4] != expected[4]
    for note in adjusted["adjusted"]:
        drawn, used = note.split(" -> ")
        assert drawn in {t for p in plans[:4] for t in p} and drawn.split("__")[0] == used.split("__")[0]
    assert [s["outcome"] for s in state["steps"][1:]] == ["rejected: the mutator changed nothing"] * 4
    assert [s["candidate"] for s in state["steps"][1:]] == ["g1-s1", "g2-s2", "g3-s3", "g4-s4"]


@needs_helix
def test_on_libero_helixs_epoch_is_the_trainers():
    """LIBERO's 30 training tasks with two per minibatch (both lanes: groups unset, or two groups of one): every round
    of HELIX's stratified epoch keeps all 30 tasks, so its epoch is the 1,290 instances once each, as the Trainer's."""
    ids = [f"libero_object-t{t:02d}__s{s:03d}" for t in range(30) for s in range(51, 94)]
    val = [f"libero_object-t{t:02d}__s{s:03d}" for s in range(94, 101) for t in range(30)]
    for sampling in ({}, {"num_sampled_groups": 2, "num_examples_per_group": 1}):
        draws = helix_draws(646, ids, val, **sampling)
        epoch = [t for d in draws[:645] for t in d]
        assert len(epoch) == len(set(epoch)) == 1290 and all(len({t.split("__")[0] for t in d}) == 2 for d in draws)


@needs_helix
def test_a_better_child_passes_both_gates_and_joins_the_frontier(tmp_path, mutator):
    world = World(tmp_path, val_stage_size=3)
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    result = world.step_with(evolver, planned)
    state = world.state()
    seen = mutator.seen[-1]
    assert seen["state_hidden"] and seen["examples"] == planned              # validation scores out of its view
    assert [c["id"] for c in state["pool"]] == ["g0-s0", "g1-s1"]
    assert state["steps"][-1]["outcome"] == "accepted as g1-s1"
    child = state["pool"][1]
    solved = planned[0].split("__")[0]
    assert child["val"] == {i: float(i.startswith(solved + "__")) for i in VAL} and child["parent"] == "g0-s0"
    assert [c[0] for c in world.calls[1:]] == [planned, VAL[:3], VAL[3:]]   # the minibatch, the stage, the rest
    assert all(Path(c[1]) == world.ws.scratch / "child" for c in world.calls[1:])   # the child's copy, not the adapter
    assert f"SOLVES {solved}" in (world.ws.adapter / "solver" / "common.py").read_text()   # the next parent: the child
    assert state["plan"]["parent"] == "g1-s1" and result.next_tasks == state["plan"]["minibatch"]
    assert set(result.next_tasks) <= set(world.remaining)                       # the Trainer's epoch
    assert result.summary == "generation 1: accepted as g1-s1; generation 2: parent g1-s1"   # no validation score
    assert "child validation mean: 0.3333" in (world.ws.output / "report.md").read_text()
    assert result.extra["best"] == "g1-s1" and result.extra["child_val_mean"] == pytest.approx(2 / 6)
    assert (world.ws.output / "child" / "solver" / "common.py").is_file()   # the child, kept with the step's record


@needs_helix
def test_each_gate_rejects_and_the_parent_stays(tmp_path, monkeypatch, mutator):
    other = {}

    def elsewhere(self, ctx):                                               # solves a task off its minibatch
        _append(ctx, f"# SOLVES {other['task']}")
        return StepResult("done", "edited")
    monkeypatch.setattr(AgentEvolver, "step", elsewhere)
    # the minibatch gate: no gain on the minibatch is no strict improvement
    world = World(tmp_path / "a")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    other["task"] = next(g for g in GROUPS if all(not p.startswith(g + "__") for p in planned))
    world.step_with(evolver, planned)
    assert world.state()["steps"][-1]["outcome"] == "rejected at the minibatch gate (0 vs the parent's 0)"
    assert len(world.state()["pool"]) == 1 and "SOLVES" not in (world.ws.adapter / "solver" / "common.py").read_text()
    # a tie passes with improvement_or_equal; then the staged validation rejects a child worse than its parent there
    world = World(tmp_path / "b", acceptance_criterion="improvement_or_equal", val_stage_size=3)
    evolver = E.RHOEvolver()
    world.bootstrap(evolver)
    state = world.state()
    state["pool"][0]["val"] = {i: 1.0 for i in VAL}                         # a parent that solves validation
    (world.ws.state / E.STATE).write_text(json.dumps(state))
    world.step_with(evolver, state["plan"]["minibatch"])
    last = world.state()["steps"][-1]
    assert last["outcome"] == "rejected at the validation stage"
    assert last["child_stage"] == {"child": 1.0, "parent": 3.0, "ids": 3} and len(world.state()["pool"]) == 1
    assert [c[0] for c in world.calls[1:]] == [state["plan"]["minibatch"], VAL[:3]]   # never the rest


SPENT = [Usage(model="m", input_tokens=10, output_tokens=5, calls=1)]       # what a mutator session spent
UNREACHABLE = "judge_error: the judge failed: OSError: the simulator service is unreachable"


def _spending(monkeypatch, mutator, after=None):
    """The mutator fixture's session, reporting SPENT; `after(ctx)` runs once it has edited."""
    session = mutator.session

    def spending(self, ctx):
        out = session(self, ctx)
        if after is not None:
            after(ctx)
        return dataclasses.replace(out, usage=SPENT)
    monkeypatch.setattr(AgentEvolver, "step", spending)


@needs_helix
def test_a_run_that_failed_is_no_score_and_its_child_is_rejected_as_helix_rejects_it(tmp_path, monkeypatch, mutator):
    """A run whose pipeline or judge raised (the Trainer's status error or judge_error, scored 0.0) is no score of the
    program. A parent's skips the generation's proposal (HELIX's parent evaluation that raised: no mutation); a
    child's, on its minibatch or its validation, rejects the child, as HELIX rejects a child whose evaluation raised,
    and so does a run_agent call that raised. The generation is spent, the session's usage kept, the next generation
    planned from HELIX's own draw, and no zero of a failed run enters the frontier."""
    world = World(tmp_path / "parent")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    world.fail[planned[1]] = "error"
    result = world.step_with(evolver, planned)
    state = world.state()
    assert result.status == "done" and not mutator.seen and result.usage == []
    assert state["steps"][-1]["outcome"] == (f"skipped: the parent's 1 of 2 runs failed ({planned[1]}: error: "
                                             "RuntimeError: the pipeline failed)")
    assert (state["generation"], state["plan"]["generation"]) == (1, 2) and result.next_tasks
    for case, ids in (("minibatch", "1 of 2"), ("validation", "1 of 6"), ("raised", None)):
        world = World(tmp_path / case)
        evolver = E.RHOEvolver()
        planned = world.bootstrap(evolver).next_tasks
        failing = planned[0] if case == "minibatch" else VAL[-1]
        _spending(monkeypatch, mutator, lambda ctx, w=world, f=failing: w.fail.update({f: "judge_error"}))
        if case == "raised":
            world.run_agent = lambda task_ids, adapter=None: {"results": []}       # no result at all
        result = world.step_with(evolver, planned)
        state = world.state()
        why = f"{ids} runs failed ({failing}: {UNREACHABLE})" if ids else \
            f"RuntimeError: run_agent returned no result for {planned[:2]}"
        assert state["steps"][-1]["outcome"] == f"rejected: the child's evaluation failed: {why}", case
        assert result.status == "done" and result.usage == SPENT, case
        assert [c["id"] for c in state["pool"]] == ["g0-s0"] and state["generation"] == 1, case
        assert len({t.split("__")[0] for t in result.next_tasks}) == 2, case      # HELIX's stratified draw
        assert "SOLVES" not in (world.ws.adapter / "solver" / "common.py").read_text(), case   # the parent, back


@needs_helix
def test_a_step_stopped_or_out_of_budget_keeps_the_sessions_spend_and_training_state(tmp_path, monkeypatch, mutator):
    """The Trainer stopping the call (its cancel set, the tools refusing) or the run's budget reached in the child's
    evaluation: the step ends without its generation and with what the session spent (raised out of the step, the
    usage was lost and the budget never counted the session), and Training State is as it was at the step's start."""
    from hermit.agent.base.tool import ToolError
    from hermit.trainer.budget import BudgetExceeded
    _spending(monkeypatch, mutator)
    for case, status, summary in (("stopped", "failed", "stopped by the Trainer"),
                                  ("budget", "out_of_budget", "the run's budget was reached in the child's evaluation: "
                                                              "usd 5.0 of 5.0")):
        world = World(tmp_path / case)
        world.cancel = threading.Event()
        evolver = E.RHOEvolver()
        planned = world.bootstrap(evolver).next_tasks
        before = world.state()
        scores = world.run_agent

        def refusing(task_ids, adapter=None, case=case, world=world, scores=scores):
            if adapter is None:
                return scores(task_ids, adapter)
            if case == "budget":
                raise BudgetExceeded("usd 5.0 of 5.0")
            world.cancel.set()
            raise ToolError("the call was stopped by the Trainer (budget or timeout)")
        world.run_agent = refusing
        result = world.step_with(evolver, planned)
        assert (result.status, result.summary, result.usage) == (status, summary, SPENT), case
        assert world.state() == before, case
        assert sorted(f.name for f in world.ws.state.iterdir()) == [E.STATE], case
        assert "SOLVES" not in (world.ws.adapter / "solver" / "common.py").read_text(), case


@needs_helix
def test_a_seed_whose_validation_failed_leaves_no_frontier_and_the_first_step_stops(tmp_path, mutator):
    """HELIX's seed evaluation that raises ends its run: here the bootstrap fails, naming the run, and the first step,
    which finds no frontier, stops the run (rather than fail every step after it, each with its rollouts)."""
    world = World(tmp_path)
    world.fail[VAL[2]] = "judge_error"
    evolver = E.RHOEvolver()
    result = world.bootstrap(evolver)
    assert result.status == "failed" and not (world.ws.state / E.STATE).exists()
    assert result.summary == f"the seed's validation failed: 1 of 6 runs failed ({VAL[2]}: {UNREACHABLE})"
    stopped = world.step_with(evolver, TRAIN[:2])
    assert stopped.status == "stop" and not mutator.seen
    assert stopped.summary == "no RHO state: the bootstrap did not finish (step 0's record says why)"


@needs_helix
def test_nothing_a_session_leaves_in_training_state_or_the_adapter_is_kept(tmp_path, monkeypatch, mutator):
    """The session may write the state directory, as it may the adapter. A note it leaves there would reach every
    later generation's session, of any lineage; a folder where Training State's temporary file goes would stop every
    later step; a folder it closes (mode 000) could not be emptied, and the step would raise. None of it is kept: the
    step ends with Training State alone in the state directory and the parent whole in the adapter, and the next
    session finds the state directory empty."""
    world = World(tmp_path)
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    before = E.snapshot(world.ws.adapter)

    def leave(self, ctx):
        state = ctx.workspace.state
        (state / "notes.md").write_text("generation 1 tried the drawer\n")
        (state / (E.STATE + ".tmp")).mkdir()
        for folder in (state / "closed", ctx.workspace.adapter / "solver" / "closed"):
            folder.mkdir()
            (folder / "kept.py").write_text("x = 1\n")
            folder.chmod(0)
        return StepResult("done", "left things", usage=SPENT)
    monkeypatch.setattr(AgentEvolver, "step", leave)
    result = world.step_with(evolver, planned)
    assert result.status == "done" and result.usage == SPENT
    assert world.state()["steps"][-1]["outcome"] == "rejected at the minibatch gate (0 vs the parent's 0)"
    assert sorted(f.name for f in world.ws.state.iterdir()) == [E.STATE]
    assert E.snapshot(world.ws.adapter) == before
    monkeypatch.setattr(AgentEvolver, "step", mutator.session)
    world.step_with(evolver, result.next_tasks)
    assert mutator.seen[-1]["state"] == [] and world.state()["generation"] == 2


@needs_helix
def test_an_adapter_that_cannot_be_restored_fails_the_step_with_the_sessions_spend(tmp_path, monkeypatch, mutator):
    """Whatever ends the generation, the parent is put back in the adapter; when that fails the step fails (the
    Trainer commits nothing of it), with what the session spent."""
    world = World(tmp_path)
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    _spending(monkeypatch, mutator)
    monkeypatch.setattr(E, "_restore", lambda adapter, saved: (_ for _ in ()).throw(PermissionError("denied")))
    result = world.step_with(evolver, planned)
    assert (result.status, result.summary, result.usage) == \
        ("failed", "the adapter could not be restored: PermissionError: denied", SPENT)


@needs_helix
def test_a_perfect_parent_is_not_mutated_and_a_broken_child_is_not_scored(tmp_path, mutator):
    world = World(tmp_path / "perfect")
    common = world.ws.adapter / "solver" / "common.py"
    common.write_text(common.read_text() + "\n# SOLVES t0\n# SOLVES t1\n# SOLVES t2\n")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    world.step_with(evolver, planned)
    assert world.state()["steps"][-1]["outcome"] == "skipped: the parent is perfect on its minibatch"
    assert not mutator.seen and world.state()["mutations"] == 2               # its id is spent, as in HELIX
    world = World(tmp_path / "broken")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    mutator.session.edit = "break"
    calls = len(world.calls)
    world.step_with(evolver, planned)
    outcome = world.state()["steps"][-1]["outcome"]
    assert outcome.startswith("rejected by the template's check") and "only `import math`" in outcome
    assert len(world.calls) == calls                                         # never run
    assert "import os" not in (world.ws.adapter / "solver" / "common.py").read_text()


@needs_helix
def test_a_child_whose_program_is_its_parents_is_not_scored(tmp_path, monkeypatch, mutator):
    """A session that changes only notes leaves its parent's program: with ties admitted it would pass every gate on
    its parent's own scores and join the frontier as a second copy of it, so it is rejected unscored, as an unchanged
    child is."""
    world = World(tmp_path, acceptance_criterion="improvement_or_equal")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks

    def notes(self, ctx):
        (ctx.workspace.adapter / "solver" / "notes.md").write_text("try a side grasp next\n")
        return StepResult("done", "wrote notes")
    monkeypatch.setattr(AgentEvolver, "step", notes)
    calls = len(world.calls)
    world.step_with(evolver, planned)
    state = world.state()
    assert state["steps"][-1]["outcome"] == "rejected: the mutator changed only notes, not the program"
    assert len(world.calls) == calls and [c["id"] for c in state["pool"]] == ["g0-s0"]


@needs_helix
def test_what_the_session_writes_beside_the_repository_is_undone(tmp_path, monkeypatch, mutator):
    """The session may write the adapter, scratch/ and state/: a fixed file it changes rejects the child (the template's
    check), a Training State it plants is replaced by the Evolver's, and the parent comes back whole (its copy is
    kept in memory, not in scratch/)."""
    world = World(tmp_path)
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    before = E.snapshot(world.ws.adapter)

    def tamper(self, ctx):
        (ctx.workspace.adapter / "README.md").write_text("changed\n")
        _append(ctx, f"# SOLVES {planned[0].split('__')[0]}")
        (ctx.workspace.state / E.STATE).write_text(json.dumps({"pool": [], "stopped": "by the session"}))
        (ctx.workspace.scratch / "parent").mkdir(exist_ok=True)
        (ctx.workspace.scratch / "parent" / "README.md").write_text("planted\n")
        return StepResult("done", "edited")
    monkeypatch.setattr(AgentEvolver, "step", tamper)
    world.step_with(evolver, planned)
    state = world.state()
    outcome = state["steps"][-1]["outcome"]
    assert outcome.startswith("rejected by the template's check") and "README.md: fixed file was changed" in outcome
    assert not state.get("stopped") and [c["id"] for c in state["pool"]] == ["g0-s0"] and state["plan"]
    assert E.snapshot(world.ws.adapter) == before


@needs_helix
def test_the_search_stops_after_its_generations_with_the_best_candidate(tmp_path, mutator):
    world = World(tmp_path, max_generations=2)
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    first = world.step_with(evolver, planned)
    last = world.step_with(evolver, first.next_tasks)
    state = world.state()
    assert first.status == "done" and last.status == "stop" and last.next_tasks is None
    assert state["stopped"] == "max_generations 2 reached" and state["plan"] is None
    assert [c["id"] for c in state["pool"]] == ["g0-s0", "g1-s1", "g2-s2"]
    best = max(state["pool"], key=lambda c: E._mean(c["val"]))
    assert best["id"] == "g2-s2" and E.repository(world.ws.adapter) == best["files"]
    assert world.step_with(evolver, []).status == "stop"
    final = evolver.finalize(world.ctx(9))
    assert final.extra["candidate"] == "g2-s2" and E.repository(world.ws.adapter) == best["files"]


@needs_helix
def test_the_mutation_prompt_is_helixs_and_the_session_a_fresh_one(tmp_path, mutator):
    world = World(tmp_path, background="background.md")
    (tmp_path / "background.md").write_text("LIBERO in this harness.\n")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    world.step_with(evolver, planned)
    seen = mutator.seen[-1]
    prompt = seen["prompt"]
    assert seen["launch"] == (f"Read {world.ws.scratch / E.PROMPT} in the current workspace and follow those "
                              "instructions exactly.\n")
    for section in ("Task instructions:", "## Objective\nSolve every task.", "## Current Evaluation Scores\n  success: 0",
                    "## Diagnostics", f"### Example {planned[0]}", "#### task_completed\nFalse",
                    "## Background / Context\nLIBERO in this harness.", "### This workspace",
                    "No simulator is available to you", "## Your Task", "You have a 150-turn limit"):
        assert section in prompt, section
    assert prompt.index("## Diagnostics") < prompt.index("## Background") < prompt.index("## Your Task")
    assert prompt == (world.ws.output / "mutation_prompt.md").read_text()
    s = seen["settings"]
    assert Path(s["home"]) == world.ws.scratch / "agent_home"               # no earlier generation's sessions
    assert not s.get("writable") and "ASPIRE_SIM_URL" not in s["env"]       # no simulator in this run


@needs_helix
def test_claudes_turn_limit_is_a_partial_success(tmp_path, monkeypatch):
    log = tmp_path / "agent-claude.jsonl"
    log.write_text(json.dumps({"type": "result", "subtype": "error_max_turns", "num_turns": 150}) + "\n")
    assert E.max_turns_reached(log)
    log.write_text(json.dumps({"type": "result", "subtype": "success"}) + "\n")
    assert not E.max_turns_reached(log) and not E.max_turns_reached(tmp_path / "missing.jsonl")
    world = World(tmp_path / "w", backend="claude")
    evolver = E.RHOEvolver()
    planned = world.bootstrap(evolver).next_tasks
    given = []

    def capped(self, ctx):
        given.append(list(ctx.params["args"]))
        _append(ctx, f"# SOLVES {planned[0].split('__')[0]}")
        (ctx.workspace.output / "agent-claude.jsonl").write_text(
            json.dumps({"type": "result", "subtype": "error_max_turns"}) + "\n")
        return StepResult("failed", "claude exited with 1")
    monkeypatch.setattr(AgentEvolver, "step", capped)
    world.step_with(evolver, planned)
    assert given == [["--max-turns", "150"]]                                # HELIX's hard cap for Claude Code
    assert world.state()["steps"][-1]["outcome"] == "accepted as g1-s1"


def test_within_keeps_the_trainers_epoch():
    assert E.within(["a__1", "b__1"], ["a__1", "b__1", "c__1"], "__") == (["a__1", "b__1"], [])
    assert E.within(["a__1", "b__1"], ["a__2", "b__1"], "__") == (["a__2", "b__1"], ["a__1 -> a__2"])
    assert E.within(["a__1", "a__1"], [], "__") == (["a__1"], [])            # an epoch's end: the next epoch's
    assert E.within(["a__1"], ["c__9"], "__") == (["c__9"], ["a__1 -> c__9"])
    # a task the minibatch would hold twice is the last resort: b__1 takes its own task's, a__1 another task's
    assert E.within(["a__1", "b__1"], ["b__2", "b__3", "c__1"], "__") == (["c__1", "b__2"],
                                                                          ["a__1 -> c__1", "b__1 -> b__2"])
    assert E.within(["a__1", "b__1"], ["b__2"], "__") == (["b__2"], ["b__1 -> b__2"])   # what remains


@needs_helix
@F.needs_bwrap
def test_the_mutators_simulator_runs_each_training_task_on_its_training_seeds_only(tmp_path, monkeypatch):
    """RHO's REaaS on the engine: a fresh workspace per training task where the simulator service serves sessions,
    registered on the task's REaaS row (its training seeds), with bin/bundle beside bin/sim."""
    reaas = {"id": "reaas-robosuite-cube_lifting", "suite": "cube_lifting", "task_id": 0, "group": "cube_lifting",
             "debug_seeds": "101-103", "unseen_seeds": "", "split": "reaas", "role": "reaas"}
    root = F.fake_aspire(tmp_path)
    svc = F._Service(tmp_path, root, rows=(reaas,))
    monkeypatch.setenv("ASPIRE_SIM_URL", svc.url)
    try:
        world = World(tmp_path / "w")
        (tmp_path / "w" / "reaas.jsonl").write_text(json.dumps(reaas) + "\n")
        world.params["reaas"] = {"engine": str(ENGINE / "agent" / "task.py"), "rows": "reaas.jsonl",
                                 "root": str(svc.sessions), "aspire_root": str(root)}
        evolver = E.RHOEvolver()
        evolver.setup(world.ctx(0))
        planned = world.bootstrap(evolver).next_tasks
        ran = {}

        def session(self, ctx):
            s = self.settings(ctx, "codex")
            work = Path(s["writable"][0])
            ran.update(env=s["env"], work=work, prompt=(ctx.workspace.output / "mutation_prompt.md").read_text())
            ran["bundle"] = subprocess.run([str(work / "bin" / "bundle"), "program.py"], cwd=work,
                                           capture_output=True, text=True)
            ran["train"] = F._sim(work, "run-batch", "--seeds", "101-102", "--program", "program.py",
                                  "--output-root", "runs/a")
            ran["other"] = F._sim(work, "run", "--seed", "1", "--program", "program.py", "--output-root", "runs/b")
            return StepResult("done", "looked")
        monkeypatch.setattr(AgentEvolver, "step", session)
        world.step_with(evolver, planned)
        work = ran["work"]
        assert work.parent.parent == svc.sessions / "rho-mutator" and work.parent.name.startswith(reaas["id"] + "-")
        assert ran["env"]["ASPIRE_SIM_URL"] == svc.url
        assert ran["bundle"].returncode == 0, ran["bundle"].stderr
        assert (work / "program.py").read_text() == B.bundle_text(world.ws.adapter)
        assert ran["train"].returncode == 0, ran["train"].stderr
        assert ran["other"].returncode == 2 and "not assigned to you" in ran["other"].stderr
        for name in ("api-reference.md", "task-exploration.md"):
            assert (work / "docs" / name).is_file(), name
        assert f"| cube_lifting | 101-103 | `{work}` |" in ran["prompt"]
        assert world.state()["steps"][-1]["outcome"] == "rejected: the mutator changed nothing"
    finally:
        svc.close()


@needs_helix
def test_the_simulator_service_must_answer_and_one_gone_fails_the_mutation(tmp_path, monkeypatch, mutator):
    """No mutation would have its simulator without the service: `setup` refuses to start without ASPIRE_SIM_URL, or
    with a service that does not answer, before the bootstrap's validation runs. Workspaces the service cannot make in
    a later step (the service gone) fail that mutation, HELIX's failed mutation: the generation is spent and no
    session runs, where the step raised before."""
    reaas = {"id": "reaas-robosuite-cube_lifting", "suite": "cube_lifting", "task_id": 0, "group": "cube_lifting",
             "debug_seeds": "101-103", "unseen_seeds": "", "split": "reaas", "role": "reaas"}
    root = F.fake_aspire(tmp_path)
    svc = F._Service(tmp_path, root, rows=(reaas,))
    world = World(tmp_path / "w")
    (tmp_path / "w" / "reaas.jsonl").write_text(json.dumps(reaas) + "\n")
    world.params["reaas"] = {"engine": str(ENGINE / "agent" / "task.py"), "rows": "reaas.jsonl",
                             "root": str(svc.sessions), "aspire_root": str(root)}
    evolver = E.RHOEvolver()
    try:
        monkeypatch.delenv("ASPIRE_SIM_URL", raising=False)
        with pytest.raises(ValueError, match="needs ASPIRE_SIM_URL"):
            evolver.setup(world.ctx(0))
        with socket.socket() as free:                                       # a port nothing serves
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        monkeypatch.setenv("ASPIRE_SIM_URL", f"http://127.0.0.1:{port}")
        with pytest.raises(ValueError, match="does not answer"):
            evolver.setup(world.ctx(0))
        monkeypatch.setenv("ASPIRE_SIM_URL", svc.url)
        evolver.setup(world.ctx(0))
        planned = world.bootstrap(evolver).next_tasks
    finally:
        svc.close()
        svc.server.server_close()                                            # the service gone: its port refuses
    result = world.step_with(evolver, planned)
    state = world.state()
    assert result.status == "done" and not mutator.seen and state["generation"] == 1
    assert state["steps"][-1]["outcome"].startswith(
        "mutation failed: the simulator workspaces could not be made: URLError"), state["steps"][-1]["outcome"]


# --- the Trainer runs it ----------------------------------------------------------------------------------------------

JUDGE = ("def score(task, output):\n"
         "    program = (output.extra or {}).get('task', {}).get('fix_code') or ''\n"
         "    ok = f\"SOLVES {task['group']}\" in program\n"
         "    return {'score': float(ok), 'feedback': f'{int(ok)}/1', 'side_info': {'task_completed': ok}}\n")


def toy_trainer(tmp_path, judge: str = JUDGE, **params):
    """The rho Evolver's run on the stand-in world from a run config, through the Trainer (no sandbox)."""
    from hermit.config import Config
    from hermit.trainer.trainer import Trainer
    rows = [{"id": i, "group": i.split("__")[0], "suite": "s", "task_id": 0, "eval_seeds": i.split("__s")[1]}
            for i in TRAIN + VAL]
    (tmp_path / "tasks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (tmp_path / "train.txt").write_text("".join(f"{i}\n" for i in TRAIN))
    (tmp_path / "val.txt").write_text("".join(f"{i}\n" for i in VAL))
    (tmp_path / "objective.md").write_text("Solve every task.\n")
    (tmp_path / "judge.py").write_text(judge)
    config = {"data": {"tasks": "tasks.jsonl", "train": "train.txt", "val": "val.txt", "step_size": 2,
                       "shuffle": False},
              "template": str(TEMPLATE),
              "agent": {"name": "hermit.agent.evolver.methods.rho.policy:run", "concurrency": 1},
              "judge": {"path": "judge.py"}, "sandbox": {"enabled": False},
              "evolver": {"name": "rho", "params": {"objective": "objective.md", "max_generations": 2, **params}},
              "trainer": {"run_name": "rho-toy", "output_dir": "runs", "epochs": 1, "allow_early_stop": True}}
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(config))
    return Trainer(Config.load(tmp_path / "run.yaml"), log=lambda *_: None)


@needs_helix
def test_a_whole_training_run_evolves_the_repository_on_the_trainer(tmp_path, mutator):
    """From the run config through the Trainer: the bootstrap's plan is the first step's tasks, each step one
    generation, the run stops after its generations, finalize hands back the best candidate, and the rollouts are
    training instances only (the validation split runs through run_agent alone)."""
    trainer = toy_trainer(tmp_path)
    summary = trainer.train()
    steps = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    assert [s.get("bootstrap", False) for s in steps] == [True, False, False]
    assert steps[1]["tasks"] == steps[0]["next_tasks"] and steps[1].get("chosen_by") == "evolver"
    assert steps[2]["tasks"] == steps[1]["next_tasks"] and steps[2].get("chosen_by") == "evolver"
    assert steps[2]["status"] == "stop" and summary["stop_reason"] == "the Evolver stopped the run (allow_early_stop)"
    assert all(set(s["rollout"]["scores"]) <= set(TRAIN) for s in steps)
    solved = mutator.seen[0]["examples"][0].split("__")[0]              # g1-s1's: its minibatch's first task
    assert steps[1]["rollout"]["scores"] == {i: 0.0 for i in steps[1]["tasks"]}        # the seed's rollouts
    assert steps[2]["rollout"]["scores"] == {i: float(i.startswith(solved + "__")) for i in steps[2]["tasks"]}
    assert mutator.seen and all(m["state_hidden"] and m["state"] == [] for m in mutator.seen)
    final = (trainer.ws.adapter / "solver" / "common.py").read_text()
    assert final.count("# SOLVES") == 2 and summary["finalize"].startswith("g2-s2, the best validation mean")
    assert not any("validation mean" in s["evolver"]["summary"] for s in steps)   # the commit messages


@needs_helix
def test_on_the_trainer_a_seed_whose_validation_failed_ends_the_run_at_the_first_step(tmp_path, mutator):
    """The judge raises on a validation instance (the simulator service gone): the bootstrap fails, and the run ends
    at its first step, instead of running the rest of the epoch's steps (each with its rollouts) to no search."""
    judge = JUDGE + ("_score = score\n\n\ndef score(task, output):\n"
                     f"    if task['id'] == {VAL[0]!r}:\n"
                     "        raise OSError('the simulator service is unreachable')\n"
                     "    return _score(task, output)\n")
    trainer = toy_trainer(tmp_path, judge=judge)
    summary = trainer.train()
    steps = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    assert [(s.get("bootstrap", False), s["status"]) for s in steps] == [(True, "failed"), (False, "stop")]
    assert steps[0]["evolver"]["summary"].startswith(f"the seed's validation failed: 1 of 6 runs failed ({VAL[0]}: "
                                                     "judge_error")
    assert summary["stop_reason"] == "the Evolver stopped the run (allow_early_stop)" and not mutator.seen
    assert summary["finalize"] == "no RHO generation ran; current adapter"


# --- the LIBERO configs -----------------------------------------------------------------------------------------------

def test_the_rho_configs_read_its_rows_and_name_the_policy_the_judge_and_the_engine(tmp_path, monkeypatch):
    """Every RHO config on LIBERO: its splits are tasks.sh's, the Trainer runs the Evolver's minibatch
    (data.step_size), the run stops with the search, the policy is RHO's and the judge the engine's, the mutator's
    simulator is the engine's on the REaaS rows; the warm restart changes what the paper's second lane changes. What the
    learner reads of the task (the task info, the objective, the background, the Evolver's own folder, which every
    learner's sandbox shows) names no benchmark where the paper names none and nothing of the test split: the
    benchmark's shared task info describes LIBERO-Pro's perturbations, which are RHO's test, so RHO has its own."""
    from hermit.config import Config
    configs = sorted((LIBERO / "rho").glob("*.yaml"))
    assert [p.name for p in configs] == ["run.yaml", "run_luna.yaml", "run_warm.yaml", "smoke.yaml"]
    hook = (LIBERO / "rho" / "tasks.sh").read_text()
    assert '--train-seeds "${RHO_TRAIN_SEEDS:-51-93}" --val-seeds "${RHO_VAL_SEEDS:-94-100}"' in hook
    assert '--test-seeds "${RHO_TEST_SEEDS:-1-50}"' in hook
    assert "--engine ../../cap_harness/utils/benchmark/tasks.py" in hook
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "out"))
    params = yaml.safe_load((METHOD / "evolver.yaml").read_text())["params"]
    loaded = {}
    for path in configs:
        config = Config.load(path)
        d = config.data
        loaded[path.name] = d
        assert d["template"] == "rho" and d["agent"]["name"] == "hermit.agent.evolver.methods.rho.policy:run", path
        assert config.path(d["judge"]["path"]) == (ENGINE / "benchmark" / "judge.py").resolve(), path
        for key in ("train", "val", "test"):
            assert config.path(d["data"][key]).parent == (path.parent / "splits").resolve(), (path, key)
        ev = {**params, **d["evolver"]["params"]}
        assert d["data"]["step_size"] >= ev["minibatch_size"] and d["trainer"]["allow_early_stop"], path
        assert d["data"]["shuffle"] is True, path        # after a failed step: two instances at random, not one task's
        E.RHOEvolver()._params(SimpleNamespace(params=ev))                    # the parameters it takes
        assert config.path(ev["reaas"]["engine"]) == (ENGINE / "agent" / "task.py").resolve(), path
        assert ev["reaas"]["rows"] == "splits/reaas.jsonl" and ev["reaas"]["root"] == "$ASPIRE_OUT/actor-logs", path
        assert (path.parent / ev["objective"]).is_file() and (path.parent / ev["background"]).is_file(), path
        assert config.path(d["task_info"]) == (path.parent / "task-info").resolve(), path
    run, warm = loaded["run.yaml"]["evolver"]["params"], loaded["run_warm.yaml"]["evolver"]["params"]
    assert (run["acceptance_criterion"], run["val_stage_size"], run["max_generations"]) == \
        ("strict_improvement", None, 31)
    assert (warm["acceptance_criterion"], warm["val_stage_size"], warm["num_sampled_groups"],
            warm["num_examples_per_group"], warm["max_generations"]) == ("improvement_or_equal", 45, 2, 1, 32)
    changed = {k for k in {*run, *warm} if run.get(k) != warm.get(k)}
    assert changed == {"acceptance_criterion", "val_stage_size", "num_sampled_groups", "num_examples_per_group",
                       "max_generations"}
    assert loaded["run_warm.yaml"]["start_from"] == "$ASPIRE_OUT/rho-libero/checkout"
    assert loaded["run_warm.yaml"]["trainer"]["run_name"] != loaded["run.yaml"]["trainer"]["run_name"]
    folder = LIBERO / "rho"
    # each evaluation the README runs keeps its own eval/<adapter>/ records, and only the test split's is the card's;
    # no command the README or a config's header gives evaluates another split as `final`
    block = (folder / "README.md").read_text().split("```bash\n", 1)[1].split("```", 1)[0].replace("\\\n", " ")
    evals = [line for line in block.splitlines() if "./launch.sh eval" in line]
    labels = [line.split("--adapter ", 1)[1].split()[0].replace("/", "_") for line in evals]
    assert len(labels) == len(set(labels)) == 3, labels
    assert [("data.test=" in line) for line in evals if "--adapter final" in line] == [False], evals
    for f in [folder / "README.md", *configs]:
        text = " ".join(line.lstrip("#").strip() for line in f.read_text().splitlines())
        for adapter in re.findall(r"eval data\.test=\S+ (?:\\ )?--adapter (\S+)", text):
            assert adapter.rstrip(":;,)`") != "final", f
    shown = [folder / "task-info" / "README.md", folder / "objective.md", folder / "background.md",
             *(f for f in METHOD.rglob("*") if f.is_file() and f.suffix in (".py", ".yaml", ".md"))]
    for f in shown:
        text = f.read_text().lower()
        assert not any(w in text for w in ("swap", "libero-pro", "libero_pro", "1-50")), f
    assert all("libero" not in f.read_text().lower() for f in shown[:3])


@needs_helix
def test_a_report_write_failure_preserves_parent_state_and_mutation_usage(tmp_path, monkeypatch, mutator):
    world = World(tmp_path)
    evolver = E.RHOEvolver()
    batch = world.bootstrap(evolver).next_tasks
    before = world.state()
    parent = E.repository(world.ws.adapter)
    _spending(monkeypatch, mutator)
    fresh = world._fresh

    def blocked_report():
        fresh()
        (world.ws.output / "report.md").mkdir()

    monkeypatch.setattr(world, "_fresh", blocked_report)
    result = world.step_with(evolver, batch)
    assert (result.status, result.usage) == ("failed", SPENT)
    assert "report.md" in result.summary
    assert world.state() == before and E.repository(world.ws.adapter) == parent


@pytest.mark.parametrize("diagnostics", [True, False])
def test_rho_rejects_incomplete_sweeps_and_keeps_genuine_program_failures(tmp_path, monkeypatch, diagnostics):
    judge = F._load("rho_outcomes", ENGINE / "benchmark" / "judge.py")
    rows = []

    class Engine:
        def __init__(self, *args, **kwargs):
            pass

        def validate(self, path, *, strict):
            assert strict
            return None

        def run(self, *args, **kwargs):
            return rows

    monkeypatch.setattr(judge.sim, "Engine", Engine)
    monkeypatch.setenv("ASPIRE_ROOT", str(tmp_path))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path))
    task = {"id": "trial", "suite": "libero_object", "diagnostics": diagnostics, "eval_seeds": "51"}
    output = P.run(task, seed(tmp_path))
    with pytest.raises(RuntimeError, match="seed"):
        judge.score(task, output)
    rows.append({"seed": 51, "task_success": False, "error": "no result for seed 51"})
    for reason in (None, "harness_error", "user_interrupt"):
        rows[0]["termination_reason"] = reason
        with pytest.raises(RuntimeError, match="seed 51"):
            judge.score(task, output)
    rows[0].update(termination_reason="program_error", error="bad program")
    assert judge.score(task, output)["score"] == 0
    with pytest.raises(RuntimeError, match="eval_seeds"):
        judge.score({**task, "eval_seeds": ""}, output)


@needs_helix
@pytest.mark.parametrize("at", ["report", "state"])
@pytest.mark.parametrize("bootstrap", [False, True])
def test_cancelling_while_publishing_cannot_select_an_uncommitted_child(tmp_path, monkeypatch, mutator, at, bootstrap):
    world = World(tmp_path)
    world.cancel = threading.Event()
    evolver = E.RHOEvolver()
    if not bootstrap:
        batch = world.bootstrap(evolver).next_tasks
        before = world.state()
        _spending(monkeypatch, mutator)
    parent = E.repository(world.ws.adapter)
    replace = E.os.replace
    published = False

    def interrupt(src, dst):
        nonlocal published
        replace(src, dst)
        if Path(dst) == world.ws.output / "report.md":
            published = True
            if at == "report":
                world.cancel.set()
        if published and at == "state" and Path(dst) == world.ws.state / E.STATE:
            world.cancel.set()

    monkeypatch.setattr(E.os, "replace", interrupt)
    result = world.bootstrap(evolver) if bootstrap else world.step_with(evolver, batch)
    assert world.cancel.is_set() and result.status == "failed"
    assert E.repository(world.ws.adapter) == parent
    if bootstrap:
        assert not (world.ws.state / E.STATE).exists()
    else:
        assert result.usage == SPENT and world.state() == before
        assert evolver.finalize(world.ctx(world.step)).extra["candidate"] == E.SEED_ID


@pytest.mark.parametrize("failure", ["import", "startup", "timeout"])
def test_rho_validator_failures_cannot_be_scored_as_a_refused_program(tmp_path, monkeypatch, failure):
    judge = F._load("rho_validation", ENGINE / "benchmark" / "judge.py")
    task = {"id": "trial", "suite": "libero_object", "eval_seeds": "51"}
    output = P.run(task, seed(tmp_path))
    monkeypatch.setenv("ASPIRE_ROOT", str(tmp_path))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "results"))
    monkeypatch.setattr(judge.sim, "harness", lambda *args: (Path(sys.executable), Path(sys.executable)))
    monkeypatch.setattr(judge.sim.Engine, "_env", lambda self: {})
    monkeypatch.setattr(judge.sim, "confine", lambda args, **kw: (SimpleNamespace(close=lambda: None), args, {}))

    def failed(args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, 300)
        error = "ImportError: missing runtime" if failure == "import" else "bwrap: startup failed"
        return subprocess.CompletedProcess(args, 1, "", error)

    monkeypatch.setattr(judge.sim.subprocess, "run", failed)
    with pytest.raises(RuntimeError, match="validator"):
        judge.score(task, output)
    refusal = subprocess.CompletedProcess([], 65, "SyntaxError: invalid syntax", "")
    monkeypatch.setattr(judge.sim.subprocess, "run", lambda *a, **kw: refusal)
    assert judge.score(task, output)["score"] == 0.0


@needs_helix
@pytest.mark.parametrize("at", ["bootstrap", "step"])
def test_trainer_timeout_after_the_worker_returned(tmp_path, monkeypatch, mutator, at):
    """Trainer can time out after the worker's final check, then snapshot the failed step's state."""
    trainer = toy_trainer(tmp_path, max_generations=1)
    (tmp_path / "train.txt").write_text("\n".join(TRAIN[::4][:2]) + "\n")
    original = trainer._call

    def late_timeout(what, fn, **kwargs):
        box, reason, alive = original(what, fn, **kwargs)
        if what == at:
            assert not alive and not reason and box["value"].status in ("done", "stop")
            kwargs["cancel"].set()
            reason = "timeout: finished after the deadline"
        return box, reason, alive

    monkeypatch.setattr(trainer, "_call", late_timeout)
    summary = trainer.train()
    step = int(at == "step")
    records = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    assert records[step]["status"] == "failed" and not records[step]["commits"]
    assert summary["finalize"].startswith("g0-s0," if step else "no RHO generation ran")
    assert "# SOLVES" not in (trainer.ws.adapter / "solver" / "common.py").read_text()
    assert not (trainer.ws.adapter / E.RECEIPT).exists()
    # Reopen the failed snapshot with a fresh Evolver and the committed adapter, as on resume.
    trainer._restore(records[step])
    trainer.tree.export(records[step]["commit"], trainer.ws.adapter, history=True)
    state = E.RHOEvolver()._load(trainer._context())
    assert (state["generation"] == 0 and len(state["pool"]) == 1) if step else state is None


@needs_helix
@pytest.mark.parametrize("trainer_cancel", [False, True])
def test_persistent_state_replace_failure_preserves_last_frontier(tmp_path, monkeypatch, mutator, trainer_cancel):
    world = World(tmp_path)
    world.cancel = threading.Event() if trainer_cancel else None
    evolver = E.RHOEvolver()
    batch = world.bootstrap(evolver).next_tasks
    before = world.state()
    replace = E.os.replace

    def unavailable(src, dst):
        if Path(dst) == world.ws.state / E.STATE:
            raise OSError("cannot publish state")
        replace(src, dst)

    monkeypatch.setattr(E.os, "replace", unavailable)
    result = world.step_with(evolver, batch)
    assert result.status == "failed" and world.state() == before
    assert evolver.finalize(world.ctx(world.step)).extra["candidate"] == E.SEED_ID


@needs_helix
def test_rollback_restores_state_even_if_adapter_restoration_fails(tmp_path, monkeypatch, mutator):
    world = World(tmp_path)
    world.cancel = threading.Event()
    evolver = E.RHOEvolver()
    batch = world.bootstrap(evolver).next_tasks
    before = world.state()
    close = evolver._close

    def late_cancel(*args):
        result = close(*args)
        world.cancel.set()
        monkeypatch.setattr(E, "_restore", broken_restore)
        return result

    def broken_restore(*args):
        raise OSError("adapter unavailable")

    monkeypatch.setattr(evolver, "_close", late_cancel)
    result = world.step_with(evolver, batch)
    assert result.status == "failed" and "adapter unavailable" in result.summary
    assert world.state() == before


@needs_helix
def test_training_on_an_existing_solver_only_tree(tmp_path, mutator):
    """Reusing a v1.0 tree keeps its immutable root, which only accepts solver/**."""
    from hermit.tree import Tree
    trainer = toy_trainer(tmp_path, max_generations=1)
    root = seed(tmp_path, "old-root")
    tree = Tree.open_or_create(trainer.config.tree_dir("rho"), root)
    assert [p["path"] for p in tree.root_manifest()["structure"]["learnable"]] == ["solver/**"]
    summary = trainer.train()
    records = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    assert [r["status"] for r in records] == ["done", "stop"]
    assert all(not r["repaired"] for r in records)
    assert summary["finalize"].startswith("g1-s1,") and not (trainer.ws.adapter / E.RECEIPT).exists()


@needs_helix
@pytest.mark.parametrize("partial", [False, True])
def test_a_failed_post_mutation_state_write_keeps_usage(tmp_path, monkeypatch, mutator, partial):
    world = World(tmp_path)
    world.cancel = threading.Event()
    evolver = E.RHOEvolver()
    batch = world.bootstrap(evolver).next_tasks
    before = world.state()
    _spending(monkeypatch, mutator)
    original = Path.open

    def fail_restore(path, mode="r", *args, **kwargs):
        if path.parent == world.ws.state and mode in ("x", "w"):
            if partial:
                with original(path, "wb") as stream:
                    stream.write(b'{"label": "\xe2\x80')
            raise OSError("state storage unavailable")
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_restore)
    result = world.step_with(evolver, batch)
    assert result.status == "failed" and result.usage == SPENT
    assert "state storage unavailable" in result.summary and world.state() == before


@needs_helix
def test_rho_reserves_room_for_the_training_note_without_overwriting_policy_files(tmp_path):
    world = World(tmp_path)
    world.cancel = threading.Event()
    note = world.ws.adapter / E.RECEIPT
    note.write_text("existing note")
    evolver = E.RHOEvolver()
    assert world.bootstrap(evolver).status == "failed" and note.read_text() == "existing note"
    note.unlink()
    for i in range(64 - len(E.repository(world.ws.adapter))):
        (note.parent / f"note-{i}.md").write_text("note")
    result = world.bootstrap(evolver)
    assert result.status == "failed" and E.RECEIPT in result.summary and not world.calls


@pytest.mark.parametrize("diagnostics", [True, False])
def test_step_limit_needs_an_actual_success_verdict(tmp_path, monkeypatch, diagnostics):
    """ASPIRE may record null if check_success itself raised at the step limit."""
    judge = F._load("rho_verdict", ENGINE / "benchmark" / "judge.py")
    task = {"id": "trial", "suite": "libero_object", "diagnostics": diagnostics, "eval_seeds": "51"}
    output = P.run(task, seed(tmp_path))
    monkeypatch.setenv("ASPIRE_ROOT", str(tmp_path))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "results"))
    monkeypatch.setattr(judge.sim, "harness", lambda *args: (Path(sys.executable), Path(sys.executable)))
    monkeypatch.setattr(judge.sim.Engine, "_env", lambda self: {})
    monkeypatch.setattr(judge.sim.Engine, "validate", lambda *a, **kw: None)
    monkeypatch.setattr(judge.sim, "confine", lambda args, **kw: (SimpleNamespace(close=lambda: None), args, {}))
    outcome = {"termination_reason": "step_limit", "program_ok": False}

    def batch(args, **kwargs):
        results = Path(args[args.index("--results-jsonl") + 1])
        run = results.parent / "episode"
        run.mkdir(exist_ok=True)
        (run / "outcome.json").write_text(json.dumps(outcome))
        results.write_text(json.dumps({"seed": 51, "run_dir": str(run)}) + "\n")
        return SimpleNamespace(wait=lambda **kw: 0)

    monkeypatch.setattr(judge.sim.subprocess, "Popen", batch)
    for verdict in (False, True):
        outcome["task_success"] = verdict
        assert judge.score(task, output)["score"] == int(verdict)
    for verdict in ({}, {"task_success": None}, {"task_success": "false"}, {"task_success": 0}):
        outcome.pop("task_success", None)
        outcome.update(verdict)
        with pytest.raises(RuntimeError, match="seed 51"):
            judge.score(task, output)


@needs_helix
def test_each_mutation_releases_its_own_forwarders_even_on_error(tmp_path, monkeypatch):
    from hermit.sandbox import Bind, Sandbox, _Bridges

    world = World(tmp_path)
    trainer = Sandbox(binds=[Bind(world.ws.state, "/w/state", True)])
    ctx = world.ctx
    monkeypatch.setattr(world, "ctx", lambda *a: dataclasses.replace(ctx(*a), sandbox=trainer))
    sessions = []

    def mutate(self, call):
        box = call.sandbox
        assert box is not trainer and box.binds[0].source == call.workspace.state != world.ws.state
        box._bridges = _Bridges()
        listener = box._bridges.socket_for(8130)
        sessions.append((box, listener.parent))
        if len(sessions) == 2:
            raise OSError("mutation interrupted")
        return StepResult("done", "no edit")

    monkeypatch.setattr(AgentEvolver, "step", mutate)
    evolver = E.RHOEvolver()
    try:
        first = world.step_with(evolver, world.bootstrap(evolver).next_tasks)
        second = world.step_with(evolver, first.next_tasks)
        assert first.status == "done" and second.status == "failed"
        assert len(sessions) == 2 and trainer.binds[0].source == world.ws.state
        assert all(box._bridges is None and not directory.exists() for box, directory in sessions)
    finally:
        for box, _ in sessions:
            box.close()
        trainer.close()
