"""Template check for `rho` adapters: the policy repository bundles into one program the cap-harness engine accepts.

The rules are bundle.py's (`problems`): solver/main.py defines `run(task)`; every module under solver/ parses and keeps
the harness's program rules (ASPIRE cap_harness/runtime.py `_ProgramValidator`: only `import math`, no class, with,
global, nonlocal, del, async or `from` import, no name or attribute starting with `_`); no top-level name is defined in
two modules (they share the program's one namespace); the repository holds only Python modules and Markdown notes;
the bundle is at most 1,000,000 bytes. What bundles but would fail when it runs (a builtin the harness withholds) is
the learner's to find on its training runs, as it is in HELIX: it is not refused here.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path


def _bundler():
    spec = importlib.util.spec_from_file_location("rho_bundle", Path(__file__).resolve().parent / "bundle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(adapter_path: str) -> list[dict]:
    adapter = Path(adapter_path).resolve()
    if not (adapter / "solver").is_dir():
        # Never pass an adapter this check cannot see (under bubblewrap, /tmp is an empty tmpfs).
        return [{"path": "solver", "problem": f"no rho adapter at {adapter} (solver/ missing or not visible)"}]
    return [{"path": path, "problem": problem} for path, problem in _bundler().problems(adapter)]
