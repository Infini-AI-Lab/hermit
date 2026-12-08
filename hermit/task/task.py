"""One task: what the agent is given and what only the judge reads.

    task = Task.from_row({"id": "q1", "question": "...", "_private": {...}})
    task.public      # {"id": "q1", "question": "..."}: what the acting agent gets, and what a run records as its input
    task.private     # what the judge alone may read (answers, tests, held-out data); never given to the agent

A row of tasks.jsonl is all public: a task set keeps its answers apart (the judge reads them from where the agent's
sandbox cannot see, `.private/` beside the data), so `private` is empty for those rows. The split is a type, not a
convention: what an agent is handed is `task.public`, which has no field for the judge's own.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Mapping

PRIVATE = "_private"            # a row's key for what only the judge reads (a task directory's tests are private too)


@dataclass(frozen=True)
class Task:
    id: str
    public: Mapping[str, Any]
    private: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if PRIVATE in self.public:
            raise ValueError(f"task {self.id}: its public half holds {PRIVATE!r}, the judge's own")
        object.__setattr__(self, "public", MappingProxyType(dict(self.public)))
        object.__setattr__(self, "private", MappingProxyType(dict(self.private)))

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Task":
        """A row with an `id` (or `task_id`); its `_private` mapping, when it has one, is the judge's own."""
        row = dict(row)
        private = row.pop(PRIVATE, None) or {}
        tid = str(row.get("id", row.get("task_id")))
        if tid in ("None", ""):
            raise ValueError("every task needs an id")
        row.setdefault("id", tid)
        return cls(id=tid, public=row, private=private)

    def given(self) -> dict:
        """What the acting agent is handed: a copy of the public half."""
        return dict(self.public)

    def with_view(self, view: Callable[[dict], dict] | None) -> "Task":
        """Apply the dataset's view to a copy of the public fields, keeping its id and judge-owned data."""
        if view is None:
            return self
        public = view(deepcopy(self.given()))
        if "id" in public and public["id"] != self.public.get("id", self.id):
            raise ValueError(f"data.view gave the task {self.id!r} the id {public['id']!r}: "
                             "a view keeps each task's id, or gives none")
        private = self.private
        harbor_task = self.public.get("harbor_task")
        if harbor_task and harbor_task != public.get("harbor_task") and not private.get("task_dir"):
            # A projected index still runs the original task, even if its public view uses another name.
            private = {**private, "harbor_task": private.get("harbor_task") or harbor_task}
        return Task(self.id, public, private)

    def row(self) -> dict:
        """The task as a row again, what a judge is called with: the public half and, if any, the private one under
        `_private`."""
        return {**self.public, PRIVATE: dict(self.private)} if self.private else dict(self.public)


def as_task(value) -> Task:
    """A Task as it is, or one made from a row (what callers held before tasks were typed)."""
    return value if isinstance(value, Task) else Task.from_row(value)
