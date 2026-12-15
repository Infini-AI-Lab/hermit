"""RHOEvolver: RHO (Robotics Harness Optimization; arXiv:2606.16458, §3 and A.1) on the `rho` template: HELIX's
reflective evolution of a multi-file policy repository (github.com/KE7/HELIX, helix-evo 0.4.0, pinned in the `rho`
dependency group), one HELIX generation per training step.

HELIX's run loop (helix/evolution.py `_run_evolution_impl`) is the Trainer's loop here, and its search is HELIX's own
code, called at its seams: the instance-level Pareto frontier (helix.population.ParetoFrontier), parent selection
(helix.candidate_selector.select_candidate), the minibatch sampler (helix.batch_sampler: StratifiedBatchSampler over
the tasks, or EpochShuffledBatchSampler), the acceptance criteria (helix.eval_policy, helix.proposals.judge_acceptance)
and the mutation prompt (helix.mutator.build_mutation_prompt). As in HELIX, one random.Random (rng_seed) is shared by
the frontier, the selection and the sampler, across steps (Training State keeps its state), and a generation's
parent, minibatch and candidate id are drawn before its rollouts (`_plan_proposals`). The mutator is a coding-agent
session (the Base Agent, as the built-in Agent Evolvers run it) over the parent's repository, launched as HELIX
launches its backend (the prompt in a file, one line naming it), each in a fresh agent home (HELIX wipes the CLI's
session state between generations), with the robot environment as a service (RHO's REaaS): the cap-harness engine's
simulator service through `bin/sim`, in a fresh workspace per training task that runs that task's training seeds
only (`reaas`; HELIX's own check-service pattern, examples/maniskill_pick_place/check.py).

    bootstrap (step 0)  the seed repository (g0-s0) scored on the whole validation split (run_agent) and added to the
                        frontier; generation 1 planned: its parent selected, its minibatch sampled (the next step's
                        tasks, next_tasks) and its candidate id allocated. A validation run that failed leaves no
                        frontier (HELIX's seed evaluation that raises ends its run): the bootstrap fails, and the
                        first step stops the run
    step (generation g) the step's rollouts are the parent's run on the minibatch; then HELIX's proposal:
                        1. no mutation when a parent's run failed (HELIX's parent evaluation that raised: the proposal
                           is skipped), or when the parent is perfect on every minibatch instance
                           (perfect_score_threshold)
                        2. one mutator session with HELIX's mutation prompt: the objective, the parent's minibatch
                           scores and per-instance diagnostics (the judge's side_info), the background (the run's,
                           then this workspace and its REaaS), the task, the turn budget
                        3. a child that fails the template's check is rejected unscored (HELIX's tamper check); so is
                           one that changed nothing, or only its notes (its program is its parent's), which HELIX
                           would score as a child of its own
                        4. the child on the same minibatch (run_agent), gated by the acceptance criterion
                        5. the staged validation (val_stage_size): the child on the first validation ids, gated against
                           the parent's scores there; then the rest of the validation split
                        6. the child joins the frontier
                        A run of the child's that failed (its pipeline or judge raised: a status other than ok, scored
                        0 by the Trainer) is no score of the program: the child is rejected, as HELIX rejects a child
                        whose evaluation raised, and so is one whose run_agent call raised (a missing result).
                        Then generation g+1 is planned and its parent written into the adapter; after the last
                        generation (max_generations), or once a validation mean reaches stop_at_score, the step
                        returns `stop` with the best candidate in the adapter (trainer.allow_early_stop ends the run)
    finalize            the frontier's candidate with the highest mean validation score (ParetoFrontier.best)

Nothing of the validation split reaches the mutator but what the Trainer shows every learner (the validation rows)
and each generation's outcome: the scores are kept in Training State, which is held out of the session's view while it
runs (the state directory is visible to it, and nothing the session leaves there is kept), and the step's summary,
which becomes the adapter's commit message (visible in the history), names the gate that rejected a child but no
score; the step's report (output/report.md, kept with the step's record) has the scores.

Training State (state/rho.json): the pool (each candidate's repository files, parent, generation and per-instance
validation scores), the random state, the sampler's state, HELIX's proposal and mutation counters, the plan for the
next generation, and one record per generation.
"""
from __future__ import annotations

from collections import Counter
import dataclasses
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import secrets
import shlex
import shutil
import stat
import sys
import urllib.request

from hermit.agent.base.interface import LoginFailed
from hermit.agent.evolver.agent import AgentEvolver
from hermit.agent.evolver.base import FinalResult, StepContext, StepResult
from hermit.agent.evolver.dependencies import missing_dependency
from hermit.trainer.budget import BudgetExceeded

HERE = Path(__file__).resolve().parent
STATE = "rho.json"
RECEIPT = "solver/.rho-step.md"  # an unbundled note allowed by existing rho v1.0 trees
REPOSITORY = "solver"
SEED_ID = "g0-s0"
PROMPT = "agent_task_prompt.md"
# helix.mutator._prompt_file_instruction: the one line every backend is launched with
LAUNCH = "Read {prompt} in the current workspace and follow those instructions exactly."
STRATEGIES = ("pareto", "current_best", "epsilon_greedy", "top_k_pareto")
CRITERIA = ("strict_improvement", "improvement_or_equal")
SAMPLERS = ("stratified", "epoch_shuffled")


@dataclasses.dataclass
class _Counter:
    """HELIX's proposal counter, `state.i` (helix.budget.advance_proposal_counter; -1 before the first proposal)."""
    i: int


class _Loader:
    """HELIX's DataLoader protocol over the training instances (helix.batch_sampler.DataLoader)."""

    def __init__(self, ids):
        self.ids = list(ids)

    def all_ids(self) -> list[str]:
        return list(self.ids)

    def __len__(self) -> int:
        return len(self.ids)


def seeds_of(text) -> list[int]:
    """`51-93`, `51,52,57`, `51-53 57` -> sorted seeds."""
    out: set[int] = set()
    for part in re.split(r"[,\s]+", str(text or "").strip()):
        if part:
            low, _, high = part.partition("-")
            out.update(range(int(low), int(high or low) + 1))
    return sorted(out)


