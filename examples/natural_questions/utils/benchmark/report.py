"""Compute Natural Questions micro precision, recall and F1 at the model's chosen abstentions."""
import argparse
import json
from pathlib import Path


def report(rows):
    decisions = []
    for row in rows:
        if row["status"] != "ok":
            raise ValueError(f"Cannot report F1 on a failed evaluation: {row['id']}")
        decisions.append(row["judge"]["extra"])
    if not decisions:
        raise ValueError("Empty evaluation")
    metrics = {"questions": len(decisions), "invalid": sum(not d["valid"] for d in decisions)}
    for name in ("long", "short"):
        hits, pred, gold = (sum(d[name][k] for d in decisions) for k in ("hit", "predicted", "gold"))
        metrics[name] = {"precision": hits / pred if pred else 0, "recall": hits / gold if gold else 0,
                         "f1": 2 * hits / (pred + gold) if pred + gold else 0}
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="Hermit eval results.jsonl")
    with parser.parse_args().results.open(encoding="utf-8") as stream:
        print(json.dumps(report(map(json.loads, stream)), indent=2))
