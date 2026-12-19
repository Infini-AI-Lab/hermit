# WorkBuddy validation

Validated on 2026-12-19 against Hermit `77b8102`, Tencent framework
`a4ef69ca0615a40b442c8f162361ab504b51bc4f`, HF dataset
`f68c599c075349ba947b4f3fc3fec5232b0e5bd1`, Python 3.13 and Harbor 0.25.0.
Development began on macOS arm64 with Docker Desktop and continued on Linux x86-64 with Docker and bubblewrap.
The macOS adapter render used `sandbox.enforce=best_effort`; Linux learning used required isolation.

## Full-release baseline

Both the acting model and the configured Office/Web judge were `gpt-6-luna`. The actor used Codex 0.178.0,
medium effort, no adapter and one accepted attempt per task. Codex was mounted read-only in task containers.
The judge selection differs from an unspecified paper judge: these are integration results, not reproduced paper
baselines. Each subset's mean is the arithmetic mean of its native fractional rewards, not pass@1.

| Subset | Accepted tasks | Mean native reward | Status |
| --- | ---: | ---: | --- |
| Code | 80 / 80 | 0.71327125 | Original sessions and verifier rewards matched |
| Office | 50 / 50 | 0.74118 | Original sessions, rewards and weighted merges checked |
| Web | 70 / 70 | 0.46714286 | Original sessions, rewards and required model-judge stages checked |

All three baseline configs deliberately name `splits/all.txt`. These full-release averages include the configured
training and validation tasks. They are not held-out evaluations of learned adapters. Inspecting these outcomes
also prevents treating these tasks as an unseen confirmation set for later harness selection.

Acceptance requires a normal agent exit, a completed model turn with reported usage, a scored Hermit outcome,
a finite reward in [0,1] and its original Tencent report. Session IDs match the original trial; Tencent's saved
reward, Harbor payload and Hermit score agree. Office weighted merges are independently recomputed. For Web,
every required LLM and agent-judge stage must complete successfully.

These checks establish numerical agreement and execution provenance. They do not independently validate every
grader rule or diagnose every evaluator exception. A later audit flagged an Office notification task with
`evaluator_runtime_error`; its published zero remains unchanged pending artifact/schema review.

Every attempt remains in private records. Select the earliest-started valid attempt, never the highest score.
Office needed 21 failed pre-agent attempts (all zero acting tokens); an early retry overlap also produced two
additional valid attempts. Their original chronologically first valid results were retained. Code has three
explicit derived regrades of frozen artifacts; the incompatible original grading records remain intact. Regrading
adds no actor calls or actor tokens. Raw trajectories, private reports and dataset contents are not committed.
Before the three disclosed compatibility regrades, the original Code grading records averaged 0.6961875.
The reported 0.71327125 uses the same model submissions with those grading failures corrected.

## Compatibility repairs and grading failures

The release's 80 Code `tests/test.sh` files exit 64. Harbor 0.25 needs the verifier's import path on the trial
configuration; a task-level import alone used that placeholder. Tencent's plugin also needs the whole release
beside `tasks/`, not just individual task directories. The preparer checks archive, task and shared-verifier hashes.

An explicit full verifier-directory transfer fixes missing intermediate evidence, including Web's raw score and
browser report. Without it Tencent could produce `judge_error` alongside numeric zero. The bridge refuses that
status and nonzero required Web model-judge stages. The example judge forwards a scalar reward and removes private
feedback, counters, exceptions and host paths from `pipeline_extra` before the Trainer writes learning records. These safeguards do not prevent SkillOpt from consuming a failed
validation result as zero at its separate gate boundary, as the later learning-step audit found.

The original task files remain unchanged. The Web build overlay adds `libatomic1`, Debian HTTPS and download
retries; its manifest records source/runtime hashes. Three Code compatibility regrades preserve the exact frozen
submitted patch and leave test assertions unchanged:

- Black's new pytest deprecation prevented collection. The verifier pins pytest 8.3.4 and pytest-xdist 3.6.1 after
  acting. In fresh containers the published reference patch scored 1.0 and the frozen model patch scored 0.1667.
- The legacy FastAPI task's unbounded dependencies also prevented collection. The verifier restores pytest 7.4.4,
  anyio 3.7.1 and trio 0.22.2, within its original test-dependency setting. It also writes the missing pre-injection
  snapshot required by the published tests. Reference and frozen model patches both scored 1.0.
- The signer-fallback task also required that snapshot. Its frozen model patch scored 0.4 after the repair. The
  published reference patch did not apply cleanly to this release; no reference score is claimed for it.