def ranges(text) -> str:
    """`51,52,53,57` -> `51-53, 57`."""
    out: list[str] = []
    for s in seeds_of(text):
        if out and out[-1].split("-")[-1] == str(s - 1):
            out[-1] = f"{out[-1].split('-')[0]}-{s}"
        else:
            out.append(str(s))
    return ", ".join(out) or "none"


def _mean(scores: dict) -> float:
    return sum(scores.values()) / len(scores) if scores else 0.0


def _score(record: dict) -> float:
    return float((record.get("judge") or {}).get("score") or 0.0)


def _failed(record: dict) -> bool:
    """Whether a run failed rather than scored: its pipeline or its judge raised (the Trainer's status `error` or
    `judge_error`, with the score 0.0, which is no score of the program)."""
    return record.get("status") not in (None, "ok")


def _failures(failed: list[dict], total: int) -> str:
    """What a summary says of the runs that failed: how many, and the first one's id, status and reason."""
    first = failed[0]
    why = first.get("error") or (first.get("judge") or {}).get("feedback") or ""
    return f"{len(failed)} of {total} runs failed ({first.get('id')}: {first.get('status')}: {why})"


class RunsFailed(RuntimeError):
    """Runs of run_agent's that failed (`_failed`): the evaluation gave no score of the program on them."""


# --- the repository ------------------------------------------------------------------------------------------------

def repository(adapter: Path) -> dict[str, str]:
    """The policy repository's files (solver/**, regular files only), path -> text."""
    root = Path(adapter) / REPOSITORY
    out = {}
    for path in sorted(root.rglob("*")) if root.is_dir() and not root.is_symlink() else []:
        if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts:
            out[path.relative_to(adapter).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    return out


def write_repository(adapter: Path, files: dict[str, str]) -> None:
    """`files` as the adapter's solver/, whole: nothing else of it is kept."""
    root = Path(adapter) / REPOSITORY
    if root.is_symlink() or root.is_file():
        root.unlink()
    elif root.exists():
        shutil.rmtree(root)
    for rel, text in files.items():
        target = Path(adapter) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _copy(source: Path, target: Path) -> Path:
    """`source` without its .git at `target` (links kept as links, never followed)."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    return target


def snapshot(adapter: Path) -> dict[str, tuple]:
    """The adapter's files but its .git, in memory, out of reach of the session that runs next: path ->
    ("file", bytes, mode) or ("link", target). A linked directory is kept as the link, never entered."""
    root = Path(adapter)
    out: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        for name in list(dirnames):
            if name in (".git", "__pycache__") or (base / name).is_symlink():
                dirnames.remove(name)
                if (base / name).is_symlink():
                    out[(base / name).relative_to(root).as_posix()] = ("link", os.readlink(base / name))
        for name in filenames:
            path = base / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                out[rel] = ("link", os.readlink(path))
            elif path.is_file() and name != ".git":
                out[rel] = ("file", path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
    return out


def _owned(root: Path, skip: tuple = ()) -> None:
    """`root` and every folder under it (but those named in `skip`) listable and writable by their owner again: a
    session can leave a folder it closed (mode 000), which nothing could then empty or remove."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        return
    os.chmod(root, stat.S_IMODE(os.lstat(root).st_mode) | stat.S_IRWXU)
    for dirpath, dirnames, _ in os.walk(root):          # top down: a folder is opened after it is made the owner's
        for name in list(dirnames):
            path = os.path.join(dirpath, name)
            if name in skip or os.path.islink(path):
                dirnames.remove(name)
                continue
            os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IRWXU)


def _remove(path: Path) -> None:
    """`path`, whatever it is (a folder with all it holds, a file, a link: never followed)."""
    path = Path(path)
    if path.is_dir() and not path.is_symlink():
        _owned(path)
        shutil.rmtree(path)
    elif path.is_symlink() or path.exists():
        path.unlink()


def _empty(folder: Path) -> None:
    """`folder` with nothing left in it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _owned(folder)
    for entry in list(folder.iterdir()):
        _remove(entry)


def _restore(adapter: Path, saved: dict[str, tuple]) -> None:
    """The adapter as it was snapshotted (`snapshot`), its .git untouched."""
    _owned(adapter, skip=(".git",))
    for entry in list(Path(adapter).iterdir()):
        if entry.name != ".git":
            _remove(entry)
    for rel, entry in saved.items():
        target = Path(adapter) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry[0] == "link":
            os.symlink(entry[1], target)
        else:
            target.write_bytes(entry[1])
            os.chmod(target, entry[2])


# --- HELIX's state across steps ------------------------------------------------------------------------------------

def rng_state(rng: random.Random) -> list:
    version, internal, gauss = rng.getstate()
    return [version, list(internal), gauss]


def rng_from(saved: list) -> random.Random:
    rng = random.Random()
    rng.setstate((saved[0], tuple(saved[1]), saved[2]))
    return rng


def _sampler_fields(sampler) -> dict:
    out = {"shuffled_ids": list(sampler.shuffled_ids), "epoch": sampler.epoch,
           "last_trainset_size": sampler.last_trainset_size}
    if hasattr(sampler, "id_freqs"):
        out["id_freqs"] = dict(sampler.id_freqs)
    return out


def sampler_state(sampler) -> dict:
    out = _sampler_fields(sampler)
    fallback = getattr(sampler, "_fallback", None)      # StratifiedBatchSampler's, when it cannot stratify
    if fallback is not None:
        out["fallback"] = _sampler_fields(fallback)
    return out


def make_sampler(p: dict, rng: random.Random, saved: dict | None):
    """HELIX's minibatch sampler, built as helix/evolution.py builds it (on the run's rng), at its saved state."""
    from helix.batch_sampler import EpochShuffledBatchSampler, StratifiedBatchSampler
    size = int(p["minibatch_size"])
    if p["batch_sampler"] == "stratified":
        sep = str(p["group_key_separator"])
        sampler = StratifiedBatchSampler(minibatch_size=size, group_fn=lambda example_id: example_id.split(sep, 1)[0],
                                         rng=rng, num_sampled_groups=p.get("num_sampled_groups"),
                                         num_examples_per_group=p.get("num_examples_per_group"))
    else:
        sampler = EpochShuffledBatchSampler(minibatch_size=size, rng=rng)

    def put(target, fields):
        target.shuffled_ids = list(fields["shuffled_ids"])
        target.epoch = int(fields["epoch"])
        target.last_trainset_size = int(fields["last_trainset_size"])
        if "id_freqs" in fields:
            target.id_freqs = Counter(fields["id_freqs"])
    if saved:
        put(sampler, saved)
        if saved.get("fallback") is not None:
            sampler._fallback = EpochShuffledBatchSampler(minibatch_size=sampler.effective_minibatch_size, rng=rng)
            put(sampler._fallback, saved["fallback"])
    return sampler


def _helix(c: dict):
    """A pool entry as HELIX's (Candidate, EvalResult) of its validation run."""
    from helix.population import Candidate, EvalResult
    return (Candidate(id=c["id"], worktree_path="", branch_name="", generation=int(c["generation"]),
                      parent_id=c["parent"], parent_ids=[c["parent"]] if c["parent"] else [],
                      operation="seed" if c["parent"] is None else "mutate"),
            EvalResult(candidate_id=c["id"], scores={"success": _mean(c["val"])}, asi={},
                       instance_scores=dict(c["val"])))


