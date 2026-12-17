# SearchQA

[SearchQA](https://arxiv.org/abs/1704.05179): Jeopardy! clues, each with the search-engine snippets retrieved for it.
This example runs it as the [SkillOpt paper](https://arxiv.org/abs/2605.23904) does: its 400 / 200 / 1,400 train /
validation / test questions, direct chat in one turn with no tools, and exact match. It trains the agent's skill, the
adapter's `ADAPTER.md`, with the SkillOpt method.

## Setup

Install the framework first ([Installation](../../docs/get-started/installation.md)) with the `skillopt` dependency
group (pip 25.1+) and pyarrow, which reads the dataset's files:

```bash
python -m pip install -e . --group skillopt
python -m pip install pyarrow
python examples/searchqa/utils/benchmark/prepare.py
```

`prepare.py` downloads the two files of the Hugging Face dataset
[`lucadiliello/searchqa`](https://huggingface.co/datasets/lucadiliello/searchqa) that the split was made from (325 MB,
kept in `~/.cache/hermit/datasets/searchqa`, or `--data`), and the ids of SkillOpt's split, both at pinned revisions. It
writes the questions, the split, the answers (which only the judge reads) and SkillOpt's initial skill to
`utils/benchmark/`. None of that is in the repository: the dataset's page names no licence.

`run.yaml` needs the key of the models' backend (GLM 5.3 Flash acting and GLM 5.3 learning, on Fireworks:
`FIREWORKS_API_KEY`); `model=<backend>/<model id>` on the command line moves the agent, `llm=...` the learner
([Model backends](../../docs/guides/model-backends.md)). `run_luna.yaml` is `run.yaml` with GPT-5.6-Luna acting and
learning on the machine's own ChatGPT login (`codex login` once, no API key). Each of its calls is a Codex session, not
a plain chat call: Codex adds its own instructions to the request, applies no cap on the output tokens and keeps a
shell, in a sandbox of its own whose workspace is empty (web search off). The sandboxes need Linux with bubblewrap.

## Run

```bash
hermit check --config examples/searchqa/skillopt/smoke.yaml            # then train and evaluate the smoke the same way
hermit train --config examples/searchqa/skillopt/run.yaml
hermit eval  --config examples/searchqa/skillopt/run.yaml --adapter final                              # SkillOpt's skill
hermit eval  --config examples/searchqa/skillopt/run.yaml --adapter none                               # no skill
hermit eval  --config examples/searchqa/skillopt/run.yaml --adapter ../utils/benchmark/seed_adapter    # the initial skill
```

For GPT-5.6-Luna, the same commands with `smoke_luna.yaml` and `run_luna.yaml`. Exact match is `mean_score` in
`skillopt/runs/<run name>/eval/<adapter>/summary.json`; each question's token F1 and substring match are `f1` and
`sub_em` under `judge.extra` in `results.jsonl` beside it. For compatibility with the pinned SkillOpt
evaluator, an empty normalized prediction gets `sub_em = 1` against a nonempty reference. Its exact match
and token F1 are both zero.

## Protocol

| | |
|---|---|
| Questions | SkillOpt's `data/searchqa_id_split` at `79124b3`, the commit the `skillopt` group installs |
| What the agent is sent | SkillOpt's own system prompt, the skill under its `## Skill` heading, and its user message: the snippets (cut to 6,000 characters at a document; none of these 2,000 is longer), then the question. One call, at most 16,384 output tokens (GLM): the cap of SkillOpt at the pinned commit, where the code of the paper's time (v0.1.0) had 512. The acting model gets no reasoning effort, where SkillOpt's SearchQA config sets medium for every call |
| Score | SkillOpt's evaluator: exact match with any reference answer after SQuAD normalisation, on the last `<answer>...</answer>` (the last line of a reply without one). A reply that names the opening tag before using it is read from the first one, as the pinned evaluator reads it |
| What the learner reads | The training questions' prompts, replies and scores, and SkillOpt's fail reason, which names the reference answers. Of the validation questions it uses the scores |
| SkillOpt | The paper's settings: 4 epochs of 10 steps, batches of 40, reflection and merge minibatches of 8, learning rate 4 decaying to 2, validation gate on exact match, gated slow update, meta skill. What its analyst reads differs from SkillOpt's in three ways. Each trajectory is the reply, the reply again as the final answer and the run's status and score, where SkillOpt's is the reply and an evaluation block with the reference answers and F1; a missed question names its reference answers in the failure reason either way. Its header gives the clue as the task, where SkillOpt's is empty. The epoch-end calls (slow update, meta skill) see each sampled question with its snippets, where SkillOpt's see the question alone |

The models are not the paper's, so its numbers are not this example's target.
