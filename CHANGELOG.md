# Changelog

Changes are grouped by software version. Entries under Unreleased describe work awaiting a tagged release.

## Unreleased

### Breaking

- The default Codex container image changed from `hermit-codex:0.162.0` to `hermit-codex:0.177.3`.
  [Rebuild it](docs/recipes/officeqa.md#run-in-the-codex-harness) on each Docker host or set
  `HERMIT_CODEX_IMAGE` to a compatible build. Explicit `environment.image` settings still take precedence.
  Codex roles now use `agents.enabled`. Older CLIs such as 0.134.0 reject this setting.
  The MATH-500, LiveMathBench and Harvey LAB subscription judges on Codex use it too: with `--disable multi_agent` their
  model could still start a sub-agent. A MATH-500 or LiveMathBench judge session that used one gave no verdict, and a
  Harvey LAB one gave its verdict without saying so.
- The robot benchmarks and ASPIRE no longer share code: a benchmark holds nothing of a method, and ASPIRE nothing of
  a benchmark. The engine Robosuite and LIBERO run on (the simulator service, `bin/sim`, the neutral task functions,
  the judge, the task writer, the row view) is `examples/cap_harness/`, which RoboDojo's service also builds on;
  `examples/aspire_robosuite/` is `examples/robosuite/`, the benchmark's tasks and an `aspire/` folder. ASPIRE's
  session (its fix-loop and verifier prompts, the evolutionary search, the facts the coordinator reads) is
  `hermit/agent/evolver/methods/aspire/actor.py`, built on the engine's task functions (`agent.params.engine`), and its
  direct-chat actor `direct.py` (`agent.name: hermit.agent.evolver.methods.aspire.direct:AspireActor`). A benchmark's
  `prepare.py` writes its tasks and their reruns (`rerun_of`) only; ASPIRE's verifier rows are derived by `rows.py`,
  which an ASPIRE folder's `tasks.sh` runs before the run, into that folder's `tasks/` and `splits/`. The service's
  attempt budget is a row's `max_programs`, and the judge scores a row's `eval_seeds` (a verifier row's are its own
  five); a verifier's verdict rule is ASPIRE's `collect`, which withholds the program unless `verified` (`not_scored`).
  The prompts the sessions see are unchanged, byte for byte. A task function may be named `package.module:function`.
  LIBERO's `prompt_only/` configs drop `evosearch: false`.

- The old import paths of moved modules are gone, with no forward: 0.1's, which 0.2 forwarded (`hermit.agents`,
  `hermit.evolver`, `hermit.llm`, `hermit.backends`, `hermit.trajectory`), and 0.2's `hermit.agent.base.direct` and
  `hermit.agent.base.container`, and `hermit.agent.environment` (never released). Import instead:

  | Old | New |
  |---|---|
  | `hermit.agents` (`.base`, `.cli`, `.react`, `.tools`, `.container`, `.login`) | `hermit.agent.acting` (`.agent`, `.workspace`, `.react`, `.tools`), `hermit.environment.docker`, `hermit.agent.base.login` |
  | `hermit.evolver` (`.base`, `.agent`, `.loader`, `.dependencies`) | `hermit.agent.evolver` (the same submodules) |
  | `hermit.llm`, `hermit.backends` | `hermit.agent.model.llm`, `hermit.agent.model.backends` |
  | `hermit.trajectory` | `hermit.agent.base.trajectory` |
  | `hermit.agent.base.direct` | `hermit.agent.model.direct` |
  | `hermit.agent.base.container` | `hermit.environment.docker` |
  | `hermit.agent.environment` (`.base`, `.docker`) | `hermit.environment` (`.base`, `.docker`) |

- Harbor gives a task set its data, its environments and its verifier; every agent is Hermit's
  ([Benchmarks](docs/framework/task.md#benchmarks)). `agent.name: harbor` is gone, with `hermit/harbor/runner.py`,
  `hermit/harbor/harborside/` (the HermitXXX classes, the scripted agent, the stream driver) and the runner's parts
  (`clis`, `launch`, `staging`, `context`, `curate`, `errors`, `judge`, `signin`, `stream`, `tools`). A run config
  names the task set's environments as `environment.harbor` (the settings that were `agent.params`: `benchmark`,
  `tasks_dir`, `environment`, `verifier`, the multipliers, `agent_timeout_sec`, `docker_cleanup` and the disk gates,
  `jobs_dir`, `harbor`, `pass_reward`, `reward_key`, `verifier_timeout`), its acting agent as any other
  (`agent.base: codex` or `claude` with `agent.model` and `agent.<cli>.web_search`; `agent.name: answer` for the
  answer-only agent that replaces HermitAnswer), and its judge as `{path: hermit.task.verify, name: environment}`.
  Each task's environment is Harbor's own trial of it, run whole by Harbor's `Trial.run()` (`hermit/environment/
  harbor.py` and its driver under Harbor's venv), whose agent is a bridge relaying the Hermit agent's commands
  (`HermitBridge`: its setup installs what the agent declares, `Agent.installs`; its run ends its commands still
  running before Harbor verifies): the run starts it behind the disk gate, hands it to the agent (`run(task, adapter,
  environment=...)`), ends the agent phase and reads the trial's verdict; `hermit/harbor/docker.py` moved unchanged to
  `hermit/environment/harbor_docker.py`. Codex and Claude Code run in it through its `exec` (isolation `remote`); the
  agent has no worker (its loop runs in the run's process, every command in the task's container; the adapter's own
  code, its context tool and its exports' render, in the strict adapter sandbox as before), and a CLI there signs in
  by its model binding or a named `login` only (no copy of this machine's own sign-in). A rollout
  that is not the agent's result keeps the runner's semantics (`hermit/environment/harbor_errors.py`, ported from
  `hermit/harbor/errors.py`): it runs again in a fresh environment (`environment.harbor.infra_retries`, default 2,
  after `infra_wait_s`, never for `disk` or `model_rejected`), and one that stays infra is `unscored`, which the judge
  refuses (a failed run, never the agent's 0). A session in a task's environment is not resumed (refused: its home
  there is made anew for each call). Eval rows of such a task keep its `outcome` (the runner's status); a setting
  of `environment.harbor` is overridden on the command line by its path. The CLI agent's usage now counts every
  attempt it ran (a provider it ran again on, as the runner counted a trial's runs); a provider that could not serve
  runs the task again in a fresh environment (`environment.harbor.busy_retries`, `busy_wait_s`, the runner's).
  An acting agent's model a CLI reaches (`agent.params.model: {cli: ...}`) is refused for a task in Harbor's
  environments (its plan's wait would fall inside the task's time). What the runner read of a
  session (a lost sign-in or a bill refused: the run ends; a configuration refused: `model_rejected`; the plan's
  refusal: run again once it allows) is read the same way (`hermit/agent/base/codex_stream.py`, ported). Codex there
  keeps the runner's `project_doc_max_bytes` of 262144 unless the config sets one. A hook audit that cannot be read
  back leaves the session's result and usage (`hooks_audit_missing`). A task's environment refuses Hermit's network,
  hidden-path and mount limits (the task's own say what it reaches). As the runner did:
  `verifier_redact`, the named `reward_key` only (none there is infra), the agent's setup (a CLI's install) within
  1200 s unless `environment.harbor.setup_timeout_sec` says (Harbor's own default, 360 s, is too short under load), a ChatGPT sign-in taken back only when valid
  (64 KiB, both tokens, its clock), a session's missing usage as an unknown cost. Not carried
  over: multi-step tasks (streams), the adapter's tools in a task's environment, the `<cli>_bin` mount (a config
  mounts a binary through `environment.harbor.environment.mounts` and names it as `agent.<cli>.bin`), Harbor's own agents
  (`acting_agent: {name}`), the Pi, OpenCode, dsh and mini-swe-agent CLIs in a task's environment, and the curated
  trial log (the trial's directory under `jobs_dir` is kept as Harbor writes it). Every example config moved.

- OfficeQA's task set is task directories in Harbor's format under `examples/officeqa/utils/benchmark/` (with its
  `prepare.py`, `judge.py`, `task-info/`, splits, `data.json` and seed adapter): run `prepare.py` again. The agents read
  each task as the row they always read, so prompts are unchanged.

- More task sets are task directories in Harbor's format, under each example's `utils/benchmark/` with its
  `prepare.py`, `judge.py`, `task-info/` and splits; their configs read each task through `data.view` as the row they
  always read, so prompts, records and learning material are unchanged (`hermit.task.directory.write_task` writes
  one). `examples/claude_subscription/`: its nine tasks, judge, splits and task-info moved to `utils/benchmark/`.
  `examples/aspire_robosuite/` and `examples/libero/`: their launchers run `utils/benchmark/prepare.py`;
  `sim_service.py` and `stage_docs.py --tasks` take the task directories.
  `examples/robodojo_sim/`: its launcher runs `utils/benchmark/prepare.py`; `dojo_service.py --tasks` takes the task
  directories.
  `examples/servelearnbench/`: run `utils/benchmark/prepare.py` again (`windows.py` and `windows.json` moved there
  too).
  `examples/clbench_database/` and `examples/clbench_poker/`: run `utils/benchmark/prepare.py` again (`task-info/`
  moved there too).
  `examples/agentdyn/` and `examples/agentdojo/`: prepare each protocol again under `utils/benchmark/data/` (each
  writes `tasks/`, `cases.txt` with every case in its order, the splits and the manifest, whose `tasks_sha256` is still
  that of the rows as JSON lines, as `DATA.md` lists them); `report.py` and `compare.py --tasks` take a protocol's
  `tasks/`.

- Tasks and environments are packages of their own beside the agents: `hermit/environment/` (moved from
  `hermit/agent/environment/`) and `hermit/task/` (from `hermit/task.py`: `Task` with
  a public half the agent is handed and a private half only the judge reads, `Benchmark`, the verifier). `RunOutput`
  and `load_callable` live in `hermit/common.py`; every name importable from `hermit.task` before still is. Tasks and
  agents never import each other (`tests/core/test_layers.py`).

- One agent abstraction (#111, [agent layers](docs/framework/agent-layers.md#from-the-one-agent-refactor)): where an
  agent works is an environment given with each call. `BaseAgent.run(prompt, environment=..., tools=, session=,
  roles=)` replaces `run(prompt, workspace=, limits=)` (a path is a `Local` environment), and a CLI Base Agent
  refuses `isolation`, `sandbox` or `container` given as settings (use `Sandboxed(path, sandbox=...)` or
  `Container(path, settings=...)`). A single model call is Layer 1: `Direct(settings, model)` in
  `hermit.agent.model.direct` returns a `Reply`, and `make("direct")` is refused. `hermit.agent.base.container` is
  now `hermit.environment.docker`. A run whose acting
  agent does not take what its method needs of an adapter (`supports` against `evolver.yaml` `needs`) is refused
  before it starts.

- One sandbox design replaces every earlier sandbox mode ([design](docs/developer/sandbox-design.md)); no old
  configuration keeps working, and an old key fails with where it went:

  | Old | New |
  |---|---|
  | `sandbox.profiles.rollout` (`read`, `write`, `mask`, `env`, `network`, `allow`, `packages`) | `environment` (`read`, `write`, `env`, `network`, `allowed_hosts`, `packages`, `resources`); no masks: a declared path may not hold the data, the judge or the runs |
  | `sandbox.profiles.rollout.enabled: false` with the agent's `isolation: container` | `environment.image` (+ `environment.container`) |
  | `sandbox.profiles.rollout.enabled: false` for a pipeline that starts containers itself | `environment.runner: host` |
  | `sandbox.network`, `sandbox.allow`, `sandbox.env` (the learner's) | `sandbox.evolver.allowed_hosts`, `sandbox.evolver.env`; the learner's model key variable and provider host are passed in by themselves |
  | `sandbox.read` | `evolver_access.environment` |
  | `sandbox.profiles.tool` | a task's declared tool runs with `environment`; a template's in a strict sandbox |
  | `evolver.params.hide`, `HidingSandbox`, masks | removed: every sandbox is an allowlist |
  | `sandbox.audit: files` | removed; the launch records and the proxies' logs remain |
  | `spec.SANDBOX_ENFORCE` | `check_spec(..., enforce=...)` |

- The learner works in `/w` (`/w/adapter`, `/w/material`, `/w/task-info`, ...): its prompt names the workspace
  relative to `/w`, and the tools it calls resolve the paths it names. Every sandbox shows the Python environment
  the framework runs in as installed (`hermit-harness[sandbox]` adds numpy, pandas, scipy and torch), never an
  editable install's checkout; `sandbox.hide` covers a module of it in every sandbox but the judge's.

- An existing Harbor config (#105): HermitCodex is the default acting agent, in place of Harbor's own Codex; Codex on
  the ChatGPT sign-in is `login: chatgpt` with the CLI's model name (`codex_login` is gone), and Harbor's own `codex`
  and `claude-code` are given no sign-in of the user's (the subscription runs with `cli: claude` and `login: claude`);
  a trial of a CLI of Hermit's table needs `web_search` set (OfficeQA's `gepa/run_codex_harbor.yaml` sets it), and one
  that passes a key runs only on Harbor's local Docker environment; `verifier_timeout` defaults to `agent`, and a
  verifier that left no reward Harbor could read is the agent's 0. An OfficeQA Harbor task set built before needs
  building again (its judge reads HermitCodex's `agent-codex.jsonl`), and a dataset lock written before needs writing
  again when a task file's mode was other than 644 or 755 or a task holds a link.

### Added

- Sandboxes on macOS: `sandbox.backend: auto` selects Seatbelt (`/usr/bin/sandbox-exec`) there, with the grants, the
  environment filtering, the network modes and the launch records bubblewrap has on Linux. A run that asks for
  `memory_mb` or a GPU is refused. What else differs: [Native macOS
  execution](docs/guides/sandbox.md#native-macos-execution).
- WorkBuddy v1.0 Code, Office, Web and Security integrations, with pinned releases, baseline configs, scalar
  learning feedback and the complete 60-task Security view (51 single-step and 9 two-step tasks) using native
  scorers.
- Multi-step tasks in a task's Harbor environment: one environment across the steps, each step verified before the
  next agent phase, per-step rows scored by their own verifier result, streams kept whole by Trainer chunks and
  `run_tasks`; a step called on its own through `run_agent` ends `stream_order` (unscored).
- OpenCode 2.2 sessions in remote task environments, using a provisioned release binary, workspace adapter
  deployment and session-database usage accounting.
- [DTAP](docs/recipes/dtap.md) (DecodingTrust-Agent Platform): its tasks run by DTAP's own runner, agent backend and
  judges, with an EvoSafe or SHE bundle around every MCP call and, new for a bridge to offer, on the tool descriptions
  (`on_tool_descriptions`). The finance protocol uses the EvoSafeHarness release's splits, direct attacks included.
- EvoSafe can follow the release's search (`role_prompts: source`; [how](docs/methods/evosafe.md#the-releases-protocol)):
  its role instructions, seed bundles, a review a bundle must clear, repairs after a failed smoke stage, a gate on
  reworded attacks, and `ctx.query_model`, a hook's own question to the frozen victim. Defaults are unchanged. A case with
  `threat_model: direct` has no user task and counts in attack success only, in EvoSafe and SHE.
- SHE: `use_task_info`, `evolve_request_max_chars`, `patch_retries`, `auditor.reuse_verdicts` and `stop_on_outage` (a round
  in which most TRAIN episodes failed ends the search instead of reaching its selector), all off by default.

- [Harvey LAB](docs/recipes/harvey_lab.md) adds the legal benchmark's 2,010 tasks, a reproducible 300-task subset
  of them with training, validation and test splits, Codex and Claude Code baselines, and separate Harbor
  verification with LAB v1.4.0 rubric grading. `utils/splits/heldout.txt` lists the 1,856 tasks an adapter trained
  on the subset can be evaluated on.

- RAX ([arXiv:2610.22496](https://arxiv.org/abs/2610.22496), `docs/methods/rax.md`): the `rax` template (RAX's skill
  library: `INDEX.md` and `skills/<slug>/` with `SKILL.md`, `code/` and `evidence/`, checked by RAX's own
  `validate_tree`), the `rax` Evolver (RAX's merge of each session's library merges into the adapter, no model), and
  RAX's exploration session as task functions (`hermit/agent/evolver/methods/rax/actor.py`: RAX's start prompt and
  workspace, RAX's MCP bridge to its frontend on the host, its relaunch policy as a Claude Code Stop hook, the
  library's clone and RAX's `skill_library_merge`). RAX's library code is vendored unchanged with its license.
  `examples/libero/rax/`: LIBERO's forty tasks on RAX's LIBERO-PRO backend (its host service, judge and formal
  batch), with disjoint train, validation and test splits, a smoke and the paper's protocol.
- `examples/searchqa/`: SearchQA in the SkillOpt paper's setting (its 400/200/1,400 split by SkillOpt's published ids,
  direct chat in one turn with SkillOpt's own prompts, its exact match), with SkillOpt at the paper's hyperparameters:
  GLM 5.3 Flash acting and GLM 5.3 learning, or GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`).
