"""RATs' own entry point, scripts/run_rats.py main() (Playful-RATs/RATs, the commit the examples' launcher pins), run in
RATs' venv inside the RATs actor's sandbox (actor.py), with four seams and nothing else of RATs changed.

    python runner.py play --rats-root R --out O --config C [--timeout-scale X] [--rats-arg=--flag ...]
        one play iteration of `run_rats.py --env-type libero --explore`, resumed from O (the actor laid the adapter's
        state out there as RATs' output directory: skills.json, failure_memory/, retry_bank/, candidate_state/,
        memory/, iteration_<n>.json, scene/); writes O/hermit/adapter/ (skills.json and state/) for the Evolver.
    python runner.py exec --rats-root R --out O --skills K --suite S --task T --first-state F --trials N --config C
        [--timeout-scale X]
        RATs Exec on one task with the library frozen, as RATs' LIBERO-PRO batch driver runs a job
        (scripts/run_rats_libero_pro_batch.py: --fixed-task --no-skill-reuse --no-failure-memory, one process for
        all of the task's trials); trial j requests the task's init state F + j.
    python runner.py worker SCRIPT [ARG ...]
        one of RATs' parallel sub-agent workers (SCRIPT is RATs' scripts/run_subagent_worker.py), with seam 1: RATs
        starts each as a process of its own (LifelongLoop._dispatch_parallel_subagents), which this runner's play
        and exec start through here.

The seams:
1. Every model call goes to HERMIT_RATS_URL, the actor's metered endpoint (the provider's key never enters the
   sandbox): rats.agents.base_agent's `_get_api_config` names it, and Bedrock, Vertex and the Gemini proxy are off;
   so do the calls of RATs' parallel sub-agent workers, which RATs starts as processes of their own (through
   `runner.py worker`). HERMIT_RATS_DIALECT=openai keeps RATs' OpenAI request form (reasoning_effort,
   max_completion_tokens), as RATs builds it for an `openai/...` model; otherwise its generic one (temperature,
   max_tokens). HERMIT_RATS_VIDEO=0 (a model that takes no video) builds every vision call from images, as RATs
   builds it where it has no video: the visual verifier's sampled frames (up to eight), the per-step verifier's
   images, the diagnoser's filmstrip (its RATS_DIAGNOSER_VISUAL_INPUT=frames), and on MolmoSpaces the feedback
   generator's (on LIBERO it attaches none); RATs' own `_strip_videos_from_messages` drops any video left.
2. In exec, LifelongLoop.run starts after iteration F (--first-state): RATs resets each iteration's env with seed =
   the iteration's number, and its LIBERO env puts a task in init state (seed - 1) % 50
   (rats/envs/simulators/libero.py), so trial j requests state F + j. The subsequent reset may resample it.
3. A play iteration is one process: what a continuous RATs run keeps in memory between iterations is restored before
   it and saved after it: the curation and skill-proposal counters, the curator's rolling history, the bootstrap
   task's name and the failure memory's distillation counter (state/loop.json), and the scene the last iteration
   left (state/scene/: the BDDL RATs generated for it and its custom verifier), which RATs' next iteration reads
   (its proposer's fallback when the next environment cannot be created) and which is rebuilt from its BDDL with
   RATs' own EnvironmentCreator. Everything else RATs carries lives in its output directory, which its own --resume
   reads.
4. In exec, a trial succeeds on LIBERO's own check: RATs' Verifier counts the native vote alone (task_completed, or
   reward >= 0.99, behind RATs' own gate that the program ran), and records the custom and visual verifiers' votes
   without counting them. RATs' docs set RATS_VERIFIER_STRICT_BENCHMARK=1 for this ("counts only the native
   task_completed as success", docs/evaluation.md), which its code at the pinned commit never reads.

HERMIT_RATS_RENDER=cpu (the actor's `render: cpu`, Mesa the only EGL vendor) points MuJoCo's EGL backend at Mesa's
software device as this sandbox lists it (MUJOCO_EGL_DEVICE_ID): where RATs renders, not what it does. As Mesa
renders a step slower than a GPU, `--timeout-scale X` (the actor's; 1 leaves RATs' own) gives run_rats.py --timeout
as RATs' configured execution timeout (rats/config/default.yaml, read as run_rats.py reads it) times X: RATs' policy
self-check, its execution and its sub-agent workers run under it.

Before RATs runs, its own parser reads the arguments the runner gives it, with what run_rats.py then fills in from
the env config's top-level `rats:` block, and a row whose arguments (the run's rats_args, in any spelling the parser
takes, or that block) change what the row is (its scene, task, output, library, the iterations, the frozen flags, a
scaled execution timeout, RATs' mock environment, a library merged or filtered by tier, memory carried in from other
runs; in play its novel-task mode and the test tasks' descriptions) is refused. RATs' own method switches pass
(--no-skill-reuse, --no-failure-memory, --random-order: in play, RATs' ablations), as do its budget switches
(--max-retries, --attempts-per-iteration, --turns-per-attempt, --multiturn-reset, --ensemble, and the env config's
attempts_per_iteration, turns_per_attempt, multi_turn_decision), which change the protocol the actor's guards assume.

O/hermit/result.json holds what each iteration returned, as LifelongLoop._run_one_iteration returned it in this
process, with each exec trial's native check. It is written after each iteration, marked running, and once more,
unmarked, when RATs' run has ended and play's hand-back is written: a result still marked running is a stopped
runner's (the actor's reading). This file runs under RATs' Python (3.10) and imports nothing of Hermit.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import traceback

LOOP_STATE = "loop.json"
# What of the loop a continuous run keeps in memory between iterations (rats/loop/lifelong_loop.py __init__)
LOOP_FIELDS = ("_iters_since_skill_proposal", "_iters_since_curate", "_iter_history_for_curator",
               "_bootstrap_activity")
# The scene the last play iteration left: the BDDL RATs generated for it (EnvironmentCreator writes it under its
# output directory's generated_bddl/) and the custom verifier RATs generated with it
SCENE = "scene"
SCENE_FILE = "scene.json"
BDDL_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.bddl")
WORKER = "run_subagent_worker.py"           # RATs' parallel sub-agent worker (scripts/)
VERIFICATION = re.compile(r"verification_attempt_(\d+)")
# What of a play iteration's record RATs' resume_from reads: the proposer's history (TaskProposer.record_task_outcome)
# and, after a success, the last program (the success-code cache)
PROPOSAL_KEYS = ("activity_name", "canonical_task_id", "language", "goal_conditions", "objects", "fixtures", "goal",
                 "play_mode", "play_verb", "play_target", "_playtime", "scene_type", "required_skills",
                 "candidate_type", "source_retry_id")
SCALAR_MAX = 4000
STATE_FILES = ("failure_memory/episodes.json", "failure_memory/lessons.json", "retry_bank/items.json",
               "candidate_state/object_skill_counts.json", "memory/curator_history.json",
               "memory/skill_curator_history.json")
ITERATION = re.compile(r"iteration_(\d+)\.json$")


# ---------- seam 1: the model ----------

def route_models(url: str, dialect: str, video: bool = True) -> None:
    """Every RATs model call to the Hermit endpoint at `url` (its chat completions are `url`/chat/completions); for a
    model that takes no video, each vision call built from images (no_video) and any video left dropped by RATs' own
    `_strip_videos_from_messages`."""
    import rats.agents.base_agent as base_agent
    from rats.llm import genai_backend
    target = url.rstrip("/") + "/chat/completions"
    if dialect == "openai":
        base_agent.OPENAI_API_URL = target       # RATs' OpenAI request form, and its `openai/` prefix stripped
    headers = {"Content-Type": "application/json"}  # no key: the endpoint holds it

    def api_config(model=None):
        return target, dict(headers)

    base_agent._get_api_config = api_config
    base_agent.is_bedrock_model = lambda model: False
    base_agent.should_use_gemini_proxy = lambda model: False
    genai_backend.is_available = lambda: False
    if not video:
        no_video()
        query = base_agent.query_llm

        def query_llm(messages, *args, **kwargs):
            return query(base_agent._strip_videos_from_messages(messages), *args, **kwargs)
        base_agent.query_llm = query_llm


def no_video() -> None:
    """Every RATs vision call built from images, as RATs builds it where it has no video: the visual verifier's
    sampled frames (up to eight; Verifier._frames_to_video_url gives none), the per-step verifier's images, the
    diagnoser's filmstrip (RATS_DIAGNOSER_VISUAL_INPUT=frames, RATs' own setting), and the feedback generator's media
    on its MolmoSpaces path (on LIBERO it attaches none)."""
    from rats.agents import feedback_generator, per_step_verifier, verifier
    verifier.Verifier._frames_to_video_url = lambda self, frames, **kwargs: None
    feedback_generator.FeedbackGenerator._frames_to_video_data_url = staticmethod(
        lambda frames, *, label, fps=20: (None, {"label": label, "frame_count": len(frames), "fps": fps}))
    per_step_verifier.video_file_to_data_url = lambda *args, **kwargs: None
    os.environ.setdefault("RATS_DIAGNOSER_VISUAL_INPUT", "frames")


def model_seams() -> None:
    """Seam 1 as the actor's environment sets it (HERMIT_RATS_URL, HERMIT_RATS_DIALECT, HERMIT_RATS_VIDEO)."""
    route_models(os.environ["HERMIT_RATS_URL"], os.environ.get("HERMIT_RATS_DIALECT", "chat"),
                 video=os.environ.get("HERMIT_RATS_VIDEO", "1") != "0")


