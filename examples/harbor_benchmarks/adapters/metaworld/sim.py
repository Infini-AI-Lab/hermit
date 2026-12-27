"""Run a submitted standard-library policy in a child, never inside MuJoCo."""
import json
import math
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

# The parent owns the simulator and computes the result from info["success"].
# Only the observation vector crosses stdin, and only the four controls return.
DRIVER = """
import json, resource, sys
resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
if sys.platform == "linux":
    resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
scope = {"__name__": "policy"}
exec(compile(json.loads(sys.stdin.readline()), "policy.py", "exec"), scope)
for line in sys.stdin:
    action = scope["policy"](json.loads(line))
    print(json.dumps(action, allow_nan=False), flush=True)
"""


def valid_action(action):
    return (isinstance(action, list) and len(action) == 4 and
            all(type(v) in (float, int) and -1 <= v <= 1 and math.isfinite(v) for v in action))


def play(env, policy, horizon=500, timeout=9):
    import numpy as np

    obs, _ = env.reset()
    # Production verification always runs as root in a fresh Harbor container.
    # Local nonroot execution is intended only for trusted test controls.
    identity = {"user": 65534, "group": 65534, "extra_groups": []} if os.getuid() == 0 else {}
    p = subprocess.Popen([sys.executable, "-I", "-S", "-c", DRIVER],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         env={}, cwd="/tmp", start_new_session=True, bufsize=0, **identity)
    try:
        deadline = time.monotonic() + timeout
        p.stdin.write(json.dumps(policy).encode() + b"\n")
        for _ in range(horizon):
            p.stdin.write(json.dumps(obs.tolist()).encode() + b"\n")
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([p.stdout], [], [], left)[0]:
                return False
            line = os.read(p.stdout.fileno(), 1024)
            if not line.endswith(b"\n"):
                return False
            try:
                action = json.loads(line)
            except (ValueError, RecursionError):
                return False
            if not valid_action(action):
                return False
            obs, _, terminated, truncated, info = env.step(np.array(action, dtype=np.float64))
            if info["success"]:
                return True
            if terminated or truncated:
                break
        return False
    except BrokenPipeError:
        return False
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        p.stdin.close()
        p.stdout.close()


def evaluate(name, seeds, policy):
    from metaworld import ALL_V3_ENVIRONMENTS_GOAL_OBSERVABLE

    results = []
    for seed in seeds:
        env = ALL_V3_ENVIRONMENTS_GOAL_OBSERVABLE[name + "-goal-observable"](seed=seed)
        try:
            results.append(play(env, policy))
        finally:
            env.close()
    return sum(results) / len(results)


if __name__ == "__main__":
    verify = sys.argv[1] == "verify"
    if verify and os.getuid() != 0:
        raise RuntimeError("Run verifier as root in a fresh isolated Harbor verifier only")
    seeds = json.loads(Path("/tests/seeds.json").read_text()) if verify else [0]
    name = Path("/opt/env.txt").read_text().strip()
    submission = Path("/app/policy.py")
    score = 0.0
    if submission.is_file() and 0 < submission.stat().st_size <= 131072:
        score = evaluate(name, seeds, submission.read_text(errors="replace"))
    message = f"Success rate {score:.3f} over {len(seeds)} episode(s)"
    print(message)
    if verify:
        out = Path("/logs/verifier")
        (out / "feedback.txt").write_text(message)
        (out / "reward.txt").write_text(f"{score}\n")
