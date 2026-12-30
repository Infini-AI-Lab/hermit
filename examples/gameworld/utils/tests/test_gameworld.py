"""GameWorld's example: the task rows (prepare.py, gameworld_fields.py), the game service's rules (registration,
SIGame's eight submissions, what a session is shown and what stays private, a link left in the workspace), the
actor's task functions and bin/submit over the service's HTTP routes, and the judge. No SIGame, no Docker, no model:
the engine is a stand-in whose games score what the program says (`# progress: 0.5`), and the catalog a two-game
stand-in of SIGame's `src/gpa/catalog/tasks.json` (its fields as SIGame c3437bdc has them). The launcher
test substitutes the service, HTTP client and final CLI process, and uses real task preparation.
SIGame training exercises the Trainer with a scripted developer. The integration test runs the installed
Claude Code CLI against a local Messages fixture and never uses a model provider."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the game service reads workspaces with O_NOFOLLOW")

UTILS = Path(__file__).resolve().parents[1]
CATALOG = [{"task_id": f"{g}_0{n}", "game_id": game, "game_url_suffix": "", "source_task_sha256": "0" * 64,
            "task": f"Reach level {n}.\n\nRules:\nYou are playing {game}.\n\nGame controls:\n- left\n- right"}
           for g, game in (("01", "01_2048"), ("02", "02_snake")) for n in range(1, 6)]


def _load(name: str, path: Path):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path.parent))


prepare = _load("gameworld_prepare", UTILS / "benchmark" / "prepare.py")
service_mod = _load("game_service", UTILS / "agent" / "game_service.py")
task_mod = _load("gameworld_task", UTILS / "actor" / "task.py")
judge = _load("gameworld_judge", UTILS / "benchmark" / "judge.py")
fields = _load("gameworld_fields", UTILS / "agent" / "gameworld_fields.py")


@pytest.fixture
def sigame(tmp_path):
    """A stand-in SIGame checkout: the task catalog and the game-policy skill."""
    root = tmp_path / "SIGame"
    (root / "src/gpa/catalog").mkdir(parents=True)
    (root / "src/gpa/catalog/tasks.json").write_text(json.dumps(CATALOG))
    skill = root / "src/gpa/skills/game-policy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: game-policy\n---\nWrite policy/policy.py.\n")
    (skill / "policy_example.py").write_text('def step(frame, state):\n    return "(wait())", state\n')
    return root


@pytest.fixture
def tasks(tmp_path, sigame, monkeypatch):
    monkeypatch.setattr(prepare, "HERE", tmp_path / "benchmark")
    prepare.main(["--sigame-root", str(sigame), "--preset", "smoke"])
    return tmp_path / "benchmark"


class Budget:
    """SIGame's ObservedUsage as far as the service uses it."""

    def __init__(self, limit, folder):
        self.limit, self.folder, self.reason, self.marks = limit, folder, None, 0

    def mark_submit(self):
        self.marks += 1
        return {"used": 0}

    def snapshot(self):
        return {"limit": self.limit, "used": 0, "remaining": self.limit, "stop_reason": self.reason}

    def close(self, reason):
        self.reason = self.reason or reason


class Engine:
    """SIGame's game runner, standing in: a game's progress is what the program's `# progress: <x>` line says."""

    def __init__(self):
        self.games = []

    def capabilities(self, task_id):
        return {"adapter": "stand-in", "keys": ["left", "right"]}

    def _play_files(self, out: Path):
        (out / "play" / "frames").mkdir(parents=True)
        (out / "play" / "frames" / "000000.png").write_bytes(b"png")
        (out / "play" / "frames.jsonl").write_text(json.dumps({"path": "frames/000000.png"}) + "\n")
        (out / "play" / "events.jsonl").write_text("{}\n")
        (out / "play" / "private_score").mkdir()
        (out / "play" / "private_score" / "samples.jsonl").write_text('{"progress": 1}\n')

    def initial(self, task_id, seed, out):
        out.mkdir(parents=True)
        self._play_files(out)
        (out / "result.json").write_text(json.dumps({"ticks": 1, "real_seconds": 0.2, "error": None,
                                                     "termination": "time_budget"}))

    def play(self, task_id, seed, policy, out):
        out.mkdir(parents=True)
        shutil.copytree(policy, out / "policy")
        self._play_files(out)
        text = (policy / "policy.py").read_text()
        progress = float(text.split("# progress:")[1].split()[0]) if "# progress:" in text else 0.0
        self.games.append((task_id, seed, progress))
        result = {"ticks": 300, "real_seconds": 60.0, "error": None, "termination": "time_budget",
                  "missed_ticks": 0, "host_score": {"progress": progress, "success": progress >= 1.0,
                                                    "classification": "valid_score"}}
        (out / "result.json").write_text(json.dumps(result))
        return result


