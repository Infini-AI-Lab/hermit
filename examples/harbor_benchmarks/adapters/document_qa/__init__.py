"""Shared packaging for single-image question answering tasks."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from itertools import islice, zip_longest
import json
from pathlib import Path
import shutil
import shlex
from typing import Iterable


@dataclass(frozen=True)
class Question:
    name: str
    question: str
    image: Path
    answers: list[str]
    source_split: str
    subset: str


def image_file(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or Path(relative).is_absolute():
        raise ValueError(f"Image outside dataset: {relative}")
    return path


def as_png(image: Path, dest: Path) -> str:
    with image.open("rb") as stream:
        png = stream.read(8) == b"\x89PNG\r\n\x1a\n"
    if png:
        shutil.copyfile(image, dest)
    else:
        try:
            from PIL import Image
        except ImportError as exc:
            raise ValueError(f"Install Pillow for non-PNG image {image}") from exc
        with Image.open(image) as original:
            original.convert("RGB").save(dest, format="PNG")
    if dest.stat().st_size > 20 * 2**20:
        raise ValueError(f"Image exceeds Hermit's attachment limit: {image}")
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def write_task(root: Path, benchmark: str, task: Question) -> str:
    if not task.question.strip() or not task.answers or any(not a.strip() for a in task.answers):
        raise ValueError(f"Missing question or reference answer for {task.name}")
    env, tests, solution = root / "environment", root / "tests", root / "solution"
    for folder in (env, tests, solution):
        folder.mkdir(parents=True)
    fingerprint = as_png(task.image, env / "image.png")
    prompt = (
        "Answer the following question using only the supplied image. "
        "Return the short answer alone, without explanation.\n\n"
        f"{task.question.strip()}\n"
    )
    (env / "question.txt").write_text(prompt, encoding="utf-8")
    (root / "instruction.md").write_text(
        f"The image is /app/image.png. Write your answer to /app/answer.txt.\n\n{prompt}",
        encoding="utf-8",
    )
    (root / "task.toml").write_text(f'''schema_version = "1.4"
[metadata]
benchmark = "{benchmark}"
source_split = "{task.source_split}"
subset = "{task.subset}"

[environment]
network_mode = "no-network"
cpus = 1
memory_mb = 2048
storage_mb = 4096
build_timeout_sec = 300.0

[agent]
timeout_sec = 300.0

[verifier]
timeout_sec = 30.0
''', encoding="utf-8")
    (env / "Dockerfile").write_text(
        "FROM python:3.12-slim\nWORKDIR /app\nCOPY image.png question.txt /app/\n",
        encoding="utf-8",
    )
    references = [a.strip() for a in task.answers]
    (tests / "gold.json").write_text(
        json.dumps({"benchmark": benchmark, "answers": references}) + "\n", encoding="utf-8"
    )
    shutil.copyfile(Path(__file__).with_name("verify.py"), tests / "verify.py")
    scripts = {
        tests / "test.sh": "exec python3 -I /tests/verify.py /app/answer.txt /logs/verifier",
        solution / "solve.sh": "printf '%s' " + shlex.quote(references[0]) + " > /app/answer.txt",
    }
    for path, body in scripts.items():
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)
    return fingerprint


def package(benchmark: str, dest: Path, groups: dict[str, Iterable[Question]],
            limit: int | None, *, release_overlaps: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Keep the original split membership when selecting a bounded smoke run."""
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    result: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    fingerprints: dict[str, dict[str, set[str]]] = {}
    ordered = (
        (split, task)
        for group in zip_longest(*(groups.get(s, ()) for s in result))
        for split, task in zip(result, group) if task is not None
    )
    for split, task in islice(ordered, limit):
        folder = dest / task.name
        if folder.exists():
            raise ValueError(f"Duplicate task {task.name}")
        fp = write_task(folder, benchmark, task)
        uses = fingerprints.setdefault(fp, {})
        uses.setdefault(split, set()).add(task.name)
        if len(uses) > 1:
            # Only the published ChartQA duplicates may cross split boundaries.
            allowed = (release_overlaps or {}).get(fp, [])
            if not all(names.issubset(allowed) for names in uses.values()):
                raise ValueError(f"Image shared across splits: {task.image}")
        result[split].append(task.name)
    if not fingerprints:
        raise ValueError(f"No labelled {benchmark} tasks found, check the dataset root")
    return result
