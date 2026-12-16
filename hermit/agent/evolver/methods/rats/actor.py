"""The RATs actor: RATs' own loop (Playful-RATs/RATs, scripts/run_rats.py) on one task row, in RATs' venv, in a
bubblewrap sandbox of its own (runner.py inside). Its configs run it on the host (environment.runner: host): it
renders LIBERO on a GPU and reaches RATs' vision services, and confines RATs itself.

A row is one of two modes (examples/libero/rats/rows.py writes them):

- `play`: one play iteration (arXiv:2606.19419, Algorithm 1: PROPOSE_TASK, RUN_TASK and UPDATE_MEMORY;
  `run_rats.py --explore` on LIBERO), resumed from the adapter: the skill library and the play-time state under
  state/, laid out as RATs' output directory. RATs' memory team updates its copy as RATs does in each iteration
  (skills extracted from a success, the reliability counters, failure records and lessons, and every
  RATS_CURATE_EVERY iterations the curators, with separate proposals on eligible failures); the copy comes back in the log, under adapter/,
  and the Evolver makes it the adapter.
- `exec`: RATs Exec on one LIBERO task with the library frozen (the LIBERO-PRO batch driver's job:
  --fixed-task --no-skill-reuse --no-failure-memory), its `trials` trials in one process, trial j requesting init
  state `first_state` + j. The output is the number of trials that LIBERO's own check passed: RATs' Verifier counts
  its native vote alone (the runner's seam 4, what RATs' docs set RATS_VERIFIER_STRICT_BENCHMARK=1 for), and a trial
  counts when RATs' verdict and its last verification's native check both say success.

The sandbox shows RATs' checkout and venv read-only, less what no row may read (its git history, its runs, the skill
libraries the authors learned, provider key files, and in play every LIBERO-PRO suite besides the original LIBERO
ones and LIBERO-PRO's perturbation specs), writes only the row's RATs output directory, reaches no network but the
model endpoint and the loopback ports of the vision services the row's RATs config names (its api_servers) and of
the ones RATs' policy quality checker probes (but Molmo's: UNRUN_SERVERS), and sees one GPU (none with `render: cpu`,
which renders with Mesa's llvmpipe through EGL). Every model call of RATs goes to an endpoint of this process
(hermit.agent.base.endpoint, over one Direct call each, Layer 1) that sends it to the run's model with the provider's
key, which the sandbox never holds, and counts its tokens and cost. The vision services run outside the sandbox
(examples/libero/rats/serve.sh starts them, with no key in their environment); what RATs' process sends them is their
request protocol (examples/libero/rats/README.md, "Trust"). A row whose services (its config's and the ones the
quality checker probes) do not take a connection before it is not run, and one whose services do not after it is a
failed run unless it is an exec row whose trials all succeeded: either is not the method's result. (A connection is
what is checked: a service that listens but hangs, or fails every request, is not found.) A row whose runner was
stopped before RATs' run ended (a signal, the OOM killer) keeps the exec trials that finished and says so; a play
row's hand-back, which may be cut short, is then not taken.

Log: result.json (what each iteration returned), RATs' records of the iteration(s) it ran (iteration_<n>.json,
final_summary.json, report.md), runner.log, the handed-back adapter/ (play) and sandbox/ (the sandbox's records);
RATs' whole output directory (videos, generated BDDL, attempt artifacts) stays under `agent.params.scratch`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import threading
import time

from hermit.agent.acting import Agent
from hermit.common import RunOutput

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "runner.py"
# The authors' configs (Playful-RATs/RATs env_configs/libero/): play on LIBERO with the full API and Contact-GraspNet,
# RATs Exec on LIBERO-PRO with the reduced API and GraspGen (the batch driver's default)
PLAY_CONFIG = "env_configs/libero/rats_libero_play.yaml"
EXEC_CONFIG = "env_configs/libero/rats_libero_pro_nonpriv.yaml"
# Mesa's EGL vendor file (glvnd): as the only EGL vendor, RATs' MuJoCo renders with Mesa's llvmpipe on the CPU
MESA_EGL_VENDOR = "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
# What of RATs' checkout no row reads: its git history (and the submodules' under it), its runs and their logs, the
# libraries its authors learned (capx-baseline's preserved ones; skill_library's learned files are found by content),
# LIBERO's demonstrations when downloaded
HIDDEN = (".git", "outputs", "logs", "rats-cache", "capx-baseline/skill_libraries", "capx-baseline/outputs",
          "rats/third_party/LIBERO-PRO/libero/datasets",
          # provider keys RATs loads when present (scripts/run_rats.py reads .env, rats/agents/base_agent.py
          # .openrouterkey): its calls go to the actor's endpoint, which holds the run's key
          ".env", ".openrouterkey")
LIBERO_FILES = "rats/third_party/LIBERO-PRO/libero/libero"
# LIBERO-PRO's perturbation specs (perturbation.py's input; RATs reads none): ood_task.yaml repeats the test `_task`
# suites' instructions and goals, hidden in play with the test suites' BDDL files
LIBERO_PRO_SPECS = "rats/third_party/LIBERO-PRO/libero_ood"
# The original LIBERO suites: play's bootstrap scene and the validation rows; play sees no other suite's BDDL or
# init states (LIBERO-PRO's perturbations, the test rows)
ORIGINAL_SUITES = ("libero_spatial", "libero_object", "libero_goal", "libero_10", "libero_90")
# RATs' per-role model variables: every role calls the run's one model
ROLE_MODELS = ("RATS_LLM_MODEL", "RATS_CURATOR_MODEL", "RATS_DIAGNOSER_MODEL", "RATS_FEEDBACK_GENERATOR_MODEL",
               "RATS_PER_STEP_VERIFIER_MODEL", "RATS_PLANNER_VERIFIER_MODEL", "RATS_POLICY_WRITER_MODEL",
               "RATS_VERIFIER_MODEL")
SECRET = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH", re.I)
# run_rats.py flags no play row takes: the first puts the 60 LIBERO-PRO test tasks' descriptions into the task
# proposer's prompt (RATs' optional task-aware play, off by default; the test suites' task names are in LIBERO-PRO's
# Python task map, which play imports, so hiding their files does not hide them); --catalog plays the bootstrap
# suite's own tasks (the validation rows) instead of novel ones; the others name the scene or the output, which the
# row's mode sets. The runner checks every spelling with RATs' own parser.
PLAY_REFUSED = ("--proposer-include-eval-task-context", "--catalog", "--libero-suite", "--libero-task", "--output-dir",
                "--resume", "--skill-library")
HANDED_BACK_MAX = 64 << 20             # bytes of state a play iteration may hand back
RECORD_MAX = 32 << 20                  # bytes of one RATs record copied into the log
PLAY_TIMEOUT_S = 6 * 3600            # one play iteration: six attempts at most (run_rats.py --max-retries 5)
TRIAL_TIMEOUT_S = 2 * 3600           # one exec trial: six attempts at most, about ten minutes each with GLM 5.3 Flash
# With render: cpu, Mesa's llvmpipe renders a LIBERO step of RATs' play env (agentview 512x512 and eye-in-hand
# 800x800, with depth) in about 0.18 s on the examples' H200 host, against 0.016 s with NVIDIA's EGL: RATs' policy
# execution timeout (rats/config/default.yaml, 180 s; its policy self-check and its sub-agent workers run under it
# too) is scaled by that, so that a program is not cut where a GPU runs it to the end
CPU_TIMEOUT_SCALE = 11
# A trial's or a play iteration's program runs at RATs' defaults: six attempts (run_rats.py --max-retries 5), each a
# policy self-check, up to two self-repairs' self-checks (policy_self_check_max_repairs) and the execution. A scaled
# execution timeout adds this many times its increase to the row's guard: an estimate for a guard against a hung row
# (the parallel sub-agents' runs overlap these; rats_args that change RATs' defaults change the count).
PROGRAM_RUNS = 6 * 4
# RATs' policy quality checker probes the servers of rats/config/default.yaml (`servers`: SAM3's 8114,
# Contact-GraspNet's 8115, PyRoki's 8116, Molmo's 8122) when RATs' loop starts, and rejects a policy that names a
# primitive of one that does not answer unless the API registers it, a rejection that uses up an attempt
# (policy_quality_checker.py, lifelong_loop.py). RATs' evaluation runs SAM3, Contact-GraspNet and PyRoki whatever the
# env config names (docs/evaluation.md), and no LIBERO config of RATs' starts Molmo: a row reaches the probed
# servers but these, and needs them to answer as it needs its config's (an exec row of the GraspGen config, which
# names no 8115, then has the trained library's sample_grasp_pose checked as RATs' evaluation has it, not rejected
# for a server that is not there).
UNRUN_SERVERS = ("molmo",)


class _Meter:
    """The run's model as one rollout's RATs process calls it: every request sent to the configured model (RATs names
    its own per role; the run has one), its usage kept."""

    def __init__(self, client):
        self.client = client
        self.usage: list = []
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self.client.model

    def chat(self, messages: list, **kwargs):
        kwargs.pop("model", None)
        message, usage = self.client.chat(messages, **kwargs)
        with self._lock:
            self.usage.append(usage)
        return message, usage

    def spent(self) -> dict:
        with self._lock:
            usage = list(self.usage)
        tokens = sum(u.input_tokens + u.output_tokens for u in usage)
        costs = [u.cost_usd for u in usage]
        cost = None if any(c is None for c in costs) else sum(costs)
        return {"calls": len(usage), "input_tokens": sum(u.input_tokens for u in usage),
                "cached_input_tokens": sum(u.cached_input_tokens for u in usage),
                "output_tokens": sum(u.output_tokens for u in usage), "tokens": tokens, "cost_usd": cost}


class _Gpus:
    """The GPUs the rollouts render on, at most `per_gpu` rollouts on each, the least loaded first."""

    def __init__(self, gpus: list[int], per_gpu: int):
        self.load = {int(g): 0 for g in gpus}
        self.per_gpu = max(1, int(per_gpu))
        self._cv = threading.Condition()

    def take(self) -> int | None:
        if not self.load:
            return None
        with self._cv:
            while min(self.load.values()) >= self.per_gpu:
                self._cv.wait()
            gpu = min(self.load, key=lambda g: (self.load[g], g))
            self.load[gpu] += 1
            return gpu

    def give(self, gpu: int | None) -> None:
        if gpu is None:
            return
        with self._cv:
            self.load[gpu] -= 1
            self._cv.notify_all()


def learned_libraries(root: Path) -> list[Path]:
    """The skill libraries in RATs' skill_library/ that hold learned skills (what its authors' play produced); the
    primitive-only ones stay, as RATs' defaults."""
    out = []
    for f in sorted((root / "skill_library").glob("*.json")):
        try:
            skills = json.loads(f.read_text())
        except (OSError, ValueError):
            out.append(f)
            continue
        if not isinstance(skills, list) or any(isinstance(s, dict) and not s.get("is_primitive") for s in skills):
            out.append(f)
    return out


