"""Answer extraction and per-question grading for supplied-context QA."""
from collections import Counter
import json
from pathlib import Path
import re

ANSWER = re.compile(r"<answer>((?:(?!<answer>).)*?)</answer>", re.DOTALL | re.IGNORECASE)


def read(judge: str, task: dict, output) -> tuple[dict, str, bool]:
    path = Path(judge).parent / "data" / ".private" / (task["id"] + ".json")
    gold = json.loads(path.read_text(encoding="utf-8"))
    reply = (output.output or "").strip()
    tagged = ANSWER.findall(reply)
    answer = tagged[-1].strip() if tagged else reply.split("\n")[-1].strip()
    return gold, answer, bool(tagged)


def grade(answer: str, tagged: bool, gold: dict, normalize, closed=()) -> dict:
    """Maximize EM and token F1 independently over each release's accepted answers."""
    pred = normalize(answer)
    words = Counter(pred.split())
    correct, f1 = False, 0.0
    for ref in gold["answers"]:
        target = normalize(ref)
        if answer and pred == target:
            correct = True
        if pred != target and (pred in closed or target in closed):
            continue
        other = Counter(target.split())
        common = (words & other).total()
        if common:
            f1 = max(f1, 2 * common / (words.total() + other.total()))
    feedback = "Correct." if correct else "Incorrect."
    # Older 2Wiki and TriviaQA preparations stored only the training flag.
    if gold.get("split") == "train" or gold.get("training", False):
        feedback += " Reference answer: " + gold["answer"]
        if gold.get("support"):
            feedback += "\nSupporting sentences:\n" + gold["support"]
    return {"score": float(correct), "f1": f1, "tagged": tagged, "feedback": feedback}
