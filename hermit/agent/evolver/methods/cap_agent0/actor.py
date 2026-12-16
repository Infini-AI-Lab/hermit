"""CaP-Agent0's acting agent (CaP-X, arXiv:2603.22435, §4.1; capgym/cap-x at acac62f) on one task row of the
cap-harness engine: one trial of cap-x's trial loop (capx/envs/trial.py `_run_single_trial`), run against the
engine's robot (ASPIRE's harness; examples/cap_harness) instead of cap-x's CaP-Gym.

The trial, as cap-x runs it, with the engine in place of cap-x's environment:

1. the initial frame: a probe program on the trial's seed reads the task's language (`get_task_context()`, the
   LIBERO instruction cap-x formats into `{libero_environment_goal}`) and opens the gripper once, so the engine
   records the frame before the first motion: the reset scene (cap-x renders it after `env.reset`);
2. the prompt: cap-x's (prompts.py) with the engine's API reference as the API documentation and, after it, the
   skill library's functions (the adapter's context tool), as cap-x lists its synthesized skills among the API's
   functions (`FrankaLiberoApiReducedSkillLibrary`);
3. with `vdm`, the Visual Differencing Module describes the initial frame, and the description is appended to the
   first request (`_capture_initial_visual_feedback`, `_describe_initial_scene`);
4. the initial program: one request, or the parallel ensemble (`ensemble`: `single`, nine temperatures of the acting
   model; `multi`, each model of `ensemble_models` at its temperatures) and a synthesis request
   (`query_single_model_ensemble`, `query_model_ensemble`); the code is the reply's fenced block (`_extract_code`);
5. the multi-turn loop (`multi_turn`), at most `multiturn_limit` regenerations after the first block, as cap-x's
   `while code_block_idx < len(code_blocks) and code_block_idx <= MULTITURN_LIMIT`: each code block runs, and the
   model sees the executed code, the block's stdout and stderr and, with `vdm`, the VDM's description of how the
   newest frame differs from the one before (`_handle_multi_turn_step`, `_build_multi_turn_decision_prompt`), then
   answers REGENERATE with new code or FINISH (`_parse_multi_turn_decision`). An episode that ended (the task done,
   the environment terminated or truncated, the step limit) ends the loop, as cap-x's "terminated episode" does.

The engine runs one program per episode, so a turn replays: turn k runs the library and blocks 0..k from the reset
on the trial's seed (the engine's `--init-mode seeded`: a seed is one scene), each block inside a `try` of its own,
so an exception ends that block only, as each cap-x turn is one `exec` of its block in the episode's namespace. A
block that does not compile, or that the engine refuses, is left out of the program and its refusal is the block's
stderr. The frames are the engine's keyframes (before and after each motion call): the last one of a turn's run is
the newest it recorded, the state after the last motion that returned (a motion that raised, or that the step limit
cut, recorded its `before-` frame only, so the VDM then sees the scene from before that motion).
Each turn records whether its replay reached the previous turn's last frame unchanged (`replay_matches`; None when
no turn before it moved and it did not either: nothing to compare): a perception or planning service that is not
deterministic makes a replay differ from the run the model saw.

The score is the engine's judge (utils/benchmark/judge.py), which runs the final program (`fix_code`: the library
and the executed blocks) once more on the row's seed (`eval_seeds`); the model never sees it. `output` is the
actor's own last run's success.

Every model call is one Direct call (Layer 1); the loop is this file's. The engine runs on the host's GPU and every
program in its sandbox (sim.py `confine`), so the configs run this actor in the run's process
(environment.runner: host).
"""
from __future__ import annotations

import __future__
import ast
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

from hermit.agent.acting import Agent
from hermit.common import RunOutput

from hermit.agent.evolver.methods.cap_agent0 import prompts as P
from hermit.agent.evolver.methods.cap_agent0.upstream.launch_utils import (_build_multi_turn_decision_prompt,
                                                                          _extract_code, _parse_multi_turn_decision)
from hermit.agent.evolver.methods.cap_agent0.upstream.trial import _annotate_code_blocks

