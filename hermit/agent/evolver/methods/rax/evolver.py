"""RaxEvolver: RAX's continual learning (arXiv:2610.22496 §3.4) as an Evolver on the `rax` template.

In RAX a session commits skills on its branch of the robot's skill library and calls the harness tool
`skill_library_merge`, which checks every changed skill (format, compiling entry, evidence, images, `uses`) and merges
the branch into the library's main, where the next session finds it (services/skill_library.py, real/rainbow 36c926c).
There is no learner model: the agents write the library, the harness only checks and merges.

On the Trainer, a session's merges go into a library repository of its own (the RAX task functions, library.py), and
this Evolver takes each of the step's sessions into the adapter with the same merge: it rebuilds the step's library
from the adapter (the commit every session of the step started from), fetches each session's bundle onto a branch,
and runs RAX's `merge`, which checks every changed skill again; a session whose changes conflict with an earlier one
of the same step is not taken in (RAX would ask that agent to merge origin/main and try again). The merged main is the
next adapter. The step runs as a program in the evolver sandbox (merge.py, the CommandEvolver contract), with git;
it reads the learning material and writes only the adapter and its output."""
from __future__ import annotations

import dataclasses
import sys

from hermit.agent.evolver.agent import CommandEvolver
from hermit.agent.evolver.base import StepContext, StepResult


class RaxEvolver(CommandEvolver):
    def step(self, ctx: StepContext) -> StepResult:
        from hermit.hosts.inputs import PACKAGE_ROOT
        command = [sys.executable, "-m", "hermit.agent.evolver.methods.rax.merge"]
        # this hermit's merge, not another one the interpreter has installed (as the task functions start their server)
        env = {**(ctx.params.get("env") or {}), "PYTHONPATH": PACKAGE_ROOT}
        return super().step(dataclasses.replace(ctx, params={**ctx.params, "command": command, "env": env}))