def _session(tmp_path, task="01_05"):
    workspace = tmp_path / "sessions" / f"{task}-0123abcd" / "work"
    workspace.mkdir(parents=True)
    return workspace


@pytest.mark.skipif(not shutil.which("bash"), reason="the launcher uses Bash")
@pytest.mark.parametrize("mode,exit_code", [("eval", 0), ("eval", 7), ("smoke", 0), ("multi", 7)])
def test_launcher_keeps_task_paths_and_exit_status_if_edited_mid_run(tmp_path, sigame, mode, exit_code):
    """A live eval once wrote the score and then Bash parsed a different tail at the old offset."""
    launcher = tmp_path / "prompt_only" / "launch.sh"
    launcher.parent.mkdir()
    shutil.copyfile(UTILS.parent / "prompt_only" / "launch.sh", launcher)
    benchmark = tmp_path / "utils" / "benchmark"
    benchmark.mkdir(parents=True)
    shutil.copyfile(UTILS / "benchmark" / "prepare.py", benchmark / "prepare.py")

    def command(name, body):
        path = tmp_path / name
        path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        path.chmod(0o700)
        return str(path)

    # No network, user configuration or systemd in this test.
    command("systemd-run", 'while [[ "$1" == --* ]]; do shift; done; exec "$@"')
    command("curl", '[[ "$*" != */health ]] || cat "$HOME/health"')
    service = command("service", """\
while [[ "$1" != --tasks ]]; do shift; done
echo "$2" > "$HOME/service-tasks"
while [[ "$1" != --nonce ]]; do shift; done
echo "{\\"nonce\\": \\"$2\\", \\"proxy_port\\": 8141}" > "$HOME/health"
exec sleep 30""")
    cli = command("hermit-python", """\
if [[ "$1" != -m && "$1" != ../sigame/run.py ]]; then exec "$PYTHON" "$@"; fi
printf '%s\\n' "$@" > "$HOME/args"
# Simulate an editor changing the file after the CLI has started.
printf '%*s\\n)\\n' 20000 '' >> launch.sh
exit "$TEST_STATUS" """)
    env = dict(HOME=str(tmp_path), PATH=f"{tmp_path}:{os.environ['PATH']}", PYTHON=sys.executable,
               SIGAME_ROOT=str(sigame), SIGAME_PYTHON=service, HERMIT_PYTHON=cli, TEST_STATUS=str(exit_code),
               GAMEWORLD_CONFIG="smoke.yaml", GAMEWORLD_UPSTREAM_URL="http://127.0.0.1:1",
               GAMEWORLD_UPSTREAM_KEY="local-test", PYTHONPATH=str(UTILS.parents[2]))
    argv = ["eval", "--adapter", "none"]
    if mode != "eval":
        launcher = tmp_path / "sigame/launch.sh"
        launcher.parent.mkdir()
        shutil.copyfile(UTILS.parent / "sigame/launch.sh", launcher)
        argv = [] if mode == "smoke" else ["01_05", "02_05"]
    result = subprocess.run(["bash", str(launcher), *argv], env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == exit_code, result.stderr
    args = (tmp_path / "args").read_text().splitlines()
    service_tasks = Path((tmp_path / "service-tasks").read_text().strip())
    if mode != "eval":
        assert args[0] == "../sigame/run.py"
        assert args[3:] == (argv or ["01_05"])
        assert service_tasks == Path(args[1]) / "benchmark/tasks"
        toml = (service_tasks / "01_05/task.toml").read_text()
        seeds = "1001" if mode == "smoke" else "1001,1002,1003"
        assert f'GAMEWORLD_TEST_SEEDS = "{seeds}"' in toml
        assert not (benchmark / "splits").exists()
        return
    assert args[:5] == ["-m", "hermit.cli", "eval", "--config", "smoke.yaml"]
    assert args[-2:] == ["--adapter", "none"]
    tasks_dir = tmp_path / "runs/tasks"
    assert tasks_dir == service_tasks
    assert f"data.tasks={tasks_dir}" in args
    assert (tasks_dir / "01_05/task.toml").is_file() and not (benchmark / "tasks").exists()
    assert (benchmark / "splits/smoke.txt").read_text().strip() == "01_05"


@pytest.fixture
def stream_session(tmp_path, service, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), service_mod.handler(service))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GAMEWORLD_SERVICE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("GAMEWORLD_STATE", str(service.state))
    monkeypatch.setenv("GAMEWORLD_PROXY_TOKEN", "local-test")
    monkeypatch.setenv("GAMEWORLD_BASE_URL", "http://127.0.0.1:18984/v1")
    monkeypatch.setenv("SIGAME_TASK", "01_05")
    monkeypatch.setenv("SIGAME_WORK", str(tmp_path / "sessions/01_05-01234567/work"))
    try:
        yield _load("gameworld_stream", UTILS.parent / "sigame/stream.py")
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not shutil.which("bwrap"), reason="requires the real learner sandbox")
def test_eight_games_resume_one_session_and_replay_the_last_submission(tmp_path, tasks, service, stream_session, monkeypatch):
    from hermit.agent.base.cli import Claude
    from hermit.config import Config
    from hermit.trainer.trainer import Trainer

    cfg = Config.load(UTILS.parent / "sigame/run.yaml", [
        f"data.tasks={tasks / 'tasks'}", f"data.train={tasks / 'splits/smoke.txt'}",
        f"trainer.output_dir={tmp_path / 'runs'}", f"trainer.tree_dir={tmp_path / 'tree'}"])
    trainer = Trainer(cfg)
    calls = []

    class Developer(Claude):
        def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
            i = len(calls)
            assert session == ("same-session" if i else None)
            assert not tools_url and "host_score" not in prompt
            previous = f"test -f evidence/round-{i:02d}/feedback.json; test -f notes/script" if i else "true"
            cmd = (f"set -e; {previous}; test ! -e /w/material; test ! -e /w/history; "
                   "test -f INITIAL.json; test -f evidence/initial/frames/000000.png; "
                   "test ! -e evidence/initial/private_score; test -z \"$GAMEWORLD_SERVICE_URL\"; "
                   f"touch notes/script; echo '# progress: {1 - i / 10:.1f}' > policy/policy.py")
            calls.append(session)
            event = json.dumps({"type": "result", "subtype": "success", "result": "SUBMIT",
                                "session_id": "same-session", "is_error": False})
            return ["/bin/sh", "-c", f"{cmd}; echo '{event}'"]

    monkeypatch.setattr(sys.modules[type(trainer.evolver).__module__], "make", lambda _, settings: Developer(settings))
    summary = trainer.train()
    records = [json.loads(line) for line in (trainer.run_dir / "steps.jsonl").read_text().splitlines()]
    assert len(calls) == 8, [r["evolver"] for r in records]
    assert summary["steps"] == 8 and len(service.engine.games) == 8
    assert service.current_budget().marks == 8
    assert [r["rollout"]["mean_score"] for r in records[1:]] == [1, .9, .8, .7, .6, .5, .4, .3]
    assert records[-1]["commit"] == records[-1]["parent"]
    assert not any(r["repaired"] for r in records)
    driver = _load("sigame_driver", UTILS.parent / "sigame/run.py")

    def play(task, seed, policy, out):
        assert seed == 1001 and "progress: 0.3" in (policy / "policy.py").read_text()
        return {"host_score": {"progress": .2, "success": False, "classification": "valid_score"}}

    monkeypatch.setitem(driver.replay.__globals__, "_play", play)
    report = driver.report(trainer.run_dir, _task(tasks / "tasks").row(), stream_session.Stream(), 50)
    assert report["best"] == 1 and report["last_progress"] == .3 and report["frozen_progress"] == .2
    assert report["attempts"][-1]["commit"] == records[-1]["parent"]
    totals = driver.aggregate([report, {"status": "incomplete"}])
    assert totals["mean_valid"] == 1 and totals["mean_fixed"] == .5


