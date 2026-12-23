"""Private, single-judge regrading of collected Harbor artifacts via a CLI model.

The grader container has no network or credentials. Only the trusted host
relays its grading prompts to fresh Hermit CLI sessions. This is an experimental
protocol, independent of the standard LAB SDK verifier.
"""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))    # `hermit eval` has no repository root on its path
from examples.harvey_lab.utils.image.build import tools_image  # noqa: E402
from examples.harvey_lab.utils.metrics import output_collected  # noqa: E402
from examples.harvey_lab.utils.prepare import grading_seconds  # noqa: E402
from hermit.agent.model.direct import Direct  # noqa: E402
from hermit.agent.model.llm import ChatHTTPError  # noqa: E402
from hermit.task.data import JudgeResult  # noqa: E402
from hermit.task.verify import Unscored  # noqa: E402

HERE = Path(__file__).resolve().parent
MAX_MESSAGE = 8 * 1024 * 1024
ERROR = {"judge_error": 1}
PROMPT_BYTES = 1_000_000          # a request on average: each criterion's prompt repeats the deliverables' text
SUBSCRIPTION_MODEL = "gpt-6-luna"
WORKER_FAILURES = {"relay_error", "criterion_format_error", "filename_match_format_error",
                   "official_evaluation_error"}


class JudgeFailure(RuntimeError):
    """A local protocol or request-budget failure with a fixed diagnostic label."""


def failure_kind(error):
    if isinstance(error, JudgeFailure):
        return str(error)
    if isinstance(error, ChatHTTPError):
        # These are Hermit's CLI endpoint statuses, not necessarily the
        # original provider's HTTP statuses.
        categories = {400: "request_rejected", 401: "login_failure", 429: "rate_limit_or_plan_refusal",
                      502: "cli_no_reply_or_exception", 503: "provider_unavailable", 504: "session_timeout"}
        return f"http_{error.code}:{categories.get(error.code, 'endpoint_error')}"
    # ChatClient wraps socket errors. Only classify the fixed exception-type
    # prefix; never expose the error body, prompt or connection URL.
    if isinstance(error, RuntimeError):
        for name in ("TimeoutError", "URLError", "ConnectionError", "ConnectionResetError",
                     "RemoteDisconnected", "HTTPException", "OSError"):
            if str(error).startswith(f"chat/completions failed: {name}:"):
                return f"transport:{name}"
    return type(error).__name__


