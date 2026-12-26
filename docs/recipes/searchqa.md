# SearchQA with SkillOpt

Answer Jeopardy! clues from supplied search snippets and train a skill with [SkillOpt](../methods/skillopt.md).
The train, validation and test split has 400 / 200 / 1,400 questions. The agent receives the source
material with the question and the host judge scores locally.

## Prepare and run

Use Linux with bubblewrap and permitted namespaces, Python 3.12 or later, and pip 25.1 or later.
From the repository root, install the method and prepare the pinned dataset.

```bash
python -m pip install -e . --group skillopt
python -m pip install pyarrow
python examples/searchqa/utils/benchmark/prepare.py
```

The default GLM configs use `FIREWORKS_API_KEY`. The Luna configs need Codex and a
ChatGPT login (`codex login`). Preparing data and calling the model can use the network.

Run the Luna integration smoke.

```bash
config=examples/searchqa/skillopt/smoke_luna.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter final
hermit eval --config "$config" --adapter none
```

Use `run_luna.yaml` for the full Luna protocol, or `smoke.yaml` and `run.yaml` for GLM.
The run saves training records and the selected adapter under
`examples/searchqa/skillopt/runs/<run name>/`. Each `eval/<adapter>/summary.json` records
`mean_score` (exact match) and errors. Per-question metrics are in
`eval/<adapter>/results.jsonl` under `judge.extra`.

The extra fields include token F1 and SkillOpt’s substring match (`sub_em`). See the example README for its empty-answer behavior.

## Validation

The saved Luna smoke completed four training steps and evaluated four questions per arm with zero
infrastructure errors. Both `final` and `none` answered 2/4 exactly. All 84 recorded isolation
probes passed.

See the [SearchQA example README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/searchqa)
for dataset details, configuration differences and the evaluation protocol.
