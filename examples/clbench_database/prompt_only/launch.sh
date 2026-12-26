#!/bin/bash
# The prompt-only baseline on CL-Bench through the framework: the host of ../mwm/launch.sh (the host model, effort
# high, native tools) over a prompt-only adapter (ADAPTER.md as its context, no tools); learner = the built-in
# Codex Evolver (codex + the learner model through a metering relay), one fresh session per step, no bootstrap.
#
#   MW_TAG=po_db_flash    WM_PORT=3441 MW_ORDERS="0" ./launch.sh
#   MW_TAG=po_poker_flash WM_PORT=3451 MW_ORDERS="0" ./launch.sh
#   MW_MODEL=vllm/Qwen/Qwen3-30B-A3B-Instruct-2507-FP8 VLLM_BASE_URL=http://127.0.0.1:8102/v1 \
#     MW_TAG=po_poker_local WM_PORT=3471 MW_ORDERS="0" ./launch.sh                # a local vLLM server
#
# Models are backend references, <backend>/<model id> (`hermit backends list`; hermit/agent/model/backends.py):
# MW_MODEL names the host's and the learner's model alike, MW_HOST_MODEL and MW_EVOLVER_MODEL either alone (default
# GLM 5.3 Flash on Fireworks). The backend's key variable (FIREWORKS_API_KEY, ...) must be set, or MW_KEY_FILE holds
# the key (default ~/code/metaworld/.fireworks, read for the fireworks backend only). The learner's backend must
# serve the Responses API (Codex speaks nothing else; vLLM and SGLang do).
#
# Per tag: a host wire meter (WM_PORT) and a learner wire meter with the rewrites codex needs (WM_PORT+1), each in
# front of its model's backend. Per order: a task directory <runs>/<tag>/order<i>/task (host workspace, current_db,
# the host's evidence records, outcomes.jsonl) and one `hermit train` run, <runs>/<tag>/<tag>-o<i>. Run the
# venue's prepare.py first. MW_TRAIN_SPLIT names another split file (a prefix of the order's stream, for a smoke run).
set -eu
VENUE=database
HERE=$(cd "$(dirname "$0")" && pwd)
FRAMEWORK=$(cd "$HERE/../../.." && pwd)
CODE=${MW_CODE:-$HOME/code}
CLBENCH=${MWM_CLBENCH:-$CODE/clbench}
METAWORLD=${MWM_METAWORLD:-$CODE/metaworld}
RUNS=${MW_RUNS:-$CODE/metaworld-runs}
TAG=${MW_TAG:?set MW_TAG}
WM_PORT=${WM_PORT:?set WM_PORT}
# Any Python with the framework's dependencies; PYTHONPATH below makes it import THIS checkout.
PY=${MW_FRAMEWORK_PYTHON:-$FRAMEWORK/.venv/bin/python}
METER=${MW_WIRE_METER:-$FRAMEWORK/hermit/runtime/wire_meter.py}
[ -z "${MW_MODEL_ID:-}" ] || { echo "REFUSING: MW_MODEL_ID is gone; set MW_MODEL (or MW_HOST_MODEL) to a <backend>/<model id> reference"; exit 1; }
MODEL=${MW_MODEL:-fireworks/accounts/fireworks/models/glm-5p3-flash}
HOST_MODEL=${MW_HOST_MODEL:-$MODEL}
EVOLVER_MODEL=${MW_EVOLVER_MODEL:-$MODEL}
EFFORT=${MW_EFFORT:-high}
# The learner model's context window, told to codex: MW_CONTEXT_WINDOW, else what the backend declares, else 1M
# for Fireworks (the runs in the README used it); empty leaves codex's own default.
META_PORT=$((WM_PORT+1))
TASKDIR=$FRAMEWORK/examples/clbench_database/utils/benchmark
export PYTHONPATH=$FRAMEWORK${PYTHONPATH:+:$PYTHONPATH}

