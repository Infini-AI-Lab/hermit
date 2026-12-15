# LIBERO-Pro with CaP-Agent0

[CaP-Agent0](https://capgym.github.io/) (CaP-X, Fu et al., [arXiv:2603.22435](https://arxiv.org/abs/2603.22435);
[code](https://github.com/capgym/cap-x)), the paper's training-free coding agent for robot control, on LIBERO-Pro in
the [cap-harness engine](../../cap_harness/): multi-turn code generation with the Visual Differencing Module (VDM),
the parallel ensemble, and the automatically synthesized skill library, which the
[`cap_agent0`](../../../docs/methods/cap_agent0.md) Evolver writes. One task row is one trial: a task and one seed.

Two settings, on the same trials:

| | `paper.yaml`: the paper's pipeline | `continual.yaml`: our continual setting |
|---|---|---|
| Training rollouts | single-turn collection (`splits/collect.txt`) with no VDM, ensemble or library | CaP-Agent0 with the library as it stands (`splits/train.txt`) |
| The library | synthesized once, at the epoch's end, from the collection's successful trials | synthesized again after every step of fifty trials, from every successful trial so far |
| Selection | none: the one library | the best validation mean of every step's library and the starting one (`splits/val.txt`, run only by the Evolver) |
| Test | `eval --adapter final`: CaP-Agent0 with the library, frozen (`splits/test.txt`) | the same |

The library is frozen at test time in both. The paper synthesizes its library once from S3 rollouts (cap-x's compile
takes S3 and S4) on CaP-Bench's Robosuite tasks, pooled across twelve models, and calls the process "inherently
iterative"; the continual setting is that iteration, and is ours. A trial the agent or the judge failed (an outage, a
rerun that ran no episode) is an error row, never pooled and run again in validation; `hermit eval` counts it in
`errors` and as 0 in `mean_score`.

The collection prompt allows one code submission. The cap-harness reference includes high-level helpers
and a generic pose example, so the interface differs from the paper’s S3 and S4. The actor filters out a
measurement from a held-out Long task. If no candidate receives a validation score in continual mode,
the starting library is restored.

## The splits

`rows.py` (run by `tasks.sh` before every launch) writes one row per trial from the benchmark's tasks
(`../utils/benchmark/prepare.py`). The seed sets never meet: a test seed is never run before the test.

| Split | Trials | Suites | Seeds | Run by |
|---|---|---|---|---|
| `collect` | 200 | `libero_object`, `libero_spatial`, `libero_goal`, `libero_10` (unperturbed; 40 tasks) | 51-55 | `paper.yaml`'s training rollouts (the rows carry the single-turn tier) |
| `train` | 200 | the same 40 tasks | 51-55 | `continual.yaml`'s training rollouts |
| `val` | 60 | the six test suites (60 tasks) | 66 | `continual.yaml`'s Evolver |
| `test` | 3,000 | `libero_{object,spatial,goal}_{swap,task}`: Table 2's Pos and Task perturbations of Object, Spatial and Goal (60 tasks) | 1-50 | `eval` |
| `test_sample` | 300 | the same 60 tasks | 1-5 | `eval`, a cheaper look (rows of `test`) |
| `test_long` | 1,000 | `libero_10_swap`, `libero_10_task` (LIBERO-Long-Pro, beyond Table 2) | 1-50 | `eval` |

The `*_smoke` splits are two collection and two training trials (`libero_object` and `libero_spatial` task 0, seed
51), one validation trial (`libero_object_swap` task 0, seed 66) and two test trials (`libero_object_swap` and
`libero_object_task` task 0, seed 1).

The validation trials are the test's 60 tasks on a seed of their own (66): `continual.yaml` selects its library on
the perturbations it is tested on, never on a test trial, and the Evolver sees only their scores, not their
trajectories.

The seeds are `rows.py`'s own (`--train-seeds`, `--val-seeds`, `--test-seeds`, `--sample-seeds`; `tasks.sh` passes
none, so the ones above), and it refuses sets that meet. `ASPIRE_SEEDS` and `ASPIRE_EVAL_SEEDS` change only the
benchmark's own task rows, which these trials do not read.

