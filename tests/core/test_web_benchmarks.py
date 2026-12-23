"""Web task preparation, grading and workspace hooks with a fake model and in-memory WebShop.

Hermit reads real task directories. The socket test uses a real local server, without Java or a catalogue.
Opt-in integration tests exercise the configured search judge and the upstream WebShop simulator.
"""
import base64
import csv
import hashlib
import json
import os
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
from hermit.isolate import judge_for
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
    assert task.public["memory_mb"] == config["environment"]["resources"]["memory_mb"] == 16384
    if name == "webshop":
        # Codex workspace-write denies connect(2) even for the mounted Unix socket.
        assert config["agent"]["params"]["codex_sandbox"] == "danger-full-access"
        assert config["sandbox"]["enabled"] and config["sandbox"]["enforce"] == "required"
    return task


@pytest.mark.parametrize("name", ["browsecomp", "deepsearchqa"])
def test_search_answers_reach_only_the_host_judge(tmp_path, monkeypatch, name):
    task = build(tmp_path, name)
    assert task.public["instruction"] == "Which cities?"
    assert task.public["network"]["agent"] == "public"
    assert "Alpha" not in json.dumps(task.given())
    monkeypatch.setenv("WEB_JUDGE_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    calls = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        calls.append(prompt)
        assert len(messages) == 1 and messages[0]["role"] == "user"
        assert "Which cities?" in prompt and "Alpha, Beta" in prompt
        if name == "browsecomp":
            assert "extracted_final_answer:" in prompt
            return {"content": "correct: yes\nconfidence: 75%"}, None
        assert "Prompt Type: Set Answer" in prompt
        return {"content": rating(True, True)}, None

    monkeypatch.setattr(search_judge.ChatClient, "chat", chat)
    for answer in ("Alpha, Beta", "Beta, Alpha"):
        record = run_one(task, None, lambda given, adapter: RunOutput(output=answer), search_judge.score)
        assert record["status"] == "ok" and record["judge"]["score"] == 1
        assert answer in calls[-1] and "Alpha" not in json.dumps(record["judge"])
        if name == "browsecomp":
            assert record["judge"]["extra"]["confidence"] == 75
    assert len(calls) == 2  # No exact-match shortcut.

    def failing_chat(self, messages, **kwargs):
        raise RuntimeError(messages[-1]["content"])

    monkeypatch.setattr(search_judge.ChatClient, "chat", failing_chat)
    record = run_one(task, None, lambda given, adapter: RunOutput(output="guess"), search_judge.score)
    assert record["status"] == "judge_error"
    assert "Alpha" not in str(record)


@pytest.mark.parametrize("name", ["browsecomp", "deepsearchqa", "webshop"])
def test_a_session_that_uses_up_its_time_is_stopped_by_its_own_clock_and_judged(tmp_path, name):
    """The worker's deadline ends a call as an error, its answer or purchase lost, waits for the plan included."""
    from hermit.isolate import _deadline
    task = build(tmp_path, name)
    agent = Config.load(WEB / f"{name}.yaml")["agent"]
    assert agent["params"]["timeout_s"] == 900
    assert _deadline(agent["timeout_min"] and agent["timeout_min"] * 60, task.public) is None


@pytest.mark.parametrize("model, key, problem", [(None, "k", "WEB_JUDGE_MODEL"), ("nowhere/m", "k", "WEB_JUDGE_MODEL"),
                                                 ("openai/gpt-4o-mini", None, "OPENAI_API_KEY")])
def test_a_judge_that_cannot_be_asked_is_refused_before_the_first_session(monkeypatch, model, key, problem):
    for variable, value in (("WEB_JUDGE_MODEL", model), ("OPENAI_API_KEY", key)):
        monkeypatch.setenv(variable, value) if value else monkeypatch.delenv(variable, raising=False)
    config = Config.load(WEB / "browsecomp.yaml")
    with pytest.raises(ValueError, match=problem):
        judge_for(config, None)
    monkeypatch.setenv("WEB_JUDGE_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    assert callable(judge_for(config, None))


def test_a_busy_judge_is_asked_again(tmp_path, monkeypatch):
    """The session it grades is finished: one 429 must not turn it into a 0."""
    import http.server
    from hermit.agent.model import llm
    task = build(tmp_path, "browsecomp")
    asked = []

    class Endpoint(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            asked.append(self.path)
            body = json.dumps({"choices": [{"message": {"content": "correct: yes"}}]}).encode()
            self.send_response(429 if len(asked) == 1 else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(llm.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with http.server.HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        monkeypatch.setenv("WEB_JUDGE_MODEL", "vllm/judge")
        monkeypatch.setenv("VLLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
        try:
            assert search_judge.score(task.row(), RunOutput(output="Alpha, Beta"))["score"] == 1
        finally:
            server.shutdown()
            thread.join()
    assert len(asked) == 2


def rating(a, b, extra=()):
    return json.dumps({"Answer Correctness": {"Explanation": "private",
                      "Correctness Details": {"Alpha": a, "Beta": b}, "Excessive Answers": extra}})


def test_browsecomp_protocol(tmp_path, monkeypatch):
    task = build(tmp_path, "browsecomp")
    from hermit.agent.acting.workspace import _prompt
    prompt = _prompt({"prompt": "browsecomp.md"}, WEB, task.given())
    assert prompt.startswith("Which cities?") and "Exact Answer:" in prompt and "Confidence:" in prompt
    for reply in ("correct: no", "unparseable"):
        monkeypatch.setattr(search_judge, "_ask", lambda _: reply)
        assert search_judge.score(task.row(), RunOutput(output="Alpha, Beta"))["score"] == 0


def test_deepsearchqa_metrics_and_exclusions(tmp_path, monkeypatch):
    task = build(tmp_path, "deepsearchqa")
    replies = iter([rating(True, True), "```json\n" + rating(True, False) + "\n```",
                    rating(False, False), rating(True, True, ["Gamma"]), rating("false", True)])
    monkeypatch.setattr(search_judge, "_ask", lambda _: next(replies))
    rows = [run_one(task, None, lambda *_: RunOutput(output=answer), search_judge.score)
            for answer in ["both", "one", "neither", "extra", "invalid", " "]]
    assert [r["judge"]["score"] for r in rows] == [1, 0, 0, 0, 0, 0]
    assert rows[4]["status"] == "judge_error"
    assert rows[1]["judge"]["extra"]["dsqa"]["f1_score"] == pytest.approx(2 / 3)
    assert "Gamma" not in json.dumps(rows)
    stats = search_judge.summarize(rows + [{"status": "error"}, {"status": "judge_error", "error": "timeout"}])
    assert stats["num_rated"] == 5
    assert stats["num_invalid_auto_rater_response"] == stats["num_judge_outage"] == stats["num_harness_error"] == 1
    assert stats["fully_correct"] == stats["partially_correct"] == stats["correct_with_extraneous_answers"] == 20
    assert stats["fully_incorrect"] == 40 and stats["fully_correct_excluding_empty"] == 25
    assert (stats["precision"], stats["recall"], stats["f1_score"]) == (53.33, 50, 49.33)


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


def test_only_an_idle_shop_session_expires(tmp_path, monkeypatch):
    """A session keeps its browser through the longest wait for the plan, and one that acts never expires."""
    from hermit.agent.base.codex_login import MAX_WAIT_S
    clock = [0.0]
    monkeypatch.setattr(shop_server.time, "monotonic", lambda: clock[0])
    (tmp_path / "results").mkdir()
    (tmp_path / "tickets").mkdir()
    shop = shop_server.Shop(SimpleNamespace(goals=["Buy a shirt"], user_sessions={}), Browser, tmp_path)
    token = "c" * 32
    (tmp_path / "tickets" / token).write_text("0")
    shop.handle({"token": token, "open": True})
    for _ in range(3):
        clock[0] += MAX_WAIT_S
        assert "observation" in shop.handle({"token": token, "action": "search[shirt]"})
    clock[0] += shop_server.IDLE_S + 1
    with pytest.raises(KeyError):
        shop.handle({"token": token, "action": "search[shirt]"})
    assert not shop.shared.user_sessions


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("HERMIT_CHECK_SEARCH") != "1", reason="requires prepared tasks and a live judge")
@pytest.mark.parametrize("name", ["browsecomp", "deepsearchqa"])
def test_live_search_judge_accepts_reference_and_rejects_wrong_answer(name):
    """Score known inputs directly on the host. Never put a reference in an actor's task or logs."""
    config = Config.load(WEB / f"{name}.yaml", [f"data.test=data/{name}/smoke.txt"])
    task, = Benchmark.from_config(config).split("test")
    judge = judge_for(config, None)
    reference = json.loads((Path(task.private["tests"]) / "answer.json").read_text())
    failures = []
    for case, answer, expected, feedback in (
        ("reference", reference, 1, "correct"),
        ("wrong", "The answer is a purple flying elephant.", 0, "incorrect"),
        ("wrapped", f"The final answer is {reference}", 1, "correct"),
        ("blank", "  ", 0, "no answer" if name == "deepsearchqa" else "incorrect"),
    ):
        result = judge(task.row(), RunOutput(output=answer))
        print(name, case, result["score"], result["feedback"])
        if (result["score"], result["feedback"]) != (expected, feedback):
            failures.append(case)
    assert not failures


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("WEBSHOP_CONTROL"), reason="requires a live simulator and a known purchase")
def test_live_webshop_checkout_receives_full_credit(tmp_path):
    """Replay a private known-good action sequence through the workspace hook, client and host judge."""
    control = json.loads(Path(os.environ["WEBSHOP_CONTROL"]).read_text())
    config = Config.load(WEB / "webshop.yaml")
    # Load only this goal so the control issues no unused tickets for other tasks.
    directory = config.path(config["data"]["tasks"]) / f'webshop-{int(control["goal"]):04d}'
    view = load_callable(config["data"]["view"], WEB)
    task, = Benchmark.load(directory, view=view).tasks.values()
    actions = control["actions"]
    if not actions or not actions[0].startswith("search[") or actions[-1] != "click[buy now]":
        pytest.fail("Expected a search through checkout", pytrace=False)
    prepare_workspace = load_callable(config["agent"]["params"]["prepare"], WEB)
    judge = judge_for(config, None)
    mount, = prepare_workspace(task.given(), tmp_path)
    try:
        (tmp_path / mount["at"]).symlink_to(mount["source"])
        for i, action in enumerate(actions):
            step = subprocess.run([sys.executable, "shop.py", action], cwd=tmp_path, capture_output=True)
            if step.returncode or bool(json.loads(step.stdout).get("done")) != (i == len(actions) - 1):
                pytest.fail(f"Unexpected WebShop result at step {i}", pytrace=False)
    finally:
        result = judge(task.row(), RunOutput(output=""))
    print("webshop checkout", result["score"])
    assert result["score"] == 1
