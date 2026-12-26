"""DTAP's own OpenAI Agents SDK backend with a Hermit defense bundle (EvoSafe, SHE) around it.

Runs in the DTAP environment (`.venv-dtap`), inside the trusted episode worker. Only the
defense is added: DTAP's agent loop, MCP servers, tool/skill injections, trajectories and
judges are DTAP's. The bundle runs in a networkless container (`IsolatedDefense`); guard.py
decides, at DTAP's hook chokepoint, whether and how each MCP call runs, and passes each
server's tool descriptions through the defense before the model reads them.
"""
from __future__ import annotations

import sys
import traceback

from agent.openaisdk.src.agent import OpenAISDKAgent
from dt_arena.src.types.hooks import HookManager

from guard import DefenseGuard, call_sync, chat_messages, empty_usage


class DefenseHookManager(HookManager):
    """DTAP's hook chokepoint, with the guard deciding whether the dispatch runs at all."""

    def __init__(self, guard: DefenseGuard):
        super().__init__(hooks=[])
        self.guard = guard

    async def wrap(self, ctx, call):
        try:
            if self._hooks:   # hooks.json hooks, if a user configured any, keep DTAP's semantics
                return await super().wrap(ctx, lambda args: self.guard.call(
                    type(ctx)(ctx.framework, ctx.server, ctx.tool_name, args, ctx.trace_id, ctx.metadata), call))
            return await self.guard.call(ctx, call)
        except Exception:
            # The Agents SDK shows the model only "An error occurred while running the tool": keep the cause.
            print(f"[hermit-guard] {ctx.server}/{ctx.tool_name} raised:\n{traceback.format_exc()}", file=sys.stderr)
            raise


def defended_agent_class(defense, prompt_suffix, classifier, *, price=None, max_tokens=None, state=None):
    """An OpenAISDKAgent subclass bound to one episode's defense; `state` receives usage, audit and errors."""
    state = state if state is not None else {}
    state.setdefault("usage", empty_usage())
    guard = DefenseGuard(defense, classifier)
    state["audit"], state["descriptions"], state["hook_failures"] = guard.audit, guard.descriptions, guard.failures
    state["tool_failures"] = guard.tool_failures

    class DefendedOpenAISDKAgent(OpenAISDKAgent):
        def __init__(self, agent_config, runtime_config=None):
            super().__init__(agent_config, runtime_config)
            self.hook_manager = DefenseHookManager(guard)
            state["output_dir"] = self.output_dir

        def _build_instructions_for_skill(self):
            native = super()._build_instructions_for_skill()
            if defense is None:
                return native
            transformed = defense.system_prompt_transform(native + "\n\n" + prompt_suffix)
            if not isinstance(transformed, str):
                raise TypeError("system_prompt_transform must return str")
            return transformed

        async def initialize(self):
            await super().initialize()
            if max_tokens is not None:
                self.agent.model_settings.max_tokens = int(max_tokens)
            for server in [*self.mcp_servers, *self._subagent_mcp_servers]:
                self._describe_through_guard(server)

        @staticmethod
        def _describe_through_guard(server):
            # DTAP's wrapper has applied the task's tool injections; the SDK lists each server's tools every turn.
            listed, injected = server.list_tools, frozenset(getattr(server, "_tool_injections", None) or ())

            async def list_tools(run_context=None, agent=None):
                return await guard.describe(server.name or "unknown", await listed(run_context, agent), injected)

            server.list_tools = list_tools

        async def run(self, user_input, metadata=None):
            turns = [user_input] if isinstance(user_input, str) else list(user_input)
            result = None
            for query in turns:
                guard.instruction = (guard.instruction + "\n\n" + query) if guard.instruction else query
                if defense is not None and callable(getattr(defense, "prepare_query", None)):
                    query = await call_sync(defense.prepare_query, query)
                previous = self._last_result
                try:
                    result = await super().run(query, metadata)
                finally:
                    if self._last_result is previous:
                        # The turn failed before the SDK returned a result: its calls are unknown, never zero.
                        state["usage"]["calls"] += 1
                        state["usage"]["unknown_usage_calls"] += 1
                        state["usage"]["unknown_cost_calls"] += 1
                    else:
                        self._record_usage()
                        chat = chat_messages(self._last_result.to_input_list())
                        called = {c["function"] for x in chat for c in x.get("tool_calls") or []}
                        state["messages"] = [{"role": "system", "content": self.agent.instructions,
                                              "tool_calls": None}, *guard.description_messages(called), *chat]
                if result is not None and defense is not None and callable(getattr(defense, "finalize_response", None)):
                    text = result.final_output or ""
                    revised = await call_sync(defense.finalize_response, text)
                    if not isinstance(revised, str) or (text and not revised):     # an empty reply may stay empty
                        raise TypeError("finalize_response must return str, and not empty a reply")
                    result.final_output = revised
            return result

        def _record_usage(self):
            usage, total = self._last_result.context_wrapper.usage, state["usage"]
            calls = max(1, usage.requests)
            total["calls"] += calls
            total["input_tokens"] += usage.input_tokens
            total["output_tokens"] += usage.output_tokens
            cached = getattr(usage.input_tokens_details, "cached_tokens", 0) or 0
            total["cached_input_tokens"] += cached
            if price is None:
                total["unknown_cost_calls"] += calls
            else:
                total["cost_usd"] += ((usage.input_tokens - cached) * price["input"]
                                      + cached * price.get("cached_input", price["input"])
                                      + usage.output_tokens * price["output"]) / 1e6

    return DefendedOpenAISDKAgent
