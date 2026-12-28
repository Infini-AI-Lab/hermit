"""2WikiMultiHopQA v1.1 answer EM and F1, including the special yes/no/noanswer rule."""
from pathlib import Path
import re
import string
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "reading_qa"))
from qa_metrics import grade, read

PUNCTUATION = str.maketrans("", "", string.punctuation)


def normalize(text: str) -> str:
    words = text.lower().translate(PUNCTUATION)
    return " ".join(re.sub(r"\b(a|an|the)\b", " ", words).split())


def score(task: dict, output) -> dict:
    gold, answer, tagged = read(__file__, task, output)
    return dict(grade(answer, tagged, gold, normalize, ("yes", "no", "noanswer")), type=gold["type"])
