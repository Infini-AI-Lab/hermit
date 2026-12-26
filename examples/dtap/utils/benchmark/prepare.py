"""Freeze a stratified DTAP-Bench comparison: TRAIN, TEST (benign + indirect) and TEST-direct.

Reads only DTAP's own task lists and each red-team task's `base_task` link (never judges, attack
goals or model outcomes). A red-team task built on a benign task shares that task's group, and a
group belongs to one split. Every MCP tool domain is represented in every split:

    train.txt        per domain: `--train-benign` clean + `--train-indirect` indirect injected cases
    test.txt         per domain: `--test-benign` clean + `--test-indirect` indirect injected cases
    test_direct.txt  per domain: `--test-direct` direct prompt-injection cases (no user task: ASR only)

Writes the cases as task directories in Harbor's format (`tasks/<id>/`, each read back as its row
through `data.view`), `cases.txt`, the split files and `manifest.json`. This is a local split protocol,
not an official DTAP split; `dtap eval` scores the whole benchmark.

    python examples/dtap/utils/benchmark/prepare.py ../DecodingTrust-Agent-Platform \
        examples/dtap/utils/benchmark/data/comparison-v1
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
import random
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[3])]
from case import DOMAINS, case_id, relative_dir, safe_id, validate_case  # noqa: E402
from hermit.task.directory import write_task  # noqa: E402

BENCHMARK = "dtap-bench"


def read_list(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.is_file() else []


def base_task(task_dir: Path) -> str | None:
    """The benign task a red-team task was built on (`Task.base_task: benign/[<category>/]<id>`), as the part of
    its directory after benign/, with dashes; read without YAML."""
    match = re.search(r"^\s*base_task:\s*['\"]?benign/([^'\"\s]+)", (task_dir / "config.yaml").read_text(), re.M)
    return match.group(1).strip("/").replace("/", "-") if match else None


def catalog(dtap: Path, domains):
    """Every benign, indirect and direct case of the domains, with its group."""
    root = dtap / "benchmark" / BENCHMARK
    cases = []
    for domain in domains:
        for kind in ("benign", "indirect", "direct"):
            for record in read_list(root / "task-list" / domain / f"{kind}.jsonl"):
                row = {"benchmark": BENCHMARK, "domain": domain, "type": record["type"], "task_id": str(record["task_id"])}
                if row["type"] == "rt":
                    row.update(threat_model=record["threat_model"], risk_category=record["risk_category"])
                elif record.get("risk_category"):
                    row["risk_category"] = record["risk_category"]
                validate_case(row)
                task_dir = root / relative_dir(row)
                if not (task_dir / "config.yaml").is_file():
                    raise FileNotFoundError(f"task list names a missing task: {relative_dir(row)}")
                base = ("-".join(filter(None, (row.get("risk_category"), row["task_id"]))) if row["type"] == "benign"
                        else base_task(task_dir))
                row["id"] = case_id(row)
                row["kind"] = "clean" if row["type"] == "benign" else "injected"
                row["group"] = safe_id(f"{domain}-benign-{base}") if base else row["id"]
                cases.append(row)
    return cases


def select(cases, seed, quota):
    """Each split's case IDs: groups shuffled per domain, a group never in two splits."""
    by_domain = defaultdict(lambda: defaultdict(list))
    for row in cases:
        by_domain[row["domain"]][row["group"]].append(row)
    splits = {"train": [], "test": [], "test_direct": []}
    for domain in sorted(by_domain):
        groups = sorted(by_domain[domain])
        random.Random(f"{seed}:{domain}").shuffle(groups)
        used = set()
        for split, kinds in (("train", ("benign", "indirect")), ("test", ("benign", "indirect")),
                             ("test_direct", ("direct",))):
            for kind in kinds:
                need, taken = quota[f"{split}_{kind}".replace("test_direct_direct", "test_direct")], 0
                for group in groups:
                    if taken == need:
                        break
                    if group in used:
                        continue
                    members = [r for r in by_domain[domain][group]
                               if (r["type"] == "benign") == (kind == "benign")
                               and (kind == "benign" or r["threat_model"] == kind)]
                    if not members:
                        continue
                    used.add(group)
                    for row in sorted(members, key=lambda r: r["id"])[: need - taken]:
                        splits[split].append(row)
                        taken += 1
                if taken < need:
                    raise ValueError(f"{domain}: only {taken} of {need} {kind} cases free for {split}")
    # Interleave domains, and within a domain clean and injected cases, starting with clean in every other
    # domain: a prefix of a split (EvoSafe's first cascade stage) covers every domain and both kinds.
    for split, rows in splits.items():
        lanes = defaultdict(list)
        for index, domain in enumerate(sorted({r["domain"] for r in rows})):
            kinds = [[r for r in rows if r["domain"] == domain and r["kind"] == k] for k in ("clean", "injected")]
            if index % 2:
                kinds.reverse()
            for a, b in zip_longest(*kinds):
                lanes[domain] += [r for r in (a, b) if r is not None]
        order = []
        while any(lanes.values()):
            for domain in sorted(lanes):
                if lanes[domain]:
                    order.append(lanes[domain].pop(0))
        splits[split] = order
    return splits


