# Compatibility and current limits

These docs target framework **0.2.0** in this checkout. Preserve the exact Git revision for experiments; version
numbers alone may not distinguish unreleased changes.

## Execution support

| Capability | Current support |
|---|---|
| Core package | Python 3.12+ and Git |
| Local deterministic Quick Start | No model account, GPU, external dataset, or host CLI |
| Context-only workspace generation | macOS and Linux |
| Sandboxed learner programs | Linux with bubblewrap and permitted namespaces, [macOS with Seatbelt](../guides/sandbox.md#native-macos-execution) for supported programs |
| Built-in methods | Prompt-only (the Codex learner on the prompt-only template), Codex, Claude, Pi, OpenCode, DeepSeek Harness, Hermes Agent, GEPA, SkillOpt, MWM, Harness², Continual Harness, ReHarness, Meta-Harness Adapter, ACE, AHE Adapter, RRSI Adapter, EvoSafeHarness, OPRO |
| Workspace deployment | Codex, Claude Code, Pi, mini-swe-agent, OpenCode, DeepSeek Harness, and Hermes Agent |
| A subscription instead of an API key | Codex (`login: chatgpt`) and Claude Code (`login: claude`, CLI 2.1.248 or later, tested on 2.1.318), acting and learning; see [Claude subscription](../guides/claude-subscription.md) |
| Native plugin conversion | Claude Code, Codex, Pi, Hermes, with export restrictions |
| Stdio tool server | `hermit serve DIR`; normally started by the host |
| Generic manifest-driven standalone service lifecycle | Proposed; not implemented |

Recipes can require newer Python versions and additional checkouts. The core package's minimum version does not
guarantee compatibility with every external benchmark.

## Export compatibility

Workspace and plugin paths have different capabilities. A target plugin may refuse context or roles that the same
host accepts through project files. Read the [conversion matrix](../framework/commands.md#what-each-hosts-plugin-carries).
Use the output report to inspect omissions; `--allow-lossy` deliberately changes what the consumer receives.

Workspace deployment uses local source paths for tools. Conversion embeds an adapter copy and uses the installed
framework's stdio server. Neither command guarantees that arbitrary tool dependencies exist on another machine.

## Known limitations

- `agent.name` is the current acting-agent selector. Legacy `pipeline.run` settings remain supported when no agent is named; function-based agents receive `params` and `base` when their signatures declare those keywords.
- Trainer acceptance checks structure; performance selection belongs to the Evolver or your experiment protocol.
- The Trainer's own process is not sandboxed; the acting agent, the judge (when sandboxed), the declared tools and the learner run in sandboxes of their own ([Sandbox design](../developer/sandbox-design.md)), except where the pipeline runs on the host by design (`sandbox.enabled: false`, `environment.runner: host`). A task in its own Harbor environment has no worker: every command and CLI of the agent runs in the task's container, the agent's loop and Hermit's judge in the Trainer's process (the adapter's own code, its context tool and its exports' render, in the strict adapter sandbox), Harbor's verifier in the task's environment (`[verifier] environment_mode` gives it a separate one).
- An isolated network is a network namespace: the only ways out are the forwarded ports and the allowlist proxy, so a program that ignores proxy settings has no route out.
- Budget observation can overshoot with in-flight work; missing usage remains unknown.
- DeepSeek Harness reports no cost: the cost recorded follows the price (the agent's own `price`, else the backend's). Web searches and the requests that summarize a long session's history are not counted, though the session's cost still reads as known, so `budget.usd` can undercount it.
- Hermes Agent's own cost figure is ignored: the cost recorded follows the price. Its auxiliary calls (a compression's summary, ...) are counted from its state database at the turn's end, a resumed session counting only this call's share. The summary Hermes asks for at `max_turns` is reported as a call without tokens, so that session's cost is unknown.
- Crash recovery restores the last completed framework step, not arbitrary external service state.
- The evaluator's `solved_once` threshold is fixed at score 1.0.
- Per-task adapter context comes only through `exports.yaml`'s `context_tool`, consumed by `Session`, the `react` agent, the `codex`, `claude-code`, `pi`, `mini-swe-agent`, `opencode`, `dsh` and `hermes` agents (in a task's Harbor environment too, computed before the session); its template must declare `plugin-portable: false`, and `deploy` and `convert` refuse such adapters.
- The proposed manifest `serve` section, health checks, standalone startup, and relay lifecycle are not supported.
- A model reached through a CLI (`llm: {cli: ...}`, `agent.model: {cli: ...}`) takes text and gives text: tool calls, sampling and structured-output requests are refused ([the model contract](../guides/claude-subscription.md#the-model-contract)). A subscription has no per-token cost, so `budget.usd` bounds nothing on it.
- Harness²'s editors are told of upstream's Codex surface (the `harness2-codex` template); a Claude Code acting agent runs the same tree in its own places, and its execution's stream reaches them rendered in upstream's grammar by `harness2_upstream/render.py`.
- A task set in Harbor's environments (`environment.harbor`) runs a multi-step task (`[[steps]]`) as a stream: one
  environment across its steps, in order, each step verified before the next begins and scored by its own step's
  reward. `run_tasks` and the Trainer keep a stream's rows together; a step called on its own through an Evolver's
  `run_agent` has no turn and ends `stream_order` (unscored). In a task's Harbor environment Codex, Claude Code and
  OpenCode run (the other CLIs are refused there), the adapter's tools are refused (the framework's tool server runs
  on this machine), and so are an agent's `mounts`, `prepare` and `collect`; agent resume is not supported
  ([Benchmarks](../framework/task.md#benchmarks)).

## Earlier command interfaces

Older `evolve` / `run` instructions do not describe this interface. The current experiment commands are
`check`, `train`, and `eval`; consumption uses `deploy` and `convert`. There is no documented automatic
migration of old configurations or learner-state formats. Preserve an old experiment and create a separate
0.2.0 configuration, validating the pipeline, judge, manifest, and splits before spending on a new run.