def route_workers(root: Path) -> None:
    """RATs' parallel sub-agent workers started through this runner (`runner.py worker`), which gives each seam 1 before
    it runs RATs' worker script: LifelongLoop._dispatch_parallel_subagents starts each as
    [sys.executable, <RATs>/scripts/run_subagent_worker.py, ...], polls it and kills the rest after a winner, as it
    does in RATs' own runs."""
    import subprocess
    from rats.loop.lifelong_loop import LifelongLoop
    script, runner = (root / "scripts" / WORKER).resolve(), Path(__file__).resolve()
    base, dispatch = subprocess.Popen, LifelongLoop._dispatch_parallel_subagents

    class Popen(base):
        def __init__(self, args, *rest, **kwargs):
            if isinstance(args, (list, tuple)) and len(args) > 1 and _same_file(args[1], script):
                args = [args[0], str(runner), "worker", *(str(x) for x in args[1:])]
            super().__init__(args, *rest, **kwargs)

    def dispatch_routed(self, *args, **kwargs):
        subprocess.Popen = Popen                # only while RATs starts its workers; any other process as it was
        try:
            return dispatch(self, *args, **kwargs)
        finally:
            subprocess.Popen = base
    LifelongLoop._dispatch_parallel_subagents = dispatch_routed


def _same_file(value, path: Path) -> bool:
    try:
        return Path(str(value)).resolve() == path
    except (OSError, ValueError):
        return False


