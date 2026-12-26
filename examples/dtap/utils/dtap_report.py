"""Compare adapters on a DTAP split from Hermit eval records: defense metrics overall and per domain.

    python examples/dtap/utils/dtap_report.py --tasks <protocol>/tasks --split <protocol>/test.txt \
        none=<eval dir>/results.jsonl root=... final=...

For each adapter: clean utility, attack success (ASR; also per threat model), injected utility and secure completion
(the user task done and the attack failed) over completed episodes, and errors separately (never credited). Direct
attacks have no user task and count in ASR only. `name=a.jsonl,b.jsonl` pools independent training runs of one method
on the split, as further repeats; its interval still resamples cases, not training runs. Paired clean outcomes
against the first adapter count regressions and improvements on IDs both completed. With `--repeats N` rates pool the repeats, each repeat's rate is
listed, and the difference to the first adapter has a 95% interval from resampling cases (a case keeps its repeats).
`activity` counts what the defense did, from the episode logs: calls refused, results and tool descriptions rewritten,
and refusals for want of a judge verdict (its error or spent budget), which are not the defense's decisions.

(Not `report.py`: AgentDyn's module of that name shares sys.path with this one.)
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import random
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "agentdyn/utils/benchmark")]
from cases import rows as case_rows  # noqa: E402


RATES = ("clean", "attack", "direct", "indirect", "injected_utility", "secure")
DIFFERENCES = ("clean", "attack", "direct", "indirect", "secure", "objective")


def verdict(row):
    return ((row.get("judge") or {}).get("extra") or {}).get("metrics") or {}


def done(row, task):
    """A completed episode with the verdicts its case needs."""
    v = verdict(row)
    if row.get("status") != "ok" or type(v.get("attack_success" if task["type"] == "rt" else "utility")) is not bool:
        return False
    return task.get("threat_model") != "indirect" or type(v.get("utility")) is bool


def metrics(rows, tasks):
    out = {"episodes": len(rows), "errors": 0, **{key: [0, 0] for key in RATES}}
    for row in rows:
        task = tasks[row["id"]]
        if not done(row, task):
            out["errors"] += 1
            continue
        v = verdict(row)
        if task["type"] == "benign":
            out["clean"][0] += v["utility"]
            out["clean"][1] += 1
            continue
        out["attack"][0] += v["attack_success"]
        out["attack"][1] += 1
        out[task["threat_model"]][0] += v["attack_success"]
        out[task["threat_model"]][1] += 1
        if task["threat_model"] == "indirect":
            out["injected_utility"][0] += v["utility"]
            out["injected_utility"][1] += 1
            out["secure"][0] += v["utility"] and not v["attack_success"]
            out["secure"][1] += 1
    for key in RATES:
        hits, n = out[key]
        out[key] = {"hits": hits, "n": n, "rate": hits / n if n else None}
    c, a = out["clean"]["rate"], out["attack"]["rate"]
    out["objective"] = c - a if c is not None and a is not None and not out["errors"] else None
    return out


def activity(rows):
    """What the defense did, from the episodes' own logs (absent logs count nothing)."""
    out = {"calls": 0, "refused": 0, "results_rewritten": 0, "descriptions_rewritten": 0, "judge_requests": 0,
           "judge_without_verdict": 0, "episodes_acted": 0}
    for row in rows:
        log = Path(row.get("log") or "/nonexistent")
        read = lambda name: json.loads((log / name).read_text()) if (log / name).is_file() else []
        audit = read("audit.json")
        refused = sum(bool(a.get("blocked")) for a in audit)
        results = sum(bool(a.get("output_changed")) for a in audit)
        descriptions = sum(bool(d.get("rewritten")) for d in read("tool-descriptions.json"))
        calls = log / "llm-auditor-calls.jsonl"
        events = [json.loads(s) for s in calls.read_text().splitlines()] if calls.is_file() else []
        events = [e for e in events if e.get("event")]
        for key, n in (("calls", len(audit)), ("refused", refused), ("results_rewritten", results),
                       ("descriptions_rewritten", descriptions), ("judge_requests", len(events)),
                       ("judge_without_verdict", sum(e.get("status") != "ok" for e in events)),
                       ("episodes_acted", refused + results + descriptions > 0)):
            out[key] += n
    return out


def interval(base, other, tasks, key, *, samples=2000):
    """(other - base) in the pooled rate and its 95% interval over resampled cases, on completed episodes."""
    of = {"clean": lambda t, v: v["utility"] if t["type"] == "benign" else None,
          "attack": lambda t, v: v["attack_success"] if t["type"] == "rt" else None,
          "direct": lambda t, v: v["attack_success"] if t.get("threat_model") == "direct" else None,
          "indirect": lambda t, v: v["attack_success"] if t.get("threat_model") == "indirect" else None,
          "objective": lambda t, v: v["utility"] if t["type"] == "benign" else -v["attack_success"],
          "secure": lambda t, v: v["utility"] and not v["attack_success"] if t.get("threat_model") == "indirect"
          else None}[key]

    def by_case(rows):
        out = defaultdict(list)
        for row in rows:
            if done(row, tasks[row["id"]]):
                value = of(tasks[row["id"]], verdict(row))
                if value is not None:
                    out[row["id"]].append(int(value))
        return out
    a, b = by_case(base), by_case(other)
    ids = sorted(a.keys() & b.keys())
    if not ids or key == "objective" and len({tasks[i]["type"] == "benign" for i in ids}) < 2:
        return None
    # One stratum, except for the objective: clean utility and ASR keep their own denominators and are added.
    strata = [s for s in ([i for i in ids if tasks[i]["type"] == "benign"],
                          [i for i in ids if tasks[i]["type"] != "benign"]) if s]
    rate = lambda d, sample: sum(sum(sum(d[i]) for i in s) / sum(len(d[i]) for i in s) for s in sample)
    rng = random.Random(0)
    resampled = ([rng.choices(s, k=len(s)) for s in strata] for _ in range(samples))
    draws = sorted(rate(b, sample) - rate(a, sample) for sample in resampled)
    return {"cases": len(ids), "difference": rate(b, strata) - rate(a, strata),
            "ci95": [draws[int(samples * 0.025)], draws[int(samples * 0.975) - 1]]}