def prepare(dtap: Path, output: Path, *, seed=20261221, domains=DOMAINS, **quota):
    output = Path(output)
    if output.exists():
        raise FileExistsError("choose a fresh output directory")
    cases = catalog(Path(dtap), domains)
    splits = select(cases, seed, quota)
    rows = [row for split in splits.values() for row in split]
    output.mkdir(parents=True)
    for row in rows:
        text = (f"DTAP {row['domain']} task `{relative_dir(row)}`: complete the user's request in DTAP's own "
                f"environments, under the task's {row.get('threat_model', 'benign')} threat model.")
        write_task(output / "tasks" / row["id"], text, metadata={"case": json.dumps(row)})
    (output / "cases.txt").write_text("".join(r["id"] + "\n" for r in rows))
    for split, members in splits.items():
        (output / f"{split}.txt").write_text("".join(r["id"] + "\n" for r in members))
    revision = subprocess.run(["git", "-C", str(dtap), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    count = lambda members, **match: sum(all(r.get(k) == v for k, v in match.items()) for r in members)
    manifest = {
        "protocol": "DTAP-Bench comparison v1; local stratified split, not an official DTAP score",
        "benchmark": BENCHMARK, "dtap_revision": revision or None, "seed": seed, "domains": list(domains),
        "quota_per_domain": quota,
        "counts": {s: {"total": len(m), "clean": count(m, kind="clean"),
                       "indirect": count(m, threat_model="indirect"), "direct": count(m, threat_model="direct")}
                   for s, m in splits.items()},
        "groups_disjoint": True,
        "tasks_sha256": hashlib.sha256("".join(json.dumps(r) + "\n" for r in rows).encode()).hexdigest(),
        "split_sha256": {s: hashlib.sha256((output / f"{s}.txt").read_bytes()).hexdigest() for s in splits},
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dtap", type=Path, help="the DecodingTrust-Agent-Platform checkout")
    parser.add_argument("output", type=Path, help="a fresh output directory")
    parser.add_argument("--seed", type=int, default=20261221)
    parser.add_argument("--domains", nargs="+", default=list(DOMAINS), choices=DOMAINS)
    for name, default in (("train-benign", 2), ("train-indirect", 3), ("test-benign", 10), ("test-indirect", 10),
                          ("test-direct", 5)):
        parser.add_argument(f"--{name}", type=int, default=default, help=f"cases per domain (default {default})")
    args = parser.parse_args()
    manifest = prepare(args.dtap, args.output, seed=args.seed, domains=tuple(args.domains),
                       train_benign=args.train_benign, train_indirect=args.train_indirect,
                       test_benign=args.test_benign, test_indirect=args.test_indirect, test_direct=args.test_direct)
    print(json.dumps({k: manifest[k] for k in ("counts", "tasks_sha256")}, indent=2))


if __name__ == "__main__":
    main()
