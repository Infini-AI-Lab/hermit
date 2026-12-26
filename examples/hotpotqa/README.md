# HotpotQA

[HotpotQA](https://hotpotqa.github.io/) ([paper](https://arxiv.org/abs/1809.09600)): questions about Wikipedia whose
answers take facts from two articles. This example runs it in its distractor setting, where each question comes with its
two supporting paragraphs among eight others, on the questions of the [GEPA paper](https://arxiv.org/abs/2507.19457):
150 train, 300 validation and 300 test. It trains the agent's instructions, the adapter's `ADAPTER.md`, with the GEPA
method.

## Setup

Install the framework first ([Installation](../../docs/get-started/installation.md)) with the `gepa` dependency group
(pip 25.1+) and pyarrow, which reads the dataset's files:

```bash
python -m pip install -e . --group gepa
python -m pip install pyarrow
python examples/hotpotqa/utils/benchmark/prepare.py
```

`prepare.py` downloads HotpotQA's training set from its
[Hugging Face dataset](https://huggingface.co/datasets/hotpotqa/hotpot_qa) at a pinned revision (332 MB, kept in
`~/.cache/hermit/datasets/hotpotqa`, or `--data`; CC BY-SA 4.0) and writes the questions, the splits and the answers
(which only the judge reads) to `utils/benchmark/`.

`run.yaml` needs the key of the models' backend (GLM 5.3 Flash acting and GLM 5.3 learning, on Fireworks:
`FIREWORKS_API_KEY`); `model=<backend>/<model id>` on the command line moves the agent, `llm=...` the learner
([Model backends](../../docs/guides/model-backends.md)). `run_luna.yaml` is `run.yaml` with GPT-5.6-Luna acting and
learning on the machine's own ChatGPT login (`codex login` once, no API key). Each of its calls is a Codex session, not
a plain chat call: Codex adds its own instructions to the request, applies no cap on the output tokens and keeps a
shell, in a sandbox of its own whose workspace is empty (web search off). The sandboxes need Linux with bubblewrap.

## Run

```bash
hermit check --config examples/hotpotqa/gepa/smoke.yaml            # then train and evaluate the smoke the same way
hermit train --config examples/hotpotqa/gepa/run.yaml
hermit eval  --config examples/hotpotqa/gepa/run.yaml --adapter final    # GEPA's instructions
hermit eval  --config examples/hotpotqa/gepa/run.yaml --adapter none     # no adapter: the task prompt alone
```

For GPT-5.6-Luna, the same commands with `smoke_luna.yaml` and `run_luna.yaml`. Exact match is `mean_score` in
`gepa/runs/<run name>/eval/<adapter>/summary.json`; each question's token F1 (`f1`) and kind (`type`: bridge or
comparison) are under `judge.extra` in `results.jsonl` beside it.

## Protocol

| | |
|---|---|
| Questions | The GEPA artifact's draw (`gepa-ai/gepa-artifact` at `cbefbc1`) from HotpotQA's training set: the first 40% of it for test, the next 40% for validation, the last 20% for training, sampled with seed 1. All three are questions with public answers; the official development set is not used |
| What the agent is sent | `utils/agent/prompt.md` as the system message, with the adapter's instructions between its two lines, and the question's paragraphs (ten for nearly all questions), then the question. One call with no tools, at most 16,384 output tokens (GLM) |
| Score | Exact match with the reference answer, normalised as in HotpotQA's official evaluator, on the last `<answer>...</answer>` (the last line of a reply without one) |
| What the learner reads | The training questions' prompts, replies and scores, and the GEPA paper's feedback for this benchmark: the right answer and the supporting paragraphs, here one per line in the dataset's order (the artifact runs them together in no fixed order). Of the validation questions it uses the scores |
| GEPA | Its defaults: reflection minibatch of 3, Pareto selection on the validation questions. One pass over the training questions, 50 steps: 300 validation runs at first, then 3 to 6 runs a step and 300 more for each proposal that beats its parent on the minibatch |

**Not the GEPA paper's task.** The paper's agent is not given the paragraphs: a fixed program of four model calls
searches an index of 2017 Wikipedia abstracts twice, and GEPA writes the instructions of each call. Here the paragraphs
are given and one call answers, so the questions and feedback are the paper's, the metric HotpotQA's own (the paper's
DSPy metric also folds Unicode composition), and the scores are not comparable with its table.
