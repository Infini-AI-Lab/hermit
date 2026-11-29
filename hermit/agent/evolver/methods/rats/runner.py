"""RATs' own entry point, scripts/run_rats.py main() (Playful-RATs/RATs, the commit the examples' launcher pins), run in
RATs' venv inside the RATs actor's sandbox (actor.py), with three seams and nothing else of RATs changed.

    python runner.py play --rats-root R --out O --config C [--rats-arg=--flag ...]
        one play iteration of `run_rats.py --env-type libero --explore`, resumed from O (the actor laid the adapter's
        state out there as RATs' output directory: skills.json, failure_memory/, retry_bank/, candidate_state/,
        memory/, iteration_<n>.json); writes O/hermit/adapter/ (skills.json and state/) for the Evolver.
    python runner.py exec --rats-root R --out O --skills K --suite S --task T --first-state F --trials N --config C
        RATs Exec on one task with the library frozen, as RATs' LIBERO-PRO batch driver runs a job
        (scripts/run_rats_libero_pro_batch.py: --fixed-task --no-skill-reuse --no-failure-memory, one process for
        all of the task's trials); trial j runs in the task's init state F + j.

The seams:
1. Every model call goes to HERMIT_RATS_URL, the actor's metered endpoint (the provider's key never enters the
   sandbox): rats.agents.base_agent's `_get_api_config` names it, and Bedrock, Vertex and the Gemini proxy are off.
   HERMIT_RATS_DIALECT=openai keeps RATs' OpenAI request form (reasoning_effort, max_completion_tokens), as RATs
   builds it for an `openai/...` model; otherwise its generic one (temperature, max_tokens). HERMIT_RATS_VIDEO=0 (a
   model that takes no video) drops the videos RATs attaches to its vision calls, with RATs' own
   `_strip_videos_from_messages`.
2. In exec, LifelongLoop.run starts after iteration F (--first-state): RATs resets each iteration's env with seed =
   the iteration's number, and its LIBERO env puts a task in init state (seed - 1) % 50
   (rats/envs/simulators/libero.py), so trial j (iteration F + j + 1) runs in init state F + j.
3. A play iteration is one process: what a continuous RATs run keeps in memory between iterations (the curation and
   skill-proposal counters, the curator's rolling history, the failure memory's distillation counter) is restored
   from state/loop.json before it and saved after it; everything else RATs carries already lives in its output
   directory, which its own --resume reads.

HERMIT_RATS_RENDER=cpu (the actor's `render: cpu`, Mesa the only EGL vendor) points MuJoCo's EGL backend at Mesa's
software device as this sandbox lists it (MUJOCO_EGL_DEVICE_ID): where RATs renders, not what it does.

O/hermit/result.json holds what each iteration returned, as LifelongLoop._run_one_iteration returned it in this
process. This file runs under RATs' Python (3.10) and imports nothing of Hermit.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import traceback

LOOP_STATE = "loop.json"
# What of the loop a continuous run keeps in memory between iterations (rats/loop/lifelong_loop.py __init__)
LOOP_FIELDS = ("_iters_since_skill_proposal", "_iters_since_curate", "_iter_history_for_curator")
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
    model that takes no video, each call's videos dropped by RATs' own `_strip_videos_from_messages` (what RATs does
    for a fallback model without video), its images and text kept."""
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
        query = base_agent.query_llm

        def query_llm(messages, *args, **kwargs):
            return query(base_agent._strip_videos_from_messages(messages), *args, **kwargs)
        base_agent.query_llm = query_llm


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

