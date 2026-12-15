"""CaP-Agent0: the cap-agent0 template (the skill library, its reader and its check), its acting agent on the
cap-harness engine (actor.py: each block in its own `try` with markers, the turns replayed from the reset, the VDM's
frames, the ensemble, the decisions, the collection tier, a failed trial), the library synthesis in both settings
(evolver.py, with a scripted model and a scripted run_agent, and through the Trainer on a toy task), the LIBERO-Pro
rows, judge and configs (examples/libero/cap_agent0/), and the copies of cap-x's code and texts (upstream/,
prompts.py).

The engine is its own code (examples/cap_harness/utils/agent/sim.py, in its bubblewrap sandbox) over a stand-in
ASPIRE checkout (`checkout`): its cap-harness runs each program as ASPIRE's ProgramExecutor does, with stand-in tools
on a scene of a bowl and a plate that record keyframes. The models are scripted; no simulator, no network. With
CAPX_ROOT (a cap-x checkout with acac62f) and ASPIRE_ROOT (an ASPIRE checkout at fa00f0e) set, the copies are compared
with their sources; without them those tests skip."""
import __future__
import ast
import base64
import builtins
from concurrent.futures import ThreadPoolExecutor
import contextlib
import dataclasses
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
import yaml

from hermit.agent.evolver.base import Access, Progress, StepContext, Usage, Workspace
from hermit.agent.evolver.methods.cap_agent0 import actor as A
from hermit.agent.evolver.methods.cap_agent0 import evolver as E
from hermit.agent.evolver.methods.cap_agent0 import prompts as P
from hermit.agent.evolver.methods.cap_agent0 import upstream as U
from hermit.agent.evolver.methods.cap_agent0.upstream.trial import _annotate_code_blocks
from hermit.common import RunOutput
from hermit.spec import check_spec
from hermit.trainer.budget import BudgetExceeded
from fakes import agent_of

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "cap_agent0"
METHOD = ROOT / "hermit" / "agent" / "evolver" / "methods" / "cap_agent0"
ENGINE = ROOT / "examples" / "cap_harness" / "utils"
LIBERO = ROOT / "examples" / "libero"
EXAMPLE = LIBERO / "cap_agent0"
DEFAULTS = yaml.safe_load((METHOD / "evolver.yaml").read_text())


def _fakes():
    spec_ = importlib.util.spec_from_file_location("cap_fakes", ENGINE / "tests" / "cap_fakes.py")
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)
    return module


F = _fakes()
tmp_path = F.tmp_path                     # a fixture: a directory outside /tmp, for the sandboxes
needs_bwrap = F.needs_bwrap
_load = F._load
CHECK = E.template_check()

LIBRARY = '''"""A library."""
import math


def unit(v: list, eps: float = 1e-09) -> list:
    """Scale v to length one.

    Returns a new list."""
    n = math.sqrt(sum(x * x for x in v))
    return [x / max(n, eps) for x in v]


def place(name: str, *, height=0.1) -> dict:
    """Move above `name` and open the gripper."""
    move_to_pose(Pose(unit([0.0, 0.0, height]), [1.0, 0.0, 0.0, 0.0]))
    return open_gripper()
'''
# Signatures as inspect.signature prints them (the reader parses, never runs, the library)
SIGNATURES = '''

def every_kind(a, /, b: int = -2, *args, c, d: float = 0.5, e=(1, 'x'), **kw) -> None:
    """Every kind of parameter."""


def keywords_only(*, flag=True, name: str = 'n'):
    """Keyword-only parameters."""


def no_doc(x):
    return x
'''


def seed(tmp: Path, library: str | None = None) -> Path:
    adapter = tmp / "adapter"
    shutil.copytree(TEMPLATE, adapter, ignore=shutil.ignore_patterns("__pycache__"))
    if library is not None:
        (adapter / "skill_library.py").write_text(library)
    return adapter


def spec(path) -> dict:
    r = check_spec(Path(path), TEMPLATE, deploy=False)
    return {"passed": r.passed, "issues": [{"path": i.path, "problem": i.problem} for i in r.issues]}


# ---------- the template ----------

def test_the_template_root_and_a_library_of_functions_pass_their_check(tmp_path):
    assert spec(TEMPLATE)["passed"]
    assert spec(seed(tmp_path, LIBRARY)) == {"passed": True, "issues": []}


def test_the_check_refuses_a_file_off_the_surface_and_a_library_past_its_size(tmp_path):
    adapter = seed(tmp_path, '"""big"""\n' + "".join(f"# {'x' * 98}\n" for _ in range(700)))
    (adapter / "notes.md").write_text("x")
    problems = [i["problem"] for i in spec(adapter)["issues"]]
    assert any("notes.md is off the adapter's surface" in p for p in problems), problems
    assert any("past 60000" in p for p in problems), problems


def test_the_check_takes_the_names_a_match_pattern_binds():
    """`case (a, b):` binds a and b (3.10's grammar, which the engine runs): they are the function's own names."""
    library = ('"""L."""\n\n\ndef total(p):\n    """The total."""\n    match p:\n        case (a, b):\n'
               '            return a + b\n        case [x, *rest]:\n            return x\n'
               '        case {"k": v, **others}:\n            return v\n    return 0\n')
    assert CHECK.library_problems(library) == []


@pytest.mark.parametrize("library, problem", [
    ("x = 1\n", "only function definitions"),
    ("import numpy\n", "only function definitions"),
    ('class Grip:\n    """A class."""\n', "only function definitions"),
    ('def f():\n    """F."""\n    return np.zeros(3)\n', "names neither the engine nor the library defines: np"),
    ('def f():\n    """F."""\n    return Pose3D(0.0)\n', "names neither the engine nor the library defines: Pose3D"),
    ('def f():\n    """F."""\n    return math.pi\n', "names neither the engine nor the library defines: math"),
    ("def f():\n    return 1\n", "no docstring"),
    ('def f(n=len([])):\n    """F."""\n    return n\n', "a default that is not a literal"),
    ('@print\ndef f():\n    """F."""\n', "a decorator"),
    ('def _f():\n    """F."""\n', "starts with `_`"),
    ('def go_home():\n    """F."""\n', "is the engine's name"),
    ('def result():\n    """F."""\n', "is the engine's name"),
    ('def f():\n    """F."""\n    return check_success()\n', "privileged access (check_success)"),
    ('def f(o):\n    """F."""\n    return o.__dict__\n', "private and dunder attribute access"),
    ('def f():\n    """F."""\n    class K:\n        pass\n', "ClassDef is not allowed"),
    ('def f(h):\n    """F."""\n    with h:\n        pass\n', "With is not allowed"),
    ('def f():\n    """F."""\n    import os\n', "only `import math`"),
    ('def f():\n    """F."""\n\n\ndef f():\n    """G."""\n', "defined twice"),
    ("def f(:\n", "does not parse"),
    ('def f():\n    """F."""\n    break\n', "the engine would not compile it: 'break' outside loop"),
    ('def f():\n    """F."""\n    return dict(a=1, a=2)\n', "keyword argument repeated: a"),
    ('def f[T](x):\n    """F."""\n    return x\n', "only supported in Python 3.12 and greater"),   # ASPIRE: 3.10+
])
def test_the_check_refuses_what_would_stop_every_program(library, problem):
    """The library runs before every program: each of these would stop them all (the engine's validator or its
    compile refusing it, a NameError, a privileged call), take an engine's name, or hide a function from the acting
    agent."""
    problems = CHECK.library_problems(library)
    assert any(problem in p for p in problems), problems


def test_the_reader_documents_each_function_as_cap_x_documents_an_api(tmp_path):
    """interface.library: each function's name and signature as inspect.signature prints it, then its docstring
    under "  Doc:" as inspect.getdoc cleans it (cap-x ApiBase.combined_doc), in the file's order; the code as it
    is; the empty library is nothing at all."""
    reader = _load("cap_agent0_reader", seed(tmp_path, LIBRARY + SIGNATURES) / "interface.py")
    out = reader.library("libero_object", {"id": "x"})
    assert out["functions"] == ["unit", "place", "every_kind", "keywords_only", "no_doc"]
    assert out["source"] == LIBRARY + SIGNATURES
    assert out["text"].startswith("unit(v: list, eps: float = 1e-09) -> list\n  Doc:\n    Scale v to length one.\n"
                                  "    \n    Returns a new list.\n\nplace(name: str, *, height=0.1) -> dict\n  Doc:\n"
                                  "    Move above `name` and open the gripper.\n\n")
    assert out["text"].endswith("\n\nno_doc(x)")
    namespace = {}
    exec(LIBRARY + SIGNATURES, namespace)                   # the reader's signatures are inspect's
    for fn in reader.functions(LIBRARY + SIGNATURES):
        assert fn.name + reader.signature(fn) == fn.name + str(inspect.signature(namespace[fn.name]))
        assert (ast.get_docstring(fn) or None) == inspect.getdoc(namespace[fn.name])
    empty = _load("cap_agent0_empty", seed(tmp_path / "empty") / "interface.py")
    assert empty.library() == {"text": "", "source": "", "functions": []}


def test_the_actor_reads_the_library_through_the_adapters_context_tool(tmp_path):
    """The library reaches the acting agent only through the template's context tool (exports.yaml): its text and
    its code, from one call before the trial; no adapter, no library."""
    actor = A.CapAgent0Actor({})
    got = actor.library(seed(tmp_path, LIBRARY), {"id": "t", "suite": "libero_object"})
    assert got["functions"] == ["unit", "place"] and got["source"] == LIBRARY
    assert got["text"].startswith("unit(v: list, eps: float = 1e-09) -> list")
    assert actor.library(None, {"id": "t"}) == {"text": "", "source": "", "functions": []}
    assert actor.library(seed(tmp_path / "empty"), {"id": "t"}) == {"text": "", "source": "", "functions": []}


# ---------- a turn's program ----------

SAFE = {name: getattr(builtins, name) for name in CHECK.BUILTINS}


def _import(name, *args, **kwargs):
    if name != "math":
        raise ImportError(name)
    return __import__(name)


def run_as_the_engine(source: str) -> str:
    """`source` as ASPIRE's ProgramExecutor runs it: its builtins only, one namespace, stdout captured, compiled with
    the `from __future__ import annotations` of its runtime.py (a type hint is never evaluated)."""
    assert CHECK.program_problem(source) is None, CHECK.program_problem(source)    # its validator takes it
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(source, "<generated-program>", "exec", flags=__future__.annotations.compiler_flag,
                     dont_inherit=True), g := {"__builtins__": {**SAFE, "__import__": _import}}, g)
    return out.getvalue()


def test_each_block_runs_in_its_own_try_and_the_run_splits_its_output_by_block():
    """cap-x runs each block as one `exec` in the episode's namespace: an exception ends that block, not the next,
    and what a block defines stays for the later ones. A refused block (None) keeps only its marker."""
    library = '"""L."""\n\n\ndef twice(x):\n    """Twice x."""\n    return 2 * x\n'
    blocks = ['print("zero")\ndef helper():\n    return 3\nvalue = {}["k"]\nprint("never")',
              None,
              'print("two", twice(helper()))',
              'raise ValueError("bad\\nvalue")',
              "pass  # nothing printed"]
    stdout = run_as_the_engine(A.program(library, blocks))
    assert A.block_output(stdout, 0) == ("zero\n", "KeyError: 'k'")
    assert A.block_output(stdout, 1) == ("", "")
    assert A.block_output(stdout, 2) == ("two 6\n", "")
    assert A.block_output(stdout, 3) == ("", "ValueError: bad\nvalue")
    assert A.block_output(stdout, 4) == ("", "")
    assert A.block_output(stdout, 5) == ("", "")              # a block the program does not have
    # a block is printed again from its syntax tree (a string's lines are never indented again; comments go)
    assert A.program("", ['x = "a\\nb"  # note']).startswith(
        "print('<<<cap-agent0 block 0>>>')\ntry:\n    x = 'a\\nb'\n")


