# WorkBuddy validation

Upstream Hermit 77b8102, Tencent a4ef69c, dataset f68c599c. Python 3.13 and Harbor 0.25.0.
Development started with Docker Desktop on macOS arm64 and continued on Linux x86-64 with bubblewrap.
The macOS adapter render used sandbox.enforce=best_effort. Linux uses required isolation.

## Code smoke

After the README setup, run from the repository root with the project's Python environment active.

```sh
hermit eval --config "$W/code/baseline/codex.yaml" --adapter none environment.harbor.harbor="$H/bin/harbor" data.test=../utils/splits/smoke.txt trainer.run_name=luna6-final sandbox.enforce=best_effort
```

One training example from each verifier family. Codex gpt-6-luna, medium effort, no adapter,
one repeat, concurrency one. The three raw Tencent rewards matched the Harbor payload and Hermit scores.
All three were partial passes. Mean 0.3923, zero infrastructure errors, 227 seconds.
An earlier gpt-5.6-luna smoke with the synchronization bridge returned mean 0.94443 on these same
three tasks. No inference about model ranking follows from these runs.

Two unsuccessful attempts exposed independent issues. With only the task-level import path, Harbor used
the exit-64 stub. With only the trial-level import path, Tencent returned numeric zeros and judge_error on
all three tasks, even though its scripts had run. The bridge requests explicit transfer and rejects such errors.

## Coverage

- Prepared Code 80, Office 50 and Web 70. The locked files contain hashes and identifiers only.
- 26 example tests and 123 upstream Harbor example tests passed on macOS.
- Those 149 tests and the three previously failing platform checks passed on Linux (152 total).
- The upstream offline first-training walkthrough changed the adapter and scored 1.0 on its two test tasks.
- The broader changed suite stopped at three failures after 272 passes. Each failure reproduced on a clean
  77b8102 checkout here. The affected tests were test_check_reports_models_and_train_refuses_a_missing_dialect,
  test_a_session_past_its_clock_answers_504_and_leaves_no_process and
  test_a_stream_replaced_by_a_link_is_not_read_as_the_sessions.
- Still unverified: identical-artifact replay under upstream Harbor 0.18 and Claude Code.
  OpenCode is not installed by this Harbor integration.

## Linux execution

Both the acting model and the selected judge are gpt-6-luna. The paper does not fix this judge, so these runs
validate this integration and judge configuration. They do not reproduce the paper's numerical baselines.
Codex 0.178.0 is mounted read-only in the task images. The original task files and grading policies are unchanged.
The Web build overlay adds libatomic1 and uses the Debian HTTPS source with retries. A manifest records its hashes.

Office smoke on json-screener-summary-L4-004 scored 0.8296 after a completed agent turn (206,349 acting tokens).
The report records rule score 0.8842, LLM score 0.6111 and their weights 0.8/0.2.
Web smoke on data-storytelling-L4-034 scored 1.0 (282,437 acting tokens). Its setup, browser evidence,
rules, LLM judge and finalization stages all exited zero. Both returned the same score through Hermit.

The model service accepted image input. An actor credential sent to the judge endpoint returned 403.
No WORKBUDDY_VERIFIER_LLM variables were present in the agent container's persistent environment.
The provider key stayed on the model-service host. Containers received temporary proxy credentials.

A separate one-step SkillOpt run used two Code training tasks and one independent validation task under
required isolation. Training scores were 0.9 and 0.7692. The validation gate kept the initial adapter at 0.909
and rejected the candidate. The learner and model launch records reported probe.passed=true.
This is a functional learning-loop check with a small validation sample, without an efficacy claim.

Full Office 50 and Web 70 runs are in progress. Every task keeps its own attempt records. Aggregation requires
a completed model turn, a valid verifier result and a normal agent exit, and selects the first valid attempt.
Infrastructure failures are retained separately. Repeated model attempts are recorded, without selecting by score.
