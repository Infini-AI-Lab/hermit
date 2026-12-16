"""The judge, on the host: what the RATs actor returned (hermit/agent/evolver/methods/rats/actor.py).

- An exec row (validation, test) scores the share of its trials that LIBERO's own check passed in RATs' process:
  RATs' Verifier counts its native vote alone there (task_completed, or reward >= 0.99, behind RATs' gate that the
  program ran; the runner's seam 4, what RATs' docs set RATS_VERIFIER_STRICT_BENCHMARK=1 for), and a trial counts when
  RATs' verdict and its last verification's native check both say success; a trial that never ran (RATs crashed, the
  row timed out) counts as failed.
- A play row scores 1 when RATs judged its self-proposed task solved, else 0: RATs' play success rate, a record of
  play (the Evolver applies every iteration's update, as RATs does), not an objective.

The flags come from RATs' own process, which also runs the generated programs: the trust of RATs' own evaluation
(docs/methods/rats.md, "Evaluation")."""
from __future__ import annotations


def score(task: dict, output) -> dict:
    out = getattr(output, "output", output)
    if not isinstance(out, dict):
        return {"score": 0.0, "feedback": "the RATs actor returned no result"}
    error = out.get("error")
    note = f"; RATs: {str(error)[:300]}" if error else ""
    if out.get("mode") == "play":
        if out.get("iteration") is None:
            return {"score": 0.0, "feedback": f"the play iteration did not run{note}"}
        task_text = f" {out['task']!r}" if out.get("task") else ""
        learned = out.get("skills_learned") or []
        return {"score": 1.0 if out.get("success") else 0.0,
                "feedback": f"play iteration {out['iteration']}:{task_text} "
                            f"{'solved' if out.get('success') else 'not solved'}"
                            + (f"; skills learned: {', '.join(map(str, learned))}" if learned else "") + note,
                "iteration": out["iteration"], "state": bool(out.get("state"))}
    trials = int(out.get("trials") or task.get("trials") or 0)
    if trials <= 0:
        return {"score": 0.0, "feedback": f"no trials{note}"}
    successes = int(out.get("successes") or 0)
    ran = int(out.get("ran") or 0)
    first = int(task.get("first_state", 0))
    return {"score": successes / trials,
            "feedback": f"{successes}/{trials} trials in init states {first}-{first + trials - 1}"
                        + (f" ({trials - ran} did not run)" if ran < trials else "") + note,
            "successes": successes, "trials": trials, "ran": ran}
