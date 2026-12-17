"""Freeze a study before evaluation and audit complete, paired Hermit test records."""
import hashlib
import json
import math
from statistics import mean

# These are release-specific eligibility checks, not evidence of source identity.
EVAL = {"swebench_multilingual": 300, "livecodebench": 1055, "osworld": 360}
PARTITIONS = {"mbpp": (374, 90, 500), "alfworld": (3553, 140, 134),
              "chartqa": (28299, 1920, 2500), "metaworld": (40, 5, 5)}


def plan(folder, manifest, splits):
    name = manifest["name"]
    counts = tuple(len(splits[s]) for s in ("train", "val", "test"))
    lock = json.loads((folder / "dataset.lock").read_text())
    source = lock["source"]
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
            if set(splits[split]) != {f"mbpp-{i}" for i in ids}:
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
    return {"benchmark": name, "protocol": manifest["protocol"], "counts": manifest["counts"],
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
