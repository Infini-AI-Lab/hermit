"""Exercise hermit eval with synthetic tasks and stand-in CLI streams based on tests/core/test_cli_agent.py
and tests/fixtures/claude_streams/reply.jsonl. Only the executables and credentials are fake."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from examples.math_grading.benchmark import prepare
from hermit.agent.model.usage import Usage
from hermit.cli import main
from hermit.config import Config

EXAMPLES = Path(__file__).resolve().parents[3]
BENCHMARKS = [name for name in ("math500", "livemathbench") if (EXAMPLES / name).is_dir()]

CLI = r'''
import json, os, sys
from pathlib import Path
args = sys.argv
if "--version" in args:
    print("2.1.318")
    sys.exit()
codex = Path(args[0]).name == "codex"
assert args[args.index("-m" if codex else "--model") + 1] == "chosen"
assert not Path(PRIVATE).exists()
assert not os.environ.get("ANTHROPIC_API_KEY")
if codex:
    assert (Path(os.environ["CODEX_HOME"]) / "auth.json").is_file()
else:
    assert os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
grading = "shell_tool" in args if codex else "--restricted" in args
if grading:
    assert not list(Path.cwd().iterdir())
    assert "private-marker" in sys.stdin.read()
    assert "read-only" in args if codex else args[args.index("--tools") + 1] == ""
    text = VERDICT
else:
    assert "private-marker" not in str(args)
    text = r"\boxed{submission}"
usage = dict(input_tokens=20, output_tokens=5)
if codex:
    print(json.dumps(dict(type="thread.started", thread_id="test")))
    print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", text=text))))
    print(json.dumps(dict(type="turn.completed", usage=usage)))
    Path(args[args.index("-o") + 1]).write_text(text)
else:
    print(json.dumps(dict(type="system", subtype="init", tools=[], apiKeySource="none")))
    print(json.dumps(dict(type="assistant", message=dict(content=[dict(type="text", text=text)], usage=usage))))
    print(json.dumps(dict(type="result", subtype="success", result=text, num_turns=1,
                          stop_reason="end_turn", usage=usage, modelUsage={"chosen": usage})))
'''


@pytest.mark.parametrize("benchmark", BENCHMARKS)
@pytest.mark.parametrize("profile", ["codex", "claude"])
def test_eval_grades_on_the_selected_subscription_in_a_separate_sandbox(tmp_path, monkeypatch, benchmark, profile):
    if not shutil.which("bwrap") or subprocess.run(
        ["bwrap", "--unshare-user", "--unshare-net", "--unshare-pid", "--ro-bind", "/", "/", "--proc", "/proc", "true"],
        capture_output=True
    ).returncode:
        pytest.skip("needs bubblewrap with user and network namespaces")
    folder = EXAMPLES / benchmark
    monkeypatch.syspath_prepend(str(EXAMPLES))
    monkeypatch.delenv(benchmark.upper() + "_JUDGE", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "synthetic-subscription")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("HERMIT_HOMES", str(tmp_path / "homes"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "last_refresh": "2020-01-01T00:00:00Z"}))
    exe = tmp_path / "stand" / profile
    exe.parent.mkdir()
    script = CLI.replace("PRIVATE", repr(str(tmp_path / ".private"))).replace(
        "VERDICT", repr("GRADE: C" if benchmark == "math500" else r"\boxed{yes}"))
    exe.write_text(f"#!{sys.executable}\n" + script)
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")
    assert shutil.which(profile) == str(exe)
    shutil.copy(folder / "utils/benchmark/judge.py", tmp_path)
    (tmp_path / "splits").mkdir()
    splits = {"test": ["trial"], "train": ["other"]}
    for part, ids in splits.items():
        (tmp_path / f"splits/{part}.txt").write_text(ids[0] + "\n")
    rows = [dict(id=k, problem="synthetic", question="synthetic", question_type="test", answer="private-marker")
            for k in ("trial", "other")]
    prepare(tmp_path, rows, splits, prompt=str, metadata=lambda _: {}, question=benchmark != "math500")
    assert main(["eval", "--config", str(folder / f"baseline/{profile}.yaml"), "--adapter", "none",
                 f"data.tasks={tmp_path}/tasks", f"data.test={tmp_path}/splits/test.txt",
                 f"data.train={tmp_path}/splits/train.txt", f"judge.path={tmp_path}/judge.py",
                 f"trainer.output_dir={tmp_path}/runs", "trainer.run_name=demo", "eval.repeats=1",
                 f"agent.params.logs={tmp_path}/logs", f"agent.{profile}.plan_dir={tmp_path}/plan",
                 f"agent.{profile}.login_root={tmp_path}/shared", "agent.model.name=chosen"]) == 0
    out = tmp_path / "runs/demo/eval/none"
    row = json.loads((out / "results.jsonl").read_text())
    assert row["status"] == "ok", row["error"]
    assert row["judge"]["score"] == 1
    extra = row["judge"]["extra"]
    assert extra["judge_effort"] == "medium"
    assert (extra["judge_protocol"], extra["judge_model"], extra["judge_tokens"]) == (profile, "chosen", 25)
    assert "private-marker" not in str(row) and "synthetic-subscription" not in str(row)
    for role in ("eval", "math-judge"):
        record = json.loads(next((out / "sandbox").glob(f"{role}-*.json")).read_text())
        assert record["enforced"] and record["probe"]["passed"]
    assert not list((tmp_path / "homes").iterdir())
    assert not any("private-marker" in f.read_text(errors="replace") for f in out.rglob("*") if f.is_file())


def test_a_codex_judge_is_offered_no_subagents(monkeypatch):
    """With `--disable multi_agent` a scripted GPT-5.6-Luna (the baseline's judge) still spawned a sub-agent on Codex
    0.164.0 and 0.177.3, and a judge session that used a tool gives no verdict."""
    from examples.math_grading import model_judge

    monkeypatch.delenv("MATH500_JUDGE", raising=False)
    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    spec, _ = model_judge.bind(dict, "MATH500_JUDGE", config, None).keywords["model"]
    args = spec["args"]
    assert args[args.index("agents.enabled=false") - 1] == "-c" and "multi_agent" not in args


def test_missing_subscription_never_selects_a_paid_backend(monkeypatch):
    from examples.math_grading import model_judge
    from hermit.agent.base.interface import LoginFailed
    from hermit.isolate import SandboxedAgent

    config = Config.load(EXAMPLES / "math500/baseline/claude.yaml")
    monkeypatch.delenv("MATH500_JUDGE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("PATH", "")
    with pytest.raises(LoginFailed):
        model_judge.bind(dict, "MATH500_JUDGE", config, object.__new__(SandboxedAgent))
    config.data["agent"]["params"].pop("login")
    with pytest.raises(ValueError, match="subscription"):
        model_judge.bind(dict, "MATH500_JUDGE", config, None)


def test_subscription_rejects_incomplete_replies_and_discards_each_sessions_files(monkeypatch, tmp_path):
    from examples.math_grading import model_judge
    from hermit.agent.base.cli import Codex
    from hermit.agent.base.endpoint import cli_model
    from hermit.agent.base.interface import LoginFailed, Result
    from hermit.agent.base.trajectory import Step
    from hermit.sandbox import Sandbox

    monkeypatch.setenv("no_proxy", "127.0.0.1")
    seen = []
    spec = dict(cli="codex", model="chosen", login="chatgpt", web_search=False, strict_reply=True)

    def run(self, prompt, *, environment):
        seen.append((environment.workspace, self.settings["log"]))
        self.settings["log"].write_text("private-marker")
        return Result(reply="private-marker\nGRADE: C", extra={"served": True}, **failure)

    monkeypatch.setattr(Codex, "run", run)
    model = cli_model(spec, sandbox=Sandbox(enabled=False))
    try:
        for failure in (dict(finish_reason="length"), dict(trajectory=[Step("command")]),
                        dict(tool_calls=[{"name": "private-marker"}]), dict(timed_out=True), dict(exit_code=1)):
            with pytest.raises(RuntimeError, match="Math judge") as error:
                model_judge.ask((spec, model), "test")
            assert "private-marker" not in str(error.value)
        assert len(set(seen)) == len(seen) == 5
        assert all(not p.exists() for pair in seen for p in pair)

        def lost(self, *args, **kwargs):
            raw = json.dumps({"type": "turn.failed",
                              "error": {"message": "unexpected status 401 Unauthorized private-marker"}})
            stream = tmp_path / "failed"
            stream.write_text(raw)
            return Result(reply="", extra=self.outcome(raw, stream, None))

        monkeypatch.setattr(Codex, "run", lost)
        with pytest.raises(LoginFailed) as error:
            model_judge.ask((spec, model), "test")
        assert "private-marker" not in str(error.value)
    finally:
        model.close()


@pytest.mark.parametrize("ref", ["unknown/private-marker", "anthropic/messages-only", "openai/missing-key",
                                 "vllm/local-proxied"])
def test_invalid_or_proxied_overrides_fail_before_solving(monkeypatch, ref):
    from examples.math_grading import model_judge

    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    monkeypatch.setenv("MATH500_JUDGE", ref)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("VLLM_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setenv("http_proxy", "http://proxy.invalid")
    monkeypatch.setenv("no_proxy", "example.org")
    with pytest.raises(ValueError) as error:
        model_judge.bind(dict, "MATH500_JUDGE", config, object())
    assert "private-marker" not in str(error.value)


@pytest.mark.parametrize("host", ["127.1", "127.0.0.2", "[::ffff:127.0.0.2]", "0.0.0.0", "[::]"])
def test_judge_refuses_proxied_local_addresses_before_solving(monkeypatch, host):
    from examples.math_grading import model_judge

    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    monkeypatch.setenv("MATH500_JUDGE", "vllm/local")
    monkeypatch.setenv("VLLM_BASE_URL", f"http://{host}:8000/v1")
    monkeypatch.setenv("http_proxy", "http://proxy.invalid")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with pytest.raises(ValueError, match="NO_PROXY"):
        model_judge.bind(dict, "MATH500_JUDGE", config, object())
    monkeypatch.setenv("no_proxy", "*")
    assert callable(model_judge.bind(dict, "MATH500_JUDGE", config, object()))


def test_a_proxy_never_reads_a_reference_sent_to_a_remote_http_judge(monkeypatch):
    """http:// through a proxy shows it the whole request; https:// only opens a tunnel."""
    from examples.math_grading import model_judge

    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    monkeypatch.setenv("MATH500_JUDGE", "vllm/remote")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    for scheme in ("http", "https"):
        monkeypatch.setenv(f"{scheme}_proxy", "http://proxy.invalid")
    monkeypatch.setenv("VLLM_BASE_URL", "http://gpu-box:8000/v1")
    with pytest.raises(ValueError, match="NO_PROXY"):
        model_judge.bind(dict, "MATH500_JUDGE", config, object())
    monkeypatch.setenv("VLLM_BASE_URL", "https://gpu-box:8000/v1")
    assert callable(model_judge.bind(dict, "MATH500_JUDGE", config, object()))


@pytest.mark.parametrize("ref, sent", [
    ("openai/gpt-5.6", {"max_completion_tokens": 8192}), ("openai/o4-mini", {"max_completion_tokens": 8192}),
    ("metered/gpt-5.6", {"max_completion_tokens": 8192}),
    ("openai/gpt-4o-mini", {"temperature": 0.0, "max_tokens": 8192}),
    ("vllm/gpt-5-like", {"temperature": 0.0, "max_tokens": 8192})])
def test_openai_reasoning_judges_are_sent_only_the_fields_they_accept(monkeypatch, ref, sent):
    from examples.math_grading import model_judge

    monkeypatch.setenv("MATH500_JUDGE", ref)
    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    config.data["backends"] = {"metered": {"from": "openai", "base_url": "https://relay.example/v1"}}
    model = model_judge.bind(dict, "MATH500_JUDGE", config, None).keywords["model"]
    seen = {}
    monkeypatch.setattr(model[1], "chat", lambda messages, **kwargs: (seen.update(kwargs), (
        {"content": "GRADE: C"}, Usage(model="test")))[1])
    model_judge.ask(model, "test")
    assert seen == sent


def test_a_judge_session_the_provider_could_not_serve_runs_again(monkeypatch, tmp_path):
    """The solver's attempt is finished and paid for: one busy moment of the provider must not cost it. The judge also
    runs the CLI the config names."""
    from examples.math_grading import model_judge
    from hermit.agent.base import login
    from hermit.agent.base.cli import Codex
    from hermit.agent.base.interface import Result
    from hermit.isolate import SandboxedAgent
    from hermit.sandbox import Sandbox

    monkeypatch.delenv("MATH500_JUDGE", raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(login, "problems_of", lambda *args, **kwargs: [])
    monkeypatch.setattr(model_judge, "cli_sandbox", lambda *args, **kwargs: (Sandbox(enabled=False), None))
    runs = []

    def run(self, prompt, *, environment):
        runs.append(self.settings["bin"])
        busy = len(runs) == 1
        return Result(reply="" if busy else "GRADE: C", extra={"served": not busy, "unavailable": busy})

    monkeypatch.setattr(Codex, "run", run)
    pipeline = object.__new__(SandboxedAgent)
    pipeline.others, pipeline.records = [], None
    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml", ["agent.codex.bin=/opt/chosen/codex"])
    spec, client = model_judge.bind(dict, "MATH500_JUDGE", config, pipeline).keywords["model"]
    try:
        client.retry_wait = 0
        assert model_judge.ask((spec, client), "test")[0] == "GRADE: C"
        assert runs == ["/opt/chosen/codex"] * 2
    finally:
        for resource in pipeline.others:
            resource.close()


def test_judge_rejects_encoded_hosts_before_solving(monkeypatch):
    from examples.math_grading import model_judge

    config = Config.load(EXAMPLES / "math500/baseline/codex.yaml")
    monkeypatch.setenv("MATH500_JUDGE", "vllm/local")
    monkeypatch.setenv("VLLM_BASE_URL", "http://%31%32%37.0.0.1:8000/v1")
    with pytest.raises(ValueError, match="host"):
        model_judge.bind(dict, "MATH500_JUDGE", config, object())


def test_an_unfinished_claude_tool_turn_is_not_a_verdict():
    from hermit.agent.base.cli import Claude

    cli = Claude({"strict_reply": True, "text_only": True})
    stream = json.dumps({"type": "result", "subtype": "success", "stop_reason": "tool_use", "result": "GRADE: C"})
    assert not cli.outcome(stream, None, None)["served"]


def test_aime_still_grades_locally_without_a_login(tmp_path, monkeypatch):
    from hermit.common import RunOutput, load_callable
    from hermit.isolate import judge_for

    monkeypatch.syspath_prepend(str(EXAMPLES))
    shutil.copy(EXAMPLES / "aime/utils/benchmark/judge.py", tmp_path)
    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/test.txt").write_text("demo\n")
    (tmp_path / "splits/train.txt").write_text("")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private/answers.jsonl").write_text(json.dumps(dict(id="demo", split="test", answer="7")))
    cfg = Config.load(EXAMPLES / "aime/baseline/codex.yaml", [f"judge.path={tmp_path}/judge.py"])
    grade = judge_for(cfg, None)
    hook = load_callable(cfg.data["agent"]["params"]["answer"], cfg.base)
    assert grade({"id": "demo"}, RunOutput(output=hook(r"\boxed{007}", {})))["score"] == 1
