#!/usr/bin/env python3
"""Write the GEPA paper's HotpotQA questions (arXiv 2507.19457: 150 train, 300 validation, 300 test) for this example.

    python prepare.py [--data DIR]

--data  where the two parquet files of HotpotQA's training set are kept (332 MB; huggingface.co/datasets/hotpotqa/
        hotpot_qa, distractor/train): downloaded there at the pinned revision when they are missing, and checked
        against their SHA-256 either way

The questions are drawn as the paper's artifact draws them (gepa-ai/gepa-artifact at cbefbc1, benchmarks/benchmark.py):
the training set in its order, its first 40% the test pool, the next 40% the validation pool, the last 20% the training
pool, and a sample of each with random.Random(1). The artifact reads the `fullwiki` training set, which holds the same
questions in the same order.

Writes here (utils/benchmark/): tasks/ (one task directory per question in Harbor's format: instruction.md, the
paragraphs and the question; task.toml, no network; no tests/: the judge, judge.py, runs on the host on the answers
only it reads), splits/, and the answers with their supporting paragraphs to .private/answers.jsonl. Needs pyarrow.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import urllib.request

from hermit.task.directory import write_task

HERE = Path(__file__).resolve().parent
DATASET = ("https://huggingface.co/datasets/hotpotqa/hotpot_qa/resolve/1908d6afbbead072334abe2965f91bd2709910ab/"
           "distractor/")
FILES = {"train-00000-of-00002.parquet": "76d3bb3048a7cc73c1958107c0c5872a00d7e7d00c105b81e92f6769e7822e68",
         "train-00001-of-00002.parquet": "713661628434fbb19fff7392e2e321e4ed107e3c7c7784d0690946e5f722763f"}
SIZES = {"train": 150, "val": 300, "test": 300}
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


def draw(ids: list[str], sizes: dict[str, int] = SIZES) -> dict[str, list[str]]:
    """The artifact's create_splits and trim_dataset over the question ids, in the dataset's order."""
    a, b = int(0.4 * len(ids)), int(0.8 * len(ids))
    pools = {"train": ids[b:], "val": ids[a:b], "test": ids[:a]}
    return {name: random.Random(1).sample(pools[name], sizes[name]) for name in sizes}


def read(paths: list[Path]) -> tuple[dict[str, list[str]], dict[str, dict]]:
    """The splits' ids and their rows."""
    import pyarrow.parquet as pq
    splits = draw([i for path in paths for i in pq.read_table(path, columns=["id"])["id"].to_pylist()])
    wanted = {i for ids in splits.values() for i in ids}
    rows = {row["id"]: row for path in paths for batch in pq.ParquetFile(path).iter_batches()
            for row in batch.to_pylist() if row["id"] in wanted}
    return splits, rows


def paragraphs(row: dict) -> dict[str, str]:
    """A question's paragraphs by title, in the dataset's order (a sentence carries its own leading space)."""
    return {title: "".join(sentences).strip()
            for title, sentences in zip(row["context"]["title"], row["context"]["sentences"], strict=True)}


def user_message(row: dict) -> str:
    texts = "\n\n".join(f"### {title}\n{text}" for title, text in paragraphs(row).items())
    return f"## Paragraphs\n\n{texts}\n\n## Question\n\n{row['question'].strip()}"


def private_row(row: dict) -> dict:
    """What only the judge reads: the answer, the supporting paragraphs (the feedback's) and the question's type."""
    support = set(row["supporting_facts"]["title"])
    return {"id": row["id"], "answer": row["answer"], "type": row["type"],
            "support": "\n".join(f"{title} | {text}" for title, text in paragraphs(row).items() if title in support)}


def write(here: Path, splits: dict[str, list[str]], rows: dict[str, dict]) -> None:
    """The task set under `here`, this script's earlier output replaced: task directories, splits and answers."""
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
        for tid in (i for ids in splits.values() for i in ids):
            write_task(here / "tasks" / tid, user_message(rows[tid]), environment={"network_mode": "no-network"})
            f.write(json.dumps(private_row(rows[tid]), ensure_ascii=False) + "\n")
    for name, ids in splits.items():
        (here / "splits" / f"{name}.txt").write_text("\n".join(ids) + "\n")
        (here / "splits" / f"smoke_{name}.txt").write_text("\n".join(ids[:SMOKE[name]]) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=Path("~/.cache/hermit/datasets/hotpotqa"))
    args = parser.parse_args()
    splits, rows = read([fetch(args.data.expanduser(), name, sha256) for name, sha256 in FILES.items()])
    write(HERE, splits, rows)
    print({name: len(ids) for name, ids in splits.items()})


if __name__ == "__main__":
    main()
