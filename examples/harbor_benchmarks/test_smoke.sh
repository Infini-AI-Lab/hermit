#!/usr/bin/env bash
# Exercise real Docker trials using controlled submissions and no model.
set -euo pipefail
cd "$(dirname "$0")"
root=${1:-build/smoke}
py=.local/hermit-env/bin/python
export LITELLM_LOCAL_MODEL_COST_MAP=True
"$py" check.py "$root"/*
.local/venv/bin/python checks/osworld_bridge.py "$root/osworld"
.local/upstream/bin/python checks/osworld_calc.py "$root/osworld"
for mode in positive negative; do
  run_control() {
    if [[ "$mode" == negative ]]; then
      "$py" "$@" --negative
    else
      "$py" "$@"
    fi
  }
  run_control checks/rollout.py "$root/mbpp" mbpp-11
  run_control checks/rollout.py "$root/metaworld" metaworld-reach-v3
  run_control checks/vision_rollout.py "$root/chartqa" "$root/docvqa"
  run_control checks/rollout.py "$root/livecodebench" abc387_a
  run_control checks/rollout.py "$root/alfworld" alfworld-74d29ce868d6305f
  DOCKER_DEFAULT_PLATFORM=linux/amd64 run_control checks/rollout.py "$root/swebench_multilingual" gin-gonic__gin-1805
done
"$py" checks/opro_smoke.py "$root/mbpp"
