"""Compare paired validation runs before adopting a harness change."""
import argparse
import json
from pathlib import Path
from statistics import mean


def scores(path):
    values = {}
    tokens, seconds, review = [], [], []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        key = row["id"], row["repeat"]
        outcome = row.get("outcome") or {}
        if (key in values or row["status"] != "ok" or outcome.get("unscored")
                or outcome.get("status", "ok") != "ok"
                or outcome.get("exit_code") not in (None, 0)):
            raise ValueError(f"duplicate or failed trial {key}")
        value = row["judge"]["score"]
        if not 0 <= value <= 1:
            raise ValueError(f"invalid score at {key}")
        values[key] = value
        tokens.append(row.get("tokens"))
        seconds.append(row.get("wall_s"))
        if row["judge"].get("extra", {}).get("review_build"):
            review.append(key)
    return values, {"tokens": sum(tokens) if None not in tokens else None,
                    "task_seconds": sum(seconds) if None not in seconds else None, "review_build": review}


def compare(before, after, validation):
    old, old_stats = scores(before)
    new, new_stats = scores(after)
    tasks = set(validation.read_text().splitlines())
    repeats = {r for _, r in old}
    if not old or old.keys() != new.keys() or set(old) != {(k, r) for k in tasks for r in repeats}:
        raise ValueError("expected the same complete validation set and repeats in both runs")
    delta = {k: mean(new[k, r] - old[k, r] for r in sorted(repeats)) for k in sorted(tasks)}
    return {"tasks": len(tasks), "mean_delta": mean(delta.values()),
            "before": old_stats, "after": new_stats,
            "improved": [k for k in delta if delta[k] > 0],
            "regressed": [k for k in delta if delta[k] < 0],
            "lost_full_credit": [k for k in delta if any(old[k, r] == 1 and new[k, r] < 1 for r in repeats)]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "after", "validation"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.before, args.after, args.validation), indent=2))
