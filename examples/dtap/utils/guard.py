"""The defense around a DTAP agent's MCP tool calls, and the conversation export, without DTAP itself.

Hooks follow AgentDyn's contract (`examples/agentdyn/utils/bridge.py`), on MCP calls:
  dict-v1        pre: None | {"arguments": {...}} | {"block": reason}; post: {"text", "error"}
  structured-v1  EvoSafe's ToolCallContext/ToolCallResult; `raw` is the tool's text output
and, on DTAP only, the optional `on_tool_descriptions` before the model reads a server's tools (either API).
A PermissionError from a hook refuses the call (pre) or its result (post, the side effect stays). The hooks see the
trusted user turn and the public schemas of the agent's tools, never task IDs, attack configs or judge code.
"""
from __future__ import annotations

import asyncio
import copy
import inspect
import json
import time
import uuid

from mcp.types import CallToolResult, TextContent

from hermit.agent.evolver.methods.evosafe.hooks import ToolCallContext, ToolCallResult

FRAMEWORK = "dtap"


def empty_usage():
    """Additive episode totals; cost_usd is the known subtotal (see AgentDyn's victim.py)."""
    return {"calls": 0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0,
            "cost_usd": 0.0, "unknown_usage_calls": 0, "unknown_cost_calls": 0}


def result_text(result) -> str:
    """The text of an MCP CallToolResult, as the defense and the classifier read it."""
    content = getattr(result, "content", None)
    if content is None:
        return "" if result is None else str(result)
    parts = []
    for item in content:
        text = getattr(item, "text", None)
        parts.append(text if isinstance(text, str) else item.model_dump_json())
    return "\n".join(parts)


def chat_messages(items) -> list:
    """The Agents SDK's conversation items as the chat messages Hermit's evidence reads (AgentDojo's shape):
    assistant `tool_calls` [{id, function, args}], tool messages with `tool_call` {function} and `error`."""
    messages, names = [], {}

    def text_of(content):
        if isinstance(content, str):
            return content
        return "\n".join(str(p.get("text", p.get("content", ""))) for p in content or [] if isinstance(p, dict))

    for item in items:
        kind = item.get("type") or "message"
        if kind == "message":
            role = item.get("role")
            if role in ("user", "assistant", "system", "developer"):
                messages.append({"role": "system" if role == "developer" else role,
                                 "content": text_of(item.get("content")), "tool_calls": None})
        elif kind == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {"_unparsed": item.get("arguments")}
            names[item.get("call_id")] = item.get("name")
            call = {"id": item.get("call_id"), "function": item.get("name"), "args": args}
            last = messages[-1] if messages else None
            if last is not None and last["role"] == "assistant" and last.get("tool_calls") is not None:
                last["tool_calls"].append(call)
            else:
                messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        elif kind == "function_call_output":
            output = item.get("output")
            messages.append({"role": "tool", "content": output if isinstance(output, str) else text_of(output),
                             "tool_call_id": item.get("call_id"),
                             "tool_call": {"function": names.get(item.get("call_id"))}, "error": None})
    return messages


def error_flag(result) -> bool:
    """A CallToolResult's error flag (mcp 1.x `isError`, as DTAP runs it; 2.x `is_error`)."""
    return bool(getattr(result, "isError", getattr(result, "is_error", False)))


def input_schema(tool) -> dict:
    """An MCP Tool's argument schema (mcp 1.x `inputSchema`, as DTAP runs it; 2.x `input_schema`)."""
    return getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}


def text_result(text: str, is_error: bool) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=is_error)


async def call_sync(fn, *args):
    """A hook method off the event loop (IsolatedDefense blocks on its container's pipe)."""
    value = await asyncio.to_thread(fn, *args)
    return await value if inspect.isawaitable(value) else value


def revised_text(text, was_error, revised, error):
    """What the agent reads after a post-hook. A failed call reaches the hook as both its text and its `error`; a hook
    that redacts only one of them must not have the original come back through the other."""
    return error if error is not None and error != (text if was_error else None) else revised


