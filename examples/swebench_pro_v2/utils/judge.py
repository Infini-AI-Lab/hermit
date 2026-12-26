"""SWE-bench Pro V2's judge: the verdict of Harbor's verifier in the task's environment (hermit.task.verify.environment),
with a change that was never collected not taken for the agent's score.

The task's collect command (utils/patches.py, COLLECT) writes the agent's change as model.patch, or, when it could not
collect it (no repository, a reflog whose first entry names no commit, a git step failing) or was stopped before it
finished (Harbor's timeout), `collect-failed` instead; a command that never ran leaves neither. Harbor runs collect
commands best-effort, so the verifier reads what arrived: without a patch, or with one against another commit than the
fresh container's HEAD, it grades nothing and writes reward.json with `collect_failed` (utils/patches.py, APPLY). Read
as a reward, that would be the agent's 0, as if it had changed nothing. Here it is no score (`Unscored`, as the
environment judge refuses a trial whose environment failed), so the run records a failed run, which `python -m
hermit.harbor.report` counts as infra, apart from the scored trials its pass@1 is over, and `hermit eval`'s `mean_score`
counts as 0.

    judge:
      path: ../utils/judge.py
"""
from __future__ import annotations

from hermit.task.verify import Unscored, environment


def score(task: dict, output) -> dict:
    verdict = environment(task, output)                 # an infra trial: Unscored, raised before any reward is read
    rewards = ((output.extra or {}).get("verified") or {}).get("rewards") or {}
    if rewards.get("collect_failed"):
        raise Unscored("the agent's change could not be collected from its container (the verifier's collect_failed): "
                       "not the agent's result, no score")
    return {"score": verdict.score, "feedback": verdict.feedback, **verdict.extra}
