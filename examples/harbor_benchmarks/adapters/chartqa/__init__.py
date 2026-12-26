"""ChartQA official JSON and png/ layout to self-contained Harbor tasks."""
from __future__ import annotations

from itertools import zip_longest
import json
from pathlib import Path
from typing import Iterator

from ..document_qa import Question, image_file, package


def questions(folder: Path, split: str, kind: str) -> Iterator[Question]:
    index = folder / f"{split}_{kind}.json"
    if not index.exists():
        return
    for i, row in enumerate(json.loads(index.read_text(encoding="utf-8"))):
        if not isinstance(row.get("label"), (str, int, float)):
            raise ValueError(f"{index}: missing label at row {i}")
        yield Question(f"chartqa-{split}-{kind}-{i:06d}", row["query"],
                       image_file(folder / "png", row["imgname"]), [str(row["label"])],
                       split, kind)


def prepare(source: Path, dest: Path, limit: int | None = None) -> dict[str, list[str]]:
    root = source / "ChartQA Dataset" if (source / "ChartQA Dataset").is_dir() else source

    def rows(split: str):
        human = questions(root / split, split, "human")
        augmented = questions(root / split, split, "augmented")
        for pair in zip_longest(human, augmented):
            yield from (q for q in pair if q is not None)

    overlaps = json.loads(Path(__file__).with_name("overlap.json").read_text())
    return package("chartqa", dest, {s: rows(s) for s in ("train", "val", "test")}, limit,
                   release_overlaps=overlaps)
