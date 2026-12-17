"""LiveMathBench's judge, on the host, as OpenCompass's LiveMathBenchEvaluator scores an answer
(opencompass/datasets/livemathbench/, commit 4f3812d4a1fb7ab80ab1f91e04494881400a165b): the answer is what its
`math_postprocess_v2` takes from the agent's reply (utils/agent/answer.py, the agent's answer hook), and a judge
model reads the question, the reference and that answer in OpenCompass's English judge prompt, at temperature 0 with
8,192 output tokens; the score is 1 when the last `\\boxed{}` of its reply is `yes`, else 0.

The judge model is a `<backend>/<model>` reference (docs/guides/model-backends.md) in LIVEMATHBENCH_JUDGE, by default
the paper's Qwen2.5-72B-Instruct on a local vLLM server (`vllm serve Qwen/Qwen2.5-72B-Instruct`); OpenCompass's
LiveMath-Judge (jnanliu/LiveMath-Judge) is the smaller one it offers. A judge call that fails raises: the run records a
failed judgement (`hermit eval` counts it among its errors, and as 0 in its mean_score)."""
from __future__ import annotations

import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from math_grading.benchmark import references  # noqa: E402

DEFAULT_JUDGE = "vllm/Qwen/Qwen2.5-72B-Instruct"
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
SETTINGS = {"temperature": 0.0, "max_tokens": 8192}      # OpenCompass's judge call: temperature 0, 8,192 out


_answers, _train = references(HERE, question=True)
_client = None


def client():
    """The judge model's chat client, once per process (Layer 1: hermit.agent.model)."""
    global _client
    if _client is None:
        from hermit.agent.model.backends import registry, resolve
        from hermit.agent.model.llm import ChatClient
        _client = ChatClient.from_spec(resolve(os.environ.get("LIVEMATHBENCH_JUDGE", DEFAULT_JUDGE),
                                               registry()).spec())
    return _client


def verdict(reply: str) -> str | None:
    """OpenCompass's extract_judge_label: the last `\\boxed{...}` of the judge's reply; `yes` is right."""
    found = re.findall(r"\\boxed{(.+?)}", reply or "")
    return found[-1] if found else None


def score(task: dict, output) -> dict:
    from hermit.agent.model.direct import Direct
    row = _answers[task["id"]]
    out = output.output if isinstance(output.output, dict) else {}
    given = out.get("answer") or ""
    prompt = JUDGE_PROMPT.format(question=row["question"], gold_answer=row["answer"], answer=given)
    try:
        reply = Direct(SETTINGS, client()).run(prompt)
    except Exception as exc:
        # A backend error body can echo the private prompt into results.jsonl.
        raise RuntimeError(f"LiveMathBench judge request failed ({type(exc).__name__})") from None
    said = verdict(reply.reply)
    right = said == "yes"
    hint = f"; the answer is {row['answer']}" if task["id"] in _train else ""
    return {"score": float(right), "answered": bool(given),
            "judge_verdict": said if said in ("yes", "no") else None,
            "judge_tokens": sum(u.input_tokens + u.output_tokens for u in reply.usage),
            "feedback": "correct" if right else "incorrect" + hint}
