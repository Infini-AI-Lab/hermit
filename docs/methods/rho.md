# RHO

RHO ([RHO: Your Coding Agent is Secretly a Roboticist, arXiv:2606.16458](https://arxiv.org/abs/2606.16458),
[project](https://rho-robotics.github.io/), [code: HELIX](https://github.com/KE7/HELIX)) learns a robot policy as a
multi-file Python repository (Repositories-as-Policies). At training time a tool-using coding agent, the mutator,
reads a parent repository's per-instance evaluation diagnostics, runs candidates in the robot environment, and edits
the repository; HELIX, RHO's optimizer, keeps a child that beats its parent on the paired training minibatch and on a
staged validation, on an instance-level Pareto frontier. At deployment the frozen repository runs once per episode
with no model in the loop (the paper's S4 surface). Here the search is HELIX's own code, pinned and called at its seams,
one HELIX generation per Trainer step; the mutator is a Codex session (or Claude Code, Pi, OpenCode, DeepSeek Harness,
Hermes) run by the framework's Base Agent with HELIX's own prompt; the repository runs on the
[cap-harness engine](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/cap_harness) (ASPIRE's Code-as-Policy
harness). Two things of the paper's training regime are narrower here: the mutator's robot environment runs whole
episodes of a program on a task's training seeds (`bin/sim`), not the paper's interactive service (reset, observe, a
single primitive call, the visual-difference module), and an instance scores its success (1.0 or 0.0), not the
environment's shaped reward.

## Setup

```yaml
template: rho                                 # the policy repository: solver/main.py run(task) and its modules
data:                                         # RHO's instances (tasks.sh: rows.py), one row per (task, seed)
  {tasks: tasks, train: splits/train.txt, val: splits/val.txt, test: splits/test.txt, step_size: 2, shuffle: false}
agent:                                        # the deployed policy (S4): the repository bundled, no model
  name: hermit.agent.evolver.methods.rho.policy:run
judge: {path: ../../cap_harness/utils/benchmark/judge.py}    # the engine's, on the host: the program on the row's seeds
sandbox: {enabled: true, enforce: required}
evolver:
  name: rho                                   # HELIX's loop; the mutator a Codex session
  base: codex
  model: {ref: fireworks/accounts/fireworks/models/glm-5p3-flash, effort: medium}
  params:
    objective: objective.md                   # HELIX's [project] objective
    background: background.md                 # HELIX's [agent] background
    reaas:                                    # the mutator's robot environment: each training task, its training seeds
      {engine: ../../cap_harness/utils/agent/task.py, rows: splits/reaas.jsonl, root: $ASPIRE_OUT/actor-logs}
    minibatch_size: 2
    acceptance_criterion: strict_improvement
    max_generations: 31
trainer: {epochs: 1, allow_early_stop: true}  # the search's `stop` ends the run
```

The template is the paper's candidate: `solver/main.py` defines `run(task)`, the entry point, called once per episode
with the episode's `get_task_context()`; every other `solver/**/*.py` is a module of the policy (helpers, task
routines) and `solver/**/*.md` are notes kept with it. The fixed files are the contract (`README.md`, which the mutator
reads), `exports.yaml` (nothing is exported) and `.hermit/`. The harness runs one program per episode under ASPIRE's
program rules (only `import math`; no class, `with`, `global`, `nonlocal`, `del`, `async` or `from` import; no name or
attribute starting with `_`), so the template's bundler (`.hermit/bundle.py`, standard library only) makes the
repository one program: every module in path order, `solver/main.py` last, then `result = run(get_task_context())`.
The modules share that namespace: one calls another's functions by name, and the check refuses a top-level name two
modules define, a module the harness would refuse, a `run` that cannot take the task context alone, anything but
regular modules and notes (a link, a data file), and a bundle over 1,000,000 bytes. No existing template fits:
`prompt-only` is one instruction file; `aspire` is a skill library an actor model reads while it writes programs;
`continual-harness` and `meta-harness-adapter` are read by a model in the loop. RHO's deployed policy has no model:
the repository is the program.

The acting function (`hermit/agent/evolver/methods/rho/policy.py`, in the task sandbox) bundles the adapter with the
template's own bundler, never the adapter's copy, and hands the program to the engine's judge as an engine session's
`fix_code`. The judge (`examples/cap_harness/utils/benchmark/judge.py`, on the host) runs it in the engine's sandbox on
the row's seeds, one episode each, with `--init-mode seeded` (a seed is a scene of its own), and scores the success
rate: 1.0 or 0.0 for an instance, which has one seed. A training row asks for the runs' evidence (`diagnostics: true`)
and the judge returns it as `side_info`: its feedback, whether the task was completed, and per seed the episode's
outcome and the trace of every primitive call the program made (inputs, outputs, errors), its result and its stdout.
That is the per-instance side information HELIX's mutation prompt shows.

The rows are RHO's own, written beside the benchmark's tasks before a run (`rows.py`, which the RHO folder's
`tasks.sh` runs): an instance `<task>__s<seed>` per training task and seed (HELIX's `<task_family>__<trial_id>`, its
group the task), the validation instances on other seeds, a test row per LIBERO-Pro task on the benchmark's held-out
seeds, and a REaaS row per training task with its training seeds, which the simulator service serves the mutator's
workspaces on and the Trainer never reads.
[The LIBERO example](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rho) gives the splits.

## The step

One step is one HELIX generation. The Evolver declares `chooses_tasks`: each step's two training instances are the
minibatch HELIX drew when it planned the generation
([Choosing the next tasks](../framework/evolver.md#choosing-the-next-tasks)).

```{mermaid}
flowchart TD
    B[bootstrap: the seed g0-s0 on the whole validation split, the first candidate of the frontier] --> N
    N[plan a generation: HELIX's select_candidate on the frontier, its stratified sampler, one rng, the candidate id, and the parent written into the adapter] -->|StepResult.next_tasks| R[the Trainer runs the parent on the minibatch: each instance's score and side_info]
    R --> K{the parent at 1.0 on every instance?}
    K -->|yes: skipped| N
    K -->|no| M[mutator: one Codex session on the parent's repository, HELIX's mutation prompt, a simulator workspace per training task]
    M --> C{the repository changed and passes the template's check?}
    C -->|no| X[rejected unscored]
    C -->|yes| G[run_agent: the child on the same minibatch, then judge_acceptance against the parent]
    G -->|fails| X
    G -->|passes| S[run_agent: the child on the first val_stage_size validation ids, against the parent's scores there]
    S -->|fails| X
    S -->|passes| V[run_agent: the rest of the validation split]
    V --> F[the child joins the instance-level Pareto frontier]
    F --> N
    X --> N
    N -->|after max_generations, or a validation mean at stop_at_score| D[stop, then finalize: the frontier's best mean validation score in the adapter]
```

0. The bootstrap scores the seed repository (`g0-s0`) on the whole validation split through `run_agent`, puts it on
   HELIX's `ParetoFrontier`, and plans generation 1: HELIX's proposal counter advances, `select_candidate` picks the
   parent, the sampler draws the minibatch, and the candidate id (`g<generation>-s<counter>`) is allocated, as
   HELIX's `_plan_proposals` does before any evaluation.
1. The Trainer runs the parent (the committed adapter) on the minibatch: those rollouts are the parent's minibatch
   evaluation, which HELIX runs afresh every generation. A parent at `perfect_score_threshold` on every instance is not
   mutated (its id is spent, as in HELIX).
2. The mutator session gets HELIX's mutation prompt (`helix.mutator.build_mutation_prompt`): its task instructions,
   the objective, the parent's minibatch score (`success`), the diagnostics of every minibatch instance, the background
   (the run's, then a page that says where the repository is and lists the simulator workspaces), HELIX's task and its
   turn budget. HELIX's launch line names the prompt file. Each session has a fresh agent home (HELIX clears the
   CLI's session state between generations). Training State, which holds the validation scores, is out of the
   session's view while it runs.
3. The simulator (RHO's REaaS, `reaas`): a fresh workspace per training task where the engine's simulator service
   serves sessions, registered by the engine's own `prepare` on that task's REaaS row, so that `bin/sim` runs the
   mutator's programs there on that task's training seeds only (the service refuses every other seed), each run
   leaving its outcome, the trace of every call and keyframes; `bin/bundle` writes the repository as the program the
   harness runs; `docs/` holds ASPIRE's API reference, its run-artifact page, LIBERO's page and the scene-exploration
   procedure. The workspaces are writable to the session, and the service's loopback port is forwarded into its
   sandbox.
4. A child that changed nothing, or fails the template's check (`check_spec`), is rejected unscored. Otherwise the
   child (a copy of the adapter) runs on the same minibatch through `run_agent`, gated by HELIX's `judge_acceptance`
   with the acceptance criterion; then on the first `val_stage_size` validation ids, gated against the parent's scores
   there; then on the rest of the validation split. An accepted child joins the pool and the frontier. A child whose
   runs fail (a tool refused once the Trainer stops the call, a missing result) fails the step with what the session
   spent, and Training State stays as it was: the generation is tried again on the next step's tasks.
5. The next generation is planned (step 0's draws), its parent is written into the adapter, and the state is saved.
   The step's summary, which becomes the adapter's commit message (the next sessions can read the history), names the
   generation's outcome (the gate that rejected a child) and no validation score; the step's `output/report.md` has
   the scores.

`finalize` writes the frontier's best candidate into the adapter: the highest mean validation score
(`ParetoFrontier.best`). A run of the paper's two lanes is `run.yaml`, then `run_warm.yaml`, a new search that starts
from the first lane's final adapter.

## Parameters

```{literalinclude} ../../hermit/agent/evolver/methods/rho/evolver.yaml
:language: yaml
```

`data.step_size` must be at least `minibatch_size` (the Trainer runs the Evolver's minibatch as the step's tasks), and
`trainer.allow_early_stop: true` ends the run when the search stops. The acting function takes `agent.params.max_steps`
(the episode's step cap, `null` for the harness's own).

## The authors' implementation against this one

| Dimension | RHO (HELIX 0.4.0, the paper) | This port | Why |
|---|---|---|---|
| The loop | `helix/evolution.py`: per generation, select a parent, draw a minibatch, mutate, gate, validate, add to the frontier | the same calls at HELIX's seams, one generation per Trainer step; HELIX's frontier, sampler, selector, acceptance and prompt are its own code | the Trainer's step; HELIX's code where it is a function |
| The seed repository | generation 0 is a coding-agent-authored Skeleton seed (A.1.5): a prompt-keyword router, per-task solver stubs and shared helpers, the benchmark's entry point exposed | the template's `solver/`: a keyword router on the instruction (articulated, switch, pick and place) to stub routines, and shared helpers; it moves nothing, so it scores 0 | the paper's LIBERO seed is not in HELIX's repository: the Skeleton design for LIBERO's kinds of task |
| Randomness | one `random.Random(rng_seed)` for the frontier, the selection and the sampler | the same, its state and the sampler's kept in Training State between steps | Training State between calls |
| The parent's minibatch scores | a fresh evaluation of the parent every generation | the step's rollouts: the parent run on the minibatch by the Trainer | the same evaluation, run by the Trainer |
| Minibatches across an epoch | the sampler's epoch; with tasks not a multiple of the tasks per minibatch, its stratified epoch drops a task's slot each round and reshuffles early | the sampler's draw, but an instance the Trainer's epoch already ran is replaced by a remaining one of its task (the plan records `sampled` and `adjusted`); on LIBERO's 30 tasks with two per minibatch the two epochs are the same | the Trainer runs each training task once per epoch |
| Staged validation | the first `val_stage_size` validation ids, against the parent's frontier result | the same, in `data.val`'s order, which `rows.py` lists seed by seed so that the first 45 cover all 30 tasks | the paper says "the first 45 deterministic validation IDs", not their order: a decision |
| Mutation prompt and launch | `build_mutation_prompt`; the backend launched with one line naming the prompt file | the same function and line; the background is the run's, then a page of this workspace and its simulator | — |
| Objective and background | the run's objective, verbatim in A.1.4: "Maximize the environment-provided shaped reward for simulated Franka manipulation tasks. ..." (no benchmark named: the paper does not tell the agent which benchmark it is solving), and a background of the API pointer, the runtime primitives, a closed-loop preference, integrity rules and observable verification gates | `objective.md` is the paper's objective, with task success for the shaped reward and `solver/main.py run(task)` for `solver.main.run(ctx)`; `background.md` has those parts for this harness (its API reference and the benchmark's page in the simulator workspaces) | the score is success; the template's entry point |
| Diagnostics | the evaluator's side information: judge diagnostics, visual-difference summaries, stdout and stderr | the engine judge's per-seed outcome and the trace of every primitive call, the program's result and stdout | the engine records the calls and keyframes; there is no visual-difference module |
| The mutator | HELIX's backend CLI in a fresh worktree, Codex on gpt-5.5 at `xhigh`, 150 turns | the framework's Base Agent on the adapter in the evolver sandbox, a fresh home per mutation; the turn budget in the prompt, and a hard cap for Claude Code (`--max-turns`, its limit a partial success, as HELIX takes it) | the three agent layers |
| The robot environment in training | REaaS: reset, observe, call (one primitive), run (a candidate), vdm | `bin/sim` in a workspace per training task: whole episodes of a program on that task's training seeds, with the trace and keyframes of each; a probe program (one call, printed) stands in for `call` and `observe`; no visual-difference module | the engine's service runs programs, not a live scene |
| Isolation | the evaluator, the REaaS and the mutator separated; the agent's sandbox omits the validation ids (`omit_from_agent` in HELIX's robotics example) | the judge on the host; the simulator service outside the evolver sandbox, on the training seeds; the validation rows (ids, tasks, seeds: there are no labels) shown to the mutator, their scores not: out of the session's view and out of the commit messages, whose generation outcomes name the gate that rejected a child, never a score; the test split never given to the Evolver | the framework's sandboxes; the evolver sandbox shows every learner the validation rows |
| Tamper and validity | the worktree's diff; changes to protected files fail the mutation | the template's check: only `solver/` changes, under the harness's program rules | the template's fixed paths |
| Score | the environment's shaped reward in [0, 1] | success, 1.0 or 0.0 per instance | the engine scores the task's own success check |
| LIBERO's instances | 30 tasks × 50 initial states: 1,290 training, 210 validation; LIBERO-PRO's 6 cells × 500 trials | 30 tasks × seeded scenes: seeds 51-93 for training (1,290), 94-100 for validation (210); LIBERO-Pro's 60 tasks × the benchmark's held-out seeds 1-50 (3,000 episodes) | the engine runs seeded scenes; LIBERO's fixed states fail at the pinned harness ([the benchmark's README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero)) |
| The reported run | lane 1: strict improvement, no staged validation, 31 generations through g31-s31; lane 2 re-seeded from g31-s31: ties admitted, staged validation on 45, two tasks of one instance, 32 generations; selected g32-s32 | `run.yaml`, then `run_warm.yaml` from lane 1's final adapter, which is lane 1's best validation candidate (the paper's lane 2 started from g31-s31, which it does not say was the best) | the paper's settings (A.2.7) |
| Models | Codex, gpt-5.5, `xhigh` | Codex on GLM 5.3 Flash at medium (`run.yaml`), or on GPT-5.6-Luna at medium (`run_luna.yaml`) | the framework's first-evaluation row |
| Not ported | — | merge (off in the paper's run), the sibling history (off by default), a seedless start, Robosuite and the O3DE benchmark | scope |

## What the learner sees

The mutator sees the adapter (the parent's repository), the objective and background, the diagnostics of the
minibatch's training instances, its simulator workspaces on the training seeds, the adapter's commit history and the
`check_spec` tool. The evolver sandbox shows every learner the validation rows (`data.val` at `/w/validation`: their
ids, tasks and seeds; a LIBERO row has no label), where HELIX's own robotics example hides them from its agent
(`omit_from_agent` lists `splits/val`); the mutator cannot run them, since the simulator refuses their seeds. Their
scores are in Training State, which is removed while the session runs and written back after, and no step summary
names one: the summaries are the history's commit messages, and a generation's outcome names the gate that rejected
its child (the minibatch, the validation stage), never a score. A program can read its episode's seed
(`get_task_metadata()`); the background tells the mutator never to special-case one, and the test seeds (1-50) are on
no row the Evolver is shown. A warm restart's starting adapter carries the first lane's card (`.hermit/CARD.md`),
whose summary names its best validation mean, as any `start_from` adapter does.

The task info the configs give (`task_info: task-info`, the folder beside them) is RHO's own: what an instance is and
what its record holds. The benchmark's shared task info, which the other LIBERO methods read, describes LIBERO-Pro's
perturbations, which are the test split here, so it is not given. The engine's own pages in each simulator workspace
(`docs/`, as every method on the engine has them) include the benchmark's page, which names LIBERO-Pro and its suites
in its command examples, but no test seed or instruction; the simulator runs only the workspace's training task.

## What it is not

Not the paper's numbers: the instances are seeded scenes, an instance scores success rather than shaped reward, the
mutator works without the interactive REaaS and the visual-difference module, and the models are not the paper's. The
mutator's simulator runs outside its sandbox, on the host: the service starts only ASPIRE's harness, on the session's
own programs and the training seeds of the task the workspace belongs to.

## Example

[`examples/libero/rho/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rho): LIBERO-Object, -Goal
and -Spatial for training and validation, LIBERO-Pro's swap and task perturbations of the three for the test.
