# Reproduce a published method

A reproduction brings a published learning method into the framework as a template and an Evolver, runs it on one
of the examples under the settings the other methods use, and documents how it differs from the authors' own
code. This page is the contribution guide for that work: what to settle before writing code, what the pull request
must contain, and in which order to verify. It is written from the reproductions already in the repository
([GEPA](../methods/gepa.md), [SkillOpt](../methods/skillopt.md), [Harness²](../methods/harness2.md),
[Continual Harness](../methods/continual_harness.md), [ReHarness](../methods/reharness.md),
[Meta-Harness Adapter](../methods/meta_harness_adapter.md)).

## 1. What the adapter is and what the Evolver is

State, before writing code, which part of the method is the **adapter** (the learned object: the files the acting
agent reads or runs) and which is the **Evolver** (how evidence becomes an update), and name the template and the
Evolver the reproduction adds.

- The template declares the method's levers as learnable paths and must expose them in the form the method uses:
  if the method's skills are executable, the template carries them as files the acting agent can run (for Codex, a
  `SKILL.md` with a `scripts/` directory), not as prose about skills. A method whose harness is more than one text
  file does not fit `prompt-only`.
- Use an existing template where one fits. A new template says which existing ones were considered and why none
  fits (their structure, their fixed paths, what reaches the acting agent).
- Draw the Evolver's step as a flow chart: what it reads, what it calls (the learner, the tools, the rollouts), what
  it writes, and how the final adapter is chosen. The method page carries it
  ([Meta-Harness Adapter](../methods/meta_harness_adapter.md) has one).
- When the framework narrows what the method may change (the acting agent is fixed, only the adapter changes), the
  method's name says so, and the method page states the difference from the paper in its first paragraph.
- Method implementation belongs in `hermit/adapter/templates/<name>/`,
  `hermit/agent/evolver/methods/<name>/` and an example under `examples/<task>/<name>/`.
  Dependency registration in `pyproject.toml` and `hermit/agent/evolver/dependencies.py` follows the instructions
  below. Changes to shared framework behavior need a separate discussion and pull request, which lands before
  the reproduction.
- Task-side adaptations of an acting agent (for example, deploying a memory file into a Codex workspace and
  collecting it afterwards) are application code under `examples/` and are allowed, listed separately in the pull
  request.
- Where the authors publish their code, use it: pin it to a Git commit in a dependency group of `pyproject.toml`
  (`[dependency-groups]`), add the group to `all`, add the same requirements to `METHOD_REQUIREMENTS` in
  `hermit/agent/evolver/dependencies.py` so the missing-dependency error names them, and call the code at its seam, as
  `harness2_upstream` does. When the code cannot be used as is, say so and name, per component, which upstream file
  and function the reimplementation follows.

## 2. The differences from the authors' code

Read the authors' code, not only the paper; the paper omits what the code decides (the Refiner's exact input, the
format of each pass's output, whether a skill is text or a program). The pull request carries one table, **the
authors' implementation against this one**, with a row per dimension and, for every difference, whether it is
forced by the framework, forced by the task, or a decision of the reproduction, and whether it is acceptable or
must still be closed:

| Dimension | What to compare |
|---|---|
| When learning happens | the trigger (a schedule in one episode, every step, on demand), the window the learner reads |
| What the learner sees | the trajectory, tool results, scores, the judge's feedback, reference answers, validation data; what the acting agent sees of the adapter |
| Each component's carrier | text, structured entries with metadata, executable code; who can write it (the Evolver, the acting agent, both) |
| The update | whole rewrite or deltas on named entries; any gate, scoring or selection; rollback |
| Models and budgets | the learner's model, the acting model, effort, turn and time caps, batch or window size |
| What is not ported | loops or features the reproduction leaves out, with the reason |

Keep the method's properties honest: a reproduction that feeds the learner something the authors' code does not
(for example the judge's feedback) must not keep the authors' description of it (for example "label-free"). A
window or batch size that has no counterpart in the authors' setting (their window is fifty actions of one game
episode; ours is a number of questions) is a decision, recorded as one.

Texts the learner reads or writes follow the repository's rules: no dataset facts in learner-facing texts, task
texts informational only, the authors' prompts kept verbatim where they exist and marked where adapted.

## 3. The evaluation protocol

Say which protocol the method is evaluated under, and why, because the two protocols answer different questions:

