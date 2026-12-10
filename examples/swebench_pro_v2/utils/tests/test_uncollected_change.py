"""SWE-bench Pro V2's judge (utils/judge.py:score), as `hermit eval` reaches it: the baseline config through
`Config.load`, its judge loaded as the run loads it (hermit.isolate.judge_for), called by the rollout
(hermit.trainer.rollout._judged) on an output holding the verdict the task's Harbor environment gives
(HarborEnvironments.verdict, from the rewards the patched verifier writes), and the row it records read by
`python -m hermit.harbor.report`. The rewards are those the patched test.sh writes: the release's reward file, or
reward.json with `collect_failed` when the agent's change could not be collected (utils/patches.py, APPLY). Harbor's
command is stood in for (this interpreter); no environment starts, no network."""
from __future__ import annotations

from pathlib import Path
import sys
import time

import pytest

from hermit.common import RunOutput
from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.harbor import report
from hermit.isolate import judge_for
from hermit.task import Task
from hermit.task.verify import judge_verifier
from hermit.trainer.rollout import _judged

EXAMPLE = Path(__file__).resolve().parents[2]


@pytest.fixture(params=["codex", "claude"])
def judged(request, tmp_path):
    """The row the run records for one trial whose verifier wrote `rewards`, under a baseline config."""
    config = Config.load(EXAMPLE / "baseline" / f"{request.param}.yaml")
    verify = judge_verifier(judge_for(config, pipeline=None))
    environments = HarborEnvironments({**config.data["environment"]["harbor"], "harbor": sys.executable,
                                       "jobs_dir": str(tmp_path / "jobs")}, base=config.base)
    task = Task.from_row({"id": "instance_flipt-io__flipt-518ec324b66a07fdd95464a5e9ca5fe7681ad8f9",
                          "harbor_task": "instance_flipt-io__flipt-518ec324b66a07fdd95464a5e9ca5fe7681ad8f9"})

    def run(rewards: dict) -> dict:
        verified = environments.verdict({"rewards": rewards})
        out = RunOutput(output={"reward": verified["reward"]}, extra={"verified": verified})
        return _judged(task, task.row(), out, verify, time.time())
    return run


def test_a_graded_trial_scores_the_verifiers_reward(judged):
    resolved, unresolved = judged({"reward": 1.0}), judged({"reward": 0.0})
    assert (resolved["status"], resolved["judge"]["score"], report.kind(resolved)) == ("ok", 1.0, "scored")
    assert (unresolved["status"], unresolved["judge"]["score"], report.kind(unresolved)) == ("ok", 0.0, "scored")
    assert report.passed(resolved) is True and report.passed(unresolved) is False


def test_a_change_never_collected_is_no_score_and_the_report_counts_it_apart(judged):
    """Without the judge's check the environment judge scores the verifier's 0 as the agent's, as if it had changed
    nothing; here it is a failed run the report counts as infra, never in pass@1."""
    uncollected = judged({"reward": 0, "collect_failed": 1})
    assert uncollected["status"] == "judge_error" and "Unscored" in uncollected["error"]
    assert report.kind(uncollected) == "infra"
    figures = report.summary([uncollected, judged({"reward": 1.0})])
    assert (figures["scored"], figures["infra"], figures["mean_scored"]) == (1, 1, 1.0)
