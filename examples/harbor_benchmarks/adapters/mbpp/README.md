# MBPP and MBPP+

Use the [original Google MBPP release](https://github.com/google-research/google-research/tree/master/mbpp) for training and held-out evaluation. The adapter reads the raw `mbpp.jsonl` file, including `task_id`, `text`, `code`, `test_setup_code` and `test_list`. Python's standard library suffices to generate tasks. Each task contains a Python 3.11 Docker environment, an oracle solution, and a separate offline verifier. Running the trials requires Harbor 0.25 and Docker.

## Google split and scoring

| Source ID | Purpose | Count |
|---|---|---:|
| 1–10 | Reserved exemplars, excluded | 10 |
| 11–510 | Test | 500 |
| 511–600 | Validation | 90 |
| 601–974 | Train | 374 |

The zero-shot prompt includes the original public tests and setup. The submission must implement the requested function in `/app/solution.py` (UTF-8, up to 1 MiB). The verifier executes the setup after the submission, runs the three original assertions, and awards 1 if all pass within 10 seconds. Additional `challenge_test_list` cases are excluded. Report this as zero-shot MBPP with public tests. Google's paper also evaluated few-shot prompting.

## Example

Run the unit tests from the Hermit repository root in the Hermit test environment.

```bash
python -m pytest examples/harbor_benchmarks/utils/tests/test_mbpp.py
```

For the Docker checks, start at the Hermit repository root with the Python environment containing Harbor activated. Use a fresh output directory for each generation.

```bash
cd examples/harbor_benchmarks
mkdir -p .local/mbpp
curl -fL https://raw.githubusercontent.com/google-research/google-research/master/mbpp/mbpp.jsonl -o .local/mbpp/google.jsonl
python - <<'PY'
from pathlib import Path
from adapters.mbpp import prepare
root = Path(".local/mbpp")
out = root / "trial-tasks"
out.mkdir()
print(prepare(root / "google.jsonl", out, limit=3))
PY
harbor run -p .local/mbpp/trial-tasks/mbpp-11 -a oracle -n 1 -o .local/mbpp/jobs
harbor run -p .local/mbpp/trial-tasks/mbpp-11 -a nop -n 1 -o .local/mbpp/jobs
```

The three-task sample selects train, validation and test in rotation. Omit `limit` to prepare all 964 tasks. The Google JSONL used in the checks had SHA-256 `ccf64ceae9c5403bf50a044cb6d505bfd2a2963ee58338ba268fd65beab92a9f`. The two Harbor controls on task 11 should score 1 and 0, respectively. A missing artifact warning is expected when the empty agent submits no solution.

## Optional EvalPlus protocol

Pass [MbppPlus-v0.2.0.jsonl.gz](https://github.com/evalplus/mbppplus_release/releases/tag/v0.2.0) or its decompressed JSONL to the same function in a separate directory. The adapter detects `plus_input` and produces 378 evaluation-only tasks. These records overlap Google's splits. Exclude overlapping problems from training and candidate selection before claiming held-out results.

The MBPP+ environment installs EvalPlus 0.3.1 and scoring dependencies during Docker build. The verifier uses the official input deserializer, reference execution, special oracles and time limits. It records `base_pass` and `plus_pass` in `feedback.txt`. The reward requires both flags. This protocol uses the EvalPlus prompt, while the original Google protocol above displays the three public tests. Keep results separate.

Only generate tasks from trusted official records. Never execute arbitrary candidate programs or dataset solutions directly on the host. The generated test program is intended for an isolated Harbor verifier.
