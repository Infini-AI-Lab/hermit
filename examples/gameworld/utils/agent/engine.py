"""SIGame's game runner, called at its seams: one 60-second game of a submitted program, and the initial capture.
Runs in SIGame's own Python (its checkout's venv), never in hermit's: the game service (game_service.py) holds one
Engine for the sessions' submissions, and the judge runs `engine.py play` for the held-out seeds.

    $SIGAME_PYTHON engine.py play --sigame-root $SIGAME_ROOT --task 01_05 --seed 1001 --policy <dir> --out <dir>
    # prints the game's result (SIGame's Operation.run, with its private host_score) as one JSON line

What is SIGame's and what is this file's (SIGame commit c3437bdc):

- one game: `gpa.operation.Operation(config).run(policy, output, prepaid=slot)`, as SIGame's submit runs it
  (`gpa/coding/submission.py: SubmissionHost.submit`): a play slot of the resource session, the program in SIGame's
  policy container (`gpa.realtime.policies.ProcessPolicy`), the browser container, the evaluator's private score;
- the configuration: `gpa.config.load_config(configs/single_agent.json, task_id=...)` with `random_seed` set to the
  seed asked for, and `gpa.execution.services.configure_run` (the game server of the resource session), as
  `gpa/cli.py: _run` makes them;
- the initial capture: `gpa.coding.workflow.prepare_initial` (`initial: cold`, a 0.2-second game of a program that
  waits: the first frame, SIGame's single_agent.json setting);
- `PolicyHost` is this file's: the attributes of SIGame's `Workflow` that `ProcessPolicy` reads (env, policy_token,
  session, resource_group, query, python, sdk, transport), without the developer container a `Workflow` starts.
  Its `sdk` holds SIGame's policy worker and SDK as `Workflow.setup_workspace` copies them. No vision service is
  configured (SIGame's TOOLS.md says so), so `transport` serves nothing: a program that calls one gets an error.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
import uuid

CONFIG = Path("configs/single_agent.json")


class PolicyHost:
    """What `ProcessPolicy(host, execution, output, prepaid)` reads of its host (SIGame's `Workflow`)."""
    python = "/opt/venv/bin/python"                     # the policy container's Python (SIGame's agent image)

    def __init__(self, session, group: str, query: dict, root: Path):
        import gpa.coding
        from gpa.coding.materials import own_tree
        self.session, self.resource_group, self.query = session, group, query
        self.sdk, self.transport = root / "sdk", root / "transport"
        self.sdk.mkdir(parents=True, exist_ok=True)
        self.transport.mkdir(parents=True, exist_ok=True)
        source = Path(gpa.coding.__file__).parent
        for src, dest in (("realtime_tools.py", "claude_game_tools.py"),
                          ("realtime_policy_worker.py", "claude_game_worker.py")):
            shutil.copyfile(source / src, self.sdk / dest)
        own_tree(self.sdk, os.getuid(), writable=False)
        self.policy_token = uuid.uuid4().hex

    def env(self, token, home):                         # SIGame's Workflow.env, for a real (not fake) game
        temporary = Path(home) / "tmp"
        temporary.mkdir(exist_ok=True)
        return {"PATH": "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(temporary),
                "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(self.sdk), "GAME_TOOL_SOCKET": str(self.transport / "tools.sock"),
                "GAME_TOOL_TOKEN": token, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}


class Engine:
    """SIGame's resource session (`rgbgame services up` started it), one resource group for this process's games."""

    def __init__(self, sigame_root: Path, scratch: Path):
        from gpa.execution.docker import preflight
        from gpa.execution.resources import MIB, ResourceSession
        from gpa.execution.services import active_session
        self.root = Path(sigame_root).resolve()
        self.scratch = Path(scratch)
        self.scratch.mkdir(parents=True, exist_ok=True)
        preflight()
        session = ResourceSession.current(required=False) or active_session()
        if session is None:
            raise RuntimeError("SIGame's services are not running: rgbgame services up (in SIGAME_ROOT)")
        os.environ.setdefault("RGBGAME_RESOURCE_SESSION", str(session.path))
        self.session, self.mib = session, MIB
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(session.activity("evaluation"))
        base = self.config(None)
        memory = base.get("browser_memory_mib", 4096) * MIB + 768 * MIB      # one play: browser and policy
        self.group = self.stack.enter_context(session.group(memory, timeout=base["resource_admission_timeout_seconds"]))

    def close(self) -> None:
        self.stack.close()

    def model_tokens_left(self) -> int:
        """What the services' one output-token pool (`services up --output-token-limit`) still admits: its limit less
        what its requests spent or reserved, as SIGame's admission counts them (ResourceSession.model_request: a
        request that reported no output counts what it reserved). Every session of a run draws on it."""
        with self.session.db() as db:
            used = db.execute("SELECT coalesce(sum(CASE WHEN state != 'active' THEN coalesce(output, reserved) "
                              "ELSE reserved END), 0) FROM requests").fetchone()[0]
        return int(self.session.config["output_limit"]) - int(used)

    def config(self, task_id: str | None, seed: int | None = None) -> dict:
        from gpa.config import load_config
        from gpa.execution.services import configure_run
        if task_id is None:
            return load_config(self.root / CONFIG)
        config = load_config(self.root / CONFIG, task_id=task_id)
        if seed is not None:
            config["random_seed"] = int(seed)
        config = configure_run(self.session, config)
        return {**config, "_resource_group": self.group}

    def capabilities(self, task_id: str) -> dict:
        from gpa.operation import Operation
        return Operation(self.config(task_id)).capabilities

    def initial(self, task_id: str, seed: int, out: Path) -> dict:
        """SIGame's cold initial capture into `out` (which it creates): result.json, play/."""
        from gpa.coding.workflow import prepare_initial
        return prepare_initial(self.config(task_id, seed), Path(out))

    def play(self, task_id: str, seed: int, policy: Path, out: Path) -> dict:
        """One game of the program in `policy` (a directory with policy.py, this process's own copy) on `seed`,
        written into `out`: play/ (frames, events, the evaluator's private samples), policy/ (the frozen copy),
        policy.stderr, policy_calls.jsonl. A failure is the host's, as SIGame's submit records it."""
        from gpa.coding.materials import snapshot
        from gpa.operation import Operation
        from gpa.realtime.policies import ProcessPolicy
        out = Path(out)
        out.mkdir(parents=True)
        try:
            config = self.config(task_id, seed)
            execution = Path(tempfile.mkdtemp(prefix="execution-", dir=self.scratch)) / "policy"
            hashes = snapshot(Path(policy), execution)
            shutil.copytree(execution, out / "policy")
            host = PolicyHost(self.session, self.group, config, execution.parent)
            with self.session.play(self.group, browser=True,
                                   browser_memory=config.get("browser_memory_mib", 4096) * self.mib) as slot:
                program = None
                try:
                    program = ProcessPolicy(host, execution, out, prepaid=slot)
                    result = Operation(config).run(program, out / "play", prepaid=slot)
                finally:
                    if program:
                        program.close()
            result.update(seed=int(seed), policy_hashes=hashes)
        except Exception as error:                      # noqa: BLE001 - SIGame's submit records any failure so
            print(traceback.format_exc(), file=sys.stderr, flush=True)
            result = {"seed": int(seed), "error": type(error).__name__ + ":" + str(error)[:2000],
                      "error_origin": "host", "ticks": 0, "termination": "submission_setup_error",
                      "host_score": {"raw_score": None, "classification": "execution_error"}}
        (out / "result.json").write_text(json.dumps(result, indent=1, default=str))
        return result


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    play = sub.add_parser("play", help="one game of a program on a seed (the judge's held-out games)")
    play.add_argument("--sigame-root", type=Path, required=True)
    play.add_argument("--task", required=True)
    play.add_argument("--seed", type=int, required=True)
    play.add_argument("--policy", type=Path, required=True)
    play.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() or a.out.is_symlink():
        ap.error("--out must be a new directory")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".scratch-", dir=a.out.parent) as scratch:
        engine = Engine(a.sigame_root, Path(scratch))
        try:
            result = engine.play(a.task, a.seed, a.policy, a.out)
        finally:
            engine.close()
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
