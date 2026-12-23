"""Build evaluation-only Harbor task directories from the three upstream exports."""
import argparse
import base64
import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from hermit.task.directory import write_task

ROOT = Path(__file__).resolve().parent
COUNTS = {"browsecomp": 1266, "deepsearchqa": 900, "webshop": 500}


def decode(value, canary):
    """OpenAI simple-evals' published BrowseComp CSV encoding."""
    raw = base64.b64decode(value, validate=True)
    key = hashlib.sha256(canary.encode()).digest()
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(raw)).decode()


def prepare(name, source, root=ROOT / "data", limit=None):
    count = COUNTS[name] if limit is None else limit
    if not 1 <= count <= COUNTS[name]:
        raise ValueError("invalid evaluation size")
    target = root / name
    root.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)
    shopping = name == "webshop"
    with TemporaryDirectory(dir=root) as tmp, source.open(encoding="utf-8-sig", newline="") as f:
        stage = Path(tmp)
        ids = []
        for i, row in enumerate(csv.DictReader(f)):
            if i == count:
                break
            problem = row["problem"]
            answer = None if shopping else row["answer"]
            if name == "browsecomp":
                problem, answer = (decode(v, row["canary"]) for v in (problem, answer))
            if not problem.strip() or (not shopping and not answer.strip()):
                raise ValueError(f"empty field at row {i}")
            key = f"{name}-{i:04d}"
            ids.append(key)
            metadata = {"goal": i} if shopping else {}
            if name == "deepsearchqa":
                metadata["answer_type"] = row["answer_type"]
            task = write_task(stage / "tasks" / key, problem.strip(), metadata=metadata,
                              environment={"network_mode": "no-network" if shopping else "public",
                                           "memory_mb": 16384},
                              # No [agent] limit: it would end the worker while it waits for the plan's window, as
                              # an error scored 0. The configs' timeout_s limits the Codex session itself.
                              verifier={"timeout_sec": 120})
            if not shopping:
                (task / "tests").mkdir()
                (task / "tests/answer.json").write_text(json.dumps(answer), encoding="utf-8")
        if len(ids) != count:
            raise ValueError(f"expected {count} rows, found {len(ids)}")
        (stage / "train.txt").touch()
        (stage / "test.txt").write_text("\n".join(ids) + "\n")
        (stage / "smoke.txt").write_text(ids[0] + "\n")
        stage.rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=COUNTS)
    parser.add_argument("source", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    print(prepare(args.name, args.source, limit=args.limit))