def held_out_suites(root: Path) -> list[Path]:
    """Every LIBERO-PRO suite's BDDL files and init states but the original LIBERO suites': what play never reads."""
    out = []
    for kind in ("bddl_files", "init_files"):
        d = root / LIBERO_FILES / kind
        if d.is_dir():
            out += [p for p in sorted(d.iterdir()) if p.name not in ORIGINAL_SUITES]
    return out


def rats_defaults(root: Path) -> dict:
    """RATs' rats/config/default.yaml ({} without it)."""
    import yaml
    path = root / "rats" / "config" / "default.yaml"
    try:
        cfg = yaml.safe_load(path.read_text()) if path.is_file() else {}
    except (OSError, yaml.YAMLError):
        cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def rats_execution_timeout(root: Path) -> int:
    """RATs' configured policy execution timeout in seconds, as run_rats.py reads it: rats/config/default.yaml's
    execution_timeout_seconds, 900 without it (the runner scales the same one)."""
    return int(rats_defaults(root).get("execution_timeout_seconds", 900))


def probed_servers(root: Path) -> list[int]:
    """The ports of the servers RATs' policy quality checker probes (rats/config/default.yaml's `servers`) that RATs'
    LIBERO evaluation runs (all but UNRUN_SERVERS)."""
    servers = rats_defaults(root).get("servers")
    ports = set()
    for name, server in (servers.items() if isinstance(servers, dict) else ()):
        port = server.get("port") if isinstance(server, dict) else None
        if name not in UNRUN_SERVERS and isinstance(port, int) and 0 < port < 65536:
            ports.add(port)
    return sorted(ports)


