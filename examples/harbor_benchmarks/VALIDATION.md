# Controlled smoke tests

These are integration checks with known inputs. They do not measure model quality.
Only use trusted data. No credentials, uploads or model calls are required for these checks.

## Reproduce

Run `OSWORLD_CHECK=1 ./setup.sh` from `examples/harbor_benchmarks/`.
The [generator](bench.py) accepts the public sources linked in the [input table](README.md#choose-a-benchmark).
For the exact smoke recipe, stage the following inputs under this example's ignored `.local/`.
No datasets are included in Git.

| Path under .local | Input |
|---|---|
| data/swe-smoke.jsonl | Extract the three Parquet records for axios__axios-4731, gin-gonic__gin-1805 and jqlang__jq-2235, one JSON object per line |
| data/lcb-smoke.jsonl | Keep the complete v6 JSONL lines for question IDs abc387_a, abc356_a and abc374_c |
| data/os | Copy the examples tree and filter test_all.json to the three application/ID pairs below |
| mbpp/google.jsonl | Original Google MBPP release |
| sim/json_2.1.1 | From the ALFWorld archive, keep the game.tw-pddl files with their relative paths for the three directories below |
| sim/metaworld.json | A list of [manifest records](adapters/metaworld/README.md) with reach-v3 for train, push-v3 for val and door-lock-v3 for test, each with seeds [1, 2] |
| vision/chartqa and vision/docvqa_png | [Image and annotation selection](adapters/document_qa/SAMPLES.md) |

The three OSWorld smoke tasks need only the following filtered index and
matching JSON files. For the complete set, follow the
[OSWorld checkout instructions](adapters/upstream/README.md).

```json
{
  "libreoffice_calc": ["357ef137-7eeb-4c80-a3bb-0951f26a8aff"],
  "libreoffice_impress": ["5d901039-a89c-4bfb-967b-bf66f4df075e"],
  "libreoffice_writer": ["0810415c-bde4-4443-9047-d5f70165a697"]
}
```

ALFWorld uses the first released games under the following relative directories.

```text
train/look_at_obj_in_light-AlarmClock-None-DeskLamp-301
valid_seen/look_at_obj_in_light-AlarmClock-None-DeskLamp-323
valid_unseen/look_at_obj_in_light-AlarmClock-None-DeskLamp-308
```

From this example's directory run

```bash
export LITELLM_LOCAL_MODEL_COST_MAP=True
./prepare_smoke.sh build/smoke
./test_smoke.sh build/smoke
py=.local/hermit-env/bin/python
"$py" checks/cli_smoke.py build/smoke/livecodebench
"$py" checks/osworld_vm.py build/smoke/osworld --plan
```

The [test script](test_smoke.sh) checks the frozen inputs, uses simulated HTTP and guest files for
OSWorld, runs positive and negative Docker controls on the seven other benchmarks, then runs
[one controlled OPRO step](checks/opro_smoke.py). The separate [CLI check](checks/cli_smoke.py)
executes Hermit's eval command with a fixed agent and `--adapter none`. Strict isolation is the default.
For this trusted, model-free CLI check alone, `--best-effort` permits running the host control
without bubblewrap. It changes only a temporary configuration. The submitted program still runs in Docker.

To exercise two real OSWorld guests on a [suitable host](README.md#choose-a-benchmark), create
the external volume with `docker volume create harbor-osworld-cache` and omit `--plan` above.

From the Hermit root in the test environment run

```bash
python -m pytest examples/harbor_benchmarks/utils/tests -q --durations=5
```

The ten sample-dependent checks read build/smoke or the directory named by
`HARBOR_BENCHMARK_SMOKE`. One partial-export test requires the local Harbor runtime.
Two native simulator controls require `SIM_INTEGRATION`
and optional dependencies described in the [ALFWorld](adapters/alfworld/README.md)
and [Meta-World](adapters/metaworld/README.md) guides.

## Observations on macOS arm64 with Docker Desktop

Hermit and Harbor loaded all 24 generated tasks, one per split for each benchmark.
The controlled Docker checks used a fresh trial for each submission. Hermit's environment
judge received 1 for the positive control and 0 for the negative control on all seven rows.

| Benchmark | Task | Inputs |
|---|---|---|
| SWE-bench Multilingual | gin-gonic__gin-1805 | reference patch, unchanged repository |
| MBPP | mbpp-11 | reference function, empty implementation |
| LiveCodeBench | abc387_a | correct expression, incorrect constant. The release includes 4 public and 40 private cases |
| ALFWorld | alfworld-74d29ce868d6305f | walkthrough, no actions. The control checks the player identity and file permissions |
| Meta-World | metaworld-reach-v3 | reaching and stationary policies over two seeds |
| ChartQA | chartqa-test-human-000000 | reference and incorrect replies from a deterministic Direct.run replacement |
| DocVQA | docvqa-49153 | same controls with ANLS. Both vision checks verify the actual question and image bytes |

The LiveCodeBench `hermit eval` control ran with `--best-effort` initially and
again with the default isolation settings on macOS. Both summaries recorded
one task, one repeat, mean score 1.0, zero errors and zero cost.
The five MBPP Docker trials for OPRO deliberately supplied opposite outcomes for the two
prompts. The validation scores were 0 and 1, the selected index was 1 and the holdout
score was 1. Only the selection and trial plumbing are tested.

The three OSWorld examples passed session setup, screenshot, action, terminal state and
trajectory checks with simulated HTTP replies. The upstream Calc evaluator returned 1 and 0
on two in-memory workbooks. The VM action plan compiled. No KVM device was available for
a real desktop trial. On this host, strict Linux sandbox execution, model-driven runs and full benchmark
parity remain unverified.

Additional conversion and indexing checks covered 300 SWE tasks, 964 MBPP tasks,
3,827 eligible ALFWorld games, 50 Meta-World families and 360 OSWorld tasks from the
pinned 368-entry index after excluding eight credential-dependent setups.
No full-suite model evaluation was run.

### Release compatibility checks

The OSWorld full evaluation plan contains all 360 eligible tasks. Of these,
314 use the original verifier entry point. For the other 46, each generated
[entry point](adapters/upstream/osworld_verified.py) loaded the supplemental
functions from its own task directory in a fresh Python process. The Calc age
task scored a correct workbook and the unmodified input at 1 and 0 respectively.
These checks do not exercise a live guest or external sites.

The [ChartQA overlap check](adapters/chartqa/README.md) used the original PNGs
for all 66 affected questions. All converted in their original splits. The
converter still rejects unknown cross-split reuse. Regenerating the 24 smoke
tasks after these fixes preserved every task index and split file. The task
files that changed were the shared image QA verifier and the OSWorld bridge.

## Regression procedure for the eight adapters

From identical inputs, generate the same bundles into fresh directories before and after
a change. Run `check.py` on each. Compare the bytes of `tasks.jsonl` and all three
`splits/*.txt` files, then compare the `tasks` dictionaries in `dataset.lock`. Inspect
individual files for every mismatched digest. Generation times and absolute job paths
are machine-specific. Compare the generated agent and evolver settings separately.

This check covered all 24 smoke tasks and the 5,501 larger tasks listed above. The
larger SWE and OSWorld runs used the evaluation-only default. All index and split
files matched. The only task content difference in these inputs was the ALFWorld
Dockerfile setting mode 0644 on `episode.py` for all 3,827 games and the three sample
games. The service must be able to read its code even when generation uses umask
077. The private game remains mode 0400. The optional OSWorld network override
generates a different lock and was checked separately.

The [runtime tests](utils/tests/test_harbor_runtime.py) load the generated configs in Hermit,
check the real installer requests, and check OPRO's merged parameters against the
Codex request contract. The [DocVQA regression](utils/tests/test_document_qa.py)
uses different pages of the same document in both source splits. The initial 13
regressions failed against the earlier adapter revision. With the changes and
fresh samples, 55 example checks passed, including four controls for empty and
duplicate proposals that failed before the additional check. The two optional native
checks ran separately. Regenerate older bundles to pick up the runtime and split fixes.

### OfficeQA comparison

For both the base and candidate checkouts, run these commands from the respective
repository roots with the same full CSV, parsed corpus, SkillOpt split and default
image. Use a different empty output path for each checkout.

```bash
python examples/officeqa/utils/benchmark/prepare.py --csv "$CSV" --docs "$DOCS" --split-dir "$SPLIT"
python examples/officeqa/utils/harbor/build_tasks.py --out "$OUT"
```

Compare the two generated trees from a Hermit environment.

```bash
python - "$BASE_OUT" "$CANDIDATE_OUT" <<'PY'
import sys
from pathlib import Path
from hermit.harbor import dataset

def files(root):
    return {p.relative_to(root): (p.read_bytes(), p.stat().st_mode)
            for p in root.rglob("*") if p.is_file()}

a, b = map(Path, sys.argv[1:])
assert len(list(a.glob("*/task.toml"))) == len(list(b.glob("*/task.toml"))) == 246
assert files(a) == files(b)
assert dataset.lock_of(a)["tasks"] == dataset.lock_of(b)["tasks"]
PY
```

All 246 directories (50 train, 24 validation, 172 test) had identical task digests.
All 1,478 files, including the index and mount description, matched in content and
mode. Both preparations reported the same eight source drift warnings. No OfficeQA
image, build recipe or committed lock changed in this example.

### Linux controls

The strict `checks/cli_smoke.py` run on LiveCodeBench returned 1 for one test
task with zero errors and zero cost. The first cold build timed out. A fresh
trial succeeded after the image build warmed up. ALFWorld's held-out walkthrough
and empty trajectory returned 1 and 0 under umask 077. The repository's offline
first-training example also completed check, train and final evaluation.

For an optional live check with a ChatGPT login, use the commands in the
[run guide](README.md) with a fresh three-task MBPP bundle, the standalone
release and one worker. These commands consume model quota. The baseline
on mbpp-11 scored 1 with zero errors. An initial learner sandbox probe passed,
but a full cache filesystem prevented optimizer replies. OPRO kept the original
candidate. The `--trained` check rejected that run. Never infer that a prompt
comparison ran from an evaluation score or the presence of a final adapter.

For the two vision bundles, pass `--vision-agent codex` and the same release
option. The first Docker allowlist probes failed. Retrying under the same network
policy completed one task per benchmark, with zero errors in each evaluation
summary. ChartQA scored 1 and DocVQA scored 0.75. These single observations test
image delivery and scoring only. They cannot establish benchmark performance.

### Evidence for sandbox and evaluation checks

For a model-free strict Linux control, run the LiveCodeBench CLI command above
without `--best-effort`. It checks the completed trial, verifier reward and
`eval/none/summary.json` after invoking Hermit. The [ALFWorld control](checks/rollout.py)
also checks the identity of the player, workspace access, and protection of the game
and action log inside the task environment.

For the optional live smoke checks, set `RELEASE` to the clean standalone package
described in the [run guide](README.md). Run from the example directory with the
sample inputs listed above and fresh output paths. The following consumes model quota.

```bash
py=.local/hermit-env/bin/python
hermit=.local/hermit-env/bin/hermit
"$py" bench.py mbpp --source .local/mbpp/google.jsonl --limit 3 \
  --codex-release "$RELEASE" --out build/live/mbpp
"$py" bench.py chartqa --source .local/vision/chartqa --limit 3 \
  --vision-agent codex --codex-release "$RELEASE" --out build/live/chartqa
"$py" bench.py docvqa --source .local/vision/docvqa_png --limit 3 \
  --vision-agent codex --codex-release "$RELEASE" --out build/live/docvqa
for name in mbpp chartqa docvqa; do
  cfg="build/live/$name/run.yaml"
  "$hermit" check --config "$cfg" --no-probe
  "$hermit" eval --config "$cfg" --adapter none
done
```

During a separate MBPP training check with a writable private cache, the launch
records in the run's `sandbox/` directory reported `probe.passed: true` for
`learner-1.json`, `learner-2.json` and `llm-1.json`. These checks establish isolation.
The training check was stopped before the complete comparison. The raw launch
records, prompts and task results stay local.

## Study checks

[The study guide](STUDY.md) describes the optional pre-run plan and post-run
audit. On macOS the freeze check accepted the five larger bundles listed above,
including the repository and application research splits, and rejected a capped
three-task MBPP bundle. A fresh primary SWE-bench Multilingual bundle retained all
300 issues for evaluation. A command-line report on that bundle used **synthetic**
alternating rewards to check aggregation, with no model invocation. This checks
the report reader only. No new benchmark performance result follows from it.

The example tests cover shuffled pairs, invalid or missing rewards, a wrong
adapter commit, failed finalization, instructions that differ from the selected
candidate, split and plan drift, and validation selection. Run them with
`python -m pytest examples/harbor_benchmarks/utils/tests -q` from the repository
root. The optional full-manifest Meta-World test requires the example Harbor
installation and reads all 50 task directories without launching containers.

## Fixed research samples

On macOS, the default generator and `check.py --freeze` accepted Google MBPP
and ALFWorld at 50/24/100. With `--research`, OSWorld yielded 50/24/100 and
SWE-bench Multilingual yielded 50/24/68. The repository split had only 68
eligible test issues. Google MBPP with `--full` retained 374/90/500. The
configuration loader also read the 500 test IDs via the documented baseline
override. These checks cover generation, selection and plan creation. They
do not measure model quality. The strict `hermit check` sandbox and agent
probe require bubblewrap, unavailable on this macOS host.
