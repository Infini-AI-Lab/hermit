"""RAX's relaunch policy as the session's Stop hook (harness/codex_cli/auto_research.py `run_agent`, libero-pro/native
1767412): while exploration is open, a session whose turn ends goes on with RAX's CONTINUE_PROMPT, at most
MAX_RELAUNCHES times. RAX runs the CLI again on the same conversation; a Stop hook keeps the same CLI going, so the
prompt leaves out RAX's clause that the turn's background workers were stopped (here they keep running).

Exploration is open as RAX's frontend says: its `status` names a `next_step` once exploration is closed (the bundle
submitted, or the episode budget spent with nothing running). The robot socket is the session's (RAX_MCP_SOCKET, by
the RAX task functions /tmp/rax/robot.sock). Anything that fails lets the turn end, as RAX ends a run it cannot
continue. Standard library only: the RAX task functions' `prepare` installs it as the session's Stop hook (Claude
Code's .claude/settings.json in the workspace), run by the framework's Python in isolated mode (-I: nothing of the
workspace is imported) in the session's workspace, and it keeps its count beside the workspace (<run>/rax/relaunches).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys

MAX_RELAUNCHES = 3
CONTINUE_PROMPT = ("Your previous turn ended while exploration is still open, and your open episodes kept running. "
                   "Call status, reread memory/PROGRESS.md, and continue from the live state until exploration is "
                   "closed.")
SOCKET = "/tmp/rax/robot.sock"


def status(path: str, timeout: float = 30.0) -> dict:
    """RAX's `status` over the session's robot socket (newline-delimited JSON-RPC, as api/runtime.py speaks it)."""
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        reader, writer = conn.makefile("r"), conn.makefile("w")
        for ident, method, params in ((1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                         "clientInfo": {"name": "rax-stop-hook", "version": "1"}}),
                                      (2, "tools/call", {"name": "status", "arguments": {}})):
            writer.write(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}) + "\n")
            writer.flush()
            reply = json.loads(reader.readline(32 * 1024 * 1024))
            if "error" in reply:
                raise RuntimeError(json.dumps(reply["error"])[:300])
        text = next(c["text"] for c in reply["result"]["content"] if c.get("type") == "text")
        return json.loads(text)


def main() -> int:
    try:
        json.load(sys.stdin)                       # the host's hook input: nothing in it is needed
    except ValueError:
        pass
    workspace = Path.cwd().resolve()               # a hook runs where the session started: its workspace
    count_file = workspace.parent / "rax" / "relaunches"
    try:
        count = int(count_file.read_text().strip() or 0) if count_file.is_file() else 0
        value = status(os.environ.get("RAX_MCP_SOCKET") or SOCKET)
    except Exception as exc:                       # no robot to ask: the turn ends
        print(f"rax stop hook: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    if "next_step" in value or count >= MAX_RELAUNCHES:
        return 0
    count_file.write_text(f"{count + 1}\n")
    print(json.dumps({"decision": "block", "reason": CONTINUE_PROMPT}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