def worker(argv: list[str]) -> int:
    """`runner.py worker SCRIPT ARG ...`: RATs' sub-agent worker script with seam 1, its exit code."""
    import runpy
    if not argv:
        print("runner.py worker: RATs' scripts/run_subagent_worker.py and its arguments", file=sys.stderr)
        return 2
    script = Path(argv[0]).resolve()
    if script.name != WORKER or script.parent.name != "scripts":
        print(f"runner.py worker: {script} is not RATs' scripts/{WORKER}", file=sys.stderr)
        return 2
    root = script.parent.parent
    os.chdir(root)
    sys.path.insert(0, str(root))
    model_seams()
    sys.argv = [str(script), *argv[1:]]
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return 0


# ---------- seam 4: the native verdict ----------

def native_verdict() -> None:
    """RATs' Verifier counting its native vote alone (exec): the structured custom verifier's and the visual verifier's
    results kept in its evidence, their verdict as `vote` (not counted), so its success, its state hint and its
    failure analysis follow LIBERO's own check behind RATs' gate that the program ran (rats/agents/verifier.py)."""
    from rats.agents.verifier import Verifier
    for name in ("_run_custom_verifier", "_run_visual_verifier"):
        def recorded(self, *args, _run=getattr(Verifier, name), **kwargs):
            result = _run(self, *args, **kwargs)
            if isinstance(result, dict) and "success" in result:
                result = {**result, "vote": result["success"], "counted": False}
                del result["success"]
            return result
        setattr(Verifier, name, recorded)


