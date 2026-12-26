# Prepare eight benchmarks for Hermit with Harbor

[bench.py](bench.py) converts local releases into Harbor task directories, indexes them with
Hermit and writes one run configuration per benchmark. Each trial uses Hermit's Harbor
environment and the environment judge. The example uses installed Hermit APIs from this
checkout and keeps the optional converter dependencies separate.

For reported results, follow the [study protocol](STUDY.md). It separates release
evaluation from adaptation and provides optional checks before and after a run.

## First run without a model

Use Git, uv (or Python with pip) and Docker Compose v2. From the repository root run

```bash
cd examples/harbor_benchmarks
OSWORLD_CHECK=1 ./setup.sh
export LITELLM_LOCAL_MODEL_COST_MAP=True
py=.local/hermit-env/bin/python
"$py" bench.py metaworld --source adapters/metaworld/ml45.json --out build/meta
"$py" check.py build/meta
"$py" checks/rollout.py build/meta metaworld-reach-v3
"$py" checks/rollout.py build/meta metaworld-reach-v3 --negative
```

The two fixed controls should earn 1 and 0. Only the last two commands start Docker.
Installation creates three virtual environments under `.local/` and retrieves the
[Harbor adapter sources](https://github.com/harbor-framework/harbor/tree/3fec2719c2e0e4270e55d771df5898557eeba9c0/adapters).
The runtime is Harbor 0.25.0. Omit `OSWORLD_CHECK=1` to skip dependencies for the local
Calc evaluator test. Fetch datasets separately under their upstream terms. Use trusted
releases only. Protect all local data and outputs, including private test cases and traces.

## Choose a benchmark

Use `"$py" bench.py NAME --source PATH --out build/NAME`. Select a fresh output directory.
The default [research sample](STUDY.md#fixed-research-sample) uses up to 50 train,
24 validation and 100 test tasks from the corresponding partitions. Preparation
still converts the complete input. Only the number of trials falls. Pass `--full`
to use every eligible task in each partition for a complete study.

For a quick installation check pass `--limit 3`. On sources with existing splits this cycles through
training, validation and test data. A bundle needs at least one test task.

| Name | Input and scoring | Agent phase (s) | Usable agent time (s) | Verifier (s) | Memory |
|---|---|---:|---:|---:|---:|
| `swebench_multilingual` | [Test Parquet](https://huggingface.co/datasets/SWE-bench/SWE-bench_Multilingual/tree/846e647b9f33c0b51b739d005d13d85493c9af09/data) or JSONL. Repair a repository and pass its regression tests. | 3000 | 2940 | 3000 | 8 GiB |
| `mbpp` | [Google MBPP JSONL](adapters/mbpp/README.md). Zero-shot with three public assertions. The optional MBPP+ input uses its own evaluation protocol. | 600 | 540 | 180 | 4 GiB |
| `livecodebench` | [Code generation lite v6](https://huggingface.co/datasets/livecodebench/code_generation_lite/tree/0fe84c3912ea0c4d4a78037083943e8f0c4dd505). Use a single JSONL or a directory containing only test.jsonl and test2 through test6.jsonl. Python submissions must pass public and private cases. | 360 | 324 | 180 | 2 GiB |
| `alfworld` | [TextWorld release](adapters/alfworld/README.md). Issue up to 50 actions with `alf`. The verifier replays the trajectory. | 1200 | 1140 | 120 | 4 GiB |
| `chartqa` | [ChartQA directory](adapters/chartqa/README.md). Relaxed accuracy with a 5% tolerance for nonzero numbers. | 300 | 270 | 30 | 2 GiB |
| `docvqa` | [Single-page DocVQA directory](adapters/docvqa/README.md). ANLS on the labelled validation set as a local holdout. | 300 | 270 | 30 | 2 GiB |
| `osworld` | [Ubuntu evaluation_examples](https://github.com/xlang-ai/OSWorld/tree/824274da89357f35f0be3d2dcb5c1f568c0ebf80/evaluation_examples), including test_all.json and examples/. Use `desktop` to act on a guest. Upstream evaluators score its state. | 900 | 840 | 900 | 8 GiB |
| `metaworld` | [Manifest](adapters/metaworld/ml45.json). Mean MuJoCo success across seeds. [Custom goal-observable policy coding](adapters/metaworld/README.md) differs from original ML45. | 1800 | 1740 | 600 | 4 GiB |

Hermit reserves the smaller of 60 seconds or 10% of each Harbor agent phase for
log delivery. The usable time includes every command in that phase. Generated runs
leave `agent.timeout_min`, `environment.harbor.agent_timeout_sec` and memory
overrides unset. The task file controls memory and the verifier timeout.

The two [image QA tasks](adapters/document_qa/README.md) default to offline containers, with
model calls made by AnswerAgent on the host. Other agents use the public network for the
CLI. MBPP, ALFWorld, Meta-World and OSWorld inherit Harbor's public network default.
None of the eight needs extra task-specific `allowed_hosts`. Hermit adds the CLI's
model hosts when the task has no public network. Verifiers are separate and offline
for MBPP, LiveCodeBench, ALFWorld and Meta-World.
SWE and OSWorld retain the upstream shared verifier and public networking. Only run
trusted task definitions in isolated Docker infrastructure. OSWorld additionally needs
an x86-64 Linux host with KVM, TUN, NET_ADMIN, a 40 GiB disk allocation and a
`harbor-osworld-cache` Docker volume for the downloaded Ubuntu image.
On hosts where the bridge cannot route to the guest, pass `--osworld-network user`.
This retains the VM address inside the launcher, uses QEMU port forwarding and sends the
health check, desktop client and verifier to container loopback. It still needs KVM and
the upstream VM privileges. The default `upstream` leaves the original network intact.
The generated task lock covers the selected layout.

[Three upstream adapters](adapters/upstream/convert.py) read frozen local inputs.
The converter quotes SWE's parser heredoc and checks grading completion. LiveCodeBench
exposes only public examples and function metadata to the interactive checker. It stores
the decoded private cases as JSON arrays in the separate verifier, so budget disk space for
uncompressed test data. Feedback reports pass/fail without case output. The
[OSWorld bridge](adapters/upstream/desktop.py) carries initialization, screenshots,
actions and trajectories across commands. Rewards are published only after the verifier
exits successfully. Credential setup tasks are excluded. The
remaining five adapters write task files directly. The public index includes the
instruction, task settings and metadata. No extra learner view is installed. Reference
files stay in tests/ or solution/. MBPP's original examples are part of its public prompt.

## Splits and training

The default sample keeps the complete partitions in `splits/full_train.txt`,
`splits/full_val.txt` and `splits/full_test.txt`. For example, to evaluate a
baseline on all 500 Google MBPP test IDs from a default bundle, use Hermit's
split override and a distinct run name.

```bash
.local/hermit-env/bin/hermit eval --config build/mbpp/run.yaml --adapter none \
  data.test=splits/full_test.txt trainer.run_name=mbpp-full-baseline
```

This separate run falls outside the sample's frozen plan. For an audited full
comparison, prepare a fresh bundle with `--full` and freeze it before training.
Meta-World already fits the limits and always uses its original split files
unless preparing a smoke check. For grouped research, the complete test file
covers only the held-out groups. To evaluate the entire upstream release,
omit `--research` and use `--full`.

- SWE-bench Multilingual, LiveCodeBench and OSWorld default to evaluation only. Opt in
  with `--research` to partition by repository, contest day or application domain.
  Use at least three groups. Entire days stay together in chronological order, other
  group keys sort by SHA-256. The target proportions are 70/10/20 by group count.
  Report research results separately from original benchmark scores.
- The other inputs carry split protocols described in the linked adapter guides.
  An incomplete export missing training or validation data stays evaluation-only.
  Only its test rows are evaluated.
  ALFWorld uses valid_seen for selection and valid_unseen for testing. DocVQA keeps
  documents together. Meta-World holds out five development families for selection.
- Each output contains `tasks/`, `tasks.jsonl`, `splits/`, `dataset.lock`, `task-info/`,
  `benchmark.yaml`, `run.yaml` and `manifest.json`. [check.py](check.py) verifies the
  task content, index, assignments, run and split hashes and Hermit interfaces. Regenerate
  after moving machines because the executable and job directories use absolute paths.

Real runs require Linux with bubblewrap and usable user namespaces, Docker and credentials.
The CLI agent and OPRO use a ChatGPT login with `gpt-5.6-luna` and medium effort.
Select another Codex model with `--model`. OPRO leaves sampling temperature unset
because the Codex endpoint rejects it. Regenerate older bundles before training.

- By default the task agent uses Hermit's Harbor installer for Codex 0.177.3. The
  installer needs package registry access, a compatible shell and a supported platform.
  To avoid a per-task install, pass `--codex-release /path/to/0.177.3-x86_64-unknown-linux-musl`.
  Use a verified standalone Linux package for the Docker host's architecture. It must
  contain `codex-package.json` and executable `bin/codex`. The generator checks metadata,
  not authenticity. The Docker daemon must see the same absolute path. The whole directory
  is mounted read-only at `/opt/hermit-codex`. Never point this at a home or credentials
  directory. OPRO still uses the host's sandboxed Codex installation. Check its version
  separately with `codex --version`.
- ChartQA and DocVQA default to AnswerAgent with `openai/gpt-4.1` and require
  `OPENAI_API_KEY`. Use `--vision-model` for another AnswerAgent model. To run Codex
  with the image attached, pass `--vision-agent codex` and use a vision-capable model.
  This requires a Docker engine that supports Harbor's egress allowlist and a working
  kernel probe. Prefer the standalone release for these tasks. A failed network
  policy check stops the trial. The example never opens unrestricted image-task egress.

The following commands can consume model quota.
Start small. The example uses concurrency one, one epoch, a 24-hour training budget and
one full training split per step. OPRO selects between the original prompt and a new
candidate on validation data. No learning method is added.

```bash
hermit=.local/hermit-env/bin/hermit
cfg=build/meta/run.yaml
"$hermit" check --config "$cfg" --no-probe
"$hermit" eval --config "$cfg" --adapter none
# Only for bundles with training and validation data
"$hermit" train --config "$cfg"
"$py" check.py build/meta --trained
"$hermit" eval --config "$cfg" --adapter final
```

The optional `--trained` check requires a nonempty proposal distinct from the original
prompt after trimming whitespace and scores for both on every training and validation
task, even when the seed wins. It also verifies the validation winner and tie breaks. OPRO can finalize the seed after a failed
optimizer call or a duplicate reply. Inspect the private run state if the check fails.
Ensure that Harbor's cache (`XDG_CACHE_HOME`) and the learner's CLI work directories
(`HERMIT_HOMES`) have space. Use private directories outside the checkout.

See [validation and sample recipes](VALIDATION.md) for controlled tests and remaining gaps.
