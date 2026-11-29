# Sourced by the engine's launcher (../../cap_harness/launch.sh) in this folder, after the benchmark's prepare.py:
# CaP-Agent0's trial rows (rows.py: one row per task and seed, and the splits) in tasks/ and splits/ here, which this
# folder's configs read.
"$HERMIT" rows.py --benchmark ../utils/benchmark --out .
TASKS="$PWD/tasks"