# ---------- the trial on the engine ----------

API = ("# API reference\n\nmove_to_pose(target) -> dict\n  Move the gripper to `target`.\n\n"
       f"{A.API_SECTIONS_END}\n\nHost-side text a program never sees.\n")
# The stand-in of the checkout's cap_harness/runtime.py, which the engine's validator imports (`python -c` in the
# checkout): ASPIRE's program rules (runtime.py `_ProgramValidator` at fa00f0e, as the template's check states them;
# test_the_templates_engine_rules_are_aspires compares them with a checkout's) and its builtins
RUNTIME = r'''
import ast
import builtins
import importlib

FORBIDDEN = (ast.AsyncFunctionDef, ast.Await, ast.ClassDef, ast.Delete, ast.Global, ast.ImportFrom, ast.Nonlocal,
             ast.With)


def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name != "math":
        raise ImportError(f"import of {name!r} is not allowed in generated programs")
    return importlib.import_module(name)


SAFE_BUILTINS = {"__import__": restricted_import, **{n: getattr(builtins, n) for n in @BUILTINS@}}


class _ProgramValidator(ast.NodeVisitor):
    def generic_visit(self, node):
        if isinstance(node, FORBIDDEN):
            raise ValueError(f"{type(node).__name__} is not allowed in generated programs")
        if isinstance(node, ast.Import) and any(a.name != "math" or a.asname for a in node.names):
            raise ValueError("Import of a module other than math is not allowed, nor an alias")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError("private and dunder attribute access is not allowed")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError("private and dunder names are not allowed")
        super().generic_visit(node)
'''
CAP_HARNESS = r'''#!@PYTHON@
"""A stand-in for ASPIRE's `cap-harness run-batch` on LIBERO, which the engine runs in its sandbox: each seed's episode
runs the program as ASPIRE's ProgramExecutor does (validated; run with its builtins and tools in one namespace, its
stdout captured; an exception ends the program) on a scene of a bowl and a plate, records a keyframe before and after
each motion, and writes the run's files where ASPIRE does: results.jsonl, outcome.json, source/program-result.json
and media/keyframes/<n>-<before|after>-<tool>/agentview.png. The bowl released over the plate is the task done, which
ends the episode (LIBERO's done): a motion after it fails. With FAKE_JITTER set, every frame differs from run to run
(a service that is not deterministic); FAKE_CRASH=harness_error ends each seed before its episode (ASPIRE's
harness_error), FAKE_CRASH=no_results writes no row for it (a sweep that died). As ASPIRE at fa00f0e: a run is
<output-root>/<seed:04d>/<run-id>/ (artifacts.py RunRecorder, --flat-run-dir), and a program inherits the
`from __future__ import annotations` of runtime.py, whose compile() runs it (a type hint is never evaluated)."""
from __future__ import annotations
import argparse, ast, contextlib, io, json, os, pathlib, sys, types
sys.path.insert(0, os.getcwd())                     # the checkout, where the engine runs it: its cap_harness
from cap_harness.runtime import SAFE_BUILTINS, _ProgramValidator

ap = argparse.ArgumentParser()
for flag in ("--benchmark", "--suite", "--task-id", "--program", "--output-root", "--max-steps", "--seed",
             "--workers", "--results-jsonl", "--log-dir", "--init-mode"):
    ap.add_argument(flag)
ap.add_argument("--seeds", nargs="+")
ap.add_argument("--flat-run-dir", action="store_true")
ap.add_argument("--no-videos", action="store_true")
ap.add_argument("cmd")
a = ap.parse_args()
code = pathlib.Path(a.program).read_text()
out = pathlib.Path(a.output_root)
rows = []
for seed in a.seeds:
    run = out / f"{int(seed):04d}" / f"run-stand-in-{os.urandom(4).hex()}"
    (run / "source").mkdir(parents=True, exist_ok=True)
    crash = os.environ.get("FAKE_CRASH")
    if crash:                                       # a run lost after it began: its folder and a frame stay
        lost = run / "media" / "keyframes" / "000000-before-move-to-pose"
        lost.mkdir(parents=True)
        (lost / "agentview.png").write_bytes(b"lost")
    if crash == "no_results":
        continue
    if crash == "harness_error":
        (run / "outcome.json").write_text(json.dumps({"task_success": False, "program_ok": False,
                                                      "termination_reason": "harness_error", "steps_executed": 0,
                                                      "error": {"message": "the simulator did not start"}}))
        rows.append({"seed": int(seed), "run_dir": str(run)})
        continue
    scene = {"at": "home", "held": False, "placed": False, "frames": 0, "steps": 0}

    def frame(when, tool):
        folder = run / "media" / "keyframes" / f"{scene['frames']:06d}-{when}-{tool.replace('_', '-')}"
        folder.mkdir(parents=True)
        noise = os.urandom(4).hex() if os.environ.get("FAKE_JITTER") else ""
        state = f"{a.suite} {seed} at {scene['at']} held {scene['held']} placed {scene['placed']} {noise}"
        (folder / "agentview.png").write_bytes(state.encode())
        scene["frames"] += 1

    def motion(tool, effect):
        frame("before", tool)
        if scene["placed"]:                         # LIBERO's done: the episode is over
            return {"ok": False, "error": "episode terminated before control completed"}
        effect()
        scene["steps"] += 10
        frame("after", tool)
        return {"ok": True}

    def release():
        scene.update(placed=scene["held"] and scene["at"] == "plate", held=False)

    tools = {"get_task_context": lambda: types.SimpleNamespace(language="put the bowl on the plate",
                                                               task_name="bowl_on_plate"),
             "move_to_pose": lambda target: motion("move_to_pose", lambda: scene.update(at=str(target))),
             "close_gripper": lambda: motion("close_gripper", lambda: scene.update(held=scene["at"] == "bowl")),
             "open_gripper": lambda: motion("open_gripper", release)}
    namespace = {"__builtins__": SAFE_BUILTINS, **tools}
    stdout, error = io.StringIO(), None
    try:                                            # parsed, validated and compiled, or refused whole
        tree = ast.parse(code)
        _ProgramValidator().visit(tree)
        compiled = compile(tree, "<generated-program>", "exec")
    except (SyntaxError, ValueError) as exc:
        error = {"code": "invalid_request", "message": f"program rejected: {exc}"}
    else:
        try:
            with contextlib.redirect_stdout(stdout):
                exec(compiled, namespace, namespace)
        except Exception as exc:
            error = {"code": "execution_failed", "message": f"program execution failed: {type(exc).__name__}: {exc}"}
    ok, success = error is None, scene["placed"]
    reason = "task_succeeded" if success else "program_completed" if ok else "program_error"
    (run / "source" / "program-result.json").write_text(json.dumps(
        {"ok": ok, "error": error, "result": namespace.get("result") if ok else None, "stdout": stdout.getvalue(),
         "calls": []}, default=str))
    (run / "outcome.json").write_text(json.dumps({"task_success": success, "program_ok": ok,
                                                  "termination_reason": reason, "steps_executed": scene["steps"],
                                                  "error": error}))
    rows.append({"seed": int(seed), "run_dir": str(run)})
pathlib.Path(a.results_jsonl).write_text("".join(json.dumps(r) + "\n" for r in rows))
'''


