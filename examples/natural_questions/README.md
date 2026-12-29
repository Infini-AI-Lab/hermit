# Natural Questions

Answer a real search query from the original NQ document, including questions with no answer.
The agent sees the entire tokenized Wikipedia page, with all long-answer candidates marked. It
has one call and no retrieval tools. GEPA trains the instructions in `ADAPTER.md`.

[Original NQ](https://github.com/google-research-datasets/natural-questions) · [Paper](https://aclanthology.org/Q19-1026/) · [Setup, sandbox and results](../../docs/recipes/reading-qa.md)

From the repository root with Python 3.12+, a native sandbox and `FIREWORKS_API_KEY`:

```bash
python -m pip install -e . --group gepa
python -m pip install pyarrow
python examples/natural_questions/utils/benchmark/prepare.py
config=examples/natural_questions/gepa/smoke.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter none
hermit eval --config "$config" --adapter final
python examples/natural_questions/utils/benchmark/report.py \
  examples/natural_questions/gepa/runs/smoke-gepa/eval/final/results.jsonl
```

Preparation reads a [pinned Parquet copy](https://huggingface.co/datasets/google-research-datasets/natural_questions/tree/e8103d566bef4154c2c12b17c6095ec5275840cc/default)
of original NQ (CC BY-SA 3.0). To limit downloads to 1.53 GB, the 150 train and 300 validation
questions in `run.yaml` are drawn from the first 1,071 training examples. All seven validation
shards supply the 7,830 held-out development questions. Smoke uses 4 / 2 / 4.
If you prepared NQ before the judge stored split names and document sizes, rerun `prepare.py`
with the same cache. The judge refuses old reference files.

## Answers and scoring

The [prompt](utils/agent/prompt.md) explains the zero-based original document token offsets and
candidate numbers. For example, `<answer>{"long":7,"short":[[132,134]]}</answer>` selects
candidate 7 and tokens 132 and 133. A short answer can be multiple spans, `"yes"`, `"no"` or
`null`. Use `{"long":null,"short":null}` to abstain on both. The judge reads the final tagged
answer or last line. A malformed reply earns zero for the whole question, including a candidate
number outside the page or a span extending beyond its final token. The exclusive end offset may
equal the token count.

As in the [NQ evaluator](https://github.com/google-research-datasets/natural-questions/blob/master/nq_eval.py),
long and short decisions are independent. Each requires at least two non-null votes on dev. Any
annotated candidate or complete span set for that decision can match. Repeated spans count once
within an annotation or prediction. Two annotators giving identical spans still supply two votes.
Train and validation have one annotator per question, so one vote suffices. Training feedback
includes the reference JSON. The learner receives only the aggregate score for each validation
question. Test verdicts include the per-decision counts needed for F1.

Hermit's per-question reward gives half a point for each correct decision, including correct abstentions.
For corpus metrics, `report.py` computes long and short micro F1 separately. True negatives earn no F1
credit. Invalid outputs count as missing predictions and the report lists their count. These are fixed
predictions with no confidence sweep. The GEPA reward and these F1 scores measure different things.
Keep `summary.json` beside `results.jsonl`. The report requires a successful evaluation with one
record per task per repeat and pools predictions across repeats.
