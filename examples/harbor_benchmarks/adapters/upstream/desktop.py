"""Small command-line bridge between a container CLI and OSWorld's Ubuntu guest."""
import asyncio
import fcntl
import json
from pathlib import Path
import sys

from osworld.session import OSWorldSession

LOGS = Path("/logs/agent")
ROOT = Path(__file__).resolve().parent


async def run(action, logs=LOGS, factory=OSWorldSession.from_local_vm):
    session = await factory(task_dir=ROOT, logs_dir=logs)
    try:
        history = logs / "trajectory.json"
        if history.exists():
            session.actions = json.loads(history.read_text())["action_history"]
            if session.actions and session.actions[-1] in ("DONE", "FAIL"):
                raise RuntimeError("episode has ended")
        else:
            await session.wait_ready()
            await session.run_initial_setup()
            session.write_trajectory()
        if action:
            obs, _, _, info = await session.step(action)
            session.write_trajectory()
            print(json.dumps(info))
        else:
            obs = await session.observe()
        screen = logs / "desktop.png"
        screen.write_bytes(obs["screenshot"])
        print(screen)
    finally:
        await session.close()


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("usage: desktop [one-quoted-python-action|WAIT|DONE|FAIL]")
    LOGS.mkdir(parents=True, exist_ok=True)
    with (LOGS / ".desktop.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        asyncio.run(run(sys.argv[1] if len(sys.argv) == 2 else None))