def unanswered(ports) -> list[int]:
    """The loopback ports among `ports` where no service accepts a connection (a service that listens but hangs, or
    fails its requests, is not found)."""
    down = []
    for port in ports:
        try:
            socket.create_connection(("127.0.0.1", int(port)), timeout=5).close()
        except OSError:
            down.append(int(port))
    return down


def copy_regular(src: Path, dst: Path, limit: int) -> int:
    """The regular files under `src` (a directory a sandboxed process wrote) copied to `dst`: never through a link,
    never a pipe or a device, at most `limit` bytes in all. The bytes copied."""
    total = 0
    if not src.is_dir() or src.is_symlink():
        return 0
    for entry in sorted(os.scandir(src), key=lambda e: e.name):
        if entry.is_symlink():
            continue
        target = dst / entry.name
        if entry.is_dir(follow_symlinks=False):
            total += copy_regular(Path(entry.path), target, limit - total)
        elif entry.is_file(follow_symlinks=False):
            data = _read_bytes(Path(entry.path), limit - total)
            if data is None:
                raise ValueError(f"{entry.path}: past {limit} bytes, or not a regular file")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            total += len(data)
    return total


def _read_bytes(path: Path, limit: int) -> bytes | None:
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, limit + 1) if limit >= 0 else b""
        chunks = [data]
        while data and sum(map(len, chunks)) <= limit:
            data = os.read(fd, 1 << 20)
            chunks.append(data)
        out = b"".join(chunks)
        return None if len(out) > limit else out
    finally:
        os.close(fd)


def _json(path: Path, limit: int = RECORD_MAX):
    data = _read_bytes(path, limit)
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def valid_result(result) -> bool:
    """A missing verdict or a string like 'false' cannot stand for a trial outcome."""
    if not isinstance(result, dict) or not isinstance(result.get("iterations"), list):
        return False
    if not result["iterations"] and not result.get("error"):
        return False
    for row in result["iterations"]:
        if not isinstance(row, dict) or type(row.get("iteration")) is not int or type(row.get("success")) is not bool:
            return False
        native = row.get("native")
        if native is not None and (not isinstance(native, dict) or type(native.get("success")) is not bool):
            return False
    return True


