"""The engine's judge (../../cap_harness/utils/benchmark/judge.py) for CaP-Agent0's trial rows, unchanged, with each
scored run's images removed afterwards: a row is one episode and a test split thousands of them, and an episode's
keyframes are tens of megabytes (the scores, the records and the traces stay). CAP_AGENT0_KEEP_MEDIA=1 keeps them."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil

ENGINE_JUDGE = Path(__file__).resolve().parents[2] / "cap_harness" / "utils" / "benchmark" / "judge.py"
_spec = importlib.util.spec_from_file_location("_cap_engine_judge", ENGINE_JUDGE)
engine_judge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(engine_judge)


def score(task: dict, output) -> dict:
    result = engine_judge.score(task, output)
    if os.environ.get("CAP_AGENT0_KEEP_MEDIA") != "1":
        stage2 = Path(os.environ.get("ASPIRE_OUT", ".")).resolve() / "stage2"
        for media in stage2.glob(f"{task['id']}-*/runs/*/media"):
            shutil.rmtree(media, ignore_errors=True)
    return result