- **Train / test split.** The Evolver learns on the training split (with or without validation) and the final
  adapter is evaluated frozen on the test split. GEPA and SkillOpt are evaluated this way; so is Continual Harness
  in its `run_codex.yaml`.
- **Streaming.** The test tasks arrive in one order; each task is answered by the current adapter before the
  Evolver learns from it, the adapter is carried to the next task, and the stream's own answers are the result.
  Harness² is evaluated this way, and Continual Harness in its `stream_codex.yaml`; the authors' own setting of
  Continual Harness is streaming (online, reset-free, no held-out tasks).

In the streaming protocol the learner may see each task only after answering it, and the pull request says what
the learner sees of it (with the judge's feedback the stream is online supervision; without it, label-free).

## 4. The first evaluation's settings

We recommend running at least one experiment with GLM 5.3 Flash
(`fireworks/accounts/fireworks/models/glm-5p3-flash`) in both roles, acting and learning: it is cheap enough to
repeat.

Match the comparison settings for the same example, including the runtime. For new OfficeQA runs use the
following settings and measure the baselines with the same CLI as the method.

| Setting | Value |
|---|---|
| Acting model | GLM 5.3 Flash, reasoning effort medium |
| Learning model | GLM 5.3 Flash, reasoning effort medium |
| Harness | Codex in a container per session (`officeqa-codex:0.177.3`), the whole corpus under `docs/` |
| Starting adapter | SkillOpt's initial OfficeQA skill |
| Data | the paper's 50 / 24 / 172 split, or the seed-0 stream of the 172 test questions |
| Evaluation | the 172 test questions, one pass; exact match |
| Baselines | no adapter, the starting adapter, any methods compared directly |

The [published Flash row](../recipes/officeqa.md#the-flash-row) used 0.162.0. Its configs keep that image.
For a new comparison, [build the new image](../recipes/officeqa.md#run-in-the-codex-harness), override
`environment.image=officeqa-codex:0.177.3` for every arm and use separate run names and tree directories.
Report these measurements separately from the published row.

State every deviation from the row (a session wall clock that cannot be matched, a harness the task's own code
fixes) in the table header. Record with the result: the framework commit, the complete config, the model
identifiers and effort, the Codex version and image, the concurrency, the dataset revision, the spending and the
time, and the standard error a one-pass evaluation carries (about 3.7 points at 172 questions). Report paired
differences against the starting adapter, not only accuracies.

## 5. Verification, in order

1. Unit tests with a scripted model: every pass or stage of the Evolver, its rollback path, and the template check
   on the template root, a seed and a broken tree.
2. `check_spec` on the template root and `hermit check` on the example's configs.
3. A lite smoke (a few tasks, a budget cap), after which the trajectories are read, not only the scores: each lever
   the method claims (a skill opened, a helper run, a sub-agent spawned, a memory note written and read back) is
   seen in a session, and a failure is traced to a capability or to the answer's form.
4. The first evaluation under section 4, with its run record.
5. A method page under `docs/methods/`: setup, the step, the parameters (a `literalinclude` of `evolver.yaml`),
   what the reproduction is not; a row in `docs/methods/index.md`, the example's `README.md`, and the results in
   the example's recipe.

## 6. The reproduction's pull request

These rules apply to a pull request that reproduces a published method; other pull requests follow
[CONTRIBUTING.md](https://github.com/Infini-AI-Lab/hermit/blob/main/CONTRIBUTING.md) alone.

- Rebase on the current `main` before opening it and after any later change to `main`; resolve conflicts on the
  branch; run the test suite after the rebase.
- Open it as a draft until the first evaluation has run and its row is in the description.
- The description carries the table of section 2, the protocol of section 3, the settings and result of section 4,
  the list of application-side changes, and what is left out. No attribution lines.
- Complete the [general PR checklist](https://github.com/Infini-AI-Lab/hermit/blob/main/.agents/skills/prepare-pr/references/general-pr-checklist.md)
  and [method reproduction checklist](https://github.com/Infini-AI-Lab/hermit/blob/main/.agents/skills/reproduce-method/references/reproduction-checklist.md).
  Give brief answers with links to the supporting files, runs and records.
- Follow the repository's PR template and [prepare-pr workflow](https://github.com/Infini-AI-Lab/hermit/blob/main/.agents/skills/prepare-pr/SKILL.md)
  to place the answers under `Change`, `Validation` and `Review`. Answer overlapping items once and reference
  existing explanations rather than repeating them.
