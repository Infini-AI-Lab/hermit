"""The score of a session, on the host, from the game service's records (never from the workspace, which the session
wrote): the session's rounds as the service played them, with the evaluator's private progress and success.

- development: SIGame's own metric, the best valid submission (`gpa/evidence/reporting.py`: the best progress over
  the valid submissions, success if any submission succeeded). Every submission played the development seed and the
  best was chosen by the private score, which the session never saw: a development score, not a held-out one.
- frozen: the session's last submitted program (the service's own frozen copy) played once on each of the task's
  test seeds (its private half: task.toml's [verifier.env]), which no session can play; its progress is the mean over those seeds, a game that did not score
  counting 0 (SIGame's fixed denominator).

`score` is the frozen progress (GAMEWORLD_SCORE=development makes it the development progress); both are in the
result, which names no test seed (a learner reads it). A session that submitted nothing scores 0.

Settings from the launcher's environment: GAMEWORLD_STATE (the service's --state), SIGAME_ROOT, SIGAME_PYTHON (the
Python of SIGame's venv, which runs utils/agent/engine.py). A held-out game that leaves no result is the host's
failure: the judge raises it (the trainer records a judge error), without the host's paths.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ENGINE = Path(__file__).resolve().parents[1] / "agent" / "engine.py"
GAME_TIMEOUT_S = 900            # one 60-second game, its containers' start and stop, and the wait for a play slot


def _progress(score: dict | None) -> float:
    score = score or {}
    if score.get("classification") != "valid_score" or score.get("progress") is None:
        return 0.0
    return float(score["progress"])


def _test_seeds(task: dict) -> list[int]:
    """The task's held-out seeds, from its private half. A task without them was written by an older prepare.py: an
    error, never a development score in the frozen one's place."""
    env = ((task.get("_private") or {}).get("verifier") or {}).get("env") or {}
    seeds = [int(s) for s in str(env.get("GAMEWORLD_TEST_SEEDS") or "").split(",") if s.strip()]
    if not seeds:
        raise RuntimeError(f"task {task.get('id')} has no test seeds ([verifier.env] GAMEWORLD_TEST_SEEDS): write the "
                           "tasks again with prepare.py")
    return seeds


def _play(task: dict, seed: int, policy: Path, out: Path) -> dict:
    """One held-out game of the frozen program, run by SIGame's engine in SIGame's Python; kept, so that judging the
    same session again replays nothing."""
    if (out / "result.json").is_file():
        return json.loads((out / "result.json").read_text())
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        # Preserve a previous interrupted replay, and give the engine a fresh directory.
        partial = Path(tempfile.mkdtemp(prefix="partial-", dir=out.parent))
        out.rename(partial / out.name)
    cmd = [os.environ["SIGAME_PYTHON"], str(ENGINE), "play", "--sigame-root", os.environ["SIGAME_ROOT"],
           "--task", str(task["task_id"]), "--seed", str(seed), "--policy", str(policy), "--out", str(out)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=GAME_TIMEOUT_S)
    if not (out / "result.json").is_file():
        print(f"judge: {task['id']} seed {seed}: {done.stderr[-4000:]}", file=sys.stderr)
        raise RuntimeError(f"a held-out game of {task['id']}: the host's game runner left no result; not the "
                           "program's doing")
    return json.loads((out / "result.json").read_text())


def score(task: dict, output) -> dict:
    seeds = _test_seeds(task)
    facts = (output.extra or {}).get("task") or {}
    ledger = Path(os.environ["GAMEWORLD_STATE"]) / "ledger.json"
    sessions = json.loads(ledger.read_text()) if ledger.is_file() else {}
    session = sessions.get(str(facts.get("workspace")))
    rounds = (session or {}).get("rounds") or []
    if not rounds:
        return {"score": 0.0, "feedback": "not scored: the session submitted nothing", "submissions": 0}
    valid = [r for r in rounds if r.get("classification") == "valid_score"]
    development = max((float(r["progress"]) for r in valid if r.get("progress") is not None), default=0.0)
    development_success = any(bool(r.get("success")) for r in valid)
    last = rounds[-1]
    policy = Path(last["dir"]) / "policy"
    frozen, games = 0.0, []     # 0 when the last round froze no program (its policy/ was refused)
    if policy.is_dir():
        for seed in seeds:
            result = _play(task, seed, policy, Path(os.environ["GAMEWORLD_STATE"]) / "held-out" / session["id"]
                           / f"seed-{seed}")
            games.append({"progress": _progress(result.get("host_score")),
                          "success": bool((result.get("host_score") or {}).get("success")),
                          "error": result.get("error")})
        frozen = sum(g["progress"] for g in games) / len(seeds)
    scored = "frozen" if os.environ.get("GAMEWORLD_SCORE", "frozen") == "frozen" else "development"
    value = frozen if scored == "frozen" else development
    feedback = (f"development (best of {len(rounds)} submissions on the development seed): progress "
                f"{development:.3f}, {'succeeded' if development_success else 'not succeeded'}; "
                f"frozen (submission {last['round']} on {len(seeds)} unseen seeds): progress {frozen:.3f}, "
                f"{sum(g['success'] for g in games)}/{len(seeds)} succeeded")
    return {"score": value, "feedback": feedback, "submissions": len(rounds),
            "development_progress": development, "development_success": development_success,
            "frozen_progress": frozen, "frozen_games": games, "scored": scored}
