"""DeepSWE's judge: the verdict of Harbor's verifier in the task's environment (hermit.task.verify.environment), with
the verifier's own crash never taken for the agent's score.

DeepSWE's verifier (each task's `tests/test.sh` and `tests/grader.py`) writes `reward.json` with the reward, 1 when
every test the change must make pass passes and none it must keep passing breaks, else 0, and the counts beside it
(`f2p_passed`, `f2p_total`, `p2p_passed`, `p2p_total`). When the grader itself fails before it writes that file (an
infrastructure error, in its own words), the script's exit trap writes `reward.txt` = -1, its crash sentinel: no test
was graded. Read as a reward, that would be a score of -1 in every mean. Here it is no score (`Unscored`, as the
environment judge refuses a trial whose environment failed), so the run records a failed run, which `python -m
hermit.harbor.report` counts as infra, apart from the scored trials its pass@1 is over, and `hermit eval`'s
`mean_score` counts as 0. The run does not run that trial again by itself (its environment's verdict was the
verifier's, not an infra one). For a score in its place, run the agent on its row again (a new attempt, not a regrade):
`hermit eval` with the eval's own `--adapter` (none, or the same adapter directory), `data.test` a file that names the
row, `eval.repeats=1` (one rerun for each repeat the row crashed in), and a `trainer.run_name` and
`environment.harbor.jobs_dir` of each rerun's own (a run name already used would make it write over that run's records,
results.jsonl and summary.json). The eval's folder still counts the trial as infra; the rerun's folder holds its score.

    judge:
      path: ../utils/judge.py
"""
from __future__ import annotations

from hermit.task.verify import Unscored, environment

CRASHED = -1.0          # what DeepSWE's test.sh writes when its grader crashed (tests/test.sh's EXIT trap)


def score(task: dict, output) -> dict:
    verdict = environment(task, output)                 # an infra trial: Unscored, raised before any reward is read
    raw = ((output.extra or {}).get("verified") or {}).get("reward")
    if raw is not None and float(raw) == CRASHED:
        raise Unscored("DeepSWE's verifier wrote reward -1, its sentinel for a grader that crashed before it graded "
                       "any test: not the agent's result, no score")
    return {"score": verdict.score, "feedback": verdict.feedback, **verdict.extra}
