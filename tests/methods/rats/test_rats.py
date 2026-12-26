"""RATs (hermit/agent/evolver/methods/rats/): the rats template (RATs' skill library and play state, and its check),
the task rows and splits (rows.py), the runner's seams into RATs' own entry point (runner.py), the actor that runs it
in a sandbox of its own behind a metered endpoint (actor.py), the Evolver that applies a play iteration's state
(evolver.py), and the example's judge and configs (examples/libero/rats/), through the Trainer and `evaluate`.

RATs is a stand-in written here (FAKE_RATS): the modules the runner touches, with the code paths it relies on as RATs
has them at the commit the example pins (Playful-RATs/RATs 1fd2ef5): scripts/run_rats.py main and build_parser (its
flags), the iteration loop of LifelongLoop.run (`for i in range(start, num_iterations): self._iteration = i + 1`, an
exception saved as the iteration's error record, each record saved as iteration_<n>.json) and its resume after the
last saved iteration (rats/loop/lifelong_loop.py), the live environment the next iteration reads (its BDDL file under
the environment creator's folder, LIBERO's `bddl_file_name` behind RATs' wrappers) and the custom verifier RATs keeps
for it, the parallel sub-agents as worker processes ([sys.executable, scripts/run_subagent_worker.py]), the Verifier's
vote (the program ran and any of native, structured custom, visual; a video when it has two frames or more), the video
encoders of the feedback generator and the per-step verifier, query_llm's routing (rats/agents/base_agent.py:
`_get_api_config`, the `openai/` prefix stripped for OPENAI_API_URL, Bedrock and the Gemini proxy first) and
genai_backend.is_available. The LIBERO env's init state is (seed - 1) % 50 with seed the iteration's number
(rats/envs/simulators/libero.py). The
provider is a local HTTP server answering as an OpenAI-compatible endpoint does. No simulator, no GPU (the sandbox's
GPU binding is the one stand-in at its edge), no network."""
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import textwrap
import threading

import pytest
import yaml

from claude_stand import bwrap_works
from hermit import sandbox as S
from hermit.agent.evolver.base import Access, Progress, StepContext, Workspace
from hermit.agent.evolver.methods.rats import actor as A
from hermit.agent.evolver.methods.rats import evolver as E
from hermit.agent.evolver.methods.rats import runner as R
from hermit.config import Config
from hermit.evaluate import evaluate
from hermit.spec import check_spec
from hermit.task import Benchmark
from hermit.trainer.trainer import Trainer

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "rats"
EXAMPLE = ROOT / "examples" / "libero" / "rats"


def _load(name: str, path: Path):
    spec_ = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)
    return module


CHECK = _load("rats_check", TEMPLATE / ".hermit" / "check.py")
JUDGE = _load("rats_judge", EXAMPLE / "judge.py")
Rw = _load("rats_rows", EXAMPLE / "rows.py")              # the example's: agents never import the task layer
F = _load("cap_fakes", ROOT / "examples" / "cap_harness" / "utils" / "tests" / "cap_fakes.py")
tmp_path = F.tmp_path                       # a fixture: a directory outside /tmp, for the template check's sandbox
PRIMITIVES = json.loads((TEMPLATE / "skills.json").read_text())


def _free_ports(n: int) -> list[int]:
    """Loopback ports nothing listens on now: the stand-in's vision services, so that a sandbox's probe of the ports
    it forwards reaches no real service of RATs' (8114, 8115, 8116, 5556 on a host that runs them)."""
    socks = [socket.socket() for _ in range(n)]
    try:
        for sock in socks:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in socks]
    finally:
        for sock in socks:
            sock.close()


SAM3, GRASPNET, PYROKI, GRASPGEN, MOLMO = _free_ports(5)


def api_servers(*ports: int) -> str:
    return "env: {}\napi_servers:\n" + "".join(f"  - {{port: {port}}}\n" for port in ports)


def learned(name: str, code: str | None = None, **fields) -> dict:
    """A learned skill as RATs' SkillLibrary.add_skill records it."""
    return {"name": name, "description": f"{name}, learned in play", "is_primitive": False, "tier": "experimental",
            "usage_count": 2, "success_count": 1,
            "code": code or f"def {name}(obj):\n    pose = get_object_pose(obj)\n    return move_to(pose)\n", **fields}


