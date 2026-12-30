#!/usr/bin/env bash
# Evaluate, or train, on GameWorld through SIGame. Run it on the Linux host that has SIGame's checkout set up (its
# venv, its Docker images, the GameWorld games: SIGame's README) with SIGame's services up:
#   (cd "$SIGAME_ROOT" && uv run rgbgame services up --output-token-limit <262144 per session, all the run's>)
# (one pool for the whole run: restart it, services down then up, before the next run)
#
#   SIGAME_ROOT=/path/to/SIGame bash launch.sh eval --adapter none     # SIGame's developer, no adapter (run.yaml)
#   GAMEWORLD_CONFIG=smoke.yaml bash launch.sh eval --adapter none     # the smoke (its tasks: GAMEWORLD_PRESET=smoke)
#   bash launch.sh                                                     # train the prompt-only adapter (not verified)
#   GAMEWORLD_MODEL_ID=qwen3.8-max bash launch.sh ...                  # the developer's model (default qwen3.8-max)
#   GAMEWORLD_OUT=/big/disk/gameworld bash launch.sh ...               # the runs, the sessions, the service's records
#
# The model: GAMEWORLD_UPSTREAM_URL and GAMEWORLD_UPSTREAM_KEY (default: ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY,
# as SIGame's .env names them), an Anthropic Messages endpoint that takes images. Only the game service holds them:
# the sessions reach the model through SIGame's budget proxy in the service, with a token of this run's own.
#
# The launcher writes the tasks into $GAMEWORLD_OUT/tasks (utils/benchmark/prepare.py; smoke vs full only change the
# held-out seeds), starts the game service the actors reach through bin/submit (utils/agent/game_service.py, in
# SIGame's Python, on GAMEWORLD_SERVICE_PORT, default 8140; stopped when the run ends) and runs hermit. The sandboxes
# need bubblewrap (`bwrap`) on PATH.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
: "${SIGAME_ROOT:?set SIGAME_ROOT to the SIGame checkout}"   # no apostrophe in these messages: bash reads it as a quote
SIGAME_ROOT="$(cd "$SIGAME_ROOT" && pwd)"
SIGAME_PYTHON="${SIGAME_PYTHON:-$SIGAME_ROOT/.venv/bin/python}"
[[ -x "$SIGAME_PYTHON" ]] || { echo "no SIGame Python at $SIGAME_PYTHON (uv sync in SIGAME_ROOT)" >&2; exit 2; }
CONFIG="${GAMEWORLD_CONFIG:-run.yaml}"
HERMIT="${HERMIT_PYTHON:-python}"
[[ "$HERMIT" != */* || "$HERMIT" == /* ]] || HERMIT="$PWD/$HERMIT"
cd "$HERE"
# The endpoint SIGame runs with, from its .env when the environment names none (only these two lines are read).
dotenv() {
  [[ -f "$SIGAME_ROOT/.env" ]] || return 0
  sed -nE "s/^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*//p" "$SIGAME_ROOT/.env" \
    | tail -n 1 | tr -d '\r' | sed -E "s/^\"(.*)\"\$/\\1/; s/^'(.*)'\$/\\1/"
}
# The endpoint and its key are taken as a pair, from the first source that names both: GAMEWORLD_UPSTREAM_URL/_KEY,
# then SIGame's .env (the endpoint SIGame runs with), then ANTHROPIC_BASE_URL/_API_KEY (a shell's may name another
# provider, for another tool: never mixed with a key from elsewhere).
if [[ -n "${GAMEWORLD_UPSTREAM_URL:-}" && -n "${GAMEWORLD_UPSTREAM_KEY:-}" ]]; then SOURCE=GAMEWORLD_UPSTREAM_URL/_KEY
elif [[ -n "$(dotenv ANTHROPIC_BASE_URL)" && -n "$(dotenv ANTHROPIC_API_KEY)" ]]; then
  SOURCE="$SIGAME_ROOT/.env"
  GAMEWORLD_UPSTREAM_URL="$(dotenv ANTHROPIC_BASE_URL)" GAMEWORLD_UPSTREAM_KEY="$(dotenv ANTHROPIC_API_KEY)"
elif [[ -n "${ANTHROPIC_BASE_URL:-}" && -n "${ANTHROPIC_API_KEY:-}" ]]; then SOURCE=ANTHROPIC_BASE_URL/_API_KEY
  GAMEWORLD_UPSTREAM_URL="$ANTHROPIC_BASE_URL" GAMEWORLD_UPSTREAM_KEY="$ANTHROPIC_API_KEY"
else
  echo "name the model's Messages endpoint and its key: GAMEWORLD_UPSTREAM_URL and GAMEWORLD_UPSTREAM_KEY, or" \
       "ANTHROPIC_BASE_URL and ANTHROPIC_API_KEY in $SIGAME_ROOT/.env" >&2
  exit 2
fi
echo "model endpoint: ${GAMEWORLD_UPSTREAM_URL%%/v1*} (from $SOURCE)" >&2
# A request the endpoint never answers still spends the services' token pool (SIGame counts what it reserved).
curl -sS -o /dev/null --max-time 20 "$GAMEWORLD_UPSTREAM_URL" 2>/dev/null \
  || { echo "cannot reach the model endpoint ${GAMEWORLD_UPSTREAM_URL%%/v1*} from this machine (network, VPN?)" >&2; exit 2; }
MODEL="${GAMEWORLD_MODEL_ID:-qwen3.8-max}"
# The SIGame commit this example was written against; another one is run, but named.
PINNED=c3437bdc84208974a05cfd784e7c3ab0be32cb75
ACTUAL="$(git -C "$SIGAME_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
[[ "$ACTUAL" == "$PINNED" ]] || echo "note: SIGAME_ROOT is at $ACTUAL, not the pinned $PINNED" >&2
[[ -z "$(git -C "$SIGAME_ROOT" status --porcelain --untracked-files=no 2>/dev/null)" ]] \
  || echo "note: SIGAME_ROOT has uncommitted changes" >&2

CONFIG_NAME="$(basename -- "$CONFIG")"
if [[ -n "${GAMEWORLD_PRESET:-}" ]]; then PRESET="$GAMEWORLD_PRESET"
elif [[ "$CONFIG_NAME" == smoke* ]]; then PRESET=smoke
else PRESET=full
fi
OUT="${GAMEWORLD_OUT:-$HERE/../runs}"
mkdir -p "$OUT/sessions" "$OUT/logs" "$OUT/game-service" && OUT="$(cd "$OUT" && pwd)"
TASKS="$OUT/tasks"
PREPARE=()
if [[ "${1:-}" == sigame ]]; then
  TASKS="$OUT/benchmark/tasks"
  PREPARE=(--tasks-only)
fi
"$HERMIT" ../utils/benchmark/prepare.py --preset "$PRESET" --sigame-root "$SIGAME_ROOT" --tasks-dir "$TASKS" "${PREPARE[@]}"
STATE="$OUT/game-service"
PORT="${GAMEWORLD_SERVICE_PORT:-8140}"
NONCE="$$-$RANDOM-$(date +%s%N)"
GAMEWORLD_PROXY_TOKEN="$("$HERMIT" -c 'import secrets; print(secrets.token_hex(24))')"
SERVICE_CMD=("$SIGAME_PYTHON" ../utils/agent/game_service.py --port "$PORT" --sigame-root "$SIGAME_ROOT"
             --tasks "$TASKS" --workspaces "$OUT/sessions" --workspaces "$OUT/logs"
             --state "$STATE" --nonce "$NONCE")
if command -v systemd-run >/dev/null; then             # SIGame bounds its controller so (gpa/cli.py: main)
  SERVICE_CMD=(systemd-run --user --scope --quiet --property=MemoryMax=1920M --property=MemorySwapMax=0
               "${SERVICE_CMD[@]}")
fi
GAMEWORLD_UPSTREAM_URL="$GAMEWORLD_UPSTREAM_URL" GAMEWORLD_UPSTREAM_KEY="$GAMEWORLD_UPSTREAM_KEY" \
  GAMEWORLD_PROXY_TOKEN="$GAMEWORLD_PROXY_TOKEN" GAMEWORLD_MODEL_ID="$MODEL" \
  "${SERVICE_CMD[@]}" > "$OUT/game-service.log" 2>&1 &
SERVICE=$!
trap 'kill "$SERVICE" 2>/dev/null || true' EXIT
health() { curl -sf "http://127.0.0.1:$PORT/health" 2>/dev/null || true; }
ours() { health | grep -qF "\"nonce\": \"$NONCE\""; }
for _ in $(seq 1 60); do
  ours && break
  kill -0 "$SERVICE" 2>/dev/null \
    || { echo "the game service failed (port $PORT taken? SIGame's services down?): $OUT/game-service.log" >&2; exit 1; }
  sleep 1
done
ours || { echo "the game service did not come up on port $PORT: $OUT/game-service.log" >&2; exit 1; }
PROXY_PORT="$(health | "$HERMIT" -c 'import json, sys; print(json.load(sys.stdin)["proxy_port"])')"

export GAMEWORLD_SERVICE_URL="http://127.0.0.1:$PORT" GAMEWORLD_BASE_URL="http://127.0.0.1:$PROXY_PORT/v1" \
  GAMEWORLD_PROXY_TOKEN GAMEWORLD_DIRECT_BASE_URL="$GAMEWORLD_UPSTREAM_URL" GAMEWORLD_UPSTREAM_KEY \
  GAMEWORLD_STATE="$STATE" SIGAME_ROOT SIGAME_PYTHON                        # the judge's

# Parse the exit before starting a long run. If this file changes while Hermit is running,
# Bash must not resume reading the edited file at the old byte offset. Keep the EXIT trap.
{
  if [[ "${1:-}" == sigame ]]; then
    shift
    unset GAMEWORLD_UPSTREAM_KEY GAMEWORLD_DIRECT_BASE_URL ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN
    "$HERMIT" ../sigame/run.py "$OUT" "$MODEL" "$@"
  else
    MODE=train
    if [[ "${1:-}" == train || "${1:-}" == eval ]]; then MODE="$1"; shift; fi
    # In the sandbox a call's workspace lies in its own directory under agent.params.logs (hermit/isolate.py).
    "$HERMIT" -m hermit.cli "$MODE" --config "$CONFIG" "data.tasks=$TASKS" \
      "agent.params.workspaces=$OUT/sessions" "agent.params.logs=$OUT/logs" \
      "agent.model.ref=gameworld/$MODEL" "evolver.params.model=gameworld-direct/$MODEL" \
      "trainer.output_dir=$OUT" "trainer.tree_dir=$OUT/trees/$(basename "$CONFIG" .yaml)" "$@"
  fi
  exit "$?"
}
