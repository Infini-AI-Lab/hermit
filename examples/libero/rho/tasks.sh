# Sourced by the engine's launcher (../../cap_harness/launch.sh) in this folder, after the benchmark's prepare.py:
# RHO's rows (hermit/agent/evolver/methods/rho/rows.py) into tasks/ and splits/ here, which this folder's configs read.
# The data splits, by seed (each seed is a scene of its own: --init-mode seeded) and never meeting:
#   train  LIBERO-Object, -Goal and -Spatial (30 tasks) x seeds 51-93: 1,290 instances, one row each
#   val    the same 30 tasks x seeds 94-100: 210 instances, run only by the Evolver (data.val)
#   test   LIBERO-Pro's swap and task perturbations of the three suites (60 tasks) x seeds 1-50: 3,000 episodes,
#          one row per task (test_base: the 30 training tasks on seeds 1-50, in distribution)
#   reaas  the mutator's simulator rows: the 30 training tasks on their training seeds only
# The smoke's (ASPIRE_SEEDS=smoke, smoke*.yaml): two tasks, seeds 51-53 / 54-55 / 1-3. RHO_TRAIN_SEEDS,
# RHO_VAL_SEEDS and RHO_TEST_SEEDS replace a preset's seeds.
if [[ "$PRESET" == smoke ]]; then
  RHO_SETS=(--tasks libero_object-t00,libero_object-t01 --test-tasks libero_object_swap-t00,libero_object_swap-t01
            --train-seeds "${RHO_TRAIN_SEEDS:-51-53}" --val-seeds "${RHO_VAL_SEEDS:-54-55}"
            --test-seeds "${RHO_TEST_SEEDS:-1-3}")
else
  PRO=libero_object_swap,libero_object_task,libero_goal_swap,libero_goal_task,libero_spatial_swap,libero_spatial_task
  RHO_SETS=(--suites libero_object,libero_goal,libero_spatial --test-suites "$PRO"
            --train-seeds "${RHO_TRAIN_SEEDS:-51-93}" --val-seeds "${RHO_VAL_SEEDS:-94-100}"
            --test-seeds "${RHO_TEST_SEEDS:-1-50}")
fi
"$HERMIT" -m hermit.agent.evolver.methods.rho.rows --benchmark ../utils/benchmark --out . \
  --engine ../../cap_harness/utils/benchmark/tasks.py "${RHO_SETS[@]}"
TASKS="$PWD/tasks"
