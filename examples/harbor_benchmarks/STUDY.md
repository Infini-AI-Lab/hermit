# Reporting a benchmark study

Use the [preparation guide](README.md) to check installation on a separate small
bundle. Reserve a fresh output directory and the complete pinned inputs for each
reported run. Never scale a smoke score up to the release.

## Fixed research sample

By default, prepare the complete eligible partitions below and select at most
50 training, 24 validation and 100 test tasks independently within them.
These are local research budgets. Report the realized counts and the
`panel-v1` label. The sample has no official leaderboard standing.
Compare methods on the same frozen IDs. Keep every task in a smaller split,
including Meta-World's 40/5/5 families. Never fill a shortfall from another
partition. Evaluation-only runs use only the test budget.

Assign repositories, contest days, applications and DocVQA documents to
partitions before sampling. Within each partition, stratify ChartQA by human
and augmented source and the three upstream inputs by their grouping key.
Use one stratum elsewhere. Allocate slots proportionally by largest remainder,
breaking ties by ascending SHA-256 of `panel-v1:42:NAME:SPLIT:GROUP`.
Select the lowest hashes with the task ID in place of GROUP, using UTF-8.
Small strata may receive zero slots. The complete partitions remain in the
bundle and the plan hashes their lists. The checker recomputes the sample
and verifies release coverage against those complete lists.

## Complete study with `--full`

The primary unit is a task. For an evaluation-only release, report the baseline
over all eligible tasks. For an adaptation study, report the mean per-task
difference between the validation-selected adapter and the same agent without
an adapter. Keep the results separate for each benchmark, split protocol and
agent. A change of model, reasoning effort or environment is a separate condition.

| Input | Primary evaluation | Adaptation protocol |
| --- | --- | --- |
| SWE-bench Multilingual | All 300 issues | Separate research split by repository |
| LiveCodeBench Lite v6 | All 1,055 problems in the pinned release | Separate chronological split by contest day |
| OSWorld-Verified | 360 eligible tasks out of 368, disclose the eight login exclusions | Separate research split by application |
| Google MBPP | 500 test tasks, IDs 11–510, zero-shot with public tests | 374 train and 90 validation, exclude ten examples |
| ALFWorld | 134 valid_unseen games | 3,553 train and 140 valid_seen |
| ChartQA | 2,500 questions, report human and augmented scores too | 28,299 train and 1,920 validation |
| DocVQA | Local ANLS on all 5,349 labelled validation questions | Start with 39,463 train questions, remove documents shared with the holdout, reserve development documents as [specified](adapters/docvqa/README.md) |
| Meta-World | Five held-out families in the [goal-observable policy task](adapters/metaworld/README.md) | 40 development families for training and five for selection |

For the first three rows, use an evaluation-only `--full` bundle for the primary
score. Generate a separate bundle with `--full --research` for complete adaptation. The 70/10/20
targets count groups, so task proportions vary. Report the realized split counts.
Do not tune on the primary evaluation and then present its subset as unseen.
Freeze both designs before accessing outcomes and keep their learners isolated.
ChartQA retains the [official cross-split duplicates](adapters/chartqa/README.md).
The default sample has no image overlap. Disclose the repeated images and
questions when reporting the full split.
The DocVQA holdout has no standing on the private test leaderboard. The
Meta-World task measures program synthesis under a specified observation model.

Record the source revisions and checksums, exclusions, licenses, Hermit commit,
Harbor and CLI versions, model snapshots, budgets, retry rules and independent
seeds before running. Verify the source against its release inventory. Counts
alone cannot detect an unrelated export of the same size. Preserve the plan and
its SHA-256 in a dated record outside the mutable run directory.

## Freeze, evaluate and audit

From this example directory, after setup, the following runs the bundled
Meta-World study. Training and evaluation consume quota and require Docker.
Use an empty run directory and a new plan filename for each attempt.

```bash
set -e
py=.local/hermit-env/bin/python
hermit=.local/hermit-env/bin/hermit
bundle=build/meta-study
plan=build/meta-study.json
"$py" bench.py metaworld --source adapters/metaworld/ml45.json --out "$bundle"
"$py" check.py "$bundle" --freeze "$plan"
cfg="$bundle/run.yaml"
# Omit training and final evaluation for evaluation-only bundles.
"$hermit" train --config "$cfg"
"$py" check.py "$bundle" --trained
"$hermit" eval --config "$cfg" --adapter none
"$hermit" eval --config "$cfg" --adapter final
"$py" check.py "$bundle" --report "$plan"
```

The freeze check rejects `--limit` smoke bundles, unexpected coverage and existing runs.
It records hashes of the manifest, task lock, index, split files, group map when
present, task information and configuration. The learner's task-info directory
must contain only its generated README, with no symbolic links. Regenerate older DocVQA bundles
to capture pre-filter counts. Keep this bundle in place, since paths in the
configuration are included. The example uses every assigned training task,
one OPRO proposal, selection by validation mean and one test pass per arm.
Break validation ties by training mean, then candidate order. Never choose
a checkpoint, prompt, split, stopping point or retry based on test scores.

The report checks the frozen files again and reads Hermit's local evaluation
records. It requires exactly one verified reward per test ID per arm, including
genuine zeros. For OPRO it also checks complete candidate scores, selection,
successful finalization and whether the evaluated commit matches the trained
commit. Both `--trained` and `--report` check that the committed instructions
match the validation winner.
Hermit may move the final tag one commit forward to update only the adapter
card after evaluation. Other tag changes invalidate the report.
It reports means in [0,1] and the
paired difference in score units, with counts of improvements, ties and losses.
A failed check means the study is incomplete. Keep the original attempt and
report its failure counts using `python -m hermit.harbor.report` on the evaluation
directory. Never drop difficult tasks, silently replace failures with zeros or
select the best rerun. The file checks assume trusted local records. They cannot
prove source authenticity, execution history or isolation between studies.

## Uncertainty and scope

A single pass describes the frozen tasks. For inferential claims, preregister
independent runs and a sampling model. Keep the arms paired by task and run.
For example, resample whole repositories, contest days, applications, charts
or documents within a run, recomputing the task-weighted difference. Resample
runs separately to capture model variation. State the resampling unit, number of
independent groups, seeds and interval method. Report separate results by family
for the five Meta-World tasks. Five families give weak support for extrapolation.
Avoid treating related pages, repeated trials or simulation seeds as independent
test tasks. If comparing many methods, declare the primary comparison in advance
and account for multiple comparisons. The checker produces descriptive results
only. Retain private per-task data for these analyses without publishing answers,
model transcripts or credentials.
