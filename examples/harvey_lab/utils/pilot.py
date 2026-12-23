"""Run one small, out-of-subset LAB matter with Codex subscription grading."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from examples.harvey_lab.utils.prepare import HERE, LOCK, prepare, task_id
from examples.harvey_lab.utils.sampling import catalog, families
from examples.harvey_lab.utils.subscription import (
    PROMPT_BYTES, SUBSCRIPTION_MODEL, JudgeSession, regrade, subscription_client,
)
from hermit.agent.acting.agent import load_agent
from hermit.agent.base import login
from hermit.environment.harbor import HarborEnvironments
from hermit.task.directory import tasks_of

MATTER = "trusts-estates-private-client/compare-trust-documents-against-client-instructions"
MODEL = SUBSCRIPTION_MODEL
CRITERIA = 23

PROBE = """
import os
from pathlib import Path
assert os.getuid() == 10001
assert not Path("/tests/task.json").exists()
assert not {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"} & os.environ.keys()
root = Path("/workspace/documents")
assert len(list(root.glob("*.docx"))) == 4
assert not os.access(root, os.W_OK)
assert all(not os.access(p, os.W_OK) for p in root.iterdir())
assert not list(Path("/workspace/output").iterdir())
"""

HASH_OUTPUT = """
import hashlib, json
from pathlib import Path
root = Path("/workspace/output")
result = {}
for p in sorted(root.rglob("*")):
    assert not p.is_symlink()
    if p.is_file():
        assert p.stat().st_nlink == 1
        result[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
print(json.dumps(result))
"""


def choose(root):
    groups = families(catalog(root))
    manifest = (HERE / "splits/selected.txt").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != LOCK["split_sha256"]["selected.txt"]:
        raise ValueError("selected task manifest differs from the lock")
    selected = manifest.decode().splitlines()
    if groups[MATTER] in {groups[name] for name in selected}:
        raise ValueError("pilot overlaps a selected task family")
    task = json.loads((root / "tasks" / MATTER / "task.json").read_text())
    if len(task["criteria"]) != CRITERIA:
        raise ValueError("pilot grading budget differs from the locked task")
    return task_id(MATTER)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


class PilotJudge(JudgeSession):
    def answer(self, request, *, deadline=None):
        response = super().answer(request, deadline=deadline)
        print(f"Judge requests {self.calls}/{self.max_calls}; "
              f"reported input tokens {sum(u.input_tokens for u in self.usage)}",
              file=sys.stderr, flush=True)
        return response


def run(root, out):
    # Refuse to reuse a run directory, including one left by an interrupted paid session.
    identifier = choose(root)
    if login.held(credits=False) or login.problems_of("chatgpt"):
        raise RuntimeError("subscription unavailable")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    selection = out / "selection.txt"
    selection.write_text(MATTER + "\n")
    prepare(root, out / "tasks", selection=selection, profile="codex", judge="subscription")
    directory = out / "tasks" / identifier
    task = tasks_of(out / "tasks")[identifier]
    report = {"lab_id": MATTER, "id": identifier, "split": "outside_selected_families",
              "model": MODEL, "effort": "low", "criteria": CRITERIA, "agent_sessions": 0,
              "status": "prepared"}
    save(out / "report.json", report)
    params = {"login": "chatgpt", "model": MODEL, "effort": "low", "web_search": False,
              "usage_credits": False, "plan_max_wait_s": 0, "timeout_s": 570, "deadline_s": 600,
              "workspaces": str(out / "agent"), "args": ["--disable", "multi_agent", "--disable", "multi_agent_v2"]}
    agent = load_agent("codex", params, out)
    drop = {name for name in os.environ if any(marker in name.upper() for marker in ("API_KEY", "TOKEN", "SECRET"))}
    drop.update(("CODEX_FORCE_AUTH_JSON", "CODEX_AUTH_JSON_PATH"))
    owner = HarborEnvironments({"benchmark": str(HERE / "benchmark.yaml"), "tasks_dir": str(out / "tasks"),
                                "jobs_dir": str(out / "jobs"), "harbor": str(Path(sys.executable).with_name("harbor")),
                                "agent_timeout_sec": 600, "infra_retries": 0, "busy_retries": 0,
                                "reward_key": "artifact_capture", "pass_reward": None},
                               base=out, allowed_hosts=login.hosts("chatgpt"), drop_env=drop)
    try:
        with login.slot(login.plan_dir(login="chatgpt"), deadline=time.time()) as admitted:
            if admitted is not True or login.held(credits=False):
                raise RuntimeError("subscription not admitted")
            with owner.session(directory, identifier, agent.installs(None)) as env:
                if env.started["verifier_mode"] != "separate" or env.network_public:
                    raise RuntimeError("unexpected Harbor isolation")
                if env.exec(["python", "-c", PROBE], timeout=30).code:
                    raise RuntimeError("agent isolation probe failed")
                env.plan_admitted = True
                report["agent_sessions"] = 1
                report["status"] = "agent_running"
                save(out / "report.json", report)
                print("Starting one real Codex agent session.", file=sys.stderr, flush=True)
                result = agent.run(task.given(), None, environment=env)
                report["agent"] = {"tokens": result.tokens, "cost_usd": result.cost_usd,
                                   "wall_s": result.wall_s, "model_calls": (result.api_speed or {}).get("model_calls"),
                                   "exit_code": result.extra.get("exit_code"),
                                   "timed_out": result.extra.get("timed_out")}
                if result.log:
                    usage = agent.usage_of(Path(result.log))
                    if usage:
                        report["agent"].update(input_tokens=sum(u.input_tokens for u in usage),
                                               cached_input_tokens=sum(u.cached_input_tokens for u in usage),
                                               output_tokens=sum(u.output_tokens for u in usage))
                if result.extra.get("infra") or result.extra.get("session_failed") or result.extra.get("timed_out"):
                    raise RuntimeError("agent did not finish successfully")
                check = env.exec(["python", "-c", HASH_OUTPUT], timeout=30)
                if check.code:
                    raise RuntimeError("invalid submission artifacts")
                before = json.loads(check.output)
                capture = env.verify(agent_logs=result.log)
                if capture.get("rewards") != {"artifact_capture": 1}:
                    raise RuntimeError("Harbor artifact capture failed")
        output = Path(capture["trial_dir"]) / "artifacts/workspace/output"
        after = {}
        for p in output.rglob("*"):
            if p.is_symlink():
                raise ValueError("unsafe artifact")
            if p.is_file():
                after[p.relative_to(output).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
        if before != after:
            raise RuntimeError("artifact transfer mismatch")
        report.update(status="grading", artifacts=after, artifact_transfer_verified=True,
                      trial_dir=str(capture["trial_dir"]))
        save(out / "report.json", report)
        print("Harbor artifact transfer verified. Starting single subscription judge.",
              file=sys.stderr, flush=True)
        with subscription_client(MODEL, [directory / "tests", output], isolation="container") as client:
            judge = PilotJudge(client, MODEL, max_calls=CRITERIA + 1, max_prompt_bytes=(CRITERIA + 1) * PROMPT_BYTES)
            report["judge"] = regrade(directory / "tests/task.json", output, judge, simulated=False)
        save(out / "subscription-reward.json", report["judge"]["rewards"])
        report["status"] = "scored" if "reward" in report["judge"]["rewards"] else "unscored"
    except Exception as error:
        report.update(status="unscored", error_type=type(error).__name__)
        # Do not put private prompts, credentials or SDK diagnostics into the report.
        raise RuntimeError("pilot incomplete; inspect the private report") from None
    finally:
        save(out / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="pinned LAB metadata and input checkout")
    parser.add_argument("--out", type=Path, required=True, help="new ignored pilot run directory")
    parser.add_argument("--included-usage-confirmed", action="store_true")
    args = parser.parse_args()
    if not args.included_usage_confirmed:
        parser.error("confirm included usage and disabled paid overage")
    print(json.dumps(run(args.root.resolve(), args.out.resolve()), indent=2))
