# Harness² under the paper's protocol (OfficeQA)

[Harness²](https://arxiv.org/abs/2610.14224) as its paper runs it, by its own code
([google-research/harness2](https://github.com/google-research/harness2), the `harness2` dependency group) through the
[`harness2_upstream`](../../../hermit/agent/evolver/methods/harness2_upstream/) Evolver, with Codex as the acting
agent. The 172 test questions are one stream, in upstream's seeded order, one question per step. Every question
starts from SkillOpt's initial skill as `AGENTS.md` (H0; `make_seed_codex.py` writes it as a `harness2-codex`
adapter, so Harness² starts from the text GEPA and SkillOpt start from):

1. a reference execution of H0 (the Trainer's rollout of the step);
2. an INV and a DOM editor session, each candidate executed on the same question;
3. a composer session, whose composed harness is executed on the same question: that execution is the deliverable;
4. a reflection that stores the adopted harness and its lesson in the library, the only thing the next question
   inherits.

The adapter never changes. The harness is Codex's own tree (the `harness2-codex` template: `AGENTS.md`,
`.agents/skills/`, `scripts/`, `sub_agents/`, `.codex/hooks.json`), so the editors see upstream's Codex surface and
skills on demand, scripts, subagents and hooks are all levers. Every execution is one `codex exec` session in a
Docker container of its own (the framework's Codex agent, the adapter deployed as `hermit deploy` deploys it: the
skills, subagents and hooks in Codex's own places, the rest under `hermit/harness2-codex/`): the workspace holds `task.md` (the
question with its parsed pages and source files, as SkillOpt's Codex harness writes it) and the whole corpus under
`docs/`; the container reaches only the model provider through the egress proxy, and Codex's workspace-write sandbox
inside it gives the session's commands no network at all. A session has `agent.codex.timeout_s` seconds (3,600,
the paper's cap; its 200-turn cap is not a setting Codex has, and upstream enforces none on Codex) and answers inside
`<answer>...</answer>`; one that ends without an answer scores 0.

Executor and editors are both GLM 5.3 Flash at medium effort: the executor as GEPA's and SkillOpt's, the editors as
Claude Code sessions (upstream's `claude_cli` channel, `claude -p`), each in its own sandbox that shows only its
evidence and reaches only the model (`EDITOR_MODEL` changes the editors' model). The editors see the question, its
parsed pages and source bulletins, and the trajectories; no judge result reaches them. `slots_codex.yaml` states
the answer's form as the task describes it (the value alone, in the requested unit and rounding), as upstream's
benchmarks state their deliverables.

## Run

Prepare `../utils/` first (`../README.md`), build the Codex agent's container once (`docker/codex/`:
Codex 0.162.0 for Linux, the image `officeqa-codex:0.162.0`, the internal network `oq-sandbox` and the proxy
`oq-egress`, as the [OfficeQA recipe](../../../docs/recipes/officeqa.md#run-in-the-codex-harness) describes for its
own Codex harness), then, from the repository root (dependency groups need pip 25.1+):

```bash
python -m pip install -e . --group skillopt --group harness2
FIREWORKS_API_KEY=... SEED=0 WM_PORT=3591 examples/officeqa/harness2_stream/launch.sh
MAX_TASKS=2 TAG=h2-codex-smoke FIREWORKS_API_KEY=... WM_PORT=3592 examples/officeqa/harness2_stream/launch.sh   # smoke
```

`launch.sh` writes upstream's stream order for `SEED`, regenerates H0, starts a wire meter in front of the provider
for the editor sessions, and trains with the editor model bound to the meter. Each rollout's log holds the
`codex exec --json` event stream (`agent-codex.jsonl`), `task.md`, `prompt.txt`, `last_message.txt` and what the
adapter deployed (`harness.json`).

For a fresh `run_codex_luna.yaml` run, build `officeqa-codex:0.164.0`, unset `CLAUDE_BIN` and set
`CODEX_BIN` to the matching standalone release's `bin/codex` for the editors. The launcher copies the
release under `runs/.codex-pin/<version>/`. An explicit `CLAUDE_BIN` takes precedence even for Codex
editors. Otherwise a resumed run reuses its saved pin. Use a new run tag when changing versions.

### On a Claude subscription

`run_claude_haiku.yaml` is the luna stream's config (`run_codex_luna.yaml`) with Claude Haiku 5.5 in Claude Code as
the executor and the editors, all on your Claude subscription (`login: claude`; no key, no meter): the same tree and
H0, `slots_claude.yaml` naming Claude Code and its Read tool beside the shell where `slots_codex.yaml` names Codex's
shell, each execution in a container of its own as Codex's are (the image `officeqa-claude:<version>` from
`docker/claude/`, its egress proxy letting through `api.anthropic.com` only, Claude Code's own sandbox holding the
session's commands: the [recipe](../../../docs/recipes/officeqa.md#claude-code-in-the-same-containers) builds them),
and the editors' Claude Code pinned to one copy of the machine's (`runs/.claude-pin/<version>/`; build the image from
the same version). Each rollout's log holds Claude Code's event stream (`agent-claude.jsonl`), which the editors read
in upstream's grammar ([guide](../../../docs/guides/claude-subscription.md)):

```bash
claude setup-token                    # once; then export CLAUDE_CODE_OAUTH_TOKEN (read -r -s keeps it from the history)
CONFIG=run_claude_haiku.yaml MAX_TASKS=2 TAG=haiku-h2-smoke examples/officeqa/harness2_stream/launch.sh   # smoke
CONFIG=run_claude_haiku.yaml SEED=0 examples/officeqa/harness2_stream/launch.sh
```

Its stream (run `haiku-h2-s0`, from before the executions moved into containers: they ran in the bubblewrap sandbox of
the rollout role, which #78 replaced by the task sandbox) was started and stopped during its third question; the
first two ran end to end (each stage on Claude Code sessions on the login, none falling back), and the full stream has
not been run on it ([the Flash row with Claude
Haiku 5.5](../../../docs/recipes/officeqa.md#the-flash-row-with-claude-haiku-55)).

### Continuing a stream

A finished stream can be continued on other questions, e.g. the questions after the first N of the same stream, or
the 74 training and validation questions after the 172 test questions: the new run starts from that stream's library
(copied once, before its first question) and keeps everything else, so it is the same stream with those questions at
its end. A continuation names its TAG, SPLITS, STREAM and CLAUDE_BIN (the continued stream's pinned binary); the
Evolver refuses editor settings, slots, sources or a binary that differ from that stream's, and a question it took.
Paths are relative to this directory:

```bash
LIBRARY_FROM=runs/h2-codex-s0-first10 TAG=h2-codex-s0-rest STREAM=stream_rest_s0.txt SKIP_TASKS=10 \
  SPLITS=../utils/benchmark/splits/test.txt CLAUDE_BIN=runs/.claude-pin/<version>/claude \
  FIREWORKS_API_KEY=... SEED=0 WM_PORT=3591 examples/officeqa/harness2_stream/launch.sh
```

GEPA and SkillOpt were trained on the training and validation questions: there, compare with H0 (`runs.base1`)
only. An interrupted run is resumed in place instead: run the same `launch.sh` command again (the Trainer's
`resume_mode: auto`).

## Reading the result

The score of question *t* is the judge's score of its deliverable, `runs.agg1.score` in
`runs/<tag>/step_NNNN/output/harness2.json` (each execution's score is also in `output/scores.jsonl` as soon as it is
judged, which survives a stopped step); a question without one counts 0. Upstream's own number, which leaves out a
question whose composed harness gave no answer, is `judged` there. The same file has the reference execution
(`runs.base1`, H0 on the same question) and the two probes. Each step's output holds upstream's records of the
question: the evidence each session saw, the candidate harnesses, the notes and the lesson.

## Result

One stream, `SEED=0`, over the 172 test questions (run `h2-codex-s0`, 2026-10-23/24: the first 10 questions, then a
continuation on the remaining 162). Executor and editors GLM 5.3 Flash at medium effort, Codex 0.162.0, one container
per session, 3,600 s per session; exact match; one pass, so each accuracy carries a standard error of about 3.7
points.

| Execution | accuracy |
|---|---|
| reference: H0, the initial skill (`runs.base1`) | 0.576 |
| INV probe (`runs.inv1`) | 0.651 |
| DOM probe (`runs.dom1`) | 0.645 |
| **deliverable: the composed harness (`runs.agg1`)** | **0.651** |

Deliverable − reference, paired per question with a 95% bootstrap interval: **+7.6** [+1.7, +13.4]. Per question,
the deliverable fixed 19 the reference got wrong and lost 6 it got right; on 12 more a probe or the reference was
right and the deliverable wrong. Majority of the three single executions: 0.663; any of the four right: 0.721
(upper bounds on what delivery could reach, not results).

The 6 losses are answer-form drift, not retrieval: the judge keeps `%` but strips commas, `million` and `$`, and the
reference answers carry `%` on some questions and not on others; the deliverable copies the form the editors chose.
The library ends with 160 adopted harnesses (148 skills, 92 scripts, no sub-agents, 27 with stored constants); the
editors cite it in about four of five sessions; the cost per question stays flat along the stream.

Spending and time: editor sessions USD 25.86, executions USD 1.62, 20.5 h in all, about 7 minutes and 0.16 USD per
question. On the same questions, under the same executor, Codex version and one pass, no adapter scores 0.541 and
the initial skill 0.576; GEPA and SkillOpt trained with GLM 5.3 Flash as the learner score 0.580 and 0.600 (means
of four trainings each): the [recipe's Flash row](../../../docs/recipes/officeqa.md#the-flash-row). Those two are
evaluated frozen after training on the 74 training and validation questions; this stream answers each test
question once, with no training split, and learns from its own executions without the judge's verdict.

The paper reports the mean of three streams with different seeds (`SEED`); this is one.