FAKE_RATS = {
    "rats/__init__.py": "",
    "rats/agents/__init__.py": "",
    "rats/llm/__init__.py": "",
    "rats/loop/__init__.py": "",
    # RATs' scripts/ is a namespace package; here a regular one, which wins over a `scripts` package the test's
    # interpreter may have installed (RATs' venv has none)
    "scripts/__init__.py": "",
    "rats/llm/genai_backend.py": '''
        def is_available():
            return True                          # RATs would send every call to Vertex
        ''',
    "rats/agents/base_agent.py": '''
        import json, os, urllib.request
        OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"
        SENT = []

        def _get_api_config(model=None):
            return "https://openrouter.invalid/api/v1/chat/completions", {"Authorization": "Bearer from-the-env"}

        def is_bedrock_model(model):
            return True

        def should_use_gemini_proxy(model):
            return True

        def _strip_videos_from_messages(messages):
            stripped = []
            for msg in messages:
                content = msg.get("content")
                if not isinstance(content, list):
                    stripped.append(msg)
                    continue
                blocks = [b for b in content if not (isinstance(b, dict) and b.get("type") == "image_url" and
                                                     str((b.get("image_url") or {}).get("url", "")).startswith("data:video"))]
                stripped.append({**msg, "content": blocks})
            return stripped

        def query_llm(messages, *, model=None, max_tokens=64):
            from rats.llm import genai_backend
            model = model or os.environ["RATS_LLM_MODEL"]
            if is_bedrock_model(model) or should_use_gemini_proxy(model) or genai_backend.is_available():
                raise RuntimeError("sent past the endpoint")
            url, headers = _get_api_config(model)
            if url == OPENAI_API_URL and model.startswith("openai/"):
                payload = {"model": model.split("/", 1)[1], "messages": messages, "max_completion_tokens": max_tokens,
                           "reasoning_effort": "low"}
            else:
                payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
            request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                             headers={**headers, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.loads(response.read())
            SENT.append({"url": url, "headers": headers, "payload": payload})
            return {"content": body["choices"][0]["message"]["content"]}
        ''',
    # RATs' Verifier as its verify() combines its votes: success = the program ran and (native or structured custom or
    # visual); the visual verifier sends a video when it has two frames or more, else the frames as images
    "rats/agents/verifier.py": '''
        from rats.agents import base_agent

        class Verifier:
            def _frames_to_video_url(self, frames, *, max_frames=24, fps=6):
                return "data:video/mp4;base64,VVVV" if len(frames) >= 2 else None

            def _run_custom_verifier(self, code, env):
                return {"success": False}

            def _run_visual_verifier(self, execution_result, task_proposal, artifact_image_path=None):
                frames = execution_result.get("frames") or []
                if frames:
                    video = self._frames_to_video_url(frames) if len(frames) >= 2 else None
                    media = [video] if video else [f"data:image/png;base64,{f}" for f in frames[:8]]
                    base_agent.query_llm([{"role": "user", "content": [
                        {"type": "text", "text": f"did the robot {task_proposal['language']}"},
                        *({"type": "image_url", "image_url": {"url": u}} for u in media)]}])
                return {"success": bool(execution_result.get("vlm_says")), "confidence": 0.9}

            def verify(self, execution_result, task_proposal, env=None, artifact_dir=None, **kwargs):
                reward = float(execution_result.get("reward", 0.0) or 0.0)
                completed = bool(execution_result.get("task_completed", False))
                ran = bool(execution_result.get("success", False))
                native = completed or reward >= 0.99
                custom = self._run_custom_verifier("", env) if task_proposal.get("custom_verifier_code") else {}
                visual = self._run_visual_verifier(execution_result, task_proposal)
                votes = {"native": native, "structured_custom": custom.get("success") is True,
                         "visual_custom": visual.get("success") is True}
                return {"success": ran and any(votes.values()), "reward": reward, "task_completed": completed,
                        "evidence": {"execution_success": ran, "verifier_votes": votes,
                                     "visual_custom_verifier": visual}}
        ''',
    "rats/agents/feedback_generator.py": '''
        class FeedbackGenerator:
            @staticmethod
            def _frames_to_video_data_url(frames, *, label, fps=20):
                return "data:video/mp4;base64,WWWW", {"label": label, "frame_count": len(frames), "fps": fps}
        ''',
    "rats/agents/per_step_verifier.py": '''
        def video_file_to_data_url(path, mime=None):
            return "data:video/mp4;base64,XXXX"
        ''',
    # RATs' parallel sub-agent worker: a process of its own, which builds its own environment and calls the model
    "scripts/run_subagent_worker.py": '''
        import argparse, json, sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

        def main():
            ap = argparse.ArgumentParser()
            ap.add_argument("--approach")
            ap.add_argument("--output-json")
            a = ap.parse_args()
            from rats.agents import base_agent
            try:
                base_agent.query_llm([{"role": "user", "content": f"sub-agent: {a.approach}"}])
                out = {"success": True, "url": base_agent.SENT[-1]["url"], "argv0": sys.argv[0]}
            except Exception as exc:
                out = {"success": False, "error": str(exc)}
            Path(a.output_json).write_text(json.dumps(out))
            return 0

        if __name__ == "__main__":
            raise SystemExit(main())
        ''',
    "rats/loop/lifelong_loop.py": '''
        import json, os, shutil, signal, socket, subprocess, sys, time
        from pathlib import Path
        from rats.agents import base_agent, feedback_generator, per_step_verifier
        from rats.agents.verifier import Verifier

        LIBERO = Path("rats/third_party/LIBERO-PRO/libero/libero")

        class FailureMemory:
            def __init__(self):
                self._episodes_since_last_distill = 0

        class Problem:                                  # LIBERO's problem, which keeps its BDDL file's name
            def __init__(self, path):
                self.bddl_file_name = str(path)

        class Wrapped:                                  # RATs' code env > its simulator > LIBERO handle > render env
            def __init__(self, path, depth):
                setattr(self, ("low_level_env", "handle", "env", "env")[depth],
                        Wrapped(path, depth + 1) if depth < 3 else Problem(path))

        def bddl_of(env):
            return Path(env.low_level_env.handle.env.env.bddl_file_name)

        class EnvironmentCreator:
            def __init__(self, out):
                self.bddl_dir = out / "generated_bddl"

            def _instantiate_libero_env(self, bddl_path, old_env):
                assert Path(bddl_path).read_text().startswith("(define (problem")
                return Wrapped(bddl_path, 0)

        def shown(path):
            if path.is_dir():
                return sorted(p.name for p in path.iterdir())
            return path.stat().st_size if path.is_file() else None

        class LifelongLoop:
            def __init__(self, args):
                self.args, self.out = args, Path(args.output_dir)
                # RATs' own copy of the library in its output directory (LifelongLoop.__init__): the library it is
                # given is read once, never written; the run's copy takes the usage counts
                self.skills = self.out / "skills.json"
                if not self.skills.exists():
                    shutil.copy2(args.skill_library, self.skills)
                self._iteration = 0
                self._iters_since_skill_proposal = self._iters_since_curate = 0
                self._iter_history_for_curator = []
                self.failure_memory = FailureMemory()
                self._bootstrap_activity = None
                self._active_custom_verifier_code = self._active_custom_verifier_goal = ""
                self.env = Wrapped(LIBERO / "bddl_files/libero_spatial/a.bddl", 0)    # the config's bootstrap task
                self.env_creator = EnvironmentCreator(self.out) if args.explore else None
                if args.resume:
                    done = [int(f.stem.split("_")[1]) for f in Path(args.resume).glob("iteration_*.json")]
                    self._iteration = max(done, default=0)

            def run(self, num_iterations=10):
                for i in range(self._iteration, num_iterations):
                    self._iteration = i + 1
                    try:
                        result = self._run_one_iteration()
                        self._save_iteration_result(result)
                        if os.environ.get("FAKE_RATS_SNAPSHOT_ERROR") == str(self._iteration):
                            raise OSError("snapshot failed")
                    except Exception as e:
                        if os.environ.get("FAKE_RATS_CHECKPOINT_ERROR"):
                            replace = os.replace

                            def fail_checkpoint(src, dst):
                                if Path(dst).name == "result.json":
                                    raise OSError("checkpoint failed")
                                replace(src, dst)

                            os.replace = fail_checkpoint
                        result = {"iteration": self._iteration, "error": str(e), "error_type": type(e).__name__,
                                  "success": False}
                        self._save_iteration_result(result)
                if os.environ.get("FAKE_RATS_SUMMARY_ERROR"):
                    raise OSError("summary failed")
                return {}

            def _save_iteration_result(self, result):
                if os.environ.get("FAKE_RATS_SAVE_ERROR") == str(self._iteration) and "error" not in result:
                    raise OSError("iteration save failed")
                (self.out / f"iteration_{self._iteration:03d}.json").write_text(json.dumps(result))
                if result.get("error_type") and os.environ.get("FAKE_RATS_KILL_IN_EXPORT"):
                    os.kill(os.getpid(), signal.SIGKILL)

            def probe(self, n):
                closed = int(os.environ.get("FAKE_RATS_CLOSED_PORT", "9"))
                try:
                    socket.create_connection(("127.0.0.1", closed), timeout=2).close()
                    reached = True
                except OSError:
                    reached = False
                try:
                    Path("planted.txt").write_text("x")
                    wrote = True
                except OSError:
                    wrote = False
                try:
                    with open(self.args.skill_library, "a"):
                        frozen = False
                except OSError:
                    frozen = True
                info = {"git": shown(Path(".git")), "outputs": shown(Path("outputs")),
                        "dotenv": shown(Path(".env")), "openrouterkey": shown(Path(".openrouterkey")),
                        "perturbation_specs": shown(Path("rats/third_party/LIBERO-PRO/libero_ood")),
                        "authors_library": shown(Path("skill_library/learned_by_authors.json")),
                        "primitives": shown(Path("skill_library/libero_skills.json")),
                        "held_out": shown(LIBERO / "bddl_files/libero_object_swap"),
                        "original": shown(LIBERO / "bddl_files/libero_spatial"),
                        "reached_closed_port": reached, "wrote_rats_root": wrote, "library_frozen": frozen,
                        "env": dict(os.environ)}
                (self.out / f"probe-{n}.json").write_text(json.dumps(info))

            def _set_api_output_dir(self, env):
                self.api_output_dir = self.out

            def _dispatch_parallel_subagents(self, k):
                # one worker process per approach, as RATs starts them: [sys.executable, its worker script, ...]
                worker = Path(__file__).resolve().parent.parent.parent / "scripts" / "run_subagent_worker.py"
                procs, outs = [], []
                for i in range(k):
                    outs.append(self.out / f"sub_w{i}.json")
                    procs.append(subprocess.Popen([sys.executable, str(worker), "--approach", f"approach {i}",
                                                   "--output-json", str(outs[-1])]))
                for proc in procs:
                    proc.wait(timeout=60)
                return [json.loads(o.read_text()) for o in outs]

            def attempts(self, n, record):
                # RATs' attempts: each verified; FAKE_RATS_VLM_ONLY's iterations fail LIBERO's check on the first one,
                # with the VLM judging it solved; FAKE_RATS_NATIVE_LATER's pass it on the second
                vlm_only = str(n) in os.environ.get("FAKE_RATS_VLM_ONLY", "").split(",")
                later = str(n) in os.environ.get("FAKE_RATS_NATIVE_LATER", "").split(",")
                frames = [f"F{i}" for i in range(int(os.environ.get("FAKE_RATS_FRAMES", "0")))]
                for attempt in (1, 2):
                    completed = (not vlm_only) if attempt == 1 else later
                    v = Verifier().verify({"success": True, "task_completed": completed,
                                           "reward": 1.0 if completed else 0.0, "frames": frames,
                                           "vlm_says": vlm_only and attempt == 1}, {"language": f"task {n}"})
                    record[f"verification_attempt_{attempt}"] = {
                        "success": v["success"], "reward": v["reward"], "task_completed": v["task_completed"],
                        "details": v["evidence"]}
                    if v["success"]:
                        break
                record.update(success=bool(v["success"]), total_attempts=attempt)

            def _run_one_iteration(self):
                n = self._iteration
                if os.environ.get("FAKE_RATS_PROBE"):
                    self.probe(n)
                if str(n) in os.environ.get("FAKE_RATS_FAIL", "").split(","):
                    raise RuntimeError("the env did not instantiate")
                if str(n) in os.environ.get("FAKE_RATS_HANG", "").split(","):
                    time.sleep(600)
                if str(n) in os.environ.get("FAKE_RATS_KILL", "").split(","):
                    os.kill(os.getpid(), signal.SIGKILL)        # as the OOM killer stops it: no exception, no exit
                before = {"_iters_since_curate": self._iters_since_curate,
                          "_iters_since_skill_proposal": self._iters_since_skill_proposal,
                          "history": len(self._iter_history_for_curator),
                          "episodes_since_last_distill": self.failure_memory._episodes_since_last_distill}
                reply = base_agent.query_llm([{"role": "user", "content": [
                    {"type": "text", "text": f"propose a task for iteration {n}"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                    {"type": "image_url", "image_url": {"url": "data:video/mp4;base64,BBBB"}}]}])
                library = json.loads(self.skills.read_text())
                record = {"iteration": n, "counters_before": before, "sent": base_agent.SENT[-1],
                          "init_state": (n - 1) % 50,
                          "library": [s["name"] for s in library if not s.get("is_primitive")],
                          "media": {"verifier": Verifier()._frames_to_video_url(["a", "b"]),
                                    "feedback": feedback_generator.FeedbackGenerator._frames_to_video_data_url(
                                        ["a", "b"], label="trajectory_video")[0],
                                    "per_step": per_step_verifier.video_file_to_data_url("step.mp4"),
                                    "diagnoser": os.environ.get("RATS_DIAGNOSER_VISUAL_INPUT", "video")}}
                self.attempts(n, record)
                if not self.args.explore:
                    if record["success"]:                       # record_usage on the run's copy, saved
                        for s in library:
                            if not s.get("is_primitive"):
                                s["usage_count"] = s.get("usage_count", 0) + 1
                                s["success_count"] = s.get("success_count", 0) + 1
                        self.skills.write_text(json.dumps(library))
                    record.update(suite=self.args.libero_suite, task=self.args.libero_task)
                    return record
                # the scene: the one the last iteration left; a new one generated unless its creation fails, when
                # RATs falls back to the current one (with the custom verifier RATs keeps for it)
                if self._bootstrap_activity is None:
                    self._bootstrap_activity = bddl_of(self.env).stem
                record.update(scene_before=bddl_of(self.env).name, verifier_before=self._active_custom_verifier_code)
                if str(n) in os.environ.get("FAKE_RATS_ENV_FAIL", "").split(","):
                    record["_env_created"] = False
                else:
                    self.env_creator.bddl_dir.mkdir(parents=True, exist_ok=True)
                    path = self.env_creator.bddl_dir / f"put_it_{n}_0123abcd.bddl"
                    path.write_text(f"(define (problem LIBERO_Tabletop_Manipulation)\\n  (:language put it {n})\\n)\\n")
                    self.env = self.env_creator._instantiate_libero_env(path, self.env)
                    self._active_custom_verifier_code = f"def check_{n}(env): return True"
                    self._active_custom_verifier_goal = f"put it {n}"
                    record["_env_created"] = True
                record["bootstrap"] = self._bootstrap_activity
                if os.environ.get("FAKE_RATS_SUBAGENTS"):
                    record["subagents"] = self._dispatch_parallel_subagents(int(os.environ["FAKE_RATS_SUBAGENTS"]))
                self._iters_since_curate += 1
                self._iters_since_skill_proposal += 1
                self._iter_history_for_curator.append({"iteration": n})
                self.failure_memory._episodes_since_last_distill += 1
                library.append({"name": f"place_on_{n}", "description": "place it", "is_primitive": False,
                                "tier": "experimental", "usage_count": 1, "success_count": 1,
                                "code": f"def place_on_{n}(obj):\\n    return move_to(get_object_pose(obj))\\n"})
                (self.out / "skills.json").write_text(json.dumps(library))
                memory = self.out / "failure_memory"
                memory.mkdir(exist_ok=True)
                episodes = json.loads((memory / "episodes.json").read_text()) if (memory / "episodes.json").exists() else []
                (memory / "episodes.json").write_text(json.dumps(episodes + [{"iteration": n, "failure": "missed"}]))
                record.update(task_proposal={"language": reply["content"], "activity_name": f"task_{n}",
                                             "objects": ["bowl"], "_playtime": True, "_rendered_scene": {"rgb": [1]}},
                              code_attempt_1="def first(): pass", code_attempt_2=f"def solution_{n}(): pass",
                              code_attempt_3="  ",
                              attempt_details=[{"nested": True}], skills_learned=[f"place_on_{n}"])
                return record
        ''',
    "scripts/run_rats.py": '''
        import argparse, json, os, shutil, signal, sys
        from pathlib import Path
        from rats.loop.lifelong_loop import LifelongLoop

        def build_parser():
            ap = argparse.ArgumentParser()
            for flag in ("--config", "--env-type", "--output-dir", "--skill-library", "--resume", "--libero-suite"):
                ap.add_argument(flag)
            ap.add_argument("--iterations", type=int, default=10)
            ap.add_argument("--libero-task", type=int)
            ap.add_argument("--max-retries", type=int, default=5)
            ap.add_argument("--timeout", type=int)
            for flag in ("--skill-library-merge", "--skill-library-min-tier", "--playtime-memory-seed",
                         "--failure-memory-path"):
                ap.add_argument(flag)
            for flag in ("--explore", "--fixed-task", "--no-skill-reuse", "--no-failure-memory", "--catalog",
                         "--proposer-include-eval-task-context", "--mock"):
                ap.add_argument(flag, action="store_true")
            return ap

        def _load_run_config_payload(config_path):
            import yaml
            try:
                payload = yaml.safe_load(open(config_path)) or {}
            except Exception:
                return {}
            return payload if isinstance(payload, dict) else {}

        def _apply_rats_runtime_defaults(args, cfg):
            # the config's top-level rats: block fills what the CLI left unset; a true flag turns one on
            runtime = cfg.get("rats") or {}
            for key in ("skill_library", "skill_library_merge", "skill_library_min_tier", "playtime_memory_seed",
                        "failure_memory_path", "output_dir"):
                if getattr(args, key) is None and runtime.get(key):
                    setattr(args, key, str(runtime[key]))
            for key in ("no_skill_reuse", "no_failure_memory", "fixed_task"):
                if runtime.get(key):
                    setattr(args, key, True)

        def main():
            args = build_parser().parse_args(sys.argv[1:])
            _apply_rats_runtime_defaults(args, _load_run_config_payload(args.config))
            out = Path(args.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "fake_argv.json").write_text(json.dumps(sys.argv[1:]))
            LifelongLoop(args).run(args.iterations)
            if os.environ.get("FAKE_RATS_KILL_IN_HAND_BACK"):
                # the runner stopped as it hands the iteration back: its library and part of its state written
                dest = out / "hermit" / "adapter"
                (dest / "state").mkdir(parents=True, exist_ok=True)
                shutil.copy2(out / "skills.json", dest / "skills.json")
                os.kill(os.getpid(), signal.SIGKILL)
        ''',
    # RATs' env configs name the vision services each uses (api_servers): play's three, the test's with GraspGen
    "env_configs/libero/rats_libero_play.yaml": api_servers(PYROKI, GRASPNET, SAM3),
    "env_configs/libero/rats_libero_pro_nonpriv.yaml": api_servers(PYROKI, GRASPGEN, SAM3),
    # RATs' policy execution timeout, and the servers its policy quality checker probes (Contact-GraspNet under its
    # `graspgen` name, as RATs' own file has it)
    "rats/config/default.yaml": f"execution_timeout_seconds: 180\nservers:\n  sam3: {{port: {SAM3}}}\n"
                                f"  graspgen: {{port: {GRASPNET}}}\n  molmo: {{port: {MOLMO}}}\n"
                                f"  pyroki: {{port: {PYROKI}}}\n",
    ".env": "OPENAI_API_KEY=sk-in-rats-checkout\n",                 # provider keys RATs loads when present
    ".openrouterkey": "sk-or-in-rats-checkout\n",
    "rats/third_party/LIBERO-PRO/libero_ood/ood_task.yaml": "libero_goal_task: open the bottom drawer\n",
    ".git/HEAD": "ref: refs/heads/main\n",
    "outputs/authors_run/iteration_1.json": "{}\n",
    "rats/third_party/LIBERO-PRO/libero/libero/bddl_files/libero_spatial/a.bddl": "(define (problem a))\n",
    "rats/third_party/LIBERO-PRO/libero/libero/bddl_files/libero_object_swap/b.bddl": "(define (problem b))\n",
    "rats/third_party/LIBERO-PRO/libero/libero/init_files/libero_object_swap/b.pruned_init": "states\n",
}


@pytest.fixture(autouse=True, scope="module")
def vision_services():
    """The stand-in's vision services as serve.sh leaves them: each port accepts connections (the actor checks
    that a row's services answer before and after it); Molmo's stays closed."""
    servers = []
    for port in (SAM3, GRASPNET, PYROKI, GRASPGEN):
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen(64)
        servers.append(server)

        def accept(server=server):
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                conn.close()
        threading.Thread(target=accept, daemon=True).start()
    yield
    for server in servers:
        try:
            server.shutdown(socket.SHUT_RDWR)             # the thread blocked in accept() returns
        except OSError:
            pass
        server.close()


def fake_rats(root: Path) -> Path:
    for rel, text in FAKE_RATS.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(textwrap.dedent(text).lstrip("\n"))
    (root / "skill_library").mkdir()
    for name in ("libero_skills.json", "libero_nonpriv_skills.json"):          # RATs' primitive-only libraries
        (root / "skill_library" / name).write_text(json.dumps(PRIMITIVES))
    (root / "skill_library" / "learned_by_authors.json").write_text(json.dumps([*PRIMITIVES, learned("theirs")]))
    (root / ".cache" / "robot_descriptions").mkdir(parents=True)
    return root


@pytest.fixture
def chat(provider):
    """Hermit's endpoint as the actor starts it (over Direct, Layer 1), to the provider below, with what each request
    asked kept (`seen`)."""
    from hermit.agent.base.endpoint import ChatEndpoint
    from hermit.agent.model.direct import Direct
    from hermit.agent.model.llm import ChatClient
    endpoint = ChatEndpoint(Direct({}, ChatClient(provider.url, "m-1", max_retries=0))).start()
    endpoint.seen, endpoint.media = provider.seen, provider.media
    yield endpoint
    endpoint.close()