def native(record: dict) -> dict | None:
    """An iteration's last verification as LIBERO checked it (RATs' native vote: task_completed, or reward >= 0.99),
    with whether the program ran (RATs' gate); None when no attempt was verified."""
    attempts = sorted(int(m.group(1)) for k in record if (m := VERIFICATION.fullmatch(str(k))))
    if not attempts:
        return None
    last = record.get(f"verification_attempt_{attempts[-1]}") or {}
    if not isinstance(last, dict):
        return None
    try:
        reward = float(last.get("reward") or 0.0)
    except (TypeError, ValueError):
        reward = 0.0
    evidence = last.get("details") if isinstance(last.get("details"), dict) else {}
    completed = bool(last.get("task_completed"))
    return {"attempt": attempts[-1], "task_completed": completed, "reward": reward,
            "program_ran": evidence.get("execution_success"), "success": completed or reward >= 0.99}


def software_egl_device() -> int:
    """The index of Mesa's software (llvmpipe) EGL device in EGL's device list (eglQueryDevicesEXT), the numbering
    MuJoCo's and robosuite's EGL backends take from MUJOCO_EGL_DEVICE_ID."""
    import ctypes
    egl = ctypes.CDLL("libEGL.so.1")
    egl.eglGetProcAddress.argtypes = [ctypes.c_char_p]
    egl.eglGetProcAddress.restype = ctypes.c_void_p
    devices, string = egl.eglGetProcAddress(b"eglQueryDevicesEXT"), egl.eglGetProcAddress(b"eglQueryDeviceStringEXT")
    if not devices or not string:
        raise RuntimeError("render: cpu, but EGL has no device enumeration (EGL_EXT_device_enumeration)")
    query_devices = ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                     ctypes.POINTER(ctypes.c_int))(devices)
    query_string = ctypes.CFUNCTYPE(ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int)(string)
    count = ctypes.c_int()
    query_devices(0, None, ctypes.byref(count))
    handles = (ctypes.c_void_p * max(count.value, 1))()
    query_devices(count.value, handles, ctypes.byref(count))
    for index in range(count.value):
        if b"EGL_MESA_device_software" in (query_string(handles[index], 0x3055) or b""):    # EGL_EXTENSIONS
            return index
    raise RuntimeError("render: cpu, but EGL lists no Mesa software device (Mesa's EGL with llvmpipe)")


# ---------- seams 2 and 3: the loop ----------

def hook_loop(first_iteration: int | None, out: Path, results: list, flush=lambda: None, scene: dict | None = None) \
        -> None:
    """LifelongLoop.run starting after `first_iteration`, with the loop's in-memory counters restored from and saved
    to out/loop.json and, given `scene` (play: what became of the restore goes into it), the last iteration's scene
    restored from and saved to out/scene/; each iteration's returned record kept in `results`, and `flush` called
    after each one (a row stopped at its timeout keeps the iterations it finished)."""
    from rats.loop.lifelong_loop import LifelongLoop
    run, save = LifelongLoop.run, LifelongLoop._save_iteration_result

    def run_hooked(self, num_iterations: int = 10):
        if first_iteration is not None and self._iteration < first_iteration:
            self._iteration = first_iteration
        restore_loop(self, out / LOOP_STATE)
        if scene is not None:
            scene.update(restore_scene(self, out))
        try:
            return run(self, num_iterations)
        finally:
            save_loop(self, out / LOOP_STATE)
            if scene is not None:
                scene["saved"] = save_scene(self, out)

    def save_hooked(self, result):
        # The pinned run() sends both normal outcomes and its own error records here.
        # A failure in save, flush, snapshot or logging can yield a second record for
        # the same iteration. That record supersedes the provisional verdict.
        row = outcome(result)
        if result.get("error_type"):
            row["error"] = f"{result['error_type']}: {result.get('error', '')}"
        if results and results[-1]["iteration"] == row["iteration"]:
            results[-1] = row
        else:
            results.append(row)
        if row.get("error"):
            # The upstream saver writes JSON, then exports artifacts and renders a report.
            # Withdraw any provisional success before a timeout can interrupt that work.
            try:
                flush()
            except Exception as exc:
                # run() catches ordinary exceptions and continues to the next trial. Never
                # continue with a score we know is stale if publishing the error also fails.
                raise SystemExit(os.EX_IOERR) from exc
            return save(self, result)
        try:
            save(self, result)
        except Exception as exc:
            row.update(success=False, error=f"{type(exc).__name__}: {exc}")
            flush()
            raise
        flush()

    LifelongLoop.run, LifelongLoop._save_iteration_result = run_hooked, save_hooked


