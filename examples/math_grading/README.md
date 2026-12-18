# Math benchmarks

Start with [AIME](../aime/). The [examples index](../README.md#recipes) lists
the available benchmarks. Each README covers preparation, a two-task smoke
run and the full evaluation. Default accuracy averages four attempts per problem.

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
Set `agent.concurrency=1` for a serial run. Each task runs in a fresh sandbox.
Judges run on the host. Only mount an answer hook when the benchmark needs one.

The baseline YAML files are for `hermit eval --adapter none`. Their training entries
are placeholders. To train an adapter, choose a learning method and use the benchmark's
`train.txt` and `val.txt`. Keep the test IDs for final evaluation. Split overrides
resolve relative to the YAML file.

## Model judge setup

AIME runs without a judge service. For model-graded benchmarks, the service
receives the task, reference and response to grade. Use a trusted endpoint.
The default is Qwen2.5-72B-Instruct on local vLLM.

Start vLLM in a separate GPU environment.

```bash
vllm serve Qwen/Qwen2.5-72B-Instruct --host 127.0.0.1 --port 8000
```

Check the served name in the Hermit terminal, then run the benchmark’s smoke test.

```bash
curl -fsS http://127.0.0.1:8000/v1/models | python -c \
  'import json, sys; print([m["id"] for m in json.load(sys.stdin)["data"]])'
```

For another [backend](../../docs/guides/model-backends.md), set the benchmark’s
judge variable to `<backend>/<model>`. Report the model with the score.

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

## Offline tests

After installing dependencies, this suite uses synthetic fixtures. It needs no
dataset, GPU, CLI login or model service.

```bash
python -m pip install -e '.[test]' -r examples/math_grading/requirements.txt
python -m pytest examples/aime examples/*math* tests/core/test_selection.py
```
