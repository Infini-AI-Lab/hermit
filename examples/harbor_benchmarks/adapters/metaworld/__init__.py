"""One goal-observable Meta-World task family per Harbor trial."""
from __future__ import annotations

import json
import shutil
from itertools import zip_longest
from pathlib import Path

HERE = Path(__file__).parent
MANIFEST = HERE / "ml45.json"


def _write(task, row):
    task.mkdir()
    shutil.copyfile(HERE / "task.toml", task / "task.toml")
    name = row["env"]
    description = (HERE / "instruction.md").read_text().replace("ENV_NAME", name)
    (task / "instruction.md").write_text(description)
    env = task / "environment"
    env.mkdir()
    for path in ("Dockerfile", "sim.py"):
        shutil.copyfile(HERE / path, env / path)
    (env / "env.txt").write_text(name + "\n")
    tests = task / "tests"
    tests.mkdir()
    (tests / "seeds.json").write_text(json.dumps(row["seeds"]) + "\n")
    shutil.copyfile(HERE / "test.sh", tests / "test.sh")
    (tests / "test.sh").chmod(0o755)


def prepare(source: Path, dest: Path, limit: int | None = None) -> dict[str, list[str]]:
    if source.is_dir():
        source = source / "ml45.json"
    known = {row["env"] for row in json.loads(MANIFEST.read_text())}
    groups = {split: [] for split in ("train", "val", "test")}
    seen = set()
    rows = json.loads(source.read_text())
    if not isinstance(rows, list) or not rows or (limit is not None and limit < 1):
        raise ValueError("Provide a nonempty Meta-World JSON list and positive limit")
    for row in rows:
        name, seeds = row["env"], row["seeds"]
        if name not in known or row["split"] not in groups or name in seen:
            raise ValueError(f"Unknown, duplicate or incorrectly split Meta-World task {name}")
        if not (isinstance(seeds, list) and 1 <= len(seeds) <= 50
                and all(type(s) is int and 1 <= s < 2**32 for s in seeds)
                and len(set(seeds)) == len(seeds)):
            raise ValueError("Use 1–50 distinct positive uint32 seeds (0 is reserved for practice)")
        groups[row["split"]].append(row)
        seen.add(name)
    result = {key: [] for key in groups}
    for batch in zip_longest(*groups.values()):
        for row in batch:
            if row:
                name = "metaworld-" + row["env"]
                _write(dest / name, row)
                result[row["split"]].append(name)
                if limit is not None and sum(map(len, result.values())) >= limit:
                    return result
    return result
