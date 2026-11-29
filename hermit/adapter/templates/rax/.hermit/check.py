"""Template check for `rax` adapters: the library follows RAX's format, as RAX's merge checks a session branch
(services/skill_library.py `validate_tree`, real/rainbow 36c926c: hermit/agent/evolver/methods/rax/upstream/), here
for every skill of the library rather than a branch's changed ones. No link anywhere in the library."""
from __future__ import annotations

from pathlib import Path


def check(adapter_path: str) -> list[dict]:
    from hermit.agent.evolver.methods.rax import library
    from hermit.agent.evolver.methods.rax.upstream import skill_library as rax

    adapter = Path(adapter_path).resolve()
    if not (adapter / "INDEX.md").is_file() or not (adapter / "README.md").is_file():
        # Never pass an adapter this check cannot see (under bubblewrap, /tmp is an empty tmpfs). skills/ may be
        # absent: an empty library (the template has none; the library's first commit adds RAX's skills/.gitkeep).
        return [{"path": "INDEX.md", "problem": f"no rax adapter at {adapter} (INDEX.md or README.md missing or not "
                                                f"visible)"}]
    try:
        files = library.library_files(adapter)
    except rax.LibraryError as exc:
        return [{"path": "skills", "problem": str(exc)}]
    problems, _ = rax.validate_tree(adapter, [f for f in files if f != "README.md"])
    return [{"path": _path(p), "problem": p} for p in problems]


def _path(problem: str) -> str:
    """The library path a RAX problem names (`skills/<slug>: ...` or INDEX.md), for the Trainer's repair."""
    head = problem.split(":", 1)[0]
    return head if head.startswith("skills/") else "INDEX.md" if "INDEX.md" in problem else "skills"