def checkout(tmp: Path) -> Path:
    """A stand-in ASPIRE checkout: the docs the actor reads (the API reference with its host-only part, the benchmark's
    page), and its .venv-libero's cap-harness (CAP_HARNESS) and python, which runs the engine's validator on RUNTIME."""
    root = tmp / "ASPIRE"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "api-reference.md").write_text(API)
    (root / "docs" / "run-artifacts.md").write_text("# Run artifacts\n")
    (root / "docs" / "libero-pro.md").write_text("# LIBERO-Pro\n\n## Task examples\n\nworked programs\n")
    (root / "cap_harness").mkdir()
    (root / "cap_harness" / "__init__.py").write_text("")
    (root / "cap_harness" / "runtime.py").write_text(RUNTIME.replace("@BUILTINS@", repr(sorted(CHECK.BUILTINS))))
    venv = root / ".venv-libero" / "bin"
    venv.mkdir(parents=True)
    (venv / "cap-harness").write_text(CAP_HARNESS.replace("@PYTHON@", sys.executable))
    (venv / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    for f in venv.iterdir():
        f.chmod(0o755)
    return root


ROW = {"id": "libero_object-t00-s051", "benchmark": "libero-pro", "suite": "libero_object", "task_id": 0, "seed": 51,
       "eval_seeds": "51", "score_label": "trial", "role": "train"}
ACTING_LIBRARY = '"""The test\'s library."""\n\n\ndef twice(x: int) -> int:\n    """Twice x."""\n    return 2 * x\n'
DESCRIPTION = "A bowl and a plate on the table; the gripper is open."
DIFFERENCE = "The bowl is now in the gripper."


def texts(messages) -> str:
    out = []
    for m in messages:
        c = m["content"]
        out += [c] if isinstance(c, str) else [p.get("text", "") for p in c if isinstance(p, dict)]
    return "\n".join(out)


class Script:
    """The acting model: the VDM's two replies, and `code(text, kind)` for a code request, kind "initial" or
    "decision" (a synthesis answers as its request's candidates did); every request kept."""

    def __init__(self, code):
        self.code, self.calls = code, []

    def __call__(self, messages, **sampling):
        system, text = messages[0]["content"], texts(messages)
        if system == P.DESCRIBE_SYSTEM:
            kind, reply = "describe", DESCRIPTION
        elif system == P.DIFFERENCE_SYSTEM:
            kind, reply = "difference", DIFFERENCE
        else:
            kind = "synthesis" if system.startswith("You are synthesizing") else "request"
            reply = self.code(text, "decision" if "Please respond with EXACTLY ONE" in text else "initial")
        self.calls.append({"kind": kind, "text": text, "messages": messages, **sampling})
        return {"content": reply, "finish_reason": "stop"}

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


def scripted(script):
    """CapAgent0Actor.direct: every model the actor names answers from `script`, which records the model's name."""
    def direct(self, model=None, effort=None):
        return agent_of(lambda messages, **k: script(messages, model=self.model_name(model), **k))
    return direct


def actor(tmp: Path, root: Path, **params) -> A.CapAgent0Actor:
    return A.CapAgent0Actor({"engine": str(ENGINE / "agent" / "sim.py"), "aspire_root": str(root), "sim_env": {},
                             "logs": str(tmp / "logs"), "scratch": str(tmp / "scratch"), **params}, base=tmp)


def decoded(part: dict) -> bytes:
    return base64.b64decode(part["image_url"]["url"].split(",", 1)[1])


@needs_bwrap
def test_a_trial_replays_its_blocks_reads_the_vdm_and_regenerates_until_the_task_is_done(tmp_path, monkeypatch):
    """CaP-Agent0's trial on the engine: the probe reads the task's language and the reset frame, the VDM describes
    it, the ensemble writes the first block, which runs from the reset after the library; the decision request carries
    the block's stdout and the VDM's difference of the newest two frames, starting from the environment's own prompt
    (its goal unformatted, as cap-x builds it); REGENERATE appends a block, the next turn replays both from the reset
    (reaching the frame the model saw), and the episode's end (the task done) ends the loop. The final program is the
    one the judge runs."""
    monkeypatch.delenv("ASPIRE_OUT", raising=False)
    root = checkout(tmp_path)

    def code(text, kind):
        if kind == "initial":
            return 'Reach and grasp.\n```python\nmove_to_pose("bowl")\nclose_gripper()\nprint("grasped", twice(2))\n```'
        return 'Now place it.\nREGENERATE\n```python\nmove_to_pose("plate")\nopen_gripper()\n```'
    script = Script(code)
    monkeypatch.setattr(A.CapAgent0Actor, "direct", scripted(script))
    out = actor(tmp_path, root, ensemble="single", ensemble_temperatures=[0.1, 0.9]).run(
        dict(ROW), seed(tmp_path, ACTING_LIBRARY))
    trial = out.extra["trial"]
    assert out.output == 1.0 and trial["success"] and trial["ended"] == "task_succeeded"
    assert (trial["executed_blocks"], trial["blocks"], trial["regenerations"], trial["finishes"]) == (2, 2, 1, 0)
    assert [(t["termination_reason"], t["replay_matches"], t["decision"]) for t in trial["turns"]] == \
        [("program_completed", True, "regenerate"), ("task_succeeded", True, "episode over")]
    assert trial["library_functions"] == ["twice"] and trial["replay_mismatches"] == 0
    assert trial["code"] == ('# Code block 0\nmove_to_pose("bowl")\nclose_gripper()\nprint("grasped", twice(2))\n\n'
                             '# Code block 1\nmove_to_pose("plate")\nopen_gripper()')
    log = out.log
    record = json.loads((log / "trial.json").read_text())
    assert record["turns"][0]["stdout"] == "grasped 4\n" and record["turns"][0]["stderr"] == ""
    # the judge's program: the library, then each block in its try (the last turn's)
    facts = out.extra["task"]
    assert facts["fix_code"] == (log / "programs" / "turn01.py").read_text()
    assert facts["fix_code"].startswith(ACTING_LIBRARY) and "move_to_pose('plate')" in facts["fix_code"]
    assert (facts["role"], facts["suite"], facts["max_steps"]) == ("trial", "libero_object", 8000)
    # the first request: cap-x's task prompt with the goal, the API reference's program part, the library's
    # documentation, then the VDM's description of the reset frame
    first = script.of("request")[0]["text"]
    assert first.startswith(P.SYSTEM_PROMPT + "\n" + P.TASK_PROMPT.format(libero_environment_goal="put the bowl on the "
                                                                                                  "plate"))
    assert "\nAPIs:\n\n# API reference" in first and "Host-side text" not in first
    assert "twice(x: int) -> int\n  Doc:\n    Twice x." in first
    assert first.endswith(P.INITIAL_FEEDBACK.format(description=DESCRIPTION))
    describe = script.of("describe")[0]["messages"]
    assert decoded(describe[1]["content"][-1]).startswith(b"libero_object 51 at home held False")
    # the decision: from the environment's prompt (upstream: no goal, no description), with the block's output and
    # the VDM's difference between the reset frame and the turn's last frame
    decision = [c for c in script.of("request") if "Please respond with EXACTLY ONE" in c["text"]][0]["text"]
    assert "Goal: {libero_environment_goal}" in decision and DESCRIPTION not in decision
    assert P.MULTI_TURN_PROMPT.format(executed_code='move_to_pose("bowl")\nclose_gripper()\nprint("grasped", '
                                                    'twice(2))', console_stdout="grasped 4\n",
                                      console_stderr="") in decision
    assert DIFFERENCE in decision
    previous, current = [p for p in script.of("difference")[0]["messages"][1]["content"] if p["type"] == "image_url"]
    assert decoded(previous).startswith(b"libero_object 51 at home held False")
    assert decoded(current).startswith(b"libero_object 51 at bowl held True")
    # the ensemble: each candidate at its temperature, a synthesis at 0.2; the transcript is what the trial acted on
    assert sorted(c["temperature"] for c in script.of("request")) == [0.1, 0.1, 0.9, 0.9]
    assert [c["temperature"] for c in script.of("synthesis")] == [0.2, 0.2]
    assert [m["content"].split("\n")[0] for m in out.messages] == ["[vdm/initial]", "[initial/synthesis]",
                                                                    "[vdm/turn00]", "[turn00/synthesis]"]
    assert out.extra["usage"]["calls"] == 8 and len(record["candidates"]) == 2
    assert sorted(p.name for p in (log / "programs").iterdir()) == ["probe.py", "turn00.py", "turn01.py"]
    assert sorted(p.name for p in (log / "images").iterdir()) == ["initial.png", "turn00.png", "turn01.png"]
    assert json.loads((log / "prompt.json").read_text())["initial"] == first[len(P.SYSTEM_PROMPT) + 1:]
    assert not any((tmp_path / "scratch").iterdir())          # the simulator runs, removed


@needs_bwrap
def test_a_block_that_raises_is_its_stderr_and_finish_ends_the_trial(tmp_path, monkeypatch):
    """A block's exception is its stderr in the decision request, which with `decision_prompt: initial` starts from
    the first request (the goal, the description); FINISH ends the trial. With a service that is not deterministic
    the replay differs from what the model saw, and the turn says so."""
    monkeypatch.delenv("ASPIRE_OUT", raising=False)
    root = checkout(tmp_path)

    def code(text, kind):
        return ('```python\nmove_to_pose("bowl")\nvalue = {}["k"]\n```' if kind == "initial" else "FINISH")
    script = Script(code)
    monkeypatch.setattr(A.CapAgent0Actor, "direct", scripted(script))
    out = actor(tmp_path, root, ensemble="none", decision_prompt="initial", sim_env={"FAKE_JITTER": "1"},
                vdm_model="vision-model").run(dict(ROW), None)
    trial = out.extra["trial"]
    assert out.output == 0.0 and (trial["finishes"], trial["regenerations"], trial["executed_blocks"]) == (1, 0, 1)
    assert [(t["replay_matches"], t["decision"]) for t in trial["turns"]] == [(False, "finish")]
    assert trial["replay_mismatches"] == 1
    decision = script.of("request")[1]["text"]
    assert "Goal: put the bowl on the plate" in decision and DESCRIPTION in decision
    assert "The current console stderr is:\n```\nKeyError: 'k'\n```" in decision
    assert {c["model"] for c in script.of("describe") + script.of("difference")} == {"vision-model"}
    assert {c["model"] for c in script.of("request")} == {A.DEFAULT_MODEL}


@needs_bwrap
def test_a_collection_row_runs_the_single_turn_tier_and_a_refused_block_is_its_refusal(tmp_path, monkeypatch):
    """The paper's collection rows (multi_turn, vdm and ensemble off on the row, over the CaP-Agent0 params): one
    request, no VDM, one block, no decision. A block the engine's validator refuses is left out of the program, and
    its refusal is the turn's stderr; a turn that made no motion compares no frame. With keep_images false the trial's
    frames go when it ends."""
    monkeypatch.delenv("ASPIRE_OUT", raising=False)
    root = checkout(tmp_path)
    script = Script(lambda text, kind: '```python\nimport numpy\nmove_to_pose("bowl")\n```')
    monkeypatch.setattr(A.CapAgent0Actor, "direct", scripted(script))
    row = {**ROW, "id": "collect-libero_object-t00-s051", "role": "collect", "multi_turn": False, "vdm": False,
           "ensemble": "none"}
    out = actor(tmp_path, root, multi_turn=True, vdm=True, ensemble="single", keep_images=False).run(row, None)
    assert [c["kind"] for c in script.calls] == ["request"]
    assert (out.log / "trial.json").is_file() and not (out.log / "images").exists()     # keep_images: false
    turn = json.loads((out.log / "trial.json").read_text())["turns"][0]
    assert turn["stderr"].startswith("program rejected: ValueError: Import of a module other than math")
    assert turn["replay_matches"] is None and "decision" not in turn and out.output == 0.0
    assert "numpy" not in out.extra["task"]["fix_code"]
    assert P.INITIAL_FEEDBACK.split("{")[0] not in script.calls[0]["text"]
    assert "After this code executes" not in script.calls[0]["text"]
    assert "After this code executes" in P.TASK_PROMPT


@needs_bwrap
def test_a_block_that_cannot_compile_or_that_only_the_engines_run_refuses_is_left_out(tmp_path, monkeypatch):
    """A `return` outside a function parses but compiles nowhere: the engine would refuse the whole program, so the
    block is refused on its own. A block the engine refuses only when it runs the program (its static check could
    not run in time) is left out and the turn run again without it; neither is a failed trial."""
    monkeypatch.delenv("ASPIRE_OUT", raising=False)
    root = checkout(tmp_path)
    blocks = iter(['move_to_pose("bowl")\nreturn', 'import numpy\nmove_to_pose("bowl")'])
    monkeypatch.setattr(A.CapAgent0Actor, "direct",
                        scripted(Script(lambda text, kind: f"```python\n{next(blocks)}\n```")))
    one = actor(tmp_path, root, multi_turn=False, vdm=False, ensemble="none")
    turns = lambda out: json.loads((out.log / "trial.json").read_text())["turns"]
    out = one.run(dict(ROW), None)
    assert turns(out)[0]["stderr"].startswith("program rejected: SyntaxError: 'return' outside function")
    assert out.output == 0.0 and "session_failed" not in out.extra
    sim = A.engine_module(ENGINE / "agent" / "sim.py")
    monkeypatch.setattr(sim.Engine, "validate", lambda self, program: None)      # the check timed out
    out = one.run(dict(ROW), None)
    assert turns(out)[0]["stderr"] == \
        "program rejected: Import of a module other than math is not allowed, nor an alias"
    assert out.output == 0.0 and "session_failed" not in out.extra and "numpy" not in out.extra["task"]["fix_code"]


def test_a_failed_trial_keeps_what_it_spent_and_a_lost_sign_in_stops_the_run(tmp_path, monkeypatch):
    sim = A.engine_module(ENGINE / "agent" / "sim.py")

    class Engine:
        def __init__(self, root, **k):
            self.root, self.benchmark = Path(root), k.get("benchmark")

    def outage(trial):                                       # one paid call, then an outage past the retries
        trial.account([Usage("m", input_tokens=10, output_tokens=5, calls=1, cost_usd=0.5)], "initial", "r", "", "stop")
        raise RuntimeError(f"{A.UNAVAILABLE}: chat/completions HTTP 503")
    monkeypatch.setattr(sim, "Engine", Engine)
    monkeypatch.setattr(A._Trial, "run", outage)
    one = actor(tmp_path, tmp_path)
    with pytest.raises(ValueError, match="agent.params.engine"):          # it names the engine it runs on
        A.CapAgent0Actor({"aspire_root": str(tmp_path)}, base=tmp_path).run(dict(ROW), None)
    with pytest.raises(ValueError, match="one seed"):
        one.run({**ROW, "seed": None, "eval_seeds": "1-3"}, None)
    out = one.run(dict(ROW), None)
    assert out.output is None and out.cost_usd == 0.5 and out.tokens == 15 and "503" in out.extra["session_failed"]
    assert json.loads((out.log / "trial.json").read_text())["error"].startswith("RuntimeError: acting model")
    from hermit.agent.base.interface import LoginFailed
    from hermit.trainer.rollout import run_one
    monkeypatch.setattr(A._Trial, "run", lambda trial: (_ for _ in ()).throw(RuntimeError("hermit_login_failed: x")))
    with pytest.raises(LoginFailed):                          # a lost sign-in stops the run, not one trial
        run_one(dict(ROW), None, lambda task, adapter: one.run(task, adapter), lambda task, out: {"score": 0})


def test_concurrent_trials_load_the_engine_once_and_a_failed_load_is_not_kept(tmp_path, monkeypatch):
    """The first trial of a process loads the engine's module; the trials started with it (agent.concurrency 4 in
    the configs) took the module while its code still ran, with no `Engine` yet, and were lost as errors. They wait
    for the load now; and a load that fails is not left for the next trial to take as loaded."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    slow, broken = tmp_path / "slow_sim.py", tmp_path / "broken_sim.py"
    names = [f"_cap_sim_{abs(hash(str(m.resolve())))}" for m in (slow, broken)]
    slow.write_text("import time\ntime.sleep(1.0)                 # the load's window\n\n\nclass Engine:\n    pass\n")
    try:
        first = []
        loader = threading.Thread(target=lambda: first.append(A.engine_module(slow)))
        loader.start()
        deadline = time.time() + 30
        while names[0] not in sys.modules and time.time() < deadline:   # the first load has begun
            time.sleep(0.01)
        with ThreadPoolExecutor(3) as pool:                  # each takes `Engine` at once, as a trial does
            engines = list(pool.map(lambda _: A.engine_module(slow).Engine, range(3)))
        loader.join()
        assert len({id(e) for e in engines + [first[0].Engine]}) == 1
        broken.write_text("raise ImportError('a dependency is missing')\n")
        with pytest.raises(ImportError):
            A.engine_module(broken)
        broken.write_text("class Engine:\n    pass\n\n\nINSTALLED_SINCE = True\n")
        assert hasattr(A.engine_module(broken), "Engine")
    finally:
        for name in names:
            sys.modules.pop(name, None)


def test_an_api_reference_without_its_host_only_heading_fails_the_trial_before_it_runs(tmp_path, monkeypatch):
    """The model reads the engine's API reference up to its host-only part; a reference whose heading moved (another
    ASPIRE commit) would be passed whole, so the trial fails instead, before its first episode."""
    root = checkout(tmp_path)
    (root / "docs" / "api-reference.md").write_text(API.replace(A.API_SECTIONS_END, "## Elsewhere"))
    sim = A.engine_module(ENGINE / "agent" / "sim.py")

    class Engine:
        def __init__(self, root, **k):
            self.root, self.benchmark = Path(root), k.get("benchmark")

        def run(self, *args, **kwargs):
            raise AssertionError("no episode runs")
    monkeypatch.setattr(sim, "Engine", Engine)
    out = actor(tmp_path, root).run(dict(ROW), None)
    assert out.output is None and f"has no '{A.API_SECTIONS_END}' heading" in out.extra["session_failed"]


def test_a_request_the_endpoint_did_not_serve_is_tried_again_before_it_fails(monkeypatch):
    sleeps = []
    monkeypatch.setattr(A.time, "sleep", sleeps.append)
    fails = {"n": 2}

    def reply(messages, **k):
        if fails["n"]:
            fails["n"] -= 1
            raise RuntimeError("chat/completions HTTP 503: overloaded")
        return {"content": "ok", "finish_reason": "stop"}
    trial = SimpleNamespace(account=lambda *a: None)
    ask = lambda params, fn: A.CapAgent0Actor(params).ask(trial, agent_of(fn), [{"role": "user", "content": "x"}],
                                                           "initial", 0.5)
    assert ask({"unserved_retries": 2}, reply)["content"] == "ok" and sleeps == [60.0, 120.0]
    fails["n"] = 1
    with pytest.raises(RuntimeError, match=A.UNAVAILABLE):
        ask({"unserved_retries": 0}, reply)
    with pytest.raises(RuntimeError, match="hermit_login_failed"):         # not an outage: never tried again
        ask({}, lambda messages, **k: (_ for _ in ()).throw(RuntimeError("hermit_login_failed: x")))
    assert sleeps == [60.0, 120.0]


def test_the_actor_keeps_its_models_spec_adds_the_effort_and_refuses_unknown_settings(monkeypatch):
    from hermit.agent.model import llm
    specs = []
    monkeypatch.setattr(llm.ChatClient, "from_spec", classmethod(lambda cls, spec, **k: specs.append(spec) or object()))
    model = {"base_url": "http://127.0.0.1:9/v1", "model": "m", "timeout": 7, "extra_body": {"top_k": 5}}
    one = A.CapAgent0Actor({"model": model, "effort": "high"})
    agent = one.direct()
    assert specs[-1]["timeout"] == 7 and specs[-1]["extra_body"] == {"top_k": 5, "reasoning_effort": "high"}
    assert agent.settings == {"max_tokens": 20480} and one.direct() is agent       # one per model and effort
    assert one.direct(None, "low") is not agent and specs[-1]["extra_body"]["reasoning_effort"] == "low"
    assert one.settings({"multi_turn": False, "ensemble": "none", "model": "other"})["model"] == model   # a row's own
    with pytest.raises(ValueError, match="ensemble is one of"):
        one.settings({"ensemble": "triple"})
    with pytest.raises(ValueError, match="decision_prompt"):
        A.CapAgent0Actor({"decision_prompt": "first"}).settings({})


# ---------- the synthesis ----------

REACH = ('def reach(target, height=0.1):\n    """Move above `target`, then down to it."""\n'
         '    move_to_pose("above " + target)\n    return move_to_pose(target)\n')
GRASP = ('def grasp_at(target):\n    """Reach `target` and close the gripper."""\n    reach(target)\n'
         '    return close_gripper()\n')
OTHER = 'def tilt(angle):\n    """Tilt."""\n    move_to_pose(angle)\n    return angle\n'
CURATED = '''## Motion

`reach` and `grasp_at` recur in every task.

```python
def reach(target: str, height: float = 0.1) -> dict:
    """Move above `target`, then down to it."""
    move_to_pose("above " + target)
    return move_to_pose(target)


def grasp_at(target: str) -> dict:
    """Reach `target` and close the gripper."""
    reach(target)
    return close_gripper()
```

## Geometry

```python
import numpy as np


def spread(points):
    """The points' spread."""
    return np.std(points)


