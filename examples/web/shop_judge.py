"""Consume one simulator result, never an agent-reported score."""
import json
from pathlib import Path
import secrets

from client.shop import request

ROOT = Path(__file__).resolve().parent / "runtime"


def episode(row):
    """Give each rollout one random ticket. Only the host can issue tickets."""
    tickets = ROOT / "tickets"
    tickets.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    (tickets / token).write_text(str(row["metadata"]["goal"]))
    return {**row, "session": token}


def score(task, output):
    token = task["session"]
    path = ROOT / "results" / token
    if not path.exists():
        request(ROOT / "public/shop.sock", token=token, close=True)
        return {"score": 0.0, "feedback": "no purchase"}
    result = json.loads(path.read_text())
    if result["goal"] != task["metadata"]["goal"]:
        raise ValueError("wrong WebShop goal")
    path.unlink()
    return {"score": result["score"], "feedback": "episode ended"}
