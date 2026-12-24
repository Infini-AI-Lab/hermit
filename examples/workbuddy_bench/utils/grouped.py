"""Code sensitivity check: keep repository aliases together in a second partition."""
from collections import defaultdict
import json
from pathlib import Path
import random


def partition(rows):
    groups = defaultdict(list)
    for row in rows:
        # In v1.0 these include both 'httpx' and 'encode/httpx', etc.
        repo = row["metadata"]["repo"].casefold().split("/")[-1]
        if not repo:
            raise ValueError("missing repo")
        groups[repo].append(row["id"])
    keys = sorted(groups)
    random.Random(42).shuffle(keys)
    # Allocate whole groups, with singletons filling the final slots.
    parts = {"train": [], "val": [], "test": []}
    for key in keys:
        group = groups[key]
        for name, target in (("train", 16), ("val", 8), ("test", 56)):
            if len(parts[name]) + len(group) <= target:
                parts[name].extend(group)
                break
        else:
            raise ValueError("cannot allocate whole groups at these sizes")
    if list(map(len, parts.values())) != [16, 8, 56]:
        raise ValueError("expected the 80 Code tasks")
    return {k: sorted(v) for k, v in parts.items()}


if __name__ == "__main__":
    utils = Path(__file__).resolve().parents[1] / "code/utils"
    rows = [json.loads(line) for line in (utils / "tasks.jsonl").read_text().splitlines()]
    for name, ids in partition([r for r in rows if r["id"] == r["harbor_task"]]).items():
        (utils / "splits" / f"repo_{name}.txt").write_text("\n".join(ids) + "\n")
