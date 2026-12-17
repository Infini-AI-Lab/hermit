#!/usr/bin/env python3
"""Write MuSiQue-Ans v1.0 (arXiv 2108.00573) for this example: 150 train, 300 validation, 2,417 test questions.

    python prepare.py [--data DIR]

--data  where musique_ans_v1.0_train.jsonl and musique_ans_v1.0_dev.jsonl are kept (271 MB): downloaded there from
        huggingface.co/datasets/dgslibisey/MuSiQue at the pinned revision when they are missing, and checked against
        their SHA-256 either way, which is that of the two files in the release's own musique_v1.0.zip

The test questions are the development set, whole: the release keeps the test set's answers to its leaderboard. The
training questions are the first 150 of the training set shuffled with random.Random(1), and the validation questions
the next 300 in that order that share no single-hop question with them: MuSiQue composes its questions from single-hop
questions and keeps its development set's out of its training set, which this keeps between training and validation.

Writes here (utils/benchmark/): tasks/ (one task directory per question in Harbor's format: instruction.md, the
paragraphs and the question; task.toml, no network; no tests/: the judge, judge.py, runs on the host on the answers
only it reads), splits/, and the answers with their supporting paragraphs to .private/answers.jsonl.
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
DATASET = "https://huggingface.co/datasets/dgslibisey/MuSiQue/resolve/c8f4f8c9465fb69d31a8eae894c3fd509c4ca321/"
FILES = {"musique_ans_v1.0_train.jsonl": "83a75b1e11e4e9bb8f8308e72ac40ca617ae4431b3a0d955b61cab259248490a",
         "musique_ans_v1.0_dev.jsonl": "15fa63794d18a94ce12411aca6e2327e65b6e83b0b1490efab3f1962e48abf3b"}
TRAIN, VAL = 150, 300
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


def read(path: Path) -> dict[str, dict]:
    """A file's questions by id, in its order."""
    with open(path, encoding="utf-8") as f:
        return {row["id"]: row for row in map(json.loads, f)}


def hops(row: dict) -> set:
    """The ids of the single-hop questions a question is composed of."""
    return {step["id"] for step in row["question_decomposition"]}


def draw(train: dict[str, dict], dev: list[str]) -> dict[str, list[str]]:
    """The splits from the training set's rows by id, in the file's order, and the development set's ids."""
    order = random.Random(1).sample(list(train), len(train))
    picked = order[:TRAIN]
    used = set().union(*(hops(train[i]) for i in picked))
    val = [i for i in order[TRAIN:] if not hops(train[i]) & used][:VAL]
    if len(val) < VAL:
        raise SystemExit(f"only {len(val)} validation questions share no single-hop question with the training set")
    return {"train": picked, "val": val, "test": list(dev)}


def user_message(row: dict) -> str:
    texts = "\n\n".join(f"### {p['title']}\n{p['paragraph_text']}" for p in row["paragraphs"])
    return f"## Paragraphs\n\n{texts}\n\n## Question\n\n{row['question']}"


def private_row(row: dict) -> dict:
    """The judge's row: the answer and its aliases and the supporting paragraphs (the feedback's), which only it reads,
    and the number of hops, which the question's id also starts with."""
    return {"id": row["id"], "answers": [row["answer"], *row["answer_aliases"]],
            "hops": len(row["question_decomposition"]),
            "support": "\n".join(f"{p['title']} | {p['paragraph_text']}" for p in row["paragraphs"]
                                 if p["is_supporting"])}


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
    parser.add_argument("--data", type=Path, default=Path("~/.cache/hermit/datasets/musique"))
    args = parser.parse_args()
    train, dev = (read(fetch(args.data.expanduser(), name, sha256)) for name, sha256 in FILES.items())
    splits = draw(train, list(dev))
    write(HERE, splits, {**train, **dev})
    print({name: len(ids) for name, ids in splits.items()})


if __name__ == "__main__":
    main()