def spread_twice(points):
    """Twice the spread."""
    return 2 * spread(points)


def reach(target):
    """A second reach: the first of a name is the one kept."""
    return None


def norm(v):
    """The length of v."""
    return math.sqrt(sum(x * x for x in v))
```

```python
def broken(:
```
'''


def trial_code(*functions, main='grasp_at("bowl")') -> str:
    """A trial's code as the actor records it (`_annotate_code_blocks`): its one block."""
    return _annotate_code_blocks(["\n\n".join(functions) + "\n" + main], [{}])


def record(id_: str, code: str | None, score: float, status: str = "ok") -> dict:
    suite, task = id_.split("-")[0], int(id_.split("-t")[1][:2])
    return {"id": id_, "input": {"id": id_, "suite": suite, "task_id": task}, "status": status,
            "judge": {"score": score}, "pipeline_extra": {"trial": {"code": code, "model": "glm"}} if code else {}}


class Curator:
    """The run's model for the curation: replies in turn (an Exception is raised; a dict is the reply with its
    finish_reason), every prompt and every request's sampling kept."""

    def __init__(self, *replies):
        self.replies, self.prompts, self.sampling = list(replies), [], []

    def __call__(self, messages, **sampling):
        self.prompts.append(messages[0]["content"])
        self.sampling.append(sampling)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, dict) else {"content": reply, "finish_reason": "stop"}


def run_agent_by(rule):
    """Scores each validation task by `rule(library text, id)`; every call kept."""
    calls = []

    def run_agent(task_ids, adapter):
        text = (Path(adapter) / "skill_library.py").read_text()
        calls.append(list(task_ids))
        return {"results": [{"id": t, "status": "ok", "judge": {"score": float(rule(text, t))}} for t in task_ids]}
    run_agent.calls = calls
    return run_agent


def context(tmp: Path, adapter: Path, curator, records: list[dict], *, step: int = 1, epoch_end: bool = True,
            run_agent=None, val_ids=(), **params) -> StepContext:
    ws = Workspace(adapter=adapter, learning_material=tmp / "material", task_info=tmp / "task-info",
                   history=tmp / "history", state=tmp / "state", scratch=tmp / "scratch", output=tmp / f"output{step}")
    for d in (ws.state, ws.scratch, ws.output, ws.task_info):
        d.mkdir(parents=True, exist_ok=True)
    current = ws.learning_material / "current" / "tasks"
    if current.exists():
        shutil.rmtree(current)
    current.mkdir(parents=True)
    for r in records:
        (current / f"{r['id']}.json").write_text(json.dumps(r))
    validation = None
    if val_ids:
        validation = tmp / "validation"
        validation.mkdir(exist_ok=True)
        (validation / "tasks.jsonl").write_text("".join(json.dumps({"id": i}) + "\n" for i in val_ids))

    def check_spec_tool() -> dict:
        return spec(adapter)
    tools = {"check_spec": check_spec_tool, **({"run_agent": run_agent} if run_agent else {})}
    return StepContext(workspace=ws, access=Access(validation=validation), tools=tools,
                       agent=agent_of(curator) if curator else None,
                       params={**DEFAULTS["params"], **params}, progress=Progress(1, step, epoch_end))


STEP1 = [record("libero_object-t00-s051", trial_code(REACH, GRASP), 1.0),
         record("libero_object-t00-s052", trial_code(REACH, GRASP), 1.0),
         record("libero_spatial-t01-s051", trial_code(OTHER), 0.0),         # failed: not pooled
         record("libero_goal-t02-s051", None, 0.0, status="error")]         # no trial: not pooled
STEP2 = [record("libero_spatial-t03-s051", trial_code(REACH, OTHER, main='tilt(1)'), 1.0)]


def test_reply_functions_and_assemble_keep_what_the_engine_takes():
    """The reply's Python blocks (```python, ```py or bare), every top-level function, the first of each name; a
    function the check refuses is left out, and so is one that names it, round after round; `import math` when a kept
    function uses it. A type hint stays as written (`List[float]`, `np.ndarray`, which the verbatim prompt invites):
    the engine never evaluates one. A decorator stays too, for the check to refuse. The size cap cuts the last
    functions and checks the rest again. A last block left open is the reply cut off."""
    functions, skipped = E.reply_functions(CURATED)
    assert [n for n, _ in functions] == ["reach", "grasp_at", "spread", "spread_twice", "norm"]
    assert len(skipped) == 1 and skipped[0].startswith("block 3 does not parse")
    text, dropped = E.assemble(functions, "how")
    assert sorted(dropped) == ["spread", "spread_twice"]
    assert "np" in dropped["spread"][0] and "spread" in dropped["spread_twice"][0]
    assert text.startswith(E.HEADER.format(how="how") + "\nimport math\n\n\ndef reach(target: str")
    assert CHECK.library_problems(text) == []
    assert [n for n, _ in E.reply_functions("```python\n" + text + "```")[0]] == ["reach", "grasp_at", "norm"]
    big = [(f"f{i}", f'def f{i}():\n    """{"x" * 2000}"""\n') for i in range(40)]
    text, dropped = E.assemble(big, "big")                    # the cap: the last of the reply's order go
    assert len(text.encode()) <= CHECK.LIBRARY_MAX and "f0" not in dropped and "f39" in dropped
    assert E.assemble([], "none")[0] == E.HEADER.format(how="none")
    hinted = ("Notes first.\n\n```text\nnot code\n```\n\n```\ndef lift(points: List[float], height: float = 0.1) -> "
              "np.ndarray:\n    \"\"\"Lift to `height`.\"\"\"\n    # a comment\n    return move_to_pose(height)\n```\n")
    functions, skipped = E.reply_functions(hinted)
    assert [n for n, _ in functions] == ["lift"] and skipped == []
    text, dropped = E.assemble(functions, "how")
    assert not dropped and "def lift(points: List[float], height: float = 0.1) -> np.ndarray:" in text
    assert "    # a comment\n" in text and CHECK.library_problems(text) == []
    assert run_as_the_engine(text + "print(bool(lift))\n") == "True\n"           # defined: its hints are text
    functions, skipped = E.reply_functions(hinted + "\n```python\ndef cut(x):\n    return")
    assert [n for n, _ in functions] == ["lift"] and skipped == ["block 3 is not closed: the reply was cut off"]
    decorated = ('```python\n@twice\ndef lift():\n    """Lift."""\n    return 1\n\n\n'
                 'def twice(f):\n    """Twice."""\n    return f\n```\n')
    functions, _ = E.reply_functions(decorated)
    assert functions[0] == ("lift", '@twice\ndef lift():\n    """Lift."""\n    return 1')    # not dropped silently
    text, dropped = E.assemble(functions, "how")
    assert "a decorator" in dropped["lift"][0] and "def lift" not in text and "def twice" in text
    calls = [("user", 'def user():\n    """Use the helper."""\n    return helper()\n'), *big[:35],
             ("helper", f'def helper():\n    """{"x" * 2000}"""\n')]
    text, dropped = E.assemble(calls, "big")    # the cap cuts the helper, and its caller goes: the rest checked again
    assert "helper" in dropped and "helper" in dropped["user"][0] and CHECK.library_problems(text) == []


