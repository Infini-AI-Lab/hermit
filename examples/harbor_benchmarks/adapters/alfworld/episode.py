"""A single live TextWorld episode, plus an independent replay verifier."""
import json
import socketserver
import sys
from pathlib import Path

ROOT = Path("/var/lib/episode")
MAX_ACTIONS = 50


def open_game(path):
    import textworld
    from alfworld.agents.environment.alfred_tw_env import AlfredDemangler

    infos = textworld.EnvInfos(won=True, admissible_commands=True)
    # Fast Downward temporarily uses process-wide CLI args for its translator.
    original = sys.argv[:]
    try:
        return textworld.start(str(path), infos, wrappers=[AlfredDemangler(shuffle=False)])
    finally:
        sys.argv = original


class Episode:
    def __init__(self, env):
        self.env = env
        self.state = env.reset()
        self.done = False
        self.history = []

    def advance(self, command):
        if self.done or len(self.history) >= MAX_ACTIONS or command not in self.state.admissible_commands:
            return False
        self.state, _, self.done = self.env.step(command)
        self.history.append(command)
        return True

    def observe(self):
        return dict(text=self.state.feedback, won=bool(self.state.won),
                    actions=list(self.state.admissible_commands) if not self.done else [],
                    steps=len(self.history), remaining=MAX_ACTIONS - len(self.history))


def replay(env, actions):
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_ACTIONS:
        return False
    game = Episode(env)
    for action in actions:
        if not isinstance(action, str) or not game.advance(action):
            return False
    return bool(game.state.won)


def serve(env, root):
    game = Episode(env)
    path = root / "actions.json"

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(5)
            cmd = self.rfile.readline(512).decode("utf-8", "replace").strip()
            accepted = not cmd or game.advance(cmd)
            if accepted and cmd:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(game.history))
                tmp.replace(path)
            reply = dict(game.observe(), accepted=accepted)
            self.wfile.write((json.dumps(reply) + "\n").encode())

    sock = root / "game.sock"
    sock.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(sock), Handler) as server:
        sock.chmod(0o666)
        server.serve_forever()


if __name__ == "__main__":
    mode = sys.argv[1]
    env = open_game("/opt/game.tw-pddl")
    try:
        if mode == "serve":
            serve(env, ROOT)
        elif mode == "verify":
            path = ROOT / "actions.json"
            actions = json.loads(path.read_text()) if path.is_file() else []
            won = replay(env, actions)
            out = Path("/logs/verifier")
            (out / "feedback.txt").write_text(f"Won: {won}, actions: {len(actions)}")
            (out / "reward.txt").write_text(str(int(won)) + "\n")
        else:
            raise SystemExit("Expected serve or verify")
    finally:
        env.close()
