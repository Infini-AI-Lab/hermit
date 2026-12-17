"""MATH-500's judge, on the host: the last `\\boxed{}` of the agent's reply against the reference
(examples/math_grading/utils/grade.py: MathArena's parsing, Math-Verify's equivalence). 1 or 0; only training feedback includes a reference."""
from __future__ import annotations

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from math_grading.benchmark import references  # noqa: E402
from math_grading.utils import grade  # noqa: E402

grade.require()
_answers, _train = references(HERE)


def score(task: dict, output) -> dict:
    return grade.score(task, output, _answers, _train)
