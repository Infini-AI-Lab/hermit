"""Natural Questions long-candidate and short span-set matches, including explicit abstention."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "reading_qa"))
from qa_metrics import read


def prediction(text, num_candidates, num_tokens):
    """Require both decisions. A missing answer or broken JSON must never earn abstention credit."""
    obj = json.loads(text)
    if not isinstance(obj, dict) or set(obj) != {"long", "short"}:
        raise ValueError
    long, short = obj["long"], obj["short"]
    if long is not None and (type(long) is not int or not 0 <= long < num_candidates):
        raise ValueError
    if short not in (None, "yes", "no"):
        if not isinstance(short, list) or not short:
            raise ValueError
        for span in short:
            if not isinstance(span, list) or len(span) != 2 or not all(type(i) is int for i in span):
                raise ValueError
            if not 0 <= span[0] < span[1] <= num_tokens:
                raise ValueError
        short = [list(pair) for pair in sorted(set(map(tuple, short)))]
    return long, short


def score(task: dict, output) -> dict:
    gold, answer, tagged = read(__file__, task, output)
    if gold.get("split") not in ("train", "val", "test") or not {"num_tokens", "num_candidates"} <= gold.keys():
        raise ValueError("Outdated NQ references. Rerun examples/natural_questions/utils/benchmark/prepare.py")
    try:
        long, short = prediction(answer, gold["num_candidates"], gold["num_tokens"])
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
    # run_agent forwards the entire verdict to the learner, including extra fields.
    if gold["split"] == "val":
        return {"score": result["score"]}
    if valid:
        result["feedback"] = " ".join(
            f"{k.capitalize()} answer is {'correct' if result[k]['match'] else 'incorrect'}."
            for k in ("long", "short"))
    else:
        result["feedback"] = "Invalid output. Return both decisions in JSON using in-range candidate and token indices."
    if gold["split"] == "train":
        reference = {key: gold[key][0] if gold[key] else None for key in ("long", "short")}
        result["feedback"] += " Reference: " + json.dumps(reference)
    return result