def test_a_retry_reuses_its_receipt_and_an_ambiguous_handoff_stops(tmp_path, service, stream_session):
    stream = stream_session.Stream()
    stream.open()
    runner = stream_session.SIGameRunner()
    task = {"id": stream.task}
    adapter = tmp_path / "adapter"
    _write_policy(stream.public, .5)
    stream.handoff(1, stream.public / "policy", adapter)
    _write_policy(adapter, .6)
    with pytest.raises(ValueError, match="differs"):
        runner.run(task, adapter)
    _write_policy(adapter, .5)
    first = runner.run(task, adapter)
    assert runner.run(task, adapter).output == first.output
    assert len(service.engine.games) == 1
    (stream.public / "policy/policy.py").unlink()
    stream.handoff(2, stream.public / "policy", adapter)
    invalid = runner.run(task, adapter)
    assert not stream_session.score(task, invalid)["valid"]
    assert stream.status(2)["remaining_rounds"] == 6
    stream.handoff(3, stream.public / "policy", adapter)
    (stream.root / "started-3").touch()
    with pytest.raises(FileExistsError):
        runner.run(task, adapter)
    assert len(stream.rounds()) == 2


@pytest.mark.integration
@pytest.mark.skipif(not shutil.which("claude") or not shutil.which("bwrap"), reason="requires Claude Code and bwrap")
def test_claude_resumes_between_games_and_starts_a_new_session_per_task(tmp_path, tasks, service, stream_session, monkeypatch):
    """Real Claude Code, a local Messages endpoint and a stand-in game. Never contact a model provider."""
    from http.server import BaseHTTPRequestHandler
    driver = _load("sigame_driver", UTILS.parent / "sigame/run.py")

    requests = []

    class Messages(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            requests.append(body)
            reply = "FINISH" if service.current_budget().marks else "SUBMIT"
            ctype, data = service_mod._session_over(body, reply)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    monkeypatch.setattr(service_mod, "SESSION_OVER", "{reason}")
    with ThreadingHTTPServer(("127.0.0.1", 0), Messages) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("GAMEWORLD_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
        monkeypatch.setattr(driver, "replay", lambda task, output: {"frozen_progress": .5})
        try:
            driver.main(tmp_path, "qwen3.8-max", ["01_05", "02_05"])
        finally:
            server.shutdown()
    trials = json.loads((tmp_path / "results.json").read_text())["trials"]
    assert [g[0] for g in service.engine.games] == ["01_05", "02_05"]
    sessions = set()
    for trial in trials:
        records = [json.loads(line) for line in (tmp_path / trial["run"] / "steps.jsonl").read_text().splitlines()]
        assert records[0]["session"] and records[0]["session"] == records[1]["session"]
        assert trial["stop"] == "developer_finished"
        sessions.add(records[0]["session"])
    assert len(sessions) == 2
    assert any(b"round-01" in req and any(m["role"] == "assistant" and "SUBMIT" in str(m["content"])
                                          for m in json.loads(req)["messages"]) for req in requests)
    assert not any(b"host_score" in req or b"/w/material" in req for req in requests)


@pytest.fixture
def service(tmp_path, tasks, sigame):
    return service_mod.Service(Engine(), fields.read_rows(tasks / "tasks"), [tmp_path / "sessions"],
                               tmp_path / "state", sigame_root=sigame, budget_factory=Budget)


def _write_policy(workspace: Path, progress: float):
    (workspace / "policy").mkdir(exist_ok=True)
    (workspace / "policy" / "policy.py").write_text(f"# progress: {progress}\ndef step(frame, state):\n"
                                                    "    return '(wait())', state\n")


def test_prepare_writes_the_catalog_with_held_out_seeds_and_game_splits(tasks):
    rows = fields.read_rows(tasks / "tasks")
    assert sorted(rows) == sorted(r["task_id"] for r in CATALOG)
    row = rows["01_05"]
    assert row["benchmark"] == "gameworld" and row["game_id"] == "01_2048"
    assert row["task"] == CATALOG[4]["task"]                 # the actor is told SIGame's text, the objective's
    assert row["dev_seed"] == 42                             # threshold stays in SIGame
    assert row["submissions"] == 8 and row["output_tokens"] == 262144
    assert "network_mode" in (tasks / "tasks" / "01_05" / "task.toml").read_text()
    split = lambda name: (tasks / "splits" / f"{name}.txt").read_text().split()
    assert split("smoke") == ["01_05"] and split("smoke-train") == ["01_01"]
    assert split("objective05") == ["01_05", "02_05"]
    assert split("train") == ["01_05"] and split("test") == ["02_05"]     # by game: never a game on both sides
    assert split("game-02_snake") == [f"02_0{n}" for n in range(1, 6)]


def test_prepare_writes_tasks_to_the_given_directory(tmp_path, sigame, monkeypatch):
    monkeypatch.setattr(prepare, "HERE", tmp_path / "benchmark")
    dest = tmp_path / "out" / "tasks"
    prepare.main(["--sigame-root", str(sigame), "--preset", "full", "--tasks-dir", str(dest)])
    assert not (tmp_path / "benchmark" / "tasks").exists()
    toml = (dest / "01_05" / "task.toml").read_text()
    assert "1001,1002,1003" in toml and "timeout_sec = 2700" in toml
    prepare.main(["--sigame-root", str(sigame), "--preset", "smoke", "--tasks-dir", str(dest)])
    assert "1002" not in (dest / "01_05/task.toml").read_text()
    assert (prepare.HERE / "splits/smoke.txt").read_text().strip() == "01_05"


def test_prepare_preserves_unrelated_files_and_refuses_links(tmp_path, tasks, sigame):
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    sentinel = unrelated / "notes"
    sentinel.write_text("keep")
    for dest in (unrelated, tasks / "tasks"):
        if dest == tasks / "tasks":
            target = dest / "01_05/instruction.md"
            target.unlink()
            target.symlink_to(sentinel)
        with pytest.raises(SystemExit, match="unexpected entry"):
            prepare.main(["--sigame-root", str(sigame), "--tasks-dir", str(dest)])
        assert sentinel.read_text() == "keep"


def test_the_sandbox_is_shown_the_actor_not_the_host_service():
    for name in ("run.yaml", "smoke.yaml"):
        text = (UTILS.parent / "prompt_only" / name).read_text()
        assert "../utils/actor" in text
        assert "- ../utils/agent" not in text


def test_prepare_refuses_the_development_seed_as_a_test_seed(tmp_path, sigame, monkeypatch):
    monkeypatch.setattr(prepare, "HERE", tmp_path / "benchmark")
    with pytest.raises(SystemExit):
        prepare.main(["--sigame-root", str(sigame), "--test-seeds", "42,1001"])


def _task(tasks: Path):
    """Task 01_05 as a run loads it (data.tasks, data.view)."""
    from hermit.task import Benchmark
    return Benchmark.load(tasks, view=fields.gameworld_task).tasks["01_05"]


def test_only_the_judge_is_given_the_test_seeds(tasks):
    task = _task(tasks / "tasks")
    assert set(task.given()) == {"id", "benchmark", "task_id", "game_id", "task", "dev_seed", "submissions",
                                 "output_tokens"}
    assert "1001" not in json.dumps(task.given())
    assert "1001" not in json.dumps(fields.read_rows(tasks / "tasks"))    # nor is the game service
    assert judge._test_seeds(task.row()) == [1001]


def test_a_task_declares_the_memory_and_time_its_session_needs(tasks):
    needs = _task(tasks / "tasks").private["needs"]
    assert needs["memory_mb"] == 1536 and needs["agent_timeout_sec"] == 18600


def test_the_judge_refuses_a_task_without_test_seeds():
    # Tasks an older prepare.py wrote: an error, never the development score in the frozen one's place.
    with pytest.raises(RuntimeError, match="prepare.py"):
        judge.score({"id": "01_05"}, SimpleNamespace(extra={}))


def test_registration_keeps_policy_rules_and_defers_submission_to_local_tools(tmp_path, sigame, service):
    skill = sigame / service_mod.SKILL
    original = ("---\nname: game-policy\n---\nWrite policy/policy.py.\n"
                "You may use numpy, OpenCV and the documented nongenerative vision SDK at development and runtime:\n"
                "    tools.vision(frame, 'ocr')\nOnly submit runs games. Do not use Bash to launch a game.\n"
                "Use assets/ for templates.\nEvery submit is a fresh game.\n")
    (skill / "SKILL.md").write_text(original)
    (skill / "vision_reference.md").write_text("Optional RPC")
    work = _session(tmp_path)
    assert service.register({"workspace": str(work), "task": "01_05"})["ok"]
    installed = work / ".claude/skills/game-policy"
    text = (installed / "SKILL.md").read_text()
    assert text.startswith("---\nname: game-policy\n---") and "Every submit is a fresh game." in text
    assert "TOOLS.md" in text and "services are disabled" in text and "Use assets/" in text
    assert "tools.vision" not in text and "Do not use Bash" not in text
    assert not (installed / "vision_reference.md").exists()
    assert (skill / "SKILL.md").read_text() == original


def test_registration_furnishes_the_workspace_and_the_initial_capture(tmp_path, service):
    workspace = _session(tmp_path)
    assert service.register({"workspace": str(workspace), "task": "01_05"}) == {"ok": True}
    assert (workspace / "TASK.md").read_text().startswith("Reach level 5.")
    assert "Allowed controls" in (workspace / "TASK.md").read_text()
    assert "bin/submit" in (workspace / "TOOLS.md").read_text()
    assert (workspace / ".claude/skills/game-policy/SKILL.md").is_file()
    assert "(wait())" in (workspace / "policy/policy.py").read_text()
    assert (workspace / "evidence/initial/frames/000000.png").is_file()
    initial = json.loads((workspace / "INITIAL.json").read_text())
    assert initial["success_available"] is False and initial["remaining_rounds"] == 8
    assert not (workspace / "evidence/initial/private_score").exists()


def test_registration_refuses_a_workspace_of_another_task_or_place(tmp_path, service):
    assert not service.register({"workspace": str(_session(tmp_path, "01_01")), "task": "01_05"})["ok"]
    elsewhere = tmp_path / "elsewhere" / "01_05-0123abcd" / "work"
    elsewhere.mkdir(parents=True)
    assert not service.register({"workspace": str(elsewhere), "task": "01_05"})["ok"]
    assert not service.register({"workspace": str(_session(tmp_path)), "task": "99_05"})["ok"]


def test_registration_takes_the_workspace_hermits_sandbox_gives(tmp_path, service):
    # In the sandbox a call's workspace is <logs>/<role>/<task>-<id>/workspaces/<task>-<id>/work (hermit/isolate.py).
    workspace = tmp_path / "sessions" / "eval" / "01_05-67da7c80" / "workspaces" / "01_05-69b2c08b" / "work"
    workspace.mkdir(parents=True)
    assert service.register({"workspace": str(workspace), "task": "01_05"}) == {"ok": True}
    assert (workspace / "TASK.md").is_file()


def test_a_submission_plays_the_development_seed_and_shows_no_score(tmp_path, service):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    _write_policy(workspace, 0.75)
    reply = service.submit({"workspace": str(workspace)})
    assert reply["ok"]
    feedback = reply["result"]
    assert service.engine.games == [("01_05", 42, 0.75)]
    assert feedback["success"] is None and feedback["success_available"] is False
    assert "host_score" not in json.dumps(feedback) and "0.75" not in json.dumps(feedback)
    assert feedback["remaining_rounds"] == 7 and feedback["policy_directory"] == "versions/round-01/policy"
    assert (workspace / "evidence/round-01/feedback.json").is_file()
    assert (workspace / "versions/round-01/policy/policy.py").is_file()
    assert not (workspace / "evidence/round-01/private_score").exists()
    ledger = json.loads((tmp_path / "state/ledger.json").read_text())
    assert ledger[str(workspace.resolve())]["rounds"][0]["progress"] == 0.75     # private, on the host


def test_eight_submissions_then_closed_and_the_budget_stops(tmp_path, service):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    _write_policy(workspace, 0.1)
    for _ in range(8):
        assert service.submit({"workspace": str(workspace)})["result"]["error"] is None
    refused = service.submit({"workspace": str(workspace)})["result"]
    assert refused["error"] == "submission_busy_or_closed" and refused["remaining_rounds"] == 0
    assert len(service.engine.games) == 8
    assert service.budgets[str(workspace.resolve())].reason == "submission_limit"


def test_a_link_in_policy_is_refused_and_counts_as_a_round(tmp_path, service):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    secret = tmp_path / "secret.py"
    secret.write_text("# progress: 1.0\n")
    shutil.rmtree(workspace / "policy")
    (workspace / "policy").mkdir()
    (workspace / "policy" / "policy.py").symlink_to(secret)
    feedback = service.submit({"workspace": str(workspace)})["result"]
    assert feedback["termination"] == "submission_setup_error" and "symlink" in feedback["error"]
    assert service.engine.games == [] and feedback["remaining_rounds"] == 7


def test_a_link_where_evidence_goes_is_replaced_not_followed(tmp_path, service):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.rmtree(workspace / "evidence")
    (workspace / "evidence").symlink_to(outside)
    _write_policy(workspace, 0.2)
    assert service.submit({"workspace": str(workspace)})["ok"]
    assert list(outside.iterdir()) == []
    assert (workspace / "evidence/round-01/feedback.json").is_file()
    assert not (workspace / "evidence").is_symlink()


def test_a_retry_gets_its_files_and_rounds_back(tmp_path, service):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    _write_policy(workspace, 0.3)
    (workspace / "policy/assets/move.txt").write_text("left")
    service.submit({"workspace": str(workspace)})
    shutil.rmtree(workspace)                         # hermit empties the workspace before a retry
    workspace.mkdir()
    assert service.register({"workspace": str(workspace), "task": "01_05"})["ok"]
    assert (workspace / "evidence/round-01/feedback.json").is_file() and (workspace / "TASK.md").is_file()
    assert "# progress: 0.3" in (workspace / "policy/policy.py").read_text()
    assert (workspace / "policy/assets/move.txt").read_text() == "left"
    assert service.status({"workspace": str(workspace)})["result"]["remaining_rounds"] == 7
    assert len(service.engine.games) == 1


def test_the_next_session_ends_the_one_before(tmp_path, service):
    first, second = _session(tmp_path, "01_05"), _session(tmp_path, "01_01")
    service.register({"workspace": str(first), "task": "01_05"})
    service.register({"workspace": str(second), "task": "01_01"})
    assert service.budgets[str(first.resolve())].reason == "superseded_by_the_next_session"
    _write_policy(first, 0.5)
    assert not service.submit({"workspace": str(first)})["ok"]


def test_the_actor_reaches_the_service_through_bin_submit(tmp_path, service, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), service_mod.handler(service))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("GAMEWORLD_SERVICE_URL", f"http://127.0.0.1:{server.server_port}")
        workspace = _session(tmp_path)
        row = fields.read_rows(tmp_path / "benchmark" / "tasks")["01_05"]
        task_mod.prepare(row, workspace, {}, tmp_path)
        assert (workspace / "docs/interface.md").is_file() and os.access(workspace / "bin/submit", os.X_OK)
        _write_policy(workspace, 0.4)
        done = subprocess.run([str(workspace / "bin/submit")], capture_output=True, text=True, cwd=workspace)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout)["remaining_rounds"] == 7
        status = subprocess.run([str(workspace / "bin/status")], capture_output=True, text=True, cwd=workspace)
        assert json.loads(status.stdout)["submitted_rounds"] == 1
        prompt = task_mod.prompt(row, {}, tmp_path)
        assert "at most 8 submits" in prompt and "262144 tokens" in prompt
        facts = task_mod.collect(row, workspace, tmp_path / "log", {})
        assert facts["workspace"] == str(workspace.resolve()) and "progress: 0.4" in facts["program"]
    finally:
        server.shutdown()


