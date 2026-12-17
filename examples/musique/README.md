# MuSiQue

[MuSiQue](https://github.com/StonyBrookNLP/musique) ([paper](https://arxiv.org/abs/2108.00573)): questions composed from
two to four connected single-hop questions about Wikipedia, built so that no hop can be skipped. This example runs
MuSiQue-Ans, the answerable questions, with the twenty paragraphs the dataset gives each of them: 150 train and 300
validation questions of its training set, and its whole development set, 2,417 questions, as the test. It trains the
agent's instructions, the adapter's `ADAPTER.md`, with the [GEPA](https://arxiv.org/abs/2507.19457) method.

## Setup

Install the framework first ([Installation](../../docs/get-started/installation.md)) with the `gepa` dependency group
(pip 25.1+):

```bash
python -m pip install -e . --group gepa
python examples/musique/utils/benchmark/prepare.py
```

`prepare.py` downloads MuSiQue-Ans v1.0's training and development files (271 MB, kept in
`~/.cache/hermit/datasets/musique`, or `--data`; CC BY 4.0) from a
[Hugging Face copy](https://huggingface.co/datasets/dgslibisey/MuSiQue) at a pinned revision, checks that they are the
files of the official release by their SHA-256, and writes the questions, the splits and the answers (which only the
judge reads) to `utils/benchmark/`.

`run.yaml` needs the key of the models' backend (GLM 5.3 Flash acting and GLM 5.3 learning, on Fireworks:
`FIREWORKS_API_KEY`); `model=<backend>/<model id>` on the command line moves the agent, `llm=...` the learner
([Model backends](../../docs/guides/model-backends.md)). `run_luna.yaml` is `run.yaml` with GPT-5.6-Luna acting and
learning on the machine's own ChatGPT login (`codex login` once, no API key). Each of its calls is a Codex session, not
a plain chat call: Codex adds its own instructions to the request, applies no cap on the output tokens and keeps a
shell, in a sandbox of its own whose workspace is empty (web search off). The sandboxes need Linux with bubblewrap.

## Run

```bash
hermit check --config examples/musique/gepa/smoke.yaml            # then train and evaluate the smoke the same way
hermit train --config examples/musique/gepa/run.yaml
hermit eval  --config examples/musique/gepa/run.yaml --adapter final    # GEPA's instructions
hermit eval  --config examples/musique/gepa/run.yaml --adapter none     # no adapter: the task prompt alone
```

For GPT-5.6-Luna, the same commands with `smoke_luna.yaml` and `run_luna.yaml`. Exact match is `mean_score` in
`gepa/runs/<run name>/eval/<adapter>/summary.json`; each question's token F1 (`f1`) and number of hops (`hops`) are
under `judge.extra` in `results.jsonl` beside it.

## Protocol

| | |
|---|---|
| Questions | Test: the official development set, whole (the test set's answers are its leaderboard's only). Training and validation: 150 and 300 questions of the official training set, in the sizes of the GEPA paper's HotpotQA split: the training set shuffled with seed 1, its first 150, then the next 300 that share no single-hop question with those 150. MuSiQue keeps its development set's single-hop questions out of its training set; this keeps them apart between training and validation too. Neither shares one with a test question |
| Hops | 2 / 3 / 4 hops: 99 / 41 / 10 in training, 234 / 51 / 15 in validation, 1,252 / 760 / 405 in test: the development set has more long questions than the training set |
| What the agent is sent | `utils/agent/prompt.md` as the system message, with the adapter's instructions between its two lines, and the question's paragraphs (twenty for nearly all questions), then the question. One call with no tools, at most 16,384 output tokens (GLM) |
| Score | Exact match with the reference answer or an alias, normalised as in MuSiQue's official evaluator, on the last `<answer>...</answer>` (the last line of a reply without one). The paper reports answer F1, recorded as `f1`; its support F1 is not measured, since the agent is not asked which paragraphs it used |
| What the learner reads | The training questions' prompts, replies and scores, and feedback in the form the GEPA paper uses for HotpotQA: the right answer and the supporting paragraphs. Of the validation questions it uses the scores |
| GEPA | Its defaults: reflection minibatch of 3, Pareto selection on the validation questions. One pass over the training questions, 50 steps: 300 validation runs at first, then 3 to 6 runs a step and 300 more for each proposal that beats its parent on the minibatch |

No paper of a method in this repository runs on MuSiQue, so the split is this example's own.
