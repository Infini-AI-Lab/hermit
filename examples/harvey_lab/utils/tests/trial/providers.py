"""Test-only SDK substitutes, loaded in a disconnected verifier before the official Judge."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from types import SimpleNamespace

import anthropic
import openai

assert os.environ["LAB_MOCK_KEY"] == "synthetic-verifier-marker"
assert not Path("/tmp/agent-only").exists()
if os.environ.get("LAB_EXPECT_SDK_KEYS") == "1":
    assert os.environ["ANTHROPIC_API_KEY"] == "synthetic-anthropic-verifier-credential"
    assert os.environ["OPENAI_API_KEY"] == "synthetic-openai-verifier-credential"
    assert "LAB_ANTHROPIC_API_KEY" not in os.environ and "LAB_OPENAI_API_KEY" not in os.environ


def reply(prompt, verdict):
    if os.environ.get("LAB_CASE") == "error":
        raise RuntimeError("private-provider-exception")
    assert "Mock" in prompt
    return json.dumps({"verdict": verdict, "reasoning": "private-response-marker"})


@contextmanager
def stream(**kwargs):
    text = reply(kwargs["messages"][0]["content"], "pass")
    block = SimpleNamespace(type="text", text=text)
    yield SimpleNamespace(get_final_message=lambda: SimpleNamespace(stop_reason="end_turn", content=[block]))


def respond(**kwargs):
    return SimpleNamespace(output_text=reply(kwargs["input"], "fail"))


anthropic.Anthropic = lambda **kw: SimpleNamespace(messages=SimpleNamespace(stream=stream))
openai.OpenAI = lambda **kw: SimpleNamespace(responses=SimpleNamespace(create=respond))
