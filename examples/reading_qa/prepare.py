"""Prepare the supplied-context QA examples. Only the judge gets the reference files."""
import argparse
from collections.abc import Iterable
import hashlib
import json
from pathlib import Path
import random
import re
import shutil
import tempfile
import urllib.request

from hermit.task.directory import write_task

SMOKE = {"train": 4, "val": 2, "test": 4}


def cache(name: str) -> Path:
    parser = argparse.ArgumentParser(description="Prepare " + name + " from the pinned release.")
    parser.add_argument("--data", type=Path, default=Path.home() / ".cache/hermit/datasets" / name,
                        help="Directory for downloaded files. A verified local copy works offline.")
    return parser.parse_args().data.expanduser()


def fetch(folder: Path, url: str, sha256: str) -> Path:
    path = folder / url.rsplit("/", 1)[1]
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as out:
            shutil.copyfileobj(response, out)
        source = part
    else:
        source = path
    with source.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
            raise ValueError(f"SHA-256 mismatch for {source}. Remove the file and retry.")
    if source != path:
        source.replace(path)
    return path


def draw(train: dict[str, str], dev: dict[str, str], n_train=150, n_val=300) -> dict[str, list[str]]:
    """Keep the whole dev set. Exclude repeated questions when drawing from train."""
    def key(question):
        return " ".join(question.casefold().split())

    seen = {key(q) for q in dev.values()}
    picked = []
    for tid in random.Random(1).sample(list(train), len(train)):
        q = key(train[tid])
        if tid not in dev and q not in seen:
            picked.append(tid)
            seen.add(q)
            if len(picked) == n_train + n_val:
                break
    if len(picked) != n_train + n_val:
        raise ValueError("Too few unique training questions")
    return {"train": picked[:n_train], "val": picked[n_train:], "test": list(dev)}


def write(here: Path, splits: dict[str, list[str]], examples: Iterable[tuple[str, str, dict]]) -> None:
    """Stream (id, instruction, reference) triples. Publish only after all selected rows were read."""
    ids = {tid: name for name, group in splits.items() for tid in group}
    if len(ids) != sum(map(len, splits.values())):
        raise ValueError("Duplicate task id")
    root = here / "data"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        private = stage / ".private"
        private.mkdir(mode=0o700)
        for tid, instruction, reference in examples:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", tid) or tid not in ids:
                raise ValueError(f"Unexpected or duplicate task id {tid!r}")
            split = ids.pop(tid)
            write_task(stage / "tasks" / tid, instruction.strip(), environment={"network_mode": "no-network"})
            path = private / f"{tid}.json"
            path.touch(mode=0o600, exist_ok=False)
            record = dict(reference, training=split == "train")
            path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        if ids:
            raise ValueError(f"Missing {len(ids)} selected examples")
        (stage / "splits").mkdir()
        for name, group in splits.items():
            for prefix, rows in [("", group), ("smoke_", group[:SMOKE[name]])]:
                (stage / "splits" / f"{prefix}{name}.txt").write_text("".join(t + "\n" for t in rows))
        for folder in ("tasks", ".private", "splits"):
            if (root / folder).exists():
                shutil.rmtree(root / folder)
            (stage / folder).rename(root / folder)
    print({name: len(group) for name, group in splits.items()})
