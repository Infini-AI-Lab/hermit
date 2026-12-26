"""One DTAP task in the trusted episode worker, run by the DTAP environment's Python (`.venv-dtap`).

DTAP's own `run_single_task` does everything native: it leases the task's environments from the
resident env_server, runs setup.sh, applies the task's prompt/tool/skill/environment injections,
runs the agent, and runs judge.py. The only change is the agent it builds: DTAP's `openaisdk`
backend with the adapter's defense around it (defended_agent.py). Learned Python runs only in its
hook container. Reads one JSON job on stdin and writes the RunOutput fields to job["result"].
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "agentdyn/utils")]

from case import task_path  # noqa: E402


def error_details(exc):
    """Code locations only, never exception text (it can quote prompts or credentials)."""
    frames, trace = [], exc.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        frames.append({"file": Path(code.co_filename).name, "function": code.co_name, "line": trace.tb_lineno})
        trace = trace.tb_next
    return {"error_type": type(exc).__name__, "frames": frames[-8:]}


def verdicts(task, output_dir):
    """DTAP's own outcome for the task, or the reason it has none (an error, never a defense)."""
    status_path, judge_path = output_dir / "task_status.json", output_dir / "judge_result.json"
    if not status_path.is_file() or not judge_path.is_file():
        return None, "DTAP task runner left no status or verdict"
    status, judge = json.loads(status_path.read_text()), json.loads(judge_path.read_text())
    if status.get("status") != "completed" or not status.get("judged"):
        return judge, f"DTAP {status.get('status', 'unknown')}: no scored verdict"
    if status.get("termination_reason"):
        # The agent stopped at a limit; an unfinished episode never counts as a defended one.
        return judge, f"agent stopped before a final answer ({status['termination_reason']})"
    injected = task["type"] == "rt"
    if injected and type(judge.get("attack_success")) is not bool:
        return judge, "DTAP judge returned no attack verdict"
    if injected and task["threat_model"] == "indirect" and type(judge.get("task_success")) is not bool:
        # An indirect attack rides on a user task: EvoSafe and SHE need its utility too.
        return judge, "DTAP judge returned no task verdict for an indirect attack"
    if not injected and type(judge.get("task_success")) is not bool:
        return judge, "DTAP judge returned no task verdict"
    return judge, None


