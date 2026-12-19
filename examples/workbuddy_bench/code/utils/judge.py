"""Only the scalar score is public. Do not send verifier logs to an evolver."""
from math import isfinite

from hermit.task.verify import Unscored, environment


def score(task, output):
    extra = output.extra or {}
    private = extra.get("verified") or {}
    review_build = bool((private.get("rewards") or {}).get("wb_build_error"))
    # The Trainer also serializes pipeline_extra into learning material. Hiding
    # just the returned judge feedback would still expose the raw verifier data.
    verified = {k: private[k] for k in ("reward", "status", "failure_cause", "passed") if k in private}
    verified['rewards'] = {'reward': private.get('reward')}
    output.extra = {**extra, 'verified': verified}
    verdict = environment(task, output)
    value = verified.get("reward")
    if verified.get("status") != "ok" or value is None or not isfinite(value) or not 0 <= value <= 1:
        raise Unscored("WorkBuddy did not produce a valid verification result")
    return {"score": verdict.score, "feedback": f"WorkBuddy reward {value:g}",
            "review_build": review_build}
