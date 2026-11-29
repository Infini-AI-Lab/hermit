"""The engine's judge (../../cap_harness/utils/benchmark/judge.py) for CaP-Agent0's trial rows: its score, unless its
rerun did not judge the program, and each scored run's images removed afterwards.

- A rerun that ran no episode (an infrastructure end, the actor's INFRA: no termination reason, `harness_error`,
  `user_interrupt`, or no run directory), or a refusal of the program the trial itself ran (the trial's turns ran it
  in the same engine), is the judge's failure, not the program's: it raises, and the Trainer records the row as a
  judge error (`judge_error`) instead of a score of 0. The engine's judge counts only `task_success` and would score
  such a rerun 0 with status ok: a successful trial would then leave the paper setting's pool, and a validation
  run would count as a real 0 rather than be run again.
- A row is one episode and a test split thousands of them, and an episode's keyframes are tens of megabytes: the
  scores, the records and the traces stay, the images go. CAP_AGENT0_KEEP_MEDIA=1 keeps them."""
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
            for media in stage2.glob(f"{task['id']}-*/runs/*/media"):
                shutil.rmtree(media, ignore_errors=True)


def not_judged(task: dict, output, stage2: Path) -> str | None:
    """Why the engine judge's rerun of the trial's program (its stage2.json) is no verdict on it, or None."""
    facts = (output.extra or {}).get("task") or {}
    program = facts.get("fix_code")
    if facts.get("not_scored") or not program or not engine_judge.sim.seeds_of(task.get("eval_seeds")):
        return None                                    # nothing was rerun: the engine judge's own 0
    folder = stage2 / f"{task['id']}-{hashlib.sha256(program.encode()).hexdigest()[:12]}"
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
