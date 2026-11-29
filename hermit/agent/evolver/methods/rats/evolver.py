"""RatsEvolver: RATs' UPDATE_MEMORY as an Evolver on the `rats` template (Zhang et al., "Playful Agentic Robot
Learning", arXiv:2606.19419, Algorithm 1; github.com/Playful-RATs/RATs).

In RATs one play iteration proposes a task, creates and verifies its environment, runs the execution team on it and
updates the memory (rats/loop/lifelong_loop.py `_run_one_iteration`): the feedback generator extracts at most two
skills from a success into the library L, every attempt's skill calls update the skills' reliability counters and
tiers, every failed attempt goes into the failure memory M, which distills lessons, and every RATS_CURATE_EVERY
iterations (5) the memory curator and the skill curator prune and merge M and L; the skill proposer writes helpers
from accumulated failures. These updates interleave with the iteration's own attempts (a lesson written after one
attempt is read by the next), so they run where RATs runs them: in the rollout's RATs process (the RATs actor, one
play iteration per training step), on its copy of the adapter.

On the Trainer, one step is one play iteration. Its rollout hands back the updated library and play-time state (the
actor's log, adapter/); this Evolver checks it against the template (the library's records and code, the state's
files) and makes it the adapter: it replaces skills.json and state/ whole, as RATs' next iteration would find its
output directory. A rollout that handed back nothing (RATs crashed before it wrote its state), a library without its
state/ (or with an empty one while the adapter's is not) or a state that fails the check leaves the adapter as it
was, and the step says why. RATs has no validation step and selects no snapshot:
the final adapter is the library after the last play iteration.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil

from hermit.agent.evolver.base import Evolver, StepContext, StepResult
from hermit.agent.evolver.methods.rats.actor import HANDED_BACK_MAX, _plain_dir, _read_bytes, copy_regular
from hermit.sandbox import read_regular

RECORD_MAX = 8 << 20


class RatsEvolver(Evolver):

    def step(self, ctx: StepContext) -> StepResult:
        current = ctx.workspace.learning_material / "current"
        plays, failed = [], []
        for f in sorted((current / "tasks").glob("*.json")):
            text = read_regular(f, RECORD_MAX)
            try:
                record = json.loads(text) if text is not None else None
            except ValueError:
                record = None
            if not isinstance(record, dict):
                continue
            output = record.get("output")
            if isinstance(output, dict) and output.get("mode") == "play":
                plays.append(record)
            elif (record.get("input") or {}).get("mode") == "play":
                failed.append(record)                   # a play row whose run failed: nothing of RATs' came back
        if len(plays) + len(failed) > 1:
            return StepResult("failed", f"{len(plays) + len(failed)} play iterations in one step: RATs plays one "
                                        "iteration at a time, each from the last one's state (data.step_size: 1, "
                                        "agent.concurrency: 1)")
        if failed:
            why = str(failed[0].get("error") or "no record")[:300]
            return StepResult("done", f"{failed[0].get('id')}: the play iteration did not run ({why}): the adapter "
                                      "is unchanged", extra={"iteration": None, "applied": False})
        if not plays:
            return StepResult("done", "no play iteration in this step: the adapter is unchanged")
        record = plays[0]
        output = record["output"]
        what = (f"play iteration {output.get('iteration')} ({record.get('id')}): "
                f"{'success' if output.get('success') else 'failure'}"
                + (f", {output.get('task')!r}" if output.get("task") else ""))
        traj = record.get("trajectory")
        if not isinstance(traj, str) or not traj or Path(traj).is_absolute() or ".." in Path(traj).parts:
            traj = None                                 # the material's own relative path, nothing else
        handed = (current / traj / "adapter") if traj else None
        library = _read_bytes(handed / "skills.json", HANDED_BACK_MAX) \
            if handed is not None and _plain_dir(current, f"{traj}/adapter") else None
        if library is None:
            why = output.get("error") or record.get("error") or "no state came back"
            return StepResult("done", f"{what}; it handed back no state ({str(why)[:300]}): the adapter is unchanged",
                              extra={"iteration": output.get("iteration"), "applied": False})
        if not _plain_dir(handed, "state"):
            # the runner hands state/ back with every library (hand_back): without it, the adapter's play state
            # would be lost, and the next iteration would start over from iteration 1
            return StepResult("done", f"{what}; it handed back no state/ beside its library (or a link): the adapter "
                                      "is unchanged", extra={"iteration": output.get("iteration"), "applied": False})
        adapter = ctx.workspace.adapter
        candidate = ctx.workspace.scratch / "candidate"
        if candidate.exists():
            shutil.rmtree(candidate)
        shutil.copytree(adapter, candidate, ignore=lambda d, names: [n for n in names if Path(d) == adapter and
                                                                     n in (".git", "state", "skills.json")])
        # What the iteration hands back is its library and its state, nothing else of the adapter
        (candidate / "skills.json").write_bytes(library)
        (candidate / "state").mkdir()
        try:
            copy_regular(handed / "state", candidate / "state", HANDED_BACK_MAX - len(library))
        except ValueError as exc:
            return StepResult("done", f"{what}; its state was refused ({exc}): the adapter is unchanged",
                              extra={"iteration": output.get("iteration"), "applied": False})
        if not any((candidate / "state").iterdir()) and (adapter / "state").is_dir() and \
                any((adapter / "state").iterdir()):
            return StepResult("done", f"{what}; its state/ came back empty, and the adapter's is not: the adapter is "
                                      "unchanged", extra={"iteration": output.get("iteration"), "applied": False})
        check = ctx.tools["check_spec"](path=str(candidate)) if "check_spec" in ctx.tools else {"passed": True}
        if not check.get("passed"):
            issues = "; ".join(f"{i.get('path')}: {i.get('problem')}" for i in (check.get("issues") or [])[:5])
            return StepResult("done", f"{what}; its state fails the template check ({issues}): the adapter is "
                                      "unchanged", extra={"iteration": output.get("iteration"), "applied": False,
                                                          "check": check})
        if (adapter / "state").exists():
            shutil.rmtree(adapter / "state")
        shutil.copy2(candidate / "skills.json", adapter / "skills.json")
        shutil.copytree(candidate / "state", adapter / "state")
        shutil.rmtree(candidate, ignore_errors=True)
        skills = json.loads((adapter / "skills.json").read_text())
        learned = [s for s in skills if not s.get("is_primitive")]
        tiers = {t: sum(1 for s in learned if s.get("tier", "experimental") == t)
                 for t in ("verified", "experimental", "deprecated")}
        new = output.get("skills_learned") or []
        return StepResult("done", f"{what}; library: {len(learned)} learned skills "
                                  f"({', '.join(f'{n} {t}' for t, n in tiers.items())})"
                                  + (f", new: {', '.join(map(str, new))}" if new else ""),
                          extra={"iteration": output.get("iteration"), "applied": True, "learned": len(learned),
                                 "tiers": tiers, "skills_learned": new})
