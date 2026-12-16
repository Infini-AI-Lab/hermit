"""Standalone Harbor verifier. The methods follow Pix2Struct's relaxed accuracy and ANLS."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys


def number(value: str) -> float | None:
    try:
        x = float(value.rstrip("%")) / 100 if value.endswith("%") else float(value)
        return x if math.isfinite(x) else None
    except ValueError:
        return None


def relaxed_accuracy(target: str, prediction: str) -> float:
    expected, actual = number(target), number(prediction)
    # Pix2Struct falls back to string comparison for a zero-valued reference.
    if expected and actual is not None:
        return float(abs(actual - expected) / abs(expected) <= 0.05)
    return float(target.lower() == prediction.lower())


def anls(target: str, prediction: str) -> float:
    """Normalized Levenshtein similarity with the strict distance threshold < 0.5."""
    a, b = target.lower(), prediction.lower()
    if len(a) < len(b):
        a, b = b, a
    if not b or len(b) * 2 <= len(a):
        return 0.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(prev[j] + 1, curr[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = curr
    distance = prev[-1] / len(a)
    return 1 - distance if distance < 0.5 else 0.0


def verify(answer: Path, logs: Path) -> None:
    gold = json.loads(Path(__file__).with_name("gold.json").read_text(encoding="utf-8"))
    metric = {"chartqa": relaxed_accuracy, "docvqa": anls}[gold["benchmark"]]
    try:
        if answer.is_symlink() or not answer.is_file() or answer.stat().st_size > 8192:
            prediction = ""
        else:
            prediction = answer.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        prediction = ""
    score = max(metric(t, prediction) for t in gold["answers"]) if prediction else 0.0
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "feedback.txt").write_text(f"{metric.__name__} = {score:.6f}\n", encoding="utf-8")
    (logs / "reward.txt").write_text(f"{score}\n", encoding="utf-8")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
