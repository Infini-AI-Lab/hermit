#!/usr/bin/env bash
# RAX's simulators on the CPU (RAX_RENDER=cpu in launch.sh; README.md): writes <dir>/libero-pro-python, a simulator
# Python for RAX's LIBERO_PRO_PYTHON (services/libero_pro/process.py reads it) that renders with Mesa's llvmpipe and
# sees no CUDA device, and prints its path. For a host whose GPUs run other processes' CUDA, which can break NVIDIA's
# EGL under the simulators; RAX's setup scripts (setup_libero_pro_demos.py, libero_pro_doctor.py) take it too.
#
#   cpu_render.sh <dir> <RAX's simulator Python, e.g. $RAX_ROOT/runtime/envs/libero_pro/bin/python>
set -euo pipefail
(( $# == 2 )) || { echo "usage: cpu_render.sh <dir> <RAX's simulator Python>" >&2; exit 2; }
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DIR="$1"
SIM_PYTHON="$2"
MESA=/usr/share/glvnd/egl_vendor.d/50_mesa.json
DEVICE="$(__EGL_VENDOR_LIBRARY_FILENAMES="$MESA" "$SIM_PYTHON" -I "$HERE/egl_device.py")" || {
  echo "no Mesa software EGL device for $SIM_PYTHON (Mesa's EGL: $MESA)" >&2; exit 1; }
mkdir -p "$DIR"
DIR="$(cd "$DIR" && pwd)"
{ echo '#!/bin/bash'
  echo "# RAX's simulators on the CPU (cpu_render.sh): Mesa's software EGL device, no CUDA device"
  printf 'export __EGL_VENDOR_LIBRARY_FILENAMES=%q MUJOCO_EGL_DEVICE_ID=%q\n' "$MESA" "$DEVICE"
  echo 'export CUDA_VISIBLE_DEVICES='
  echo 'export LP_NUM_THREADS="${LP_NUM_THREADS:-2}"'
  printf 'exec nice -n 10 %q "$@"\n' "$SIM_PYTHON"; } > "$DIR/libero-pro-python"
chmod +x "$DIR/libero-pro-python"
echo "$DIR/libero-pro-python"
