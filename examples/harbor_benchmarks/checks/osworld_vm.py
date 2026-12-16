"""OSWorld Calc controls. Run with the Hermit Python on a Linux KVM host.

Use --plan to check the task and actions without launching anything. Real runs
require Docker with /dev/kvm, /dev/net/tun and the harbor-osworld-cache volume.
The two trials start independent Ubuntu guests. No LLM is used.
"""
import argparse
import json
from pathlib import Path
import platform

from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.task import RunOutput
from hermit.task.benchmark import Benchmark
from hermit.task.verify import environment as judge
from hermit.trainer.rollout import run_one


TASK = "libreoffice_calc__357ef137-7eeb-4c80-a3bb-0951f26a8aff"
DEFAULT = Path(__file__).resolve().parents[1] / "build/smoke/osworld"


def actions(negative):
    # Multiply_Time_Number.xlsx stores D3 in days and the hourly rate in F3.
    # The negative control intentionally omits the conversion to hours.
    formula = "=d3*f3" if negative else "=d3*24*f3"
    return [
        ["desktop"],
        ["desktop", "import time, pyautogui as pg; time.sleep(3); pg.press('esc'); "
                    "pg.hotkey('ctrl', 'home'); pg.press('right', presses=4, interval=0.1); "
                    "pg.press('down', presses=2, interval=0.1)"],
        ["desktop", f"import pyautogui as pg; pg.write('{formula}', interval=0.12); pg.press('enter')"],
        ["desktop", "import time, pyautogui as pg; pg.hotkey('ctrl', 's'); time.sleep(2); pg.press('enter')"],
        ["desktop", "DONE"],
    ]


def run(bundle, plan=False):
    cfg = Config.load(bundle / "run.yaml")
    task = Benchmark.from_config(cfg).tasks[TASK]
    envs = HarborEnvironments({**cfg.data["environment"]["harbor"], "infra_retries": 0,
                               "disk_gate_wait_s": 1}, base=cfg.base)
    desktop = envs.task_dir(task) / "environment/desktop/desktop.py"
    if not desktop.is_file():
        raise FileNotFoundError(desktop)
    if plan:
        for negative in (False, True):
            commands = actions(negative)
            for _, script in commands[1:-1]:
                compile(script, "<guest>", "exec")
            print(json.dumps({"task": TASK, "expected": int(not negative), "commands": commands}))
        return
    if platform.system() != "Linux" or not all(Path(p).is_char_device()
                                               for p in ("/dev/kvm", "/dev/net/tun")):
        raise SystemExit("VM controls require Linux KVM and /dev/net/tun. Use --plan for offline checks.")

    passed = True
    for negative in (False, True):
        expected = int(not negative)

        def control(given, adapter, environment):
            for command in actions(negative):
                result = environment.exec(command)
                if result.code:
                    raise RuntimeError(result.output)
                if len(command) == 2 and command[1] != "DONE":
                    record = next(json.loads(line) for line in result.output.splitlines()
                                  if line.startswith('{"execution"'))
                    if record["execution"]["returncode"] != 0:
                        raise RuntimeError(record["execution"])
            return RunOutput(output={"control": "negative" if negative else "positive"})

        result = run_one(task, None, control, judge, environments=envs)
        print(json.dumps({"expected": expected, "status": result["status"],
                          "judge": result["judge"], "error": result.get("error")}, default=str))
        passed &= result["status"] == "ok" and result["judge"]["score"] == expected
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, nargs="?", default=DEFAULT)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    run(args.bundle.resolve(), args.plan)
