"""Summarize Hermit results.jsonl, counting attempts including retries recorded as rows."""
import json
from pathlib import Path
import sys


def summarize(rows):
    total = errors = scored = criteria = 0
    passed = macro = pooled = 0.0
    mode = None
    for row in rows:
        total += 1
        if row["status"] != "ok" or (row.get("outcome") or {}).get("unscored"):
            errors += row["status"] == "judge_error"
            continue
        values = row["judge"]["extra"]["rewards"]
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
