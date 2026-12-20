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
    # Infrastructure and adapter exceptions can also be repeated at the top level.
    # Preserve the outcome fields consumed by evaluate and run_agent, never free-form diagnostics.
    public = ("status", "failure_cause", "timed_out", "exit_code", "unscored", "verifier_reward_raw",
              "adapter_failed")
    output.extra = {key: extra[key] for key in public if key in extra}
    output.extra["verified"] = verified
    verdict = environment(task, output)
    status = verified.get("status")
    cause = verified.get("failure_cause")
    value = verified.get("reward")
    if status == "agent_error" and extra.get("adapter_failed"):
        return {"score": 0.0, "feedback": f"WorkBuddy adapter failure ({cause or extra['adapter_failed']})",
                "review_build": review_build}
    if (status == "timeout" and cause == "agent_exhausted_budget"
            and value is not None and isfinite(value) and 0 <= value <= 1):
        return {"score": verdict.score, "feedback": f"WorkBuddy reward {value:g} (timeout)",
                "review_build": review_build}
    if status != "ok" or value is None or not isfinite(value) or not 0 <= value <= 1:
        raise Unscored("WorkBuddy did not produce a valid verification result")
    return {"score": verdict.score, "feedback": f"WorkBuddy reward {value:g}",
            "review_build": review_build}
