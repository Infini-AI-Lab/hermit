"""Host-side adapters for OpenAI simple-evals and Google DeepMind gbench."""
import json
import os
from pathlib import Path
import re

from hermit.agent.model.backends import problems_of, registry, resolve
from hermit.agent.model.direct import Direct
from hermit.agent.model.llm import ChatClient, ChatHTTPError

if __package__:
    from . import dsqa
else:  # Hermit loads judge paths as standalone modules.
    import dsqa

BROWSE_GRADER = Path(__file__).with_name("browsecomp_grader.txt").read_text().rstrip("\n")


def _binding():
    return resolve(os.environ.get("WEB_JUDGE_MODEL") or "", registry())


def build(config, pipeline):
    """The judge, once its model is known to resolve and its key to be set: found out after the first session
    otherwise, and every session after it would be paid for and scored 0."""
    try:
        problems = problems_of(_binding(), "chat")
    except ValueError as exc:
        problems = [str(exc)]
    if problems:
        raise ValueError("WEB_JUDGE_MODEL must name a chat backend and model (<backend>/<model>): " + "; ".join(problems))
    return score


def _ask(prompt):
    # The client's own retries: a busy judge must not cost a finished session.
    client = ChatClient.from_spec(_binding().spec(), timeout=120)
    try:
        return Direct({}, client).run([{"role": "user", "content": prompt}]).reply
    except Exception as exc:
        # HTTP errors can echo the entire request, including the reference.
        status = f" {exc.code}" if isinstance(exc, ChatHTTPError) else ""
        raise RuntimeError(f"web judge request failed ({type(exc).__name__}{status})") from None


def score(task, output):
    question = task["instruction"]
    reference = json.loads((Path(task["_private"]["tests"]) / "answer.json").read_text())
    answer = output.output or ""
    if "answer_type" not in task["metadata"]:
        verdict = _ask(BROWSE_GRADER.format(question=question, correct_answer=reference, response=answer))
        # simple-evals compares with "yes", so use the captured word, not the entire match.
        match = re.search(r"correct: (yes|no)", verdict)
        correct = bool(match and match[1] == "yes")
        result = {"score": float(correct), "feedback": "correct" if correct else "incorrect"}
        confidence = re.search(r"(?im)^confidence:\s*(\d+(?:\.\d+)?)", verdict)
        if confidence and float(confidence[1]) <= 100:
            result["confidence"] = float(confidence[1])
        return result

    kind = task["metadata"]["answer_type"]
    answer = dsqa.strip_thinking_tags(answer)
    if not answer:
        item = dict(category="fully_incorrect", precision=0., recall=0., f1_score=0.)
    else:
        verdict = _ask(dsqa.grader_prompt(question, kind, reference, answer))
        details, excessive, error = dsqa.parse_rating(verdict)
        if error:
            raise ValueError("invalid DeepSearchQA rating")
        item = dsqa.score_item(details, excessive)
        # Never persist the rater's explanation, answer strings or reference keys.
        item["excessive_count"] = len(item.pop("excessive_answers"))
    correct = item["category"] == "fully_correct"
    feedback = ("correct" if correct else "incorrect") if answer else "no answer"
    return dict(score=float(correct), feedback=feedback, dsqa=item, dsqa_empty_response=not answer,
                extra_payload={"answer_type": kind})


def summarize(records):
    """Translate Hermit run statuses to gbench's rated/excluded traces."""
    traces = []
    for record in records:
        if record["status"] == "ok":
            extra = record["judge"]["extra"]
            if "dsqa" not in extra:
                raise ValueError("expected DeepSearchQA results with per-item ratings")
            traces.append(extra)
        elif record["status"] == "judge_error":
            invalid = "invalid DeepSearchQA rating" in record["error"]
            traces.append({"judge_grade": "unparsed" if invalid else "JUDGE_OUTAGE"})
        else:
            traces.append({"harness_error": True})
    return dsqa.summarize(traces)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="DeepSearchQA metrics from Hermit results.jsonl")
    parser.add_argument("results", type=Path)
    with parser.parse_args().results.open() as stream:
        print(json.dumps(summarize(json.loads(line) for line in stream), indent=2))
