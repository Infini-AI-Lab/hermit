"""The judge, on the host: the session's scored program (the facts its task functions' `collect` returned: the
engine's utils/agent/task.py, or a method's built on it) run once on the task row's held-out seeds (`eval_seeds`),
which no session can run (the simulator service refuses them), and its success rate. A row with an attempt budget
(`max_programs`) counts only a program its budget ran (the simulator service's ledger). A seed counts when ASPIRE's
harness reports task_success (the benchmark's own success check, run after the program finished), within the
session's max_steps. A row may name its seeds for the feedback (`score_label`, default held-out); facts that
withhold their program (`not_scored`: a method's rule) score 0 with that reason. A row with `diagnostics: true` (a
method's training rows: RHO's) also gets the runs' evidence as `side_info`: each seed's outcome and its per-primitive
trace (the engine's sim.digest), for a learner that reads the judge's result rather than a session's files.

The engine's settings come from the launcher's environment: ASPIRE_ROOT (the checkout), ASPIRE_SIM_ENV (the
simulator's environment, a JSON object), ASPIRE_OUT (where the runs go; the service's ledger is its sim-service/)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
import sim  # noqa: E402


def score(task: dict, output) -> dict:
    facts = (output.extra or {}).get("task") or {}
    seeds = sim.seeds_of(task.get("eval_seeds"))
    what = task.get("score_label") or "held-out"       # what the seeds are, in the feedback (a row's own name)
    unseen = facts.get("unseen")
    note = f"; unseen-check {unseen['passed']}/{unseen['total']}" if unseen else ""
    if facts.get("not_scored"):
        return _diagnosed(task, {"score": 0.0, "feedback": str(facts["not_scored"]), "seeds": len(seeds)})
    program = facts.get("fix_code")
    if facts.get("require_outcomes") and not seeds:
        raise RuntimeError("no eval_seeds for the policy, check data.view")
    if not program or not seeds:
        return _diagnosed(task, {"score": 0.0, "feedback": f"0/{len(seeds)} {what} seeds; not scored: "
                                                           f"{'no program' if not program else 'no seeds'}{note}"})
    # A session with an attempt budget (its facts name its workspace): the program must be one its budget ran. A
    # session that runs its programs itself (no workspace: a direct actor) keeps its own count.
    if task.get("max_programs") and facts.get("workspace") and \
            hashlib.sha256(program.encode()).hexdigest() not in _budget(facts["workspace"]):
        return {"score": 0.0, "feedback": "the program is not one of the programs its attempt budget ran",
                "seeds": len(seeds)}
    out = Path(os.environ.get("ASPIRE_OUT", ".")).resolve() / "stage2" / \
        f"{task['id']}-{hashlib.sha256(program.encode()).hexdigest()[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "program.py").write_text(program)
    engine = sim.Engine(os.environ["ASPIRE_ROOT"], env=json.loads(os.environ.get("ASPIRE_SIM_ENV") or "{}"),
                        workers=int(os.environ.get("ASPIRE_WORKERS", 4)), max_steps=facts.get("max_steps"),
                        timeout_s=7200, benchmark=task.get("benchmark") or "robosuite")
    program_path = out / "program.py"
    strict = {"strict": True} if facts.get("require_outcomes") else {}
    refused = engine.validate(program_path, **strict)
    records = [] if refused else engine.run(program_path, suite=task["suite"], seeds=seeds, out=out / "runs",
                                            task_id=int(task.get("task_id", 0)), **strict)
    (out / "stage2.json").write_text(json.dumps({"refused": refused, "records": records}, indent=1))
    # RHO selects policies from these scores. Missing outcomes must take its judge_error path,
    # even for validation rows without diagnostics. A refused program is still a scored failure.
    if facts.get("require_outcomes") and not refused:
        if [r.get("seed") for r in records] != list(seeds):
            raise RuntimeError(f"incomplete simulator results for seeds {seeds}")
        for record in records:
            reason = record.get("termination_reason")
            if not reason or reason in ("harness_error", "user_interrupt"):
                detail = record.get("error") or reason or "no outcome"
                raise RuntimeError(f"simulator failed on seed {record['seed']}: {detail}"[:600])
            if type(record.get("task_success")) is not bool:
                raise RuntimeError(f"simulator returned no boolean success verdict for seed {record['seed']}")
    passed = sum(r["task_success"] for r in records)
    return _diagnosed(task, {"score": passed / len(seeds),
                             "feedback": f"{passed}/{len(seeds)} {what} seeds{note}" +
                                         (f"; refused: {refused}" if refused else ""),
                             "passed": passed, "seeds": len(seeds)}, records, refused)


def _diagnosed(task: dict, result: dict, records=(), refused=None) -> dict:
    """The result with the runs' evidence as `side_info`, for a row that asks for it (`diagnostics: true`): the
    feedback, whether the task was completed (a row of one seed), the harness's refusal, and per seed its outcome and
    per-primitive trace (sim.digest). Evidence that cannot be read is named as such: it never changes the score."""
    if not task.get("diagnostics"):
        return result
    info = {"feedback": result["feedback"]}
    if len(records) == 1:
        info["task_completed"] = bool(records[0].get("task_success"))
    if refused:
        info["refused"] = refused
    for r in records:
        try:
            trace = sim.digest(r)
        except Exception as exc:                        # noqa: BLE001 — the score stands without its trace
            trace = f"(no trace: {type(exc).__name__}: {exc})"
        outcome = ("task_success", "program_ok", "termination_reason", "steps_executed", "error")
        info[f"seed {r.get('seed')}"] = {"outcome": {k: r.get(k) for k in outcome if k in r}, "trace": trace}
    return {**result, "side_info": info}


def _budget(workspace) -> list[str]:
    """The digests of the programs a session ran within its budget (the simulator service's ledger)."""
    ledger = Path(os.environ.get("ASPIRE_OUT", ".")).resolve() / "sim-service" / "ledger.json"
    try:
        return list((json.loads(ledger.read_text()).get(str(workspace)) or {}).get("programs") or [])
    except (OSError, ValueError):
        return []
