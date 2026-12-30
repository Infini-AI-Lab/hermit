"""GameWorld's games as a host service for the actors in the task sandbox, with SIGame's rules for a developer:
`bin/submit` freezes the session's policy/ and plays one fresh 60-second game on the task's development seed;
`bin/status` reports the submissions left and the output-token budget. It is SIGame's `SubmissionHost.submit` and
`Workflow.status` (gpa/coding/submission.py, gpa/coding/workflow.py at SIGame c3437bdc) over a session that hermit's
agent runs, in place of the developer container a SIGame `Workflow` starts:

    POST /register  {workspace, task}   once per rollout, by the actor's `prepare`: the session's files (TASK.md,
                                        TOOLS.md, SIGame's game-policy skill, policy/policy.py) and the cold initial
                                        capture (evidence/initial/, INITIAL.json); a retry's `prepare` (the same
                                        workspace, emptied) gets them again, with what it had submitted
    POST /submit    {workspace}         one game: the round's frames and events in evidence/round-NN/, the frozen
                                        program in versions/round-NN/policy/; never its score
    POST /status    {workspace}
    GET  /health                        the launcher's nonce, the budget proxy's port

The sessions' model requests go through SIGame's own budget proxy (gpa/coding/realtime_observer.py: start_proxy, with
an ObservedUsage of the task's `output_tokens` for each session, enforced), so a session stops where SIGame's
developer does. Its refusal of a closed budget reaches the session as a finished turn (session_end_proxy): Claude Code
ends a 402 as a failed session, which hermit does not judge, where SIGame's run ends there and is scored. A session that registers makes the one before it stop (its budget is closed): the sessions run one
at a time (agent.concurrency: 1).

What a session is told and what it plays are this service's alone: the task row (--tasks, read here on the host),
the development seed, the eight submissions. The private results (the evaluator's progress and success, every
frozen program) stay in --state, outside every sandbox, where the judge reads them.

    $SIGAME_PYTHON game_service.py --port 8140 --sigame-root $SIGAME_ROOT --tasks utils/benchmark/tasks \
        --workspaces <the agent's workspaces> --state <dir> [--nonce <nonce>]
    # model requests: GAMEWORLD_UPSTREAM_URL and GAMEWORLD_UPSTREAM_KEY (the real endpoint and its key, host-only),
    # GAMEWORLD_PROXY_TOKEN (the token the sessions send), GAMEWORLD_MODEL_ID (the only model it forwards)
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile
import threading
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from gameworld_fields import read_rows  # noqa: E402
import safe_io  # noqa: E402

SKILL = Path("src/gpa/skills/game-policy")
PUBLIC_FILES = ("frames", "frames.jsonl", "events.jsonl", "policy_observations.jsonl", "frame_objects.jsonl")
FEEDBACK_KEYS = ("round", "ticks", "real_seconds", "error", "error_origin", "termination", "policy_version",
                 "visual_calls", "pending_actions", "missed_ticks")
TOOLS_MD = """Read TASK.md and .claude/skills/game-policy/SKILL.md.
Run `bin/submit` (no arguments) to freeze policy/ and start a fresh run; it prints the run's feedback as JSON.
Run `bin/status` for remaining submits and the shared output-token budget.
Use NumPy, OpenCV and claude_game_tools.context() locally. Vision and JEV services are disabled.
"""


def _copy_policy_skill(source: Path, dest: Path) -> None:
    """Keep SIGame's policy contract, replacing its optional SDK and launch instructions."""
    text = (source / "SKILL.md").read_text(encoding="utf-8")
    before, start, rest = text.partition("You may use numpy, OpenCV and the documented nongenerative vision SDK")
    _, end, after = rest.partition("Use assets/")
    if start and not end:
        raise ValueError("unexpected game-policy skill layout, check the pinned SIGame revision")
    guidance = (
        "Use NumPy, OpenCV and claude_game_tools.context(). Vision and JEV services are disabled.\n"
        "Follow TOOLS.md for submission and status. Only the host runs games. "
        "Do not access private files, game source, DOM or device/CDP channels.\n"
        "The policy runtime has no network or subprocess access.\n"
    )
    dest.mkdir(parents=True)
    (dest / "SKILL.md").write_text(before.rstrip() + "\n\n" + guidance + end + after, encoding="utf-8")
    shutil.copyfile(source / "policy_example.py", dest / "policy_example.py")


