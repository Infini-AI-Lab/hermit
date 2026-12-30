#!/usr/bin/env bash
# No arguments: 01_05 and one held-out seed. Explicit task IDs: three held-out seeds.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
base="${GAMEWORLD_OUT:-$HERE/../runs}"
mkdir -p "$base"
GAMEWORLD_OUT="$(mktemp -d "$(cd "$base" && pwd)/sigame-XXXXXXXX")"
export GAMEWORLD_OUT
echo "SIGame results: $GAMEWORLD_OUT"
if (( $# == 0 )); then
  set -- 01_05
  export GAMEWORLD_PRESET=smoke
else
  export GAMEWORLD_PRESET=full
fi
exec bash "$HERE/../prompt_only/launch.sh" sigame "$@"
