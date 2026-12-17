# MuSiQue with GEPA

Answer MuSiQue-Ans questions from supplied Wikipedia passages and train instructions with [GEPA](../methods/gepa.md).
The train, validation and test split has 150 / 300 / 2,417 questions. The agent receives the source
material with the question and the host judge scores locally.

## Prepare and run

Use Linux with bubblewrap and permitted namespaces, Python 3.12 or later, and pip 25.1 or later.
From the repository root, install the method and prepare the pinned dataset.

```bash
python -m pip install -e . --group gepa
python examples/musique/utils/benchmark/prepare.py
```

The default GLM configs use `FIREWORKS_API_KEY`. The Luna configs need Codex and a
ChatGPT login (`codex login`). Preparing data and calling the model can use the network.

Run the Luna integration smoke.

```bash
config=examples/musique/gepa/smoke_luna.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter final
hermit eval --config "$config" --adapter none
```

Use `run_luna.yaml` for the full Luna protocol, or `smoke.yaml` and `run.yaml` for GLM.
The run saves training records and the selected adapter under
`examples/musique/gepa/runs/<run name>/`. Each `eval/<adapter>/summary.json` records
`mean_score` (exact match) and errors. Per-question metrics are in
`eval/<adapter>/results.jsonl` under `judge.extra`.

Exact match allows aliases. The extra fields include token F1 and hop count. This setup uses the full official development set as held-out test and keeps shared single-hop questions out of train and validation overlap.

## Validation

The saved Luna smoke completed two training steps and evaluated four questions per arm with zero
infrastructure errors. Exact match was 1/4 for `final` and 3/4 for `none`. All 41 recorded
isolation probes passed.

See the [MuSiQue example README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/musique)
for dataset details, configuration differences and the evaluation protocol.
