"""RHO's task rows beside a benchmark of the cap-harness engine: its instances, its test rows and its REaaS rows,
written into a folder of the method's own (an RHO config folder's `tasks/` and `splits/`) from the benchmark's
prepared tasks (its utils/benchmark/prepare.py), with the engine's task writer (`--engine`: its
utils/benchmark/tasks.py, which reads tasks back as rows and writes a row as a task directory). The RHO folder's
tasks.sh runs it after the benchmark's prepare.py (the engine's launch.sh), with its splits' suites and seeds:

    python -m hermit.agent.evolver.methods.rho.rows --benchmark ../utils/benchmark --out . \
        --engine ../../cap_harness/utils/benchmark/tasks.py --suites <suites> --train-seeds <seeds> \
        --val-seeds <seeds> --test-suites <suites> --test-seeds <seeds>

This file is in the Evolver's folder, which every learner's sandbox shows, so it names no split's suites or seeds.

RHO selects at the level of instances (HELIX's instance-level Pareto frontier; arXiv:2606.16458 §3.1, A.1.2): an
instance is one (task, seed), one scene of the task under the engine's init mode (LIBERO: `seeded`), and each is a
row of its own, so that the Evolver's minibatches and its validation scores are per instance. The splits:

- `train`: `<task>__s<seed>` for every task of `--suites` (or `--tasks`) and every seed of `--train-seeds`: the
  minibatches (data.train). These rows ask the judge for the runs' evidence (`diagnostics: true`), which the
  mutation prompt shows (HELIX's per-example side information).
- `val`: the same tasks on `--val-seeds`: run only by the Evolver, through run_agent (data.val), for its validation
  scores; listed seed by seed (every task at the first validation seed, then the next), so that the first N ids, the
  staged validation's gate (`val_stage_size`), cover every task. No evidence is asked for.
- `test`: `test-<task>`, one row per task of `--test-suites` with every seed of `--test-seeds`, its score the task's
  success rate (data.test: the final adapter, frozen); `test_base`: the same for the training suites' own tasks on
  the test seeds (in distribution: the same tasks on seeds never trained or validated on).
- `reaas`: `reaas-<task>`, one per training task, with the training seeds as its development seeds: the rows the
  simulator service serves the mutator's sessions on (RHO's REaaS, `bin/sim` in a workspace of each), and only
  those seeds. They are in no split the Trainer reads; reaas.jsonl lists them for the Evolver.

The seed sets must not meet, and splits/rho.json records them. Every split file is written whole: this script's own
output.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys

SEPARATOR = "__"              # HELIX's group_key_separator: an instance id is <task>__s<seed>, its group the task


def seeds_of(value) -> list[int]:
    """The seeds a set names: `51-93`, `1,3,5`, or none."""
    out: list[int] = []
    for part in re.split(r"[,\s]+", str(value or "").strip()):
        if not part or part == "none":
            continue
        low, _, high = part.partition("-")
        out += list(range(int(low), int(high or low) + 1))
    return out


def seed_text(seeds: list[int]) -> str:
    """[51, 52, 53, 57] -> `51-53,57` (the engine reads either form)."""
    out: list[list[int]] = []
    for s in sorted(set(seeds)):
        if out and out[-1][1] == s - 1:
            out[-1][1] = s
        else:
            out.append([s, s])
    return ",".join(f"{a}-{b}" if b != a else str(a) for a, b in out)


def instance_id(task: str, seed: int) -> str:
    return f"{task}{SEPARATOR}s{seed:03d}"


@lru_cache(maxsize=None)
def engine(path: str):
    """The engine's task writer (its utils/benchmark/tasks.py), loaded from its own folder once."""
    module_path = Path(path).resolve()
    if str(module_path.parent) not in sys.path:
        sys.path.insert(0, str(module_path.parent))
    spec = importlib.util.spec_from_file_location(f"_cap_tasks_{abs(hash(str(module_path)))}", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def what(row: dict) -> str:
    return f"{row.get('benchmark') or 'robosuite'} suite `{row['suite']}`, task id {row['task_id']}"


def base_row(row: dict) -> dict:
    """The benchmark row's identity, without its seeds (the benchmark's preset is not RHO's)."""
    return {k: row[k] for k in ("benchmark", "suite", "task_id") if k in row}


def plan(rows: dict[str, dict], tasks: list[str], test_tasks: list[str], train: list[int], val: list[int],
         test: list[int]) -> dict[str, list[dict]]:
    """Every row of each split, in its split's order."""
    sets = {"training": set(train), "validation": set(val), "test": set(test)}
    names = list(sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if sets[a] & sets[b]:
                raise ValueError(f"the {a} and {b} seeds meet: {sorted(sets[a] & sets[b])[:10]}")
    for name, values in sets.items():
        if not values:
            raise ValueError(f"no {name} seeds")
    missing = [t for t in [*tasks, *test_tasks] if t not in rows]
    if missing:
        raise ValueError(f"tasks the benchmark does not have: {missing[:5]}")
    out = {"train": [], "val": [], "test": [], "test_base": [], "reaas": []}
    for task in tasks:
        for seed in train:
            out["train"].append({"id": instance_id(task, seed), **base_row(rows[task]), "group": task, "seed": seed,
                                 "eval_seeds": str(seed), "split": "train", "score_label": "training",
                                 "diagnostics": True})
    for seed in val:                                   # seed by seed: the first ids cover every task
        for task in tasks:
            out["val"].append({"id": instance_id(task, seed), **base_row(rows[task]), "group": task, "seed": seed,
                               "eval_seeds": str(seed), "split": "val", "score_label": "validation"})
    base = [t for t in tasks if t not in test_tasks]   # a training task named as a test task too: tested once
    for split, chosen in (("test", test_tasks), ("test_base", base)):
        for task in chosen:
            out[split].append({"id": f"test-{task}", **base_row(rows[task]), "group": task,
                               "eval_seeds": seed_text(test), "split": split, "score_label": "test"})
    for task in tasks:
        out["reaas"].append({"id": f"reaas-{task}", **base_row(rows[task]), "group": task,
                             "debug_seeds": seed_text(train), "unseen_seeds": "", "split": "reaas",
                             "role": "reaas"})
    return out


def text(row: dict) -> str:
    if row["split"] in ("train", "val"):
        return f"Run the policy repository on {what(row)}, seed {row['seed']} ({row['split']} instance)."
    if row["split"] == "reaas":
        return f"The mutator's simulator session on {what(row)}: its training seeds only."
    return f"Run the policy repository on {what(row)}, on the test seeds."


def write(benchmark: Path, out: Path, engine_tasks: Path, tasks: list[str], test_tasks: list[str],
          train: list[int], val: list[int], test: list[int]) -> dict[str, list[dict]]:
    eng = engine(str(engine_tasks))
    rows = eng.rows(benchmark / "tasks")
    chosen = plan(rows, tasks, test_tasks, train, val, test)
    for name in ("tasks", "splits"):                 # this script's own output: rewritten whole
        if (out / name).exists():
            shutil.rmtree(out / name)
    splits = out / "splits"
    splits.mkdir(parents=True)
    for split, split_rows in chosen.items():
        for row in split_rows:
            eng.write_task(out / "tasks", row, text(row))
        if split != "reaas":                          # the Evolver's own rows: reaas.jsonl, in no split
            (splits / f"{split}.txt").write_text("".join(f"{r['id']}\n" for r in split_rows))
    (splits / "test_all.txt").write_text("".join(f"{r['id']}\n" for r in chosen["test"] + chosen["test_base"]))
    (splits / "reaas.jsonl").write_text("".join(json.dumps(r) + "\n" for r in chosen["reaas"]))
    (splits / "rho.json").write_text(json.dumps({
        "tasks": tasks, "test_tasks": test_tasks, "seeds": {"train": train, "val": val, "test": test},
        "counts": {k: len(v) for k, v in chosen.items()},
        "note": "train/val: one row per (task, seed); test/test_base: one row per task with every test seed; "
                "reaas: the mutator's simulator rows, on the training seeds"}, indent=1))
    counts = ", ".join(f"{k} {len(v)}" for k, v in chosen.items())
    print(f"rho rows -> {out / 'tasks'}: {counts}")
    return chosen


def task_ids(rows: dict[str, dict], order: list[str], suites: list[str], ids: list[str]) -> list[str]:
    """The tasks named by id, else every task of the suites, in the benchmark's own order (its splits/all.txt)."""
    if ids:
        return ids
    return [tid for tid in order if rows[tid].get("suite") in suites]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--benchmark", type=Path, required=True, help="the benchmark's utils/benchmark (its tasks/)")
    ap.add_argument("--out", type=Path, required=True, help="where tasks/ and splits/ go")
    ap.add_argument("--engine", type=Path, required=True, help="the engine's task writer (utils/benchmark/tasks.py)")
    ap.add_argument("--suites", default="", help="the training suites (comma-separated)")
    ap.add_argument("--tasks", default="", help="the training tasks by id instead (comma-separated)")
    ap.add_argument("--test-suites", default="", help="the test suites (comma-separated)")
    ap.add_argument("--test-tasks", default="", help="the test tasks by id instead (comma-separated)")
    ap.add_argument("--train-seeds", required=True)
    ap.add_argument("--val-seeds", required=True)
    ap.add_argument("--test-seeds", required=True)
    a = ap.parse_args(argv)
    split = lambda text: [s for s in text.split(",") if s]
    rows = engine(str(a.engine)).rows(a.benchmark / "tasks")
    order = (a.benchmark / "splits" / "all.txt").read_text().split()     # the benchmark's own order of its tasks
    tasks = task_ids(rows, order, split(a.suites), split(a.tasks))
    test_tasks = task_ids(rows, order, split(a.test_suites), split(a.test_tasks))
    if not tasks or not test_tasks:
        ap.error("no training tasks or no test tasks: give --suites/--tasks and --test-suites/--test-tasks")
    write(a.benchmark, a.out, a.engine, tasks, test_tasks, seeds_of(a.train_seeds), seeds_of(a.val_seeds),
          seeds_of(a.test_seeds))


if __name__ == "__main__":
    main()
