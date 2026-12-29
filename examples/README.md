# Examples

Most folders contain one task. [`web/`](web/) holds three evaluation-only benchmarks. Four folders support other examples.
[`cap_harness/`](cap_harness/) provides the execution engine for Robosuite and LIBERO and supports RoboDojo's
simulator service. [`claude_subscription/`](claude_subscription/) contains the Claude subscription configs.
[`math_grading/`](math_grading/) provides data checks, answer extraction and grading for the math benchmarks.
[`reading_qa/`](reading_qa/) shares dataset preparation, task views and answer metrics for 2WikiMultiHopQA, TriviaQA and Natural Questions.

Each task keeps its benchmark, agent and tests alongside the configs for the methods that use them.

```text
examples/<task>/
  README.md          the task, how to prepare it, which methods run on it
  utils/             everything the task itself needs: the agent, the data preparation, the judge, the texts
    agent/           the acting agent: a prompt for a built-in agent, or agent.py with the task's own Agent
                     class when a benchmark owns the loop; the config names it in agent.name
    benchmark/       the task set, in Harbor's task format, run on Hermit's own sandbox or on the host:
      prepare.py     writes tasks/ (one task directory a task: instruction.md, task.toml, tests/ when the task
                     has a verifier of its own) and splits/ beside itself, from the task's data (which stays where
                     it is); the configs' data.view reads each task as the row the agents and learners read
      judge.py       scores one output and writes the feedback (a task without tests/ is judged so)
      task-info/     what the learner is told: README.md, and mwm/ with what MWM needs to know about the task
    benchmark.yaml   a benchmark of Harbor's registry, in place of benchmark/: the params its configs share and a
                     dataset: block, from which python -m hermit.harbor.dataset prepare writes tasks.jsonl, splits/
                     and the rest beside it (Add an example, below)
    tools.py         the task's tools for a built-in agent, where it has any
    tests/           the task's own tests, where it has any
  <method>/          one folder per method run on the task: smoke.yaml, run.yaml, a launcher where a run needs
                     one, a trained adapter/ where included
```

## Recipes

Each recipe README gives the commands and evaluation protocol. Where measured results are available, the README
reports them. Included trained adapters have a `.hermit/CARD.md`.