A seed is a scene LIBERO samples (the engine's `--init-mode seeded`), not one of the fifty saved initial states the
paper's trials use (cap-x maps trial `t` to saved state `t - 1`), so a success rate here is not comparable with
Table 2's; [the engine and the protocol](../README.md#the-engine-and-the-protocol) say why. The judge runs each trial's
final program once more on its seed; the actor's own last run is its `output`, and the two can differ where a
perception or planning service is not deterministic (each turn records `replay_matches`).

## Run

As [ASPIRE's](../README.md#setup): an ASPIRE checkout at the pinned commit with `.venv-libero`, its SAM3, PyRoki,
cuRobo and Contact-GraspNet services up, and `FIREWORKS_API_KEY` for GLM 5.3 Flash. From this folder:

```bash
export ASPIRE_ROOT=/path/to/ASPIRE FIREWORKS_API_KEY=... ASPIRE_SIM_GPU=0
ASPIRE_CONFIG=smoke_paper.yaml ./launch.sh                         # the paper's pipeline, two trials
ASPIRE_CONFIG=smoke_paper.yaml ./launch.sh eval --adapter final    # its two test trials
ASPIRE_CONFIG=smoke_continual.yaml ./launch.sh                     # ours, two trials and one validation trial

ASPIRE_CONFIG=paper.yaml ./launch.sh                               # collect, then synthesize once
ASPIRE_CONFIG=paper.yaml ./launch.sh eval --adapter final          # CaP-Agent0 with the library on the test split
ASPIRE_CONFIG=paper.yaml ./launch.sh eval --adapter root           # the same without a library
ASPIRE_CONFIG=continual.yaml ./launch.sh                           # ours
ASPIRE_CONFIG=continual.yaml ./launch.sh eval --adapter final
ASPIRE_CONFIG=paper.yaml ./launch.sh eval data.test=splits/test_sample.txt --adapter cap-agent0-paper/final   # seeds 1-5 only
```

`ASPIRE_OUT` puts the runs on a large disk (default `../runs`). The two settings' runs are apart
(`trainer.run_name`, and the launcher's tree per config). The smoke configs use three ensemble temperatures, two
regenerations and `min_occurrences: 1`; the code path is the run's.

A trial is a probe episode, one episode per turn (a turn replays the blocks before it) and the judge's episode;
CaP-Agent0's default ensemble sends nine candidate requests and a synthesis per turn, with the VDM's one image
request. A run's `budget` bounds its training and validation; `eval` has none of its own.

## What to read after the smoke

In `$ASPIRE_OUT/actor-logs/<trial>-<stamp>/` (also each step's `trajectories/` in the learning material):

- `prompt.json`: the first request (the task prompt, the engine's API reference and the library's functions, then
  the VDM's description of the initial frame) and the text the decision requests start from;
- `trial.json`: each turn's stdout and stderr, termination reason, `replay_matches` and decision, the VDM's
  descriptions, and every ensemble candidate;
- `programs/turnNN.py`: what each turn ran (the library, then each block in its `try`); `code.py`: the blocks as
  the synthesis reads them;
- `images/`: the initial frame and each turn's last frame (up to twelve a trial; the VDM compares them when it is on).
  The smokes keep them; `paper.yaml` and `continual.yaml` set `agent.params.keep_images: false`, which removes them
  when the trial ends (a test split is thousands of trials); `agent.params.keep_images=true` keeps them.

In the run's step directories: `output/skill_library_raw.txt` (the pooled, filtered functions), `output/prompt.md`
(the curation request), `output/skill_library.attemptN.txt` (each reply) and `output/skill_library.txt` (the one
kept), the step's `extra.record` (what was kept, why the others were left out, each attempt) and the adapter's
`skill_library.py`.
