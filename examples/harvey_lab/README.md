# Harvey Legal Agent Benchmark (LAB)

Run [LAB v1.4.0](https://github.com/harveyai/harvey-labs/tree/v1.4.0) with
Hermit's Codex or Claude Code solver, Harbor task environments and LAB's original
rubric evaluator. The default subset has 300 tasks (60 train, 30 validation, 210 test).
The [full benchmark](#full-benchmark) has all 2,010.

## Setup

Use Python 3.12+, Git, curl, packaging, Docker with BuildKit and Harbor 0.25.0
on PATH. Run from the Hermit root in its activated environment.

```bash
umask 022   # the containers' users read the checkout
LAB="$HOME/harvey-lab-v1.4.0"
u=examples/harvey_lab/utils
git clone --filter=blob:none --no-checkout --depth 1 --branch v1.4.0 https://github.com/harveyai/harvey-labs.git "$LAB"
git -C "$LAB" sparse-checkout set --no-cone '/tasks/**/task.json'
git -C "$LAB" checkout --detach HEAD
python -m examples.harvey_lab.utils.sampling "$LAB"
```

The sampler verifies the pinned release and split hashes. It uses seed 42,
practice-area quotas and connected scenario/input families across all 2,010 tasks.
All 37 selected Firm Knowledge tasks share a corpus and are held out in test,
measuring unseen-domain and unseen-corpus transfer. Report this stratum separately.
For another sample size use `--size 200 --out /path/to/new-directory`.
Keep experiments with different splits separate.

Build the images for the local Docker architecture. Use `arch=amd64` on x86-64
or `arch=arm64` on Apple Silicon/AArch64.

```bash
arch=amd64
git -C "$LAB" sparse-checkout add '/lab_core/' '/pyproject.toml' '/README.md' '/LICENSE' '/uv.lock'
docker pull --platform "linux/$arch" python:3.13-slim
python "$u/image/build.py" "$LAB" "$arch" --tools
# Standalone grader for the subscription protocol and offline integration tests.
python "$u/image/build.py" "$LAB" "$arch"
```

The builder verifies source blobs, locked wheels, Pandoc and both CLI archives.
The native SDK image is `hermit-harvey-lab:1.4.0-tools`. Cross-built grader tags
have an architecture suffix. Prepare tasks on the same architecture as the Docker
daemon. Base image tags and host build tooling can change.

## Run a baseline

Single grading requires `LAB_ANTHROPIC_API_KEY`; dual grading also requires
`LAB_OPENAI_API_KEY`. Set these environment variables in a private shell before
starting. The solver needs its own Codex or Claude Code login. Harbor supplies SDK
credentials only to the separate verifier.

SDK requests can incur charges independently of a solver subscription. Both baseline
configs set `environment.harbor.infra_retries: 0`. A missing key or failed judge can
consume one solver run and any provider calls already made, leaving the task unscored.
Provider-internal retries, solver busy retries and manual reruns may still cost money.

Start with one test-split matter using the official single judge.

```bash
matter=contracts/commercial-vendor-customer/saas-api-subscription-term-negotiation/scenario-05
git -C "$LAB" sparse-checkout add "/tasks/$matter/documents/"
mkdir -p "$u/runtime"
printf '%s\n' "$matter" > "$u/runtime/smoke-selection.txt"
grep -Fx lab-98eb6355c70c94f7ffbc "$u/splits/test.txt" > "$u/runtime/smoke-test.txt"
: > "$u/runtime/empty.txt"
python -m examples.harvey_lab.utils.prepare "$LAB" --profile codex --judge single \
  --selection "$u/runtime/smoke-selection.txt" --out "$u/runtime/smoke"
hermit eval --config examples/harvey_lab/baseline/codex.yaml --adapter none \
  data.tasks=../utils/runtime/smoke environment.harbor.tasks_dir=runtime/smoke \
  data.train=../utils/runtime/empty.txt data.val=../utils/runtime/empty.txt \
  data.test=../utils/runtime/smoke-test.txt trainer.run_name=harvey-lab-smoke \
  environment.harbor.busy_retries=0 \
  agent.model.name=gpt-6-luna agent.model.effort=low agent.codex.usage_credits=false
```

On macOS without bubblewrap, the no-adapter smoke requires the explicit
`sandbox.enforce=best_effort` override. Harbor task isolation still applies.
Use the default required adapter sandbox on Linux and for adapter execution.

For the full subset, fetch the selected input trees (including the shared DMS)
and prepare the matching profile. This downloads the 300 selected tasks' inputs.

```bash
while IFS= read -r matter; do
  case "$matter" in
    firm-knowledge/tasks/*) printf '/tasks/firm-knowledge/dms/\n' ;;
    *) printf '/tasks/%s/documents/\n' "$matter" ;;
  esac
done < "$u/splits/selected.txt" | sort -u | git -C "$LAB" sparse-checkout add --stdin
python -m examples.harvey_lab.utils.prepare "$LAB" --profile codex --judge dual \
  --selection "$u/splits/selected.txt" --out "$u/runtime/codex"
hermit eval --config examples/harvey_lab/baseline/codex.yaml --adapter none
```

This evaluates all 210 test tasks. For Claude Code, use `--profile claude`,
`runtime/claude` and `baseline/claude.yaml`. Keep the verified LAB checkout
immutable at its original path on the local Docker daemon. Each task binds its
documents read-only and collects `/workspace/output`. The shared DMS is reused
without copying. The converter verifies source bytes against the pinned Git tree.
Use `--snapshot` only for independently verified exports and fresh output paths.

## Full benchmark

`utils/splits/all.txt` lists all 2,010 tasks. Report a score on it separately from the
300-task subset's.

An adapter trained on the subset has seen its 60 training tasks and was selected on its 30
validation tasks. Another 64 tasks are other scenarios of those tasks or share input files
with them. Evaluate such an adapter on `utils/splits/heldout.txt` instead: the remaining
1,856 tasks, the 210 test tasks among them. `hermit eval` does not check for this overlap.
`hermit check` reports it for `all.txt`, where it is expected without an adapter. A custom
sample's directory gets its own `heldout.txt`.

All 2,010 tasks take the following. Cost and time are estimates from a trial run of 27 tasks,
one from each practice area and none from the subset, with Claude Sonnet 5.6 as both agent and
judge.

- **Disk.** The inputs are a 1.9 GB download and take 5.1 GB on disk with the Git objects.
- **Judge calls.** 114,394 with a single judge and 228,788 with two, about 57 criteria per
  task and judge. The 210 test tasks need 11,672 and 23,344.
  `python -m examples.harvey_lab.utils.readiness --estimate "$LAB"` prints these counts.
- **Judge cost.** Roughly $4,000 to $6,000 with a single judge: 1.6 to 1.8 billion input and
  37 million output tokens at Claude Sonnet 4.6's list price ($3 and $15 per million in
  December 2026). The low end allows for Sonnet 4.6 counting fewer tokens than the trial
  run's judge. Each call repeats the deliverables' text, so longer ones cost more. Dual
  grading adds GPT-5.5, which is not estimated here.
- **Time.** In the trial run the agent took 5 minutes per task on average and 9 at most. The
  tasks had fewer criteria than most, so expect a week or more for all 2,010 one at a time,
  plus grading. Raise `agent.concurrency` as far as your login's limits allow. Each task
  container may use 4 GB of memory.

The commands below use four settings. Edit them and run the whole block, because `run` is
built from the others:

```bash
agent=codex
list=all
adapter=none
run=harvey-lab-$agent-$list-$(basename "$adapter")
```

- `agent` is `codex` or `claude`.
- `list` is `all` or `heldout`.
- `adapter` is `none` or an adapter's directory as an absolute path. A finished training run
  leaves its final adapter in `<run>/checkout`. The name `final` does not work here, because
  each part below has its own run name.
- `run` names the results, and the loop below skips a part that already has results under its
  name. Choose another name for a second adapter with the same folder name, another model or
  any other change.

Fetch every task's inputs and prepare them in a directory of their own.

```bash
git -C "$LAB" sparse-checkout add '/tasks/'
python -m examples.harvey_lab.utils.prepare "$LAB" --profile "$agent" --judge dual \
  --out "$u/runtime/$agent-all"
```

Always pass `--profile`. Without it each task gets its own copy of its documents, about
130 GB in all, because the 250 Firm Knowledge tasks share one 0.5 GB corpus.

`hermit eval` writes its results only when its last task ends, so an interrupted run leaves
none. Evaluate the list in parts of 50 tasks. After an interruption, run the loop again: it
skips the parts that have finished. In a new shell, first set `u`, the four settings and the
judge's API keys again. Without the keys the tasks still run, but none is scored.

To stop the loop, press Ctrl-C until the command ends. After the first press the part's waiting
tasks still run, but their results are lost.

```bash
runs=examples/harvey_lab/baseline/runs
split -l 50 "$u/splits/$list.txt" "$u/runtime/$list-"
for part in "$u/runtime/$list"-??; do
  name=$run-${part##*-}
  [ -n "$(find "$runs/$name/eval" -name summary.json 2>/dev/null)" ] && continue
  hermit eval --config "examples/harvey_lab/baseline/$agent.yaml" --adapter "$adapter" \
    data.tasks="../utils/runtime/$agent-all" environment.harbor.tasks_dir="runtime/$agent-all" \
    data.test="../utils/runtime/$(basename "$part")" trainer.run_name="$name" || break
done
cat "$runs/$run"-??/eval/*/results.jsonl > "$u/runtime/$run.jsonl"
python -m examples.harvey_lab.utils.metrics "$u/runtime/$run.jsonl"
```

Check two numbers in this summary:

- `attempts` must be the length of the list, 2,010 for `all` and 1,856 for `heldout`.
  Coverage does not show a missing part.
- `unscored` should be 0. A part counts as finished even when some of its tasks were not
  scored, for example after a judge outage. The command below lists such parts. Delete their
  folders under `baseline/runs` and run the loop again.

```bash
grep -L '"errors": 0,' examples/harvey_lab/baseline/runs/"$run"-??/eval/*/summary.json
```

## Grading

Harbor gives the separate verifier the collected files and private
`tests/task.json`. LAB handles matching, conversion and rubric scoring.
The task requests 4,096 MiB, a 3,600-second agent phase and at least 1,800 seconds for the
verifier. Larger rubrics get 10 seconds per judge call. With two judges this is up to
168 minutes in the subset (504 criteria) and 371 minutes in the full benchmark (1,114 criteria).
Hermit reserves 60 seconds for agent delivery.

- Single uses Claude Sonnet 4.6 and awards 1 only when every criterion passes.
- Dual uses Claude Sonnet 4.6 and GPT-5.5 and averages their all-pass scores
  and criterion rates.
- Missing deliverables can fail criteria. Harbor drops links that point outside the output
  directory, so such a file counts as missing. Other links, invalid matching responses,
  grading errors or a submission Harbor could not collect leave the attempt unscored,
  including after a solver timeout. An explicit null match is valid. Only aggregate
  rewards and counts leave the verifier.

Summarize one grading protocol at a time:

```bash
python -m examples.harvey_lab.utils.metrics /path/to/results.jsonl
python -m examples.harvey_lab.utils.readiness --estimate "$LAB"
```

Coverage is the scored fraction of recorded evaluation rows (one per task and repeat,
including any internal retries). Macro criterion rate weights tasks equally and pooled
rate weights criteria equally. Unscored attempts reduce coverage and are excluded from
both score means. Hermit's mean includes recorded zeros for errors. An adapter that
cannot be deployed scores 0. Keep private rubrics, raw trials and provider logs
outside learner access.

## Experimental Codex subscription judge

The host judge relays prompts from an offline, read-only LAB worker to fresh
Hermit CLI sessions. It uses the original rubric prompt and response parser.
The Harbor capture marker confirms artifact transport. The host judge supplies
the legal score. Report this protocol separately from SDK grading.

Confirm included subscription usage, disable paid overage, and check prerequisites
with `python -m examples.harvey_lab.utils.subscription --preflight`. The relay
requires strict Linux CLI sandboxing or an isolated Docker CLI with an allowlisted
proxy. Reuse the single-task manifests above and the standalone grader image.

```bash
python -m examples.harvey_lab.utils.prepare "$LAB" --profile codex --judge subscription \
  --selection "$u/runtime/smoke-selection.txt" --out "$u/runtime/subscription"
LAB_SUBSCRIPTION_INCLUDED_USAGE=1 hermit eval \
  --config examples/harvey_lab/baseline/codex.yaml --adapter none \
  data.tasks=../utils/runtime/subscription environment.harbor.tasks_dir=runtime/subscription \
  data.train=../utils/runtime/empty.txt data.val=../utils/runtime/empty.txt \
  data.test=../utils/runtime/smoke-test.txt \
  'environment.harbor.verifier={}' environment.harbor.reward_key=artifact_capture \
  environment.harbor.pass_reward=null environment.harbor.infra_retries=0 environment.harbor.busy_retries=0 \
  judge.path=../utils/subscription.py judge.name=score judge.mode=host \
  agent.model.name=gpt-6-luna agent.model.effort=low agent.codex.usage_credits=false \
  trainer.run_name=harvey-lab-subscription
```

The empty verifier override removes SDK hosts and credentials. The per-task judge
budget is the criterion count plus one possible filename match, capped by
`LAB_SUBSCRIPTION_MAX_CALLS` if set, with 1 MB of prompt text per call on average and a
minute per call (at least 30 minutes in all). Incomplete grading is unscored. There is no
automatic judge retry or API fallback. Provider-internal operations may add usage.

## Tests

```bash
python -m pytest examples/harvey_lab/utils/tests
```

Optional Docker/Harbor integration tests use scripted solvers and simulated model
responses. Fetch only these fixtures and build both images as described above.

```bash
git -C "$LAB" sparse-checkout add \
  '/tasks/corporate-ma/review-data-room-red-flag-review/documents/' \
  '/tasks/real-estate/extract-psa-key-terms/scenario-01/documents/' \
  '/tasks/contracts/banking/account-control-agreement-term-negotiation/documents/' \
  '/tasks/firm-knowledge/dms/matters/1001-00001/Antitrust Analysis/competitor-identification-chart.xlsx'
export HARVEY_LAB_METADATA="$LAB"
export HARVEY_LAB_SNAPSHOT="$LAB"
HARVEY_LAB_PROFILE=codex HARVEY_LAB_GRADING=1 python -m pytest --integration -q examples/harvey_lab/utils/tests
```

Use `HARVEY_LAB_PROFILE=claude` to exercise that network policy or
`HARVEY_LAB_PROFILE=offline` for Python-only trials.
