# CaP-Agent0

CaP-Agent0 (CaP-X, Fu et al., [arXiv:2603.22435](https://arxiv.org/abs/2603.22435), §4.1;
[project](https://capgym.github.io/), [code](https://github.com/capgym/cap-x)) is a training-free coding agent for
robot control. It writes a program against low-level perception and control primitives, runs it, and over several
turns reads the program's output and a vision–language model's description of how the scene changed (the Visual
Differencing Module, VDM), regenerating the code until it answers FINISH. A parallel ensemble of requests at several
temperatures, merged by a synthesis request, writes every program. The one thing CaP-Agent0 learns is its skill
library: helper functions that recur in successful programs, curated by a model and offered to later programs as part
of the API. Here the acting harness is cap-x's, ported onto the
[cap-harness engine](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/cap_harness) (ASPIRE's robot
harness), and the library is the adapter. The paper synthesizes it once; the `continual` setting, which the paper does
not run, synthesizes it again after every step.

CaP-Bench, CaP-Gym and CaP-RL, the paper's benchmark, environment suite and RL training, are not part of this port.

## Setup

Choose a complete run config in `examples/libero/cap_agent0/`. The training rows select the acting
mode and `evolver.params.setting` controls when the library is built. Changing that setting alone
would leave the wrong training rows in place.

| Config | `data.train` | `data.val` | `evolver.params.setting` |
|---|---|---|---|
| `paper.yaml` | `splits/collect.txt` | Omitted | `paper` |
| `continual.yaml` | `splits/train.txt` | `splits/val.txt` | `continual` |

The following excerpt shows the continual run.

```yaml
template: cap-agent0@1.0                      # the skill library: skill_library.py
data:                                         # one row per trial (rows.py): a task and one seed
  tasks: tasks
  view: ../../cap_harness/utils/agent/fields.py:task_row
  train: splits/train.txt
  val: splits/val.txt
  test: splits/test.txt
  step_size: 50
agent:
  name: hermit.agent.evolver.methods.cap_agent0.actor:CapAgent0Actor
  params:
    engine: ../../cap_harness/utils/agent/sim.py   # the engine the programs run on
    aspire_root: $ASPIRE_ROOT
    model: fireworks/accounts/fireworks/models/glm-5p3-flash
    multi_turn: true                               # cap-x's multi-turn loop
    vdm: true                                      # the Visual Differencing Module
    ensemble: single                               # nine temperatures and a synthesis request
judge: {path: judge.py}                       # the engine's judge: the final program once more on the row's seed
evolver:
  name: cap_agent0
  base: direct                                # the curation: one call of the run's model
  model: {ref: fireworks/accounts/fireworks/models/glm-5p3-flash, effort: medium}
  params:
    setting: continual
    engine: ../../cap_harness/utils/agent/sim.py
    aspire_root: $ASPIRE_ROOT
environment: {runner: host}                   # the actor starts the GPU simulator; every program runs in its sandbox
sandbox: {enabled: true, enforce: required}
```

The template is the library as cap-x's API module carries it: one Python file, `skill_library.py`, of top-level
functions with docstrings. The acting agent receives it through the template's context tool (`library`): the
functions' signatures and docstrings in cap-x's API documentation format (`ApiBase.combined_doc`), which follow the
engine's API reference in the prompt, as cap-x lists its synthesized functions among the API's
(`FrankaLiberoApiReducedSkillLibrary`); and their code, which runs before every program. The template has no
`ADAPTER.md`: the prompt is cap-x's. The engine prepends the library to every program, so the template's check refuses
what would stop them all: anything at the top level but functions (a docstring and `import math` first), a function the
engine's validator would refuse (only `import math`; no classes, `with`, `global`, `nonlocal`, `del`, `async`, or names
starting with `_`), code the engine's compile would refuse (`break` outside a loop, a repeated keyword argument; as
Python 3.10, the oldest ASPIRE runs on, so far as Hermit's parser tells newer grammar: not a 3.12 f-string that reuses
its quote or holds a backslash, nor `a[*b]`, which the Evolver leaves to the engine's own validator), a decorator or a
default that is not a literal (they run when the library is defined), a name the function neither binds nor finds in the
engine or the library, a name the engine owns, a missing docstring, privileged access, and a file past 60,000 bytes. No
existing template fits: `prompt-only` and `ace` are text the agent reads, `aspire`'s library is Markdown entries, and
none runs its content as code before the agent's own.

## One trial

The acting agent, `CapAgent0Actor`, is one trial of cap-x's `_run_single_trial` (capx/envs/trial.py) on one row (a
LIBERO-Pro task and a seed). It runs on the host (`environment.runner: host`): the engine needs the GPU, and runs each
program confined (its `sim.py` `confine`). Every model call is one `Direct` call.

```{mermaid}
flowchart TD
    P[probe program on the seed: the task's language, the reset frame] --> D{vdm}
    D -->|yes| V0[VDM: describe the initial frame]
    D -->|no| G
    V0 --> G[initial program: one request, or the ensemble and its synthesis]
    G --> X[turn k: the library and blocks 0..k replayed from the reset, each block in its own try]
    X --> T{episode over, or single-turn}
    T -->|yes| E[final program: the last turn's]
    T -->|no| V[VDM: how the turn's last frame differs from the one before]
    V --> Q[decision request: executed code, the block's stdout and stderr, the VDM's text]
    Q -->|REGENERATE, under the limit| X
    Q -->|FINISH, or the limit| E
    E --> J[judge on the host: the final program once more on the seed]
```

1. **The initial frame.** A probe program reads the task's language (`get_task_context()`, the instruction cap-x
   formats into `{libero_environment_goal}`) and opens the gripper once, so that the engine records the frame before
   the first motion, which is the reset scene.
