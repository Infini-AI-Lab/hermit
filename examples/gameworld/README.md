# GameWorld

[GameWorld](https://github.com/gameworld-project/GameWorld) contains 170 tasks across 34 browser games.
Claude Code writes a program in `policy/policy.py` that sees screenshots and returns actions in real time.
The developer can revise the program between games in one session. The judge replays the last submission
on unseen seeds. A developer can read points displayed in the game, but receives no evaluator verdict.

## Setup

Use Linux with Python 3.12+, Git, Claude Code, bubblewrap, curl and Docker with cgroup v2. Install Hermit
in its own environment. Follow the [SIGame setup](https://github.com/TabibitoQZP/SIGame/tree/c3437bdc84208974a05cfd784e7c3ab0be32cb75)
for its games, images, `rgbgame-eval.slice` and Python environment (`uv sync`).
The launcher warns if the checkout differs from `c3437bdc` or has modified tracked files.

Configure an image-capable Anthropic Messages endpoint. The launcher looks for the pair
`GAMEWORLD_UPSTREAM_URL` and `GAMEWORLD_UPSTREAM_KEY`, then for `ANTHROPIC_BASE_URL` and
`ANTHROPIC_API_KEY` in SIGame's `.env`, then in the shell. Keep credentials out of the repository.
The default model is `qwen3.8-max`. Override it with `GAMEWORLD_MODEL_ID`.

Run from the Hermit root with Hermit's virtual environment active. Use the launcher for evaluation.
It prepares the catalog, starts the game service, binds the model proxies and sets the judge's
environment. Direct `hermit eval --config` leaves placeholder endpoints at `127.0.0.1:9`.
Start the services below with a fresh budget. If an old pool is still running, stop it first
with `uv run rgbgame services down` in the SIGame checkout once your services are idle.

```bash
export SIGAME_ROOT=/path/to/SIGame
export HERMIT_PYTHON="$(command -v python)"
"$HERMIT_PYTHON" -c 'from hermit.task.directory import write_task'
(cd "$SIGAME_ROOT" && uv run rgbgame services up --output-token-limit 524288)
GAMEWORLD_CONFIG=smoke.yaml bash examples/gameworld/prompt_only/launch.sh eval --adapter none
```

The smoke evaluates `01_05` on one held-out seed. Check both the exit code and `errors` in the
summary. A completed CLI command can still report a task error, for example when fewer than
262,144 output tokens remain in the service pool.

For the default 17-game evaluation, restart your own idle
services with a fresh pool. The commands below reserve one extra session for headroom.

```bash
(cd "$SIGAME_ROOT" && uv run rgbgame services down && \
  uv run rgbgame services up --output-token-limit $((262144 * 18)))
bash examples/gameworld/prompt_only/launch.sh eval --adapter none
```

To evaluate all 34 fifth objectives, start a fresh pool for 34 sessions plus headroom.
This includes the 17 training games. Report it separately from the held-out test split.
The catalog-wide selection does not reproduce the paper's 31-game subset.

```bash
(cd "$SIGAME_ROOT" && uv run rgbgame services down && \
  uv run rgbgame services up --output-token-limit $((262144 * 35)))
bash examples/gameworld/prompt_only/launch.sh eval --adapter none \
  data.test=../utils/benchmark/splits/objective05.txt
```

The launcher defaults to training the prompt-only adapter when no mode is given. For the prompt-only example, only evaluation
with `--adapter none` has been verified. Use a fresh `GAMEWORLD_OUT` for separate evaluations.
The default output directory is `examples/gameworld/runs/`.

## Train the SIGame policy

Use the Linux setup above. Start with an available SIGame service pool with at least 262,144 output tokens per
requested trial. From the repository root, choose one of these commands.

```bash
export SIGAME_ROOT=/path/to/SIGame
bash examples/gameworld/sigame/launch.sh                # 01_05, one held-out seed
bash examples/gameworld/sigame/launch.sh 01_05 02_05    # independent runs, three held-out seeds each
```

The launcher prints its fresh output directory under `GAMEWORLD_OUT` (default `examples/gameworld/runs/`).
Read `results.json` for per-attempt results, best valid progress, last progress and frozen replay. Repeating
an ID starts an independent trial. The developer uses `GAMEWORLD_MODEL_ID` (default `qwen3.8-max`) through
the budget proxy. Run through the launcher so the task, run directory and service agree.

The default score in the Protocol section applies to the prompt-only example. The SIGame method reports best
valid development progress first. Its eight-step test uses a scripted developer and stand-in engine. The CLI
integration test uses a local Messages fixture.

## Live smoke on 2048

The unchanged upstream starting program waits on every tick. In a separate check it completed
300 ticks on each of seeds 42 and 1001 with a valid score of zero on both. These two runs used
the game engine directly, without a developer or model. To repeat the check with idle services,
run the following from the Hermit root.

```bash
out=$(mktemp -d)
mkdir -p "$out/policy/assets"
cp "$SIGAME_ROOT/src/gpa/skills/game-policy/policy_example.py" "$out/policy/policy.py"
for seed in 42 1001; do
  "$SIGAME_ROOT/.venv/bin/python" examples/gameworld/utils/agent/engine.py play \
    --sigame-root "$SIGAME_ROOT" --task 01_05 --seed "$seed" \
    --policy "$out/policy" --out "$out/replay-$seed"
done
```

On December 29, 2026, the launcher completed `01_05` after the actor and host were separated.
All eight submissions were valid. The last scored 2,488 points on seed 42 and 1,652 on seed 1001
against a target of 1,024. The policy hashes matched and both progress scores were 1.0.
The sandbox probe passed, Hermit recorded zero errors in 3,045.5 seconds and Bash exited 0.
This run predates the updated workspace skill instructions below. Cost was unavailable.

An earlier evaluation of `01_05` used Claude Code 2.1.341 on Linux under WSL, `qwen3.8-max`, default effort
and concurrency 1. The goal was 1,024 points. All eight submissions were valid. The best reached
2,412 points on seed 42. The last reached 1,420 points on seed 42 and 2,708 points on seed 1001.
Both development and frozen progress were 1.0. The last policy's hashes matched between runs.

Hermit reported zero evaluation errors, 77,307 output tokens and 2,596.4 seconds of evaluation time.
The sandbox probe passed. Dollar cost was unavailable. The original launcher reported a shell syntax
error after writing the summary. The result predates the shell fix. One task and one replay cannot
measure cross-game performance. Real-time play can vary even on the same seed.

With the same developer model and task, the [SIGame method](../../docs/methods/sigame.md) submitted
one policy. It scored 1,616 points during development and 1,320 in frozen replay, both progress 1.0.
The resumed developer chose `FINISH`. The learner probes passed on both turns. This run verifies the
handoff and early stop. A live second submission and a matched evaluation across games remain open.
See the [recipe](../../docs/recipes/gameworld.md) for comparison settings and limitations.

## Files

| Folder | What it is |
|---|---|
| `sigame/` | Independent training per task with one submitted game per step and a resumed Claude Code developer. |
| `utils/agent/engine.py` | SIGame's game runner at its seams, in SIGame's Python: one game of a program on a seed (`Operation.run` with `ProcessPolicy`), the cold initial capture (`prepare_initial`); `engine.py play` for the judge |
| `utils/agent/game_service.py` | The game service on the host (SIGame's `SubmissionHost.submit` and `Workflow.status`, with SIGame's budget proxy for the sessions' model requests). Not shown to the session. |
| `utils/agent/safe_io.py` | The service's reads and writes of a session's workspace, no link followed |
| `utils/actor/` | What the task sandbox is shown: `task.py`, `submit_cli.py` (`bin/submit` / `bin/status`), the developer prompt and `docs/interface.md` |
| `utils/benchmark/prepare.py` | Generates 170 tasks from SIGame's catalog. The launcher writes them to `GAMEWORLD_OUT/tasks` and generates split lists in `utils/benchmark/splits/`. Both are ignored by Git. |
| `utils/benchmark/judge.py` | The session's development score from the service's records, and its last submitted program on the test seeds, on the host |
| `prompt_only/` | `run.yaml` (17 training and 17 test games, each game's fifth task), `smoke.yaml` (2048: `01_01` to learn on, `01_05` to test), `launch.sh`: the prompt-only template with the built-in Claude Code Evolver; `bash launch.sh eval --adapter none` is SIGame's developer alone |

## Protocol

Within a task the protocol is SIGame's: at most 8 submissions, each a fresh 60-second game with input every 200 ms
and no pause; feedback of frames, inputs and timing, with no score and no success flag; a hard budget of 262,144
output tokens over all of the session's model requests (SIGame's own proxy enforces it: a request past it is
refused, and the session ends); the cold start of SIGame's `single_agent.json` (the game's first frame, captured
before the session starts).

SIGame plays every submission of a run, and the initial capture, on one seed (`random_seed`, 42: GameWorld's
`deterministic_random.js` seeds the page's `Math.random`; the game still runs in real time, so a seed does not fix
a game), and reports the best valid submission, chosen by the evaluator's score, which the developer never saw
(`gpa/evidence/reporting.py`). The judge reports both:

- `development_progress`, `development_success`: SIGame's metric, on the development seed. It is a development
  score: the program was developed on that game, and the best of eight was chosen by a hidden score.
- `frozen_progress`: the session's last submitted program, frozen, played once on each of the task's test seeds
  (1001-1003; the smoke's 1001), which no session can play; the mean progress, a game that did not score counting 0.

`score` is the frozen progress (`GAMEWORLD_SCORE=development` makes it SIGame's metric). Across tasks, a
learning method's splits are by game: a game's five tasks share its rules and screens, so `train.txt` and
`test.txt` hold different games (each game's fifth task; `game-<id>.txt` lists a game's five).

The example uses one developer and a cold start. Warm starts, optional vision services and developer teams are outside its scope.
The service adapts the workspace copy of SIGame's game-policy skill to omit unavailable vision
services and direct the developer to the session's `TOOLS.md` for submission instructions.

For an offline configuration check on a fresh clone, activate Hermit's environment and export
`SIGAME_ROOT` as above. Generate the ignored tasks and splits before checking the config.

```bash
python examples/gameworld/utils/benchmark/prepare.py --preset smoke
GAMEWORLD_PROXY_TOKEN=local-test GAMEWORLD_UPSTREAM_KEY=local-test \
  hermit check --no-probe --config examples/gameworld/prompt_only/smoke.yaml
```

## What a program can reach

SIGame's evaluator reads the game's private state, and its checkout holds the games, the objectives
(`task-contracts.json`) and the evaluator. So:

- The session runs in hermit's sandbox (bubblewrap, `enforce: required`), shown `utils/actor/` and the interface
  page: nothing of SIGame's checkout, the games, `utils/agent/` (the host service) or the service's records. It
  reaches the games only through `bin/submit` and `bin/status` (the service's forwarded port) and its model only
  through SIGame's budget proxy in the service (a token of the run's own; the endpoint's key stays in the service).
- The program runs where SIGame runs it: in SIGame's policy container (no network, 768 MB, SIGame's seccomp filter
  on exec, ptrace and every socket but a Unix one), on a frozen copy of `policy/` the service read without following links.
- The service plays only the development seed; the test seeds are played by the judge, from the service's own copy
  of the last submitted program. The judge reads the session's rounds from the service's records, never from the
  workspace.
- A session's frames, inputs and feedback are written into its workspace (`evidence/`, `versions/`); the
  evaluator's samples and scores stay in the service's state (`GAMEWORLD_OUT/game-service/`).

What this does not cover: many games show their score on screen, so a session can read progress from its frames
even though no score is sent; SIGame's "no score feedback" holds only for the evaluator's own numbers.

In prompt-only training, the learner can use completed training rollouts and judge feedback,
including development progress, to revise `ADAPTER.md` for later sessions. The developer gets
no private verdict during the game. The live smoke used no adapter and did not test training.

## Execution and budgets

Each task uses a Harbor-format directory. The prompt-only smoke uses one held-out seed and `run.yaml` uses three. SIGame runs the browser and policy in its own containers.
The host service separates development from replay. The actor receives the public task and evidence.
The judge reads the verifier metadata and uses the same game runtime for replay.

Each task's `task.toml` declares what it needs: no network, 1,536 MB (SIGame's developer container; checked only
when a run sets `environment.resources.memory_mb`, which these configs do not), and 18,600 seconds for a call
(SIGame's 18,000 for the session, which `agent.claude.timeout_s` sets, and the initial capture before it). The judge
gives each held-out game 900 seconds; `[verifier] timeout_sec` states their sum, which hermit applies only to a task's
own verifier script. The test seeds are in `[verifier.env]`, the task's private half: the rows the agent and the
learner read do not hold them, and the judge's result does not name them.

One session runs at a time (`agent.concurrency: 1`): the budget proxy accounts for the session that registered
last. Run one launch at a time. The prompt-only launcher writes `GAMEWORLD_OUT/tasks` and refreshes the splits.
The SIGame launcher creates a fresh `benchmark/tasks` under its run directory and uses a separate split per trial.

The session ends where SIGame's does, when its budget closes (its eighth submission, its output tokens spent): SIGame's
proxy then refuses the next request with a 402. Claude Code ends a 402 as a failed session, and hermit leaves that
unjudged (`hermit/trainer/rollout.py`). SIGame itself scores the run there. The game service therefore puts a front
on the proxy that passes everything through but that protocol refusal, which it answers as a finished turn of no
tokens ("the development session is over"; `session-ends.jsonl` in the service's state), so the session ends as
finished and is judged. That rewrite is this example's, not SIGame's; changing it in hermit (judge a 402 that closed
the protocol) would let the front go away. Only the protocol's two ends are so answered (`submission_limit`,
`output_token_budget`); any other closure (the services' pool spent, a deadline) stays a 402, a failed session. The
services' pool is one for the whole run (SIGame's `services up --output-token-limit`), and a request that fails counts
what it reserved: the service starts no session the pool cannot give its 262,144 tokens.

Hermit may empty a workspace and call `prepare` again on the same session (a retry). SIGame does not: its
`Workflow.setup_workspace` copies `policy_example.py` once, and the developer container keeps `policy/` for the
session. On a retry the game service restores the last frozen program, not the example.
Unsubmitted edits are lost. With no frozen program the session starts from the example.
For direct `engine.py play` calls, supply a new `--out` directory. The judge preserves interrupted
replays under `held-out/<session>/partial-*/`. These can be archived after the run.

## Verification

Run `python -m pytest examples/gameworld/utils/tests tests/methods/sigame -q` from the repository root. The tests use a
small catalog, a stand-in game engine and local HTTP fixtures. They require no model credentials.

To check the actual policy container, use SIGame's Python while the services are up and idle.
This starts one temporary worker with a synthetic frame. It makes no model or browser requests.

```bash
"$SIGAME_ROOT/.venv/bin/python" examples/gameworld/utils/benchmark/check_policy.py
```

All six checks passed at [SIGame `c3437bdc`](https://github.com/TabibitoQZP/SIGame/tree/c3437bdc84208974a05cfd784e7c3ab0be32cb75).
The worker could read its policy and write to scratch. It ran as a non-root
user, could not create a file beside its policy, could not see a marker outside its mounts and could
not open an IPv4 socket. This is a separate check of the game worker. The live evaluation sandbox
record covers the developer process.

For a live run, inspect `eval/none/summary.json`, the sandbox launch record and the service's frozen
policy hashes. Keep these files in the ignored output directory. The smoke does not establish image
equivalence with the upstream developer or cover prompt-only training.
