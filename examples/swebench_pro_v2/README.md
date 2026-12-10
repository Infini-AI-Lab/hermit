# SWE-bench Pro V2

[SWE-bench Pro V2](https://github.com/scaleapi/SWE-bench_Pro-os/tree/main/v2) through Harbor: the validated public
split of SWE-bench Pro, 642 tasks of 11 repositories in Go, Python, JavaScript and TypeScript, each in its own container
with the repository at the task's base commit, scored 1 when the tests the change must make pass, and those it must
keep passing, pass, else 0. The task set is the release's own Harbor task directories (`v2/tasks/` at tag `v2.0.0`,
commit `66f9276`), locked in `utils/dataset.lock`, and graded under the release's locked protocol. Nothing trains here:
as for [SWE-bench Verified](../swebench_verified/), the protocol is a transfer, a frozen adapter evolved elsewhere tested
on all 642 tasks against the same acting agent with no adapter.

| Folder | What it runs |
|---|---|
| `utils/benchmark.yaml` | the task set and the settings every config shares: each task's own 3,000 s, no network for the agent but its model's, the disk gate, each image removed after its task |
| `utils/registry.json` | where the tasks are: each one's directory in the release's repository at its commit (they are in no Harbor registry) |
| `utils/patches.py` | the locked protocol in the tasks: the agent's change collected as `model.patch`, graded in a fresh container |
| `utils/judge.py` | the verifier's reward as the score; a change that could not be collected is no score |
| `baseline/` | `codex.yaml`, `claude.yaml`: `hermit eval` on the 642 tasks, with no adapter or with an adapter directory |

Each config comes twice: Codex with GPT-5.6-Luna on a ChatGPT login, and Claude Code with Claude Haiku 5.5 on a Claude
subscription, both at medium effort. [Run the Harbor benchmarks](../README.md#harbor-benchmarks) says what a machine
needs and how to switch to another model or CLI.

## Prepare

```bash
python -m hermit.harbor.dataset prepare examples/swebench_pro_v2/utils/benchmark.yaml
```

It downloads the 642 task directories (30 MB) through Harbor from `registry.json`, runs `patches.py` on them, checks
them against the lock, and writes `utils/tasks.jsonl` (one row per task, and the smoke rows
`instance_flipt-io__flipt-518ec324...#0`, a Go task, and `instance_qutebrowser__qutebrowser-6b320dc1...#0`, a Python
one), `utils/splits/` (`test.txt`: all 642) and `utils/image_sizes.json` (each image's size read from GHCR, a few minutes on
every prepare). Each task's image is pulled from
`ghcr.io/scaleapi/swe-bench_pro-v2:<instance id>` (anonymously) when its trial starts and removed after it: 0.5 to 6.5 GB
compressed each, about 1 TB for the 642. `utils/splits/hard51.txt` is the release's HARD-51 subset
(`v2/hard51_ids.txt`): the 51 tasks at least two of five model families failed, on which scores separate frontier
models far better than on the full set.

## The locked protocol

The release's tasks run their verifier in the container the agent worked in; its README asks for a stricter protocol
and reports the re-graded number: the agent's phase offline but for its model, a 50-minute budget, and "the verifier
never runs in the agent's sandbox": the agent's `git diff` is captured and re-graded on a pristine image (its
`patch_replay` agent, a second Harbor job). Here that is in the tasks themselves, one trial each, with Harbor's own
separate verifier (`utils/patches.py`, run by prepare and recorded in the lock):

- once the agent stopped, a `[[verifier.collect]]` command in its container writes its change of the repository as
  `/logs/artifacts/model.patch`: the release's capture (`git add -A`, the index's diff), taken against the commit the
  repository stood at before the agent first moved HEAD, so work it committed counts too, binary files included (no
  color, external diff or text conversion and the a/ b/ prefixes, whatever the repository's configuration says, and
  the agent's fsmonitor not run), and without the
  files Hermit's deployment of the adapter puts there (`hermit/`, `AGENTS.md`, `CLAUDE.md`, `.codex/`, `.claude/`,
  `.mcp.json`, `.hermit-deploy.json`, the hooks' `.hermit-hooks/`, `tool-calls.jsonl`; no task's reference or test
  patch touches them), so that every arm is graded on the agent's change alone;
- the verifier runs in a fresh container of the task's image (`environment_mode = "separate"`), which gets the whole
  `/logs/artifacts` folder (the patch, its base commit `model.base` and `collect-failed`, which the apply step reads),
  applies the patch as `patch_replay` does and runs the release's verifier unchanged;