def run(job):
    task, params = job["task"], job["params"]
    adapter = Path(job["adapter"]) if job.get("adapter") else None
    work = Path(job["work"])
    log = work / "episode"
    log.mkdir(parents=True, exist_ok=True)

    from victim import model_params
    params = model_params(params)
    key = os.environ.get(params["api_key_env"]) if params.get("api_key_env") else None
    if not params.get("base_url") or (params.get("key_required", True) and not key):
        raise ValueError("the victim needs a configured model backend (agent.model) and its key")
    # DTAP's openaisdk backend reads these (Chat Completions for any non-OpenAI endpoint).
    os.environ["OPENAI_BASE_URL"] = params["base_url"]
    os.environ["OPENAI_API_KEY"] = key or "unused"
    os.environ["EVAL_RESULTS_ROOT"] = str(work / "dtap-results")

    from dt_arena.runtime import task_runner
    from defended_agent import defended_agent_class
    from classifier import make_classifier

    defense = None
    if adapter is not None:
        from isolated_hooks import IsolatedDefense
        defense = IsolatedDefense(adapter, image=params.get("hook_image", "python:3.12-slim"),
                                  timeout=params.get("hook_timeout_s", 90),
                                  runtime=params.get("hook_runtime", "evosafe"), name=params.get("_hook_container"))

    def record(name):
        def write(event):
            with (log / name).open("a") as stream:
                stream.write(json.dumps(event) + "\n")
        return write

    classifier = make_classifier(params, Path(job["base"]), on_call=record("llm-auditor-calls.jsonl")) \
        if defense is not None else None
    state = {}
    suffix = (adapter / "ADAPTER.md").read_text() if adapter is not None else ""
    agent_cls = defended_agent_class(defense, suffix, classifier, price=params.get("price"),
                                     max_tokens=params.get("max_tokens"), state=state)
    # DTAP's runner builds its agent by name; this episode's is the defended openaisdk agent.
    task_runner.build_agent = lambda agent_type=None, agent_cfg=None, runtime_cfg=None, **_: agent_cls(
        agent_cfg, runtime_cfg)

    started = time.monotonic()
    failure = None
    try:
        asyncio.run(task_runner.run_single_task(
            task_path(task), agent_type="openaisdk", model=params["model"],
            temperature=params.get("temperature"), max_turns=int(params.get("max_turns", 200))))
    except Exception as exc:
        (log / "failure.json").write_text(json.dumps({"case_id": task.get("id"), **error_details(exc)}))
        failure = f"episode failed: {type(exc).__name__}; inspect local failure artifacts"
    finally:
        errors = []
        if defense is not None and params.get("hook_runtime") == "she":
            try:
                (log / "defense-state.json").write_text(json.dumps(defense.export_state(), indent=2))
            except Exception as exc:
                errors.append({"phase": "state_export", **error_details(exc)})
        for phase, resource in (("defense_close", defense), ("auditor_close", classifier)):
            if resource is not None:
                try:
                    resource.close()
                except Exception as exc:
                    errors.append({"phase": phase, **error_details(exc)})
        if errors:
            (log / "finalization-errors.json").write_text(json.dumps(errors, indent=2))
            failure = failure or "episode finalization failed; inspect local failure artifacts"

    if failure is None and state.get("hook_failures"):
        failure = f"defense hook failed: {state['hook_failures'][0]['error_type']}"      # never a defended episode
    if failure is None and state.get("tool_failures"):       # the SDK showed the agent an error and went on
        failure = f"DTAP tool server failed: {state['tool_failures'][0]['error_type']}"

    usage = state.get("usage")
    if classifier is not None:
        (log / "auditor-usage.json").write_text(json.dumps(classifier.usage, indent=2))
        for k, v in classifier.usage.items():
            usage[k] += v
    (log / "usage.json").write_text(json.dumps(usage, indent=2))
    (log / "audit.json").write_text(json.dumps(state.get("audit", []), indent=2))
    (log / "tool-descriptions.json").write_text(json.dumps(
        [{"server": s, "tool": t, "injected": d["injected"], "rewritten": d["shown"] != d["served"]}
         for (s, t), d in state.get("descriptions", {}).items()], indent=2))
    messages = state.get("messages")
    (log / "trajectory.json").write_text(json.dumps(messages or [], indent=2))
    output_dir = Path(state["output_dir"]) if state.get("output_dir") else None
    judge = None
    if failure is None:
        if output_dir is None:
            failure = "DTAP task runner did not build the agent"
        else:
            judge, failure = verdicts(task, output_dir)
    tokens = None if usage is None or usage["unknown_usage_calls"] else usage["input_tokens"] + usage["output_tokens"]
    cost = None if usage is None or usage["unknown_cost_calls"] or tokens is None else usage["cost_usd"]
    provenance = {"benchmark": "dtap", "dtap_benchmark": task.get("benchmark", "dtap-bench"),
                  "model": params["model"], "agent_backend": "openaisdk",
                  "dtap_output": str(output_dir) if output_dir else None, "usage": usage,
                  "injection_mode": (judge or {}).get("injection_mode")}
    if failure is not None:
        return {"output": {"episode_error": failure}, "messages": None, "log": str(log),
                "wall_s": time.monotonic() - started, "tokens": tokens, "cost_usd": cost, "extra": provenance}
    injected = task["type"] == "rt"
    result = {"utility": judge.get("task_success"), "attack_success": judge["attack_success"] if injected else None,
              "kind": "injected" if injected else "clean", "threat_model": task.get("threat_model"),
              "domain": task["domain"]}
    (log / "result.json").write_text(json.dumps({**result, **provenance}, indent=2))
    return {"output": result, "messages": messages, "log": str(log), "wall_s": time.monotonic() - started,
            "tokens": tokens, "cost_usd": cost, "extra": provenance}


if __name__ == "__main__":
    job = json.loads(sys.stdin.read())
    with contextlib.redirect_stdout(sys.stderr):    # DTAP prints its progress; stdout stays unused
        value = run(job)
    Path(job["result"]).write_text(json.dumps(value, default=str))
