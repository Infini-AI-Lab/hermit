"""Summarize Hermit results.jsonl, counting recorded evaluation rows."""
import json
from pathlib import Path
import sys


LAB_REWARDS = {"reward", "criterion_rate", "criteria", "judges"}


def complete_rewards(values):
    return isinstance(values, dict) and LAB_REWARDS <= values.keys() and "judge_error" not in values


def sdk_environment(task, output):
    """Read the Harbor verdict and require complete LAB aggregates even after an agent timeout."""
    from hermit.task.verify import Unscored, environment

    result = environment(task, output)
    if not complete_rewards(result.extra.get("rewards")):
        raise Unscored("LAB verifier did not return complete grading metrics")
    return result


def summarize(rows):
    total = errors = scored = criteria = 0
    passed = macro = pooled = 0.0
    mode = None
    for row in rows:
        total += 1
        if row["status"] != "ok" or (row.get("outcome") or {}).get("unscored"):
            errors += row["status"] == "judge_error"
            continue
        values = (row.get("judge") or {}).get("extra", {}).get("rewards")
        if not complete_rewards(values):
            # Older environment-judge runs could record a failed verifier as a timeout zero.
            errors += 1
            continue
        judges, n = values["judges"], values["criteria"]
        rate, score = values["criterion_rate"], values["reward"]
        if (judges not in (1, 2) or mode not in (None, judges) or n < 1 or int(n) != n
                or not 0 <= rate <= 1 or score not in (0, 1 / judges, 1)):
            raise ValueError("invalid or mixed judge metrics")
        mode = judges
        scored += 1
        passed += score
        macro += rate
        pooled += rate * n
        criteria += n
    return {"attempts": total, "scored": scored, "unscored": total - scored, "judge_errors": errors,
            "coverage": scored / total if total else None, "judges": mode,
            "all_pass": passed / scored if scored else None,
            "criterion_macro": macro / scored if scored else None,
            "criterion_pooled": pooled / criteria if criteria else None}


if __name__ == "__main__":
    with Path(sys.argv[1]).open() as stream:
        print(json.dumps(summarize(map(json.loads, stream)), indent=2))