def test_a_reply_whose_blocks_sit_in_a_list_is_read_as_markdown_reads_it():
    """A curation reply that numbers its functions puts each block inside a list item, indented with it: Markdown
    takes the fence's indentation off each line, and so does the Evolver (each block parsed as it stood failed as an
    unexpected indent, and the step kept nothing)."""
    reply = ('1. **reach**: moves to a target.\n   ```python\n   def reach(target):\n       """Reach it."""\n'
             '       return move_to_pose(target)\n   ```\n2. **lift**:\n\n    ```py\n    def lift(h=0.1):\n'
             '        """Lift by h."""\n        return h\n    ```\n')
    functions, skipped = E.reply_functions(reply)
    assert [n for n, _ in functions] == ["reach", "lift"] and skipped == []
    assert functions[0][1].startswith('def reach(target):\n    """Reach it."""\n    return move_to_pose')
    text, dropped = E.assemble(functions, "how")
    assert not dropped and CHECK.library_problems(text) == []


def test_a_library_the_engines_own_validator_refuses_loses_the_functions_it_refuses():
    """The check runs on Hermit's Python, and the engine's venv may be Python 3.10, whose parser refuses an f-string
    that reuses its quote (3.12 takes it). The engine's validator is asked about a library the check passes, and when
    it refuses it, about each function: those it refuses go, a function that calls one goes too, the rest stay."""
    calls = []

    def refuse(text):                                  # Python 3.10's parser, as far as these functions go
        calls.append(text)
        return "SyntaxError: f-string: unmatched '['" if 'f"{d["' in text else None
    functions = [("label", 'def label(d):\n    """The label."""\n    return f"{d["name"]}"\n'),
                 ("show", 'def show(d):\n    """Show it."""\n    return label(d)\n'),
                 ("reach", 'def reach(target):\n    """Reach it."""\n    return move_to_pose(target)\n')]
    assert CHECK.library_problems(E.assemble(functions, "how")[0]) == []      # the check alone takes them all
    text, dropped = E.assemble(functions, "how", refuse)
    assert sorted(dropped) == ["label", "show"] and "unmatched '['" in dropped["label"][0]
    assert "def reach" in text and "def label" not in text and CHECK.library_problems(text) == []
    calls.clear()
    assert E.assemble(functions[2:], "how", refuse)[1] == {} and len(calls) == 1     # one call when it takes it


def test_the_evolver_asks_the_engine_named_in_its_params_about_each_library(tmp_path, monkeypatch):
    """`params.engine` (relative to the run config, as the actor's) and `aspire_root`: the engine's validator, on
    the benchmark's venv, checks the curated library before it is kept; a function it refuses is not in it."""
    sim = A.engine_module(ENGINE / "agent" / "sim.py")
    made = []

    class Engine:
        def __init__(self, root, **k):
            made.append((Path(root), k.get("benchmark")))

        def validate(self, program):
            return "SyntaxError: f-string: unmatched '['" if 'f"{d["' in Path(program).read_text() else None
    monkeypatch.setattr(sim, "Engine", Engine)
    adapter = seed(tmp_path)
    reply = ('```python\ndef label(d):\n    """The label."""\n    return f"{d["name"]}"\n\n\n'
             'def reach(target):\n    """Reach it."""\n    return move_to_pose(target)\n```\n')
    ctx = context(tmp_path, adapter, Curator(reply), STEP1, setting="paper",
                  engine="../../cap_harness/utils/agent/sim.py", aspire_root=str(tmp_path / "aspire-checkout"))
    result = E.CapAgent0Evolver().step(dataclasses.replace(ctx, base=EXAMPLE))
    library = (adapter / "skill_library.py").read_text()
    assert result.status == "done" and "def reach" in library and "def label" not in library
    assert "the engine's validator refuses it" in result.extra["record"]["dropped"]["label"][0]
    assert made == [(tmp_path / "aspire-checkout", "libero-pro")]


def test_the_paper_setting_pools_every_step_and_synthesizes_once_at_the_epochs_end(tmp_path):
    """`setting: paper`: a step before the epoch's end adds its successful trials to the pool (once: the same step's
    material read again adds nothing) and leaves the library; the last step's synthesis runs cap-x's compile over the
    whole pool: functions.txt per experiment, pooled by name, filtered, listed most frequent first in
    SKILL_LIBRARY_PROMPT with the engine's rules after it; the reply's functions the check takes become the library.
    finalize keeps it."""
    adapter = seed(tmp_path)
    curator = Curator(CURATED)
    ctx = context(tmp_path, adapter, curator, STEP1, step=1, epoch_end=False, setting="paper")
    evolver = E.CapAgent0Evolver()
    evolver.setup(ctx)
    result = evolver.step(ctx)
    assert result.status == "done" and "synthesized once" in result.summary and not curator.prompts
    assert evolver.step(ctx).summary.startswith("collected 0 successful trials of 0;")   # the same material again
    assert (adapter / "skill_library.py").read_text() == (TEMPLATE / "skill_library.py").read_text()
    result = evolver.step(context(tmp_path, adapter, curator, STEP2, step=2, setting="paper"))
    assert result.status == "done", result.summary
    state = json.loads((tmp_path / "state" / E.STATE).read_text())
    assert sorted(state["experiments"]) == ["glm/libero_object-t00", "glm/libero_spatial-t03"]
    assert [len(e["trials"]) for e in state["experiments"].values()] == [2, 1]
    step1, again, step2 = state["steps"]
    assert (step1["trials"], step1["successful"], step1["failed_runs"]) == (4, 2, 1)
    assert (step2["experiments"], step2["functions"], step2["after_filtering"]) == (2, 3, 2)   # tilt: once
    prompt = curator.prompts[0]
    assert len(curator.prompts) == 1 and prompt.startswith(E.SKILL_LIBRARY_PROMPT.split("{")[0])
    assert prompt.index("FUNCTION: reach") < prompt.index("FUNCTION: grasp_at")         # 3 occurrences before 2
    assert "Total occurrences: 3 (across 2 experiments)" in prompt and "FUNCTION: tilt" not in prompt
    assert prompt.endswith(P.ENGINE_RULES.format(builtins=", ".join(sorted(CHECK.BUILTINS)),
                                                 api=", ".join(sorted(CHECK.TOOLS | CHECK.CONSTRUCTORS |
                                                                      CHECK.EXTENSIONS))))
    library = (adapter / "skill_library.py").read_text()
    assert [n for n, _ in E.reply_functions("```python\n" + library + "```")[0]] == ["reach", "grasp_at", "norm"]
    assert (tmp_path / "output2" / "skill_library.txt").read_text() == CURATED
    assert (tmp_path / "output2" / "prompt.md").read_text() == prompt
    assert result.extra["record"]["dropped"].keys() == {"spread", "spread_twice"}
    assert spec(adapter)["passed"]
    final = evolver.finalize(context(tmp_path, adapter, curator, [], step=3, setting="paper"))
    assert final.summary == "the current library (3 functions)"
    assert (adapter / "skill_library.py").read_text() == library
    assert curator.sampling[0]["max_tokens"] == 20480       # explicit: an endpoint's default may cut the library short


def test_nothing_recurring_leaves_the_library_as_it_is(tmp_path):
    adapter = seed(tmp_path, LIBRARY)
    curator = Curator(CURATED)
    ctx = context(tmp_path, adapter, curator, STEP1, setting="continual", select="last", min_occurrences=3)
    result = E.CapAgent0Evolver().step(ctx)
    assert result.status == "done" and "no function is in 3 successful trials" in result.summary
    assert not curator.prompts and (adapter / "skill_library.py").read_text() == LIBRARY


def test_the_continual_setting_scores_every_library_on_validation_and_keeps_the_best(tmp_path):
    """`setting: continual`: the starting library is scored once, then every step's library on the validation tasks;
    finalize writes the best validation mean back (a tie: the later, from more trials), the others kept in the
    state."""
    adapter = seed(tmp_path)
    without_grasp = CURATED.replace("def grasp_at(target: str)", "def grasp_on(target: str)")
    curator = Curator(CURATED, without_grasp, CURATED)
    run_agent = run_agent_by(lambda text, t: "def grasp_at(" in text)
    evolver = E.CapAgent0Evolver()
    for step, records in ((1, STEP1), (2, STEP2), (3, STEP2)):
        ctx = context(tmp_path, adapter, curator, records, step=step, run_agent=run_agent, val_ids=["v1", "v2"])
        if step == 1:
            evolver.setup(ctx)
        result = evolver.step(ctx)
        assert result.status == "done", result.summary
    assert run_agent.calls == [["v1", "v2"]] * 4                # start, then each step's
    state = json.loads((tmp_path / "state" / E.STATE).read_text())
    assert [(e["name"], e["val"]["mean"]) for e in state["libraries"]] == \
        [("start", 0.0), ("step0001", 1.0), ("step0002", 0.0), ("step0003", 1.0)]
    final = evolver.finalize(ctx)
    assert final.summary.startswith("step0003, the best validation mean")
    assert (adapter / "skill_library.py").read_text() == (tmp_path / "state" / "libraries" / "step0003.py").read_text()
    assert state["libraries"][2]["file"] == "libraries/step0002.py"
    last = context(tmp_path, adapter, curator, [], step=4, select="last")
    assert evolver.finalize(last).summary == "the current library (3 functions)"


