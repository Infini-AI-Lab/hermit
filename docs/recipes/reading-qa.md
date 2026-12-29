# Reading supplied evidence with GEPA

Train the agent's instructions with [GEPA](../methods/gepa.md). The built-in React agent answers in
one call using the entire context supplied for each question. It has no tools, retriever or web search.

| Example directory | Supplied context | Held-out questions | Hermit score |
|---|---|---:|---|
| [2wikimultihopqa](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/2wikimultihopqa) | Shuffled Wikipedia paragraphs with distractors | 12,576 | Answer exact match |
| [triviaqa](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/triviaqa) | Wikipedia reading comprehension articles | 7,993 | Answer exact match |
| [natural_questions](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/natural_questions) | Original full tokenized Wikipedia page and candidate boundaries | 7,830 | Mean of long and short decision accuracy |

## Prepare and run

Use Python 3.12+, pip 25.1+, Git and a [native sandbox](../guides/sandbox.md). Run from the repository
root. Set `bench` to any directory name in the table. Only 2Wiki needs ijson and only NQ needs PyArrow.

```bash
python -m pip install -e . --group gepa
python -m pip install ijson pyarrow
bench=2wikimultihopqa
python examples/$bench/utils/benchmark/prepare.py
```

Preparation downloads the pinned data to `~/.cache/hermit/datasets/<benchmark>` or the directory
given by `--data`. It verifies SHA-256 on every run and replaces the generated tasks, split files and
private references under `examples/<benchmark>/utils/benchmark/data/`. A populated cache works offline.

Set `FIREWORKS_API_KEY` for the configured GLM 5.3 Flash actor and GLM 5.3 learner or
[override the models](../guides/model-backends.md) with `model=...` and `llm=...`. The model service
receives the supplied documents. Choose a context window large enough for full documents and output.
GEPA reflection also includes multiple full inputs. Long prompts can exceed a provider's limits.
The recipes never truncate documents. Check the training budget before a full run. Evaluation is billed separately.

```bash
config=examples/$bench/gepa/smoke.yaml
hermit check --config "$config"
hermit train --config "$config"
hermit eval --config "$config" --adapter none
hermit eval --config "$config" --adapter final
```

Use `run.yaml` for the full recipe. Sandbox enforcement is required. The automatic backend selects
Seatbelt on macOS or bubblewrap on Linux with usable namespaces. Tasks declare no network. Hermit
allows the model endpoint and its own communication channels. A separate sandbox runs the Python
judge with the reference files. The agent gets the system prompt and the public task. Only training
feedback includes reference answers. The learner uses validation scores for candidate selection.
For NQ the validation judge returns only a score. Rerun NQ preparation if the private files
predate the split and document size fields.

## Splits and results

The full recipe draws 150 train and 300 validation questions from the release's training data with
seed 1. NQ uses the first training shard to limit downloads. Matching IDs and repeated questions
(ignoring case and whitespace) are excluded from the draw across splits. The full development set
is held out for evaluation. Smoke runs use the first 4 / 2 / 4 questions of these splits.

Runs live in `examples/<benchmark>/gepa/runs/` under `smoke-gepa` or `glm-gepa`.
Check `eval/<adapter>/summary.json` for `mean_score` and errors, and `eval/<adapter>/results.jsonl`
for individual scores and `judge.extra`. Check the run and evaluation `sandbox/*.json` records for
`enforced: true` and `probe.passed: true`.

2Wiki and TriviaQA also report token F1 per answer. For NQ, calculate corpus precision, recall and
F1 separately for long and short answers at the model's chosen abstentions.

```bash
python examples/natural_questions/utils/benchmark/report.py \
  examples/natural_questions/gepa/runs/smoke-gepa/eval/final/results.jsonl
```

The report checks the task and repeat counts against the adjacent `summary.json` and rejects
incomplete, duplicate or failed evaluations. It uses fixed decisions without tuning confidence
thresholds on the development data.

## Smoke results

On macOS with Seatbelt, the three `smoke.yaml` runs used GLM 5.3 Flash to answer and GLM 5.3 for
GEPA reflection. Each completed two training steps and evaluated the same four held-out questions
with each adapter setting. All 24 evaluations completed without infrastructure errors.

| Benchmark | No adapter | Final adapter | GEPA selection |
|---|---:|---:|---|
| 2WikiMultiHopQA | 4/4 exact | 4/4 exact | Both training batches scored 100%, so GEPA skipped reflection |
| TriviaQA Wikipedia | 3/4 exact | 3/4 exact | Both training batches scored 100%, so GEPA skipped reflection |
| Natural Questions | 62.5% | 25% | Both proposals improved their training batch, then tied the seed at zero on validation |

All three runs selected the seed. The final prompt therefore included the empty adapter's placeholder,
which the no-adapter prompt omitted. NQ counts two decisions per question, including abstentions.
The baseline got 5 of 8 decisions right and the seed got 2 of 8. Long and short F1 were 50% and 66.7% with no adapter, and 40%
and 0% with the seed. These small runs verify execution and scoring. They do not establish a learning effect.

All 113 recorded isolation probes passed with Seatbelt enforced. This count includes four earlier
2Wiki baseline worker launches retained in the same run directory. The table uses the completed evaluations.
