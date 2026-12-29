# Record everyday agent sessions

Start Codex, Claude Code or GitHub Copilot CLI in a project where you already use it. Install and sign in to the native CLI first.
You can use this on its own, without a benchmark, adapter, model configuration or training run.

```bash
hermit codex
hermit claude
hermit copilot
```

The native agent owns the terminal. Its normal keyboard shortcuts, permissions, login, model selection, tools
and resume commands apply. Hermit passes through stdin, stdout, stderr and the exit status.
For instance, `hermit codex resume` opens the Codex session picker. `hermit claude --help` prints Claude Code's help.

## Save the files needed to repeat the work

Say you have `input.csv` and want a report. Run this from the directory holding the data.

```bash
hermit codex --record-file input.csv --record-file report.csv
```

Ask the agent to produce `report.csv`. Correct it as usual. When you finish, exit the agent and list your recordings.

```bash
hermit sessions
```

Each line gives the recording ID, agent, launch directory and exit code (`open` if no exit was recorded).
Use one `--record-file` per regular file, before any agent arguments. Paths are relative to the directory
where you launch Hermit, even if the agent changes directories. A missing file is fine, for instance an output
that does not exist yet. Hermit skips directories and symlinks. File copies are optional. By default the recording
contains the interaction and metadata only.

## What gets saved

Each launch has its own directory under `~/.local/share/hermit/sessions/`. Set `HERMIT_SESSIONS` to choose
a different parent, ideally outside your project. The recording directory is private to your user.

| File or directory | Contents |
|---|---|
| `session.json` | Format version 1, agent, launch directory, times, selected paths and exit code |
| `events.jsonl` | One JSON object per event, in order. User and assistant events have `text`. Tool and result events record the available input and output. Events carry a timestamp, working directory and the native thread and turn IDs when available. |
| `before/`, `after/` | Copies of selected files that existed at launch and exit |
| `turns/` | Copies at assistant replies, linked by the event's `snapshot` field |

**These files can contain sensitive data.** Even without file copies, prompts and tool outputs may contain
credentials or private documents. Recording is local. The agent still communicates with its usual services.
Use the native command directly to work without Hermit recording. Delete a recording's directory to discard
Hermit's copy. The agent manages its own history separately.

## How capture works

Hermit adds a callback for just this process. It leaves the project's settings and the agent's home configuration
unchanged. It never reads terminal keystrokes or screen contents.

- Codex sends a [notification](https://learn.chatgpt.com/docs/config-file/config-advanced#notifications) after a
  completed turn. Hermit also looks for tool calls from that turn in the associated local JSONL rollout. A remote
  session, different log format or interrupted turn may lack some or all events. A user-level `notify` setting
  in `config.toml` takes priority and disables recording. An explicit command-line override can also replace the callback.
- Claude Code sends [hook events](https://code.claude.com/docs/en/hooks) for prompts, tools and replies.
  On older versions Hermit looks up the final reply in that session's transcript. If you supply your own
  `--settings`, Hermit leaves it alone and disables recording.
- Copilot loads a local [plugin](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
  for this launch. Its hooks use the same event names as Claude Code. The plugin files stay under the recording's
  `plugin/` directory. Hermit reads the reply from the transcript named by the Stop hook.

A recording can have no `events.jsonl` if the agent never sends a callback. Recording support depends on the
host version. The initial integrations target local Codex CLI 0.180, Claude Code 2.1 and Copilot CLI 1.0.129
on macOS and Linux.
