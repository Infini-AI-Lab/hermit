"""`bin/submit` and `bin/status`: GameWorld's game as the acting agent reaches it from its workspace, in place of
SIGame's MCP tools `submit` and `status` (gpa/coding/realtime_mcp.py), with the same results.

    bin/submit      # freeze policy/ and play one fresh 60-second game; prints the run's feedback (JSON)
    bin/status      # submits left and the output-token budget (JSON)

It asks the host's game service (utils/agent/game_service.py). `submit` returns when the game has ended, a minute or two.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import urllib.request

CONFIG = json.loads((Path(__file__).resolve().parent / "game.json").read_text())


def main(command: str) -> None:
    request = urllib.request.Request(CONFIG["url"].rstrip("/") + "/" + command,
                                     data=json.dumps({"workspace": CONFIG["workspace"]}).encode(),
                                     headers={"Content-Type": "application/json"})
    if command == "submit":
        print("bin/submit: freezing policy/ and playing a fresh 60-second game; this returns when it has ended.",
              file=sys.stderr, flush=True)
    with urllib.request.urlopen(request, timeout=3600) as reply:
        answer = json.loads(reply.read())
    if not answer.get("ok"):
        print(f"bin/{command}: refused: {answer.get('error')}", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(answer["result"], indent=1))
    sys.exit(1 if answer["result"].get("error") and command == "submit" else 0)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "status")
