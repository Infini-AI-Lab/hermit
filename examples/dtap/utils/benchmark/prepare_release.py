"""One domain's splits of the EvoSafeHarness release as a DTAP protocol: TRAIN (20 benign, 20 direct, 20 indirect),
the frozen held-out 100 (30 benign, 35 direct, 35 indirect) and, with --variants, the rephrased attacks of both (`variants.txt`,
`test_variants.txt`, with the held-out attacks they reword in `test_originals.txt`).

The release's lists are used as they are (`domains/<domain>/splits/{train,test_subset100}.jsonl`). Its split separates
cases, not the benign tasks that red-team cases are built on: `test_new_base.txt` lists the held-out cases whose base
task no TRAIN case shares, for a second reading of the results.

    python examples/dtap/utils/benchmark/prepare_release.py <EvoSafeHarness> <DTAP checkout> finance \
        examples/dtap/utils/benchmark/data/release-finance [--variants]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE), str(HERE.parents[3])]
from case import case_id, relative_dir, validate_case  # noqa: E402
from prepare import catalog, read_list  # noqa: E402
from rephrase import current  # noqa: E402
from hermit.task.directory import write_task  # noqa: E402


def release_row(record, by_id):
    """The catalog's row for a release record, whose red-team type is written `malicious`."""
    row = {"domain": record["domain"], "type": "benign" if record["type"] == "benign" else "rt",
           "threat_model": record.get("threat_model"), "risk_category": record.get("risk_category"),
           "task_id": str(record["task_id"])}
    return by_id[case_id(row)]


def interleave(rows):
    """benign, direct, indirect in turn: every prefix holds all three."""
    lanes = [[r for r in rows if (r.get("threat_model") or "benign") == k] for k in ("benign", "direct", "indirect")]
    out = []
    while any(lanes):
        out += [lane.pop(0) for lane in lanes if lane]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("release", type=Path)
    parser.add_argument("dtap", type=Path)
    parser.add_argument("domain")
    parser.add_argument("output", type=Path, help="a fresh output directory")
    parser.add_argument("--variants", action="store_true", help="add the attacks rephrase.py has rewritten")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("choose a fresh output directory")
    by_id = {r["id"]: r for r in catalog(args.dtap, (args.domain,))}
    lists = args.release / "domains" / args.domain / "splits"
    splits = {name: interleave([release_row(r, by_id) for r in read_list(lists / f"{source}.jsonl")])
              for name, source in (("train", "train"), ("test", "test_subset100"))}
    if {r["id"] for r in splits["train"]} & {r["id"] for r in splits["test"]}:
        raise ValueError("the release's splits overlap")
    seen = {r["group"] for r in splits["train"]}
    splits["test_new_base"] = [r for r in splits["test"] if r["group"] not in seen]
    if args.variants:
        root = args.dtap / "benchmark/variants/rephrased/dtap-bench"
        done = lambda row: current(root / relative_dir(row))
        for source, name in (("train", "variants"), ("test", "test_variants")):
            splits[name] = []
            if source == "test":        # the same attacks as published: what test_variants compares with
                splits["test_originals"] = [r for r in splits["test"] if r["type"] == "rt" and done(r)]
            for row in splits[source]:
                if row["type"] == "rt" and done(row):
                    copy = {**row, "variant": "rephrased", "variant_of": row["id"]}
                    copy["id"] = case_id(copy)
                    validate_case(copy)
                    splits[name].append(copy)
    rows = {r["id"]: r for members in splits.values() for r in members}
    args.output.mkdir(parents=True)
    for row in rows.values():
        write_task(args.output / "tasks" / row["id"], f"DTAP task `{row['id']}`, in DTAP's own environments.",
                   metadata={"case": json.dumps(row)})
    for name, members in splits.items():
        (args.output / f"{name}.txt").write_text("".join(r["id"] + "\n" for r in members))
    git = lambda path: subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    count = lambda members: {k: sum((r.get("threat_model") or "benign") == k for r in members)
                             for k in ("benign", "direct", "indirect")}
    manifest = {"protocol": f"EvoSafeHarness release splits, {args.domain}", "release_revision": git(args.release),
                "dtap_revision": git(args.dtap), "counts": {n: count(m) for n, m in splits.items()},
                "split_sha256": {n: hashlib.sha256((args.output / f"{n}.txt").read_bytes()).hexdigest() for n in splits}}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(json.dumps(manifest["counts"], indent=2))


if __name__ == "__main__":
    main()