@pytest.fixture
def provider():
    """An OpenAI-compatible provider on the loopback: each request's headers and body kept, a reply with usage."""
    requests, seen, media = [], [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            content = body["messages"][-1]["content"]
            if isinstance(content, list):
                media.append([b["image_url"]["url"].split(";")[0] for b in content if b.get("type") == "image_url"])
                content = " ".join(b["text"] for b in content if b.get("type") == "text")
            seen.append(content)
            data = json.dumps({"id": "c1", "object": "chat.completion", "model": body.get("model"),
                               "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": "put the bowl on the plate"}}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url, server.requests, server.seen = f"http://127.0.0.1:{server.server_address[1]}/v1", requests, seen
    server.media = media
    yield server
    server.shutdown()
    server.server_close()


def runner(root: Path, out: Path, args: list[str], url: str, *, model: str = "glm-x", dialect: str = "chat",
           env: dict | None = None):
    return subprocess.run([sys.executable, str(A.RUNNER), args[0], "--rats-root", str(root), "--out", str(out),
                           *args[1:]],
                          env={"PATH": os.environ["PATH"], "HOME": str(out.parent), "HERMIT_RATS_URL": url,
                               "HERMIT_RATS_DIALECT": dialect, "RATS_LLM_MODEL": model, **(env or {})},
                          capture_output=True, text=True, timeout=120)


def crash(root: Path) -> None:
    """RATs' run_rats.py exiting with 3 before any iteration (its parser kept)."""
    script = root / "scripts" / "run_rats.py"
    script.write_text(script.read_text() + "\n\ndef main():\n    raise SystemExit(3)\n")


def adapter_of(tmp: Path, skills: list | str | None = None, files: dict | None = None) -> Path:
    """The template's seed as an adapter (its metadata too), with its library or state files replaced."""
    adapter = tmp / "adapter"
    shutil.copytree(TEMPLATE, adapter)
    if skills is not None:
        (adapter / "skills.json").write_text(skills if isinstance(skills, str) else json.dumps(skills))
    for rel, text in (files or {}).items():
        (adapter / rel).parent.mkdir(parents=True, exist_ok=True)
        (adapter / rel).write_text(text if isinstance(text, str) else json.dumps(text))
    return adapter


def problems(adapter: Path) -> list[str]:
    return [f"{i.path}: {i.problem}" for i in check_spec(adapter, TEMPLATE, deploy=False).issues]


# ---------- the template ----------

def test_the_seed_is_rats_primitive_library_and_passes_the_check(tmp_path):
    assert check_spec(TEMPLATE, TEMPLATE, deploy=True).passed
    assert len(PRIMITIVES) == 12 and all(s["is_primitive"] for s in PRIMITIVES)     # L0: FrankaLiberoApi's twelve
    adapter = adapter_of(tmp_path, [*PRIMITIVES, learned("place_bowl_on_plate"),
                                    learned("stack", "def stack(a, b):\n    place_bowl_on_plate(a)\n"
                                                     "    return getattr(b, 'name')\n", tier="verified")],
                         {"state/iteration_3.json": {"iteration": 3, "success": True, "task_proposal": {"goal": "x"}},
                          "state/failure_memory/episodes.json": [], "state/loop.json": {"iteration": 3}})
    assert problems(adapter) == []


@pytest.mark.parametrize("skills, problem", [
    ("{", "not JSON"),
    ([*PRIMITIVES, learned("peek", "def peek():\n    return env.sim.data\n")], "privileged simulator access"),
    ([*PRIMITIVES, learned("shell", "import os\ndef shell():\n    os.system('ls')\n")], "it imports os"),
    ([*PRIMITIVES, learned("klass", "def klass(x):\n    return x.__class__\n")], "private or dunder attribute"),
    ([*PRIMITIVES, learned("reflect", "def reflect(x, n):\n    return getattr(x, n)\n")], "not a plain constant"),
    ([*PRIMITIVES, learned("run", "def run(c):\n    return eval(c)\n")], "it calls eval"),
    ([*PRIMITIVES, learned("misnamed", "def other():\n    pass\n")], "no top-level `def misnamed`"),
    ([{**PRIMITIVES[0], "code": "import os"}, *PRIMITIVES[1:]], "comments only"),
    ([*PRIMITIVES, learned("twice"), learned("twice")], "two entries have this name"),
    ([*PRIMITIVES, learned("lucky", usage_count=1, success_count=2)], "more successes (2) than uses (1)"),
    ([*PRIMITIVES, learned("tiered", tier="gold")], "`tier` must be one of"),
])
def test_the_check_refuses_a_library_whose_skills_reach_past_the_api(tmp_path, skills, problem):
    """What the library hands the next task's program: RATs' own forbidden patterns (no `env.`), nothing of the
    interpreter, files or processes; a primitive only documents the API."""
    assert any(problem in p for p in problems(adapter_of(tmp_path, skills))), problems(adapter_of(tmp_path, skills))


def test_the_check_refuses_state_rats_could_not_resume_from(tmp_path):
    adapter = adapter_of(tmp_path, None, {"state/iteration_3.json": {"iteration": 4},
                                          "state/failure_memory/episodes.json": {},
                                          "state/loop.json": [],
                                          "notes.md": "stray\n"})
    found = problems(adapter)
    assert any("state/iteration_3.json: an iteration digest" in p for p in found)
    assert any("episodes.json: a JSON list" in p for p in found)
    assert any("state/loop.json: a JSON object" in p for p in found)
    assert any("notes.md is off the adapter's surface" in p for p in found)
    (adapter / "notes.md").unlink()
    (adapter / "state" / "loop.json").unlink()
    (adapter / "state" / "loop.json").symlink_to("/etc/hostname")            # the check itself, unsanitized
    assert {"path": "state/loop.json", "problem": "not a regular file or folder"} in CHECK.check(str(adapter))
    assert CHECK.check(str(tmp_path / "missing"))[0]["path"] == "skills.json"


def test_the_check_takes_one_scene_its_bddl_and_custom_verifier(tmp_path):
    bddl = "; generated\n(define (problem LIBERO_Tabletop_Manipulation)\n  (:language put it)\n)\n"
    scene = {"bddl": "put_it_0123abcd.bddl", "custom_verifier_code": "def check(env): return True",
             "custom_verifier_goal": "put it"}
    good = adapter_of(tmp_path / "good", None, {"state/scene/scene.json": scene,
                                                "state/scene/put_it_0123abcd.bddl": bddl})
    assert problems(good) == []
    for files, problem in (
            ({"state/scene/scene.json": {**scene, "bddl": "../skills.json"}}, "names its `bddl`"),
            ({"state/scene/scene.json": {**scene, "bddl": "gone.bddl"}}, "names gone.bddl, which is missing"),
            ({"state/scene/scene.json": scene, "state/scene/put_it_0123abcd.bddl": "import os\n"},
             "not a BDDL problem definition"),
            ({"state/scene/scene.json": scene, "state/scene/put_it_0123abcd.bddl": bddl,
              "state/scene/other_0123abcd.bddl": bddl}, "one scene: one BDDL file"),
            ({"state/scene/scene.json": {**scene, "custom_verifier_code": 3}}, "are strings"),
            ({"state/scene/notes.txt": "x"}, "off the adapter's surface")):
        bad = adapter_of(tmp_path / str(len(problem)), None, files)
        assert any(problem in p for p in problems(bad)), (files, problems(bad))


# ---------- the rows and splits ----------

def test_the_splits_share_no_task_and_hold_the_papers_protocol():
    splits = Rw.build(50, Rw.states("43-49"), Rw.states("0-9"), Rw.states("0-49"))
    assert {k: len(v) for k, v in splits.items()} == {"train": 50, "val": 39, "test": 60, "test_full": 80,
                                                      "smoke_train": 1, "smoke_val": 1, "smoke_test": 1}
    ids = {k: {r["id"] for r in v} for k, v in splits.items() if not k.startswith("smoke")}
    assert sum(map(len, ids.values())) == len(set().union(*ids.values()))      # no row in two splits
    assert all(r["mode"] == "play" for r in splits["train"])                    # play has no benchmark task
    suites = {k: {r["suite"] for r in splits[k]} for k in ("val", "test", "test_full")}
    assert suites["val"] == {"libero_spatial", "libero_object", "libero_goal", "libero_10"}   # the original LIBERO
    # less play's bootstrap task, which play starts in and falls back to
    assert Rw.BOOTSTRAP == ("libero_spatial", 0) and Rw.BOOTSTRAP not in {(r["suite"], r["task_id"]) for r in
                                                                          splits["val"] + splits["smoke_val"]}
    assert suites["val"].isdisjoint(suites["test_full"]) and suites["test"] < suites["test_full"]
    assert sum(r["trials"] for r in splits["test"]) == 600                     # Table 1: 60 tasks x states 0-9
    assert {(r["first_state"], r["trials"]) for r in splits["test"]} == {(0, 10)}
    assert {(r["first_state"], r["trials"]) for r in splits["val"]} == {(43, 7)}
    assert sum(r["trials"] for r in splits["val"]) == 273
    assert sum(r["trials"] for r in splits["test_full"]) == 4000
    assert splits["smoke_test"][0]["suite"] == "libero_object_swap" and splits["smoke_val"][0]["first_state"] == 43
    for bad in ("0-50", "9-3", "x"):
        with pytest.raises(Exception, match="init states"):
            Rw.states(bad)
    small = Rw.build(10, Rw.states("43-49"), Rw.states("0-1"), Rw.states("0-49"), Rw.task_ids("0-1"))
    assert (len(small["test"]), sum(r["trials"] for r in small["test"])) == (12, 24)   # a reduced Table 1
    assert {r["task_id"] for r in small["val"] + small["test"] + small["test_full"]} == {0, 1}
    assert len(small["val"]) == 7 and small["smoke_val"][0]["task_id"] == 1
    for bad in ("3-10", "5-2", "x"):
        with pytest.raises(Exception, match="task ids"):
            Rw.task_ids(bad)


def test_the_rows_are_written_as_task_directories_the_view_reads_back(tmp_path):
    Rw.main(["--out", str(tmp_path), "--play", "3", "--test-states", "0-1"])
    fields = _load("rats_fields", ROOT / "examples" / "cap_harness" / "utils" / "agent" / "fields.py")
    rows = fields.task_rows(tmp_path / "tasks")
    assert rows["play-002"] == {"id": "play-002", "mode": "play", "slot": 2, "split": "train"}
    assert rows["test-libero_goal_task-t04"] == {"id": "test-libero_goal_task-t04", "mode": "exec",
                                                 "suite": "libero_goal_task", "task_id": 4, "first_state": 0,
                                                 "trials": 2, "split": "test"}
    assert (tmp_path / "splits" / "train.txt").read_text().split() == ["play-001", "play-002", "play-003"]
    assert "network_mode" in (tmp_path / "tasks" / "play-001" / "task.toml").read_text()


# ---------- the runner: RATs' own entry point, four seams ----------

def test_the_runner_resumes_a_play_iteration_and_hands_back_its_state(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
    (out / "iteration_001.json").write_text(json.dumps({"iteration": 1, "success": False,
                                                        "task_proposal": {"language": "earlier"}}))
    (out / "loop.json").write_text(json.dumps({"_iters_since_curate": 4, "_iters_since_skill_proposal": 1,
                                               "_iter_history_for_curator": [{"iteration": 1}],
                                               "episodes_since_last_distill": 3, "iteration": 1}))
    run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url)
    assert run.returncode == 0, run.stdout + run.stderr
    argv = json.loads((out / "fake_argv.json").read_text())
    assert argv[argv.index("--iterations") + 1] == "2" and argv[argv.index("--resume") + 1] == str(out)
    assert "--explore" in argv and argv[argv.index("--skill-library") + 1] == str(out / "skills.json")
    record = json.loads((out / "iteration_002.json").read_text())
    # seam 3: the counters a continuous run keeps in memory, restored before the iteration and saved after it
    assert record["counters_before"] == {"_iters_since_curate": 4, "_iters_since_skill_proposal": 1, "history": 1,
                                         "episodes_since_last_distill": 3}
    saved = json.loads((out / "loop.json").read_text())
    assert (saved["_iters_since_curate"], saved["episodes_since_last_distill"], saved["iteration"]) == (5, 4, 2)
    # seam 1: the call went to the endpoint, in RATs' generic form, with no key of RATs'
    assert record["sent"]["url"] == chat.url + "/chat/completions" and record["sent"]["headers"] == \
        {"Content-Type": "application/json"}
    assert record["sent"]["payload"]["model"] == "glm-x" and "max_tokens" in record["sent"]["payload"]
    assert chat.seen == ["propose a task for iteration 2"]
    assert chat.media == [["data:image/png", "data:video/mp4"]]                 # the videos kept by default
    assert set(record["media"].values()) == {"data:video/mp4;base64,VVVV", "data:video/mp4;base64,WWWW",
                                             "data:video/mp4;base64,XXXX", "video"}
    # seam 3, the scene: none saved before (the bootstrap task), the one this iteration generated saved after it
    assert (record["scene_before"], record["bootstrap"]) == ("a.bddl", "a")
    back = out / "hermit" / "adapter"
    assert [s["name"] for s in json.loads((back / "skills.json").read_text()) if not s["is_primitive"]] == \
        ["place_on_2"]
    digest = json.loads((back / "state" / "iteration_002.json").read_text())
    assert digest["code_attempt_2"] == "def solution_2(): pass"                # a success's last program, no other
    assert not {"code_attempt_1", "code_attempt_3", "attempt_details", "sent"} & set(digest)
    assert digest["task_proposal"] == {"language": "put the bowl on the plate", "activity_name": "task_2",
                                       "objects": ["bowl"], "_playtime": True}
    assert json.loads((back / "state" / "iteration_001.json").read_text())["iteration"] == 1
    assert json.loads((back / "state" / "failure_memory" / "episodes.json").read_text())[-1]["iteration"] == 2
    adapter = adapter_of(tmp_path)                                            # what comes back passes the check
    shutil.copy(back / "skills.json", adapter / "skills.json")
    shutil.copytree(back / "state", adapter / "state")
    assert problems(adapter) == []
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert [(i["iteration"], i["success"], i["skills_learned"]) for i in result["iterations"]] == \
        [(2, True, ["place_on_2"])] and result["error"] is None
    assert result["scene"] == {"saved": "put_it_2_0123abcd.bddl"}
    assert json.loads((back / "state" / "scene" / "scene.json").read_text())["custom_verifier_code"] == \
        "def check_2(env): return True"
    assert json.loads((back / "state" / "loop.json").read_text())["_bootstrap_activity"] == "a"


def test_the_runner_runs_an_exec_row_in_its_init_states_with_the_library_frozen(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out, library = tmp_path / "out", tmp_path / "library.json"
    library.write_text(json.dumps([*PRIMITIVES, learned("lift_bowl")]))
    run = runner(root, out, ["exec", "--config", A.EXEC_CONFIG, "--skills", str(library), "--suite",
                             "libero_goal_task", "--task", "3", "--first-state", "7", "--trials", "3"],
                 chat.url, model="openai/gpt-x", dialect="openai",
                 env={"FAKE_RATS_FAIL": "9", "HERMIT_RATS_VIDEO": "0"})
    assert run.returncode == 0, run.stdout + run.stderr
    argv = json.loads((out / "fake_argv.json").read_text())
    assert argv[argv.index("--iterations") + 1] == "10" and argv[argv.index("--libero-task") + 1] == "3"
    assert {"--fixed-task", "--no-skill-reuse", "--no-failure-memory"} <= set(argv)
    assert "--resume" not in argv and "--explore" not in argv
    assert sorted(int(f.stem.split("_")[1]) for f in out.glob("iteration_*.json")) == [8, 9, 10]
    records = {n: json.loads((out / f"iteration_{n:03d}.json").read_text()) for n in (8, 9, 10)}
    assert (records[8]["init_state"], records[10]["init_state"]) == (7, 9)     # trial j: init state 7 + j
    assert records[8]["library"] == ["lift_bowl"] and records[8]["suite"] == "libero_goal_task"
    assert records[9]["error_type"] == "RuntimeError"                         # RATs' own record of a failed trial
    # RATs' OpenAI form for an openai/ model: the prefix stripped, as for OPENAI_API_URL
    assert records[8]["sent"]["payload"]["model"] == "gpt-x" and "max_completion_tokens" in records[8]["sent"]["payload"]
    # a model that takes no video: each vision call built from images, as RATs builds it without a video, and
    # RATs' _strip_videos_from_messages on every call
    assert chat.media == [["data:image/png"], ["data:image/png"]]
    assert records[8]["media"] == {"verifier": None, "feedback": None, "per_step": None, "diagnoser": "frames"}
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert [(i["iteration"], i["success"]) for i in result["iterations"]] == [(8, True), (9, False), (10, True)]
    assert result["iterations"][1]["error"] == "RuntimeError: the env did not instantiate"
    assert not (out / "hermit" / "adapter").exists()


def test_a_play_iteration_that_crashes_hands_back_what_rats_saved_and_says_why(tmp_path, chat):
    root = fake_rats(tmp_path / "RATs")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
    crash(root)
    run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url)
    assert run.returncode == 1
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert result["error"] == "run_rats.py exited with 3" and result["iterations"] == []
    assert json.loads((out / "hermit" / "adapter" / "skills.json").read_text()) == PRIMITIVES


def test_an_exec_trial_succeeds_on_libero_s_own_check_and_not_on_the_vlm_s_alone(tmp_path, chat):
    """Seam 4: in exec RATs' Verifier counts its native vote alone, so a trial the VLM alone judges solved goes on to
    its next attempt; the visual verifier's result stays in the evidence, its verdict not counted. Play keeps RATs'
    own three votes. With no video the visual verifier sends its sampled frames as images."""
    root = fake_rats(tmp_path / "RATs")
    out, library = tmp_path / "out", tmp_path / "library.json"
    library.write_text(json.dumps(PRIMITIVES))
    env = {"FAKE_RATS_VLM_ONLY": "1,2", "FAKE_RATS_NATIVE_LATER": "1", "FAKE_RATS_FRAMES": "3",
           "HERMIT_RATS_VIDEO": "0"}
    run = runner(root, out, ["exec", "--config", A.EXEC_CONFIG, "--skills", str(library), "--suite",
                             "libero_goal_task", "--task", "3", "--trials", "2"], chat.url, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    one, two = (json.loads((out / f"iteration_{n:03d}.json").read_text()) for n in (1, 2))
    assert (one["success"], one["total_attempts"], two["success"], two["total_attempts"]) == (True, 2, False, 2)
    first = one["verification_attempt_1"]
    assert first["success"] is False and first["details"]["verifier_votes"]["visual_custom"] is False
    assert first["details"]["visual_custom_verifier"] == {"confidence": 0.9, "vote": True, "counted": False}
    result = json.loads((out / "hermit" / "result.json").read_text())
    assert [(i["success"], i["native"]["success"], i["native"]["attempt"]) for i in result["iterations"]] == \
        [(True, True, 2), (False, False, 2)]
    verifier_calls = [m for text, m in zip(chat.seen, chat.media) if text.startswith("did the robot")]
    assert verifier_calls and all(m == ["data:image/png"] * 3 for m in verifier_calls)   # frames, no video
    (tmp_path / "log").mkdir()
    record = A.RatsActor({}, tmp_path)._collect({"suite": "libero_goal_task", "task_id": 3, "first_state": 0,
                                                 "trials": 2}, "exec", out, tmp_path / "log")
    assert [(t["success"], t["rats_success"]) for t in record["trials"]] == [(True, True), (False, False)]
    play = tmp_path / "play"
    play.mkdir()
    shutil.copy(TEMPLATE / "skills.json", play / "skills.json")
    run = runner(root, play, ["play", "--config", A.PLAY_CONFIG], chat.url, env={"FAKE_RATS_VLM_ONLY": "1"})
    assert run.returncode == 0, run.stdout + run.stderr
    played = json.loads((play / "iteration_001.json").read_text())
    assert (played["success"], played["total_attempts"]) == (True, 1)          # RATs' play counts the VLM's vote


def test_rats_sub_agent_workers_start_through_the_runner_and_reach_the_endpoint(tmp_path, chat):
    """RATs starts its parallel sub-agents as processes of their own ([sys.executable, its worker script]); they start
    through `runner.py worker`, so their calls reach the endpoint as the loop's do."""
    root = fake_rats(tmp_path / "RATs")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
    run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url, env={"FAKE_RATS_SUBAGENTS": "2"})
    assert run.returncode == 0, run.stdout + run.stderr
    workers = json.loads((out / "iteration_001.json").read_text())["subagents"]
    assert [w["success"] for w in workers] == [True, True], workers
    assert {w["url"] for w in workers} == {chat.url + "/chat/completions"}
    assert {w["argv0"] for w in workers} == {str(root / "scripts" / "run_subagent_worker.py")}
    assert sorted(t for t in chat.seen if t.startswith("sub-agent")) == ["sub-agent: approach 0",
                                                                          "sub-agent: approach 1"]


def test_a_play_iteration_starts_in_the_scene_the_last_one_left(tmp_path, chat):
    """Seam 3, the scene: RATs' next iteration reads the scene the last one left (its fallback when the next one's
    cannot be created); each process saves it (its BDDL and custom verifier, in state/scene/) and the next rebuilds it
    with RATs' environment creator, as a continuous run keeps it."""
    root = fake_rats(tmp_path / "RATs")
    state = None
    seen = {}
    for n, env in ((1, {}), (2, {"FAKE_RATS_ENV_FAIL": "2"}), (3, {})):
        out = tmp_path / f"out{n}"                     # as the actor lays an adapter out: skills.json and state/
        out.mkdir()
        shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
        if state is not None:
            shutil.copytree(state, out, dirs_exist_ok=True)
        run = runner(root, out, ["play", "--config", A.PLAY_CONFIG], chat.url, env=env)
        assert run.returncode == 0, run.stdout + run.stderr
        record = json.loads((out / f"iteration_{n:03d}.json").read_text())
        seen[n] = (record["scene_before"], record["verifier_before"], record["bootstrap"], record["_env_created"],
                   json.loads((out / "hermit" / "result.json").read_text())["scene"])
        state = out / "hermit" / "adapter" / "state"
    bddl = "put_it_{}_0123abcd.bddl".format
    assert seen[1] == ("a.bddl", "", "a", True, {"saved": bddl(1)})
    assert seen[2] == (bddl(1), "def check_1(env): return True", "a", False, {"restored": bddl(1), "saved": bddl(1)})
    assert seen[3] == (bddl(1), "def check_1(env): return True", "a", True, {"restored": bddl(1), "saved": bddl(3)})
    assert sorted(p.name for p in (state / "scene").iterdir()) == [bddl(3), "scene.json"]
    adapter = adapter_of(tmp_path)
    shutil.copytree(state, adapter / "state")
    assert problems(adapter) == []


def test_the_runner_refuses_rats_args_that_change_the_row_in_any_spelling(tmp_path, chat):
    """RATs' parser reads a row's arguments with the run's rats_args, and run_rats.py's own defaults from the env
    config's rats: block after it: a setting that changes what the row is, in any spelling the parser takes (an
    abbreviation, `--flag=value`) or from that block, refuses the row before RATs runs."""
    root = fake_rats(tmp_path / "RATs")
    library = tmp_path / "library.json"
    library.write_text(json.dumps(PRIMITIVES))
    (root / "env_configs" / "merging.yaml").write_text(f"env: {{}}\nrats:\n  skill_library_merge: {library}\n")
    (root / "env_configs" / "fixed.yaml").write_text("env: {}\nrats:\n  fixed_task: true\n")
    play = ["play", "--config", A.PLAY_CONFIG]
    test = ["exec", "--config", A.EXEC_CONFIG, "--skills", str(library), "--suite", "libero_goal_task", "--task", "3"]
    for i, (args, extra, refused) in enumerate((
            (play, ["--proposer-include-eval"], "--proposer-include-eval-task-context to True"),
            (play, ["--cat"], "--catalog to True"),
            ([*test, "--timeout-scale", "11"], ["--timeout=600"], "--timeout to 600"),
            (play, ["--output-d=/elsewhere"], "--output-dir to '/elsewhere'"),
            (play, ["--libero-sui=libero_object_swap"], "--libero-suite to 'libero_object_swap'"),
            (test, ["--iterations=9"], "--iterations to 9"),
            (test, ["--skill-library", str(tmp_path / "other.json")], "--skill-library to"),
            (test, ["--mock"], "--mock to True"),                                 # LIBERO's check, at random
            (test, ["--skill-library-min=verified"], "--skill-library-min-tier to 'verified'"),
            (play, ["--skill-library-merge", str(tmp_path / "other.json")], "--skill-library-merge to"),
            (play, ["--playtime-memory-seed=/elsewhere"], "--playtime-memory-seed to '/elsewhere'"),
            # the env config's rats: block, which run_rats.py applies after its parser
            (["exec", "--config", "env_configs/merging.yaml", *test[3:]], [], "--skill-library-merge to"),
            (["play", "--config", "env_configs/fixed.yaml"], [], "--fixed-task to True"),
            (play, ["--no-such-flag"], "parser refused the arguments"))):
        out = tmp_path / f"out{i}"
        out.mkdir()
        shutil.copy(TEMPLATE / "skills.json", out / "skills.json")
        run = runner(root, out, [*args, *(f"--rats-arg={a}" for a in extra)], chat.url)
        assert run.returncode == 1, (extra, run.stdout + run.stderr)
        error = json.loads((out / "hermit" / "result.json").read_text())["error"]
        assert refused in error and not (out / "fake_argv.json").exists(), (extra, error)
    out = tmp_path / "fine"
    run = runner(root, out, [*test, "--rats-arg=--max-retries=3"], chat.url)     # a flag that leaves the row alone
    assert run.returncode == 0, run.stdout + run.stderr
    assert "--timeout" not in json.loads((out / "fake_argv.json").read_text())   # RATs' own execution timeout
    # a scaled execution timeout (the actor's render: cpu): RATs' configured one times the scale
    out = tmp_path / "scaled"
    run = runner(root, out, [*test, "--timeout-scale", "11"], chat.url)
    assert run.returncode == 0, run.stdout + run.stderr
    argv = json.loads((out / "fake_argv.json").read_text())
    assert argv[argv.index("--timeout") + 1] == "1980"


# ---------- the actor's rows, read on the host ----------

def test_an_exec_rows_trials_are_its_iterations_and_one_that_never_ran_fails(tmp_path):
    out, log = tmp_path / "out", tmp_path / "log"
    (out / "hermit").mkdir(parents=True)
    log.mkdir()
    native = {"attempt": 1, "task_completed": True, "reward": 1.0, "program_ran": True, "success": True}
    (out / "hermit" / "result.json").write_text(json.dumps({"iterations": [
        {"iteration": 8, "success": True, "total_attempts": 1, "native": native},
        {"iteration": 10, "success": False, "native": {**native, "task_completed": False, "success": False}},
        {"iteration": 11, "success": True, "native": {**native, "task_completed": False, "success": False}},
        {"iteration": 12, "success": True, "native": None}]}))
    for n in (8, 10, 11, 13):                   # 13: a record of no iteration the runner returned
        (out / f"iteration_{n:03d}.json").write_text(json.dumps({"iteration": n}))
    actor = A.RatsActor({}, tmp_path)
    record = actor._collect({"suite": "libero_goal_task", "task_id": 3, "first_state": 7, "trials": 5}, "exec", out,
                            log)
    # a trial counts when RATs' verdict and its last verification's native check both say success
    assert [(t["init_state"], t["ran"], t["success"], t["rats_success"]) for t in record["trials"]] == \
        [(7, True, True, True), (8, False, False, False), (9, True, False, False), (10, True, False, True),
         (11, True, False, True)]
    assert record["output"] == {"mode": "exec", "suite": "libero_goal_task", "task_id": 3, "successes": 1, "trials": 5,
                                "ran": 4, "error": None}
    assert sorted(p.name for p in (log / "rats").iterdir()) == ["iteration_008.json", "iteration_010.json",
                                                                 "iteration_011.json"]
    assert JUDGE.score({"first_state": 7, "trials": 5}, record["output"])["feedback"] == \
        "1/5 trials in init states 7-11 (1 did not run)"


def test_the_actor_sends_the_first_evaluations_reasoning_effort_unless_told_otherwise(tmp_path, monkeypatch):
    """RATs' generic request form carries no reasoning effort: the actor adds the first evaluation's (medium), or the
    one given, to each request; false sends none."""
    monkeypatch.setenv("FIREWORKS_API_KEY", "x")
    spec = {"base_url": "http://127.0.0.1:9/v1", "model": "m-1"}
    def extra(params):
        return A.RatsActor(params, tmp_path)._model().get("extra_body")
    assert extra({"model": spec}) == {"reasoning_effort": "medium"}
    assert extra({"model": spec, "effort": "high"}) == {"reasoning_effort": "high"}
    assert extra({"model": spec, "effort": False}) == {}
    assert extra({"model": {**spec, "extra_body": {"reasoning_effort": "low", "top_k": 5}}}) == \
        {"reasoning_effort": "low", "top_k": 5}
    glm = "fireworks/accounts/fireworks/models/glm-5p3-flash"
    resolved = A.RatsActor({"model": glm}, tmp_path)._model()
    assert (resolved["model"], resolved["extra_body"]) == ("accounts/fireworks/models/glm-5p3-flash",
                                                           {"reasoning_effort": "medium"})
    layered = A.RatsActor({"model": {"ref": glm, "effort": "low"}}, tmp_path)._model()     # Layer 1's form
    assert layered["extra_body"] == {"reasoning_effort": "low"} and "effort" not in layered


def test_the_actor_renders_with_mesa_on_the_cpu_only_when_told(tmp_path):
    """`render: cpu` (a host whose GPUs run other processes' CUDA work, which on Hopper GPUs silently invalidates a
    live EGL context's reads): Mesa the only EGL vendor, no CUDA device, llvmpipe's threads bounded; RATs' own
    NVIDIA EGL otherwise."""
    root = fake_rats(tmp_path / "RATs")
    home = tmp_path / "home"
    vendor = tmp_path / "50_mesa.json"
    vendor.write_text("{}")

    def env_of(params, render):
        actor = A.RatsActor({"rats_root": str(root), **params}, tmp_path)
        return actor._environment("exec", root, Path(sys.executable), home, "http://127.0.0.1:1/v1", "m", "chat",
                                  actor._render() if render is None else render)
    env, shown = env_of({"mesa_egl_vendor": str(vendor), "render": "cpu"}, None)
    assert (env["__EGL_VENDOR_LIBRARY_FILENAMES"], env["CUDA_VISIBLE_DEVICES"], env["HERMIT_RATS_RENDER"],
            env["LP_NUM_THREADS"]) == (str(vendor), "", "cpu", "2")
    assert vendor in shown                                     # a vendor file outside /usr: shown read-only
    env, _ = env_of({}, None)
    assert not {"__EGL_VENDOR_LIBRARY_FILENAMES", "CUDA_VISIBLE_DEVICES", "HERMIT_RATS_RENDER"} & set(env)
    with pytest.raises(FileNotFoundError, match="Mesa's EGL"):
        env_of({"mesa_egl_vendor": str(tmp_path / "missing.json")}, "cpu")
    with pytest.raises(ValueError, match="agent.params.render"):
        A.RatsActor({"render": "vulkan"}, tmp_path)._render()


def test_the_sandbox_reaches_only_the_services_the_rows_rats_config_names(tmp_path):
    """The vision services' ports a row's sandbox reaches: those its RATs env config starts (api_servers), so a play
    row never reaches GraspGen's and no row Molmo's, and those of the servers RATs' policy quality checker probes,
    but Molmo's (no LIBERO config of RATs' starts it); agent.params.service_ports names others."""
    root = fake_rats(tmp_path / "RATs")
    actor = A.RatsActor({}, tmp_path)
    assert actor._services(A.PLAY_CONFIG, root) == sorted([SAM3, GRASPNET, PYROKI])
    assert actor._services(A.EXEC_CONFIG, root) == sorted([SAM3, PYROKI, GRASPGEN])
    assert actor._services(str(EXAMPLE / "env_configs" / "rats_libero_pro_graspnet.yaml"), root) == [8114, 8115, 8116]
    assert A.RatsActor({"service_ports": [8114]}, tmp_path)._services(A.PLAY_CONFIG, root) == [8114]
    (root / "bare.yaml").write_text("env: {}\n")
    with pytest.raises(ValueError, match="api_servers"):
        actor._services("bare.yaml", root)
    assert A.probed_servers(root) == sorted([SAM3, GRASPNET, PYROKI])
    assert A.probed_servers(tmp_path / "no-RATs") == []
    for name in (".env", ".openrouterkey"):
        assert name in A.HIDDEN


def test_the_actor_refuses_a_row_or_a_setting_that_would_leak_or_misplace_a_run(tmp_path):
    root = fake_rats(tmp_path / "RATs")
    base = {"rats_root": str(root), "python": sys.executable, "logs": str(tmp_path / "logs"),
            "model": {"base_url": "http://127.0.0.1:9/v1", "model": "m-1"}}
    play, test = {"id": "play-001", "mode": "play"}, {"id": "t", "mode": "exec", "suite": "libero_object_swap",
                                                      "task_id": 0, "first_state": 45, "trials": 6}
    for params, task, match in (
            ({"rats_args": ["--proposer-include-eval-task-context"]}, play, "not for a play row"),
            ({"rats_args": ["--libero-suite=libero_object_swap"]}, play, "not for a play row"),
            ({}, test, "not among LIBERO's 50"),
            ({}, {"id": "x", "mode": "eval"}, "mode: play"),
            ({"env": {"OPENAI_API_KEY": "x"}, "gpus": [0]}, play, "looks like a secret"),
            ({}, play, "agent.params.gpus"),
            ({"gpus": "$RATS_GPUS_UNSET"}, play, "is not set"),
            ({"logs": str(root / "logs")}, play, "inside RATs' checkout")):
        with pytest.raises(ValueError, match=match):
            A.RatsActor({**base, **params}, tmp_path).run(task, None)
    with pytest.raises(FileNotFoundError, match="neither in"):
        A.RatsActor({**base, "exec_config": "missing.yaml", "gpus": [0]}, tmp_path).run(
            {**test, "first_state": 0, "trials": 1}, None)


# ---------- the Evolver ----------

def material(tmp: Path, records: dict[str, dict], handed: dict[str, Path | None]) -> Path:
    """One step's learning material: each record and, under its trajectory, the adapter it handed back."""
    step = tmp / "material" / "step_0001"
    (step / "tasks").mkdir(parents=True)
    for rid, record in records.items():
        traj = step / "trajectories" / rid
        traj.mkdir(parents=True)
        if handed.get(rid) is not None:
            shutil.copytree(handed[rid], traj / "adapter", symlinks=True)
        (step / "tasks" / f"{rid}.json").write_text(json.dumps({"id": rid, **record,
                                                                "trajectory": f"trajectories/{rid}"}))
    (tmp / "material" / "current").symlink_to("step_0001")
    return tmp / "material"


def context(tmp: Path, adapter: Path) -> StepContext:
    ws = Workspace(adapter=adapter, learning_material=tmp / "material", task_info=tmp / "task-info",
                   history=tmp / "history", state=tmp / "state", scratch=tmp / "scratch", output=tmp / "output")
    for d in (ws.state, ws.scratch, ws.output, ws.task_info):
        d.mkdir(parents=True, exist_ok=True)

    def check_spec_tool(path: str) -> dict:
        result = check_spec(Path(path), TEMPLATE, deploy=False)
        return {"passed": result.passed, "issues": [i.__dict__ for i in result.issues]}
    return StepContext(workspace=ws, access=Access(), tools={"check_spec": check_spec_tool}, params={},
                       progress=Progress(1, 1, False))


PLAY = {"output": {"mode": "play", "iteration": 4, "success": True, "task": "put the bowl on the plate",
                   "skills_learned": ["place_on_4"], "state": True, "error": None}}


def handed_back(tmp: Path, skills: list, state: dict) -> Path:
    back = tmp / "handed"
    (back / "state").mkdir(parents=True)
    (back / "skills.json").write_text(json.dumps(skills))
    for rel, value in state.items():
        (back / "state" / rel).parent.mkdir(parents=True, exist_ok=True)
        (back / "state" / rel).write_text(json.dumps(value))
    return back


def test_the_evolver_makes_a_play_iterations_library_and_state_the_adapter(tmp_path):
    adapter = adapter_of(tmp_path, None, {"state/iteration_1.json": {"iteration": 1}})
    back = handed_back(tmp_path, [*PRIMITIVES, learned("place_on_4", tier="verified")],
                       {"iteration_004.json": {"iteration": 4, "task_proposal": {}}, "loop.json": {"iteration": 4}})
    material(tmp_path, {"play-004": PLAY}, {"play-004": back})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and result.extra["applied"] and result.extra["tiers"]["verified"] == 1
    assert "1 learned skills" in result.summary and "new: place_on_4" in result.summary
    assert json.loads((adapter / "skills.json").read_text())[-1]["name"] == "place_on_4"
    assert sorted(p.name for p in (adapter / "state").iterdir()) == ["iteration_004.json", "loop.json"]  # replaced
    assert (adapter / "ADAPTER.md").read_text() == (TEMPLATE / "ADAPTER.md").read_text()


def test_the_evolver_leaves_the_adapter_when_a_play_iteration_hands_back_nothing_it_can_apply(tmp_path):
    adapter = adapter_of(tmp_path)
    seed = (adapter / "skills.json").read_bytes()
    bad = handed_back(tmp_path, [*PRIMITIVES, learned("peek", "def peek():\n    return env.sim\n")], {})
    material(tmp_path, {"play-004": PLAY}, {"play-004": bad})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and not result.extra["applied"] and "fails the template check" in result.summary
    assert (adapter / "skills.json").read_bytes() == seed
    shutil.rmtree(tmp_path / "material")
    crashed = {"output": {**PLAY["output"], "iteration": None, "error": "RuntimeError: EGL"}}
    material(tmp_path, {"play-004": crashed}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert "handed back no state (RuntimeError: EGL)" in result.summary and (adapter / "skills.json").read_bytes() == seed
    shutil.rmtree(tmp_path / "material")
    link = tmp_path / "link"
    link.mkdir()
    (link / "adapter").symlink_to(handed_back(tmp_path / "elsewhere", [*PRIMITIVES, learned("x")], {}))
    material(tmp_path, {"play-004": PLAY}, {"play-004": link})
    step = tmp_path / "material" / "step_0001" / "trajectories" / "play-004"
    shutil.rmtree(step)
    shutil.copytree(link, step, symlinks=True)                                # the trajectory's adapter/ is a link
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert "handed back no state" in result.summary and (adapter / "skills.json").read_bytes() == seed


def test_the_evolver_keeps_the_play_state_when_a_library_comes_back_without_it(tmp_path):
    """A library handed back without its state/ beside it (missing, a link, or empty while the adapter's is not)
    leaves the adapter as it was: the play state is not wiped, and the next iteration does not start over."""
    adapter = adapter_of(tmp_path, None, {"state/loop.json": {"iteration": 3}})
    seed = (adapter / "skills.json").read_bytes()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for case in ("missing", "link", "empty"):
        back = handed_back(tmp_path / case, [*PRIMITIVES, learned("place_on_4")], {})
        shutil.rmtree(back / "state")
        if case == "link":
            (back / "state").symlink_to(elsewhere)
        elif case == "empty":
            (back / "state").mkdir()
        material(tmp_path, {"play-004": PLAY}, {"play-004": back})
        result = E.RatsEvolver().step(context(tmp_path, adapter))
        assert not result.extra["applied"] and "the adapter is unchanged" in result.summary, (case, result.summary)
        assert (adapter / "skills.json").read_bytes() == seed
        assert json.loads((adapter / "state" / "loop.json").read_text()) == {"iteration": 3}
        shutil.rmtree(tmp_path / "material")


def test_the_evolver_says_why_when_a_play_row_failed_to_run(tmp_path):
    adapter = adapter_of(tmp_path)
    seed = (adapter / "skills.json").read_bytes()
    material(tmp_path, {"play-004": {"input": {"id": "play-004", "mode": "play"}, "status": "error", "output": None,
                                     "error": "the agent's session failed: the row timed out after 60 s"}}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter))
    assert result.status == "done" and not result.extra["applied"]
    assert result.summary.startswith("play-004: the play row failed as a run (the agent's session failed: the row")
    assert (adapter / "skills.json").read_bytes() == seed


def test_the_evolver_refuses_a_step_of_more_than_one_play_iteration(tmp_path):
    material(tmp_path, {"play-001": PLAY, "play-002": PLAY}, {})
    result = E.RatsEvolver().step(context(tmp_path, adapter_of(tmp_path)))
    assert result.status == "failed" and "data.step_size: 1" in result.summary
    shutil.rmtree(tmp_path / "material")
    material(tmp_path, {"val-x": {"output": {"mode": "exec"}}}, {})
    assert "no play iteration" in E.RatsEvolver().step(context(tmp_path, adapter_of(tmp_path / "b"))).summary


# ---------- the judge and the example's configs ----------

def test_the_judge_scores_an_exec_row_by_its_trials_and_a_play_row_by_its_own_task():
    assert JUDGE.score({"first_state": 0, "trials": 10},
                       {"mode": "exec", "successes": 7, "trials": 10, "ran": 10})["score"] == 0.7
    assert JUDGE.score({}, {"mode": "play", "iteration": 3, "success": True, "task": "stack",
                            "skills_learned": ["s"]})["feedback"] == "play iteration 3: 'stack' solved; skills learned: s"
    assert JUDGE.score({}, {"mode": "play", "iteration": None, "error": "boom"})["score"] == 0.0
    assert JUDGE.score({}, None)["score"] == 0.0


def test_the_example_configs_name_their_splits_and_the_training_run_they_evaluate(tmp_path):
    Rw.write(tmp_path, Rw.build(50, Rw.states("43-49"), Rw.states("0-9"), Rw.states("0-49")))
    expect = {"train.yaml": ("train", "test", "rats-libero"), "val.yaml": ("train", "val", "rats-libero"),
              "test.yaml": ("train", "test", "rats-libero"), "test_full.yaml": ("train", "test_full", "rats-libero"),
              "smoke.yaml": ("smoke_train", "smoke_test", "smoke-rats-libero"),
              "smoke_val.yaml": ("smoke_train", "smoke_val", "smoke-rats-libero")}
    assert sorted(p.name for p in EXAMPLE.glob("*.yaml")) == sorted(expect)
    for name, (train, test, run) in expect.items():
        config = Config.load(EXAMPLE / name, [f"data.tasks={tmp_path / 'tasks'}",
                                              f"data.train={tmp_path / 'splits' / f'{train}.txt'}",
                                              f"data.test={tmp_path / 'splits' / f'{test}.txt'}"])
        raw = yaml.safe_load((EXAMPLE / name).read_text())
        assert (raw["data"]["train"], raw["data"]["test"]) == (f"splits/{train}.txt", f"splits/{test}.txt"), name
        assert raw["agent"]["name"] == "hermit.agent.evolver.methods.rats.actor:RatsActor" and raw["template"] == "rats"
        assert raw["evolver"]["name"] == "rats" and config.run_name() == run, name
        bench = Benchmark.from_config(config)
        assert bench.overlaps() == [], name
        assert {t.given()["split"] for t in bench.split("test")} == {test}, name
    assert (EXAMPLE / "env_configs" / "rats_libero_pro_graspnet.yaml").is_file()


# ---------- through the Trainer, in the actor's sandbox ----------

@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_run_plays_through_the_trainer_in_a_sandbox_and_evaluates_its_final_library(tmp_path, provider,
                                                                                    monkeypatch):
    """The smoke config as launch.sh runs it, on the stand-in: one play iteration through the Trainer, the Evolver's
    update, then the test row on the final library; RATs in the actor's sandbox, its model calls metered on the
    host."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])          # no GPU here: its binding is the edge
    root = fake_rats(tmp_path / "RATs")
    here = tmp_path / "rows"
    Rw.write(here, Rw.build(1, Rw.states("43"), Rw.states("0"), Rw.states("0")))
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed.listen()
    monkeypatch.setenv("FAKE_PROVIDER_KEY", "sk-hermit-test-key")
    config = Config.load(EXAMPLE / "smoke.yaml", [
        f"data.tasks={here / 'tasks'}", f"data.train={here / 'splits' / 'smoke_train.txt'}",
        f"data.test={here / 'splits' / 'smoke_test.txt'}", f"trainer.output_dir={tmp_path / 'runs'}",
        f"trainer.tree_dir={tmp_path / 'trees'}", f"agent.params.rats_root={root}",
        f"agent.params.python={sys.executable}", "agent.params.gpus=0", f"agent.params.logs={tmp_path / 'logs'}",
        f"agent.params.scratch={tmp_path / 'scratch'}",
        f"agent.params.model={{base_url: '{provider.url}', model: m-1, api_key_env: FAKE_PROVIDER_KEY}}",
        "agent.params.price={input: 1.0, cached_input: 0.5, output: 2.0}",
        f"agent.params.env={{FAKE_RATS_PROBE: '1', FAKE_RATS_CLOSED_PORT: '{closed.getsockname()[1]}'}}"])
    try:
        Trainer(config, log=lambda *_: None).train()
        run = tmp_path / "runs" / "smoke-rats-libero"
        [step] = [json.loads(l) for l in (run / "steps.jsonl").read_text().splitlines()]
        assert step["status"] == "done" and "new: place_on_1" in step["evolver"]["summary"], step
        final = run / "checkout"
        assert [s["name"] for s in json.loads((final / "skills.json").read_text()) if not s["is_primitive"]] == \
            ["place_on_1"]
        assert json.loads((final / "state" / "iteration_001.json").read_text())["task_proposal"]["_playtime"] is True
        [probe] = (tmp_path / "scratch").glob("play-001-*/rats/probe-1.json")
        seen = json.loads(probe.read_text())
        assert (seen["git"], seen["outputs"], seen["authors_library"]) == ([], [], 0)      # hidden
        assert (seen["dotenv"], seen["openrouterkey"], seen["perturbation_specs"]) == (0, 0, [])  # keys; test text
        assert "sk-in-rats-checkout" not in json.dumps(seen["env"])
        assert seen["held_out"] == [] and seen["original"] == ["a.bddl"]                  # play sees no test suite
        assert seen["primitives"] > 0 and not seen["reached_closed_port"] and not seen["wrote_rats_root"]
        assert not seen["library_frozen"]                                       # play updates its copy of L
        assert "FAKE_PROVIDER_KEY" not in seen["env"] and "sk-hermit-test-key" not in json.dumps(seen["env"])
        assert {seen["env"][k] for k in A.ROLE_MODELS} == {"m-1"}
        # every call went through the host's meter to the configured model, with the provider's key added there
        assert provider.requests and {r["body"]["model"] for r in provider.requests} == {"m-1"}
        assert {r["headers"]["Authorization"] for r in provider.requests} == {"Bearer sk-hermit-test-key"}
        assert {r["body"].get("reasoning_effort") for r in provider.requests} == {"medium"}
        assert provider.media and all(m == ["data:image/png"] for m in provider.media)    # no video by default
        calls = len(provider.requests)                                          # 10 + 5 tokens each, priced
        assert step["budget_after"]["tokens"]["rollout"] == 15 * calls
        assert step["rollout"]["cost_usd"] == pytest.approx(calls * (10 * 1.0 + 5 * 2.0) / 1e6)
        result = evaluate(config, "final", log=lambda *_: None)
        assert result["mean_score"] == 1.0
        [probe] = (tmp_path / "scratch").glob("smoke-test-*/rats/probe-1.json")
        seen = json.loads(probe.read_text())
        assert seen["held_out"] == ["b.bddl"] and seen["library_frozen"]       # the trained library, read-only
        assert seen["dotenv"] == 0 and seen["perturbation_specs"] == ["ood_task.yaml"]
        [trial] = (tmp_path / "logs").glob("smoke-test-*/rats/iteration_001.json")
        assert json.loads(trial.read_text())["library"] == ["place_on_1"]                 # the final library
        assert json.loads((final / "skills.json").read_text())[-1]["name"] == "place_on_1"
        # RATs works on its own copy in its output directory, as each of its batch driver's jobs does: the trial's
        # usage went there, and the trained library is as the training left it
        [copy] = (tmp_path / "scratch").glob("smoke-test-*/rats/skills.json")
        used = {s["name"]: s.get("usage_count") for s in json.loads(copy.read_text())}
        trained = {s["name"]: s.get("usage_count") for s in json.loads((final / "skills.json").read_text())}
        assert used["place_on_1"] == trained["place_on_1"] + 1
        # the test row reached its config's services and Contact-GraspNet's, which RATs' quality checker probes
        # (RATs' evaluation runs it), not Molmo's
        [record] = (tmp_path / "logs").glob("smoke-test-*/sandbox/rats-1.json")
        forwarded = set(json.loads(record.read_text())["forwarded"])
        assert {SAM3, PYROKI, GRASPGEN, GRASPNET} <= forwarded and MOLMO not in forwarded
    finally:
        closed.close()


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_row_that_times_out_or_crashes_keeps_what_finished_and_says_why(tmp_path, provider, monkeypatch):
    """A row stopped at its timeout keeps the trials RATs finished (the runner writes them as they end); a row of
    which nothing ran is a failed run (`session_failed`: an error in the records, its cost and log kept), not a
    zero of the method's."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_HANG": "2"}, "timeout_s": 20}  # the first trial ends well within it, the second hangs
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 3}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.output["timed_out"] and out.output["error"] == "the row timed out after 20 s"
    assert (out.output["successes"], out.output["ran"], out.output["trials"]) == (1, 1, 3)
    assert "session_failed" not in out.extra and out.tokens == 15             # the finished trial's call counted
    assert JUDGE.score(row, out.output)["feedback"].startswith("1/3 trials in init states 0-2 (2 did not run)")
    crash(root)
    out = A.RatsActor({**params, "env": {}, "timeout_s": 600}, tmp_path).run(row, None)   # it exits at once
    assert out.output["ran"] == 0 and out.output["error"] == "run_rats.py exited with 3"
    assert out.extra["session_failed"].startswith("run_rats.py exited with 3 (see ")


