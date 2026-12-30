"""One SIGame developer conversation. The task owns the game and its public evidence."""
from __future__ import annotations

from pathlib import Path
import shutil

from hermit.agent.base.interface import make
from hermit.agent.evolver.agent import AgentEvolver
from hermit.agent.evolver.base import StepResult
from hermit.common import load_callable
from hermit.environment import Sandboxed
from hermit.sandbox import Bind


class SIGameEvolver(AgentEvolver):
    """Step zero writes P1. Step i sees only published observations of Pi and may hand off Pi+1."""

    def setup(self, ctx):
        if not ctx.sandbox or not ctx.sandbox.enabled or ctx.sandbox.enforce != "required":
            raise ValueError("SIGame requires an enforced learner sandbox")
        if ctx.sandbox.allow or ctx.sandbox.network != "isolated" or len(ctx.sandbox.forward) != 1:
            raise ValueError("SIGame requires the local budget proxy as its only model route")
        self.stream = load_callable(ctx.params["stream"], ctx.base)()
        self.stream.open()

    def bootstrap(self, ctx):
        result = self.step(ctx)
        if result.status == "stop":
            # The Trainer only checks early stop after a rollout. Do not launch a developer
            # again if it asks us for step 1 after an empty bootstrap.
            self.empty = result
        return result

    def step(self, ctx):
        n = ctx.progress.step
        if n and hasattr(self, "empty"):
            return StepResult("stop", self.empty.summary, extra=self.empty.extra)
        usage = []
        session = ctx.session
        try:
            # A CLI resume within the run is supported. A restarted Trainer cannot prove that
            # the transcript, the proxy reservations and the host's last game agree.
            if not hasattr(self, "stream"):
                raise RuntimeError("interrupted SIGame run, start a new trial")
            stream = self.stream
            status = stream.status(n)
            if not status["remaining_rounds"]:
                return StepResult("done", "submission limit reached", session=session,
                                  extra={"end": "submission_limit"})
            if n and not session:
                raise RuntimeError("lost developer session")
            budget = status["output_budget"]
            if budget["stop_reason"]:
                return self._closed(budget, session, usage)
            prompt = ((self.directory / "developer.md").read_text() if not n else
                      f"Inspect evidence/round-{n:02d}/feedback.json, frames and events. Revise policy/ and "
                      "end with exactly SUBMIT for one more game or FINISH to stop.")
            prompt += (f"\n{status['remaining_rounds']} submissions remain. "
                       f"{budget['remaining']} output tokens remain across all turns.")
            ws = ctx.workspace
            policy = ws.scratch / "policy"
            source = ws.adapter / "policy" if n else stream.public / "policy"
            if source.is_dir():
                shutil.copytree(source, policy)
            else:
                policy.mkdir()
            result = self._develop(ctx, prompt, policy, stream)
            usage = result.usage
            budget = stream.status(n)["output_budget"]
            if budget["stop_reason"]:
                return self._closed(budget, session, usage)
            if result.exit_code or result.timed_out or result.extra.get("failed") or not result.session:
                raise RuntimeError("developer failed or returned no session")
            if session and session != result.session:
                raise RuntimeError("developer conversation changed")
            session = result.session
            decision = (result.reply or "").strip().rpartition("\n")[2].strip()
            if decision == "FINISH":
                return StepResult("stop", "developer finished", session=session, usage=usage,
                                  extra={"end": "developer_finished"})
            if decision != "SUBMIT":
                raise RuntimeError("developer did not hand off a program")
            stream.handoff(n + 1, policy, ws.adapter)
            return StepResult("done", f"submitted program {n + 1}", session=session, usage=usage)
        except Exception as exc:
            # 'failed' alone would continue with the previous adapter.
            return StepResult("stop", f"SIGame incomplete: {exc}", session=session, usage=usage,
                              extra={"incomplete": True})

    @staticmethod
    def _closed(budget, session, usage):
        if budget["stop_reason"] != "output_token_budget":
            raise RuntimeError(f"budget proxy closed: {budget['stop_reason']}")
        return StepResult("stop", "output token budget exhausted", session=session, usage=usage,
                          extra={"end": "output_token_budget"})

    def _develop(self, ctx, prompt, policy: Path, stream):
        # Replace the default layout entirely. /w/material includes the unfiltered judge verdict.
        ws = ctx.workspace
        binds = [Bind(policy, "/w/policy", True), Bind(ws.state, "/w/notes", True)]
        for name in ("TASK.md", "TOOLS.md", ".claude/skills/game-policy", "INITIAL.json", "evidence", "versions"):
            binds.append(Bind(stream.public / name, f"/w/{name}"))
        box = ctx.sandbox.view(binds=binds, layout=(ws.scratch, "/w"), framework=False)
        try:
            settings = self.settings(ctx, "claude")
            settings.update(timeout_s=stream.time_left(), persist_session=True)
            return make("claude", settings).run(prompt, environment=Sandboxed(ws.scratch, sandbox=box),
                                                tools=[], session=ctx.session)
        finally:
            box.close()