def _judged(tmp_path, service, monkeypatch, progresses, held_out):
    workspace = _session(tmp_path)
    service.register({"workspace": str(workspace), "task": "01_05"})
    for p in progresses:
        _write_policy(workspace, p)
        service.submit({"workspace": str(workspace)})
    played = []

    def play(task, seed, policy, out):
        played.append((seed, (policy / "policy.py").read_text().split()[2]))
        return {"host_score": {"progress": held_out, "success": held_out >= 1, "classification": "valid_score"}}
    monkeypatch.setattr(judge, "_play", play)
    monkeypatch.setenv("GAMEWORLD_STATE", str(tmp_path / "state"))
    row = _task(tmp_path / "benchmark" / "tasks").row()         # what a judge is called with
    output = SimpleNamespace(extra={"task": {"workspace": str(workspace.resolve())}})
    return judge.score(row, output), played


def test_the_judge_scores_the_last_submission_frozen_on_unseen_seeds(tmp_path, service, monkeypatch):
    result, played = _judged(tmp_path, service, monkeypatch, [0.9, 0.2], held_out=0.5)
    assert played == [(1001, "0.2")]                 # the last submitted program, on the test seed
    assert result["score"] == 0.5 and result["scored"] == "frozen"
    assert result["development_progress"] == 0.9     # SIGame's metric: the best submission
    assert result["submissions"] == 2
    assert "1001" not in json.dumps(result)          # a learner reads the verdict