DEFAULT_MODEL = "fireworks/accounts/fireworks/models/glm-5p3-flash"
API_SECTIONS_END = "## Host-only adapter and provider interfaces"   # what a generated program never sees
UNAVAILABLE = "acting model unavailable"
_UNSERVED = re.compile(r"chat/completions (?:HTTP (?:408|409|429|5\d\d)|failed)")
# What a task row may set over agent.params: the paper's collection rows run the single-turn tier
ROW_KEYS = ("multi_turn", "vdm", "ensemble")
ENSEMBLES = ("none", "single", "multi")
MULTITURN_LIMIT = 10                                        # capx/envs/trial.py MULTITURN_LIMIT
SINGLE_TEMPERATURES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]   # query_single_model_ensemble
MULTI_MODELS = [{"model": None, "temperatures": [0.1, 0.5, 0.9]}]     # ENSEMBLE_CONFIGS's shape at acac62f
DECISION_PROMPTS = ("upstream", "initial")
# The engine's termination reasons of an episode that is over (cap-harness run.py); any other ends with the program
TERMINAL = ("task_succeeded", "environment_terminated", "environment_truncated", "step_limit")
INFRA = (None, "harness_error", "user_interrupt")
PROBE = ('context = get_task_context()\n'
         'result = {"language": context.language, "task_name": context.task_name}\n'
         'open_gripper()\n')
_WRAP = ('print("<<<cap-agent0 block {i}>>>")\n'
         'try:\n'
         '    pass\n'
         'except Exception as cap_agent0_error:\n'
         '    print("<<<cap-agent0 error {i}>>>" + f"{{cap_agent0_error!r}}" + "<<<cap-agent0 message>>>" + '
         'str(cap_agent0_error) + "<<<cap-agent0 end>>>")\n')


_ENGINE_LOAD = threading.Lock()


TEMPLATE_CHECK = Path(__file__).resolve().parents[4] / "adapter" / "templates" / "cap_agent0" / ".hermit" / "check.py"