2. **The prompt.** cap-x's system message and LIBERO task prompt (env_configs/libero/franka_libero_cap_agent0.yaml),
   then `APIs:` with the engine's API reference (its generated-program part) and the library's functions. With the
   VDM, its description of the initial frame is appended to the first request.
   Only multi-turn trials promise a follow-up observation. The actor drops ASPIRE's gripper measurement
   from a held-out Long task before it builds either prompt. The reference retains a generic pose example
   and high-level helpers such as `move_to_pose`. This changes the information available relative to S3 and S4.
3. **The initial program.** One request, or the parallel ensemble (`query_single_model_ensemble`,
   `query_model_ensemble`): the candidates in parallel, failed ones left out, a synthesis request at temperature 0.2.
   The code is the reply's fenced block (`_extract_code`).
4. **The turns.** The engine runs one program per episode, so turn k replays: the library and blocks 0..k from the reset
   on the trial's seed (`--init-mode seeded`: a seed is one scene). Each block runs inside a `try` of its own, so that
   an exception ends that block only, as each cap-x turn is one `exec` of its block in the episode's namespace. Markers
   split the run's stdout into each block's. A block the engine's validator refuses, or that does not compile (a
   `return` outside a function), is left out and the refusal is its stderr. After each turn the model reads cap-x's
   multi-turn prompt (the executed code, the newest block's stdout and stderr), the VDM's description of the difference
   between the newest two frames, and cap-x's decision instructions (`_build_multi_turn_decision_prompt`), and answers
   REGENERATE with new code or FINISH (`_parse_multi_turn_decision`). With `multiturn_limit: 10` the actor
   executes the first block and up to ten more. A final nonterminal turn can generate another block that
   never runs. The loop stops when the task succeeds, the environment ends or the step limit is reached.
5. **The score.** The final program (the library and the executed blocks) is the one the engine's judge runs once
   more on the row's seed. The model never sees that score. A rerun that ran no episode (an infrastructure end: no
   termination reason, `harness_error`, `user_interrupt`), or a refusal of the program the trial itself ran, is the
   judge's failure and the row a judge error (`judge_error`), not a 0: the engine's judge counts `task_success` alone
   (examples/libero/cap_agent0/judge.py). The program runs inside cap-harness's own process, so the engine's caveat
   holds: one that escaped ASPIRE's validator could write its own run's outcome, and its sandbox keeps it from
   anything else ([the engine](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/cap_harness)). The actor's
   own last run is its `output`; each turn records whether its replay reached the previous turn's last frame unchanged
   (`replay_matches`; null when there was no frame to compare), which a perception or planning service that is not
   deterministic can break.

## The step

The Evolver is cap-x's library compile (scripts/skill_library_compilation/) at each synthesis.

```{mermaid}
flowchart TD
    R[the step's trial records: code and judge score] --> C[pool: each successful trial's code, by experiment]
    C --> S{paper: the epoch's last step? continual: every step}
    S -->|no| K0[library unchanged]
    S -->|yes| F[functions.txt per experiment: compile_successful_functions]
    F --> A[pooled by name, filtered: parse_functions_file, filter_functions, min_occurrences]
    A -->|none recurs| K0
    A --> M[run's model: SKILL_LIBRARY_PROMPT with the list, then the engine's rules]
    M --> L[the reply's python functions, each kept if the template's check takes it with the others]
    L --> W[skill_library.py, check_spec]
    W -->|continual| V[run_agent on the validation trials]
    V --> B[finalize: the best validation mean, the starting library included]
    W -->|paper| Z[finalize: the library]
```

