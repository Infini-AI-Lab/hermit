"""The judge, on the host: RAX's formal batch of the session's submitted bundle on the task row's formal layouts, which
the session never played (RAX's operator configuration holds them out of exploration), scored as RAX scores it: the
share of the row's episodes that succeeded (LIBERO's own success check, binary), errors and missing episodes counted
as failures. The batch is RAX's own, after the session (formal.py: the supervisor's run_submission, with Gemini when
the session had it); a session that submitted no bundle scores 0. The feedback names only the count and the layouts.

The session is the one the RAX service's ledger names for the run's workspace (the facts `collect` returned name the
workspace; the ledger, outside every sandbox, names the session). Variables (launch.sh exports them): RAX_ROOT (the
checkout), RAX_STATE (the service's directory: ledger.json), RAX_SERVICE_URL (to end a session `collect` did not end),
RAX_KEY_FILE (the Gemini router's key, optional), RAX_BIN (the directory of the bwrap RAX's bundle sandbox runs,
first on the batch's PATH), RAX_FORMAL_TIMEOUT_S (default 86400)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import urllib.request

HERE = Path(__file__).resolve().parent


def _ledger() -> dict:
    path = Path(os.environ["RAX_STATE"]) / "ledger.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def _finish(workspace: str) -> None:
    url = os.environ.get("RAX_SERVICE_URL")
    if not url:
        return
    request = urllib.request.Request(url.rstrip("/") + "/finish", data=json.dumps({"workspace": workspace}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        response.read()


def _formal(root: str) -> dict:
    rax = Path(os.environ["RAX_ROOT"]).resolve()
    command = [str(rax / "runtime" / "envs" / "host" / "bin" / "python"), str(HERE / "formal.py"), "--root", root]
    if os.environ.get("RAX_KEY_FILE"):
        command += ["--key-file", os.environ["RAX_KEY_FILE"]]
    env = {k: v for k, v in os.environ.items() if not k.startswith("RAX_")}   # as RAX's launcher starts its services
    env["PYTHONPATH"] = str(rax)
    if os.environ.get("RAX_BIN"):                       # the bwrap RAX's bundle sandbox runs (launch.sh: RAX_BWRAP)
        env["PATH"] = os.environ["RAX_BIN"] + os.pathsep + env.get("PATH", "")
    done = subprocess.run(command, cwd=rax, env=env, capture_output=True, text=True,
                          timeout=float(os.environ.get("RAX_FORMAL_TIMEOUT_S", 86400)))
    if done.returncode:
        raise RuntimeError(f"RAX's formal batch failed: {(done.stderr or done.stdout).strip()[-1000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def score(task: dict, output) -> dict:
    facts = (output.extra or {}).get("task") or {}
    episodes = task["formal_episodes"]
    if type(episodes) is not int or episodes <= 0:
        raise RuntimeError("invalid formal episode count")
    label = str(task.get("score_label") or "the formal layouts")
    workspace = str(facts.get("workspace") or "")
    entry = _ledger().get(workspace)
    if entry is None or entry.get("task") != task["id"]:
        return {"score": 0.0, "feedback": f"0/{episodes} on {label}: no RAX session of this task for the run",
                "episodes": episodes}
    if not entry.get("finished"):
        _finish(workspace)
        entry = _ledger().get(workspace) or {}
    if not entry.get("finished") or entry.get("task") != task["id"]:
        raise RuntimeError("the RAX session did not finish for this task")
    if entry.get("cleanup_error"):
        raise RuntimeError("RAX cleanup failed or changed a snapshot, refusing this session")
    if not entry.get("submitted_bundle"):
        return {"score": 0.0, "feedback": f"0/{episodes} on {label}: the session submitted no bundle",
                "episodes": episodes, "successes": 0}
    outcome = _formal(entry["root"])
    expected = {"eval_seed": task["formal_collection"], "first_layout": task["formal_first"], "episodes": episodes}
    for name, wanted in expected.items():
        if type(outcome.get(name)) is not int or outcome[name] != wanted:
            raise RuntimeError(f"RAX formal {name} is {outcome.get(name)!r}, expected {wanted}")
    # The upstream single-episode path reports a boolean without a batch.
    successes = outcome.get("success_count")
    if (successes is None and episodes == 1 and "episode_count" not in outcome
            and type(outcome.get("task_complete")) is bool):
        successes = int(outcome["task_complete"])
    elif type(outcome.get("episode_count")) is not int or outcome["episode_count"] != episodes:
        raise RuntimeError("RAX formal batch size differs from the requested schedule")
    if type(successes) is not int or not 0 <= successes <= episodes:
        raise RuntimeError(f"invalid RAX formal success count {successes!r} for {episodes} episodes")
    status = outcome.get("status")
    note = "" if status == "completed" else f"; the batch is {status}"
    return {"score": successes / episodes, "feedback": f"{successes}/{episodes} on {label}{note}",
            "successes": successes, "episodes": episodes, "batch": outcome,
            "gemini_usd": _gemini_usd(Path(entry["root"]))}


def _gemini_usd(root: Path) -> float | None:
    """The session's Gemini spend after its formal batch (RAX's gemini_spend, nanodollars): the exploration's and the
    bundle's calls, made by RAX on the host, outside the framework's usage accounting."""
    try:
        state = json.loads((root / "state.json").read_text())
    except (OSError, ValueError):
        return None
    return round(int((state.get("gemini_spend") or {}).get("reported") or 0) / 1_000_000_000, 6)