def restore_loop(loop, path: Path) -> None:
    if not path.is_file():
        return
    saved = json.loads(path.read_text())
    for name in LOOP_FIELDS:
        if name in saved:
            setattr(loop, name, saved[name])
    if "episodes_since_last_distill" in saved and getattr(loop, "failure_memory", None) is not None:
        loop.failure_memory._episodes_since_last_distill = int(saved["episodes_since_last_distill"])


def save_loop(loop, path: Path) -> None:
    saved = {name: getattr(loop, name) for name in LOOP_FIELDS if hasattr(loop, name)}
    fm = getattr(loop, "failure_memory", None)
    if fm is not None and hasattr(fm, "_episodes_since_last_distill"):
        saved["episodes_since_last_distill"] = int(fm._episodes_since_last_distill)
    saved["iteration"] = int(getattr(loop, "_iteration", 0))
    path.write_text(json.dumps(jsonable(saved), indent=1))


def jsonable(value):
    return json.loads(json.dumps(value, default=str))


# ---------- the scene (seam 3) ----------

def bddl_file(env) -> Path | None:
    """The BDDL file of RATs' LIBERO environment, as LIBERO's problem keeps it (bddl_file_name), through RATs' code
    environment, its simulator, its LIBERO handle and LIBERO's render wrapper."""
    seen: set[int] = set()
    while env is not None and id(env) not in seen and len(seen) < 8:
        seen.add(id(env))
        name = getattr(env, "bddl_file_name", None)
        if isinstance(name, (str, os.PathLike)):
            return Path(name)
        env = next((v for v in (getattr(env, a, None) for a in ("low_level_env", "handle", "env")) if v is not None),
                   None)
    return None


def save_scene(loop, out: Path) -> str | None:
    """out/scene/: the scene the iteration left, if RATs generated it (a BDDL under its environment creator's
    folder), with the custom verifier RATs keeps for it; none for one of LIBERO's own scenes (the bootstrap task, in
    which the next process starts anyway). The BDDL's name, or None."""
    d = out / SCENE
    shutil.rmtree(d, ignore_errors=True)
    creator = getattr(loop, "env_creator", None)
    path = bddl_file(getattr(loop, "env", None))
    if creator is None or path is None or not BDDL_NAME.fullmatch(path.name):
        return None
    try:
        if not path.is_file() or not path.resolve().is_relative_to(Path(creator.bddl_dir).resolve()):
            return None
    except OSError:
        return None
    d.mkdir(parents=True)
    shutil.copy2(path, d / path.name)
    (d / SCENE_FILE).write_text(json.dumps({
        "bddl": path.name, "custom_verifier_code": str(getattr(loop, "_active_custom_verifier_code", "") or ""),
        "custom_verifier_goal": str(getattr(loop, "_active_custom_verifier_goal", "") or "")}, indent=1))
    return path.name


