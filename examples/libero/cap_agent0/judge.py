"""The engine's judge (../../cap_harness/utils/benchmark/judge.py) for CaP-Agent0's trial rows: its score, unless its
rerun did not judge the program, and each scored run's images removed afterwards.

- A rerun that ran no episode (an infrastructure end, the actor's INFRA: no termination reason, `harness_error`,
  `user_interrupt`, or no run directory), or a refusal of the program the trial itself ran (the trial's turns ran it
  in the same engine), is the judge's failure, not the program's: it raises, and the Trainer records the row as a
  judge error (`judge_error`) instead of a score of 0. The engine's judge counts only `task_success` and would score
  such a rerun 0 with status ok: a successful trial would then leave the paper setting's pool, and a validation
  run would count as a real 0 rather than be run again.
- A row is one episode and a test split thousands of them, and an episode's keyframes are tens of megabytes: the
  scores, the records and the traces stay, and each run's `media/` goes: every run folder of the rerun (ASPIRE writes
  a run as <output-root>/<seed:04d>/<run-id>/, and leaves the folder of a run it lost with no record) and every run
  directory its stage2.json records. Only a real directory inside the rerun's own folder is removed, reached through
  no link: the confined program could write links there, and the engine's removal of them may have failed (the
  judge then raised, with no stage2.json written). CAP_AGENT0_KEEP_MEDIA=1 keeps the images."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil

ENGINE_JUDGE = Path(__file__).resolve().parents[2] / "cap_harness" / "utils" / "benchmark" / "judge.py"
_spec = importlib.util.spec_from_file_location("_cap_engine_judge", ENGINE_JUDGE)
engine_judge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(engine_judge)

INFRA = (None, "harness_error", "user_interrupt")      # hermit/agent/evolver/methods/cap_agent0/actor.py INFRA


def score(task: dict, output) -> dict:
    stage2 = Path(os.environ.get("ASPIRE_OUT", ".")).resolve() / "stage2"
    try:
        result = engine_judge.score(task, output)
        why = not_judged(task, output, stage2)
        if why:
            raise RuntimeError(why)
        return result
    finally:
        if os.environ.get("CAP_AGENT0_KEEP_MEDIA") != "1":
            prune(task, output, stage2)


def rerun_folder(task: dict, output, stage2: Path) -> Path | None:
    """Where the engine judge reran the trial's program (its stage2/<id>-<digest>/), or None when it reran
    nothing."""
    facts = (output.extra or {}).get("task") or {}
    program = facts.get("fix_code")
    if facts.get("not_scored") or not program or not engine_judge.sim.seeds_of(task.get("eval_seeds")):
        return None                                    # nothing was rerun: the engine judge's own 0
    return stage2 / f"{task['id']}-{hashlib.sha256(program.encode()).hexdigest()[:12]}"


def prune(task: dict, output, stage2: Path) -> None:
    """The images of the rerun's runs: the `media/` of every run folder in its runs/<seed>/<run-id>/ (links left
    out) and of each run directory its stage2.json records, each one only if it is a real directory whose real path
    is inside the rerun's folder."""
    folder = rerun_folder(task, output, stage2)
    if folder is None:
        return
    inside = folder.resolve()
    runs = [run for seed in _real_dirs(folder / "runs") for run in _real_dirs(seed)]
    try:
        records = json.loads((folder / "stage2.json").read_text()).get("records") or []
        runs += [Path(r["run_dir"]) for r in records if r.get("run_dir")]
    except (OSError, ValueError, AttributeError, TypeError):
        pass                                           # no record (the judge raised first): the run folders alone
    for media in dict.fromkeys(run / "media" for run in runs):
        try:                                           # a folder the program made unreadable is passed over
            real = not media.is_symlink() and media.is_dir() and media.resolve().is_relative_to(inside)
        except OSError:
            continue
        if real:
            shutil.rmtree(media, ignore_errors=True)


def _real_dirs(path: Path) -> list[Path]:
    """The directories in `path`, without following a link."""
    try:
        with os.scandir(path) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def not_judged(task: dict, output, stage2: Path) -> str | None:
    """Why the engine judge's rerun of the trial's program (its stage2.json) is no verdict on it, or None."""
    folder = rerun_folder(task, output, stage2)
    if folder is None:
        return None
    try:
        rerun = json.loads((folder / "stage2.json").read_text())
    except (OSError, ValueError) as exc:
        return f"the judge's rerun left no record ({folder / 'stage2.json'}): {exc}"
    if rerun.get("refused"):
        return f"the engine refused, at judging, the program the trial ran: {str(rerun['refused'])[-600:]}"
    failed = [r for r in rerun.get("records") or [] if r.get("termination_reason") in INFRA or not r.get("run_dir")]
    if failed:
        first = failed[0]
        return (f"the judge's rerun ran no episode on seed {first.get('seed')} "
                f"({first.get('termination_reason') or 'no termination reason'}): {str(first.get('error'))[-600:]}")
    return None
