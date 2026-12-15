# CaP-Agent0 on LIBERO-Pro

[CaP-Agent0](https://arxiv.org/abs/2603.22435) writes robot programs and uses visual feedback to
revise them. The [CaP-X implementation](https://github.com/capgym/cap-x) also extracts reusable functions
from successful programs. Here those functions form the adapter, `skill_library.py`.

[Setup](#setup) · [Run](#run) · [Data splits](#data-splits) · [Results](#results) · [Method and paper comparison](../../../docs/methods/cap_agent0.md)

## Setup

Follow the [LIBERO setup](../README.md#setup) to prepare the pinned ASPIRE checkout, `.venv-libero`
and the SAM3, PyRoki, cuRobo and Contact-GraspNet services. GLM 5.3 Flash uses a Fireworks key.
Choose a disk with room for the logs via `ASPIRE_OUT` (default `../runs`).

```bash
cd examples/libero/cap_agent0
export ASPIRE_ROOT=/path/to/ASPIRE FIREWORKS_API_KEY=... ASPIRE_SIM_GPU=0
```

## Run

Choose the config for the question you want to answer. The two runs use different training rows.

| Config | How the library is built | How it is selected |
|---|---|---|
| [`paper.yaml`](paper.yaml) | Collect 200 single-turn trials without a library, visual feedback or an ensemble. Synthesize once from successes. | Keep that library. There is no validation split. |
| [`continual.yaml`](continual.yaml) | Run 200 multi-turn trials with the current library. Rebuild it from all successes so far every 50 trials. | Score the starting library and each proposal on 60 trials. Keep the best mean, or the starting library if no scores are available. |

Both freeze the library for testing. The paper pools Robosuite rollouts from 12 models. Here one model
collects on LIBERO. The collection API includes high-level helpers and a generic pose example, and the
actor removes a measurement from a held-out Long task. This differs from the authors' S3 and S4 inputs.
Continual selection is an additional experiment.

Try a smoke run first. It uses three ensemble temperatures, `multiturn_limit: 2` and `min_occurrences: 1`.

```bash
ASPIRE_CONFIG=smoke_paper.yaml ./launch.sh
ASPIRE_CONFIG=smoke_paper.yaml ./launch.sh eval --adapter final
ASPIRE_CONFIG=smoke_continual.yaml ./launch.sh
```

Full runs are expensive. A multi-turn trial includes a probe, a replay per turn and a final judge replay.
The default ensemble requests nine candidates and a synthesis per turn, plus an image request for visual
differencing. The training budget covers validation. **Evaluation has no separate budget limit.**

```bash
# One synthesis, then evaluate with and without the library
ASPIRE_CONFIG=paper.yaml ./launch.sh
ASPIRE_CONFIG=paper.yaml ./launch.sh eval --adapter final
ASPIRE_CONFIG=paper.yaml ./launch.sh eval --adapter root

# Alternatively, update and select the library during training
ASPIRE_CONFIG=continual.yaml ./launch.sh
ASPIRE_CONFIG=continual.yaml ./launch.sh eval --adapter final
```

For a smaller evaluation of the one-pass library, use its tag to keep the sample results separate.

```bash
ASPIRE_CONFIG=paper.yaml ./launch.sh eval data.test=splits/test_sample.txt --adapter cap-agent0-paper/final
```

## Data splits

[`tasks.sh`](tasks.sh) calls `rows.py` before each launch. Each row pairs a task with a seed.

| File under `splits/` | Trials | Tasks | Seeds |
|---|---:|---|---|
| `collect.txt` | 200 | 40 original tasks across Object, Spatial, Goal and Long, single-turn | 51–55 |
| `train.txt` | 200 | Same 40 tasks, multi-turn | 51–55 |
| `val.txt` | 60 | All 60 test tasks, continual selection only | 66 |
| `test.txt` | 3,000 | Object, Spatial and Goal with position or instruction changes | 1–50 |
| `test_sample.txt` | 300 | Subset of `test.txt` | 1–5 |
| `test_long.txt` | 1,000 | Long with both perturbation types, beyond Table 2 | 1–50 |

Continual selection sees scores on the test **tasks** at a different seed. It receives no validation
trajectories. The smoke splits use Object and Spatial task 0 at seed 51, Object swap task 0 at seed 66
for validation, and the two Object task 0 variants at seed 1 for testing.

Each launch regenerates the splits with the defaults in [`rows.py`](rows.py). For a custom split,
pass `--train-seeds`, `--val-seeds`, `--test-seeds` or `--sample-seeds` to the `rows.py` invocation
in `tasks.sh`. Running the generator manually affects only the files until the next launch.
The generator checks for overlap between training, validation and test. `ASPIRE_SEEDS` and
`ASPIRE_EVAL_SEEDS` affect the shared benchmark rows only. The [engine](../README.md#the-engine-and-the-protocol) samples
a seeded scene, whereas Table 2 uses saved initial states.

## Outputs

Start with `$ASPIRE_OUT/actor-logs/<trial>-<stamp>/` or the step's `trajectories/`.

- `prompt.json` contains the first request. `trial.json` records candidates, visual feedback, decisions
  and `replay_matches`. Perception and planning can vary between the actor's run and the judge's replay.
- `programs/turnNN.py` shows what ran. `code.py` holds the blocks used for synthesis. Smoke runs retain
  `images/`. Set `agent.params.keep_images=true` to retain frames in a full run.
- When curation runs, `output/` contains `skill_library_raw.txt`, `prompt.md` and the replies in
  `skill_library.attemptN.txt`. An accepted reply produces `skill_library.txt`. The adapter holds
  the selected `skill_library.py`.
- Collection-only steps and steps without qualifying functions skip curation. Read the step summary
  or the `steps` entries in `workspace/state/cap_agent0.json` for the outcome. Collection-only steps
  omit `extra.record`.

Failed trials stay out of the synthesis pool. Evaluation counts errors in `errors` and as zero in `mean_score`.

## Results

The full interactive comparison with and without the library is pending.
The [600-instance benchmark](https://github.com/Infini-AI-Lab/hermit/pull/149) reports **261/600**
under a USD 60 evaluation cap. That run reused fixed programs and kept four successes from the first
80 collection trials before a prompt correction.