- a change that could not be collected (no repository, a reflog whose first entry names no commit, a git step that
  failed, or a capture cut off at Harbor's 300 s, the container stopped under it) is not graded: `collect-failed` stands
  in place of the patch until the patch is whole, the verifier writes `collect_failed` in its `reward.json` (as it does
  when no patch arrived at all, or one against another commit than the fresh container's HEAD), and `utils/judge.py`
  records the trial as no score, which `python -m hermit.harbor.report` counts as infra, apart from the trials its
  pass@1 is over; such a trial is not run again. Harbor runs collect commands best-effort, so the failure travels
  through the verifier rather than the trial's status. The release's capture writes an empty patch instead, graded 0:
  here a repository the agent removed, or a reflog it rewrote, is no score rather than its 0.

The task's `[agent] network_mode = "no-network"` is the release's; Hermit lets the session reach its model's hosts
alone. The budget is each task's own 3,000 s.

## Baseline

```bash
hermit eval --config examples/swebench_pro_v2/baseline/codex.yaml --adapter none
```

642 trials, once each. The resolve rate is the `pass_at_1` of `python -m hermit.harbor.report` on the eval's folder
(`examples/swebench_pro_v2/baseline/runs/codex-baseline/eval/none/`), over the trials that are the agent's result; the
summary's `mean_score` counts an infra trial as 0. For HARD-51 alone, add `data.test=../utils/splits/hard51.txt
trainer.run_name=codex-hard51`.

The two smoke tasks run apart from the baseline's run and trials, as SWE-bench Verified's do:

```bash
hermit eval --config examples/swebench_pro_v2/baseline/<p>.yaml --adapter none data.test=../utils/splits/smoke.txt \
  trainer.run_name=<p>-smoke environment.harbor.jobs_dir=~/.cache/hermit/harbor/jobs/swebpro-<p>-smoke
```

## Transfer

The same config tests an adapter trained elsewhere, frozen, as [SWE-bench Verified](../swebench_verified/README.md)
does with Terminal-Bench 2.0's final AHE adapter and AHE's seed:

```bash
hermit eval --config examples/swebench_pro_v2/baseline/codex.yaml --adapter "$PWD/examples/terminal_bench_2_0/ahe_adapter/runs/ahe-final-codex"
hermit eval --config examples/swebench_pro_v2/baseline/codex.yaml --adapter "$PWD/hermit/adapter/templates/ahe"
```

## Known limits

- The release's own numbers are of its locked agents (Claude Code, Codex and mini-swe-agent wrapped to capture the
  patch, in Modal sandboxes); Hermit's agents run the same tasks under the same grading (but for the differences in
  [The locked protocol](#the-locked-protocol)) but are Hermit's, in local
  Docker. Compare arms run here with each other.
- A few Go tasks fetch modules while their tests run; the verifier's container keeps the public network, as the
  release's does.
- A file the agent creates that the repository's `.gitignore` ignores is not in its change (the release's capture is
  the same).
- Once the agent stopped, Harbor gives its container the task's public network back for the capture (the release
  captures inside the agent's offline phase): what the session left in its container, where it was root (a process
  still running, a git filter set up for the repository, a program the capture runs, git included), could reach the
  network while the change is collected.

## Results

The smoke (the 2 smoke tasks, `codex.yaml`, on `14c7830`, whose `patches.py` and lock are those here, with that
machine's Codex 0.172.0 mounted as `agent.codex.bin`: Harbor's own install of the CLI ran past its 1,200 s setup limit
there): both arms resolved both tasks, with no infra and no error, and the collected patches held each task's source
fix and test only, never Hermit's deployment:

| Task | No adapter: agent's time, tokens, reward | AHE's seed: agent's time, tokens, reward |
|---|---|---|
| `flipt-518ec324` (Go, Debian 12) | 69 s, 135K, 1 | 119 s, 213K, 1 |
| `qutebrowser-6b320dc1` (Python, Debian 12) | 163 s, 326K, 1 | 171 s, 432K, 1 |

The same way, an Alpine task and an Ubuntu 20.04 one (no adapter): `navidrome-66b74c81` (Go, Alpine) 162 s, 644K, 1;
`ansible-3db08adb` (Python, Ubuntu 20.04) 106 s, 182K, 1. The PR's first smoke, before the review's changes to the
collect command and the apply step, ran the configs as written (Harbor installing Codex) and resolved the 2 smoke tasks
too.

The full runs: not run yet.

| Acting agent | No adapter | AHE's seed | AHE's final adapter from Terminal-Bench 2.0 |
|---|---|---|---|
| Codex, GPT-5.6-Luna | | | |
| Claude Code, Claude Haiku 5.5 | | | |
