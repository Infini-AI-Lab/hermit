"""Web task preparation, grading and workspace hooks with a fake model and in-memory WebShop.

Hermit reads real task directories. The socket test uses a real local server, without Java or a catalogue.
"""
import base64
import csv
import hashlib
import json
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from examples.web import prepare, search_judge, shop_server
from hermit.config import Config
from hermit.task import Benchmark
from hermit.common import RunOutput, load_callable
from hermit.trainer.rollout import run_one

WEB = Path(prepare.__file__).parent


def build(tmp_path, name):
    problem, answer = "Which cities?", "Alpha, Beta"
    row = {"problem": problem, "answer": answer, "answer_type": "Set Answer"}
    if name == "browsecomp":
        row["canary"] = "fixture"
        key = hashlib.sha256(b"fixture").digest()
        for field in ("problem", "answer"):
            row[field] = base64.b64encode(bytes(a ^ b for a, b in zip(row[field].encode(), key))).decode()
    source = tmp_path / "input.csv"
    with source.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    root = prepare.prepare(name, source, tmp_path / "data", 1)
    if name == "webshop":
        shutil.copyfile(WEB / "webshop.yaml", tmp_path / "webshop.yaml")
        shutil.copyfile(WEB / "shop_judge.py", tmp_path / "shop_judge.py")
        shutil.copytree(WEB / "client", tmp_path / "client")
    config = Config.load((tmp_path if name == "webshop" else WEB) / f"{name}.yaml", [
        f"data.tasks={root}/tasks", f"data.train={root}/train.txt", f"data.test={root}/test.txt",
    ])
    assert config["agent"]["params"]["web_search"] == (name != "webshop")
    benchmark = Benchmark.from_config(config)
    assert not benchmark.overlaps()
    task, = benchmark.split("test")
    assert task.public["network"]["agent"] == config["environment"]["network"]
    return task


@pytest.mark.parametrize("name", ["browsecomp", "deepsearchqa"])
def test_search_answers_reach_only_the_host_judge(tmp_path, monkeypatch, name):
    task = build(tmp_path, name)
    assert task.public["instruction"] == "Which cities?"
    assert task.public["network"]["agent"] == "public"
    assert "Alpha" not in json.dumps(task.given())
    monkeypatch.setenv("WEB_JUDGE_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")

    def chat(self, messages, **kwargs):
        assert json.loads(messages[-1]["content"])["reference"] == "Alpha, Beta"
        return {"content": "YES"}, None

    monkeypatch.setattr(search_judge.ChatClient, "chat", chat)
    record = run_one(task, None, lambda given, adapter: RunOutput(output="Beta, Alpha"), search_judge.score)
    assert record["judge"]["score"] == 1, record
    assert "Alpha" not in record["judge"]["feedback"]
    monkeypatch.setattr(search_judge.ChatClient, "chat", lambda *a, **kw: ({"content": "maybe"}, None))
    with pytest.raises(ValueError, match="invalid verdict"):
        search_judge.score(task.row(), RunOutput(output="a guess"))
    assert search_judge.score(task.row(), RunOutput(output=""))["score"] == 0

    def failing_chat(self, messages, **kwargs):
        raise RuntimeError(messages[-1]["content"])

    monkeypatch.setattr(search_judge.ChatClient, "chat", failing_chat)
    record = run_one(task, None, lambda given, adapter: RunOutput(output="guess"), search_judge.score)
    assert record["status"] == "judge_error"
    assert "Alpha" not in str(record)