def test_replay_preserves_an_interrupted_attempt_and_reuses_the_result(tmp_path, monkeypatch):
    out = tmp_path / "seed-1001"
    out.mkdir()
    (out / "trace").write_text("interrupted")
    monkeypatch.setenv("SIGAME_PYTHON", sys.executable)
    monkeypatch.setenv("SIGAME_ROOT", str(tmp_path))
    task = {"id": "01_05", "task_id": "01_05"}
    args = ["play", "--sigame-root", str(tmp_path), "--task", task["id"], "--seed", "1001",
            "--policy", str(tmp_path / "policy"), "--out", str(out)]
    refused = subprocess.run([sys.executable, str(judge.ENGINE), *args], capture_output=True, text=True)
    assert refused.returncode == 2 and "--out must be a new directory" in refused.stderr

    def play(cmd, **kwargs):
        assert cmd[2:] == args
        out.mkdir()
        (out / "result.json").write_text('{"ticks": 300}')

    monkeypatch.setattr(judge.subprocess, "run", play)
    for _ in range(2):
        assert judge._play(task, 1001, tmp_path / "policy", out) == {"ticks": 300}
    assert [p.read_text() for p in tmp_path.glob("partial-*/seed-1001/trace")] == ["interrupted"]


def test_the_judge_can_score_the_development_metric(tmp_path, service, monkeypatch):
    monkeypatch.setenv("GAMEWORLD_SCORE", "development")
    result, _ = _judged(tmp_path, service, monkeypatch, [0.9, 0.2], held_out=0.5)
    assert result["score"] == 0.9 and result["scored"] == "development"


