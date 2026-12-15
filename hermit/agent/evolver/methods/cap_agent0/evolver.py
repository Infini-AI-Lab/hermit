"""CaP-Agent0's automatic skill-library synthesis (CaP-X, arXiv:2603.22435, §4.1, "Auto-Synthesized and Persistent
Skill Libraries"; capgym/cap-x scripts/skill_library_compilation/ at acac62f) as an Evolver, in two settings:

- `paper`: the paper's single synthesis pass. The rollouts are the collection (the configs' collection rows run the
  single-turn, low-level tier on the engine's API reference, which has no usage examples: the paper says it pools
  the S3 rollouts, whose documentation has them, and cap-x's compile and its shipped library take the S3 and S4
  experiments, `_reduced_api` and `_reduced_api_exampleless`); every step adds its successful trials to the pool,
  and the last step of the epoch synthesizes the library once from all of them. The configs run one epoch.
- `continual` (ours): CaP-Agent0 acts on the training tasks with the library as it stands, and after every step the
  library is synthesized again from every successful trial so far ("the process is inherently iterative. As
  additional successful executions are accumulated, the agent can continue to update its skill library over
  time"), then scored on the validation tasks (run_agent); finalize keeps the library that scored best there.

One synthesis, as cap-x's compile runs it (upstream/, verbatim but where named):

1. each experiment's functions.txt from its successful trials (parse_outputs.py `compile_successful_functions`:
   the top-level `def`s the regular expression finds in each trial's code); an experiment is the acting model on one
   task, as cap-x's outputs/<model>/<experiment>/;
2. the functions read back and pooled by name across experiments (compile_skill_library.py `parse_functions_file`,
   the loop of `collect_all_functions`), filtered (`filter_functions`: at least `min_occurrences` trials, three lines,
   no task-specific name; `EXCLUDED_FUNCTION_NAMES` at parsing) and listed most frequent first
   (`format_functions_for_prompt`);
3. `SKILL_LIBRARY_PROMPT` with that list, and after it the engine's program rules (prompts.ENGINE_RULES: ours), to the
   run's model (ctx.agent; cap-x calls Gemini-3.1-Pro once);
4. ours, where the released code stops at the curated text (the paper calls the pipeline automated; the step from
   that text to the nine-function API module is not in the code): every top-level function of the reply's Python
   blocks (```python, ```py or bare), the first of each name, as written (its decorators too), kept if the template's
   check accepts it in the library (a function that names one left out goes too), in the reply's order, and within
   the library's size cap; and with `params.engine` named, if the engine's own validator on its benchmark's Python
   takes the library (ASPIRE's venv may be an older Python than Hermit's); the library is written whole, so a
   function the new reply leaves out is gone.

A synthesis with nothing to curate (no function in `min_occurrences` successful trials) leaves the library as it is,
as cap-x's compile stops there. A curation is tried once more when its call fails, its reply was cut off (the
endpoint's `finish_reason` is `length`, or its last block is not closed) or none of its functions is kept; a second
failure fails the step, and the library stays as it was.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import textwrap

from hermit.agent.evolver.base import Evolver, FinalResult, StepContext, StepResult, ask
from hermit.trainer.budget import BudgetExceeded

from hermit.agent.evolver.methods.cap_agent0 import prompts as P
from hermit.agent.evolver.methods.cap_agent0.actor import engine_module, template_check
from hermit.agent.evolver.methods.cap_agent0.upstream.compile_skill_library import (
    SKILL_LIBRARY_PROMPT, AggregatedFunction, filter_functions, format_functions_for_prompt, parse_functions_file)
from hermit.agent.evolver.methods.cap_agent0.upstream.parse_outputs import compile_successful_functions

LIBRARY = "skill_library.py"
STATE = "cap_agent0.json"
SETTINGS = ("paper", "continual")
SELECTS = ("validation", "last")
ATTEMPTS = 2
PYTHON_FENCES = ("python", "py", "python3", "")          # a block's info string: Python, or none given
HEADER = ('"""CaP-Agent0\'s skill library: the functions the coding agent\'s programs may call, synthesized from the '
          'functions that\nrecur in successful programs ({how})."""\n')


