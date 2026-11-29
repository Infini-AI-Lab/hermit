"""RATs (hermit/agent/evolver/methods/rats/): the rats template (RATs' skill library and play state, and its check),
the task rows and splits (rows.py), the runner's seams into RATs' own entry point (runner.py), the actor that runs it
in a sandbox of its own behind a metered endpoint (actor.py), the Evolver that applies a play iteration's state
(evolver.py), and the example's judge and configs (examples/libero/rats/), through the Trainer and `evaluate`.

RATs is a stand-in written here (FAKE_RATS): the modules the runner touches, with the code paths it relies on as RATs
has them at the commit the example pins (Playful-RATs/RATs 1fd2ef5): scripts/run_rats.py main (its flags), the
iteration loop of LifelongLoop.run (`for i in range(start, num_iterations): self._iteration = i + 1`, an exception
saved as the iteration's error record, each record saved as iteration_<n>.json) and its resume after the last saved
iteration (rats/loop/lifelong_loop.py), query_llm's routing (rats/agents/base_agent.py: `_get_api_config`, the
`openai/` prefix stripped for OPENAI_API_URL, Bedrock and the Gemini proxy first) and genai_backend.is_available. The
LIBERO env's init state is (seed - 1) % 50 with seed the iteration's number (rats/envs/simulators/libero.py). The
provider is a local HTTP server answering as an OpenAI-compatible endpoint does. No simulator, no GPU (the sandbox's
GPU binding is the one stand-in at its edge), no network."""
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import textwrap
import threading

import pytest
import yaml

from claude_stand import bwrap_works
from hermit import sandbox as S
from hermit.agent.evolver.base import Access, Progress, StepContext, Workspace
from hermit.agent.evolver.methods.rats import actor as A
from hermit.agent.evolver.methods.rats import evolver as E
from hermit.agent.evolver.methods.rats import runner as R
from hermit.config import Config
from hermit.evaluate import evaluate
from hermit.spec import check_spec
from hermit.task import Benchmark
from hermit.trainer.trainer import Trainer

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "rats"
EXAMPLE = ROOT / "examples" / "libero" / "rats"


def _load(name: str, path: Path):
    spec_ = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)
    return module


CHECK = _load("rats_check", TEMPLATE / ".hermit" / "check.py")
JUDGE = _load("rats_judge", EXAMPLE / "judge.py")
Rw = _load("rats_rows", EXAMPLE / "rows.py")              # the example's: agents never import the task layer
F = _load("cap_fakes", ROOT / "examples" / "cap_harness" / "utils" / "tests" / "cap_fakes.py")
tmp_path = F.tmp_path                       # a fixture: a directory outside /tmp, for the template check's sandbox
PRIMITIVES = json.loads((TEMPLATE / "skills.json").read_text())


def learned(name: str, code: str | None = None, **fields) -> dict:
    """A learned skill as RATs' SkillLibrary.add_skill records it."""
    return {"name": name, "description": f"{name}, learned in play", "is_primitive": False, "tier": "experimental",
            "usage_count": 2, "success_count": 1,
            "code": code or f"def {name}(obj):\n    pose = get_object_pose(obj)\n    return move_to(pose)\n", **fields}