- CaP-Agent0 (CaP-X, arXiv:2603.22435; capgym/cap-x at acac62f): the `cap-agent0@1.0` template (the skill
  library, `skill_library.py`, rendered by its context tool and checked against the cap-harness engine's program
  rules), the acting agent `hermit.agent.evolver.methods.cap_agent0.actor:CapAgent0Actor` (cap-x's trial loop on the
  engine: the multi-turn loop replayed per turn, the Visual Differencing Module, the parallel ensemble; every call one
  `Direct` call), and the `cap_agent0` Evolver (cap-x's library compile, `setting: paper` for the paper's single
  pass, `setting: continual` for a synthesis after every step with validation-based selection), with cap-x's pure
  functions and prompts copied verbatim. `examples/libero/cap_agent0/`: one task row per trial on LIBERO-Pro
  (`rows.py`), the paper's pipeline (`paper.yaml`) and the continual setting (`continual.yaml`), smoke configs.
- `examples/hotpotqa/`: HotpotQA's distractor setting on the GEPA paper's questions (its artifact's 150/300/300 draw),
  exact match, with the paper's feedback for the benchmark and GEPA: GLM 5.3 Flash acting and GLM 5.3 learning, or
  GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`).
- RHO (`evolver.name: rho`, [arXiv:2606.16458](https://arxiv.org/abs/2606.16458); `docs/methods/rho.md`): HELIX's
  reflective evolution of a multi-file robot policy repository, one generation per training step, with HELIX's own
  code (helix-evo 0.4.0, pinned in the `rho` dependency group) called at its seams: the instance-level Pareto
  frontier, the parent selection, the stratified minibatch sampler, the acceptance criteria and the mutation prompt.
  A coding-agent mutator session edits the parent's repository with a simulator workspace per training task on its
  training seeds; the child is gated on the paired minibatch, then on the staged validation. The `rho` template is the
  repository (`solver/main.py` `run(task)` and its modules), bundled into one cap-harness program, which the acting
  function (`hermit.agent.evolver.methods.rho.policy:run`) hands to the engine's judge: one run per episode, no model.
  `examples/libero/rho/` runs the paper's two lanes on LIBERO-Object, -Goal and -Spatial (1,290 training and 210
  validation instances, seeds 51-93 and 94-100) and tests on LIBERO-Pro's 60 swap and task perturbations of the three
  (seeds 1-50); `rows.py` writes its rows and splits. The cap-harness judge gives a row with `diagnostics: true` the
  runs' evidence as `side_info` (each seed's outcome and call trace); other rows are scored as before.
- `examples/musique/`: MuSiQue-Ans with the paragraphs the dataset gives (150/300 questions of its training set, its
  whole development set of 2,417 as the test), its official exact match and F1, with GEPA: GLM 5.3 Flash acting and
  GLM 5.3 learning, or GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`).
