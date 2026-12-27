"""Generate one Harbor task per Google MBPP or EvalPlus MBPP+ record."""
from __future__ import annotations

import gzip
import itertools
import json
import re
import shutil
from pathlib import Path


_TASK = """schema_version = "1.4"
artifacts = ["/app/solution.py"]

[metadata]
benchmark = "{variant}"
source_id = "{source_id}"
split = "{split}"

[environment]
cpus = 1
memory_mb = 4096

[agent]
timeout_sec = 600.0

[verifier]
environment_mode = "separate"
network_mode = "no-network"
timeout_sec = 180.0
"""

_IMAGE = """FROM python:3.11-slim-bookworm
WORKDIR /app
"""
_PLUS = """RUN pip install --no-cache-dir --no-deps evalplus==0.3.1 && \\
    pip install --no-cache-dir numpy==2.2.6 psutil==7.0.0 datasets==3.6.0 tempdir==0.7.1 wget==3.2 appdirs==1.4.4
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HF_HUB_OFFLINE=1
"""


def _read(source: Path):
    opener = gzip.open if source.suffix == ".gz" else open
    with opener(source, "rt", encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if not rows:
        raise ValueError("empty MBPP source")
    plus = "plus_input" in rows[0]
    grouped = {"train": [], "val": [], "test": []}
    seen = set()
    for row in rows:
        key = row["task_id"]
        if plus:
            if key == "Mbpp/793" and row.get("plus_input") == {}:
                row["plus_input"] = []  # v0.2.0 serializes the empty list as an empty object.
            if not re.fullmatch(r"Mbpp/[1-9][0-9]*", str(key)) or not isinstance(row.get("plus_input"), list):
                raise ValueError(f"invalid MBPP+ task: {key!r}")
            split = "test"  # MBPP+ is an evaluation suite, including some original train IDs.
        else:
            if type(key) is not int or not 1 <= key <= 974 or not row.get("test_list"):
                raise ValueError(f"invalid Google MBPP task: {key!r}")
            if key <= 10:
                continue  # Few-shot exemplars reserved by Google.
            split = "test" if key <= 510 else "val" if key <= 600 else "train"
        if key in seen:
            raise ValueError(f"duplicate MBPP task: {key!r}")
        grouped[split].append(row)
        seen.add(key)
    if not seen:
        raise ValueError("no tasks after excluding MBPP exemplars")
    return plus, grouped


def _write(root: Path, row: dict, split: str, variant: str):
    plus = variant == "mbppplus"
    if plus:
        prompt = row["prompt"] + "\nEntry point: " + row["entry_point"]
        reference = row["prompt"] + row["canonical_solution"]
        private = row
    else:
        setup = row.get("test_setup_code", "")
        checks = "\n".join(row["test_list"])
        prompt = f"{row['text']}\n\nYour code should pass these tests:\n```python\n{setup}\n{checks}\n```"
        reference = row["code"]
        private = {"setup": setup, "tests": checks}

    root.mkdir()
    for name in ("environment", "solution", "tests"):
        (root / name).mkdir()
    (root / "task.toml").write_text(
        _TASK.format(variant=variant, source_id=row["task_id"], split=split), encoding="utf-8"
    )
    (root / "instruction.md").write_text(
        f"{prompt}\n\nWrite your Python solution to /app/solution.py. Include any required imports.\n",
        encoding="utf-8",
    )
    (root / "environment/Dockerfile").write_text(_IMAGE + (_PLUS if plus else ""), encoding="utf-8")
    (root / "solution/reference.py").write_text(reference, encoding="utf-8")
    (root / "tests/problem.json").write_text(json.dumps(private), encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("verify.py"), root / "tests/verify.py")
    for name, command in (
        ("solution/solve.sh", "cp /solution/reference.py /app/solution.py"),
        ("tests/test.sh", "exec python -I /tests/verify.py"),
    ):
        (root / name).write_text(f"#!/bin/bash\nset -eu\n{command}\n", encoding="utf-8")
        (root / name).chmod(0o755)


def prepare(source: Path, dest: Path, limit: int | None = None) -> dict[str, list[str]]:
    """Keep the original split assignment even in a small, round-robin smoke set."""
    if limit is not None and limit <= 0:
        raise ValueError("limit must be positive")
    plus, grouped = _read(source)
    variant = "mbppplus" if plus else "mbpp"
    ids = {split: [] for split in grouped}
    selected = 0
    for batch in itertools.zip_longest(*grouped.values()):
        for split, row in zip(grouped, batch):
            if row is None:
                continue
            number = str(row["task_id"]).split("/")[-1]
            name = f"{variant}-{number}"
            _write(dest / name, row, split, variant)
            ids[split].append(name)
            selected += 1
            if selected == limit:
                return ids
    return ids