1. The step's records go into the pool in the Training State (`state/cap_agent0.json`): each trial the judge scored at
   `success_score` or above, its code (`_annotate_code_blocks`, every generated block) under its experiment (the acting
   model on one task, as cap-x's outputs/<model>/<experiment>/).
2. A synthesis writes each experiment's `functions.txt` (`compile_successful_functions`: the top-level `def`s the
   regular expression finds in the successful trials' code), reads them back and pools them by name
   (`parse_functions_file`, `collect_all_functions`'s loop), and filters them (`filter_functions`: at least
   `min_occurrences` definitions, three lines, no task-specific name). The upstream counter includes duplicate
   definitions in one trial. If no function passes the filter, the library stays unchanged.
3. The run's model gets `SKILL_LIBRARY_PROMPT` with the list (`format_functions_for_prompt`, most frequent first), and
   after it the engine's rules (`prompts.ENGINE_RULES`, ours), with `max_tokens` 20,480 (cap-x sends none). Every
   top-level function of the reply's Python blocks (` ```python `, ` ```py ` or bare), the first of each name, as
   written (its decorators, which the check refuses, and its type hints, which it does not: the engine compiles a
   program with `from __future__ import annotations` and never evaluates one), is kept if the template's check accepts
   it together with the others (a function that calls one left out goes too), in the reply's order, as long as the
   library stays within 60,000 bytes (past them the last function goes, and the rest are checked again), and, with
   `params.engine` named (the configs name the engine's `sim.py`, and `aspire_root`), as long as the engine's own
   validator takes it, on the benchmark venv's Python (it is asked about each function when it refuses the library, and
   those it refuses go): ASPIRE runs on Python 3.10 to 3.12, and the template's check, on Hermit's, cannot tell all that
   3.10 refuses. A curation is tried once more when its call fails, its reply was cut off (`finish_reason` `length`, or
   a last block left open) or none of its functions is kept; a second failure fails the step and the library stays as it
   was. The released code stops at the curated text (the paper calls the pipeline automated, and the API module of nine
   functions is not made by the code); this step is ours.
4. `skill_library.py` is written whole and checked with `check_spec`; a library that fails it is not kept.
5. `continual`: the library is scored on the validation trials (`run_agent`; the starting library once, at the first
   step), and `finalize` keeps the best validation mean (a tie: the later library). `paper`: the synthesis runs once,
   at the epoch's last step, and `finalize` keeps it.

## The two settings

| | `paper` (the paper's pipeline) | `continual` (ours) |
|---|---|---|
| Training rollouts | single-turn collection with the cap-harness API and no library. Each collection row sets `multi_turn: false`, `vdm: false`, `ensemble: none` itself | CaP-Agent0 with the library as it stands |
| Syntheses | one, at the epoch's last step, over every collected success | one after every step, over every success so far |
| Selection | none | the best validation mean among the starting library and every step's |
| Test | `eval --adapter final`: CaP-Agent0 with the library, frozen | the same |

If all validation attempts fail in continual mode, finalization restores the starting library and reports
that selection had no scores. A synthesized library needs a validation score to win.

Both are train / test splits: the library is learned on the training trials and evaluated frozen on test trials whose
seeds no training or validation trial uses ([the splits](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/cap_agent0#data-splits)).
What the learner sees is the successful trials' code, as cap-x's compile reads it; whether a trial succeeded is the
judge's score on its own seed, the label cap-x's `task_completed` is.

## Parameters

```{literalinclude} ../../hermit/agent/evolver/methods/cap_agent0/evolver.yaml
:language: yaml
```

The actor's settings (`agent.params`): `engine` (the engine's `sim.py`), `aspire_root` (an ASPIRE checkout with the
benchmark's venv), `sim_env` (default the launcher's `ASPIRE_SIM_ENV`), `model`, `effort`, `temperature` (1.0),
`max_tokens` (20,480: cap-x's defaults), `multi_turn`, `multiturn_limit` (10), `vdm`, `vdm_model` and `vdm_effort`
(default the acting model's), `ensemble` (`none`, `single`: `ensemble_temperatures`, default 0.1 to 0.9; `multi`:
`ensemble_models`, a list of `{model, temperatures}`, and `synthesis_model`), `synthesis_temperature` (0.2),
`decision_prompt` (`upstream` or `initial`, below), `max_steps` (8,000), `run_timeout_s`, `unserved_retries`,
`stdout_chars`, `keep_runs`, `keep_images` (default true: a trial's initial frame and each turn's last, which the VDM
compares when it is on, stay in its log; false removes them when the trial ends, as `paper.yaml` and `continual.yaml`
set it), `scratch` and `logs`. A row's own `multi_turn`, `vdm` and `ensemble` win
over them.

## The authors' implementation against this one

The robot code of cap-x cannot be imported: its trial loop's modules import torch, SAM 3, Ray, Open3D and JAX at
package import, `capx/utils/launch_utils.py` sets the process-wide multiprocessing start method when imported, its
client retries a failed request without end, and the library compile is a script outside the installed package. The
pure functions the port calls are copied verbatim, pinned to acac62f
([upstream/](https://github.com/Infini-AI-Lab/hermit/tree/main/hermit/agent/evolver/methods/cap_agent0/upstream),
MIT): `_extract_code`, `_build_multi_turn_decision_prompt`, `_parse_multi_turn_decision`,
`collapse_text_image_inputs`, `_annotate_code_blocks`, the compile's regular expressions,
`compile_successful_functions`, `parse_functions_file`, `filter_functions`, `format_functions_for_prompt`,
`SKILL_LIBRARY_PROMPT`. The prompt texts are verbatim in `prompts.py`, each with its source; the tests compare them,
and the copies, with a cap-x checkout.

| Dimension | CaP-Agent0 (the paper; capgym/cap-x at acac62f) | This port | Why |
|---|---|---|---|
| Robot environment | CaP-Gym's LIBERO-PRO (`FrankaLiberoEnv`), cap-x's API classes and servers | the cap-harness engine with LIBERO-Pro (ASPIRE's harness at fa00f0e): its API, its SAM3, Contact-GraspNet, PyRoki and cuRobo services, each program in a bubblewrap sandbox | forced by the task: the existing robot environment |
| The API | `FrankaLiberoApiReducedSkillLibrary`: the reduced low-level API and the nine synthesized functions (numpy) | the engine's API reference (its generated-program tools, LIBERO's extension, the constructors) and the learned library, in cap-x's `combined_doc` format | forced by the environment; the nine functions use numpy |
| Program rules | any Python, numpy imported explicitly | the engine's validator: only `import math`, no classes, `with`, `global`, `nonlocal`, `del`, `async` or `_` names; the task prompt's last line says so instead of cap-x's numpy line | forced; the one adapted line of the acting prompt |
| Initial state | trial t is LIBERO's saved initial state t − 1 | seed s is a scene LIBERO samples (`--init-mode seeded`) | forced: the engine's saved mode fails at its pinned commit (NVlabs/ASPIRE#31) |
| Turns | one persistent episode and namespace, one `exec` per block | a replay of the library and blocks 0..k from the reset per turn, each block in its own `try`; a refused block left out, its refusal as stderr | forced: the engine runs one program per episode |
| stdout and stderr | the block's stdout and traceback | the block's stdout (its last `stdout_chars`) and its exception as a traceback's last line names it | the engine gives a program no traceback |
| The loop's end | "terminated episode" in stderr | a turn whose episode ended: the task done, terminated, truncated, the step limit | the engine reports it as the run's termination reason |
| The VDM's frames | `env.render()` after the reset and after each turn | the engine's keyframes of `agentview`: the probe's first frame, each turn's last one (a motion that raised, or that the step limit cut, recorded only its `before-` frame: the VDM then sees the scene from before it) | the engine records keyframes around motion calls |
| Decision requests | built from the environment's own prompt: `{libero_environment_goal}` unformatted, no initial description | the same (`decision_prompt: upstream`); `initial` starts them from the first request instead | upstream's behaviour kept; the option is ours |
| The goal | formatted into the whole first text | into the task prompt alone | the engine's API reference holds braces |
| Ensemble | the paper's +3M: Gemini-3-Pro, GPT-5.2, Claude Opus × three temperatures; the code's `ENSEMBLE_CONFIGS`: gpt-5.4 × 0.1, 0.5, 0.9, synthesis gpt-5.4; single-model: nine temperatures | `single` (nine temperatures of the acting model, which also synthesizes) by default; `multi` with `ensemble_models`; candidates in their configured order, not their completion order | a decision: one model on the first evaluation's row |
| VDM model | Gemini-3-Pro (paper), gemini-3.1-pro-preview (code) | `vdm_model`, default the acting model | the first evaluation's row |
| Acting model | the paper's models; temperature 1.0, 20,480 tokens, effort medium (cap-x's defaults) | GLM 5.3 Flash with cap-x's defaults | the first evaluation's row |
| Reasoning effort | `reasoning_effort` sent to GPT models only (medium by default); other models get none | `effort` (medium) sent to the run's model, GLM 5.3 Flash included, on every call (code, VDM, ensemble, curation) | one setting for every call of the first evaluation's row |
| Failed requests | retried without end | the client's retries, then `unserved_retries` with pauses, then the trial fails: an error row, which `hermit eval` counts in `errors` and as 0 in `mean_score` | an outage must not stall a run |
| Score | the trial's own `task_completed` | the engine's judge: the final program once more on the seed; a rerun that ran no episode, or that refused the program the trial ran, is a judge error, not a 0; the actor's own success is `output` | the existing environment's judge |
| Synthesis input | the paper: successful S3 rollouts (the low-level API with usage examples) of 12 models on 7 Robosuite tasks; the code (`is_reduced_api_experiment`) and its shipped LIBERO library: the S3 and S4 experiments (`_reduced_api`, `_reduced_api_exampleless`) | the successful trials of one acting model on LIBERO's four suites: single-turn collection with the filtered engine reference (`paper`), or CaP-Agent0 (`continual`) | the engine provides high-level helpers and a generic pose example |
| Extraction | each trial's summary.txt (its code and its log) | each trial's annotated code alone | a log's text is not code |
| Curation | `SKILL_LIBRARY_PROMPT` to Gemini-3.1-Pro (no `max_tokens`); the released code stops at the curated text | the prompt verbatim with the engine's rules after it, to the run's model with `max_tokens` 20,480; the reply's functions, as written and checked, become the library; a reply cut off or with none kept is tried once more | the step from the text to a module is not in the code; the rules are the engine's; an endpoint's default may cut the reply short |
| When learning happens | one synthesis pass ("inherently iterative") | `paper`: once, at the epoch's end; `continual`: after every step of fifty trials | `continual` is the setting the request adds |
| The update | a new library | the library rewritten whole; the template's check per function and `check_spec` on the result | — |
| Selection | none | `paper`: none; `continual`: the best validation mean (sixty trials) of the starting and every step's library | ours |
| Not ported | — | CaP-Bench, CaP-Gym, CaP-RL; video differencing, the wrist camera and images in the decision request (off in the CaP-Agent0 config); `evolve_skill_library` (capx/skills/: functions recorded from successful trials, which nothing at acac62f reads back into a prompt); the web UI | the request's scope; off in the authors' configuration |

## The first evaluation

Pending: the configs are written and the smoke is the next step. The row, on the trials above:

| Setting | Value |
|---|---|
| Acting model | GLM 5.3 Flash (`fireworks/accounts/fireworks/models/glm-5p3-flash`), effort medium; also the VDM and the ensemble's synthesis |
| Learning model | GLM 5.3 Flash, effort medium |
| Harness | `CapAgent0Actor` on the cap-harness engine (ASPIRE fa00f0e), LIBERO-Pro, `--init-mode seeded`, 8,000 steps |
| Starting adapter | the empty library |
| Data | `collect` or `train` 200 trials, `val` 60, `test` 3,000 (`test_sample` 300) |
| Evaluation | the test split, one pass; the judge's success rate: `mean_score` with `errors` beside it (rows the agent or the judge failed, which `mean_score` counts as 0), and the rate over the scored rows |
| Baselines | `--adapter root` (CaP-Agent0 without a library), the single-turn tier (`agent.params.multi_turn=false agent.params.vdm=false agent.params.ensemble=none`) |

## What it is not

The scores are not Table 2's: the trials are seeded scenes, not LIBERO's saved states, the model is not the paper's,
and the library is learned on LIBERO's own suites, where the paper's came from CaP-Bench's Robosuite tasks. The
acting harness is fixed: VDM, ensemble and multi-turn loop are cap-x's and nothing learns them. A replayed turn
reaches the state the model saw only where the engine's services are deterministic; `replay_matches` says where they
were not. In `continual` the library is selected on the test's own sixty tasks (at a seed of their own) by the best
of several means, so its test score is optimistic beside `paper`'s one library.

## Example

[`examples/libero/cap_agent0/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/cap_agent0):
LIBERO-Pro, both settings, their splits and smoke configs.
