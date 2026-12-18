# Math benchmark setup and grading

Start with [AIME](../aime/README.md). Each baseline runs four attempts per problem.

| Benchmark | Test problems | Sessions | Judge | Metrics |
|---|---:|---:|---|---|
| AIME | 30 per year | 120 per year | Integer match | Accuracy |
| MATH-500 | 500 | 2,000 | Math-Verify | Accuracy |
| LiveMathBench | 100 | 400 | Separate model service | Accuracy, G-Pass@4, mG-Pass@4 |

Accuracy averages all attempts. Find each setup and smoke run in the
[examples index](../README.md#recipes).

## Running a baseline

Use Python 3.12+ and run commands from the repository root. Downloads and
`python examples/math_grading/check.py <benchmark>` work without an agent login.
The check reads prepared data locally and loads both profiles. It makes no model
requests and cannot confirm endpoint availability.

For `hermit eval`, use Linux with [bubblewrap and user namespaces](../../docs/guides/sandbox.md).
Choose one CLI and confirm that your subscription includes the configured model.

| Profile | Model | Sign-in |
|---|---|---|
| `codex` | GPT-5.6-Luna | Run `codex login` and use ChatGPT |
| `claude` | Claude Haiku 5.5 | Run `claude setup-token` and make `CLAUDE_CODE_OAUTH_TOKEN` available to Hermit |

Both profiles use medium effort, web search off and eight concurrent sessions.
Set `agent.concurrency=1` for a serial run. A fresh task sandbox can reach its model
and read the answer hook. The judge runs on the host. For benchmarks that use a
model judge, start its service before the smoke run.

The baseline YAML files are for `hermit eval --adapter none`. Their training entries
are placeholders. To train an adapter, choose a learning method and use the benchmark's
`train.txt` and `val.txt`. Keep the test IDs for final evaluation. Split overrides
resolve relative to the YAML file.

## Files and privacy

| Location within each benchmark | Contents |
|---|---|
| `utils/benchmark/splits/` | Versioned IDs checked before preparation replaces files |
| `utils/benchmark/tasks/` | Generated task instructions and settings |
| `utils/benchmark/.private/answers.jsonl` | Judge references and any question text needed for grading |
| `baseline/.logs/` | Agent workspaces and logs |
| `baseline/runs/<run>/eval/none/` | `summary.json`, `results.jsonl` and sandbox launch records |

Keep the last four locations out of Git and shared logs. Agent output can repeat
problem text or answers. Reference feedback is restricted to IDs in `train.txt`.
Preparation records each ID's split in the private reference file. The judge and
the offline check reject missing or changed assignments. If you prepared data
with an earlier version, rerun the benchmark's preparation script once.
Do not grant the sandbox the benchmark directory.

If a judge reports missing or invalid references, rerun the benchmark's preparation
script. If the Math-Verify self-check fails, reinstall the grading requirements in
the same Python environment that runs Hermit.

## Symbolic grading

[grade.py](utils/grade.py) reads the final message's last complete box. AIME
compares integers directly and ignores leading zeros.

For symbolic answers, [math_compare.py](utils/math_compare.py) uses Math-Verify
0.9.0's LaTeX extractor. Each comparison runs in a child process with a 60-second
wall limit and a 2 GiB address-space limit on Linux. A failed parse, timeout or memory
limit scores zero with `judge.extra.compared=false`. Count these separately
from `summary.errors`.

A standalone decimal or simple LaTeX fraction can match the same value with a common measurement label such as `\text{ cm}`.
When both answers specify units, the labels and integer powers must match,
even for zero. Braces and spacing around powers are optional. The grader
compares approximations and unrecognized labels as complete strings. Only a bare number or simple numeric fraction may omit an explicit unit. The grader does not convert units.
For a reference of 8, `8\text{ or 9}`, `8\text{ million}`
and `8\approx 1000` score zero. A different spelling of an equivalent label
or approximation can also score zero.

## Offline tests

After installing dependencies, this suite uses synthetic fixtures. It needs no
dataset, GPU, CLI login or model service.

```bash
python -m pip install -e '.[test]' -r examples/math_grading/requirements.txt
python -m pytest examples/aime examples/*math* tests/core/test_selection.py
```
