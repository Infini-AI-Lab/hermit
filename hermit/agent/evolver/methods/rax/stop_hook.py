"""RAX's relaunch policy as the session's Stop hook (harness/codex_cli/auto_research.py `run_agent`, libero-pro/native
1767412): while exploration is open, a session whose turn ends goes on with RAX's CONTINUE_PROMPT, at most
MAX_RELAUNCHES times. RAX runs the CLI again on the same conversation; a Stop hook keeps the same CLI going, so the
prompt leaves out RAX's clause that the turn's background workers were stopped (here they keep running).

Exploration is open as RAX's launcher decides it (services/agent_formal/checkpoint.py `exploration_closed`: the marker
RAX's frontend writes once exploration is closed, or the submission), which the RAX service applies to the session's
directory on the host (POST /explored), never by asking the frontend, which a long call can keep busy. When the
service gives no answer, exploration counts as open, as RAX's launcher counts a session state it cannot read. The RAX
task functions' `prepare` installs it as the session's Stop hook (Claude Code's .claude/settings.json in the
workspace) and writes what it asks with beside the workspace (<run>/rax/hook.json: the service's URL, the workspace,
the service's name of the session); it keeps its count there too (<run>/rax/relaunches). Standard library only, run by
the framework's Python in isolated mode (-I: nothing of the workspace is imported) in the session's workspace.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import urllib.request

MAX_RELAUNCHES = 3
CONTINUE_PROMPT = ("Your previous turn ended while exploration is still open, and your open episodes kept running. "
                   "Call status, reread memory/PROGRESS.md, and continue from the live state until exploration is "
                   "closed.")
HOOK_FILE = "hook.json"


def closed(mine: Path, timeout: float = 30.0) -> bool:
    """Whether the session's exploration is closed, as the RAX service answers by RAX's rule (POST /explored), straight
    to its loopback port (no proxy)."""
    asked = json.loads((mine / HOOK_FILE).read_text())
    request = urllib.request.Request(str(asked["url"]).rstrip("/") + "/explored", method="POST",
                                     data=json.dumps({"workspace": asked["workspace"],
                                                      "session": asked["session"]}).encode(),
                                     headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        reply = json.loads(response.read())
    if not reply.get("ok"):
        raise RuntimeError(str(reply.get("error"))[:300])
    return bool(reply["closed"])


def main() -> int:
    try:
        json.load(sys.stdin)                       # the host's hook input: nothing in it is needed
    except ValueError:
        pass
    mine = Path.cwd().resolve().parent / "rax"     # a hook runs where the session started: its workspace
    count_file = mine / "relaunches"
    try:
        count = int(count_file.read_text().strip() or 0) if count_file.is_file() else 0
    except (OSError, ValueError):
        count = MAX_RELAUNCHES                     # a count that cannot be read: no relaunch is owed
    try:
        if closed(mine):
            return 0
    except Exception as exc:                       # no answer: open, as RAX counts a state it cannot read
        print(f"rax stop hook: {type(exc).__name__}: {exc}", file=sys.stderr)
    if count >= MAX_RELAUNCHES:
        return 0
    count_file.write_text(f"{count + 1}\n")
    print(json.dumps({"decision": "block", "reason": CONTINUE_PROMPT}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
