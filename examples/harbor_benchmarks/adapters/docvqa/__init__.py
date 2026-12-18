"""Single-page DocVQA 2020 local evaluation on labelled pages only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterator

from ..document_qa import Question, image_file, package


def annotations(source: Path, split: str) -> list[dict]:
    for directory in (source / split, source):
        index = directory / f"{split}_v1.0.json"
        if index.is_file():
            rows = json.loads(index.read_text(encoding="utf-8"))["data"]
            for row in rows:
                row["image"] = image_file(directory, row["image"])
            return rows
    return []


def document(row: dict) -> str:
    return str(row.get("ucsf_document_id") or row["docId"])


def questions(rows: list[dict], split: str) -> Iterator[Question]:
    for row in rows:
        number = str(row["questionId"])
        if not number.isascii() or not number.isdigit() or len(number) > 40:
            raise ValueError(f"Bad DocVQA questionId {number!r}")
        if not isinstance(row.get("answers"), list) or not all(isinstance(a, str) for a in row["answers"]):
            raise ValueError(f"DocVQA question {number} has no labelled answers")
        yield Question(f"docvqa-{number}", row["question"], row["image"], row["answers"], split, "sp")


def prepare(source: Path, dest: Path, limit: int | None = None, *,
            population: dict | None = None) -> dict[str, list[str]]:
    # Official test labels are hidden. Keep all labelled validation pages out of evolution.
    train = annotations(source, "train")
    holdout = annotations(source, "val")
    original = len(train)
    held_out = {document(r) for r in holdout}
    train = [r for r in train if document(r) not in held_out]
    if population is not None:
        population.update(train=original, excluded=original - len(train), holdout=len(holdout))
    documents = {document(r) for r in train}
    ordered = sorted(documents, key=lambda x: hashlib.sha256(x.encode("utf-8")).digest())
    dev = set(ordered[:max(1, len(ordered) // 10)]) if len(ordered) > 1 else set()
    return package("docvqa", dest, {
        "train": questions([r for r in train if document(r) not in dev], "train"),
        "val": questions([r for r in train if document(r) in dev], "train"),
        "test": questions(holdout, "val"),
    }, limit)
