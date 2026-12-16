# LIBERO

We tested how well robot programs developed on [LIBERO](https://arxiv.org/abs/2306.03310) handle changes
in the scene or the goal. We compared six training runs and one untrained baseline on the same 600 saved
LIBERO-Pro episodes. In 300 episodes, two objects switched places. In the other 300, the goal changed.

**LIBERO to LIBERO-Pro** · [Setup](#setup) · [Run](#run) · [Results](#results) · [Recipe](../../docs/recipes/libero.md)

## Setup

[Install Hermit](../../docs/get-started/installation.md) to run the comparison report. You can list the
test instances without a GPU or model access. Recomputing scores requires the seven episode CSVs, which
are stored outside the repository.

For training, [RAX](rax/#setup) and [RATs](rats/#setup) each have their own setup.
[ASPIRE](aspire/), [RHO](rho/) and [CaP-Agent0](cap_agent0/) share the
[cap-harness setup](../cap_harness/README.md#setup). For these methods, bootstrap LIBERO in the ASPIRE checkout.

```bash
cd ASPIRE && git checkout fa00f0ef2bc1d91d594b9aa502c22133c9f538f7
scripts/bootstrap_libero.sh
scripts/bootstrap_graspnet.sh
```

Use SAM3 for segmentation and start Contact-GraspNet on port 8115 alongside the other services.
Run one method at a time per checkout to avoid overwriting shared task files.

### Initial states

The ASPIRE, RHO and CaP-Agent0 examples use `--init-mode seeded`. Different seeds can produce the same
layout. All seven runs in the comparison used saved initial states 0–9 for evaluation.

## Run

From the repository root, list the 600 test instances or recompute the scores from the episode files.

```bash
python examples/libero/comparison/report.py --list-instances
python examples/libero/comparison/report.py --results /path/to/episode-files
```

Each key under `runs` in [protocol.yaml](comparison/protocol.yaml) names one CSV, such as `rho.csv`.
The [recipe](../../docs/recipes/libero.md#recompute-the-scores) describes the columns.

For a new run, follow the instructions for [RAX](rax/#run), [RHO](rho/#run),
[ASPIRE](../../docs/recipes/libero.md#run-the-existing-aspire-smoke-example),
[CaP-Agent0](cap_agent0/#run) or [RATs](rats/#run). The reported runs used the
[comparison settings](comparison/protocol.yaml) and experiment-specific launchers.
The default examples use different settings.

## Results

### Shared settings

| Setting | Value |
|---|---|
| Model | Claude Opus 5.5 in Claude Code, high reasoning effort, for acting and learning |
| Training | Original LIBERO only. All runs started without learned skills. RATs chose its own practice tasks in LIBERO scenes. |
| Budget | USD 400 in model calls per training run. Work already in progress could finish. We counted evaluation separately. |
| Test | Object, Spatial and Goal × two changes × ten tasks × saved initial states 0–9. One pass per run. |
| Scoring | Freeze training outputs before the test. Read the goal from each task’s BDDL file. Score the first attempt on each instance. |
| Repetitions | One run per setting. Tools, time limits and episode lengths varied. |

### Success rates

The baseline started with the runtime rules and an empty skill library. It wrote one program per test task.
RAX solved 526 episodes with perception and 418 without it. The two runs trained separately.

| Run | Objects moved | Goal changed | Total | Success |
|---|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 79 | 59 | 138/600 | 23.0% |
| [RAX](rax/) with perception | 253 | 273 | 526/600 | **87.7%** |
| [RAX](rax/) without perception | 208 | 210 | 418/600 | 69.7% |
| [RHO](rho/) | 249 | 251 | 500/600 | 83.3% |
| [ASPIRE](aspire/) | 240 | 243 | 483/600 | 80.5% |

**Evaluation capped at USD 60 per run.** These two methods prepared one final program per task and reused it
on all ten states. Neither could revise it after seeing it run. Their usual interactive evaluation costs more.

| Run | Objects moved | Goal changed | Total | Success |
|---|---:|---:|---:|---:|
| [CaP-Agent0](cap_agent0/) | 126 | 135 | 261/600 | 43.5% |
| [RATs](rats/) | 66 | 76 | 142/600 | 23.7% |

### Model costs and simulator use

USD amounts are estimates at API list prices. They include writing programs for the test tasks and paid perception
calls. They exclude local services and hardware. Training hours exclude recorded pauses.

| Run | Train USD | Eval USD | Total USD | Train hours |
|---|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 0.00 | 61.44 | 61.44 | 0 |
| RAX with perception | 401.58 | 48.74 | 450.32 | 10.94 |
| RAX without perception | 403.55 | 52.53 | 456.08 | 13.18 |
| RHO | 73.47 | 0.00 | 73.47 | 144.07 |
| ASPIRE | 240.75 | 38.15 | 278.90 | 91.87 |
| CaP-Agent0, capped | 390.24 | 44.88 | 435.12 | 93.72 |
| RATs, capped | 418.53 | 47.33 | 465.86 | 68.51 |
| **Seven runs** | **1,928.12** | **293.07** | **2,221.19** | |

#### Training

**Step coverage** shows how many episodes have exact counts. **Recorded training steps** sums their steps.
**Total training steps** adds lower and upper bounds for the remaining episodes.
Methods use different controllers and count reset steps differently.

| Run | Training episodes | Recorded training steps | Step coverage | Total training steps |
|---|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 0 | 0 | — | 0 |
| RAX with perception | 2,772 | 286,094 | 2,263 (81.6%) | 290,438–420,034\* |
| RAX without perception | 3,235 | 336,991 | 2,679 (82.8%) | 343,374–485,531\*\* |
| RHO | 11,716 | 4,958,110 | 11,716 (100%) | 4,958,110 |
| ASPIRE | 4,895 | 2,375,431 | 4,895 (100%) | 2,375,431 |
| CaP-Agent0, capped | 3,246 | 1,986,352 | 3,246 (100%) | 1,986,352 |
| RATs, capped | 355 | 340,000 | 85 (23.9%) | 593,064–1,203,579\*\*\* |

\* **RAX with perception.** The judge deleted exploration logs after scoring to save disk space.
Of 532 exploration episodes, 509 still lack exact step counts.

\*\* **RAX without perception.** The same cleanup left 556 of 579 exploration episodes without exact
counts. Both ranges use the surviving records and each suite’s step limit.

\*\*\* **RATs, capped.** We counted recorded episodes in completed rounds only. Frame counts confirm that
85 episodes reached 4,000 steps. The 153 parallel practice episodes lack frame counts and account for
almost all the uncertainty at 12–4,000 steps each.

CaP-Agent0 retained 3,200 of its 3,246 collection attempts.

#### Evaluation

Each run scored 600 episodes. “Episodes with steps” counts trials with at least one recorded simulator step.
Zero-step trials and rejected programs stay in the denominator. RATs rejected seven programs before
execution, accounting for 70 failures.

| Run | Episodes with steps | Eval steps |
|---|---:|---:|
| opus 5.5 high+claudecode | 310 | 165,147 |
| RAX with perception | 590 | 83,422 |
| RAX without perception | 600 | 90,337 |
| RHO | 600 | 344,166 |
| ASPIRE | 585 | 289,631 |
| CaP-Agent0, capped | 580 | 525,359 |
| RATs, capped | 530 | 1,415,156 |

See the [recipe](../../docs/recipes/libero.md) for results by suite, training steps by phase and partial
interactive evaluations.