class RatsActor(Agent):
    supports = ()                       # the adapter is RATs' own library file, read by RATs' loop

    def __init__(self, params=None, base=None):
        super().__init__(params, base)
        self._gpus: _Gpus | None = None
        self._gpus_lock = threading.Lock()

    def gpus(self) -> _Gpus:
        with self._gpus_lock:
            if self._gpus is None:
                gpus = self.params.get("gpus")
                if isinstance(gpus, str):
                    gpus = os.path.expandvars(gpus)
                    if "$" in gpus:
                        raise ValueError(f"agent.params.gpus: {gpus} is not set (launch.sh passes RATS_GPUS)")
                    gpus = [int(g) for g in gpus.replace(",", " ").split()]
                elif isinstance(gpus, int):
                    gpus = [gpus]
                if not gpus:
                    raise ValueError("agent.params.gpus: the GPUs RATs renders LIBERO on (the N of /dev/nvidia<N>)")
                self._gpus = _Gpus([int(g) for g in gpus], int(self.params.get("per_gpu", 2)))
            return self._gpus

    # ---- the model ----

    def _model(self) -> dict:
        """The run's model as a spec: a `<backend>/<model>` reference, or a mapping (a spec with `base_url`, or
        `model`/`ref` with its request fields), with `effort` as each request's `reasoning_effort` (default medium,
        the framework's first-evaluation row; false sends none; a request of RATs' own that sets it keeps its own)."""
        from hermit.agent.model.backends import registry, resolve
        model = self.params.get("model")
        if not model:
            raise ValueError("agent.params.model: the model RATs' roles call (a `<backend>/<model>` reference)")
        if isinstance(model, dict) and model.get("base_url"):
            spec = dict(model)
        else:
            rest = dict(model) if isinstance(model, dict) else {}
            ref = model if not isinstance(model, dict) else (rest.pop("ref", None) or rest.pop("model", None))
            base = resolve(ref, registry()).spec()
            spec = {**base, **rest, "extra_body": {**(base.get("extra_body") or {}), **(rest.get("extra_body") or {})}}
        extra = dict(spec.get("extra_body") or {})
        own = spec.pop("effort", None)                  # {ref, effort}, as Layer 1 writes a model
        effort = self.params.get("effort")
        if effort is None:
            effort = own if own is not None else extra.get("reasoning_effort") or "medium"
        if effort:
            extra["reasoning_effort"] = effort
        else:
            extra.pop("reasoning_effort", None)
        spec["extra_body"] = extra
        if self.params.get("price") is not None:
            spec["price"] = self.params["price"]
        return spec

    def _rats_model(self, spec: dict) -> tuple[str, str]:
        """What RATs is told its model is, and which of its request forms it sends: an OpenAI model as
        `openai/<id>` in RATs' OpenAI form, any other as its id in RATs' generic form."""
        dialect = self.params.get("dialect") or ("openai" if spec.get("backend") == "openai" else "chat")
        if dialect not in ("openai", "chat"):
            raise ValueError("agent.params.dialect: openai or chat")
        name = self.params.get("rats_model") or (f"openai/{spec['model']}" if dialect == "openai" else spec["model"])
        return str(name), dialect

    def _render(self) -> str:
        """Where RATs' MuJoCo renders: `gpu` (RATs' setup: NVIDIA's EGL on the row's GPU) or `cpu` (Mesa's llvmpipe
        through EGL, no GPU: for a host whose GPUs run other processes' CUDA work, which on Hopper GPUs silently
        invalidates a live EGL context's reads)."""
        render = str(self.params.get("render") or "gpu")
        if render not in ("gpu", "cpu"):
            raise ValueError(f"agent.params.render: gpu (NVIDIA's EGL on the row's GPU) or cpu (Mesa's llvmpipe "
                             f"through EGL), not {render!r}")
        return render

    # ---- one row ----

    def run(self, task: dict, adapter: Path | None, environment=None) -> RunOutput:
        p = self.params
        mode = task.get("mode")
        if mode not in ("play", "exec"):
            raise ValueError(f"{task.get('id')}: a RATs row is `mode: play` or `mode: exec`, not {mode!r}")
        root = self.path(os.path.expandvars(str(p.get("rats_root") or os.environ.get("RATS_ROOT") or "")))
        python = self.path(os.path.expandvars(str(p.get("python") or (root / ".venv" / "bin" / "python"))))
        if not (root / "scripts" / "run_rats.py").is_file() or not python.exists():
            raise FileNotFoundError(f"agent.params.rats_root: a RATs checkout with its venv ({root}; "
                                    f"see examples/libero/rats/README.md)")
        started = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}-{threading.get_ident() % 100000}"
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(task["id"]))
        log = self.log_dir() / f"{name}-{stamp}"
        scratch = self.path(p.get("scratch") or (self.log_dir() / "scratch")) / f"{name}-{stamp}"
        for d in (log, scratch):
            if d.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"{d} lies inside RATs' checkout {root}, which the sandbox shows: keep the logs "
                                 "elsewhere")
        out, home = scratch / "rats", scratch / "home"
        for d in (log, out, home / "tmp"):
            d.mkdir(parents=True, exist_ok=True)
        args, shown, services = self._prepare(task, mode, adapter, root, out, scratch)
        services = sorted({*services, *probed_servers(root)})   # and the quality checker's (UNRUN_SERVERS aside)
        down = unanswered(services)
        if down:
            # every trial would fail for want of them: not the method's result but a failed run, before RATs starts
            why = (f"the vision services on 127.0.0.1:{', '.join(map(str, down))} did not answer before the row "
                   "(examples/libero/rats/serve.sh starts them): RATs was not started")
            output = {"mode": mode, "error": why}
            result = {"output": output, "error": why, "services_down": down}
            (log / "result.json").write_text(json.dumps(result, indent=1))
            shutil.rmtree(home, ignore_errors=True)
            return RunOutput(output=output, log=log, cost_usd=0.0, tokens=None, wall_s=time.time() - started,
                             extra={"rats": result, "session_failed": why})
        spec = self._model()
        rats_model, dialect = self._rats_model(spec)
        render = self._render()
        scale = p.get("execution_timeout_scale")
        scale = float(scale) if scale is not None else (CPU_TIMEOUT_SCALE if render == "cpu" else 1.0)
        if not 0 < scale < float("inf"):
            raise ValueError(f"agent.params.execution_timeout_scale: a finite factor above 0, not {scale!r}")
        # what the scaled execution timeout can add to a trial or a play iteration
        extra = max(0.0, PROGRAM_RUNS * rats_execution_timeout(root) * (scale - 1))
        from hermit.agent.base.endpoint import ChatEndpoint
        from hermit.agent.model.direct import Direct
        from hermit.agent.model.llm import ChatClient
        # RATs gives a call up after 200 s (its requests' timeout, rats/agents/base_agent.py), and the endpoint
        # gives the provider's call up with it: the provider's call is bounded alike
        meter = _Meter(ChatClient.from_spec(spec, max_retries=int(p.get("max_retries", 4)),
                                            retry_wait=float(p.get("retry_wait", 4.0)), retry_wait_max=60.0,
                                            timeout=float(p.get("call_timeout_s", 200))))
        gpus = self.gpus() if render == "gpu" else None        # cpu: no GPU, no GPU slot
        gpu = gpus.take() if gpus is not None else None
        endpoint = held = None
        try:
            endpoint = ChatEndpoint(Direct({}, meter)).start()
            env, cache = self._environment(mode, root, python, home, endpoint.url, rats_model, dialect, render)
            command = [str(python), str(RUNNER), mode, "--rats-root", str(root), "--out", str(out),
                       "--timeout-scale", f"{scale:g}", *args]
            held, command, env = self._confine(command, mode=mode, root=root, python=python, env=env,
                                               writable=[out, home], readable=[*shown, *cache], home=home, gpu=gpu,
                                               ports=[endpoint.port, *services],
                                               log=log)
            timeout = float(task.get("timeout_s") or p.get("timeout_s") or
                            (PLAY_TIMEOUT_S + extra if mode == "play" else
                             int(task.get("trials", 1)) * float(p.get("trial_timeout_s") or TRIAL_TIMEOUT_S + extra)))
            code, timed_out = self._call(command, env, root, log / "runner.log", timeout)
        finally:
            if endpoint is not None:
                endpoint.close()
            if gpus is not None:
                gpus.give(gpu)
            if held is not None:
                held.close()
            shutil.rmtree(home, ignore_errors=True)
        spent = meter.spent()
        result = self._collect(task, mode, out, log)
        result.update(exit_code=code, timed_out=timed_out, gpu=gpu, model=spec.get("ref") or spec.get("model"),
                      usage=spent, scratch=str(out), render=render, timeout_s=timeout, execution_timeout_scale=scale)
        output = result["output"]
        output["timed_out"] = timed_out
        # A row that ended early says so: its finished trials count, the rest failed (the judge says how many). The
        # runner marks its result running until RATs' run has ended and the play hand-back is written: one still
        # running was stopped (a signal, the OOM killer, a crash of the interpreter), the row's timeout aside
        failure = (f"the row timed out after {timeout:.0f} s" if timed_out else
                   "the runner could not publish the final checkpoint" if code == os.EX_IOERR else
                   f"the runner left no result (exit {code})" if not (out / "hermit" / "result.json").is_file() else
                   f"the runner was stopped before RATs' run ended (exit {code})" if result.get("running") else None)
        if failure and not output.get("error"):
            output["error"] = result["error"] = failure
        extra = {"rats": result}
        # The upstream loop catches exceptions and may exit successfully. Preserve the trial log,
        # but surface the row as an infrastructure error to Trainer, including for a mixed batch.
        errors = [r for r in result["iterations"] if r.get("error")]
        if errors:
            first = errors[0]
            why = f"{len(errors)} iteration(s) failed, first at {first['iteration']}: {first['error']}"
            output["error"] = result["error"] = "; ".join(filter(None, (output.get("error"), why)))
        if errors or code == os.EX_IOERR or (output.get("error") and (mode == "play" or not output.get("ran"))):
            extra["session_failed"] = f"{output['error']} (see {log / 'runner.log'})"
        down = unanswered(services)
        if down:
            # A service stopped listening during the row. An exec row whose trials all succeeded on LIBERO's own check
            # keeps its result; any other is a failed run, as a trial may have failed for want of the service rather
            # than of the method (and a play iteration's hand-back, whose failure records it may hold, is not applied)
            result["services_down"] = output["services_down"] = down
            whole = mode == "exec" and output.get("trials") and output.get("successes") == output.get("trials")
            if not whole:
                why = (f"the vision services on 127.0.0.1:{', '.join(map(str, down))} did not answer after the row: "
                       "a trial may have failed for want of them")
                output["error"] = result["error"] = "; ".join(x for x in (output.get("error"), why) if x)
                extra["session_failed"] = f"{output['error']} (see {log / 'runner.log'})"
        (log / "result.json").write_text(json.dumps(result, indent=1, default=str))
        return RunOutput(output=output, log=log, cost_usd=spent["cost_usd"], tokens=spent["tokens"] or None,
                         wall_s=time.time() - started, extra=extra)

    def _prepare(self, task: dict, mode: str, adapter: Path | None, root: Path, out: Path,
                 scratch: Path) -> tuple[list[str], list[Path], list[int]]:
        """(The runner's arguments, what the sandbox shows read-only besides RATs' checkout, the vision services'
        ports it reaches): play lays the adapter's library and state out in `out` as RATs' output directory (RATs
        resumes in place), exec copies the library beside it, shown read-only (frozen)."""
        p = self.params
        rats_args = [str(a) for a in (p.get("rats_args") or [])]
        refused = [a for a in rats_args if a.split("=", 1)[0] in PLAY_REFUSED]
        if mode == "play" and refused:
            raise ValueError(f"agent.params.rats_args: {refused[0]} is not for a play row (the test tasks and the "
                             "validation rows stay out of play; the row sets its scene and its output)")
        extra = [f"--rats-arg={a}" for a in rats_args]
        if mode == "play":
            if adapter is not None:
                shutil.copy2(adapter / "skills.json", out / "skills.json")
                if (adapter / "state").is_dir():
                    shutil.copytree(adapter / "state", out, dirs_exist_ok=True)
            else:                                       # no adapter: RATs' own LIBERO primitive library L0
                shutil.copy2(root / "skill_library" / "libero_skills.json", out / "skills.json")
            config, shown = self._rats_config(p.get("play_config"), PLAY_CONFIG, root)
            return ["--config", config, *extra], shown, self._services(config, root)
        for key in ("suite", "task_id"):
            if task.get(key) is None:
                raise ValueError(f"{task.get('id')}: an exec row names its `suite` and `task_id`")
        first, trials = int(task.get("first_state", 0)), int(task.get("trials", 1))
        if first < 0 or trials < 1 or first + trials > 50:
            raise ValueError(f"{task.get('id')}: init states {first}..{first + trials - 1} are not among LIBERO's 50")
        if adapter is not None:
            library = scratch / "library" / "skills.json"
            library.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(adapter / "skills.json", library)
        else:
            # No adapter: RATs' no-library condition, the default it picks for the reduced API (run_rats.py)
            library = root / "skill_library" / "libero_nonpriv_skills.json"
        config, shown = self._rats_config(p.get("exec_config"), EXEC_CONFIG, root)
        return ["--config", config, "--skills", str(library), "--suite", str(task["suite"]), "--task",
                str(int(task["task_id"])), "--first-state", str(first), "--trials", str(trials), *extra], \
            [*shown, *([library.parent] if adapter is not None else [])], self._services(config, root)

    def _services(self, config: str, root: Path) -> list[int]:
        """The loopback ports of RATs' vision services that the row's RATs env config names (its api_servers, which
        RATs' docs start with it), or agent.params.service_ports."""
        if self.params.get("service_ports") is not None:
            return [int(x) for x in self.params["service_ports"]]
        import yaml
        path = Path(config) if Path(config).is_absolute() else root / config
        data = yaml.safe_load(path.read_text()) or {}
        ports = [s.get("port") for s in (data.get("api_servers") or []) if isinstance(s, dict)]
        if not ports or not all(isinstance(x, int) and 0 < x < 65536 for x in ports):
            raise ValueError(f"{path}: its api_servers name no port for each vision service (agent.params."
                             "service_ports names them instead)")
        return sorted(set(ports))

    def _rats_config(self, value, default: str, root: Path) -> tuple[str, list[Path]]:
        """An env config of RATs' (its name as run_rats.py takes it; what the sandbox must show of it besides the
        checkout): one of its checkout's (env_configs/..., relative to it), or a file of the run's own (relative to
        the run config's folder)."""
        name = str(value or default)
        if not Path(name).is_absolute() and (root / name).is_file():
            return name, []
        own = self.path(name)
        if not own.is_file():
            raise FileNotFoundError(f"RATs env config {name}: neither in {root} nor at {own}")
        return str(own), [own]

    def _environment(self, mode: str, root: Path, python: Path, home: Path, url: str, rats_model: str,
                     dialect: str, render: str = "gpu") -> tuple[dict, list[Path]]:
        """RATs' runtime environment (its docs/setup.md and the batch driver's), and nothing of this process's: no
        key, no token; and what the sandbox must show for it besides the checkout (a robot-description cache or a
        Mesa vendor file of the run's own)."""
        libero = root / LIBERO_FILES
        (home / ".libero").mkdir(parents=True, exist_ok=True)
        # LIBERO asks for its paths on stdin without this file (RATs' docs/setup.md)
        (home / ".libero" / "config.yaml").write_text(
            f"benchmark_root: {libero}\nbddl_files: {libero}/bddl_files\ninit_states: {libero}/init_files\n"
            f"datasets: {libero.parent}/datasets\nassets: {libero}/assets\n")
        env = {"PATH": f"{python.parent}:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp"),
               "LANG": os.environ.get("LANG", "C.UTF-8"), "PYTHONPATH": str(root), "PYTHONUNBUFFERED": "1",
               "CAPX_ENV_STACK": "libero", "MUJOCO_GL": "egl", "PYOPENGL_PLATFORM": "egl",
               "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD": "1", "HERMIT_RATS_URL": url, "HERMIT_RATS_DIALECT": dialect,
               # RATs attaches videos to its vision calls (Gemini takes them); for a model that takes none, each is
               # built from images, as RATs builds it without a video (the runner's seam 1; agent.params.video: true
               # keeps the videos)
               "HERMIT_RATS_VIDEO": "1" if self.params.get("video") else "0"}
        # The robot descriptions RATs' IK loads (robot_descriptions clones them on first use; the sandbox has no
        # network): a cache fetched once on the host (README.md), read-only here
        cache = self.path(os.path.expandvars(str(self.params.get("robot_descriptions")
                                                 or (root / ".cache" / "robot_descriptions"))))
        env["ROBOT_DESCRIPTIONS_CACHE"] = str(cache)
        shown = [] if cache.is_relative_to(root) or not cache.exists() else [cache]
        if render == "cpu":
            # Mesa the only EGL vendor; no CUDA device, so robosuite takes MUJOCO_EGL_DEVICE_ID, which the runner
            # sets to Mesa's software device as the sandbox lists it; llvmpipe's threads bounded
            vendor = self.path(os.path.expandvars(str(self.params.get("mesa_egl_vendor") or MESA_EGL_VENDOR)))
            if not vendor.is_file():
                raise FileNotFoundError(f"agent.params.render: cpu renders with Mesa's EGL, whose vendor file {vendor} "
                                        "is missing (install Mesa's EGL, or render on a GPU)")
            env.update({"__EGL_VENDOR_LIBRARY_FILENAMES": str(vendor), "CUDA_VISIBLE_DEVICES": "",
                        "HERMIT_RATS_RENDER": "cpu", "LP_NUM_THREADS": str(int(self.params.get("render_threads", 2)))})
            if not vendor.is_relative_to("/usr"):          # the sandbox shows /usr
                shown.append(vendor)
        if mode == "exec":
            # RATs' docs' setting for its LIBERO-PRO evaluation ("counts only the native task_completed as success",
            # docs/evaluation.md), which its code at the pinned commit never reads: the runner's seam 4 does that
            env["RATS_VERIFIER_STRICT_BENCHMARK"] = "1"
        for name in ROLE_MODELS:
            env[name] = rats_model
        for key, value in (self.params.get("env") or {}).items():
            if SECRET.search(str(key)):
                raise ValueError(f"agent.params.env: {key} looks like a secret; RATs' process holds none (its model "
                                 "calls go through the actor's endpoint)")
            env[str(key)] = str(value)
        return env, shown

    def _confine(self, command: list[str], *, mode: str, root: Path, python: Path, env: dict, writable: list[Path],
                 readable: list[Path], home: Path, gpu: int | None, ports: list[int], log: Path):
        """The runner in a bubblewrap sandbox of its own, reaching `ports` on the loopback (the endpoint's and the
        services'): (what to close after; its command; its environment)."""
        from hermit.sandbox import Sandbox
        venv = python.parent.parent
        hide = [root / h for h in HIDDEN] + learned_libraries(root)
        if mode == "play":
            hide += [*held_out_suites(root), root / LIBERO_PRO_SPECS]
        box = Sandbox(enabled=True, enforce="required", network="no-network", readable=[root, venv],
                      writable=list(writable), framework=False, gpu=[gpu] if gpu is not None else [],
                      forward=sorted(set(ports)), record_dir=log / "sandbox", role="rats")
        box.hide = [*box.hide, *(h for h in hide if os.path.lexists(h))]
        # A venv's interpreter, by its own name; the shell runs it by that name (hermit.sandbox, #95)
        args, env = box.wrap(["/bin/sh", "-c", 'exec "$0" "$@"', *command], env=env, chdir=root, env_ports=False,
                             readable=[RUNNER, *readable], writable=list(writable), home=home)
        return box, args, env

    @staticmethod
    def _call(command: list[str], env: dict, cwd: Path, log_path: Path, timeout: float) -> tuple[int | None, bool]:
        with open(log_path, "ab") as stream:
            proc = subprocess.Popen(command, env=env, cwd=str(cwd), stdout=stream, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            try:
                return proc.wait(timeout=timeout), False
            except subprocess.TimeoutExpired:
                _kill(proc)
                return None, True
            except BaseException:
                _kill(proc)
                raise

    def _collect(self, task: dict, mode: str, out: Path, log: Path) -> dict:
        """What the row produced, read on the host from what the sandboxed process left: the runner's result, RATs'
        records of the iterations it ran, and (play) the handed-back adapter."""
        path = out / "hermit" / "result.json"
        result = _json(path)
        if not valid_result(result):
            result = {"iterations": [], "error": "invalid runner result.json" if path.exists() else None}
        stopped = bool(result.get("running"))           # the runner was stopped before RATs' run ended (run)
        iterations = result["iterations"]
        ran = {r["iteration"] for r in iterations}
        for f in sorted(out.glob("iteration_*.json")):
            m = re.fullmatch(r"iteration_(\d+)\.json", f.name)
            if m and int(m.group(1)) in ran and not f.is_symlink():
                data = _read_bytes(f, RECORD_MAX)
                if data is not None:
                    (log / "rats").mkdir(exist_ok=True)
                    (log / "rats" / f.name).write_bytes(data)
        for name in ("final_summary.json", "report.md"):
            data = _read_bytes(out / name, RECORD_MAX)
            if data is not None:
                (log / "rats").mkdir(exist_ok=True)
                (log / "rats" / name).write_bytes(data)
        record = {"mode": mode, "iterations": iterations, "error": result.get("error"),
                  "argv": result.get("argv"), **({"running": True} if stopped else {})}
        if mode == "play":
            last = iterations[-1] if iterations else {}
            handed = 0
            if _plain_dir(out, "hermit/adapter") and not stopped and not record["error"] and not last.get("error"):      # a stopped runner's may be cut short
                try:
                    handed = copy_regular(out / "hermit" / "adapter", log / "adapter", HANDED_BACK_MAX)
                except ValueError as exc:
                    shutil.rmtree(log / "adapter", ignore_errors=True)
                    record["error"] = record["error"] or f"the handed-back state was refused: {exc}"
            record.update(handed_back_bytes=handed, iteration=last.get("iteration"),
                          success=bool(last.get("success")), task=last.get("task"))
            record["output"] = {"mode": "play", "iteration": last.get("iteration"), "success": bool(last.get("success")),
                                "task": (last.get("task") or {}).get("language"),
                                "skills_learned": last.get("skills_learned") or [],
                                "state": bool(handed), "error": record["error"]}
            return record
        first, n = int(task.get("first_state", 0)), int(task.get("trials", 1))
        by_iteration = {int(r["iteration"]): r for r in iterations if isinstance(r.get("iteration"), int)}
        trials = []
        for j in range(n):
            r = by_iteration.get(first + j + 1) or {}    # trial j: iteration first + j + 1, init state first + j
            native = r.get("native") if isinstance(r.get("native"), dict) else {}
            # LIBERO's own check: RATs' verdict (its native vote alone, seam 4) and the last verification's native
            # check of the scene the trial ended in
            trials.append({"init_state": first + j, "iteration": first + j + 1, "ran": bool(r) and not r.get("error"),
                           "success": not r.get("error") and bool(r.get("success")) and bool(native.get("success")),
                           "rats_success": bool(r.get("success")), "native": native or None,
                           "attempts": r.get("total_attempts"), "error": r.get("error")})
        record["trials"] = trials
        record["output"] = {"mode": "exec", "suite": task.get("suite"), "task_id": task.get("task_id"),
                            "successes": sum(t["success"] for t in trials), "trials": n,
                            "ran": sum(t["ran"] for t in trials), "error": record["error"]}
        return record


def _plain_dir(base: Path, rel: str) -> bool:
    """Whether base/rel is a directory reached through no link."""
    p = base
    for part in Path(rel).parts:
        p = p / part
        try:
            if not stat.S_ISDIR(os.lstat(p).st_mode):
                return False
        except OSError:
            return False
    return True


def _kill(proc: subprocess.Popen) -> None:
    import signal
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.wait()
