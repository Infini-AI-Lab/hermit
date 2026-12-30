"""Write GameWorld's 170 tasks (34 games, five tasks each), as SIGame's pinned catalog lists them, as hermit tasks:
one task directory (Harbor's format) per task.

    SIGAME_ROOT=/path/to/SIGame python prepare.py                      # splits/ here; tasks/ beside this script
    SIGAME_ROOT=/path/to/SIGame python prepare.py --preset smoke --tasks-dir /tmp/gw-tasks
    # launch.sh writes tasks into GAMEWORLD_OUT (not the checkout): smoke vs full only change the test seeds
    # splits/{all,objective05,train,test,smoke-train,smoke,game-<game id>}.txt stay in this folder

A row holds what the actor is told (`task`: the objective, the game's rules and its controls, SIGame's
`src/gpa/catalog/tasks.json` text) and the protocol's numbers: the seed every development submission plays
(`dev_seed`), the submissions a session has (`submissions`, SIGame's 8) and its output-token budget
(`output_tokens`, SIGame's 262,144). The seeds the judge plays the final program on are the task's private half
(task.toml's [verifier.env], GAMEWORLD_TEST_SEEDS): no agent, learner or session is given them. The objective's threshold and the evaluator are not in the row: they stay in SIGame's checkout
(`task-contracts.json`), which only the host's game service and the judge read.

SIGame plays every submission of a run on one seed (`random_seed`, default 42) and reports the best submission. The
development seed is that seed; the test seeds are new, so the judge's frozen score is held out (README: Protocol).

The task directory asks for no network (the actor reaches only its model, through the host's budget proxy, and the
game service, on forwarded loopback ports), declares what a session and its judge need (memory, timeouts) and has no
tests/: the judge runs on the host.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tomllib

from hermit.task.directory import write_task as write_task_dir

HERE = Path(__file__).resolve().parent
BENCHMARK = "gameworld"
CATALOG = Path("src/gpa/catalog/tasks.json")
SUBMISSIONS = 8                 # SIGame's development_rounds
OUTPUT_TOKENS = 262144          # SIGame's developer_output_tokens
DEV_SEED = 42                   # SIGame's random_seed
MEMORY_MB = 1536                # SIGame's developer container
AGENT_TIMEOUT_S = 18000 + 600   # SIGame's development_timeout_seconds, and the registration's initial capture
GAME_TIMEOUT_S = 900            # one held-out game (judge.py, which applies it to each)
PRESETS = {"full": {"test_seeds": [1001, 1002, 1003]}, "smoke": {"test_seeds": [1001]}}
SMOKE = ["01_05", "01_01"]      # 2048: SIGame's README task (tested), and the easiest of the game's five (learned)


def catalog(sigame_root: Path) -> list[dict]:
    path = Path(sigame_root) / CATALOG
    if not path.is_file():
        raise SystemExit(f"prepare: no task catalog at {path} (SIGAME_ROOT is SIGame's checkout)")
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit(f"prepare: {path} is not SIGame's task list")
    return rows


def write_task(tasks: Path, row: dict, test_seeds: list[int]) -> Path:
    """One row as a task directory: its fields but the id under [metadata], the test seeds under [verifier.env] (the
    judge's alone); no network."""
    instruction = (f"Write a program that plays GameWorld task {row['task_id']} ({row['game_id']}) in real time from "
                   f"the screen; develop it with up to {row['submissions']} one-minute submissions.")
    return write_task_dir(tasks / row["id"], instruction, metadata={k: v for k, v in row.items() if k != "id"},
                          agent={"timeout_sec": AGENT_TIMEOUT_S},
                          verifier={"timeout_sec": GAME_TIMEOUT_S * len(test_seeds),
                                    "env": {"GAMEWORLD_TEST_SEEDS": ",".join(map(str, test_seeds))}},
                          environment={"network_mode": "no-network", "memory_mb": MEMORY_MB})


def check_destination(tasks: Path, ids: set[str]) -> None:
    """Allow repeated smoke/full runs without deleting an arbitrary --tasks-dir."""
    if tasks.is_symlink():
        raise SystemExit(f"prepare: refusing linked tasks directory {tasks}")
    if not tasks.exists():
        return
    for task in tasks.iterdir():
        if (task.name not in ids or task.is_symlink() or not task.is_dir()
                or {f.name for f in task.iterdir()} != {"instruction.md", "task.toml"}
                or any(f.is_symlink() or not f.is_file() for f in task.iterdir())):
            raise SystemExit(f"prepare: unexpected entry {task}, choose an empty --tasks-dir")
        metadata = tomllib.loads((task / "task.toml").read_text(encoding="utf-8")).get("metadata", {})
        if metadata.get("benchmark") != BENCHMARK or metadata.get("task_id") != task.name:
            raise SystemExit(f"prepare: refusing to overwrite unrelated task {task}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", choices=sorted(PRESETS), default="full")
    ap.add_argument("--sigame-root", type=Path, default=os.environ.get("SIGAME_ROOT"))
    ap.add_argument("--tasks-only", action="store_true", help="skip shared splits for independent trials")
    ap.add_argument("--tasks-dir", type=Path, help="task directories (default: <this folder>/tasks)")
    ap.add_argument("--test-seeds", help="the judge's seeds, comma-separated (default: the preset's)")
    a = ap.parse_args(argv)
    if a.sigame_root is None:
        ap.error("--sigame-root or SIGAME_ROOT: SIGame's checkout")
    test_seeds = ([int(s) for s in a.test_seeds.split(",") if s.strip()] if a.test_seeds
                  else PRESETS[a.preset]["test_seeds"])
    if not test_seeds:
        ap.error("--test-seeds: at least one seed")
    if DEV_SEED in test_seeds:          # a seed a session plays would be scored as held out
        ap.error(f"seed {DEV_SEED} is the development seed; it cannot be a test seed")
    rows = [{"id": entry["task_id"], "benchmark": BENCHMARK, "task_id": entry["task_id"],
             "game_id": entry["game_id"], "task": entry["task"], "dev_seed": DEV_SEED,
             "submissions": SUBMISSIONS, "output_tokens": OUTPUT_TOKENS}
            for entry in catalog(a.sigame_root)]
    root = HERE
    tasks_dir = a.tasks_dir or root / "tasks"
    splits = root / "splits"
    if (splits.is_symlink() or tasks_dir.resolve().is_relative_to(splits.resolve())
            or splits.resolve().is_relative_to(tasks_dir.resolve())):
        ap.error("use separate task and split directories without a linked splits directory")
    ids = [r["id"] for r in rows]
    games = sorted({r["game_id"] for r in rows})
    if any(not name or name in (".", "..") or Path(name).name != name for name in ids + games):
        ap.error("invalid task or game id in catalog")
    check_destination(tasks_dir, set(ids))
    for row in rows:
        write_task(tasks_dir, row, test_seeds)
    if a.tasks_only:
        print(f"{len(rows)} tasks of {len(games)} games -> {tasks_dir}")
        return
    splits.mkdir(parents=True, exist_ok=True)
    # A split for each game: a cross-game protocol splits by game, never by task (a game's five tasks share its
    # rules and screens)
    fifth = {r["game_id"]: r["id"] for r in rows if r["id"].endswith("_05")}
    named = {"all": ids,
             "objective05": [fifth[g] for g in games if g in fifth],   # each game's fifth task (the paper's subset
             # is 31 of these); learned on half the games, tested on the other half, alternating in catalog order
             "train": [fifth[g] for g in games[0::2] if g in fifth], "test": [fifth[g] for g in games[1::2] if g in fifth],
             "smoke-train": [SMOKE[1]] if SMOKE[1] in ids else [], "smoke": [SMOKE[0]] if SMOKE[0] in ids else [],
             **{f"game-{g}": [r["id"] for r in rows if r["game_id"] == g] for g in games}}
    for name, members in named.items():
        path = splits / f"{name}.txt"
        if path.is_symlink():
            ap.error(f"refusing linked split {path}")
        path.write_text("".join(f"{i}\n" for i in members))
    print(f"{len(rows)} tasks of {len(games)} games -> {tasks_dir}")


if __name__ == "__main__":
    main()