def test_a_validation_run_that_failed_is_run_again_and_a_library_never_scored_is_not_chosen(tmp_path):
    adapter = seed(tmp_path)
    attempts = {"n": 0}

    def run_agent(task_ids, adapter):
        attempts["n"] += 1
        status = "error" if attempts["n"] in (1, 3, 4) else "ok"    # the start: once more; step 1: twice failed
        return {"results": [{"id": t, "status": status, "judge": {"score": 1.0}} for t in task_ids]}
    ctx = context(tmp_path, adapter, Curator(CURATED), STEP1, run_agent=run_agent, val_ids=["v1"])
    result = E.CapAgent0Evolver().step(ctx)
    assert result.status == "done" and attempts["n"] == 4
    state = json.loads((tmp_path / "state" / E.STATE).read_text())
    start, step1 = state["libraries"]
    assert start["val"]["mean"] == 1.0 and "failed twice" in step1["val_error"]
    assert E.CapAgent0Evolver().finalize(ctx).summary.startswith("start, the best validation mean")
    assert (adapter / "skill_library.py").read_text() == (TEMPLATE / "skill_library.py").read_text()


def test_a_failed_curation_is_tried_once_more_then_fails_the_step_and_leaves_the_library(tmp_path):
    adapter = seed(tmp_path, LIBRARY)
    curator = Curator(RuntimeError("chat/completions HTTP 500"), CURATED)
    assert E.CapAgent0Evolver().step(context(tmp_path, adapter, curator, STEP1, select="last")).status == "done"
    assert len(curator.prompts) == 2
    curator = Curator(RuntimeError("chat/completions HTTP 500"))
    (adapter / "skill_library.py").write_text(LIBRARY)
    result = E.CapAgent0Evolver().step(context(tmp_path, adapter, curator, STEP1, step=2, select="last"))
    assert result.status == "failed" and "the curation call failed" in result.summary and len(curator.prompts) == 2
    assert (adapter / "skill_library.py").read_text() == LIBRARY
    state = json.loads((tmp_path / "state" / E.STATE).read_text())
    assert state["steps"][-1]["outcome"].startswith(
        "failed: RuntimeError: no curated library: the curation call failed")


def test_a_curation_cut_off_or_with_nothing_kept_is_tried_once_more_then_fails_the_step(tmp_path):
    """A reply the endpoint cut off (finish_reason length, or its last block left open) or one of which no function
    is kept would be written as an empty or partial library and the step still called done: in the paper setting the
    one synthesis, so the final adapter would be the root's. It is a failed attempt, tried once more; two fail the
    step, the library stays, and finalize says why it is empty."""
    adapter = seed(tmp_path)
    cut = CURATED[:CURATED.index("def grasp_at")]               # inside the first block: never closed
    curator = Curator(cut, CURATED)
    result = E.CapAgent0Evolver().step(context(tmp_path, adapter, curator, STEP1, select="last"))
    assert result.status == "done" and len(curator.prompts) == 2
    assert result.extra["record"]["attempts"] == ["the reply was cut off: its last block is not closed", "kept"]
    assert (tmp_path / "output1" / "skill_library.attempt1.txt").read_text() == cut
    assert (tmp_path / "output1" / "skill_library.txt").read_text() == CURATED
    start = (TEMPLATE / "skill_library.py").read_text()
    (adapter / "skill_library.py").write_text(start)
    nothing = "```python\ndef spread(points):\n    \"\"\"The spread.\"\"\"\n    return np.std(points)\n```\n"
    curator = Curator({"content": CURATED, "finish_reason": "length"}, nothing)
    ctx = context(tmp_path, adapter, curator, STEP1, step=2, setting="paper")
    result = E.CapAgent0Evolver().step(ctx)
    assert result.status == "failed" and len(curator.prompts) == 2
    assert "cut off at max_tokens" in result.summary and "no function of the reply was kept (1 found: spread" in \
        result.summary
    assert (adapter / "skill_library.py").read_text() == start
    unparsed = Curator("```python\ndef reach(:\n```\n")
    result = E.CapAgent0Evolver().step(context(tmp_path, adapter, unparsed, STEP1, step=3, setting="paper"))
    assert result.status == "failed" and "no function of the reply was kept (0 found: block 1 does not parse" in \
        result.summary
    summary = E.CapAgent0Evolver().finalize(ctx).summary
    assert summary.startswith("the current library, empty (the last step: failed: RuntimeError: no curated library")


def test_a_library_that_fails_check_spec_is_put_back_and_a_spent_budget_stops_the_step(tmp_path):
    adapter = seed(tmp_path, LIBRARY)
    ctx = context(tmp_path, adapter, Curator(CURATED), STEP1, select="last")
    ctx.tools["check_spec"] = lambda: {"passed": False, "issues": [{"path": "skill_library.py", "problem": "x"}]}
    result = E.CapAgent0Evolver().step(ctx)
    assert result.status == "failed" and "failed check_spec" in result.summary
    assert (adapter / "skill_library.py").read_text() == LIBRARY
    with pytest.raises(BudgetExceeded):
        E.CapAgent0Evolver().step(context(tmp_path, adapter, Curator(BudgetExceeded("usd")), STEP1, step=2,
                                          select="last"))

    def spent(task_ids, adapter):
        raise BudgetExceeded("hours")
    with pytest.raises(BudgetExceeded):
        E.CapAgent0Evolver().step(context(tmp_path, adapter, Curator(CURATED), STEP1, step=3, run_agent=spent,
                                          val_ids=["v1"]))
    state = json.loads((tmp_path / "state" / E.STATE).read_text())
    assert [s["outcome"] for s in state["steps"]][1:] == ["budget exceeded", "budget exceeded"]
    assert [(e["name"], "val" in e) for e in state["libraries"]] == [("start", False)]
    assert len(state["experiments"]["glm/libero_object-t00"]["trials"]) == 6   # each step's trials, kept


@pytest.mark.parametrize("params, validation, curator, error", [
    ({"setting": "online"}, True, True, "setting is one of"),
    ({"select": "best"}, True, True, "select is one of"),
    ({}, False, True, "set data.val, or select: last"),
    ({}, True, False, "curates with the run's model")])
def test_a_misconfigured_run_stops_before_its_first_rollouts(tmp_path, params, validation, curator, error):
    ctx = context(tmp_path, seed(tmp_path), Curator(CURATED) if curator else None, [],
                  val_ids=["v1"] if validation else (), **params)
    with pytest.raises(ValueError, match=error):
        E.CapAgent0Evolver().setup(ctx)
    result = E.CapAgent0Evolver().step(ctx)                     # a resumed run: the step says it too
    assert result.status == "failed" and error.replace("\\", "") in result.summary


PIPELINE = '''
from pathlib import Path
from hermit.common import RunOutput

HELPER = 'def grasp_at(target):\\n    """Reach and close."""\\n    move_to_pose(target)\\n    return close_gripper()\\n'


def run(task, adapter):
    library = (Path(adapter) / "skill_library.py").read_text() if adapter else ""
    known = "def grasp_at(" in library
    code = "# Code block 0\\n" + ("" if known else HELPER) + "grasp_at('bowl')"
    ok = known or task["n"] % 2 == 0
    return RunOutput(output="done" if ok else "failed", cost_usd=0.0, tokens=0,
                     extra={"trial": {"code": code, "model": "toy"}})
'''
JUDGE = '''
def score(task, output):
    return {"score": float(output.output == "done")}
'''


class ScriptedCurator:
    model = "scripted"

    def __init__(self):
        self.prompts = []

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[0]["content"])
        reply = ('```python\ndef grasp_at(target: str) -> dict:\n    """Reach `target` and close the gripper."""\n'
                 '    move_to_pose(target)\n    return close_gripper()\n```')
        return {"content": reply, "finish_reason": "stop"}, Usage("scripted", 10, 0, 10, 1, 0.0)


