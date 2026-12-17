"""The grading the math benchmarks under examples/ share: the agent's answer is the content of the last complete
`\\boxed{}` in its reply, as MathArena parses it (matharena/parser.py, `find_last_boxed_content`, at commit d98156f),
and it must match the reference as an integer or by symbolic comparison.

    agent.params.answer: ../../math_grading/utils/grade.py:answer   # the acting agent's reply -> {answer, reply}
    environment.read: [../../math_grading/utils]                     # the hook runs in the task sandbox
    judge.path: ../utils/benchmark/judge.py                          # grade.score on the host

`answer` runs in the task sandbox and uses the standard library only. `equal` runs on the host, each comparison in a
process of its own (math_compare.py) with a time limit and, on Linux, a memory bound, so that an answer whose arithmetic never ends cannot hold the
run. The references stay on the host, in the benchmark's `.private/answers.jsonl`, which no sandbox is granted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPLY_CHARS = 4000                      # the reply's tail kept in the output (the log has all of it)
COMPARE_TIMEOUT_S = 60                  # one comparison's wall clock (a process start and Math-Verify's own timeouts)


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


def equal(given: str, reference: str) -> bool | None:
    """Math-Verify's equivalence of the agent's answer and the reference (math_compare.py), in a process of its own;
    None when it did not finish within COMPARE_TIMEOUT_S (the process is killed) or ran past its memory bound."""
    try:
        done = subprocess.run([sys.executable, str(HERE / "math_compare.py")], capture_output=True, text=True,
                              input=json.dumps({"given": given, "reference": reference}), timeout=COMPARE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        raise RuntimeError(f"math_compare.py exited with status {done.returncode}")
    lines = done.stdout.strip().splitlines()     # its answer is the last line: a library may print before it
    result = json.loads(lines[-1])["equal"] if lines else None
    return None if result is None else bool(result)


def require() -> None:
    """Exercise the actual parser before any session, including its optional ANTLR runtime."""
    try:
        if equal("0.5", r"\frac{1}{2}"):
            return
    except (OSError, RuntimeError, ValueError):
        pass
    raise ImportError(f"Math-Verify self-check failed for {sys.executable}. Check the installation with "
                      f"python -m pip install -r {HERE.parent / 'requirements.txt'}")


def score(task: dict, output, answers: dict, train: set[str], *, integer=False) -> dict:
    """Only training feedback may disclose a reference. Eval records persist the judge's feedback."""
    out = output.output if isinstance(output.output, dict) else {}
    reference = answers[task["id"]]["answer"]
    hint = f"; the answer is {reference}" if task["id"] in train else ""
    given = out.get("answer")
    if not given:
        why = out.get("fail_reason") or "no \\boxed{} answer in the reply"
        return {"score": 0.0, "feedback": why + hint, "answered": False}
    if integer:
        right = bool(re.fullmatch(r"0*[0-9]{1,3}", given)) and given.lstrip("0") == reference.lstrip("0")
    else:
        right = equal(given, reference)
    if right is None:
        return {"score": 0.0, "answered": True, "compared": False,
                "feedback": f"comparison exceeded its time or memory limit{hint}"}
    return {"score": float(right), "answered": True, "feedback": "correct" if right else "incorrect" + hint}
