"""RHO's deployed policy (S4; arXiv:2606.16458 §3.2, §4): the frozen policy repository run once per episode, with no
model in the loop and no code generated at deployment. The acting function bundles the adapter's `solver/` into the
one program the harness runs, with the `rho` template's bundler (hermit/adapter/templates/rho/.hermit/bundle.py, the
template's own copy: nothing of the adapter is run here), and hands it to the cap-harness engine's judge as the facts
an engine session's `collect` gives (`fix_code`, the scored program): the judge runs it on the task row's seeds, on
the host, in the engine's sandbox, and its score is the success rate (examples/cap_harness/utils/benchmark/judge.py).

    agent:
      name: hermit.agent.evolver.methods.rho.policy:run
      params: {max_steps: null}          # the simulator-step cap the judge passes to cap-harness (null: its own)

The function reads the adapter's files and writes nothing, so it needs no declared path in the task sandbox. A
repository that does not bundle is not scored (`not_scored`, with the bundler's problems: the judge scores it 0).
"""
from __future__ import annotations

from functools import lru_cache
import importlib.util
from pathlib import Path
import sys

from hermit.common import RunOutput

BUNDLER = Path(__file__).resolve().parents[4] / "adapter" / "templates" / "rho" / ".hermit" / "bundle.py"


@lru_cache(maxsize=1)
def bundler():
    """The `rho` template's bundler, loaded from the template once."""
    name = "_rho_template_bundle"
    spec = importlib.util.spec_from_file_location(name, BUNDLER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def run(task: dict, adapter: Path | None, params: dict | None = None) -> RunOutput:
    params = params or {}
    facts = {"benchmark": task.get("benchmark") or "robosuite", "suite": task.get("suite"),
             "max_steps": params.get("max_steps"), "unseen": None}
    if adapter is None:
        facts["not_scored"] = "no adapter: RHO's policy is the adapter's repository"
        return RunOutput(output={"bundled": False}, extra={"task": facts})
    b = bundler()
    found = b.problems(Path(adapter))
    if found:
        facts["not_scored"] = ("the repository does not bundle: " + "; ".join(p for _, p in found))[:2000]
        return RunOutput(output={"bundled": False, "problems": [p for _, p in found][:20]}, extra={"task": facts})
    program = b.bundle_text(Path(adapter))
    modules = [path for path, _ in b.modules(Path(adapter))]
    digest = b.digest(program)
    facts.update(require_outcomes=True,
                 scored_program=f"{b.REPOSITORY}/ bundled ({len(modules)} modules)", fix_code=program,
                 bundle={"modules": modules, "bytes": len(program.encode()), "sha256": digest})
    return RunOutput(output={"bundled": True, "modules": modules, "sha256": digest}, extra={"task": facts})


run.supports = ()       # nothing of the adapter's exports: the policy is its files, run as one program