def test_cap_agent0_learns_a_library_through_the_trainer(tmp_path):
    """The whole loop on a toy task: the even rows succeed and define the helper, the continual setting synthesizes
    it after each step and keeps the library the validation tasks score best; `eval --adapter final` runs it."""
    from hermit.config import Config
    from hermit.evaluate import evaluate
    from hermit.trainer.trainer import Trainer
    rows = [{"id": f"libero_object-t{i:02d}-s051", "suite": "libero_object", "task_id": i, "n": i} for i in range(12)]
    (tmp_path / "tasks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    for name, ids in (("train", range(8)), ("val", range(8, 10)), ("test", range(10, 12))):
        (tmp_path / f"{name}.txt").write_text("".join(f"{rows[i]['id']}\n" for i in ids))
    (tmp_path / "pipeline.py").write_text(PIPELINE)
    (tmp_path / "judge.py").write_text(JUDGE)
    (tmp_path / "task-info").mkdir()
    (tmp_path / "task-info" / "README.md").write_text("Toy robot tasks.\n")
    config = {"data": {"tasks": "tasks.jsonl", "train": "train.txt", "val": "val.txt", "test": "test.txt",
                       "step_size": 4, "shuffle": False},
              "task_info": "task-info", "agent": {"name": "pipeline.py:run", "concurrency": 2},
              "judge": {"path": "judge.py"}, "template": str(TEMPLATE),
              "evolver": {"name": "cap_agent0", "params": {"setting": "continual"}},
              "sandbox": {"enabled": False},
              "trainer": {"run_name": "cap-toy", "output_dir": "runs", "epochs": 1, "budget": {"hours": 1}}}
    (tmp_path / "run.yaml").write_text(yaml.safe_dump(config))
    config = Config.load(tmp_path / "run.yaml")
    trainer = Trainer(config, log=lambda *_: None)
    trainer.llm = model = ScriptedCurator()
    summary = trainer.train()
    run = tmp_path / "runs" / "cap-toy"
    assert summary["steps"] == 2 and len(model.prompts) == 2
    steps = [json.loads(line) for line in (run / "steps.jsonl").read_text().splitlines()]
    assert all(s["status"] == "done" for s in steps), steps
    state = json.loads((run / "workspace" / "state" / E.STATE).read_text())
    assert [(e["name"], e["val"]["mean"]) for e in state["libraries"]] == \
        [("start", 0.5), ("step0001", 1.0), ("step0002", 1.0)]
    assert "def grasp_at(target: str) -> dict:" in (run / "checkout" / "skill_library.py").read_text()
    assert evaluate(config, "final", log=lambda *_: None)["mean_score"] == 1.0
    assert evaluate(config, "root", log=lambda *_: None)["mean_score"] == 0.5


# ---------- the LIBERO-Pro rows, judge and configs ----------

def rows_module():
    return _load("cap_agent0_rows", EXAMPLE / "rows.py")


def prepared(tmp: Path, monkeypatch) -> Path:
    """The benchmark's tasks as the launcher prepares them (prepare.py), in tmp/bench."""
    Pr = _load("libero_prepare", LIBERO / "utils" / "benchmark" / "prepare.py")
    monkeypatch.setattr(Pr, "HERE", tmp / "bench")
    monkeypatch.setattr(sys, "argv", ["prepare.py"])
    (tmp / "bench").mkdir()
    Pr.main()
    return tmp / "bench"


def test_the_rows_are_one_trial_each_and_the_splits_never_share_a_seed(tmp_path, monkeypatch):
    """rows.py: the collection and the training trials on the four LIBERO suites (seeds 51-55), the validation trials
    on the six test suites (seed 66), the test trials on Table 2's six LIBERO-Pro suites (seeds 1-50), its sample and
    LIBERO-Long-Pro; a row's seed is its own and the judge's; only a collection row carries its tier."""
    R = rows_module()
    R.main(["--benchmark", str(prepared(tmp_path, monkeypatch)), "--out", str(tmp_path / "rows")])
    Fd = _load("cap_fields", ENGINE / "agent" / "fields.py")
    rows = Fd.task_rows(tmp_path / "rows" / "tasks")
    split = lambda name: [rows[i] for i in (tmp_path / "rows" / "splits" / f"{name}.txt").read_text().split()]
    sizes = {name: len(split(name)) for name in ("collect", "train", "val", "test", "test_sample", "test_long",
                                                 "collect_smoke", "train_smoke", "val_smoke", "test_smoke")}
    assert sizes == {"collect": 200, "train": 200, "val": 60, "test": 3000, "test_sample": 300, "test_long": 1000,
                     "collect_smoke": 2, "train_smoke": 2, "val_smoke": 1, "test_smoke": 2}
    seeds = lambda name: {r["seed"] for r in split(name)}
    suites = lambda name: {r["suite"] for r in split(name)}
    assert seeds("collect") == seeds("train") == set(range(51, 56)) and seeds("val") == {66}
    assert seeds("test") == seeds("test_long") == set(range(1, 51)) and seeds("test_sample") == set(range(1, 6))
    assert suites("collect") == suites("train") == set(R.TRAIN_SUITES)
    assert suites("val") == suites("test") == set(R.TEST_SUITES) and suites("test_long") == set(R.LONG_SUITES)
    ids = {name: {r["id"] for r in split(name)} for name in ("collect", "train", "val", "test", "test_long")}
    assert sum(map(len, ids.values())) == len(set().union(*ids.values()))
    assert {r["id"] for r in split("test_sample")} <= ids["test"]
    for name in ("train", "val", "test"):
        assert not any(k in r for r in split(name) for k in A.ROW_KEYS), name
    assert all({k: r[k] for k in A.ROW_KEYS} == R.COLLECT and r["role"] == "collect" for r in split("collect"))
    assert json.dumps(rows["libero_object_swap-t03-s007"]) == json.dumps(
        {"id": "libero_object_swap-t03-s007", "benchmark": "libero-pro", "suite": "libero_object_swap", "task_id": 3,
         "seed": 7, "eval_seeds": "7", "score_label": "trial", "role": "test"})
    with pytest.raises(SystemExit):                            # a validation seed among the training ones
        R.main(["--benchmark", str(tmp_path / "bench"), "--out", str(tmp_path / "rows"), "--val-seeds", "55"])
    with pytest.raises(SystemExit):
        R.main(["--benchmark", str(tmp_path / "bench"), "--out", str(tmp_path / "rows"), "--sample-seeds", "60"])


def test_the_configs_read_the_rows_and_keep_the_papers_pipeline_apart_from_ours(tmp_path, monkeypatch):
    """paper.yaml trains on the collection rows (the single-turn tier) and synthesizes once; continual.yaml trains
    CaP-Agent0 itself on the training rows and selects on the validation rows; both test the same trials with
    CaP-Agent0 (the actor's params), on the engine, with the template and the engine's judge; each smoke is its
    run's on the smoke splits."""
    from hermit.config import Config
    from hermit.task import Benchmark
    R = rows_module()
    R.main(["--benchmark", str(prepared(tmp_path, monkeypatch)), "--out", str(tmp_path / "rows")])
    configs = sorted(EXAMPLE.glob("*.yaml"))
    assert [c.name for c in configs] == ["continual.yaml", "paper.yaml", "smoke_continual.yaml", "smoke_paper.yaml"]
    hook = (EXAMPLE / "tasks.sh").read_text()
    assert '"$HERMIT" rows.py --benchmark ../utils/benchmark --out .' in hook and 'TASKS="$PWD/tasks"' in hook
    for path in configs:
        config = Config.load(path)
        d, params = config.data, config.data["agent"]["params"]
        setting = d["evolver"]["params"]["setting"]
        assert setting == ("paper" if "paper" in path.name else "continual"), path
        assert d["agent"]["name"] == "hermit.agent.evolver.methods.cap_agent0.actor:CapAgent0Actor"
        assert config.path(params["engine"]) == (ENGINE / "agent" / "sim.py").resolve()
        assert (params["multi_turn"], params["vdm"], params["ensemble"]) == (True, True, "single"), path
        assert d["template"] == "cap-agent0@1.0" and d["evolver"]["name"] == "cap_agent0"
        assert config.path(d["judge"]["path"]) == (EXAMPLE / "judge.py").resolve()
        assert d["environment"]["runner"] == "host" and d["sandbox"]["enforce"] == "required"
        assert config.path(d["data"]["tasks"]) == (EXAMPLE / "tasks").resolve()
        given = [k for k in ("train", "val", "test") if d["data"].get(k)]
        assert given == (["train", "test"] if setting == "paper" else ["train", "val", "test"]), path
        for key in given:
            name = Path(d["data"][key]).name
            assert config.path(d["data"][key]) == (EXAMPLE / "splits" / name).resolve()
            monkeypatch.setitem(d["data"], key, str(tmp_path / "rows" / "splits" / name))
        monkeypatch.setitem(d["data"], "tasks", str(tmp_path / "rows" / "tasks"))
        tasks = Benchmark.from_config(config)
        split = lambda key: [tasks.tasks[i].given() for i in Path(d["data"][key]).read_text().split()]
        smoke = path.name.startswith("smoke")
        assert {r["role"] for r in split("train")} == {"collect" if setting == "paper" else "train"}, path
        assert {r["role"] for r in split("test")} == {"test"} and len(split("test")) == (2 if smoke else 3000)
        if setting == "continual":
            assert {r["role"] for r in split("val")} == {"val"}


@needs_bwrap
def test_the_judge_is_the_engines_and_prunes_the_images_of_the_runs_it_scored(tmp_path, monkeypatch):
    """The engine's judge on the row's seed, then each rerun's media/ removed (ASPIRE writes a run at
    <output-root>/<seed:04d>/<run-id>/: a pattern one level short removed nothing, and a test split's keyframes filled
    the disk); CAP_AGENT0_KEEP_MEDIA=1 keeps them."""
    root = checkout(tmp_path)
    monkeypatch.setenv("ASPIRE_ROOT", str(root))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "out"))
    monkeypatch.setenv("ASPIRE_SIM_ENV", "{}")
    judge = _load("cap_agent0_judge", EXAMPLE / "judge.py")
    program = 'move_to_pose("bowl")\nclose_gripper()\nmove_to_pose("plate")\nopen_gripper()\n'
    out = RunOutput(output=1.0, extra={"task": {"fix_code": program, "max_steps": 8000}})
    assert judge.score(dict(ROW), out)["score"] == 1.0
    runs = list((tmp_path / "out" / "stage2").glob(f"{ROW['id']}-*/runs/0051/run-*"))
    assert len(runs) == 1 and (runs[0] / "outcome.json").is_file() and not (runs[0] / "media").exists()
    monkeypatch.setenv("CAP_AGENT0_KEEP_MEDIA", "1")
    shutil.rmtree(tmp_path / "out" / "stage2")
    assert judge.score(dict(ROW), RunOutput(output=0.0, extra={"task": {"fix_code": 'move_to_pose("bowl")\n'}}))[
        "score"] == 0.0
    assert list((tmp_path / "out" / "stage2").glob(f"{ROW['id']}-*/runs/0051/run-*/media/keyframes/*"))


@needs_bwrap
def test_a_judges_rerun_that_ran_no_episode_is_a_judge_error_not_a_zero(tmp_path, monkeypatch):
    """The engine's judge counts task_success alone: a rerun the harness failed, or one that wrote no result, was a 0
    with status ok, so a successful trial left the paper setting's pool and a validation run counted as a real 0. It
    raises now, and so does a refusal of the program the trial ran; the rollout records the row as a judge error."""
    from hermit.trainer.rollout import run_one
    root = checkout(tmp_path)
    monkeypatch.setenv("ASPIRE_ROOT", str(root))
    monkeypatch.setenv("ASPIRE_OUT", str(tmp_path / "out"))
    judge = _load("cap_agent0_judge_crash", EXAMPLE / "judge.py")
    out = RunOutput(output=1.0, extra={"task": {"fix_code": 'move_to_pose("bowl")\n', "max_steps": 8000}})
    for crash, says in (("harness_error", "(harness_error)"), ("no_results", "(no termination reason)")):
        monkeypatch.setenv("ASPIRE_SIM_ENV", json.dumps({"FAKE_CRASH": crash}))
        with pytest.raises(RuntimeError) as failed:
            judge.score(dict(ROW), out)
        assert f"the judge's rerun ran no episode on seed 51 {says}" in str(failed.value)
        assert not list((tmp_path / "out" / "stage2").glob("*/runs/*/*/media"))    # pruned all the same
    rec = run_one(dict(ROW), None, lambda task, adapter: out, judge.score)
    assert rec["status"] == "judge_error" and "ran no episode" in rec["error"]
    monkeypatch.setenv("ASPIRE_SIM_ENV", "{}")
    assert not list((tmp_path / "out" / "stage2").glob("*/runs/*/*/media"))        # a lost run's frames too
    with pytest.raises(RuntimeError, match="refused, at judging, the program the trial ran"):
        judge.score(dict(ROW), RunOutput(output=1.0, extra={"task": {"fix_code": "import numpy\n"}}))
    assert judge.score(dict(ROW), out)["score"] == 0.0         # a program that ran and failed: the engine's 0



def test_the_judges_prune_follows_no_link_and_removes_nothing_outside_its_rerun(tmp_path):
    """The confined program can leave links in its output; when the engine's removal of them fails, its judge raises
    before stage2.json is written, and the prune walks the run folders itself. It follows no link and removes only
    real directories inside the rerun's folder, from the run folders and from the records (a stale one too): a run
    the harness lost (a folder, no record) loses its images, and nothing a link points to is touched."""
    judge = _load("cap_agent0_judge_links", EXAMPLE / "judge.py")
    out = RunOutput(output=1.0, extra={"task": {"fix_code": 'move_to_pose("bowl")\n'}})
    stage2 = tmp_path / "out" / "stage2"
    folder = judge.rerun_folder(dict(ROW), out, stage2)
    host = tmp_path / "host"
    for name in "abcde":
        (host / name / "media").mkdir(parents=True)
        (host / name / "media" / "keep.png").write_text("host")
    runs = folder / "runs"
    own, lost = runs / "0051" / "run-own", runs / "0051" / "run-lost"
    for run in (own, lost):
        (run / "media" / "keyframes").mkdir(parents=True)
    (runs / "0052").symlink_to(host)                                     # a seed folder that is a link
    (runs / "0053").mkdir()
    (runs / "0053" / "run-link").symlink_to(host / "c")                  # a run folder that is a link
    (runs / "0054" / "run-media").mkdir(parents=True)
    (runs / "0054" / "run-media" / "media").symlink_to(host / "d" / "media")   # a media/ that is a link
    judge.prune(dict(ROW), out, stage2)                                  # no stage2.json: the judge raised
    assert not (own / "media").exists() and not (lost / "media").exists()
    (own / "media").mkdir()
    (folder / "stage2.json").write_text(json.dumps({"refused": None, "records": [
        {"run_dir": str(own)}, {"run_dir": str(host / "e")}, {"run_dir": str(runs / "0053" / "run-link")}]}))
    judge.prune(dict(ROW), out, stage2)
    assert not (own / "media").exists()
    assert sorted(p.parent.parent.name for p in host.glob("*/media/keep.png")) == list("abcde")


