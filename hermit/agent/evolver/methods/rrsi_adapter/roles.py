"""RRSI's one-call search roles (the analyst, its digesters, the critic), each call one session of a CLI Base Agent.

Upstream's analyst, digester and critic (rrsi.analyst, rrsi.digester, rrsi.critic) call `generate(prompt, system,
json_only, ...)`, Claude Opus 4.8 on Vertex AI (rrsi.llm). Here `generate` is rebound in those three modules, for the
duration of a call, to `Roles.generate`: one call of the `codex`, `claude` or `pi` Base Agent the proposer runs on
(`make(backend, settings).run`, docs/framework/agent-layers.md), the way the Evolver's proposer is one, with the role's
system text as the session's instructions (`instructed`) and the prompt on stdin. The session runs in a view of the
run's sandbox that shows its own call directory and nothing else the run keeps, in an empty directory, read-only
(Codex's own sandbox mode; on Claude Code and Pi the analyst and the critic have no tools, `text_only`, and a digester
only the tools that read), so a role answers from the text it is given, as upstream's do; a digester's session runs in the
round's rendered traces instead (shown read-only in its view), the directory upstream's digester reads with its
read_file/grep/bash actions. The reply is the session's last message; with `json_only`, upstream's own
`extract_json` cuts the JSON out of it, as upstream's `generate` does.

The roles are not calls of the run's model (`ctx.agent`): through the Trainer's chat endpoint a session for a model
only a CLI serves runs in an empty workspace of its own, and a digester there, told its trace is in its working
directory, finds none and answers so instead of with an action. Everything upstream does with the reply (parsing
actions, the digesters' tool loop, the critic's three tries) is upstream's code, unchanged. Each call keeps its
prompt, system text, events, reply and meta under `records` (the step's output, kept with the run's records), its home
and working directory under `log_dir`; its usage is the Base Agent's. A reply counts only from a session that ended
with a result (exit 0, no timeout, not failed); a request the provider rejects (a refusal, a prompt too long, no such
model) fails the call at once, and a call whose session timed out twice fails. A session the Trainer stopped, or that
the model's plan held back or refused, ends the call (`Stop`); one the provider could not serve is tried again after a
longer pause, and a call whose every session the provider could not serve ends the same way (`Stop`, not counted
toward max_failures, as a proposer's).
"""
from __future__ import annotations

from contextlib import contextmanager
import importlib
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

from hermit.agent.base import login as codex_login
from hermit.agent.base.interface import LoginFailed, Result, make
from hermit.environment import placed
from hermit.agent.evolver.base import Usage
from hermit.sandbox import confined_command, in_seatbelt

ROLE_MODULES = ("rrsi.analyst", "rrsi.digester", "rrsi.critic")
DIGESTER_TOOLS = ["Read", "Grep", "Glob"]   # Claude Code's tools that only read, as Codex's read-only sandbox allows



def pi_digester_tools() -> list[str]:
    """Pi's tools that only read, of those that work here: its grep and find run rg and fd, which a Pi offline cannot
    fetch, so they are given only where the machine has them on the system paths a sandbox shows."""
    found = {name: shutil.which(program) for name, program in (("grep", "rg"), ("find", "fd"))}
    return ["read", *(n for n in ("grep", "find") if (found[n] or "").startswith(("/usr/", "/bin/"))), "ls"]
LABELS = {"codex": "Codex", "claude": "Claude Code", "pi": "Pi"}


class Stop(BaseException):
    """The call must end now: the Trainer stopped it (its budget, its clock), the model's plan held a session back,
    or the provider kept failing it. A BaseException, so that upstream's `except Exception` handlers around a role call never
    swallow it."""


@contextmanager
def bound(generate, digester_subprocess=None):
    """`generate` in the role modules replaced by `generate` while the block runs, and, when given, the
    `subprocess` module the digester runs its read-only `bash` action with (upstream runs it on the host)."""
    modules = [importlib.import_module(m) for m in ROLE_MODULES]
    saved = [(m, m.generate) for m in modules]
    digester = importlib.import_module("rrsi.digester")
    saved_subprocess = digester.subprocess
    try:
        for m in modules:
            m.generate = generate
        if digester_subprocess is not None:
            digester.subprocess = digester_subprocess
        yield
    finally:
        for m, g in saved:
            m.generate = g
        digester.subprocess = saved_subprocess


