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
shipped multi-epoch SkillOpt run. OpenCode, Security 60 and Slides are outside this integration. No benchmark
improvement, cross-model ranking or paper-baseline equivalence is claimed.
