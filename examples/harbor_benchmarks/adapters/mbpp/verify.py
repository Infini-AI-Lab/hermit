"""Single-record judge. Only run generated submissions inside Harbor's verifier."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys


def _google(row: dict, candidate: str) -> dict:
    scope = {"__name__": "solution"}
    try:
        exec(compile(candidate, "solution.py", "exec"), scope)
        exec(compile(row["setup"], "setup.py", "exec"), scope)
        exec(compile(row["tests"], "checks.py", "exec"), scope)
    except BaseException:
        # A submission may raise SystemExit, including SystemExit(0).
        return {"base_pass": False}
    return {"base_pass": True}


def _plus(row: dict, candidate: str) -> dict:
    from evalplus.data.mbpp import mbpp_deserialize_inputs
    from evalplus.eval import PASS, untrusted_check
    from evalplus.eval._special_oracle import MBPP_OUTPUT_NOT_NONE_TASKS
    from evalplus.gen.util import trusted_exec

    entry = row["entry_point"]
    verdict = {}
    for mode in ("base", "plus"):
        inputs = mbpp_deserialize_inputs(row["task_id"], row[f"{mode}_input"])
        expected, times = trusted_exec(
            row["prompt"] + row["canonical_solution"], inputs, entry,
            record_time=True, output_not_none=entry in MBPP_OUTPUT_NOT_NONE_TASKS,
        )
        status, _ = untrusted_check(
            "mbpp", candidate, inputs, entry, expected=expected, atol=row["atol"], ref_time=times
        )
        verdict[f"{mode}_pass"] = status == PASS
    return verdict


def grade(problem: Path, solution: Path, logs: Path):
    row = json.loads(problem.read_text(encoding="utf-8"))
    plus = "plus_input" in row
    logs.mkdir(parents=True, exist_ok=True)
    verdict = None
    if solution.is_file() and not solution.is_symlink() and solution.stat().st_size <= 2**20:
        if os.getuid() == 0:
            # Harbor's separate verifier runs with root-owned tests and logs.
            problem.chmod(0o600)
            logs.chmod(0o700)
        try:
            data = [row, solution.read_text(encoding="utf-8")]
            process = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
                input=json.dumps(data), stdout=subprocess.PIPE, text=True,
                timeout=165 if plus else 10,
            )
        except subprocess.TimeoutExpired:
            # EvalPlus enforces its own candidate timeouts. Its outer timeout
            # also includes reference execution and is a verifier failure.
            if plus:
                raise
        except UnicodeError:
            pass
        else:
            # Missing dependencies or a broken EvalPlus reference must fail the verifier.
            if plus:
                process.check_returncode()
            if process.returncode == 0 and process.stdout.strip():
                try:
                    flags = json.loads(process.stdout)
                except ValueError:
                    flags = None
                expected = {"base_pass", "plus_pass"} if plus else {"base_pass"}
                if isinstance(flags, dict) and set(flags) == expected and all(type(v) is bool for v in flags.values()):
                    verdict = flags
    if verdict is None:
        verdict = {"base_pass": False}
        if plus:
            verdict["plus_pass"] = False
    (logs / "feedback.txt").write_text(json.dumps(verdict) + "\n", encoding="utf-8")
    (logs / "reward.txt").write_text("1\n" if all(verdict.values()) else "0\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        if os.getuid() == 0:
            os.setgroups([])
            os.setgid(65534)
            os.setuid(65534)
            os.environ["HOME"] = "/tmp"
        record, source = json.load(sys.stdin)
        check = _plus if "plus_input" in record else _google
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            outcome = check(record, source)
        print(json.dumps(outcome))
    else:
        grade(Path("/tests/problem.json"), Path("/app/solution.py"), Path("/logs/verifier"))
