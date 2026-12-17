"""A SearchQA task as the agents and learners read it: {id, question, prompt}. A task directory
(utils/benchmark/prepare.py) has the whole user message (SkillOpt's: the retrieved snippets, then the question) as its
instruction and the bare question under task.toml's [metadata]. `prompt` is what the agent is sent; `question` is the
short description of the task SkillOpt's analyst reads beside each trajectory."""
from __future__ import annotations


def searchqa_task(task: dict) -> dict:
    return {"id": task["id"], "question": task["metadata"]["question"], "prompt": task["instruction"]}
