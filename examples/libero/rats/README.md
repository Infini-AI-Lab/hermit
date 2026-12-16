# RATs on LIBERO

[RATs](https://arxiv.org/abs/2606.19419) learns skills through play. Its executor then solves assigned
LIBERO-Pro tasks with a frozen library. The [upstream code](https://github.com/Playful-RATs/RATs)
runs inside the actor's sandbox using its own Python environment, simulator and robot API.

[Setup](#setup) · [Run](#run) · [Data splits](#data-splits) · [Results](#results) · [Method and paper comparison](../../../docs/methods/rats.md)

> [!NOTE]
> **Playground** — RATs proposes its own practice tasks. The proposer receives no test instructions or
> saved test states. During evaluation the upstream simulator can resample placements after loading a
> requested state. Matching state indices alone cannot establish identical layouts.

## Setup

Prepare a separate RATs checkout following its `docs/setup.md`. Allow about 100 GB for the
LIBERO-PRO runtime and caches on a local disk.

```bash
git clone https://github.com/Playful-RATs/RATs && cd RATs
git checkout 1fd2ef56857cfde6d5d815fc49a9fe9b0a531beb
git submodule update --init --depth 1 rats/third_party/LIBERO-PRO rats/third_party/libero_dependencies/robosuite \
  rats/third_party/robosuite rats/third_party/contact_graspnet_pytorch rats/third_party/curobo rats/third_party/sam3
uv venv .venv --python 3.10 && source .venv/bin/activate
uv sync --frozen --active --extra libero --extra contactgraspnet
```

- **SAM3's checkpoint** (`facebook/sam3` on Hugging Face, gated): accept its terms, then download it once with your
  token into the `HF_HOME` that `serve.sh` is started with
  (`python -c "from huggingface_hub import snapshot_download; snapshot_download('facebook/sam3')"`).
- **The robot descriptions** RATs' IK loads (`robot_descriptions` clones them on first use; the sandbox has no
  network): fetch them once into RATs' checkout, where the actor shows them read-only:
  `ROBOT_DESCRIPTIONS_CACHE=$PWD/.cache/robot_descriptions .venv/bin/python -c "from robot_descriptions.loaders.yourdfpy import load_robot_description as l; l('panda_description')"`
  (`agent.params.robot_descriptions` names another place).
- **GraspGen**, the grasp service of RATs' LIBERO-PRO config (port 5556), which RATs does not install. Its launcher
  (`rats/serving/launch_graspgen_server.py`) looks for `NVlabs/GraspGen` with its `.venv` beside RATs and the
  `GraspGenModels` checkpoints beside that. GraspGen pins `torch==2.1.0` (CUDA 12.1) and builds `pointnet2_ops`, so the
  build needs a CUDA 12.1 toolkit (`conda create -p cuda121 -c nvidia/label/cuda-12.1.1 cuda-toolkit`; set
  `TORCH_CUDA_ARCH_LIST` to the GPUs' architecture, e.g. `9.0` for H100 / H200):

  ```bash
  git clone https://github.com/NVlabs/GraspGen ../GraspGen && cd ../GraspGen   # tested at 2dd8852
  uv venv --python 3.10 .venv && source .venv/bin/activate && uv pip install -e .
  CUDA_HOME=/path/to/cuda121 PATH=/path/to/cuda121/bin:$PATH TORCH_CUDA_ARCH_LIST=9.0 \
    uv pip install --no-build-isolation ./pointnet2_ops
  uv pip install pyzmq msgpack msgpack-numpy
  python -c "from huggingface_hub import snapshot_download as d; d('adithyamurali/GraspGenModels', local_dir='../GraspGenModels', allow_patterns=['checkpoints/graspgen_franka_panda*'])"
  ```

  Without GraspGen, `RATS_GRASP=graspnet` evaluates on Contact-GraspNet (8115), a deviation from RATs' config.
### Perception and rendering

The LIBERO-PRO setup omits Molmo2-8B. The upstream `scripts/start_servers.sh` also starts Molmo,
but this launcher leaves port 8122 inaccessible. Each localization spends about three seconds
retrying Molmo before falling back to a SAM3 text prompt. The diagnoser can interpret these log
messages as a perception outage. See the [first evaluation](#first-evaluation).

For GPU rendering, select NVIDIA EGL devices with `RATS_GPUS`. Each row sees one GPU, with up to
`per_gpu` rows per device. If other CUDA jobs interfere with EGL reads, set `RATS_RENDER=cpu`
for Mesa llvmpipe (`/usr/share/glvnd/egl_vendor.d/50_mesa.json`). This changes rendering only.
The vision services still need a GPU.

On an H200 host, one step took 0.016 s on GPU and 0.18 s with two llvmpipe threads. The actor
therefore scales the 180 s policy timeout by 11 for CPU rendering and extends the row timeouts.
Tune `agent.params.execution_timeout_scale` for your host. The multiplier also covers time spent
waiting for model calls, vision and IK, so the effective deadline is more generous on CPU.

## Trust

Generated programs share the RATs process. The sandbox gives each row a read-only checkout, a
writable output directory and access to selected local services. The API key stays in Hermit.
The services run as the user who starts [`serve.sh`](serve.sh), outside the sandbox.

- All rows need SAM3 (8114), Contact-GraspNet (8115) and PyRoki (8116) for the quality checker.
  Evaluation normally adds GraspGen (5556). `RATS_GRASP=graspnet` changes the grasp service to
  Contact-GraspNet, which differs from the upstream evaluation.
- `serve.sh` starts the services with a clean environment. Its SAM3 guard accepts only PNG images
  up to 4096 × 4096. Its GraspGen guard rejects object arrays and multipart requests.
  Contact-GraspNet rejects pickled arrays and PyRoki takes numeric inputs.
- Stop any services started another way first. `serve.sh` leaves occupied ports alone and cannot
  apply its guards to an existing server. The actor checks connectivity before and after each row.
  A listening service can still hang or return an error.
- If a service is unreachable before a row, the row cannot start. After a row, a fully successful
  execution keeps its result with `services_down` recorded. Other affected rows fail. Hermit counts
  failures as zero in `mean_score` and records them in `errors`. Inspect `result.json` before retrying.

## Run

Return to the Hermit checkout and reactivate its Python 3.12+ environment. The launcher uses
that Python for Hermit and the separate Python 3.10 environment for RATs. Adjust the GPU ids
for your host. If GraspGen is unavailable, export both variables below before starting services.
This selects Contact-GraspNet for evaluation and skips the GraspGen server.

```bash
export RATS_GRASP=graspnet
export RATS_SERVICES="sam3 graspnet pyroki"
```

Start the services, then try one play iteration and one test trial.

```bash
cd examples/libero/rats
export RATS_ROOT=/path/to/RATs
RATS_SERVER_GPU=1 HF_HOME=/path/to/hf ./serve.sh
export FIREWORKS_API_KEY=...
RATS_SMOKE=1 RATS_GPUS=3 ./launch.sh train
RATS_SMOKE=1 RATS_GPUS=3 ./launch.sh test --adapter final
```

For the full comparison, save a snapshot every ten steps and evaluate the frozen library against
the executor without learned skills.

```bash
RATS_GPUS=1,3 ./launch.sh train
RATS_GPUS=1,3 ./launch.sh val --adapter rats-libero/ckpt-step-20
RATS_GPUS=1,3 ./launch.sh test --adapter final
RATS_GPUS=1,3 ./launch.sh test --adapter none
./serve.sh stop
```

To inspect a config without spending a play iteration on the probe, generate the rows locally
and pass `--no-probe`.

```bash
python rows.py --out .
hermit check --no-probe --config train.yaml agent.params.rats_root=$RATS_ROOT agent.params.gpus=3
```

## Data splits

| Split | Rows | Suites | Requested states | Trials | Config |
|---|---|---|---|---|---|
| train | `play-001` ... `play-050` | Self-proposed tasks in LIBERO scenes | each iteration's seed | 50 iterations | `train.yaml` |
| val | 39 exec rows | `libero_spatial`, `libero_object`, `libero_goal`, `libero_10` (the original LIBERO), less `libero_spatial` task 0 | 43-49 | 273 | `val.yaml` |
| test | 60 exec rows | `libero_{object,goal,spatial}_{swap,task}` (LIBERO-PRO) | 0-9 | 600 | `test.yaml` |
| test_full | 80 exec rows | the six above, `libero_10_swap`, `libero_10_task` | 0-49 | 4,000 | `test_full.yaml` |

Play starts from `libero_spatial` task 0 and can fall back to it if scene creation fails. Validation
excludes this task but shares objects and fixtures with play. Use it to choose a snapshot. The sandbox
hides test BDDL files, initial states and perturbation specs. The actor rejects play rows that enable
`--proposer-include-eval-task-context` or `--catalog`. See [split details](../../../docs/methods/rats.md#data-splits).

An unsuccessful task can still teach a skill or a lesson and advances the iteration. If the run fails
or returns invalid state, the adapter stays unchanged and the next row retries the iteration.
A 50-row run can therefore finish fewer than 50 iterations. Set `RATS_ROWS_ARGS` to change the sizes, for example
`--play 20 --test-states 0-4`. [`rows.py`](rows.py) lists the available options.

## Outputs

`RATS_OUT` defaults to `runs/` in this directory. `rows/<key>/` caches each version of the rows and
arguments. Open `actor-logs/<row>-<stamp>/` for `result.json`, `iteration_<n>.json`, `runner.log` and
sandbox records. The `rats/` output holds videos, generated BDDL and attempt artifacts. Each row's
record includes tokens and cost across the RATs roles.

## Results

The [600-instance benchmark](https://github.com/Infini-AI-Lab/hermit/pull/149) reports **142/600**
after 44 completed Playground rounds. That evaluation capped spending at USD 60, reused fixed programs
and loaded saved states **after** reset. The smaller experiment below used the upstream reset order.

### First evaluation

On November 29–30, 2026, we ran ten play iterations and compared the resulting library with
`--adapter none`. Both conditions used the same 30 rows, tasks 0–4 from each of six suites,
requesting state 0. The simulator could resample placements on reset. The physical layouts
were not verified across runs. The play library starts with 12 primitive records. The `none`
condition supplies 26 from the reduced API. The comparison changes both the primitive records
and the learned skills.

- `RATS_ROWS_ARGS="--play 10 --tasks 0-4 --test-states 0-0"`, one play row or four test rows at a time.
- GLM 5.3 Flash at medium effort in every role, RATs `1fd2ef5`, `RATS_RENDER=cpu` and no Molmo.
- Play and `none` ran at `ddad5a1`, `final` at `a43afa7` (rebased to `50f84c2` and `45dcc6e`).
  The services ran at `ab4c26d`, before the later guard changes.

| Condition | Success | Standard error | Errors | Spending | Tokens | Time |
|---|---:|---:|---:|---:|---:|---:|
| `none` | 5/30 (16.7%) | 6.8 pp | 0 | $3.59 | 17.4 M | 10.3 h |
| `final` | 4/30 (13.3%) | 6.2 pp | 0 | $3.33 | 16.6 M | 7.5 h |

Play cost $1.23 and used 6.0 M tokens over 15.1 h. The difference by requested row was −3.3 percentage
points (SE 7.6). The library won on two rows, lost on three and tied on 25 (exact sign test p = 1.0).
These 30 trials provide little evidence about the effect of the library.

<details>
<summary>Suite counts and failure analysis</summary>

| Suite | `none` | `final` |
|---|---:|---:|
| `goal_swap` | 1 | 1 |
| `goal_task` | 0 | 1 |
| `object_swap` | 0 | 1 |
| `object_task` | 3 | 1 |
| `spatial_swap` | 0 | 0 |
| `spatial_task` | 1 | 0 |

- **Most skills depended on missing primitives.** Nine of its ten skills call, directly or through
  `localize_with_health_gate`, a primitive of play's full API that the test's reduced API lacks (`get_object_pose`,
  `sample_grasp_pose`, `get_object_3d_points_and_masks_from_language`): RATs' own pairing of its play and LIBERO-PRO
  configs ([the method page](../../../docs/methods/rats.md#evaluation)). RATs' planner chose learned skills in 25 of
  the 30 final rows. In 16, a program raised a `NameError` on `get_object_pose` (in
  `place_held_object_and_verify_seated` or `grasp_bar_handle_and_pull`); `grasp_lift_and_verify` and
  `localize_with_health_gate` catch the error and return a failure without moving the arm. One of the four successes
  calls a learned skill (`grasp_lift_and_verify`), and its program grasped through its own fallback, the reduced API's
  `plan_grasp`.
- **More programs were rejected.** RATs' quality checker rejected 34 programs in the final rows, and every attempt of
  3 rows: 29 for a release gated on a post-grasp check, 25 of which call the library's `verify_object_on_surface`
  (23 also `grasp_lift_and_verify`). In the `none` rows it rejected 14 (3 for that gate), and no row lost every attempt.
- **Play.** 1 of 10 iterations succeeded (iteration 9, the milk carton on the plate). The checker rejected all six
  attempts of iterations 1, 5 and 10 (a release gated on a VLM check, `while True`). The library holds ten
  experimental skills: nine written by RATs' skill proposer from failures, and `verify_object_on_surface`, extracted
  from iteration 9's success.
- **Molmo's absence shaped the library.** Without Molmo, each localization of the LIBERO API prints Molmo's failed
  requests before SAM3's text prompt, and RATs' diagnoser read them as a perception outage in 22 of 28 play diagnoses
  (11 of 129 in the final rows, 18 of 150 in `none`'s). The skill proposer wrote `localize_with_health_gate` for that
  outage, and `perception_guarded`, which probes Molmo's port before the call it wraps and returns `None` when the port
  is closed: without Molmo, every call it wraps fails. SAM3, Contact-GraspNet and PyRoki answered every request;
  GraspGen failed 12 (10 in `none`'s rows, 2 in final's), in its own outlier removal and inference on point clouds of
  too few points, and kept serving.
- **No row was cut.** No program reached RATs' execution timeout (1,980 s on the CPU; the longest self-check or
  execution took 1,407 s), and no row reached the actor's guard (12 h per play row and 4 h per test trial at
  `ddad5a1`, 14 h at `a43afa7`; the longest play row took 3.4 h, the longest test row 3.1 h).

</details>
