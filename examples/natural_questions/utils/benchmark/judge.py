"""Natural Questions long-candidate and short span-set matches, including explicit abstention."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "reading_qa"))
from qa_metrics import read


def prediction(text):
    """Require both decisions. A missing answer or broken JSON must never earn abstention credit."""
    obj = json.loads(text)
    if not isinstance(obj, dict) or set(obj) != {"long", "short"}:
        raise ValueError
    long, short = obj["long"], obj["short"]
    if long is not None and (type(long) is not int or long < 0):
        raise ValueError
    if short not in (None, "yes", "no"):
        if not isinstance(short, list) or not short:
            raise ValueError
        for span in short:
            if not isinstance(span, list) or len(span) != 2 or not all(type(i) is int for i in span):
                raise ValueError
            if not 0 <= span[0] < span[1]:
                raise ValueError
        short = sorted(short)
    return long, short


def score(task: dict, output) -> dict:
    gold, answer, tagged = read(__file__, task, output)
    try:
        long, short = prediction(answer)
        valid = True
    except (ValueError, RecursionError):
        long = short = None
        valid = False

    result = {"valid": valid, "tagged": tagged}
    for name, pred in (("long", long), ("short", short)):
        targets = gold[name]
        hit = pred in targets
        match = valid and (hit if targets else pred is None)
        result[name] = {"gold": bool(targets), "predicted": pred is not None, "hit": hit, "match": match}
    result["score"] = (result["long"]["match"] + result["short"]["match"]) / 2
    if valid:
        result["feedback"] = " ".join(
            f"{k.capitalize()} answer is {'correct' if result[k]['match'] else 'incorrect'}."
            for k in ("long", "short"))
    else:
        result["feedback"] = "Invalid output. Return JSON with long and short decisions."
    if gold["training"]:
        reference = {key: gold[key][0] if gold[key] else None for key in ("long", "short")}
        result["feedback"] += " Reference: " + json.dumps(reference)
    return result
