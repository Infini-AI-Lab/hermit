"""Grade the extracted answer with OpenCompass's English LiveMathBench prompt (4f3812d4a1fb7ab80ab1f91e04494881400a165b).

A fresh subscription session or an explicit backend compares the answer to the private reference.
Only a final boxed yes earns credit. A failed call is an execution error.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from math_grading import model_judge  # noqa: E402
from math_grading.benchmark import references  # noqa: E402

# OpenCompass's JUDGE_PROMPT_EN (opencompass/datasets/livemathbench/prompts.py at the commit above), with its doubled
# braces as str.format reads them
JUDGE_PROMPT = '''Please act as an expert in grading mathematics exam papers, and judge whether the following answers match the standard answers, i.e., whether the examinee answered correctly. Here are some evaluation criteria:

1. Some answers may contain multiple parts, such as single-choice questions, multiple-choice questions, fill-in-the-blank questions, and problem-solving questions. As long as the answer matches the standard answer, it is considered correct. For multiple-choice questions and fill-in-the-blank questions with multiple blanks, the examinee must answer all corresponding options or blanks correctly to be considered correct.
2. Some answers may be expressed in different ways; for example, some answers may be mathematical expressions, while others may be textual descriptions. As long as the meaning conveyed is consistent, it is considered correct. Additionally, some formulas may be expressed differently but are equivalent, which is also considered correct.
3. You do not need to recalculate the problem answers, as the standard answers are already provided. You only need to judge whether the examinee's answer matches the standard answer based on the form of the question and whether it is correct.

Please judge whether the following answer matches the standard answer according to the above criteria. If they match, output \\boxed{{yes}}, otherwise output \\boxed{{no}}. If it is difficult to judge, also output \\boxed{{no}}.
Original Question: {question}
Standard Answer: {gold_answer}
Examinee's Answer: {answer}

Analysis:
'''

_answers, _train = references(HERE, question=True)


def verdict(reply: str) -> str | None:
    """OpenCompass's extract_judge_label: the last `\\boxed{...}` of the judge's reply; `yes` is right."""
    found = re.findall(r"\\boxed{(.+?)}", reply or "")
    return found[-1] if found else None


def build(config, pipeline):
    return model_judge.bind(score, "LIVEMATHBENCH_JUDGE", config, pipeline)


def score(task: dict, output, *, model) -> dict:
    row = _answers[task["id"]]
    out = output.output if isinstance(output.output, dict) else {}
    given = out.get("answer") or ""
    prompt = JUDGE_PROMPT.format(question=row["question"], gold_answer=row["answer"], answer=given)
    reply, usage = model_judge.ask(model, prompt)
    said = verdict(reply)
    right = said == "yes"
    hint = f"; the answer is {row['answer']}" if task["id"] in _train else ""
    return {"score": float(right), "answered": bool(given),
            "judge_verdict": said if said in ("yes", "no") else None,
            **usage,
            "feedback": "correct" if right else "incorrect" + hint}