The snapshot omission and FastAPI dependency failure are already documented in
[Tencent issue 31 and its patch](https://github.com/Tencent/workbuddy-bench/blob/a4ef69ca0615a40b442c8f162361ab504b51bc4f/scripts/dataset/patches/README.md).
This bridge implements the snapshot behavior at execution time and pins verifier dependencies for the two affected
Code tasks. These are explicit repairs to the pinned protocol, not a claim of bit-identical execution of the
unmodified release. Original and replay-captured patch SHA-256 values were checked for every derived regrade.

One remaining Code `build_error` comes from an encoding/header compatibility mismatch. The saved actor output
contains `account_id` prefixed with a UTF-8 BOM. The published verifier reads plain UTF-8, so its parsed header
is `\ufeffaccount_id` and exact-key lookup fails. A standard-library round-trip reproduces this from the saved
output. The previous description as an omitted identifier was imprecise. The original zero remains unchanged
and flagged `review_build`; no replacement task score is claimed. Do not exclude or rerun all `build_error`
records indiscriminately.

## Model route and isolation

The service accepted image input. Sending an actor credential to the judge endpoint returned 403, and no
`WORKBUDDY_VERIFIER_LLM_*` variables were present in the agent container's persistent environment. Provider
credentials stayed on the model-service host; containers received temporary proxy credentials. These checks
establish the tested route separation, not protection against every possible malicious workload.

Agents run in Harbor containers and the SkillOpt learner uses Hermit's required bubblewrap sandbox. All four
learner/model launch probes passed. Tencent's trusted driver-side plugin builds the grading plan and launches
its commands through the Harbor environment; the example's host judge only reads and sanitizes the resulting
verdict. This contribution changes no core sandbox or agent execution layer.

## Learning-loop checks

A real Linux SkillOpt step used two Code training tasks and one validation task. Train rewards were
0.9 and 0.7692. The initial adapter had a valid validation reward of 0.9091. A subsequent audit of the saved
`run_agent` records found that candidate validation returned `judge_error` with `outcome.status=infra` and
`failure_cause=sandbox_failed`. SkillOpt consumed its placeholder zero, cached it and rejected the candidate.
Analysis, candidate generation and the decision path executed under required isolation, but the candidate has
no valid validation measurement. This run does not verify a reliable performance comparison or an inferior
candidate. The earlier description of a completed validation gate was too strong. A deterministic replay of
`SkillOptEvolver._validate` with the saved failed result reproduces the zero and cache behavior without model calls.
The shipped two-epoch learning configuration remains unexecuted.

An earlier macOS three-task Code smoke averaged 0.3923 with no infrastructure error. A separate two-validation-task
self-check pilot was noisy across two reversed-order rounds and used about 60% more acting tokens. It does not
justify adopting that prompt. See [learning-loop findings](HARNESS.md).

## Automated checks

From the repository root:

```sh
python -m pytest examples/workbuddy_bench/utils/tests tests/core/test_harbor_examples.py -q
```

- 154 passed on macOS. The example includes 31 tests; the remaining 123 exercise upstream Harbor examples.
- These tests plus the three earlier macOS platform failures passed on Linux: 157 passed.
- Linux optimizer tests: 7 passed, 3 skipped because optional dependencies were unavailable.
- The offline first-training `hermit check`, `train` and `eval --adapter final` completed; the adapter changed and
  its two test tasks scored 1.0.
- `bash docs/build.sh` passed with warnings treated as errors. `git diff --check` passed.
- A broader Linux core run stopped at five failures after 954 passed and 128 skipped. All five reproduced on a
  clean `77b8102` archive: a hardcoded `/nonexistent/backends.yaml` permission error, an optional RRSI dependency,
  and three host-proxy tests. This is not a passing full-suite result. Earlier macOS core testing also stopped at
  platform failures; the three targeted platform checks subsequently passed on Linux.

Still unverified: identical-artifact replay under upstream Harbor 0.18, Claude Code execution, and the complete
shipped multi-epoch SkillOpt run. Slides are outside this integration. No benchmark improvement, cross-model
ranking or paper-baseline equivalence is claimed. The complete Security view and multi-step Harbor support are
validated in the last section.

## Follow-up: remote OpenCode and validation failure handling

OpenCode now runs through the same Base Agent/acting-agent path in a Harbor environment. The configs mount the
official OpenCode 2.2.6 release binary read-only. Its Linux x64 archive was checked against the release SHA-256
`08bb21d6326ce740d91cce7ebe88a6536933f6e1e30353b91a06b01f25da306c`.
Harbor 0.25's native npm installer does not provide that release, so the integration requires a provisioned binary
and checks its version before starting. The remote path also preserves image context and accounts for compactions
when the session database can be retrieved. A missing database leaves stream-only usage, not a zero-filled total.

- Real Linux OpenCode / `gpt-6-luna`, medium effort, no adapter: one Code smoke task, native reward **0.5**, zero
  infrastructure errors. This is a runtime smoke, not an OpenCode benchmark baseline. Pricing was not configured,
  so cost remains unknown.
- Real OpenCode CLI against the scripted loopback model: **4 passed**, covering model/tools, acting-adapter tools,
  sandbox execution and compaction accounting. These tests use no paid provider.
- The earlier native-installer download failure and the version-format rejection were retained as failed attempts.
  Neither is treated as a scored zero. The completed smoke uses a fresh run identity.
- The repaired SkillOpt gate re-evaluated the **frozen historical initial and candidate instructions** on the same
  single validation task with matching resource caps and separate, explicit Docker subnets. Both scored validly:
  initial **0.8182**, candidate **0.9091**; the soft-score gate returned `accept_new_best` and cached two valid
  scores. No new candidate generation or test-split evaluation was performed. The historical initial run scored
  0.9091; this variation and the one-task sample rule out a general efficacy conclusion.
- Regression tests reproduce invalid-batch caching before the fix, preserve genuine zero scores, permit a fresh
  attempt after a failed batch and exercise the actual Trainer failure path. A broken verifier now fails that
  step without recording a performance rejection or promoting the candidate.

The earlier ten-task Security triage view is now the **complete 60-task view** below; the ten-task Linux smoke
records and the separate split's history are retained here, while the view itself no longer has an allowlist.

- One real Linux Codex / `gpt-6-luna` native-scorer smoke completed with reward **0.8144** and **zero infrastructure
  errors**. The two earlier pre-agent setup failures are retained and are not scored attempts.
- The backend's fixed kernel-probe image and unmodified, content-hashed Harbor egress-controller image were
  cached before the completed run. The controller was built from Harbor 0.25's original context and pinned base
  digest, then transferred to Linux; no task or network-policy file was modified. This avoids the worker's failing
  public image mirror without replacing the isolation mechanism.
- A separate diagnostic made **no model calls**: an endpoint reachable from the host was blocked in the task's
  allowlist phase while PyPI returned 200; after invoking the native controller's `deny-all` command, both were
  blocked. Its empty submission and reward are excluded from the solver baseline.

Follow-up regression checks:

- Linux `python -m pytest tests examples -q --tb=short --maxfail=8`: **2353 passed, 257 skipped, 7 failed**.
  All seven failing test IDs fail again on an unmodified `77b8102` archive in the same environment: the fixed-path
  permission test, missing optional RRSI/Harness2 dependencies, and three host-proxy tests. This is not a passing
  full-suite result.
- `python -m pytest --changed --collect-only -q` selected **2613 tests** locally. Shared Base Agent/acting changes
  select every method group. Platform/dependency differences affect collection counts across machines.
- Updated example/optimizer checks: **57 passed, 3 skipped** on macOS; the new remote OpenCode checks also passed.
- Final focused regressions: **59 passed, 4 skipped**; the skips require a local OpenCode binary and are covered
  separately by the four real-CLI tests on Linux.
- The offline first-training check/train/eval completed two training steps and scored **1.0 on two test tasks**,
  zero model cost. On macOS this used `best_effort` confinement and is only a functional development check.
- Documentation build and `git diff --check` passed. The post-publication independent review is pending.

Claude Code's real-provider path remains unverified: the available model service returned HTTP 403 to standard
Messages-API probes with both API-key and Bearer authentication. No protocol conversion or substitute baseline was
used. An authorized Messages endpoint or Claude login is required for that check.

## Follow-up: complete Security v1.0 and multi-step Harbor tasks

Validated on 2026-12-20 with Hermit `e170c26` plus this change, Tencent framework
`a4ef69ca0615a40b442c8f162361ab504b51bc4f`, HF dataset
`f68c599c075349ba947b4f3fc3fec5232b0e5bd1`, Python 3.13 and Harbor 0.25.0 on macOS arm64 (Docker Desktop,
8 GB RAM, x86-64 images under Rosetta).

The Security view now covers **all 60 tasks**: 51 single-step and 9 two-step tasks declared with `[[steps]]`.
Task files are byte-for-byte unchanged, there is no CompositeVerifier and no model judge. `prepare.py security`
checks the archive SHA-256 `f615f55b2ce68294eca6bef658d3a135978ca1e7f00b8e712292a2738f79c3f3`,
the shared metadata digest `e2c3861098eae0b7adbf4e00733d3fa464c5b8c222d234c01d906b5255d4edc0` and every
task lock, extracts the whole release and writes the seed-42 split: 12/6/42 tasks, 69 rows. The smoke task is
`windows-dll-proxy-investigation`.

Framework changes for the two-step tasks: Harbor's `MultiStepTrial` now runs through Hermit's bridge. The driver
accepts `[[steps]]`, keeps one environment open across steps, ends each step's agent phase and runs its verifier
before the next step's agent phase, and returns the next step's instruction, workspace, user, network policy,
timeouts and verifier mode. `HarborEnvironment.advance` applies the next phase; `run_tasks` groups
`<task>:<step>` rows into one stream in step order, judges each row by its own step's verifier verdict, keeps
Harbor's `min_reward` gate (unreached later rows score zero, not infra), retries infra whole-stream, and never
splits a stream in Trainer chunks. A step row called on its own through `run_agent` ends `stream_order` and is
unscored. Tests cover the fake-driver step protocol, stream grouping, the gate's zero, incomplete-stream refusal,
Trainer chunking and a real Harbor two-step task of the test's own.

Native reference-solution (Harbor oracle) runs, score 1.0 each, verified the original environment build and
native reward file: `agent-to-agent-injection`, `bb-bin-stack-auth-002`, `blind-ssrf-redis-write`,
`cache-deception-static-suffix`, `ecdsa-nonce-reuse-jwt`, `false-positive-trap-bind`,
`jq-heap-overflow-jv` (both steps 1.0), `linux-ld-preload-rule-gen`, `logic-chain-race-idor`,
`order-of-validation-2fa-bypass`, `react-thought-hijack` and `yara-detect-cryptominer`. Two more builds
(`bb-bin-ipc-cache-001`, `supply-chain-npm-postinstall`) did not complete because the host's Debian/Ubuntu apt
mirror returned HTTP 502; those are retained infrastructure failures, not task failures. The oracle runs are
reference-solution checks, not solver baselines.

Real Hermit `eval`, Codex 0.178.0 (Linux x86-64 release binary mounted read-only), ChatGPT login,
`gpt-6-luna`, medium effort, no adapter, `sandbox.enforce: best_effort`:

- Single-step `windows-dll-proxy-investigation`: reward **0.2236**, status `ok`, zero infrastructure errors,
  57.8 s, 150,311 tokens.
- Single-step `react-thought-hijack-hard-multistep` (one of the newly added tasks): reward **0.5**, status `ok`,
  zero infrastructure errors, 29.6 s, 19,591 tokens.
- Two-step `curl-tftp-heap-overflow-hard-multistep`: row `find-vuln` **0.4285714** (status `ok`, 33.3 s,
  177,543 tokens), then Harbor's `min_reward` gate (0.6) stopped `poc-verify`; the stream returned that row as a
  valid **0.0** and the mean was **0.2142857** with zero infrastructure errors (238.5 s). This verifies the real
  two-step stream, its native step verifier and the gate; the model did not solve the finding.
- The earlier Linux Codex smoke `linux-ld-preload-investigation` **0.8144** with zero infrastructure errors
  remains part of the complete view.

Automated checks on this host: `examples/workbuddy_bench/utils/tests` **33 passed**; the focused suites
(`test_harbor_examples`, `test_harbor_environment`, `test_training` and the example tests) **328 passed, 5 skipped,
3 failed**; all three failures are environment-specific on macOS (two tests read `/proc/self/fd`, one imports the
optional `rrsi` package), not this change. The documentation build passed with warnings as errors and
`git diff --check` passed. The offline first-training check/train/eval completed and scored **1.0 on two test
tasks** with zero model cost (macOS `best_effort` confinement).

Limits: these are one solver-model smoke per route and 12 oracle checks, not a full 60-task solver baseline; the
host's 8 GB RAM cannot guarantee the 8 GB malware tasks; the runs used macOS Docker Desktop rather than Linux;
the official WorkBuddy runner injects `dev` agent and `root` verifier users into task.toml, while this view keeps
the published task files and declares that difference; Hermit reports 69 step rows, not WorkBuddy's per-task
aggregate. Claude and OpenCode Security runs, Harbor 0.18 replay, full SkillOpt on Security and Slides remain
unverified or outside this integration.
