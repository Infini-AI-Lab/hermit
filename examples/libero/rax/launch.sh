#!/usr/bin/env bash
# Train, or evaluate, RAX on LIBERO (README.md): this folder's configs with RAX's own LIBERO-PRO backend. Run it on
# the host that holds RAX's checkout and a GPU for its simulators. From this folder:
#
#   RAX_ROOT=/path/to/rax RAX_SIM_GPU=0 ./launch.sh                    # train run.yaml (train split, 40 sessions)
#   RAX_CONFIG=smoke.yaml ./launch.sh                                   # the smoke: one task, two episodes
#   ./launch.sh eval --adapter final                                    # the test split with the trained library
#   ./launch.sh eval --adapter root                                     # the same with the empty library
#   RAX_CONFIG=eval_val.yaml ./launch.sh eval --adapter rax-libero/ckpt-step-20   # the validation split
#   RAX_CONFIG=eval_official.yaml ./launch.sh eval --adapter none       # the paper's LIBERO protocol, RAX as published
#
# Variables: RAX_ROOT (RAX's checkout, libero-pro/native, set up as README.md says), RAX_SIM_GPU (the simulators'
# GPU, an ordinal or UUID: RAX's --sim-gpu), RAX_KEY_FILE (an OpenRouter key file for RAX's Gemini perception tool;
# without it the sessions have none), RAX_OUT (the runs, default runs/ beside this folder), RAX_PORT (the service,
# default 8130), RAX_CONFIG (default run.yaml), RAX_TREE (the adapter tree under $RAX_OUT/trees: the config's name;
# run for eval_*.yaml), HERMIT_PYTHON (default python). The Claude Code sessions run on the
# machine's Claude login (CLAUDE_CODE_OAUTH_TOKEN, docs/guides/claude-subscription.md).
#
# The launcher writes the task rows and splits (rows.py: tasks/, splits/), starts RAX's host service on RAX's host
# Python (service.py: the sessions' frontends, simulators and formal batches; stopped when the run ends) and runs
# hermit, whose judge (judge.py) plays each session's submitted bundle on its row's formal layouts.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
: "${RAX_ROOT:?set RAX_ROOT to RAX's checkout (robot-agent-exploration/rax, branch libero-pro/native)}"
: "${RAX_SIM_GPU:?set RAX_SIM_GPU to the simulators' GPU (an ordinal or UUID)}"
RAX_ROOT="$(cd "$RAX_ROOT" && pwd)"
RAX_PYTHON="$RAX_ROOT/runtime/envs/host/bin/python"
[[ -x "$RAX_PYTHON" ]] || { echo "$RAX_PYTHON: set RAX up first (README.md: setup_host_env.sh, ...)" >&2; exit 1; }
# The RAX commit this example was written against; another one is run, but named.
PINNED=1767412c5300b9358059ae6a39740c3c28d2b8b9
ACTUAL="$(git -C "$RAX_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
[[ "$ACTUAL" == "$PINNED" ]] || echo "note: RAX_ROOT is at $ACTUAL, not the pinned $PINNED" >&2
if [[ -n "${RAX_KEY_FILE:-}" ]]; then
  RAX_KEY_FILE="$(cd "$(dirname "$RAX_KEY_FILE")" && pwd)/$(basename "$RAX_KEY_FILE")"
  [[ -f "$RAX_KEY_FILE" ]] || { echo "RAX_KEY_FILE $RAX_KEY_FILE is no file" >&2; exit 1; }
else
  echo "note: no RAX_KEY_FILE: the sessions have no Gemini perception tool (the paper's sessions had one)" >&2
fi
CONFIG="${RAX_CONFIG:-run.yaml}"
HERMIT="${HERMIT_PYTHON:-python}"
[[ "$HERMIT" != */* || "$HERMIT" == /* ]] || HERMIT="$PWD/$HERMIT"          # a relative path: from here, as given
cd "$HERE"
"$HERMIT" rows.py --out .                         # tasks/ and splits/: the rows every config reads

OUT="${RAX_OUT:-$HERE/../runs/rax}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
case "$(cd "$OUT" && pwd -P)/" in                 # RAX's checkout is shown to the sandboxes in part; the runs never
  "$(cd "$RAX_ROOT" && pwd -P)"/*) echo "RAX_OUT ($OUT) lies inside RAX_ROOT: keep the runs elsewhere" >&2; exit 2 ;;
esac

# RAX's host service: the sessions' frontends and simulators, on the host, on RAX's host Python
PORT="${RAX_PORT:-8130}"
NONCE="$$-$RANDOM-$(date +%s%N)"                  # this launch's service answers /health with it, another run's not
"$RAX_PYTHON" "$HERE/service.py" --port "$PORT" --rax-root "$RAX_ROOT" --tasks "$HERE/tasks" \
  --workspaces "$OUT/actor-logs" --state "$OUT/rax-service" --sim-gpu "$RAX_SIM_GPU" --nonce "$NONCE" \
  ${RAX_KEY_FILE:+--key-file "$RAX_KEY_FILE"} > "$OUT/rax-service.log" 2>&1 &
SERVICE=$!
trap 'kill "$SERVICE" 2>/dev/null || true; wait "$SERVICE" 2>/dev/null || true' EXIT
ours() { curl -sf "http://127.0.0.1:$PORT/health" 2>/dev/null | grep -qF "\"nonce\": \"$NONCE\""; }
for _ in $(seq 1 30); do
  ours && break
  kill -0 "$SERVICE" 2>/dev/null || { echo "the RAX service failed (port taken?): $OUT/rax-service.log" >&2; exit 1; }
  sleep 1
done
ours || { echo "the RAX service did not come up on port $PORT: $OUT/rax-service.log" >&2; exit 1; }
# The sessions reach the service (environment.env); the judge reads the ledger and runs RAX's formal batches
export RAX_ROOT RAX_SERVICE_URL="http://127.0.0.1:$PORT" RAX_STATE="$OUT/rax-service" RAX_KEY_FILE="${RAX_KEY_FILE:-}"

MODE=train
if [[ "${1:-}" == train || "${1:-}" == eval ]]; then MODE="$1"; shift; fi
# The adapter tree: a config's own; eval_*.yaml evaluate run.yaml's (its tags: rax-libero/final, rax-libero/ckpt-*)
TREE="$(basename "$CONFIG" .yaml)"
[[ "$TREE" != eval_* ]] || TREE=run
"$HERMIT" -m hermit.cli "$MODE" --config "$CONFIG" "agent.params.rax_root=$RAX_ROOT" \
  "agent.params.logs=$OUT/actor-logs" "trainer.output_dir=$OUT" "trainer.tree_dir=$OUT/trees/${RAX_TREE:-$TREE}" "$@"
