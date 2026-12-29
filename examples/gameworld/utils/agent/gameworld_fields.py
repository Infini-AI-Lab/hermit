"""A GameWorld task as the actor, the game service and the judge read it: {id, benchmark, task_id, game_id, task,
dev_seed, submissions, output_tokens}, the row prepare.py wrote (the test seeds are not in it: the judge's alone). A task directory has every field but its
id under task.toml's [metadata]; `gameworld_task` puts them back (data.view).

`read_rows` reads the same rows with the standard library alone: the game service runs in SIGame's own Python, where
hermit is not installed."""
from __future__ import annotations

from pathlib import Path
import tomllib


def gameworld_task(task: dict) -> dict:
    if "instruction" not in task:                       # already a row of that shape
        return dict(task)
    return {"id": task["id"], **(task.get("metadata") or {})}


def read_rows(tasks: Path) -> dict[str, dict]:
    """Every task's row by id, from the task directories prepare.py writes (task.toml's [metadata])."""
    rows = {}
    for toml in sorted(Path(tasks).glob("*/task.toml")):
        metadata = tomllib.loads(toml.read_text(encoding="utf-8")).get("metadata") or {}
        rows[toml.parent.name] = {"id": toml.parent.name, **metadata}
    return rows
