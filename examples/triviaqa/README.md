# TriviaQA Wikipedia

Answer trivia questions using all associated Wikipedia articles in release order. This is the Wikipedia
reading comprehension track. The built-in agent has one call and no retrieval tools. GEPA trains
the instructions in `ADAPTER.md`.

[Dataset](https://nlp.cs.washington.edu/triviaqa/) · [Paper](https://aclanthology.org/P17-1147/) · [Setup, sandbox and results](../../docs/recipes/reading-qa.md)

From the repository root with Python 3.12+, a native sandbox and `FIREWORKS_API_KEY`:

```bash
python -m pip install -e . --group gepa
python examples/triviaqa/utils/benchmark/prepare.py
config=examples/triviaqa/gepa/smoke.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter none
hermit eval --config "$config" --adapter final
```

Preparation reads `qa/wikipedia-{train,dev}.json` and the linked Wikipedia files in the official
v1.0 RC archive (2.67 GB). Allow several additional GB of temporary space for the article index.
The Web documents are skipped. Use `run.yaml` for 150 training and 300 validation questions from
train and all 7,993 dev questions as test. The smoke split uses 4 / 2 / 4.

The judge scores the last `<answer>...</answer>` or the final line against normalized aliases and
human answers using the [official evaluator's rules](https://github.com/mandarjoshi90/triviaqa/blob/master/evaluation/triviaqa_evaluation.py).
Punctuation separates words. Exact match is the score and token F1 appears in `judge.extra`.
Training feedback names the canonical answer. The agent sees no alias lists or answer metadata.

The official labels can be noisy. For example, the development question `qf_1637` has a malformed
canonical value and unrelated aliases. We retain the original row and score against the released
aliases to preserve the evaluation protocol.