class SandboxedSubprocess:
    """What the digester sees as `subprocess` while bound: its `run(cmd, shell=True, cwd=...)` runs the command
    under the run's evolver sandbox with nothing shown but its working directory (the round's rendered traces,
    read-only), as every other command a learner starts runs in a sandbox. Upstream's allowlist of read-only commands
    (rrsi.digester._bash_ok) still applies before it is called."""

    TimeoutExpired = subprocess.TimeoutExpired
    CalledProcessError = subprocess.CalledProcessError

    def __init__(self, sandbox, visible: Path | None = None):
        self.sandbox, self.visible = sandbox, visible

    def run(self, cmd, shell: bool = False, cwd=None, **kw):
        args = ["bash", "-c", cmd] if shell else list(cmd)
        env = kw.pop("env", None)
        cwd = cwd if cwd is not None else self.visible
        if self.sandbox is None:
            return subprocess.run(args, cwd=cwd, env=env, **kw)
        box = self.sandbox.view(readable=[Path(cwd)] if cwd is not None else [])
        try:
            args, env = box.wrap(args, env=dict(env or os.environ), chdir=cwd)
            if getattr(self.sandbox, "enabled", False) and not confined_command(args):
                # the run's sandbox ran unconfined (missing backend, enforce: best_effort): the command would see the
                # run's records, so it is refused, as an unconfined learner session would be recorded
                raise RuntimeError("the digester's shell needs bubblewrap or Seatbelt to keep it to the round's traces")
            return subprocess.run(args, cwd=cwd, env=env, **kw)
        finally:
            box.close()


