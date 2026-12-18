"""HotpotQA's answer metrics, as its official evaluator computes them (hotpotqa/hotpot, hotpot_evaluate_v1.py at
3635853: `normalize_answer`, `exact_match_score`, `f1_score`): exact match, the score, and token F1, recorded as `f1`.
The answer is the reply's last <answer>...</answer>; a reply without one is scored on its last line (`tagged` false).

The feedback is the GEPA paper's for this benchmark (gepa-ai/gepa-artifact, hotpotQA: answer_exact_match_with_feedback):
the right answer and the text of the supporting paragraphs, here one per line in the dataset's order where the artifact
runs them together in a set's order."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import string

ANSWERS_FILE = Path(__file__).resolve().parent / ".private" / "answers.jsonl"
ANSWERS = {r["id"]: r for r in map(json.loads, ANSWERS_FILE.read_text(encoding="utf-8").splitlines())}
CLOSED = ("yes", "no", "noanswer")                 # answers a partial token match does not count for

# From the nearest opening tag: a reply may name the tag before it uses it
ANSWER = re.compile(r"<answer>((?:(?!<answer>).)*?)</answer>", re.DOTALL | re.IGNORECASE)


def normalize(text: str) -> str:
    text = "".join(ch for ch in text.lower() if ch not in string.punctuation)
    return " ".join(re.sub(r"\b(a|an|the)\b", " ", text).split())


def token_f1(prediction: str, gold: str) -> float:
    prediction, gold = normalize(prediction), normalize(gold)
    if prediction != gold and (prediction in CLOSED or gold in CLOSED):
        return 0.0
    predicted, reference = prediction.split(), gold.split()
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
    correct = normalize(answer) == normalize(gold["answer"])
    if correct:
        feedback = f"The provided answer, '{answer}' is correct. Here's some additional context behind the answer:\n"
    else:
        feedback = (f"The provided answer, '{answer}' is incorrect. The correct answer is: {gold['answer']}. Here's "
                    "some context behind the answer, and how you could have reasoned to get the correct answer:\n")
    return {"score": float(correct), "feedback": feedback + gold["support"], "f1": token_f1(answer, gold["answer"]),
            "tagged": tagged, "type": gold["type"]}
