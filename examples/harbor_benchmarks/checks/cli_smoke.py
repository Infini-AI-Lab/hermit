"""Call the real hermit eval CLI using a deterministic, model-free agent."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml
from hermit.agent.acting import Agent
from hermit.task import RunOutput
from verdict import require_score


class Control(Agent):
    supports = ("context",)

    def run(self, task, adapter, environment=None):
        if task["id"] != "abc387_a" or adapter is not None:
            raise ValueError("this control only solves the ABC 387 A smoke task")
        result = environment.exec(["sh", "-c", "echo 'print(sum(map(int,input().split()))**2)' > /app/solution.py"])
        if result.code:
            raise RuntimeError(result.output)
        return RunOutput(output="Submitted", tokens=0, cost_usd=0.0)


def test_cli(bundle, best_effort=False):
    cfg = yaml.safe_load((bundle / "run.yaml").read_text())
    if (bundle / cfg["data"]["test"]).read_text().splitlines() != ["abc387_a"]:
        raise ValueError("expected the three-date LiveCodeBench bundle")
    cfg["agent"] = {"name": f"{Path(__file__).resolve()}:Control", "concurrency": 1}
    if best_effort:
        # Like the offline teaching example, only for this trusted, fixed
        # --adapter none control. No learner, model or adapter code runs.
        cfg["sandbox"] = {"enforce": "best_effort"}
    cfg.pop("llm", None)
    cfg["evolver"] = {"name": "eval-only"}
    cfg["trainer"]["run_name"] = "cli-smoke"
    cfg["environment"]["harbor"]["infra_retries"] = 0
    with tempfile.NamedTemporaryFile("w", dir=bundle, suffix=".yaml") as f:
        yaml.safe_dump(cfg, f)
        f.flush()
        subprocess.run([sys.executable, "-m", "hermit", "eval", "--config", f.name,
                        "--adapter", "none"], check=True)
    output = bundle / "runs/cli-smoke/eval/none"
    stats = json.loads((output / "summary.json").read_text())
    require_score(json.loads((output / "results.jsonl").read_text()), 1)
    if (stats["errors"], stats["tasks"], stats["mean_score"]) != (0, 1, 1.0):
        raise AssertionError(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--best-effort", action="store_true",
                        help="allow this fixed control to run without host bubblewrap")
    args = parser.parse_args()
    test_cli(args.bundle.resolve(), args.best_effort)
