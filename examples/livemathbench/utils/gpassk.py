#!/usr/bin/env python3
"""G-Pass@k and mG-Pass@k, LiveMathBench's own metrics (Liu et al., 2024, arXiv:2412.13147), from the trials of a
`hermit eval` (its `results.jsonl`: each test question's attempts, `eval.repeats` of them, scored 1 or 0).

    python examples/livemathbench/utils/gpassk.py <eval folder> [--k 4]

For a question with n attempts of which c are right, G-Pass@k_τ is the chance that at least ⌈τ·k⌉ of k attempts drawn
from the n without replacement are right, Σ_{j=⌈τk⌉}^{k} C(c, j) C(n−c, k−j) / C(n, k) (τ = 0 is pass@k), averaged over
the questions; mG-Pass@k is (2/k) Σ_{i=⌈k/2⌉+1}^{k} G-Pass@k_{i/k}. The paper draws n = 48 (k up to 16); the configs
here run 4 (`eval.repeats`), which gives k up to 4: `eval.repeats=48` for the paper's. A failed attempt (a judgement
that failed, a run that is not the agent's result) counts as wrong, as `hermit eval`'s mean_score counts it, and is
counted apart. A completed call without a recognized judge label counts toward invalid_verdicts.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from math import ceil, comb, isclose
from pathlib import Path


def g_pass(n: int, c: int, k: int, least: int) -> float:
    """The chance that at least `least` of k attempts drawn from n, c of them right, are right (least 0: pass@k)."""
    if least <= 0:
        return 1.0 - comb(n - c, k) / comb(n, k)
    return sum(comb(c, j) * comb(n - c, k - j) for j in range(least, k + 1)) / comb(n, k)


def metrics(counts: list[tuple[int, int]], k: int) -> dict:
    """{G-Pass@k_τ for τ in 0, 0.25, 0.5, 0.75, 1, and mG-Pass@k} over questions given as (n, c)."""
    if k < 1:
        raise ValueError("k must be positive")
    if not counts or min(n for n, _ in counts) < k:
        raise ValueError(f"every question needs at least k = {k} attempts")
    # the threshold as a count, ⌈τ·k⌉, from integers (τ = i/k as a float can round past i, as OpenCompass avoids)
    mean = lambda least: sum(g_pass(n, c, k, least) for n, c in counts) / len(counts)
    out = {f"G-Pass@{k}_{tau:g}": mean(-(-num * k // den) if num else 0)
           for tau, (num, den) in {0: (0, 1), 0.25: (1, 4), 0.5: (1, 2), 0.75: (3, 4), 1.0: (1, 1)}.items()}
    out[f"mG-Pass@{k}"] = 2 / k * sum(mean(i) for i in range(ceil(k / 2) + 1, k + 1))
    return out


def report(eval_dir: Path, k: int) -> dict:
    """Only a finished eval has one row per (task, repeat) and a matching summary."""
    summary = json.loads((eval_dir / "summary.json").read_text())
    repeats = summary["repeats"]
    attempts = defaultdict(dict)
    failed = invalid_verdicts = 0
    for line in (eval_dir / "results.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        task, repeat = row["id"], row["repeat"]
        if not task or type(repeat) is not int or not 1 <= repeat <= repeats or repeat in attempts[task]:
            raise ValueError("Invalid task or duplicate/out-of-range repeat")
        status, score = row["status"], row["judge"]["score"]
        if status not in ("ok", "error", "judge_error") or score not in (0, 1) or (status != "ok" and score):
            raise ValueError("Invalid attempt status or score")
        if status != "ok":
            failed += 1
        else:
            verdict = row["judge"].get("extra", {}).get("judge_verdict")
            if score != int(verdict == "yes"):
                raise ValueError("Judge verdict and score disagree")
            if verdict not in ("yes", "no"):
                invalid_verdicts += 1
        attempts[task][repeat] = int(score)
    counts = [(len(a), sum(a.values())) for a in attempts.values()]
    if not counts or len(counts) != summary["tasks"] or any(n != repeats for n, _ in counts):
        raise ValueError("Incomplete eval: expected every task in every repeat")
    total = sum(n for n, _ in counts)
    accuracy = sum(c for _, c in counts) / total
    if failed != summary["errors"] or not isclose(accuracy, summary["mean_score"]):
        raise ValueError("Results disagree with summary.json")
    return {"questions": len(counts), "attempts": total, "failed_attempts": failed,
            "invalid_verdicts": invalid_verdicts, "accuracy": accuracy, **metrics(counts, k)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("eval_dir", type=Path)
    parser.add_argument("--k", type=int, default=4)
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.eval_dir, args.k), indent=1))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(f"cannot score eval: {exc}")


if __name__ == "__main__":
    main()
