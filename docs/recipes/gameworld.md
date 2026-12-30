# GameWorld

Each GameWorld task asks a developer to write a Python program that plays a browser game from
screenshots. The continuous developer makes all submissions in one rollout. The [SIGame
Evolver](../methods/sigame.md) submits one program per training step and resumes its developer
after seeing the game's public evidence. A new task starts from scratch in both cases.

## Requirements

Linux with Python 3.12+, Git, Claude Code, bubblewrap, curl, Docker with cgroup v2, and a SIGame checkout at
[`c3437bdc`](https://github.com/TabibitoQZP/SIGame/tree/c3437bdc84208974a05cfd784e7c3ab0be32cb75) (`uv sync`,
games, images, `rgbgame-eval.slice`). An image-capable Anthropic Messages endpoint (`GAMEWORLD_UPSTREAM_URL` and
`GAMEWORLD_UPSTREAM_KEY`, or `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` in SIGame's `.env`).

## Run one task

Follow the [GameWorld setup](https://github.com/Infini-AI-Lab/hermit/blob/main/examples/gameworld/README.md#setup)
to install SIGame at `c3437bdc`, start its services and configure an image-capable Messages endpoint.
From the Hermit root, run one command at a time. Provide a fresh service budget before each run.

```bash
export SIGAME_ROOT=/path/to/SIGame
GAMEWORLD_CONFIG=smoke.yaml bash examples/gameworld/prompt_only/launch.sh eval --adapter none
# After restarting the SIGame services with a fresh token pool
bash examples/gameworld/sigame/launch.sh
```

Both commands use `01_05` (2048, target 1,024 points), development seed 42 and replay seed 1001.
The budget is eight submissions, up to 60 seconds per game, 262,144 developer output tokens
and 18,000 seconds of development. The actor is the submitted program. Only the developer calls a model.

The continuous developer uses `GAMEWORLD_OUT/tasks`. The SIGame launcher writes its own
`benchmark/tasks` and `results.json` under the new run directory printed at startup.

The prompt-only launcher regenerates the ignored split lists. Its default full evaluation uses
17 test games. The `objective05.txt` override includes all 34 games, including training games.
Use the launchers to configure endpoints and the judge. Both live developer runs in the table
predate the workspace skill update. See the README for the later baseline check.

## Smoke results

Each developer path ran once under Linux on WSL with Claude Code 2.1.341, `qwen3.8-max`, no explicit effort
setting and concurrency 1. Dollar costs were unavailable.

| Path | Submissions | Best progress on seed 42 | Last points on seed 42 | Replay points on seed 1001 | Replay progress | Output tokens |
|---|---:|---:|---:|---:|---:|---:|
| Unchanged starting program | 0 | 0.0 | 0 | 0 | 0.0 | 0 |
| Continuous developer | 8 | 1.0 | 1,420 | 2,708 | 1.0 | 77,307 |
| SIGame | 1 | 1.0 | 1,616 | 1,320 | 1.0 | 60,238 |

The starting program is SIGame's unmodified `policy_example.py`. A separate engine check ran it for
300 ticks per seed, with no developer submissions. Both scores were valid. The table reports the
starting program's direct score on seed 42 in the development column.

Hermit completed the baseline evaluation with zero errors in 2,596.4 seconds. The original wrapper
reported a shell error after the result was written. The SIGame developer stopped on the resumed turn
after one valid game. Its 2,578.3 seconds measure development before replay. Both replays used the
last submission's verified files. The runs cover the submission and replay paths. A single task with
no second SIGame submission cannot establish an improvement from learning or a cost advantage.

## Compare several tasks

Explicit task IDs use the full replay preset (1001, 1002 and 1003), even for one ID.
For a paired comparison, fix the tasks before running and pass the same IDs to both paths.
Keep the list outside the generated splits directory, which the launcher rewrites.

```bash
mkdir -p examples/gameworld/runs
tasks="$PWD/examples/gameworld/runs/pair.txt"
printf '%s\n' 02_05 04_05 > "$tasks"
GAMEWORLD_CONFIG=run.yaml GAMEWORLD_PRESET=full bash examples/gameworld/prompt_only/launch.sh eval --adapter none "data.test=$tasks"
# After restarting the SIGame services with a fresh token pool
bash examples/gameworld/sigame/launch.sh 02_05 04_05
```

Read the baseline's `results.jsonl` and the method's `results.json`. Compare frozen progress by task
and report incomplete trials separately. `--adapter none` still gives the developer time to edit the
program. For a learning comparison, also measure the unchanged starting program on each task. The multi-task
commands above are a recipe for a future comparison.

## Tests

```bash
python -m pytest examples/gameworld/utils/tests tests/methods/sigame -q
```

The tests use a small catalog and a stand-in engine. They need POSIX (`O_NOFOLLOW`) and no model credentials.
