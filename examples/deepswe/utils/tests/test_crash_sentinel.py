"""DeepSWE's judge (utils/judge.py:score), as `hermit eval` reaches it: the baseline config through `Config.load`, its
judge loaded as the run loads it (hermit.isolate.judge_for), called by the rollout (hermit.trainer.rollout._judged)
on an output holding the verdict the task's Harbor environment gives (HarborEnvironments.verdict, from the rewards
DeepSWE's verifier writes), and the row it records read by `python -m hermit.harbor.report`. The verdicts are built
from the reward files DeepSWE's test.sh and grader.py write (reward.json with the counts; reward.txt = -1 from the
script's exit trap when the grader crashed). Harbor's command is stood in for (this interpreter); no environment
starts, no network."""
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
    task = Task.from_row({"id": "mashumaro-flattened-dataclass-fields#1",
                          "harbor_task": "mashumaro-flattened-dataclass-fields"})

    def run(rewards: dict) -> dict:
        verified = environments.verdict({"rewards": rewards})
        out = RunOutput(output={"reward": verified["reward"]}, extra={"verified": verified})
        return _judged(task, task.row(), out, verify, time.time())
    return run


def test_a_graded_trial_scores_the_verifiers_binary_reward(judged):
    resolved = judged({"reward": 1, "f2p_total": 23, "f2p_passed": 23, "p2p_total": 122, "p2p_passed": 122})
    assert (resolved["status"], resolved["judge"]["score"], report.kind(resolved)) == ("ok", 1.0, "scored")
    assert report.passed(resolved) is True and report.passed(judged({"reward": 0})) is False
    one_short = judged({"reward": 0, "f2p_total": 23, "f2p_passed": 22, "p2p_total": 122, "p2p_passed": 122})
    assert (one_short["status"], one_short["judge"]["score"], report.kind(one_short)) == ("ok", 0.0, "scored")


def test_a_grader_that_crashed_is_no_score_and_the_report_counts_it_apart(judged):
    """Without the judge's check the environment judge scores the sentinel as the agent's -1, which pulls every mean
    below what the agent earned; here it is a failed run the report counts as infra, never in pass@1."""
    crashed = judged({"reward": -1})
    assert crashed["status"] == "judge_error" and crashed["judge"]["score"] == 0.0
    assert "Unscored" in crashed["error"] and "-1" in crashed["error"]
    assert report.kind(crashed) == "infra"
    figures = report.summary([crashed, judged({"reward": 1})])
    assert (figures["scored"], figures["infra"], figures["mean_scored"]) == (1, 1, 1.0)
