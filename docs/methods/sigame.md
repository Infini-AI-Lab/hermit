# SIGame

[SIGame](https://github.com/TabibitoQZP/SIGame/tree/c3437bdc84208974a05cfd784e7c3ab0be32cb75)
learns a real-time program from screen observations. Hermit implements the cold-start, single-developer variant.
The original developer calls a submission tool within a continuous session. Here each handoff ends one Claude
Code turn, and Hermit resumes the conversation after the game. Warm exploration, vision services and teams
are outside this implementation.

## One task per run

The `sigame@1.0` adapter contains a Python program and its assets in `policy/`. An instruction-only template
cannot carry those files. The `sigame` Evolver writes the program. The GameWorld runner calls no model.
See the [GameWorld recipe](../recipes/gameworld.md) for setup, commands and the live smoke results.

```text
public task + controls + opening frame
                    ↓
         bootstrap developer turn
                    ↓
         SUBMIT → commit policy ────────────┐
                    ↓                      │
           play one fresh game             │
             ↙             ↘               │
      private judge    public evidence     │
             ↓              ↓              │
      record score    submissions left?    │
                       yes → resume ───────┘
                       no, FINISH or token limit
                            ↓
                    freeze last submission
```

The training split contains a single task, repeated over eight epochs with one rollout each. Within that
task, each answer precedes its update. The developer sees the opening observation before the first game.
A new task starts with a new adapter, home, budget and session. This measures improvement within one task.
The prompt-only GameWorld example instead learns across games and treats all submissions as one rollout.

| Component | Upstream | Hermit |
|---|---|---|
| Initial observation | `prepare_initial` and the example policy | The service supplies both before bootstrap. |
| Development | One developer session with submit and status tools | Claude Code resumes with the previous handle, its own CLI home and persistent `notes/`. A final line of `SUBMIT` requests a game. `FINISH` discards unsubmitted changes. |
| Execution | `SubmissionHost.submit` snapshots the program and runs `ProcessPolicy` | The trusted host runner compares file hashes with the exported commit and sends the copy through the GameWorld service. Only SIGame's container executes it. |
| Evidence | Published RGB frames, actions, timing and errors | A dedicated sandbox view exposes published evidence and versions. It omits Trainer material, judge results, service controls and private task metadata. Scores visible in the original pixels remain visible. |
| Limits | Eight games on seed 42, 60 seconds each, 200 ms ticks | The same limits. One proxy meters up to 262,144 output tokens across turns. The development deadline is 18,000 seconds. |
| Selection | Best valid submission for reporting | Same development metric, plus frozen replay of the last submission on unseen seeds. |

## Runtime and upstream code

GameWorld supplies the game runtime. Each launch needs SIGame's separate Python environment,
the catalog and browser games in its checkout, running services and Docker images. The Evolver
imports Hermit alone. Installing a Python package in Hermit's environment would leave those assets
and services unavailable. The example therefore uses `SIGAME_ROOT` and `SIGAME_PYTHON` instead of
registering SIGame as a method package. The launcher warns about a different commit or tracked
changes. For comparable runs, verify the checkout and record local patches.

| Upstream code at `c3437bdc` | How the integration uses it | Effect on the comparison |
|---|---|---|
| [`prepare_initial`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/coding/workflow.py#L352) | The engine calls the upstream cold-start capture before the first edit. | The first program can use the opening frame. A new task gets a fresh session and policy. |
| [`snapshot`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/coding/materials.py#L18), [`ProcessPolicy`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/realtime/policies.py#L19), [`Operation.run`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/operation.py#L32) | The engine calls all three in SIGame's environment. The Hermit runner verifies the exported files before handing them off. | The program and game use upstream execution. A changed handoff ends the trial. |
| [`SubmissionHost.submit` and `publish_round`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/coding/submission.py#L99), [`Workflow.status`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/coding/workflow.py#L215) | The host service adapts these operations to a Hermit workspace. The Evolver reads public files and asks for a final `SUBMIT` or `FINISH` line. | The Trainer can commit each submission. A turn boundary replaces a tool call and may affect stopping decisions. |
| [`ObservedUsage` and `start_proxy`](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/coding/realtime_observer.py#L66) | The service meters model requests across resumed turns. | The output budget belongs to the task. It does not reset between games. |
| [Development reporting](https://github.com/TabibitoQZP/SIGame/blob/c3437bdc84208974a05cfd784e7c3ab0be32cb75/src/gpa/evidence/reporting.py) | The driver computes the best valid progress offline. The judge also plays the last submitted program on new seeds. | Frozen replay tests transfer within a game. Its score never selects the program. |

The single-developer variant keeps the initial observation, program and feedback interface fixed.
Warm exploration would require the upstream model checkpoint and a GPU. Vision services and team
coordination would change the developer's tools and available evidence. These variants have not been evaluated.

## Evolver settings

```{literalinclude} ../../hermit/agent/evolver/methods/sigame/evolver.yaml
:language: yaml
```

The launcher binds `model` to the metered endpoint and `stream` to the GameWorld observation
and submission interface. The developer resumes within a task. Web search is off.

## Reading the results

Each attempt in `results.json` names the rollout's parent commit and file hashes. The resulting commit can
already be the next program. A failed game consumes an attempt. Best progress and success over valid games
are computed offline. They never guide the next edit. Runs without valid scores have no best score.
`mean_valid` excludes these runs and `mean_fixed` counts them as zero. A missing final snapshot scores zero
on frozen replay. An infrastructure error during replay is reported separately.

A repeated delivery of the same round returns its receipt. An ambiguous submission or a changed handoff
ends the trial as incomplete. A process restart does not resume development because the proxy reservations
and conversation may have advanced past the checkpoint. Start an independent trial after interruption.

## Verification

Run `python -m pytest tests/methods/sigame examples/gameworld/utils/tests` on Linux with bubblewrap.
Add `--integration` for the installed Claude Code CLI against a local fixture. These tests exercise the
protocol without spending a provider budget.

In a separate live smoke on 2048 (`01_05`), Claude Code 2.1.341 with `qwen3.8-max` submitted one
program at bootstrap. It scored 1,616 points on seed 42. The developer reviewed the game and
chose `FINISH` on the resumed turn. The same program scored 1,320 points on seed 1001, reaching
progress 1.0 in both games. The continuous developer also reached 1.0 on replay after eight
submissions. One run per path cannot establish a performance difference. A live second submission
and a matched evaluation across games remain open.
