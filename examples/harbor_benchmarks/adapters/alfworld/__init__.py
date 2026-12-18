"""Convert ALFWorld's released TextWorld games to independent Harbor trials."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
import shutil
from itertools import zip_longest
from pathlib import Path

HERE = Path(__file__).parent
SPLITS = {"train": "train", "val": "valid_seen", "test": "valid_unseen"}
GAME_KEYS = ("pddl_domain", "pddl_problem", "grammar")


def _games(source, split):
    for path in sorted((source / SPLITS[split]).rglob("game.tw-pddl")):
        relative = path.relative_to(source)
        if "movable" in str(relative) or "Sliced" in str(relative):
            continue
        data = json.loads(path.read_text())
        if not data.get("solvable"):
            continue
        if not all(isinstance(data.get(k), str) and data[k] for k in GAME_KEYS):
            raise ValueError(f"Invalid TextWorld game {relative}")
        # Never put the original walkthrough or expert metadata into a task image.
        game = {key: data[key] for key in GAME_KEYS}
        digest = hashlib.sha256(relative.as_posix().encode()).hexdigest()[:16]
        yield split, "alfworld-" + digest, game, data.get("walkthrough")


def _readable_actions(problem, actions):
    # Some releases store plans before ALFWorld's deterministic name demangling.
    # Mirror Demangler(shuffle=False): ids of each kind are numbered in reverse.
    pattern = r"\b[a-z0-9]+_bar_[a-z0-9_]+"
    counts = Counter()
    names = {}
    for symbol in sorted(set(re.findall(pattern, problem.lower())), reverse=True):
        kind = symbol.split("_bar_", 1)[0] + ("basin" if "basin" in symbol else "")
        counts[kind] += 1
        names[symbol] = f"{kind} {counts[kind]}"
    return [re.sub(pattern, lambda m: names[m[0]], action) for action in actions]


def _write(task, game, walkthrough):
    task.mkdir()
    shutil.copyfile(HERE / "task.toml", task / "task.toml")
    instruction = (HERE / "instruction.md").read_text()
    # Give the learner the same goal the player sees on the first observation.
    goal = re.search(r'"task"\s*:\s*\[\s*\{\s*"rhs"\s*:\s*"([^"]+)"', game["grammar"])
    if goal:
        instruction = goal[1] + "\n\n" + instruction
    (task / "instruction.md").write_text(instruction)
    env = task / "environment"
    env.mkdir()
    for name in ("Dockerfile", "episode.py", "alf"):
        shutil.copyfile(HERE / name, env / name)
    (env / "game.tw-pddl").write_text(json.dumps(game))
    tests = task / "tests"
    tests.mkdir()
    shutil.copyfile(HERE / "test.sh", tests / "test.sh")
    (tests / "test.sh").chmod(0o755)
    if walkthrough and isinstance(walkthrough, list) and all(
        isinstance(a, str) and "\n" not in a for a in walkthrough
    ) and len(walkthrough) <= 50:
        # Keep the optional oracle outside both the agent and verifier images.
        solution = task / "solution"
        solution.mkdir()
        actions = _readable_actions(game["pddl_problem"], walkthrough)
        (solution / "actions").write_text("\n".join(actions) + "\n")
        script = solution / "solve.sh"
        script.write_text('#!/bin/sh\nset -eu\nwhile IFS= read -r action; do alf "$action"; done < /solution/actions\n')
        script.chmod(0o755)


def prepare(source: Path, dest: Path, limit: int | None = None) -> dict[str, list[str]]:
    if (source / "json_2.1.1").is_dir():
        source = source / "json_2.1.1"
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    result = {split: [] for split in SPLITS}
    for batch in zip_longest(*(_games(source, split) for split in SPLITS)):
        for row in batch:
            if row is None:
                continue
            split, name, game, walkthrough = row
            _write(dest / name, game, walkthrough)
            result[split].append(name)
            if limit is not None and sum(map(len, result.values())) >= limit:
                return result
    if not any(result.values()):
        raise ValueError(f"No solvable game.tw-pddl under {source} (expected train, valid_seen or valid_unseen)")
    return result