class JudgeSession:
    def __init__(self, client, model, *, max_calls, max_prompt_bytes):
        if max_calls < 1 or max_prompt_bytes < 1:
            raise ValueError("positive request limits required")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", model):
            raise ValueError("expected a CLI model name")
        self.direct = Direct({"request": {"return_response": True}}, client)
        self.model = model
        self.max_calls = max_calls
        self.max_prompt_bytes = max_prompt_bytes
        self.calls = self.prompt_bytes = 0
        self.usage = []
        self.reported_models = set()
        self.failed = False
        self.failure_kind = None
        self.failed_request = None
        self.failure_wall_s = None

    def answer(self, request, *, deadline=None):
        """One stateless request, with no tools, retries or session history."""
        started = time.monotonic()
        try:
            if self.failed:
                raise JudgeFailure("judge_unavailable")
            if (set(request) != {"kind", "purpose", "prompt"} or request["kind"] != "prompt"
                    or request["purpose"] not in {"criterion", "filename_match"}
                    or not isinstance(request["prompt"], str)):
                raise JudgeFailure("invalid_request")
            size = len(request["prompt"].encode())
            if self.calls >= self.max_calls or self.prompt_bytes + size > self.max_prompt_bytes:
                raise JudgeFailure("request_budget_exhausted")
            if deadline is not None and started >= deadline:
                raise JudgeFailure("grading_timeout")
            self.calls += 1
            self.prompt_bytes += size
            if deadline is None:
                result = self.direct.run(request["prompt"])
            else:
                # ChatClient consumes abort locally and closes the in-flight socket.
                abort = threading.Event()
                timer = threading.Timer(max(0, deadline - time.monotonic()), abort.set)
                timer.start()
                try:
                    direct = self.direct.configured(request={"return_response": True, "abort": abort})
                    result = direct.run(request["prompt"])
                except Exception:
                    if abort.is_set():
                        raise JudgeFailure("grading_timeout") from None
                    raise
                finally:
                    timer.cancel()
                    timer.join()
                if time.monotonic() >= deadline:
                    raise JudgeFailure("grading_timeout")
            self.usage.extend(result.usage)
            message = result.extra["message"]
            reported = message.get("_response", {}).get("model")
            if reported != self.model:
                raise JudgeFailure("unexpected_model")
            if result.finish_reason != "stop":
                raise JudgeFailure("incomplete_model_response")
            if result.tool_calls or message.get("function_call"):
                raise JudgeFailure("unexpected_tool_call")
            if not result.reply.strip():
                raise JudgeFailure("empty_model_response")
            if len(result.reply.encode()) > MAX_MESSAGE // 2:
                raise JudgeFailure("oversized_model_response")
            self.reported_models.add(reported)
            return {"text": result.reply}
        except Exception as error:
            self.failed = True
            # A provider exception may also carry private prompt text. Retain
            # only the exception type and an HTTP status, when available.
            if self.failure_kind is None:
                self.failure_kind = failure_kind(error)
                self.failed_request = self.calls
                self.failure_wall_s = round(time.monotonic() - started, 3)
            # SDK errors and CLI replies can contain private rubric text.
            return {"error": "judge unavailable"}

    def report(self, rewards, *, simulated):
        return {
            "protocol": "lab-subscription-single-v1",
            "simulated": simulated,
            "requested_model": self.model,
            "reported_models": sorted(self.reported_models),
            "requests": self.calls,
            "prompt_bytes": self.prompt_bytes,
            "input_tokens": sum(u.input_tokens for u in self.usage),
            "output_tokens": sum(u.output_tokens for u in self.usage),
            "usage_complete": not self.failed and len(self.usage) == self.calls
            and all(not u.unreported_calls and u.calls > 0 for u in self.usage),
            "cost_usd": 0 if simulated else None,
            "failure_kind": self.failure_kind,
            "failed_request": self.failed_request,
            "failure_wall_s": self.failure_wall_s,
            "rewards": ERROR if self.failed else rewards,
        }


def copy_submission(task, output, stage):
    if task.is_symlink() or not task.is_file() or output.is_symlink() or not output.is_dir():
        raise ValueError("expected a private task file and collected artifact directory")
    shutil.copyfile(task, stage / "task.json")
    (stage / "task.json").chmod(0o444)
    destination = stage / "output"
    destination.mkdir()
    for path in sorted(output.rglob("*")):
        target = destination / path.relative_to(output)
        if path.is_symlink() or not (path.is_dir() or (path.is_file() and path.stat().st_nlink == 1)):
            raise ValueError("unsafe collected artifact")
        if path.is_dir():
            target.mkdir()
        else:
            shutil.copyfile(path, target)
            target.chmod(0o444)
    for directory in (stage, destination, *[p for p in destination.rglob("*") if p.is_dir()]):
        directory.chmod(0o755)


def _read_lines(stream, messages):
    while True:
        line = stream.readline(MAX_MESSAGE + 1)
        messages.put(line)
        if not line or len(line) > MAX_MESSAGE:
            return


def _valid_rewards(rewards, criteria):
    if rewards == ERROR:
        return True
    return (isinstance(rewards, dict) and set(rewards) == {"reward", "criterion_rate", "criteria", "judges"}
            and rewards["judges"] == 1 and rewards["criteria"] == criteria
            and rewards["reward"] in (0, 1) and 0 <= rewards["criterion_rate"] <= 1
            and rewards["reward"] == int(rewards["criterion_rate"] == 1))


