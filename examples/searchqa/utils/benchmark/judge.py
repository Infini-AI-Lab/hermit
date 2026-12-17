"""SkillOpt's SearchQA scorer (skillopt/envs/searchqa/evaluator.py): exact match after SQuAD normalisation against any
of a question's answers, on the last <answer>...</answer> of the reply (without one, its last line). Token F1 is
recorded as `f1` and substring match as `sub_em`. Feedback is SkillOpt's fail_reason, which names the reference
answers."""
from __future__ import annotations

import json
from pathlib import Path

from skillopt.envs.searchqa.evaluator import evaluate

ANSWERS_FILE = Path(__file__).resolve().parent / ".private" / "answers.jsonl"
ANSWERS = {r["id"]: r["answers"] for r in map(json.loads, ANSWERS_FILE.read_text(encoding="utf-8").splitlines())}


def score(task: dict, output) -> dict:
    gold = ANSWERS[task["id"]]
    result = evaluate(output.output or "", gold)
    feedback = "correct" if result["em"] else f"EM=0: predicted '{result['predicted_answer']}' but expected {gold}"
    return {"score": result["em"], "feedback": feedback, "f1": result["f1"], "sub_em": result["sub_em"]}
