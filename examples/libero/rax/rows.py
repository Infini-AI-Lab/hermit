"""LIBERO's forty tasks (RAX's catalog: Spatial, Object, Goal and Long, libero_10) as RAX sessions, in task directories
(Harbor's format; each read back as its row by `task_row`, this folder's data.view), and the splits this folder's
configs read. A row is one RAX session in code mode: its exploration layouts and episodes, and the formal layouts the
judge plays its submitted bundle on.

| split | its rows | exploration (collection 0: layout i is env.seed(1000 + i), then reset) | formal (the judge) |
|---|---|---|---|
| train | train-<task>, 40 | layouts 100-119 | official LIBERO, init states 0-42 (collection 1) |
| val | val-<task>, 40 | layouts 200-219 | official LIBERO, init states 43-49 (collection 1) |
| test | test-<task>, 40 | layouts 0-19 (RAX's own) | LIBERO-Pro swap, init states 0-49 (collection 2) |
| official | official-<task>, 40 | layouts 0-19 (RAX's own) | official LIBERO, init states 0-49 (the paper's table) |
| smoke | smoke-libero_spatial_0 | layouts 300-301 | official LIBERO, init states 0-1 |
| smoke_test | smoke_test-libero_spatial_0 | layouts 302-303 | LIBERO-Pro swap, init states 0-1 |

Exploration never plays a stored init state of any collection (RAX's collection 0 is fresh seeded resets of the
original task), and train, val, test and the smokes explore disjoint layouts (official explores test's: RAX's own).
Training and validation are scored only on official LIBERO's states, and on disjoint ones; test only on LIBERO-Pro's
swap states, which no training or validation session plays or is scored on. Twenty episodes is the paper's
exploration budget (Appendix C.7); RAX's optional second stage on swap layouts (collection 6) is not a split here.
`official` is the paper's protocol, for RAX as published: its states are the training and validation splits'.

    python rows.py --out .        (launch.sh)
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

SUITES = ("libero_spatial", "libero_object", "libero_goal", "libero_10")
TASKS = [f"{suite}_{i}" for suite in SUITES for i in range(10)]
EPISODES = 20
SPLITS = {
    "train": {"exploration_start": 100, "formal_collection": 1, "formal_first": 0, "formal_episodes": 43,
              "score_label": "official LIBERO init states 0-42"},
    "val": {"exploration_start": 200, "formal_collection": 1, "formal_first": 43, "formal_episodes": 7,
            "score_label": "official LIBERO init states 43-49"},
    "test": {"exploration_start": 0, "formal_collection": 2, "formal_first": 0, "formal_episodes": 50,
             "score_label": "LIBERO-Pro swap init states 0-49"},
    "official": {"exploration_start": 0, "formal_collection": 1, "formal_first": 0, "formal_episodes": 50,
                 "score_label": "official LIBERO init states 0-49"},
}
SMOKE = {   # one task, two episodes: a training row and a test row of its own (hermit refuses a task in both)
    "smoke": {"exploration_start": 300, "formal_collection": 1, "formal_first": 0, "formal_episodes": 2,
              "score_label": "official LIBERO init states 0-1"},
    "smoke_test": {"exploration_start": 302, "formal_collection": 2, "formal_first": 0, "formal_episodes": 2,
                   "score_label": "LIBERO-Pro swap init states 0-1"},
}


def task_row(task: dict) -> dict:
    """A task directory's row as it was written: its id and its [metadata] (every config's data.view)."""
    if "instruction" not in task:
        return dict(task)
    return {"id": task["id"], **(task.get("metadata") or {})}


def rows() -> dict[str, list[dict]]:
    out = {split: [{"id": f"{split}-{t}", "task": t, "split": split, "episodes": EPISODES, "exploration_collection": 0,
                    **settings} for t in TASKS] for split, settings in SPLITS.items()}
    for split, settings in SMOKE.items():
        out[split] = [{"id": f"{split}-libero_spatial_0", "task": "libero_spatial_0", "split": split, "episodes": 2,
                       "exploration_collection": 0, **settings}]
    return out


def instruction(row: dict) -> str:
    last = row["formal_first"] + row["formal_episodes"] - 1
    return (f"LIBERO task {row['task']}: one RAX exploration session in code mode, {row['episodes']} exploration "
            f"episodes on fresh layouts {row['exploration_start']}-{row['exploration_start'] + row['episodes'] - 1}; "
            f"the submitted bundle is scored on {row['score_label']} (collection {row['formal_collection']}, "
            f"layouts {row['formal_first']}-{last}).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=Path("."))
    args = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))     # the checkout's hermit, when run from here
    from hermit.task.directory import write_task
    out = args.out.resolve()
    for split, group in rows().items():
        for row in group:
            write_task(out / "tasks" / row["id"], instruction(row),
                       metadata={k: v for k, v in row.items() if k != "id"},
                       environment={"network_mode": "no-network"})
        (out / "splits").mkdir(parents=True, exist_ok=True)
        (out / "splits" / f"{split}.txt").write_text("".join(r["id"] + "\n" for r in group))


if __name__ == "__main__":
    main()
