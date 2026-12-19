"""Only the scalar score is public. Do not send verifier logs to an evolver."""
from math import isfinite

from hermit.task.verify import Unscored, environment


def score(task, output):
    verdict = environment(task, output)
    verified = output.extra.get("verified") or {}
    value = verified.get("reward")
    if verified.get("status") != "ok" or value is None or not isfinite(value) or not 0 <= value <= 1:
        raise Unscored("WorkBuddy did not produce a valid verification result")
    return {"score": verdict.score, "feedback": f"WorkBuddy reward {value:g}",
            "review_build": bool((verified.get("rewards") or {}).get("wb_build_error"))}
