# Math benchmark setup and grading

Start with the benchmark's README for its data, smoke run and scoring protocol.
Each profile evaluates a CLI agent without an adapter.

| Benchmark | Default test | Sessions per run | Time per session | Judge |
|---|---|---:|---:|---|
| [AIME](../aime/README.md) | 2025 or 2026, one year per run | 120 | 60 min | Math-Verify |
| [MATH-500](../math500/README.md) | 500 held-out problems | 2,000 | 30 min | Math-Verify |
| [LiveMathBench](../livemathbench/README.md) | 202505 English | 400 | 60 min | Separate model |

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
and read the answer hook. The judge runs on the host. LiveMathBench requires a
separate judge service, even for smoke runs.

The baseline YAML files are for `hermit eval --adapter none`. Their training entries
are placeholders. To train an adapter, choose a learning method and use the benchmark's
`train.txt` and `val.txt`. Keep the test IDs for final evaluation. Split overrides
resolve relative to the YAML file.

## Files and privacy

| Location within each benchmark | Contents |
|---|---|
| `utils/benchmark/splits/` | Versioned IDs checked before preparation replaces files |
| `utils/benchmark/tasks/` | Generated task instructions and settings |
| `utils/benchmark/.private/answers.jsonl` | Judge references, plus questions for LiveMathBench |
| `baseline/.logs/` | Agent workspaces and logs |
| `baseline/runs/<run>/eval/none/` | `summary.json`, `results.jsonl` and sandbox launch records |

Keep the last four locations out of Git and shared logs. Agent output can repeat
problem text or answers. Reference feedback is restricted to IDs in `train.txt`.
Do not grant the sandbox the benchmark directory.

If a judge reports missing or invalid references, rerun the benchmark's preparation
script. If the Math-Verify self-check fails, reinstall the grading requirements in
the same Python environment that runs Hermit.

## Symbolic grading

AIME and MATH-500 use [grade.py](utils/grade.py) to extract the final message's last
complete box. [math_compare.py](utils/math_compare.py) compares it with the reference
using Math-Verify 0.9.0's LaTeX extractor. Each comparison runs in its own child
process with a 60-second wall limit and a 2 GiB address-space limit on Linux.
A timeout or memory limit scores zero with `judge.extra.compared=false`.
Check for these separately from `summary.errors`. LiveMathBench uses its own
[answer hook and model judge](../livemathbench/README.md#read-the-result).

## Offline tests

After installing dependencies, this suite uses synthetic fixtures. It needs no
dataset, GPU, CLI login or model service.

```bash
python -m pip install -e '.[test]' -r examples/math_grading/requirements.txt
python -m pytest examples/aime examples/math500 examples/livemathbench examples/math_grading tests/core/test_selection.py
```
