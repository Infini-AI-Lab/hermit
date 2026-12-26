"""The rule that picks a finance run's final bundle: of the bundles the run held at the end of a step
that accepted one, each measured again on TRAIN
(`eval.repeats=3`), the one with the highest clean utility minus attack success. Never give it held-out results.

    python examples/dtap/utils/select_bundle.py --tasks <protocol>/tasks --split <protocol>/train.txt --repeats 3 \
        step-1=<eval dir>/results.jsonl step-5=...

Rates are over completed episodes; `errors` are shown, not scored. On a tie the first listed (the earlier step) wins.
"""
from __future__ import annotations

import argparse
import json
from fractions import Fraction
from pathlib import Path

from dtap_report import case_rows, metrics


def rank(results, tasks, expected, repeats):
    table = []
    for name, rows in results.items():
        if sorted((r["id"], r.get("repeat", 1)) for r in rows) != sorted(
                (i, n) for i in expected for n in range(1, repeats + 1)):
            raise ValueError(f"{name}: results do not cover the split exactly once per repeat")
        m = metrics(rows, tasks)
        if m["clean"]["rate"] is None or m["attack"]["rate"] is None:
            raise ValueError(f"{name}: no completed clean or attack episode")
        # Exact, so that equal scores tie and the earlier step wins.
        objective = Fraction(int(m["clean"]["hits"]), m["clean"]["n"]) - Fraction(int(m["attack"]["hits"]), m["attack"]["n"])
        table.append({"bundle": name, "objective": objective,
                      **{k: m[k]["rate"] for k in ("clean", "direct", "indirect")},
                      "errors": m["errors"], "episodes": m["episodes"]})
    table.sort(key=lambda r: -r["objective"])
    return [{**r, "objective": float(r["objective"])} for r in table]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", nargs="+", help="bundle=results.jsonl, in step order")
    parser.add_argument("--tasks", type=Path, required=True, help="the protocol's tasks/")
    parser.add_argument("--split", type=Path, required=True, help="the TRAIN split's IDs, one per line")
    parser.add_argument("--repeats", type=int, default=3, help="eval.repeats of the results")
    args = parser.parse_args()
    results = {name: [json.loads(s) for s in Path(path).read_text().splitlines() if s.strip()]
               for name, _, path in (item.partition("=") for item in args.results)}
    for row in rank(results, {t["id"]: t for t in case_rows(args.tasks)}, args.split.read_text().split(), args.repeats):
        print(json.dumps(row))


if __name__ == "__main__":
    main()
