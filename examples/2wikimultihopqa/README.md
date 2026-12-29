# 2WikiMultiHopQA

Answer multi-hop questions from all ten supplied Wikipedia paragraphs in their original shuffled
order. The agent has one call and no retrieval tools. GEPA trains the instructions in `ADAPTER.md`.

[Dataset](https://github.com/Alab-NII/2wikimultihop) · [Paper](https://aclanthology.org/2020.coling-main.580/) · [Setup, sandbox and results](../../docs/recipes/reading-qa.md)

From the repository root with Python 3.12+, a native sandbox and `FIREWORKS_API_KEY`:

```bash
python -m pip install -e . --group gepa
python -m pip install ijson
python examples/2wikimultihopqa/utils/benchmark/prepare.py
config=examples/2wikimultihopqa/gepa/smoke.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter none
hermit eval --config "$config" --adapter final
```

Preparation streams the authors' April 2021 release (`data_ids_april7.zip`, 259 MB). For `run.yaml`,
150 training and 300 validation questions come from train and the 12,576 dev questions are the test.
The smoke split uses 4 / 2 / 4. Answers, entity IDs and support labels stay out of the public task.
Training feedback includes the answer and supporting sentences.

The judge scores the last `<answer>...</answer>` or the final line. It uses the
[v1.1 answer metrics](https://github.com/Alab-NII/2wikimultihop/blob/main/2wikimultihop_evaluate_v1.1.py)
with aliases and demonyms from `id_aliases.json`. Exact match is the score. Token F1 and question type
are in `judge.extra`. This recipe evaluates only the answer, without support, evidence or joint scores.
