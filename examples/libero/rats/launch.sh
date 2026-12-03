#!/usr/bin/env bash
# RATs on LIBERO (Playful-RATs/RATs, arXiv:2606.19419) through Hermit: train (play), validation and test, each with
# its own config and split. Run it on the host that serves RATs' vision services (./serve.sh). From this folder:
#
#   RATS_ROOT=/path/to/RATs RATS_GPUS=1,3 ./launch.sh train          # train.yaml: 50 play iterations
#   ./launch.sh val --adapter final                                   # val.yaml: the validation split
#   ./launch.sh val --adapter rats-libero/ckpt-step-20                # a snapshot (train.yaml's save_freq)
#   ./launch.sh test --adapter final                                  # test.yaml: LIBERO-PRO, Table 1 (600 trials)
#   ./launch.sh test --adapter none                                   # no library: RATs' noseed condition
#   ./launch.sh test_full --adapter final                             # test_full.yaml: 8 suites x 50 init states
#   RATS_SMOKE=1 ./launch.sh train | test | val                       # smoke.yaml, smoke_val.yaml
#
# Variables: RATS_ROOT (RATs' checkout with its .venv, README.md), RATS_GPUS (the GPUs RATs renders LIBERO on),
# RATS_RENDER (gpu, the default: NVIDIA's EGL on those GPUs; cpu: Mesa's llvmpipe through EGL, no GPU, for a host
# whose GPUs run other processes' CUDA work, with RATs' execution timeout scaled to its slower steps, README.md),
# RATS_GRASP (graspgen, the default: RATs' LIBERO-PRO config; graspnet: env_configs/rats_libero_pro_graspnet.yaml),
# RATS_OUT (the runs, default runs/ here: the rows, the Trainer's records, the actor's logs and RATs' output
# directories), RATS_ROWS_ARGS (rows.py's options: --play, --tasks, --val-states, --test-states, --full-states),
# HERMIT_PYTHON (default python), FIREWORKS_API_KEY (the configs' model; it stays in Hermit's process). Any further
# argument goes to hermit: --adapter for an evaluation, or a config override (key=value).
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
: "${RATS_ROOT:?set RATS_ROOT to a RATs checkout with its .venv (README.md)}"
RATS_ROOT="$(cd "$RATS_ROOT" && pwd)"
[[ -x "$RATS_ROOT/.venv/bin/python" && -f "$RATS_ROOT/scripts/run_rats.py" ]] \
  || { echo "$RATS_ROOT: not a RATs checkout with its .venv (README.md)" >&2; exit 1; }
# The RATs commit this example was written against; another one is run, but named.
PINNED=1fd2ef56857cfde6d5d815fc49a9fe9b0a531beb
ACTUAL="$(git -C "$RATS_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
[[ "$ACTUAL" == "$PINNED" ]] || echo "note: RATS_ROOT is at $ACTUAL, not the pinned $PINNED" >&2
HERMIT="${HERMIT_PYTHON:-python}"
[[ "$HERMIT" != */* || "$HERMIT" == /* ]] || HERMIT="$PWD/$HERMIT"

MODE="${1:-train}"
[[ $# -eq 0 ]] || shift
case "$MODE" in
  train|val|test|test_full) ;;
  *) echo "usage: ./launch.sh train|val|test|test_full [--adapter A] [key=value ...]" >&2; exit 2 ;;
esac
if [[ -n "${RATS_SMOKE:-}" ]]; then
  case "$MODE" in
    train|test) CONFIG=smoke.yaml ;;
    val) CONFIG=smoke_val.yaml ;;
    *) echo "the smoke has train, test and val" >&2; exit 2 ;;
  esac
else
  CONFIG="$MODE.yaml"
fi
! grep -q "model: fireworks/" "$CONFIG" || : "${FIREWORKS_API_KEY:?set FIREWORKS_API_KEY}"
EXTRA=()
case "${RATS_RENDER:-gpu}" in
  gpu) : "${RATS_GPUS:?set RATS_GPUS to the GPUs RATs renders LIBERO on, e.g. 1,3 (or RATS_RENDER=cpu)}"
       EXTRA+=("agent.params.gpus=$RATS_GPUS") ;;
  cpu) EXTRA+=("agent.params.render=cpu") ;;
  *) echo "RATS_RENDER is gpu or cpu" >&2; exit 2 ;;
esac
case "${RATS_GRASP:-graspgen}" in
  graspgen) GRASP=5556 ;;
  graspnet) GRASP=8115; EXTRA+=("agent.params.exec_config=env_configs/rats_libero_pro_graspnet.yaml") ;;
  *) echo "RATS_GRASP is graspgen or graspnet" >&2; exit 2 ;;
esac

# RATs' services on their loopback ports (serve.sh): SAM3, Contact-GraspNet and PyRoki always (RATs' policy quality
# checker probes the three in every row), and evaluation's grasp service
up() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
NEED=(8114 8115 8116)
if [[ "$MODE" != train && "$GRASP" != 8115 ]]; then NEED+=("$GRASP"); fi
for port in "${NEED[@]}"; do
  up "$port" || { echo "RATs' service on 127.0.0.1:$port is not up (./serve.sh)" >&2; exit 1; }
done

OUT="${RATS_OUT:-$HERE/runs}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
case "$(cd "$OUT" && pwd -P)/" in                 # the sandbox shows RATs' checkout: the runs stay out of it
  "$(cd "$RATS_ROOT" && pwd -P)"/*) echo "RATS_OUT ($OUT) lies inside RATS_ROOT: keep the runs elsewhere" >&2; exit 2 ;;
esac

# The rows and splits the configs read (rows.py here), one folder per RATS_ROWS_ARGS (e.g. "--play 20
# --test-states 0-4") and version of rows.py, written once and then only read: runs started side by side (training,
# a baseline's evaluation) share it, and none rewrites another's
KEY="$( (cat "$HERE/rows.py"; printf '%s' "${RATS_ROWS_ARGS:-}") | sha1sum | cut -c1-12)"
ROWS="$OUT/rows/$KEY"
if [[ ! -f "$ROWS/done" ]]; then
  TMP="$OUT/rows/.tmp-$$"
  rm -rf -- "$TMP"
  # shellcheck disable=SC2086
  "$HERMIT" "$HERE/rows.py" --out "$TMP" ${RATS_ROWS_ARGS:-}
  printf '%s\n' "${RATS_ROWS_ARGS:-}" > "$TMP/done"
  mv -T -- "$TMP" "$ROWS" 2>/dev/null || rm -rf -- "$TMP"     # another launch wrote the same rows first
fi
split() { sed -n "s/^  $1: *splits\/\([^ #]*\).*/\1/p" "$CONFIG" | head -1; }
RUN="$(sed -n 's/^  run_name: *\([^ #]*\).*/\1/p' "$CONFIG" | head -1)"
# One tree per training run: the evaluations' --adapter final and ckpt tags name its adapters
if [[ "$MODE" == train ]]; then CMD=train; DIR="$OUT"; else CMD=eval; DIR="$OUT/$MODE"; fi
exec "$HERMIT" -m hermit.cli "$CMD" --config "$CONFIG" "data.tasks=$ROWS/tasks" \
  "data.train=$ROWS/splits/$(split train)" "data.test=$ROWS/splits/$(split test)" "agent.params.rats_root=$RATS_ROOT" \
  "agent.params.logs=$DIR/actor-logs" "agent.params.scratch=$DIR/rats" \
  "trainer.output_dir=$DIR" "trainer.tree_dir=$OUT/trees/$RUN" ${EXTRA[@]+"${EXTRA[@]}"} "$@"
