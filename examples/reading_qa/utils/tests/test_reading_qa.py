"""Exercise all three supplied-context recipes with invented tasks and a loopback chat endpoint.
Only the model is scripted. The native agent and judge run in separate Hermit sandboxes."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sys
import threading

import pytest

from claude_stand import bwrap_works
from examples.reading_qa.prepare import draw, fetch, write
from hermit.config import Config
from hermit.evaluate import evaluate
from hermit.task import Benchmark

EXAMPLES = Path(__file__).resolve().parents[3]
NAMES = ("2wikimultihopqa", "triviaqa", "natural_questions")


def test_training_excludes_duplicate_questions_and_the_whole_dev_set_is_held_out():
    pool = {"a": " FIRST? ", "b": "First?", "c": "Second?", "d": "Third?"}
    dev = {"e": "third?"}
    split = draw(pool, dev, 1, 1)
    assert split == draw(pool, dev, 1, 1)
    assert split["test"] == ["e"]
    assert {pool[k].lower().strip() for k in split["train"] + split["val"]} == {"first?", "second?"}
    with pytest.raises(ValueError, match="Too few"):
        draw(pool, dev, 2, 1)


def test_a_cached_file_must_match_the_pinned_release(tmp_path):
    (tmp_path / "data").write_bytes(b"other data")
    with pytest.raises(ValueError, match="SHA-256"):
        fetch(tmp_path, "https://example.invalid/data", "0" * 64)


@pytest.fixture(params=NAMES)
def recipe(tmp_path, request):
    name = request.param
    root = tmp_path / name
    for path in ("gepa/smoke.yaml", "gepa/run.yaml", "utils/agent/prompt.md", "utils/benchmark/judge.py",
                 "utils/benchmark/task-info/README.md", "../reading_qa/qa_metrics.py", "../reading_qa/view.py"):
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(EXAMPLES / name / path, root / path)
    ref = ({"long": [0], "short": [[[1, 2]]], "num_candidates": 1, "num_tokens": 3} if name == "natural_questions" else
           {"answer": "private alias", "answers": ["green"], "type": "comparison"})
    splits = {"train": ["a"], "val": ["b"], "test": ["c"]}
    write(root / "utils/benchmark", splits, ((k, f"Document {k} green", ref) for k in "abc"))
    return root


@pytest.mark.parametrize("kind", ["smoke", "run"])
def test_the_task_view_and_agent_grants_exclude_the_judge_and_answers(recipe, kind):
    cfg = Config.load(recipe / "gepa" / f"{kind}.yaml")
    bench = Benchmark.from_config(cfg)
    assert not bench.overlaps()
    assert bench.splits == {"train": ["a"], "val": ["b"], "test": ["c"]}
    task = bench.tasks["c"]
    assert task.given() == {"id": "c", "prompt": "Document c green"}
    directory = recipe / "utils/benchmark/data"
    assert (directory / ".private").stat().st_mode & 0o777 == 0o700
    assert (directory / ".private/c.json").stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in (directory / "tasks/c").iterdir()) == ["instruction.md", "task.toml"]
    assert 'network_mode = "no-network"' in (directory / "tasks/c/task.toml").read_text()
    assert cfg["environment"]["read"] == ["../utils/agent/prompt.md"]
    assert cfg["judge"]["mode"] == "separate"
    assert cfg["sandbox"]["enabled"] and cfg["sandbox"]["enforce"] == "required"
    assert cfg["sandbox"]["backend"] == "auto"
    assert "tools" not in cfg["agent"]["params"]
    assert "private alias" not in json.dumps(Benchmark.load(directory / "tasks").tasks["c"].given())


def test_the_agent_and_judge_can_evaluate_under_the_native_backend(recipe):
    if sys.platform != "darwin" and not bwrap_works():
        pytest.skip("needs usable bubblewrap namespaces")
    requests = []
    answer = '{"long":0,"short":[[1,2]]}' if recipe.name == "natural_questions" else "green"

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            message = {"role": "assistant", "content": f"<answer>{answer}</answer>"}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cfg = Config.load(recipe / "gepa/smoke.yaml", [
                f"backends={{qa_test: {{base_url: http://127.0.0.1:{server.server_port}/v1, key_required: false}}}}",
                "model=qa_test/actor", "llm=qa_test/learner"])
            result = evaluate(cfg, "none")
        finally:
            server.shutdown()
    assert result["errors"] == 0 and result["mean_score"] == 1
    assert len(requests) == 1 and not requests[0].get("tools")
    assert requests[0]["messages"][-1]["content"] == "Document c green"
    assert "<answer>" in requests[0]["messages"][0]["content"]
    records = cfg.run_dir() / "eval/none/sandbox"
    for role in ("eval", "judge"):
        record = json.loads((records / f"{role}-1.json").read_text())
        # Only Seatbelt names the backend in its launch records.
        assert record["role"] == role and record["network"] == "isolated"
        assert record["enforced"] and record["probe"]["passed"]
