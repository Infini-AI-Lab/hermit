"""Run a Harbor task through the Freehand Base Agent, optionally with an adapter's rendered context."""
from __future__ import annotations

from pathlib import Path
import time
import uuid

from hermit.agent.acting.agent import Agent
from hermit.agent.acting.workspace import _context, _prompt
from hermit.agent.base.codex_stream import BILLING_REFUSED, CONFIG_REFUSED, QUOTA_SAID
from hermit.agent.base.freehand import RUNTIME_SETTINGS, binding_for, runtime_files, usage_of
from hermit.agent.base.interface import LoginFailed, make
from hermit.agent.base.trajectory import FREEHAND_STREAM, events
from hermit.agent.model.usage import Ledger
from hermit.common import RunOutput
from hermit.environment import Unsupported


class FreehandAgent(Agent):
    supports = ("context", "context_tool")

    def __init__(self, params=None, base=None):
        super().__init__(params, base)
        unknown = self.params.keys() - RUNTIME_SETTINGS - {"model", "prompt", "logs", "context_query"}
        if unknown:
            raise ValueError(f"unsupported Freehand settings: {sorted(unknown)}")
        binding_for(self.params.get("model"))
        runtime_files()

    def installs(self, adapter):
        return [{"packages": ["python3"],
                 "probe": "python3 -c 'import sys; assert sys.version_info >= (3, 9); print(1)'"}]

    def usage_of(self, logs):
        path = Path(logs) / FREEHAND_STREAM
        return usage_of(events(path), self.params["model"]) if path.is_file() and not path.is_symlink() else []

    def run(self, task, adapter, environment=None):
        started = time.monotonic()
        prompt = _prompt(self.params, self.base, task, environment)
        context_record = None
        if adapter is not None:
            from hermit.adapter.loader import agent_tools, load_manifest
            manifest = load_manifest(Path(adapter))
            if agent_tools(manifest) or any(manifest.get(k) for k in ("agents", "hooks", "skills")):
                raise Unsupported("Freehand accepts context and context_tool exports only")
            context_task = {"instruction": getattr(environment, "instruction", None), **task}
            context, context_record = _context(context_task, adapter, self.params)
            if context:
                prompt = context + "\n\n" + prompt
        log = self.log_dir() / uuid.uuid4().hex / FREEHAND_STREAM
        settings = {k: self.params[k] for k in RUNTIME_SETTINGS if k in self.params}
        result = make("freehand", {**settings, "log": log}, self.params["model"]).run(prompt, environment=environment)
        usage = Ledger().add(result.usage)
        extra = {"exit_code": result.exit_code, "timed_out": result.timed_out, "finish_reason": result.finish_reason}
        if context_record is not None:
            extra["context_tool"] = context_record
        if (result.finish_reason in ("interrupted", "error", "stopped_usage_limit")
                and result.extra.get("session_started")):
            # The released Harbor adapter verifies the work even when a later request or the process fails.
            extra["session_failed"] = result.extra["detail"]
        elif result.finish_reason == "interrupted":
            extra.update(infra="session_failed", exception_message=result.extra["detail"])
        elif result.finish_reason in ("error", "stopped_usage_limit"):
            error, detail = result.extra["error"], result.extra["detail"]
            status = error.get("status")
            code = str(error.get("code") or "")
            if code in ("content_policy_violation", "context_length_exceeded"):
                extra["session_failed"] = detail
            elif (status in (401, 402) or code in ("insufficient_quota", "quota_exceeded", "usage_limit_reached",
                                                   "billing_hard_limit_reached", "invalid_api_key", "authentication_error")
                  or BILLING_REFUSED.search(detail) or QUOTA_SAID.search(detail)
                  or result.finish_reason == "stopped_usage_limit"):
                raise LoginFailed(f"Freehand: {detail}")
            elif (status in (403, 404) or code in ("model_not_found", "permission_error")
                  or (status in (400, 422) and CONFIG_REFUSED.search(f"{code} {detail}"))):
                extra.update(infra="model_rejected", infra_final=True, exception_message=detail)
            elif status in (0, 200, 408, 409, 429) or (status is not None and status >= 500):
                extra.update(infra="model_provider_failed", exception_message=detail)
            else:
                extra["session_failed"] = detail
        return RunOutput({"answer": result.reply}, log=log.parent, cost_usd=usage.cost(), tokens=usage.tokens(),
                         api_speed=None if usage.empty else {"model_calls": usage.calls()},
                         wall_s=time.monotonic() - started, extra=extra)
