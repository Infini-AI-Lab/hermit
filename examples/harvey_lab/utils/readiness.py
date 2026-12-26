"""Offline LAB workload estimates and a restricted training-score export."""
import argparse
import hashlib
import json
from pathlib import Path

from examples.harvey_lab.utils.metrics import ADAPTER_FAILURES, complete_rewards, summarize
from examples.harvey_lab.utils.prepare import HERE, LOCK, task_id
from examples.harvey_lab.utils.sampling import catalog, coverage, sample


def training_ids():
    data = (HERE / "splits/train.txt").read_bytes()
    if hashlib.sha256(data).hexdigest() != LOCK["split_sha256"]["train.txt"]:
        raise ValueError("training manifest changed")
    return set(data.decode().splitlines())


def training_scores(rows):
    """Validate the entire batch before emitting any learner-visible data."""
    allowed = training_ids()
    rows = list(rows)
    if any(row["id"] not in allowed for row in rows):
        raise ValueError("only locked training tasks may be exported")
    summarize(rows)
    safe = []
    for row in rows:
        if row["status"] != "ok" or (row.get("outcome") or {}).get("unscored"):
            continue
        extra = (row.get("judge") or {}).get("extra", {})
        if extra.get("failure_cause") in ADAPTER_FAILURES:
            safe.append({"id": row["id"], "reward": 0.0, "criterion_rate": 0.0})
            continue
        values = extra.get("rewards")
        if not complete_rewards(values):
            continue
        if set(values) != {"reward", "criterion_rate", "criteria", "judges"}:
            raise ValueError("unexpected reward fields")
        safe.append({"id": row["id"], "reward": float(values["reward"]),
                     "criterion_rate": float(values["criterion_rate"])})
    return safe


def workload(root):
    inputs = catalog(root)
    splits = sample(inputs, LOCK["sample_size"], LOCK["seed"])
    for split, names in {**splits, **coverage(inputs, splits)}.items():
        sizes = {task_id(name): len(json.loads((root / "tasks" / name / "task.json").read_bytes())["criteria"])
                 for name in names}
        smallest = min(sizes, key=lambda key: (sizes[key], key))
        yield {"split": split, "tasks": len(names), "single": sum(sizes.values()),
               "dual": 2 * sum(sizes.values()), "smallest_id": smallest, "minimum": sizes[smallest],
               "maximum": max(sizes.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--estimate", type=Path, help="pinned LAB checkout")
    source.add_argument("--training-scores", type=Path, help="private training results.jsonl")
    args = parser.parse_args()
    if args.estimate:
        print(json.dumps(list(workload(args.estimate)), indent=2))
    else:
        with args.training_scores.open() as stream:
            for record in training_scores(map(json.loads, stream)):
                print(json.dumps(record, allow_nan=False))