def frontier_of(pool: list[dict], rng: random.Random, frontier_type: str):
    """HELIX's frontier with every pool candidate added in the order it was accepted (its storage is append-only,
    and only selection draws from the rng)."""
    from helix.population import ParetoFrontier
    frontier = ParetoFrontier(rng=rng, frontier_type=frontier_type)
    for c in pool:
        frontier.add(*_helix(c))
    return frontier


def within(batch: list[str], remaining: list[str], separator: str) -> tuple[list[str], list[str]]:
    """The minibatch as the Trainer takes it: distinct ids of the epoch's remaining training tasks (any training task
    at an epoch's end, when nothing remains), with the replacements made. HELIX's sampler can draw an id the Trainer's
    epoch already ran: its stratified epoch drops a task's slot in every round when the tasks are not a multiple of the
    tasks per minibatch, so it ends, and reshuffles, before the Trainer's. Such an id is replaced by a remaining one of
    its own task, else of a task the minibatch does not have yet, else any remaining one (in id order); with fewer
    remaining than the minibatch, the minibatch is what remains."""
    batch = list(dict.fromkeys(batch))
    if not remaining:
        return batch, []
    group = lambda example: example.split(separator, 1)[0]
    left = sorted(set(remaining))
    chosen = {i: b for i, b in enumerate(batch) if b in left}
    notes: dict[int, str] = {}
    for rule in ("own task", "new task", "any"):          # each pass places what the one before could not
        for i, example in enumerate(batch):
            if i in chosen:
                continue
            free = [r for r in left if r not in chosen.values()]
            taken = {group(x) for x in chosen.values()}
            pick = next((r for r in free if (group(r) == group(example) if rule == "own task"
                                             else group(r) not in taken if rule == "new task" else True)), None)
            if pick is not None:
                chosen[i] = pick
                notes[i] = f"{example} -> {pick}"
    return [chosen[i] for i in sorted(chosen)], [notes[i] for i in sorted(notes)]


def side_info(record: dict) -> dict:
    """One minibatch instance's diagnostics for the mutation prompt (HELIX's per-example side_info): the judge's
    `side_info` (the cap-harness judge's for a `diagnostics: true` row: its feedback, whether the task was completed,
    each seed's outcome and per-primitive trace), else its feedback. (A run that failed never reaches the prompt: no
    mutation follows it.)"""
    judge = record.get("judge") or {}
    return dict((judge.get("extra") or {}).get("side_info") or {}) or {"feedback": judge.get("feedback", "")}


def max_turns_reached(log: Path) -> bool:
    """Whether a Claude Code session ended at its --max-turns limit (its last result: `error_max_turns`), which HELIX
    takes as a partial success: the edits made so far are the child (helix.mutator)."""
    result = None
    try:
        lines = Path(log).read_text(errors="replace").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            result = event
    return bool(result) and result.get("subtype") == "error_max_turns"


