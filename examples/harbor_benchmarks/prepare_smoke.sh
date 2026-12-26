#!/usr/bin/env bash
# Rebuild from the cached public examples. Never replace an existing bundle.
set -euo pipefail
cd "$(dirname "$0")"
out=${1:-build/smoke}
py=.local/hermit-env/bin/python
if [[ -e "$out" ]]; then
  echo "Choose a fresh output directory. $out already exists." >&2
  exit 1
fi
generate_bundle() {
  local name=$1 source=$2
  shift 2
  "$py" bench.py "$name" --out "$out/$name" --source "$source" "$@"
}
generate_bundle swebench_multilingual .local/data/swe-smoke.jsonl --research
generate_bundle livecodebench .local/data/lcb-smoke.jsonl --research
generate_bundle osworld .local/data/os --research
generate_bundle mbpp .local/mbpp/google.jsonl --limit 3
generate_bundle alfworld .local/sim/json_2.1.1 --limit 3
generate_bundle metaworld .local/sim/metaworld.json --limit 3
generate_bundle chartqa .local/vision/chartqa --limit 3
generate_bundle docvqa .local/vision/docvqa_png --limit 3
"$py" check.py "$out"/*
