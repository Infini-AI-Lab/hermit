# Terminal-Bench 2.1

[Terminal-Bench 2.1](https://www.tbench.ai/news/terminal-bench-2-1) through Harbor: Terminal-Bench 2.0's 89 terminal
tasks (4 easy, 55 medium, 30 hard) with 29 of them fixed, each in its own container, scored 1 when the task's hidden
tests pass, else 0. The task set is the Harbor hub's `terminal-bench/terminal-bench-2-1` at revision 6, locked in
`utils/dataset.lock`. The method is the AHE Adapter in
[Terminal-Bench 2.0's protocol](../terminal_bench_2_0/README.md#the-protocol), with each task's own time limit; the
baseline is the same acting agent with no adapter, under the same protocol.

| Folder | What it runs |
|---|---|
| `utils/benchmark.yaml` | the task set and the settings every config shares: each task's own time limit (the leaderboard's), no web search, the verifier's limit x5, the disk gate |
| `utils/rows/` | the protocol's rows: `train.txt`, every task's rollouts #1 and #2; `test.txt`, rollouts #3 and #4 |
| `baseline/` | `codex.yaml`, `claude.yaml`: `hermit eval --adapter none` on the test rows |
| `ahe_adapter/` | `run_codex.yaml`, `run_claude.yaml`: ten AHE iterations (`hermit train`), then the final adapter's test (`hermit eval --adapter final`); `smoke_*.yaml` first |

Each config comes twice: Codex with GPT-5.6-Luna on a ChatGPT login, and Claude Code with Claude Haiku 5.5 on a Claude
subscription, both at medium effort, both acting and learning.
[Run the Harbor benchmarks](../README.md#harbor-benchmarks) says what a machine needs and how to switch to another
model or CLI. A task's container takes up to 4 CPUs (caffe-cifar-10, mcmc-sampling-stan, rstan-to-pystan) and 8 GB
(eight tasks): six at a time can ask for 48 GB.

## Prepare

```bash
python -m hermit.harbor.dataset prepare examples/terminal_bench_2_1/utils/benchmark.yaml
```

It downloads the 89 tasks (60 MB; the images are pulled by the trials), checks them against the lock, and writes
`utils/tasks.jsonl` (four rows per task, `<task>#1` to `#4`, and the smoke rows `fix-git#0`,
`log-summary-date-ranges#0`), `utils/splits/` and `utils/image_sizes.json`.

The images are Docker Hub's (`alexgshaw/<task>`), 21 GB compressed. The benchmark file removes a task's image after
its trials (`docker_cleanup: rmi_task_image`), so each AHE step pulls every image again: sign in to Docker Hub
(`docker login`), whose pull limits are lower without an account, or, where Docker's disk holds them all, set
`docker_cleanup: images_keep` in `utils/benchmark.yaml`. 79 of the 89 images are Terminal-Bench 2.0's, with the same
tags: with `images_keep`, a machine that kept 2.0's images pulls only the other 10; at the default, a trial removes
its task's image even where 2.0's were kept, and a 2.0 run on the same Docker host then pulls it again.

## Task changes

The task names are 2.0's (`../terminal_bench_2_0/utils/dataset.lock`). Compared with the download that lock locks,
beyond a `README.md` in every task directory and task.toml's newer format (`schema_version = "1.1"`, memory in MB),
29 tasks differ: the 28 of the 2.1 announcement and pytorch-model-recovery, whose image was rebuilt.

| What changed | Tasks |
|---|---|
| The instruction | adaptive-rejection-sampler, build-pmars, caffe-cifar-10, extract-moves-from-video, filter-js-from-html, install-windows-3.11, mteb-leaderboard, mteb-retrieve, query-optimize, sam-cell-seg, torch-tensor-parallelism |
| The tests | caffe-cifar-10, configure-git-webserver, fix-git, hf-model-inference, install-windows-3.11, polyglot-c-py, polyglot-rust-c, sam-cell-seg, train-fasttext |
| The image (a new tag) | caffe-cifar-10, compile-compcert, extract-moves-from-video, fix-git, overfull-hbox, protein-assembly (`20260403`); hf-model-inference, mteb-leaderboard, mteb-retrieve, pytorch-model-recovery (`20260430`) |
| The limits | caffe-cifar-10 (agent 1,200 to 3,600 s, 1 to 4 CPUs, 2 to 8 GB); crack-7z-hash (agent 900 to 1,800 s, 2 to 4 GB); filter-js-from-html (verifier 900 to 1,800 s, 2 to 8 GB); query-optimize (verifier 900 to 1,800 s); gpt2-codegolf, mteb-leaderboard, torch-pipeline-parallelism, torch-tensor-parallelism (4 to 8 GB) |
| Only the reference solution, which neither the agent nor the verifier sees | build-pov-ray, financial-document-processor, make-doom-for-mips, mcmc-sampling-stan, rstan-to-pystan |

So 24 tasks changed in what the agent or the verifier sees, and 65 did not. A number on 2.1 is not comparable with one
on 2.0. Terminal-Bench 2.0's AHE adapter tested here is not a transfer to tasks it never saw: it evolved on 65 of these
tasks as they are.

## The protocol

[Terminal-Bench 2.0's](../terminal_bench_2_0/README.md#the-protocol): every task trained on and tested on, k = 2
rollouts per task and iteration (#1, #2), every adapter tested on rollouts #3 and #4, which no step ran, ten iterations
and the best one kept (`best_ever`), the port's rollback and the released code's early stop, one model for the acting
agent and both learners, 6 trials at a time. What differs:

| | Terminal-Bench 2.0 here (the AHE paper's) | Terminal-Bench 2.1 here |
|---|---|---|
| Time per task | 3,600 s, every task | each task's own, as the leaderboard runs them (`agent_timeout_sec: null`): 600 to 12,000 s, 900 s for 48 of the tasks, over an hour for build-pov-ray (12,000 s) and sam-cell-seg (7,200 s) |
| Tests' and start's limits | 5 times the tasks' own for the tests, 3 times for the start | the same, for the same reason (2.1 makes `nproc` report the CPU quota only in caffe-cifar-10 and compile-compcert) |

The leaderboard's own numbers come from at least five trials per task of its agents, and it takes no community
submissions for 2.1: the numbers here are pass@1 over this example's two test rollouts per task, not a leaderboard
entry.

## Baseline

```bash
hermit eval --config examples/terminal_bench_2_1/baseline/codex.yaml --adapter none
```

178 trials (89 tasks x rollouts #3 and #4). pass@1 is, as for
[Terminal-Bench 2.0](../terminal_bench_2_0/README.md#baseline), the `pass_at_1` of `python -m hermit.harbor.report` on
the eval's folder (`examples/terminal_bench_2_1/baseline/runs/codex-baseline/eval/none/`), over the trials that are the
agent's result; the summary's `mean_score` counts an infra trial as 0.

## AHE Adapter

Why this method: RRSI ([2609.24972v3](https://arxiv.org/abs/2609.24972v3)) is the method of this framework whose paper
reports Terminal-Bench 2.1 (74.2 to 80.2 on Claude Opus 4.8; 64.6 to 78.7 on Gemini 3.5 Flash), and the one to run
here next; its port needs a Terminal-Bench domain (its texts, its critic's patterns, its smoke tasks), as
[OfficeQA's](../officeqa/rrsi_adapter/domain.py) has, which is not written yet, and about four times AHE's trials. AHE's
configs are Terminal-Bench 2.0's, on this task set.

```bash
hermit train --config examples/terminal_bench_2_1/ahe_adapter/smoke_codex.yaml   # 2 tasks, 2 steps
hermit eval  --config examples/terminal_bench_2_1/ahe_adapter/smoke_codex.yaml --adapter final
hermit train --config examples/terminal_bench_2_1/ahe_adapter/run_codex.yaml     # again to resume
hermit eval  --config examples/terminal_bench_2_1/ahe_adapter/run_codex.yaml --adapter final
hermit eval  --config examples/terminal_bench_2_1/ahe_adapter/run_codex.yaml --adapter root
```

`--adapter final` tests the final adapter on the test rows (`runs/codex-ahe/eval/final/`) and `--adapter root` the seed
(`runs/codex-ahe/eval/root/`), both adapters of the tree `hermit train` made, so both after it. Report the four
numbers [Terminal-Bench 2.0's](../terminal_bench_2_0/README.md#ahe-adapter) README names (no adapter, the seed, the
final adapter, each on rollouts #3 and #4, and the best iteration's in-sample pass@1,
`runs/codex-ahe/workspace/state/best_ever.json`), with its counts of infra trials and of trials whose agent ran out of
its time or ended in an error while the tests passed. The training is at most ten steps of 178 trials (1,780), then 178
for each test; with each task's own limit, a step can take longer than 2.0's, whose every task stopped at an hour.
The learners wait for the plan's window as 2.0's do, within their own clocks (the Evolve Agent's 7,200 s, a Debugger
attempt's 600 s).

## Results

Not run yet. Each row is one run of the configs above.

| Acting agent and learners | No adapter | Seed (`root`) | Final | Best iteration in sample |
|---|---|---|---|---|
| Codex, GPT-5.6-Luna | | | | |
| Claude Code, Claude Haiku 5.5 | | | | |
