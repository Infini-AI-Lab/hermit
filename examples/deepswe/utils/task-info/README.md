# DeepSWE

113 original, long-horizon engineering tasks on 91 open-source repositories (tasks in Python 34, TypeScript 35, Go 34,
JavaScript 5, Rust 5), DeepSWE v1.1 by Datacurve, from the Harbor hub's `datacurve/deep-swe-1-1`. Each task asks for a
feature or a hardening of an existing project, stated as the behaviours it must have; its hidden tests are written
against those behaviours, not against the reference solution's names. Each runs in its own Docker container holding
the repository at the task's base commit in `/app`, its dependencies installed, with no network but the model's. The
agent works on a new branch and commits everything when it is done (the instruction says so), until it stops or 5,400
seconds run out. Its commits (the diff of the base commit and HEAD) are then applied, in a container of their own,
to the pristine repository, where the task's hidden tests decide the score: 1 if every test the change must make pass
passes and no test it must keep passing breaks, else 0. Work the agent did not commit is not graded.

The agent is a coding CLI that Harbor runs inside the task's container, as the container's user with every permission
(no approval prompts) and without web search: Codex (GPT-5.6-Luna) or Claude Code (Claude Haiku 5.5), as the run's
config names. Its loop and its tools are fixed; the adapter is what changes. The adapter is deployed into the task's
working directory as `hermit deploy` lays it out for that CLI:

- every file of the adapter but `.hermit/` is copied to `hermit/<adapter id>/`;
- `ADAPTER.md` is the agent's instructions: a block of the working directory's `AGENTS.md` (Codex) or `CLAUDE.md`
  (Claude Code), after a line that names the folder above;
- `exports.yaml` connects the rest in the CLI's own places: skills, roles (sub-agents) and hooks (run on the CLI's
  lifecycle events, from the adapter's folder). An adapter that exports tools does not run in a task's container: the
  session there is refused.

These deployed files are never part of what is graded, even when the agent commits them. A task's container gets 2
CPUs and 8 GB of memory. Nothing the agent writes in one task reaches another.