@dataclass
class TrialData:
    """What compile_successful_functions reads of a trial (capx/utils/eval_utils.py TrialData)."""
    task_completed: bool
    summary_txt: Path


def fenced_blocks(text: str) -> tuple[list[tuple[str, str]], bool]:
    """(info string, body) of each fenced block, read line by line as Markdown reads them: a fence indented (a block
    inside a list item) takes as much indentation off each of its lines (CommonMark), and what all of them still share
    goes too; and whether the last one is left open (a reply cut off)."""
    blocks, info, lines, indent = [], None, [], 0
    for line in (text or "").splitlines():
        mark = line.strip()
        if info is None:
            if mark.startswith("```"):
                words = mark[3:].strip().split()
                info, lines = (words[0].lower() if words else ""), []
                indent = len(line) - len(line.lstrip(" "))
        elif mark == "```":
            blocks.append((info, textwrap.dedent("\n".join(lines))))
            info = None
        else:
            lines.append(line[min(indent, len(line) - len(line.lstrip(" "))):])
    return blocks, info is not None


def reply_functions(reply: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(name, source) of every top-level function in the reply's Python blocks (```python, ```py or bare), the first
    of each name, in order; and why blocks were skipped (one that does not parse, a last one left open)."""
    out, seen, skipped = [], set(), []
    blocks, unclosed = fenced_blocks(reply)
    for i, (info, block) in enumerate(blocks):
        if info not in PYTHON_FENCES:
            continue
        try:
            tree = ast.parse(block)
        except SyntaxError as exc:
            skipped.append(f"block {i + 1} does not parse: {exc.msg} (line {exc.lineno})")
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name not in seen:
                seen.add(node.name)            # its decorators too (the segment starts at `def`): the check sees them
                decorators = "".join(f"@{ast.get_source_segment(block, d)}\n" for d in node.decorator_list)
                out.append((node.name, decorators + ast.get_source_segment(block, node)))
    if unclosed:
        skipped.append(f"block {len(blocks) + 1} is not closed: the reply was cut off")
    return out, skipped


def assemble(functions: list[tuple[str, str]], how: str, refuse=None) -> tuple[str, dict[str, list[str]]]:
    """The library of the functions the template's check accepts together, and why each other one was left out:
    each round drops the failing ones, until the rest pass with only each other; a library past the size cap loses
    its last function (the reply's order), and the rest are checked again (a function that called it goes too).
    `refuse` (`engine_check`: the engine's own validator, on its benchmark's Python) is asked about a library that
    passes; when it refuses it, the functions it refuses on their own go, and the rest are checked again."""
    check = template_check()
    kept = list(functions)
    dropped: dict[str, list[str]] = {}
    uses_math = any(re.search(r"\bmath\.", src) for _, src in kept)      # the library imports it then
    while True:
        names = {n for n, _ in kept} | ({"math"} if uses_math else set())
        failing = {}
        for name, src in kept:
            problems = check.function_problems(ast.parse(src).body[0], src, names)
            if problems:
                failing[name] = problems
        if not failing:
            body = "\n\n\n".join(src.rstrip() for _, src in kept)
            text = HEADER.format(how=how) + ("\nimport math\n" if uses_math else "") + \
                ("\n\n" + body + "\n" if kept else "")
            if kept and len(text.encode()) > check.LIBRARY_MAX:
                failing = {kept[-1][0]: [f"the library would pass {check.LIBRARY_MAX} bytes"]}
            elif kept and refuse is not None and (whole := refuse(text)):
                failing = {n: [f"the engine's validator refuses it: {why}"] for n, s in kept if (why := refuse(s))}
                if not failing:                    # refused only together: none of them is sure to run
                    failing = {n: [f"the engine's validator refuses the library: {whole}"] for n, _ in kept}
            else:
                return text, dropped
        dropped.update(failing)
        kept = [(n, s) for n, s in kept if n not in failing]


def engine_check(ctx):
    """The engine's own validator on a library's text (sim.Engine.validate: ASPIRE's, on its benchmark's Python, in
    the engine's sandbox), or None when `params.engine` names no engine. The template's check runs on Hermit's Python,
    and ASPIRE's venv may be Python 3.10 or 3.11, whose parser refuses what 3.12's takes (an f-string that reuses its
    quote or holds a backslash, `a[*b]`): every program would then be refused, the library first."""
    p = ctx.params
    if not p.get("engine"):
        return None
    root = p.get("aspire_root") or os.environ.get("ASPIRE_ROOT")
    if not root:
        raise ValueError("evolver.params.aspire_root (or ASPIRE_ROOT): the engine's ASPIRE checkout")
    base = Path(ctx.base) if ctx.base else Path.cwd()
    sim = engine_module(base / os.path.expandvars(str(p["engine"])))
    engine = sim.Engine(base / os.path.expandvars(str(root)), env=json.loads(os.environ.get("ASPIRE_SIM_ENV") or "{}"),
                        workers=1, benchmark=p.get("benchmark") or "libero-pro")
    folder = ctx.workspace.scratch / "engine-check"
    folder.mkdir(parents=True, exist_ok=True)

    def refuse(text: str) -> str | None:
        path = folder / f"{hashlib.sha256(text.encode()).hexdigest()[:16]}.py"
        path.write_text(text)
        return engine.validate(path)
    return refuse


class CapAgent0Evolver(Evolver):
    @staticmethod
    def _problem(ctx) -> str | None:
        """Why the run cannot step: no model, an unknown setting or select, or selection by validation without
        validation tasks."""
        p = ctx.params
        if ctx.agent is None:
            return "cap_agent0 curates with the run's model: set `llm` in run.yaml"
        if p.get("setting", "continual") not in SETTINGS:
            return f"setting is one of {', '.join(SETTINGS)}, not {p.get('setting')!r}"
        if p.get("select", "validation") not in SELECTS:
            return f"select is one of {', '.join(SELECTS)}, not {p.get('select')!r}"
        if p.get("setting", "continual") == "continual" and p.get("select", "validation") == "validation" \
                and ctx.access.validation is None:
            return "the continual setting selects by validation: set data.val, or select: last"
        return None

    def setup(self, ctx) -> None:
        """A misconfigured run stops here, before its first rollouts (the step checks again, for a resume)."""
        problem = self._problem(ctx)
        if problem:
            raise ValueError(problem)

    # --- the pool of successful trials --------------------------------------------------------------------------
    @staticmethod
    def _load(ctx) -> dict:
        path = ctx.workspace.state / STATE
        if path.exists():
            return json.loads(path.read_text())
        return {"experiments": {}, "seen": [], "steps": [], "libraries": [], "final": None}

    @staticmethod
    def _save(ctx, state: dict) -> None:
        (ctx.workspace.state / STATE).write_text(json.dumps(state, ensure_ascii=False, indent=1))

    @staticmethod
    def _collect(ctx, state: dict, step: int) -> dict:
        """This step's records into the pool: each successful trial's code under its experiment (model, task). A
        record already pooled for this step (the same step's material read again) is not pooled twice."""
        success = float(ctx.params.get("success_score", 1.0))
        current = ctx.workspace.learning_material / "current" / "tasks"
        counts = {"trials": 0, "successful": 0, "failed_runs": 0}
        seen = set(state["seen"])
        for f in sorted(current.glob("*.json")) if current.is_dir() else []:
            record = json.loads(f.read_text())
            key = f"{step}/{record.get('id')}"
            if key in seen:
                continue
            seen.add(key)
            state["seen"].append(key)
            counts["trials"] += 1
            trial = (record.get("pipeline_extra") or {}).get("trial") or {}
            if record.get("status") not in (None, "ok") or not trial.get("code"):
                counts["failed_runs"] += 1
                continue
            if float((record.get("judge") or {}).get("score") or 0.0) < success:
                continue
            row = record.get("input") or {}
            experiment = f"{row.get('suite')}-t{int(row.get('task_id', 0)):02d}"
            model = str(trial.get("model") or "acting-model")
            key = f"{model}/{experiment}"
            entry = state["experiments"].setdefault(key, {"model": model, "experiment": experiment, "trials": []})
            entry["trials"].append({"id": record["id"], "step": step, "code": trial["code"]})
            counts["successful"] += 1
        return counts

    # --- one synthesis (compile_skill_library.py main) -----------------------------------------------------------
    @staticmethod
    def _functions(ctx, state: dict) -> tuple[dict[str, AggregatedFunction], int]:
        """Every experiment's functions.txt, read back and pooled by name (collect_all_functions's loop)."""
        work = ctx.workspace.scratch / "compile"
        if work.exists():
            shutil.rmtree(work)
        all_functions: dict[str, list] = defaultdict(list)
        for i, (key, entry) in enumerate(sorted(state["experiments"].items())):
            folder = work / f"experiment{i:04d}"
            folder.mkdir(parents=True)
            results = {}
            for n, trial in enumerate(entry["trials"]):
                summary = folder / f"trial{n:04d}.txt"
                summary.write_text(trial["code"])
                results[n] = TrialData(task_completed=True, summary_txt=summary)
            (folder / "functions.txt").write_text(compile_successful_functions(results))
            for func in parse_functions_file(folder / "functions.txt", entry["model"], entry["experiment"]):
                all_functions[func.name].append(func)
        aggregated = {name: AggregatedFunction(name=name, implementations=implementations)
                      for name, implementations in all_functions.items()}
        return aggregated, len(state["experiments"])

    def _synthesize(self, ctx, state: dict, record: dict) -> str | None:
        """The curated library's text, or None when nothing recurs; `record` takes what happened."""
        p = ctx.params
        aggregated, experiments = self._functions(ctx, state)
        filtered = filter_functions(aggregated, min_occurrences=int(p.get("min_occurrences", 2)))
        record.update(experiments=experiments, functions=len(aggregated), after_filtering=len(filtered))
        if not filtered:
            return None
        functions_text = format_functions_for_prompt(filtered)
        check = template_check()
        rules = P.ENGINE_RULES.format(builtins=", ".join(sorted(check.BUILTINS)),
                                      api=", ".join(sorted(check.TOOLS | check.CONSTRUCTORS | check.EXTENSIONS)))
        prompt = SKILL_LIBRARY_PROMPT.format(functions=functions_text) + rules
        out = ctx.workspace.output
        (out / "skill_library_raw.txt").write_text("RAW FUNCTION LIST (before LLM curation)\n" + "=" * 70 + "\n\n"
                                                   + functions_text)
        (out / "prompt.md").write_text(prompt)
        sampling = {k: p[k] for k in ("max_tokens", "temperature") if p.get(k) is not None}
        how = f"{len(filtered)} candidate functions from {experiments} experiments"
        refuse = engine_check(ctx)
        failures, usage = [], []
        for n in range(1, ATTEMPTS + 1):
            if ctx.cancel is not None and ctx.cancel.is_set():
                failures.append("stopped by the Trainer")
                break
            try:
                reply = ask(ctx.agent, [{"role": "user", "content": prompt}], **sampling)
            except BudgetExceeded:
                raise
            except Exception as exc:          # noqa: BLE001 — tried once more, then the step fails
                failures.append(f"the curation call failed: {type(exc).__name__}: {str(exc)[:300]}")
                continue
            content = reply["content"] or ""
            usage.append(reply.get("usage"))
            (out / f"skill_library.attempt{n}.txt").write_text(content)
            functions, skipped = reply_functions(content)
            text, dropped = assemble(functions, how, refuse)
            kept = len(functions) - len(dropped)
            if reply.get("finish_reason") == "length":
                failures.append("the reply was cut off at max_tokens (finish_reason length)")
            elif fenced_blocks(content)[1]:
                failures.append("the reply was cut off: its last block is not closed")
            elif not kept:
                why = "; ".join([f"{k}: {v[0]}" for k, v in list(dropped.items())[:3]] + skipped[:3])
                found = f"{len(functions)} found" + (f": {why}" if why else "")
                failures.append(f"no function of the reply was kept ({found})")
            else:
                (out / "skill_library.txt").write_text(content)
                record.update(curated=len(functions), kept=kept, dropped=dropped, skipped_blocks=skipped,
                              attempts=failures + ["kept"], usage=usage)
                return text
        record.update(attempts=failures, usage=usage)
        raise RuntimeError(f"no curated library: {'; '.join(failures) or 'stopped by the Trainer'}")

    # --- validation (continual) ---------------------------------------------------------------------------------
    @staticmethod
    def _val_ids(ctx) -> list[str]:
        if ctx.access.validation is None:
            return []
        return [json.loads(line)["id"] for line in (ctx.access.validation / "tasks.jsonl").read_text().splitlines()
                if line.strip()]

    @staticmethod
    def _validate(ctx, adapter: Path, ids: list[str]) -> dict:
        """The mean judge score on the validation tasks; a run that failed for an infrastructure reason is run once
        more, and if it fails again the library is not scored."""
        scores, todo, error = {}, list(ids), ""
        for _ in range(ATTEMPTS):
            try:
                results = ctx.tools["run_agent"](task_ids=todo, adapter=str(adapter))["results"]
            except BudgetExceeded:
                raise
            except Exception as exc:          # noqa: BLE001 — as failed runs: tried once more
                if ctx.cancel is not None and ctx.cancel.is_set():
                    raise
                results, error = [], f"; {type(exc).__name__}: {str(exc)[:200]}"
            for r in results:
                if r.get("status") in (None, "ok"):
                    scores[r["id"]] = float((r.get("judge") or {}).get("score") or 0.0)
            todo = [t for t in ids if t not in scores]
            if not todo:
                return {"mean": sum(scores.values()) / len(scores), "scores": scores}
        raise RuntimeError(f"{len(todo)} validation runs failed twice ({', '.join(todo[:3])}){error}")

    def _candidate(self, ctx, state: dict, name: str, text: str, step: int, ids: list[str]) -> dict:
        """A library kept in the state (and scored on validation when the setting selects by it)."""
        folder = ctx.workspace.state / "libraries"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.py").write_text(text)
        entry = {"name": name, "step": step, "file": f"libraries/{name}.py"}
        state["libraries"].append(entry)
        if ids:
            copy = ctx.workspace.scratch / "candidates" / name
            if copy.exists():
                shutil.rmtree(copy)
            shutil.copytree(ctx.workspace.adapter, copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            (copy / LIBRARY).write_text(text)
            try:
                entry["val"] = self._validate(ctx, copy, ids)
            except BudgetExceeded:
                self._save(ctx, state)
                raise
            except Exception as exc:          # noqa: BLE001 — left out of the selection, recorded
                entry["val_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        self._save(ctx, state)
        return entry

    # --- the step -----------------------------------------------------------------------------------------------
    def step(self, ctx: StepContext) -> StepResult:
        problem = self._problem(ctx)
        if problem:
            return StepResult("failed", problem)
        state = self._load(ctx)
        step = ctx.progress.step if ctx.progress else len(state["steps"]) + 1
        record = {"step": step, "epoch": ctx.progress.epoch if ctx.progress else 1,
                  **self._collect(ctx, state, step)}
        self._save(ctx, state)                     # the pool first: a step stopped later keeps its trials
        try:
            return self._step(ctx, state, record, step)
        except BudgetExceeded:
            state["steps"].append({**record, "outcome": "budget exceeded"})
            self._save(ctx, state)
            raise

    def _step(self, ctx: StepContext, state: dict, record: dict, step: int) -> StepResult:
        p = ctx.params
        setting = p.get("setting", "continual")
        validating = setting == "continual" and p.get("select", "validation") == "validation"
        ids = self._val_ids(ctx) if validating else []
        if validating and not ids:
            state["steps"].append({**record, "outcome": "no validation tasks"})
            self._save(ctx, state)
            return StepResult("failed", "the continual setting selects by validation: data.val has no tasks")
        if validating and not state["libraries"]:     # the starting library, once, for the selection
            start = (ctx.workspace.adapter / LIBRARY).read_text() if (ctx.workspace.adapter / LIBRARY).exists() else ""
            self._candidate(ctx, state, "start", start, 0, ids)
        if setting == "paper" and not (ctx.progress is None or ctx.progress.is_epoch_end):
            state["steps"].append({**record, "outcome": "collected; the synthesis runs at the epoch's end"})
            self._save(ctx, state)
            return StepResult("done", f"collected {record['successful']} successful trials of {record['trials']}; "
                                      f"the library is synthesized once, at the epoch's end")
        try:
            text = self._synthesize(ctx, state, record)
        except BudgetExceeded:
            raise
        except Exception as exc:              # noqa: BLE001 — the step fails, the library stays
            state["steps"].append({**record, "outcome": f"failed: {type(exc).__name__}: {exc}"[:600]})
            self._save(ctx, state)
            return StepResult("failed", f"the synthesis failed: {type(exc).__name__}: {str(exc)[:300]}")
        if text is None:
            state["steps"].append({**record, "outcome": "nothing recurs in enough successful trials"})
            self._save(ctx, state)
            return StepResult("done", f"no function is in {p.get('min_occurrences', 2)} successful trials yet "
                                      f"({record['functions']} found): the library is unchanged",
                              extra={"record": record})
        before = (ctx.workspace.adapter / LIBRARY).read_text() if (ctx.workspace.adapter / LIBRARY).exists() else ""
        (ctx.workspace.adapter / LIBRARY).write_text(text)
        check = ctx.tools["check_spec"]()
        if not check.get("passed"):
            (ctx.workspace.adapter / LIBRARY).write_text(before)
            record["outcome"] = f"the synthesized library failed check_spec: {check.get('issues')}"[:1000]
            state["steps"].append(record)
            self._save(ctx, state)
            return StepResult("failed", "the synthesized library failed check_spec; the library is unchanged")
        entry = self._candidate(ctx, state, f"step{step:04d}", text, step, ids)
        record["outcome"] = "synthesized"
        record["library"] = entry["file"]
        state["steps"].append(record)
        self._save(ctx, state)
        score = f"; validation {entry['val']['mean']:.3f}" if "val" in entry else ""
        return StepResult("done", f"synthesized {record['kept']} functions from {record['after_filtering']} candidates "
                                  f"({record['successful']} new successful trials){score}",
                          rationale=f"dropped: {sorted(record['dropped'])}" if record["dropped"] else "",
                          extra={"record": {k: v for k, v in record.items() if k != "usage"}})

    @staticmethod
    def _current(ctx, state: dict) -> str:
        """The current library, as finalize names it: how many functions, and for an empty one the last step's end."""
        path = ctx.workspace.adapter / LIBRARY
        try:
            functions = sum(isinstance(n, ast.FunctionDef) for n in ast.parse(path.read_text()).body)
        except (OSError, SyntaxError):
            functions = 0
        if functions:
            return f"the current library ({functions} functions)"
        last = (state.get("steps") or [{}])[-1].get("outcome") or "no step ran"
        return f"the current library, empty (the last step: {last})"[:600]

    def finalize(self, ctx) -> FinalResult:
        p = ctx.params
        state = self._load(ctx)
        libraries = state.get("libraries") or []
        if p.get("setting", "continual") == "paper" or p.get("select", "validation") == "last" or not libraries:
            return FinalResult(adapter=ctx.workspace.adapter, summary=self._current(ctx, state))
        scored = [e for e in libraries if "val" in e]
        if not scored:
            # Trainer falls back to the current adapter if finalize raises. Restore the original
            # explicitly so an unscored synthesis cannot become the selected library.
            start = next(entry for entry in libraries if entry["name"] == "start")
            (ctx.workspace.adapter / LIBRARY).write_text((ctx.workspace.state / start["file"]).read_text())
            state["final"] = "start"
            self._save(ctx, state)
            return FinalResult(adapter=ctx.workspace.adapter,
                               summary="no library was scored on validation, restored the starting library")
        best = max(scored, key=lambda e: (e["val"]["mean"], e["step"]))      # a tie: the later, from more trials
        (ctx.workspace.adapter / LIBRARY).write_text((ctx.workspace.state / best["file"]).read_text())
        state["final"] = best["name"]
        self._save(ctx, state)
        means = ", ".join(f"{e['name']}: {e['val']['mean']:.3f}" for e in scored)
        return FinalResult(adapter=ctx.workspace.adapter,
                           summary=f"{best['name']}, the best validation mean ({means})")
