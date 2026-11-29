# RATs on LIBERO

[RATs](../../../docs/methods/rats.md) ([arXiv:2606.19419](https://arxiv.org/abs/2606.19419),
[code](https://github.com/Playful-RATs/RATs)) learns a skill library by play in LIBERO's scenes and is evaluated
with the library frozen on LIBERO-PRO, as the paper's Table 1 does. RATs' own code runs every row, in its own Python
environment, inside a sandbox the actor starts (`hermit/agent/evolver/methods/rats/`). It is a different engine from
the [cap-harness](../../cap_harness/) one the other LIBERO folders use: RATs' API, RATs' LIBERO-PRO checkout and
LIBERO's 50 fixed init states per task (its own protocol), so its numbers compare with results reported on those
states, not with the cap-harness seeds.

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