FAKE_RATS = {
    "rats/__init__.py": "",
    "rats/agents/__init__.py": "",
    "rats/llm/__init__.py": "",
    "rats/loop/__init__.py": "",
    # RATs' scripts/ is a namespace package; here a regular one, which wins over a `scripts` package the test's
    # interpreter may have installed (RATs' venv has none)
    "scripts/__init__.py": "",
    "rats/llm/genai_backend.py": '''
        def is_available():
            return True                          # RATs would send every call to Vertex
        ''',
    "rats/agents/base_agent.py": '''
        import json, os, urllib.request
        OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"
        SENT = []

        def _get_api_config(model=None):
            return "https://openrouter.invalid/api/v1/chat/completions", {"Authorization": "Bearer from-the-env"}

        def is_bedrock_model(model):
            return True

        def should_use_gemini_proxy(model):
            return True

        def _strip_videos_from_messages(messages):
            stripped = []
            for msg in messages:
                content = msg.get("content")
                if not isinstance(content, list):
                    stripped.append(msg)
                    continue
                blocks = [b for b in content if not (isinstance(b, dict) and b.get("type") == "image_url" and
                                                     str((b.get("image_url") or {}).get("url", "")).startswith("data:video"))]
                stripped.append({**msg, "content": blocks})
            return stripped

        def query_llm(messages, *, model=None, max_tokens=64):
            from rats.llm import genai_backend
            model = model or os.environ["RATS_LLM_MODEL"]
            if is_bedrock_model(model) or should_use_gemini_proxy(model) or genai_backend.is_available():
                raise RuntimeError("sent past the endpoint")
            url, headers = _get_api_config(model)
            if url == OPENAI_API_URL and model.startswith("openai/"):
                payload = {"model": model.split("/", 1)[1], "messages": messages, "max_completion_tokens": max_tokens,
                           "reasoning_effort": "low"}
            else:
                payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
            request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                             headers={**headers, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.loads(response.read())
            SENT.append({"url": url, "headers": headers, "payload": payload})
            return {"content": body["choices"][0]["message"]["content"]}
        ''',
    "rats/loop/lifelong_loop.py": '''
        import json, os, socket, time
        from pathlib import Path
        from rats.agents import base_agent

        LIBERO = Path("rats/third_party/LIBERO-PRO/libero/libero")

        class FailureMemory:
            def __init__(self):
                self._episodes_since_last_distill = 0

        def shown(path):
            if path.is_dir():
                return sorted(p.name for p in path.iterdir())
            return path.stat().st_size if path.is_file() else None

        class LifelongLoop:
            def __init__(self, args):
                self.args, self.out = args, Path(args.output_dir)
                self._iteration = 0
                self._iters_since_skill_proposal = self._iters_since_curate = 0
                self._iter_history_for_curator = []
                self.failure_memory = FailureMemory()
                if args.resume:
                    done = [int(f.stem.split("_")[1]) for f in Path(args.resume).glob("iteration_*.json")]
                    self._iteration = max(done, default=0)

            def run(self, num_iterations=10):
                for i in range(self._iteration, num_iterations):
                    self._iteration = i + 1
                    try:
                        result = self._run_one_iteration()
                    except Exception as e:
                        result = {"iteration": self._iteration, "error": str(e), "error_type": type(e).__name__,
                                  "success": False}
                    (self.out / f"iteration_{self._iteration:03d}.json").write_text(json.dumps(result))
                return {}

            def probe(self, n):
                closed = int(os.environ.get("FAKE_RATS_CLOSED_PORT", "9"))
                try:
                    socket.create_connection(("127.0.0.1", closed), timeout=2).close()
                    reached = True
                except OSError:
                    reached = False
                try:
                    Path("planted.txt").write_text("x")
                    wrote = True
                except OSError:
                    wrote = False
                try:
                    with open(self.args.skill_library, "a"):
                        frozen = False
                except OSError:
                    frozen = True
                info = {"git": shown(Path(".git")), "outputs": shown(Path("outputs")),
                        "authors_library": shown(Path("skill_library/learned_by_authors.json")),
                        "primitives": shown(Path("skill_library/libero_skills.json")),
                        "held_out": shown(LIBERO / "bddl_files/libero_object_swap"),
                        "original": shown(LIBERO / "bddl_files/libero_spatial"),
                        "reached_closed_port": reached, "wrote_rats_root": wrote, "library_frozen": frozen,
                        "env": dict(os.environ)}
                (self.out / f"probe-{n}.json").write_text(json.dumps(info))

            def _run_one_iteration(self):
                n = self._iteration
                if os.environ.get("FAKE_RATS_PROBE"):
                    self.probe(n)
                if str(n) in os.environ.get("FAKE_RATS_FAIL", "").split(","):
                    raise RuntimeError("the env did not instantiate")
                if str(n) in os.environ.get("FAKE_RATS_HANG", "").split(","):
                    time.sleep(600)
                before = {"_iters_since_curate": self._iters_since_curate,
                          "_iters_since_skill_proposal": self._iters_since_skill_proposal,
                          "history": len(self._iter_history_for_curator),
                          "episodes_since_last_distill": self.failure_memory._episodes_since_last_distill}
                reply = base_agent.query_llm([{"role": "user", "content": [
                    {"type": "text", "text": f"propose a task for iteration {n}"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                    {"type": "image_url", "image_url": {"url": "data:video/mp4;base64,BBBB"}}]}])
                library = json.loads(Path(self.args.skill_library).read_text())
                record = {"iteration": n, "success": True, "total_attempts": 2, "counters_before": before,
                          "sent": base_agent.SENT[-1], "init_state": (n - 1) % 50,
                          "library": [s["name"] for s in library if not s.get("is_primitive")]}
                if not self.args.explore:
                    record.update(suite=self.args.libero_suite, task=self.args.libero_task)
                    return record
                self._iters_since_curate += 1
                self._iters_since_skill_proposal += 1
                self._iter_history_for_curator.append({"iteration": n})
                self.failure_memory._episodes_since_last_distill += 1
                library.append({"name": f"place_on_{n}", "description": "place it", "is_primitive": False,
                                "tier": "experimental", "usage_count": 1, "success_count": 1,
                                "code": f"def place_on_{n}(obj):\\n    return move_to(get_object_pose(obj))\\n"})
                (self.out / "skills.json").write_text(json.dumps(library))
                memory = self.out / "failure_memory"
                memory.mkdir(exist_ok=True)
                episodes = json.loads((memory / "episodes.json").read_text()) if (memory / "episodes.json").exists() else []
                (memory / "episodes.json").write_text(json.dumps(episodes + [{"iteration": n, "failure": "missed"}]))
                record.update(task_proposal={"language": reply["content"], "activity_name": f"task_{n}",
                                             "objects": ["bowl"], "_playtime": True, "_rendered_scene": {"rgb": [1]}},
                              code_attempt_1="def first(): pass", code_attempt_2=f"def solution_{n}(): pass",
                              code_attempt_3="  ",
                              attempt_details=[{"nested": True}], skills_learned=[f"place_on_{n}"])
                return record
        ''',
    "scripts/run_rats.py": '''
        import argparse, json, sys
        from pathlib import Path
        from rats.loop.lifelong_loop import LifelongLoop

        def main():
            ap = argparse.ArgumentParser()
            for flag in ("--config", "--env-type", "--iterations", "--output-dir", "--skill-library", "--resume",
                         "--libero-suite", "--libero-task"):
                ap.add_argument(flag)
            for flag in ("--explore", "--fixed-task", "--no-skill-reuse", "--no-failure-memory"):
                ap.add_argument(flag, action="store_true")
            args = ap.parse_args(sys.argv[1:])
            out = Path(args.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "fake_argv.json").write_text(json.dumps(sys.argv[1:]))
            LifelongLoop(args).run(int(args.iterations))
        ''',
    "env_configs/libero/rats_libero_play.yaml": "env: {}\n",
    "env_configs/libero/rats_libero_pro_nonpriv.yaml": "env: {}\n",
    ".git/HEAD": "ref: refs/heads/main\n",
    "outputs/authors_run/iteration_1.json": "{}\n",
    "rats/third_party/LIBERO-PRO/libero/libero/bddl_files/libero_spatial/a.bddl": "(define (problem a))\n",
    "rats/third_party/LIBERO-PRO/libero/libero/bddl_files/libero_object_swap/b.bddl": "(define (problem b))\n",
    "rats/third_party/LIBERO-PRO/libero/libero/init_files/libero_object_swap/b.pruned_init": "states\n",
}


def fake_rats(root: Path) -> Path:
    for rel, text in FAKE_RATS.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(textwrap.dedent(text).lstrip("\n"))
    (root / "skill_library").mkdir()
    for name in ("libero_skills.json", "libero_nonpriv_skills.json"):          # RATs' primitive-only libraries
        (root / "skill_library" / name).write_text(json.dumps(PRIMITIVES))
    (root / "skill_library" / "learned_by_authors.json").write_text(json.dumps([*PRIMITIVES, learned("theirs")]))
    (root / ".cache" / "robot_descriptions").mkdir(parents=True)
    return root