# The two models resolved on their backends (the shell form of hermit.agent.model.backends: HOST_* and EVOLVER_*).
resolve() { "$PY" -m hermit.agent.model.backends shell "$2" | sed "s/^HA_/$1_/"; }
# HOST_MODEL stays the reference; HOST_MODEL_ID is the model's id on its backend (same for EVOLVER_*).
eval "$(resolve HOST "$HOST_MODEL")"; [ -n "${HOST_MODEL_ID:-}" ] || { echo "REFUSING: cannot resolve $HOST_MODEL"; exit 1; }
eval "$(resolve EVOLVER "$EVOLVER_MODEL")"; [ -n "${EVOLVER_MODEL_ID:-}" ] || { echo "REFUSING: cannot resolve $EVOLVER_MODEL"; exit 1; }
CTX=${MW_CONTEXT_WINDOW:-$EVOLVER_CONTEXT_WINDOW}; [ -n "$CTX" ] || [ "$EVOLVER_BACKEND" != fireworks ] || CTX=1048576
EVOLVER_ARGS="[-c, model_reasoning_effort=\"$EFFORT\"${CTX:+, -c, model_context_window=$CTX}]"
need_key() {  # the backend's key variable: from the environment, else MW_KEY_FILE (the key of MW_KEY_BACKEND, default
  # fireworks); required unless the backend says not
  local var=$1 required=$2 backend=$3 file=${MW_KEY_FILE:-$METAWORLD/.fireworks}
  [ -n "$var" ] || return 0
  if [ -z "${!var:-}" ] && [ -f "$file" ] && [ "$backend" = "${MW_KEY_BACKEND:-fireworks}" ]; then
    export "$var=$(cat "$file")"
  fi
  [ "$required" = 1 ] && [ -z "${!var:-}" ] && { echo "REFUSING: $var is not set (the key of backend $backend)"; exit 1; }
  return 0
}
need_key "$HOST_API_KEY_ENV" "$HOST_KEY_REQUIRED" "$HOST_BACKEND"
need_key "$EVOLVER_API_KEY_ENV" "$EVOLVER_KEY_REQUIRED" "$EVOLVER_BACKEND"
case " $EVOLVER_APIS " in *" responses "*) ;; *) echo "REFUSING: backend $EVOLVER_BACKEND does not serve the Responses API, which codex needs"; exit 1;; esac
# The host calls through clbench's litellm: its id, its key variable (a placeholder for a keyless server), its prices.
export MWM_HOST_MODEL=$HOST_LITELLM_MODEL
HOST_KEY=""; [ -n "$HOST_API_KEY_ENV" ] && HOST_KEY=${!HOST_API_KEY_ENV:-}
[ -n "${!HOST_LITELLM_KEY_ENV:-}" ] || export "$HOST_LITELLM_KEY_ENV=${HOST_KEY:-local}"
[ -n "$HOST_PRICE_INPUT" ] && export MW_COST_IN_PER_M=$HOST_PRICE_INPUT MW_COST_OUT_PER_M=$HOST_PRICE_OUTPUT
export CLB_SKIP_BASELINE=1 CLB_REQUEST_TIMEOUT=600 CLB_REASONING_EFFORT=$EFFORT
# clbench's host calls litellm, which runs offline in the task sandbox (no network but the meter): its bundled model
# map does not know GLM 5.3 Flash on Fireworks and would refuse the host's tool_choice="auto" unless unsupported
# parameters are dropped, and it reads that map without trying the network first. litellm reads both as bool(str).
export LITELLM_DROP_PARAMS=${LITELLM_DROP_PARAMS:-True} LITELLM_LOCAL_MODEL_COST_MAP=${LITELLM_LOCAL_MODEL_COST_MAP:-True}
export MWM_CLBENCH=$CLBENCH MWM_METAWORLD=$METAWORLD
if [ "$VENUE" = database ]; then
  export CLB_SCORING=accuracy CLB_QUERY_BUDGET=${CLB_QUERY_BUDGET:-0} MW_META_SQL=1
  grep -q 'SCORING_UNLIMITED' "$CLBENCH/src/tasks/database_exploration/prompts.py" \
    || { echo "REFUSING: task prompt lacks the accuracy scoring sentence"; exit 1; }
fi

