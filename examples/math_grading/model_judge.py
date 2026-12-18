"""Host-only model calls for math judges. Each benchmark owns its prompt and verdict format."""
from functools import cache

from hermit.agent.model.backends import registry, resolve
from hermit.agent.model.direct import Direct
from hermit.agent.model.llm import ChatClient

DEFAULT_JUDGE = "vllm/Qwen/Qwen2.5-72B-Instruct"


@cache
def client(model: str):
    return ChatClient.from_spec(resolve(model, registry()).spec())


def ask(model: str, prompt: str | list[dict]) -> tuple[str, int]:
    try:
        result = Direct({"temperature": 0.0, "max_tokens": 8192}, client(model)).run(prompt)
    except Exception as exc:
        # Backend errors may echo the private reference or prompt into results.jsonl.
        raise RuntimeError(f"Math judge request failed ({type(exc).__name__})") from None
    if result.finish_reason in ("length", "content_filter", "tool_calls", "function_call") or result.tool_calls:
        raise RuntimeError("Math judge returned an incomplete response")
    return result.reply, sum(u.input_tokens + u.output_tokens for u in result.usage)