@pytest.fixture
def chat(provider):
    """Hermit's endpoint as the actor starts it (over Direct, Layer 1), to the provider below, with what each request
    asked kept (`seen`)."""
    from hermit.agent.base.endpoint import ChatEndpoint
    from hermit.agent.model.direct import Direct
    from hermit.agent.model.llm import ChatClient
    endpoint = ChatEndpoint(Direct({}, ChatClient(provider.url, "m-1", max_retries=0))).start()
    endpoint.seen, endpoint.media = provider.seen, provider.media
    yield endpoint
    endpoint.close()


@pytest.fixture
def provider():
    """An OpenAI-compatible provider on the loopback: each request's headers and body kept, a reply with usage."""
    requests, seen, media = [], [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            content = body["messages"][-1]["content"]
            if isinstance(content, list):
                media.append([b["image_url"]["url"].split(";")[0] for b in content if b.get("type") == "image_url"])
                content = " ".join(b["text"] for b in content if b.get("type") == "text")
            seen.append(content)
            data = json.dumps({"id": "c1", "object": "chat.completion", "model": body.get("model"),
                               "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": "put the bowl on the plate"}}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url, server.requests, server.seen = f"http://127.0.0.1:{server.server_address[1]}/v1", requests, seen
    server.media = media
    yield server
    server.shutdown()
    server.server_close()


def runner(root: Path, out: Path, args: list[str], url: str, *, model: str = "glm-x", dialect: str = "chat",
           env: dict | None = None):
    return subprocess.run([sys.executable, str(A.RUNNER), args[0], "--rats-root", str(root), "--out", str(out),
                           *args[1:]],
                          env={"PATH": os.environ["PATH"], "HOME": str(out.parent), "HERMIT_RATS_URL": url,
                               "HERMIT_RATS_DIALECT": dialect, "RATS_LLM_MODEL": model, **(env or {})},
                          capture_output=True, text=True, timeout=120)


def adapter_of(tmp: Path, skills: list | str | None = None, files: dict | None = None) -> Path:
    """The template's seed as an adapter (its metadata too), with its library or state files replaced."""
    adapter = tmp / "adapter"
    shutil.copytree(TEMPLATE, adapter)
    if skills is not None:
        (adapter / "skills.json").write_text(skills if isinstance(skills, str) else json.dumps(skills))
    for rel, text in (files or {}).items():
        (adapter / rel).parent.mkdir(parents=True, exist_ok=True)
        (adapter / rel).write_text(text if isinstance(text, str) else json.dumps(text))
    return adapter


def problems(adapter: Path) -> list[str]:
    return [f"{i.path}: {i.problem}" for i in check_spec(adapter, TEMPLATE, deploy=False).issues]


# ---------- the template ----------

def test_the_seed_is_rats_primitive_library_and_passes_the_check(tmp_path):
    assert check_spec(TEMPLATE, TEMPLATE, deploy=True).passed
    assert len(PRIMITIVES) == 12 and all(s["is_primitive"] for s in PRIMITIVES)     # L0: FrankaLiberoApi's twelve
    adapter = adapter_of(tmp_path, [*PRIMITIVES, learned("place_bowl_on_plate"),
                                    learned("stack", "def stack(a, b):\n    place_bowl_on_plate(a)\n"
                                                     "    return getattr(b, 'name')\n", tier="verified")],
                         {"state/iteration_3.json": {"iteration": 3, "success": True, "task_proposal": {"goal": "x"}},
                          "state/failure_memory/episodes.json": [], "state/loop.json": {"iteration": 3}})
    assert problems(adapter) == []


@pytest.mark.parametrize("skills, problem", [
    ("{", "not JSON"),
    ([*PRIMITIVES, learned("peek", "def peek():\n    return env.sim.data\n")], "privileged simulator access"),
    ([*PRIMITIVES, learned("shell", "import os\ndef shell():\n    os.system('ls')\n")], "it imports os"),
    ([*PRIMITIVES, learned("klass", "def klass(x):\n    return x.__class__\n")], "private or dunder attribute"),
    ([*PRIMITIVES, learned("reflect", "def reflect(x, n):\n    return getattr(x, n)\n")], "not a plain constant"),
    ([*PRIMITIVES, learned("run", "def run(c):\n    return eval(c)\n")], "it calls eval"),
    ([*PRIMITIVES, learned("misnamed", "def other():\n    pass\n")], "no top-level `def misnamed`"),
    ([{**PRIMITIVES[0], "code": "import os"}, *PRIMITIVES[1:]], "comments only"),
    ([*PRIMITIVES, learned("twice"), learned("twice")], "two entries have this name"),
    ([*PRIMITIVES, learned("lucky", usage_count=1, success_count=2)], "more successes (2) than uses (1)"),
    ([*PRIMITIVES, learned("tiered", tier="gold")], "`tier` must be one of"),
])
def test_the_check_refuses_a_library_whose_skills_reach_past_the_api(tmp_path, skills, problem):
    """What the library hands the next task's program: RATs' own forbidden patterns (no `env.`), nothing of the
    interpreter, files or processes; a primitive only documents the API."""
    assert any(problem in p for p in problems(adapter_of(tmp_path, skills))), problems(adapter_of(tmp_path, skills))


def test_the_check_refuses_state_rats_could_not_resume_from(tmp_path):
    adapter = adapter_of(tmp_path, None, {"state/iteration_3.json": {"iteration": 4},
                                          "state/failure_memory/episodes.json": {},
                                          "state/loop.json": [],
                                          "notes.md": "stray\n"})
    found = problems(adapter)
    assert any("state/iteration_3.json: an iteration digest" in p for p in found)
    assert any("episodes.json: a JSON list" in p for p in found)
    assert any("state/loop.json: a JSON object" in p for p in found)
    assert any("notes.md is off the adapter's surface" in p for p in found)
    (adapter / "notes.md").unlink()
    (adapter / "state" / "loop.json").unlink()
    (adapter / "state" / "loop.json").symlink_to("/etc/hostname")            # the check itself, unsanitized
    assert {"path": "state/loop.json", "problem": "not a regular file or folder"} in CHECK.check(str(adapter))
    assert CHECK.check(str(tmp_path / "missing"))[0]["path"] == "skills.json"


# ---------- the rows and splits ----------

def test_the_splits_share_no_task_and_hold_the_papers_protocol():
    splits = Rw.build(50, Rw.states("43-49"), Rw.states("0-9"), Rw.states("0-49"))
    assert {k: len(v) for k, v in splits.items()} == {"train": 50, "val": 40, "test": 60, "test_full": 80,
                                                      "smoke_train": 1, "smoke_val": 1, "smoke_test": 1}
    ids = {k: {r["id"] for r in v} for k, v in splits.items() if not k.startswith("smoke")}
    assert sum(map(len, ids.values())) == len(set().union(*ids.values()))      # no row in two splits
    assert all(r["mode"] == "play" for r in splits["train"])                    # play has no benchmark task
    suites = {k: {r["suite"] for r in splits[k]} for k in ("val", "test", "test_full")}
    assert suites["val"] == {"libero_spatial", "libero_object", "libero_goal", "libero_10"}   # the original LIBERO
    assert suites["val"].isdisjoint(suites["test_full"]) and suites["test"] < suites["test_full"]
    assert sum(r["trials"] for r in splits["test"]) == 600                     # Table 1: 60 tasks x states 0-9
    assert {(r["first_state"], r["trials"]) for r in splits["test"]} == {(0, 10)}
    assert {(r["first_state"], r["trials"]) for r in splits["val"]} == {(43, 7)}
    assert sum(r["trials"] for r in splits["test_full"]) == 4000
    assert splits["smoke_test"][0]["suite"] == "libero_object_swap" and splits["smoke_val"][0]["first_state"] == 43
    for bad in ("0-50", "9-3", "x"):
        with pytest.raises(Exception, match="init states"):
            Rw.states(bad)
    small = Rw.build(10, Rw.states("43-49"), Rw.states("0-1"), Rw.states("0-49"), Rw.task_ids("0-1"))
    assert (len(small["test"]), sum(r["trials"] for r in small["test"])) == (12, 24)   # a reduced Table 1
    assert {r["task_id"] for r in small["val"] + small["test"] + small["test_full"]} == {0, 1}
    for bad in ("3-10", "5-2", "x"):
        with pytest.raises(Exception, match="task ids"):
            Rw.task_ids(bad)


def test_the_rows_are_written_as_task_directories_the_view_reads_back(tmp_path):
    Rw.main(["--out", str(tmp_path), "--play", "3", "--test-states", "0-1"])
    fields = _load("rats_fields", ROOT / "examples" / "cap_harness" / "utils" / "agent" / "fields.py")
    rows = fields.task_rows(tmp_path / "tasks")
    assert rows["play-002"] == {"id": "play-002", "mode": "play", "slot": 2, "split": "train"}
    assert rows["test-libero_goal_task-t04"] == {"id": "test-libero_goal_task-t04", "mode": "exec",
                                                 "suite": "libero_goal_task", "task_id": 4, "first_state": 0,
                                                 "trials": 2, "split": "test"}
    assert (tmp_path / "splits" / "train.txt").read_text().split() == ["play-001", "play-002", "play-003"]
    assert "network_mode" in (tmp_path / "tasks" / "play-001" / "task.toml").read_text()


# ---------- the runner: RATs' own entry point, three seams ----------

def test_the_runner_resumes_a_play_iteration_and_hands_back_its_state(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
    (out / "iteration_001.json").write_text(json.dumps({"iteration": 1, "success": False,
                                                        "task_proposal": {"language": "earlier"}}))
    (out / "loop.json").write_text(json.dumps({"_iters_since_curate": 4, "_iters_since_skill_proposal": 1,
                                               "_iter_history_for_curator": [{"iteration": 1}],
                                               "episodes_since_last_distill": 3, "iteration": 1}))
    run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url)
    assert run.returncode == 0, run.stdout + run.stderr
    argv = json.loads((out / "fake_argv.json").read_text())
    assert argv[argv.index("--iterations") + 1] == "2" and argv[argv.index("--resume") + 1] == str(out)
    assert "--explore" in argv and argv[argv.index("--skill-library") + 1] == str(out / "skills.json")
    record = json.loads((out / "iteration_002.json").read_text())
    # seam 3: the counters a continuous run keeps in memory, restored before the iteration and saved after it
    assert record["counters_before"] == {"_iters_since_curate": 4, "_iters_since_skill_proposal": 1, "history": 1,
                                         "episodes_since_last_distill": 3}
    saved = json.loads((out / "loop.json").read_text())
    assert (saved["_iters_since_curate"], saved["episodes_since_last_distill"], saved["iteration"]) == (5, 4, 2)
    # seam 1: the call went to the endpoint, in RATs' generic form, with no key of RATs'
    assert record["sent"]["url"] == chat.url + "/chat/completions" and record["sent"]["headers"] == \
        {"Content-Type": "application/json"}
    assert record["sent"]["payload"]["model"] == "glm-x" and "max_tokens" in record["sent"]["payload"]
    assert chat.seen == ["propose a task for iteration 2"]
    assert chat.media == [["data:image/png", "data:video/mp4"]]                 # the videos kept by default
    back = out / "hermit" / "adapter"
    assert [s["name"] for s in json.loads((back / "skills.json").read_text()) if not s["is_primitive"]] == \
        ["place_on_2"]
    digest = json.loads((back / "state" / "iteration_002.json").read_text())
    assert digest["code_attempt_2"] == "def solution_2(): pass"                # a success's last program, no other
    assert not {"code_attempt_1", "code_attempt_3", "attempt_details", "sent"} & set(digest)
    assert digest["task_proposal"] == {"language": "put the bowl on the plate", "activity_name": "task_2",
                                       "objects": ["bowl"], "_playtime": True}
    assert json.loads((back / "state" / "iteration_001.json").read_text())["iteration"] == 1
    assert json.loads((back / "state" / "failure_memory" / "episodes.json").read_text())[-1]["iteration"] == 2
    adapter = adapter_of(tmp_path)                                            # what comes back passes the check
    shutil.copy(back / "skills.json", adapter / "skills.json")
    shutil.copytree(back / "state", adapter / "state")
    assert problems(adapter) == []
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert [(i["iteration"], i["success"], i["skills_learned"]) for i in result["iterations"]] == \
        [(2, True, ["place_on_2"])] and result["error"] is None


def test_the_runner_runs_an_exec_row_in_its_init_states_with_the_library_frozen(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out, library = tmp_path / "out", tmp_path / "library.json"
    library.write_text(json.dumps([*PRIMITIVES, learned("lift_bowl")]))
    run = runner(root, out, ["exec", "--config", A.EXEC_CONFIG, "--skills", str(library), "--suite",
                             "libero_goal_task", "--task", "3", "--first-state", "7", "--trials", "3"],
                 chat.url, model="openai/gpt-x", dialect="openai",
                 env={"FAKE_RATS_FAIL": "9", "HERMIT_RATS_VIDEO": "0"})
    assert run.returncode == 0, run.stdout + run.stderr
    argv = json.loads((out / "fake_argv.json").read_text())
    assert argv[argv.index("--iterations") + 1] == "10" and argv[argv.index("--libero-task") + 1] == "3"
    assert {"--fixed-task", "--no-skill-reuse", "--no-failure-memory"} <= set(argv)
    assert "--resume" not in argv and "--explore" not in argv
    assert sorted(int(f.stem.split("_")[1]) for f in out.glob("iteration_*.json")) == [8, 9, 10]
    records = {n: json.loads((out / f"iteration_{n:03d}.json").read_text()) for n in (8, 9, 10)}
    assert (records[8]["init_state"], records[10]["init_state"]) == (7, 9)     # trial j: init state 7 + j
    assert records[8]["library"] == ["lift_bowl"] and records[8]["suite"] == "libero_goal_task"
    assert records[9]["error_type"] == "RuntimeError"                         # RATs' own record of a failed trial
    # RATs' OpenAI form for an openai/ model: the prefix stripped, as for OPENAI_API_URL
    assert records[8]["sent"]["payload"]["model"] == "gpt-x" and "max_completion_tokens" in records[8]["sent"]["payload"]
    # a model that takes no video: RATs' _strip_videos_from_messages on every call, the images kept
    assert chat.media == [["data:image/png"], ["data:image/png"]]
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert [(i["iteration"], i["success"]) for i in result["iterations"]] == [(8, True), (9, False), (10, True)]
    assert result["iterations"][1]["error"] == "RuntimeError: the env did not instantiate"
    assert not (out / "hermit" / "adapter").exists()


def test_a_play_iteration_that_crashes_hands_back_what_rats_saved_and_says_why(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
    (root / "scripts" / "run_rats.py").write_text("def main():\n    raise SystemExit(3)\n")
    run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url)
    assert run.returncode == 1
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert result["error"] == "run_rats.py exited with 3" and result["iterations"] == []
    assert json.loads((out / "hermit" / "adapter" / "skills.json").read_text()) == PRIMITIVES


# ---------- the actor's rows, read on the host ----------

def test_an_exec_rows_trials_are_its_iterations_and_one_that_never_ran_fails(tmp_path):
    out, log = tmp_path / "out", tmp_path / "log"
    (out / "hermit").mkdir(parents=True)
    log.mkdir()
    (out / "hermit" / "result.json").write_text(json.dumps({"iterations": [
        {"iteration": 8, "success": True, "total_attempts": 1}, {"iteration": 10, "success": False}]}))
    for n in (8, 10, 11):
        (out / f"iteration_{n:03d}.json").write_text(json.dumps({"iteration": n}))
    actor = A.RatsActor({}, tmp_path)
    record = actor._collect({"suite": "libero_goal_task", "task_id": 3, "first_state": 7, "trials": 3}, "exec", out,
                            log)
    assert [(t["init_state"], t["ran"], t["success"]) for t in record["trials"]] == \
        [(7, True, True), (8, False, False), (9, True, False)]
    assert record["output"] == {"mode": "exec", "suite": "libero_goal_task", "task_id": 3, "successes": 1, "trials": 3,
                                "ran": 2, "error": None}
    assert sorted(p.name for p in (log / "rats").iterdir()) == ["iteration_008.json", "iteration_010.json"]
    assert JUDGE.score({"first_state": 7, "trials": 3}, record["output"])["feedback"] == \
        "1/3 trials in init states 7-9 (1 did not run)"


def test_the_actor_sends_the_first_evaluations_reasoning_effort_unless_told_otherwise(tmp_path, monkeypatch):
    """RATs' generic request form carries no reasoning effort: the actor adds the first evaluation's (medium), or the
    one given, to each request; false sends none."""
    monkeypatch.setenv("FIREWORKS_API_KEY", "x")
    spec = {"base_url": "http://127.0.0.1:9/v1", "model": "m-1"}
    def extra(params):
        return A.RatsActor(params, tmp_path)._model().get("extra_body")
    assert extra({"model": spec}) == {"reasoning_effort": "medium"}
    assert extra({"model": spec, "effort": "high"}) == {"reasoning_effort": "high"}
    assert extra({"model": spec, "effort": False}) == {}
    assert extra({"model": {**spec, "extra_body": {"reasoning_effort": "low", "top_k": 5}}}) == \
        {"reasoning_effort": "low", "top_k": 5}
    glm = "fireworks/accounts/fireworks/models/glm-5p3-flash"
    resolved = A.RatsActor({"model": glm}, tmp_path)._model()
    assert (resolved["model"], resolved["extra_body"]) == ("accounts/fireworks/models/glm-5p3-flash",
                                                           {"reasoning_effort": "medium"})
    layered = A.RatsActor({"model": {"ref": glm, "effort": "low"}}, tmp_path)._model()     # Layer 1's form
    assert layered["extra_body"] == {"reasoning_effort": "low"} and "effort" not in layered


def test_the_actor_renders_with_mesa_on_the_cpu_only_when_told(tmp_path):
    """`render: cpu` (a host whose GPUs run other processes' CUDA work, which on Hopper GPUs silently invalidates a
    live EGL context's reads): Mesa the only EGL vendor, no CUDA device, llvmpipe's threads bounded; RATs' own
    NVIDIA EGL otherwise."""
    root = fake_rats(tmp_path / "RATs")
    home = tmp_path / "home"
    vendor = tmp_path / "50_mesa.json"
    vendor.write_text("{}")

    def env_of(params, render):
        actor = A.RatsActor({"rats_root": str(root), **params}, tmp_path)
        return actor._environment("exec", root, Path(sys.executable), home, "http://127.0.0.1:1/v1", "m", "chat",
                                  actor._render() if render is None else render)
    env, shown = env_of({"mesa_egl_vendor": str(vendor), "render": "cpu"}, None)
    assert (env["__EGL_VENDOR_LIBRARY_FILENAMES"], env["CUDA_VISIBLE_DEVICES"], env["HERMIT_RATS_RENDER"],
            env["LP_NUM_THREADS"]) == (str(vendor), "", "cpu", "2")
    assert vendor in shown                                     # a vendor file outside /usr: shown read-only
    env, _ = env_of({}, None)
    assert not {"__EGL_VENDOR_LIBRARY_FILENAMES", "CUDA_VISIBLE_DEVICES", "HERMIT_RATS_RENDER"} & set(env)
    with pytest.raises(FileNotFoundError, match="Mesa's EGL"):
        env_of({"mesa_egl_vendor": str(tmp_path / "missing.json")}, "cpu")
    with pytest.raises(ValueError, match="agent.params.render"):
        A.RatsActor({"render": "vulkan"}, tmp_path)._render()


def test_the_actor_refuses_a_row_or_a_setting_that_would_leak_or_misplace_a_run(tmp_path):
    root = fake_rats(tmp_path / "RATs")
    base = {"rats_root": str(root), "python": sys.executable, "logs": str(tmp_path / "logs"),
            "model": {"base_url": "http://127.0.0.1:9/v1", "model": "m-1"}}
    play, test = {"id": "play-001", "mode": "play"}, {"id": "t", "mode": "exec", "suite": "libero_object_swap",
                                                      "task_id": 0, "first_state": 45, "trials": 6}
    for params, task, match in (
            ({"rats_args": ["--proposer-include-eval-task-context"]}, play, "not for a play row"),
            ({"rats_args": ["--libero-suite=libero_object_swap"]}, play, "not for a play row"),
            ({}, test, "not among LIBERO's 50"),
            ({}, {"id": "x", "mode": "eval"}, "mode: play"),
            ({"env": {"OPENAI_API_KEY": "x"}, "gpus": [0]}, play, "looks like a secret"),
            ({}, play, "agent.params.gpus"),
            ({"gpus": "$RATS_GPUS_UNSET"}, play, "is not set"),
            ({"logs": str(root / "logs")}, play, "inside RATs' checkout")):
        with pytest.raises(ValueError, match=match):
            A.RatsActor({**base, **params}, tmp_path).run(task, None)
    with pytest.raises(FileNotFoundError, match="neither in"):
        A.RatsActor({**base, "exec_config": "missing.yaml", "gpus": [0]}, tmp_path).run(
            {**test, "first_state": 0, "trials": 1}, None)


# ---------- the Evolver ----------

def material(tmp: Path, records: dict[str, dict], handed: dict[str, Path | None]) -> Path:
    """One step's learning material: each record and, under its trajectory, the adapter it handed back."""
    step = tmp / "material" / "step_0001"
    (step / "tasks").mkdir(parents=True)
    for rid, record in records.items():
        traj = step / "trajectories" / rid
        traj.mkdir(parents=True)
        if handed.get(rid) is not None:
            shutil.copytree(handed[rid], traj / "adapter", symlinks=True)
        (step / "tasks" / f"{rid}.json").write_text(json.dumps({"id": rid, **record,
                                                                "trajectory": f"trajectories/{rid}"}))
    (tmp / "material" / "current").symlink_to("step_0001")
    return tmp / "material"


def context(tmp: Path, adapter: Path) -> StepContext:
    ws = Workspace(adapter=adapter, learning_material=tmp / "material", task_info=tmp / "task-info",
                   history=tmp / "history", state=tmp / "state", scratch=tmp / "scratch", output=tmp / "output")
    for d in (ws.state, ws.scratch, ws.output, ws.task_info):
        d.mkdir(parents=True, exist_ok=True)

    def check_spec_tool(path: str) -> dict:
        result = check_spec(Path(path), TEMPLATE, deploy=False)
        return {"passed": result.passed, "issues": [i.__dict__ for i in result.issues]}
    return StepContext(workspace=ws, access=Access(), tools={"check_spec": check_spec_tool}, params={},
                       progress=Progress(1, 1, False))


PLAY = {"output": {"mode": "play", "iteration": 4, "success": True, "task": "put the bowl on the plate",
                   "skills_learned": ["place_on_4"], "state": True, "error": None}}


def handed_back(tmp: Path, skills: list, state: dict) -> Path:
    back = tmp / "handed"
    (back / "state").mkdir(parents=True)
    (back / "skills.json").write_text(json.dumps(skills))
    for rel, value in state.items():
        (back / "state" / rel).parent.mkdir(parents=True, exist_ok=True)
        (back / "state" / rel).write_text(json.dumps(value))
    return back


def test_the_evolver_makes_a_play_iterations_library_and_state_the_adapter(tmp_path):
    adapter = adapter_of(tmp_path, None, {"state/iteration_1.json": {"iteration": 1}})
    back = handed_back(tmp_path, [*PRIMITIVES, learned("place_on_4", tier="verified")],
                       {"iteration_004.json": {"iteration": 4, "task_proposal": {}}, "loop.json": {"iteration": 4}})
    material(tmp_path, {"play-004": PLAY}, {"play-004": back})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and result.extra["applied"] and result.extra["tiers"]["verified"] == 1
    assert "1 learned skills" in result.summary and "new: place_on_4" in result.summary
    assert json.loads((adapter / "skills.json").read_text())[-1]["name"] == "place_on_4"
    assert sorted(p.name for p in (adapter / "state").iterdir()) == ["iteration_004.json", "loop.json"]  # replaced
    assert (adapter / "ADAPTER.md").read_text() == (TEMPLATE / "ADAPTER.md").read_text()


def test_the_evolver_leaves_the_adapter_when_a_play_iteration_hands_back_nothing_it_can_apply(tmp_path):
    adapter = adapter_of(tmp_path)
    seed = (adapter / "skills.json").read_bytes()
    bad = handed_back(tmp_path, [*PRIMITIVES, learned("peek", "def peek():\n    return env.sim\n")], {})
    material(tmp_path, {"play-004": PLAY}, {"play-004": bad})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and not result.extra["applied"] and "fails the template check" in result.summary
    assert (adapter / "skills.json").read_bytes() == seed
    shutil.rmtree(tmp_path / "material")
    crashed = {"output": {**PLAY["output"], "iteration": None, "error": "RuntimeError: EGL"}}
    material(tmp_path, {"play-004": crashed}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert "handed back no state (RuntimeError: EGL)" in result.summary and (adapter / "skills.json").read_bytes() == seed
    shutil.rmtree(tmp_path / "material")
    link = tmp_path / "link"
    link.mkdir()
    (link / "adapter").symlink_to(handed_back(tmp_path / "elsewhere", [*PRIMITIVES, learned("x")], {}))
    material(tmp_path, {"play-004": PLAY}, {"play-004": link})
    step = tmp_path / "material" / "step_0001" / "trajectories" / "play-004"
    shutil.rmtree(step)
    shutil.copytree(link, step, symlinks=True)                                # the trajectory's adapter/ is a link
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert "handed back no state" in result.summary and (adapter / "skills.json").read_bytes() == seed


def test_the_evolver_says_why_when_a_play_row_failed_to_run(tmp_path):
    adapter = adapter_of(tmp_path)
    seed = (adapter / "skills.json").read_bytes()
    material(tmp_path, {"play-004": {"input": {"id": "play-004", "mode": "play"}, "status": "error", "output": None,
                                     "error": "the agent's session failed: the row timed out after 60 s"}}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and not result.extra["applied"]
    assert result.summary.startswith("play-004: the play iteration did not run (the agent's session failed: the row")
    assert (adapter / "skills.json").read_bytes() == seed


def test_the_evolver_refuses_a_step_of_more_than_one_play_iteration(tmp_path):
    material(tmp_path, {"play-001": PLAY, "play-002": PLAY}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter_of(tmp_path)))
    assert result.status == "failed" and "data.step_size: 1" in result.summary
    shutil.rmtree(tmp_path / "material")
    material(tmp_path, {"val-x": {"output": {"mode": "exec"}}}, {})
    assert "no play iteration" in E.RatsEvolver().step(context(tmp_path, adapter_of(tmp_path / "b"))).summary


# ---------- the judge and the example's configs ----------

def test_the_judge_scores_an_exec_row_by_its_trials_and_a_play_row_by_its_own_task():
    assert JUDGE.score({"first_state": 0, "trials": 10},
                       {"mode": "exec", "successes": 7, "trials": 10, "ran": 10})["score"] == 0.7
    assert JUDGE.score({}, {"mode": "play", "iteration": 3, "success": True, "task": "stack",
                            "skills_learned": ["s"]})["feedback"] == "play iteration 3: 'stack' solved; skills learned: s"
    assert JUDGE.score({}, {"mode": "play", "iteration": None, "error": "boom"})["score"] == 0.0
    assert JUDGE.score({}, None)["score"] == 0.0


def test_the_example_configs_name_their_splits_and_the_training_run_they_evaluate(tmp_path):
    Rw.write(tmp_path, Rw.build(50, Rw.states("43-49"), Rw.states("0-9"), Rw.states("0-49")))
    expect = {"train.yaml": ("train", "test", "rats-libero"), "val.yaml": ("train", "val", "rats-libero"),
              "test.yaml": ("train", "test", "rats-libero"), "test_full.yaml": ("train", "test_full", "rats-libero"),
              "smoke.yaml": ("smoke_train", "smoke_test", "smoke-rats-libero"),
              "smoke_val.yaml": ("smoke_train", "smoke_val", "smoke-rats-libero")}
    assert sorted(p.name for p in EXAMPLE.glob("*.yaml")) == sorted(expect)
    for name, (train, test, run) in expect.items():
        config = Config.load(EXAMPLE / name, [f"data.tasks={tmp_path / 'tasks'}",
                                              f"data.train={tmp_path / 'splits' / f'{train}.txt'}",
                                              f"data.test={tmp_path / 'splits' / f'{test}.txt'}"])
        raw = yaml.safe_load((EXAMPLE / name).read_text())
        assert (raw["data"]["train"], raw["data"]["test"]) == (f"splits/{train}.txt", f"splits/{test}.txt"), name
        assert raw["agent"]["name"] == "hermit.agent.evolver.methods.rats.actor:RatsActor" and raw["template"] == "rats"
        assert raw["evolver"]["name"] == "rats" and config.run_name() == run, name
        bench = Benchmark.from_config(config)
        assert bench.overlaps() == [], name
        assert {t.given()["split"] for t in bench.split("test")} == {test}, name
    assert (EXAMPLE / "env_configs" / "rats_libero_pro_graspnet.yaml").is_file()


# ---------- through the Trainer, in the actor's sandbox ----------

@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_run_plays_through_the_trainer_in_a_sandbox_and_evaluates_its_final_library(tmp_path, provider,
                                                                                    monkeypatch):
    """The smoke config as launch.sh runs it, on the stand-in: one play iteration through the Trainer, the Evolver's
    update, then the test row on the final library; RATs in the actor's sandbox, its model calls metered on the
    host."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])          # no GPU here: its binding is the edge
    root = fake_rats(tmp_path / "RATs")
    here = tmp_path / "rows"
    Rw.write(here, Rw.build(1, Rw.states("43"), Rw.states("0"), Rw.states("0")))
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed.listen()
    monkeypatch.setenv("FAKE_PROVIDER_KEY", "sk-hermit-test-key")
    config = Config.load(EXAMPLE / "smoke.yaml", [
        f"data.tasks={here / 'tasks'}", f"data.train={here / 'splits' / 'smoke_train.txt'}",
        f"data.test={here / 'splits' / 'smoke_test.txt'}", f"trainer.output_dir={tmp_path / 'runs'}",
        f"trainer.tree_dir={tmp_path / 'trees'}", f"agent.params.rats_root={root}",
        f"agent.params.python={sys.executable}", "agent.params.gpus=0", f"agent.params.logs={tmp_path / 'logs'}",
        f"agent.params.scratch={tmp_path / 'scratch'}",
        f"agent.params.model={{base_url: '{provider.url}', model: m-1, api_key_env: FAKE_PROVIDER_KEY}}",
        "agent.params.price={input: 1.0, cached_input: 0.5, output: 2.0}",
        f"agent.params.env={{FAKE_RATS_PROBE: '1', FAKE_RATS_CLOSED_PORT: '{closed.getsockname()[1]}'}}"])
    try:
        Trainer(config, log=lambda *_: None).train()
        run = tmp_path / "runs" / "smoke-rats-libero"
        [step] = [json.loads(l) for l in (run / "steps.jsonl").read_text().splitlines()]
        assert step["status"] == "done" and "new: place_on_1" in step["evolver"]["summary"], step
        final = run / "checkout"
        assert [s["name"] for s in json.loads((final / "skills.json").read_text()) if not s["is_primitive"]] == \
            ["place_on_1"]
        assert json.loads((final / "state" / "iteration_001.json").read_text())["task_proposal"]["_playtime"] is True
        [probe] = (tmp_path / "scratch").glob("play-001-*/rats/probe-1.json")
        seen = json.loads(probe.read_text())
        assert (seen["git"], seen["outputs"], seen["authors_library"]) == ([], [], 0)      # hidden
        assert seen["held_out"] == [] and seen["original"] == ["a.bddl"]                  # play sees no test suite
        assert seen["primitives"] > 0 and not seen["reached_closed_port"] and not seen["wrote_rats_root"]
        assert not seen["library_frozen"]                                       # play updates its copy of L
        assert "FAKE_PROVIDER_KEY" not in seen["env"] and "sk-hermit-test-key" not in json.dumps(seen["env"])
        assert {seen["env"][k] for k in A.ROLE_MODELS} == {"m-1"}
        # every call went through the host's meter to the configured model, with the provider's key added there
        assert provider.requests and {r["body"]["model"] for r in provider.requests} == {"m-1"}
        assert {r["headers"]["Authorization"] for r in provider.requests} == {"Bearer sk-hermit-test-key"}
        assert {r["body"].get("reasoning_effort") for r in provider.requests} == {"medium"}
        assert provider.media and all(m == ["data:image/png"] for m in provider.media)    # no video by default
        calls = len(provider.requests)                                          # 10 + 5 tokens each, priced
        assert step["budget_after"]["tokens"]["rollout"] == 15 * calls
        assert step["rollout"]["cost_usd"] == pytest.approx(calls * (10 * 1.0 + 5 * 2.0) / 1e6)
        result = evaluate(config, "final", log=lambda *_: None)
        assert result["mean_score"] == 1.0
        [probe] = (tmp_path / "scratch").glob("smoke-test-*/rats/probe-1.json")
        seen = json.loads(probe.read_text())
        assert seen["held_out"] == ["b.bddl"] and seen["library_frozen"]       # it reads the suite, not writes L
        [trial] = (tmp_path / "logs").glob("smoke-test-*/rats/iteration_001.json")
        assert json.loads(trial.read_text())["library"] == ["place_on_1"]                 # the final library, frozen
        assert json.loads((final / "skills.json").read_text())[-1]["name"] == "place_on_1"
    finally:
        closed.close()


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_row_that_times_out_or_crashes_keeps_what_finished_and_says_why(tmp_path, provider, monkeypatch):
    """A row stopped at its timeout keeps the trials RATs finished (the runner writes them as they end); a row of
    which nothing ran is a failed run (`session_failed`: an error in the records, its cost and log kept), not a
    zero of the method's."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_HANG": "2"}, "timeout_s": 8}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 3}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.output["timed_out"] and out.output["error"] == "the row timed out after 8 s"
    assert (out.output["successes"], out.output["ran"], out.output["trials"]) == (1, 1, 3)
    assert "session_failed" not in out.extra and out.tokens == 15             # the finished trial's call counted
    assert JUDGE.score(row, out.output)["feedback"].startswith("1/3 trials in init states 0-2 (2 did not run)")
    (root / "scripts" / "run_rats.py").write_text("def main():\n    raise SystemExit(3)\n")
    out = A.RatsActor({**params, "env": {}}, tmp_path).run(row, None)
    assert out.output["ran"] == 0 and out.output["error"] == "run_rats.py exited with 3"
    assert out.extra["session_failed"].startswith("run_rats.py exited with 3 (see ")


def _mesa_software_egl() -> bool:
    """Whether this host's EGL lists Mesa's software device with Mesa the only vendor (the runner's lookup)."""
    if not Path(A.MESA_EGL_VENDOR).is_file():
        return False
    found = subprocess.run([sys.executable, "-c", "import runner; print(runner.software_egl_device())"],
                           cwd=str(A.RUNNER.parent), capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "__EGL_VENDOR_LIBRARY_FILENAMES": A.MESA_EGL_VENDOR})
    return found.returncode == 0 and found.stdout.strip().isdigit()


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
@pytest.mark.skipif(not _mesa_software_egl(), reason="needs Mesa's EGL with its software (llvmpipe) device")
def test_a_cpu_rendered_row_binds_no_gpu_and_renders_on_mesas_software_device(tmp_path, provider, monkeypatch):
    """With `render: cpu` the row needs no GPU and the sandbox binds none; inside it the runner points MuJoCo's EGL
    backend at Mesa's software device as the sandbox lists it."""
    bound = []
    monkeypatch.setattr(S, "gpu_args", lambda gpus: bound.append(list(gpus)) or [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "render": "cpu", "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_PROBE": "1"}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 1}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.output["ran"] == 1 and not out.output["error"] and out.extra["rats"]["gpu"] is None
    assert all(g == [] for g in bound)
    [probe] = (tmp_path / "scratch").glob("test-*/rats/probe-1.json")
    env = json.loads(probe.read_text())["env"]
    assert env["MUJOCO_EGL_DEVICE_ID"].isdigit() and env["CUDA_VISIBLE_DEVICES"] == ""
    assert env["__EGL_VENDOR_LIBRARY_FILENAMES"] == A.MESA_EGL_VENDOR