class RHOEvolver(AgentEvolver):
    chooses_tasks = True
    supports_resume = False             # every mutation is a fresh session on a fresh copy of the parent, as in HELIX

    # --- the parameters --------------------------------------------------------------------------------------------
    def _params(self, ctx) -> dict:
        p = dict(ctx.params)
        if p.get("candidate_selection_strategy") not in STRATEGIES:
            raise ValueError(f"candidate_selection_strategy is one of {', '.join(STRATEGIES)}")
        if p.get("acceptance_criterion") not in CRITERIA:
            raise ValueError(f"acceptance_criterion is one of {', '.join(CRITERIA)}")
        if p.get("batch_sampler") not in SAMPLERS:
            raise ValueError(f"batch_sampler is one of {', '.join(SAMPLERS)}")
        if p.get("frontier_type") != "instance":
            raise ValueError("frontier_type: instance only (the judge gives one score per instance and no objectives)")
        if p["candidate_selection_strategy"] == "epsilon_greedy" and p.get("candidate_selection_epsilon") is None:
            raise ValueError("candidate_selection_strategy epsilon_greedy needs candidate_selection_epsilon")
        if p["candidate_selection_strategy"] == "top_k_pareto" and not p.get("candidate_selection_top_k"):
            raise ValueError("candidate_selection_strategy top_k_pareto needs candidate_selection_top_k")
        for key in ("minibatch_size", "max_turns", "max_generations", "num_sampled_groups", "num_examples_per_group"):
            if p.get(key) is not None and (not isinstance(p[key], int) or isinstance(p[key], bool) or p[key] < 1):
                raise ValueError(f"{key} is a positive whole number or null, not {p[key]!r}")
        if p.get("minibatch_size") is None:
            raise ValueError("minibatch_size: the instances of a minibatch (HELIX's; data.step_size must allow it)")
        if p.get("val_stage_size") is not None and (not isinstance(p["val_stage_size"], int)
                                                    or isinstance(p["val_stage_size"], bool)
                                                    or p["val_stage_size"] < 0):
            raise ValueError(f"val_stage_size is a whole number or null, not {p['val_stage_size']!r}")
        if not p.get("objective"):
            raise ValueError("evolver.params.objective: the file with the run's objective (HELIX's `objective`)")
        return p

    def _text(self, ctx, value) -> str:
        """A text parameter's file, relative to the run config's folder."""
        if not value:
            return ""
        return self._path(ctx, value).read_text(encoding="utf-8").strip()

    @staticmethod
    def _path(ctx, value) -> Path:
        path = Path(os.path.expandvars(str(value))).expanduser()
        return path if path.is_absolute() else (Path(ctx.base or ".") / path).resolve()

    def setup(self, ctx) -> None:
        try:
            import helix.batch_sampler, helix.candidate_selector, helix.mutator, helix.population  # noqa: F401,E401
        except ImportError:
            raise missing_dependency("rho", "HELIX (helix-evo)", "rho") from None
        p = self._params(ctx)
        self._text(ctx, p["objective"])
        self._text(ctx, p.get("background"))
        if p.get("reaas"):
            missing = [k for k in ("engine", "rows", "root") if not p["reaas"].get(k)]
            if missing:
                raise ValueError(f"evolver.params.reaas needs {', '.join(missing)}")
            for key in ("engine", "rows"):
                if not self._path(ctx, p["reaas"][key]).is_file():
                    raise ValueError(f"evolver.params.reaas.{key}: no file at {self._path(ctx, p['reaas'][key])}")
            # the service, before the bootstrap's validation runs: without it no mutation would have its simulator
            url = os.environ.get("ASPIRE_SIM_URL")
            if not url:
                raise ValueError("evolver.params.reaas needs ASPIRE_SIM_URL, the simulator service (launch.sh)")
            try:
                with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=30) as reply:
                    ok = json.loads(reply.read()).get("ok")
            except (OSError, ValueError) as exc:
                raise ValueError(f"evolver.params.reaas: the simulator service at {url} does not answer: "
                                 f"{type(exc).__name__}: {exc}") from None
            if not ok:
                raise ValueError(f"evolver.params.reaas: {url}/health does not answer as the simulator service")

    # --- the Trainer's calls ---------------------------------------------------------------------------------------
    def bootstrap(self, ctx: StepContext) -> StepResult:
        p = self._params(ctx)
        val_ids = self._val_ids(ctx)
        train_ids = sorted(ctx.progress.remaining) if ctx.progress else []
        files = repository(ctx.workspace.adapter)
        if ctx.cancel is not None and (RECEIPT in files or len(files) >= 64):
            return StepResult("failed", f"RHO training needs one free file for {RECEIPT}")
        if not val_ids:
            return StepResult("failed", "rho needs validation instances: set data.val")
        if not train_ids:
            return StepResult("failed", "rho needs the training instances (progress.remaining: chooses_tasks)")
        if set(val_ids) & set(train_ids):
            return StepResult("failed", "the validation and training instances meet")
        try:
            val = self._scores(ctx, val_ids)
        except BudgetExceeded as exc:
            return StepResult("out_of_budget", f"the run's budget was reached in the seed's validation: {exc}"[:300])
        except RuntimeError as exc:         # a run that failed (RunsFailed), no result, a refused call
            # HELIX's seed evaluation that raises ends its run: without the seed's scores there is no frontier
            return StepResult("failed", f"the seed's validation failed: {exc}"[:300])
        if ctx.cancel is not None and ctx.cancel.is_set():
            return StepResult("failed", "stopped by the Trainer")
        seed = {"id": SEED_ID, "parent": None, "generation": 0, "files": files, "val": val}
        rng = random.Random(int(p.get("rng_seed") or 0))
        state = {"version": 1, "train_ids": train_ids, "val_ids": val_ids, "i": -1, "mutations": 0, "generation": 0,
                 "pool": [seed], "steps": [], "rng": rng_state(rng), "sampler": None, "plan": None}
        record = {"generation": 0, "outcome": f"seed {SEED_ID} scored on the validation split",
                  "report": f"seed {SEED_ID}: validation mean {_mean(seed['val']):.4f} on {len(val_ids)} instances"}
        return self._publish(ctx, p, state, rng, frontier_of(state["pool"], rng, p["frontier_type"]),
                             make_sampler(p, rng, None), record, [], snapshot(ctx.workspace.adapter), None)

    def step(self, ctx: StepContext) -> StepResult:
        p = self._params(ctx)
        state = self._load(ctx)
        if state is None:
            # no frontier to search from: the run ends here (trainer.allow_early_stop), not one failed step at a time
            return StepResult("stop", "no RHO state: the bootstrap did not finish (step 0's record says why)")
        if state.get("stopped"):
            return StepResult("stop", f"the search has stopped: {state['stopped']}")
        start = json.dumps(state, ensure_ascii=False)        # Training State at the step's start
        rng = rng_from(state["rng"])
        frontier = frontier_of(state["pool"], rng, p["frontier_type"])
        sampler = make_sampler(p, rng, state["sampler"])
        adapter = ctx.workspace.adapter
        plan = state.get("plan") or {}
        gen = int(plan.get("generation") or int(state["generation"]) + 1)
        files = repository(adapter)
        if "receipt" in state:
            files.pop(RECEIPT, None)
        pool = {c["id"]: c for c in state["pool"]}
        parent = pool.get(plan.get("parent"))
        if parent is None or parent["files"] != files:   # the rollouts ran the committed adapter: which candidate it is
            parent = next((c for c in state["pool"] if c["files"] == files), None)
        if parent is None:
            return StepResult("failed", "the adapter the rollouts ran is no candidate of the frontier")
        records = self._records(ctx, plan.get("minibatch") or [])
        minibatch = [r["id"] for r in records]
        before = {r["id"]: _score(r) for r in records}
        record = {"generation": gen, "candidate": plan.get("candidate") or f"g{gen}-s{int(state['mutations'])}",
                  "parent": parent["id"], "minibatch": minibatch, "parent_minibatch": before}
        if plan.get("minibatch") and sorted(plan["minibatch"]) != sorted(minibatch):
            # the Trainer ran other tasks (it refused the plan: data.step_size below the minibatch size?)
            record["planned_minibatch"] = plan["minibatch"]
        usage: list = []                             # what the session spent, whatever ends the step
        saved = snapshot(adapter)                    # in memory: the session can write scratch/ and state/
        try:
            ended = self._generation(ctx, p, state, frontier, parent, records, record, before, usage, start)
        finally:
            undone = self._undo(ctx, saved, start)
        if undone:
            return StepResult("failed", undone, usage=usage)
        if ended is not None:
            return ended
        if ctx.cancel is not None and ctx.cancel.is_set():
            return StepResult("failed", "stopped by the Trainer", usage=usage)
        state["generation"] = gen
        return self._publish(ctx, p, state, rng, frontier, sampler, record, usage, saved, start)

    def _publish(self, ctx, p, state, rng, frontier, sampler, record, usage, saved, start) -> StepResult:
        """A cancelled or failed step has no commit. Keep its candidate out of resume and finalize."""
        try:
            if ctx.cancel is not None:
                # Trainer may decide the call timed out *after* this worker returns. It snapshots
                # state even on failure, but only commits the adapter on success. Pair the two
                # without putting scores in the adapter, and keep just one fallback for resume.
                previous = json.loads(start) if start else None
                if previous:
                    previous.pop("previous", None)
                state.update(receipt=secrets.token_hex(16), previous=previous)
            result = self._close(ctx, p, state, rng, frontier, sampler, record, usage)
            if ctx.cancel is not None:
                # _close has replaced the solver directory with the next parent.
                (ctx.workspace.adapter / RECEIPT).write_text(state["receipt"])
            if ctx.cancel is None or not ctx.cancel.is_set():
                return result
            why = "stopped by the Trainer"
        except OSError as exc:
            why = f"could not finish generation {state['generation']}: {exc}"[:300]
        # A timeout can arrive inside either file replacement, including the very last one.
        if start is None:                        # bootstrap has no previous frontier
            try:
                _remove(ctx.workspace.state / STATE)
                _restore(ctx.workspace.adapter, saved)
            except OSError as exc:
                why = f"could not restore the starting repository: {exc}"[:300]
        else:
            why = self._undo(ctx, saved, start) or why
        return StepResult("failed", why, usage=usage)

    def finalize(self, ctx) -> FinalResult:
        state = self._load(ctx)
        # Selection only needs to read state. Writing the chosen policy removes the note.
        if not state or not state.get("pool"):
            return FinalResult(adapter=ctx.workspace.adapter, summary="no RHO generation ran; current adapter")
        p = self._params(ctx)
        best = frontier_of(state["pool"], random.Random(0), p["frontier_type"]).best()
        chosen = next(c for c in state["pool"] if c["id"] == best.id)
        write_repository(ctx.workspace.adapter, chosen["files"])
        seed = state["pool"][0]
        return FinalResult(adapter=ctx.workspace.adapter,
                           summary=f"{best.id}, the best validation mean ({_mean(chosen['val']):.4f}; seed "
                                   f"{_mean(seed['val']):.4f}) of {len(state['pool'])} candidates after "
                                   f"{state['generation']} generations",
                           extra={"candidate": best.id, "val_mean": _mean(chosen["val"]),
                                  "seed_val_mean": _mean(seed["val"]), "generations": state["generation"],
                                  "pool": [c["id"] for c in state["pool"]]})

    # --- one proposal ----------------------------------------------------------------------------------------------
    def _generation(self, ctx, p, state, frontier, parent, records, record, before, usage, start) -> StepResult | None:
        """HELIX's proposal for the generation: its outcome in `record`, what the session spent in `usage`; a result
        when the step ends without the generation (stopped by the Trainer, or the run's budget reached), with Training
        State as it was at the step's start."""
        failed = [r for r in records if _failed(r)]
        perfect = p.get("perfect_score_threshold")
        if not records:
            record["outcome"] = "skipped: the step ran no training instance"
            return None
        if failed:                  # HELIX's parent evaluation that raised: the proposal is skipped, its id spent
            record["outcome"] = "skipped: the parent's " + _failures(failed, len(records))
            return None
        if perfect is not None and all(s >= float(perfect) for s in before.values()):
            record["outcome"] = "skipped: the parent is perfect on its minibatch"
            return None
        program = _program(ctx.workspace.adapter)           # the parent's, as the harness runs it
        try:
            session = self._mutate(ctx, p, parent, records, start, usage)
        except OSError as exc:
            return StepResult("failed", f"mutation failed: {exc}"[:300], usage=usage)
        record["mutation"] = {"status": session.status, "summary": session.summary}
        if ctx.cancel is not None and ctx.cancel.is_set():
            return StepResult("failed", "stopped by the Trainer", usage=usage)
        if session.status != "done":
            record["outcome"] = f"mutation failed: {session.summary}"
            return None
        try:
            record["outcome"] = self._propose(ctx, p, state, frontier, parent, record, before, program)
        except LoginFailed:
            raise
        except BudgetExceeded as exc:
            return StepResult("out_of_budget", f"the run's budget was reached in the child's evaluation: {exc}"[:300],
                              usage=usage)
        except Exception as exc:    # noqa: BLE001 — a run that failed, no result, a tool refused
            # HELIX rejects a child whose evaluation raised (ChildEvalFailedProposal), and the search goes on; a call
            # the Trainer stopped fails the step instead (`step`, once the generation ends)
            why = str(exc) if isinstance(exc, RunsFailed) else f"{type(exc).__name__}: {exc}"
            record["outcome"] = f"rejected: the child's evaluation failed: {why}"[:300]
        return None

    def _propose(self, ctx, p, state, frontier, parent, record, before, program: str) -> str:
        """Steps 3-6 of HELIX's proposal on the child the session left in the adapter (`program`: the parent's
        bundled program); the outcome."""
        from helix.eval_policy import ImprovementOrEqualAcceptance, StrictImprovementAcceptance
        from helix.proposals import judge_acceptance
        criterion = {"strict_improvement": StrictImprovementAcceptance(),
                     "improvement_or_equal": ImprovementOrEqualAcceptance()}[p["acceptance_criterion"]]
        adapter = ctx.workspace.adapter
        _owned(adapter, skip=(".git",))              # a folder the session closed is read (and copied) as it is
        child_files = repository(adapter)
        if ctx.cancel is not None and (RECEIPT in child_files or len(child_files) >= 64):
            return f"rejected: RHO training needs one free file for {RECEIPT}"
        child_dir = _copy(adapter, ctx.workspace.scratch / "child")
        _copy(child_dir, ctx.workspace.output / "child")             # kept with the step's record, accepted or not
        if child_files == parent["files"]:
            # not HELIX's: it scores such a child (its snapshot is the parent's commit), which with ties admitted can
            # pass every gate and enter the frontier as a second copy of its parent
            return "rejected: the mutator changed nothing"
        check = ctx.tools["check_spec"](path=str(child_dir))
        if not check["passed"]:
            return "rejected by the template's check: " + "; ".join(
                f"{i['path']}: {i['problem']}" if i.get("path") else i["problem"] for i in check["issues"][:3])
        if _program(child_dir) == program:
            return "rejected: the mutator changed only notes, not the program"     # the parent's, scored already
        minibatch = record["minibatch"]
        after = self._scores(ctx, minibatch, child_dir)
        record["child_minibatch"] = after
        gate = judge_acceptance(criterion, [before[i] for i in minibatch], [after[i] for i in minibatch])
        if not gate.accepted:
            return f"rejected at the minibatch gate ({sum(gate.after):g} vs the parent's {sum(gate.before):g})"
        val_ids = state["val_ids"]
        size = int(p.get("val_stage_size") or 0)
        stage = val_ids[:min(size, len(val_ids))] if size > 0 else []
        staged = {}
        if stage:
            staged = self._scores(ctx, stage, child_dir)
            judged = judge_acceptance(criterion, [float(parent["val"].get(i, 0.0)) for i in stage],
                                      [staged[i] for i in stage])
            record["child_stage"] = {"child": sum(judged.after), "parent": sum(judged.before), "ids": len(stage)}
            if not judged.accepted:
                return "rejected at the validation stage"
        rest = self._scores(ctx, [i for i in val_ids if i not in staged], child_dir)
        val = {i: {**staged, **rest}[i] for i in val_ids}
        child = {"id": record["candidate"], "parent": parent["id"], "generation": record["generation"],
                 "files": child_files, "val": val}
        state["pool"].append(child)
        frontier.add(*_helix(child))
        record["child_val_mean"] = _mean(val)
        return f"accepted as {child['id']}"

    # --- the mutation ----------------------------------------------------------------------------------------------
    def _mutate(self, ctx: StepContext, p: dict, parent: dict, records: list[dict], start: str, usage: list) \
            -> StepResult:
        """One mutator session over the adapter (the parent's repository), as HELIX's `mutate` runs its backend: the
        prompt (helix.mutator.build_mutation_prompt) in a file, the session launched with the one line naming it.
        Training State (`start`, its text) is out of the session's view while it runs, and written back after it."""
        from helix.mutator import build_mutation_prompt
        from helix.population import EvalResult
        try:
            reaas, prune = self._reaas(ctx, p)
        except Exception as exc:    # noqa: BLE001 — the service gone, a workspace it refused: HELIX's failed mutation
            return StepResult("failed", f"the simulator workspaces could not be made: {type(exc).__name__}: "
                                        f"{exc}"[:300])
        try:
            scores = {r["id"]: _score(r) for r in records}
            evaluated = EvalResult(candidate_id=parent["id"], scores={"success": _mean(scores)}, asi={},
                                   instance_scores=scores, per_example_side_info=[side_info(r) for r in records])
            background = "\n\n".join(t for t in (self._text(ctx, p.get("background")),
                                                 self._workspace(ctx, reaas)) if t)
            turns = p.get("max_turns")
            prompt = build_mutation_prompt(self._text(ctx, p["objective"]), evaluated, background or None,
                                           int(turns) if turns else None)
            path = ctx.workspace.scratch / PROMPT
            path.write_text(prompt)
            (ctx.workspace.output / "mutation_prompt.md").write_text(prompt)
            launch = ctx.workspace.scratch / "launch.md"
            launch.write_text(LAUNCH.format(prompt=self._inside(ctx, str(path))) + "\n")
            params = {**ctx.params, "prompt": str(launch)}
            backend = p.get("backend", "codex")
            if backend == "claude" and turns and "--max-turns" not in [str(a) for a in p.get("args") or []]:
                params["args"] = [*(p.get("args") or []), "--max-turns", str(int(turns))]   # HELIX's hard cap
            home = ctx.workspace.scratch / "agent_home"          # fresh: no earlier generation's sessions
            self._session = {"writable": [r["workspace"] for r in reaas], "home": home,
                             "env": {"ASPIRE_SIM_URL": os.environ["ASPIRE_SIM_URL"]} if reaas else {}}
            # Training State holds the validation scores: out of the session's view while it runs. Nothing the session
            # leaves in the state directory is kept (it would reach later generations' sessions): Training State is
            # written back alone after it. The session needs no training receipt either.
            _remove(ctx.workspace.adapter / RECEIPT)
            _empty(ctx.workspace.state)
            try:
                result = AgentEvolver.step(self, dataclasses.replace(ctx, params=params, session=None))
                usage.extend(result.usage)             # charge the completed session even if cleanup raises
            finally:
                # Everything in this directory now belongs to the session. Discard it before
                # restoring the in-memory copy. There is no trusted file here to replace.
                _empty(ctx.workspace.state)
                with (ctx.workspace.state / STATE).open("x") as stream:
                    stream.write(start)
            if result.status == "failed" and backend == "claude" and \
                    max_turns_reached(ctx.workspace.output / "agent-claude.jsonl") and \
                    not (ctx.cancel is not None and ctx.cancel.is_set()):
                result = dataclasses.replace(result, status="done", summary="the session reached its turn limit")
            return result
        finally:
            self._session = None
            prune()

    def settings(self, ctx, backend: str) -> dict:
        """The Base Agent's settings, as the Agent Evolvers', with a fresh agent home, the simulator workspaces
        writable at their own paths and the simulator service's URL in the session's environment (its loopback port
        is forwarded into the sandbox)."""
        s = super().settings(ctx, backend)
        extra = getattr(self, "_session", None) or {}
        if extra.get("home"):
            s["home"] = extra["home"]
        if extra.get("writable"):
            s["writable"] = [*(s.get("writable") or []), *map(str, extra["writable"])]
        if extra.get("env"):
            s["env"] = {**s["env"], **extra["env"]}
        return s

    def _reaas(self, ctx: StepContext, p: dict):
        """The robot environment as a service for one mutation (RHO's REaaS): a fresh workspace per training task,
        made where the simulator service serves sessions (<reaas.root>/rho-mutator/<row id>-<hex>/work) and registered
        by the engine's own `prepare` on the task's REaaS row (its training seeds), with `bin/bundle` beside
        `bin/sim`; and the function that prunes their runs' media afterwards. ([], a no-op) without `reaas`."""
        cfg = p.get("reaas") or {}
        if not cfg:
            return [], lambda: None
        if not os.environ.get("ASPIRE_SIM_URL"):
            raise RuntimeError("evolver.params.reaas needs ASPIRE_SIM_URL, the simulator service (launch.sh)")
        eng = _engine(str(self._path(ctx, cfg["engine"])))
        rows = [json.loads(line) for line in self._path(ctx, cfg["rows"]).read_text().splitlines() if line.strip()]
        root = self._path(ctx, cfg["root"]) / "rho-mutator"
        params = {k: cfg.get(k) for k in ("aspire_root", "aspire_docs", "max_steps")}
        hexa = secrets.token_hex(4)
        bundler = self._inside(ctx, str(ctx.workspace.adapter / ".hermit" / "bundle.py"), absolute=True)
        adapter = self._inside(ctx, str(ctx.workspace.adapter), absolute=True)
        made, rollouts = [], []

        def prune():
            for rollout in rollouts:
                eng.prune(rollout)
        try:
            for row in rows:
                rollout = root / f"{row['id']}-{hexa}"
                work = rollout / "work"
                work.mkdir(parents=True)
                rollouts.append(rollout)
                eng.prepare(row, work, params, Path(ctx.base or "."))
                wrapper = work / "bin" / "bundle"
                wrapper.write_text("#!/bin/sh\n# bin/bundle FILE: the policy repository as the one program the harness "
                                   "runs (the adapter's .hermit/bundle.py)\n"
                                   f"exec {shlex.quote(sys.executable)} {shlex.quote(bundler)} {shlex.quote(adapter)} "
                                   "\"$@\"\n")
                wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                made.append({"task": row.get("group") or row["id"], "seeds": ranges(row.get("debug_seeds")),
                             "workspace": work})
        except BaseException:
            prune()
            raise
        return made, prune

    def _workspace(self, ctx, reaas: list[dict]) -> str:
        """The prompt's own background: where the repository is and how it is run, and the REaaS."""
        if reaas:
            lines = ["Each training task has a simulator workspace of its own: the simulator service runs programs on "
                     "that task's training seeds there, each run from the seed's own reset, and refuses every other "
                     "seed. In a workspace:", "",
                     "    bin/bundle program.py                       # the repository as the one program the harness runs",
                     "    bin/sim run-batch --seeds <seeds> --program program.py --output-root runs/<name> [--no-videos]",
                     "    bin/sim run --seed <seed> --program probe.py --output-root runs/<name>   # one episode",
                     "    bin/sim validate --program program.py        # the harness's static check only", "",
                     "Programs and output roots are paths inside the workspace. A run leaves, per episode, its outcome, "
                     "the trace of every API call the program made and keyframes under its output root "
                     "(docs/run-artifacts.md), and a results.jsonl. A probe program (one that calls a single primitive "
                     "and prints what it returns) is how to look at a scene: docs/task-exploration.md and "
                     "scripts/scene_snapshot.py are a procedure for it. docs/api-reference.md is the API and its rules, "
                     "and docs/ also holds the benchmark's page.", "",
                     "| task | training seeds | workspace |", "|---|---|---|"]
            lines += [f"| {r['task']} | {r['seeds']} | `{r['workspace']}` |" for r in reaas]
            env = "\n".join(lines)
        else:
            env = "No simulator is available to you in this run: the diagnostics above are your evidence."
        text = (HERE / "prompts" / "workspace.md").read_text()
        return text.format(adapter=self._inside(ctx, str(ctx.workspace.adapter)), reaas=env).strip()

    # --- helpers ---------------------------------------------------------------------------------------------------
    @staticmethod
    def _inside(ctx, text: str, absolute: bool = False) -> str:
        """Host paths in `text` as the learner's sandbox shows them: relative to its working directory (as the Base
        Agent spells its prompt), or by their absolute names inside."""
        sandbox = ctx.sandbox
        if sandbox is None or not getattr(sandbox, "enabled", False) or not hasattr(sandbox, "translate"):
            return text
        return sandbox.translate(text) if absolute else sandbox.relative(text)

    def _close(self, ctx, p, state, rng, frontier, sampler, record, usage) -> StepResult:
        """Plan the next generation (or stop), write its parent into the adapter, save the state; the call's result.
        The summary becomes the adapter's commit message, which the next sessions can read: it names the generation's
        outcome but no validation score (the report and `extra` do)."""
        gen = int(state["generation"])
        best = frontier.best()
        best_mean = _mean(next(c for c in state["pool"] if c["id"] == best.id)["val"])
        stop = None
        if p.get("max_generations") is not None and gen >= int(p["max_generations"]):
            stop = f"max_generations {int(p['max_generations'])} reached"
        elif p.get("stop_at_score") is not None and best_mean >= float(p["stop_at_score"]):
            stop = f"a validation mean reached stop_at_score {float(p['stop_at_score']):g}"
        pool = {c["id"]: c for c in state["pool"]}
        next_tasks = None
        if stop is None:
            from helix.candidate_selector import select_candidate
            counter = _Counter(int(state["i"]) + 1)          # advance_proposal_counter: once per generation
            chosen = select_candidate(p["candidate_selection_strategy"], frontier, rng,
                                      epsilon=p.get("candidate_selection_epsilon"),
                                      top_k=p.get("candidate_selection_top_k"))
            batch = sampler.next_minibatch_ids(_Loader(state["train_ids"]), counter)
            remaining = list(ctx.progress.remaining) if ctx.progress else []
            next_tasks, adjusted = within(list(batch), remaining, str(p["group_key_separator"]))
            state["i"] = counter.i
            state["mutations"] = int(state["mutations"]) + 1       # next_mutation_id: allocated with the plan
            state["plan"] = {"generation": gen + 1, "parent": chosen.id, "minibatch": next_tasks,
                             "candidate": f"g{gen + 1}-s{state['mutations']}",
                             **({"sampled": list(batch), "adjusted": adjusted} if adjusted else {})}
            write_repository(ctx.workspace.adapter, pool[chosen.id]["files"])
            record["next"] = state["plan"]
        else:
            state["stopped"] = stop
            state["plan"] = None
            write_repository(ctx.workspace.adapter, pool[best.id]["files"])
        state["rng"] = rng_state(rng)
        state["sampler"] = sampler_state(sampler)
        state["steps"].append(record)
        tail = f"generation {gen + 1}: parent {state['plan']['parent']}" if state["plan"] else f"stopped: {stop}"
        summary = f"generation {gen}: {record['outcome']}; {tail}" if gen else f"{record['outcome']}; {tail}"
        report = [summary, "", f"best validation mean: {best_mean:.4f} ({best.id}), {len(state['pool'])} candidates"]
        report += [record["report"]] if record.get("report") else []
        report += [f"child validation mean: {record['child_val_mean']:.4f}"] if "child_val_mean" in record else []
        # Replace the report rather than following a path left by the mutator. Commit state last.
        path = ctx.workspace.output / "report.md"
        tmp = path.with_suffix(".md.tmp")
        _remove(tmp)
        tmp.write_text("\n".join(report) + "\n")
        os.replace(tmp, path)
        self._save(ctx, state)
        return StepResult("stop" if stop else "done", summary[:300], usage=usage, next_tasks=next_tasks,
                          extra={"generation": gen, "pool_size": len(state["pool"]), "parent": record.get("parent"),
                                 "best": best.id, "best_val_mean": best_mean,
                                 **({"child_val_mean": record["child_val_mean"]} if "child_val_mean" in record
                                    else {})})

    @staticmethod
    def _val_ids(ctx) -> list[str]:
        if ctx.access.validation is None:
            return []
        lines = (ctx.access.validation / "tasks.jsonl").read_text().splitlines()
        return [json.loads(line)["id"] for line in lines if line.strip()]

    @staticmethod
    def _records(ctx, order: list[str]) -> list[dict]:
        """The step's rollout records, in the minibatch's order where they are its instances."""
        tasks = ctx.workspace.learning_material / "current" / "tasks"
        records = [json.loads(f.read_text()) for f in sorted(tasks.glob("*.json"))] if tasks.is_dir() else []
        rank = {tid: i for i, tid in enumerate(order)}
        return sorted(records, key=lambda r: (rank.get(r["id"], len(rank)), r["id"]))

    @staticmethod
    def _scores(ctx, task_ids: list, adapter: Path | None = None) -> dict[str, float]:
        """run_agent's scores of `task_ids` (the working copy without `adapter`), in the order given. A run that
        failed (`_failed`) has no score of the program: RunsFailed, as HELIX's evaluation that raises."""
        if not task_ids:
            return {}
        args = {"task_ids": list(task_ids)} | ({"adapter": str(adapter)} if adapter else {})
        got = {r["id"]: r for r in ctx.tools["run_agent"](**args)["results"]}
        missing = [t for t in task_ids if t not in got]
        if missing:
            raise RuntimeError(f"run_agent returned no result for {missing[:5]}")
        failed = [got[t] for t in task_ids if _failed(got[t])]
        if failed:
            raise RunsFailed(_failures(failed, len(task_ids)))
        return {t: _score(got[t]) for t in task_ids}

    def _undo(self, ctx, saved: dict, start: str) -> str | None:
        """After the generation: the adapter as it was (the parent, from its snapshot), the state directory holding
        Training State alone, as it was at the step's start (`_close` writes the next); why not, when that failed."""
        errors = []
        try:
            path = ctx.workspace.state / STATE
            # A failed atomic replacement already left the old frontier intact. Never
            # unlink it to retry a write that may still be failing.
            if path.is_symlink() or not path.is_file() or path.read_text() != start:
                self._write(ctx, start)
        except OSError as exc:
            errors.append(f"Training State could not be written back: {type(exc).__name__}: {exc}")
        try:
            _restore(ctx.workspace.adapter, saved)
        except OSError as exc:
            errors.append(f"the adapter could not be restored: {type(exc).__name__}: {exc}")
        return "; ".join(errors)[:300] or None

    @staticmethod
    def _load(ctx) -> dict | None:
        path = ctx.workspace.state / STATE
        if not path.is_file() or path.is_symlink():
            return None
        state = json.loads(path.read_text())
        if "receipt" not in state:                     # original checkpoints
            return state
        receipt = ctx.workspace.adapter / RECEIPT
        committed = receipt.read_text() if not receipt.is_symlink() and receipt.is_file() else None
        if state["receipt"] == committed:
            return state
        previous = state.get("previous")
        if previous and previous.get("receipt") != committed:
            raise RuntimeError("no RHO checkpoint matches the committed adapter")
        return previous

    @classmethod
    def _save(cls, ctx, state: dict) -> None:
        cls._write(ctx, json.dumps(state, ensure_ascii=False))

    @staticmethod
    def _write(ctx, text: str) -> None:
        path = ctx.workspace.state / STATE
        tmp = path.with_name(path.name + ".tmp")
        _remove(tmp)                                 # whatever is there (a session's leftover: even a folder)
        try:
            tmp.write_text(text)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _program(adapter: Path) -> str:
    """The adapter's repository as the one program the harness runs (the template's bundler, as the policy's)."""
    from hermit.agent.evolver.methods.rho.policy import bundler
    return bundler().bundle_text(Path(adapter))


def _engine(path: str):
    """The engine's task functions (its utils/agent/task.py), loaded from their own folder once."""
    name = f"_rho_engine_{abs(hash(path))}"
    if name not in sys.modules:
        module_path = Path(path)
        if str(module_path.parent) not in sys.path:
            sys.path.insert(0, str(module_path.parent))
        spec = importlib.util.spec_from_file_location(name, module_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]