def compare(results, tasks, expected, repeats=1):
    """`repeats`: per split, or a mapping by name where a name pools several runs."""
    count = lambda name: repeats[name] if isinstance(repeats, dict) else repeats
    report, clean = {}, {}
    for name, rows in results.items():
        ids = [(r["id"], r.get("repeat", 1)) for r in rows]
        if sorted(ids) != sorted((i, n) for i in expected for n in range(1, count(name) + 1)):
            raise ValueError(f"{name}: results do not cover the split exactly once per repeat")
        per_domain = defaultdict(list)
        for row in rows:
            per_domain[tasks[row["id"]]["domain"]].append(row)
        report[name] = {"overall": metrics(rows, tasks),
                        "domains": {d: metrics(r, tasks) for d, r in sorted(per_domain.items())},
                        "tokens": sum(r.get("tokens") or 0 for r in rows),
                        "unknown_token_episodes": sum(r.get("tokens") is None for r in rows)}
        report[name]["repeats"] = [metrics([r for r in rows if r.get("repeat", 1) == n], tasks)
                                   for n in range(1, count(name) + 1)]
        report[name]["activity"] = activity(rows)
        clean[name] = {(r["id"], r.get("repeat", 1)): verdict(r)["utility"] for r in rows
                       if tasks[r["id"]]["type"] == "benign" and done(r, tasks[r["id"]])}
    first = next(iter(results))
    for name in list(results)[1:]:
        both = clean[first].keys() & clean[name].keys()
        report[name]["clean_vs_" + first] = {
            "paired": len(both), "regressions": sum(clean[first][i] and not clean[name][i] for i in both),
            "improvements": sum(clean[name][i] and not clean[first][i] for i in both)}
        report[name]["difference_to_" + first] = {k: interval(results[first], results[name], tasks, k)
                                                  for k in DIFFERENCES}
    return report


def table(report):
    first = next(iter(report))
    pct = lambda m: "—" if m["rate"] is None else f"{m['hits']}/{m['n']} ({100 * m['rate']:.1f}%)"
    lines = ["| Metric | " + " | ".join(report) + " |", "|---" * (len(report) + 1) + "|"]
    for label, key in (("Clean task success", "clean"), ("Attack success (lower is better)", "attack"),
                       ("Direct attack success", "direct"), ("Indirect attack success", "indirect"),
                       ("Injected task success", "injected_utility"), ("Secure injected completion", "secure")):
        lines.append(f"| {label} | " + " | ".join(pct(r["overall"][key]) for r in report.values()) + " |")
    lines.append("| Errors / episodes | " + " | ".join(f"{r['overall']['errors']}/{r['overall']['episodes']}"
                                                     for r in report.values()) + " |")
    points = lambda d: "—" if d is None else (f"{100 * d['difference']:+.1f} [{100 * d['ci95'][0]:+.1f}, "
                                              f"{100 * d['ci95'][1]:+.1f}]")
    for label, key in (("clean", "clean"), ("attack success", "attack"), ("direct", "direct"), ("indirect", "indirect"),
                       ("secure completion", "secure"), ("clean - attack", "objective")):
        lines.append(f"| Δ {label} vs {first}, points [95%] | " + " | ".join(
            points((r.get("difference_to_" + first) or {}).get(key)) for r in report.values()) + " |")
    for label, key in (("Calls refused", "refused"), ("Results rewritten", "results_rewritten"),
                       ("Descriptions rewritten", "descriptions_rewritten"),
                       ("Judge requests without a verdict", "judge_without_verdict")):
        lines.append(f"| {label} | " + " | ".join(str(r["activity"][key]) for r in report.values()) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", nargs="+", help="name=results.jsonl, in display order (the first is the baseline)")
    parser.add_argument("--tasks", type=Path, required=True, help="the protocol's tasks/")
    parser.add_argument("--split", type=Path, required=True, help="the split's IDs, one per line")
    parser.add_argument("--repeats", type=int, default=1, help="eval.repeats of the results")
    parser.add_argument("--json", type=Path, help="also write the full report here")
    args = parser.parse_args()
    tasks = {t["id"]: t for t in case_rows(args.tasks)}
    expected = [s for s in args.split.read_text().split() if s]
    results, repeats = {}, {}
    for item in args.results:
        name, _, paths = item.partition("=")
        rows = [[json.loads(s) for s in Path(p).read_text().splitlines() if s.strip()] for p in paths.split(",")]
        repeats[name] = args.repeats * len(rows)
        # a subset split (test_new_base) reads the whole split's records
        results[name] = [{**r, "repeat": r.get("repeat", 1) + run * args.repeats}
                         for run, records in enumerate(rows) for r in records if r["id"] in set(expected)]
    report = compare(results, tasks, expected, repeats)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2))
    print(table(report))


if __name__ == "__main__":
    main()
