"""Task router: run(task) reads the episode's instruction and dispatches it to a task routine.

Called once per episode with get_task_context(); task.language is the authoritative instruction. The returned dict is
kept as the program's result (informational only).
"""

ROUTES = (
    (("open", "close"), solve_articulated),
    (("turn on", "turn off", "switch"), solve_switch),
    (("put", "place", "pick", "stack", "push"), solve_pick_place),
)


def route(instruction):
    """The routine for an instruction: the first route one of whose words it mentions."""
    for words, routine in ROUTES:
        if mentions(instruction, words):
            return routine
    return solve_unrouted


def solve_unrouted(task, instruction):
    return {"routine": "unrouted", "status": "no routine for this instruction"}


def run(task):
    """Execute one episode. Returns a small status dict."""
    instruction = normalize(task.language)
    status = route(instruction)(task, instruction)
    return {"instruction": instruction, **status}