def test_a_row_whose_services_do_not_answer_never_starts_rats(tmp_path, provider):
    """A row whose vision services do not answer before it would fail every trial for want of them: RATs is not
    started, and the row is a failed run (`session_failed`), not the method's result."""
    root = fake_rats(tmp_path / "RATs")
    [closed] = _free_ports(1)
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "service_ports": [SAM3, closed]}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 1}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.extra["session_failed"].startswith(f"the vision services on 127.0.0.1:{closed} did not answer before")
    assert out.extra["rats"]["services_down"] == [closed] and out.cost_usd == 0
    assert not list((tmp_path / "scratch").glob("*/rats/fake_argv.json")) and not provider.requests


def test_a_row_needs_the_servers_rats_quality_checker_probes(tmp_path, provider):
    """A port RATs' quality checker probes (rats/config/default.yaml) is checked as the row's config's are: with it
    closed, the checker would reject the library's policies that name its primitives, so the row is not run."""
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 1}
    [closed] = _free_ports(1)
    (root / "rats/config/default.yaml").write_text(f"execution_timeout_seconds: 180\nservers:\n"
                                                   f"  graspgen: {{port: {closed}}}\n")
    out = A.RatsActor(params, tmp_path).run(row, None)             # the exec config names SAM3, PyRoki and GraspGen
    assert out.extra["rats"]["services_down"] == [closed]
    assert out.extra["session_failed"].startswith(f"the vision services on 127.0.0.1:{closed} did not answer before")


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_row_whose_runner_is_stopped_keeps_what_finished_and_takes_no_hand_back(tmp_path, provider, monkeypatch):
    """A runner stopped before RATs' run ended (a signal, the OOM killer: no exception, no exit of its own) leaves its
    result marked running. An exec row keeps the trials that finished and says why; a play row is a failed run, its
    hand-back, which may be cut short, not taken."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_KILL": "2"}}                       # the second trial's process is killed
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 3}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert (out.output["successes"], out.output["ran"], out.output["trials"]) == (1, 1, 3)
    assert out.output["error"].startswith("the runner was stopped before RATs' run ended (exit ")
    assert not out.output["timed_out"] and "session_failed" not in out.extra and out.extra["rats"]["running"]
    assert JUDGE.score(row, out.output)["feedback"].startswith(
        "1/3 trials in init states 0-2 (2 did not run); RATs: the runner was stopped before RATs' run ended")
    play = {"id": "play-001", "mode": "play"}
    out = A.RatsActor({**params, "env": {"FAKE_RATS_KILL_IN_HAND_BACK": "1"}}, tmp_path).run(play, adapter_of(tmp_path))
    assert out.output["iteration"] == 1 and out.output["state"] is False and not (out.log / "adapter").exists()
    assert out.extra["session_failed"].startswith("the runner was stopped before RATs' run ended (exit ")


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_row_whose_services_stop_answering_during_it_is_a_failed_run_unless_every_trial_succeeded(
        tmp_path, provider, monkeypatch):
    """A service that stops answering during a row (a crash, a restart) may fail a trial for want of it, not of the
    method: an exec row with a trial that did not succeed is then a failed run (`session_failed`), with what RATs did
    kept in its record; one whose trials all succeeded on LIBERO's own check keeps its result, the outage noted."""
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    answers = iter([[], [GRASPGEN], [], [GRASPGEN]])    # each row: the services answer before it, GraspGen not after
    monkeypatch.setattr(A, "unanswered", lambda ports: next(answers))
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_VLM_ONLY": "2"}}            # the second trial fails LIBERO's check
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 2}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert (out.output["ran"], out.output["successes"]) == (2, 1) and out.output["services_down"] == [GRASPGEN]
    assert out.extra["session_failed"].startswith(f"the vision services on 127.0.0.1:{GRASPGEN} did not answer after")
    assert out.output["error"].startswith(f"the vision services on 127.0.0.1:{GRASPGEN}")
    out = A.RatsActor({**params, "env": {}}, tmp_path).run(row, None)
    assert (out.output["successes"], out.output["services_down"]) == (2, [GRASPGEN]) and not out.output["error"]
    assert "session_failed" not in out.extra


