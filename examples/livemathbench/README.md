# LiveMathBench

Evaluate the **100 English questions from the 202505 release**. A CLI agent solves
each question. A separate model judges the extracted answer against the reference.
The default run starts **400 agent sessions** and can make 400 judge calls.
It reports accuracy and supports G-Pass@4 and mG-Pass@4.

## Prepare and verify

Accept the [dataset terms](https://huggingface.co/datasets/opencompass/LiveMathBench)
with your Hugging Face account. From the repository root in a Python 3.12+ virtual
environment, sign in with `hf auth login` or set `HF_TOKEN` through your secret manager.
If you use the CLI, install it separately with `python -m pip install huggingface_hub`.

```bash
python -m pip install -e .
python examples/livemathbench/utils/benchmark/prepare.py
python examples/math_grading/check.py livemathbench
```

The [preparation script](utils/benchmark/prepare.py) downloads a pinned revision.
The check loads both configs, tasks, hooks and references offline. Neither command
starts a model. Expect **162 tasks** matching the [split files](utils/benchmark/splits/).

| Split | English source | Questions |
|---|---|---:|
| `test` | 202505, `all_en` | 100 |
| `train`, `val` | 202412, AMC, CCEE, CNMO and WLPMC | 40, 20 |
| `smoke` | Same 202412 pool | 2 |

The pinned test set has **100 IDs and 99 distinct English question texts**. Two IDs
share a question and have different reference strings. Both count toward the official
100 rows. The judge looks up each ID separately. Do not deduplicate by text when
aggregating scores.

Preparation removes question text shared with the test set before sampling with seed 42.
Only training IDs can receive reference feedback. The judge checks each ID's split
against the private file before the first session. If you prepared data with an older
version, rerun `prepare.py` and the offline check above. If a split file changed,
restore the pinned IDs first. Keep all generated data and logs private.

## Start the judge first

The acting CLI receives the question. **The judge endpoint receives the question,
reference and extracted response.** Use a backend permitted by the dataset terms.
The default is Qwen2.5-72B-Instruct served locally on port 8000. On a GPU host with
vLLM installed in a separate environment, start the service in another terminal.

```bash
vllm serve Qwen/Qwen2.5-72B-Instruct --host 127.0.0.1 --port 8000
```

In the Hermit terminal, check the served name before spending agent quota.

```bash
export LIVEMATHBENCH_JUDGE=vllm/Qwen/Qwen2.5-72B-Instruct
curl -fsS http://127.0.0.1:8000/v1/models | python -c \
  'import json, sys; print([m["id"] for m in json.load(sys.stdin)["data"]])'
```

Stop if the list omits `Qwen/Qwen2.5-72B-Instruct`. A model listing only verifies
discovery. Use the smoke run below to verify completions. An unavailable judge can
leave every attempt with a judgement error while the agent keeps running.
For a different [model backend](../../docs/guides/model-backends.md), set
`LIVEMATHBENCH_JUDGE` to its `<backend>/<model>` and report the exact model used.

## Run

Use Linux with bubblewrap and a signed-in [Codex](baseline/codex.yaml) or
[Claude Code](baseline/claude.yaml) CLI. See [setup and isolation](../math_grading/README.md#running-a-baseline).
Each session has a one-hour limit. The following commands consume model quota.

```bash
profile=codex  # or claude
config=examples/livemathbench/baseline/$profile.yaml
hermit eval --config "$config" --adapter none \
  data.train=../utils/benchmark/splits/train.txt data.test=../utils/benchmark/splits/smoke.txt \
  eval.repeats=1 trainer.run_name="$profile-smoke"
```

Under `examples/livemathbench/baseline/runs/<profile>-smoke/eval/none/`, check
`summary.json` for 2 tasks, 1 repeat and 0 errors. In `results.jsonl` both rows
should have `status=ok` and a recognized `judge.extra.judge_verdict`. A malformed
verdict also scores zero, so the error count alone cannot establish judge quality.
Keep a separate run name for each evaluation. Reusing a name overwrites the files.

```bash
hermit eval --config "$config" --adapter none
run=examples/livemathbench/baseline/runs/$profile-baseline/eval/none
python examples/livemathbench/utils/gpassk.py "$run" --k 4
```

## Read the result

- Check **100 tasks, 4 repeats, 0 errors**. The [metric script](utils/gpassk.py)
  counts execution errors in `failed_attempts` and completed calls without a valid
  yes/no label in `invalid_verdicts`. Both score zero. Require both counts to be
  zero before reporting accuracy. Duplicate or incomplete rounds are rejected.
- `mean_score` is the fraction correct across all attempts. `G-Pass@4_0` is the
  fraction solved at least once. `G-Pass@4_0.75` requires at least three correct
  attempts out of four. `mG-Pass@4` averages the three-of-four and four-of-four rates.
  All values are fractions. Multiply by 100 for percentages.
- To reproduce the [paper's sampling budget](https://arxiv.org/abs/2412.13147),
  use `eval.repeats=48` and a new `trainer.run_name` for **4,800 sessions**, then
  pass that run's eval directory and `--k 16` to the script. Four repeats cannot support k=16.

The [answer hook](utils/agent/answer.py) follows OpenCompass's
[`math_postprocess_v2`](https://github.com/open-compass/opencompass/blob/4f3812d4a1fb7ab80ab1f91e04494881400a165b/opencompass/datasets/math.py).
It tries the last box, then a sentence containing “final answer” or “answer is”, then
the first sentence. Keep decimals inside `\boxed{…}`. OpenCompass splits unboxed
text at periods, so `The answer is 0.5.` yields `0`.
The [host judge](utils/benchmark/judge.py) uses the English
[OpenCompass prompt](https://github.com/open-compass/opencompass/blob/4f3812d4a1fb7ab80ab1f91e04494881400a165b/opencompass/datasets/livemathbench/prompts.py)
at temperature 0 with up to 8,192 output tokens, even for an empty extraction.
Only a final judge label of `\boxed{yes}` scores 1. The record includes
`judge.extra.judge_tokens` for the judge call.
