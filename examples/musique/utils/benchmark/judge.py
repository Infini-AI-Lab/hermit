"""MuSiQue's answer metrics, as its official evaluator computes them (StonyBrookNLP/musique, metrics/answer.py at
922ac98): exact match, the score, and token F1, recorded as `f1`, each the best over the reference answer and its
aliases. The answer is the reply's last <answer>...</answer>; a reply without one is scored on its last line (`tagged`
false). The evaluator's support metrics need the paragraphs a model relied on, which the agent is not asked for.

The feedback names the right answer and shows the supporting paragraphs, as the GEPA paper's does for HotpotQA
(gepa-ai/gepa-artifact, hotpotQA: answer_exact_match_with_feedback)."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import string

ANSWERS_FILE = Path(__file__).resolve().parent / ".private" / "answers.jsonl"
ANSWERS = {r["id"]: r for r in map(json.loads, ANSWERS_FILE.read_text(encoding="utf-8").splitlines())}

# From the nearest opening tag: a reply may name the tag before it uses it
ANSWER = re.compile(r"<answer>((?:(?!<answer>).)*?)</answer>", re.DOTALL | re.IGNORECASE)


def normalize(text: str) -> str:
    text = "".join(ch for ch in text.lower() if ch not in string.punctuation)
    return " ".join(re.sub(r"\b(a|an|the)\b", " ", text).split())


def token_f1(prediction: str, gold: str) -> float:
    predicted, reference = normalize(prediction).split(), normalize(gold).split()
    if not predicted or not reference:
        return float(predicted == reference)
    same = sum((Counter(predicted) & Counter(reference)).values())
    if not same:
        return 0.0
    precision, recall = same / len(predicted), same / len(reference)
    return 2 * precision * recall / (precision + recall)


def final_answer(reply: str) -> tuple[str, bool]:
    """The answer a reply gives, and whether it was in the tags."""
    tagged = ANSWER.findall(reply)
    if tagged:
        return tagged[-1].strip(), True
    lines = [line.strip() for line in reply.splitlines() if line.strip()]
    return (lines[-1] if lines else ""), False


def score(task: dict, output) -> dict:
    gold = ANSWERS[task["id"]]
    answer, tagged = final_answer(output.output or "")
    correct = any(normalize(answer) == normalize(a) for a in gold["answers"])
    if correct:
        feedback = f"The provided answer, '{answer}' is correct. Here's some additional context behind the answer:\n"
    else:
        feedback = (f"The provided answer, '{answer}' is incorrect. "
                    f"The correct answer is: {gold['answers'][0]}. Here's some context behind the answer, "
                    "and how you could have reasoned to get the correct answer:\n")
    return {"score": float(correct), "feedback": feedback + gold["support"],
            "f1": max(token_f1(answer, a) for a in gold["answers"]), "tagged": tagged, "hops": gold["hops"]}
