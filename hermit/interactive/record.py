"""Native callbacks. Executed by path with isolated Python, without importing the user's project."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import time


def relative_file(name: str) -> bool:
    path = Path(name)
    return bool(path.parts) and not path.is_absolute() and ".." not in path.parts and str(path) == name


def snapshot(target: Path, meta: dict) -> None:
    root = Path(meta["cwd"])
    for name in meta["files"]:
        source = root / name
        if not relative_file(name) or not source.exists():
            continue
        # Check again after the agent runs. It may have replaced an output or parent with a symlink.
        if not source.is_file() or source.resolve() != source:
            print(f"hermit: skipping non-regular file or link {source}", file=sys.stderr)
            continue
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)


def _rows(path: Path):
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def _codex_tools(thread: str, turn: str):
    """Only use the notified turn. A resumed thread may contain unrelated, unrecorded work."""
    if not turn or not re.fullmatch(r"[a-fA-F0-9-]{36}", thread):
        return
    home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    path = next((home / "sessions").glob(f"*/*/*/rollout-*-{thread}.jsonl"), None)
    if not path:
        return
    active = False
    for row in _rows(path):
        item = row.get("payload") or {}
        kind = item.get("type")
        if row.get("type") == "turn_context" or kind == "task_started":
            active = item.get("turn_id") == turn
        if kind == "task_complete":
            active = False
        if active and row.get("type") == "response_item":
            if kind in ("function_call", "custom_tool_call"):
                yield {"kind": "tool", "name": item.get("name"), "call_id": item.get("call_id"),
                       "input": item.get("arguments", item.get("input"))}
            elif kind in ("function_call_output", "custom_tool_call_output"):
                yield {"kind": "result", "call_id": item.get("call_id"), "output": item.get("output")}


def codex(data: dict):
    if data.get("type") != "agent-turn-complete":
        return
    prompts = data.get("input-messages", [])
    # Codex 0.180 sends the TUI's automatic title request as a second, synthetic thread.
    if len(prompts) == 1 and prompts[0].startswith("Generate a concise, single-line task title") and \
            "\n\nUser prompt:\n" in prompts[0]:
        return
    for text in prompts:
        yield {"kind": "user", "text": text}
    try:
        yield from _codex_tools(data.get("thread-id", ""), data.get("turn-id", ""))
    except (OSError, AttributeError, TypeError):
        pass  # Rollout formats vary. The notification owns the prompt and reply.
    yield {"kind": "assistant", "text": data.get("last-assistant-message") or ""}


def _last_reply(path: Path, prompt: str) -> str:
    # Copilot and older Claude Code releases omit last_assistant_message from Stop.
    reply, current = "", False
    for row in _rows(path):
        if row.get("isSidechain"):
            continue
        if row.get("type") == "user.message":
            reply, current = "", row["data"].get("content") == prompt
        if current and row.get("type") == "assistant.message":
            reply = row["data"].get("content", "")
        message = row.get("message") or {}
        if row.get("type") == "user" and isinstance(message.get("content"), str):
            reply, current = "", message["content"] == prompt
        if current and row.get("type") == "assistant":
            for block in message.get("content", []):
                if isinstance(block, dict) and block.get("type") == "text":
                    reply = block["text"]
    return reply


def hooks(data: dict, directory: Path):
    name = data.get("hook_event_name")
    if name == "UserPromptSubmit":
        yield {"kind": "user", "text": data["prompt"]}
    elif name in ("PostToolUse", "PostToolUseFailure"):
        yield {"kind": "tool", "name": data.get("tool_name"), "input": data.get("tool_input"),
               "output": data.get("tool_response", data.get("tool_result", data.get("error"))),
               "failed": name == "PostToolUseFailure"}
    elif name == "Stop":
        text = data.get("last_assistant_message")
        if not text and data.get("transcript_path") and (directory / "events.jsonl").exists():
            prompts = [e["text"] for e in _rows(directory / "events.jsonl")
                       if e["kind"] == "user" and e["thread"] == data.get("session_id")]
            # Stop can precede the flush to disk in Claude Code 2.1.34.
            deadline = time.monotonic() + 0.6
            while prompts and time.monotonic() < deadline:
                try:
                    text = _last_reply(Path(data["transcript_path"]), prompts[-1])
                except OSError:
                    pass
                if text:
                    break
                time.sleep(0.05)
        yield {"kind": "assistant", "text": text or ""}


def main(directory: Path, notification: str | None = None):
    meta = json.loads((directory / "session.json").read_text())
    data = json.loads(notification) if notification else json.load(sys.stdin)
    timestamp = time.time_ns()
    fields = {"time_ns": timestamp, "thread": data.get("thread-id", data.get("session_id")),
              "turn": data.get("turn-id", data.get("turn_id")), "cwd": data.get("cwd")}
    events = []
    for event in codex(data) if notification else hooks(data, directory):
        if event["kind"] == "assistant" and meta["files"]:
            event["snapshot"] = f"turns/{timestamp}"
            snapshot(directory / event["snapshot"], meta)
        events.append(json.dumps({**fields, **event}) + "\n")
    if events:
        with (directory / "events.jsonl").open("a") as stream:
            stream.write("".join(events))


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), *sys.argv[2:])
    except (ValueError, KeyError, TypeError, OSError) as error:
        # A recording failure must never veto a tool call or force another agent turn.
        print(f"hermit: cannot save event ({error})", file=sys.stderr)
