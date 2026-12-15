# LIBERO to LIBERO-Pro

We trained on original LIBERO and tested whether the resulting programs and libraries could handle a change
in the scene or the instruction. The [LIBERO README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero#results)
has the scores, model costs and simulator counts for all seven runs.

## Check the evaluation set

From the repository root, with Hermit installed, list the exact keys used for scoring. This needs no model or GPU.

```bash
python examples/libero/comparison/report.py --list-instances
```

Each key identifies a suite, a task and a saved initial state. There are 30 source tasks in Object, Spatial and
Goal. For each, LIBERO-Pro swaps object positions (`_swap`) or changes the goal (`_task`). Read the instruction
from the BDDL file. A changed goal can retain the original task’s filename.

The manifest lists all 60 tasks at state 0, then state 1, through state 9. Both RAX runs processed the
300 position swaps first, then the 300 changed goals, in state order within each half. Each instance
contributed one score. A successful trial ended when the simulator reported that the task’s goal held. A program that failed to run
counted as a failure. We discarded attempts interrupted by infrastructure failures and replayed the same keys.
No method could rehearse on a test instance or try it again after a scored failure.

The [protocol file](https://github.com/Infini-AI-Lab/hermit/blob/main/examples/libero/comparison/protocol.yaml)
records the settings of the measured runs. The ASPIRE smoke example in the README uses seeded scenes. To run
the saved-state protocol, a simulator must load the stored initial states and keep Pro tasks out of training.
The experiment builds included changes beyond the individual method PRs. Their default configs alone do not
reproduce these scores.

## Run the existing ASPIRE smoke example

Follow the [LIBERO setup](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/libero#setup).
With the simulator services available, set `ASPIRE_ROOT` and `FIREWORKS_API_KEY` and run the following from
the repository root. This uses the smoke config’s model on two tasks and makes paid calls.

```bash
cd examples/libero/aspire
export ASPIRE_CONFIG=smoke.yaml ASPIRE_SIM_GPU=0
./launch.sh
./launch.sh eval --adapter final
```

## Recompute the scores

Point the command at a directory of episode files. Each key under `runs` in `protocol.yaml` names one CSV,
for example `rho.csv`. Keep the files outside the checkout.

```bash
python examples/libero/comparison/report.py --results /path/to/episode-files
```

Each CSV needs exactly seven columns, `suite,task,init_state,success,steps,model_usd,note`. Use 0 or 1
for success and an integer for steps. Quote notes containing commas. A rejected RATs program must have
success 0, a blank step count and a note beginning with `no program:` on all ten states of that task.
A recorded zero is distinct from a missing count. Only RAX with perception may report a nonzero in-episode charge.
The report checks keys, outcomes, step limits and in-episode charges.
It cannot verify the frozen programs, training isolation or pre-episode costs from these files alone.

## Results by suite

Each cell is the number of successes in 100 episodes. The last two columns count tasks solved on all ten
states or on none of them.

| Run | Object swap | Spatial swap | Goal swap | Object task | Spatial task | Goal task | 10/10 | 0/10 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| opus 5.5 high+claudecode | 39 | 10 | 30 | 20 | 6 | 33 | 11 | 43 |
| RAX with perception | 99 | 76 | 78 | 94 | 90 | 89 | 46 | 3 |
| RHO | 90 | 75 | 84 | 89 | 87 | 75 | 43 | 7 |
| ASPIRE | 90 | 86 | 64 | 90 | 79 | 74 | 42 | 7 |
| RAX without perception | 90 | 78 | 40 | 61 | 87 | 62 | 35 | 12 |
| CaP-Agent0, capped | 48 | 26 | 52 | 45 | 56 | 34 | 15 | 24 |
| RATs, capped | 10 | 16 | 40 | 15 | 37 | 24 | 3 | 26 |

## Model and simulator budgets

Each training run had a USD 400 budget for model calls at API list prices. We counted the acting and learning
sessions together and let the current unit finish. Time limits applied to training. We excluded recorded
holds for model access, services and disk space. Runs shared a machine and used CPU rendering with different
levels of parallelism. The hours describe these runs and do not measure compute in isolation.

A session can contain many turns. A tool call, a whole program and a simulator step measure different
amounts of work. For example, RHO ran 848 generations but called the mutation agent only 22 times.

| Run | Training work | Model work for the test | Training time limit | Test step limit |
|---|---|---|---:|---|
| opus 5.5 high+claudecode | None | 60 writing sessions | — | 1,000 |
| RAX with perception | 186 sessions, 2,521 perception calls | 30 writing sessions, 603 perception calls | 72 h | 220 Spatial, 280 Object, 300 Goal |
| RHO | 22 mutation sessions | None | 144 h | 1,000 |
| ASPIRE | 123 sessions across three roles | 30 writing sessions | 144 h | 1,000 |
| RAX without perception | 219 sessions | 30 writing sessions | 72 h | 220 Spatial, 280 Object, 300 Goal |
| CaP-Agent0, capped | 3,200 retained trials and one library synthesis | 240 candidates and 60 syntheses in the final run | 144 h | 8,000 |
| RATs, capped | 44 play rounds, 2,149 metered sessions including interruptions | 215 requests for 60 tasks | 120 h | 8,000 and 1,980 s |

The CSV field `model_usd` covers calls **during** an episode. Only the RAX run with perception incurred such
charges. Program writing, training and interrupted sessions are metered separately. The README adds the
rounded training and evaluation amounts. The two interrupted interactive evaluations below are excluded.

## What each run did

### ASPIRE and the empty library

[ASPIRE](../methods/aspire.md) trained first on 30 Object, Spatial and Goal tasks, then on ten Long tasks.
The actor developed each program on seeds 51–65 and checked it on 66–80. The coordinator received its score
on seeds 1–50 of the original task. The verifier required four successes on seeds 51–55. Search was enabled
below 90% on the development set. None of the 40 selected programs triggered it.

The session ledger includes 42 actor sessions, 40 coordinator sessions and 41 verifier sessions. Two
interrupted actor sessions used token estimates. The 2,375,431 training steps break down as follows.

| Phase | Episodes | Steps |
|---|---:|---:|
| Actor | 2,696 | 1,259,112 |
| Scoring on original tasks | 2,000 | 1,016,822 |
| Verification | 195 | 97,586 |
| Other simulator service records | 4 | 1,911 |

ASPIRE replayed its programs on swapped scenes. For a changed goal, a writer had the frozen library and the
corresponding source program. The baseline received the runtime rules and an empty library and wrote all 60
programs from scratch. ASPIRE alone succeeded on 360 episodes and the baseline alone on 15. The difference
includes reuse of source programs as well as the learned library. In the empty-library run, programs for
29 tasks never moved the robot on any of their ten states. These 290 entries have zero recorded steps.
Ten ASPIRE entries came from a program refused by the runtime, also recorded as zero.

### RAX

[RAX](https://github.com/Infini-AI-Lab/hermit/pull/134) explored 30 tasks without Long. Both runs used
`--adapter none`. Each task kept its own notes and code between rounds. The first round allowed 20 exploration
episodes per task and later rounds added five at a time. A program was replayed on swapped layouts or rewritten
once per changed goal without running the new scene.

Each test writer had 30 minutes. Two writers in the run without perception reached the deadline on
Goal tasks 0 and 3. Both had saved programs that compiled, so we evaluated those programs and estimated
the two writing costs from the token counts in their transcripts. All writers in the perception run
finished within the deadline.

The perception tool checked spending in each rehearsal and formal episode, including test episodes.
Once reported spending reached USD 0.50, the next request would be refused. No request hit that limit.

| Phase | Episodes with perception | Steps with perception | Episodes without perception | Steps without perception |
|---|---:|---:|---:|---:|
| Exploration | 532 | 7,630–137,226 | 579 | 9,952–152,109 |
| Rehearsal | 380 | 47,502 | 466 | 57,158 |
| Formal scoring | 1,860 | 235,306 | 2,190 | 276,264 |

Formal scoring also supplied the progress measurements. We counted those episodes once.
RAX excludes the ten settling steps after each reset.

The RAX judge pruned the exploration traces. We matched tool outputs and workspace logs to the
training ledger by episode ID. When a response reported the remaining budget and an end flag, we checked
that the current step plus the remaining budget equaled the suite limit. We recovered 23 exact exploration
counts in each run. They add 3,286 steps with perception and 3,569 without to the rehearsal and formal totals.

Another 24 episodes with perception and 47 without have partial counts. The highest observed step gives
a lower bound. If the episode was still active at that step and later succeeded, it took at least one
more step. Without a counter, the lower bound is one for a success and zero otherwise. Each unresolved
episode can contribute at most 220 steps in Spatial, 280 in Object or 300 in Goal.

The tool run used seven rounds, USD 357.63 in training sessions and 43.95 for perception. Writers cost
37.92 at test time. The tool cost 10.82 across 480 test episodes. The other run used eight rounds.
The rehearsal and formal counters alone total 282,808 and 333,422 steps, respectively.

### RHO

[RHO](https://github.com/Infini-AI-Lab/hermit/pull/135) used 43 training seeds (51–93) and seven validation
seeds (94–100) per task on the same three original suites. It skipped a mutation when the parent solved
the whole minibatch. The first search used batches of two. Four of 60 generations ran a mutation session.
The second search started from `g5-s5`, sampled eight tasks per batch, allowed ties and screened candidates
on 45 validation instances. It ran 18 mutation sessions over 788 generations and reached the time limit.

The selected repository, `g99-s99`, supplied one frozen program for all 60 test tasks. Training includes
4,952 simulator episodes in the mutation workspaces (1,618,546 steps) and 6,764 scoring episodes
(3,339,564 steps). Evaluation required simulator time even though its model cost was zero.

### CaP-Agent0

[CaP-Agent0](https://github.com/Infini-AI-Lab/hermit/pull/136) collected 16 waves of 200 trials across all
40 original tasks, using seeds 51–130. It compiled 652 successes into 55 functions. The training ledger includes
about USD 4.20 of discarded work. Collection cost 389.40 and synthesis 0.84. The simulator count covers
3,246 collection attempts (1,986,352 steps) and excludes scratch runs. The first 80 collection prompts promised another observation,
although each trial ended after one turn. We removed that line for the remaining trials and retained the four
successes from those first 80.

For the capped evaluation, the agent saw the first frame of state 0, wrote four candidates and combined them
into one program per task. The final 300 sessions cost 39.29. An abandoned six-candidate attempt used another 35 sessions and cost 5.59.

### RATs

[RATs](https://github.com/Infini-AI-Lab/hermit/pull/133) played tasks it proposed itself. Of 44 completed
rounds, 23 solved the proposed task. The 355 recorded episodes include the ten settling steps per reset.

| Phase | Episodes | Steps |
|---|---:|---:|
| Official attempts | 92 | 282,980–283,136 |
| Self-check rehearsals | 92 | 281,144–281,288 |
| Practice in the main process | 18 | 27,104–27,155 |
| Parallel practice | 153 | 1,836–612,000 |

For the 202 episodes in the first three rows we recovered frame counts. Capture starts at step 10 and adds a frame at
each multiple of four. A count of *f* frames puts the last step between 4(*f* + 1) and 4(*f* + 1) + 3,
capped at 4,000. For 85 episodes, 999 frames pin the count to exactly 4,000 steps. These 340,000 steps
make up the recorded subtotal. The other 117 episodes account for 251,228–251,579 steps.

The 153 parallel attempts lack frame counts. The worker created each recording directory only after
capturing a second frame, so each of these attempts took 12–4,000 steps.

The range covers recorded episodes in completed rounds only. Three interrupted rounds added 40 recorded
episodes (48,304–152,010 steps) and USD 29.48. The cost total includes this amount. Other interrupted workers may have left
no record, so the upper bound does not cover the whole job.

For the capped test the agent saw the first frame of state 0. A static check could request two rewrites
before execution. Writing cost 46.83 and a separate rehearsal outside the test set cost 0.51, rounded
individually. The ledger total rounds to 47.33. The 53 accepted programs reached execution on 530 instances, including one that raised an exception.

The comparison used a separate reset implementation. It applied the saved state after the environment reset.
The logs record the requested index on all 600 instances. The original method PR’s small first evaluation
used a different reset path. Those scores do not enter this comparison.

## Interactive runs stopped early

The original evaluation attempts allowed more model interaction. Each comparison below uses the exact
instances reached by the interrupted run. Its cost includes interrupted and discarded work.

| Method | Scored | Interactive successes | Capped successes on the same keys | Interactive eval USD |
|---|---:|---:|---:|---:|
| CaP-Agent0 | 239 | 205 | 101 | 876.65 |
| RATs | 291 | 129 | 72 | 859.85 |

The 291 RATs instances cover all 60 tasks on states 0–3. On state 4 they include all Object and Goal
tasks, Spatial swap tasks 0–8 and Spatial changed-goal tasks 0 and 3. We matched the capped results by
suite, task and state because the interrupted run finished tasks out of order.

Interactive RATs could write up to four programs during a single attempt. Reset retries and practice
on test instances remained disabled. Neither partial score estimates a full 600-episode result.

## Comparison limits

Each setting was trained at most once. The ten initial states of a task share its program. They do not
represent ten independent trainings. The rows differ in training data, controller, available observations
and step limits. Evaluation totals sum the final episode records. The raw training counts include
simulation for acting, program checks and selection when those traces survived. A step count depends on
the controller and reset convention. The paired outcomes describe these particular runs. They do not isolate the effect of
one tool or predict results under the published 50-state protocol.
