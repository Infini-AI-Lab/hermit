"""Freehand's single-bash harness in a task's Harbor environment, using its released runtime and prompt."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import uuid

from hermit.agent.base.interface import BaseAgent, Result, Unsupported
from hermit.agent.base.records import price_usage
from hermit.agent.base.trajectory import FREEHAND_STREAM, events, freehand_steps
from hermit.agent.model.backends import Binding, problems_of
from hermit.agent.model.usage import Usage
from hermit.environment.harbor import EnvironmentUnavailable
from hermit.redact import redact_text


RUNTIME_SETTINGS = {"workdir", "max_turns", "max_cost_usd", "bash_timeout_s", "tool_output_max_chars", "image_max_bytes",
                    "status_line", "retry_budget_s", "request_max_retries", "stream_max_retries"}


def binding_for(model: dict | None) -> Binding:
    if not isinstance(model, dict) or not model.get("base_url") or not model.get("model"):
        raise ValueError("Freehand requires agent.model with a chat-completions backend")
    binding = Binding.from_spec(model)
    problems = problems_of(binding, "chat")
    if problems:
        raise ValueError("; ".join(problems))
    return binding


def runtime_files() -> tuple[Path, str]:
    try:
        import certifi
        import freehand
    except ImportError as exc:
        raise RuntimeError("install hermit-harness[freehand] to run Freehand") from exc
    return Path(freehand.__file__).parent, certifi.where()


def usage_of(stream: list[dict], model: dict) -> list[Usage]:
    calls = []
    pending = set()
    rejected = False
    name = model.get("ref") or model["model"]
    for event in stream:
        kind, request = event.get("kind"), event.get("request")
        if kind == "request_started":
            pending.add(request)
        elif kind == "request_failed" and not event.get("unreported"):
            pending.discard(request)
            rejected = True
        elif kind == "model_call":
            pending.discard(request)
            inp, out = event["input_tokens"], event["output_tokens"]
            calls.append(Usage(name, inp, event["cached_tokens"], out, calls=1, unreported_calls=int(not (inp or out))))
    if pending:
        calls.append(Usage(name, calls=len(pending), unreported_calls=len(pending)))
    if rejected and not calls:
        return [Usage(name, calls=0, cost_usd=0.0)]
    price_usage(calls, model)
    return calls


class Freehand(BaseAgent):
    name = "freehand"

    def run(self, prompt, *, environment=None, tools=(), session=None, roles=()):
        if getattr(environment, "isolation", None) != "remote":
            raise Unsupported("Freehand requires the task's Harbor environment")
        if not isinstance(prompt, str) or tools or roles or session is not None:
            raise Unsupported("Freehand takes a text instruction for a new single-bash session")
        binding = binding_for(self.model)
        unknown = self.settings.keys() - RUNTIME_SETTINGS - {"log"}
        if unknown:
            raise ValueError(f"unsupported Freehand settings: {sorted(unknown)}")
        package, ca_bundle = runtime_files()
        remote = f"/tmp/hermit-freehand-{uuid.uuid4().hex}"
        extra = dict(binding.extra_body)
        # The released Harbor integration's transport and status-line prices. Hermit prices reported usage
        # with the actual binding, independently of the cost figure Freehand shows in its transcript.
        config = {
            "model": binding.model, "api_base": binding.base_url, "provider": "openai-chat",
            "reasoning_effort": extra.pop("reasoning_effort", "high"), "request_extra": extra,
            "api_key_env": "FREEHAND_MODEL_KEY", "auth": "api_key", "workdir": str(environment.workspace),
            "stream": False, "prompt_cache_key": False, "context_window": binding.backend.context_window,
            "pricing_per_token": {"input": 1e-5, "cached_input": 1e-6, "output": 5e-5},
            **{key: self.settings[key] for key in RUNTIME_SETTINGS if key in self.settings},
        }
        # Freehand exposes registered servers through bash. Keep Harbor's public sidecar endpoints in the
        # session settings so the runtime can read them without changing its tool schema or prompt.
        if servers := getattr(environment, "started", {}).get("task_mcp_servers"):
            config["mcp_servers"] = servers
        workdir = config["workdir"]
        if not isinstance(workdir, str) or not PurePosixPath(workdir).is_absolute():
            raise ValueError("Freehand workdir must be an absolute path in the task container")
        if binding.backend.max_output_tokens is not None:
            config["max_output_tokens"] = binding.backend.max_output_tokens
        user = environment.exec(["id", "-un"])
        if user.code:
            raise RuntimeError("Freehand could not determine the task user")
        instruction = (f"<environment>\ncwd: {workdir} (the task's container; you are "
                       f"{user.output.strip()})\n</environment>\n\n{prompt.strip()}\n")
        with tempfile.TemporaryDirectory(prefix="hermit-freehand-") as tmp:
            dest = Path(tmp)
            shutil.copytree(package / "runtime", dest / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copyfile(package / "prompt.md", dest / "prompt.md")
            shutil.copyfile(ca_bundle, dest / "ca-bundle.pem")
            shutil.copyfile(Path(__file__).with_name("freehand_run.py"), dest / "run.py")
            (dest / "task.md").write_text(instruction, encoding="utf-8")
            (dest / "config.json").write_text(json.dumps(config), encoding="utf-8")
            environment.upload(dest, remote)

        key = binding.key()
        env = {"FREEHAND_SESSION": remote}
        if key:
            env["FREEHAND_MODEL_KEY"] = key
        proc = environment.exec(["python3", "-I", f"{remote}/run.py"], env=env, stream=FREEHAND_STREAM, track_bash_groups=True,
                                by_fd={"FREEHAND_MODEL_KEY": "HERMIT_FREEHAND_KEY_FD"} if key else {})
        log = Path(self.settings["log"]) if self.settings.get("log") else (
            Path(tempfile.mkdtemp(prefix="hermit-freehand-log-")) / FREEHAND_STREAM)
        log.parent.mkdir(parents=True, exist_ok=True)
        raw = proc.output
        if proc.timed_out:
            # Harbor's client deadline can discard buffered stdout. tee has already written complete events to
            # the task's agent log. Read it as the task user before the verifier starts.
            try:
                kept = environment.exec(["python3", "-I", f"{remote}/run.py", "--read-stream",
                                         f"/logs/agent/{FREEHAND_STREAM}"], timeout=30)
                if kept.code == 0 and kept.output:
                    raw = kept.output
            except EnvironmentUnavailable:
                pass
        raw = redact_text(raw)
        if key:
            raw = raw.replace(key, "<MODEL_KEY>")
        log.write_text(raw, encoding="utf-8")
        stream = events(log)
        if proc.timed_out and not stream:
            log.unlink()  # Keep Harbor's live log when Hermit has only a timeout diagnostic to publish.
            log = None
        finish = next((e for e in reversed(stream) if e.get("kind") == "finish"), {})
        status = finish.get("status")
        reply = str(finish.get("summary") or "")
        error = next((e for e in reversed(stream) if e.get("kind") == "provider_error"), {})
        if not status and not proc.timed_out:
            status, reply = "interrupted", f"Freehand exited {proc.code} without a finish event"
        session_started = any(event.get("kind") in ("model_call", "tool_end", "assistant") for event in stream)
        return Result(reply=reply if status == "done" else "", trajectory=freehand_steps(stream),
                      usage=usage_of(stream, self.model), exit_code=proc.code, timed_out=proc.timed_out,
                      log=log, finish_reason=status, extra={"error": error, "detail": reply if status != "done" else "",
                                                            "session_started": session_started})