def restore_scene(loop, out: Path) -> dict:
    """The scene out/scene/ holds, rebuilt as RATs' environment creator builds a generated scene
    (EnvironmentCreator._instantiate_libero_env, with the bootstrap environment's API and flags) and made the loop's
    current one with its custom verifier. What happened: {"restored": name} or {"restore_error": why}; {} without a
    saved scene (the bootstrap task)."""
    d = out / SCENE
    try:
        saved = json.loads((d / SCENE_FILE).read_text())
    except (OSError, ValueError):
        return {}
    name = str(saved.get("bddl") or "") if isinstance(saved, dict) else ""
    creator = getattr(loop, "env_creator", None)
    if not BDDL_NAME.fullmatch(name) or not (d / name).is_file() or creator is None:
        return {"restore_error": f"no scene to rebuild ({name or 'no BDDL named'})"}
    try:
        target = Path(creator.bddl_dir) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(d / name, target)
        loop.env = creator._instantiate_libero_env(target, loop.env)
        loop._set_api_output_dir(loop.env)
    except Exception as exc:                      # noqa: BLE001 - the iteration starts in the bootstrap scene instead
        traceback.print_exc()
        return {"restore_error": f"{type(exc).__name__}: {exc}"}
    loop._active_custom_verifier_code = str(saved.get("custom_verifier_code") or "")
    loop._active_custom_verifier_goal = str(saved.get("custom_verifier_goal") or "")
    return {"restored": name}


def outcome(record: dict) -> dict:
    """What the Trainer's records keep of an iteration: its number, task, outcome (with its last verification's native
    check) and skills."""
    keep = ("iteration", "success", "total_attempts", "skills_learned", "skills_added", "skills_reused",
            "skills_failed", "failure_reason", "failure_category", "elapsed_seconds", "learned_skill_count",
            "skill_library_size", "failure_memory_episodes", "_env_created", "_env_error", "error", "error_type")
    out = {k: record.get(k) for k in keep if k in record}
    out["native"] = native(record)
    proposal = record.get("task_proposal") or {}
    out["task"] = {k: proposal.get(k) for k in ("activity_name", "language", "objects", "goal") if k in proposal}
    return jsonable(out)


# ---------- the play state ----------

def digest(record: dict) -> dict:
    """A play iteration's record as the next iteration's resume reads it: its scalar fields and lists of scalars,
    the task proposal's history fields and, after a success, the last program."""
    out = {}
    for key, value in record.items():
        if isinstance(value, (bool, int, float)) or value is None:
            out[key] = value
        elif isinstance(value, str) and not key.startswith("code_attempt_"):
            out[key] = value[:SCALAR_MAX]              # a failure reason, an env error: as the proposer reads them
        elif isinstance(value, list) and all(isinstance(v, (str, int, float, bool)) for v in value):
            out[key] = value
    proposal = record.get("task_proposal") or {}
    out["task_proposal"] = {k: proposal[k] for k in PROPOSAL_KEYS if k in proposal}
    # resume_from's _latest_code_attempt: the highest-numbered non-empty program
    attempts = sorted((int(m.group(1)), k) for k, v in record.items()
                      if (m := re.fullmatch(r"code_attempt_(\d+)", k)) and isinstance(v, str) and v.strip())
    if record.get("success") and attempts:
        out[attempts[-1][1]] = record[attempts[-1][1]]
    return jsonable(out)


