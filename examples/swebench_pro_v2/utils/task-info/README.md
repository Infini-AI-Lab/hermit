# SWE-bench Pro V2

642 tasks of 11 open-source repositories (ansible, internetarchive/openlibrary, flipt, qutebrowser, gravitational
teleport, future-architect/vuls, protonmail, element-hq, navidrome, NodeBB, tutao), in Go, Python, JavaScript and
TypeScript: the validated public split of SWE-bench Pro (Scale AI's release v2.0.0). Each task is a pull request's
change to make: its description, the requirements every graded test traces back to, and the new interfaces the tests
call. Each runs in its own Docker container holding the repository at the task's base commit in `/app` (a few in
`/testbed`), its dependencies installed, with no network but the model's. The agent edits the repository until it stops
or 3,000 seconds run out. Its change of the repository (every file it added, changed or removed, committed or not, but for files the
repository's `.gitignore` ignores) is
then collected as a patch and applied in a fresh container of the same image, where the task's hidden tests (those the
change must make pass, and those it must keep passing) decide the score: 1 if they all pass, else 0. Nothing the agent
did to its own container besides the repository's files reaches the tests, and edits to the tests themselves are
reverted before they run.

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

A task's container gets 1 CPU and 4 GB of memory. Nothing the agent writes in one task reaches another.