- `examples/terminal_bench_2_1/`: Terminal-Bench 2.1, the Harbor hub's `terminal-bench/terminal-bench-2-1` at its
  revision 6 (Terminal-Bench 2.0's 89 tasks, 29 of them changed, 24 in what the agent or the verifier sees), prepared
  and locked by `python -m hermit.harbor.dataset prepare` as it is, each task with its own time limit. No-adapter
  baselines and the AHE Adapter in Terminal-Bench 2.0's protocol (ten iterations over every task's rollouts #1 and #2,
  every adapter tested on #3 and #4) cover Codex and Claude Code. Nothing outside `examples/` changes but the
  benchmark's place in the example tests and the docs' lists.
- [LIBERO-Pro comparison](examples/libero/README.md#results) on 600 saved episodes, with the protocol, model costs,
  simulator counts and a script to check the episode records.
- The Freehand acting agent runs its released bash harness and editable transcript in a Harbor task environment.
  The [Terminal-Bench 4.0 example](examples/terminal_bench_4_0/README.md) pins the dataset and includes a five-round DeepSeek V4.1 Flash baseline.
- The AHE-Beta Adapter (AHE-Beta, arXiv:2611.24924, `examples/ahe_beta_adapter/`, `docs/methods/ahe_beta_adapter.md`):
  AHE-Beta's requirement-centered harness evolution confined to a Codex adapter. `utils/user.py`'s `UserCodexAgent`
  (a `CliAgent`) runs one Codex session in each task's Harbor environment while a simulated user, written against
  `simulate(task, agent, workspace, params)`, talks to it through Codex hooks and a root-owned bridge (messages while it
  works, follow-ups, interrupts, then a verdict); `utils/ahe_user.py` puts AHE-Beta's own simulator behind it, its
  model reached through Hermit; `utils/judge.py` scores the verdict the host kept; `prepare.py` turns an AHE-Beta
  cohort into a run whose learner never reads a persona. AHE-Beta's own demand and delivery Evolver (Gitea,
  OpenAgents) is in `delivery/`: its controller and worker run in the run's sandbox; run end to end once (a U4 round
  on the paper's models, its delivery bound for the next round), not evaluated.
- RATs ([Playful Agentic Robot Learning, arXiv:2606.19419](https://arxiv.org/abs/2606.19419)): the `rats` template
  (RATs' skill library and its play state, with a check of the library's records and code), the RATs actor
  (`hermit.agent.evolver.methods.rats.actor:RatsActor`), which runs RATs' own `scripts/run_rats.py` on one row in
  RATs' Python environment, in a bubblewrap sandbox of its own, its model calls metered on the host, and the `rats`
  Evolver, which checks and applies the library and state a play iteration hands back. `examples/libero/rats/`:
  play as training (50 iterations), the original LIBERO as validation (less play's bootstrap task, init states
  43-49), LIBERO-PRO as test (the paper's Table 1, 600 trials, scored on LIBERO's own check; and all eight suites in
  all 50 init states), each split its own config, with `launch.sh` and `serve.sh` for RATs' vision services (started
  with no key; GraspGen's requests that would unpickle refused) ([RATs](docs/methods/rats.md)).
- [BrowseComp, DeepSearchQA and WebShop](examples/web/README.md) for Codex, evaluation only: OpenAI's and Google's graders
  with a model judge of your choice, and Princeton's simulator behind a socket with one session per rollout.
- [AIME](examples/aime/README.md) for Codex and Claude Code. MathArena's 2025 and 2026 papers, scored by exact integer match.
  Each year runs separately with four attempts per problem.
- `examples/officeqa_harbor/`: OfficeQA as Harbor's task set (harbor-datasets' `datasets/officeqa`, pinned) in the
  OfficeQA paper's evaluation: each question in its own Harbor environment, the paper's agent prompt, the final
  message's `<FINAL_ANSWER>` scored by the paper's `reward.py` (the OfficeQA repository's at its commit) at a 0.0%
  relative error, with 0.1%, 1% and 5% recorded. A Codex event stream must show a completed final reply. The agent
  uses a network allowlist and the verifier runs offline. No-adapter baseline configs cover Codex and Claude Code.
- [MATH-500](examples/math500/README.md) for Codex and Claude Code. 500 problems with four attempts each. A fresh session grades
  the full final message on the same subscription by default.
- `examples/swebench_pro_v2/`: SWE-bench Pro V2 (642 tasks of 11 repositories, Scale AI's release v2.0.0) as the
  release's own Harbor task directories, pinned by `utils/registry.json` to the release's commit, graded under the
  release's locked protocol in each task's Harbor environment: once the agent stopped, its change of the repository is
  collected as `model.patch` (what Hermit's deployment of an adapter writes left out) and applied in a fresh container
  of the task's image, where the release's verifier runs (`utils/patches.py`); a change that could not be collected is
  no score (`utils/judge.py`). The HARD-51 subset is a split of its own.
  No-adapter baseline configs cover Codex and Claude Code, and test an adapter trained elsewhere, frozen.
- [LiveMathBench](examples/livemathbench/README.md) for Codex and Claude Code. 100 English questions from the 202505 release.
  A fresh session uses the OpenCompass prompt on the same subscription by default. Complete runs support G-Pass@k.
- `examples/deepswe/`: DeepSWE v1.1 (113 long-horizon engineering tasks, the Harbor hub's `datacurve/deep-swe-1-1`,
  pinned) graded as DeepSWE grades it in each task's Harbor environment: the agent's commits collected as `model.patch`
  and applied in a verifier container of their own. What Hermit's deployment of an adapter writes is left out of the
  collected commits (`utils/patches.py`), and a grader's crash (reward -1) is no score (`utils/judge.py`). No-adapter
  baseline configs cover Codex and Claude Code, and test an adapter trained elsewhere, frozen.
- `hermit convert` names the adapter's folder and files as a deployment does: a Claude Code plugin prints, from a
  `SessionStart` hook, where its embedded adapter is and the files no export connects (the list a deployment's
  context gives); Codex, Pi and Hermes plugins list those files under `unnamed_files` in the result and their README.
- A test that training deploys an adapter into a task's workspace as `hermit deploy` does, file for file on every
  host, the tools' server entry aside (calls approved; the session's own tool server for a host that cannot start it).
- Task directories in Harbor's format as a task set (`data.tasks: <directory>`, `data.rollouts`), read without Harbor
  (`hermit/task/directory.py`), with their own verifier script run in the judge's sandbox (`judge: {path:
  hermit.task.verify, name: script}`: `/tests`, `/logs/verifier/reward.txt` or `reward.json`, and `feedback.txt`).
  The task sandbox is built from an `EnvironmentSpec` by the bubblewrap backend (`hermit/environment/spec.py`,
  `bwrap.py`), which refuses a task that asks for more network or memory than the run's environment gives.

- RoboDojo-Sim (`examples/robodojo_sim/`), a first implementation (its smoke run on the real simulator; no
  training run yet): its forty-two tasks with a Codex session writing a program that controls the robot,
  evaluated by RoboDojo as an XPolicyLab policy whose server runs the program in a sandbox with no network and no
  access to RoboDojo's checkout; development and held-out layouts in different layout sets; the prompt-only template
  with the built-in Codex Evolver. The ASPIRE example's simulator service separates its seed rules from what it runs
  (`_validate`, `_launch`), which this example's service replaces.
- LIBERO (`examples/libero/`): LIBERO's Object, Spatial, Goal, Long and LIBERO-90 suites and LIBERO-Pro's `_swap` and
  `_task` perturbations as tasks of ASPIRE's harness, on the Robosuite example's engine, which now takes a task row's
  `benchmark` and with it the venv, the init mode (`seeded` for LIBERO), the environment and the docs page; the
  `aspire` method's configs, and `prompt_only`'s with a method-neutral acting prompt. The Robosuite example's launcher
  runs another method folder's configs (`ASPIRE_METHOD`).
  The task sandbox of both examples is shown ASPIRE's docs as `launch.sh` stages them outside the checkout
  (`agent.params.aspire_docs`), without what names ASPIRE's worked programs, instead of the checkout's own pages.
- GPUs in the bubblewrap sandbox: `environment.gpu: [<N>, ...]` shows those NVIDIA GPUs (the N of `/dev/nvidia<N>`) in
  the task sandbox and its tools' and judge's, with what CUDA and EGL read to find them (the driver's devices and,
  read-only, `/sys/devices`, `/sys/bus/pci`, `/sys/module/nvidia(_uvm)`), and no other GPU's device (their `/sys`
  entries stay readable); inside they count from 0. `Sandbox(gpu=...)` for a sandbox a task starts itself. Without it,
  as before, a sandbox has no GPU (EGL renders in software where Mesa is installed).
- Pi as a CLI Base Agent (`pi`): the acting agent `agent.base: pi` and the `pi` Evolver run Pi 1.5's `--mode json`
  in its own home, offline, with a model reference as Pi's `models.json` provider (the key as `$VARIABLE`); the
  call's tools are an MCP server offered directly; a failed request fails the session although Pi exits 0. Pi takes
  no roles and has no web search; `image_input: true` declares a bound model that takes images. `hermit deploy
  --host pi` declares the adapter's tools `exposure: direct`, with a 120 s timeout.
- mini-swe-agent as a CLI Base Agent (`mini-swe-agent`): the acting agent (`agent.name` or `agent.base:
  mini-swe-agent`) runs one task through mini-swe-agent 2.4.6's Python API in a process of its own, whose JSON
  events are the stream; a model reference is called through litellm with the key passed per request, and the
  agent's commands get only `env`. The call's tools are one bash command, `hermit-tool`. `hermit deploy --host
  mini-swe-agent` writes `mini-swe-agent.yaml`. Installed with the `mini-swe-agent` extra.
  [Tutorial](docs/tutorials/mini-swe-agent.md).
- OpenCode as a CLI Base Agent (`opencode`): the acting agent `agent.base: opencode` and the `opencode` Evolver run
  OpenCode 2.2's `run --format json --standalone` (a server of the session's own, never its shared background
  service) in its own home and XDG folders, with no update, catalog or download requests. It runs a model reference
  only, as OpenCode's provider `hermit` (the key as `{env:VARIABLE}`, chat completions); what the session must hold
  (the provider, the permissions, no sharing) is its inline config, which outranks a workspace's `opencode.json`;
  the call's tools are an MCP server offered directly (not through code mode). Whether its provider could not serve
  is read from OpenCode's own error type (`provider.rate-limit`, `.internal`, `.transport`, `.timeout`), so the
  acting agent runs such a task again. Its usage counts the model calls of its compactions, which its stream leaves
  out, from its session's totals. OpenCode takes no roles and has no web search. `hermit deploy --host opencode`
  writes `AGENTS.md`, the project's `opencode.json` and `.opencode/skills`.
- DeepSeek Harness as a CLI Base Agent (`dsh`): the acting agent `agent.base: dsh` and the `dsh` Evolver run DeepSeek
  Harness 0.2.2-rc.1's `dsh --profile headless --json` in its own home, with a model reference as its `llm-pi-ai`
  provider (the key by its variable's name); the call's tools are an MCP server; a run with no completed end, or whose
  tools did not start, fails even when `dsh` exits 0. DeepSeek Harness takes no roles and no login;
  `agent.dsh.permission_mode` picks its own sandbox; `image_input: true` declares a bound model that takes images;
  `web_search: true` gives web fetch only unless the model is reached through DeepSeek's API on `DEEPSEEK_API_KEY`. The
  MWM and RRSI Adapter Evolvers refuse `evolver.params.backend: dsh`. `hermit deploy --host dsh` writes the adapter's
  tools, with a 120 s timeout, in a patch layer, `.dsh/hermit.patch.yml`, which a session loads with `--patch`.
- Hermes Agent as a CLI Base Agent (`hermes`): the acting agent `agent.base: hermes` and the `hermes` Evolver run Hermes
  Agent 0.19's `hermes chat -Q` in its own home, with a model reference as its config's provider `hermit` (the key by
  its variable's name; chat completions, else the Messages or the Responses API). `chat -Q` prints only the reply:
  hermit's Hermes plugin, copied into the home, writes each hook Hermes fires (requests with their reasoning, tool calls
  and usage; failed requests with Hermes's own classification; tool results; the turn's end) as the session's JSON
  stream, `agent-hermes.jsonl`. What Hermes reaches besides that model is off (its auxiliary tasks go to the same model;
  no fallback provider, tirith download, update check, models.dev catalog, memory or skill nudges), and the reply is the
  model's own (no verifier footer). The call's tools are an MCP server Hermes waits for; a session whose first request
  lacks them, whose context file Hermes's prompt-injection scan refused, or that reached Hermes's turn limit
  (`agent.hermes.max_turns`), fails although Hermes exits 0; only Hermes's classification of a failed request (rate
  limit, overload, server error, timeout) makes it unavailable. A kept home (the Evolver's) holds only Hermes's
  sessions, hermit's ledger and the logs between calls, and the Evolver's sessions are given no folder's `AGENTS.md`
  (Hermes's subdirectory hints off). Hermes takes no roles, no login, no web search and a prompt of up to 120,000 bytes
  (one argument). `hermit deploy --host hermes` writes the context to `.hermes.md` (Hermes's first project file),
  `.hermes/skills`, and `.hermes/hermit.config.yaml`, the part of Hermes's own config the tools and skills need (Hermes
  has no project file for them). The MWM and RRSI Adapter Evolvers refuse `evolver.params.backend: hermes`; the AHE
  template lists its hooks in `.hermes.md` to run by hand, as for Pi.
- Models in sandboxes as Harbor's agents get theirs: each sandbox gets its models' key variables and provider hosts
  (an isolated network becomes an allowlist) and forwards a model meter on the loopback; what a run keeps (the
  learning material, the step records, the adapter) is scrubbed of key values (`hermit/redact.py`). The allowlist
  proxy goes out through the host's own proxy when it has one.
- `judge.mode`: `host`, `shared` (in the task sandbox after the agent, `judge.tests` shown to it alone) and
  `separate` (a fresh sandbox holding the paths `judge.collect` names, copied through a sanitized archive).
- Sandbox resource limits (`resources`: memory, file size, CPU time), environment-variable patterns (`MWM_*`), and
  `Sandbox.view` for a method's own view of the run's sandbox.

- Benchmarks through one protocol: `agent.name: harbor` runs any task set in [Harbor](https://github.com/laude-institute/harbor)'s
  format (`task.toml`, `environment/`, `tests/test.sh` writing the reward) as the acting pipeline. One rollout is
  one Harbor trial: Harbor starts the task's container, installs the acting agent (Codex by default, with the
  adapter deployed into the container as `hermit deploy` lays it out: context, skills, roles, hooks), runs the
  instruction and the task's own verifier; `judge.path: hermit.harbor.judge` reads the reward. A multi-step task
  (one environment through many steps, each with its instruction and verifier) is a stream: a driver keeps the
  environment between the Trainer's steps so a learner acts between them, and `harbor run` evaluates the whole
  stream with a frozen adapter. `python -m hermit.harbor.dataset` downloads a dataset, indexes task directories
  into `tasks.jsonl` rows (per task, per rollout, per step), writes splits and a content lock. The container-side
  half (`hermit/harbor/harborside/`: the Codex agent, a scripted agent for smoke tests, the stream driver) runs
  under Harbor's own venv. A Harbor task set's pipeline runs on the host, the task's container being its sandbox.
- Harbor's benchmarks with Hermit's methods (#105). A benchmark of Harbor's registry plugs in as an example folder: a
  `utils/benchmark.yaml` holds the params its configs share and a `dataset:` block, from which
  `python -m hermit.harbor.dataset prepare` downloads the tasks outside the checkout and writes the `tasks` link,
  `tasks.jsonl`, the splits, smoke rows, the images' sizes and a lock (a patch of the download, such as LAB-Bench
  FigQA's, is the folder's only code); a baseline is `hermit eval`, a method `hermit train` and then
  `hermit eval --adapter final`. Every CLI of Hermit's but Hermes Agent (#107: the runner refuses it) acts in a trial,
  one HermitXXX class per CLI (Codex, the default, Claude Code, Pi, OpenCode, dsh, mini-swe-agent) over one executor:
  Hermit's side renders the session with the CLI's own Base Agent (its home, command and environment: Pi's and dsh's
  provider settings with the backends registry's `developer_role`, `effort: off` as no effort) against the adapter
  deployed as `hermit deploy` lays it out, and reads the trial's stream back with the same Base Agent (the reply,
  whether it was
  served, the plan's or the provider's refusal, the usage at the run's price). The answer-only agent
  (`acting_agent.cli: answer`) makes one model call from Harbor's process through an endpoint the runner serves, a
  model a CLI reaches (`model: {cli: ...}`) given in the benchmark file, each request one session whose refusal by the
  plan comes back at once (`plan_rerun: false`: the trial infra, run again once the plan allows, never the agent's
  timeout). The adapter's tools are served from this machine on the Docker bridge's gateway, each call logged; a
  per-task context is computed in the adapter sandbox; the adapter's notes come back after the session. The trial's
  log is curated where the methods' readers look in a log of Hermit's own sessions: the CLI's stream as
  `agent-<backend>.jsonl`, `task.md`, `prompt.txt`, `last_message.txt` and the hook audit at its top.
  [Benchmarks](docs/framework/task.md#benchmarks) has the whole of it.

  A key or a token reaches the container by its variable's name only (a secret's `$NAME` inside a value of
  `acting_agent.settings.env`, or a secret's value written there as it is, is refused); Codex's ChatGPT sign-in is a
  file of its home there (mode 600), removed once the session's copy-back took it, and the refresh it hands back
  becomes the shared copy only as a regular file of at most 64 KiB holding a later refresh of the copy's account,
  stamped at most a minute ahead of this machine's clock (an hour off Harbor's local Docker environment); a stream's
  step gets the copy at its turn. Codex and Claude Code run on the user's subscription (`login: chatgpt | claude`),
  each trial in the plan's slots and holds and noting the plan's usage (a multi-step task's steps take neither and
  note nothing: they run as their turn comes). A trial that is not the agent's result (infra: the host, the model
  provider, a session that never started) runs again in the runner (`agent.params.infra_retries`, default 2, each
  after `infra_wait_s`, default 300 s), unless its cause runs no better again (a disk gate that waited its time out, a
  provider's refusal of the run's configuration, a host failure past the trial's staging, whose session may have run);
  on a login, a provider that could not serve runs again `busy_retries` times over the trial, which `infra_retries`
  adds none to, and the plan of the answer agent's model that refused its request runs it again once the plan allows,
  not counted; one still infra gets no score from `hermit.harbor.judge`, so the run records a failed run
  (`judge_error`), counted in `hermit eval`'s `errors` and as 0 in its `mean_score`, and `python -m
  hermit.harbor.report` gives an eval's pass@1 over the trials that are the agent's result, and says when the eval did
  not finish (with a note when its rows were written after its summary). An adapter whose own deployment or per-task
  context fails on this machine is the agent's 0 (`adapter_failed`; a manifest that cannot be loaded is a failed run
  of the pipeline, as on `main`), unless this machine is seen to fail any adapter's staging there (a folder it cannot
  write, less than 64 MB free, the strict adapter sandbox not starting: infra); a trial's launch plan refused for
  what its adapter is (its tools beside `text_only`, dsh's MCP server name made of its id) is the agent's 0 too. A
  session the provider refused for the run's configuration (Codex's: such a 400 or 404, not retried) is infra
  (`model_rejected`), as the other CLIs' are; one it refused for the account's bill (a 402, an API account's quota or
  credit spent, a 429 for a spent quota, a Codex plan that refuses every session until someone acts) ends the run, as
  an API account's usage limit does; Codex's usage limit and lost sign-in are read from
  Codex's own notices, never from what its log quotes of the session's work. The judge scores the verifier's reward
  whenever the verifier gave one, a timeout or an agent error included, as Harbor's own job mean does. A lost sign-in
  (a Codex trial's, read from its stream, or a Claude Code trial's), an API account's usage limit, or its bill
  refused, ends the run (`LoginFailed`; trials that race on one copy for its refresh too, whose loser's refusal reads
  as a lost sign-in): `hermit train` resumes after its last finished step. A multi-step task's stream is each runner's
  own (`jobs_dir/streams/<task>__s<rollout>__<id>`) and is never resumed (a resumed `hermit train` loses a stream's
  remaining steps in that epoch); its steps run in order, each with its own launch plan and allowed hosts, so a split
  keeps their file order (`data.shuffle: false`), and a step out of its turn ends `stream_order`, as do the later
  steps of one that ended in any way before its driver was asked for it, which is then stopped, as the drivers of the
  streams a runner leaves unfinished are when it is freed or the process exits; a stream's next pass starts its
  driver once the earlier one has exited, and a step's log, curated while the environment stays up, never copies
  through a link the container swapped in. Startup refuses what every trial
  would: a login for another CLI, a sign-in or a key that is not there, no `web_search`, a loopback model, bubblewrap
  missing or unable to start the strict adapter sandbox, Harbor's retry on `login: chatgpt`, a secret in
  `acting_agent.env` (a name Harbor takes for one), a benchmark file whose `model` is a `<backend>/<model>` reference
  (it goes in the config's own `agent.params.model`), an answer agent's model a CLI reaches given in the run config,
  or one on a login with no sign-in there, and `trial_cache` (there is no trial cache). From the Terminal-Bench 2.1
  runs: a host failure (Docker's, a full `/tmp`) is infra and no trial starts while `/tmp` is short; the trial of a
  task whose name is longer than 32 characters is found; a `harbor run` past its wait budget is killed and its trial's
  compose projects, the verifier's included, are taken down by name.

  The framework's layers are used as they are: outside `hermit/harbor/` only Pi's and dsh's hosts change, their
  `prepare(serve_tools=False)` deploying for a caller that serves the adapter's tools, as the other hosts' already did.
  `hermit/harbor/FRAMEWORK_SUPPORT.md` says how the runner fits the framework's interfaces, what that costs, and what
  could become framework support.
- Five Harbor benchmarks as examples, to be handed to anyone with a Docker host
  ([Harbor benchmarks](examples/README.md#harbor-benchmarks)): Terminal-Bench 2.0, SWE-bench Verified, AlgoTune,
  Terminal-Bench-Science and LAB-Bench FigQA, each the registry's task set in a `utils/benchmark.yaml` (locked in
  `utils/dataset.lock`), a baseline config per profile (Codex with GPT-5.6-Luna on a ChatGPT login, Claude Code with
  Claude Haiku 5.5 on a Claude subscription) and the method whose paper's protocol fits it: the AHE Adapter on
  Terminal-Bench 2.0 in the AHE paper's in-sample protocol, trained on each task's rollouts #1 and #2 and tested on #3
  and #4, which no step ran, and on Terminal-Bench-Science in the same protocol; Terminal-Bench 2.0's final adapter,
  frozen, on SWE-bench Verified and Terminal-Bench-Science, against AHE's seed, as the AHE and RRSI papers test a
  harness on another benchmark; SkillOpt in its paper's protocol on AlgoTune, a trial scored 1 - 1/speedup so that the
  mean gives AlgoTune's harmonic mean (`utils/judge.py`), and on LAB-Bench FigQA, whose download is patched
  (`utils/patches.py`: the published tasks save the shuffle's seed where the agent reads it, which gives the answer
  away, and their verifier runs a script the agent can rewrite) and whose questions on a figure no training question has
  are listed for a second score (`utils/rows/`). A baseline config is `hermit eval`'s alone: the keys every config names
  for training are placeholders, its Evolver one that `hermit train` does not find; an eval's numbers are
  `python -m hermit.harbor.report`'s pass@1 over the trials that are the agent's result (AlgoTune's harmonic mean from
  `utils/judge.py`). `examples/conftest.py` keeps `python -m pytest` out of a prepared task set and a run's `runs/`, and
  `examples/.gitignore` keeps the task set's link out of git. Not run yet: the results tables are empty, and the configs
  were checked only on each benchmark's two smoke rows, with an earlier version of the Harbor runner (LAB-Bench
  FigQA's with the reworked one too, before its last review fixes).
- A test workflow (`.github/workflows/tests.yml`): a pull request runs the test groups it touches
  (`pytest --changed`); main, a daily schedule and a manual run run the whole suite.
- Claude Code on the user's subscription, acting and learning, with no API key
  ([guide](docs/guides/claude-subscription.md), `examples/claude_subscription/`). `login: claude` signs a session in
  with the token of `claude setup-token` in `CLAUDE_CODE_OAUTH_TOKEN`; nothing else may pay (an inherited or a
  workspace's API key, key helper or base URL is dropped and blanked) and no credential is copied or kept: a sandbox
  gets the token by name for the call that runs a session on the login (not for its other commands, nor for its
  judge) and `api.anthropic.com` on its allowlist. Right after each session the token's value is replaced by its name
  in what the session left (its stream, its stderr log, a kept home's transcripts), since a command of the session can
  read it from a parent process. Its sessions share a plan under `~/.cache/hermit/claude-login/plan/` as Codex's do:
  `PAUSE`, `MAX_USED`, `SLOTS`, each window's report, a hold and a rerun on a refusal, and a hold after a session that
  drew usage credits unless `usage_credits: true` (which also lets a session past a credits hold another run wrote). A
  Claude Code session outside a container (in the task sandbox, or with the pipeline on the host) has an empty
  directory of its own in place of the plan's (a nested bubblewrap): its commands can neither change nor lock the plan.
- Claude Code in a Docker container of its own, as Codex (`environment.image` for an acting agent, `isolation:
  container` for `llm: {cli: claude}`): `docker/claude/` builds the image from the machine's own Claude Code, and the
  container gets the network, the egress proxy, the mounts and the limits Codex's gets. Claude Code's own sandbox runs
  inside, as Codex's workspace-write sandbox does: the session's commands have a process namespace of their own, no
  network and writes to the workspace and `/tmp` only, set in the last `--settings`, which no project settings file can
  widen, and the session's own file tools may not edit its Claude Code settings (a hook written there would run
  outside the sandbox). The login's token goes to Docker by name and to Claude Code on a file descriptor, out of every
  environment in the container; the image's CLI is execute-only, so the kernel keeps its memory and descriptors from a
  hook or server beside it; the plan stays with the process outside. Before the first session the agent checks the
  image's Claude Code (2.1.318 or later) and that its sandbox starts there, and `hermit check` does not ask for the
  machine's own `claude`. An adapter's tools reach a Claude Code session in a container from the session's tool server,
  as they reach Codex's.
- `llm: {cli: claude, ...}` and, for acting pipelines, `agent.model: {cli: ...}`: a CLI as the model of code that calls
  a chat API. Each request is one session in a bubblewrap sandbox of its own (`isolation: sandbox`, the default, as for
  `cli: codex`) or in a container (`isolation: container`); a Claude Code session has no tools and can only reply.
  `hermit check` and `train` check a run's logins. On a machine without bubblewrap (and `sandbox.enforce: required`)
  such a sandbox is refused before anything starts (Codex's too, which failed at its first call).
- Harness² with Claude Code as the acting agent: Claude Code runs the same `harness2-codex` tree in its own places
  (`CLAUDE.md`, `.claude/skills/`, `.claude/agents/`, `.claude/settings.json`), and the editors read its event stream in
  upstream's grammar (`harness2_upstream/render.py`: every tool's call and result, what a hook printed, a background
  sub-agent's notices; the login's token replaced by its name there, in a deliverable and in the kept execution logs).
  Working Claude Code sessions print their hook events (`--include-hook-events`). An execution whose session failed
  still scores 0, and `harness2.json` and `scores.jsonl` say why. `setup()` refuses a variable in
  `evolver.params.env` that would pay instead of `login: claude`, and Codex editors take `plan_dir`,
  `plan_max_wait_s` and `usage_credits`.
- OfficeQA's third column: Claude Haiku 5.5 with no skill, acting in Claude Code on a Claude subscription, one
  container per session as in the luna column (`skillopt/run_claude_haiku.yaml`: 0.599 before the one sandbox design,
  0.616 after it).
  `harness2_stream/run_claude_haiku.yaml` sets up the Harness² stream to act and learn the same way
  (`slots_claude.yaml`; `launch.sh` refuses a missing token, pins one Claude Code for the editors, and for an executor
  outside a container also for it, and a resumed run keeps its pin); it ran on the stream's first two questions,
  without containers, not in full.
- The OPRO method (Yang et al., ICLR 2024, arXiv:2309.03409): the `opro` Evolver on the `prompt-only` template, one
  OPRO step per training step, with the authors' meta-prompt verbatim; the optimizer is the run's `llm`
  (`docs/methods/opro.md`). OPRO on OfficeQA: `examples/officeqa/opro/`, in the GPT-5.6-Luna setting.
- ASPIRE (arXiv:2607.00272) as a method, with its three roles as Codex sessions given ASPIRE's own prompts: the
  `aspire` template (a skill library of Markdown entries rendered whole as the actor's context, every snippet checked
  under the CaP program rules, no privileged access) and the `aspire` Evolver (the coordinator: an agent Evolver with
  ASPIRE's guide that repairs graded entries, verifies proposals with `run_agent` on the task's verifier row, and
  chooses the next task through `StepResult.next_tasks`), with `examples/aspire_robosuite/`: the fix-loop subagent,
  its evolutionary search and the verifier as the Codex acting agent in the task sandbox, which reaches ASPIRE's robot
  execution engine through a simulator service on the host (the sandbox has no GPU) that holds its seed rules; the
  judge runs Stage 2 on the host.

### Changed

- A relative `dataset.registry_path` of a benchmark file (`python -m hermit.harbor.dataset prepare`), outside a git
  registry, is the benchmark file's folder's, as `dataset.data` is; before, it was the working directory's.
- A chat request through a CLI session follows a stated contract, on Codex as on Claude Code: what a session cannot do
  (tools, sampling, non-text parts, another model) is a 400, not dropped; `max_tokens` is accepted and said not to apply
  (`unapplied` in the reply); `llm.unapplied` accepts a named field going unapplied.
- RRSI's analyst, digesters and critic, AHE's Evolve Agent and Agent Debugger and MWM's learner run on the Evolver's
  CLI, `codex` or `claude`; Harness²'s Claude channel takes a login.
- Claude Code's prompt goes on stdin, so a prompt starting with `-` is no option, and a line break keeps one starting
  with `/` from being run as a CLI command.
- Outside a container (in the task sandbox, or with the pipeline on the host), a task's data mounted inside a Claude
  Code workspace is bound there by a nested bubblewrap (a real read-only directory, as in a container), not linked: a
  search that walks the tree (`grep -r`, `find`, Claude Code's Glob and Grep) does not follow a link. A rollout's
  record says which (`pipeline_extra.mounts`), and a machine where bubblewrap cannot do it links them with a warning. A
  working session's reply is its whole final message, not only its last text block: a message the CLI continued past
  its output limit is joined where it was cut, and text before the harness's own message (a Stop hook that sent the
  model back to work) or before a result that closed an earlier turn (a background sub-agent's hand-back) is left out.
- Every Claude Code session Hermit starts is denied the tools whose work outlives it or reaches past it
  (`RemoteTrigger`, `CronCreate`, `CronDelete`, `CronList`, `ScheduleWakeup`; `ListAgents` and `SendMessage`, the user's
  other Claude sessions), with web search's in one `--disallowedTools` list.
- A plan's hold (a refusal, or a session on usage credits) lasts to its own end: a later report from a session that
  started before it no longer lifts it, and a later refusal that names an earlier reset no longer shortens it (Codex's
  plan as well).
- On a login, a chat client waits out the plan with its session (its `timeout` is extended by `plan_max_wait_s`)
  instead of hanging up, retrying and failing the call; a session past its clock answers 504 with
  `x-should-retry: false`, which the client honours; a streamed error keeps its `hermit_login_failed` code (Codex's
  route as well).
- The Claude Code Base Agent itself refuses, for every session, an effort outside the CLI's levels (it would warn and go
  on at its default), `login: claude` without a model name (the CLI's default differs by sign-in), and `output_format:
  json` on a login or a session that only replies (the payer, the plan's report and the reply are read from the event
  stream). `instructed()` is part of the Base Agent interface (a caller's instructions in the agent's own place).
  `hermit check` and `train` warn of an acting agent on `login: claude` that runs on the host (its sessions unconfined)
  or in a task sandbox with `environment.network: public`, and of Claude Code with no login where it signs in with a
  copy of the user's own login (a learner; an acting agent on the host or in a container).
- What every session would refuse is refused before the first one, wherever the agent runs (the task sandbox, a
  container, the host): when the config loads, a CLI acting agent's login that is not its CLI's own (Codex's or
  Claude Code's, either way), a login with no model name or with a reference, an effort Claude Code does not take, a
  login's plan setting given beside the model's name (it belongs in `agent.<base>` or `evolver.<base>`), and an
  `environment.env` or `sandbox.evolver.env` pattern that would take the Claude login's token into a whole sandbox;
  when `check` or `train` starts, an agent Evolver's login that is not its CLI's, or `login: claude` with no model.
  A `plan_dir` given as `~/...` or a relative path is one directory for every worker (resolved where it is given).
  A Claude Code session in the task sandbox whose plan a nested bubblewrap cannot cover is refused while
  `sandbox.enforce` is `required`.
- The tests are in groups: `tests/core/` for the framework and `tests/methods/<name>/` for each method
  (`tests/README.md`). `python -m pytest --changed` runs the groups the branch touches since `origin/main`
  (`tests/selection.py`: the core group for every change but documentation, a method's own files its group, a
  shared layer every group); the header says which groups ran and why. Tests that run an agent CLI installed on the
  machine are marked `integration` and run only with `--integration`. Tests another test already covers were
  removed and tests that repeat one setup share it: the full suite runs in about half the time.
- The CLI Base Agents share one runner, `CliAgent` (`hermit/agent/base/cli.py`): what differs per CLI (its command,
  its home, how its event stream is read) is its subclass's hooks, and `CLIS` names every CLI. `codex` and `claude`
  behave as before; a new CLI is one subclass.
- `Usage` gains `unreported_calls`, the calls whose tokens a CLI did not report (DeepSeek Harness's and Hermes Agent's
  readers set it): a usage that has any keeps an unknown cost, not the price of the tokens reported.

### Fixed

- A ChatGPT login whose files are gone when a session is prepared (both the user's login file and the run's shared
  copy; `hermit train` checks them only at its start) is a lost sign-in: it raises `LoginFailed`, so the run ends
  whether a rollout, a chat endpoint (which answers 401 with the code `hermit_login_failed`) or the Evolver's own
  session meets it, a method's `except Exception` included, instead of each task and step failing the same way. A
  login file there that could not be read stays a failure of that session. A container worker takes a relative
  `login_root` or `CODEX_HOME` as preflight did.
- A rollout that failed on this machine (an `OSError`: `host_failed`) keeps what its agent said it spent, as the other
  failure paths do, a multi-step task's step too.
- SkillOpt no longer aggregates or caches failed-judge, infrastructure, incomplete or non-finite validation
  results as candidate scores. A failed validation fails the step and remains retryable; scored zeros still count.

- The CL-Bench examples needed two private repositories (#146, #151). They now run from the public
  continual-learning-bench at `5f8c50e` with `examples/clbench_database/utils/benchmark/clbench-5f8c50e.patch` applied:
  the changes the runs use (native tool calls, the `CLB_*` settings, the database venue's accuracy scoring), from the
  fork the reported runs used. No MetaWorld checkout is needed: the host is ported into the examples, and the key comes
  from `FIREWORKS_API_KEY` or `MW_KEY_FILE`. The MWM and prompt-only launchers no longer print git errors when that
  checkout is absent.
- ServeLearnBench's learner could read the scenario's hidden policy and verifier: `servelearnbench`, installed beside
  the framework, was shown in every sandbox, and its agent imports it, so `sandbox.hide` could not cover it (#148). A
  package `sandbox.hide` and `environment.packages` both name is now the agent's own: the acting agent's sandbox
  shows it, and every other sandbox but the judge's covers it, the learner's, the one the adapter's own code runs in
  and a task's declared tools' among them. It suits an agent that runs none of the learner's commands, as
  ServeLearnBench's loop: a CLI agent runs the adapter's hooks and skills' scripts in its own sandbox, which shows the
  package. Both ServeLearnBench configs name it there.
- Continual Harness and Harness² now declare the adapter parts they write (`needs: [llm, skills, agents]` and
  `needs: [skills, agents, hooks]`), so a run whose acting agent does not take them (`react`) is refused before it
  starts, instead of running a harness whose skills and sub-agents the acting agent drops.
- In a task's Harbor environment, a CLI's output kept in `/logs/agent` as it ran reached a shared verifier unscrubbed
  when Harbor's agent timeout ended the phase before Hermit's own logs were copied over it. The phase's end now scrubs
  each such stream there of the credentials passed to the agent's commands (their variables and descriptors) before
  the verifier runs, in a local Docker environment, whose `/logs/agent` is the trial's folder on this machine (best
  effort: a stream this machine cannot read stays as it came). Elsewhere a shared verifier still gets it as it came;
  the trial's files are scrubbed after the trial.
  A multi-step task (`[[steps]]`) was refused as an environment that failed to start and run again after
  `infra_wait_s`; it is now refused as unsupported (`unsupported_task`) and never run again.
- `Sandbox.wrap` ran a virtual environment's interpreter (`<venv>/bin/python`, a link to its base interpreter) by
  its real path, so it started without the environment and its packages failed to import. An interpreter whose
  environment is granted (the sandbox's `readable` or `writable`, the call's, or `interpreters`) now runs by its own
  name, with the links on its way to its installation shown; its `pyvenv.cfg` names no installation to show from a
  call's grant, as before. An ungranted one runs as before, and so do one beneath a layout's root (`/w`), one
  reached from its grant through a link to a place nothing shows, and one whose links lead to its installation
  through a linked directory other than the system's (uv's version alias) (#95).
- A redeployment (`hermit deploy` into the same workspace) left a skill the new adapter no longer exports in the
  host's skills folder (`.codex/skills`, `.claude/skills`, `.pi/skills`, `.opencode/skills`, `.dsh/skills`), where the
  agent still loaded it, and a file a skill no longer has inside its copy. Each exported skill's copy is now replaced,
  and a skill the last deployment's record names that this one does not export is moved to `.retired-skills/` (as a
  role is to `.retired-roles/`); a skill the user put there stays. A redeployment refuses, before writing anything,
  when an exported skill would replace a skill folder no deployment wrote or the skills folder is a link (#96).
- ASPIRE's generated programs ran unconfined on the host: cap-harness runs them, and ASPIRE's program validator is
  passed by a format string's attribute traversal, so a program could read and write the host's files (other
  sessions' workspaces, the judge's Stage 2 runs) and run held-out seeds itself. Every cap-harness process (the
  simulator service's, the judge's, the direct actor's) now runs in a bubblewrap sandbox of its own
  (`examples/aspire_robosuite/utils/agent/sim.py`: `confine`) that reads ASPIRE's checkout, writes only its run's
  output, reaches only the providers' ports and renders on the GPUs `ASPIRE_SIM_GPU` names (Mesa's software
  renderer without one).
- A deployed workspace's tool server (`.codex/config.toml`, `.mcp.json`, `.pi/mcp.json`) in a task-sandboxed
  acting run crashed at startup, so the adapter's tools never loaded: its sandboxed Session loads no adapter in
  the server's process, and the server now reads the manifest from the Session.
- A workspace agent's run failed after its session had answered when tidying the kept workspace could not read or
  remove an empty mount point yet (`PermissionError` on `docs/root_1`: Docker Desktop can hold a bind mount's target
  a moment after its container exits); the answer was scored as a pipeline failure. Tidying now leaves such a
  mount point in place (`hermit/agent/acting/workspace.py`, `_clean`).
- The harness2 Evolver refused to continue a stream (`library_from`) on a machine without the session CLI on its
  PATH: its pin kept the bare name `claude` while the continuation's check compared the name's absolute path in the
  current directory, so `claude_bin` always differed. Both now keep the bare name. With `backend: codex`, a step's
  report also re-pinned the missing CLI as `claude`; it now keeps `codex`.
- A failed Claude Code session was read as served: its error result's text came back from the chat endpoint as a 200
  reply, and the acting agent's judge scored it. Now it is no reply: the endpoint answers an error status, an acting
  task is an error record (the workspace agent's with its tokens and log kept; through the acting endpoint the record
  has neither), and an agent Evolver's session with no result commits nothing.
- Claude Code's usage left out prompt-cache writes and later results of a session with background sub-agents; a resumed
  session's cost counted its earlier invocations.
- A Trainer's stop now ends an Evolver's chat call in flight (it ran to the session's clock), and what a failed chat
  call spent is charged.
- A lost sign-in with a long failure text reached a method as an ordinary HTTP error: the endpoint named it after the
  message, which the client's error text cuts at 500 characters. The code now comes first, and the client reads the
  body.
- The login plan's files were read and written through whatever stood at their names: a link a session left in the
  shared directory turned a host process's write into one on the link's target, a fifo blocked a reader, a report of
  the wrong shape stopped every session. They are now read and written only as regular files of the plan's own (what a
  session left is replaced, never followed), their values are checked (non-finite numbers ignored, resets clamped to 31
  days, `SLOTS` to 0 to 1,024), `plan.json` is replaced whole, and a writer gives the plan's lock up after two minutes.
- An agent Evolver dropped an explicit `plan_max_wait_s: null` (no limit) and waited the default 12 h.
- Harness²'s editor sessions on a login asked for the one JSON result object, so neither the payer check nor the plan's
  report saw them; they now print the whole event stream. A session the plan never started crashed the channel.
- EvoSafeHarness's per-role Claude Code sessions turned a lost sign-in into a failed step, and the run went on; it now
  ends the run. They also took Claude Code's refusal for an ordinary failure and retried it. The RRSI Adapter's roles
  and the AHE Agent Debugger retried a session no retry can change (a refusal, a prompt too long), and the Debugger
  took `answer.md` from a session that failed. After a lost sign-in the Debugger still started every queued job's
  session, and it turned a setting Claude Code refuses into every job's fallback answer: both now end the stage, and
  `setup()` checks both agents' efforts. The RRSI Adapter took the proposal a failed proposer session left (Codex's as
  well); it is not taken now, and the step fails, as upstream's driver stops on a failed call.
- The `run_agent` tool says why a run failed (`error`), which Harness²'s records quote; before, they said only that the
  execution failed. Harness²'s `plan_max_wait_s: null` waited 12 h, where it means no limit everywhere else; the
  default is now written out (43,200 s).
- Tests copied the user's own sign-in (`~/.codex/auth.json`, `~/.claude/.credentials.json`) into a session's home for
  the length of a call. No test does now: a test that copies one names its own.
- The AHE Adapter Evolver took a `change_manifest.json` an earlier step left for the current step's: a manifest
  naming the next iteration was refused at its own step, then archived as the next step's when that step's session
  wrote none. The file (or a directory a session made in its place) is now removed before each Evolve session.
- Nine example launchers left their wire meters running after the run (#82), so a later run on the same port
  reused one and wrote its records into the earlier run's ledger. The meters a launch starts now stop within a second
  or two of the runs that use them ending: its own trainings (and, for ServeLearnBench, the tests after them) and
  those of any launch that reuses one, which each list their processes in the port's users file
  (`/tmp/hermit-wire-meter-<uid>-<port>.users`); the harness2 restart loop is stopped with its meter. A
  launch reuses a running meter only if it is still up three seconds on, so it never takes one that is being
  stopped. A meter started on a ledger an earlier one left now carries its totals on (`LEDGER_RESUME=1` in
  `hermit/runtime/wire_meter.py`, which these launchers set): the next run's meter on the port (`launch.sh run &&
  launch.sh run eval`, a ServeLearnBench `test` run again, a CL-Bench tag refused because it exists) wrote an empty
  ledger over the earlier run's bill.
- On macOS a CLI session stopped at its timeout or on cancel could leave processes behind or fail: the processes
  below it were found through `/proc`, which macOS lacks, so one in a session of its own (as a sandbox starts its
  program) was never stopped; and signalling a process group left with only exited, unreaped processes raises
  `PermissionError` there. The processes are now found with `ps` where there is no `/proc`, and that error means the
  group has ended. The same holds for the AgentDyn runner's and the Lean swarm launcher's stops.

## 0.2.0 - 2026-11-04

Three-layer agents, unified adapter deployment, Codex plan-backed acting and learning, and six new method
integrations: ReHarness, Meta-Harness Adapter, ACE, AHE Adapter, RRSI Adapter and EvoSafeHarness.

### Breaking

- The adapter layout changed: a learner may change every file of an adapter except `.git/` and the metadata, and
  every other limit comes from the template (`structure`, `check`) or the Evolver. The metadata moved into `.hermit/`
  (`adapter.yaml`, `EVOLVER.md`, `CARD.md`, the template's check file), the exports moved from the manifest's
  `exports` section into `exports.yaml` at the adapter root, learnable unless the template fixes it, and the
  `origin` section is gone. Hermit no longer loads an adapter in the 0.1 layout (`adapter.yaml` at the root),
  including the one a 0.1 `hermit convert` plugin embeds; it names the layout and the steps instead. Migrate with
  the steps in
  [Migrating from Hermit 0.1](https://infini-ai-lab.github.io/hermit/docs/framework/adapter-manifest.html#migrating-from-hermit-0-1),
  then rebuild converted plugins. The built-in templates' `contract` is `"2"`.
- One acting agent per coding-agent CLI: the `codex` and `claude-code` agents (`hermit/agent/acting/workspace.py`)
  take a task's functions (`prepare`, `prompt`, `answer`, `collect`, as `file.py:function`), a
  container per session (`isolation: container`; `docker/codex/` builds the image and the egress proxy), a ChatGPT
  login (`login: chatgpt`), retries of runs the provider could not serve, and a fixed record: `RunOutput.log` is the
  run's `log/` (the host's event stream unchanged, the prompt, the last message, the deployment), the workspace is
  `work/` beside it, and `RunOutput.extra` has the same keys for every task (`timed_out`, not `session_timed_out`).
  A Codex session has a home of its own, so the user's Codex settings no longer apply, and its commands see only
  Codex's core variables (no `PYTHONPATH`, no proxy, no keys) unless `shell_env: all`; the generic CLI agent passed
  every variable before. OfficeQA's two Codex wrappers
  are gone: `agent.params.harness: codex` (SkillOpt's own Codex harness: the skill as `SKILL.md`, 180 s sessions,
  up to 24) and `utils/agent/codex_agent.py`, with `codex_sandbox.py` and `codex_session.py`; every OfficeQA Codex
  config is the Codex agent with `utils/task.py`'s task functions, one session of up to 3,600 s with the skill as
  `AGENTS.md`. The Codex-harness numbers published for no skill, the initial skill, GEPA and SkillOpt were made with
  SkillOpt's harness (the recipe says which harness made each row). The `OFFICEQA_CODEX_*` variables are
  `agent.codex.container` (or `HERMIT_CODEX_IMAGE`, `HERMIT_CODEX_NETWORK`, `HERMIT_CODEX_PROXY`).
- Agents are built from three layers ([Agent layers](https://infini-ai-lab.github.io/hermit/docs/framework/agent-layers.html)):
  the model (`hermit/agent/model/`), a Base Agent (`hermit/agent/base/`: `direct`, `react`, `codex`, `claude`) and
  the Acting or Evolver Agent (`hermit/agent/acting/`, `hermit/agent/evolver/`, the methods in
  `hermit/agent/evolver/methods/`); the adapter templates are in `hermit/adapter/templates/`. `hermit.backends`,
  `hermit.llm`, `hermit.trajectory`, `hermit.agents` and `hermit.evolver` forward to the new modules for one release
  and warn; `hermit.algorithms` and `hermit.tools_mcp` are gone.
- The Codex and Claude Code agent Evolvers get their tools from the framework's tool server over MCP (streamable
  HTTP, a token in the URL), no longer from a stdio server that forwarded to the Trainer's endpoint; with `tools`
  set, the task message names no endpoint URL. Codex runs with a `config.toml` of the run's own in its home (no
  `--ignore-user-config`), and an Evolver's copied sign-in is removed after each call rather than at the end.
- The `claude-code` acting agent runs with a Claude Code home of its own (`CLAUDE_CONFIG_DIR`, the user's
  `.credentials.json` copied in for the session), so the user's Claude Code settings no longer apply, as for Codex.
- The `codex` and `claude-code` acting agents and the agent Evolvers refuse to run without `web_search` set to
  `true` or `false` (it was off when absent); the built-in Evolvers' defaults set it.
- A ChatGPT login (`login: chatgpt`) has one shared copy for every session, `~/.cache/hermit/codex-login/`, instead
  of one per run's workspaces; sessions in the rollout sandbox get it from outside and hand their refreshed token
  back (also when the call was stopped), so a rotated refresh token reaches the next session. The copy takes only a
  later refresh of a login: a file with a `last_refresh` ahead of now, or no login at all, is left out.
- OfficeQA configs that use the Codex agent are written in the per-layer form; a command-line override of the flat
  `agent.params.model`, `login`, `effort`, `web_search`, `timeout_s`, `isolation` or `container` on them is refused
  as set twice. Override `agent.model.*` and `agent.codex.*` instead.

- One deployment for every acting agent: the `codex` and `claude-code` agents deploy an adapter as `hermit deploy`
  does, and `agent.params.deploy: tree` and `files` are gone (a config that sets them is refused; remove the line),
  with `agent.params.reserved` and `hermit/agent/acting/deploy.py`. Each export goes to the host's own place when the
  host has one; an export it has none for stays a file of the adapter's copy under `hermit/<id>/` and the context
  names it (Pi's roles and hooks, which `--host pi` used to refuse), and the context lists the copy's other files,
  so nothing an adapter holds is out of the agent's reach. An adapter whose context is per task (a `context_tool`) is
  deployed with the task's context; the session calls the deployment's tools without approvals and may start its
  sub-agents. Paths change with it: the adapter's files are under `hermit/<id>/` rather than at the workspace root
  (the context says so), Codex finds skills in `.codex/skills/` and roles in `.codex/agents/`, and Continual
  Harness's memory is `hermit/continual-harness/memory/NOTES.md`. OfficeQA's Codex numbers published before this
  were made with the old deployments. `exports.yaml` takes `internal`: the harness's own files (ReHarness's bank and
  retrieval), neither copied nor named. The `continual-harness`, `harness2-codex` and `reharness` templates are 1.1
  (their fixed files changed): a tree made from 1.0 refuses them, so a new run of these templates needs a new
  `trainer.tree_dir` (or `output_dir`).
- The Codex deployment refuses an `AGENTS.md` longer than Codex reads (`project_doc_max_bytes`, 32 KiB unless set),
  which Codex would cut without a word; `hermit deploy --context-limit` and the agent's `project_doc_max_bytes` set
  the limit, and the OfficeQA Codex configs set 64 KiB.

### Added

- A release workflow with Linux core and sandbox checks, distribution builds, an installed-wheel smoke and
  tag-triggered PyPI Trusted Publishing; `docs/developer/releasing.md` records the repeatable release process.
- An Evolver can choose the next step's tasks: one that sets `chooses_tasks = True` is given the epoch's training
  tasks still to run (`Progress.remaining`, also listed in the call's message) and names the next step's in
  `StepResult.next_tasks` (an external program in `output/step_result.json`). An epoch still runs every training task
  once; a request outside that is refused and recorded, and the next step takes the Trainer's order, which stays the
  default. Other Evolvers see nothing ahead and get the same steps and messages as before. Every step record now
  carries `epoch_end`, which the epoch checkpoint follows, and, when a choice was made, `next_tasks` or
  `next_tasks_refused` and `chosen_by`.
- A ChatGPT login's plan, for every Codex session on it (`hermit/agent/base/login.py`): files under
  `~/.cache/hermit/codex-login/plan/` pause new sessions (`PAUSE`), hold them past a usage threshold (`MAX_USED`) and
  cap the sessions at once on the machine (`SLOTS`); each session's report of the plan's usage is kept (`plan.json`);
  a session the plan refused is run again once the window resets, never scored; "model is at capacity" is a session
  the provider could not serve. A session on the login also runs without apps, plugins or browsers. Each window
  that has not reset counts on its own; a session takes a slot and then checks the plan again; one held back past
  `plan_max_wait_s` (12 h) is unavailable rather than waiting on; the plan directory is the machine's one
  (`plan_dir`), shared into the rollout sandbox.
- `llm: {cli: codex, isolation: container, ...}`: the run's model reached through Codex, for a model only it serves (a
  ChatGPT login). The Trainer answers each chat call with one session of that Base Agent behind a `ChatEndpoint`
  (`hermit/agent/base/endpoint.py`: system messages as instructions, the rest on stdin, the last message as the reply
  with its usage). A container session takes its prompt on stdin too.
- Harness²'s editors on Codex: `evolver.params.backend: codex` (with `login: chatgpt` for a model on the login); the
  editors are sessions of the `codex` Base Agent (Claude Code's effort `max` is Codex's `xhigh`), and `claude_bin`
  pins either CLI. Codex instructions too long for one command-line argument go at the top of the prompt.
- The OfficeQA Flash row with GPT-5.6-Luna: the seven methods with Codex 0.164.0 and GPT-5.6-Luna acting and learning
  on a ChatGPT login, a second column of the results table in `examples/officeqa/README.md` and a section of the
  recipe. Each method's `run_codex_luna.yaml` / `stream_codex_luna.yaml` is its Flash-row config with the models
  changed; `docker/codex/Dockerfile.standalone` builds the image with a machine's standalone Codex;
  `harness2_stream/launch.sh` takes `CONFIG=run_codex_luna.yaml`. (Ported from PR #54 onto the agent layers.)
- The EvoSafeHarness method: the `evosafe` Evolver and `evosafe` template search a defense bundle (`ADAPTER.md`
  prompt + `defense.py` tool hooks) for a frozen victim with Designer, Criticizer and Analyzer roles (Claude Code,
  Codex or the run's `llm`), full scoring on training cases and optional validation confirmation; documented in
  `docs/methods/evosafe.md`. Its AgentDyn integration (`examples/agentdyn/utils/`, run configs in `examples/agentdyn/evosafe/`)
  replays existing frozen benign and injected cases with the native judges. The roles run on the `claude` or
  `codex` Base Agent and every AgentDyn model call on `direct`; the defense metrics are computed by the method
  from run records (`examples/agentdyn/utils/report.py`). Role search gives the Designer explicit UTF-8 file budgets
  (`defense.py` 32,000 bytes by default, capped by the template), repairs specification failures before a review,
  and gives each candidate at most three Criticizer calls, then a final Designer repair that is evaluated once the
  hard checks pass; such an unapproved final revision is disclosed, and the promotion gates are unchanged. No core
  change.
- The Base Agent API (`hermit.agent.base.interface`): `make(name, settings, model).run(prompt, workspace, tools,
  limits, session, roles) -> Result`, `configured(**settings)`, `Tool` and the tool server, and `Limits`, which a
  Base Agent enforces or refuses (`Unsupported`). The `react` agent's loop is the `react` Base Agent; the `codex` and
  `claude-code` acting agents and the agent Evolvers run the `codex` and `claude` Base Agents.
- `ctx.agent`: the run's model as a `direct` Base Agent, metered against the budget, for every Evolver;
  `hermit.agent.evolver.base.ask(ctx.agent, messages, **sampling)` replies as the `llm` tool does. GEPA, SkillOpt,
  ReHarness and Continual Harness call it; the `llm` tool calls the same agent.
- The per-layer form of `agent` and `evolver` in the run config: `base`, `model` and a section named after the base
  (`codex: {...}`), read into the flat form, which still works.
- Every method and benchmark runs on the layers. CL-Bench's runner and ServeLearnBench's agent reach their model
  through a local endpoint over `direct` (`hermit/agent/base/endpoint.py`), which relays each request unchanged to
  the meter or backend it would have reached (a streamed request is asked whole and streamed back; an error keeps its
  status, whole body and Retry-After, also for a stream that has not started; an upstream that gave no answer leaves
  none; a client that hangs up has its call given up upstream). MWM's learner is
  one call of the `codex` Base Agent with MWM's native mounts as its sandbox; each Harness² session is one call of the
  `claude` Base Agent. The tool gate (`hermit.agent.evolver.gate`) and MWM's stdio `learner_tools.py` are gone: the
  call's tool server serves the allowed tools over MCP and as JSON (`MW_TOOLSRV`).
- OfficeQA's direct chat makes each of SkillOpt's model calls through the `direct` Base Agent, with SkillOpt's own
  retry waits (`ChatClient` takes `retry_wait` and `retry_wait_max`).
- `hermit deploy` copies the whole adapter (every file but `.hermit/` and `.git/`) to `hermit/<adapter id>/` in the
  workspace, and the context block says so, with paths in `ADAPTER.md` relative to that folder; what `exports.yaml`
  declares is connected to the host as before. A redeployment replaces the copy, and refuses when a copied file was
  changed or replaced since or another file is in the way. Training with the built-in Codex and Claude Code agents deploys the
  same way.
- A `hooks` export: a JSON file in Claude Code's hook schema, deployed to `.codex/hooks.json` or the `hooks` of
  `.claude/settings.json`, each command run from the adapter's copy; Pi refuses it. The built-in Codex agent trusts
  the hooks its task's deployment wrote (`codex exec` skips untrusted project hooks without a word). No plugin
  carries hooks yet: `hermit convert` refuses an adapter that has them, or with `--allow-lossy` lists them under
  `omitted`.
- `agents` also reads `<name>/AGENT.md` subagents (named by their directory). The `continual-harness` and
  `harness2-codex` templates declare their skills and subagents, and `harness2-codex` its hooks, so a deployment
  connects them.
- `hermit.agent.base.trajectory` (then `hermit.trajectory`): the one reader of the hosts' logs (Codex's `--json` events, Claude Code's stream-json) as
  steps. SkillOpt builds its Codex trace summary from them and GEPA a text of them; ReHarness and Continual Harness
  read them instead of parsing Codex's stream each on its own.

- The AHE Adapter method (Lin et al., arXiv:2604.25850): the `ahe_adapter` Evolver, AHE's iteration of k rollouts
  per task, the attribution of the Evolve Agent's change manifest at the next iteration and the file-wise rollback of
  HARMFUL changes, with the Agent Debugger and the Evolve Agent as sessions of the `codex` Base Agent and upstream's
  queries and attribution rules verbatim; documented in `docs/methods/ahe_adapter.md`.
- The `ahe` adapter template: a system prompt, scripts, a middleware module run as the host's hooks by a fixed hook
  runner, skills, sub-agents and a long-term memory, the same files for Codex and Claude Code; each host's hook
  wire and what it can and cannot do are the template's `hook_hosts.py`, and the template check deploys a copy to
  both hosts and runs every hook as the host runs it.
- AHE Adapter on OfficeQA: `examples/officeqa/ahe_adapter/`, in the GPT-5.6-Luna setting (`run_codex_luna.yaml`).
- The ACE method (Zhang et al., ICLR 2026, arXiv:2510.04618): the `ace` Evolver, ACE's per-sample loop of
  Reflector and Curator over a playbook of bullets with helpful and harmful counters, retry rounds on a wrong answer,
  ADD-only curation and validation-based selection, with ACE's prompts verbatim (the Generator's adapted for an
  acting agent); the Reflector and Curator run through the run's `llm` tool; documented in `docs/methods/ace.md`.
- The `ace` adapter template: an `ADAPTER.md` whose playbook section holds the bullets, after the skill.
- ACE on OfficeQA: `examples/officeqa/ace/`, in the GPT-5.6-Luna setting (`run_codex_luna.yaml`). The run's `final` playbook is included as `examples/officeqa/ace/adapter/`, with its card.
- The ReHarness method (Xiao et al., arXiv:2610.12668): the `reharness` Evolver, one step per instance of an ordered
  stream, revising the retrieved reflections from their source trajectories and writing the instance's reflection
  through the run's `llm` tool, with Qwen3-Embedding-8B or BM25 retrieval; `feedback: false` keeps the judge's verdict
  out of what the agents read, for a stream on the label-free footing; documented in `docs/methods/reharness.md`.
- The `reharness` adapter template: a bank of reflections with a reader that retrieves the top-k for each instance as
  the adapter's per-task context.
- ReHarness on the CL-Bench examples: `examples/clbench_database/reharness/` and `examples/clbench_poker/reharness/`
  (host, learner and embedding meters; one run per order); the hosts read the adapter's context per instance, record
  what the context tool retrieved, and fall back to `ADAPTER.md` when it fails.
- ReHarness on OfficeQA: `examples/officeqa/reharness/` (direct chat, and the Flash row's `stream_codex.yaml` and
  `run_codex_flash.yaml`); the OfficeQA Codex agent deploys a context adapter as the session's `AGENTS.md`, the
  Session's context for the question, and records what the adapter's context tool retrieved.
- `context_tool` in `exports.yaml`: a declared tool the harness calls once per task with `{query, task}`,
  whose text is appended to the context (`Session.context(query=..., task=...)`, `session.last_context`); hidden from
  the agent's tools, called by the deploy check with an empty query, refused by the CLI agents; the `react` agent
  records its result as `RunOutput.extra["context_tool"]`.
- `plugin-portable` in `.hermit/adapter.yaml`: a template that sets it to `false` keeps its adapters inside hermit;
  `hermit deploy` and `hermit convert` refuse them, with the reason, before writing anything. A template whose
  adapters declare a `context_tool` must set it; the `reharness` template does.
- `UPSTREAM_KEY_ENV` for the wire meter: a request that arrives without an `Authorization` header is signed with
  that variable's key, for a sandboxed reader that holds none.
- The Meta-Harness Adapter method: the outer loop of Meta-Harness (Lee et al., arXiv:2603.28052) with the search
  confined to the adapter (the acting agent is fixed). The `meta_harness_adapter` Evolver, one candidate per step, a
  Codex or Claude Code proposer that reads every earlier candidate's files, scores and trajectories and writes k new
  adapters per round, and `finalize` handing back the best mean on the search set; documented in
  `docs/methods/meta_harness_adapter.md`.
- The `meta-harness-adapter` adapter template: every file outside `.hermit/` is learnable; `.hermit/EVOLVER.md` says
  only what an adapter is and that `ADAPTER.md` always reaches the acting agent.
- Meta-Harness Adapter on OfficeQA: `examples/officeqa/meta_harness_adapter/` (the Flash row, six rounds of two
  candidates), with the Codex agent's `deploy: files`, which deploys `ADAPTER.md` as the session's `AGENTS.md`
  and every other adapter file at the same path in the workspace.
- The RRSI Adapter method: RRSI (Xia et al., arXiv:2609.24972), regularized recursive self-improvement, on the
  Trainer with the harness confined to the adapter (the acting agent is fixed). The `rrsi_adapter` Evolver evaluates
  one candidate per step on the evolve set (k rows per task) and leaves every other decision to upstream's code at a
  pinned commit (the `rrsi` dependency group): the annealed edit budget, the edit history, exploration and pruning,
  the analyst and its digesters, the leakage critic, delta's calibration, the noise-adjusted floor,
  the cost rule and the selection. The proposer is a session of the `codex` or `claude` Base Agent, what it must not
  see the call's `Limits.hidden`; the analyst, its digesters and the critic are sessions of the `codex` Base Agent,
  one per call.
  Documented in `docs/methods/rrsi_adapter.md`.
- The `rrsi-adapter` adapter template: every file outside `.hermit/` is learnable; `.hermit/EVOLVER.md` names RRSI's
  component vocabulary and what each component's edit must show in the diff.
- RRSI Adapter on OfficeQA: `examples/officeqa/rrsi_adapter/` (the GPT-5.6-Luna column: ten rounds of two candidates,
  each training question twice), made on the agent layers (four trainings: 0.616 on the 172 test questions).
- `docs/framework/adapter.md` states what every adapter can rely on: `.hermit/` is fixed and `ADAPTER.md` reaches
  the acting agent.
- `docker/offline.sh`: the examples in a container whose only route out is an egress proxy to the model provider.

### Changed

- `run_agent`'s results also say how a session ended when the pipeline reports it (`exit_code`, `timed_out`: the
  Codex and Claude Code agents do).
- The `codex` and `claude` Base Agents take `plan_rerun: false`: a session a ChatGPT plan refused before it finished
  a turn is returned (`extra["refused"]`) instead of run again in the same workspace.
- Hermit requires Python 3.12+ (was 3.11+): the upstream Harness² package of the `harness2` group supports Python
  3.12 and 3.13 only, so `--group all` failed on Python 3.11.
- The optional Evolvers' dependencies are dependency groups in `pyproject.toml` (`gepa`, `skillopt`, `harness2`,
  and `all` for every method), with the same Git commit pins. Install them from a checkout with
  `python -m pip install -e . --group <name>`, which needs pip 25.1+. The groups are not package extras:
  `pip install hermit-harness` installs only the core.
- An Evolver whose dependencies are missing names both the group command and the pinned requirements, so a user
  without a checkout can install them.
- The wire meter listens on `BIND` (default `127.0.0.1`; it listened on every interface before), and a relay that
  signs requests refuses any other address.

### Removed

- `requirements.txt`, `requirements-gepa.txt`, `requirements-skillopt.txt` and `requirements-harness2.txt`. Replace
  `python -m pip install -e . -r requirements-<name>.txt` with `python -m pip install -e . --group <name>`; the core
  dependencies of `requirements.txt` are in `pyproject.toml`.

### Fixed

- Exclude a Git worktree's root `.git` pointer file from workspace deployment, as for a root `.git/` directory.
- Include MWM's hidden pattern-library resource `.lint_blacklist` in installed packages, and check packaging
  coverage for every bundled method file as well as adapter templates.
- EvoSafeHarness's Codex roles no longer require Daybreak by default; it is an explicit opt-in. The AgentDyn
  documentation clarifies task-dependent utility judging and reports completed episodes and errors.
- The chat endpoint closed each connection after its reply without saying so (`Connection: close`); an HTTP/1.1
  client kept the connection for its next request and got a dropped connection instead of the answer, now and then
  (`tests/core/test_base_agents.py`'s error test failed so, about one run in three under load).
- The Base Agent read and wrote a session's home, and its event stream, through what a session could have left
  there: after a session, a linked `auth.json` with a later refresh became the machine's shared login copy, a linked
  `usage/` received the usage ledger (a pipe there blocked the call), a linked last-message file was read as the
  reply, and a linked stream as the session's events; before the next session in a kept home, its config, the
  sign-in copy and the login's temporary copy were written through links left there; a rollout's login copies were
  taken back and deleted through linked directories (`isolate.py`). None of these follows a link now, a usage
  ledger the session rewrote (malformed, or over what Codex reports) is not taken for the thread's earlier total,
  and a login for another ChatGPT account than the shared copy names is never taken back. The stream is read back
  only from the file the Base Agent opened for it, through no link a session left on the way; the caller's own paths
  (`log`, `stderr_log`: a device, a pipe, a link) are opened as they are. Harness²'s channel reads its session's stream and stderr file the same way.
- `unavailable` and a ChatGPT plan's refusal were read from the whole stream, so a session whose own work quoted an
  outage or a usage limit (a log it searched) was retried as the provider's failure or held for the plan. They are
  read from the CLI's own messages and error events now; `served` is read from the events, not the text, and the
  result says `extra["refused"]` (never for a session that was served).
- A hidden path (`Limits.hidden`, `AgentEvolver`'s `hide`) was covered under its real name only, so a place the
  sandbox shows under a link's name (a workspace reached through a link, a venv under a linked cache) left it
  visible there; and hiding the framework's `examples/` covered a run kept below it, workspace and all. A hidden path
  is now covered under every name the sandbox shows it by, and the places the session is given (its writable and
  readable paths, the task description) are bound back on top of a covered directory, shallowest first and under
  each of their names, with what is hidden below them (a hidden path, the sandbox's masks) covered again after them
  (`hermit/sandbox.py`, `HidingSandbox`). A place the call gives (its `readable`, kept visible past `hidden` as
  documented, and its writable paths) or keeps stays visible when it is also hidden; one only the sandbox gives
  stays hidden. A path reached through a link inside a place the session can write has what it leads to covered
  only inside a place the session is given, never a place itself, the system, the interpreter or the sandbox's own
  files: a session that can write where a method hides every entry cannot choose what the next call loses or stop
  it from starting.
- The sandbox read `pyvenv.cfg` in the places a session can write and showed the installation its `home` named in
  the session's next call: a session could have any directory of the host shown read-only. Only places shown
  read-only are read now (a venv made inside the sandbox is made from an installation it shows already).
- The Trainer dropped the usage an Evolver call reported when the hard budget stopped it; it is counted.
- Codex's trajectory left out failed turns, web searches, to-do lists and an MCP call's arguments and result (the
  result is the step's `output`), and a log directory whose stream had another name (a Harbor trial's
  `agent/codex.txt`) gave no steps.
- A chat call through `llm: {cli: ...}` left its Codex event stream as a file in the temporary directory; the
  Trainer keeps it under the run's `llm_sessions/`, and a call without a log directory removes it.
- A CLI call without a `home` setting gets a fresh home under `$HERMIT_HOMES` (default `~/.cache/hermit/homes`), not
  in the temporary directory: Codex makes no helper programs for its sandbox in a home there, and no command of such
  a session ran.
- A resumed Codex session (the `codex` Evolver with `evolver.resume: true`) was charged its earlier steps again:
  Codex reports a thread's running total, which was counted as the step's usage. Each step now counts only what it
  added.
- The trajectory of a Codex session left out its sub-agent calls (`spawn_agent`, `wait`): they are `tool_call` steps
  now, with the prompt the sub-agent was given and its state.
- `packaging` is a core dependency. Without it, the sandbox's dependency closure dropped the packages a requirement's
  extras bring (`cryptography` through mcp's `pyjwt[crypto]`), so in an environment with only the core installed,
  `hermit.tools_mcp` and `hermit.runtime.mcp_server` failed to import inside the sandbox: the Codex and Claude
  Evolvers' tool server and a sandboxed `Session`'s adapter server did not start.
- The sandbox failed to bind uv's version-alias link when the managed interpreter lives inside a granted checkout.
- The sandboxed adapter server lost its channel on a tool result over asyncio's 64 KiB line default.

## 0.1.0 - 2026-10-25

The first release: the framework as described in the documentation, with the Harness² and Continual Harness
reproductions and the OfficeQA Flash row.

### Added

- Harness² under the paper's protocol by the upstream code (`harness2_upstream`, `harness2-codex@1.0`,
  `examples/officeqa/harness2_stream/`), with Codex as the acting agent.
- Continual Harness (`continual_harness`, `continual-harness@1.0`, `examples/officeqa/continual_harness/`): the
  paper's four components on Codex's tree, refined from trajectories; a memory file for Codex sessions.
- The OfficeQA Flash row: every method on one row of settings, with GEPA and SkillOpt as means of four trainings.
- The developer guide for reproducing a published method.
- `requirements-gepa.txt`, `requirements-skillopt.txt` and `requirements-harness2.txt`: the Git-pinned packages of
  the optional Evolvers, formerly the `gepa`, `skillopt` and `harness2` extras (PyPI does not accept direct references).
- A PyPI description (`README-pypi.md`); the package ships the templates' dot-directories.

### Changed

- The repository is `Infini-AI-Lab/hermit`.
- The Codex session of the OfficeQA harness runs as the host user (Codex 0.162).
- Require setuptools 77+ for the SPDX license metadata and declared license files.
- Exclude Python bytecode caches from packaged adapter templates and Evolvers.
- Include repository, documentation, issue, and changelog links in package metadata.
- Exclude local design drafts from default documentation builds while retaining them in the local preview.
- Describe MWM bootstrap as step 0 before the first rollout, matching the implementation.

### Added

- Contribution and security-reporting guides, software citation metadata, Issue and PR templates, and optional
  pre-commit file checks.

### Development baseline (before 0.1.0)

- Adapter templates and specifications, task execution, an Evolver interface, and a Trainer with learning records,
  version history, budgets, and recovery.
- GEPA, SkillOpt, MWM, and agent-based learning integrations.
- Workspace deployment and native plugin export for supported hosts and adapter contents.
- Offline and real-model tutorials, benchmark recipes, and a finished Lean collaboration adapter example.

Consult each recipe and adapter card for its evaluation protocol and observed results.
