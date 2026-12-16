"""Template check for `rax` adapters: the library follows RAX's format, as RAX's merge checks a session branch
(services/skill_library.py `validate_tree`, real/rainbow 36c926c: hermit/agent/evolver/methods/rax/upstream/), here
for every skill of the library rather than a branch's changed ones. No link anywhere in the library."""
from __future__ import annotations

from pathlib import Path


def check(adapter_path: str) -> list[dict]:
    from hermit.agent.evolver.methods.rax import library

    adapter = Path(adapter_path).resolve()
    if not (adapter / "INDEX.md").is_file() or not (adapter / "README.md").is_file():
        # Never pass an adapter this check cannot see (under bubblewrap, /tmp is an empty tmpfs). skills/ may be
        # absent: an empty library (the template has none; the library's first commit adds RAX's skills/.gitkeep).
        return [{"path": "", "problem": f"no rax adapter at {adapter} (INDEX.md or README.md missing or not visible)"}]
    # A problem is a skill's or the library's, not one file's: the path is "", and the Trainer's repair goes back to
    # the parent's library (hermit/spec.py `repair`, which restores named files only)
    return [{"path": "", "problem": p} for p in library.problems(adapter)]
