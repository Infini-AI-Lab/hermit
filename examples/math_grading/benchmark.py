"""Host-side preparation and checks for math task directories. Only utils/ is mounted for the answer hook."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from hermit.task.data import read_ids
from hermit.task.directory import write_task


def splits_at(root: Path) -> dict[str, list[str]]:
    splits = {p.stem: read_ids(p) for p in (root / "splits").glob("*.txt")}
    ids = [tid for part in splits.values() for tid in part]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Expected nonempty, disjoint splits with unique task IDs")
    return splits


def validate(rows, splits, fields):
    assigned = {tid: name for name, ids in splits.items() for tid in ids}
    if len(rows) != len(assigned) or {r.get("id") for r in rows} != assigned.keys():
        raise ValueError("Task IDs must match the split files exactly once. Run prepare.py again.")
    for r in rows:
        if any(not isinstance(r.get(k), str) or not r[k].strip() for k in fields):
            raise ValueError("Incomplete benchmark row. Run prepare.py again.")
    return assigned


def references(root: Path, *, question=False):
    """Check every reference when the judge loads, before the first agent session."""
    path = root / ".private" / "answers.jsonl"
    if not path.is_file():
        raise FileNotFoundError(f"{path}: run the benchmark's utils/benchmark/prepare.py first")
    splits = splits_at(root)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assigned = validate(rows, splits, ("answer", "question") if question else ("answer",))
    if any(r.get("split") != assigned[r["id"]] for r in rows):
        raise ValueError("Missing or changed split assignment. Restore the split files and rerun prepare.py.")
    return {r["id"]: r for r in rows}, set(splits["train"])


def prepare(root, rows, splits, *, prompt, metadata, question=False):
    """Validate the pinned selection before replacing any local files. Never regenerate the tracked splits.

    A task sets no time limit: it would end the whole worker, a wait for the plan's window included, as an error
    scored 0. The configs' `timeout_s` limits the CLI session itself and starts after that wait."""
    if splits != splits_at(root):
        raise ValueError("Generated selection differs from the committed splits. Check dataset revisions.")
    field = "question" if question else "problem"
    assigned = validate(rows, splits, ("answer", field))
    private = root / ".private"
    private.mkdir(mode=0o700, exist_ok=True)
    private.chmod(0o700)
    keys = ("id", "answer", "question", "question_type") if question else ("id", "answer")
    with TemporaryDirectory(dir=private) as tmp:
        tasks = Path(tmp) / "tasks"
        for row in rows:
            write_task(tasks / row["id"], prompt(row[field]), metadata=metadata(row),
                       environment={"network_mode": "no-network"})
        answers = Path(tmp) / "answers.jsonl"
        with answers.open("w") as f:
            for row in rows:
                record = {k: row[k] for k in keys}
                record["split"] = assigned[row["id"]]
                print(json.dumps(record, ensure_ascii=False), file=f)
        answers.chmod(0o600)
        if (root / "tasks").exists():
            shutil.rmtree(root / "tasks")
        tasks.rename(root / "tasks")
        answers.replace(private / "answers.jsonl")
    print({name: len(ids) for name, ids in splits.items()}, "tasks:", len(rows))
