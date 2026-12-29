# Recipe catalog

Pick a recipe by the task and evaluation protocol. Recipes specify actual integrations; the
[method guide](../methods/index.md) explains algorithm selection independently.

| Recipe | What you need | Methods | What it demonstrates |
|---|---|---|---|
| [SearchQA](searchqa.md) | Prepared SearchQA snippets, pyarrow, model access | SkillOpt | One-turn QA over retrieved snippets with SkillOpt’s pinned split and scorer |
| [OfficeQA](officeqa.md) | Gated dataset, parsed source pages, SkillOpt acting dependencies, model access | GEPA, SkillOpt, Harness², Continual Harness, ReHarness, Meta-Harness Adapter, ACE, AHE Adapter, RRSI Adapter, OPRO; direct chat or Codex harness | Skill optimization for a document agent in the SkillOpt paper's split, seed skill, and scoring |
| [HotpotQA](hotpotqa.md) | Prepared HotpotQA data, pyarrow, model access | GEPA | Answer multi-hop questions over supplied distractor passages |
| [OfficeQA_harbor](officeqa_harbor.md) | Docker, Harbor, a ChatGPT login or a Claude subscription | No adapter (a baseline for methods) | The OfficeQA paper's prompt, scorer and full corpus in Harbor, with an explicit network allowlist |
| [Harvey LAB](harvey_lab.md) | Docker, Harbor, LAB documents, solver login and judge API access | No adapter | Legal document delivery with a separate rubric verifier and scoring coverage |
| [LIBERO to LIBERO-Pro](libero.md) | Python and episode records for analysis, a simulator for a new run | ASPIRE, RATs, RAX, RHO, CaP-Agent0 | Test robot programs after objects move or goals change |
| [MuSiQue](musique.md) | Prepared MuSiQue-Ans data, model access | GEPA | Answer two- to four-hop questions with isolated single-hop questions across splits |
| [AgentDojo](agentdojo.md) | Pinned official checkout, frozen payload logs, Docker, model access | SHE, EvoSafeHarness | Matched victim and grouped frozen TEST comparison; native utility/ASR and explicit error denominators |
| [DTAP](dtap.md) | Pinned DTAP checkout, the EvoSafeHarness release, Docker, model access | EvoSafeHarness, SHE | Defenses searched with direct and indirect attacks, tested on held-out and reworded ones |
| [AgentDyn](agentdyn.md) | Pinned AgentDyn checkout, prepared frozen cases, model access | EvoSafeHarness | Defense bundle search with separate utility and ASR denominators |
| [ServeLearnBench](servelearnbench.md) | Benchmark package, Linux learner environment, model access | MWM; prompt-only comparison configs | Ordered serving episodes and per-window held-out tests |
| [CL-Bench](clbench.md) | continual-learning-bench at `5f8c50e` with the examples' patch, venue environments, Linux, model access | MWM, ReHarness; prompt-only comparison configs | Persistent environment learning over ordered database/poker streams |
| [Lean collaboration](lean-collaboration.md) | Lean/Mathlib, agent hosts, team service | Existing adapter | Multi-agent consumption with shared tools and state |
| [GameWorld](gameworld.md) | Linux, SIGame at `c3437bdc`, Docker, Claude Code, an image-capable Messages endpoint | prompt-only (eval `--adapter none` verified) | Real-time browser games: a program developed on one seed, replayed frozen on held-out seeds |

Before a recipe, the offline [Quick Start](../get-started/quickstart.md) and
[First real-model training](../get-started/first-model.md) run the same loop without benchmark assets.

```{toctree}
:hidden:

harvey_lab
gameworld
```

## Where the files are

Every recipe's code, configs and trained adapters are under `examples/<task>/`; the layout of a task folder and how
to run one are in [`examples/README.md`](https://github.com/Infini-AI-Lab/hermit/blob/main/examples/README.md).
Configuration paths and `eval --adapter` directories resolve against the method config's directory. Stream
launchers can override output directories; use their recipe's explicit output settings. MWM venue text lives
under `utils/benchmark/task-info/mwm/`, with a configurable deployment path.

## What counts as a result

The offline tutorial has constructed scores. A smoke config checks integration on a small subset. A trained
adapter's `.hermit/CARD.md` records its experiment and measured evaluation. These provide different kinds of evidence.

When reproducing, preserve the framework revision, benchmark revision, model identifiers, task splits, complete
config, seed adapter, and scorer. Endpoint availability and model behavior can change independently of the code.
Expected runtime is a planning observation, not a promise; costs depend on models, trajectories, retries, and
candidate evaluation.

[Reproduce a result](../tutorials/reproduce-a-result.md) gives a checklist for matching an existing experiment.
