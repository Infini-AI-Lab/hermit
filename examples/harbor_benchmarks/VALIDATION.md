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

OSWorld uses the following filtered index.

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

The LiveCodeBench `hermit eval` control used `--best-effort` on this host.
Its summary recorded one task, one repeat, mean score 1.0, zero errors and zero cost.
The five MBPP Docker trials for OPRO deliberately supplied opposite outcomes for the two
prompts. The validation scores were 0 and 1, the selected index was 1 and the holdout
score was 1. Only the selection and trial plumbing are tested.

The three OSWorld examples passed session setup, screenshot, action, terminal state and
trajectory checks with simulated HTTP replies. The upstream Calc evaluator returned 1 and 0
on two in-memory workbooks. The VM action plan compiled. No KVM device was available for
a real desktop trial. Strict Linux sandbox execution, model-driven runs and full benchmark
parity remain unverified.

Additional conversion and indexing checks covered 300 SWE tasks, 964 MBPP tasks,
3,827 eligible ALFWorld games, 50 Meta-World families and 360 OSWorld tasks from the
pinned 368-entry index after excluding eight credential-dependent setups.
No full-suite model evaluation was run.