# ---------- the vision services (serve.sh) ----------

GUARD = _load("graspgen_guard", EXAMPLE / "graspgen_guard.py")

# Stand-ins at GraspGen's edge, as graspgen_guard.py uses them: numpy's dtype (a type numpy reads, and whether it holds
# Python objects), msgpack_numpy's decoder and its dtype helpers, msgpack's packb, a ZMQ socket holding one request
GRASPGEN_EDGE = {
    "numpy.py": """
        class dtype:
            def __init__(self, d):
                types = [t for _, t in d] if isinstance(d, list) else [d]
                if not all(t in ("<f4", "<f8", "|O", "O") for t in types):
                    raise TypeError(f"data type {d!r} not understood")
                self.hasobject = any("O" in t for t in types)
        """,
    "msgpack_numpy.py": """
        def tostr(x):
            return x.decode() if isinstance(x, bytes) else str(x)
        def _unpack_dtype(d):
            return [(n, _unpack_dtype(t)) for n, t in d] if isinstance(d, list) else d
        def decode(obj, chain=None):                    # msgpack_numpy's: kind O -> pickle.loads, else built
            if b"nd" in obj and obj[b"nd"] is True and obj.get(b"kind") == b"O":
                return "unpickled"
            return "built" if b"nd" in obj else obj
        """,
    "msgpack.py": """
        def packb(obj, **kwargs):
            return repr(obj).encode()
        """,
    "zmq.py": """
        REQ, REP, TYPE, RCVMORE = 3, 4, 16, 13
        class Socket:
            def __init__(self, kind, frames):
                self.kind, self.frames = kind, list(frames)
            def recv(self, flags=0, copy=True, track=False):
                return self.frames.pop(0)
            def getsockopt(self, option):
                return self.kind if option == TYPE else int(bool(self.frames))
        """,
}


