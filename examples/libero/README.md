# LIBERO

In one [LIBERO](https://arxiv.org/abs/2306.03310) task, a robot has to put a bowl on the stove.
LIBERO-Pro changes one thing at a time. Two objects swap places, or the scene stays the same and
the instruction changes to “put the plate on the stove.”

**LIBERO to LIBERO-Pro**

Each agent writes Python programs to control the robot. The [results](#results) compare six training
runs and one untrained baseline on the same 600 LIBERO-Pro episodes.

| Folder | What it does |
|---|---|
| [`comparison/`](comparison/) | Lists the test episodes and checks the scores for all seven runs. |
| [`rax/`](rax/) | Tries actions in simulation and writes a program for each task. We ran it with and without the perception tool. |
| [`rho/`](rho/) | Improves a shared Python policy, then runs it without model calls. |
| [`aspire/`](aspire/) | Tests robot programs and saves verified skills for later tasks. |
| [`cap_agent0/`](cap_agent0/) | Turns successful programs into a library of reusable functions. |
| [`rats/`](rats/) | Invents practice tasks and learns skills by solving them. |

## Setup

[Install Hermit](../../docs/get-started/installation.md). To inspect the test cases or score saved runs,
skip to [Check the results](#check-the-results). Both commands run without a GPU or model access.

For simulation, [RAX](rax/#setup) and [RATs](rats/#setup) each have their own setup.
ASPIRE, RHO and CaP-Agent0 share the [cap-harness setup](../cap_harness/README.md#setup).
For those three methods, run the following in your [ASPIRE checkout](https://github.com/NVlabs/ASPIRE).

```bash
git checkout fa00f0ef2bc1d91d594b9aa502c22133c9f538f7
scripts/bootstrap_libero.sh
scripts/bootstrap_graspnet.sh
```

Start SAM3, PyRoki, cuRobo and Contact-GraspNet. The launcher expects Contact-GraspNet on port 8115.
Run one method at a time per checkout because the methods share task files.

### Initial states

The ASPIRE, RHO and CaP-Agent0 examples use `--init-mode seeded`. Two seeds can produce the same layout.
For the [comparison](#results), all seven runs started from the same ten saved layouts per task (states 0–9).

## Run

### Try two tasks with ASPIRE

From the Hermit repository root, train on two tasks, then rerun them with the final skill library.
Set `FIREWORKS_API_KEY` first. This [smoke test](aspire/smoke.yaml) makes paid calls to GLM 5.3 Flash.

```bash
cd examples/libero/aspire
export ASPIRE_ROOT=/path/to/ASPIRE
export ASPIRE_CONFIG=smoke.yaml ASPIRE_SIM_GPU=0
./launch.sh
./launch.sh eval --adapter final
```

For other methods, see [RAX](rax/#run), [RHO](rho/#run), [CaP-Agent0](cap_agent0/#run) and [RATs](rats/#run).
The [recipe](../../docs/recipes/libero.md) explains how the seven reported runs differ from these examples.

### Check the results

From the Hermit repository root, list the 600 test cases. Each row gives the suite, task and initial state.

```bash
python examples/libero/comparison/report.py --list-instances
```

To recompute the scores, put the seven [episode CSVs](../../docs/recipes/libero.md#recompute-the-scores)
in one directory. The files are separate from the repository. Each filename matches a run in
[protocol.yaml](comparison/protocol.yaml), for example `rho.csv`.

```bash
python examples/libero/comparison/report.py --results /path/to/episode-files
```

## Results

### Shared settings

| Setting | Value |
|---|---|
| Model | Claude Opus 5.5 in Claude Code with high reasoning effort. |
| Training | All runs started with no learned skills. Training used only LIBERO. RATs chose its own practice tasks. |
| Budget | USD 400 per training run. We let work in progress finish and counted evaluation separately. |
| Test | 30 tasks across Object, Spatial and Goal. Each task had two variants and ten saved states per variant. |
| Scoring | After training, we froze the learned skills and programs. The simulator scored the first attempt on each episode. |
| Runs | Once per setting. Training tasks, tools and time limits varied. |

### Success rates

The first two scores count successes out of 300 episodes each. In **Objects moved**, two objects swap
places and the instruction stays the same. In **Goal changed**, the scene stays the same and the
instruction changes. The success rate covers all 600 episodes.

The untrained baseline wrote one program per task with an empty skill library.

| Run | Objects moved | Goal changed | Solved | Success rate | Train USD | Eval USD | Total USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 79/300 | 59/300 | 138/600 | 23.0% | 0.00 | 61.44 | 61.44 |
| [RAX](rax/) with perception | 253/300 | 273/300 | 526/600 | **87.7%** | 401.58 | 48.74 | 450.32 |
| [RAX](rax/) without perception | 208/300 | 210/300 | 418/600 | 69.7% | 403.55 | 52.53 | 456.08 |
| [RHO](rho/) | 249/300 | 251/300 | 500/600 | 83.3% | 73.47 | 0.00 | 73.47 |
| [ASPIRE](aspire/) | 240/300 | 243/300 | 483/600 | 80.5% | 240.75 | 38.15 | 278.90 |

We capped evaluation at **USD 60 each** for CaP-Agent0 and RATs. Each method had to finish its program
before the first trial and use the same code on all ten states.

| Run | Objects moved | Goal changed | Solved | Success rate | Train USD | Eval USD | Total USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| [CaP-Agent0](cap_agent0/) | 126/300 | 135/300 | 261/600 | 43.5% | 390.24 | 44.88 | 435.12 |
| [RATs](rats/) | 66/300 | 76/300 | 142/600 | 23.7% | 418.53 | 47.33 | 465.86 |

### Model costs and simulator use

At API list prices, the seven runs used **USD 2,221.19** in model calls (USD 1,928.12 for training
and USD 293.07 for evaluation). These estimates include program writing and perception calls.
They exclude hardware and local services.

RHO ran its [frozen Python policy](../../docs/recipes/libero.md#rho) on all 600 episodes without calling
a language model. Its evaluation used 344,166 simulator steps and cost USD 0.00 in model calls.

#### Training

**Step coverage** shows how many episodes have exact step counts. We sum those counts in
**Recorded training steps**. The range in **Total training steps** accounts for missing counts.
Training hours exclude recorded pauses. Controllers and reset rules vary by method.

| Run | Train hours | Training episodes | Recorded training steps | Step coverage | Total training steps |
|---|---:|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 0 | 0 | 0 | — | 0 |
| RAX with perception | 10.94 | 2,772 | 286,094 | 2,263 (81.6%) | 290,438–420,034\* |
| RAX without perception | 13.18 | 3,235 | 336,991 | 2,679 (82.8%) | 343,374–485,531\*\* |
| RHO | 144.07 | 11,716 | 4,958,110 | 11,716 (100%) | 4,958,110 |
| ASPIRE | 91.87 | 4,895 | 2,375,431 | 4,895 (100%) | 2,375,431 |
| CaP-Agent0, capped | 93.72 | 3,246 | 1,986,352 | 3,246 (100%) | 1,986,352 |
| RATs, capped | 68.51 | 355 | 340,000 | 85 (23.9%) | 593,064–1,203,579\*\*\* |

\* **RAX with perception.** To save disk space, the judge removed exploration logs after scoring.
We recovered exact step counts for 23 of 532 exploration episodes. The other 509 explain the range.

\*\* **RAX without perception.** The same cleanup left 556 of 579 exploration episodes without exact
counts. Both RAX ranges use the remaining logs and each suite’s step limit.

\*\*\* **RATs, capped.** The table covers recorded episodes in completed rounds. We have no frame counts
for 153 parallel practice episodes. Each could have taken 12–4,000 steps.

CaP-Agent0 kept 3,200 of its 3,246 training attempts.

#### Evaluation

“Episodes with steps” counts trials that ran at least one simulator step. All 600 trials still count
toward the score. For example, RATs rejected seven programs before execution, so all 70 trials for
those tasks counted as failures.

| Run | Episodes with steps | Eval steps |
|---|---:|---:|
| opus 5.5 high+claudecode | 310 | 165,147 |
| RAX with perception | 590 | 83,422 |
| RAX without perception | 600 | 90,337 |
| RHO | 600 | 344,166 |
| ASPIRE | 585 | 289,631 |
| CaP-Agent0, capped | 580 | 525,359 |
| RATs, capped | 530 | 1,415,156 |

The [recipe](../../docs/recipes/libero.md) gives the scores by suite, the training steps by phase and
the partial results from the interactive evaluations.
