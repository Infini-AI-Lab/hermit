# WorkBuddy validation

Upstream Hermit 77b8102, Tencent a4ef69c, dataset f68c599c. Python 3.13, Harbor 0.25.0, Docker Desktop
on macOS arm64. Local smoke only. The adapter render used sandbox.enforce=best_effort on this machine because
bubblewrap was unavailable. The tasks ran in Docker. These figures do not estimate benchmark performance.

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
- 23 example tests and 123 upstream Harbor example tests passed.
- The upstream offline first-training walkthrough changed the adapter and scored 1.0 on its two test tasks.
- The broader changed suite stopped at three failures after 272 passes. Each failure reproduced on a clean
  77b8102 checkout here. The affected tests were test_check_reports_models_and_train_refuses_a_missing_dialect,
  test_a_session_past_its_clock_answers_504_and_leaves_no_process and
  test_a_stream_replaced_by_a_link_is_not_read_as_the_sessions.
- Still unverified: strict Linux sandbox, full dataset scores, identical-artifact replay under upstream Harbor 0.18,
  live SkillOpt, Claude Code and judge-backed Office/Web. OpenCode is not installed by this Harbor integration.
