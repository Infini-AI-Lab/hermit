"""TriviaQA v1.0 answer EM and F1. Punctuation separates words in the official evaluator."""
from pathlib import Path
import re
import string
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "reading_qa"))
from qa_metrics import grade, read

PUNCTUATION = str.maketrans({ch: " " for ch in string.punctuation + "‘’´"})


def normalize(text):
    words = text.lower().translate(PUNCTUATION)
    return " ".join(re.sub(r"\b(a|an|the)\b", " ", words).split())


def score(task: dict, output) -> dict:
    gold, answer, tagged = read(__file__, task, output)
    return grade(answer, tagged, gold, normalize)
