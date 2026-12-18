# MATH-500

Evaluate a coding agent on the 500 held-out problems in
[HuggingFaceH4/MATH-500](https://huggingface.co/datasets/HuggingFaceH4/MATH-500).
The baseline uses the dataset's prompt and four attempts per problem.
**One full run starts 2,000 sessions.** The host grades answers with Math-Verify.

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
`tasks=2`, `repeats=1` and `errors=0`. Run the full set only after that check.

```bash
hermit eval --config "$config" --adapter none
```

## Read the result

Open `examples/math500/baseline/runs/<profile>-baseline/eval/none/summary.json`.
Check **500 tasks, 4 repeats and 0 errors**. Report `100 × mean_score` as the
percentage of correct attempts. `solved_once` is the fraction of problems solved
at least once. Set a fresh `trainer.run_name` to keep an earlier result.

The [dataset recipe](https://huggingface.co/datasets/HuggingFaceH4/MATH-500/blob/6e4ed1a2a79af7d8630a6b768ec859cb5af4d3be/eval.yaml)
uses a model grader. Hermit keeps its prompt and repeat count and uses a
[symbolic judge](../math_grading/README.md#symbolic-grading) on the last complete
`\boxed{…}` or `\fbox{…}` of the final message. Missing boxes score zero.
Math-Verify uses six decimal places when rounding floating-point comparisons.
For example, `0.333333` can match `1/3`.
The grader preserves the scale of formatted percentages. A simple assignment such as `x=8` can match a number,
but `8\text{ = 9}` and `8\text{ or 9}` do not match 8. Approximation statements
must match the complete reference text. If both answers specify units, the labels
and powers must agree. Bare words of two or more letters
are compared as text. Use explicit multiplication for products of variables.
Equivalent forms can still score zero, especially tuples written for column vectors
or inequalities written for intervals. Name the grader when comparing results.
