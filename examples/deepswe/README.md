# DeepSWE

[DeepSWE](https://github.com/datacurve-ai/deep-swe) v1.1 through Harbor: 113 original, long-horizon engineering tasks
on 91 open-source repositories (tasks in Python 34, TypeScript 35, Go 34, JavaScript 5, Rust 5), each in its own container
with the repository at the task's base commit, scored 1 when every test the change must make pass passes and none it
must keep passing breaks, else 0. The task set is the Harbor hub's `datacurve/deep-swe-1-1` at revision 1, locked in
`utils/dataset.lock`. DeepSWE is held-out evaluation data, so nothing trains here: as for
[SWE-bench Verified](../swebench_verified/), the protocol is a transfer, a frozen adapter evolved elsewhere tested on
all 113 tasks against the same acting agent with no adapter.

| Folder | What it runs |
|---|---|
| `utils/benchmark.yaml` | the task set and the settings every config shares: each task's own 5,400 s, no network for the agent but its model's, the disk gate, each image removed after its task (its layers: [Prepare](#prepare)) |
| `utils/patches.py` | Hermit's deployment of the adapter left out of the commits DeepSWE grades |
| `utils/judge.py` | the verifier's reward as the score, its grader's crash (reward -1) never a score |
| `baseline/` | `codex.yaml`, `claude.yaml`: `hermit eval` on the 113 tasks, with no adapter or with an adapter directory |

Each config comes twice: Codex with GPT-5.6-Luna on a ChatGPT login, and Claude Code with Claude Haiku 5.5 on a Claude
subscription, both at medium effort. [Run the Harbor benchmarks](../README.md#harbor-benchmarks) says what a machine
needs and how to switch to another model or CLI.

## Prepare

```bash
python -m hermit.harbor.dataset prepare examples/deepswe/utils/benchmark.yaml
```

It downloads the 113 tasks from the Harbor hub, runs `patches.py` on them, checks them against the lock, and writes
`utils/tasks.jsonl` (one row per task, and the smoke rows `mashumaro-flattened-dataclass-fields#0`, a Python task, and
`tengo-callable-instance-isolation#0`, a Go one), `utils/splits/` (`test.txt`: all 113) and `utils/image_sizes.json`.
Each task's image is pulled from `public.ecr.aws/d3j8x8q7/swe-bench-202605` when its trial starts, the verifier's built
on it with the hidden tests, and both images are removed after it: 0.75 to 2.5 GB compressed each, about 111 GB for the
113. The task image's layers stay on disk after it, held by Docker's build cache for the verifier's image built on
them, until the builder's garbage collection (`builder.gc` in the Docker daemon's configuration) or `docker builder
prune` frees them.

Every run pulls the images again (but the layers the build cache still holds), and again for each of `eval.repeats`:
up to about 111 GB a repeat from Amazon ECR Public, which serves an IP address that has not signed in (every machine
behind it) 500 GB a month and then refuses it. Past that, the trials still to start end as infra, and the arms of the
transfer are compared on different tasks. Before the runs of more than one arm or repeat, give Docker an AWS account's
credentials for ECR Public (5 TB a month) through the ECR credential helper, which renews them as the runs go
(`docker-credential-ecr-login` on `PATH`, AWS credentials allowed `ecr-public:GetAuthorizationToken` and
`sts:GetServiceBearerToken` where the AWS CLI finds them, and `"credHelpers": {"public.ecr.aws": "ecr-login"}` in
`~/.docker/config.json`), or keep the images where the disk holds them
(`environment.harbor.docker_cleanup=images_keep`). A `docker login` with `aws ecr-public get-login-password` lasts 12
hours, which a run of the 113 can outlast: past it, every pull is refused and the trials still to start end as infra,
until the login is renewed or `docker logout public.ecr.aws` removes it.

## How a task is graded

DeepSWE's own protocol, which Harbor 0.25.0 runs as published: the agent's phase has no network (Hermit lets the
session reach its model's hosts alone); the instruction ends "work on this in a new branch from main and commit
everything when you are done"; once the agent stopped, a `[[verifier.collect]]` command writes its commits (`git diff
--binary <base commit> HEAD`) as `/logs/artifacts/model.patch`; the verifier runs in a container of its own (`[verifier]
environment_mode = "separate"`, the task's verifier image, no network), applies the patch to the pristine repository
and runs the hidden tests. Work the agent did not commit is not graded.

Two things are Hermit's:

- `patches.py` adds a pathspec to each collect command that leaves out what Hermit's deployment of the adapter puts at
  the repository's root (`hermit/`, `AGENTS.md`, `CLAUDE.md`, `.codex/`, `.claude/`, `.mcp.json`, `.hermit-deploy.json`,
  the hooks' `.hermit-hooks/`, `tool-calls.jsonl`):
  an agent that commits everything commits them too, and an arm with an adapter would otherwise be graded on a tree
  with those files and an arm with none without them. No task's reference solution or test patch touches them.
- `utils/judge.py`: DeepSWE's verifier writes reward -1 when its grader crashed (no test graded), which the environment
  judge would score as the agent's -1. The judge records such a trial as no score (`Unscored`): `python -m
  hermit.harbor.report` counts it as infra, apart from the trials its pass@1 is over, and `hermit eval`'s `mean_score`
  counts it as 0. The run does not run it again by itself. For a score in their place, run the agent again (a new
  attempt, not a regrade of what was collected) on the eval's rows that crashed (`data.test`, a file naming them all),
  once for each crashed trial (`eval.repeats=1`, and a rerun more for a row that crashed in more than one repeat),
  with the eval's own `--adapter` (`none`, or the same adapter directory), each rerun under a run of its own (a run
  name already used, the eval's or an earlier rerun's, would write over its `results.jsonl` and `summary.json`):

  ```bash
  hermit eval --config examples/deepswe/baseline/<p>.yaml --adapter <the eval's> data.test=<a file naming the rows> \
    eval.repeats=1 trainer.run_name=<p>-rerun environment.harbor.jobs_dir=~/.cache/hermit/harbor/jobs/deepswe-<p>-rerun
  ```

  The eval's folder still counts those trials as infra; the rerun's folder (`runs/<p>-rerun/eval/<the adapter's
  name>/`) holds their scores.

## Baseline

```bash
hermit eval --config examples/deepswe/baseline/codex.yaml --adapter none
```

113 trials, once each. The score is the `pass_at_1` of `python -m hermit.harbor.report` on the eval's folder
(`examples/deepswe/baseline/runs/codex-baseline/eval/none/`), over the trials that are the agent's result; the
summary's `mean_score` counts an infra trial as 0. Published DeepSWE numbers average pass@1 over several attempts
per task, and the count differs between reports: set `eval.repeats` to that of the report compared against.

The two smoke tasks run apart from the baseline's run and trials, as SWE-bench Verified's do:

```bash
hermit eval --config examples/deepswe/baseline/<p>.yaml --adapter none data.test=../utils/splits/smoke.txt \
  trainer.run_name=<p>-smoke environment.harbor.jobs_dir=~/.cache/hermit/harbor/jobs/deepswe-<p>-smoke
```

## Transfer

The same config tests an adapter trained elsewhere, frozen, as [SWE-bench Verified](../swebench_verified/README.md)
does with Terminal-Bench 2.0's final AHE adapter and AHE's seed:

```bash
hermit eval --config examples/deepswe/baseline/codex.yaml --adapter "$PWD/examples/terminal_bench_2_0/ahe_adapter/runs/ahe-final-codex"
hermit eval --config examples/deepswe/baseline/codex.yaml --adapter "$PWD/hermit/adapter/templates/ahe"
```

The first tests the evolved adapter, the second AHE's seed (the template's own adapter), each in its own
`runs/codex-baseline/eval/<directory name>/` (`ahe-final-codex/`, `ahe/`). The Claude Code config takes
`ahe-final-claude`.

## Known limits

- DeepSWE recommends its own runner, Pier; its tasks are Harbor's format and run here on Harbor 0.25.0, whose separate
  verifier and collect commands they need.
- A task's container gets 2 CPUs and 8 GB, and its verifier as much again while it runs: the configs run 4 tasks at a
  time.
- The agent's phase reaches its model's hosts alone, an allowlist that Harbor's local Docker environment enforces with
  its egress control (an nftables sidecar). Harbor turns that on only after a probe container, given 30 s (its image,
  `alpine` from Docker Hub, pulled within them when it is not here), finds the host's kernel able to
  (`CONFIG_NFT_FIB_INET`, or no `/proc/config.gz` to tell). Where the probe fails (a kernel without it, or a Docker
  daemon too busy to start a container in 30 s), no task's environment starts ("cannot change network policy after
  start") and every trial ends as infra.

## Results

The smoke (the command in [Baseline](#baseline), `codex.yaml`, no adapter): both tasks
scored (no infra, no error), 0 of 2 resolved. Codex committed its work on a branch of its own, as the instruction asks,
and its patch applied in the verifier's container; DeepSWE's all-or-nothing reward scores each 0 (on `mashumaro` it
made every test it had to make pass pass and broke one it had to keep passing).

| Task | Agent's time | Tokens | Tests it must make pass | Tests it must keep passing | Reward |
|---|---|---|---|---|---|
| `mashumaro-flattened-dataclass-fields` (Python) | 316 s | 1,386K | 66 / 66 | 30,013 / 30,014 | 0 |
| `tengo-callable-instance-isolation` (Go) | 526 s | 3,395K | 4 / 23 | 122 / 122 | 0 |

The full runs: not run yet.

| Acting agent | No adapter | AHE's seed | AHE's final adapter from Terminal-Bench 2.0 |
|---|---|---|---|
| Codex, GPT-5.6-Luna | | | |
| Claude Code, Claude Haiku 5.5 | | | |
