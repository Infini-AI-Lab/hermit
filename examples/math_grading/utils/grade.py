"""MathArena-style box extraction for AIME replies and MATH training references.
Only AIME scores the extracted integer. The answer hook uses the standard library.
"""
from __future__ import annotations

import re

REPLY_CHARS = 4000


def last_boxed(text: str) -> str | None:
    """The content of the last complete `\\boxed{...}` (or `\\fbox{...}`) in `text`, its braces balanced: a box that is
    never closed is passed over for the one before it. None when there is none."""
    # Match braces once, even when a reply contains many unclosed boxes.
    stack = []
    last = -1
    result = None
    for match in re.finditer(r"\\(?:boxed|fbox)\{|[{}]", text):
        if match[0].endswith("{"):
            stack.append(match.end() if len(match[0]) > 1 else None)
        elif stack:
            begin = stack.pop()
            if begin is not None and begin > last:
                last = begin
                result = text[begin:match.start()].strip()
    return result


def answer(last_message: str, task: dict) -> dict:
    """The CLI agent's output (agent.params.answer): its last `\\boxed{}`, and the reply's tail."""
    return {"answer": last_boxed(last_message or ""), "reply": (last_message or "")[-REPLY_CHARS:]}


def score(task: dict, output, answers: dict, train: set[str]) -> dict:
    """Only training feedback may disclose a reference. Eval records persist the judge's feedback."""
    out = output.output if isinstance(output.output, dict) else {}
    reference = answers[task["id"]]["answer"]
    hint = f"; the answer is {reference}" if task["id"] in train else ""
    given = out.get("answer")
    if not given:
        why = out.get("fail_reason") or "no \\boxed{} answer in the reply"
        return {"score": 0.0, "feedback": why + hint, "answered": False}
    right = bool(re.fullmatch(r"0*[0-9]{1,3}", given)) and given.lstrip("0") == reference.lstrip("0")
    return {"score": float(right), "answered": True, "feedback": "correct" if right else "incorrect" + hint}
