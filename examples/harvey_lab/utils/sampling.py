"""Generate LAB split manifests from a metadata-only v1.4.0 checkout, without fetching documents."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from examples.harvey_lab.utils.prepare import (
    HERE, LOCK, check_blob, checkout_index, discover, document_root, task_id, validate,
)

WEIGHTS = {"train": 2, "val": 1, "test": 7}
Files = tuple[tuple[str, str], ...]     # a task's input files, sorted: relative path and Git blob


def area(name: str) -> str:
    return name.split("/", 1)[0]


def catalog(root: Path) -> dict[str, Files]:
    """Check every config against the pinned tree and list each task's input files."""
    index = checkout_index(root)
    configs = {path.removesuffix("/task.json") for path in index if path.endswith("/task.json")}
    source = root / "tasks"
    if source.is_symlink() or not source.is_dir():
        raise ValueError("expected a tasks directory")
    found = {path.relative_to(source).as_posix() for path in discover(source)}
    if found != configs or len(found) != LOCK["tasks"]:
        raise ValueError("missing or unexpected LAB tasks")
    documents = defaultdict(list)
    for path, blob in index.items():
        if path.startswith("firm-knowledge/dms/"):
            prefix, relative = "firm-knowledge/dms", path.removeprefix("firm-knowledge/dms/")
        elif "/documents/" in path:
            parent, relative = path.split("/documents/", 1)
            prefix = parent + "/documents"
        else:
            continue
        documents[prefix].append((relative, blob))
    trees = {prefix: tuple(sorted(items)) for prefix, items in documents.items()}
    result = {}
    for name in sorted(found):
        path = name + "/task.json"
        raw = (source / path).read_bytes()
        check_blob(raw, index[path], path)
        task = json.loads(raw)
        validate(task, name)
        result[name] = trees[document_root(name, task)]
    return result


def families(inputs: dict[str, Files], *, any_file: bool = False) -> dict[str, str]:
    """Connected components: scenario siblings and identical input sets, even across practice areas. `any_file` also
    connects tasks with any file in common; `sample` does not use it, since that would change the locked splits."""
    parent = {name: name for name in inputs}

    def representative(name):
        while name != parent[name]:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    first = {}
    for name in sorted(inputs):
        keys = [("scenario", re.sub(r"/scenario-[0-9]+$", "", name)), ("inputs", inputs[name])]
        if any_file and keys[1] not in first:
            keys += [("file", blob) for _, blob in inputs[name]]
        for key in keys:
            left = representative(name)
            right = representative(first.setdefault(key, name))
            parent[max(left, right)] = min(left, right)
    return {name: representative(name) for name in inputs}


def sample(inputs: dict[str, Files], size: int, seed: int = 42) -> dict[str, list[str]]:
    """Largest-remainder area quotas, then pack sampled families by decreasing size and area deficit."""
    total = len(inputs)
    if not 0 < size <= total or size % 10:
        raise ValueError("size must be a positive multiple of 10 within the catalog")

    def rank(name):
        return hashlib.sha256(f"{seed}:{name}".encode()).digest()

    strata = defaultdict(list)
    for name in inputs:
        strata[area(name)].append(name)
    quotas = {key: size * len(names) // total for key, names in strata.items()}
    order = sorted(strata, key=lambda key: (-(size * len(strata[key]) % total), rank(key)))
    for key in order[:size - sum(quotas.values())]:
        quotas[key] += 1

    family = families(inputs)
    groups = defaultdict(list)
    for key, names in strata.items():
        for name in sorted(names, key=rank)[:quotas[key]]:
            groups[family[name]].append(name)

    splits = {key: [] for key in WEIGHTS}
    counts = {key: Counter() for key in WEIGHTS}
    remaining = {key: weight * size // 10 for key, weight in WEIGHTS.items()}
    for group in sorted(groups, key=lambda key: (-len(groups[key]), rank(key))):
        members = groups[group]
        demand = Counter(map(area, members))
        choices = [key for key in splits if remaining[key] >= len(members)]
        if not choices:
            raise ValueError("cannot fit whole families; try a different sample size")

        def priority(key):
            deficit = sum(amount * (quotas[label] * WEIGHTS[key] - 10 * counts[key][label])
                          for label, amount in demand.items())
            return deficit, remaining[key], rank(group + ":" + key)

        chosen = max(choices, key=priority)
        splits[chosen].extend(members)
        counts[chosen].update(demand)
        remaining[chosen] -= len(members)
    return {key: sorted(names) for key, names in splits.items()}


def coverage(inputs: dict[str, Files], splits: dict[str, list[str]]) -> dict[str, list[str]]:
    """The whole benchmark, and what an adapter trained on the sample can be scored on: every task that no scenario
    and no input file connects to its training and validation tasks."""
    family = families(inputs, any_file=True)
    seen = {family[name] for key in ("train", "val") for name in splits[key]}
    return {"all": sorted(inputs), "heldout": sorted(name for name in inputs if family[name] not in seen)}


def manifests(splits: dict[str, list[str]], full: dict[str, list[str]] | None = None) -> dict[str, bytes]:
    selected = sorted(name for names in splits.values() for name in names)
    lists = {key: sorted(map(task_id, names)) for key, names in {**splits, **(full or {})}.items()}
    for names in (selected, (full or {}).get("all", [])):
        if len(set(map(task_id, names))) != len(names):
            raise ValueError("duplicate task ID")
    lists["selected"] = selected
    return {key + ".txt": ("\n".join(names) + "\n").encode() for key, names in lists.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--size", type=int, default=LOCK["sample_size"])
    parser.add_argument("--out", type=Path, help="new directory; omit to verify the checked-in splits")
    args = parser.parse_args()
    if args.size != LOCK["sample_size"] and not args.out:
        parser.error("custom sizes require --out")
    inputs = catalog(args.root)
    splits = sample(inputs, args.size, LOCK["seed"])
    full = coverage(inputs, splits)
    files = manifests(splits, full)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    if args.size == LOCK["sample_size"] and hashes != LOCK["split_sha256"]:
        raise ValueError("generated splits differ from dataset.lock")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        if args.out:
            (args.out / name).write_bytes(data)
        elif (HERE / "splits" / name).read_bytes() != data:
            raise ValueError(f"split differs from locked selection: {name}")
    print(json.dumps({key: len(names) for key, names in {**splits, **full}.items()}))


if __name__ == "__main__":
    main()