def template_check():
    """The cap-agent0 template's own check (.hermit/check.py), loaded from the package."""
    spec = importlib.util.spec_from_file_location("_cap_agent0_template_check", TEMPLATE_CHECK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def program_reference(reference: str) -> str:
    """Keep the API contract and generic examples, excluding ASPIRE's held-out gripper measurement."""
    public, heading, _ = reference.partition(API_SECTIONS_END)
    if not heading:
        raise RuntimeError(f"the engine's api-reference.md has no '{API_SECTIONS_END}' heading to cut at")
    public = re.sub(r"(?m)^Measured on `libero_10_swap/task_7`:.*(?:\n[^\n]+)*\n?", "", public)
    if re.search(r"libero_\w+/(?:task_)?\d+", public):
        raise RuntimeError("the engine's api-reference.md contains task-specific details")
    return public.strip()


def compile_error(source: str) -> str | None:
    """`SyntaxError: ...` when the engine's compile refuses `source` (ASPIRE runtime.py compiles a program, after its
    validator, with its own `from __future__ import annotations`), or None."""
    try:
        compile(source, "<generated-program>", "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True)
    except SyntaxError as exc:
        return f"SyntaxError: {exc}"
    return None


def engine_module(path: Path):
    """The engine's sim.py (agent.params.engine), loaded from its own folder once. Concurrent trials wait for the one
    that loads it (a module seen in sys.modules while it still runs has no Engine yet), and a load that fails leaves
    nothing behind for the next trial to take as loaded."""
    path = Path(path).resolve()
    name = f"_cap_sim_{abs(hash(str(path)))}"
    with _ENGINE_LOAD:
        if name not in sys.modules:
            if str(path.parent) not in sys.path:
                sys.path.insert(0, str(path.parent))
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module            # as an import does: the module may look itself up while it runs
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(name, None)
                raise
        return sys.modules[name]


def wrap(i: int, block: str) -> str:
    """Block i of a turn's program: its code inside a `try`, between the markers that split the run's stdout into
    each block's stdout and its exception. The code is printed again from its syntax tree (the same program: a
    string's lines are never indented again), without its comments; the trial's `code` keeps the block as written."""
    tree = ast.parse(_WRAP.format(i=i))
    tree.body[1].body = ast.parse(block).body or [ast.Pass()]
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n"


def program(library: str, blocks: list[str | None]) -> str:
    """The library, then each block wrapped; a refused block (None) keeps only its marker."""
    parts = [library.rstrip() + "\n"] if library.strip() else []
    for i, block in enumerate(blocks):
        parts.append(wrap(i, block) if block is not None else f'print("<<<cap-agent0 block {i}>>>")\n')
    return "\n".join(parts)


def block_output(stdout: str, i: int) -> tuple[str, str]:
    """Block i's stdout, and its exception as a traceback's last line names it ("" when the block ended normally)."""
    start = f"<<<cap-agent0 block {i}>>>\n"
    at = stdout.find(start)
    if at < 0:
        return "", ""
    rest = stdout[at + len(start):]
    following = rest.find(f"<<<cap-agent0 block {i + 1}>>>\n")
    if following >= 0:
        rest = rest[:following]
    mark = f"<<<cap-agent0 error {i}>>>"
    if mark not in rest:
        return rest, ""
    text, _, tail = rest.partition(mark)
    shown, _, tail = tail.partition("<<<cap-agent0 message>>>")
    message = tail.partition("<<<cap-agent0 end>>>")[0]
    name = re.match(r"([A-Za-z_][\w.]*)\(", shown)
    if not name:
        return text, shown
    return text, f"{name.group(1)}: {message}" if message else name.group(1)


def frames_of(run_dir, camera: str = "agentview") -> list[Path]:
    """A run's keyframes of `camera`, in the order the engine recorded them."""
    root = Path(run_dir) / "media" / "keyframes" if run_dir else None
    if root is None or not root.is_dir():
        return []
    return [p / f"{camera}.png" for p in sorted(root.iterdir()) if (p / f"{camera}.png").is_file()]


def _digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CapAgent0Actor(Agent):
    """`agent.name: hermit.agent.evolver.methods.cap_agent0.actor:CapAgent0Actor`

    params: engine (the engine's sim.py, relative to the config), aspire_root (an ASPIRE checkout with the
    benchmark's venv; default ASPIRE_ROOT), sim_env (the simulator's environment; default ASPIRE_SIM_ENV, the
    launcher's), model, effort, max_tokens, temperature, multi_turn, multiturn_limit, vdm, vdm_model, vdm_effort,
    ensemble (none | single | multi), ensemble_temperatures (single), ensemble_models (multi: [{model, temperatures}],
    a null model being the acting model), synthesis_model (multi; null: the acting model), synthesis_temperature,
    decision_prompt (upstream | initial), max_steps, run_timeout_s, unserved_retries, stdout_chars, keep_runs,
    keep_images (default true), scratch, logs. A task row's multi_turn, vdm and ensemble win over these.
    """
    supports = ("context", "context_tool")    # the skill library, through the adapter's context tool

    def __init__(self, params=None, base=None):
        super().__init__(params, base)
        self._lock = threading.Lock()
        self._agents: dict[str, object] = {}

    # --- the models ---------------------------------------------------------------------------------------------
    def model_name(self, model=None) -> str:
        model = model or self.params.get("model") or DEFAULT_MODEL
        return str(model.get("model") if isinstance(model, dict) else model)

    def direct(self, model=None, effort=None):
        """The Direct agent of `model` (the acting model when None), one per model, with `effort` in its request."""
        model = model or self.params.get("model") or DEFAULT_MODEL
        effort = effort or self.params.get("effort") or "medium"
        key = json.dumps([model, effort], sort_keys=True, default=str)
        with self._lock:
            if key not in self._agents:
                from hermit.agent.model.backends import registry, resolve
                from hermit.agent.model.direct import Direct
                from hermit.agent.model.llm import ChatClient
                # a spec as given (its timeout, its request fields), the effort added to its extra_body
                base = dict(model) if isinstance(model, dict) else resolve(model, registry()).spec()
                extra = dict(base.get("extra_body") or {})
                extra["reasoning_effort"] = effort
                spec = {**base, "extra_body": extra}
                self._agents[key] = Direct({"max_tokens": int(self.params.get("max_tokens", 20480))},
                                           ChatClient.from_spec(spec, max_retries=4, retry_wait=4.0,
                                                                retry_wait_max=60.0))
            return self._agents[key]

    def ask(self, trial: "_Trial", agent, messages: list[dict], stage: str, temperature: float) -> dict:
        """One model call ({content, reasoning}, as cap-x's query_model returns it). A request the endpoint did not
        serve (after the client's own retries) is tried again after a pause, `unserved_retries` times, before it
        fails: one outage must not cost a trial. cap-x's client retries without end."""
        retries = int(self.params.get("unserved_retries", 3))
        for attempt in range(retries + 1):
            try:
                result = agent.configured(temperature=temperature).run(messages)
                break
            except RuntimeError as exc:
                if not _UNSERVED.match(str(exc)):
                    raise
                if attempt == retries:
                    raise RuntimeError(f"{UNAVAILABLE}: {exc}") from None
                time.sleep(60.0 * (attempt + 1))
        trial.account(result.usage, stage, result.reply, result.reasoning, result.finish_reason)
        return {"content": result.reply or "", "reasoning": result.reasoning}

    # --- one task -----------------------------------------------------------------------------------------------
    def settings(self, task: dict) -> dict:
        """agent.params with the row's own settings over them, checked."""
        p = {**self.params, **{k: task[k] for k in ROW_KEYS if k in task}}
        if str(p.get("ensemble", "single")) not in ENSEMBLES:
            raise ValueError(f"ensemble is one of {', '.join(ENSEMBLES)}, not {p.get('ensemble')!r}")
        if str(p.get("decision_prompt", "upstream")) not in DECISION_PROMPTS:
            raise ValueError(f"decision_prompt is one of {', '.join(DECISION_PROMPTS)}")
        return p

    def run(self, task: dict, adapter: Path | None) -> RunOutput:
        started = time.time()
        p = self.settings(task)
        root = p.get("aspire_root") or os.environ.get("ASPIRE_ROOT")
        if not root:
            raise ValueError("agent.params.aspire_root (or ASPIRE_ROOT): an ASPIRE checkout")
        if not p.get("engine"):
            raise ValueError("agent.params.engine: the engine's sim.py (e.g. ../../cap_harness/utils/agent/sim.py)")
        sim = engine_module(self.path(os.path.expandvars(str(p["engine"]))))
        env = p.get("sim_env")
        if env is None:                       # the launcher's, as the judge reads it
            env = os.environ.get("ASPIRE_SIM_ENV") or "{}"
        env = json.loads(env) if isinstance(env, str) else dict(env)
        engine = sim.Engine(self.path(os.path.expandvars(str(root))), env=env, workers=1,
                            max_steps=p.get("max_steps", 8000), timeout_s=float(p.get("run_timeout_s", 3600)),
                            benchmark=task.get("benchmark") or "libero-pro")
        seeds = sim.seeds_of(task.get("seed") if task.get("seed") is not None else task.get("eval_seeds"))
        if len(seeds) != 1:
            raise ValueError(f"{task['id']}: a CaP-Agent0 row is one trial: one seed (`seed`), not {seeds}")
        stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{time.time_ns() % 10**6:06d}"
        log = self.log_dir() / f"{task['id']}-{stamp}"
        scratch = self.path(p.get("scratch") or (self.log_dir() / "scratch")) / f"{task['id']}-{stamp}"
        trial = _Trial(self, sim, engine, task, seeds[0], log, scratch, p)
        try:
            trial.library = self.library(adapter, task)
            trial.run()
        except Exception as exc:              # a failed trial (an outage past the retries): what it spent still counts
            trial.save(error=f"{type(exc).__name__}: {exc}")
            trial.clean()
            from hermit.agent.base.interface import login_failure
            if login_failure(exc) is not None:    # a lost sign-in stops the run (run_one), not this one task
                raise
            return RunOutput(output=None, log=log, wall_s=time.time() - started, **trial.spent(),
                             messages=trial.transcript_messages(),
                             extra={"session_failed": f"{type(exc).__name__}: {exc}"[:600], "usage": trial.totals,
                                    "trial": trial.summary()})
        trial.save()
        trial.clean()
        # the facts the engine's judge reads (judge.py): the program it runs on the row's seed, the steps it may take
        facts = {"role": "trial", "suite": task["suite"], "fix_code": trial.program,
                 "max_steps": p.get("max_steps", 8000), "unseen": None, "findings": None}
        return RunOutput(output=1.0 if trial.success else 0.0, log=log, wall_s=time.time() - started, **trial.spent(),
                         messages=trial.transcript_messages(),
                         extra={"task": facts, "trial": trial.summary(), "usage": trial.totals})

    def library(self, adapter: Path | None, task: dict) -> dict:
        """The skill library as the adapter's context tool renders it: {text (the functions' documentation), source
        (their code)}; empty without an adapter or a library."""
        session = self.session(adapter)
        if session is None:
            return {"text": "", "source": "", "functions": []}
        try:
            text = session.context(query=task.get("suite") or "", task=task).strip()
            result = session.last_context or {}
        finally:
            session.close()
        source = result.get("source") if isinstance(result.get("source"), str) else ""
        return {"text": text if source.strip() else "", "source": source,
                "functions": list(result.get("functions") or [])}


class _Trial:
    """One trial: its blocks, its turns, its images, the transcript, the log directory."""

    def __init__(self, actor: CapAgent0Actor, sim, engine, task: dict, seed: int, log: Path, scratch: Path,
                 params: dict):
        self.actor, self.sim, self.engine, self.task, self.seed = actor, sim, engine, task, int(seed)
        self.log, self.scratch, self.params = log, scratch, params
        self.suite, self.task_id = task["suite"], int(task.get("task_id", 0))
        self.library = {"text": "", "source": "", "functions": []}
        self.language = ""
        self.blocks: list[str] = []
        self.metadata: list[dict] = []
        self.refused: dict[int, str | None] = {}
        self.turns: list[dict] = []
        self.images: list[Path] = []             # cap-x's visual_feedback_base64_history: the initial frame first
        self.initial: Path | None = None
        self.descriptions: list[str] = []
        self.executed = 0
        self.regenerations = self.finishes = 0
        self.program = ""
        self.success = False
        self.ended = ""
        # what a turn's replay must reach: the keyframe count and the last frame's digest of the latest run that moved
        # (a turn's; before any, the probe's reset frame, which a turn's first frame repeats)
        self._frames: tuple[int, str, bool] | None = None
        self.transcript: list[dict] = []
        self.candidates: list[dict] = []
        self.totals = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "cut_off": 0,
                       "unpriced": 0}
        self._lock = threading.Lock()
        for d in ("programs", "images"):
            (log / d).mkdir(parents=True, exist_ok=True)
        self.scratch.mkdir(parents=True, exist_ok=True)

    # --- bookkeeping --------------------------------------------------------------------------------------------
    def account(self, usage, stage, reply, reasoning, finish_reason):
        with self._lock:
            for u in usage or []:
                self.totals["calls"] += 1
                self.totals["input_tokens"] += u.input_tokens
                self.totals["output_tokens"] += u.output_tokens
                if u.cost_usd is None:                      # an unpriced call: the trial's cost is unknown
                    self.totals["unpriced"] += 1
                else:
                    self.totals["cost_usd"] += u.cost_usd
            self.totals["cut_off"] += finish_reason == "length"
            self.transcript.append({"stage": stage, "reply": reply, "reasoning_chars": len(reasoning or ""),
                                    "finish_reason": finish_reason})

    def spent(self) -> dict:
        """The trial's cost (None when a call was unpriced) and tokens, as RunOutput takes them."""
        return {"cost_usd": None if self.totals["unpriced"] else self.totals["cost_usd"],
                "tokens": (self.totals["input_tokens"] + self.totals["output_tokens"]) or None}

    def transcript_messages(self) -> list[dict]:
        """The replies the trial acted on (a synthesis's, not each candidate's), in order."""
        return [{"role": "assistant", "content": f"[{t['stage']}]\n{t['reply']}"} for t in self.transcript
                if "/candidate" not in t["stage"]]

    @property
    def code(self) -> str:
        """The trial's code as cap-x's summary holds it (`_annotate_code_blocks`): every generated block."""
        return _annotate_code_blocks(self.blocks, self.metadata)

    def summary(self) -> dict:
        return {"seed": self.seed, "model": self.actor.model_name(), "language": self.language,
                "success": self.success, "ended": self.ended,
                "executed_blocks": self.executed, "blocks": len(self.blocks), "regenerations": self.regenerations,
                "finishes": self.finishes, "code": self.code, "library_functions": self.library["functions"],
                "turns": [{k: v for k, v in t.items() if k not in ("stdout", "stderr")} for t in self.turns],
                "replay_mismatches": sum(1 for t in self.turns if t.get("replay_matches") is False)}

    def save(self, error: str | None = None):
        record = {**self.summary(), "error": error, "descriptions": self.descriptions,
                  "turns": self.turns, "candidates": self.candidates}
        (self.log / "trial.json").write_text(json.dumps(record, indent=1, default=str))
        (self.log / "transcript.jsonl").write_text("".join(json.dumps(t) + "\n" for t in self.transcript))
        (self.log / "code.py").write_text(self.code + "\n")

    def clean(self):
        """The trial's simulator runs, unless keep_runs (their keyframes are tens of megabytes a run); and the frames
        it kept for the VDM (images/: up to twelve), with keep_images false."""
        if not self.params.get("keep_runs"):
            shutil.rmtree(self.scratch, ignore_errors=True)
        if not self.params.get("keep_images", True):
            shutil.rmtree(self.log / "images", ignore_errors=True)

    # --- the engine ---------------------------------------------------------------------------------------------
    def run_program(self, name: str, source: str) -> dict:
        path = self.log / "programs" / f"{name}.py"
        path.write_text(source)
        record = self.engine.run(path, suite=self.suite, seeds=[self.seed], out=self.scratch / name,
                                 task_id=self.task_id)[0]
        if record.get("termination_reason") in INFRA or not record.get("run_dir"):
            raise RuntimeError(f"the engine ran no episode for {name} on seed {self.seed}: "
                               f"{str(record.get('error'))[-800:]}")
        return record

    def keep(self, png: Path, name: str) -> Path:
        kept = self.log / "images" / f"{name}.png"
        shutil.copyfile(png, kept)
        return kept

    def probe(self):
        """The task's language and the reset frame (cap-x: `handle.task_language`, `env.render()` after reset)."""
        record = self.run_program("probe", PROBE)
        result = self.sim.program_result(record["run_dir"]).get("result") or {}
        self.language = str(result.get("language") or "").strip() if isinstance(result, dict) else ""
        if not self.language:
            raise RuntimeError(f"the probe read no task language on seed {self.seed}: {record.get('error')}")
        frames = frames_of(record["run_dir"])
        if frames:
            self.initial = self.keep(frames[0], "initial")
            self._frames = (1, _digest(frames[0]), False)   # a turn's first frame is the same reset, before any motion
        self.images = [self.initial] if self.initial else []
        self.prune(record["run_dir"])

    def prune(self, run_dir):
        if not self.params.get("keep_runs"):
            shutil.rmtree(Path(run_dir) / "media", ignore_errors=True)

    def refusal(self, k: int) -> str | None:
        """Why the engine refuses block k on its own (cached), or None: it must compile as the engine compiles a
        program (with `from __future__ import annotations`, which ASPIRE's runtime.py passes on to it; a `return`,
        `break` or `yield` outside a function or a loop parses but compiles nowhere, and the engine would refuse the
        whole program for it), then pass the engine's validator."""
        if k not in self.refused:
            why = compile_error(self.blocks[k])
            if why:                               # as the engine reports it
                self.refused[k] = f"program rejected: {why}"
                return self.refused[k]
            path = self.scratch / "blocks" / f"block{k:02d}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.blocks[k])
            why = self.engine.validate(path)
            self.refused[k] = f"program rejected: {why}" if why else None
        return self.refused[k]

    def execute(self, n: int) -> dict:
        """Turn n-1: the library and blocks 0..n-1 from the reset; the newest block's stdout and stderr."""
        k = n - 1
        while True:
            kept = [b if self.refusal(i) is None else None for i, b in enumerate(self.blocks[:n])]
            source = program(self.library["source"], kept)
            record = self.run_program(f"turn{k:02d}", source)
            result = self.sim.program_result(record["run_dir"])
            error = result.get("error")
            if result.get("ok") or "program rejected" not in json.dumps(error, default=str):
                break
            # The engine refused the program its validator passed (its check could not run in time): the newest
            # block is the one it had not run before; without it, the program is the one the turn before ran
            if self.refused.get(k) is not None:
                raise RuntimeError(f"the engine refused turn {k}'s program: {error}")
            self.refused[k] = str(error.get("message") if isinstance(error, dict) and error.get("message") else error)
        stdout, error = block_output(result.get("stdout") or "", k)
        limit = int(self.params.get("stdout_chars", 20000))
        frames = frames_of(record["run_dir"])
        matches = None                            # nothing to compare: no turn before it moved, nor this one
        if self._frames is not None:
            count, digest, by_turn = self._frames
            if len(frames) >= count:
                matches = _digest(frames[count - 1]) == digest
            elif by_turn:                         # the replay recorded fewer frames than the run the model saw
                matches = False
        if frames:
            self._frames = (len(frames), _digest(frames[-1]), True)
        image = self.keep(frames[-1], f"turn{k:02d}") if frames else self.initial   # nothing moved: the reset
        turn = {"turn": k, "blocks": n, "stdout": stdout[-limit:], "stderr": (self.refusal(k) or error)[-limit:],
                "task_success": bool(record.get("task_success")), "program_ok": record.get("program_ok"),
                "termination_reason": record.get("termination_reason"),
                "steps_executed": record.get("steps_executed"), "image": str(image) if image else None,
                "replay_matches": matches}
        self.turns.append(turn)
        self.program, self.success, self.ended = source, turn["task_success"], str(turn["termination_reason"])
        self.prune(record["run_dir"])
        return turn

    # --- the models ---------------------------------------------------------------------------------------------
    def vdm(self) -> tuple[object, float]:
        p = self.params
        return self.actor.direct(p.get("vdm_model"), p.get("vdm_effort")), float(p.get("temperature", 1.0))

    def describe(self, task_description: str) -> str:
        agent, temperature = self.vdm()
        url = self.sim.image_part(self.initial)["image_url"]["url"]
        reply = self.actor.ask(self, agent, P.describe_messages(task_description, url), "vdm/initial", temperature)
        self.descriptions.append(reply["content"])
        return reply["content"]

    def difference(self, task_description: str, stage: str) -> str:
        agent, temperature = self.vdm()
        urls = [self.sim.image_part(png)["image_url"]["url"] for png in self.images[-2:]]
        reply = self.actor.ask(self, agent, P.difference_messages(task_description, *urls), stage, temperature)
        self.descriptions.append(reply["content"])
        return reply["content"]

    def generate(self, prompt: list[dict], *, is_multiturn: bool, stage: str) -> dict:
        """One request, or the parallel ensemble and its synthesis (cap-x query_single_model_ensemble,
        query_model_ensemble): the candidates in parallel, the failed ones left out, a synthesis at the synthesis
        temperature; every candidate failing fails the trial, as upstream raises."""
        p = self.params
        mode = str(p.get("ensemble", "single"))
        if mode == "none":
            return self.actor.ask(self, self.actor.direct(), prompt, stage, float(p.get("temperature", 1.0)))
        if mode == "single":
            pairs = [(None, float(t)) for t in (p.get("ensemble_temperatures") or SINGLE_TEMPERATURES)]
        else:
            pairs = [(m.get("model"), float(t)) for m in (p.get("ensemble_models") or MULTI_MODELS)
                     for t in m.get("temperatures") or []]
        if not pairs:
            raise ValueError("the ensemble has no candidates: ensemble_temperatures or ensemble_models is empty")

        def candidate(i: int) -> dict:
            model, temperature = pairs[i]
            try:
                reply = self.actor.ask(self, self.actor.direct(model), prompt, f"{stage}/candidate{i}", temperature)
                return {"model": self.actor.model_name(model), "temp": temperature, "content": reply["content"],
                        "ok": True}
            except Exception as exc:
                from hermit.agent.base.interface import login_failure
                if login_failure(exc) is not None:
                    raise
                return {"model": self.actor.model_name(model), "temp": temperature, "content": str(exc), "ok": False}

        with ThreadPoolExecutor(max_workers=len(pairs)) as pool:
            responses = list(pool.map(candidate, range(len(pairs))))
        self.candidates.append({"stage": stage, "responses": responses})
        successful = [r for r in responses if r["ok"]]
        if not successful:
            raise RuntimeError(f"All ensemble queries failed ({stage}): {responses[0]['content'][:300]}")
        synthesis = P.synthesis_messages(successful, prompt, is_multiturn=is_multiturn, single_model=mode == "single")
        model = None if mode == "single" else p.get("synthesis_model")
        return self.actor.ask(self, self.actor.direct(model), synthesis, f"{stage}/synthesis",
                              float(p.get("synthesis_temperature", 0.2)))

    # --- the trial (capx/envs/trial.py _run_single_trial) --------------------------------------------------------
    def run(self):
        p = self.params
        multi_turn = bool(p.get("multi_turn", True))
        vdm = bool(p.get("vdm", True))
        limit = int(p.get("multiturn_limit", MULTITURN_LIMIT))
        if self.library["source"].strip():        # checked by the template; refused here too, never run at all
            path = self.scratch / "skill_library.py"
            path.write_text(self.library["source"])
            why = self.engine.validate(path) or compile_error(self.library["source"])
            if not why:
                why = next(iter(template_check().library_problems(self.library["source"])), None)
            if why:
                raise RuntimeError(f"the engine refuses the skill library: {why}")
        reference = self.sim.workspace_docs(self.engine.root, self.engine.benchmark)["api-reference.md"]
        docs = [program_reference(reference)]
        self.probe()
        if vdm and self.initial is None:
            raise RuntimeError(f"the probe recorded no frame on seed {self.seed}: the VDM has no initial image")
        if self.library["text"].strip():
            docs.append(self.library["text"].strip())
        apis = P.APIS + "\n".join(f"\n{d}" for d in docs)
        # the first user text, the goal filled (cap-x _patch_libero_goal formats the whole text; the goal is filled
        # in the task prompt alone here, the engine's API reference holding braces)
        prompt = P.TASK_PROMPT if multi_turn else P.SINGLE_TURN_TASK_PROMPT
        task_description = prompt.format(libero_environment_goal=self.language) + apis
        first = task_description
        if vdm:
            first += "\n\n" + P.INITIAL_FEEDBACK.format(description=self.describe(task_description))
        initial = [{"role": "system", "content": P.SYSTEM_PROMPT},
                   {"role": "user", "content": [{"type": "text", "text": first}]}]
        # The decision requests start from the environment's own prompt (cap-x: `obs` after env.step carries the
        # environment's full_prompt, with the goal unformatted and no initial description); `initial`: from the
        # first request instead
        if p.get("decision_prompt", "upstream") == "initial":
            base = initial
        else:
            base = [{"role": "system", "content": P.SYSTEM_PROMPT},
                    {"role": "user", "content": [{"type": "text", "text": prompt + apis}]}]
        (self.log / "prompt.json").write_text(json.dumps({"initial": first, "decision_base": base[-1]["content"][0]
                                                          ["text"]}, indent=1))
        reply = self.generate(initial, is_multiturn=False, stage="initial")
        self.blocks = list(_extract_code(reply["content"]))
        self.metadata = [{"generation": 0, "regenerated": False}] * len(self.blocks)
        idx = 0
        while idx < len(self.blocks) and idx <= limit:
            idx += 1
            turn = self.execute(idx)
            self.executed = idx
            if not multi_turn:
                break
            if turn["termination_reason"] in TERMINAL:
                turn["decision"] = "episode over"
                break
            if turn["image"]:
                self.images.append(Path(turn["image"]))
            feedback = self.difference(task_description, f"vdm/turn{idx - 1:02d}") \
                if vdm and len(self.images) >= 2 else None
            complete = P.MULTI_TURN_PROMPT.format(executed_code="\n".join(self.blocks[:idx]),
                                                  console_stdout=turn["stdout"], console_stderr=turn["stderr"])
            prompt = _build_multi_turn_decision_prompt({"full_prompt": base}, complete, None, feedback)
            reply = self.generate(prompt, is_multiturn=True, stage=f"turn{idx - 1:02d}")
            decision, new_code = _parse_multi_turn_decision(reply["content"])
            turn["decision"] = decision
            if decision == "regenerate":
                new_blocks = _extract_code(new_code)
                del self.blocks[idx:]
                del self.metadata[idx:]
                self.blocks.extend(new_blocks)
                self.metadata.extend([{"generation": self.regenerations + 1, "regenerated": True,
                                       "regenerated_at_idx": idx}] * len(new_blocks))
                self.regenerations += 1
            else:
                self.finishes += 1
                break