command -v codex >/dev/null || { echo "REFUSING: codex CLI not on PATH"; exit 1; }
[ -d "$TASKDIR/tasks" ] || { echo "REFUSING: run $TASKDIR/prepare.py first"; exit 1; }

# The meters this launch starts stop within a second or two of the processes that use them ending (#82): its own and
# those of any launch that reuses one. Each launch on a port lists its processes in the port's users file, emptied
# when the meter stops; a launch reuses a running meter only if it is still up on a second look (one being stopped is
# gone by then).
METERS=() OWNED=() PORTS=()
meter_users() { echo "/tmp/hermit-wire-meter-$(id -u)-$1.users"; }   # port: /tmp, which every launch on it shares
meter_started() {  # port pid: a meter this launch started, this launch one of its users
  { echo $$ >> "$(meter_users "$1")" || true; } 2>/dev/null
  METERS+=("$2"); OWNED+=("$1")
}
stop_meters_after() {  # pid...: what this launch leaves running; the meters it started stop after every user
  local port files=()
  [ $# -eq 0 ] || for port in ${PORTS[@]+"${PORTS[@]}"}; do
    printf '%s\n' "$@" >> "$(meter_users "$port")" 2>/dev/null || true; done
  [ ${#METERS[@]} -gt 0 ] || return 0
  for port in "${OWNED[@]}"; do files+=("$(meter_users "$port")"); done
  setsid nohup bash -c 'while :; do up=
      for p in $(cat $1 2>/dev/null); do kill -0 "$p" 2>/dev/null && { up=1; break; }; done
      [ -n "$up" ] || break; sleep 1; done
    for f in $1; do : > "$f"; done 2>/dev/null    # a launch listed after this look finds the meter gone and starts one
    for m in $2; do kill -- "-$m" 2>/dev/null || kill "$m" 2>/dev/null || true; done' _ "${files[*]}" "${METERS[*]}" \
    > /dev/null 2>&1 < /dev/null &
}
meter_health() {  # port: the /health of a meter still up three seconds on, this launch listed as one of its users first
  curl -s -m 2 "http://127.0.0.1:$1/health" > /dev/null 2>&1 \
    && { echo $$ >> "$(meter_users "$1")" || true; } 2>/dev/null \
    && sleep 3 && curl -s -m 2 "http://127.0.0.1:$1/health" 2>/dev/null
}
trap 'stop_meters_after ${PIDS[@]+"${PIDS[@]}"}' EXIT   # after the trainings started below, if any
start_meter() {  # port upstream ledger log [extra env...]: a meter already on the port must face the same upstream
  local port=$1 upstream=$2 ledger=$3 log=$4 health; shift 4
  PORTS+=("$port")                                  # started here or reused: this launch's processes use it
  if health=$(meter_health $port); then
    case "$health" in *"\"upstream\": \"$upstream\""*) echo "wire meter already on port $port -> $upstream";;
      *) echo "REFUSING: port $port has a wire meter facing another or an unknown upstream ($health); choose another WM_PORT"; exit 1;; esac
  else
    env "$@" PORT=$port LEDGER="$ledger" LEDGER_RESUME=1 UPSTREAM="$upstream" \
      setsid nohup "$PY" "$METER" > "$log" 2>&1 < /dev/null &
    meter_started $port $!
    echo "wire meter pid $! port $port -> $upstream"; sleep 2
  fi
}
mkdir -p "$RUNS/$TAG"
start_meter $WM_PORT "$HOST_ORIGIN" "$RUNS/$TAG/wire_ledger.json" "$RUNS/$TAG/wire_meter.log"
start_meter $META_PORT "$EVOLVER_ORIGIN" "$RUNS/$TAG/meta_wire_ledger.json" "$RUNS/$TAG/meta_wire_meter.log" \
  REWRITE_DEVELOPER_ROLE=$EVOLVER_REWRITE_DEVELOPER_ROLE REWRITE_STRIP_SERVER_TOOLS=1 REWRITE_REPAIR_TOOL_ARGS=1 \
  DUMP_REJECTED="$RUNS/$TAG/rejected"

stamp() {  # a checkout's revision for the setting stamp; "unknown" for a directory that is not there (metaworld is not needed here)
  [ -d "$1" ] || { echo unknown; return; }
  echo "$(git -C "$1" rev-parse --short HEAD 2>/dev/null || echo unknown)$([ -n "$(git -C "$1" status --porcelain 2>/dev/null)" ] && echo -dirty || true)"
}
HEAD=$(stamp "$FRAMEWORK"); CLB_HEAD=$(stamp "$CLBENCH"); MW_HEAD=$(stamp "$METAWORLD")

PIDS=()
for i in ${MW_ORDERS:-0}; do
  WD="$RUNS/$TAG/order$i/task"
  [ -e "$RUNS/$TAG/$TAG-o$i" ] && { echo "REFUSING: $RUNS/$TAG/$TAG-o$i exists"; exit 1; }
  [ -e "$WD" ] && { echo "REFUSING: $WD exists"; exit 1; }
  mkdir -p "$WD/evidence"
  : > "$WD/current_db"
  # The host runners keep the venue's record store under the task directory (the learner here reads the
  # framework's learning material, not this store); the database runner needs the first question's database.
  "$PY" -m hermit.agent.evolver.methods.mwm.evidence.readme --evidence "$WD/evidence" --from "$HERE/../utils/benchmark/task-info/mwm/contract/env_evidence.md"
  if [ "$VENUE" = database ]; then
    "$CLBENCH/.venv/bin/python" "$FRAMEWORK/examples/clbench_database/utils/agent/database_runner.py" --register-first $i \
      --workdir "$WD" --clbench "$CLBENCH" --framework "$FRAMEWORK"
  fi
  # The learner's model through its meter: the backend copied to the metered URL, the Evolver bound to it (the
  # Trainer derives codex's provider settings from the binding and passes its key variable into the learner's
  # sandbox, the meter's port forwarded).
  LEARNER="{from: '$EVOLVER_BACKEND', base_url: 'http://127.0.0.1:$META_PORT/${TAG}_o${i}_meta$EVOLVER_PATH'}"
  LOG="$RUNS/$TAG/order$i/run.log"
  echo "=== setting stamp: venue=$VENUE method=prompt-only framework=$HEAD clbench=$CLB_HEAD metaworld=$MW_HEAD" \
       "host_model=$HOST_MODEL host_effort=$EFFORT evolver=codex evolver_model=$EVOLVER_MODEL evolver_effort=$EFFORT" \
       "meter=$META_PORT shuffle=false bucket=${TAG}_o$i ===" > "$LOG"
  MWM_TASK_WORKDIR="$WD" CLB_API_BASE="http://127.0.0.1:$WM_PORT/${TAG}_o$i$HOST_PATH" \
    setsid -w nohup "$PY" -m hermit.cli train --config "$HERE/run.yaml" \
      "trainer.run_name=$TAG-o$i" "trainer.output_dir=$RUNS/$TAG" \
      "environment.env=[MWM_*, CLB_*, MW_*, LITELLM_*, $HOST_LITELLM_KEY_ENV]" \
      "data.train=${MW_TRAIN_SPLIT:-$TASKDIR/splits/order$i.txt}" \
      "backends.learner=$LEARNER" "evolver.params.model=learner/$EVOLVER_MODEL_ID" \
      "evolver.params.args=$EVOLVER_ARGS" \
      >> "$LOG" 2>&1 < /dev/null &
  PIDS+=("$!")
  echo "order $i -> pid $! log $LOG"
  sleep 3
done

# MW_WAIT=1 (docker/offline.sh run sets it): wait for every training started above and exit non-zero when one failed,
# so the caller sees the trainings' outcome, not only this launcher's.
if [ "${MW_WAIT:-0}" = 1 ]; then
  failed=0
  for pid in "${PIDS[@]}"; do wait "$pid" || failed=$((failed + 1)); done
  [ "$failed" = 0 ] || { echo "$failed of ${#PIDS[@]} training run(s) failed: see each order's run.log" >&2; exit 1; }
fi
