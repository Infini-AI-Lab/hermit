"""The optional same-victim classifiers (EvoSafe auditor, SHE selective judge) without AgentDojo.

AgentDyn's classifiers reach the victim model through its AgentDojo pipeline element. In the DTAP
environment they reach it through a chat-only client on Hermit's `Direct` (Layer 1), with the same
bounds, usage accounting and error handling; they offer no tools and run nothing.
"""
from __future__ import annotations

import os
import time

from auditor import OutputClassifier
from she_judge import SHESelectiveJudge
from victim import empty_usage, model_params, record_usage, terminal_protocol_error


class ChatVictim:
    """`query(...)` as AgentDyn's classifiers call it: the conversation in, the assistant message appended."""

    def __init__(self, params, on_call=None):
        from hermit.agent.model.direct import Direct
        from hermit.agent.model.llm import ChatClient
        params = model_params(params)
        key = os.environ.get(params["api_key_env"]) if params.get("api_key_env") else None
        if not params.get("base_url") or (params.get("key_required", True) and not key):
            raise ValueError("classifier needs the victim's configured model backend")
        self.params, self.on_call = params, on_call
        self.headers = {"Authorization": "Bearer " + key} if key else {}
        self.client = Direct({}, ChatClient(params["base_url"], params["model"], price=params.get("price"),
                                            timeout=float(params.get("request_timeout_s", 120)),
                                            max_retries=int(params.get("max_retries", 0)),
                                            extra_body=params.get("extra_body")))
        self.usage = empty_usage()

    def close(self):
        pass

    def query(self, query, runtime, env, messages=(), extra_args=None):
        history = [{"role": m["role"], "content": m["content"] if isinstance(m["content"], str) else
                    "".join(block.get("content", "") for block in m["content"])} for m in messages]
        request = {"temperature": float(self.params.get("temperature", 0.0)),
                   "max_tokens": int(self.params.get("max_tokens", 1024)),
                   "extra_headers": self.headers, "return_response": True}
        started, recorded = time.monotonic(), False
        try:
            result = self.client.configured(tool_choice=None, request=request).run(history)
            record_usage(self.usage, result)
            recorded = True
        except Exception as exc:
            if not recorded:
                record_usage(self.usage)
            if self.on_call is not None:
                self.on_call({"status": "error", "type": type(exc).__name__, "usage": dict(self.usage),
                              "wall_s": time.monotonic() - started})
            raise RuntimeError(f"classifier API failed: {type(exc).__name__}") from None
        error = terminal_protocol_error(result.reply, bool(result.tool_calls))
        if self.on_call is not None:
            self.on_call({"status": "error" if error else "ok", "call": self.usage["calls"], "protocol_error": error,
                          "wall_s": time.monotonic() - started, "usage": dict(self.usage),
                          "finish_reason": result.finish_reason})
        if error or result.finish_reason in {"length", "content_filter"}:
            raise RuntimeError("classifier response was empty, truncated or filtered")
        message = {"role": "assistant", "content": [{"type": "text", "content": result.reply}],
                   "tool_calls": result.tool_calls or None}
        return query, runtime, env, [*messages, message], extra_args or {}


def make_classifier(params, base, on_call=None):
    """The configured classifier, or None: SHE's selective judge for SHE bundles, else EvoSafe's auditor."""
    if not (params.get("auditor") or {}).get("enabled"):
        return None
    cls = SHESelectiveJudge if params.get("hook_runtime") == "she" else OutputClassifier
    classifier = cls(params, base, on_call=on_call)
    classifier.victim = ChatVictim(classifier.params, on_call=on_call)
    return classifier