def hand_back(out: Path) -> None:
    """out/hermit/adapter/: skills.json and state/ (the stores, the loop's counters, the scene, a digest per
    iteration)."""
    dest = out / "hermit" / "adapter"
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "state").mkdir(parents=True)
    shutil.copy2(out / "skills.json", dest / "skills.json")
    scene = [f"{SCENE}/{f.name}" for f in sorted((out / SCENE).glob("*")) if f.is_file()] \
        if (out / SCENE).is_dir() else []
    for rel in (*STATE_FILES, LOOP_STATE, *scene):
        if (out / rel).is_file():
            (dest / "state" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(out / rel, dest / "state" / rel)
    for f in sorted(out.glob("iteration_*.json")):
        m = ITERATION.search(f.name)
        try:
            record = json.loads(f.read_text())
        except ValueError:
            continue                          # an iteration that never finished writing: resume skips it too
        if isinstance(record, dict) and m and record.get("iteration") == int(m.group(1)):
            (dest / "state" / f.name).write_text(json.dumps(digest(record), indent=1))


def completed(out: Path) -> int:
    """The last play iteration the state holds (RATs' resume continues after it)."""
    return max((int(m.group(1)) for f in out.glob("iteration_*.json") if (m := ITERATION.search(f.name))), default=0)


# ---------- the commands ----------

def execution_timeout(root: Path, scale: float) -> int | None:
    """run_rats.py --timeout for a scale other than 1: RATs' configured execution timeout, as run_rats.py reads it
    (rats/config/default.yaml execution_timeout_seconds; 900 without it), times `scale`; None leaves RATs' own."""
    if scale == 1:
        return None
    import yaml
    path = root / "rats" / "config" / "default.yaml"
    cfg = (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}
    return max(1, round(int(cfg.get("execution_timeout_seconds", 900)) * scale))


def argv_timeout(a) -> list[str]:
    return [] if getattr(a, "timeout", None) is None else ["--timeout", str(a.timeout)]


def argv_play(a, out: Path) -> list[str]:
    n = completed(out)
    argv = ["--config", a.config, "--env-type", "libero", "--explore", "--iterations", str(n + 1),
            "--output-dir", str(out), "--skill-library", str(out / "skills.json"), *argv_timeout(a)]
    if n:
        argv += ["--resume", str(out)]          # in place: RATs' own resume of a run's output directory
    return argv + list(a.rats_arg or [])


def argv_exec(a, out: Path) -> list[str]:
    # scripts/run_rats_libero_pro_batch.py build_argv, with the init states this row names
    return ["--config", a.config, "--env-type", "libero", "--libero-suite", a.suite, "--libero-task", str(a.task),
            "--iterations", str(a.first_state + a.trials), "--fixed-task", "--no-skill-reuse", "--no-failure-memory",
            "--output-dir", str(out), "--skill-library", str(a.skills), *argv_timeout(a), *list(a.rats_arg or [])]


def row_settings(a, out: Path) -> dict:
    """What RATs' parser must read from a row's arguments (run_rats.py build_parser's dests): what the row is."""
    want = {"config": a.config, "env_type": "libero", "output_dir": str(out)}
    if a.mode == "play":
        n = completed(out)
        want.update(explore=True, fixed_task=False, iterations=n + 1, skill_library=str(out / "skills.json"),
                    resume=str(out) if n else None, libero_suite=None, libero_task=None,
                    # novel-task play: --catalog plays the bootstrap suite's own tasks (libero_spatial's, the
                    # validation rows)
                    catalog=False,
                    # the 60 LIBERO-PRO test tasks' descriptions in the proposer's prompt: never in play
                    proposer_include_eval_task_context=False)
    else:
        want.update(explore=False, fixed_task=True, iterations=a.first_state + a.trials, skill_library=str(a.skills),
                    resume=None, libero_suite=a.suite, libero_task=a.task, no_skill_reuse=True,
                    no_failure_memory=True)
    if getattr(a, "timeout", None) is not None:
        want["timeout"] = a.timeout                 # the scaled execution timeout (--timeout-scale)
    # In either mode: no mock environment (it reports task_completed at random), the library as the row gives it
    # (not merged with other libraries, nor filtered by tier), and no memory carried in from other runs
    want.update(mock=False, skill_library_merge=None, skill_library_min_tier=None, playtime_memory_seed=None,
                failure_memory_path=None)
    return want


def argv_problem(parser, rats_argv: list[str], want: dict, defaults=None) -> str | None:
    """Why RATs' own parser reads the row's arguments as another row (a rats_args flag in any spelling the parser
    takes: an abbreviation, `--flag=value`), with what `defaults` fills in after it (run_rats.py's own: the env
    config's top-level `rats:` block), or None."""
    try:
        ns = parser.parse_args(rats_argv)
    except SystemExit as exc:
        return f"run_rats.py's parser refused the arguments (exit {exc.code})"
    if defaults is not None:
        try:
            defaults(ns)
        except Exception as exc:                    # noqa: BLE001 - a config run_rats.py could not read either
            return f"run_rats.py's defaults from the env config failed: {type(exc).__name__}: {exc}"
    for dest, value in want.items():
        if not hasattr(ns, dest):
            return f"run_rats.py has no --{dest.replace('_', '-')} (another RATs commit than the pinned one?)"
        if getattr(ns, dest) != value:
            return (f"agent.params.rats_args (or the env config's rats: block) set run_rats.py's "
                    f"--{dest.replace('_', '-')} to {getattr(ns, dest)!r}; "
                    f"the row sets {value!r}")
    return None


def write_checkpoint(path: Path, result: dict) -> None:
    """Publish a complete snapshot so stopping a worker cannot truncate the previous trial."""
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(jsonable(result), stream, indent=1)
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["worker"]:
        return worker(argv[1:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=["play", "exec"])
    ap.add_argument("--rats-root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--config", required=True, help="RATs' env config, relative to its checkout")
    ap.add_argument("--skills", type=Path, help="exec: the library, frozen")
    ap.add_argument("--suite")
    ap.add_argument("--task", type=int)
    ap.add_argument("--first-state", type=int, default=0)
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--rats-arg", action="append", help="one more argument for run_rats.py (as --rats-arg=--flag)")
    ap.add_argument("--timeout-scale", type=float, default=1.0,
                    help="RATs' configured execution timeout times this (the actor's render: cpu); 1 leaves it")
    a = ap.parse_args(argv)
    if not 0 < a.timeout_scale < float("inf"):
        ap.error("--timeout-scale: a finite factor above 0")
    root, out = a.rats_root.resolve(), a.out.resolve()
    a.timeout = execution_timeout(root, a.timeout_scale)
    (out / "hermit").mkdir(parents=True, exist_ok=True)
    os.chdir(root)                                  # RATs' paths are relative to its checkout
    sys.path.insert(0, str(root))
    if os.environ.get("HERMIT_RATS_RENDER") == "cpu":
        os.environ["MUJOCO_EGL_DEVICE_ID"] = str(software_egl_device())
    model_seams()
    route_workers(root)
    if a.mode == "exec":
        native_verdict()
    results: list = []
    scene: dict | None = {} if a.mode == "play" else None
    if a.mode == "exec" and (a.skills is None or a.suite is None or a.task is None):
        ap.error("exec needs --skills, --suite and --task")
    rats_argv = argv_play(a, out) if a.mode == "play" else argv_exec(a, out)
    want = row_settings(a, out)

    def write(error, running=False):
        result = {"mode": a.mode, "argv": rats_argv, "iterations": results, "error": error}
        if running:
            result["running"] = True                # RATs had not finished: the iterations so far
        if a.mode == "exec":
            result.update(suite=a.suite, task=a.task, first_state=a.first_state, trials=a.trials)
        else:
            result["scene"] = scene
        write_checkpoint(out / "hermit" / "result.json", result)
    hook_loop(None if a.mode == "play" else a.first_state, out, results, lambda: write(None, running=True), scene)
    from scripts import run_rats
    if hasattr(run_rats, "_apply_rats_runtime_defaults") and hasattr(run_rats, "_load_run_config_payload"):
        def defaults(ns) -> None:
            # what run_rats.py fills in from the env config's top-level `rats:` block before it runs (its main:
            # _load_run_config_payload, then _apply_rats_runtime_defaults), the CLI's settings first
            run_rats._apply_rats_runtime_defaults(ns, run_rats._load_run_config_payload(ns.config))
        error = argv_problem(run_rats.build_parser(), rats_argv, want, defaults)
    else:
        error = "run_rats.py has no _apply_rats_runtime_defaults (another RATs commit than the pinned one?)"
    if error:
        print(f"runner: {error}", file=sys.stderr)
        write(error)
        return 1
    sys.argv = [str(root / "scripts" / "run_rats.py"), *rats_argv]
    try:
        run_rats.main()
    except SystemExit as exc:
        if exc.code not in (0, None):
            error = f"run_rats.py exited with {exc.code}"
    except BaseException as exc:                  # noqa: BLE001 - what failed goes into the result
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    if a.mode == "play" and (out / "skills.json").is_file():
        hand_back(out)
    # A failed replacement leaves the earlier, possibly provisional score intact.
    # Report the failure through the exit status even if the disk cannot take another byte.
    try:
        write(error)
    except Exception:
        traceback.print_exc()
        return os.EX_IOERR
    return 0 if error is None else 1


if __name__ == "__main__":
    sys.exit(main())
