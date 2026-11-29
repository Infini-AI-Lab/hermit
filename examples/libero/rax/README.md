# RAX on LIBERO

[RAX](../../../docs/methods/rax.md) ([arXiv:2610.22496](https://arxiv.org/abs/2610.22496),
[code](https://github.com/robot-agent-exploration/rax)) on LIBERO's forty tasks (Spatial, Object, Goal and Long), on
RAX's own LIBERO-PRO backend: the official LIBERO environment, RAX's robot tools and episodes, and RAX's formal
evaluation on LIBERO's stored init states. Each task is one RAX exploration session in code mode: Claude Code explores
fresh layouts of the task (at most 20 episodes, two environments), writes a controller, rehearses and submits it, and
the judge plays the submitted controller alone on held-out init states. Across the sessions, RAX's skill library (the
`rax` template) carries verified, executable skills from one task to the next, merged with RAX's own merge.

| File | What it is |
|---|---|
| `rows.py` | The task rows (`tasks/`, task directories in Harbor's format) and splits (`splits/`), written by `launch.sh` |
| `run.yaml` | Training: the train split, Claude Opus 5.5 at xhigh, the `rax` template and Evolver; `hermit eval` runs the test split |
| `eval_val.yaml` | The validation split as `hermit eval`'s test split, to compare the training run's checkpoints |
| `eval_official.yaml` | The paper's protocol (official init states 0-49), for RAX as published (`--adapter none`) |
| `smoke.yaml` | One task, two episodes, Claude Haiku 5.5, and its evaluation on another row |
| `launch.sh` | Writes the rows, starts the RAX service, runs hermit |
| `service.py` | RAX's trusted side on the host: each session's configuration, workspace and frontend (RAX's code) |
| `judge.py`, `formal.py` | The score: RAX's formal batch of the submitted bundle on the row's formal layouts |
| `task-info/` | What a task and its record are, for the learner |

## Data splits

Every split but the smokes holds the forty tasks; a row is one session. A session explores fresh seeded resets of the
original task (RAX's collection 0: layout *i* is `env.seed(1000 + i)` then `reset()`, never a stored init state) and is
scored on stored init states it never plays.

| Split | Rows | Exploration layouts | Scored on | Used by |
|---|---|---|---|---|
| train | `train-<task>` | 100-119 | official LIBERO, init states 0-42 (collection 1) | `run.yaml`: the training rollouts, the Evolver's material |
| val | `val-<task>` | 200-219 | official LIBERO, init states 43-49 (collection 1) | `eval_val.yaml`: choosing a checkpoint |
| test | `test-<task>` | 0-19 | LIBERO-Pro swap, init states 0-49 (collection 2) | `run.yaml`'s `hermit eval`: the reported result |
| official | `official-<task>` | 0-19 | official LIBERO, init states 0-49 | `eval_official.yaml`: the paper's protocol, no library |
| smoke | `smoke-libero_spatial_0` | 300-301 | official LIBERO, init states 0-1 | `smoke.yaml`: its training |
| smoke_test | `smoke_test-libero_spatial_0` | 302-303 | LIBERO-Pro swap, init states 0-1 | `smoke.yaml`: its evaluation |

Train, val, test and the smokes explore disjoint layouts (`official` explores test's, RAX's own 0-19), training and
validation are scored on disjoint official states, and the test split's swap states (objects exchange their initial
regions) are neither played nor scored by any training or validation session. The learner never sees a score's episodes:
the Evolver reads only the sessions' own library merges. `official` shares its states with train and val, so it is a
reproduction of the paper's table, not a test of a trained library. RAX's optional second stage (up to five adaptation
episodes on swap layouts, collection 6) is not a split here.

## Setup

RAX's checkout at the pinned commit, set up as its own README and `docs/LIBERO_PRO_BACKEND.md` say (an NVIDIA GPU
for the simulators, bubblewrap, git):

```bash
git clone https://github.com/robot-agent-exploration/rax && cd rax
git checkout 1767412c5300b9358059ae6a39740c3c28d2b8b9         # branch libero-pro/native
bash scripts/bootstrap_sources.sh                               # LIBERO-PRO/ at its pinned commit
bash scripts/setup_host_env.sh                                  # runtime/envs/host: the harness's and agent's Python
bash scripts/setup_libero_pro_env.sh                            # runtime/envs/libero_pro: the simulator's
runtime/envs/host/bin/python scripts/setup_libero_pro_data.py
for suite in spatial object goal 10; do for i in $(seq 0 9); do  # three demonstration images per task
  runtime/envs/host/bin/python scripts/setup_libero_pro_demos.py --gpu 0 --task libero_${suite}_$i
done; done
runtime/envs/host/bin/python scripts/libero_pro_doctor.py --gpu 0 --task libero_spatial_0
```

RAX runs each rehearsal and formal episode in a fresh bubblewrap sandbox whose `/tmp` it caps with `bwrap --size`.
RHEL 9's bubblewrap (0.6.3) takes no `--size`, and every episode would fail at its start: `launch.sh` refuses such a
bwrap. `RAX_BWRAP` names a newer one for RAX's processes only (the service, its frontends, the judge's formal
batches); hermit's own sandboxes keep the one on `PATH`:

```bash
conda create -y -p ~/bwrap-env -c conda-forge bubblewrap=0.9.0    # then: export RAX_BWRAP=~/bwrap-env/bin/bwrap
```

On a host whose GPUs also run other processes' CUDA work, NVIDIA's EGL can break under the simulators: `start_episode`
then fails in LIBERO's depth check (`get_real_depth_map`'s range assertion) or hangs. `RAX_RENDER=cpu` renders with
Mesa's llvmpipe instead (Mesa's EGL must be installed): `launch.sh` gives RAX a simulator Python (`LIBERO_PRO_PYTHON`,
which RAX's `services/libero_pro/process.py` reads) that `cpu_render.sh` writes. It selects Mesa's software EGL device
(`egl_device.py` finds it) and no CUDA device, at `nice 10` with two llvmpipe threads. Physics is unchanged; the
images differ from NVIDIA's by renderer noise (on `libero_spatial_0`'s layout 300, 1.3/255 per pixel on average, 0.6%
of the pixels by more than 20, at edges), so a run with it says so beside its results. RAX's setup scripts
render too (the demonstrations are replayed in the simulator): on such a host, run them with the same Python,

