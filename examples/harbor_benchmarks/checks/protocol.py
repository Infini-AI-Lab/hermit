"""Freeze a study before evaluation and audit complete, paired Hermit test records."""
from collections import defaultdict
import hashlib
import json
import math
from statistics import mean

# These are release-specific eligibility checks, not evidence of source identity.
EVAL = {"swebench_multilingual": 300, "livecodebench": 1055, "osworld": 360}
PARTITIONS = {"mbpp": (374, 90, 500), "alfworld": (3553, 140, 134),
              "chartqa": (28299, 1920, 2500), "metaworld": (40, 5, 5)}


PANEL = "panel-v1"
LIMITS = {"train": 50, "val": 24, "test": 100}


def panel(name, pool, groups=None):
    """Allocate proportional quotas by largest remainder, breaking ties by seeded hash."""
    if set(pool) != set(LIMITS):
        raise ValueError("unexpected source splits")
    ids = sum(pool.values(), [])
    if len(set(ids)) != len(ids) or (groups is not None and set(groups) != set(ids)):
        raise ValueError("duplicate or missing source IDs")
    result = {}
    for split, limit in LIMITS.items():
        def rank(key):
            return hashlib.sha256(f"{PANEL}:42:{name}:{split}:{key}".encode()).digest()

        rows = pool[split]
        if len(rows) <= limit:
            result[split] = sorted(rows)
            continue
        strata = defaultdict(list)
        for key in rows:
            group = groups[key] if groups is not None else "all"
            if name == "chartqa":
                group = key.split("-")[2]
            strata[group].append(key)
        quotas = {g: divmod(len(keys) * limit, len(rows)) for g, keys in strata.items()}
        leftover = limit - sum(q for q, _ in quotas.values())
        extra = set(sorted(strata, key=lambda g: (-quotas[g][1], rank(g)))[:leftover])
        chosen = []
        for g, keys in strata.items():
            n = quotas[g][0] + int(g in extra)
            chosen.extend(sorted(keys, key=rank)[:n])
        result[split] = sorted(chosen, key=rank)
    return result


def inventory(folder, manifest, splits):
    """Reconstruct the selected IDs from the complete pre-sampling partitions."""
    if "sampling" not in manifest:
        return splits
    if manifest["sampling"] != PANEL or manifest["limit"] is not None:
        raise ValueError("invalid study sampling protocol")
    pool = {s: (folder / f"splits/full_{s}.txt").read_text().splitlines() for s in LIMITS}
    name = manifest["name"]
    groups = json.loads((folder / "groups.json").read_text()) if name in EVAL else None
    if splits != panel(name, pool, groups):
        raise ValueError("split IDs do not match the fixed study panel")
    return pool


def plan(folder, manifest, splits):
    name = manifest["name"]
    pool = inventory(folder, manifest, splits)
    counts = tuple(len(pool[s]) for s in LIMITS)
    lock = json.loads((folder / "dataset.lock").read_text())
    source = lock["source"]
    if source.get("sampling") != manifest.get("sampling"):
        raise ValueError("sampling differs from lock")
    if any(manifest.get(k) != v for k, v in source.items()) or manifest["limit"] is not None:
        raise ValueError("need an uncapped bundle with matching lock metadata")
    if name in EVAL:
        complete = sum(counts) == EVAL[name] and (
            all(counts) if manifest["protocol"].startswith("research by ") else counts[:2] == (0, 0))
    elif name == "docvqa":
        # The number retained from train depends on document overlap with the holdout.
        population = source.get("population", {})
        complete = (all(counts) and counts[2] == population.get("holdout") == 5349
                    and population.get("train") == 39463
                    and population.get("excluded") == 39463 - sum(counts[:2]) >= 0)
    else:
        complete = counts == PARTITIONS[name]
    if not complete:
        raise ValueError(f"unexpected release coverage for {name}: {counts}")
    if name == "mbpp":
        for split, ids in zip(("train", "val", "test"), (range(601, 975), range(511, 601), range(11, 511))):
            if set(pool[split]) != {f"mbpp-{i}" for i in ids}:
                raise ValueError("expected the Google MBPP partition")
    # Trainer exposes this whole directory to the learner. Only the generated README is planned.
    info = folder / "task-info"
    readme = info / "README.md"
    if (info.is_symlink() or not info.is_dir() or set(info.iterdir()) != {readme}
            or readme.is_symlink() or not readme.is_file()):
        raise ValueError("expected only the generated regular file in task-info")
    paths = ["manifest.json", "run.yaml", "tasks.jsonl", "benchmark.yaml", "task-info/README.md",
             "dataset.lock", "splits/train.txt", "splits/val.txt", "splits/test.txt"]
    if name in EVAL:
        paths.append("groups.json")
    protocol = manifest["protocol"]
    if "sampling" in manifest:
        paths.extend(f"splits/full_{s}.txt" for s in LIMITS)
        protocol = f"{PANEL} / {protocol}"
    return {"benchmark": name, "protocol": protocol, "counts": manifest["counts"],
            "evolver": manifest["evolver"],
            "sha256": {p: hashlib.sha256((folder / p).read_bytes()).hexdigest() for p in paths}}


def scores(folder, adapter, ids, commit):
    """Read the single repeat written by hermit.evaluate.evaluate for this example."""
    summary = json.loads((folder / "summary.json").read_text())
    expected = dict(adapter=adapter, tasks=len(ids), repeats=1, errors=0, commit=commit)
    if any(summary[k] != v for k, v in expected.items()):
        raise ValueError(f"unexpected {adapter} evaluation summary")
    values = {}
    with (folder / "results.jsonl").open() as rows:
        for line in rows:
            row = json.loads(line)
            key = str(row["id"])
            if row["repeat"] != 1 or key in values:
                raise ValueError(f"unexpected repeat or duplicate ID in {adapter}")
            outcome = row.get("outcome") or {}
            judge = row.get("judge") or {}
            extra = judge.get("extra") or {}
            score = judge.get("score")
            reward = (extra.get("rewards") or {}).get("reward")
            if (row.get("status") != "ok" or outcome.get("status") != "ok" or outcome.get("unscored")
                    or extra.get("status") != "ok" or type(score) not in (int, float) or not 0 <= score <= 1
                    or type(reward) not in (int, float) or reward != score):
                raise ValueError(f"missing or invalid verifier result in {adapter}")
            values[key] = score
    if set(values) != set(ids) or not math.isclose(mean(values.values()), summary["mean_score"], abs_tol=1e-12):
        raise ValueError(f"test coverage or mean mismatch in {adapter}")
    return values


def report(run, frozen, ids, final_commit):
    base = scores(run / "eval/none", "none", ids, None)
    result = {k: frozen[k] for k in ("benchmark", "protocol", "counts", "evolver")}
    result["baseline"] = mean(base.values())
    if frozen["evolver"] == "opro":
        if not final_commit:
            raise ValueError("missing final adapter commit")
        final = scores(run / "eval/final", "final", ids, final_commit)
        delta = [final[k] - base[k] for k in ids]
        result.update(final=mean(final.values()), paired_delta=mean(delta),
                      wins=sum(v > 0 for v in delta), ties=delta.count(0), losses=sum(v < 0 for v in delta))
    return result
