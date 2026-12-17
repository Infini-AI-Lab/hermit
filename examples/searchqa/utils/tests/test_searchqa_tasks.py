"""SearchQA's task set, agent and judge (utils/benchmark/prepare.py, judge.py, utils/agent/): what reaches the model is
SkillOpt's own SearchQA prompt, and no answer is in what the agent or a learner reads. The questions are made up; the
one stand-in is the chat endpoint, a local HTTP server that records the request and answers. Needs the `skillopt`
dependency group, as the example does."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("skillopt", reason="the skillopt dependency group is not installed")

from hermit.common import load_callable
from hermit.task import Benchmark

UTILS = Path(__file__).resolve().parents[1]
ROWS = {"q1": {"question": 'He said "I\'ll be back" in this 1984 film', "answers": ["The Terminator"],
               "context": "[DOC] [TLE] Films [PAR] A cyborg\n is sent back. [DOC] [TLE] More [PAR] 1984."},
        "q2": {"question": "Capital of France", "answers": ["Paris", "City of Light"], "context": "[DOC] Paris."},
        "q3": {"question": "Long one", "answers": ["x"],
               "context": "[DOC] " + "a" * 4000 + "[DOC] " + "b" * 4000}}
SPLITS = {"train": ["q1"], "val": ["q2"], "test": ["q3"]}


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bench(tmp_path):
    _module("searchqa_prepare", UTILS / "benchmark" / "prepare.py").write(tmp_path, SPLITS, ROWS)
    return tmp_path


def _rows(bench: Path) -> dict[str, dict]:
    view = load_callable(str(UTILS / "agent" / "searchqa_fields.py") + ":searchqa_task", UTILS)
    tasks = Benchmark.load(bench / "tasks", bench / "splits" / "train.txt").tasks
    return {tid: view(task.given()) for tid, task in tasks.items()}


@pytest.fixture
def endpoint():
    """A chat endpoint on the loopback that keeps each request and answers with one reply."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "<answer>Paris</answer>"},
                                            "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}/v1", requests=requests)
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.parametrize("skill", [None, "# Skill\n\nAnswer in {one} word.\n"])
def test_the_model_is_sent_skillopts_own_system_and_user_messages(bench, endpoint, tmp_path, skill):
    from skillopt.envs.searchqa.rollout import _build_system, _build_user
    adapter = None
    if skill is not None:
        import hermit
        import shutil
        adapter = tmp_path / "adapter"
        shutil.copytree(Path(hermit.__file__).parent / "adapter" / "templates" / "prompt_only", adapter)
        (adapter / "ADAPTER.md").write_text(skill)
    agent_class = load_callable(str(UTILS / "agent" / "agent.py") + ":SearchQAAgent", UTILS)
    agent = agent_class({"model": {"base_url": endpoint.url, "model": "stand-in"}, "logs": "logs"}, tmp_path)
    out = agent.run(_rows(bench)["q1"], adapter)
    assert out.output == "<answer>Paris</answer>"
    sent, = endpoint.requests                                              # one call, with no tools
    assert not sent.get("tools")
    assert [(m["role"], m["content"]) for m in sent["messages"]] == [
        ("system", _build_system(skill or "")),
        ("user", _build_user(ROWS["q1"]["question"], ROWS["q1"]["context"]))]


def test_a_context_over_skillopts_limit_is_cut_at_a_document_as_skillopt_cuts_it(bench):
    prompt = _rows(bench)["q3"]["prompt"]
    assert "a" * 4000 in prompt and "bbb" not in prompt
    assert prompt.endswith("## Question\nLong one")


def test_no_answer_is_in_what_the_agent_and_the_learner_read(bench):
    rows = _rows(bench)
    assert {tid: set(row) for tid, row in rows.items()} == dict.fromkeys(ROWS, {"id", "question", "prompt"})
    for path in (bench / "tasks").rglob("*"):
        assert not path.is_file() or "City of Light" not in path.read_text()
    answers = bench / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_a_reply_is_scored_by_exact_match_with_any_reference_answer(bench):
    (bench / "judge.py").write_text((UTILS / "benchmark" / "judge.py").read_text())
    score = _module("searchqa_judge", bench / "judge.py").score

    def judged(tid, reply):
        return score({"id": tid}, SimpleNamespace(output=reply))
    assert judged("q2", "So <answer>the city of light!</answer>") == {"score": 1.0, "feedback": "correct", "f1": 1.0,
                                                                       "sub_em": 1.0}
    wrong = judged("q1", "<answer>Terminator 2</answer>")
    assert (wrong["score"], wrong["f1"]) == (0.0, pytest.approx(2 / 3))
    assert wrong["feedback"] == "EM=0: predicted 'Terminator 2' but expected ['The Terminator']"
    assert judged("q1", "I think so.\nTerminator")["score"] == 1.0         # no tags: the last line
    assert judged("q1", None)["score"] == judged("q1", "")["score"] == 0.0


def test_a_rerun_makes_a_looser_answer_file_private_again(tmp_path):
    """The answers are the one thing the agent and the learner must not read: a copy left world-readable is narrowed."""
    prepare = _module("searchqa_prepare_modes", UTILS / "benchmark" / "prepare.py")
    (tmp_path / ".private").mkdir(mode=0o755)
    (tmp_path / ".private" / "answers.jsonl").write_text("")
    (tmp_path / ".private" / "answers.jsonl").chmod(0o644)
    prepare.write(tmp_path, {name: [] for name in SPLITS}, {})
    answers = tmp_path / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_a_file_that_is_not_the_pinned_one_is_refused(tmp_path):
    prepare = _module("searchqa_prepare", UTILS / "benchmark" / "prepare.py")
    (tmp_path / "data.parquet").write_bytes(b"another revision")
    with pytest.raises(SystemExit, match="not the pinned file"):
        prepare.fetch(tmp_path, "data.parquet", "0" * 64)
