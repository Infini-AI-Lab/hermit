"""GameWorld's host-side handoff. No adapter Python is imported here or in the Trainer."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
import urllib.request

from hermit.agent.acting import Agent
from hermit.task import RunOutput

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "utils" / "agent"))
import safe_io  # noqa: E402


def hashes(policy: Path) -> dict:
    files = {}
    for p in sorted(policy.rglob("*")):
        if p.is_file():
            with p.open("rb") as src:
                files[p.relative_to(policy).as_posix()] = hashlib.file_digest(src, "sha256").hexdigest()
    return files


class Stream:
    def __init__(self):
        if not os.environ.get("SIGAME_TASK") or not os.environ.get("SIGAME_WORK"):
            raise RuntimeError("start SIGame via sigame/launch.sh to register a task and a shared budget")
        self.task = os.environ["SIGAME_TASK"]
        self.public = Path(os.environ["SIGAME_WORK"])
        self.root = self.public.parent
        self.ticket = self.root / "handoff.json"

    def request(self, operation):
        url = os.environ["GAMEWORLD_SERVICE_URL"] + "/" + operation
        body = {"workspace": str(self.public), "task": self.task}
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=900) as response:
            answer = json.load(response)
        if not answer["ok"]:
            raise RuntimeError(answer["error"])
        return answer.get("result")

    def open(self):
        self.public.mkdir(parents=True)  # never reopen a spent budget
        self.request("register")
        self.deadline = time.monotonic() + 18000
        (self.public / "TOOLS.md").write_text(
            "Read TASK.md and .claude/skills/game-policy/SKILL.md. There are no neural services. "
            "The host handles submit after your turn. End with SUBMIT or FINISH.\n")

    def time_left(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("development timeout")
        return left

    def settled(self):
        """Wait for auxiliary requests to finish before freezing a program or changing sessions."""
        until = time.monotonic() + 30
        while True:
            status = self.request("status")
            budget = status["output_budget"]
            if not budget or budget.get("accounting_error") or budget["used"] > budget["limit"]:
                raise RuntimeError("missing or invalid SIGame token accounting")
            if not budget.get("active_requests"):
                return status
            if time.monotonic() >= until:
                raise TimeoutError("the SIGame proxy still has pending requests")
            time.sleep(.2)

    def status(self, step):
        status = self.settled()
        self.time_left()
        if status["submitted_rounds"] != step or status["submission_in_progress"]:
            raise RuntimeError("game service and Trainer disagree on the round")
        if step and not (self.root / f"receipt-{step}.json").exists():
            raise RuntimeError("missing game receipt")
        return status

    def handoff(self, number, policy, adapter):
        # Copy only regular files from the developer sandbox. A missing entry point is
        # submitted to the service, which counts it as a failed round just as SIGame does.
        candidate = self.root / f"candidate-{number}"
        safe_io.copy_out(policy.parent, (policy.name,), candidate)
        digest = hashes(candidate)
        dest = adapter / "policy"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(candidate, dest)
        self.ticket.write_text(json.dumps({"round": number, "hashes": digest, "deadline": self.deadline}))

    def rounds(self):
        ledger = Path(os.environ["GAMEWORLD_STATE"]) / "ledger.json"
        session = json.loads(ledger.read_text())[str(self.public)]
        if session["task"] != self.task:
            raise RuntimeError("wrong GameWorld session")
        return session["rounds"]


class SIGameRunner(Agent):
    """The trusted host submits only the exported policy. SIGame executes it inside its policy container."""
    supports = ()

    def run(self, task, adapter, environment=None):
        stream = Stream()
        if task["id"] != stream.task or adapter is None:
            raise ValueError("expected one task and its adapter")
        if not stream.ticket.exists():
            raise RuntimeError("no program handed off at bootstrap")
        ticket = json.loads(stream.ticket.read_text())
        n = ticket["round"]
        source = Path(adapter) / "policy"
        if hashes(source) != ticket["hashes"]:
            raise ValueError("committed policy differs from developer handoff")
        receipt = stream.root / f"receipt-{n}.json"
        if receipt.exists():
            return RunOutput(output=json.loads(receipt.read_text()), cost_usd=0)
        # Leave this marker in place on an ambiguous timeout. A retry may read a receipt
        # but must never play a second time to obtain one.
        (stream.root / f"started-{n}").touch(exist_ok=False)
        stream.deadline = ticket["deadline"]
        status = stream.status(n - 1)
        if not status["remaining_rounds"] or status["output_budget"]["stop_reason"]:
            raise RuntimeError("submission after development closed")
        dest = stream.public / "policy"
        shutil.rmtree(dest)
        if source.is_dir():
            safe_io.copy_out(source.parent, ("policy",), dest)
        else:
            dest.mkdir()
        result = stream.request("submit")
        if result.get("round") != n:
            raise RuntimeError("submission refused")
        frozen = stream.public / "versions" / f"round-{n:02d}" / "policy"
        if result.get("policy_directory") and (not frozen.is_dir() or hashes(frozen) != ticket["hashes"]):
            raise RuntimeError("frozen policy differs from committed adapter")
        output = {"round": n, "hashes": ticket["hashes"]}
        receipt.write_text(json.dumps(output))
        return RunOutput(output=output, cost_usd=0)


def score(task, output):
    """Score just this round. The run's best and frozen scores are computed after training."""
    stream = Stream()
    n = output.output["round"]
    if task["id"] != stream.task or n < 1:
        raise ValueError("wrong task or submission")
    row = stream.rounds()[n - 1]
    valid = row["classification"] == "valid_score"
    return {"score": float(row["progress"]) if valid else 0.0, "valid": valid}
