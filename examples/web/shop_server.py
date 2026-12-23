"""Run inside the upstream Python 3.8 WebShop environment. One simulator, many browsers."""
import csv
import json
from pathlib import Path
import random
import re
import socketserver
import time

ROOT = Path(__file__).resolve().parent / "runtime"
# A session opens before Codex waits for the plan, at most 12 hours by default. The judge closes the finished ones.
IDLE_S = 13 * 3600


class Shop:
    def __init__(self, shared, factory, root):
        self.shared = shared
        self.factory = factory
        self.root = root
        self.sessions = {}

    def close(self, token):
        env, _, _, _ = self.sessions.pop(token)
        self.shared.user_sessions.pop(env.session, None)

    def instruction(self, token):
        # The rendered h4 includes an "Instruction:" label. Check the assigned goal itself.
        env = self.sessions[token][0]
        goal = self.shared.user_sessions[env.session]["goal"]
        return {"instruction": goal["instruction_text"].strip()}

    def handle(self, message):
        now = time.monotonic()
        for key, (_, used, _, _) in list(self.sessions.items()):     # since the last request, not the first
            if now - used > IDLE_S:
                self.close(key)
        token = message["token"]
        if not re.fullmatch("[0-9a-f]{32}", token):
            raise ValueError("invalid session")
        # A CLI retry can arrive after checkout but before the host grades it.
        if (self.root / "results" / token).exists():
            return {"done": True}
        if message.get("open"):
            if token in self.sessions:  # CLI retry, keep the same browser and action count
                env, _, steps, goal = self.sessions[token]
                self.sessions[token] = env, now, steps, goal
                return self.instruction(token)
            ticket = self.root / "tickets" / token
            goal = int(ticket.read_text())
            if len(self.sessions) >= 64:
                raise RuntimeError("session capacity reached")
            ticket.unlink()
            env = self.factory(server=self.shared, observation_mode="text", session_prefix=token)
            # WebAgentTextEnv creates a random session in __init__.
            self.shared.user_sessions.pop(env.session, None)
            env.reset(session=goal)
            self.sessions[token] = env, now, 0, goal
            return self.instruction(token)
        env, _, steps, goal = self.sessions[token]
        if message.get("close"):
            self.close(token)
            return {"done": True}
        action = message["action"]
        if not isinstance(action, str) or len(action) > 512:
            raise ValueError("invalid action")
        try:
            observation, reward, done, _ = env.step(action)
            actions = {} if done else env.get_available_actions()
        except Exception:
            # A broken simulator must not be counted as an unfinished purchase.
            self.close(token)
            raise
        self.sessions[token] = env, now, steps + 1, goal
        if done or steps + 1 >= 100:
            result = {"goal": goal, "score": float(reward) if done else 0.0}
            (self.root / "results" / token).write_text(json.dumps(result))
            self.close(token)
            return {"done": True}
        return {"observation": observation, "actions": actions}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(10)
        try:
            response = self.server.shop.handle(json.loads(self.rfile.readline(4096)))
        except Exception as exc:
            response = {"error": type(exc).__name__}
        self.wfile.write(json.dumps(response).encode() + b"\n")


def main():
    from web_agent_site.envs.web_agent_text_env import WebAgentTextEnv

    random.seed(233)  # upstream samples prices before shuffling goals
    shared = WebAgentTextEnv(observation_mode="text", human_goals=True).server
    shared.user_sessions.clear()
    root = ROOT
    (root / "public").mkdir(mode=0o700, parents=True, exist_ok=True)
    (root / "results").mkdir(mode=0o700, exist_ok=True)
    with (root / "goals.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["problem"])
        for goal in shared.goals[:500]:
            writer.writerow([goal["instruction_text"]])
    address = root / "public/shop.sock"
    with socketserver.UnixStreamServer(str(address), Handler) as server:
        server.shop = Shop(shared, WebAgentTextEnv, root)
        try:
            server.serve_forever()
        finally:
            address.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