def test_graspgen_runs_with_the_requests_that_would_run_code_or_stop_it_refused(tmp_path):
    """msgpack_numpy builds arrays of Python objects from a request (it unpickles one of kind O, and builds one of an
    object type over the request's bytes), and GraspGen's server stops on a request of more than one ZMQ frame.
    serve.sh starts GraspGen's server through graspgen-python, which refuses every array whose type holds objects or
    is none numpy reads, answers a request in more than one frame as an error, takes every other request as before,
    and runs the server script as `python <script>` would. (Checked against GraspGen's own server and libraries too:
    the PR's validation.)"""
    site = tmp_path / "site"
    site.mkdir()
    for name, text in GRASPGEN_EDGE.items():
        (site / name).write_text(textwrap.dedent(text))
    server = tmp_path / "GraspGen" / "client-server" / "graspgen_server.py"
    server.parent.mkdir(parents=True)
    server.write_text(textwrap.dedent("""
        import json, sys
        import msgpack_numpy, zmq
        requests = {
            "pickled": {b"nd": True, b"kind": b"O", b"data": b"cposix\\nsystem\\n"},
            "objects": {b"nd": True, b"kind": b"", b"type": "|O", b"shape": [2], b"data": b"0" * 16},
            "object_field": {b"nd": True, b"kind": b"V", b"type": [[b"a", "|O"]], b"shape": [1], b"data": b"0" * 8},
            "no_type": {b"nd": True, b"kind": b"", b"type": "zz9", b"shape": [1], b"data": b"0"},
            "floats": {b"nd": True, b"kind": b"", b"type": "<f4", b"shape": [3], b"data": b"0" * 12},
            "scalar": {b"nd": False, b"type": "<f8", b"data": b"0" * 8},
            "map": {"action": "health"}}
        seen = {}
        for name, obj in requests.items():
            try:
                seen[name] = msgpack_numpy.decode(obj)
            except ValueError as exc:
                seen[name] = f"refused: {exc}"
        two = zmq.Socket(zmq.REP, [b"request", b"more"])
        seen["one_frame"] = zmq.Socket(zmq.REP, [b"request"]).recv().decode()
        seen["two_frames"], seen["read_whole"] = two.recv().decode(), not two.frames
        seen["client_frames"] = zmq.Socket(zmq.REQ, [b"reply", b"more"]).recv().decode()
        json.dump({**seen, "argv": sys.argv, "path0": sys.path[0], "name": __name__}, open(sys.argv[-1], "w"))
        """))
    out = tmp_path / "seen.json"
    run = subprocess.run([str(EXAMPLE / "graspgen-python"), str(server), "--port", "5556", str(out)],
                         env={"PATH": os.environ["PATH"], "PYTHONPATH": str(site),
                              "HERMIT_GRASPGEN_PYTHON": sys.executable}, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    seen = json.loads(out.read_text())
    for name in ("pickled", "objects", "object_field"):
        assert seen[name].startswith("refused: an array of Python objects is refused"), (name, seen[name])
    assert seen["no_type"].startswith("refused: an array of no type numpy reads is refused")
    assert (seen["floats"], seen["scalar"], seen["map"]) == ("built", "built", {"action": "health"})
    # a request in two frames: read whole, and the server handed one it answers as an error (an unknown action)
    assert seen["one_frame"] == "request" and seen["read_whole"]
    assert seen["two_frames"] == repr({"action": GUARD.FRAMES_REFUSED}) and seen["client_frames"] == "reply"
    assert (seen["argv"], seen["path0"], seen["name"]) == ([str(server), "--port", "5556", str(out)],
                                                           str(server.parent), "__main__")


# The upstream checkouts with their venvs, when this host has them (README.md; RATS_ROOT as launch.sh and serve.sh
# take it, GraspGen beside it unless GRASPGEN_ROOT says otherwise): the guards' checks against the real libraries
UPSTREAM_RATS = Path(os.environ["RATS_ROOT"]) if os.environ.get("RATS_ROOT") else None
UPSTREAM_GRASPGEN = (Path(os.environ["GRASPGEN_ROOT"]) if os.environ.get("GRASPGEN_ROOT") else
                     UPSTREAM_RATS.parent / "GraspGen" if UPSTREAM_RATS else None)


def _venv_python(root: Path | None) -> Path | None:
    python = root / ".venv" / "bin" / "python" if root else None
    return python if python and python.exists() else None


def _upstream(python: Path, script: str, *args: str, cwd: Path, pythonpath: Path | None = None) -> dict:
    """`script` run by an upstream venv's Python with no bytecode written (into its checkout or any other), no GPU,
    offline; what it printed last, as JSON."""
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "PYTHONDONTWRITEBYTECODE": "1", "CUDA_VISIBLE_DEVICES": "",
           "HF_HUB_OFFLINE": "1"}
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    (cwd / "probe.py").write_text(textwrap.dedent(script))
    run = subprocess.run([str(python), "-B", str(cwd / "probe.py"), *args], cwd=str(cwd), env=env,
                         capture_output=True, text=True, timeout=900)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert run.returncode == 0 and lines, run.stderr[-3000:]
    return json.loads(lines[-1])


