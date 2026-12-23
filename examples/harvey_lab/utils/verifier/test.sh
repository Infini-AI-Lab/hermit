#!/bin/sh
set -eu
# A failed interpreter, import or killed process must not become an agent failure.
umask 077
if [ "$(cat /tests/mode)" = subscription ]; then
    # The host subscription judge scores the collected artifacts after this
    # trial ends. This marker is not a legal reward.
    test -f /tests/task.json
    test -d /workspace/output
    test -z "${ANTHROPIC_API_KEY:-}${OPENAI_API_KEY:-}${LAB_ANTHROPIC_API_KEY:-}${LAB_OPENAI_API_KEY:-}"
    printf '%s\n' '{"artifact_capture":1}' > /logs/verifier/reward.json
    chmod 644 /logs/verifier/reward.json
    exit 0
fi
if ! /opt/lab/bin/python -I /tests/grade.py >/dev/null 2>&1; then
    printf '%s\n' '{"judge_error":1}' > /logs/verifier/reward.json
    chmod 644 /logs/verifier/reward.json    # Harbor reads it from the host as its own user
fi
