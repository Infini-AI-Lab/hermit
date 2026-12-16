"""Non-model controls. Exercise Hermit -> Harbor -> Docker -> verifier -> Hermit."""
from pathlib import Path
import argparse
import json
import tempfile

from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.task import RunOutput
from hermit.task.benchmark import Benchmark
from hermit.task.verify import environment as judge
from hermit.trainer.rollout import run_one


def run(bundle, tid, negative=False, adapter=None):
    cfg = Config.load(bundle / "run.yaml")
    envs = HarborEnvironments({**cfg.data["environment"]["harbor"], "infra_retries": 0,
                               "disk_gate_wait_s": 1}, base=cfg.base)
    task = Benchmark.from_config(cfg).tasks[tid]
    root = envs.task_dir(task)
    if tid == "metaworld-reach-v3":
        target = "/app/policy.py"
        body = ("def policy(obs): return [0,0,0,0]" if negative else
                "def policy(obs): return [max(-1,min(1,10*(g-p))) for g,p in zip(obs[-3:],obs[:3])] + [0.]")
    elif tid == "abc387_a":
        target = "/app/solution.py"
        body = "print(-1)" if negative else "print(sum(map(int,input().split()))**2)"
    elif tid.startswith("mbpp-"):
        target = "/app/solution.py"
        body = "pass" if negative else (root / "solution/reference.py").read_text()
    elif tid == "gin-gonic__gin-1805":
        target = "/tmp/candidate.patch"
        body = "" if negative else json.loads((root / "tests/config.json").read_text())["patch"]
    elif tid.startswith("alfworld-"):
        actions = [] if negative else (root / "solution/actions").read_text().splitlines()
        target, body = None, None
    else:
        raise ValueError(f"no deterministic control for {tid}")

    def control(given, adapter, environment):
        if target:
            with tempfile.TemporaryDirectory() as tmp:
                solution = Path(tmp) / "submission.py"
                solution.write_text(body + "\n")
                environment.upload(solution, target)
            if target.endswith(".patch") and not negative:
                patch = environment.exec(["git", "apply", target], cwd="/testbed")
                if patch.code:
                    raise RuntimeError(patch.output)
        else:
            access = environment.exec(["sh", "-ec",
                'test "$(id -un)" = player && test ! -r /opt/game.tw-pddl && '
                'test ! -w /var/lib/episode/actions.json && test ! -w /var/lib/episode && '
                'test ! -e /solution/actions && test -w /app && test -S /var/lib/episode/game.sock'])
            if access.code:
                raise RuntimeError("ALFWorld user or game isolation failed: " + access.output)
            for action in actions:
                result = environment.exec(["alf", action])
                if result.code:
                    raise RuntimeError(result.output)
        return RunOutput(output={"control": "negative" if negative else "positive"})

    result = run_one(task, adapter, control, judge, environments=envs)
    print(json.dumps({k: result[k] for k in ("id", "status", "error", "judge")}, default=str)[:1400])
    if result["status"] != "ok" or result["judge"]["score"] != int(not negative):
        raise SystemExit(1)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bundle", type=Path)
    p.add_argument("id")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    run(args.bundle.resolve(), args.id, args.negative)
