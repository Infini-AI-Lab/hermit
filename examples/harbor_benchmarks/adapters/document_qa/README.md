# Single-image QA tasks for Harbor and Hermit

Use the [ChartQA](../chartqa/README.md) or [DocVQA](../docvqa/README.md) adapter to generate one self-contained directory per question. PNG inputs need only Python's standard library. Other image formats require Pillow on the machine that converts the dataset. Hermit's AnswerAgent drops image attachments above 20 MiB, so the converter rejects those tasks. Each task stores its own image copy. Keep the generated directories private as they contain local references and oracle scripts.

Harbor 0.25 runs the tasks on Docker with a `python:3.12-slim` build base, one CPU, 2 GiB of RAM and no network by default in the running container. Each agent receives a 300-second Harbor timeout and the verifier receives 30 seconds. The Docker host must have the base image or be able to pull it. Only the image and question go in the build context. The solution script writes an accepted answer for positive-control tests. The verifier reads `/app/answer.txt` as UTF-8, accepts up to 8192 bytes and writes `/logs/verifier/reward.txt` and `feedback.txt`. A missing, invalid or empty prediction earns zero. The feedback contains the metric and score.

The Hermit host needs a vision-capable model. With `agent.name: answer`, set these entries under `agent.params` alongside the model.

```yaml
instruction_file: /app/question.txt
attachments: [/app/image.png]
answer_file: /app/answer.txt
```

The agent should return only the answer text. The built-in AnswerAgent delivers it to the container. With [`--vision-agent codex`](../../README.md), Hermit passes `--image=/app/image.png` to the task CLI. The CLI follows `instruction.md` to write the answer. Hermit requests Harbor's model-host allowlist for this session. The default AnswerAgent path needs no container access to the model endpoint.

Run the offline metric and conversion tests from the Hermit repository root.

```sh
python -m pytest examples/harbor_benchmarks/utils/tests/test_document_qa.py
```

Switch to `examples/harbor_benchmarks/` for the following commands. For a generated task, run the oracle and empty-agent controls separately. Expected rewards are 1 and 0, with no infrastructure failures.

```sh
.local/venv/bin/harbor run -p "$TASK" -a oracle
.local/venv/bin/harbor run -p "$TASK" -a nop
```

For a local integration check, generate the two bundles first with `bench.py`. The following command loads the first held-out example from each bundle, runs Hermit's real AnswerAgent and Harbor Docker trial, and replaces the model call with a deterministic reference answer. Add `--negative` to return a deliberately incorrect answer. It checks the system prompt, the question, every decoded image byte and the final verifier score. The result is a wiring check and cannot measure model performance.

```sh
LITELLM_LOCAL_MODEL_COST_MAP=True .local/hermit-env/bin/python checks/vision_rollout.py build/chartqa build/docvqa
```