class Ledger:
    """The sessions' registrations and rounds, on disk (a restart keeps them; the judge reads them)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}

    def save(self) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        os.replace(tmp, self.path)


class Service:
    def __init__(self, engine, rows: dict, workspaces: list[Path], state: Path, *, sigame_root: Path,
                 budget_factory=None):
        self.engine, self.rows, self.sigame_root = engine, rows, Path(sigame_root)
        self.workspaces = [Path(w).resolve() for w in workspaces]
        self.state = Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        self.ledger = Ledger(self.state / "ledger.json")
        self.budget_factory = budget_factory
        self.budgets: dict[str, object] = {}
        self.current: str | None = None
        self.submitting = False
        self.lock = threading.RLock()
        self.nonce = ""
        self.proxy_port = None

    # -- which session a request is ------------------------------------------------------------------------------

    def _rollout(self, workspace: Path, task: str) -> Path | None:
        """The rollout directory of a workspace: <task id>-<8 hex>/work under a served root (hermit's agent makes it,
        outside the sandbox, which can write only inside it). In hermit's sandbox the agent's workspaces are the
        call's own, <agent.params.logs>/<role>/<task>-<id>/workspaces/<task>-<id>/work (hermit/isolate.py), so a
        rollout may lie at any depth under a root."""
        rollout = workspace.parent
        if workspace.name != "work" or not any(rollout.is_relative_to(root) and rollout != root
                                               for root in self.workspaces):
            return None
        if not re.fullmatch(re.escape(re.sub(r"[^A-Za-z0-9_.-]", "_", task)[:80]) + r"-[0-9a-f]{8}", rollout.name):
            return None
        return rollout

    def _session(self, body: dict) -> tuple[str, dict]:
        workspace = str(Path(str(body.get("workspace", ""))).resolve())
        session = self.ledger.data.get(workspace)
        if session is None:
            raise LookupError("unknown workspace: the session is not registered")
        return workspace, session

    def _private(self, session: dict) -> Path:
        return self.state / "private" / session["id"]

    # -- the routes ----------------------------------------------------------------------------------------------

    def register(self, body: dict) -> dict:
        workspace = Path(str(body.get("workspace", ""))).resolve()
        row = self.rows.get(str(body.get("task")))
        if row is None:
            return {"ok": False, "error": f"no task {body.get('task')}"}
        if row.get("benchmark") != "gameworld":
            return {"ok": False, "error": f"task {row['id']} is not a GameWorld task"}
        rollout = self._rollout(workspace, row["id"])
        if rollout is None or not workspace.is_dir():
            return {"ok": False, "error": f"{workspace} is not a session workspace of task {row['id']} this "
                                          "service serves"}
        left = getattr(self.engine, "model_tokens_left", None)
        if left is not None and str(workspace) not in self.ledger.data and left() < int(row["output_tokens"]):
            # A session the services' pool cannot give its budget would end early on the host's account, scored as
            # if it were the developer's: none starts.
            return {"ok": False, "error": f"SIGame's services have {left()} output tokens left, under a session's "
                                          f"{row['output_tokens']}: restart them (rgbgame services down; services up "
                                          "--output-token-limit <the sessions' budgets together>)"}
        with self.lock:
            session = self.ledger.data.get(str(workspace))
            if session is None:
                session = {"id": uuid.uuid4().hex[:16], "task": row["id"], "rollout": str(rollout),
                           "seed": int(row["dev_seed"]), "limit": int(row["submissions"]),
                           "output_tokens": int(row["output_tokens"]), "rounds": [], "published": []}
                self.ledger.data[str(workspace)] = session
                self.ledger.save()
            previous = self.current
            if previous and previous != str(workspace) and previous in self.budgets:
                self.budgets[previous].close("superseded_by_the_next_session")
            self.current = str(workspace)
            if str(workspace) not in self.budgets and self.budget_factory is not None:
                self.budgets[str(workspace)] = self.budget_factory(session["output_tokens"],
                                                                   self._private(session) / "accounting")
        if "initial" not in session["published"]:
            self._initial(session)
        self._furnish(session, rollout)
        return {"ok": True}

    def submit(self, body: dict) -> dict:
        workspace, session = self._session(body)
        with self.lock:
            if self.current != workspace:
                return {"ok": False, "error": "this session has ended: another session runs now"}
            if self.submitting or len(session["rounds"]) >= session["limit"]:
                return {"ok": True, "result": {"error": "submission_busy_or_closed", **self._status(session)}}
            self.submitting = True
        try:
            return {"ok": True, "result": self._submit(workspace, session)}
        finally:
            with self.lock:
                self.submitting = False

    def status(self, body: dict) -> dict:
        _, session = self._session(body)
        return {"ok": True, "result": self._status(session)}

    # -- the work ------------------------------------------------------------------------------------------------

    def _status(self, session: dict) -> dict:
        budget = self.budgets.get(self._workspace_of(session))
        return {"success": None, "success_available": False, "submitted_rounds": len(session["rounds"]),
                "remaining_rounds": session["limit"] - len(session["rounds"]), "tick_ms": 200,
                "ticks_per_run": 300, "submission_in_progress": self.submitting,
                "output_budget": budget.snapshot() if budget is not None else None}

    def _workspace_of(self, session: dict) -> str:
        return next((w for w, s in self.ledger.data.items() if s is session), "")

    def _last_frozen_policy(self, session: dict) -> Path | None:
        """The last submitted program this service froze (private/public/round-NN/versions/...), if any."""
        for name in reversed(session.get("published") or []):
            if not name.startswith("round-"):
                continue
            policy = self._private(session) / "public" / name / "versions" / name / "policy"
            if (policy / "policy.py").is_file():
                return policy
        return None

    def _initial(self, session: dict) -> None:
        """SIGame's cold initial capture (Workflow.import_initial): its frames published as evidence/initial."""
        private = self._private(session)
        private.mkdir(parents=True, exist_ok=True)
        if not (private / "initial" / "result.json").exists():
            shutil.rmtree(private / "initial", ignore_errors=True)
            self.engine.initial(session["task"], session["seed"], private / "initial")
        result = json.loads((private / "initial" / "result.json").read_text())
        if result.get("error"):
            raise RuntimeError(f"the initial capture failed on the host: {result['error']}")
        feedback = {k: result.get(k) for k in ("ticks", "real_seconds", "error", "termination", "initial_requests")}
        feedback.update(success=None, success_available=False, remaining_rounds=session["limit"],
                        shared_initial=True)
        published = self._publish(session, private / "initial", "initial", feedback)
        with self.lock:
            session["initial"] = published
            session["published"].append("initial")
            self.ledger.save()

    def _submit(self, workspace: str, session: dict) -> dict:
        budget = self.budgets.get(workspace)
        before = budget.mark_submit() if budget is not None else None
        number = len(session["rounds"]) + 1
        name = f"round-{number:02d}"
        private = self._private(session) / name
        shutil.rmtree(private, ignore_errors=True)
        staging = Path(tempfile.mkdtemp(prefix="submit-", dir=self.state))
        try:
            try:
                safe_io.copy_out(Path(session["rollout"]), ("work", "policy"), staging / "policy")
                if not (staging / "policy" / "policy.py").is_file():
                    raise ValueError("missing_policy_py")
            except (OSError, ValueError) as error:     # the session's policy/ could not be frozen: a round, as
                private.mkdir(parents=True)             # SIGame's snapshot failure is one
                result = {"error": f"{type(error).__name__}:{error}"[:2000], "error_origin": "host", "ticks": 0,
                          "termination": "submission_setup_error",
                          "host_score": {"raw_score": None, "classification": "execution_error"}}
                (private / "result.json").write_text(json.dumps(result, indent=1))
            else:
                result = self.engine.play(session["task"], session["seed"], staging / "policy", private)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        result.update(round=number, policy_version=name, visual_calls=0)
        score = result.get("host_score") or {}
        with self.lock:
            session["rounds"].append({"round": number, "dir": str(private), "seed": session["seed"],
                                      "progress": score.get("progress"), "success": score.get("success"),
                                      "classification": score.get("classification"),
                                      "error": result.get("error")})
            self.ledger.save()
        if len(session["rounds"]) >= session["limit"] and budget is not None:
            budget.close("submission_limit")
        feedback = {k: result.get(k) for k in FEEDBACK_KEYS}
        feedback.update(success=None, success_available=False,
                        remaining_rounds=session["limit"] - len(session["rounds"]),
                        output_budget=budget.snapshot() if budget is not None else None,
                        policy_directory=f"versions/{name}/policy" if (private / "policy").is_dir() else None,
                        token_usage_before_submit=before,
                        reminder=(f"{session['limit'] - len(session['rounds'])} submits remain. The remaining "
                                  "cumulative output budget is a hard cap and does not reset on submit. Inspect the "
                                  "actual RGB feedback, revise and submit again if attempts remain."))
        published = self._publish(session, private, name, feedback)
        with self.lock:
            session["published"].append(name)
            self.ledger.save()
        safe_io.move_in(self._private(session) / "public" / name, Path(session["rollout"]), ("work",))
        return published

    def _publish(self, session: dict, run: Path, name: str, feedback: dict) -> dict:
        """What SIGame's publish_round shows the developer of a run, kept under private/<session>/public/<name>/ (a
        retry's workspace gets it again): evidence/<name>/ (the frames and events, feedback.json) and, for a round,
        versions/<name>/policy/ (the frozen program). Paths are the workspace's."""
        public = self._private(session) / "public" / name
        shutil.rmtree(public, ignore_errors=True)
        target = public / "evidence" / name
        target.mkdir(parents=True)
        for filename in PUBLIC_FILES:
            source = run / "play" / filename
            if source.is_dir():
                shutil.copytree(source, target / filename, symlinks=False)
            elif source.is_file():
                shutil.copyfile(source, target / filename)
        if (run / "policy").is_dir():
            shutil.copytree(run / "policy", public / "versions" / name / "policy")
        frames = ([json.loads(s) for s in (target / "frames.jsonl").read_text().splitlines() if s.strip()]
                  if (target / "frames.jsonl").exists() else [])
        preview = ([f"evidence/{name}/{frames[i]['path']}" for i in
                    sorted({0, len(frames) // 4, len(frames) // 2, 3 * len(frames) // 4, len(frames) - 1})]
                   if frames and all("path" in f for f in frames) else [])
        published = {**feedback, "directory": f"evidence/{name}", "frames": f"evidence/{name}/frames.jsonl",
                     "events": f"evidence/{name}/events.jsonl", "preview_frames": preview}
        (target / "feedback.json").write_text(json.dumps(published, indent=1, default=str))
        if name == "initial":
            (public / "INITIAL.json").write_text(json.dumps(published, indent=1, default=str))
        return published

    def _furnish(self, session: dict, rollout: Path) -> None:
        """The session's files, written into its workspace (as SIGame's Workflow.setup_workspace and import_initial
        write a developer's): TASK.md, TOOLS.md, the game-policy skill, policy/policy.py (the example on a new
        session; the last frozen program when this workspace is furnished again), and every publication so far."""
        files = Path(tempfile.mkdtemp(prefix="furnish-", dir=self.state))
        try:
            row = self.rows[session["task"]]
            capabilities = self.engine.capabilities(session["task"])
            (files / "TASK.md").write_text(row["task"] + "\n\nAllowed controls:\n"
                                           + json.dumps(capabilities, indent=2) + "\n")
            (files / "TOOLS.md").write_text(TOOLS_MD)
            skill = self.sigame_root / SKILL
            _copy_policy_skill(skill, files / ".claude" / "skills" / "game-policy")
            frozen = self._last_frozen_policy(session)
            if frozen is not None:
                # SIGame's Workflow.setup_workspace copies the example once; its developer container then keeps
                # policy/. Hermit's retry empties the workspace and register runs again: restore the last freeze.
                shutil.copytree(frozen, files / "policy")
            else:
                (files / "policy" / "assets").mkdir(parents=True)
                shutil.copyfile(skill / "policy_example.py", files / "policy" / "policy.py")
            for name in ("evidence", "versions"):
                (files / name).mkdir()
            safe_io.move_in(files, rollout, ("work",))
        finally:
            shutil.rmtree(files, ignore_errors=True)
        for name in session["published"]:
            safe_io.move_in(self._private(session) / "public" / name, rollout, ("work",))

    # -- the budget proxy's view ---------------------------------------------------------------------------------

    def proxy_status(self) -> dict:
        with self.lock:
            session = self.ledger.data.get(self.current or "")
            return {"phase": "development", "session": session["id"] if session else None,
                    "submitted_rounds": len(session["rounds"]) if session else 0}

    def current_budget(self):
        with self.lock:
            return self.budgets.get(self.current or "")

    def stop(self) -> None:
        with self.lock:
            for budget in self.budgets.values():
                budget.close("service_stopped")


class SwitchBudget:
    """The budget SIGame's proxy enforces, for whichever session runs now (sessions run one at a time): every call
    goes to that session's ObservedUsage; with none, a request is refused as a closed budget is."""
    enforce = True

    def __init__(self, service: Service, closed_error):
        self.service, self.closed_error = service, closed_error

    def _current(self):
        budget = self.service.current_budget()
        if budget is None:
            raise self.closed_error("no_session")
        return budget

    def snapshot(self):
        budget = self.service.current_budget()
        if budget is None:
            return {"accounting_mode": "hard_cumulative", "stop_reason": "no_session", "used": 0, "available": 0}
        return budget.snapshot()

    def begin(self, request_id, requested=32768):
        return self._current().begin(request_id, requested)

    def observe(self, *args, **kwargs):
        return self._current().observe(*args, **kwargs)

    def finish(self, request_id):
        budget = self.service.current_budget()
        if budget is not None:
            budget.finish(request_id)

    def close(self, reason):
        budget = self.service.current_budget()
        if budget is not None:
            budget.close(reason)

    @property
    def pending(self):
        budget = self.service.current_budget()
        return budget.pending if budget is not None else {}


def handler(service: Service):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, body: dict) -> None:
            data = json.dumps(body, default=str).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply({"ok": self.path == "/health", "nonce": service.nonce, "proxy_port": service.proxy_port})

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                route = {"/register": service.register, "/submit": service.submit,
                         "/status": service.status}.get(self.path)
                self._reply(route(body) if route else {"ok": False, "error": f"no route {self.path}"})
            except LookupError as exc:
                self._reply({"ok": False, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - the host's failure: said so, without its paths
                print(f"game_service: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                self._reply({"ok": False, "error": f"the game service failed on the host ({type(exc).__name__}); "
                                                   "this is not your program's doing"})

        def log_message(self, *args):
            pass
    return Handler


SESSION_OVER = ("The development session is over ({reason}): no submission and no model output is left. "
                "Stop now; your submitted programs are what is evaluated.")
# Where SIGame's protocol ends a session (gpa/coding/submission.py, realtime_observer.ObservedUsage.begin). Every other
# closure (the services' global pool, a deadline, the proxy closing) is the host's: it stays a 402, a failed session.
PROTOCOL_ENDS = frozenset({"submission_limit", "output_token_budget"})


def _protocol_end(message: str) -> str | None:
    return message if message in PROTOCOL_ENDS else None


def _session_over(body: bytes, reason: str) -> tuple[str, bytes]:
    """A model reply that ends the turn, of no tokens: what the session is told in place of SIGame's 402 once its
    budget is closed (its submissions used, its output tokens spent, the next session registered). Claude Code then
    ends its session as finished, where it ends a 402 as a failed one, which hermit leaves unjudged
    (hermit/trainer/rollout.py); the session gets no more model output either way."""
    try:
        request = json.loads(body or b"{}")
    except ValueError:
        request = {}
    model, text = str(request.get("model") or "gameworld"), SESSION_OVER.format(reason=reason)
    usage = {"input_tokens": 0, "output_tokens": 0}
    message = {"id": "msg_gameworld_session_over", "type": "message", "role": "assistant", "model": model,
               "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}
    if not request.get("stream"):
        return "application/json", json.dumps({**message, "content": [{"type": "text", "text": text}],
                                               "stop_reason": "end_turn"}).encode()
    events = [("message_start", {"type": "message_start", "message": message}),
              ("content_block_start", {"type": "content_block_start", "index": 0,
                                       "content_block": {"type": "text", "text": ""}}),
              ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                       "delta": {"type": "text_delta", "text": text}}),
              ("content_block_stop", {"type": "content_block_stop", "index": 0}),
              ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                 "usage": {"output_tokens": 0}}),
              ("message_stop", {"type": "message_stop"})]
    return "text/event-stream", "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n"
                                        for name, data in events).encode()


