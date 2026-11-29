"""RAX's relaunch policy as the session's Stop hook (harness/codex_cli/auto_research.py `run_agent`, libero-pro/native
1767412): while exploration is open, a session whose turn ends goes on with RAX's CONTINUE_PROMPT, at most
MAX_RELAUNCHES times, and with the note RAX's launcher adds to a run's prompt when episodes ended uncharged
(services/exploration/pool.py report_refunds, which the service runs). RAX runs the CLI again on the same
conversation; a Stop hook keeps the same CLI going, so the prompt leaves out RAX's clause that the turn's background
workers were stopped (here they keep running).

Exploration is open as RAX's launcher decides it (services/agent_formal/checkpoint.py `exploration_closed`: the marker
RAX's frontend writes once exploration is closed, or the submission), which the RAX service applies to the session's
directory on the host (POST /explored), never by asking the frontend, which a long call can keep busy. When the
service gives no answer, exploration counts as open, as RAX's launcher counts a session state it cannot read. The RAX
task functions' `prepare` installs it as the session's Stop hook (Claude Code's .claude/settings.json in the
workspace), with the run's RAX directory as its argument, and writes what it asks with there (<run>/rax/hook.json:
the service's URL, the workspace, the service's name of the session); it keeps its count there too
(<run>/rax/relaunches). The directory is named, never found from where the hook runs: Claude Code runs a hook in the
shell's current directory, which follows the agent's `cd`. Standard library only, run by the framework's Python in
isolated mode (-I: nothing of the current directory is imported):

    <framework python> -I stop_hook.py <run>/rax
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


def explored(mine: Path, relaunch: bool, timeout: float = 20.0) -> dict:
    """The RAX service's answer (POST /explored), straight to its loopback port (no proxy): whether the session's
    exploration is closed, by RAX's rule, and, when the hook would relaunch it, RAX's note for the next prompt."""
    asked = json.loads((mine / HOOK_FILE).read_text())
    request = urllib.request.Request(str(asked["url"]).rstrip("/") + "/explored", method="POST",
                                     data=json.dumps({"workspace": asked["workspace"], "session": asked["session"],
                                                      "relaunch": relaunch}).encode(),
                                     headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        reply = json.loads(response.read())
    if not reply.get("ok"):
        raise RuntimeError(str(reply.get("error"))[:300])
    return reply


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        json.load(sys.stdin)                       # the host's hook input: nothing in it is needed
    except ValueError:
        pass
    if len(args) != 1 or not Path(args[0]).is_absolute():
        print("rax stop hook: give the run's RAX directory (<run>/rax), as prepare installs it", file=sys.stderr)
        return 0
    mine = Path(args[0])
    count_file = mine / "relaunches"
    try:
        count = int(count_file.read_text().strip() or 0) if count_file.is_file() else 0
    except (OSError, ValueError):
        count = MAX_RELAUNCHES                     # a count that cannot be read: no relaunch is owed
    if count >= MAX_RELAUNCHES:
        return 0
    answered = False
    try:
        if explored(mine, relaunch=False)["closed"]:
            return 0
        answered = True
    except Exception as exc:                       # no answer: open, as RAX counts a state it cannot read
        print(f"rax stop hook: {type(exc).__name__}: {exc}", file=sys.stderr)
    try:
        count_file.write_text(f"{count + 1}\n")
    except OSError as exc:                         # a relaunch it cannot count could be owed again and again
        print(f"rax stop hook: the relaunch count cannot be kept ({type(exc).__name__}: {exc}): the turn ends",
              file=sys.stderr)
        return 0
    note = ""
    if answered:                                   # RAX's note is told once: asked for once the relaunch is counted
        try:
            reply = explored(mine, relaunch=True)
            if reply["closed"]:
                return 0
            note = str(reply.get("note") or "")
        except Exception as exc:                   # the relaunch goes on without it
            print(f"rax stop hook: {type(exc).__name__}: {exc}", file=sys.stderr)
    print(json.dumps({"decision": "block", "reason": f"{CONTINUE_PROMPT}\n\n{note}" if note else CONTINUE_PROMPT}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