GRASPGEN_SERVER_PROBE = """
    import importlib.util, json, socket, sys, threading, time
    import msgpack, msgpack_numpy, numpy as np, zmq
    guard_file, guarded = sys.argv[1], sys.argv[2] == "guarded"
    if guarded:
        spec = importlib.util.spec_from_file_location("graspgen_guard", guard_file)
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        guard.refuse_object_arrays()
        guard.one_frame_requests()
    from grasp_gen.serving.zmq_server import GraspGenZMQServer
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    server = object.__new__(GraspGenZMQServer)          # its serve_forever and handlers, no model loaded
    server._host, server._port, server._metadata, server._sampler = "127.0.0.1", port, {"gripper_name": "probe"}, None
    loop = threading.Thread(target=server.serve_forever, daemon=True)
    loop.start()
    time.sleep(0.5)
    ctx = zmq.Context()
    def ask(frames):
        client = ctx.socket(zmq.REQ)
        client.setsockopt(zmq.LINGER, 0)
        client.RCVTIMEO = 5000
        client.connect(f"tcp://127.0.0.1:{port}")
        try:
            client.send_multipart(frames)
            return msgpack.unpackb(client.recv(), raw=False)
        except zmq.Again:
            return "no reply"
        finally:
            client.close()
    pack = lambda obj: msgpack.packb(obj, use_bin_type=True)
    infer = lambda cloud: pack({"action": "infer", "point_cloud": cloud})
    seen = {"two_frames": ask([pack({"action": "health"}), b"more"])}
    seen["serving_after"] = loop.is_alive() and ask([pack({"action": "health"})]) == {"status": "ok"}
    if guarded:
        seen["objects"] = ask([infer({b"nd": True, b"kind": b"", b"type": "|O", b"shape": [2], b"data": b"\\0" * 16})])
        seen["object_field"] = ask([infer({b"nd": True, b"kind": b"V", b"type": [[b"a", "|O"]], b"shape": [1],
                                           b"data": b"\\0" * 8})])
        seen["pickled"] = ask([infer({b"nd": True, b"kind": b"O", b"type": "|O", b"shape": [1], b"data": b"N."})])
        seen["floats"] = ask([msgpack_numpy.packb({"action": "infer", "point_cloud": np.zeros((4, 2), np.float32)})])
        seen["serving_at_end"] = loop.is_alive()
    print(json.dumps(seen, default=str))
    """


@pytest.mark.skipif(_venv_python(UPSTREAM_GRASPGEN) is None,
                    reason="needs NVlabs/GraspGen with its venv (GRASPGEN_ROOT, or beside RATS_ROOT; README.md)")
def test_graspgen_guard_on_graspgen_s_own_server_and_libraries(tmp_path):
    """The guard on GraspGen's own server loop (its serve_forever, no model loaded) with its msgpack, msgpack_numpy,
    numpy and pyzmq: without the guard a request in two frames stops the server; with it, that request and every
    array whose type holds Python objects are answered as errors and the server serves on, while a float point cloud
    decodes and reaches GraspGen's handler."""
    python = _venv_python(UPSTREAM_GRASPGEN)
    plain = _upstream(python, GRASPGEN_SERVER_PROBE, str(EXAMPLE / "graspgen_guard.py"), "plain", cwd=tmp_path)
    assert plain == {"two_frames": "no reply", "serving_after": False}
    seen = _upstream(python, GRASPGEN_SERVER_PROBE, str(EXAMPLE / "graspgen_guard.py"), "guarded", cwd=tmp_path)
    assert seen["two_frames"] == {"error": f"Unknown action: {GUARD.FRAMES_REFUSED}"} and seen["serving_after"]
    for name in ("objects", "object_field", "pickled"):
        assert seen[name]["error"].startswith("an array of Python objects is refused"), (name, seen[name])
    assert seen["floats"] == {"error": "point_cloud must be (N, 3), got (4, 2)"} and seen["serving_at_end"]


SAM3_DECODER_PROBE = """
    import base64, io, json, runpy, subprocess, sys
    from PIL import Image
    ran = []
    def record(*args, **kwargs):                        # what Pillow would run, recorded instead
        ran.append(str(args[0] if args else kwargs.get("args")))
        raise OSError("no subprocess in this probe")
    subprocess.check_call = subprocess.Popen = subprocess.run = subprocess.call = record
    from rats.serving import launch_sam3_server as server
    def encoded(image, fmt):
        buf = io.BytesIO(); image.save(buf, format=fmt); return base64.b64encode(buf.getvalue()).decode()
    images = {"png": encoded(Image.new("RGB", (512, 512)), "PNG"), "jpeg": encoded(Image.new("RGB", (64, 64)), "JPEG"),
              "eps": base64.b64encode(b"%!PS-Adobe-3.0 EPSF-3.0\\n%%BoundingBox: 0 0 10 10\\nshowpage\\n").decode(),
              "large_png": encoded(Image.new("1", (5000, 5000)), "PNG")}
    def decode_all():
        seen = {}
        for name, data in images.items():
            try:
                seen[name] = {"size": list(server.decode_image(data).size)}
            except Exception as e:
                seen[name] = {"status": getattr(e, "status_code", type(e).__name__),
                              "detail": str(getattr(e, "detail", e))[:120]}
        return seen
    before = decode_all()
    ran_before, ran[:] = list(ran), []
    from PIL import EpsImagePlugin
    EpsImagePlugin.gs_binary = None                     # Pillow looks for Ghostscript again (it keeps what it found)
    runpy.run_path(sys.argv[1])["png_only"](server)
    print(json.dumps({"before": before, "ran_before": ran_before, "guarded": decode_all(), "ran_guarded": ran}))
    """


