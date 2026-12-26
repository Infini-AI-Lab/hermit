"""The RAX Evolver's step (evolver.py) as the program a CommandEvolver runs: HA_CONTEXT names the workspace; the
adapter is changed in place and output/step_result.json says what was taken in.

For each task of the step (learning_material/current, in the step's order): the export record `collect` wrote into the
run's log (library.json) and its bundle; RAX's merge of the bundle's main into the step's library (library.take_in,
which undoes a merge that leaves no library). A session whose merges cannot be read or taken in is recorded with the
reason, and the step goes on without it. The step's library is rebuilt from the adapter first (library.build): the
commit each session started from, unless the adapter changed since (a session that started elsewhere is not taken
in)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from hermit.agent.evolver.methods.rax import library


def tasks(step: Path) -> list[tuple[str, dict]]:
    """The step's task records (tasks/<id>.json), in the order its summary names the tasks (then any other)."""
    from hermit.isolate import _safe                     # the material's file name of a task id

    records = {p.stem: p for p in sorted((step / "tasks").glob("*.json")) if p.is_file() and not p.is_symlink()}
    try:
        order = [str(t) for t in json.loads((step / "summary.json").read_text()).get("tasks") or []]
    except (OSError, ValueError):
        order = []
    named = [(t, _safe(t)) for t in order if _safe(t) in records]
    named += [(stem, stem) for stem in records if stem not in {s for _, s in named}]
    return [(t, json.loads(records[stem].read_text())) for t, stem in named]


def take_in(step: Path, repository: Path, base: str, task_id: str, record: dict) -> dict:
    """One session's merges into the step's library, as RAX's merge replies (merged, problems or conflicts)."""
    trajectory = record.get("trajectory")
    log = (step / trajectory).resolve() if trajectory else None
    if log is None or not log.is_relative_to(step.resolve()) or not log.is_dir():
        return {"task": task_id, "merged": False, "reason": "no log of the run"}
    exported = library.read_record(log)
    if exported is None:
        return {"task": task_id, "merged": False, "reason": "no library record (a run without the rax adapter)"}
    if exported.get("error"):
        return {"task": task_id, "merged": False, "reason": exported["error"]}
    if exported.get("base") != base:
        return {"task": task_id, "merged": False,
                "reason": f"the session started from library {exported.get('base')}, not this step's {base}"}
    if not exported.get("bundle"):
        return {"task": task_id, "merged": False, "reason": "the session merged nothing into its library"}
    bundle = (log / str(exported["bundle"])).resolve()
    if not bundle.is_relative_to(log) or not bundle.is_file():
        return {"task": task_id, "merged": False, "reason": "the session's bundle is missing"}
    name = str(exported.get("name") or task_id)
    try:
        reply = library.take_in(repository, bundle, exported, name, f"the merges of task {task_id}'s session")
    except (library.rax.LibraryError, ValueError, OSError, subprocess.SubprocessError) as exc:
        return {"task": task_id, "merged": False, "reason": f"{type(exc).__name__}: {exc}"[:500]}
    keep = ("merged", "reason", "problems", "conflicts", "skills", "changed_files", "head", "library_main")
    return {"task": task_id, **{k: reply[k] for k in keep if k in reply}}


def main() -> int:
    info = json.loads(Path(os.environ["HA_CONTEXT"]).read_text())
    places = {k: Path(v) for k, v in info["workspace"].items()}
    adapter, output = places["adapter"], places["output"]
    step = (places["learning_material"] / "current").resolve()
    repository = places["scratch"] / "rax-library" / library.ROBOT
    shutil.rmtree(repository, ignore_errors=True)       # a resumed step builds its library again
    base = library.build(adapter, repository)
    results = [take_in(step, repository, base, task_id, record) for task_id, record in tasks(step)]
    merged = [r for r in results if r.get("merged")]
    if merged:
        library.write_tree(repository, adapter)
    skills = sorted({s for r in merged for s in r.get("skills") or []})
    summary = (f"took in {len(merged)} of {len(results)} sessions' merges: {', '.join(skills) or 'no skill'}"
               if merged else f"no change: none of the {len(results)} sessions' merges was taken in")
    output.mkdir(parents=True, exist_ok=True)
    (output / "step_result.json").write_text(json.dumps(
        {"status": "done", "summary": summary[:300], "rationale": "RAX's merge of each session's skill-library merges",
         "extra": {"sessions": results, "base": base}}, indent=1))
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
