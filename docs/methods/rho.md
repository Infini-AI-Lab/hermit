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
  tasks: tasks
  view: ../../cap_harness/utils/agent/fields.py:task_row
  train: splits/train.txt
  val: splits/val.txt
  test: splits/test.txt
  step_size: 2
  shuffle: true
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

The view exposes `eval_seeds` to the judge. For a bundled RHO policy, missing seeds, missing
simulator outcomes, harness errors and user interruptions produce a judge error even on validation rows.
The static checker identifies a syntax or program-rule refusal explicitly. A validator timeout or startup
failure raises a judge error. An ordinary unsuccessful episode or a refused program still scores zero.
A step publishes its report before advancing the saved generation. If the write fails or the Trainer
cancels during publication, the step keeps its usage and restores the parent and previous frontier.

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
    B -->|a run failed| E[the bootstrap fails: the first step stops the run]
    N[plan a generation: HELIX's select_candidate on the frontier, its stratified sampler, one rng, the candidate id, and the parent written into the adapter] -->|StepResult.next_tasks| R[the Trainer runs the parent on the minibatch: each instance's score and side_info]
    R --> K{a run of the parent's failed, or the parent at 1.0 on every instance?}
    K -->|yes: skipped| N
    K -->|no| M[mutator: one Codex session on the parent's repository, HELIX's mutation prompt, a simulator workspace per training task]
    M --> C{the program changed and the repository passes the template's check?}
    C -->|no| X[rejected unscored]
    C -->|yes| G[run_agent: the child on the same minibatch, then judge_acceptance against the parent]
    G -->|fails, or a run failed| X
    G -->|passes| S[run_agent: the child on the first val_stage_size validation ids, against the parent's scores there]
    S -->|fails, or a run failed| X
    S -->|passes| V[run_agent: the rest of the validation split]
    V -->|a run failed| X
    V --> F[the child joins the instance-level Pareto frontier]
    F --> N
    X --> N
    N -->|after max_generations, or a validation mean at stop_at_score| D[stop, then finalize: the frontier's best mean validation score in the adapter]
```

0. The bootstrap scores the seed repository (`g0-s0`) on the whole validation split through `run_agent`, puts it on
   HELIX's `ParetoFrontier`, and plans generation 1: HELIX's proposal counter advances, `select_candidate` picks the
   parent, the sampler draws the minibatch, and the candidate id (`g<generation>-s<counter>`) is allocated, as
   HELIX's `_plan_proposals` does before any evaluation. A run that failed (its pipeline or judge raised: the Trainer
   records it with the status `error` or `judge_error` and the score 0.0, which is no score of the program) leaves no
   frontier: the bootstrap fails, as HELIX's seed evaluation that raises ends its run, and the first step stops the run
   (`stop`) rather than fail every step after it.
1. The Trainer runs the parent (the committed adapter) on the minibatch: those rollouts are the parent's minibatch
   evaluation, which HELIX runs afresh every generation. A parent with a run that failed is not mutated (HELIX's
   parent evaluation that raised: the proposal is skipped), nor is one at `perfect_score_threshold` on every instance;
   either way the generation's id is spent, as in HELIX.
2. The mutator session gets HELIX's mutation prompt (`helix.mutator.build_mutation_prompt`): its task instructions,
   the objective, the parent's minibatch score (`success`), the diagnostics of every minibatch instance, the background
   (the run's, then a page that says where the repository is and lists the simulator workspaces), HELIX's task and its
   turn budget. HELIX's launch line names the prompt file. Each session has a fresh agent home (HELIX clears the
   CLI's session state between generations). Training State, which holds the validation scores, is out of the
   session's view while it runs. The sandbox mounts an empty directory at `/w/state` for each mutation.
   The previous checkpoint stays in place on the host until the next checkpoint is ready.
3. The simulator (RHO's REaaS, `reaas`): a fresh workspace per training task where the engine's simulator service
   serves sessions, registered by the engine's own `prepare` on that task's REaaS row, so that `bin/sim` runs the
   mutator's programs there on that task's training seeds only (the service refuses every other seed), each run
   leaving its outcome, the trace of every call and keyframes; `bin/bundle` writes the repository as the program the
   harness runs; `docs/` holds ASPIRE's API reference, its run-artifact page, LIBERO's page and the scene-exploration
   procedure. The workspaces are writable to the session, and the service's loopback port is forwarded into its
   sandbox. A run does not start without the service: `setup`, which the Trainer calls when a run starts (not when
   it resumes), checks `ASPIRE_SIM_URL` and its `/health` before the bootstrap's validation runs. Workspaces the
   service cannot make in a later step, or in a resumed run, fail that mutation (HELIX's failed mutation: the
   generation is spent, with no session). A service lost for good therefore fails every later mutation: the search
   spends its remaining generations without sessions and ends at `max_generations` with what it had found, and each
   step's outcome names the failure.
4. A child that fails the template's check (`check_spec`) is rejected unscored, and so is one that changed nothing,
   or only its notes (the program the harness runs is its parent's), which HELIX would score (its snapshot is the
   parent's commit; with ties admitted it can pass every gate and join the frontier as a second copy of its parent). Otherwise the child (a copy of the adapter) runs on the same minibatch
   through `run_agent`, gated by HELIX's `judge_acceptance` with the acceptance criterion; then on the first
   `val_stage_size` validation ids, gated against the parent's scores there; then on the rest of the validation split.
   An accepted child joins the pool and the frontier. A run of the child's that failed is no score of the program: the
   child is rejected, as HELIX rejects a child whose evaluation raised (`ChildEvalFailedProposal`), and so is one whose
   `run_agent` call raised (a missing result); the generation is spent and the search goes on. A step the Trainer stops
   (its tools refuse), or whose child's evaluation reaches the run's budget (`out_of_budget`), ends without its
   generation, with what the session spent, and Training State stays as it was at the step's start. After a failed
   step the Trainer neither commits the step nor takes the Evolver's next tasks, so the next step runs the generation
   again, with its parent and candidate id and a new session, on the two instances the Trainer takes next from its own
   shuffled order (`data.shuffle: true`) rather than on HELIX's draw; `trainer.call_timeout_min` (720 in the configs)
   must hold a session and the child's validation.
5. The next generation is planned (step 0's draws), its parent is written into the adapter, and the state is saved.
   The step's summary, which becomes the adapter's commit message (the next sessions can read the history), names the
   generation's outcome (the gate that rejected a child) and no validation score; the step's `output/report.md` has
   the scores.

The Trainer can declare a timeout after the worker returns. It saves the step's state even then, but only
commits an adapter on success. During training, RHO pairs the state and adapter with a random identifier in
`solver/.rho-step.md`. The note uses one of the template's 64 files, leaving 63 for policy code and notes.
This creates a commit even when the next parent stays the same. The identifier carries no scores,
is removed before mutation and final delivery, and never enters the Python bundle. RHO keeps one previous
frontier in `rho.json` so a subsequent step, a resumed run or final selection can use the state that matches
the committed adapter.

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
| The policy program | a multi-file Python package (`main.py`, `common.py`, `robotics.py`, `tasks/`) that imports the standard library and numpy and has `_`-named helpers (the deployed artifact, A.1) | the same layout, bundled into the one program the harness runs, under ASPIRE's program rules: only `import math`; no class, `with`, `global`, `nonlocal`, `del`, `async` or `from` import; no name or attribute starting with `_`; the modules share one namespace | the engine runs a candidate as one ASPIRE program under its validator, as it runs every method's: no numpy (geometry with `math`) and no classes or private helpers, which the template's README tells the mutator |
| Randomness | one `random.Random(rng_seed)` for the frontier, the selection and the sampler | the same, its state and the sampler's kept in Training State between steps | Training State between calls |
| The parent's minibatch scores | a fresh evaluation of the parent every generation | the step's rollouts: the parent run on the minibatch by the Trainer | the same evaluation, run by the Trainer |
| Minibatches across an epoch | the sampler's epoch; with tasks not a multiple of the tasks per minibatch, its stratified epoch drops a task's slot each round and reshuffles early | the sampler's draw, but an instance the Trainer's epoch already ran is replaced by a remaining one of its task (the plan records `sampled` and `adjusted`); on LIBERO's 30 tasks with two per minibatch the two epochs are the same | the Trainer runs each training task once per epoch |
| Final selection | the highest mean validation score on the terminal frontier, "with ties broken by validation coverage" (§3) | HELIX's `ParetoFrontier.best()`: the highest mean over every candidate admitted (its storage is append-only), a tie going to the one admitted first | HELIX's code; with success scores (0 or 1 on each of 210 instances) a tie is plausible, and the earlier candidate is chosen |
| Staged validation | the first `val_stage_size` validation ids in the dataset's own order (a JSONL file's lines, or a folder's file names sorted: HELIX's robotics example names them `<task>__<trial>`, so task by task), against the parent's frontier result | the same, in `data.val`'s order, which `rows.py` lists seed by seed so that the first 45 cover all 30 tasks | the paper takes "the first 45 deterministic validation IDs" but does not give its LIBERO ids; task by task, the first 45 would be the trials of the first seven of the 30 tasks: a decision |
| Mutation prompt and launch | `build_mutation_prompt`; the backend launched with one line naming the prompt file | the same function and line; the background is the run's, then a page of this workspace and its simulator | — |
| Objective and background | the run's objective, verbatim in A.1.4: "Maximize the environment-provided shaped reward for simulated Franka manipulation tasks. ..." (no benchmark named: the paper does not tell the agent which benchmark it is solving), and a background of the API pointer, the runtime primitives, a closed-loop preference, integrity rules and observable verification gates | `objective.md` is the paper's objective, with task success for the shaped reward and `solver/main.py run(task)` for `solver.main.run(ctx)`; `background.md` has those parts for this harness (its API reference and the benchmark's page in the simulator workspaces) | the score is success; the template's entry point |
| The benchmark's name | not told to the agent (A.1.5) | not in the objective, the background or RHO's task info; but the rows carry the engine's benchmark key (`libero-pro`, its name for LIBERO and LIBERO-Pro) and LIBERO's suite names, and each simulator workspace's benchmark page (ASPIRE's `docs/libero-pro.md`, cut by the engine before its worked solutions) is titled LIBERO-Pro; its recorded-run example and the run-artifact page's command examples name perturbed suites, test tasks among them (`libero_object_swap` task 0 on seed 1, a test seed, in the saved-state mode rather than the test's seeded scenes; `libero_goal_swap` task 0), with no instruction or result | the engine runs a row by its benchmark (its profile, its page, the judge's simulator), and the page documents the scene, the robot and the frames. The mutator can tell the benchmark and that perturbed suites exist, not what the test's perturbations are, and it cannot run one (the service refuses every row but its workspace's training task) |
| Diagnostics | each minibatch instance's side information (A.1.2, A.1.4): a gpt-5.1 judge's five capability scores with their evidence, its failure hypotheses, next experiments, behaviour to preserve, API-misuse notes and an integrity warning (its hard-coding flag caps the scores), with `task_completed`, a `diagnostic_focus`, the top-K accepted ancestors' history and the visual-difference narration; the judge's channels never enter acceptance | the engine judge's evidence: `task_completed`, the seed's outcome (success, whether the program ran, how the episode ended, its steps, its error), the trace of every primitive call, the program's result and stdout; no model reads the run, and no top-K history or visual-difference narration is built (the learning material holds every earlier step's records of its training instances: the Isolation row) | the paper's evaluator and its judge prompt are not in HELIX's repository (the prompt is in the paper's supplementary artifact); the engine records the calls and keyframes. The mutator reads the raw evidence instead of a model's reading of it, and no integrity warning reaches it; acceptance and selection are as in the paper |
| The mutator | HELIX's backend CLI in a fresh worktree, Codex on gpt-5.5 at `xhigh`, 150 turns | the framework's Base Agent on the adapter in the evolver sandbox, a fresh home per mutation; the turn budget in the prompt, and a hard cap for Claude Code (`--max-turns`, its limit a partial success, as HELIX takes it) and for Hermes (its `agent.max_turns`: a session it cuts off fails and its edits are discarded, since Hermes's record does not tell its limit from a model that stopped answering) | the three agent layers |
| The robot environment in training | REaaS: reset, observe, call (one primitive), run (a candidate), vdm | `bin/sim` in a workspace per training task: whole episodes of a program on that task's training seeds, with the trace and keyframes of each; a probe program (one call, printed) stands in for `call` and `observe`; no visual-difference module | the engine's service runs programs, not a live scene |
| Isolation | the evaluator, the REaaS and the mutator separated; the agent's sandbox omits the validation ids (`omit_from_agent` in HELIX's robotics example) | the judge on the host; the simulator service outside the evolver sandbox, on the training seeds; the learning material shown to the mutator (`/w/material`: every step's records of its two training instances, the program that ran included, and each step's minibatch mean); the validation rows (ids, tasks, seeds: there are no labels) shown to the mutator, their scores not: out of the session's view and out of the commit messages, whose generation outcomes name the gate that rejected a child, never a score; the test split never given to the Evolver. A warm restart's starting adapter (lane 2's: lane 1's checkout) carries lane 1's card, which names lane 1's best and seed validation means, and its test mean once lane 1 is evaluated: the README evaluates lane 1 only after lane 2 has finished | the framework's sandboxes; the evolver sandbox shows every learner the learning material and the validation rows; a `start_from` adapter is taken whole, its card included. The mutator can read every earlier generation's parent on its minibatch, which HELIX's mutator never gets, all of it on training instances |
| Tamper and validity | the worktree's diff; changes to protected files fail the mutation; a child that changed nothing is scored like any other (its snapshot is the parent's commit) | the template's check: only `solver/` changes, under the harness's program rules; a child that changed nothing, or only its notes (the same bundled program), is rejected unscored | the template's fixed paths; an unchanged child is its parent (the same program on the same seeds): with ties admitted it would join the frontier a second time and spend the validation split on a known program. A child with only new notes is that program too: with strict improvement (lane 1) HELIX would reject it at the minibatch gate (the same program, the same scores); with ties admitted (lane 2) it would admit it after its minibatch and the 210 validation episodes (45 staged, then the other 165) and carry its notes forward, which the port does not |
| A run that failed | an evaluator call that raises: the seed's ends the run; a parent's skips the proposal (`MutationFailedProposal`); a child's minibatch evaluation rejects the child (`ChildEvalFailedProposal`); a child's validation is not caught, and the run ends | a run of the Trainer's that failed (its status `error` or `judge_error`, scored 0.0), or a `run_agent` call that raised: the seed's fails the bootstrap and the first step stops the run; a parent's skips the proposal; a child's, on its minibatch or its validation, rejects the child | the Trainer records a failed run as a 0.0 with its status instead of raising; that 0.0 is no score of the program, and in the frontier it would rank the candidate below what it is. A failed validation rejects the child instead of ending the run |
| A call the Trainer stops | none: HELIX has no clock on a generation (a backend that times out is a failed mutation, and the generation is spent) | the step fails, with the session's usage and Training State as at its start; the next step runs the generation again (its parent, its candidate id, a new session) on the two instances the Trainer takes next from its shuffled order | the Trainer commits nothing of a failed step and takes none of its next tasks, so the next step's parent is the one committed and its minibatch the Trainer's; `trainer.call_timeout_min` must hold a session and the child's validation |
| Score | the environment's shaped reward in [0, 1] | success, 1.0 or 0.0 per instance | the engine scores the task's own success check |
| LIBERO's instances | 30 tasks × 50 initial states: 1,290 training, 210 validation; LIBERO-PRO's 6 cells × 500 trials | 30 tasks × seeded scenes: seeds 51-93 for training (1,290), 94-100 for validation (210); LIBERO-Pro's 60 tasks × the benchmark's held-out seeds 1-50 (3,000 episodes) | the engine runs seeded scenes; LIBERO's fixed states fail at the pinned harness ([the benchmark's README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero)) |
| The reported run | lane 1: strict improvement, no staged validation, 31 generations through g31-s31; lane 2 re-seeded from g31-s31: ties admitted, staged validation on 45, two tasks of one instance, 32 generations; selected g32-s32 | `run.yaml`, then `run_warm.yaml` from lane 1's final adapter, which is lane 1's best validation candidate (the paper's lane 2 started from g31-s31, which it does not say was the best) | the paper's settings (A.2.7) |
| Models | Codex, gpt-5.5, `xhigh` | Codex on GLM 5.3 Flash at medium (`run.yaml`), or on GPT-5.6-Luna at medium (`run_luna.yaml`) | the framework's first-evaluation row |
| Not ported | — | merge (off in the paper's run), the sibling history (off by default), a seedless start, Robosuite and the O3DE benchmark | scope |

## What the learner sees

The mutator sees the adapter (the parent's repository), the objective and background, the diagnostics of the
minibatch's training instances, its simulator workspaces on the training seeds, the adapter's commit history and the
`check_spec` tool. As every Agent Evolver's session, it also sees the learning material (`/w/material`): the records
of each step's two training instances, this step's and every earlier one's (the program that ran, its outcome, the
trace of every primitive call), and `index.jsonl`, each step's minibatch mean. HELIX's mutator has its parent's
minibatch evaluation alone, in its prompt (the paper's adds its judge's top-K history); here the mutator can also read
how earlier generations' parents did on their minibatches, all of it training data.
The evolver sandbox shows every learner the validation rows (`data.val` at `/w/validation`: their
ids, tasks and seeds; a LIBERO row has no label), where HELIX's own robotics example hides them from its agent
(`omit_from_agent` lists `splits/val`); the mutator cannot run them, since the simulator refuses their seeds. Their
scores are in Training State, which is out of the session's view while it runs, and no step summary names one: the
summaries are the history's commit messages, and a generation's outcome names the gate that rejected its child (the
minibatch, the validation stage), never a score. The state directory is the session's to write, but nothing it
leaves there is kept (the directory is emptied after the session and Training State written back alone), so no note
passes from one generation's session to another's but through the repository, as in HELIX. A program can read its
episode's seed (`get_task_metadata()`); the background tells the mutator never to special-case one, and the test
seeds (1-50) are on no row the Evolver is shown. A warm restart's starting adapter carries the first lane's card
(`.hermit/CARD.md`, in the adapter and in its history's first commit), as any `start_from` adapter does: its summary
names the first lane's best and seed validation means, and once the first lane is evaluated its test mean too, which
is why the example's README evaluates the first lane only after the second has finished.

The task info the configs give (`task_info: task-info`, the folder beside them) is RHO's own: what an instance is and
what its record holds. The benchmark's shared task info, which the other LIBERO methods read, describes LIBERO-Pro's
perturbations, which are the test split here, so it is not given. The engine's own pages in each simulator workspace
(`docs/`, as every method on the engine has them) include the benchmark's page, cut before its worked solutions,
which is titled LIBERO-Pro, and the run-artifact page. Their command examples name perturbed suites, test tasks
among them: both run `libero_object_swap` task 0 on seed 1, a test task on a test seed, though in the saved-state mode
(the test's scenes are seeded), and the run-artifact page names `libero_goal_swap` task 0 too. Neither shows an
instruction or a result. The exploration guide also explains that the language instruction in a
`_task` perturbation takes precedence over the task name. The rows name the engine's benchmark key (`libero-pro`) too. The simulator runs only the
workspace's training task, on its training seeds.

## What it is not

Not the paper's numbers: the instances are seeded scenes, an instance scores success rather than shaped reward, the
mutator works without the interactive REaaS and the visual-difference module, and the models are not the paper's. The
mutator's simulator runs outside its sandbox, on the host: the service starts only ASPIRE's harness, on the session's
own programs and the training seeds of the task the workspace belongs to.

## Example

[`examples/libero/rho/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rho): LIBERO-Object, -Goal
and -Spatial for training and validation, LIBERO-Pro's swap and task perturbations of the three for the test.
