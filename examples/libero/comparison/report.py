"""List the saved LIBERO-Pro instances or check and summarize one CSV per configuration."""

import argparse
import csv
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sys

import yaml


def instances(evaluation):
    """One state across all tasks before moving to the next state."""
    for state in evaluation["state_indices"]:
        for change in evaluation["perturbations"]:
            for suite in evaluation["suites"]:
                for task in range(evaluation["tasks_per_suite"]):
                    yield f"{suite}_{change}", task, state


def episodes(source):
    columns = {"suite", "task", "init_state", "success", "steps", "model_usd", "note"}
    reader = csv.DictReader(source, strict=True)
    header = reader.fieldnames or []
    if len(header) != len(columns) or set(header) != columns:
        raise ValueError("expected one of each of the seven episode columns")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"line {reader.line_num}: expected seven columns")
        yield row


def summarize(records, expected, settings):
    remaining = set(expected)
    wins = Counter()
    rejected_by_task = {}
    steps = blocked = positive = 0
    cost = Decimal(0)
    for line, row in enumerate(records, 2):
        try:
            suite = row["suite"]
            key = suite, int(row["task"]), int(row["init_state"])
            if key not in remaining:
                raise ValueError(f"duplicate or unexpected instance {key}")
            remaining.remove(key)
            if row["success"] not in {"0", "1"}:
                raise ValueError("success must be 0 or 1")
            success = int(row["success"])
            base, change = suite.rsplit("_", 1)
            limit = settings["max_steps"]
            if isinstance(limit, dict):
                limit = limit[base]
            rejected = row["note"].startswith("no program:")
            if settings.get("rejection_counts_as_failure") and rejected_by_task.setdefault(key[:2], rejected) != rejected:
                raise ValueError(f"inconsistent rejection across states of {key[:2]}")
            if rejected:
                if success or row["steps"] or not settings.get("rejection_counts_as_failure"):
                    raise ValueError("a rejected program must be a RATs failure with blank steps")
                blocked += 1
            else:
                if not row["steps"]:
                    raise ValueError("missing steps without a rejected program")
                count = int(row["steps"])
                if not 0 <= count <= limit:
                    raise ValueError(f"steps outside 0..{limit}")
                positive += count > 0
                steps += count
            usd = Decimal(row["model_usd"])
            if not usd.is_finite() or usd < 0:
                raise ValueError("invalid model charge")
            if usd and not settings.get("perception"):
                raise ValueError("unexpected model charge without in-episode perception")
            cost += usd
            wins[change] += success
        except (TypeError, KeyError, ValueError, InvalidOperation) as error:
            raise ValueError(f"line {line}: {error}") from error
    if remaining:
        raise ValueError(f"missing {len(remaining)} instances, including {min(remaining)}")
    return wins, steps, positive, blocked, cost


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list-instances", action="store_true")
    action.add_argument("--results", type=Path, help="directory containing the seven episode CSVs")
    args = parser.parse_args()
    protocol = yaml.safe_load(Path(__file__).with_name("protocol.yaml").read_text(encoding="utf-8"))
    keys = list(instances(protocol["evaluation"]))
    if args.list_instances:
        writer = csv.writer(sys.stdout)
        writer.writerow(["suite", "task", "init_state"])
        writer.writerows(keys)
        return
    rows = []
    for name, run in protocol["runs"].items():
        path = args.results / f"{name}.csv"
        try:
            with path.open(encoding="utf-8", newline="") as source:
                wins, steps, positive, blocked, usd = summarize(episodes(source), keys, run["evaluation"])
        except (OSError, ValueError, csv.Error) as error:
            parser.error(f"{name}: {error}")
        total = sum(wins.values())
        rows.append([run["label"], wins["swap"], wins["task"], total, f"{total / len(keys):.1%}",
                     positive, blocked, steps, f"{usd:.4f}"])
    writer = csv.writer(sys.stdout)
    writer.writerow(["method", "swap", "task", "successes", "rate", "positive_step_episodes",
                     "missing_steps", "steps", "in_episode_usd"])
    writer.writerows(rows)


if __name__ == "__main__":
    main()
