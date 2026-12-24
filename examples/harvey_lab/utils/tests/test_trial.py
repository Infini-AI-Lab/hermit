"""Real Docker Harbor trials on one LAB export, with a scripted agent and a mock two-file judge.

Set HARVEY_LAB_SNAPSHOT to the verified v1.4.0 export and run pytest --integration -s on this file.
Requires Harbor 0.25.0 in the pytest environment and the python:3.13-slim base image.
"""
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from examples.harvey_lab.utils.prepare import convert, discover
from hermit.common import RunOutput
from hermit.environment.harbor import HarborEnvironments
from hermit.task.directory import tasks_of
from hermit.task.verify import Unscored, environment

TRIAL = Path(__file__).parent / "trial"
MATTER = "corporate-ma/review-data-room-red-flag-review"


@pytest.fixture(scope="module")
def matter(tmp_path_factory):
    snapshot = os.environ.get("HARVEY_LAB_SNAPSHOT")
    if not snapshot:
        pytest.skip("set HARVEY_LAB_SNAPSHOT to a verified export")
    source = Path(snapshot) / "tasks" / MATTER
    assert not source.is_symlink() and list(discover(source)) == [source]
    stage = tmp_path_factory.mktemp("lab")
    convert(source, MATTER, stage)
    task, = tasks_of(stage).values()
    directory = stage / task.id
    shutil.copyfile(TRIAL / "Dockerfile", directory / "environment/Dockerfile")
    for name in ("test.sh", "judge.py"):
        shutil.copyfile(TRIAL / name, directory / "tests" / name)
    config = directory / "task.toml"
    config.write_text(config.read_text().replace("[agent]\n", '[agent]\nuser = "10001"\n'))
    return directory


@pytest.mark.integration
@pytest.mark.parametrize("case,passed", [("success", 2), ("missing", 1), ("wrong", 1), ("error", None)])
def test_separate_verifier_receives_only_the_submission_and_hermit_scores_or_abstains(matter, tmp_path, case, passed):
    task, = tasks_of(matter).values()
    owner = HarborEnvironments({
        "harbor": str(Path(sys.executable).with_name("harbor")),
        "tasks_dir": str(matter.parent),
        "jobs_dir": str(tmp_path),
        "verifier": {"env": {"LAB_MOCK_KEY": "synthetic-only", "LAB_CASE": case}},
        "verifier_timeout": "infra",
        "disk_gate_wait_s": 5,
    }, base=tmp_path)
    with owner.session(matter) as session:
        assert session.started["verifier_mode"] == "separate" and not session.network_public
        assert session.instruction.strip() == task.public["instruction"]
        session.upload(TRIAL / "agent.py", "/tmp/agent.py")
        result = session.exec(["python", "/tmp/agent.py", case], stdin=session.instruction, timeout=30)
        assert result.code == 0, result.output
        agent = json.loads(result.output)
        verdict = session.verify()
    assert verdict["verifier_dir"], verdict
    logs = Path(verdict["verifier_dir"])
    verifier = json.loads((logs / "probe.json").read_text())
    assert agent["host"] != verifier["host"]
    assert len(agent["files"]) == (1 if case == "missing" else 2)
    assert agent["files"] == verifier["files"]
    rewards = json.loads((logs / "reward.json").read_text())
    assert rewards == verdict["rewards"]
    print(case, agent, verifier, rewards, verdict["status"], logs)
    output = RunOutput(output={}, extra={"verified": verdict})
    if passed is None:
        assert rewards == {"mock_judge_error": 1}
        assert verdict["status"] == "infra" and verdict["reward"] is None
        with pytest.raises(Unscored):
            environment(task.given(), output)
    else:
        judged = environment(task.given(), output)
        assert judged.extra["status"] == "ok"
        assert judged.score == float(passed == 2)
        assert judged.extra["rewards"] == {"reward": judged.score, "mock_passed": passed,
                                           "mock_fraction": passed / 2}
