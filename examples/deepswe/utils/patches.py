"""The patch `python -m hermit.harbor.dataset prepare` runs on DeepSWE's tasks (benchmark.yaml: dataset.patch), on a
download and again on a reuse. It keeps Hermit's harness out of what DeepSWE grades.

DeepSWE grades the agent's commits: once the agent stopped, each task's `[[verifier.collect]]` command writes
`git diff --binary <base commit> HEAD` in the agent's container as `/logs/artifacts/model.patch`, and the verifier, in
a container of its own, applies that patch to the pristine repository and runs the hidden tests. The instruction ends
"commit everything when you are done", so an agent that does (`git add -A && git commit`) commits whatever is in the
repository, Hermit's deployment of the adapter included: the adapter's folder `hermit/<id>/`, the context it puts in
AGENTS.md (Codex) or CLAUDE.md (Claude Code), the CLI's settings, skills and roles (`.codex/`, `.claude/`,
`.mcp.json`), the deployment's record (`.hermit-deploy.json`, which names this machine's paths) and the tools' audit
(`tool-calls.jsonl`), all at the repository's root (hermit.hosts.codex, hermit.hosts.claude_code), and the audit and
state an adapter's hooks keep there (`.hermit-hooks/`, hook_runner.LOGS_DIR). An arm with an adapter would then be
graded on a tree with those files and an arm with none without them. The patch adds a pathspec to each collect command that leaves them out (`DEPLOYED`); no task's reference
solution or test patch touches any of them. Everything else (the instruction, the images, the verifier, the grader) is
DeepSWE's.
"""
from __future__ import annotations

from pathlib import Path
import re

DEPLOYED = ("hermit", "AGENTS.md", "CLAUDE.md", ".codex", ".claude", ".mcp.json", ".hermit-deploy.json",
            ".hermit-hooks", "tool-calls.jsonl")
EXCLUDE = " -- . " + " ".join(f"':(exclude){p}'" for p in DEPLOYED)
# the collect command as published: its diff of the agent's commits, then where it writes it
PUBLISHED = re.compile(r'^(command = "cd /app && mkdir -p /logs/artifacts && git config --global --add safe\.directory '
                       r'/app && git diff --binary [0-9a-f]{7,40} HEAD)( > /logs/artifacts/model\.patch")$', re.M)
MARK = "# Hermit's patch (examples/deepswe/utils/patches.py): Hermit's deployment of the adapter is not the agent's change"


def _toml(text: str) -> str | None:
    """The task.toml whose collect command leaves Hermit's deployment out; None when it already does."""
    if MARK in text and EXCLUDE in text:
        return None
    found = PUBLISHED.findall(text)
    if len(found) != 1 or text.count("[[verifier.collect]]") != 1:
        raise ValueError("not the task.toml this patch knows: not one [[verifier.collect]] with the published command")
    out = PUBLISHED.sub(lambda m: m.group(1) + EXCLUDE + m.group(2), text)
    return out.replace("[[verifier.collect]]", MARK + "\n[[verifier.collect]]", 1)


def exclude_deployment(tasks: Path) -> str:
    """Every task's collect command without Hermit's deployment; what was done. Idempotent: a task already patched is
    left as it is. A task in neither form is refused, with no task changed, so that someone reads it first."""
    tasks = Path(tasks)
    files = sorted(tasks.glob("*/task.toml"))
    if not files:
        raise ValueError(f"no */task.toml under {tasks}: not DeepSWE's tasks")
    edits, already = [], 0
    for path in files:
        try:
            new = _toml(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}; read it before running the tasks") from None
        if new is None:
            already += 1
        else:
            edits.append((path, new))
    for path, text in edits:
        path.write_text(text, encoding="utf-8")
    return f"collect without Hermit's deployment: {len(edits)} patched, {already} already patched"
