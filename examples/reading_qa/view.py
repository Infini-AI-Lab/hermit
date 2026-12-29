"""Only the task identifier and rendered instruction go to the agent and learner."""


def question(task):
    return {"id": task["id"], "prompt": task["instruction"]}
