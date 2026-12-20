# Tencent WorkBuddy Bench in Hermit

[Issue 153](https://github.com/Infini-AI-Lab/hermit/issues/153) ·
[Evaluation framework](https://github.com/Tencent/workbuddy-bench/tree/a4ef69ca0615a40b442c8f162361ab504b51bc4f) ·
[Data](https://huggingface.co/datasets/tencent/workbuddy-bench/tree/f68c599c075349ba947b4f3fc3fec5232b0e5bd1)

Code, Office and Web use Harbor environments and Tencent's CompositeVerifier. Security adds **all 60 tasks** with
Harbor environments and each task's native deterministic scorer: 51 single-step tasks and nine two-step tasks
declared with `[[steps]]` and run in one environment in order. See [validation](VALIDATION.md) for the measured
coverage and remaining limitations.
The Web and Office verifier requires a job-scoped proxy in verifier.env via WORKBUDDY_VERIFIER_LLM_BASE_URL,
WORKBUDDY_VERIFIER_LLM_MODEL and WORKBUDDY_VERIFIER_LLM_API_KEY. Only use a non-secret model alias as the proxy
key. Keep real credentials on the proxy, outside the run and its logs. These example configs do not supply a proxy.
The [Security view](security/README.md) covers the complete 60-task release without a model judge. Review
[Tencent's license](https://github.com/Tencent/workbuddy-bench/blob/main/LICENSE)
including its EU restriction and third-party terms. The release stays outside this checkout.

## Setup

Use Python 3.13, Docker and an installed Hermit checkout. Run from the repository root.
Run the Docker client as the same account as Hermit, so transferred verifier files have the correct owner.
Create a dedicated Harbor environment. Tencent's uv project pins Harbor 0.18.0. Here pip installs the judge package
with Hermit's Harbor 0.25.0. The plugin executes Python on the driver host. Use a trusted, isolated evaluation machine,
review the pinned source and dataset first, and never substitute an untrusted plugin.

```sh
H="$HOME/.cache/hermit/wb-harbor"
python3.13 -m venv "$H"
"$H/bin/python" -m pip install harbor==0.25.0 'git+https://github.com/Tencent/workbuddy-bench.git@a4ef69ca0615a40b442c8f162361ab504b51bc4f'
W=examples/workbuddy_bench
"$H/bin/python" -m pip install "$W/utils/bridge"
python "$W/utils/prepare.py" code
python "$W/utils/grouped.py"
```

The preparer fetches one pinned archive, verifies SHA-256 and extracts only the outer archive.
Use `--archive /path/to/wb-bench-code-v1.0.tar.gz` for a local copy or
`--cache /parent/of/wb-bench-code-v1.0` to reuse a pristine extracted release. Re-run before evaluation
to check the task lock and the contents of dataset.toml and shared/ again. Keep the Code/Office/Web tree intact.
The same commands with `office`, `web` or `security` prepare their data. Run grouped.py only for Code.
`security` verifies the Security archive, its shared metadata and every task, then extracts all 60 tasks.

For an API service, use an existing [model backend](../../docs/guides/model-backends.md) and replace
agent.model with its backend/model reference, without a subscription login. The Linux validation used
an API backend for gpt-6-luna and a read-only mount of Codex 0.178.0. A shared Docker server whose default
address pools are exhausted needs an explicit, distinct subnet for each task, supplied by a Compose overlay.

Each subset also has `baseline/opencode.yaml`, pinned to OpenCode 2.2.6 with an API model reference and no login.
Download `opencode-linux-x64.tar.gz` from the [official release](https://github.com/anomalyco/opencode/releases/tag/v2.2.6),
verify SHA-256 `08bb21d6326ce740d91cce7ebe88a6536933f6e1e30353b91a06b01f25da306c`, and extract the binary
to a directory outside the checkout. Set `WORKBUDDY_OPENCODE_DIR` to that directory; the config mounts it read-only
at `/opt/hermit-opencode`. Harbor 0.25's native npm installer targets 1.x and cannot install this 2.2 release.
An already provisioned image can instead supply the binary path through `agent.opencode.bin`.
The shared Base Agent checks the remote version, stages its isolated HOME/XDG configuration,
passes the prompt on stdin and collects the event stream and session database for usage accounting. OpenCode's
adapter context and skills are deployed in the task workspace, retaining any AGENTS.md already in the image.
Remote adapter tools remain unsupported. If a timeout prevents retrieval of the database, usage includes only
the calls reported by the stream and can omit compactions. Set the model backend to your service before running.

For Web, prepare also generates a browser build overlay under web/utils/runtime, which its benchmark.yaml uses.
Its unpinned Playwright driver now needs libatomic1 before the browser installer can run. All 70 task files stay
unchanged. The generated manifest records the source and adjusted Dockerfile hashes. Keep it with the protocol.
The same overlay can be generated separately for a custom run.

```sh
python "$W/utils/web_runtime.py" "$HOME/.cache/hermit/workbuddy/wb-bench-web-v1.0" /path/to/web-runtime
```

## Web and Office judge reliability

Set the three verifier variables above in `environment.harbor.verifier.env` on the run config. Keep the
judge route separate from the actor. Use a shared request limit at the proxy when several tasks or roles
use the same provider quota. Start with one in-flight request, including streamed responses. The example
agent concurrency of one only limits a single run. Honor HTTP 429 backoff before a response starts and
avoid retrying partial streams as new judgments.

The bridge checks Web stage completion, planned rubric counts, verdict parsing and individual judgments. An automatic
`Not submitted` failure is missing evidence, even when the judge process exits zero. Office requires an
applied weighted merge with the score of a complete set of binary model judgments. A rule-only fallback
or rubric API error invalidates that trial. Genuine scored failures still count. Native build errors keep
their review flag. Check the run's error count before using its mean, since Hermit can log placeholder
zeros on failed trials.

For a judge outage, keep the original report. Verify the frozen workspace hash, replay only missing
judgments with the same judge protocol, and retain the first valid verdict per item regardless of score.
Report any derived mean separately from the original run. See [validation](VALIDATION.md).

## Code

The release's test.sh exits 64. Harbor 0.25 selects the verifier from the **trial** configuration.
Setting verifier.import_path in utils/benchmark.yaml keeps the task files unchanged. The bridge explicitly
retrieves score files after the script and rejects judge_error even if the numeric payload is zero. Hermit deploys the CLI,
Harbor runs Tencent's plugin after the session, and the judge forwards only a scalar reward in learning feedback.
Raw verifier feedback, counters and host paths are removed from pipeline_extra before the Trainer records it.
The bridge also restores compatible verifier dependencies for two Code tasks and the missing pre-injection patch
snapshot for affected tests ([Tencent issue 31](https://github.com/Tencent/workbuddy-bench/issues/31)).
These explicit compatibility repairs run after acting; they do not edit submitted patches or test assertions.
Treat missing or out-of-range rewards as unscored. A numeric zero returned by Tencent may still represent a
grading error. Inspect the private diagnostics before accepting an experiment. Never send these logs to the learner.
Also check outcome.status and the agent's completed model turn. A CLI that fails before acting can still leave
a workspace which Tencent grades. Such a trial does not validate the integration, even if its summary says no errors.

All 80 tasks request 2 CPUs, 4096 MB RAM, 10240 MB disk, public networking, 600 seconds to build, 1800 for
the agent and 600 for verification. Hermit's own delivery margin and shorter run caps can reduce usable time.
Start with concurrency one. The image installs x64 Node.js. Prefer a Linux x86-64 host with bubblewrap.
Use Codex with a ChatGPT login or Claude with its own subscription. Model availability depends on the account.

All subsets set `environment.harbor.agent_timeout_sec: null` and keep Hermit's default `agent.timeout_min: null`, so
Harbor applies each task's (or step's) `task.toml` timeout, minus Hermit's delivery margin (`min(60 s, 10%)`) so logs
are retrieved before Harbor ends the phase. Code, Office and Web request two CPUs and public networking; Security
applies each task's own `task.toml` network policy (mostly PyPI allowlist for the agent, no network for the verifier).
Docker storage quota support depends on the host. Inspect the effective container configuration on a new backend.

| Subset | Agent minutes | Verifier minutes | Build minutes | Memory MB | Storage MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Code | 30 | 10 | 10 | 4096 | 10240 |
| Web | 90 | 20 or 30 | 20 | 6144 | 20480 |
| Office | 30 or 40 | 30 | 5 | 4096 | 10240 |
| Security | 30–90 (steps: 5–60) | 1–15 (steps: 5–10) | 5–30 | 2048–8192 | 4096–12288 |

```sh
hermit eval --config "$W/code/baseline/codex.yaml" --adapter none environment.harbor.harbor="$H/bin/harbor" data.test=../utils/splits/smoke.txt trainer.run_name=smoke
```

Smoke covers script_verifier, pytest_injected and repo_understanding on three training tasks. For a full
descriptive baseline omit the split override and use a new run name. All 80 include training and validation.
Never use that aggregate as the held-out score of a learned adapter. Keep per-run data private.
Use a fresh run name for each new experiment to avoid replacing results.

## Security

The complete Security v1.0 set has 60 tasks across six domains: 51 single-step tasks and nine tasks whose
`task.toml` declares `[[steps]]` (two steps each: `find-vuln` then `poc-verify`, or `unpack` then `analyze`).
Each task's `tests/test.sh` (or each step's `steps/<name>/tests/test.sh`) writes its own numeric reward; there is
no CompositeVerifier, no LLM judge and no judge key. Task files stay unchanged. The preparer checks the archive's
SHA-256, the files outside `tasks/` and every task's lock, then extracts the whole release. The seed-42 partition is
12/6/42 tasks (69 rows because each two-step task contributes two rows).

For a two-step task, Hermit's Harbor environment runs both steps in **one** environment in order, with each step's
own instruction, agent/verifier timeout, user, network policy and native verifier. The rows are
`<task>:<step>`; a step's reward is its own verifier's reward. Harbor's `min_reward` gate ends the remaining steps
when a step falls below it, and those later rows are scored zero, not infra. A step called on its own through an
Evolver's `run_agent` has no turn in such a stream and ends as `stream_order` (unscored).
Hermit therefore reports 69 Security rows, not 60 task-level scores; group `<task>:<step>` rows when comparing
with WorkBuddy's per-task aggregate.

```sh
python "$W/utils/prepare.py" security
hermit eval --config "$W/security/baseline/codex.yaml" --adapter none \
  environment.harbor.harbor="$H/bin/harbor" data.test=../utils/splits/smoke.txt trainer.run_name=security-smoke
```

The smoke task is `windows-dll-proxy-investigation`, a reviewed single-step incident-log task. For a full
descriptive baseline omit the split override; all 60 tasks then run, including the 9 two-step tasks. The tasks keep
their declared limits: most actor phases allow only PyPI hosts, verifiers have no network, some images build
x86-64 binaries and several malware tasks request 8 GB of memory. Run a full baseline on a Linux x86-64 host with
enough RAM and cache Harbor's Docker egress controller and kernel-probe images first.

Task-declared agent users are kept; tasks that declare none run as the image's default user. The official
WorkBuddy runner injects its own `dev` agent user and `root` verifier user at preparation time; Hermit does not
rewrite task files for that, so this view is the release's task files as published. Keep the verifier's network
and user as declared.

## Learning

The proposed seed 42 split is 16/8/56 for Code, 10/5/35 for Office, 14/7/49 for Web.
These are Hermit experiments, not official release splits. The two-epoch Code example starts from an empty prompt,
uses training trajectories for SkillOpt updates and gates candidates on validation mean reward. A Linux sandbox
is required for this configuration. Review model quota before starting.

```sh
hermit train --config "$W/code/skillopt/run.yaml" environment.harbor.harbor="$H/bin/harbor"
hermit eval --config "$W/code/skillopt/run.yaml" --adapter root environment.harbor.harbor="$H/bin/harbor"
hermit eval --config "$W/code/skillopt/run.yaml" --adapter final environment.harbor.harbor="$H/bin/harbor"
```

For a separate repository-grouped experiment use repo_train.txt, repo_val.txt and repo_test.txt together and
a fresh trainer.run_name and trainer.tree_dir. The grouping uses the lower-case last component of metadata.repo,
conservatively merging bare and qualified names. It does not prove independence between unrelated names.

For an additional validation audit evaluate root and a candidate on the same validation IDs under identical budgets,
then run `python examples/workbuddy_bench/utils/compare.py BEFORE/results.jsonl AFTER/results.jsonl VALIDATION.txt`.
The audit rejects failed, duplicated or unpaired records and reports per-task regressions, lost full-credit trials,
total tokens and task time. Review build_error cases flagged in review_build before selecting a candidate.
Earlier logs without the flag require manual inspection of the private reports.
It is diagnostic and does not change SkillOpt's gate. Re-check regressions across repeated runs before attributing
them to a prompt change. Keep the test split closed during selection.

The all-task baseline exposes the entire release. Its tasks therefore cannot serve as an unseen confirmation set
for harness changes chosen after reviewing this run. The grouped split is a diagnostic partition, not a newly unseen
dataset. Use a separate, prospectively frozen task set for a future generalization claim.
See [learning-loop findings](HARNESS.md) for implemented safeguards, the candidate’s unscored validation and follow-up
experiments that would be needed to establish an improvement.

## Tests

```sh
python -m pytest examples/workbuddy_bench/utils/tests tests/core/test_harbor_examples.py -q
```