```bash
cpu=/path/to/hermit/examples/libero/rax/cpu_render.sh        # in RAX's checkout, before its setup scripts above
export LIBERO_PRO_PYTHON="$("$cpu" ~/rax-cpu "$PWD/runtime/envs/libero_pro/bin/python")"
```

The sessions run on the machine's Claude login ([Claude subscription](../../../docs/guides/claude-subscription.md):
`claude setup-token`, then `CLAUDE_CODE_OAUTH_TOKEN`). RAX's Gemini perception tool (`gemini_generate`, which the
paper's sessions had) needs an OpenRouter key file (`RAX_KEY_FILE`); without one the sessions run without it.

## Run

From this folder:

```bash
export RAX_ROOT=/path/to/rax RAX_SIM_GPU=0 RAX_KEY_FILE=~/.codex/secrets/openrouter_api_key
export RAX_BWRAP=~/bwrap-env/bin/bwrap       # where the system's bwrap takes no --size (above)
export RAX_RENDER=cpu                         # where other processes' CUDA shares the GPUs (above)
RAX_CONFIG=smoke.yaml ./launch.sh                                     # the smoke
./launch.sh                                                           # train: forty sessions, one per step
RAX_CONFIG=eval_val.yaml ./launch.sh eval --adapter rax-libero/ckpt-step-20   # validation, per checkpoint
./launch.sh eval --adapter rax-libero/ckpt-step-20                    # test, the chosen checkpoint
./launch.sh eval --adapter root                                       # test, the empty library
RAX_CONFIG=eval_official.yaml ./launch.sh eval --adapter none         # the paper's protocol
```

Further arguments go to hermit, its overrides (`key=value`) before `eval`'s `--adapter`, since hermit's parser takes
them in one run: `./launch.sh eval "agent.claude.plan_dir=$HOME/plan" --adapter final`.

`--adapter none` runs RAX's sessions as published (no library, no `skill_library_merge`); `--adapter root` gives
every session the empty library, its clone and the merge tool. Runs go to `RAX_OUT` (default `../runs/rax`): the
trainer's records, the sessions' logs (`actor-logs/`: the CLI's stream, the session's notes and code, its library
bundle), the service's ledger and log (`rax-service/`, `rax-service.log`), and each session's run tree, its
exploration's frames and traces (`rax-service/run-trees/<random>`, `run_tree` in its facts: the task sandbox shows the
trees read-only and cannot list them; the service makes their directory unlistable while it runs and listable again
when it stops, so after a service that was killed, `chmod u+r "$RAX_OUT/rax-service/run-trees"` before removing a
run). RAX's own session directories (its state, bundles and formal reports) stay
under `$RAX_ROOT/runtime/auto-research/`, named in the ledger. One launch at a time on a `RAX_OUT`: its service holds
a lock in `rax-service/`, and a service started after one that was killed first ends the sessions that one left
open.

A session runs for hours (the paper reports a median of 0.7 to 1.8 hours of agent time per DexJoCo session, Table
17; LIBERO's sessions have two environments and up to 20 episodes), and each score is a formal batch of 43 (train), 7
(val) or 50 (test) episodes, four at a time. A run has one session at a time (`agent.concurrency: 1`): the library is
sequential, each session starting from the one the last session left.