def session_end_proxy(budget_port: int, record: Path, host: str = "127.0.0.1",
                      ended=_protocol_end) -> ThreadingHTTPServer:
    """The sessions' model endpoint: SIGame's budget proxy (on `budget_port`) as it is, every request and reply passed
    through unchanged, except its refusal of a budget the protocol closed (402, `budget_exhausted`, for which
    `ended(message)` names the protocol's reason), which becomes a finished turn (_session_over). Every refusal is
    counted in `record`. The proxy still decides what is refused, and refuses it."""
    import http.client

    class Front(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in {"host", "content-length", "connection"}}
            upstream = http.client.HTTPConnection("127.0.0.1", budget_port, timeout=1900)
            sent = False
            try:
                upstream.request("POST", self.path, body=body, headers={**headers, "Content-Length": str(len(body))})
                response = upstream.getresponse()
                if response.status == 402:
                    refused = response.read()
                    try:
                        error = json.loads(refused).get("error") or {}
                    except ValueError:
                        error = {}
                    message = str(error.get("message") or "")
                    reason = ended(message) if error.get("type") == "budget_exhausted" else None
                    with record.open("a") as out:
                        out.write(json.dumps({"path": self.path, "refused": message, "finished": reason}) + "\n")
                    if reason:
                        if self.path.split("?", 1)[0].endswith("/count_tokens"):
                            ctype, payload = "application/json", json.dumps({"input_tokens": 0}).encode()
                        else:
                            ctype, payload = _session_over(body, reason)
                        sent = True
                        self._send(200, ctype, payload)
                        return
                    sent = True
                    self._send(402, response.getheader("Content-Type", "application/json"), refused)
                    return
                sent = True
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in {"connection", "content-length", "transfer-encoding"}:
                        self.send_header(name, value)
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                if not sent:
                    self.close_connection = True
                    try:
                        self.send_error(503, "the budget proxy could not be reached")
                    except OSError:
                        pass
            finally:
                upstream.close()

        def _send(self, status: int, ctype: str, payload: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(payload)

    server = ThreadingHTTPServer((host, 0), Front)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8140)
    ap.add_argument("--sigame-root", type=Path, required=True)
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--workspaces", type=Path, action="append", required=True)
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--nonce", default="")
    a = ap.parse_args()
    from engine import Engine
    from gpa.coding.claude_game_budget import BudgetClosed
    from gpa.coding.realtime_observer import ObservedUsage, start_proxy
    a.state.mkdir(parents=True, exist_ok=True)
    engine = Engine(a.sigame_root, a.state / "scratch")
    service = Service(engine, read_rows(a.tasks), a.workspaces, a.state, sigame_root=a.sigame_root,
                      budget_factory=lambda limit, folder: _persisted(ObservedUsage(limit, folder, enforce=True)))
    service.nonce = a.nonce
    upstream = os.environ.get("GAMEWORLD_UPSTREAM_URL")
    if upstream:
        proxy = start_proxy(a.state / "model-http", upstream.rstrip("/").removesuffix("/v1"),
                            os.environ.get("GAMEWORLD_UPSTREAM_KEY", ""), os.environ["GAMEWORLD_PROXY_TOKEN"],
                            budget=SwitchBudget(service, BudgetClosed), status=service.proxy_status,
                            request_seconds=1800, expected_model=os.environ.get("GAMEWORLD_MODEL_ID") or None)
        # The sessions reach it through the front that ends a closed session's turn (session_end_proxy).
        def ended(message: str) -> str | None:     # the session's own reason (a refusal at admission names none)
            budget = service.current_budget()
            return _protocol_end((budget.snapshot().get("stop_reason") if budget else None) or message)
        service.proxy_port = session_end_proxy(proxy.server_port, a.state / "session-ends.jsonl",
                                               ended=ended).server_port

    def _bye(sig, frame):
        service.stop()
        engine.close()
        sys.exit(0)
    signal.signal(signal.SIGTERM, _bye)
    ThreadingHTTPServer((a.host, a.port), handler(service)).serve_forever()


def _persisted(budget):
    budget.persist()
    return budget


if __name__ == "__main__":
    main()
