"""The task functions of the actor (agent.base: claude) on GameWorld: SIGame's developer. The session writes
policy/policy.py, a program that plays the game from the screen in real time, and develops it with up to eight
submissions, each a fresh 60-second game on the task's development seed, played on the host by the game service
(utils/agent/game_service.py), which the session reaches only through `bin/submit` and `bin/status`.

    prepare  the workspace: registration with the game service, which writes the session's files into it (TASK.md,
             TOOLS.md, SIGame's game-policy skill, policy/policy.py, the initial capture); bin/submit, bin/status;
             docs/interface.md
    prompt   prompts/developer.md
    answer   the agent's last message
    collect  the workspace's identity (the judge reads the session's rounds from the service's records, never from
             the workspace), the final policy/policy.py and notes into the log

This directory is what the task sandbox is shown (`environment.read`). The host service stays in utils/agent/.

The service's URL comes from GAMEWORLD_SERVICE_URL (environment.env).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import sys
import urllib.request

HERE = Path(__file__).resolve().parent


def prepare(task: dict, workspace: Path, params: dict, base: Path) -> list[dict]:
    work = Path(workspace)
    url = os.environ.get("GAMEWORLD_SERVICE_URL")
    if not url:
        raise ValueError("GAMEWORLD_SERVICE_URL: the game service's URL (launch.sh starts it; environment.env)")
    request = urllib.request.Request(url.rstrip("/") + "/register", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"workspace": str(work.resolve()), "task": task["id"]}).encode())
    with urllib.request.urlopen(request, timeout=600) as reply:     # the initial capture plays a game first
        answer = json.loads(reply.read())
    if not answer.get("ok"):
        raise RuntimeError(f"the game service refused the session: {answer.get('error')}")
    bin_dir = work / "bin"
    bin_dir.mkdir(exist_ok=True)
    shutil.copy2(HERE / "submit_cli.py", bin_dir / "submit_cli.py")
    (bin_dir / "game.json").write_text(json.dumps({"workspace": str(work.resolve()), "url": url}, indent=1))
    for command in ("submit", "status"):
        wrapper = bin_dir / command
        wrapper.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} \"$(dirname \"$0\")/submit_cli.py\" "
                           f"{command}\n")
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    (work / "docs").mkdir(exist_ok=True)
    shutil.copy2(HERE / "docs" / "interface.md", work / "docs" / "interface.md")
    return []


def prompt(task: dict, params: dict, base: Path) -> str:
    return (HERE / "prompts" / "developer.md").read_text().format(
        submissions=int(task["submissions"]), output_tokens=int(task["output_tokens"]),
        context_file=params.get("context_file") or "CLAUDE.md")


def answer(last_message: str, task: dict) -> dict:
    return {"answer": last_message.strip()[-4000:]}


def collect(task: dict, workspace: Path, log: Path, params: dict) -> dict:
    work = Path(workspace)
    files = Path(log) / "files"
    for name in ("policy/policy.py", "notes.md"):
        source = work / name
        if source.is_file() and not source.is_symlink():
            (files / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, files / name)
    read = lambda name: (files / name).read_text(errors="replace") if (files / name).is_file() else None
    return {"task": task["id"], "workspace": str(work.resolve()), "program": read("policy/policy.py"),
            "notes": read("notes.md")}
