# GameWorld with SIGame

Evaluate Claude Code as SIGame's developer on GameWorld's real-time browser games: the session writes
`policy/policy.py`, submits up to eight one-minute games on a development seed, and the judge replays the last
program on held-out seeds. The example uses the prompt-only template; only evaluation with `--adapter none` has
been verified.

The [GameWorld README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/gameworld) has the protocol,
the files, and the smoke numbers.

## Requirements

Linux with Python 3.12+, Git, Claude Code, bubblewrap, curl, Docker with cgroup v2, and a SIGame checkout at
[`c3437bdc`](https://github.com/TabibitoQZP/SIGame/tree/c3437bdc84208974a05cfd784e7c3ab0be32cb75) (`uv sync`,
games, images, `rgbgame-eval.slice`). An image-capable Anthropic Messages endpoint (`GAMEWORLD_UPSTREAM_URL` and
`GAMEWORLD_UPSTREAM_KEY`, or `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` in SIGame's `.env`).

## Smoke

Activate the Hermit environment and run from the Hermit root with a fresh service budget.
Use the launcher to bind the model and game service endpoints and set up the judge.

```bash
export SIGAME_ROOT=/path/to/SIGame
(cd "$SIGAME_ROOT" && uv run rgbgame services up --output-token-limit 524288)
GAMEWORLD_CONFIG=smoke.yaml bash examples/gameworld/prompt_only/launch.sh eval --adapter none
```

The launcher generates ignored task directories under `GAMEWORLD_OUT/tasks` and split lists under
`utils/benchmark/splits/`. Smoke uses one replay seed for `01_05`. The default full evaluation uses
three seeds on 17 test games. Overriding `data.test=../utils/benchmark/splits/objective05.txt`
includes all 34 fifth objectives, including the 17 training games. See the README for budgets.

Inspect `eval/none/summary.json`, the sandbox launch record and the service's frozen policy hashes under
`GAMEWORLD_OUT`. One 2048 task does not measure cross-game performance.

## Tests

```bash
python -m pytest examples/gameworld/utils/tests -q
```

The tests use a small catalog and a stand-in engine. They need POSIX (`O_NOFOLLOW`) and no model credentials.
