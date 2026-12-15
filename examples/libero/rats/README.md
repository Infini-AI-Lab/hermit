# RATs on LIBERO

[RATs](../../../docs/methods/rats.md) ([arXiv:2606.19419](https://arxiv.org/abs/2606.19419),
[code](https://github.com/Playful-RATs/RATs)) learns a skill library by play in LIBERO's scenes and is evaluated
with the library frozen on LIBERO-PRO, as the paper's Table 1 does. RATs' own code runs every row, in its own Python
environment, inside a sandbox the actor starts (`hermit/agent/evolver/methods/rats/`). It is a different engine from
the [cap-harness](../../cap_harness/) one the other LIBERO folders use: RATs' API, RATs' LIBERO-PRO checkout and
LIBERO's 50 saved states per task. The runner requests states by index. The upstream reset can then
resample placements, so the same index does not guarantee a matching physical layout.

| File | What it is |
|---|---|
| `train.yaml` | Training: 50 play rows (`splits/train.txt`), one play iteration per step; snapshots every 10 steps |
| `val.yaml` | Validation: a training run's library on the original LIBERO suites (`splits/val.txt`) |
| `test.yaml` | Test: LIBERO-PRO's six suites of Table 1, init states 0-9 (`splits/test.txt`, 600 trials) |
| `test_full.yaml` | The eight LIBERO-PRO swap and task suites in all 50 init states (`splits/test_full.txt`, 4,000 trials) |
| `smoke.yaml`, `smoke_val.yaml` | One play iteration, then one test and one validation trial on its library |
| `env_configs/rats_libero_pro_graspnet.yaml` | RATs' LIBERO-PRO config on Contact-GraspNet instead of GraspGen (`RATS_GRASP=graspnet`): a deviation |
| `rows.py` | The rows and splits below, as task directories (`launch.sh` runs it; `--help` for the sizes) |
| `judge.py` | An exec row's share of successful trials (LIBERO's own check, in RATs' process); a play row's own outcome |
| `launch.sh` | Writes the rows (`rows.py`), checks the services, starts `hermit train` or `hermit eval` |
| `serve.sh` | RATs' vision services on their loopback ports, from RATs' own server modules, with no key in their environment |
| `graspgen_guard.py`, `graspgen-python` | GraspGen's server as `serve.sh` starts it: the requests of its protocol that would run code in it or stop it refused ([Trust](#trust)) |
| `sam3_guard.py` | RATs' SAM3 server as `serve.sh` starts it: PNG images only ([Trust](#trust)) |
| `task-info/` | What play and evaluation are, for the learner |

## Data splits

| Split | Rows | Suites | Init states | Trials | Config |
|---|---|---|---|---|---|
| train | `play-001` ... `play-050` | none given: RATs proposes its own tasks in LIBERO's scenes (from `libero_spatial` task 0) | each iteration's seed | 50 iterations | `train.yaml` |
| val | 39 exec rows | `libero_spatial`, `libero_object`, `libero_goal`, `libero_10` (the original LIBERO), less `libero_spatial` task 0 | 43-49 | 273 | `val.yaml` |
| test | 60 exec rows | `libero_{object,goal,spatial}_{swap,task}` (LIBERO-PRO) | 0-9 | 600 | `test.yaml` |
| test_full | 80 exec rows | the six above, `libero_10_swap`, `libero_10_task` | 0-49 | 4,000 | `test_full.yaml` |

No row is in two splits. Play never reads a test suite's BDDL files or init states, nor LIBERO-PRO's perturbation
specs (the sandbox hides them). A play row whose arguments turn on RATs' `--proposer-include-eval-task-context`,
which would show the test tasks to the proposer, or `--catalog`, which would play `libero_spatial`'s own tasks (the
validation rows), is refused, in any spelling RATs' parser takes. Play starts in its
bootstrap task, `libero_spatial` task 0, and falls back to it when an iteration's scene cannot be created before any
was (as in RATs' own runs), so validation leaves that task out. Validation still shares LIBERO's objects and fixtures
with the scenes play generates (RATs' catalog), so it serves the choice of a snapshot or a setting, not a held-out
estimate; [the method page](../../../docs/methods/rats.md#data-splits) says what each split shares. A play row whose
iteration hands nothing back (RATs crashed, or the state failed the template's check) leaves the state as it was, and
the next row runs that iteration again, so a run with such rows ends short of 50 iterations. `RATS_ROWS_ARGS` changes the sizes (`--play 20`, `--test-states 0-4` for the five trials
of RATs' `docs/evaluation.md`).

## Setup

RATs at the pinned commit, as its `docs/setup.md` ("LIBERO-PRO runtime") sets it up (about 100 GB with the caches;
put them on a large local disk):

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
- **Molmo** (Molmo2-8B, a vLLM-served pointing model on 8122) is not started, and no row reaches its port, as in
  RATs' LIBERO-PRO install (no `molmo` extra) and LIBERO configs. RATs' `scripts/start_servers.sh` does start it: a
  deviation from that script. Without it, each object localization of the LIBERO API asks Molmo three times (3 s)
  before SAM3's text prompt, and the failed requests it prints reach RATs' diagnoser, which may blame a perception
  outage (`docs/methods/rats.md`, the Molmo row).
- **Rendering**: an NVIDIA GPU with EGL. The actor shows RATs one GPU (`RATS_GPUS`, the N of `/dev/nvidia<N>`), at
  most `per_gpu` rows on each. On a host whose GPUs run other processes' CUDA work (on H200s that work silently
  invalidates a live EGL context's reads, and RATs stops on `get_real_depth_map`'s depth assertion),
  `RATS_RENDER=cpu` renders with Mesa's llvmpipe through EGL instead (`agent.params.render: cpu`; Mesa's EGL,
  `/usr/share/glvnd/egl_vendor.d/50_mesa.json`): no GPU, the same physics, slower frames, images that differ by
  renderer noise. Mesa renders a step of RATs' LIBERO env about 11 times slower (0.18 s against 0.016 s on an H200,
  with two llvmpipe threads; eight threads bring it to 0.10 s, at four times the CPU), so the actor scales RATs'
  policy execution timeout by 11 (`agent.params.execution_timeout_scale`; measure your host's ratio and set it) and
  grows the rows' guards by what that can add. The scale bounds a program's whole wall clock, of which its model
  calls, vision services and IK run no slower: a CPU row is somewhat more lenient than RATs' 180 s on a GPU.

## Trust

RATs runs its generated programs in its own process, which the actor confines: no network, read-only checkout, the row's
output directory the only place it writes, no key. The vision services run outside that sandbox, as the user who starts
`serve.sh`, and a row reaches the loopback ports of the ones its RATs config names (its `api_servers`): in play SAM3,
Contact-GraspNet and PyRoki (8114, 8115, 8116), in evaluation SAM3, PyRoki and the grasp service (GraspGen's 5556, or
Contact-GraspNet's 8115 with `RATS_GRASP=graspnet`). Every row also reaches, and needs, 8114, 8115 and 8116, which RATs'
policy quality checker probes (RATs' evaluation runs the three); none reaches Molmo's 8122.

What a program can do there is what their request protocols take, which `serve.sh` limits to what RATs' clients send:
- SAM3 (base64 images): its decoder opens any format Pillow knows, and Pillow runs Ghostscript on an EPS image.
  `serve.sh` starts it through `sam3_guard.py`, which decodes PNG only, of at most 4096 x 4096 pixels (RATs' clients
  send PNG camera images).
- Contact-GraspNet reads NumPy arrays with `np.load`, which refuses pickled ones; PyRoki takes numbers.
- GraspGen (msgpack): its NumPy decoder unpickles an array of kind object, and builds one of an object type over the
  request's bytes, whose elements GraspGen then reads as pointers; its server stops on a request of more than one
  ZMQ frame. `serve.sh` starts it through `graspgen_guard.py`, which refuses every array whose type holds Python
  objects (RATs' client sends arrays of floats) and answers a request in more than one frame as an error.

`serve.sh` starts every service with a clean environment: no key or token of the shell that started it is in a service's
environment (a service still reads what its user can read, which the guards keep requests from reaching). The guards and
the clean environment hold for the services `serve.sh` started: it leaves a port that already answers alone, and
`launch.sh` checks only that each port answers, so stop a service started any other way first. The actor checks that a
row's services (its config's and the checker's) take a connection before it starts RATs and after the row. A row whose
services do not before it is not run; after it, an exec row whose trials all succeeded keeps its result (`services_down`
in its output), and any other row is a failed run, as a trial may have failed for want of the service. Hermit scores a
failed run 0 within `mean_score` and counts it in `errors` (its trials are in the actor log's `result.json`): run such a
row again. The check finds a service that has stopped, not one that listens but hangs or fails its requests.

## Run

From this folder, with the services up (started without the key: `serve.sh` passes them none either way):

```bash
export RATS_ROOT=/path/to/RATs
RATS_SERVER_GPU=1 HF_HOME=/path/to/hf ./serve.sh           # SAM3, Contact-GraspNet, PyRoki, GraspGen
export FIREWORKS_API_KEY=...                               # for launch.sh: it stays in Hermit's process
RATS_SMOKE=1 RATS_GPUS=3 ./launch.sh train                 # the smoke: one play iteration
RATS_SMOKE=1 RATS_GPUS=3 ./launch.sh test --adapter final  # one test trial on its library
RATS_GPUS=1,3 ./launch.sh train                            # 50 play iterations
RATS_GPUS=1,3 ./launch.sh val --adapter rats-libero/ckpt-step-20   # a snapshot on the validation split
RATS_GPUS=1,3 ./launch.sh test --adapter final             # Table 1 on the final library
RATS_GPUS=1,3 ./launch.sh test --adapter none              # the no-library baseline (the paper's No Play)
RATS_RENDER=cpu ./launch.sh test --adapter final           # rendered with Mesa on the CPU: no GPU
./serve.sh stop
```

To check a config's settings by hand, write the rows into this folder (`tasks/` and `splits/`, which git ignores)
and run the check without its probe, which would run the first training row: a whole play iteration (the smoke):

```bash
python rows.py --out .
hermit check --no-probe --config train.yaml agent.params.rats_root=$RATS_ROOT agent.params.gpus=3
```

The runs go to `runs/` here (`RATS_OUT`): the rows (`rows/<key>/`, one folder per `RATS_ROWS_ARGS` and version
of `rows.py`, written once and shared by the runs started with it), the Trainer's records, the actor's logs (`actor-logs/<row>-<stamp>/`:
`result.json`, RATs' `iteration_<n>.json`, `runner.log`, the sandbox's records) and RATs' whole output
directories (`rats/`: videos, generated BDDL, attempt artifacts). Each row calls the model many times (RATs' roles:
proposer, environment creator, planner, policy writer, verifiers, diagnoser, feedback generator, curators); its
tokens and cost are in its record.

## First evaluation

In **Playground** training, RATs proposes its own tasks without test instructions or saved test states.
In evaluation the indices above identify requested states. The pinned simulator can resample object positions
when it resets after loading the state. The two runs below used the same task rows and requested state 0.
Matching physical layouts across runs remain unverified.

2026-11-29 and 30, the [reproduction guide](../../../docs/developer/reproducing-a-method.md)'s first-evaluation row:
GLM 5.3 Flash (`fireworks/accounts/fireworks/models/glm-5p3-flash`) in every RATs role at effort medium (RATs' own is
low), reduced in size with `RATS_ROWS_ARGS="--play 10 --tasks 0-4 --test-states 0-0"`: 10 play iterations
(`train.yaml`, concurrency 1), then one trial of tasks 0-4 of each of Table 1's six suites requesting init state 0 (30
trials, `test.yaml`, concurrency 4) for the final library and for `--adapter none`. RATs at `1fd2ef5` (with its
LIBERO and LIBERO-PRO), rendering on the CPU (`RATS_RENDER=cpu`), no Molmo. Play and `none` ran at this branch's
"scale RATs' execution timeout" (`ddad5a1`), `final` at "correct the docs on Molmo" (`a43afa7`), which the rebase onto
`main`'s `84afde7` made `50f84c2` and `45dcc6e` with no change to this example; both evaluations ran on the same rows
(diffed). The four services ran as `serve.sh` started them at "score test trials on LIBERO's own check" (`ab4c26d`),
before the SAM3 guard and the GraspGen guard's extension, neither of which changes what RATs' own requests get.

| Condition | Success | Errors | Spending | Time |
|---|---|---|---|---|
| `none`: the reduced API's primitives, no learned skill (the paper's No Play) | 0.167 (5 of 30), SE 0.068 | 0 | $3.59, 17.4 M tokens | 10.3 h |
| `final`: the library after 10 play iterations | 0.133 (4 of 30), SE 0.062 | 0 | $3.33, 16.6 M tokens | 7.5 h |

Paired per trial, final − none: −3.3 points, SE 7.6; final better on 2 trials, none on 3, 25 tied (exact sign test
p = 1.0). By suite (none, final): `goal_swap` 1, 1; `goal_task` 0, 1; `object_swap` 0, 1; `object_task` 3, 1;
`spatial_swap` 0, 0; `spatial_task` 1, 0. Training: $1.23, 6.0 M tokens, 15.1 h. These are not the paper's numbers
(another model, 10 of 50 play iterations, 30 of 600 trials), and at 30 trials a difference under about 15 points (two
standard errors) is not told from noise.

- **The final library does not act at test.** Nine of its ten skills call, directly or through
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
