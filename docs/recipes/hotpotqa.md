# HotpotQA with GEPA

Answer HotpotQA distractor questions from supplied Wikipedia passages and train instructions with [GEPA](../methods/gepa.md).
The train, validation and test split has 150 / 300 / 300 questions. The agent receives the source
material with the question and the host judge scores locally.

## Prepare and run

Use Linux with bubblewrap and permitted namespaces, Python 3.12 or later, and pip 25.1 or later.
From the repository root, install the method and prepare the pinned dataset.

```bash
python -m pip install -e . --group gepa
python -m pip install pyarrow
python examples/hotpotqa/utils/benchmark/prepare.py
```

The default GLM configs use `FIREWORKS_API_KEY`. The Luna configs need Codex and a
ChatGPT login (`codex login`). Preparing data and calling the model can use the network.

Run the Luna integration smoke.

```bash
config=examples/hotpotqa/gepa/smoke_luna.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter final
hermit eval --config "$config" --adapter none
```

Use `run_luna.yaml` for the full Luna protocol, or `smoke.yaml` and `run.yaml` for GLM.
The run saves training records and the selected adapter under
`examples/hotpotqa/gepa/runs/<run name>/`. Each `eval/<adapter>/summary.json` records
`mean_score` (exact match) and errors. Per-question metrics are in
`eval/<adapter>/results.jsonl` under `judge.extra`.

The extra fields include token F1 and question type. This setup supplies passages directly, so its scores cannot be compared with the GEPA paper’s retrieval pipeline.

## Validation

The saved Luna smoke completed two training steps and evaluated four questions per arm with zero
infrastructure errors. Both `final` and `none` answered 4/4 exactly. All 53 recorded isolation
probes passed.

See the [HotpotQA example README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/hotpotqa)
for dataset details, configuration differences and the evaluation protocol.
