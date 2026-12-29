"""Compute Natural Questions micro precision, recall and F1 for a completed Hermit evaluation."""
import argparse
import json
from pathlib import Path


def report(rows, summary):
    tasks, repeats = summary["tasks"], summary["repeats"]
    if any(type(n) is not int or n < 1 for n in (tasks, repeats)):
        raise ValueError("Expected positive task and repeat counts in summary.json")
    if summary["errors"] != 0:
        raise ValueError("Cannot report F1 on a failed evaluation")

    seen = set()
    ids = set()
    decisions = []
    for row in rows:
        tid, repeat = row["id"], row["repeat"]
        if row["status"] != "ok":
            raise ValueError(f"Cannot report F1 on a failed evaluation: {tid}")
        if type(repeat) is not int or not 1 <= repeat <= repeats:
            raise ValueError(f"Invalid repeat for {tid}: {repeat!r}")
        if (tid, repeat) in seen:
            raise ValueError(f"Duplicate result for {tid}, repeat {repeat}")
        seen.add((tid, repeat))
        ids.add(tid)
        decisions.append(row["judge"]["extra"])

    # With distinct, in-range pairs, these two counts guarantee every task has every repeat.
    if len(ids) != tasks or len(seen) != tasks * repeats:
        raise ValueError(f"Expected {tasks} tasks and {tasks * repeats} results from summary.json, "
                         f"found {len(ids)} tasks and {len(seen)} results")
    metrics = {"questions": tasks, "repeats": repeats, "invalid": sum(not d["valid"] for d in decisions)}
    for name in ("long", "short"):
        hits, pred, gold = (sum(d[name][k] for d in decisions) for k in ("hit", "predicted", "gold"))
        metrics[name] = {"precision": hits / pred if pred else 0, "recall": hits / gold if gold else 0,
                         "f1": 2 * hits / (pred + gold) if pred + gold else 0}
    return metrics


def report_file(results: Path):
    summary = json.loads(results.with_name("summary.json").read_text(encoding="utf-8"))
    with results.open(encoding="utf-8") as stream:
        return report(map(json.loads, stream), summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="Hermit eval results.jsonl beside its summary.json")
    args = parser.parse_args()
    try:
        print(json.dumps(report_file(args.results), indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"Cannot read a complete NQ evaluation: {exc}")