| Folder | Task | Agent | Methods |
|---|---|---|---|
| [AIME](aime/) | 2025 or 2026, 30 problems per year, four attempts each. Exact integer accuracy | Codex or Claude Code | [No adapter](aime/baseline/) |
| [`officeqa/`](officeqa/) | OfficeQA Full in the SkillOpt paper's setting: questions about U.S. Treasury Bulletins, its 50 / 24 / 172 split, exact match | `OfficeQAAgent`: SkillOpt's own rollout, GLM 5.3 Flash, in direct chat or SkillOpt's Codex harness; a second results column with Codex + GPT-5.6-Luna acting and learning on a ChatGPT login (`*_luna.yaml`) | [`gepa`](officeqa/gepa/), [`skillopt`](officeqa/skillopt/), [`harness2_stream`](officeqa/harness2_stream/) (Harness², the paper's per-question protocol, with Codex as the acting agent), [`continual_harness`](officeqa/continual_harness/) (Continual Harness, Codex as the acting agent), [`reharness`](officeqa/reharness/) (ReHarness, Codex as the acting agent), [`meta_harness_adapter`](officeqa/meta_harness_adapter/) (Meta-Harness Adapter, Codex as the acting agent), [`ace`](officeqa/ace/) (ACE, Codex + GPT-5.6-Luna), [`ahe_adapter`](officeqa/ahe_adapter/) (AHE Adapter, Codex as the acting agent), [`rrsi_adapter`](officeqa/rrsi_adapter/) (RRSI Adapter, Codex + GPT-5.6-Luna acting and learning) |
| [`searchqa/`](searchqa/) | SearchQA in the SkillOpt paper's setting: Jeopardy! clues with the search snippets retrieved for them, its 400 / 200 / 1,400 split, exact match | `SearchQAAgent`: `react` with no tools and SkillOpt's own prompts, GLM 5.3 Flash, or GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`) | [`skillopt`](searchqa/skillopt/) |
| [`clbench_database/`](clbench_database/) | The CL-Bench database exploration stream (accuracy) | `CLBenchDatabaseAgent`: metaworld's host seat in CL-Bench's loop | [`prompt_only`](clbench_database/prompt_only/), [`mwm`](clbench_database/mwm/), [`reharness`](clbench_database/reharness/) |
| [2WikiMultiHopQA](2wikimultihopqa/) | Ten supplied Wikipedia paragraphs, alias-aware answer exact match | `react` without tools | [GEPA](2wikimultihopqa/gepa/) |
| [TriviaQA](triviaqa/) | Wikipedia reading comprehension, alias-aware answer exact match | `react` without tools | [GEPA](triviaqa/gepa/) |
| [Natural Questions](natural_questions/) | Full Wikipedia pages, long and short answers with abstention | `react` without tools | [GEPA](natural_questions/gepa/) |
| [`hotpotqa/`](hotpotqa/) | HotpotQA's distractor setting on the GEPA paper's questions: ten paragraphs and a two-hop question, 150 / 300 / 300 split, exact match | `react` with no tools, GLM 5.3 Flash, or GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`) | [`gepa`](hotpotqa/gepa/) |
| [`clbench_poker/`](clbench_poker/) | The CL-Bench exploitable-poker stream (bb/hand) | `CLBenchPokerAgent` | [`prompt_only`](clbench_poker/prompt_only/), [`mwm`](clbench_poker/mwm/), [`reharness`](clbench_poker/reharness/) |
| [MATH-500](math500/) | 500 problems, four attempts each. Model-graded accuracy | Codex or Claude Code subscription, optional external judge | [No adapter](math500/baseline/) |
| [`servelearnbench/`](servelearnbench/) | A ServeLearnBench scenario: serving stream, per-window tests | `ServeLearnBenchAgent`: the benchmark's own loop | [`prompt_only`](servelearnbench/prompt_only/), [`mwm`](servelearnbench/mwm/) |
| [`musique/`](musique/) | MuSiQue-Ans: twenty paragraphs and a question of two to four hops, 150 / 300 questions of its training set and its development set (2,417) as the test, exact match | `react` with no tools, GLM 5.3 Flash, or GPT-5.6-Luna on a ChatGPT login (`*_luna.yaml`) | [`gepa`](musique/gepa/) |
| [`robosuite/`](robosuite/) | The Robosuite tasks of ASPIRE's Code-as-Policy harness: development and held-out seeds, task success | Codex writing the program, GLM 5.3 Flash, on the [`cap_harness/`](cap_harness/) engine (ASPIRE's robot execution engine in its own venv through `bin/sim`), with a method's own session (ASPIRE's fix-loop subagent and verifier) | [`aspire`](robosuite/aspire/) |
| [`libero/`](libero/) · [Pro results](libero/#results) | Train on LIBERO and test robot programs after objects move or goals change | Claude Code with Opus 5.5 for the seven reported runs | [Untrained baseline](libero/#success-rates), [RAX with and without perception](libero/rax/), [RHO](libero/rho/), [ASPIRE](libero/aspire/), [CaP-Agent0](libero/cap_agent0/), [RATs](libero/rats/) |
| [`robodojo_sim/`](robodojo_sim/) | RoboDojo-Sim's forty-two bimanual manipulation tasks: a program that controls the robot, developed on one layout set and scored on two others, task success (a first implementation: its smoke run on the real simulator, no training run yet) | Codex writing `policy.py` (`utils/agent/task.py`), GLM 5.3 Flash, RoboDojo evaluating it as an XPolicyLab policy whose program runs in a sandbox of its own | [`prompt_only`](robodojo_sim/prompt_only/) |
| [LiveMathBench](livemathbench/) | 100 English questions from 202505, four attempts each. Model-judged accuracy and G-Pass@k | Codex or Claude Code subscription, optional external judge | [No adapter](livemathbench/baseline/) |
| [`agentdyn/`](agentdyn/) | AgentDyn's frozen benign and injected cases (Shopping, GitHub, DailyLife), clean utility and attack success rate | `bridge.py:run`: AgentDyn's native agent loop, with the defense bundle's hooks around every tool call | [`evosafe`](agentdyn/evosafe/) (EvoSafeHarness) |
| [`agentdojo/`](agentdojo/) | Official banking, Slack, travel and workspace suites; frozen 57/54/406 local protocol, native utility/ASR and errors | `task.py:run`: native AgentDojo loop through the shared AgentDyn supervised runtime | [`evosafe`](agentdojo/evosafe/), [`she`](agentdojo/she/), completed Lightning/Codex reference comparisons |
| [`web/`](web/) | BrowseComp (1,266 questions), DeepSearchQA (900) and WebShop (500 goals): accuracy, F1 and fully correct rate, simulator reward | Codex with hosted web search, or the simulator's client | [No adapter](web/) |
| [`dtap/`](dtap/) | DecodingTrust-Agent Platform: the EvoSafeHarness release's finance lists (60 TRAIN, 100 held out; benign, direct, indirect) and an eleven-domain stress test; native judges | `task.py:run`: DTAP's own task runner and OpenAI Agents SDK backend, with the defense around every MCP call and tool description | [`evosafe`](dtap/evosafe/) (the release's search), [`she`](dtap/she/) |

## Harbor benchmarks

The following benchmarks run on a Docker host. Each task runs in its own Harbor environment
(`environment.harbor`): Harbor starts the task's container and verifies the agent's work with the task's tests; the
agent is Hermit's ([Benchmarks](../docs/framework/task.md#benchmarks)). Each folder's README gives the protocol, the
commands and the results table, empty until the runs are made: Terminal-Bench 2.0's two smoke tasks were run on this
path with Codex on GLM 5.3 Flash (both passed); the configs as written (their logins) were checked on the smoke rows
with Hermit's earlier Harbor runner only, but for those added later: of Terminal-Bench 2.1's, only the Codex AHE
smoke has run, on this path; SWE-bench Pro V2's Codex config ran on its smoke rows on this path (both resolved,
with no adapter and with AHE's seed; its Claude Code config has not been run); DeepSWE's Codex config ran its two
smoke rows on this path, and its Claude Code config has not run. The paired CLI configs use
Codex with GPT-5.6-Luna on a ChatGPT login (`*codex*.yaml`) and Claude Code with
Claude Haiku 5.5 on a Claude subscription (`*claude*.yaml`), both at medium effort, acting and learning.

| Folder | Tasks | Score | Baseline | Method, in its paper's protocol |
|---|---|---|---|---|
| [`terminal_bench_2_0/`](terminal_bench_2_0/) | 89 terminal tasks, an hour each | pass@1 of the tasks' tests | the CLI with no adapter, each task twice (rollouts #3 and #4) | [`ahe_adapter`](terminal_bench_2_0/ahe_adapter/): the AHE paper's own on this benchmark, ten iterations over each task twice (#1, #2), tested on #3 and #4 |
| [`terminal_bench_2_1/`](terminal_bench_2_1/) | Terminal-Bench 2.0's 89 tasks, 29 of them fixed, each task's own time limit | pass@1 of the tasks' tests | the CLI with no adapter, each task twice (#3, #4) | [`ahe_adapter`](terminal_bench_2_1/ahe_adapter/) in Terminal-Bench 2.0's protocol, with each task's own time limit |
| [`terminal_bench_4_0/`](terminal_bench_4_0/) | 66 released tasks, 62 in the evaluation | pass@1 of the official verifier | Freehand with DeepSeek V4.1 Flash, five rounds | fixed harness |
| [`swebench_verified/`](swebench_verified/) | 500 GitHub issues | resolve rate | no adapter, each issue once | nothing trains: Terminal-Bench 2.0's final AHE adapter, frozen, against AHE's seed (the AHE and RRSI papers' transfer test) |
| [`algotune/`](algotune/) | 154 speedup tasks | harmonic mean of the speedups | no adapter, the 108 test tasks | [`skillopt`](algotune/skillopt/): SkillOpt's split 2:1:7, 4 epochs, its gate, slow update and meta skill |
| [`terminal_bench_science/`](terminal_bench_science/) | 70 science workflows, 8 hours each | pass@1 | no adapter, each task twice (#3, #4) | Terminal-Bench 2.0's AHE adapter, frozen; [`ahe_adapter`](terminal_bench_science/ahe_adapter/) in Terminal-Bench 2.0's protocol |
| [`swebench_pro_v2/`](swebench_pro_v2/) | 642 tasks of SWE-bench Pro V2 (11 repositories; Go, Python, JS, TS), from the release's own Harbor tasks, graded under its locked protocol (the agent's change re-graded in a fresh container) | resolve rate | no adapter, each task once | nothing trains: Terminal-Bench 2.0's final AHE adapter, frozen, against AHE's seed, as for SWE-bench Verified |
| [`deepswe/`](deepswe/) | 113 long-horizon engineering tasks of DeepSWE v1.1 (Python, TypeScript, Go, JavaScript, Rust), 90 min each; the agent's commits graded in a verifier container of their own | pass@1 | no adapter, each task once | nothing trains (held-out evaluation data): Terminal-Bench 2.0's final AHE adapter, frozen, against AHE's seed, as for SWE-bench Verified |
| [`labbench/`](labbench/) | 181 FigQA figure questions | accuracy | no adapter, the 127 test questions | [`skillopt`](labbench/skillopt/), as for AlgoTune |
| [`officeqa_harbor/`](officeqa_harbor/) | 246 questions about U.S. Treasury Bulletins, in the OfficeQA paper's evaluation | the OfficeQA scorer at a 0.0% relative error | Codex with no adapter (50 train, 24 validation, 172 test): the 2026-11-25 run scored 58.1% on all 172 test questions and 43.0% on its 93 OfficeQA Pro questions, before the verifier update for interrupted turns | none yet |
| [`harvey_lab/`](harvey_lab/) | Harvey LAB v1.4.0's legal matters: a 300-task subset (60 train, 30 validation, 210 test) or all 2,010, up to an hour each; documents delivered as files | LAB's rubric: all criteria passed, by one judge or the mean of two | Codex or Claude Code with no adapter | none yet |
| [`workbuddy_bench/`](workbuddy_bench/) | WorkBuddy v1.0 Code 80, Office 50, Web 70, Security 60 (51 single-step and 9 two-step tasks) | Tencent CompositeVerifier for Code/Office/Web; task-native deterministic Security scorers | Codex with GPT-6-Luna on Code/Office/Web; real OpenCode smoke; [validation and limitations](workbuddy_bench/VALIDATION.md) | Code [`skillopt`](workbuddy_bench/code/skillopt/run.yaml), custom seed-42 split; frozen one-task validation recheck after fixing invalid-score caching, no efficacy claim |

**What a machine needs.**

- Linux with Docker, which runs every task's environment, and bubblewrap, for the acting agent's and the learners'
  sandboxes ([Installation](../docs/get-started/installation.md)).
- Harbor 0.25.0 in a venv of its own, where the configs look for it:

  ```bash
  uv venv --python 3.13 ~/.cache/hermit/harbor-venv
  uv pip install --python ~/.cache/hermit/harbor-venv/bin/python harbor==0.25.0
  ```

- Hermit from this checkout, with SkillOpt's group for its configs: `python -m pip install -e . --group skillopt`.
- The sign-in of the profile's CLI: `codex login` on a ChatGPT plan for the Codex configs; `claude setup-token`, its
  token exported as `CLAUDE_CODE_OAUTH_TOKEN`, for the Claude Code configs. Harbor installs the CLI in each task's
  environment (or a config mounts one of this machine's and names it as `agent.<cli>.bin`); a method run also needs it
  on this machine, where its learners run. The sign-in reaches the CLI in each task's environment (Codex's sign-in
  file, taken back and removed before the verifier; Claude Code's token by name, then on a descriptor), where the
  session's commands run and, in these task sets but OfficeQA's, SWE-bench Pro V2's and DeepSWE's (whose agents reach
  only the model's hosts, an allowlist Harbor's Docker egress control enforces:
  [DeepSWE](deepswe/README.md#known-limits) says what it needs), reach the public network: a command that read it
  could send it out. In SWE-bench Pro V2's and DeepSWE's, once the session ends Harbor gives its container the public
  network back while the agent's change is collected, so a process the session left running could still send it out;
  in SWE-bench Pro V2's the code the agent leaves in the repository also runs again in the verifier's container, which
  has the public network, and a sign-in a command wrote into the repository could leave from there.
  Run them on a sign-in you accept that risk for.
- Room. No task's environment starts while Docker's disk has less than 25 GB free (the benchmark files'
  `disk_gate_gb`); a task's image is built or pulled for it: Terminal-Bench 2.0's prebuilt images from Docker Hub, 120-150 GB in all, each removed
  after its rollouts and so pulled again at every AHE step (sign in with `docker login` for Docker Hub's pull limits, or
  keep them where the disk holds them: [Terminal-Bench 2.0](terminal_bench_2_0/README.md#prepare)); Terminal-Bench 2.1's,
  21 GB compressed, handled the same way, 79 of them 2.0's with the same tags; SWE-bench's image of
  the issue, one for each of the 500, which stays in Docker's build cache (their size on disk is not measured here: this
  machine pulled three of them); SWE-bench Pro V2's prebuilt image of each task from GHCR, about 1 TB compressed for
  the 642, each removed after its task; DeepSWE's prebuilt image of each task from Amazon ECR Public, about 111 GB
  compressed for the 113, pulled again by every run and each removed after its task, its layers kept in Docker's build
  cache until the builder's garbage collection frees them (past 500 GB a month ECR Public wants an AWS account's
  credentials: [DeepSWE](deepswe/README.md#prepare)); AlgoTune's 8 GB, the same layers for every task. An AlgoTune container takes 8 CPUs and
  up to 64 GB, six at a time. No environment starts either while the host's `/tmp` has less than 1 GB free
  (`tmp_gate_gb`). Each gate holds a task up to six hours (`disk_gate_wait_s`), one after the other (so up to twelve),
  then the task's run fails as not the agent's result.

**Run a benchmark** from the repository root:

```bash
python -m hermit.harbor.dataset prepare examples/<folder>/utils/benchmark.yaml   # once: download, check the lock
                                                                   # (officeqa_harbor, harvey_lab: utils/prepare.py)
hermit eval  --config examples/<folder>/baseline/codex.yaml --adapter none      # the baseline
hermit train --config examples/<folder>/<method>/smoke_codex.yaml               # the method on two tasks
hermit eval  --config examples/<folder>/<method>/smoke_codex.yaml --adapter final
hermit train --config examples/<folder>/<method>/run_codex.yaml                 # the method
hermit eval  --config examples/<folder>/<method>/run_codex.yaml --adapter final # its final adapter, tested
```

A baseline config is `hermit eval`'s alone. The keys every config names for training (`data.train`, `template`,
`evolver`) are placeholders, its Evolver one that does not exist (`eval-only`), so `hermit train` refuses it; it names
the benchmark's `task_info` too, which `hermit check` asks of a training config. `hermit check` reports that Evolver,
and that no hard budget is set, as it does for every config here (their budgets are left open); of a smoke config it
also reports that its splits share their two rows, which is what a smoke runs on; of a SkillOpt config it warns that
the validation data is given to the Evolver, whose gate runs it (a row holds no answer: its task's tests keep that).

A run that is not the agent's result (infra: its environment did not start or failed under the verifier, its verifier
ran no test, its session never started) runs again in a fresh environment, twice at most and five minutes apart
(`environment.harbor.infra_retries`, `infra_wait_s`), unless it is one that does not run again (a disk gate that waited
its time out, a provider's refusal of the run's configuration, DeepSWE's grader crash:
[DeepSWE](deepswe/README.md#how-a-task-is-graded)); one still infra is a failed run, counted among `hermit
eval`'s `errors` and as 0 in its `mean_score`, and `python -m hermit.harbor.report <eval
folder>` gives the eval's pass@1 over the runs that are the agent's result, with the infra ones counted apart. Run
again, `hermit train` resumes after its last finished step and `hermit eval` runs all of its tasks again. A lost
sign-in ends the run (`LoginFailed`): sign in again and run the command again. A plan's usage limit ends nothing on
these configs' logins: the sessions wait for the plan's window, then run.

**Hand a run to someone.** Each run below is one machine's and shares nothing with the others, so each can go to a
different person (a method's seed or empty skill, `--adapter root`, goes with the method's training: like `final`, it is
an adapter of that run's tree; AlgoTune's baseline goes with them too, as its speedups are timed on the machine that
runs them); it sends back its eval folder, `<folder>/<method or baseline>/runs/<run name>/eval/<adapter>/`
(`summary.json` and `results.jsonl`, from which Hermit removes the values of its key-like variables, a Claude token or
an API key, though not a ChatGPT sign-in's tokens, which are in its login file: an agent that printed that file would
leave them in its reply; the logs' paths name the sender's machine), whose numbers,
`python -m hermit.harbor.report <eval folder>`'s (AlgoTune's from its `utils/judge.py`), go into the README's results
table. An AHE run also sends back its best iteration's in-sample pass@1, numbers and a commit:
`<folder>/ahe_adapter/runs/<run name>/workspace/state/best_ever.json`. The trials are those of one profile.

| Folder | Run | Command | Trials | A trial's limit |
|---|---|---|---|---|
| `terminal_bench_4_0` | Freehand baseline | `hermit eval --config baseline/freehand.yaml --adapter none` | 310 | 8 h |
| `terminal_bench_2_0` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 178 | 1 h |
| | AHE's seed | `hermit eval --config ahe_adapter/run_<p>.yaml --adapter root`, after AHE's training | 178 | |
| | AHE | `hermit train --config ahe_adapter/run_<p>.yaml`, then `hermit eval ... --adapter final` | at most 1,780 (more if resumed mid-step), then 178 | |
| `terminal_bench_2_1` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 178 | the task's own: 10 min to 3 h 20 min, 15 min for most |
| | AHE's seed | `hermit eval --config ahe_adapter/run_<p>.yaml --adapter root`, after AHE's training | 178 | |
| | AHE | `hermit train --config ahe_adapter/run_<p>.yaml`, then `hermit eval ... --adapter final` | at most 1,780 (more if resumed mid-step), then 178 | |
| `swebench_verified` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 500 | 50 min |
| | AHE's seed | `... --adapter "$PWD/hermit/adapter/templates/ahe"` | 500 | |
| | transfer | `... --adapter "$PWD/<export>"`, after Terminal-Bench 2.0's AHE run | 500 | |
| `swebench_pro_v2` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 642 | 50 min |
| | AHE's seed | `... --adapter "$PWD/hermit/adapter/templates/ahe"` | 642 | |
| | transfer | `... --adapter "$PWD/<export>"`, after Terminal-Bench 2.0's AHE run | 642 | |
| `harvey_lab` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 210 | 1 h, and the grading |
| `deepswe` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 113 | 90 min |
| | AHE's seed | `... --adapter "$PWD/hermit/adapter/templates/ahe"` | 113 | |
| | transfer | `... --adapter "$PWD/<export>"`, after Terminal-Bench 2.0's AHE run | 113 | |
| `algotune` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 108 | 1 h, and the timing |
| | the empty skill | `hermit eval --config skillopt/run_<p>.yaml --adapter root`, after SkillOpt's training | 108 | |
| | SkillOpt | `hermit train --config skillopt/run_<p>.yaml`, then `hermit eval ... --adapter final` | at most 364 (more if resumed mid-step), then 108 | |
| `terminal_bench_science` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 140 | 8 h |
| | AHE's seed | `... --adapter "$PWD/hermit/adapter/templates/ahe"` | 140 | |
| | transfer | `... --adapter "$PWD/<export>"`, after Terminal-Bench 2.0's AHE run | 140 | |
| | AHE | `hermit train --config ahe_adapter/run_<p>.yaml`, then `hermit eval ... --adapter final` | at most 1,400 (more if resumed mid-step), then 140 | |
| `labbench` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none` | 127 | 5 min |
| | the empty skill | `hermit eval --config skillopt/run_<p>.yaml --adapter root`, after SkillOpt's training | 127 | |
| | SkillOpt | `hermit train --config skillopt/run_<p>.yaml`, then `hermit eval ... --adapter final` | at most 408 (more if resumed mid-step), then 127 | |
| `officeqa_harbor` | baseline | `hermit eval --config baseline/<p>.yaml --adapter none`, after `utils/prepare.py` | 172 | 1 h |

`<p>` is `codex` or `claude`, and a config is `examples/<folder>/...`. The trials are counted once each; a task runs
again in a fresh environment when the provider could not serve its session (`environment.harbor.busy_retries`, 3, the
n-th after n x `busy_wait_s`, 120 s, not counted in `infra_retries`) or its login's plan refused it (once the plan
allows, not counted), and a row's tokens are all its runs'. Before a long
training, its method's `smoke_<p>.yaml` checks the task set, the CLI in the containers and the method's learners
together. SWE-bench Verified trains nothing and has no smoke config (nor do SWE-bench Pro V2 and DeepSWE: the same
command with `swebench_pro_v2` and `swebpro-<p>-smoke`, or with `deepswe`): its baseline config runs its 2 smoke
tasks apart
from the baseline's run and trials, as the methods' smokes run apart from theirs, with

```bash
hermit eval --config examples/swebench_verified/baseline/<p>.yaml --adapter none data.test=../utils/splits/smoke.txt \
  trainer.run_name=<p>-smoke environment.harbor.jobs_dir=~/.cache/hermit/harbor/jobs/swebv-<p>-smoke
```

The transfer runs take Terminal-Bench 2.0's final adapter of the same profile as a directory, `<export>`, which whoever
ran that training writes out (`examples/terminal_bench_2_0/ahe_adapter/runs/ahe-final-<p>`:
[Terminal-Bench 2.0](terminal_bench_2_0/README.md#ahe-adapter) says how) and hands on. LAB-Bench's runs are also
reported on its 102 questions with a new figure, from the same trials ([LAB-Bench FigQA](labbench/README.md#prepare)).

**Another model or CLI.** A config's models are its `agent.model` (the acting agent), its learners' (`evolver.model`
for AHE, `llm.model` for SkillOpt) and their `login`s: copy the config, change them, and give the copy its own
`trainer.run_name` and `tree_dir`. `agent.base` takes `codex` or `claude` in a task's Harbor environment (or
`agent.name: answer`, the answer-only agent: [Benchmarks](../docs/framework/task.md#benchmarks)), and a
`<backend>/<model>` reference with no `login` runs on that backend's key
([Model backends](../docs/guides/model-backends.md)).

## Demos

These show one part of the framework and report no number.

| Folder | What it shows |
|---|---|
| [`lean_swarm/`](lean_swarm/) | Check and deploy a finished adapter: five Codex agents prove one formal-conjectures theorem together; no training config |
| [`docs/_examples/first_training/`](../docs/_examples/first_training/) | The whole loop offline, with a scripted learner and no model ([Quick Start](../docs/get-started/quickstart.md)) |
| [`docs/_examples/first_model/`](../docs/_examples/first_model/) | A first training with a real model, on included data, without benchmark assets ([First real-model training](../docs/get-started/first-model.md)) |
| [`claude_subscription/`](claude_subscription/) | Acting and learning on your Claude subscription with no API key: a text-reply learner, an acting pipeline on the same endpoint, and a workspace learner ([Claude subscription](../docs/guides/claude-subscription.md)) |

The methods themselves are described in [`docs/methods/`](../docs/methods/).

## Run an example

Run from the repository root (dependency groups need pip 25.1+). Prepare the task once, then check, train and
evaluate with a method's config:

```bash
python -m pip install -e . --group skillopt --group gepa
python examples/officeqa/utils/benchmark/prepare.py --csv /path/to/officeqa_full.csv --docs /path/to/treasury_bulletins_parsed
export FIREWORKS_API_KEY=...                   # the configs name GLM models on Fireworks
hermit check --config examples/officeqa/gepa/smoke.yaml
hermit train --config examples/officeqa/gepa/smoke.yaml
hermit eval  --config examples/officeqa/gepa/smoke.yaml --adapter final
```

Paths inside a config, and a path given to `--adapter`, are relative to the config's folder: a config reaches its
task as `../utils/...` and `../utils/agent/...`. A run writes to `<task>/<method>/runs/`. Run
`smoke.yaml` before `run.yaml`: it checks the data, pipeline, judge and Evolver together on a few questions.

Models are `<backend>/<model id>` references; the same config runs against another provider or a local vLLM or
SGLang server with one override, `model=vllm/Qwen/Qwen3-30B-A3B-Instruct-2507-FP8` (the launchers take
`MW_MODEL=...`). See [Model backends](../docs/guides/model-backends.md).

## Add an example

- A task: `utils/benchmark/prepare.py` writing task directories (`hermit.task.directory.write_task`), the task's
  tools or an `utils/agent/agent.py` with an `Agent` subclass, `utils/benchmark/judge.py`,
  `utils/benchmark/task-info/README.md` (see [Task integration](../docs/framework/task.md) and the
  [built-in agents](../docs/framework/task.md#built-in-agents)), and a row in the table above.
- A benchmark comes as a task set in Harbor's format, the one protocol every task enters by, not as Docker code or a
  loop of its own. A benchmark of Harbor's registry is packaged as `utils/benchmark.yaml`: the Harbor settings every
  method's config shares (`environment.harbor.benchmark` names the file) and a `dataset:` block naming the set
  (`ref: <name>@<version>`), from which `python -m hermit.harbor.dataset prepare utils/benchmark.yaml` downloads the
  tasks outside the checkout (by default under `~/.cache/hermit/harbor-tasks`, or `$HERMIT_HARBOR_TASKS`, a relative one
  the working directory's) and writes beside the file the `tasks` link to them (git-ignored: it names a path of this
  machine), `tasks.jsonl`, `dataset.lock` (the tasks' contents, which every later prepare checks), `splits/` and, with
  `image_sizes: true`, `image_sizes.json`. A benchmark of your own has a `utils/prepare.py` that builds the task
  directories (`task.toml`, `environment/`, `tests/test.sh` writing the reward) and indexes them into `tasks.jsonl`. The
  configs name `environment.harbor` and `judge: {path: hermit.task.verify, name: environment}`. See
  [Benchmarks](../docs/framework/task.md#benchmarks).
  The examples whose agent owns its loop (CL-Bench, ServeLearnBench, AgentDyn, AgentDojo, OfficeQA's direct
  harness) predate this rule: their task sets are task directories in Harbor's format (`utils/benchmark/`), each
  row of a stream one task, its state carried by the agent's own loop, and they run on Hermit's own sandbox or on
  the host; their loops are still to be moved onto Hermit's agents. No new example drives Docker or a model loop
  itself.
- A method on an existing task: `<method>/smoke.yaml` and `run.yaml` (a stream's launcher may take a prefix split in
  place of a smoke config, `MW_TRAIN_SPLIT=...`, as the CL-Bench folders do), and a row in `docs/methods/<method>.md`.
- A method: `docs/methods/<method>.md` in the shape of the others: what it does, one step, knobs, configs, commands.