@pytest.mark.skipif(_venv_python(UPSTREAM_RATS) is None,
                    reason="needs RATs with its venv (RATS_ROOT; README.md)")
def test_sam3_guard_on_rats_own_decoder_and_pillow(tmp_path):
    """The guard on RATs' own SAM3 decoder (launch_sam3_server.decode_image, no model loaded) with RATs' Pillow and
    FastAPI: RATs' decoder sends an EPS image to Ghostscript and decodes JPEG and a 5000 x 5000 PNG; the guarded one
    decodes the PNG camera image, answers the others with HTTP 400, and starts no process."""
    seen = _upstream(_venv_python(UPSTREAM_RATS), SAM3_DECODER_PROBE, str(EXAMPLE / "sam3_guard.py"), cwd=tmp_path,
                     pythonpath=UPSTREAM_RATS)
    before, guarded = seen["before"], seen["guarded"]
    assert before["png"] == {"size": [512, 512]} and before["jpeg"] == {"size": [64, 64]}
    assert before["large_png"] == {"size": [5000, 5000]}
    assert any("'gs'" in cmd for cmd in seen["ran_before"])                 # Pillow would run Ghostscript
    assert guarded["png"] == {"size": [512, 512]}
    for name in ("jpeg", "eps"):                                            # refused as no PNG, before any plugin
        assert guarded[name]["status"] == 400 and "cannot identify image file" in guarded[name]["detail"], name
    assert guarded["large_png"]["status"] == 400 and "pixels, past" in guarded["large_png"]["detail"]
    assert seen["ran_guarded"] == []


def test_sam3_decodes_png_only_as_serve_sh_starts_it(tmp_path):
    """SAM3's decoder opens an image of any format Pillow knows, and Pillow runs Ghostscript on an EPS image. serve.sh
    starts RATs' SAM3 server through sam3_guard.py, whose decoder opens PNG only, of at most MAX_PIXELS, and answers
    any other image as SAM3 answers one it cannot decode (HTTP 400); RATs' main runs with serve.sh's arguments.
    (Checked against RATs' own server module and Pillow too: the PR's validation.)"""
    site = tmp_path / "site"
    (site / "PIL").mkdir(parents=True)
    (site / "PIL" / "__init__.py").write_text("")
    (site / "PIL" / "Image.py").write_text(textwrap.dedent("""
        FORMATS = []
        class _Image:
            def __init__(self, kind, width, height):
                self.kind, self.width, self.height = kind, width, height
            def convert(self, mode):
                return f"{mode} {self.kind} {self.width}x{self.height}"
        def open(fp, mode="r", formats=None):          # Pillow's: any format it knows, unless `formats` names some
            kind, size = fp.read().decode().split(":")
            FORMATS.append(formats)
            if formats is not None and kind not in formats:
                raise OSError("cannot identify image file")
            return _Image(kind, *map(int, size.split("x")))
        """))
    (site / "fastapi.py").write_text(textwrap.dedent("""
        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                super().__init__(detail)
                self.status_code, self.detail = status_code, detail
        """))
    rats = tmp_path / "RATs"
    (rats / "rats" / "serving").mkdir(parents=True)
    for d in (rats / "rats", rats / "rats" / "serving"):
        (d / "__init__.py").write_text("")
    (rats / "rats" / "serving" / "launch_sam3_server.py").write_text(textwrap.dedent("""
        import base64, io, json, os
        from fastapi import HTTPException
        from PIL import Image
        def decode_image(base64_str):                  # RATs' own: any format Pillow knows
            try:
                return Image.open(io.BytesIO(base64.b64decode(base64_str))).convert("RGB")
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Invalid image data: {e}")
        def main(**kwargs):                            # one request per image, decoded as RATs' handlers decode it
            seen = {"kwargs": kwargs}
            for name in ("PNG:512x512", "EPS:10x10", "JPEG:64x64", "PNG:5000x5000"):
                try:
                    seen[name] = decode_image(base64.b64encode(name.encode()).decode())
                except HTTPException as e:
                    seen[name] = f"{e.status_code}: {e.detail}"
            seen["formats"] = Image.FORMATS
            json.dump(seen, open(os.environ["SEEN"], "w"))
        """))
    script = (EXAMPLE / "serve.sh").read_text()
    [entry] = [line.strip() for line in script.splitlines() if line.strip().startswith("[sam3]=")]
    code = entry.split("=", 1)[1].strip('"').replace("$HERE", str(EXAMPLE))
    out = tmp_path / "seen.json"
    run = subprocess.run([sys.executable, "-c", code], cwd=str(rats), capture_output=True, text=True, timeout=60,
                         env={"PATH": os.environ["PATH"], "PYTHONPATH": f"{site}{os.pathsep}{rats}", "SEEN": str(out)})
    assert run.returncode == 0, run.stderr
    seen = json.loads(out.read_text())
    assert seen["kwargs"] == {"device": "cuda", "port": 8114, "host": "127.0.0.1"}
    assert seen["PNG:512x512"] == "RGB PNG 512x512" and seen["formats"] == [["PNG"]] * 4
    for name in ("EPS:10x10", "JPEG:64x64"):
        assert seen[name] == "400: Invalid image data: cannot identify image file", name
    assert seen["PNG:5000x5000"] == f"400: Invalid image data: 5000 x 5000 pixels, past {4096 * 4096}"


def test_serve_sh_starts_the_services_with_no_key_of_the_shell():
    """serve.sh's services run outside the sandbox and RATs' programs reach them: each starts with a clean
    environment, the few variables serve.sh names, and no key or token of the shell that started it."""
    script = (EXAMPLE / "serve.sh").read_text()
    start = script.index("CLEAN=(env -i)")
    block = script[start:script.index("\ndone", start) + 5]
    shell = {"PATH": os.environ["PATH"], "HOME": "/home/u", "HF_HOME": "/hf", "FIREWORKS_API_KEY": "sk-fw",
             "HF_TOKEN": "hf-tok", "CLAUDE_CODE_MESSAGING_TOKEN": "cc-tok", "GH_TOKEN": "gh-tok"}
    run = subprocess.run(["bash", "-c", block + '\nprintf "%s\\n" "${CLEAN[@]}"'], env=shell, capture_output=True,
                         text=True, timeout=30)
    lines = run.stdout.splitlines()
    assert run.returncode == 0 and lines[:2] == ["env", "-i"], run.stderr
    assert {"HOME=/home/u", "HF_HOME=/hf"} <= set(lines)
    assert not {"sk-fw", "hf-tok", "cc-tok", "gh-tok"} & {line.split("=", 1)[-1] for line in lines}
    assert "python='$HERE/graspgen-python'" in script and '"${CLEAN[@]}"' in script
    assert "runpy.run_path('$HERE/sam3_guard.py')['serve']" in script


def _mesa_software_egl() -> bool:
    """Whether this host's EGL lists Mesa's software device with Mesa the only vendor (the runner's lookup)."""
    if not Path(A.MESA_EGL_VENDOR).is_file():
        return False
    found = subprocess.run([sys.executable, "-c", "import runner; print(runner.software_egl_device())"],
                           cwd=str(A.RUNNER.parent), capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "__EGL_VENDOR_LIBRARY_FILENAMES": A.MESA_EGL_VENDOR})
    return found.returncode == 0 and found.stdout.strip().isdigit()


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
@pytest.mark.skipif(not _mesa_software_egl(), reason="needs Mesa's EGL with its software (llvmpipe) device")
def test_a_cpu_rendered_row_binds_no_gpu_and_renders_on_mesas_software_device(tmp_path, provider, monkeypatch):
    """With `render: cpu` the row needs no GPU and the sandbox binds none; inside it the runner points MuJoCo's EGL
    backend at Mesa's software device as the sandbox lists it."""
    bound = []
    monkeypatch.setattr(S, "gpu_args", lambda gpus: bound.append(list(gpus)) or [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "render": "cpu", "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_PROBE": "1"}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 1}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.output["ran"] == 1 and not out.output["error"] and out.extra["rats"]["gpu"] is None
    assert all(g == [] for g in bound)
    # Mesa renders a step about 11x slower: RATs' execution timeout scaled by that, and the row's guard grown by
    # what that can add to its program runs (180 s more, ten times over, for each of 24)
    rats = out.extra["rats"]
    assert (rats["render"], rats["execution_timeout_scale"]) == ("cpu", 11)
    assert rats["timeout_s"] == A.TRIAL_TIMEOUT_S + A.PROGRAM_RUNS * 180 * 10
    [argv] = (tmp_path / "scratch").glob("test-*/rats/fake_argv.json")
    argv = json.loads(argv.read_text())
    assert argv[argv.index("--timeout") + 1] == str(180 * A.CPU_TIMEOUT_SCALE)
    [probe] = (tmp_path / "scratch").glob("test-*/rats/probe-1.json")
    env = json.loads(probe.read_text())["env"]
    assert env["MUJOCO_EGL_DEVICE_ID"].isdigit() and env["CUDA_VISIBLE_DEVICES"] == ""
    assert env["__EGL_VENDOR_LIBRARY_FILENAMES"] == A.MESA_EGL_VENDOR


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap")
@pytest.mark.parametrize("failed", ["2", "1,2"])
def test_caught_iteration_exceptions_fail_the_session_and_keep_completed_trials(tmp_path, provider, monkeypatch, failed):
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_FAIL": failed}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 2}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert "RuntimeError" in out.extra["session_failed"]
    assert out.output["ran"] == out.output["successes"] == (1 if failed == "2" else 0)
    assert out.extra["rats"]["trials"][1]["error"] and out.output["error"]


@pytest.mark.parametrize("text", ['{"iterations":', '[]', '{}', '{"iterations": [null]}', '{"iterations":[]}',
                                  '{"iterations":[{"iteration":1,"success":"false","native":{"success":"false"}}]}'])
def test_a_corrupt_runner_result_reports_an_error(tmp_path, text):
    (tmp_path / "hermit").mkdir()
    (tmp_path / "hermit" / "result.json").write_text(text)
    record = A.RatsActor({}, tmp_path)._collect({"suite": "s", "task_id": 1}, "exec", tmp_path, tmp_path)
    assert "result.json" in record["output"]["error"] and record["output"]["ran"] == 0


def test_interrupted_checkpoint_keeps_the_previous_trials(tmp_path, monkeypatch):
    path = tmp_path / "result.json"
    saved = {"iterations": [{"iteration": 1}], "running": True}
    path.write_text(json.dumps(saved))

    def interrupt(*args):
        raise OSError("interrupted")

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(OSError):
        R.write_checkpoint(path, {"iterations": [{"iteration": 1}, {"iteration": 2}]})
    assert json.loads(path.read_text()) == saved
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap")
@pytest.mark.parametrize("mode", ["play", "exec"])
def test_a_late_iteration_save_error_overrides_the_provisional_success(tmp_path, provider, monkeypatch, mode):
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {"FAKE_RATS_SAVE_ERROR": "1"}}
    row = {"id": "exec", "mode": mode, "suite": "libero_goal_swap", "task_id": 1, "first_state": 0, "trials": 2}
    play = {"id": "play-001", "mode": "play"}
    adapter = adapter_of(tmp_path)
    out = A.RatsActor(params, tmp_path).run(play if mode == "play" else row, adapter)
    assert "iteration save failed" in out.extra["session_failed"]
    assert not out.extra["rats"]["iterations"][0]["success"]
    if mode == "exec":
        assert out.output["ran"] == 1 and len(out.extra["rats"]["iterations"]) == 2
    else:
        assert not out.output["state"]
        params["env"] = {"FAKE_RATS_SUMMARY_ERROR": "1"}
        out = A.RatsActor(params, tmp_path).run(play, adapter)
        assert "summary failed" in out.extra["session_failed"] and not out.output["state"]


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap")
@pytest.mark.parametrize("trigger", ["FAKE_RATS_FAIL", "FAKE_RATS_SNAPSHOT_ERROR"])
def test_persistent_checkpoint_failure_cannot_revive_a_provisional_score(tmp_path, provider, monkeypatch, trigger):
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {trigger: "2", "FAKE_RATS_CHECKPOINT_ERROR": "1"}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 2}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.extra["rats"]["running"] and out.output["ran"] == (1 if trigger == "FAKE_RATS_FAIL" else 2)
    assert "checkpoint" in out.extra["session_failed"]


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap")
@pytest.mark.parametrize("trigger", ["FAKE_RATS_FAIL", "FAKE_RATS_SNAPSHOT_ERROR"])
def test_interrupted_error_export_cannot_credit_a_failed_trial(tmp_path, provider, monkeypatch, trigger):
    monkeypatch.setattr(S, "gpu_args", lambda gpus: [])
    root = fake_rats(tmp_path / "RATs")
    params = {"rats_root": str(root), "python": sys.executable, "gpus": [0], "logs": str(tmp_path / "logs"),
              "scratch": str(tmp_path / "scratch"), "model": {"base_url": provider.url, "model": "m-1"},
              "env": {trigger: "2", "FAKE_RATS_KILL_IN_EXPORT": "1"}}
    row = {"id": "test-libero_goal_swap-t01", "mode": "exec", "suite": "libero_goal_swap", "task_id": 1,
           "first_state": 0, "trials": 2}
    out = A.RatsActor(params, tmp_path).run(row, None)
    assert out.extra["rats"]["running"] and out.extra["session_failed"]
    assert out.output["ran"] == out.output["successes"] == 1
    assert out.extra["rats"]["trials"][1]["error"]
