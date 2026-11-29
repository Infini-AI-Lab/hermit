# RATs

RATs ([Playful Agentic Robot Learning, arXiv:2606.19419](https://arxiv.org/abs/2606.19419),
[project](https://playful-rats.github.io/), [code](https://github.com/Playful-RATs/RATs)) learns robot skills by
play. With no benchmark task given, a task proposer picks a manipulation task of its own in a simulator scene, an
environment creator writes the task's BDDL and checks that it instantiates, and an execution team (planner, policy
writer, verifiers, failure diagnoser) solves it with a Code-as-Policy program over a Franka arm's API, up to six
attempts. A memory team then turns each success into reusable skills in a skill library L (Python functions over the
API, each with a reliability tier: experimental, verified or deprecated), each failure into a failure memory M with
distilled lessons, and every five iterations curates both and proposes helpers. At test time the library is frozen
and RATs' execution team solves the benchmark's tasks with it (RATs Exec). Here RATs' own code does all of that, in
its own Python environment, unchanged: Hermit runs one play iteration per training step, keeps L and RATs' play
state as the adapter, and evaluates the frozen library with RATs Exec on LIBERO-PRO. What differs from the paper:
the memory team's update runs in the rollout's RATs process (where RATs interleaves it with the attempts) and the
Evolver checks and applies what came back; every RATs role calls the run's one model (the paper plays with
Gemini 3.1 Pro); the plug-in evaluation mode (the library inside CaP-Agent0) is not ported.

## Setup

```yaml
template: rats                                 # skills.json (RATs' library L) and RATs' play state under state/
data:                                          # rows.py writes tasks/ and splits/ (launch.sh)
  {tasks: tasks, train: splits/train.txt, test: splits/test.txt, step_size: 1, shuffle: false}
agent:
  name: hermit.agent.evolver.methods.rats.actor:RatsActor   # RATs' run_rats.py on one row, in a sandbox of its own
  concurrency: 1                               # play: one iteration at a time, each from the last one's state
  params:
    rats_root: $RATS_ROOT                      # RATs' checkout with its .venv, at the pinned commit
    model: fireworks/accounts/fireworks/models/glm-5p3-flash   # every RATs role; it must take images
    effort: medium                             # each request's reasoning_effort (RATs' own default)
    gpus: $RATS_GPUS                           # where RATs renders LIBERO; per_gpu rollouts on each
environment: {runner: host}                    # the actor confines RATs itself
evolver: {name: rats}
```

RATs needs Python 3.10, its own submodules (LIBERO-PRO, robosuite, Contact-GraspNet, SAM3) and its vision services,
so it is a checkout beside Hermit, as ASPIRE's is, not a dependency group: the example's `launch.sh` pins its commit
(`1fd2ef5`) and names a different one, and [`examples/libero/rats/README.md`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rats)
sets it up. Hermit calls RATs' own entry point (`scripts/run_rats.py main()`) through
`hermit/agent/evolver/methods/rats/runner.py`, which runs under RATs' Python, imports nothing of Hermit, and changes
RATs at three seams only:

1. **The model.** Every model call goes to an endpoint of the actor's process (`hermit.agent.base.endpoint`, over one
   Direct call each), which sends it to the run's model with the provider's key and counts its tokens and cost: RATs'
   `_get_api_config` names that endpoint, and Bedrock, Vertex and the Gemini proxy are off. RATs' per-role model
   variables (`RATS_LLM_MODEL`, `RATS_POLICY_WRITER_MODEL`, ...) all name the run's model. RATs' generic request
   form (temperature, max_tokens) carries no reasoning effort; the endpoint's model adds `agent.params.effort`
   (default medium, RATs' own `llm_reasoning_effort`, which RATs sends only in its OpenAI form). RATs' verifiers and
   diagnoser attach the attempt's videos, which Gemini takes; for a model that takes none (`agent.params.video:
   false`, the default) the runner drops them from every call with RATs' own `_strip_videos_from_messages`, as RATs
   does when it falls back to a model without video, and the images and text stay.
2. **The init states.** An exec row's trial j runs in the task's init state `first_state + j`: RATs resets each
   iteration's environment with seed = the iteration's number, and its LIBERO environment takes init state
   `(seed - 1) % 50`, so the loop starts after iteration `first_state`.
3. **The loop's memory.** A play iteration is one process. What a continuous RATs run keeps in memory between
   iterations (the curation and skill-proposal counters, the curator's rolling history, the failure memory's
   distillation counter) is restored from `state/loop.json` before the iteration and saved after it; everything else
   RATs carries already lives in its output directory, which its own `--resume` reads.

The sandbox (`hermit.sandbox`, bubblewrap) shows RATs' checkout and venv read-only, writes only the row's RATs output
directory, reaches no network but the model endpoint and RATs' vision services on their loopback ports (SAM3 8114,
Contact-GraspNet 8115, PyRoki 8116, GraspGen 5556, Molmo 8122), and sees one GPU (none with `render: cpu`). It
hides what no row reads: the
checkout's git history, its `outputs/` and logs, the skill libraries the authors learned (`skill_library/*.json`
holding any learned skill, `capx-baseline/skill_libraries/`), and in play every LIBERO-PRO suite's BDDL files and
init states but the original LIBERO suites'.

## The step

```mermaid
flowchart TD
    A["adapter: skills.json (L) + state/ (M, retry bank,<br/>proposer counts, curator history, loop.json, iteration digests)"]
    P["play row: the actor lays the adapter out as RATs' output directory<br/>and runs run_rats.py --explore --resume for one iteration"]
    I["RATs, in the sandbox: PROPOSE_TASK, create + verify the env,<br/>RUN_TASK (up to 6 attempts), UPDATE_MEMORY<br/>(skills, tiers, failures, lessons; every 5: curators, skill proposer)"]
    H["handed back: skills.json + state/ (digests of the iterations)"]
    C{"template check<br/>(the library's records and code, the state's files)"}
    U["the Evolver replaces skills.json and state/"]
    K["the adapter as it was; the step says why"]
    F["final adapter: the library after the last iteration"]
    E["test: RATs Exec per task, the library frozen<br/>(--fixed-task --no-skill-reuse --no-failure-memory)"]
    A --> P --> I --> H --> C
    C -- passes --> U --> A
    C -- fails, or nothing came back --> K --> A
    A -. after the last step .-> F --> E
```

RATs has no validation step and selects no snapshot, so neither does the Evolver; the run tags a snapshot every ten
steps (`trainer.save_freq`) for the validation split to compare after training.

What a play iteration hands back is checked before it becomes the adapter (`.hermit/check.py`): the library is RATs'
JSON list of skill records with valid names, counts and tiers; a primitive's code is comments only (it documents the
API); a learned skill's code parses, defines its own function, and reaches only its arguments, the API and the other
skills (no `env.` or `low_level_env.`, RATs' own forbidden patterns, no private or dunder attribute, no `exec`,
`eval`, `open` or `__import__`, no import of the interpreter, files, processes, the network or the simulator). This
is a screen of what the library hands the next program, not the boundary: RATs runs every program in the actor's
sandbox.

## Data splits

`rows.py` writes every row as a task directory in Harbor's format; the three splits share no row, and LIBERO-PRO's
test suites stay out of training.

| Split | Rows | Mode | What it is | Trials |
|---|---|---|---|---|
| `train` | `play-001` ... `play-050` | play | RATs' 50 play iterations (§4.1), each one step; no benchmark task: RATs proposes its own in LIBERO's scenes, starting from `libero_spatial` task 0 as RATs' play config does | 50 iterations |
| `val` | `val-<suite>-t<NN>`, 40 | exec | the original LIBERO Spatial, Object, Goal and Long suites, 10 tasks each, init states 43-49 | 280 |
| `test` | `test-<suite>-t<NN>`, 60 | exec | LIBERO-PRO's six suites of Table 1 (Object, Goal, Spatial under the position swap and the task perturbation), 10 tasks each, init states 0-9 | 600 |
| `test_full` | `full-<suite>-t<NN>`, 80 | exec | all eight LIBERO-PRO swap and task suites (with LIBERO-Long's), all 50 init states | 4,000 |
| `smoke_*` | one each | play / exec | one play iteration, one validation trial, one test trial | 1 each |

What play and the test share: play never reads a test suite's BDDL files or init states (the sandbox hides them),
and the actor refuses RATs' `--proposer-include-eval-task-context` (its optional task-aware play, which writes the
60 test tasks' descriptions into the proposer's prompt) in a play row. The test suites are perturbations of the
original suites: a `_swap` task is an original task with its objects' positions exchanged, so it shares its
instruction and scene with the original task; a `_task` task changes the instruction and goal. LIBERO-PRO's
Python task map names every suite's tasks, so play's process could import those names; RATs' proposer reads them
only with the refused flag.

What play and validation share: validation is the original LIBERO, the setting the paper's play is grounded in.
RATs' play may rebind to the tasks of its scene's suite (`libero_spatial`'s ten:
`LifelongLoop._init_libero_validated_tasks`) and resets with the iteration's seed, so the `libero_spatial`
validation rows are not unseen by play; their init states 43-49 are distinct from the
test's 0-9. Validation measures the library on the original tasks (retention and in-distribution skill), for the
choice of a snapshot or a setting; it is not a held-out estimate of the test.

## Evaluation

The protocol is train / test: the Evolver learns from the play iterations, and the final library is evaluated frozen
on the test split (`test.yaml`, the paper's Table 1: 60 tasks under 10 initializations, 600 trials). An exec row
is one RATs LIBERO-PRO batch-driver job (`scripts/run_rats_libero_pro_batch.py`): one task, all of its trials in one
RATs process (RATs keeps a task's successful program across its trials), with `--fixed-task --no-skill-reuse
--no-failure-memory` and `RATS_VERIFIER_STRICT_BENCHMARK=1`, so that only LIBERO's native `task_completed` counts.
At the pinned commit `--no-skill-reuse` stops storing extracted skills and the skill proposer, and keeps the
planner's retrieval from the frozen library (`rats/loop/lifelong_loop.py`; the flag's help text in `run_rats.py`
says otherwise, the batch driver's comment agrees with the code). The row's score is the share of its trials that
succeeded; a trial that never ran counts as failed. `--adapter none` is RATs' no-library condition (the reduced
API's primitives, `skill_library/libero_nonpriv_skills.json`: the paper's "No Play"). The two conditions differ in
more than the learned skills: a play library carries play's primitive records (`libero_skills.json`, the full API's
12, three of which the reduced API lacks: `get_object_pose`, `sample_grasp_pose`,
`get_object_3d_points_and_masks_from_language`), the no-library condition the reduced API's own 26, and RATs'
planner reads the primitives from the library file. RATs' own evaluation does the same (its `docs/evaluation.md`
seeds the batch driver with the play snapshot's `skills.json` as it is), so final against none is RATs' comparison
of a play library with none, not of learned skills on equal primitives. RATs' `docs/evaluation.md` runs five trials
a task; `RATS_ROWS_ARGS="--test-states 0-4"` writes that test split.

The test's environment config is RATs' own for LIBERO-PRO: `env_configs/libero/rats_libero_pro_nonpriv.yaml`, the
reduced skill-library API on GraspGen (port 5556), as the batch driver defaults to; play's is
`rats_libero_play.yaml`, the full API on Contact-GraspNet (8115). The two are RATs' own combination: the reduced
API lacks some of play's primitives, so a learned skill calling one fails at test time as it does in RATs.
`examples/libero/rats/env_configs/rats_libero_pro_graspnet.yaml` is the same test config on Contact-GraspNet (the
servers RATs' `docs/evaluation.md` lists for this evaluation), for a machine without GraspGen
(`RATS_GRASP=graspnet`): a deviation, recorded as one.

The success flag comes from RATs' own process, which also runs the generated programs: the trust of RATs' own
evaluation. RATs' program checker refuses `env.` and `low_level_env.` in a program, and the sandbox keeps the
process to its row's directory, but a program could still reach the simulator's state through Python
introspection inside that process; the strict-benchmark flag and RATs' verifiers are what keep a reported success
to LIBERO's own goal check.

## Parameters

```{literalinclude} ../../hermit/agent/evolver/methods/rats/evolver.yaml
:language: yaml
```

The actor's settings (`agent.params`): `rats_root` (RATs' checkout), `python` (default its `.venv/bin/python`),
`model` (a `<backend>/<model>` reference, or a mapping with `base_url`), `effort` (each request's
`reasoning_effort`, default medium; `false` sends none), `video` (default `false`: the videos RATs attaches to its
vision calls are dropped; `true` for a model that takes video), `price` (overrides the backend's),
`rats_model` and `dialect` (what RATs is told its model is, and its request form: `openai` for an OpenAI model,
which RATs names `openai/<id>`, else `chat`), `gpus` and `per_gpu` (default 2), `play_config` and `exec_config` (an
env config of RATs' checkout or of the run's folder), `rats_args` (more `run_rats.py` flags; a play row refuses
those that name its scene or output, or put the test tasks into play), `env` (more variables for RATs' process; a
secret-looking name is refused), `render` (`gpu`, the default: NVIDIA's EGL on the row's GPU, as RATs runs; `cpu`:
Mesa's llvmpipe through EGL and no GPU, for a host whose GPUs run other processes' CUDA work, which on Hopper GPUs
silently invalidates a live EGL context's reads), `render_threads` (llvmpipe's, default 2), `mesa_egl_vendor`
(Mesa's glvnd vendor file), `service_ports`, `robot_descriptions` (the cache of the robot descriptions RATs'
IK loads: the sandbox has no network to fetch them), `scratch` (RATs' output directories: videos, generated BDDL,
attempt artifacts), `timeout_s`, `trial_timeout_s`, `call_timeout_s`, `max_retries`.

## The authors' implementation against this one

| Dimension | RATs (Playful-RATs/RATs) | This port | Why |
|---|---|---|---|
| Play loop | `run_rats.py --explore`, 50 iterations in one process | the same entry point, one iteration per process and per training step, resumed with RATs' `--resume` | the Trainer's step; acceptable |
| What one iteration does | PROPOSE_TASK, environment creation and verification, RUN_TASK (up to six attempts), UPDATE_MEMORY | RATs' own code, unchanged | — |
| When the memory updates | inside the iteration, interleaved with the attempts (a lesson after one attempt reaches the next) | the same, in the rollout's RATs process; the Evolver checks and applies what it hands back | the update cannot leave the iteration without changing RATs; acceptable |
| In-memory loop state | kept in the process: curation and skill-proposal counters, the curator's rolling history, the distillation counter | saved to and restored from `state/loop.json` around each iteration | one process per iteration; acceptable |
| Curation, skill proposal | every five iterations, by the iteration number | the same: the iteration numbers continue across steps | — |
| The update's check | `add_skill`'s validation and semantic dedup, RATs' program checker | the same, plus the template check on what an iteration hands back | a decision: what reaches the adapter is screened |
| Selection | none: the library after the last iteration | the same | — |
| Models | gemini-3.1-pro-preview in play; per-role variables | one model in every role (GLM 5.3 Flash in the examples, which takes images) | the first-evaluation row; a decision |
| Model access | provider keys in RATs' environment, OpenRouter / Vertex / Bedrock routes | the actor's metered endpoint; no key in RATs' process | the framework's metering and isolation |
| Reasoning effort | medium (`llm_reasoning_effort`), sent in RATs' OpenAI form only | medium on every request (`effort`); a request of RATs' own that sets one keeps it | the first-evaluation row; RATs' own default |
| Videos in vision calls | the verifiers and the diagnoser attach the attempt's videos (Gemini takes them) | dropped with RATs' `_strip_videos_from_messages`, images and text kept (`video: true` keeps them) | GLM 5.3 Flash refuses video input (HTTP 400); RATs does the same for its fallback models; a deviation |
| Evaluation | RATs Exec (batch driver) and plug-in into CaP-Agent0 | RATs Exec, one row per batch-driver job | the plug-in mode runs a second code base (`capx-baseline/`); not ported |
| Test trials | 10 per task in the paper (600); 5 in `docs/evaluation.md` | 10 (`test.yaml`); 5 with `--test-states 0-4`; all 50 in `test_full.yaml` | the paper's Table 1 |
| Rendering | MuJoCo through NVIDIA's EGL (`MUJOCO_GL=egl`) | the same by default; `render: cpu` renders through Mesa's EGL (llvmpipe) | a host decision: other processes' CUDA work breaks EGL reads on Hopper GPUs; the same physics, images differ by renderer noise; recorded with the run |
| Vision services | auto-launched from the env config | started once by `serve.sh` from RATs' own server modules, shared by the rows | concurrent rows share them; acceptable |
| Molmo (8122) | a vLLM-served pointing model, set up with the MolmoSpaces runtime; `docs/setup.md`: the LIBERO-PRO workflows do not require it | not started; the LIBERO API's Molmo pointing falls back to SAM3's text prompt | as RATs' LIBERO setup |
| Grasp service at test | GraspGen (NVlabs/GraspGen, which RATs does not install) | GraspGen, set up beside RATs (README); Contact-GraspNet as a recorded deviation | RATs ships no GraspGen setup |
| Isolation | none: RATs runs in its checkout with the network | the actor's sandbox: read-only checkout, no network but the loopback services, one GPU, the authors' libraries and the test suites hidden in play | the framework's rules for a run's code |
| Not ported | MolmoSpaces, the real robot, the plug-in mode | — | scope |

## What it is not

The final library is what RATs' play produced; nothing selects it on held-out data. Validation and test scores are
RATs' own success flags. Play and validation share LIBERO's original scenes (see Data splits), so a validation score
is not a held-out estimate. One model plays every role here, so results are not the paper's numbers; the first
evaluation is on the framework's row (GLM 5.3 Flash). That model sees images but no video, and it thinks before it
answers: RATs caps some replies at 1,600 tokens (the per-step verifier's `max_tokens`), which its thinking can use
up, and RATs then reads an empty reply (its log: `empty content with finish_reason='length'`).

## Example

[`examples/libero/rats/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rats): `train.yaml`
(play), `val.yaml`, `test.yaml`, `test_full.yaml`, the smoke configs, `launch.sh` and `serve.sh`.
