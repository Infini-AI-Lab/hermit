# LIBERO with RHO

[RHO](https://arxiv.org/abs/2606.16458) (Elmaaroufi et al. 2026; [project](https://rho-robotics.github.io/),
[code: HELIX](https://github.com/KE7/HELIX)) on LIBERO as the paper trains it (§4, A.2.7): a multi-file policy
repository evolved over LIBERO-Object, -Goal and -Spatial by HELIX's reflective evolution, with a Codex mutator, and
tested frozen, one run of the repository per episode with no model in the loop, on LIBERO-Pro's perturbations of the
three suites. The [`rho`](../../../docs/methods/rho.md) Evolver runs HELIX's own code (the `rho` dependency group) one
generation per step; the adapter is the [`rho`](../../../hermit/adapter/templates/rho/) template's `solver/`; the
policy runs on the [cap-harness engine](../../cap_harness/), whose judge scores it.

```bash
python -m pip install -e . --group rho                       # HELIX (helix-evo), pinned
cd examples/libero/rho
export ASPIRE_ROOT=/path/to/ASPIRE FIREWORKS_API_KEY=...      # the setup of ../README.md (providers, services)
ASPIRE_SIM_GPU=0 ASPIRE_CONFIG=smoke.yaml ./launch.sh                     # two tasks, two generations
ASPIRE_SIM_GPU=0 ./launch.sh                                              # lane 1: run.yaml, 31 generations
ASPIRE_SIM_GPU=0 ASPIRE_CONFIG=run_warm.yaml ./launch.sh                  # lane 2: from lane 1's final adapter
ASPIRE_SIM_GPU=0 ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval --adapter final     # LIBERO-Pro: the test split
ASPIRE_SIM_GPU=0 ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval data.test=splits/test_base.txt \
    --adapter rho-libero-warm/final                                               # in distribution: test_base
ASPIRE_SIM_GPU=0 ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval --adapter root      # the seed repository, the same way
```

An override goes before `--adapter`. Each evaluation writes `eval/<adapter>/` in the run's folder (`/` becomes `_`),
and `--adapter final` alone also writes the card's Evaluation row: the in-distribution split goes by the final
adapter's tag (`rho-libero-warm/final`, the same adapter), so that it neither replaces the test split's records in
`eval/final/` nor puts its score on the card as the final adapter's. Evaluate the first lane
(`ASPIRE_CONFIG=run.yaml ... eval`) only after the second has finished: the second lane starts from the first lane's
checkout, card included, which its mutator can read (the card names the first lane's best and seed validation means,
and an evaluation of the first lane adds its test mean), and one launch runs at a time per checkout and `ASPIRE_OUT`
([the benchmark's README](../README.md)): a second launch writes `tasks/` and `splits/` again under the running one.

`launch.sh` (`../utils/launch.sh`, then the engine's) writes the benchmark's tasks, runs `tasks.sh` (RHO's rows and
splits, below), starts the simulator service and runs hermit; `ASPIRE_OUT` holds the runs (`$ASPIRE_OUT/rho-libero/`,
the second lane's `rho-libero-warm/`), which `run_warm.yaml` reads (`start_from: $ASPIRE_OUT/rho-libero/checkout`).

## The data splits

Every instance is one task on one seed: a scene the engine's `--init-mode seeded` samples. The seed sets never meet
(`rows.py` refuses sets that do), and `splits/rho.json` records them.

| Split | File | Rows | Seeds | Run by | For |
|---|---|---|---|---|---|
| train | `splits/train.txt` | `<suite>-t<task>__s<seed>`: the 30 tasks of `libero_object`, `libero_goal`, `libero_spatial`, 43 seeds each, 1,290 instances | 51-93 | the Trainer, two per step: the minibatch HELIX draws (`next_tasks`) | the parent's minibatch scores and the diagnostics the mutator reads |
| val | `splits/val.txt` | the same 30 tasks, 7 seeds each, 210 instances, listed seed by seed | 94-100 | the Evolver only, through `run_agent` | the child's gates (the staged validation on the first 45, which cover all 30 tasks), the frontier's scores, the final selection |
| test | `splits/test.txt` | `test-<task>`: LIBERO-Pro's 60 tasks (`libero_{object,goal,spatial}_{swap,task}`), 50 episodes each, 3,000 | 1-50 | `launch.sh eval --adapter final`, the adapter frozen | the reported number: out of distribution |
| test_base | `splits/test_base.txt` | `test-<task>`: the 30 training tasks, 50 episodes each, 1,500 | 1-50 | `launch.sh eval data.test=splits/test_base.txt --adapter rho-libero-warm/final`, the adapter frozen | in distribution: the training tasks on seeds never trained or validated on |
| reaas | `splits/reaas.jsonl` | `reaas-<task>`: one per training task | 51-93 | the simulator service, for the mutator's workspaces | the mutator's own runs (RHO's REaaS), on the training seeds only; in no split the Trainer reads |

The test seeds are the benchmark's held-out seeds (`../utils/benchmark/prepare.py`), the ones every LIBERO method here
is scored on; the training and validation seeds are disjoint from them and from each other. Seeds, not scenes, are what
the splits keep apart: as [the benchmark's README](../README.md#the-engine-and-the-protocol) notes, a seeded scene is
not guaranteed distinct, and where a task's placement leaves little room two seeds can give the same layout. The test
split's LIBERO-Pro tasks are no training task at all; `test_base`'s are the training tasks. `splits/test_all.txt` is
the test and test_base rows together. The smoke's (`smoke*.yaml`, `ASPIRE_SEEDS=smoke`): `libero_object` tasks 0 and 1
on seeds 51-53 (6 instances) and 54-55 (4), and their two LIBERO-Pro swaps on seeds 1-3. `RHO_TRAIN_SEEDS`,
`RHO_VAL_SEEDS` and `RHO_TEST_SEEDS` replace a preset's seeds.

The paper's LIBERO split is the same shape (30 tasks × 50 states: 43 for training and 7 for validation per task, and
LIBERO-PRO's 6 cells × 500 trials for the test), but on LIBERO's fixed initial states, which fail at the pinned
harness ([the benchmark's README](../README.md#the-engine-and-the-protocol)): a seeded scene is not a fixed state, so
the numbers are not comparable with the paper's. ASPIRE's and the prompt-only template's `run_pro.yaml` score the same
episodes (the 60 test tasks are among their 80, on seeds 1-50, with the same judge), but after training on those tasks
themselves, on their development seeds; RHO trains on the original suites and meets the perturbations only at the test.

## The files

| File | What it is |
|---|---|
| `run.yaml` | The first lane of the paper's run (A.2.7): strict improvement on the paired minibatch, no staged validation, the stratified sampler (two tasks, one instance each), 31 generations; Codex on GLM 5.3 Flash at medium, 150 turns, its simulator workspaces |
| `run_warm.yaml` | The second lane: a new search from the first lane's final adapter (its best validation candidate, and its card), ties admitted (`improvement_or_equal`), the staged validation on the first 45 validation instances, two groups of one instance, 32 generations; nothing else changed |
| `run_luna.yaml` | `run.yaml` with the mutator on GPT-5.6-Luna at medium on the machine's ChatGPT login |
| `smoke.yaml` | Two tasks, two generations, ties admitted, the staged validation on two instances, 40 turns |
| `objective.md`, `background.md` | HELIX's `objective` and `background`: the paper's objective (A.1.4), with task success for its shaped reward and this template's entry point; the repository's contract, the runtime API in the simulator workspaces, closed-loop routines and the integrity rules (no seed or instance special-cased) |
| `task-info/` | RHO's task info (`task_info`): what an instance is and what its record holds. Not the benchmark's, which describes LIBERO-Pro's perturbations, the test split here |
| `tasks.sh` | RHO's rows and splits (`hermit.agent.evolver.methods.rho.rows`), sourced by the engine's launcher after the benchmark's `prepare.py` |
| `launch.sh` | `../utils/launch.sh` with this folder |

A step's `step_NNNN/output/` holds `mutation_prompt.md` (what the mutator was given), `child/` (the repository it
left, accepted or not), the session's `agent-codex.jsonl` and `report.md` (the generation's outcome, the best
validation mean, the child's); `workspace/state/rho.json` holds the pool (each candidate's files, parent and
per-instance validation scores), HELIX's random and sampler state and one record per generation. The mutator's
simulator runs are under `$ASPIRE_OUT/actor-logs/rho-mutator/`.

## Result

None yet: no run of these configs has been made (the simulator, its GPU services and ASPIRE's checkout were not
available where the integration was written). The first evaluation is lane 1 and lane 2 on GLM 5.3 Flash, then the
test split, against the seed repository (`--adapter root`) on the same split.
