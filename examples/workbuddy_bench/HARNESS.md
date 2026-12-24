# What this integration changes in the learning loop

Hermit's existing loop remains: an adapter is rendered for an acting agent, Harbor runs the task and verifier,
the judge produces learning feedback, and SkillOpt proposes an adapter whose validation score gates promotion.
This example adds a task integration and diagnostics. Shared CLI execution now supports OpenCode in a remote task
environment, and SkillOpt checks validation results before aggregating or caching them.

## Implemented safeguards

| Observation from execution | Example behavior | Why it matters for iteration |
| --- | --- | --- |
| A verifier can fail yet emit a numeric zero | The bridge checks Web item verdicts and Office rubric and merge completion in addition to stage errors | The learner must not optimize against a broken grading route |
| A rollout tool retains placeholder zeros after infrastructure failure | SkillOpt refuses incomplete or unscored validation batches before caching | An unavailable candidate score must not become a performance rejection |
| `build_error` covers both dependency failures and malformed submissions | Preserve the native score and flag `review_build` for inspection | Blanket retries or blanket exclusions would change the sample and its score |
| The Trainer records more than the judge's returned feedback | The example judge strips private verifier data from `pipeline_extra`, too | Hiding only the feedback string would still expose tests and diagnostic evidence |
| A higher mean can hide regressions and extra cost | `utils/compare.py` pairs complete validation runs and reports regressed tasks, lost full credit, tokens and task time | These diagnostics complement SkillOpt's existing gate; they do not replace it |
| Repository names have bare and qualified aliases | A second Code partition groups their normalized final component | Report repository transfer separately from the random-split setting |
| Dependency drift can invalidate already generated work | Narrow verifier repairs run after acting; frozen patches can be regraded with hashes | Regrading the same artifact avoids confounding an environment repair with another model answer |

The all-release baseline includes the configured train, validation and test IDs. It is a descriptive integration
check. After inspecting it, these tasks are no longer an unseen confirmation set for harness changes selected from
the observed failures. The grouped partition does not undo that exposure.

## What was learned about optimization

The actual Linux SkillOpt smoke completed analysis and candidate generation under required bubblewrap isolation.
A later audit found that candidate validation failed before producing a scored actor result: `judge_error`,
`outcome.status=infra`, `failure_cause=sandbox_failed`. SkillOpt cached the placeholder zero and rejected the
candidate against an initial valid reward of 0.9091. That attempt supplies no candidate performance estimate.
This corrects the earlier claim that this smoke verified a valid negative performance comparison. A validity
check now also applies where validation results enter the optimizer and its cache. Regression tests cover the
failed-record path, missing/duplicate tasks, non-finite scores, retry after failure, and legitimate zero scores.
This fixes the failure handling. A subsequent frozen-candidate recheck produced valid initial/candidate rewards
of 0.8182/0.9091 on the same single validation task, and the repaired soft-score gate accepted the candidate.
Both instructions were kept unchanged from the original run. This supplies a valid comparison at the failed
boundary, not evidence of general improvement; the original initial score was 0.9091, illustrating run variation.

An earlier two-task self-check pilot varied substantially across repeated runs and used more tokens. It is not
evidence for making the self-check prompt the default. In particular, a score change on a task with an unresolved
`build_error` cannot be attributed to a harness edit until the grading failure is classified.

## Follow-up experiments

The full Code run averaged 0.52256 on 22 `pytest_injected` tasks, 0.79950 on 54 `script_verifier` tasks and
0.59805 on four `repo_understanding` tasks. These are different task populations, so the gaps do not identify a
causal effect of the verifier or a harness change. They motivate reporting strata alongside the validation mean,
so improvement on one kind of work cannot conceal a regression on another. The strata are audit diagnostics;
they do not add private verifier material to the learner's view.

A concrete submission failure was a CSV whose UTF-8 BOM changed the first parsed header under the consumer’s
plain UTF-8 reader. The identifier was present in the emitted file; the earlier missing-field explanation was
imprecise. A candidate harness could derive an artifact contract from the public request and workspace, then
reopen the saved deliverable with the consuming interface and check exact parsed headers and types.
For repository edits, it could identify an applicable local test and record its outcome. These are hypotheses for
paired validation, not changes adopted from the small self-check pilot or instructions derived from hidden tests.

Freeze the runtime, judge configuration, task IDs and resource caps before a paired root/candidate comparison.
Review infrastructure failures without seeing which candidate would benefit, and regrade frozen artifacts when
possible. Keep every attempt; select a retry by execution validity and chronology, never by its score. Check
validation regressions and cost alongside the mean, then repeat promising comparisons under the same budgets.
An unseen task set selected independently of this full-release run is needed for a generalization claim.

Framework-level typed grading failures and artifact-replay receipts would make these safeguards reusable across
benchmarks. Those richer interfaces remain proposals; this contribution adds a validation guard to SkillOpt's
existing scoring boundary without changing the Trainer's result format.
