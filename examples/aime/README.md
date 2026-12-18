# AIME 2025 and 2026

Evaluate Codex or Claude Code on one AIME year at a time. Each run covers both papers,
with **30 problems × 4 independent attempts = 120 sessions**. Report the mean accuracy
for each year separately. The default is 2025. Integer grading runs locally.

## Prepare and verify

Run from the repository root in a Python 3.12+ virtual environment. Preparation downloads
the pinned [MathArena datasets](utils/benchmark/prepare.py). The final
command checks the local files and both configs offline. Neither step calls a model.

```bash
python -m pip install -e . -r examples/math_grading/requirements.txt
python examples/aime/utils/benchmark/prepare.py
python examples/math_grading/check.py aime
```

Expect **92 tasks**. Preparation checks the selection against the [split files](utils/benchmark/splits/)
before replacing generated files.

| Split | Source | Problems | Use |
|---|---|---:|---|
| `smoke` | 2023 I | 2 | Verify the pipeline |
| `train`, `val` | 2024 I and II | 20, 10 | Learn and select an adapter, seed 42 |
| `test_2025` | 2025 I and II | 30 | Default evaluation |
| `test_2026` | 2026 I and II | 30 | Separate evaluation |

## Run

Use Linux with bubblewrap and a signed-in [Codex](baseline/codex.yaml) or
[Claude Code](baseline/claude.yaml) CLI. See [setup and isolation](../math_grading/README.md#running-a-baseline).
The following commands consume model quota. Choose one profile and start with two sessions.

```bash
profile=codex  # or claude
config=examples/aime/baseline/$profile.yaml
hermit eval --config "$config" --adapter none \
  data.train=../utils/benchmark/splits/train.txt data.test=../utils/benchmark/splits/smoke.txt \
  eval.repeats=1 trainer.run_name="$profile-smoke"
```

Check `examples/aime/baseline/runs/<profile>-smoke/eval/none/summary.json` for
`tasks=2`, `repeats=1` and `errors=0`. Then run either year or both.

```bash
hermit eval --config "$config" --adapter none
hermit eval --config "$config" --adapter none \
  data.test=../utils/benchmark/splits/test_2026.txt trainer.run_name="$profile-baseline-2026"
```

## Read the result

Look under `examples/aime/baseline/runs/<run>/eval/none/`. The run names are
`<profile>-baseline` for 2025 and `<profile>-baseline-2026` for 2026. Reusing a name
overwrites the results. Check **30 tasks, 4 repeats and 0 errors** in `summary.json`.
Multiply `mean_score` by 100 for accuracy in percent. `solved_once` counts a problem
as solved if any attempt succeeded.

Each session gets MathArena's instruction, a blank line and the problem, with a one-hour
limit. The [judge](utils/benchmark/judge.py) reads the last complete `\boxed{…}` or
`\fbox{…}` in the final message. It accepts decimal digits for an integer from 0 to 999
and ignores leading zeros. A missing box, expression or percentage scores zero. The
[MathArena runner](https://github.com/eth-sri/matharena/blob/d98156f/src/matharena/runner.py)
can ask once more for a missing box, and its [non-strict parser](https://github.com/eth-sri/matharena/blob/d98156f/src/matharena/parser.py#L366-L395)
can fall back to the last integer. Hermit does neither. Report the year and
attempts per problem alongside accuracy. With only 30 problems, a few outcomes
can move the average noticeably.

Keep generated tasks, private references, logs and per-attempt results local.
Only feedback for IDs in `train.txt` can include a reference.