def hook_loop(first_iteration: int | None, out: Path, results: list, flush=lambda: None) -> None:
    """LifelongLoop.run starting after `first_iteration`, with the loop's in-memory counters restored from and saved
    to out/loop.json; each iteration's returned record kept in `results`, and `flush` called after each one (a row
    stopped at its timeout keeps the iterations it finished)."""
    from rats.loop.lifelong_loop import LifelongLoop
    run, one = LifelongLoop.run, LifelongLoop._run_one_iteration

    def run_hooked(self, num_iterations: int = 10):
        if first_iteration is not None and self._iteration < first_iteration:
            self._iteration = first_iteration
        restore_loop(self, out / LOOP_STATE)
        try:
            return run(self, num_iterations)
        finally:
            save_loop(self, out / LOOP_STATE)

    def one_hooked(self):
        try:
            record = one(self)
        except BaseException as exc:
            results.append({"iteration": self._iteration, "success": False, "error": f"{type(exc).__name__}: {exc}"})
            flush()
            raise
        results.append(outcome(record))
        flush()
        return record

    LifelongLoop.run, LifelongLoop._run_one_iteration = run_hooked, one_hooked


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


def outcome(record: dict) -> dict:
    """What the Trainer's records keep of an iteration: its number, task, outcome and skills."""
    keep = ("iteration", "success", "total_attempts", "skills_learned", "skills_added", "skills_reused",
            "skills_failed", "failure_reason", "failure_category", "elapsed_seconds", "learned_skill_count",
            "skill_library_size", "failure_memory_episodes", "_env_created", "_env_error", "error", "error_type")
    out = {k: record.get(k) for k in keep if k in record}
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
    """out/hermit/adapter/: skills.json and state/ (the stores, the loop's counters, a digest per iteration)."""
    dest = out / "hermit" / "adapter"
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "state").mkdir(parents=True)
    shutil.copy2(out / "skills.json", dest / "skills.json")
    for rel in (*STATE_FILES, LOOP_STATE):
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

def argv_play(a, out: Path) -> list[str]:
    n = completed(out)
    argv = ["--config", a.config, "--env-type", "libero", "--explore", "--iterations", str(n + 1),
            "--output-dir", str(out), "--skill-library", str(out / "skills.json")]
    if n:
        argv += ["--resume", str(out)]          # in place: RATs' own resume of a run's output directory
    return argv + list(a.rats_arg or [])


def argv_exec(a, out: Path) -> list[str]:
    # scripts/run_rats_libero_pro_batch.py build_argv, with the init states this row names
    return ["--config", a.config, "--env-type", "libero", "--libero-suite", a.suite, "--libero-task", str(a.task),
            "--iterations", str(a.first_state + a.trials), "--fixed-task", "--no-skill-reuse", "--no-failure-memory",
            "--output-dir", str(out), "--skill-library", str(a.skills), *list(a.rats_arg or [])]


def main(argv=None) -> int:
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
    a = ap.parse_args(argv)
    root, out = a.rats_root.resolve(), a.out.resolve()
    (out / "hermit").mkdir(parents=True, exist_ok=True)
    os.chdir(root)                                  # RATs' paths are relative to its checkout
    sys.path.insert(0, str(root))
    if os.environ.get("HERMIT_RATS_RENDER") == "cpu":
        os.environ["MUJOCO_EGL_DEVICE_ID"] = str(software_egl_device())
    route_models(os.environ["HERMIT_RATS_URL"], os.environ.get("HERMIT_RATS_DIALECT", "chat"),
                 video=os.environ.get("HERMIT_RATS_VIDEO", "1") != "0")
    results: list = []
    if a.mode == "exec" and (a.skills is None or a.suite is None or a.task is None):
        ap.error("exec needs --skills, --suite and --task")
    rats_argv = argv_play(a, out) if a.mode == "play" else argv_exec(a, out)

    def write(error, running=False):
        result = {"mode": a.mode, "argv": rats_argv, "iterations": results, "error": error}
        if running:
            result["running"] = True                # RATs had not finished: the iterations so far
        if a.mode == "exec":
            result.update(suite=a.suite, task=a.task, first_state=a.first_state, trials=a.trials)
        (out / "hermit" / "result.json").write_text(json.dumps(jsonable(result), indent=1))
    hook_loop(None if a.mode == "play" else a.first_state, out, results, lambda: write(None, running=True))
    from scripts import run_rats
    error = None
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
    write(error)
    return 0 if error is None else 1


if __name__ == "__main__":
    sys.exit(main())