def test_incomplete_exports_leave_no_partial_task_set(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("problem,answer,answer_type\na,b,Single Answer\n")
    with pytest.raises(ValueError, match="expected 900"):
        prepare.prepare("deepsearchqa", source, tmp_path)
    assert not (tmp_path / "deepsearchqa").exists()


class Browser:
    def __init__(self, server, observation_mode, session_prefix):
        self.server = server
        self.prefix = session_prefix
        self.session = session_prefix + "random"
        self.server.user_sessions[self.session] = {}

    def reset(self, session):
        self.session = self.prefix + str(session)
        instruction = self.server.goals[session]
        self.instruction_text = "Instruction: " + instruction
        self.server.user_sessions[self.session] = {"goal": {"instruction_text": instruction}}

    def step(self, action):
        return "page", 0.75, action == "click[buy now]", None

    def get_available_actions(self):
        return {"clickables": ["buy now"]}


def test_shared_shop_isolates_repeated_goals_and_grades_once(tmp_path, monkeypatch):
    task = build(tmp_path, "webshop")
    assert task.public["network"]["agent"] == "no-network"
    start = load_callable("client/hooks.py:prepare", WEB)
    issue = load_callable("shop_judge.py:episode", WEB)
    judge = load_callable("shop_judge.py:score", WEB)
    shared = SimpleNamespace(goals=["Which cities?"], user_sessions={})
    tmp_path = tmp_path / "runtime"
    (tmp_path / "public").mkdir()
    (tmp_path / "results").mkdir()
    monkeypatch.chdir(tmp_path)
    # Relative address keeps the socket within macOS's short path limit.
    monkeypatch.setitem(start.__globals__, "ROOT", Path("."))
    monkeypatch.setitem(issue.__globals__, "ROOT", Path("."))
    monkeypatch.setitem(judge.__globals__, "ROOT", Path("."))
    with socketserver.UnixStreamServer("public/shop.sock", shop_server.Handler) as server:
        server.shop = shop_server.Shop(shared, Browser, tmp_path)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            episodes = []
            for i in range(2):
                work = tmp_path / str(i)
                work.mkdir()
                episodes.append(task.given() if i == 0 else issue(task.given()))
                assert start(episodes[-1], work)[0]["at"] == "store"
                start(episodes[-1], work)  # a CLI retry reuses the session
            assert len(shared.user_sessions) == 2
            token = episodes[0]["session"]
            send = start.__globals__["request"]
            with pytest.raises(RuntimeError):
                send("public/shop.sock", goal=0)
            with pytest.raises(RuntimeError):
                send("public/shop.sock", token="a" * 32, open=True)
            (tmp_path / "0/store").symlink_to(tmp_path / "public")
            page = subprocess.check_output([sys.executable, "shop.py", "search[shirt]"], cwd=tmp_path / "0")
            assert json.loads(page)["actions"]["clickables"] == ["buy now"]
            assert send("public/shop.sock", token=token, action="click[buy now]") == {"done": True}
            start(episodes[0], tmp_path / "0")  # retry after checkout cannot buy again
            assert send("public/shop.sock", token=token, action="search[shirt]") == {"done": True}
            assert len(shared.user_sessions) == 1
            assert judge(episodes[0], RunOutput(output="score=1"))["score"] == 0.75
            with pytest.raises(RuntimeError):
                judge(episodes[0], RunOutput(output="score=1"))
            assert judge(episodes[1], RunOutput(output="score=1"))["score"] == 0
            assert not shared.user_sessions
        finally:
            server.shutdown()
            thread.join()


def test_webshop_ends_at_the_action_limit_without_a_purchase(tmp_path):
    (tmp_path / "results").mkdir()
    shared = SimpleNamespace(goals=["Buy a shirt"], user_sessions={})
    shop = shop_server.Shop(shared, Browser, tmp_path)
    token = "b" * 32
    (tmp_path / "tickets").mkdir()
    (tmp_path / "tickets" / token).write_text("0")
    shop.handle({"token": token, "open": True})
    for i in range(100):
        response = shop.handle({"token": token, "action": "search[shirt]"})
        assert bool(response.get("done")) == (i == 99)
    assert json.loads((tmp_path / "results" / token).read_text()) == {"goal": 0, "score": 0}
    assert not shared.user_sessions
