# RAX on LIBERO

[RAX](https://arxiv.org/abs/2610.22496) gives Claude Code up to 20 episodes to explore a task, write
a controller and rehearse it. The [RAX backend](https://github.com/robot-agent-exploration/rax) runs
the submitted controller alone on stored initial states. A shared library lets later sessions reuse
skills from earlier tasks.

[Setup](#setup) · [Run](#run) · [Data splits](#data-splits) · [Results](#results) · [Method and paper comparison](../../../docs/methods/rax.md)

## Setup

Install Git and bubblewrap. Set up a [Claude subscription](../../../docs/guides/claude-subscription.md)
with `claude setup-token` and `CLAUDE_CODE_OAUTH_TOKEN`. For the paper's Gemini perception tool,
point `RAX_KEY_FILE` at an OpenRouter key file. Without the file, sessions run without that tool.

These commands prepare a separate RAX checkout for an NVIDIA GPU. For CPU rendering, see the
[renderer instructions](#cpu-rendering) before preparing the data and demos.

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

RAX caps the sandbox's `/tmp` with `bwrap --size`. If the system bubblewrap lacks that option
(for example, RHEL 9's 0.6.3), the launcher stops before the first episode. A newer binary can be
selected for RAX alone. Hermit continues to use the system binary.

```bash
conda create -y -p ~/bwrap-env -c conda-forge bubblewrap=0.9.0
export RAX_BWRAP=~/bwrap-env/bin/bwrap
```

### CPU rendering

On shared GPUs, NVIDIA EGL can hang during `start_episode` or fail the depth range check. With Mesa
EGL installed, set `RAX_RENDER=cpu` for the launcher. Run the following in the RAX checkout after
creating the simulator environment and before the data, demo and doctor commands above.

```bash
cpu=/path/to/hermit/examples/libero/rax/cpu_render.sh        # in RAX's checkout, before its setup scripts above
export LIBERO_PRO_PYTHON="$("$cpu" ~/rax-cpu "$PWD/runtime/envs/libero_pro/bin/python")"
```

The wrapper selects Mesa's llvmpipe with two threads and `nice 10`. Physics stays the same, but the
rendered pixels differ slightly. On Spatial task 0, layout 300, the mean difference was 1.3/255.
Record the renderer with your results.

## Run

From the Hermit checkout, try the one-task smoke test with Claude Haiku 5.5.

```bash
cd examples/libero/rax
export RAX_ROOT=/path/to/rax RAX_SIM_GPU=0
RAX_CONFIG=smoke.yaml ./launch.sh
RAX_CONFIG=smoke.yaml ./launch.sh eval --adapter final
```

[`run.yaml`](run.yaml) uses Claude Opus 5.5 at xhigh. Training runs 40 sessions in order, one per
step. Each session starts from the library left by the previous session and can take hours.
Each formal batch runs up to four episodes at once.

```bash
./launch.sh

# Repeat validation for each candidate checkpoint. Step 20 is an example.
RAX_CONFIG=eval_val.yaml ./launch.sh eval --adapter rax-libero/ckpt-step-20

# Compare the selected checkpoint, an empty library and no library on the same swap split
./launch.sh eval --adapter rax-libero/ckpt-step-20
./launch.sh eval --adapter root
./launch.sh eval --adapter none

# Run the published protocol separately, with no library or merge tool
RAX_CONFIG=eval_official.yaml ./launch.sh eval --adapter none
```

`--adapter root` gives each session an empty library and the merge tool. `--adapter none` disables
both. Put overrides before `--adapter`, as in `./launch.sh eval "agent.claude.plan_dir=$HOME/plan" --adapter final`.

## Data splits

[`launch.sh`](launch.sh) calls [`rows.py`](rows.py) to generate `tasks/` and `splits/`. Each full
split covers Spatial, Object, Goal and Long, ten tasks per suite. A row is one session with two
environments. Layout `i` uses `env.seed(1000 + i)` followed by `reset()` on the original task.
The judge loads saved states separately for scoring.

| Split | Rows | Exploration layouts | Scored on | Used by |
|---|---|---|---|---|
| train | `train-<task>` | 100-119 | official LIBERO, init states 0-42 (collection 1) | `run.yaml`: the training rollouts, the Evolver's material |
| val | `val-<task>` | 200-219 | official LIBERO, init states 43-49 (collection 1) | `eval_val.yaml`: choosing a checkpoint |
| test | `test-<task>` | 0-19 | LIBERO-Pro swap, init states 0-49 (collection 2) | `run.yaml`'s `hermit eval`: the reported result |
| official | `official-<task>` | 0-19 | official LIBERO, init states 0-49 | `eval_official.yaml`: the paper's protocol, no library |
| smoke | `smoke-libero_spatial_0` | 300-301 | official LIBERO, init states 0-1 | `smoke.yaml`: its training |
| smoke_test | `smoke_test-libero_spatial_0` | 302-303 | LIBERO-Pro swap, init states 0-1 | `smoke.yaml`: its evaluation |

Training and validation share tasks but use disjoint official states. Only test uses the full
position-swap set. Training records include scores and feedback. The merge ignores those fields
and uses only the session's library changes. The official split overlaps training and validation
states, so use it with `--adapter none`. The optional second
stage of up to five adaptation episodes on swap layouts is outside this protocol.

## Outputs

Use one launch at a time per `RAX_OUT` (default `../runs/rax`). The service holds a lock and closes
sessions left open by an interrupted launch on its next start.

- `actor-logs/` contains the CLI stream, notes, code and library bundle.
- `rax-service/` and `rax-service.log` hold the ledger and service log. Look up `run_tree` in the
  session facts for frames and traces under `rax-service/run-trees/`. The task sees its own tree
  read-only. The parent directory becomes listable when the service stops. After a forced shutdown,
  use `chmod u+r "$RAX_OUT/rax-service/run-trees"` before cleanup if needed.
- `$RAX_ROOT/runtime/auto-research/` holds the session state, bundles and formal reports named in the ledger.

## Results

A CPU-rendered smoke run at `d8ff7fe` with Opus 5.5 at xhigh solved **2/2** official states and
**2/2** swap states on Spatial task 0. The second session reused the skill. The full comparison
between a learned library and an empty library is pending.

The [600-instance benchmark](https://github.com/Infini-AI-Lab/hermit/pull/149) reports **526/600**
with perception and **418/600** without it. Both runs used `--adapter none` and measure per-task
exploration without cross-task skill transfer.
