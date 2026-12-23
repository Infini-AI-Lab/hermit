"""Check the prepared splits, both eval configs, hooks and host judges without starting a CLI or calling a model."""
from __future__ import annotations

import argparse
from pathlib import Path

from benchmark import splits_at
from hermit.common import load_callable
from hermit.config import Config
from hermit.isolate import judge_for
from hermit.task import Benchmark


def check(folder: Path) -> None:
    root = folder / "utils/benchmark"
    splits = splits_at(root)
    expected = {tid for ids in splits.values() for tid in ids}
    if not (root / "tasks").is_dir():
        raise ValueError("Run utils/benchmark/prepare.py first")
    for profile in ("codex", "claude"):
        config = Config.load(folder / "baseline" / f"{profile}.yaml")
        bench = Benchmark.from_config(config)
        if set(bench.tasks) != expected or bench.overlaps():
            raise ValueError("Check the task directories and split files")
        params = config.data["agent"]["params"]
        if params.get("answer"):
            hook = load_callable(params["answer"], config.base)
            if hook(r"\boxed{marker}", {})["answer"] != "marker":
                raise ValueError("Answer hook failed")
        judge_for(config, None)  # validates all private rows on import, without sending a judge request
        for task in bench.tasks.values():
            row = task.public
            if not row["instruction"] or row["network"]["agent"] != "no-network":
                raise ValueError("Missing instruction or unexpected network policy")
            if row["agent_timeout_sec"]:
                raise ValueError("A task's own time limit counts waits for the plan. Run prepare.py again.")
        print(f"{folder.name}/{profile}: {len(expected)} tasks, {len(bench.split('test'))} default test tasks")
    print("Splits:", {name: len(ids) for name, ids in sorted(splits.items())})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    examples = Path(__file__).resolve().parents[1]
    names = ("aime", "math500", "livemathbench")
    parser.add_argument("benchmark", choices=[name for name in names if (examples / name).is_dir()])
    args = parser.parse_args()
    check(examples / args.benchmark)
