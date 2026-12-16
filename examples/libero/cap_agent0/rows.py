"""CaP-Agent0's task rows on LIBERO-Pro: one row per trial (a task and one seed), from the benchmark's prepared tasks
(../utils/benchmark/prepare.py, which the engine's launcher runs first), written as task directories by the engine's
task writer (../../cap_harness/utils/benchmark/tasks.py) into tasks/ and splits/ here, which this folder's configs
read. tasks.sh runs it:

    python rows.py --benchmark ../utils/benchmark --out .

A CaP-Agent0 trial is one episode on one seed (cap-x runs 50 trials per task, trial t on LIBERO's saved state t - 1):
the actor's multi-turn loop runs on the row's `seed`, and the judge runs the final program once more on that seed
(`eval_seeds`). The engine runs LIBERO-Pro with `--init-mode seeded`, so a seed is a scene LIBERO samples, not one of
LIBERO's fifty saved states (see ../README.md, "The engine and the protocol").

The splits (each set of seeds apart from the others: tasks a training row ran are never test rows):

| split | rows | suites | seeds | runs it |
|---|---|---|---|---|
| collect | 200 | libero_object, _spatial, _goal, libero_10 (40 tasks) | 51-55 | paper.yaml: the single-turn tier |
| train | 200 | the same 40 tasks | 51-55 | continual.yaml: CaP-Agent0 |
| val | 60 | the six test suites (60 tasks) | 66 | continual.yaml's Evolver (run_agent) |
| test | 3000 | libero_{object,spatial,goal}_{swap,task} (Table 2) | 1-50 | eval |
| test_sample | 300 | the same 60 tasks | 1-5 | eval, a cheaper look (rows of test) |
| test_long | 1000 | libero_10_swap, libero_10_task (beyond Table 2) | 1-50 | eval: LIBERO-Long-Pro |

and the smoke's: collect_smoke and train_smoke (libero_object and libero_spatial task 0, seed 51), val_smoke
(libero_object_swap task 0, seed 66), test_smoke (libero_object_swap and libero_object_task task 0, seed 1).

A row: {id, benchmark, suite, task_id, seed, eval_seeds, score_label, role} and, for a collection row, the actor's
settings it runs with (multi_turn, vdm, ensemble), which win over agent.params.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "cap_harness" / "utils" / "benchmark"))
from tasks import rows as task_rows, write_task  # noqa: E402
sys.path.insert(0, str(HERE.parents[1] / "cap_harness" / "utils" / "agent"))
from sim import seeds_of  # noqa: E402

TRAIN_SUITES = ("libero_object", "libero_spatial", "libero_goal", "libero_10")
TEST_SUITES = tuple(f"libero_{family}_{kind}" for family in ("object", "spatial", "goal") for kind in ("swap", "task"))
LONG_SUITES = ("libero_10_swap", "libero_10_task")
# The single-turn, low-level tier the paper's library was synthesized from (its S3, by the paper; S3 and S4 in cap-x's
# compile; the engine's API reference has no usage examples, as S4): no VDM, no ensemble, no library
COLLECT = {"multi_turn": False, "vdm": False, "ensemble": "none"}
DEFAULTS = {"train": "51-55", "val": "66", "test": "1-50", "sample": "1-5"}


def trial(task: dict, seed: int, *, prefix: str = "", role: str, **settings) -> dict:
    return {"id": f"{prefix}{task['id']}-s{seed:03d}", "benchmark": task.get("benchmark") or "libero-pro",
            "suite": task["suite"], "task_id": int(task["task_id"]), "seed": seed, "eval_seeds": str(seed),
            "score_label": "trial", "role": role, **settings}


def text(row: dict) -> str:
    how = "the single-turn tier (the paper's collection)" if row.get("multi_turn") is False else "CaP-Agent0"
    return (f"One CaP-Agent0 trial, {how}: libero-pro suite `{row['suite']}`, task id {row['task_id']}, "
            f"seed {row['seed']}.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--benchmark", type=Path, required=True, help="the benchmark's utils/benchmark (prepared)")
    ap.add_argument("--out", type=Path, required=True)
    for name, value in DEFAULTS.items():
        ap.add_argument(f"--{name}-seeds", default=value)
    a = ap.parse_args(argv)
    seeds = {name: seeds_of(getattr(a, f"{name}_seeds")) for name in DEFAULTS}
    for one, other in (("train", "val"), ("train", "test"), ("val", "test")):
        if set(seeds[one]) & set(seeds[other]):
            ap.error(f"the {one} and {other} seeds overlap: {sorted(set(seeds[one]) & set(seeds[other]))[:10]}")
    if not set(seeds["sample"]) <= set(seeds["test"]):
        ap.error(f"the sample's seeds must be test seeds: {sorted(set(seeds['sample']) - set(seeds['test']))[:10]}")
    benchmark = task_rows(a.benchmark / "tasks")
    of = lambda *suites: [t for t in benchmark.values() if t["suite"] in suites and not t.get("rerun_of")]
    missing = [s for s in (*TRAIN_SUITES, *TEST_SUITES, *LONG_SUITES) if not of(s)]
    if missing:
        raise SystemExit(f"{a.benchmark / 'tasks'} has no task of {', '.join(missing)}: run its prepare.py first")
    order = lambda tasks: sorted(tasks, key=lambda t: (t["suite"], int(t["task_id"])))
    train_tasks = sorted(of(*TRAIN_SUITES), key=lambda t: (TRAIN_SUITES.index(t["suite"]), int(t["task_id"])))
    test_tasks = order(of(*TEST_SUITES))
    long_tasks = order(of(*LONG_SUITES))
    splits = {
        "collect": [trial(t, s, prefix="collect-", role="collect", **COLLECT) for t in train_tasks
                    for s in seeds["train"]],
        "train": [trial(t, s, role="train") for t in train_tasks for s in seeds["train"]],
        "val": [trial(t, s, role="val") for t in test_tasks for s in seeds["val"]],
        "test": [trial(t, s, role="test") for t in test_tasks for s in seeds["test"]],
        "test_long": [trial(t, s, role="test") for t in long_tasks for s in seeds["test"]],
    }
    splits["test_sample"] = [r for r in splits["test"] if r["seed"] in set(seeds["sample"])]
    first = lambda suite: next(t for t in train_tasks + test_tasks if t["suite"] == suite and int(t["task_id"]) == 0)
    smoke_train = [first("libero_object"), first("libero_spatial")]
    splits.update(collect_smoke=[trial(t, 51, prefix="collect-", role="collect", **COLLECT) for t in smoke_train],
                  train_smoke=[trial(t, 51, role="train") for t in smoke_train],
                  val_smoke=[trial(first("libero_object_swap"), 66, role="val")],
                  test_smoke=[trial(first(s), 1, role="test") for s in ("libero_object_swap", "libero_object_task")])
    rows = {r["id"]: r for split in splits.values() for r in split}
    for name, one in (("collect", "train"), ("train", "val")):     # ids are their split's alone, but test_sample
        assert not {r["id"] for r in splits[name]} & {r["id"] for r in splits[one]}
    tasks = a.out / "tasks"
    if tasks.exists():                                 # this script's own output: rewritten whole
        shutil.rmtree(tasks)
    for row in rows.values():
        write_task(tasks, row, text(row))
    out = a.out / "splits"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name, split in splits.items():
        (out / f"{name}.txt").write_text("".join(f"{r['id']}\n" for r in split))
    print(f"{len(rows)} CaP-Agent0 trials -> {tasks}; splits: " +
          ", ".join(f"{name} {len(split)}" for name, split in splits.items()))


if __name__ == "__main__":
    main()
