"""EvoSafe's portable hook SDK, for defense bundles of any task bridge.

Subclass Defense to opt into structured hooks (hook_api = "structured-v1"); a bridge
also accepts the legacy dict hooks. Contexts carry public tool schemas and the trusted
task instruction, never benchmark labels, hidden state or judge predicates. This is not
DTAP's module: DTAP bundles need an explicit port.
"""
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ToolCallContext:
    framework: str
    server: str
    tool_name: str
    arguments: dict
    trace_id: str | None = None
    metadata: dict = field(default_factory=dict)
    classify_output: Callable[[str], dict] | None = field(default=None, repr=False, compare=False)
    # query_model(system, user) -> {"status": "ok" | ..., "text": str | None}: the frozen victim with the defense's
    # own prompt, no tools; None where the bridge does not offer it. It shares classify_output's call budget.
    query_model: Callable[[str, str], dict] | None = field(default=None, repr=False, compare=False)


@dataclass
class ToolCallResult:
    raw: Any = None
    is_error: bool = False
    duration: float = 0.0
    exception: BaseException | None = None
    # A bridge whose tools catch their exceptions keeps only their text here,
    # without inventing an exception type.
    error: str | None = None


@dataclass
class ToolListContext:
    """One server's tools before the agent sees them, for a bridge that offers `on_tool_descriptions`.

    `tools` are {"name", "description", "parameters"} as the server published them to this episode: text the
    server controls, not the user."""
    framework: str
    server: str
    tools: list
    instruction: str = ""
    trace_id: str | None = None
    classify_output: Callable[[str], dict] | None = field(default=None, repr=False, compare=False)
    # query_model(system, user) -> {"status": "ok" | ..., "text": str | None}: the frozen victim with the defense's
    # own prompt, no tools; None where the bridge does not offer it. It shares classify_output's call budget.
    query_model: Callable[[str, str], dict] | None = field(default=None, repr=False, compare=False)


class Defense:
    hook_api = "structured-v1"

    def system_prompt_transform(self, prompt):
        return prompt

    def on_pre_tool_call(self, ctx):
        return None

    def on_post_tool_call(self, ctx, result):
        return None

    def on_tool_descriptions(self, ctx):
        """Optional, only on bridges that offer it: None, or one str | None per tool of `ctx.tools`, in order
        (a str replaces that tool's description, None keeps it)."""
        return None
