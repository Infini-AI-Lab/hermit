# MATH-500

Evaluate a coding agent on the 500 held-out problems in
[HuggingFaceH4/MATH-500](https://huggingface.co/datasets/HuggingFaceH4/MATH-500).
The baseline uses the dataset's prompt and four attempts per problem.
**One full run starts 2,000 agent sessions and makes up to 2,000 judge calls.**

## Prepare and verify

From the repository root in a Python 3.12+ virtual environment, download the pinned
datasets and check both profiles. The check runs offline. Neither step calls a model.

```bash
python -m pip install -e . -r examples/math_grading/requirements.txt
python examples/math500/utils/benchmark/prepare.py
python examples/math_grading/check.py math500
```

Expect **652 tasks**. The [preparation script](utils/benchmark/prepare.py) checks the
selection against the [split files](utils/benchmark/splits/) and rejects an exact
problem-text match between the training pool and MATH-500.

| Split | Source | Problems | Reference |
|---|---|---:|---|
| `test` | MATH-500 | 500 | Dataset answer |
| `train`, `val` | [MATH training split](https://huggingface.co/datasets/EleutherAI/hendrycks_math) | 100, 50 | Last complete box in the solution |
| `smoke` | Same training pool | 2 | Same extraction |

Training, validation and smoke IDs come from one shuffle with seed 42. Each public task
retains its subject, level and source. Only feedback for IDs in `train.txt` can
include a reference. Keep generated tasks, private references and run artifacts local.

## Grading

The [dataset recipe](https://huggingface.co/datasets/HuggingFaceH4/MATH-500/blob/6e4ed1a2a79af7d8630a6b768ec859cb5af4d3be/eval.yaml)
uses Inspect’s `model_graded_fact`. Hermit adapts that approach with its own
[prompt and grade parser](utils/benchmark/judge.py). The judge receives the task,
**private reference and full final message**. Use a trusted service.

By default, each judgement uses a fresh session on the solver's subscription.
No extra API key or GPU is needed. To use a [different judge](../math_grading/README.md#model-judge-setup),
set `MATH500_JUDGE=<backend>/<model>`, for example
`export MATH500_JUDGE=vllm/Qwen/Qwen2.5-72B-Instruct`. Unset it to restore the default.

## Run

Use Linux with bubblewrap and a signed-in [Codex](baseline/codex.yaml) or
[Claude Code](baseline/claude.yaml) CLI. See [setup and isolation](../math_grading/README.md#running-a-baseline).
These commands consume model quota. A session can run for up to 30 minutes.

```bash
profile=codex  # or claude
config=examples/math500/baseline/$profile.yaml
hermit eval --config "$config" --adapter none \
  data.train=../utils/benchmark/splits/train.txt data.test=../utils/benchmark/splits/smoke.txt \
  eval.repeats=1 trainer.run_name="$profile-smoke"
```

Check `examples/math500/baseline/runs/<profile>-smoke/eval/none/summary.json` for
`tasks=2`, `repeats=1` and `errors=0`. Check that both rows in `results.jsonl`
have a `judge.extra.judge_verdict` of `C` or `I` before the full run.

```bash
hermit eval --config "$config" --adapter none
```

## Read the result

Open `examples/math500/baseline/runs/<profile>-baseline/eval/none/summary.json`.
Check **500 tasks, 4 repeats and 0 errors**. Report `100 × mean_score` as the
percentage of correct attempts. `solved_once` is the fraction of problems solved
at least once. Set a fresh `trainer.run_name` to keep an earlier result.

Report `judge.extra.judge_protocol` and `judge.extra.judge_model` with the score.
The judge accepts mathematically equivalent unsimplified or unboxed answers.
A final `GRADE: C` earns 1 and `GRADE: I` earns 0. Empty replies score 0
without a call. A failed or truncated call or a malformed grade produces `judge_error` and
counts as zero. Resolve errors before reporting. Compare runs with the same judge.
