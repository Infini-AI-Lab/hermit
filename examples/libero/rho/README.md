# RHO on LIBERO

[RHO](https://arxiv.org/abs/2606.16458) uses [HELIX](https://github.com/KE7/HELIX) to improve a Python
policy across 30 LIBERO tasks. Each generation edits the files in [`solver/`](../../../hermit/adapter/templates/rho/).
At test time the frozen policy runs once per episode, with no model calls.

[Setup](#setup) · [Run](#run) · [Data splits](#data-splits) · [Results](#results) · [Method and paper comparison](../../../docs/methods/rho.md)

## Setup

Follow the [LIBERO setup](../README.md#setup) for the ASPIRE checkout, GPU services and provider key.
Start in the repository root. Install the pinned HELIX package with the `rho` dependency group.

## Run

Run the smoke test first. For the full experiment, finish both training runs before evaluating either one.
The second run reads the first run's checkout, including its card. An early evaluation would put a test
score on that card.

```bash
python -m pip install -e . --group rho
cd examples/libero/rho
export ASPIRE_ROOT=/path/to/ASPIRE FIREWORKS_API_KEY=... ASPIRE_SIM_GPU=0

# Smoke test
ASPIRE_CONFIG=smoke.yaml ./launch.sh

# Train, then start a fresh search from the first run's best policy
ASPIRE_CONFIG=run.yaml ./launch.sh
ASPIRE_CONFIG=run_warm.yaml ./launch.sh

# Evaluate the selected policy on LIBERO-Pro, then on the original tasks
ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval --adapter final
ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval data.test=splits/test_base.txt \
    --adapter rho-libero-warm/final

# Evaluate the starting policy on LIBERO-Pro
ASPIRE_CONFIG=run_warm.yaml ./launch.sh eval --adapter root
```

| Config | Generations | Acceptance and validation |
|---|---:|---|
| [`smoke.yaml`](smoke.yaml) | 2 | Allow ties. Check two validation instances first. Request 40 turns in the prompt. |
| [`run.yaml`](run.yaml) | 31 | Require a strict improvement on two training instances from different tasks. Validate in one pass. |
| [`run_warm.yaml`](run_warm.yaml) | 32 | Allow ties. Check the first 45 validation instances, covering all 30 tasks, before the rest. |

Both full runs use Codex with GLM 5.3 Flash at medium effort. The prompt requests a 150-turn
budget. Codex does not enforce a hard turn limit.

[`run_luna.yaml`](run_luna.yaml) is an alternative first run using GPT-5.6-Luna and a ChatGPT login.
It writes to `rho-libero-luna/`. To follow it with the warm search, use a separate output directory
for this pair of runs and point `start_from` at the Luna checkout.

```bash
export ASPIRE_OUT=/path/to/luna-runs
ASPIRE_CONFIG=run_luna.yaml ./launch.sh
ASPIRE_CONFIG=run_warm.yaml ./launch.sh "start_from=$ASPIRE_OUT/rho-libero-luna/checkout"
```

Run one launch at a time per checkout and `ASPIRE_OUT`. Each launch regenerates `tasks/` and `splits/`.
By default the warm run reads `$ASPIRE_OUT/rho-libero/checkout` and writes to `$ASPIRE_OUT/rho-libero-warm/`.
Put overrides before `--adapter`. The tag `rho-libero-warm/final` selects the same policy as `final`
and writes separate records under `eval/rho-libero-warm_final/`. This keeps `eval/final/` and the
card's evaluation row reserved for LIBERO-Pro.

## Data splits

Each scene uses `--init-mode seeded`. Training and validation cover Object, Goal and Spatial.
LIBERO-Pro changes object positions or task instructions in those suites.

| File under `splits/` | Tasks | Seeds | Episodes | Purpose |
|---|---:|---|---:|---|
| `train.txt` | 30 | 51–93 | 1,290 | HELIX draws two instances per step for feedback and acceptance. |
| `val.txt` | 30 | 94–100 | 210 | Score candidates and select the final policy. |
| `test.txt` | 60 | 1–50 | 3,000 | Test transfer to LIBERO-Pro. |
| `test_base.txt` | 30 | 1–50 | 1,500 | Test the original tasks on held-out seeds. |

`test_all.txt` combines the two test files. The simulator service uses `reaas.jsonl` to let the
mutator try programs on the 30 training tasks and training seeds only. [`tasks.sh`](tasks.sh) writes
these files and records the seed sets in `splits/rho.json`. Use `RHO_TRAIN_SEEDS`, `RHO_VAL_SEEDS`
and `RHO_TEST_SEEDS` to override them. Overlapping seed sets are rejected.

The smoke preset (`ASPIRE_SEEDS=smoke`) uses Object tasks 0 and 1 on seeds 51–53 for training,
54–55 for validation and their two position swaps on seeds 1–3 for testing.

## Outputs

In `step_NNNN/output/`, compare `mutation_prompt.md` and `child/` to see what changed.
`agent-codex.jsonl` records the session and `report.md` gives the decision and validation scores.
`workspace/state/rho.json` stores the candidate pool, ancestry, scores and sampler state.
Simulator runs live under `$ASPIRE_OUT/actor-logs/rho-mutator/`.

## Results

The two-run comparison against `--adapter root` on all 3,000 LIBERO-Pro episodes is pending.
The paper uses saved initial states. Here different seeds can produce the same layout, so the
[scene protocol](../README.md#the-engine-and-the-protocol) limits direct comparisons.

The [600-instance benchmark](https://github.com/Infini-AI-Lab/hermit/pull/149) reports **500/600**
for a separate RHO run with a different mutator setup and saved initial states.
