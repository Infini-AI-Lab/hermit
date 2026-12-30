"""One independent training run per task. Only this host process performs frozen replay."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import uuid

from hermit.common import load_callable
from hermit.task import Benchmark

HERE = Path(__file__).resolve().parent
Stream = load_callable("stream.py:Stream", HERE)
view = load_callable("../utils/agent/gameworld_fields.py:gameworld_task", HERE)
replay = load_callable("../utils/benchmark/judge.py:score", HERE)


def report(run: Path, task: dict, stream, elapsed: float) -> dict:
    rows = stream.rounds()
    records = [json.loads(line) for line in (run / "steps.jsonl").read_text().splitlines()]
    steps = [r for r in records if not r.get("bootstrap")]
    attempts = []
    for r, step in zip(rows, steps):
        n = r["round"]
        receipt = json.loads((stream.root / f"receipt-{n}.json").read_text())
        if n != step["step"] or receipt["round"] != n:
            raise RuntimeError("submission order mismatch")
        valid = r["classification"] == "valid_score"
        if step["rollout"]["mean_score"] != (r["progress"] if valid else 0.0):
            raise RuntimeError("judge disagrees with game service")
        attempts.append({**receipt, "commit": step["parent"], "valid": valid,
                         "progress": r["progress"] if valid else None, "success": r["success"] if valid else None})
    # Bootstrap stops do not short-circuit the Trainer's first iteration. A refused
    # rollout is not an attempt. Keep the bootstrap's reason if it ended development.
    last = records[0] if records[0]["status"] == "stop" else records[-1]
    final = json.loads((run / f"step_{last['step']:04d}" / "step_result.json").read_text())
    reason = final["extra"].get("end")
    if (len(attempts) != len(rows) or (rows and len(steps) != len(rows))
            or any(r["repaired"] or r["status"] == "failed" for r in records)
            or not reason):
        raise RuntimeError(f"incomplete SIGame trial: {last['evolver']['summary']}")
    budget = stream.settled()["output_budget"]
    result = {"task": task["id"], "run": run.name, "attempts": attempts, "stop": reason,
              "output_tokens": budget["used"], "development_seconds": elapsed,
              "last_progress": attempts[-1]["progress"] if attempts else None}
    if any(a["valid"] for a in attempts):
        result.update(status="OK", best=max(a["progress"] for a in attempts if a["valid"]),
                      success=any(a["success"] for a in attempts))
    else:
        result.update(status="missing", best=None, success=None)
    output = SimpleNamespace(extra={"task": {"workspace": str(stream.public)}})
    try:
        frozen = replay(task, output)
        result["frozen_progress"] = frozen.get("frozen_progress", 0.0)
        result["frozen_games"] = frozen.get("frozen_games", [])
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        # A held-out infrastructure failure does not erase a completed development run.
        result["frozen_error"] = str(exc)
    return result


def aggregate(trials):
    valid = [t for t in trials if t.get("best") is not None]
    total = sum(t["best"] for t in valid)
    return {"trials": trials, "valid": len(valid), "missing": len(trials) - len(valid),
            "mean_valid": total / len(valid) if valid else None,
            "mean_fixed": total / len(trials),
            "success_fixed": sum(t["success"] for t in valid) / len(trials),
            "frozen_mean_fixed": sum(t.get("frozen_progress", 0) for t in trials) / len(trials)}


def main(out: Path, model: str, ids: list[str]):
    tasks = out / "benchmark/tasks"
    catalog = Benchmark.load(tasks, view=view).tasks
    if not ids or not set(ids) <= catalog.keys():
        raise SystemExit(f"expected GameWorld task IDs, unknown: {set(ids) - catalog.keys()}")
    trials = []
    for task_id in ids:
        name = f"{task_id}-{uuid.uuid4().hex[:8]}"
        os.environ.update(SIGAME_TASK=task_id, SIGAME_WORK=str(out / "sessions" / name / "work"))
        split = out / f"{name}.txt"
        split.write_text(task_id + "\n")
        started = time.monotonic()
        try:
            cmd = [sys.executable, "-m", "hermit.cli", "train", "--config", str(HERE / "run.yaml"),
                   f"data.tasks={tasks}", f"data.train={split}", f"evolver.params.model=gameworld/{model}",
                   f"trainer.run_name={name}", f"trainer.output_dir={out}", f"trainer.tree_dir={out}/trees/{name}"]
            subprocess.run(cmd, check=True)
            trial = report(out / name, catalog[task_id].row(), Stream(), time.monotonic() - started)
        except Exception as exc:
            trial = {"task": task_id, "run": name, "status": "incomplete", "error": str(exc)}
            print(f"{name}: {exc}", file=sys.stderr)
        trials.append(trial)
        (out / "results.json").write_text(json.dumps(aggregate(trials), indent=2) + "\n")
    if any(t["status"] == "incomplete" or "frozen_error" in t for t in trials):
        raise SystemExit("incomplete SIGame trial(s), see results.json")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
