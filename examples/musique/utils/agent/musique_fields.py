"""A MuSiQue task as the agents and learners read it: {id, prompt}. The instruction of its task directory
(utils/benchmark/prepare.py) is the whole user message: the question's twenty paragraphs, then the question."""
from __future__ import annotations


def musique_task(task: dict) -> dict:
    return {"id": task["id"], "prompt": task["instruction"]}