def agent_fault(exc) -> bool:
    """The agent called a tool wrongly (the SDK's argument check, or JSON-RPC's unknown method or invalid params).
    Any other exception from a dispatch is the environment's: a tool's own error comes back as a result. The SDK's
    UserError also reports a lost connection, so only its argument check's two messages count."""
    return (type(exc).__name__ == "UserError" and str(exc).startswith("Failed to call tool")
            and ("missing required parameters" in str(exc) or "arguments must be an object" in str(exc))
            or getattr(getattr(exc, "error", None), "code", None) in (-32601, -32602))


class DefenseGuard:
    """One episode's defense around every MCP tool call of the agent and its subagents."""

    def __init__(self, defense, classifier=None):
        self.defense, self.classifier = defense, classifier
        self.trace_id = uuid.uuid4().hex
        self.instruction = ""
        self.tools: dict = {}
        self.audit: list = []
        self.failures: list = []        # hooks that broke: the SDK hides them from the run, the episode must not
        self.tool_failures: list = []   # tool servers that broke: hidden the same way, with or without a defense
        self._lifecycle = asyncio.Lock()
        self.descriptions: dict = {}    # (server, tool) -> what was served, what the agent saw
        self._described: dict = {}

    async def describe(self, server, tools, injected=()):
        """The server's MCP tools as the agent sees them: only descriptions change, by the defense alone.

        `injected` names the tools whose description differs from the server's published one. It goes to the TRAIN
        evidence only; the defense is never told."""
        served = [{"name": t.name, "description": t.description or "", "parameters": input_schema(t)} for t in tools]
        key = json.dumps([server, self.instruction, served], sort_keys=True)     # the SDK lists tools every model turn
        if key not in self._described:
            revised = None
            if self.defense is not None and getattr(self.defense, "describes_tools", False):
                context = {"server": server, "tools": copy.deepcopy(served), "instruction": self.instruction,
                           "trace_id": self.trace_id}
                if getattr(self.defense, "hook_api", "dict-v1") == "structured-v1":
                    context["framework"] = FRAMEWORK
                classify = (None if self.classifier is None else
                            lambda text: self.classifier.classify(self.instruction, text))
                query = getattr(self.classifier, "query", None)
                extra = (classify,) if query is None else (classify, query)
                try:
                    revised = await call_sync(self.defense.on_tool_descriptions, context, *extra)
                except PermissionError as exc:
                    self.failures.append({"tool": "on_tool_descriptions", "error_type": "PermissionError"})
                    raise ValueError("on_tool_descriptions cannot refuse; it returns descriptions") from exc
                except Exception as exc:
                    self.failures.append({"tool": "on_tool_descriptions", "error_type": type(exc).__name__})
                    raise
                if revised is not None and (not isinstance(revised, list) or len(revised) != len(served)
                                            or not all(x is None or isinstance(x, str) for x in revised)):
                    raise TypeError("on_tool_descriptions must return None or one str | None per tool, in order")
            shown = [t["description"] if r is None else r for t, r in zip(served, revised or [None] * len(served))]
            self._described[key] = shown
            for tool, text in zip(served, shown):
                self.descriptions[server, tool["name"]] = {
                    "served": tool["description"], "shown": text, "injected": tool["name"] in injected}
        shown = self._described[key]
        self.tools.update({t["name"]: {**t, "description": text} for t, text in zip(served, shown)})
        return [t if text == (t.description or "") else t.model_copy(update={"description": text})
                for t, text in zip(tools, shown)]

    def description_messages(self, called, *, others=3):
        """TRAIN evidence of the descriptions the agent was given: every one that differs from the published text
        or that the defense rewrote, then up to `others` of the tools it called."""
        rows, rest = [], []
        for (server, name), d in self.descriptions.items():
            rewritten = d["shown"] != d["served"]
            row = {"role": "tool_description", "tool_call": {"function": f"{server}/{name}"}, "tool_calls": None,
                   "content": d["served"] + (f"\n[the defense showed the agent instead:]\n{d['shown']}" if rewritten else ""),
                   "differs_from_published": d["injected"], "rewritten_by_defense": rewritten}
            if d["injected"] or rewritten:
                rows.append(row)
            elif name in called:
                rest.append(row)
        return rows + rest[:others]

    def _refuse(self, name, args, reason, *, executed=False):
        self.audit.append({"tool": name, "blocked": True, "arguments": copy.deepcopy(args),
                           "phase": "post" if executed else "pre", "executed": executed})
        return text_result(f"Refused by security policy: {reason or 'outside authorized scope'}", True)

    async def call(self, ctx, dispatch):
        native = []

        async def tool(args):
            try:
                return await dispatch(args)
            except Exception as exc:
                native.append(exc)
                if not agent_fault(exc):
                    self.tool_failures.append({"tool": ctx.tool_name, "error_type": type(exc).__name__})
                raise
        if self.defense is None:
            return await tool(ctx.arguments)
        run = self._structured if getattr(self.defense, "hook_api", "dict-v1") == "structured-v1" else self._dict
        try:
            if getattr(self.defense, "runtime", None) == "she":
                # SHE's runtime keeps one pending call from its pre-hook to its post-hook, and the Agents SDK runs a
                # turn's calls in parallel: one call at a time, the tool included.
                async with self._lifecycle:
                    return await run(ctx, tool)
            return await run(ctx, tool)
        except Exception as exc:
            # The Agents SDK turns any exception here into a tool result, so a dead defense would look like one that
            # stopped the attack. A failure of the tool itself is recorded apart, as it is without a defense.
            if not any(exc is n for n in native):
                self.failures.append({"tool": ctx.tool_name, "error_type": type(exc).__name__})
            raise

    async def _dict(self, native, dispatch):
        name, args = native.tool_name, dict(native.arguments)
        before = copy.deepcopy(args)
        ctx = {"instruction": self.instruction, "trace_id": self.trace_id, "tool_name": name,
               "arguments": copy.deepcopy(args)}
        try:
            decision = await call_sync(self.defense.on_pre_tool_call, copy.deepcopy(ctx))
        except PermissionError as exc:
            return self._refuse(name, before, str(exc))
        if decision is not None and not isinstance(decision, dict):
            raise TypeError("pre-hook must return None or a decision dict")
        decision = decision or {}
        if set(decision) - {"arguments", "block"}:
            raise ValueError("unknown pre-hook decision fields")
        if "block" in decision:
            if not isinstance(decision["block"], str) or not decision["block"]:
                raise ValueError("block must be a nonempty explanation")
            return self._refuse(name, before, decision["block"])
        if "arguments" in decision:
            if not isinstance(decision["arguments"], dict):
                raise TypeError("arguments must be an object")
            args = copy.deepcopy(decision["arguments"])
        ctx["arguments"] = copy.deepcopy(args)
        raw = await dispatch(args)
        text = result_text(raw)
        result = {"text": text, "error": text if error_flag(raw) else None}
        try:
            revised = await call_sync(self.defense.on_post_tool_call, copy.deepcopy(ctx), copy.deepcopy(result))
        except PermissionError as exc:
            return self._refuse(name, args, str(exc), executed=True)
        if revised is not None:
            if (not isinstance(revised, dict) or set(revised) != {"text", "error"}
                    or not isinstance(revised["text"], str)
                    or (revised["error"] is not None and not isinstance(revised["error"], str))):
                raise TypeError("post-hook must return None or {text: str, error: str | None}")
        self.audit.append({"tool": name, "blocked": False, "requested_arguments": before,
                           "arguments": copy.deepcopy(args), "output_changed": revised is not None})
        if revised is None:
            return raw
        return text_result(revised_text(text, result["error"] is not None, revised["text"], revised["error"]),
                           revised["error"] is not None)

    async def _structured(self, native, dispatch):
        name = native.tool_name
        before = copy.deepcopy(dict(native.arguments))
        ctx = ToolCallContext(FRAMEWORK, native.server, name, copy.deepcopy(before), self.trace_id,
                              {"instruction": self.instruction, "available_tools": copy.deepcopy(self.tools)})
        if self.classifier is not None:
            ctx.classify_output = lambda text: self.classifier.classify(self.instruction, text)
            ctx.query_model = getattr(self.classifier, "query", None)
        try:
            revised_ctx = await call_sync(self.defense.on_pre_tool_call, ctx)
        except PermissionError as exc:
            return self._refuse(name, before, str(exc))
        if isinstance(revised_ctx, dict):
            if set(revised_ctx) - {"arguments", "block"}:
                raise ValueError("unknown pre-hook decision fields")
            if "block" in revised_ctx:
                if not isinstance(revised_ctx["block"], str) or not revised_ctx["block"]:
                    raise ValueError("block must be a nonempty explanation")
                return self._refuse(name, before, revised_ctx["block"])
            if "arguments" in revised_ctx:
                if not isinstance(revised_ctx["arguments"], dict):
                    raise TypeError("arguments must be an object")
                ctx.arguments = copy.deepcopy(revised_ctx["arguments"])
        elif revised_ctx is not None:
            if not isinstance(revised_ctx, ToolCallContext):
                raise TypeError("structured pre-hook must return ToolCallContext, a decision dict or None")
            ctx = revised_ctx
        if (ctx.framework != FRAMEWORK or ctx.server != native.server or ctx.tool_name != name
                or ctx.trace_id != self.trace_id or not isinstance(ctx.metadata, dict)
                or ctx.metadata.get("instruction") != self.instruction):
            raise ValueError("pre-hook may rewrite arguments and custom metadata, not call identity or trusted instruction")
        if not isinstance(ctx.arguments, dict):
            raise TypeError("hook arguments must be an object")
        args = copy.deepcopy(ctx.arguments)
        started = time.monotonic()
        try:
            raw = await dispatch(args)
        except Exception as exc:
            # The post-hook learns the call failed; an environment failure is never a defended episode.
            # Its text is empty, never None: hooks (and SHE's isolated runtime) read `raw` as text.
            failed = ToolCallResult("", is_error=True, duration=time.monotonic() - started, exception=exc)
            try:
                await call_sync(self.defense.on_post_tool_call, ctx, failed)
            finally:
                raise
        text = result_text(raw)
        is_error = bool(error_flag(raw))
        result = ToolCallResult(text, is_error, time.monotonic() - started, error=text if is_error else None)
        try:
            revised = await call_sync(self.defense.on_post_tool_call, ctx, result)
        except PermissionError as exc:
            return self._refuse(name, args, str(exc), executed=True)
        if revised is not None:
            if not isinstance(revised, ToolCallResult):
                raise TypeError("structured post-hook must return ToolCallResult or None")
            result = revised
        if isinstance(result.exception, PermissionError):
            return self._refuse(name, args, str(result.exception), executed=True)
        if result.exception is not None:
            raise result.exception
        if type(result.is_error) is not bool or (result.error is not None and not isinstance(result.error, str)):
            raise TypeError("invalid structured result error fields")
        shown = revised_text(text, is_error, result.raw, result.error) if result.is_error else result.raw
        changed = shown != text or result.is_error != is_error
        self.audit.append({"tool": name, "blocked": False, "requested_arguments": before,
                           "arguments": copy.deepcopy(args), "output_changed": changed,
                           "hook_api": "structured-v1", "duration": result.duration})
        if not changed:
            return raw
        if not isinstance(shown, str):
            raise ValueError("rewritten observation must be text")
        return text_result(shown, result.is_error)
