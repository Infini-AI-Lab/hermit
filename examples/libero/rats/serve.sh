#!/usr/bin/env bash
# RATs' vision services on their fixed loopback ports, each from RATs' own server module, as RATs'
# scripts/start_servers.sh starts them: SAM3 (8114), Contact-GraspNet (8115) and PyRoki (8116) for play and evaluation
# (RATs' policy quality checker probes the three in every row; an evaluation grasps with Contact-GraspNet under
# RATS_GRASP=graspnet), GraspGen (5556) for evaluation. A port already listening is left as it is (another RATs run's
# services serve this one too).
#
# They run outside the RATs actor's sandbox, as the user who starts this script, and RATs' programs inside it reach
# them (README.md, "Trust"). Each starts with a clean environment (the few variables below: no key, token or secret of
# this shell's in it); SAM3 through sam3_guard.py, which decodes PNG only (Pillow would run Ghostscript on an EPS
# image); GraspGen through graspgen_guard.py, which refuses an array of Python objects (msgpack_numpy would unpickle
# it, or build it over the request's bytes) and answers a request of more than one frame as an error (it would stop
# GraspGen's server).
#
#   RATS_ROOT=/path/to/RATs RATS_SERVER_GPU=1 ./serve.sh             # all four
#   RATS_SERVICES="sam3 graspnet pyroki" ./serve.sh                  # some of them
#   ./serve.sh stop                                                  # the ones this script started
#
# Variables: RATS_SERVER_GPU (the GPU their models load on; default 0), RATS_OUT (logs and pids under services/;
# default runs/ here), HF_HOME (where SAM3's checkpoint is: facebook/sam3 on Hugging Face, gated; accept its terms,
# then download it once with your token: no token is in the services' environment), GRASPGEN_ROOT, GRASPGEN_MODELS_DIR
# (NVlabs/GraspGen with its .venv, and its GraspGenModels: by default beside RATS_ROOT; README.md). Besides these and
# the ones each service is started with, a service sees PATH, HOME, USER, LANG, LC_ALL, TMPDIR, XDG_CACHE_HOME,
# HF_HUB_OFFLINE, TORCH_HOME, ROBOT_DESCRIPTIONS_CACHE, CUDA_HOME, LD_LIBRARY_PATH and GRASPGEN_GRIPPER_CONFIG when
# set, and nothing else of this shell's.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUT="${RATS_OUT:-$HERE/runs}"
LOGS="$OUT/services"
mkdir -p "$LOGS"
LOGS="$(cd -- "$LOGS" && pwd)"
up() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

if [[ "${1:-}" == stop ]]; then
  # SIGTERM: GraspGen's launcher passes it on to the GraspGen server it started
  for pid in "$LOGS"/*.pid; do
    [[ -f "$pid" ]] || continue
    kill "$(cat "$pid")" 2>/dev/null && echo "stopped $(basename "$pid" .pid)" || true
    rm -f "$pid"
  done
  exit 0
fi

: "${RATS_ROOT:?set RATS_ROOT to a RATs checkout with its .venv (README.md)}"
RATS_ROOT="$(cd "$RATS_ROOT" && pwd)"
GPU="${RATS_SERVER_GPU:-0}"
GRASPGEN_ROOT="${GRASPGEN_ROOT:-$(dirname "$RATS_ROOT")/GraspGen}"
GRASPGEN_PYTHON="${GRASPGEN_PYTHON:-$GRASPGEN_ROOT/.venv/bin/python}"
declare -A PORT=([sam3]=8114 [graspnet]=8115 [pyroki]=8116 [graspgen]=5556)
declare -A CODE=(
  [sam3]="import runpy; runpy.run_path('$HERE/sam3_guard.py')['serve'](device='cuda', port=8114, host='127.0.0.1')"
  [graspnet]="from rats.serving.launch_contact_graspnet_server import main; main(device='cuda', port=8115, host='127.0.0.1')"
  [pyroki]="from rats.serving.launch_pyroki_server import main; main(robot='panda_description', target_link='panda_hand', port=8116, host='127.0.0.1')"
  [graspgen]="from rats.serving.launch_graspgen_server import main; main(port=5556, host='127.0.0.1', graspgen_root='$GRASPGEN_ROOT', python='$HERE/graspgen-python')"
)
# The services' environment: these of this shell's when set, nothing else (no key, no token)
CLEAN=(env -i)
for name in PATH HOME USER LANG LC_ALL TMPDIR XDG_CACHE_HOME HF_HOME HF_HUB_OFFLINE TORCH_HOME ROBOT_DESCRIPTIONS_CACHE \
            CUDA_HOME LD_LIBRARY_PATH GRASPGEN_MODELS_DIR GRASPGEN_GRIPPER_CONFIG; do
  [[ -z "${!name+x}" ]] || CLEAN+=("$name=${!name}")
done
started=()
for name in ${RATS_SERVICES:-sam3 graspnet pyroki graspgen}; do
  [[ -n "${PORT[$name]:-}" ]] || { echo "unknown service $name (sam3 graspnet pyroki graspgen)" >&2; exit 2; }
  port="${PORT[$name]}"
  if up "$port"; then   # left alone: its environment and GraspGen's guard are what its starter gave it
    echo "[$name] 127.0.0.1:$port already answers; not started here (README.md, Trust)"; continue
  fi
  echo "[$name] starting on 127.0.0.1:$port (GPU $GPU), log $LOGS/$name.log"
  # the subshell becomes the server (exec): its pid is the server's, and it holds none of this script's descriptors
  (cd "$RATS_ROOT" && exec "${CLEAN[@]}" CUDA_VISIBLE_DEVICES="$GPU" PYTHONPATH="$RATS_ROOT" MUJOCO_GL=egl \
     PYOPENGL_PLATFORM=egl TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1 HERMIT_GRASPGEN_PYTHON="$GRASPGEN_PYTHON" \
     "$(command -v nohup)" "$RATS_ROOT/.venv/bin/python" -c "${CODE[$name]}" < /dev/null > "$LOGS/$name.log" 2>&1) &
  echo $! > "$LOGS/$name.pid"
  started+=("$name")
done
for name in ${started[@]+"${started[@]}"}; do
  for _ in $(seq 1 600); do
    up "${PORT[$name]}" && break
    kill -0 "$(cat "$LOGS/$name.pid")" 2>/dev/null || { echo "[$name] exited: $LOGS/$name.log" >&2; exit 1; }
    sleep 1
  done
  up "${PORT[$name]}" && echo "[$name] up on ${PORT[$name]}" || { echo "[$name] not up after 600 s: $LOGS/$name.log" >&2; exit 1; }
done