def test_a_session_that_submitted_nothing_scores_zero(tmp_path, service, monkeypatch):
    result, played = _judged(tmp_path, service, monkeypatch, [], held_out=1.0)
    assert result["score"] == 0.0 and played == []


class _BudgetProxy:
    """A stand-in for SIGame's budget proxy: a streamed reply while the budget is open, its 402 once it is closed."""
    def __init__(self):
        from http.server import BaseHTTPRequestHandler
        owner = self
        self.closed, self.seen = None, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                owner.seen.append((self.path, self.headers.get("X-Api-Key"), body))
                if owner.closed:
                    error = {"type": "budget_exhausted", "message": owner.closed} if owner.closed != "other" \
                        else {"type": "invalid_request_error", "message": "no"}
                    data, status, ctype = json.dumps({"type": "error", "error": error}).encode(), 402, "application/json"
                else:
                    data, status, ctype = b"event: message_stop\ndata: {}\n\n", 200, "text/event-stream"
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def _ask(port: int, body: dict, path: str = "/v1/messages"):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, body=json.dumps(body), headers={"X-Api-Key": "run-token",
                                                                "Content-Type": "application/json"})
    response = conn.getresponse()
    return response.status, response.getheader("Content-Type"), response.read()


def test_a_closed_budget_ends_the_session_as_a_finished_turn(tmp_path):
    budget = _BudgetProxy()
    front = service_mod.session_end_proxy(budget.server.server_port, tmp_path / "ends.jsonl")
    port = front.server_port
    try:
        status, ctype, data = _ask(port, {"model": "m", "stream": True, "max_tokens": 10})
        assert (status, ctype, data) == (200, "text/event-stream", b"event: message_stop\ndata: {}\n\n")
        assert budget.seen[0][1] == "run-token"                  # the run's token reaches the proxy, which checks it

        budget.closed = "submission_limit"
        status, ctype, data = _ask(port, {"model": "m", "stream": True})
        events = [json.loads(line[6:]) for line in data.decode().splitlines() if line.startswith("data: ")]
        assert status == 200 and ctype == "text/event-stream"
        assert [e["type"] for e in events] == ["message_start", "content_block_start", "content_block_delta",
                                               "content_block_stop", "message_delta", "message_stop"]
        assert events[4]["delta"]["stop_reason"] == "end_turn" and events[4]["usage"]["output_tokens"] == 0
        assert "submission_limit" in events[2]["delta"]["text"]

        status, _, data = _ask(port, {"model": "m"})               # a request that does not stream
        reply = json.loads(data)
        assert status == 200 and reply["stop_reason"] == "end_turn" and reply["usage"]["output_tokens"] == 0
        status, _, data = _ask(port, {"model": "m"}, "/v1/messages/count_tokens")
        assert status == 200 and json.loads(data) == {"input_tokens": 0}

        budget.closed = "output_token_budget"                      # the session's tokens spent: the protocol's too
        status, _, data = _ask(port, {"model": "m"})
        assert status == 200 and "output_token_budget" in json.loads(data)["content"][0]["text"]

        budget.closed = "global_model_output_budget_exhausted"     # the host's pool: a failed session, not a result
        status, _, data = _ask(port, {"model": "m"})
        assert status == 402 and json.loads(data)["error"]["message"] == "global_model_output_budget_exhausted"
        budget.closed = "other"                                    # any other refusal is passed as it is
        status, _, data = _ask(port, {"model": "m"})
        assert status == 402 and json.loads(data)["error"]["type"] == "invalid_request_error"
        ends = [json.loads(line) for line in (tmp_path / "ends.jsonl").read_text().splitlines()]
        assert [e["finished"] for e in ends] == ["submission_limit"] * 3 + ["output_token_budget", None, None]
    finally:
        front.shutdown()
        budget.server.shutdown()


def test_no_session_starts_on_a_spent_model_pool(tmp_path, service):
    service.engine.model_tokens_left = lambda: 1000                # SIGame's services' pool, nearly spent
    answer = service.register({"workspace": str(_session(tmp_path)), "task": "01_05"})
    assert not answer["ok"] and "output tokens left" in answer["error"] and "services up" in answer["error"]
    assert service.ledger.data == {}
