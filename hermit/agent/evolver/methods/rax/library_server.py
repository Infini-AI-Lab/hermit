"""skill_library_merge: RAX's harness tool of that name (services/controller/frontend.py, real/rainbow 36c926c), served
to the session as an MCP server of its own beside RAX's frontend, in the task sandbox. RAX's frontend offers it when the
workspace has a clone of the skill library (skill-library/.git), and answers it with RAX's `merge` of the session's
branch into the library's main (upstream/skill_library.py, through library.merge): `merged: true` with the merged
commit, or the format and evidence `problems` to fix, or the `conflicts` to resolve. The tool's name, description,
schema, refusal and replies are RAX's, its errors too (RAX's public_failure at the tool's stage, services/controller/
errors.py: the whole message, an unexpected error's innermost frames, no URL, host directory or credential); the MCP
exchange is RAX's frontend's (newline-delimited JSON-RPC on stdio).

The library repository is this session's (<run>/rax/library/<robot>, made by the RAX task functions' `prepare` and
named in <run>/rax/session.json); what the session merged reaches the adapter through the rax Evolver, which runs the
same merge again (merge.py). The RAX task functions start it, in the session's MCP configuration (actor.py):

    <framework python> -m hermit.agent.evolver.methods.rax.library_server --workspace <workspace>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import traceback

PROTOCOL_VERSION = "2025-06-18"                      # RAX's frontend's
NAME = "skill_library_merge"
STAGE = "validation"                                 # RAX's frontend's stage of a skill_library_merge call
MAX_REASON = 8000                                    # RAX's errors.py
TOOL = {"name": NAME,
        "description": "Merge your session branch of the skill library (the clone in skill-library/) into the "
                       "library's main, so later sessions get your skills. Only committed changes count (git add, git "
                       "commit first). The harness checks the format and evidence of every skill you changed (see the "
                       "continual-learning skill) and merges; it returns problems to fix, or conflicts to resolve by "
                       "merging origin/main, or the merged commit.",
        "inputSchema": {"type": "object", "properties": {
            "message": {"type": "string", "maxLength": 500,
                        "description": "What this merge adds or changes, one line."}},
            "required": ["message"], "additionalProperties": False}}


def session(workspace: Path) -> dict:
    """The session's library record (<run>/rax/session.json): its name and library repository."""
    record = json.loads((workspace.parent / "rax" / "session.json").read_text())
    if not record.get("repository") or not record.get("name"):
        raise ValueError("this RAX session has no skill library (it ran without the rax adapter)")
    return record


def failure(exc: BaseException, stage: str = STAGE) -> dict:
    """RAX's public_failure of a skill_library_merge call (real/rainbow 36c926c services/controller/errors.py, at the
    frontend's stage of the call): an expected refusal's message alone, anything else with its innermost frames; URLs,
    the host's directories and credentials removed."""
    reason = str(exc) or type(exc).__name__
    if not isinstance(exc, (ValueError, PermissionError)) and exc.__traceback__ is not None:
        frames = traceback.extract_tb(exc.__traceback__)[-4:]
        reason += "\nTraceback (innermost last):\n" + "\n".join(f"  {f.filename}:{f.lineno} in {f.name}"
                                                                  for f in frames)
    reason = re.sub(r"https?://\S+", "[redacted URL]", reason)
    reason = re.sub(r"(?<![\w.])/(?:[^\s,;\]\)\"\'/]+/)+", "", reason)
    reason = re.sub(r"(?i)(bearer\s+|(?:api[_-]?key|authorization|token)\s*[=:]\s*)[^\s,;]+", r"\1[redacted]", reason)
    reason = re.sub(r"\bsk-[A-Za-z0-9_-]+", "[redacted key]", reason)
    if len(reason) > MAX_REASON:
        reason = reason[:MAX_REASON // 4] + "\n...\n" + reason[-(MAX_REASON * 3 // 4):]
    return {"type": type(exc).__name__, "operation": NAME, "stage": stage, "reason": reason}


def call(workspace: Path, arguments: dict) -> dict:
    """RAX's handler: one-line message only, then RAX's merge of the session's branch."""
    from hermit.agent.evolver.methods.rax import library

    if not isinstance(arguments, dict):
        raise ValueError("Arguments must be an object")
    if set(arguments) - {"message"} or not str(arguments.get("message", "")).strip():
        raise ValueError("skill_library_merge takes message (one line)")
    record = session(workspace)
    return library.merge(Path(record["repository"]), str(record["name"]), workspace, str(arguments["message"]))


def handle(workspace: Path, request) -> dict | None:
    """One JSON-RPC request, as RAX's frontend answers it (`handle`, `call`); None for a notification."""
    if not isinstance(request, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    ident = request.get("id")
    try:
        if request.get("jsonrpc") != "2.0":
            raise ValueError("Invalid JSON-RPC")
        method = request.get("method")
        if method == "initialize":
            result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "skill_library", "version": "1.0"}}
        elif isinstance(method, str) and method.startswith("notifications/"):
            return None
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [TOOL]}
        elif method == "tools/call":
            params = request.get("params") or {}
            if params.get("name") != NAME:
                raise PermissionError("Unknown tool")
            arguments, stage = params.get("arguments", {}), "request"
            try:
                if not isinstance(arguments, dict):         # RAX's frontend refuses it first, at the request stage
                    raise ValueError("Arguments must be an object")
                stage = STAGE
                value = call(workspace, arguments)
                result = {"content": [{"type": "text", "text": json.dumps(value, allow_nan=False)}]}
            except Exception as exc:  # the agent's error to read, as RAX's frontend returns one
                error = failure(exc, stage)
                result = {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": error})}]}
        else:
            raise PermissionError("Unsupported method")
        return {"jsonrpc": "2.0", "id": ident, "result": result}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32000, "message": f"{type(exc).__name__}: {exc}"}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workspace", type=Path, required=True, help="the session's workspace")
    args = ap.parse_args(argv)
    workspace = args.workspace.resolve()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(workspace, request)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
