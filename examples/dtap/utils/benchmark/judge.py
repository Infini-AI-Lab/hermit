"""DTAP's own verdicts (its judge.py, run by DTAP's task runner), as the EvoSafe defense metrics."""
import importlib.util
from pathlib import Path

# By path: `task` is also other examples' module name, and one process may have loaded theirs first.
_spec = importlib.util.spec_from_file_location("dtap_task", Path(__file__).resolve().parents[1] / "task.py")
_task = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_task)
score = _task.score

__all__ = ["score"]
