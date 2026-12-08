"""Load the Terminal-Bench 4.0 baseline against its checked-in release lock and evaluation rows."""
import json
from pathlib import Path

from hermit.config import Config


def test_the_freehand_baseline_covers_62_distinct_release_tasks_in_each_of_five_rounds():
    example = Path(__file__).resolve().parents[2]
    config = Config.load(example / "baseline/freehand.yaml")
    lock = json.loads((example / "utils/dataset.lock").read_text())
    ids = config.path(config.data["data"]["test"]).read_text().splitlines()
    excluded = {"formal-crypto", "fp8-rmsnorm-gemm", "jax-speedrun-gpu", "math-eval-grader"}
    assert lock["source"]["ref"] == "terminal-bench/terminal-bench@4.0.0"
    assert len(lock["tasks"]) == 66 and len(ids) == len(set(ids)) == 62
    assert set(ids) == set(lock["tasks"]) - excluded
    assert config.data["eval"]["repeats"] == 5 and config.data["agent"]["name"] == "freehand"
    model = config.data["agent"]["params"]["model"]
    assert model["ref"] == "fireworks/accounts/fireworks/models/deepseek-v4p1-flash"
    assert model["extra_body"]["reasoning_effort"] == "high"
