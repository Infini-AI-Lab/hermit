"""RATs' task rows on LIBERO and LIBERO-PRO, and the splits the example's configs read (examples/libero/rats/): task
directories in Harbor's format (hermit.task.directory), each row's fields under [metadata], read back by the
cap-harness view (examples/cap_harness/utils/agent/fields.py:task_row). launch.sh writes them (into its runs folder,
rows/<key>/, one folder per set of options); by hand, from this folder:

    python rows.py --out .

The three splits share no row (what their tasks share, as LIBERO-PRO's suites perturb LIBERO's: docs/methods/rats.md,
"Data splits"):

- train (`play-<k>`): RATs' play iterations, `mode: play`. No benchmark task: RATs proposes its own tasks in LIBERO's
  scenes (its LIBERO catalog of objects and fixtures). Play starts in its bootstrap task, libero_spatial task 0 (as
  env_configs/libero/rats_libero_play.yaml does), and RATs falls back to that task when an iteration's own scene
  cannot be created before any was. RATs plays N = 50 iterations (arXiv:2606.19419 §4.1).
- val (`val-<suite>-t<NN>`): RATs Exec with the library frozen on the original LIBERO suites (Spatial, Object, Goal,
  Long) in init states 43-49, `mode: exec`: their 40 tasks less play's bootstrap task (39), which play may practise.
  RATs has no validation step; these rows serve the choice of a snapshot or a setting, not a held-out estimate of
  the test: LIBERO-PRO's `_swap` test tasks keep their originals' instructions and goals.
- test (`test-<suite>-t<NN>`): RATs Exec on LIBERO-PRO's six held-out suites (Object, Goal and Spatial under the
  position swap and the task perturbation: 60 tasks), init states 0-9: the paper's Table 1 (600 trials).
- test_full (`full-<suite>-t<NN>`): the eight LIBERO-PRO suites (with LIBERO-Long's two) in all 50 init states.
- smoke_train, smoke_val, smoke_test: one play iteration, the first validation row's first trial, one test trial.

An exec row is one RATs job (scripts/run_rats_libero_pro_batch.py): one task, all of its trials in one RATs process,
trial j in init state `first_state` + j; its score is the share of trials whose native success check passed.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil

from hermit.task.directory import write_task

ORIGINAL = ("libero_spatial", "libero_object", "libero_goal", "libero_10")
# Play's bootstrap task (RATs' env_configs/libero/rats_libero_play.yaml): play starts in it and falls back to it
BOOTSTRAP = ("libero_spatial", 0)
PAPER_TEST = ("libero_object_swap", "libero_object_task", "libero_goal_swap", "libero_goal_task",
              "libero_spatial_swap", "libero_spatial_task")
FULL_TEST = (*PAPER_TEST, "libero_10_swap", "libero_10_task")
TASKS_PER_SUITE = 10
INIT_STATES = 50


def states(value: str) -> tuple[int, int]:
    """`a-b` (inclusive) as (first, count), within LIBERO's 50 init states."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(value))
    if not m:
        raise argparse.ArgumentTypeError(f"init states as a-b, not {value!r}")
    first, last = int(m.group(1)), int(m.group(2) or m.group(1))
    if last < first or last >= INIT_STATES:
        raise argparse.ArgumentTypeError(f"init states {value}: within 0-{INIT_STATES - 1}")
    return first, last - first + 1


def play_row(k: int) -> dict:
    return {"id": f"play-{k:03d}", "mode": "play", "slot": k, "split": "train"}


def exec_row(prefix: str, split: str, suite: str, task_id: int, first: int, trials: int) -> dict:
    return {"id": f"{prefix}-{suite}-t{task_id:02d}", "mode": "exec", "suite": suite, "task_id": task_id,
            "first_state": first, "trials": trials, "split": split}


def instruction(row: dict) -> str:
    if row["mode"] == "play":
        return (f"Play iteration slot {row['slot']}: propose a task of your own in a LIBERO scene, attempt it, and "
                "update the skill library and the failure memory.")
    last = row["first_state"] + row["trials"] - 1
    return (f"Solve LIBERO suite `{row['suite']}`, task {row['task_id']}, in init states {row['first_state']}-{last} "
            "with the skill library frozen.")


def task_ids(value: str) -> range:
    """`a-b` (inclusive) as the task ids of each suite, within its ten."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(value))
    first, last = (int(m.group(1)), int(m.group(2) or m.group(1))) if m else (1, 0)
    if last < first or last >= TASKS_PER_SUITE:
        raise argparse.ArgumentTypeError(f"task ids {value!r}: a-b within 0-{TASKS_PER_SUITE - 1}")
    return range(first, last + 1)


def build(play: int, val_states: tuple[int, int], test_states: tuple[int, int],
          full_states: tuple[int, int], tasks: range = range(TASKS_PER_SUITE)) -> dict[str, list[dict]]:
    val = [exec_row("val", "val", s, t, *val_states) for s in ORIGINAL for t in tasks if (s, t) != BOOTSTRAP]
    return {
        "train": [play_row(k) for k in range(1, play + 1)],
        "val": val,
        "test": [exec_row("test", "test", s, t, *test_states) for s in PAPER_TEST for t in tasks],
        "test_full": [exec_row("full", "test_full", s, t, *full_states) for s in FULL_TEST for t in tasks],
        "smoke_train": [play_row(1)],
        "smoke_val": [exec_row("smoke-val", "smoke_val", val[0]["suite"], val[0]["task_id"], val_states[0], 1)],
        "smoke_test": [exec_row("smoke-test", "smoke_test", PAPER_TEST[0], 0, test_states[0], 1)],
    }


def write(out: Path, splits: dict[str, list[dict]]) -> None:
    for name in ("tasks", "splits"):                # this script's own output: rewritten whole
        if (out / name).exists():
            shutil.rmtree(out / name)
    (out / "splits").mkdir(parents=True)
    written = set()
    for split, rows in splits.items():
        for row in rows:
            if row["id"] not in written:
                write_task(out / "tasks" / row["id"], instruction(row),
                           metadata={k: v for k, v in row.items() if k != "id"},
                           environment={"network_mode": "no-network"})
                written.add(row["id"])
        (out / "splits" / f"{split}.txt").write_text("".join(f"{r['id']}\n" for r in rows))
    print(", ".join(f"{k}: {len(v)}" for k, v in splits.items()) + f" -> {out / 'tasks'}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True, help="where tasks/ and splits/ go")
    ap.add_argument("--play", type=int, default=50, help="play iterations (RATs: 50)")
    ap.add_argument("--val-states", type=states, default=states("43-49"))
    ap.add_argument("--test-states", type=states, default=states("0-9"), help="the paper's: the first ten")
    ap.add_argument("--full-states", type=states, default=states("0-49"))
    ap.add_argument("--tasks", type=task_ids, default=task_ids("0-9"),
                    help="the task ids of each suite in val, test and test_full (all ten by default)")
    a = ap.parse_args(argv)
    if a.play < 1:
        ap.error("--play: at least one iteration")
    write(a.out, build(a.play, a.val_states, a.test_states, a.full_states, a.tasks))


if __name__ == "__main__":
    main()