class Roles:
    """`generate` for upstream's one-call roles, each call one session of the `backend` Base Agent with `settings`."""

    def __init__(self, ctx, settings: dict, log_dir: Path, records: Path | None = None, backend: str = "codex"):
        self.ctx, self.settings, self.log_dir, self.backend = ctx, dict(settings), Path(log_dir), backend
        self.records = Path(records) if records is not None else self.log_dir
        self.usage: list[Usage] = []
        self.calls = 0
        self.traces: Path | None = None          # the round's rendered traces, the digesters' working directory
        self._count = itertools.count(1)
        self._lock = threading.Lock()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.records.mkdir(parents=True, exist_ok=True)

    def sandboxed_subprocess(self) -> SandboxedSubprocess:
        return SandboxedSubprocess(self.ctx.sandbox, visible=self.traces)

    def _cancelled(self) -> bool:
        return self.ctx.cancel is not None and self.ctx.cancel.is_set()

    def _wait(self, seconds: float) -> bool:
        """Wait up to `seconds`; True as soon as the Trainer stops the call."""
        if self.ctx.cancel is None:
            time.sleep(seconds)
            return False
        return self.ctx.cancel.wait(seconds)

    def generate(self, prompt: str, system: str | None = None, max_retries: int = 6, json_only: bool = False,
                 model: str | None = None, max_tokens: int = 20_000, cache_prefix: str | None = None) -> str:
        """Upstream's `generate` contract: the reply text (JSON cut out with `json_only`); after `max_retries`
        sessions without a reply, RuntimeError, as upstream raises. `model` and `max_tokens` are the session's
        settings' (upstream's roles share one model). A session without a reply is tried again after upstream's
        pause, four times as long when the provider could not serve it."""
        from rrsi.llm import _JSON_SUFFIX, extract_json
        system_text = (system or "") + (_JSON_SUFFIX if json_only else "")
        text = f"{cache_prefix}\n\n{prompt}" if cache_prefix else prompt
        last, timeouts, provider = "", 0, True
        for attempt in range(max(1, int(max_retries))):
            if self._cancelled():
                raise Stop("stopped by the Trainer")
            result = self._session(system_text, text)
            extra, tail = result.extra, str(result.extra.get("output_tail") or "")
            if extra.get("login_failed"):                # before a stop: the sign-in is what ended it
                raise LoginFailed(f"a role's session: {extra.get('failure')}")
            if extra.get("cancelled") or self._cancelled():
                raise Stop("stopped by the Trainer")
            # the Base Agent says whether the plan refused it (hermit >= #69); before, its output's tail is read
            refused = extra["refused"] if "refused" in extra else codex_login.refused(tail)
            if (not extra.get("started") and extra.get("unavailable")) or (not extra.get("served") and refused):
                raise Stop(f"the model's plan did not serve a role's session: {tail[-200:]}")
            if result.reply.strip() and result.exit_code == 0 and not result.timed_out and not extra.get("failed"):
                return extract_json(result.reply) if json_only else result.reply
            if extra.get("rejected"):
                # a refusal, a prompt too long, no such model: the same request fails the same way again
                raise RuntimeError(f"generate: a role's session cannot be served as asked: "
                                   f"{str(extra.get('failure') or tail)[-300:]}")
            last = str(extra.get("failure") or tail)[-300:] or (
                "timed out" if result.timed_out else f"exit code {result.exit_code}")
            provider = provider and bool(extra.get("unavailable")) and not extra.get("served")
            timeouts += bool(result.timed_out)
            if timeouts >= 2:
                # upstream retries a failed API call; a session that ran out of its clock twice (role_timeout_s
                # each) is no transient error: the call fails, and so does the step (counted toward max_failures)
                raise RuntimeError(f"generate: two of this call's {LABELS[self.backend]} sessions ran out of "
                                   f"role_timeout_s: {last}")
            if self._wait(min(2 ** attempt, 30) * (4 if extra.get("unavailable") else 1)):
                raise Stop("stopped by the Trainer")
        if provider:
            # every session failed on the provider (429, 5xx, overloaded), as a proposer session that keeps failing
            # on it does: not the step's doing, so it is not counted toward max_failures
            raise Stop(f"the model's provider kept failing a role's sessions: {last}")
        raise RuntimeError(f"generate failed after {max_retries} {LABELS[self.backend]} sessions: {last}")

    def _session(self, system: str, prompt: str) -> Result:
        with self._lock:
            n = next(self._count)
            self.calls += 1
        call = self.log_dir / f"{n:05d}"
        work = call / "work"
        work.mkdir(parents=True, exist_ok=True)
        rec = self.records / f"{n:05d}"
        rec.mkdir(parents=True, exist_ok=True)
        (rec / "prompt.txt").write_text(prompt)
        (rec / "system.txt").write_text(system)
        # Upstream's digester reads "the rendered trajectory files in your working directory" through its JSON
        # actions; a CLI session reads its working directory with its own tools as well, so a digester's session
        # runs in the round's rendered traces (read-only), and every other role's in an empty one, with no tools.
        digester = self.traces is not None and "trajectory digester" in system
        cwd = self.traces if digester else work
        settings = {**self.settings, "home": call / "home", "log": rec / "events.jsonl", "stdin": True,
                    "cancel": self.ctx.cancel,
                    **({"allowed_tools": pi_digester_tools() if self.backend == "pi" else DIGESTER_TOOLS}
                       if digester else {"text_only": True})}
        # Each session sees only its own call directory and, a digester, the round's traces: not the run's records,
        # the other calls' homes or the records in progress.
        box = None
        if self.ctx.sandbox is not None and getattr(self.ctx.sandbox, "enabled", False):
            box = self.ctx.sandbox.view(readable=[Path(cwd)] if Path(cwd) != work else [], writable=[call])
            if digester and self.backend == "codex" and in_seatbelt(box):
                # macOS holds no second sandbox: Codex's read-only one would fail every command. The view already
                # shows the traces read-only.
                settings["codex_sandbox"] = "danger-full-access"
        started = time.time()
        try:
            agent, text = make(self.backend, settings).instructed(system, prompt)
            result = agent.run(text, environment=placed(cwd, box if box is not None else self.ctx.sandbox))
        finally:
            if box is not None:
                box.close()
        with self._lock:
            self.usage += result.usage
        (rec / "reply.txt").write_text(result.reply)
        meta = {"exit": result.exit_code, "timed_out": result.timed_out, "wall_s": round(time.time() - started, 1),
                "chars": len(result.reply), **{k: result.extra.get(k) for k in ("served", "unavailable", "started",
                                                                                  "cancelled")}}
        (rec / "meta.json").write_text(json.dumps(meta, indent=1))
        return result

    def total(self) -> list[Usage]:
        """The usage of every session so far, one record per model."""
        out: dict[str, Usage] = {}
        for x in self.usage:
            u = out.setdefault(x.model, Usage(model=x.model, cost_usd=0.0))
            u.input_tokens += x.input_tokens
            u.cached_input_tokens += x.cached_input_tokens
            u.output_tokens += x.output_tokens
            u.calls += x.calls
            u.cost_usd = None if u.cost_usd is None or x.cost_usd is None else u.cost_usd + x.cost_usd
        return list(out.values())
