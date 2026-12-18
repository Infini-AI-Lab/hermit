#!/usr/bin/env python3
"""Write the SkillOpt paper's SearchQA split (arXiv 2605.23904: 400 train, 200 validation, 1,400 test) for this example.

    python prepare.py [--data DIR] [--split-dir SkillOpt/data/searchqa_id_split]

--data       where the two parquet files of huggingface.co/datasets/lucadiliello/searchqa are kept (325 MB): downloaded
             there at the pinned revision when they are missing, and checked against their SHA-256 either way
--split-dir  SkillOpt's data/searchqa_id_split (the ids only); without it the files are fetched from
             github.com/microsoft/SkillOpt at the pinned commit

Writes here (utils/benchmark/): tasks/ (one task directory per question in Harbor's format: instruction.md, SkillOpt's
user message, the snippets and the question; task.toml, the bare question under [metadata]; no tests/: the judge,
judge.py, runs on the host on the answers only it reads), splits/, seed_adapter/ (SkillOpt's initial SearchQA skill as
a prompt-only adapter), and the answers to .private/answers.jsonl. Needs pyarrow and the `skillopt` dependency group.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import urllib.request

from hermit.task.directory import write_task

HERE = Path(__file__).resolve().parent
SKILLOPT_COMMIT = "79124b37e9a6371e13b753f8bcd7adb1e493ade1"
DATASET = "https://huggingface.co/datasets/lucadiliello/searchqa/resolve/c1a979068ba118d85467179b704031d113d689cc/data/"
FILES = {"train-00000-of-00001-55e7116bea868a35.parquet":
         "effe1d14befa8a77d294d17dd10f34d20c47f3a27530c7d6d3429502411e2beb",
         "validation-00000-of-00001-2092e81367c2ca98.parquet":
         "45b85051c127c6ad17dbb10fc454b00c776b86201aa734a6c7772494689e82a1"}
SPLITS = ("train", "val", "test")
SMOKE = {"train": 4, "val": 2, "test": 4}


def fetch(folder: Path, name: str, sha256: str) -> Path:
    """The dataset's file in `folder`, downloaded when missing; a file that is not the pinned one is refused."""
    path = folder / name
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        part = path.with_name(name + ".part")
        with urllib.request.urlopen(DATASET + name, timeout=60) as response, open(part, "wb") as f:
            shutil.copyfileobj(response, f)
        os.replace(part, path)
    with open(path, "rb") as f:
        found = hashlib.file_digest(f, "sha256").hexdigest()
    if found != sha256:
        raise SystemExit(f"{path} is not the pinned file (SHA-256 {found}, not {sha256}): remove it and run again")
    return path


def split_ids(split_dir: Path | None, name: str) -> list[str]:
    if split_dir:
        items = json.loads((split_dir / name / "items.json").read_text(encoding="utf-8"))
    else:
        url = (f"https://raw.githubusercontent.com/microsoft/SkillOpt/{SKILLOPT_COMMIT}/data/searchqa_id_split/"
               f"{name}/items.json")
        with urllib.request.urlopen(url, timeout=60) as response:
            items = json.loads(response.read())
    return [str(item["id"]) for item in items]


def read_rows(paths: list[Path], wanted: set[str]) -> dict[str, dict]:
    import pyarrow.parquet as pq
    rows: dict[str, dict] = {}
    for path in paths:
        for batch in pq.ParquetFile(path).iter_batches(columns=["key", "question", "context", "answers"]):
            for row in batch.to_pylist():
                if row["key"] in wanted:
                    if row["key"] in rows:
                        raise SystemExit(f"question {row['key']} is in the dataset twice")
                    rows[row["key"]] = row
    if missing := sorted(wanted - set(rows)):
        raise SystemExit(f"{len(missing)} questions of the split are not in the dataset: {missing[:5]}")
    return rows


def write(here: Path, splits: dict[str, list[str]], rows: dict[str, dict]) -> None:
    """The task set under `here`, this script's earlier output replaced: task directories, splits and answers."""
    from skillopt.envs.searchqa.rollout import _build_user         # SkillOpt's user message, its truncation in it
    for name in ("tasks", "splits"):
        if (here / name).exists():
            shutil.rmtree(here / name)
    (here / "splits").mkdir(parents=True)
    private = here / ".private"
    private.mkdir(mode=0o700, exist_ok=True)
    private.chmod(0o700)                       # also when an earlier copy was looser
    answers = private / "answers.jsonl"
    answers.touch(mode=0o600)
    answers.chmod(0o600)
    with open(answers, "w", encoding="utf-8") as f:
        for tid in (i for name in SPLITS for i in splits[name]):
            row = rows[tid]
            write_task(here / "tasks" / tid, _build_user(row["question"], row["context"]),
                       metadata={"question": row["question"]}, environment={"network_mode": "no-network"})
            f.write(json.dumps({"id": tid, "answers": row["answers"]}, ensure_ascii=False) + "\n")
    for name, ids in splits.items():
        (here / "splits" / f"{name}.txt").write_text("\n".join(ids) + "\n")
        (here / "splits" / f"smoke_{name}.txt").write_text("\n".join(ids[:SMOKE[name]]) + "\n")


def write_seed(seed: Path) -> None:
    """SkillOpt's starting skill for SearchQA as a prompt-only adapter (start_from in the configs)."""
    import hermit
    import skillopt
    if seed.exists():
        shutil.rmtree(seed)
    shutil.copytree(Path(hermit.__file__).parent / "adapter" / "templates" / "prompt_only", seed)
    shutil.copyfile(Path(skillopt.__file__).parent / "envs" / "searchqa" / "skills" / "initial.md", seed / "ADAPTER.md")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path("~/.cache/hermit/datasets/searchqa"))
    parser.add_argument("--split-dir", type=Path)
    args = parser.parse_args()
    splits = {name: split_ids(args.split_dir, name) for name in SPLITS}
    paths = [fetch(args.data.expanduser(), name, sha256) for name, sha256 in FILES.items()]
    write(HERE, splits, read_rows(paths, {i for ids in splits.values() for i in ids}))
    write_seed(HERE / "seed_adapter")
    print({name: len(ids) for name, ids in splits.items()})


if __name__ == "__main__":
    main()
