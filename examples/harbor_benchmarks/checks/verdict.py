"""Verify that a control earned its actual reward in a completed Harbor trial."""


def require_score(record, expected):
    judge = record.get("judge") or {}
    extra = judge.get("extra") or {}
    phase = record.get("pipeline_extra") or record.get("outcome") or {}
    # Hermit also scores timeouts and missing rewards as zero. Neither proves
    # that the verifier evaluated the negative control.
    if (record.get("status") != "ok" or phase.get("status") != "ok" or
            extra.get("status") != "ok" or judge.get("score") != expected or
            (extra.get("rewards") or {}).get("reward") != expected):
        raise AssertionError(f"expected a completed trial with reward {expected}, "
                             f"got {record.get('error') or judge} (phase {phase.get('status')})")
