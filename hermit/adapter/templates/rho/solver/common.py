"""Shared helpers for the task routines: reading the instruction, the robot's state and the objects it names."""


def normalize(text):
    """The instruction in lower case, punctuation as spaces, single-spaced."""
    cleaned = str(text or "").lower()
    for mark in (".", ",", ";", ":", "!", "?"):
        cleaned = cleaned.replace(mark, " ")
    return " ".join(cleaned.split())


def mentions(instruction, words):
    return any(word in instruction for word in words)


def robot_state():
    """The robot's joints, gripper and end-effector pose (get_robot_state())."""
    return get_robot_state()


def locate(query):
    """The object a text query names: localize_object's result when it succeeded, else None (stub: not used yet)."""
    found = localize_object(query)
    return found if found.ok else None
