# RAX

RAX (Robot Agent eXploration; [Scaling Online Exploration for Robot Agents,
arXiv:2610.22496](https://arxiv.org/abs/2610.22496), [project](https://robot-agent-exploration.com/),
[code](https://github.com/robot-agent-exploration/rax)) lets a coding agent learn a robot task by exploring it. In one
session, Claude Code drives the robot through RAX's tools (actions, cameras, depth, a vision-language model), solves the
task by hand, writes a controller, rehearses the controller unattended and submits it; the submitted controller is then
evaluated alone, without the agent, on held-out scenes. Across sessions, RAX keeps a skill library (§3.4): a git
repository of executable skills with their evidence, into which a session merges a skill only through a harness tool
that checks its format and evidence, and from which later sessions start.

In Hermit the acting agent is RAX's exploration session, run by RAX's own code; the adapter is RAX's skill library;
the Evolver is RAX's merge. There is no learner model: the agents write the library, and the harness checks and
merges it.

## Setup

```yaml
template: rax                                 # RAX's skill library: README.md, INDEX.md, skills/<slug>/
data:                                         # LIBERO's forty tasks, one session per row (rows.py)
  {tasks: tasks, view: rows.py:task_row, train: splits/train.txt, test: splits/test.txt, step_size: 1, shuffle: false}
agent:
  base: claude                                # Claude Code, the paper's agent on LIBERO
  model: {name: claude-opus-5-5, login: claude, effort: xhigh}
  params:                                     # RAX's session as the acting agent's task functions
    prompt: hermit.agent.evolver.methods.rax.actor:prompt
    prepare: hermit.agent.evolver.methods.rax.actor:prepare
    answer: hermit.agent.evolver.methods.rax.actor:answer
    collect: hermit.agent.evolver.methods.rax.actor:collect
    rax_root: $RAX_ROOT
  claude:                                     # RAX's Claude Code session
    web_search: false
    retries: 1                                # one attempt: a second would start the session again
    args: [--mcp-config, .rax-mcp.json, --strict-mcp-config]
    env: {MCP_TOOL_TIMEOUT: "1728300000", ...}
environment:                                  # the task sandbox: RAX's agent Python, bridge, start prompt, run trees
  read: [$RAX_ROOT/runtime/envs/host, $RAX_ROOT/harness/mcp_bridge.py, $RAX_ROOT/auto_research_agent/START_PROMPT.md,
         $RAX_STATE/run-trees]
  env: [RAX_SERVICE_URL]
judge: {path: judge.py}                       # on the host: RAX's formal batch of the submitted bundle
evolver: {name: rax}
sandbox: {enabled: true, enforce: required}
```

[`examples/libero/rax/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rax) holds the configs, the
splits and the host service; its README gives RAX's setup and the commands.

## Session cleanup and scoring

The host service stops the frontend and checks the rollout's Git stores and RAX's retained controller
snapshots, including when the worker disconnects before collection. It removes Git objects containing
known key values and scrubs the snapshot files and manifest. Cleanup uses Hermit's key-like environment
variables of at least 16 characters. It cannot detect arbitrary secrets or encoded copies. The judge
refuses to score a modified snapshot or a session whose cleanup reported a failure.

The judge checks the collection, first layout and episode count against the task, including the batch's
reported size. Inconsistent schedules and impossible success counts raise a judge error. A valid interrupted
batch keeps its requested denominator. The batch record includes completed episodes and infrastructure
errors when upstream reports them.

## The template

`rax` is RAX's skill library as RAX's `services/skill_library.py` lays it out (robot-agent-exploration/rax
`real/rainbow` 36c926c, vendored unchanged in `hermit/agent/evolver/methods/rax/upstream/` with RAX's license and
notice, from its `main`: 36c926c has neither): `README.md` (RAX's, for this robot), `INDEX.md` (one row per skill) and
`skills/<slug>/` with `SKILL.md` (frontmatter `name`, `description`, `status` draft, verified or deprecated, `robot`,
`entry`; RAX's sections), `code/` (an entry `main(ctx, ...)` returning `{ok, measured, why}`) and `evidence/`
(`runs.jsonl`, at least one image; a `verified` skill has two unattended successful runs with images). `INDEX.md` and
`skills/**` are learnable; the rest is fixed. The template has no `skills/` (a package keeps no dotfile): the library's
first commit adds RAX's empty `skills/.gitkeep`, as RAX's `ensure_library` starts a library. The template's check runs
RAX's `validate_tree` over every skill, as RAX's merge does over a branch's changed ones, and refuses links. Its
problems are a skill's or the library's, not one file's, so the Trainer's repair of an adapter that fails it goes back
to the parent's library.

What reaches the acting session: Hermit's deployment of the adapter (its copy `hermit/rax/`, and in `CLAUDE.md`, after
RAX's `@AGENTS.md`, Hermit's managed block: its header, a note that the adapter's paths are relative to `hermit/rax/`,
`ADAPTER.md` under a `###` heading, and the adapter's other files by name), and through the RAX task functions the
library's clone `skill-library/` on the session's branch, RAX's `continual-learning` agent skill and RAX's
`skill_library_merge` tool. `ADAPTER.md` says that its paths are the workspace's and that `hermit/rax/` is only the
library as the session started. `ADAPTER.md` holds RAX's two library paragraphs of `real/rainbow`'s `AGENTS.md` (the
reading one with its lead-in shortened, "Teach later sessions" verbatim) between two of the port's: where the clone is,
and where a LIBERO run's frames are (`runtime/autonomous_controller/runs/<run>/frames/`, where RAX's skill, written for
its real robots, says `runtime/frames/`) and that a bundle sees none of the library. RAX's skill lets a controller
import library skills, as on its real robots, whose controllers run in the agent's workspace; on LIBERO a rehearsal and
the formal batch run the bundle in RAX's bundle sandbox, which shows only the bundle's directory and `api/runtime.py`,
so `ADAPTER.md` says to copy into the bundle what it uses of a library skill. Without an adapter (`--adapter none`) the
session has none of these: it is RAX's LIBERO session as published. No existing template fits: none holds a repository
of skills that sessions merge into through a checked merge.

## The session

RAX's trusted side runs on the host, in the example's service (`examples/libero/rax/service.py`, on RAX's host
Python): for each rollout, RAX's operator script makes the session's configuration from the task row
(`scripts/configure_auto_research.py`), RAX's `prepare_workspace` makes its workspace (RAX's template, skills,
`TASK.md`, the three demonstration images), and RAX's frontend serves its robot, episode, bundle and Gemini tools on a
Unix socket. The frontend runs in a mount namespace of its own (bubblewrap) where the session's run tree is a
directory of the service's (`<state>/run-trees/<random>`, `RAX_STATE`), which the task sandbox shows read-only
(`environment.read`) and cannot list: the session reads its own frames and traces there
(`runtime/autonomous_controller`), writes none of them and sees nothing else of RAX's session directory, as RAX's
Claude Code sandbox lets its agent write only the workspace and the socket's directory.

The session runs in the task sandbox (`hermit/agent/evolver/methods/rax/actor.py`): `prepare` registers with the
service, writes RAX's workspace beside the deployment, and wires Claude Code as RAX's Claude Code launcher does:
`CLAUDE.md` reads `AGENTS.md`, `.claude/skills` is `.agents/skills`, RAX's bridge (`harness/mcp_bridge.py`) to the
socket as the MCP server `auto_research`, RAX's agent environment for its commands (RAX's Python first, the robot
socket, offline package tools, thread limits) and RAX's relaunch policy as a Stop hook (`stop_hook.py`, given
`<run>/rax` by its path, since a hook runs wherever the agent's shell has gone: whether exploration is closed is RAX's
launcher's own rule, `exploration_closed`, which the service applies to the session's directory; a service that does not
answer counts as open). With an adapter it builds the session's library repository from the adapter's files, clones it
with RAX's `checkout`, and serves `skill_library_merge` (`library_server.py`: RAX's name, description, schema and
refusal, and RAX's `merge` against that repository). The prompt is RAX's `START_PROMPT.md` in code mode. `collect` ends
the session at the service and writes what the session merged into its library (a git bundle of the repository's main
past its first commit, made in a fresh repository from copied objects; none when those objects hold the value of a key
the session was given, which Hermit's redaction cannot scrub out of git's compressed objects) and the session's notes
and code into the log, without any git store's files; every git store in the run's directory and the log (the session's
library repository and clone, and any the agent made) whose objects hold such a value loses its objects, since the run's
directory is kept. The judge, on the host, runs RAX's formal batch of the submitted bundle (the supervisor's
`run_submission`, `formal.py`) on the row's formal layouts: the share of successful episodes, LIBERO's own binary check,
errors counted as failures.

## The step

One step is one task's session.

```{mermaid}
flowchart TD
    A[the adapter: the library] -->|deployed; prepare builds the session's repository and clone| S[RAX session in the task sandbox: Claude Code with RAX's frontend tools on the host]
    S -->|skill_library_merge: RAX's merge into its repository| R[the session's repository]
    S -->|submit| J[judge on the host: RAX's formal batch of the bundle on the row's held-out states]
    R -->|collect: a bundle of main past the base| M[the step's learning material: library.json and library.bundle in the run's log]
    M --> E[rax Evolver: a fresh repository of the adapter, the same base commit]
    E -->|RAX's merge of each session's bundle, every changed skill checked again| E2[merged main]
    E2 -->|INDEX.md and skills/ written back| L[the next adapter]
    L --> K{template check: RAX's validate_tree}
```

1. The Trainer runs the step's session with the current library. The agent reads `skill-library/INDEX.md`, reuses
   what matches, and merges its new or improved skills with `skill_library_merge` (as `draft` once automated, again
   when verified, and before the session ends); RAX's merge answers with problems to fix, conflicts, or the merge.
2. The judge scores the submitted controller; the score is the task's.
3. The Evolver (`merge.py`, a program in the evolver sandbox) builds a repository from the adapter (one commit of its
   library files, with a fixed identity and date, so it is the commit the session started from), fetches each
   session's bundle onto `session/<name>` and runs RAX's merge, which checks every changed skill again. A session that
   started from another library, or whose bundle is not what it recorded, is not taken in; a merge whose library the
   template's check refuses (`INDEX.md` gone, a link, a skill another one uses renamed) is undone, and the step goes
   on without that session. RAX's merge checks only the skills a branch changed, as git names them, and git names a
   renamed skill by its new path alone.
4. The merged main's `INDEX.md` and `skills/` are the next adapter, checked by the template's check.

The final adapter is the library after the last session. A step of several sessions merges them in order; a session
whose changes conflict with an earlier one of the same step is not taken in (RAX would ask that agent to merge
`origin/main`), so the configs run one session a step. Hermit's check copies an adapter of at most 256 MB: a library
past that (RAX allows 25 MB a skill, saved frames included) fails the check, and the Trainer reverts the step's merges.

## Parameters

```{literalinclude} ../../hermit/agent/evolver/methods/rax/evolver.yaml
:language: yaml
```

The task functions read `agent.params.rax_root` (RAX's checkout), `service_env` (the variable that holds the service's
URL, default `RAX_SERVICE_URL`) and `bin` (the CLI). The session's settings are RAX's configuration of the task row
(its exploration layouts and episodes, its formal layouts) and the service's (`--exploration-envs` 2, `--subagents`
0: one per environment, `--formal-workers` 4, `--key-file` for Gemini).

## The authors' implementation against this one

| Dimension | RAX (robot-agent-exploration/rax) | This port | Why |
|---|---|---|---|
| Code | `libero-pro/native` 1767412 (LIBERO); the skill library of `real/rainbow` 36c926c | the same commits: RAX's operator script, workspace, frontend, supervisor, simulators, formal batch and skill library, unchanged | — |
| Agent | Claude Code, Claude Opus 5.5 at xhigh, its own home, its servers alone (`--strict-mcp-config`); `acceptEdits` with an allow list (its MCP server, reads of its readable paths); denied: the web tools, the subagent tools at a subagent cap of 0, edits of the workspace's `.claude/` and `.mcp.json`; its commands in Claude Code's own sandbox, allowed without asking (writes in the workspace and the socket's directory, no network) | the same model, effort, MCP flags and deny rules (the project's `.claude/settings.json`, with `.rax-mcp.json` guarded too), on Hermit's Claude Code agent, whose `bypassPermissions` takes the place of RAX's `acceptEdits`, allow list and Claude Code sandbox: the CLI and all it runs are in the task sandbox (bubblewrap), which shows only declared paths, lets it write only its run's directory (workspace, the CLI's home, log, `<run>/rax`) and its own `/tmp`, and reaches only the model provider's hosts and the service's forwarded port; so a command, unlike a file tool, can still write `.claude/`, and what it writes there runs in the same sandbox | the task sandbox is the boundary |
| Prompt and workspace | `START_PROMPT.md`; `prepare_workspace` | RAX's, byte for byte; with an adapter, also the library's clone, RAX's continual-learning skill and the two library paragraphs of `real/rainbow`'s `AGENTS.md` (`ADAPTER.md`), and Hermit's deployment: the adapter's copy `hermit/rax/` and Hermit's managed block in `CLAUDE.md` after `@AGENTS.md` (a note that the adapter's paths are relative to `hermit/rax/`, which `ADAPTER.md` overrides for its own) | the library is `real/rainbow`'s, which `libero-pro/native` lacks |
| Robot tools | RAX's frontend, through RAX's bridge on a socket | the same, on the host; the run tree in the service's directory, shown read-only in the task sandbox (RAX's agent writes only its workspace and the socket's directory) | the task sandbox shows only declared paths |
| Relaunch | the launcher runs the CLI again (`--resume`) with `CONTINUE_PROMPT` while exploration is open, at most 3 times, adding to a run's prompt its note of the episodes that ended uncharged (`report_refunds`, each told once) | a Stop hook continues the same CLI with the same prompt, without its clause about stopped background workers (here they run on), with RAX's note (the service runs `report_refunds` when the hook relaunches); exploration closed by the launcher's own rule (`exploration_closed`), which the service applies | Hermit runs one CLI per call |
| Error relaunch, adaptation stage | after a provider error, the same conversation resumed after a pause (`ERROR_PROMPT`, up to 5 in a row); after the login's usage limit, the same conversation resumed once the window resets (`USAGE_PROMPT`, up to 10 times); up to 5 adaptation episodes on swap layouts (collection 6) | in part: a session the login's plan refuses (its usage window) runs again in the same workspace once the plan allows (Hermit's Claude Code agent, `plan_rerun`), as a new conversation from RAX's start prompt, not RAX's resumed one: RAX's session, its budget and the agent's notes (`memory/PROGRESS.md`, which RAX's prompts send it back to) are as they were, the conversation's context is not. A session the CLI reports as failed (an error result, a crash) is scored 0 without its bundle judged (Hermit judges no failed session), and its merges are taken in; one Hermit's clock ends is judged as any other; one the provider stops serving past Claude Code's own retries fails the call before `collect`: scored 0, its merges left out. Hermit's second attempt of a call is off (`claude.retries: 1`): it would remove the session's workspace and log and start the session again, which RAX never does. No adaptation | Hermit runs one CLI per call and resumes no conversation; scope |
| Agent pause | the agent CLI and its processes are stopped (SIGSTOP) while a bundle is copied and rehearsed | not paused: the main turn waits on the call, but background commands and subagents run on; the bundle copied is the registered snapshot | the CLI's processes are in the task sandbox's process namespace, which the host's frontend cannot signal |
| Bundles | run at the agent's workspace path, in a fresh bubblewrap sandbox and simulator per episode | run at RAX's session workspace path (not the Hermit workspace's); the same sandbox, which shows none of the skill library: `ADAPTER.md` says to copy into the bundle what it uses of a library skill | RAX's supervisor names that path; RAX's library comes from `real/rainbow`, whose controllers run in the agent's workspace |
| Exploration | ≤ 20 episodes on fresh layouts (`env.seed(1000 + i)`), two environments, 600 s + 5 s per step | the same; each split's layouts its own (train 100-119, val 200-219, test 0-19) | disjoint splits |
| Evaluation | each session's bundle on official init states 0-49 and on LIBERO-Pro's swap states 0-49 | one split per score: train on official 0-42, val on official 43-49, test on swap 0-49 (official 0-49 for the paper's table, `eval_official.yaml`) | held-out splits for a learned library |
| Gemini | Gemini 3.8 Flash via OpenRouter, $10 per session | the same tool, on the host; no session cap (removed upstream before the pinned commit); each session's spend recorded (`gemini_usd`) | the pinned code |
| Library | one repository per robot on the host; a session merges into it directly | each session merges into its own repository; the Evolver merges the sessions' merges with the same code | the session runs in the task sandbox; the learner's update is the Evolver's |
| Library on LIBERO | the paper's LIBERO results use no library (independent sessions); the library is shown on the real RB-Y1 | the library across LIBERO's forty tasks | the reproduction's question; `--adapter none` is the paper's setting |
| Session clock | none | Hermit's cap, 48 h (`claude.timeout_s`) | a run must end |
| Rendering | NVIDIA's EGL on the simulators' GPU | the same; with `RAX_RENDER=cpu`, Mesa's llvmpipe through RAX's own `LIBERO_PRO_PYTHON` (physics unchanged, images differ by renderer noise) | a host whose GPUs run other processes' CUDA, which can break NVIDIA's EGL; a run with it says so |

## Boundaries

The coding session has no access to formal layouts or scores. The judge and supervisor run on the host.
Each controller episode runs in RAX's bundle sandbox. Hermit stores scores and feedback in the task
records that the Evolver loads. The merge decision uses the session's library changes and ignores scores
and feedback. Training and validation never run on the test split's swap states. As in RAX, `TASK.md`
warns that formal layouts may swap objects. The session's working directory, which Claude Code puts in the model's context,
names its task's row and so its split (`.../test-libero_spatial_0-<hex>/work`), as for every method run by Hermit's CLI
agents; the rows' layouts and collections are not in the sandbox (`rows.py`, these pages). The library is the only thing
a session leaves the next, and every skill in it passed RAX's merge in the Evolver (over each skill a session changed)
and the template's check (over every skill); the session's merge tool runs the same checks, but the session can also
write its repository directly, so only these two hold. RAX's evidence is the agent's own record: the checks hold its
format, not that the runs happened.

The service trusts a session only with its workspace and task: it registers only the one workspace the framework makes
for a rollout, and that one again only while its session has spent nothing, three times at most (a call Hermit runs
again; the configs run each call once). It cannot tell such a retry from a request of the session's own, which can only
replace the session with a fresh one of the same row (the same layouts, seeds and budget): no session gains a budget.
The sessions' run trees are the service's: the task sandbox shows them read-only and cannot list them, so a session
reads its own and writes none. A session `prepare` registered but could not set up is ended at once; one whose `collect`
cannot reach the service is ended by the judge; and one whose worker ends without `collect` (the CLI failed before its
session, the call was stopped) is ended by the service when the worker's lease closes: a connection `prepare` opens and
the worker holds, which goes with everything in the task sandbox. Gemini's calls (RAX's frontend on the host,
OpenRouter) are outside Hermit's model layer and its usage accounting; their cost is in each session's facts and score
(`gemini_usd`). The session's Claude Code calls go through Hermit's Claude Code agent (Model: the Claude login's model;
Base Agent: Claude Code; Acting Agent: the CLI agent with RAX's task functions), with its login plan, timeout and usage.
The Evolver calls no model.

## Example

[`examples/libero/rax/`](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero/rax): LIBERO's forty tasks
on RAX's LIBERO-PRO backend, with the train, validation and test splits above, a smoke and the paper's protocol.