@needs_bwrap
def test_a_library_the_engine_would_not_compile_fails_the_trial_before_it_runs(tmp_path, monkeypatch):
    """The engine's validator only parses, and the engine compiles every program with the library first: a library
    with an error only compiling finds (`break` outside a loop) would stop every program, so the trial fails with
    that reason before its first episode, never blaming the model's first block."""
    root = checkout(tmp_path)
    sim = A.engine_module(ENGINE / "agent" / "sim.py")

    class Engine:
        def __init__(self, root, **k):
            self.root, self.benchmark = Path(root), k.get("benchmark")

        def validate(self, program):
            return None                                   # ASPIRE's validator takes it: it parses

        def run(self, *args, **kwargs):
            raise AssertionError("no episode runs")
    monkeypatch.setattr(sim, "Engine", Engine)
    library = ('"""A library."""\n\n\ndef lift(n):\n    """Lift n times."""\n    for i in range(n):\n'
               '        move_to_pose("bowl")\n    break\n')
    out = actor(tmp_path, root).run(dict(ROW), seed(tmp_path, library))
    assert out.output is None
    assert "the engine refuses the skill library: SyntaxError: 'break' outside loop" in out.extra["session_failed"]


# ---------- the copies of cap-x and the engine's rules ----------

CAPX = Path(os.environ["CAPX_ROOT"]) if os.environ.get("CAPX_ROOT") else None
ASPIRE = Path(os.environ["ASPIRE_ROOT"]) if os.environ.get("ASPIRE_ROOT") else None
needs_capx = pytest.mark.skipif(CAPX is None or not (CAPX / "capx").is_dir(),
                                reason="CAPX_ROOT names no cap-x checkout")
needs_aspire = pytest.mark.skipif(ASPIRE is None or not (ASPIRE / "src" / "cap_harness" / "runtime.py").is_file(),
                                  reason="ASPIRE_ROOT names no ASPIRE checkout")
SOURCES = {"trial.py": "capx/envs/trial.py", "client.py": "capx/llm/client.py",
           "launch_utils.py": "capx/utils/launch_utils.py",
           "parse_outputs.py": "scripts/skill_library_compilation/parse_outputs.py",
           "compile_skill_library.py": "scripts/skill_library_compilation/compile_skill_library.py"}


def capx_source(path: str) -> str:
    """A cap-x file at the pinned commit (the checkout's history), or as the checkout has it."""
    shown = subprocess.run(["git", "-C", str(CAPX), "show", f"{U.COMMIT}:{path}"], capture_output=True, text=True)
    return shown.stdout if shown.returncode == 0 else (CAPX / path).read_text()


def definitions(source: str) -> dict[str, str]:
    """A module's top-level functions, classes and assignments by name, as their AST dumps."""
    out = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = ast.dump(node)
    return out


def nodes(source: str, kind, within: tuple[str, ...] = ()) -> list:
    tree = ast.parse(source)
    roots = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in within] if within else [tree]
    return [n for root in roots for n in ast.walk(root) if isinstance(n, kind)]


@needs_capx
def test_the_copies_are_cap_xs_code_at_the_pinned_commit():
    for ours, theirs in SOURCES.items():
        mine, upstream = definitions((METHOD / "upstream" / ours).read_text()), definitions(capx_source(theirs))
        assert mine, ours
        for name, dump in mine.items():
            assert upstream.get(name) == dump, (ours, name)
    assert (METHOD / "upstream" / "LICENSE").read_text() == capx_source("LICENSE")


@needs_capx
def test_the_prompts_are_cap_xs_but_the_task_prompts_last_line():
    cfg = yaml.safe_load(capx_source("env_configs/libero/franka_libero_cap_agent0.yaml"))["env"]["cfg"]
    assert P.TASK_PROMPT.replace(P.ADAPTED_LAST_LINE, P.UPSTREAM_LAST_LINE) == cfg["prompt"]
    assert P.MULTI_TURN_PROMPT == cfg["multi_turn_prompt"]
    trial, base, client = (capx_source(p) for p in ("capx/envs/trial.py", "capx/envs/tasks/base.py",
                                                     "capx/llm/client.py"))
    strings = {n.value for n in nodes(trial + "\n" + base, ast.Constant) if isinstance(n.value, str)}
    for text in (P.SYSTEM_PROMPT, P.DESCRIBE_SYSTEM, P.DESCRIBE_USER, P.MAIN_CAMERA, P.DIFFERENCE_SYSTEM,
                 P.DIFFERENCE_USER, P.PREVIOUS_STATE, P.CURRENT_STATE, P.APIS):
        assert text in strings, text
    feedback = ast.dump(ast.parse("f" + repr(P.INITIAL_FEEDBACK), mode="eval").body)
    assert feedback in {ast.dump(n) for n in nodes(trial, ast.JoinedStr)}
    ensembles = {ast.dump(n) for n in nodes(client, ast.JoinedStr, ("query_model_ensemble",
                                                                    "query_single_model_ensemble"))}
    mine = {ast.dump(n) for n in nodes(inspect.getsource(P), ast.JoinedStr, ("synthesis_messages",))}
    assert len(mine) == 5 and mine <= ensembles


@needs_capx
def test_the_reader_is_cap_xs_combined_doc(tmp_path):
    """interface.library's text is what cap-x's ApiBase.combined_doc prints for the same functions."""
    method = next(n for n in nodes(capx_source("capx/integrations/base_api.py"), ast.FunctionDef)
                  if n.name == "combined_doc")
    namespace = {"inspect": inspect}
    exec(compile(ast.Module([method], []), "base_api.py", "exec"), namespace)
    functions = {}
    exec(LIBRARY + SIGNATURES, functions)
    names = [fn.name for fn in ast.parse(LIBRARY + SIGNATURES).body if isinstance(fn, ast.FunctionDef)]
    api = SimpleNamespace(functions=lambda: {name: functions[name] for name in names})
    reader = _load("cap_agent0_reader_capx", seed(tmp_path, LIBRARY + SIGNATURES) / "interface.py")
    assert reader.library()["text"] == namespace["combined_doc"](api)


@needs_aspire
def test_the_checks_compile_is_the_engines():
    """ASPIRE compiles a program after its validator takes it (runtime.py: `compile(tree, "<generated-program>",
    "exec")`, inheriting the module's `from __future__ import annotations`): the check's compile refuses what that
    compile refuses and takes what it takes (type hints naming anything, a match statement)."""
    runtime = (ASPIRE / "src" / "cap_harness" / "runtime.py").read_text()
    assert 'compile(tree, "<generated-program>", "exec")' in runtime
    flags = compile(runtime, "runtime.py", "exec", dont_inherit=True).co_flags & __future__.annotations.compiler_flag
    assert flags                                       # what the program inherits
    cases = {"def f():\n    break\n": True, "f(a=1, a=2)\n": True, "def f(x, x):\n    pass\n": True,
             "def f(x: (y := 1)):\n    pass\n": True, "def f() -> (yield):\n    pass\n": True,
             "[y for x in (y := [1])]\n": True, "*a = [1]\n": True,
             "def f(x: List[float]) -> np.ndarray:\n    return x\n": False,
             "match p:\n    case (a, b):\n        pass\n": False}
    for src, refused in cases.items():
        try:
            compile(ast.parse(src), "<generated-program>", "exec", flags=flags, dont_inherit=True)
            engine = None
        except SyntaxError as exc:
            engine = exc.msg
        assert (engine is not None) == refused == (CHECK.compile_problem(src) is not None), (src, engine)


@needs_aspire
def test_the_templates_engine_rules_are_aspires():
    """The check's names and rules are ASPIRE's (runtime.py `_SAFE_BUILTINS`, `_SAFE_CONSTRUCTORS`,
    `_ProgramValidator`; api.py `register_tools`), and the two validators agree on programs, the actor's wrapping
    included."""
    src = ASPIRE / "src" / "cap_harness"
    runtime, api = (src / "runtime.py").read_text(), (src / "api.py").read_text()
    assigned = {n.targets[0].id: n.value for n in ast.parse(runtime).body
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    keys = lambda name: {k.value for k in assigned[name].args[0].keys}
    assert keys("_SAFE_BUILTINS") - {"__import__"} == CHECK.BUILTINS
    assert keys("_SAFE_CONSTRUCTORS") == CHECK.CONSTRUCTORS
    assert ast.literal_eval(assigned["ALLOWED_IMPORTS"].args[0]) == {"math"}
    register = next(n for n in nodes(api, ast.FunctionDef) if n.name == "register_tools")
    tools = next(n.value for n in register.body if isinstance(n, ast.Assign) and n.targets[0].id == "tools")
    assert {k.value for k in tools.keys} == CHECK.TOOLS
    validator = next(n for n in ast.parse(runtime).body
                     if isinstance(n, ast.ClassDef) and n.name == "_ProgramValidator")
    namespace = {"ast": ast, "ALLOWED_IMPORTS": frozenset({"math"})}
    exec(compile(ast.Module([validator], []), "runtime.py", "exec"), namespace)
    forbidden = next(n.value for n in validator.body if isinstance(n, ast.Assign))
    assert {e.attr for e in forbidden.elts} == {t.__name__ for t in CHECK.FORBIDDEN}

    def aspire_refuses(text: str) -> bool:
        try:
            namespace["_ProgramValidator"]().visit(ast.parse(text))
        except (SyntaxError, ValueError):
            return True
        return False
    programs = ["import math\nx = math.pi", "import numpy", "import math as m", "from math import pi", "class K: pass",
                "with a: pass", "del x", "global g", "x._y", "_x = 1", "f = lambda v: v", "async def f(): pass",
                "def f():\n    nonlocal x", "try:\n    pass\nexcept Exception as e:\n    print(f'{e!r}')",
                A.program(LIBRARY, ['move_to_pose("bowl")', None, 'value = {}["k"]']), LIBRARY]
    for text in programs:
        assert aspire_refuses(text) == (CHECK.program_problem(text) is not None), text
    libero = src / "libero" / "adapter.py"
    if libero.is_file():
        assert 'return "libero"' in libero.read_text() and "libero" in CHECK.EXTENSIONS


@pytest.mark.parametrize("default", ['-"inf"', '+None', '[-"broken"]', '(+b"foo",)'])
def test_signed_nonnumeric_defaults_are_rejected_before_the_library_is_loaded(default):
    source = f'def approach(limit={default}):\n    """Approach the object."""\n    return limit\n'
    assert any("default" in why for why in CHECK.library_problems(source))
    assert not CHECK.library_problems(source.replace(default, "[-2, +1.5]"))


def test_when_no_library_scores_validation_restores_the_start(tmp_path):
    adapter = seed(tmp_path)
    original = (adapter / "skill_library.py").read_text()

    def unavailable(task_ids, adapter):
        return {"results": [{"id": task, "status": "error"} for task in task_ids]}

    ctx = context(tmp_path, adapter, Curator(CURATED), STEP1, run_agent=unavailable, val_ids=["v1"])
    evolver = E.CapAgent0Evolver()
    evolver.step(ctx)
    assert (adapter / "skill_library.py").read_text() != original
    result = evolver.finalize(ctx)
    assert (result.adapter / "skill_library.py").read_text() == original
    assert "no library was scored" in result.summary


def test_the_api_reference_omits_the_held_out_measurement_and_host_section():
    reference = ("Gripper motion.\nMeasured on `libero_10_swap/task_7`: `set_gripper(0.669)`\n"
                 "60 ticks and finished fully open.\n\nPrefer open_gripper().\n"
                 + A.API_SECTIONS_END + "\nHost only.")
    assert A.program_reference(reference) == "Gripper motion.\n\nPrefer open_gripper()."
    with pytest.raises(RuntimeError, match="task-specific"):
        A.program_reference("Changed text about libero_10_swap/task_7.\n" + A.API_SECTIONS_END)
