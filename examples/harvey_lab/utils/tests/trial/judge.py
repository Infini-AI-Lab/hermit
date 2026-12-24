"""Mock transport judge, not LAB scoring. Runs only in the fresh verifier container."""
import hashlib
import json
import os
from pathlib import Path
import socket
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

LOG = Path("/logs/verifier")
OUTPUT = Path("/workspace/output")


def valid(path, part, text):
    if not path.is_file():
        return False
    try:
        with ZipFile(path) as archive:
            return archive.testzip() is None and text in ElementTree.fromstring(archive.read(part)).itertext()
    except (BadZipFile, KeyError, ElementTree.ParseError):
        return False


def grade():
    if os.environ["LAB_CASE"] == "error":
        raise RuntimeError("simulated judge outage")
    passed = sum([valid(OUTPUT / "red-flag-memo.docx", "word/document.xml", "Mock memo"),
                  valid(OUTPUT / "red-flag-tracker.xlsx", "xl/worksheets/sheet1.xml", "Mock flag")])
    return {"reward": int(passed == 2), "mock_passed": passed, "mock_fraction": passed / 2}


if __name__ == "__main__":
    task = json.loads(Path("/tests/task.json").read_text())
    assert len(task["criteria"]) == 50 and all(item["match_criteria"] for item in task["criteria"])
    assert os.environ["LAB_MOCK_KEY"] == "synthetic-only" and not Path("/tmp/agent-only").exists()
    evidence = {"host": socket.gethostname(), "criteria": len(task["criteria"]),
                "files": {item.name: hashlib.sha256(item.read_bytes()).hexdigest() for item in OUTPUT.iterdir()}}
    (LOG / "probe.json").write_text(json.dumps(evidence))
    try:
        metrics = grade()
    except RuntimeError:
        metrics = {"mock_judge_error": 1}
    (LOG / "reward.json").write_text(json.dumps(metrics))