def regrade(task, output, session, *, simulated, timeout=None):
    """Score an already collected submission using the verified offline LAB image, one request at a time."""
    with tempfile.TemporaryDirectory(prefix="lab-subscription-") as tmp:
        stage = Path(tmp) / "submission"
        stage.mkdir()
        copy_submission(task, output, stage)
        criteria = len(json.loads((stage / "task.json").read_text())["criteria"])
        bridge = Path(tmp) / "bridge"         # the container's user reads it, whatever the checkout's umask
        bridge.mkdir()
        for script in ("grade.py", "subscription_worker.py"):
            shutil.copyfile(HERE / "verifier" / script, bridge / script)
            (bridge / script).chmod(0o444)
        bridge.chmod(0o755)
        if timeout is None:
            timeout = grading_seconds(criteria + 1, 1)
        name = "hermit-lab-judge-" + uuid.uuid4().hex
        command = ["docker", "run", "--rm", "--pull=never", "-i", "--name", name,
                   "--network", "none", "--read-only", "--cap-drop", "ALL",
                   "--security-opt", "no-new-privileges", "--user", "65534:65534",
                   "--memory", "4g", "--pids-limit", "256", "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g",
                   "-e", "HOME=/tmp", "--mount", f"type=bind,src={stage},dst=/submission,readonly",
                   "--mount", f"type=bind,src={bridge},dst=/bridge,readonly",
                   "hermit-harvey-lab:1.4.0",
                   "/opt/lab/bin/python", "-IB", "/bridge/subscription_worker.py", session.model]
        rewards = ERROR
        deadline = time.monotonic() + timeout
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            messages = queue.Queue()
            reader = threading.Thread(target=_read_lines, args=(process.stdout, messages), daemon=True)
            reader.start()
            try:
                while True:
                    line = messages.get(timeout=max(0, deadline - time.monotonic()))
                    if not line or len(line) > MAX_MESSAGE:
                        raise ValueError("invalid verifier message")
                    event = json.loads(line)
                    if event.get("kind") == "result":
                        value = event["rewards"]
                        if not _valid_rewards(value, criteria):
                            raise ValueError("invalid verifier result")
                        diagnostic = event.get("failure_kind")
                        if diagnostic is not None and diagnostic not in WORKER_FAILURES:
                            raise ValueError("invalid verifier diagnostic")
                        if value == ERROR and session.failure_kind is None:
                            session.failure_kind = diagnostic or "official_evaluation_error"
                            if diagnostic in {"criterion_format_error", "filename_match_format_error"}:
                                session.failed_request = session.calls
                        process.stdin.close()
                        if process.wait(timeout=max(0.1, deadline - time.monotonic())) != 0:
                            raise RuntimeError("verifier stopped early")
                        rewards = value
                        break
                    reply = session.answer(event, deadline=deadline)
                    process.stdin.write(json.dumps(reply).encode() + b"\n")
                    process.stdin.flush()
            except Exception as error:
                session.failed = True
                if session.failure_kind is None:
                    session.failure_kind = failure_kind(error)
            finally:
                if process.poll() is None:
                    subprocess.run(["docker", "stop", "--time", "1", name],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
                    if process.poll() is None:
                        process.kill()
                reader.join(timeout=2)
        return session.report(rewards, simulated=simulated)


def captured_submission(task, output):
    """Locate only the task's private spec and Harbor's completed output artifact."""
    verdict = (output.extra or {}).get("verified") or {}
    if ((output.extra or {}).get("unscored") or verdict.get("status") not in {"ok", "timeout", "agent_error"}
            or verdict.get("rewards") != {"artifact_capture": 1}):
        raise JudgeFailure("artifact_capture_unavailable")
    private = Path(task["_private"]["tests"])
    if (private / "mode").read_text().strip() != "subscription":
        raise JudgeFailure("wrong_judge_mode")
    artifacts = Path(verdict["trial_dir"]) / "artifacts"
    if not output_collected(verdict["trial_dir"]):
        raise JudgeFailure("artifact_manifest_mismatch")
    return private / "task.json", artifacts / "workspace/output"


def score(task, output):
    """Hermit's host judge for a Harbor subscription capture, called after the trial.

    The acting Agent and capture verifier have already shut down. The SDK
    evaluator runs in the disconnected container and each request uses the
    independent CLI sandbox. No rubric, private result or endpoint URL is
    exposed to the acting pipeline. The capture reward remains transport
    metadata in Hermit's outcome; the returned JudgeResult owns the score.
    """
    report = None
    try:
        spec, artifacts = captured_submission(task, output)
        if os.getenv("LAB_SUBSCRIPTION_INCLUDED_USAGE") != "1":
            raise JudgeFailure("subscription_usage_not_confirmed")
        count = len(json.loads(spec.read_text())["criteria"])
        limit = min(count + 1, int(os.getenv("LAB_SUBSCRIPTION_MAX_CALLS", str(count + 1))))
        isolation = "sandbox" if shutil.which("bwrap") else "container"
        with subscription_client(SUBSCRIPTION_MODEL, [spec.parent, artifacts], isolation=isolation) as client:
            session = JudgeSession(client, SUBSCRIPTION_MODEL, max_calls=limit,
                                   max_prompt_bytes=limit * PROMPT_BYTES)
            report = regrade(spec, artifacts, session, simulated=False)
        rewards = report["rewards"]
        if "reward" not in rewards:
            raise JudgeFailure(report["failure_kind"] or "subscription_evaluation_error")
    except Exception as error:
        cause = failure_kind(error)
        output.extra = {**(output.extra or {}), "status": "infra", "unscored": cause, "failure_cause": cause}
        detail = ""
        if report is not None:
            output.extra["subscription_judge"] = report
            detail = f", requests={report['requests']}, failed_request={report['failed_request']}"
        raise Unscored(f"subscription judge unavailable ({cause}{detail})") from None
    reward = float(rewards["reward"])
    return JudgeResult(reward, "passed" if reward == 1 else f"reward {reward:g}",
                       {"status": (output.extra or {}).get("status", "ok"), "passed": reward == 1,
                        "rewards": rewards, "subscription": report})


def preflight():
    """Local checks only. Never print the contents or paths of credential files."""
    from hermit.agent.base import login

    return {"strict_host_sandbox_available": bool(shutil.which("bwrap")),
            "codex_on_path": bool(shutil.which("codex")),
            "codex_login_file_present": not login.problems_of("chatgpt"),
            "claude_on_path": bool(shutil.which("claude")),
            "claude_login_env_present": bool(os.environ.get(login.TOKEN_ENV)),
            "private_loopback": private_loopback()}


def private_loopback():
    # cli_model talks HTTP on a local endpoint. A system or ambient HTTP
    # proxy must not receive private prompts or the endpoint's access token.
    proxies = urllib.request.getproxies()
    return not (proxies.get("http") or proxies.get("all")) or urllib.request.proxy_bypass("127.0.0.1")


def probe_boundary(config):
    """Check the exact container boundary with no credentials or model request."""
    from hermit.environment.docker import SECURITY

    probe = r"""
import socket
import time
for attempt in range(20):
    try:
        conn = socket.create_connection(("lab-egress", 3128), timeout=1)
        break
    except OSError:
        if attempt == 19:
            raise
        time.sleep(0.25)
with conn:
    conn.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
    assert b"403" in conn.recv(1024).split(b"\r\n", 1)[0]
try:
    socket.create_connection(("1.1.1.1", 443), timeout=2).close()
except OSError:
    pass
else:
    raise RuntimeError("direct internet access")
"""
    inner = """
import socket
try:
    socket.socket()
except PermissionError:
    pass
else:
    raise RuntimeError("Codex shell network is available")
"""
    command = ["docker", "run", "--rm", "--pull=never", "--network", config["network"],
               "--read-only", "--tmpfs", "/tmp:size=256m",
               "--tmpfs", "/home/judge:uid=10001,gid=10001,mode=0700",
               *SECURITY, "--user", "10001:10001", "-e", "HOME=/home/judge", "-w", "/home/judge",
               config["image"], "sh", "-ec",
               'python -c "$1"; codex -s read-only sandbox python -c "$2"', "sh", probe, inner]
    subprocess.run(command, check=True, capture_output=True, timeout=45)


@contextmanager
def container_boundary():
    """Dedicated internal Docker network with Hermit's existing CONNECT proxy."""
    from hermit.agent.base import login

    repo = HERE.parents[2]
    suffix = uuid.uuid4().hex[:12]
    network = "hermit-lab-subscription-" + suffix
    proxy = network + "-proxy"
    image = "python:3.13-slim"
    cli_image = tools_image()
    for required in (cli_image, image):
        subprocess.run(["docker", "image", "inspect", required], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    with tempfile.TemporaryDirectory(prefix="lab-proxy-") as tmp, ExitStack() as cleanup:
        script = Path(tmp) / "egress_proxy.py"
        script.write_bytes(subprocess.check_output(
            ["git", "-C", repo, "show", "HEAD:docker/codex/egress_proxy.py"], timeout=30))
        script.chmod(0o444)

        def docker(*args):
            return subprocess.run(["docker", *args], check=True, capture_output=True, timeout=30)

        docker("network", "create", "--internal", network)
        cleanup.callback(docker, "network", "rm", network)
        docker("run", "--rm", "-d", "--pull=never", "--name", proxy, "--network", "bridge",
               "--read-only", "--user", "65534:65534", "--cap-drop", "ALL", "--memory", "128m",
               "--security-opt", "no-new-privileges", "--mount", f"type=bind,src={script},dst=/proxy.py,readonly",
               image, "python", "-B", "/proxy.py", "3128", *[f"{host}:443" for host in login.hosts("chatgpt")])
        cleanup.callback(docker, "stop", "--time", "1", proxy)
        docker("network", "connect", "--alias", "lab-egress", network, proxy)
        if docker("network", "inspect", network, "--format", "{{.Internal}}").stdout.strip() != b"true":
            raise RuntimeError("judge network is not internal")
        config = {"image": cli_image, "network": network, "proxy": "http://lab-egress:3128"}
        probe_boundary(config)
        yield config


@contextmanager
def subscription_client(model, private_paths, *, isolation="sandbox"):
    """Use Hermit's existing ChatGPT-login CLI endpoint with required confinement."""
    from hermit.agent.base.endpoint import cli_model
    from hermit.agent.base import login
    from hermit.isolate import HOME_SECRETS, cli_sandbox

    if isolation not in {"sandbox", "container"}:
        raise ValueError("unknown CLI isolation")
    if isolation == "sandbox" and not shutil.which("bwrap"):
        raise RuntimeError("strict Hermit CLI sandbox unavailable")
    if not private_loopback():
        raise RuntimeError("private CLI endpoint would use a proxy")
    if not shutil.which("codex") or login.problems_of("chatgpt"):
        raise RuntimeError("Codex subscription login unavailable")
    spec = {"cli": "codex", "login": "chatgpt", "model": model, "effort": "low",
            "isolation": isolation, "web_search": False, "usage_credits": False,
            "plan_rerun": False, "plan_max_wait_s": 0, "timeout_s": 90, "timeout": 120,
            "args": ["--disable", "shell_tool", "--disable", "multi_agent", "--disable", "multi_agent_v2"]}
    with ExitStack() as stack:
        box = None
        if isolation == "container":
            spec["container"] = stack.enter_context(container_boundary())
        else:
            absent = [*HOME_SECRETS, login.source(), login.master(), login.plan_dir(login="chatgpt"), *private_paths]
            box, proxy = cli_sandbox(spec, enforce="required", probe_absent=absent,
                                     role="lab-subscription-judge")
            if proxy:
                stack.callback(proxy.close)
            stack.callback(box.close)
        client = cli_model(spec, sandbox=box)
        stack.callback(client.close)
        client.max_retries = 0
        yield client


def synthetic_pilot(model, isolation):
    """A single synthetic criterion, with no real LAB data or Agent call."""
    with tempfile.TemporaryDirectory(prefix="lab-synthetic-") as tmp:
        root = Path(tmp)
        task = root / "task.json"
        task.write_text(json.dumps({"title": "Synthetic smoke", "instructions": "Write a hello note.",
                                    "criteria": [{"id": "C1", "title": "Greeting",
                                                  "match_criteria": "The note contains Hello."}]}))
        output = root / "output"
        output.mkdir()
        (output / "note.txt").write_text("Hello.")
        with subscription_client(model, [root], isolation=isolation) as client:
            session = JudgeSession(client, model, max_calls=1, max_prompt_bytes=100_000)
            return regrade(task, output, session, simulated=False, timeout=180)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--synthetic-model", help="explicit Codex model name for one synthetic criterion")
    parser.add_argument("--isolation", choices=("sandbox", "container"), default="sandbox")
    parser.add_argument("--included-usage-confirmed", action="store_true",
                        help="the account owner confirmed that extra paid usage is disabled")
    args = parser.parse_args()
    if args.preflight and not args.synthetic_model:
        print(json.dumps(preflight(), indent=2))
    elif args.synthetic_model and args.included_usage_confirmed and not args.preflight:
        try:
            print(json.dumps(synthetic_pilot(args.synthetic_model, args.isolation), indent=2))
        except Exception:
            raise SystemExit("subscription pilot unavailable; inspect preflight") from None
    else:
        parser.error("select --preflight or explicitly authorize a synthetic pilot")
