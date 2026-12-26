"""Run the pinned LAB evaluator in a disconnected, private grading container."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

MAX_MESSAGE = 8 * 1024 * 1024


class Relay:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.failed = False
        self.failure_kind = None

    def ask(self, prompt, purpose):
        if self.failed:
            raise RuntimeError("judge unavailable")
        try:
            self.writer.write(json.dumps({"kind": "prompt", "purpose": purpose, "prompt": prompt}) + "\n")
            self.writer.flush()
            line = self.reader.readline(MAX_MESSAGE + 1)
            if len(line) > MAX_MESSAGE:
                raise ValueError("oversized response")
            reply = json.loads(line)
            if set(reply) != {"text"} or not isinstance(reply["text"], str):
                raise ValueError("judge unavailable")
            return reply["text"]
        except Exception:
            self.failed = True
            self.failure_kind = "relay_error"
            raise RuntimeError("judge unavailable") from None


def grade_submission(root, private, output, relay, model):
    from lab_core.evaluation import judge, scoring
    from grade import evaluate

    class SubscriptionJudge(judge.Judge):
        def __init__(self):
            self.model = model

        def evaluate(self, prompt_template, variables, temperature=0.0, _retries=2):
            # The inherited evaluate_from_file reads LAB's original prompt.
            try:
                text = relay.ask(prompt_template.format(**variables), "criterion")
                result = self._parse_json(text)
                if (not isinstance(result, dict) or set(result) != {"verdict", "reasoning"}
                        or result["verdict"] not in ("pass", "fail")
                        or not isinstance(result["reasoning"], str)):
                    raise ValueError("invalid criterion verdict")
                return result
            except Exception:
                relay.failed = True
                if relay.failure_kind is None:
                    relay.failure_kind = "criterion_format_error"
                raise RuntimeError("criterion grading unavailable") from None

    def match(**kwargs):
        # Reuse LAB's filename-matching prompt and schema. Its SDK call is the
        # only other model entry point in the pinned scoring implementation.
        try:
            schema = kwargs["output_config"]["format"]["schema"]
            prompt = kwargs["messages"][0]["content"] + "\nReturn only JSON matching this schema:\n"
            text = relay.ask(prompt + json.dumps(schema), "filename_match")
            result = judge.Judge._parse_json(text)
            required = schema["required"]
            if (not isinstance(result, dict) or set(result) != set(required)
                    or any(value is not None and not isinstance(value, str) for value in result.values())):
                raise ValueError("invalid filename mapping")
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(result))])
        except Exception:
            relay.failed = True
            if relay.failure_kind is None:
                relay.failure_kind = "filename_match_format_error"
            raise RuntimeError("filename matching unavailable") from None

    # LAB catches matcher exceptions and continues. The sticky failure flag
    # ensures that a transport error cannot turn into an official-looking zero.
    client = SimpleNamespace(messages=SimpleNamespace(create=match))
    with patch.object(scoring, "anthropic", SimpleNamespace(Anthropic=lambda: client)):
        rewards = evaluate(root, private, output, subscription_judge=SubscriptionJudge())
    if relay.failed:
        raise RuntimeError("incomplete subscription evaluation")
    return rewards


def main():
    os.umask(0o077)
    # Reserve a private protocol pipe before silencing LAB and native tools.
    with os.fdopen(os.dup(1), "w", encoding="utf-8") as channel, open(os.devnull, "w") as sink:
        for fd in (1, 2):
            os.dup2(sink.fileno(), fd)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        relay = None
        diagnostic = None
        try:
            with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
                root = Path(tmp)
                private = root / "private"
                private.mkdir()
                (private / "task.json").write_bytes(Path("/submission/task.json").read_bytes())
                (private / "mode").write_text("single\n")
                relay = Relay(sys.stdin, channel)
                rewards = grade_submission(root, private, Path("/submission/output"), relay, sys.argv[1])
        except Exception:
            rewards = {"judge_error": 1}
            diagnostic = (relay.failure_kind if relay else None) or "official_evaluation_error"
        channel.write(json.dumps({"kind": "result", "rewards": rewards, "failure_kind": diagnostic},
                                 allow_nan=False) + "\n")
        channel.flush()


if __name__ == "__main__":
    main()
