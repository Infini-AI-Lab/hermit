# Live search and WebShop

Three eval-only Codex baselines use Hermit's Linux bubblewrap worker. There is
no per-task image. Install Hermit from the checkout (Python 3.12+), bubblewrap
and the Codex CLI, then run `codex login`. Run the commands from the Hermit root.
Use a short checkout path such as /opt/hermit for Unix sockets.

## BrowseComp and DeepSearchQA

Download the original [BrowseComp CSV](https://openaipublic.blob.core.windows.net/simple-evals/browse_comp_test_set.csv)
and [DeepSearchQA CSV](https://huggingface.co/datasets/google/deepsearchqa/resolve/b2623f8653065c2672de6d941fc5434cd652376c/DSQA-full.csv)
outside the checkout as browse.csv and deep.csv. Keep both private.

```sh
python -m examples.web.prepare browsecomp /path/to/browse.csv
python -m examples.web.prepare deepsearchqa /path/to/deep.csv
export WEB_JUDGE_MODEL=openai/gpt-4o-mini
# Supply OPENAI_API_KEY to the host through your secret manager.
hermit eval --config examples/web/browsecomp.yaml --adapter none data.test=data/browsecomp/smoke.txt
hermit eval --config examples/web/deepsearchqa.yaml --adapter none data.test=data/deepsearchqa/smoke.txt
```

Codex uses hosted web search. The host sends the question, private reference
and response to `WEB_JUDGE_MODEL`, including exact matches. Use an authorized
endpoint. The example judge is configurable and billed separately. Record the
judge and search backend when comparing scores. The example does not reproduce
the original model runs (DeepSearchQA specifies Gemini 2.5 Flash as rater).

- **BrowseComp** uses the [OpenAI simple-evals](https://github.com/openai/simple-evals/blob/652c89d0ca9df547706735883097e9537d40dc47/browsecomp_eval.py)
  query and grader templates ([MIT](LICENSE.simple-evals)). `mean_score` is accuracy
  once `errors` in `summary.json` is 0. It counts a failed run or judge call as 0.
  We read the captured yes/no word because the upstream full match includes
  `correct: ` and cannot equal `yes`. Unmatched grades count as incorrect.
  A numeric confidence, when returned, is recorded separately in `judge.extra`.
- **DeepSearchQA** uses the [Google DeepMind gbench](https://github.com/google-deepmind/gbench/blob/b627a0c3d6429445e3e02471e56de49fe583f78d/gbench/third_party/eval_suites/deepsearch_qa.py)
  rater prompt, parser, item scoring and aggregation in [dsqa.py](dsqa.py).
  Hermit scores fully correct answers as 1. Use the following command for the
  four categories, precision, recall, F1 and fully correct rate in percent.
  It excludes invalid ratings and run errors, which Hermit's generic mean can
  count as zero. Empty responses count as incorrect. The report also gives
  the notebook metrics excluding empty responses.

```sh
python -m examples.web.search_judge examples/web/runs/deepsearchqa/eval/none/results.jsonl
```

## WebShop

Use [Princeton
WebShop](https://github.com/princeton-nlp/WebShop/tree/64fa2a5c15c7daa698b9ac93f5bb5437b634c9bd)
with Python 3.8, Java 11 and the spaCy model `en_core_web_sm`. For the full
catalogue, set DEFAULT_FILE_PATH and DEFAULT_ATTR_PATH in web_agent_site/utils.py to
items_shuffle.json and items_ins_v2.json before building search_engine/indexes. For
a smoke test, use the upstream 1,000-product defaults with the corresponding index
and pass `--limit 1` during preparation. Run the service under the same user as
Hermit, which its private runtime directory requires. It is trusted simulator code
outside the worker and can read that user's files, the Codex sign-in included. It
loads one catalogue and Lucene index for the run. In a separate terminal with that
environment activated, run from the WebShop repository.

```sh
PYTHONPATH=. python /opt/hermit/examples/web/shop_server.py
```

Wait for runtime/public/shop.sock. Back in the Hermit environment, run

```sh
python -m examples.web.prepare webshop examples/web/runtime/goals.csv
hermit eval --config examples/web/webshop.yaml --adapter none data.test=data/webshop/smoke.txt
```

Goals are the first 500 shuffled human goals, indexed from zero. Use the
same catalogue and index at preparation and evaluation. The hook checks each
instruction before the session starts. Workers can reach the public Unix socket
and the model provider. They have no general internet access. WebShop requires the outer bubblewrap
sandbox because Codex's own workspace sandbox blocks Unix socket connections.
Keep bubblewrap enabled when using this config. The service
serializes requests and uses one browser per random session. Each session ends
at the first purchase or 100 actions. The judge consumes the matching simulator
reward once. An unfinished episode earns zero. Sessions idle for 13 hours
expire on the next request. That outlasts Hermit's 12-hour wait for a used-up plan.
Stop the server with Ctrl-C after evaluation.
The host's `data.view` issues a random single-use session ID for each rollout.
The worker receives only its own ID and cannot issue tickets. CLI retries resume
the same action budget. Keep eval.repeats at 1 and use a fresh eval invocation
to repeat. Remove runtime/ after stopping the server to discard unused tickets.

## Evaluation scope

Omit the data.test override for the full split (1,266, 900 or 500 tasks). The train
field only satisfies the eval config schema. No training split is defined. Pass
`--limit 1` at preparation for a small local fixture. Preparation refuses to
overwrite data. Move an old data/<name> out of the way before rebuilding. The actor
gets 900 seconds and a 16 GiB per-process address space limit. A session stopped at
900 seconds is still graded on what it left. Time spent waiting for a used-up plan does
not count. Rebuild data prepared before this change. Codex CLI 0.165.0 can reserve more
than 8 GiB of virtual memory for its tool process, even when resident memory is low.
The search judge uses a 120-second HTTP timeout and retries a busy endpoint up to
four times. Evaluation refuses to start without `WEB_JUDGE_MODEL` and its key. The
host judges run outside the task verifier sandbox, so task.toml's verifier timeout
does not enforce a wall-clock limit on them. WebShop socket requests time out after
60 seconds. Never commit data, runtime state, credentials or runs.

## Check scoring independently of the agent

After preparation, check each first task with its reference, a wrong answer,
the reference in a sentence and a blank. Expected scores are 1, 0, 1 and 0.
Only DeepSearchQA skips the judge on blank responses.

```sh
HERMIT_CHECK_SEARCH=1 python -m pytest --integration -qs tests/core/test_web_benchmarks.py -k live_search
```

With WebShop running, provide a private JSON file outside the checkout containing
a known full-credit purchase for the same catalogue. Use a zero-based `goal`
and an `actions` array, for example
`{"goal": 0, "actions": ["search[keywords]", "click[asin]", "click[option]", "click[buy now]"]}`.
Replace placeholders with the target product and its required options.
The test replays the actions through the client and requires the simulator to
finish on checkout and the judge to return 1.

```sh
WEBSHOP_CONTROL=/path/to/control.json python -m pytest --integration -qs tests/core/test_web_benchmarks.py -k live_webshop
```

Keep these checks separate from agent scores. Never publish the control file or reference answers.
