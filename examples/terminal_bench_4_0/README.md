# Terminal-Bench 4.0 with Freehand

This example runs the released Freehand agent with DeepSeek V4.1 Flash in Terminal-Bench 4.0's Harbor environments. Each trial starts a fresh task, gives the public instruction to Freehand and submits the resulting workspace or task artifacts to the official verifier. The baseline has no adapter or training step. [Freehand](https://github.com/microsoft/FreeHand) · [Terminal-Bench 4.0 release](https://github.com/harbor-framework/terminal-bench/releases/tag/v4.0.0)

## Prepare and run

Use Linux, Docker and Harbor 0.25.0 installed in the venv described in the [Harbor benchmark setup](../README.md#harbor-benchmarks). From the repository root, install the optional runtime, prepare the task manifest and supply the Fireworks credential through your environment.

```bash
python -m pip install -e '.[freehand]'
cd examples/terminal_bench_4_0
python -m hermit.harbor.dataset prepare utils/benchmark.yaml
read -rsp 'Fireworks API key: ' FIREWORKS_API_KEY && export FIREWORKS_API_KEY
```

Run one trial of `session-window-debug` to exercise the provider, the task container and its verifier.

```bash
hermit eval --config baseline/freehand.yaml --adapter none \
  data.test=../utils/splits/smoke.txt eval.repeats=1 trainer.run_name=smoke
python -m hermit.harbor.report baseline/runs/smoke/eval/none
```

Run the reported single round and inspect its scores and infrastructure errors. The configuration also supports the paper’s five rounds by omitting the repeats override.

```bash
hermit eval --config baseline/freehand.yaml --adapter none eval.repeats=1
python -m hermit.harbor.report baseline/runs/freehand-deepseek-v41-flash/eval/none
```

The prepared release has 66 task directories with content digests in `utils/dataset.lock`. Prepared task rows expose the instruction, task identity and environment settings. The same view applies when loading an older index. Author metadata, including solution and verifier explanations, stays in the original locked task directories. Harbor owns the tests, starts the verifier after the agent phase and applies each task's CPU, memory and network settings. If Freehand exits mid-session, a recorded model response, assistant message or completed tool call establishes that the agent ran. Harbor then verifies the workspace and Hermit retains recorded usage, including after a nonzero process exit or a later provider error. On a failed first request, Hermit still applies its provider retry, configuration and account rules. The config keeps the task-defined build, verifier and eight-hour agent timeouts. Hermit reserves the last 60 seconds of the agent phase for returning the session. Its default setup allowance is 1,200 seconds. The Docker disk gate accounts for the size of each pinned main image. Some tasks also pull large verifier and service images. [Benchmark configuration](utils/benchmark.yaml)

## Comparison with the paper

Table 7 reports five rounds on 63 validated tasks. The release contains 63 CPU tasks and three GPU tasks. Matching the paper's unpublished task list to the CPU tasks is an assumption. This example excludes the GPU tasks `fp8-rmsnorm-gemm`, `jax-speedrun-gpu` and `math-eval-grader`. It also omits `formal-crypto`, which asks the agent to implement an exploit. The evaluation has **62 tasks per round**. The reported single round contains 62 independent trials. The five-repeat configuration contains 310. The smoke and preflight runs are separate. [Evaluation rows](utils/rows/eval.txt) · [Paper, Appendix C and Table 7](https://arxiv.org/abs/2612.02442)

| Setting | Hermit run |
|---|---|
| Harness | Freehand 0.1.3. The released runtime loads its own system prompt, exposes one bash tool and lets the model edit its transcript. It allows up to 1,000 turns. |
| Model | Fireworks `accounts/fireworks/models/deepseek-v4p1-flash`. The paper used a self-hosted deployment and gives no weight revision. We used the plain model ID in the September Fireworks entry. The October update has a separate ID. High reasoning effort is Freehand's default. Table 7 does not specify the DeepSeek effort. [Fireworks model](https://fireworks.ai/models/deepseek-ai/deepseek-v4p1-flash) · [October update](https://fireworks.ai/models/deepseek-ai/deepseek-v4p1-flash-1017) |
| Transport | Freehand's Harbor settings use Chat Completions, one JSON response per call and no explicit prompt-cache key. The runtime's status line uses the upstream benchmark prices. Hermit's recorded cost uses its configured backend prices. |
| Environment | Harbor 0.25.0 with the release's pinned Docker images. The paper reports Harbor 0.22.0. Freehand runs as the task's declared user and starts bash in `/app`, including for images with a different working directory. A task can declare a skills directory, as `cumulative-layout-shift` does. Files present there are accessible through the same bash tool. On `medical-claims-processing`, the released task starts a Playwright MCP sidecar. Harbor 0.22 passed its endpoint to the upstream adapter, which kept it on the host object. The Hermit bridge for Harbor 0.25 also puts the public URL and transport in the session’s `config.json`, where bash can read them. The model still receives the released prompt and its single bash tool. [Freehand's published Harbor adapter](https://github.com/microsoft/FreeHand/blob/76605265a2a4e86ded91e1491f138fb24df7fad2/src/freehand/integrations/harbor.py) |
| Metric | For each round report passes out of 62, along with the number of scored, failed and infrastructure trials. For five complete rounds report the arithmetic mean and sample standard deviation of the five percentage scores. |

The authors report **23.8% ± 6.3 percentage points** for Freehand with DeepSeek V4.1 Flash. Their per-round scores were 22.2%, 15.9%, 30.2%, 30.2% and 20.6%. The hosted model and different denominator limit direct comparison. [Paper, Table 7](https://arxiv.org/abs/2612.02442) · [Pinned Freehand release](https://github.com/microsoft/FreeHand/tree/76605265a2a4e86ded91e1491f138fb24df7fad2) · [Run configuration](baseline/freehand.yaml)

## Recorded Hermit result

The first round passed **8/62 tasks (12.90% pass@1)** after verification of the original submissions. Round-to-round variation cannot be estimated from one round. We ran the tasks with Harbor 0.25.0. Applying the released Harbor 0.22.0 and 0.25.0 mean metrics offline to the same native rewards, including the verifier timeout in the denominator, reproduced this score. Both the supplied and returned model identifiers matched across 7,585 Fireworks responses. Reported usage cost an estimated $39.84. The separate nine second-round trials completed before the scope changed and are excluded. Their reported usage cost an estimated $6.38. The separate smoke and model-free control checks also fall outside the result. [Evaluation and protocol record](https://github.com/Infini-AI-Lab/hermit/pull/142)

With a private host umask of `0077`, Harbor 0.25.0 staged some submitted subdirectories as `0700`. On `vf2-speedup-networkx`, the official verifier runs its checks as UID 65534 and could not traverse the submitted Python package. Hermit now preserves each directory’s group and other read and search permissions through the separate verifier’s staging step. A group or other write bit survives only when both the submission and the staged copy grant it. Twelve first-round submissions contain directories affected by the original transfer, including three originally graded as passes. The release verifier reran on all twelve original submissions without further model calls. The other 50 kept their original verdicts. Before this correction, the first-round score was 8/62. The VF2 submission went from 0/60 to 59/60 passing checks, with the speed test still failing. [Verification record](https://github.com/Infini-AI-Lab/hermit/pull/142)

The official verifier timed out on `pretrain-shard-corruption`, which counts as a failed trial. The agent session for `layout-config-recreation` was interrupted. The release verifier scored its original artifacts zero on replay. [Verifier replay](https://github.com/Infini-AI-Lab/hermit/actions/runs/48193720243)

The December 7, 2026 no-adapter smoke on `session-window-debug#0` received an official reward of **0**. Hermit recorded one scored trial, zero infrastructure errors, 42 model calls and 3,163,304 input-plus-output tokens. The smoke took 582.7 seconds including setup and verification, with estimated cost $0.182 at the configured backend rates. The requested single round uses separate trials. [Single-round run record](https://github.com/Infini-AI-Lab/hermit/pull/142)

Hermit stages Freehand under a per-trial temporary path, which the released system prompt uses for its editable transcript. The provider runs inside the pinned task image with its credential supplied on a descriptor. This trusts the task image's Python and TLS stack. The released tasks allow public agent networking. Harbor makes the configured model host available under its usual rules and collects task artifacts for a separate verifier after the agent phase.
