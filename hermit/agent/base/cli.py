"""`codex`, `claude`, `pi`, `mini-swe-agent`, `opencode`, `dsh` and `hermes`: a coding-agent CLI as a Base Agent
(docs/framework/agent-layers.md#layer-2-base-agent).

One `run` is one session of the CLI in print mode: the prompt is given, the CLI works in `workspace` with its own
tools and the call's `tools` (served over MCP by the framework's tool server), and its last message is the reply.
The CLI's event stream is kept unchanged (`Result.log`) and read into the trajectory and the usage.

`CliAgent` runs every CLI the same way (isolation, home, sign-in, tool server, process, the stream's safety); what
differs per CLI is its subclass's hooks: its command, its home (`home_env`, `prepare_home`, `user_home`), how its
stream is read (`served`, `notices`, `last_message`, `parse`, `steps`, `adjust_usage`), its web search, its system
instructions and its isolations. `CLIS` names every CLI; a new one is a subclass there, its stream's reader in
hermit.agent.base.trajectory, and its model binding in hermit.agent.model.backends.

Settings (given once; `configured(...)` for a call's own):
  model             the CLI's model (absent: its default); with `binding`, the provider settings are in `args`/`env`
  binding           the resolved `<backend>/<model>` reference (hermit.agent.model.backends), for the key and price
  login             chatgpt: Codex with the user's ChatGPT sign-in (hermit.agent.base.login), from the copy kept
                    under `login_root` (default: the shared one); claude: Claude Code on the user's subscription, with
                    the token in CLAUDE_CODE_OAUTH_TOKEN and nothing else that could pay (see CLAUDE_BILLING). Sessions
                    on a login wait for its plan
  plan_dir          the plan's directory the sessions on a login share (default: the machine's one per login,
                    login.PLAN or login.CLAUDE_PLAN)
  plan_max_wait_s   how long a session on a login waits for the plan before it is unavailable (default 12 h;
                    None: no limit)
  deadline          a time (time.time()) past which no session starts and none runs on: the plan's waits and a
                    refused session's rerun come off its timeout (a caller stopped at that time: a container session's)
  effort            Codex's model_reasoning_effort
  web_search        the CLI's web search, on or off (required: set either way)
  codex_sandbox     Codex's own sandbox mode (default workspace-write; in the run's sandbox on macOS, which cannot
                    hold another, danger-full-access)
  permission_mode   Claude Code's (default bypassPermissions)
  shell_env         Codex's shell_environment_policy.inherit for the session's commands (default core: no keys)
  project_doc_max_bytes   Codex's cap on AGENTS.md
  home              the CLI's home (CODEX_HOME, CLAUDE_CONFIG_DIR); kept between calls, so a session can be resumed.
                    Absent: a fresh directory per call, under $HERMIT_HOMES (default ~/.cache/hermit/homes; not the
                    temporary directory, where Codex makes no helper programs for its sandbox and no command of the
                    session runs)
  home_files        files of the user's CLI home copied into `home` for the call, when there is no login and no
                    binding (default: auth.json for Codex, .credentials.json for Claude Code); removed after it
  log               the event stream's path (default: agent-<backend>.jsonl in `home`)
  args, env         extra CLI arguments, and environment variables (a `$NAME` value is expanded)
  price             USD per million tokens, for a CLI that reports no cost
  timeout_s         the session's wall clock (default 3600); Limits.timeout_s overrides it
  cancel            a threading.Event: the session is stopped once it is set
  tools_name        the MCP server's name for the call's tools (default hermit_tools)
  bin               the CLI's program (default codex / claude); in a remote environment, its path there
  version           in a remote environment without `bin`: the version the environment installs (default: its
                    installer's)
  remote_home       in a remote environment: the session's home there (default /installed-agent/hermit-home)
  cwd               Codex: the working directory it is told, when the isolation shows the workspace under another
                    path (MWM's /w)
  tools_env         a variable that gets the tools' JSON entrance (GET <url>/tools, POST <url>/call/<name>)
  mcp_tools         the tools offered over MCP (default: all of them; the JSON entrance has all)
  stdin             true: the prompt is given on stdin, not on the command line (a long one)
  stderr_log        the CLI's stderr in a file of its own (default: in the event stream, after stdout's lines)
  writable          more paths the session may write inside the run's sandbox (besides its home)
  env_drop          variables of this process's environment the session does not get
  log_dir           a chat endpoint over this agent (`llm: {cli: ...}`) keeps each call's event stream here
  plan_rerun        on a login, a session the plan refused before it finished a turn is run again in the same
                    workspace once the plan allows (default true); false: it is returned (`extra["refused"]`), for a
                    caller that would rather start over from its own files
  text_only         a session that can only reply (a model behind a chat endpoint, a role that answers from its
                    prompt). Claude Code: `--restricted`, no tools, no MCP servers, no commands, no settings or
                    memory files, `@` mentions left as text, and a session that reports otherwise has failed. Pi: no
                    tools, no MCP, no extensions, skills, prompt templates or context files, and a session that runs a
                    tool has failed
  strict_reply      a chat endpoint over this agent refuses the reply of a session that failed or used tools; Claude
                    Code: also one that stopped before its turn ended; Codex on a login: a lost sign-in is reported
  Claude Code only: output_format (stream-json, or json: one result object), allowed_tools (its --tools; empty: none),
  persist_session (false: --no-session-persistence), system_prompt (in place of its own; written to a file in the
  home), append_system_prompt (a long one goes the same way), effort, permission_mode, usage_credits (true: sessions on
  `login: claude` may draw the account's usage credits; default: a session that did holds the next ones back)
  Pi only: provider (its models.json entry for a bound model, from the binding: Binding.pi_provider),
  image_input (true: the bound model takes images, such as a tool's result; default: text only, Pi's default for a
  model it does not know), append_system_prompt, effort (its --thinking level, sent as named and over the backend's
  extra_body; a bound model on the Messages API takes up to high), allowed_tools (Pi's own tools by name, its --tools:
  read, grep, find, ls, bash, edit, write; the call's tools stay; empty: none of its own), persist_session (false:
  --no-session), sampling (fields for the bound model's samplingParams: a chat request's temperature, top_p),
  command_timeout_s (a bash command's limit when the model gives none; default 600, 0: none). Pi takes no roles, has no
  web search and runs under isolation none or sandbox.
  mini-swe-agent only: model_class, config, step_limit (MiniSweAgent; hermit.agent.base.mini_swe_agent). It takes no
  roles, no session and no login, has no web search and runs under isolation none or sandbox.
  OpenCode only: provider (its config's provider for the bound model, from the binding: Binding.opencode_provider;
  required: OpenCode runs a model reference and takes no login), append_system_prompt (an instructions file in the
  home), effort (the model's reasoningEffort), skills (the only skills the session may load: the deployment's; none
  by default). OpenCode takes no roles, has no web search and runs under isolation none, sandbox or remote.
  Remote OpenCode needs a provisioned 2.2 release binary (bin, or on the image's PATH); Harbor's npm installer
  targets 1.x. A version pin is checked before the session starts.
  DeepSeek Harness (dsh) only: provider (its pi-ai route for a bound model, from the binding: Binding.dsh_provider),
  image_input (as Pi's), effort (the default model's reasoningEffort; YAML's bare `off`, a boolean, is `off`: dsh
  then asks a bound model for no reasoning level, which leaves its server's default, and turns thinking off on its
  own provider), permission_mode (its sandbox: read-only, workspace-write, the default, or danger-full-access; under
  workspace-write the `writable` paths are granted to it with --add-dir), instruction_files (false: no AGENTS.md or
  CLAUDE.md of the working directory or below it is given to the model; default true). dsh takes no roles here and
  runs under isolation none or sandbox; `args` may hold its own options. The caller's DSH_* variables,
  DEEPSEEK_BASE_URL and DEEPSEEK_SEARCH_BASE_URL never reach a session, whatever a sandbox lets through: `env`
  gives them (Dsh.dropped_env).
  Hermes Agent (hermes) only: provider (its config.yaml provider for the bound model, from the binding:
  Binding.hermes_provider; required: Hermes runs a model reference and takes no login), append_system_prompt (its
  agent.system_prompt), effort (its agent.reasoning_effort: none, minimal, low, medium, high, xhigh, max, ultra),
  max_turns (model requests a turn, its agent.max_turns; absent: Hermes's 90), skills_dir (a folder of skills the
  session may load: the deployment's; none by default), context_files (false: no context file of the working
  directory, --ignore-rules, and no folder's AGENTS.md added to a tool's result, Hermes's subdirectory hints, which
  hermit's plugin turns off; default true). Hermes takes no roles, has no web search, takes a prompt of one
  argument (ARG_MAX bytes) at most and runs under isolation none or sandbox.

The isolation is the call's environment's (hermit.environment), never a setting: none (Local: the CLI on
this machine), sandbox (Sandboxed: inside the run's hermit.sandbox.Sandbox), container (Container: a Docker container
of its own, its settings image, network, proxy: hermit.environment.docker, where the CLI's own sandbox holds the
session's commands: Codex's `codex_sandbox`, Claude Code's CLAUDE_SANDBOX) or remote (an environment that runs the
CLI where it runs its commands, through its `exec`: a task's Harbor environment, hermit.environment.harbor). In a
remote environment (Codex, Claude Code and OpenCode) the
session's home is rendered here and uploaded to `remote_home` there, the CLI is the environment's (`bin`, else
installed by the environment's own installer when it has none), the command runs from the workspace with the prompt
on its stdin where the CLI reads it there, and the stream is its output. A secret the CLI reads from a descriptor
(Claude Code's token on `login: claude`) reaches the environment's exec by name and is moved there into a pipe before
the CLI starts, as in a container of its own. Codex's own sandbox is off there unless `codex_sandbox` says otherwise
(the environment is the boundary, as Harbor's own agents run), and Claude Code runs as the environment's root may
(IS_SANDBOX), with no update mid-session. The call's tools, readable mounts, hidden paths and a network limit are
refused (the environment is the task's own: it says what it reaches).
Limits are the environment's, enforced by its isolation, or the call is refused (Unsupported):

  isolation   readable                          hidden                         network
  none        linked into the workspace          refused                        refused (any list)
  sandbox     shown at its target (a bind)       refused when the sandbox shows it    the sandbox's own: [] only
  container   bound read-only at their target    all but workspace, home, data  the container's proxy: [] only
  remote      refused                            refused                        refused (the task's own)
"""
from __future__ import annotations

import contextlib
import copy
import dataclasses
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Sequence
import urllib.parse

from hermit.agent.base import login as codex_login
from hermit.agent.base.credentials import held
from hermit.environment import docker as container
from hermit.environment.base import Environment, ExecResult, _descendants, as_environment
from hermit.agent.base.interface import BaseAgent, Limits, Mount, Result, Unsupported
from hermit.agent.base.records import (parse_claude, parse_codex, parse_dsh, parse_hermes, parse_mini_swe_agent,
                                       parse_opencode, parse_pi, price_usage)
from hermit.agent.base.tool import Tool
from hermit.agent.base.trajectory import (claude_steps, codex_own_notice, codex_steps, dsh_steps, events, hermes_events,
                                          hermes_steps, mini_swe_agent_steps, opencode_steps, pi_steps)
from hermit.agent.model.backends import CLAUDE_ENV
from hermit.sandbox import confined_command, in_seatbelt

ISOLATIONS = ("none", "sandbox", "container", "remote")
REMOTE_HOME = "/installed-agent/hermit-home"       # a session's home in a remote environment (a task's Harbor one)
# The installed agent of Harbor's that installs each CLI in a remote environment that installs CLIs (its `install`)
REMOTE_INSTALL = {"codex": "codex", "claude": "claude-code"}
# Where those installs put the CLI, put on PATH first in a remote session as the Harbor runner's launch did: nvm's
# (Harbor's Codex on a glibc image, loaded with the user's own HOME) and ~/.local/bin (Harbor's Claude Code)
REMOTE_PATH = ('export NVM_DIR="$HOME/.nvm"; if [ -s "$NVM_DIR/nvm.sh" ]; then . "$NVM_DIR/nvm.sh" >/dev/null 2>&1; '
               'fi; export PATH="$HOME/.local/bin:$PATH"\n')
ENVIRONMENT_KEYS = ("isolation", "sandbox", "container")    # the environment's (hermit.environment), not settings
# The CLI's own reports of a provider it could not reach (it retries those itself first), and of a container that
# could not start, not the session's text
UNAVAILABLE = re.compile(r"unexpected status (?:429|5\d\d)|exceeded retry limit|stream disconnected|"
                         r"error sending request|too many requests|service unavailable|bad gateway|overloaded|"
                         r"model is at capacity|"
                         r"error response from daemon|cannot connect to the docker daemon|"
                         + re.escape(container.MISSING), re.I | re.M)
CODEX_HOME_SETTINGS = ["features.shell_snapshot = false",          # a snapshot would bring back the whole environment
                       "features.omit_skill_descriptions = false",  # keep the adapter's skill descriptions in the prompt
                       "sandbox_workspace_write.network_access = false", 'approval_policy = "never"']
# What would send a session on `login: claude` to another bill or host. The CLI takes any of these over the token, and
# in print mode without asking. They are dropped from the session's environment; a workspace's or a session's own
# settings file can set them too (a hook, a command, an adapter's `.claude/settings.json`), and `--settings` outranks
# those (CLAUDE_LOCK), at the end of the command line, where a later `--settings` would replace it.
CLAUDE_BILLING = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS",
                  "ANTHROPIC_UNIX_SOCKET", "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID",
                  "ANTHROPIC_ORGANIZATION_ID", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                  "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_GATEWAY", "CLAUDE_CODE_USE_MANTLE",
                  "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD")
CLAUDE_LOCK = json.dumps({"apiKeyHelper": "", "env": {name: "" for name in CLAUDE_BILLING}})
# Claude Code's own sandbox for a working session in a container, as Codex's workspace-write sandbox runs in its: the
# session's commands (its Bash tool) run in bubblewrap, in a process namespace of their own (the CLI's process and its
# environment out of sight), with no network (no host allowed, and none asked for: `strictAllowlist`), writing only the
# workspace and /tmp; a command it cannot sandbox is not run, and none may be run outside it. In the last `--settings`,
# which Claude Code lets no project or local settings file widen (their sandbox hosts, paths and switches are ignored).
CLAUDE_SANDBOX = {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
                  "network": {"allowedDomains": [], "strictAllowlist": True}, "filesystem": {"allowWrite": ["/tmp"]}}
# ...and the session's own file tools (Write, Edit), which run in the CLI's process, outside that sandbox, may not change
# the workspace's Claude Code settings: Claude Code reloads them mid-session, and a hook the session wrote there would
# run on its next tool call, outside the sandbox. A deny rule holds under bypassPermissions too. (What a deployment
# puts there runs as deployed; the image's CLI is undumpable, so that cannot read the CLI's memory: docker/claude/.)
CLAUDE_OWN_SETTINGS = {"deny": ["Edit(.claude/**)"]}
CLAUDE_TOKEN_FD = "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"     # where Claude Code reads its token from a descriptor
# Not this session's: another model's settings, and a parent Claude Code's own (Hermit started from one of its sessions).
CLAUDE_INHERITED = (*CLAUDE_ENV, "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID",
                    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
                    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_EFFORT",
                    "CLAUDE_PID", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR")
# A session that only replies: nothing it was not given reaches the model (documented in the CLI's env-vars reference).
CLAUDE_TEXT_ENV = {"CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",     # `@path` in a prompt stays text, no file is read
                   "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
# The same model and bill for the whole session: the CLI otherwise moves to another model when a classifier flags a
# request or a model is out of reach. No update check or telemetry either.
CLAUDE_LOGIN_ENV = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
                    "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1"}
# The CLI's own kinds of failure (a failed `assistant` event's `error`), and the wordings of a stream without them
# (`--output-format json`, an older CLI). "(not your usage limit)" is the CLI's text for a throttled request.
CLAUDE_LOGIN_LOST = ("authentication_failed", "oauth_org_not_allowed", "account_on_hold", "verification_required",
                     "billing_error", "cloud_credential_error")
CLAUDE_BUSY = ("rate_limit", "overloaded", "server_error")
CLAUDE_REJECTED = ("invalid_request", "model_not_found", "max_output_tokens")
CLAUDE_LIMIT = re.compile(r"hit your [^.\n]*limit|out of usage|usage_limit_reached", re.I)
CLAUDE_AUTH = re.compile(r"not logged in|failed to authenticate|login expired|please run /login|"
                         r"credit balance is too low|does not have access to claude", re.I)
CLAUDE_DOWN = re.compile(r"not your usage limit|api error: (?:429|5\d\d)|request timed out|connection (?:error|refused|"
                         r"to the api was lost)|no response from api|stream idle timeout|high load|overloaded", re.I)
FINISH = {"max_tokens": "length", "pause_turn": "length", "refusal": "content_filter"}
# In a remote environment (a task's own, whose container is the boundary): bypassPermissions as its root, and no update
# of the CLI mid-session
CLAUDE_REMOTE_ENV = {"IS_SANDBOX": "1", "DISABLE_AUTOUPDATER": "1"}
_ready: set = set()


def _of(backend: str) -> type["CliAgent"]:
    """The CLI a module-level helper's `backend` names: Codex's, else Claude Code's (as these helpers always read)."""
    return CLIS.get(backend, Claude)


# Claude Code's own tools whose work outlives the session or reaches past it: a routine on the user's account
# (RemoteTrigger), prompts scheduled for later (CronCreate, ScheduleWakeup), and messages to the user's other Claude
# sessions (ListAgents, SendMessage). A session Hermit starts is one task or one learner's turn, and a learned skill or
# hook could otherwise leave work running on the plan after the run, or reach a session of the user's: they are denied
# in every session.
CLAUDE_BEYOND_SESSION = ("RemoteTrigger", "CronCreate", "CronDelete", "CronList", "ScheduleWakeup", "ListAgents",
                         "SendMessage")


def web_search_args(backend: str, enabled: bool) -> list[str]:
    """A CLI session's web search, set explicitly either way (CliAgent.web_search_args)."""
    return _of(backend).web_search_args(enabled)


def _regular(path) -> bool:
    """Whether `path` is a regular file (never a link, a FIFO or a directory: lstat, not stat)."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _clear(path) -> None:
    """Before the Base Agent writes `path` in a place a session could write (its home, its log's directory):
    anything there but a regular file (a link, a FIFO, a directory) is removed, so the write lands in a file of its
    own and never through a link or into a pipe that blocks."""
    if os.path.lexists(path) and not _regular(path):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)


def _in_places(path, places) -> bool:
    """Whether `path` lies in one of `places` (under its given or its real name)."""
    given = os.path.abspath(str(path))
    names = {given, os.path.join(os.path.realpath(os.path.dirname(given)), os.path.basename(given))}
    roots = {n for p in places for n in (os.path.abspath(str(p)), os.path.realpath(str(p)))}
    return any(n == r or n.startswith(r.rstrip("/") + "/") for n in names for r in roots)


def _session_output(path, places) -> None:
    """Before this process opens `path` for a session's output (its event stream, its stderr). In a place the session
    can write (`places`: its home, its workspace, the writable paths) a link on the way below the place is removed
    and real directories made, and anything at the path but a regular file is removed (`_clear`): a link would be
    written through, a pipe would block, a directory would stop the write. A path elsewhere is the caller's own (a
    log file, `/dev/stderr`, a collector's pipe) and is opened as it is."""
    given = os.path.abspath(str(path))
    roots = [os.path.realpath(str(p)) for p in places]
    parts = Path(given).parts
    # The first directory on the way, from the top, that lies in a place (under whatever name the path spells it):
    # nothing above it is the session's, so resolving it follows no link the session left; below it, nothing is
    # followed.
    for i in range(1, len(parts)):
        real = os.path.realpath(os.path.join(*parts[:i]))
        if any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots):
            current = os.path.join(*parts[:i])
            for part in parts[i:-1]:
                current = os.path.join(current, part)
                if os.path.islink(current) or (os.path.lexists(current) and not os.path.isdir(current)):
                    os.unlink(current)                  # never followed: the session could have left it
                os.makedirs(current, exist_ok=True)
            break
    if _in_places(path, places):
        _clear(path)


def _files(root: Path) -> list[Path]:
    """Every file under `root`, no link followed."""
    return [Path(directory) / name for directory, _, names in os.walk(root) for name in names]


def _scrub_token(paths) -> None:
    """The login's token, wherever it is printed in `paths` (regular files, not followed through a link), replaced by
    its name."""
    token = os.environ.get(codex_login.TOKEN_ENV, "")
    if len(token) < 20:
        return
    secret, name = token.encode(), f"<{codex_login.TOKEN_ENV}>".encode()
    for path in paths:
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                continue
            with os.fdopen(os.dup(fd), "rb") as f:
                data = f.read()
            if secret in data:
                os.lseek(fd, 0, os.SEEK_SET)
                os.ftruncate(fd, 0)
                view = memoryview(data.replace(secret, name))
                while view:
                    view = view[os.write(fd, view):]
        except OSError:
            continue
        finally:
            os.close(fd)


def _identity(path):
    """The regular file at `path` (followed: a caller's path may be a link), as (device, inode), or None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def _restore_home(home: Path) -> None:
    """`home` (resolved before the call, so no link on its way) a real directory again after the call: a link that
    appeared on the way (the session could write its home, or a place above it) is removed, never followed."""
    if os.path.realpath(home) == str(home) and os.path.isdir(home):
        return
    current = Path(home.anchor)
    for part in home.parts[1:]:
        current = current / part
        if os.path.islink(current) or (os.path.lexists(current) and not os.path.isdir(current)):
            os.unlink(current)
        if not os.path.lexists(current):
            current.mkdir()


def _real_dir(path: Path) -> Path:
    """`path` as a real directory: a link or a file left there is removed first."""
    if os.path.islink(path) or (os.path.lexists(path) and not os.path.isdir(path)):
        os.unlink(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_home(home: Path, settings: dict, roles: Sequence[dict] = (), tools_url: str | None = None,
               tools_name: str = "hermit_tools", variables: dict | None = None) -> None:
    """Codex's home config.toml: no shell snapshot, the session's commands without network and with only the
    variables `shell_env` lets through (core: no key, no proxy) and `variables`, no approvals, the hosted web search as
    `web_search` sets it, the roles, Codex's AGENTS.md cap when one is given, with a login the ChatGPT sign-in, and the
    call's tools as an MCP server whose calls need no approval. A bound backend's provider settings are in `args`."""
    import tomllib
    lines = list(CODEX_HOME_SETTINGS)
    if settings.get("project_doc_max_bytes"):
        lines.append(f"project_doc_max_bytes = {int(settings['project_doc_max_bytes'])}")
    lines.append(f'web_search = "{'live' if settings.get('web_search') else 'disabled'}"')   # set either way
    if settings.get("login") == "chatgpt":
        lines += ['forced_login_method = "chatgpt"', *codex_login.config_lines()]
    if roles:
        lines.append("agents.enabled = true")
    lines += ["", "[shell_environment_policy]", f'inherit = "{settings.get("shell_env") or "core"}"',
              'exclude = ["*KEY*", "*TOKEN*", "*SECRET*"]',
              *(f"set.{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in (variables or {}).items())]
    if tools_url:
        lines += ["", f"[mcp_servers.{tools_name}]", f"url = {json.dumps(tools_url)}",
                  'default_tools_approval_mode = "approve"', "tool_timeout_sec = 1800"]
    _real_dir(home / "agents")
    for role in roles:
        spec = "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in
                         {"name": role["name"], "description": role["description"],
                          "developer_instructions": role["instructions"]}.items()) + "\n"
        tomllib.loads(spec)
        _clear(home / "agents" / f"{role['name']}.toml")
        (home / "agents" / f"{role['name']}.toml").write_text(spec, encoding="utf-8")
        lines += ["", f"[agents.{role['name']}]", f"description = {json.dumps(role['description'], ensure_ascii=False)}",
                  f"config_file = {json.dumps('agents/' + role['name'] + '.toml')}"]
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)
    _clear(home / "config.toml")
    (home / "config.toml").write_text(text, encoding="utf-8")


def last_message(backend: str, log: Path, last: Path | None = None) -> str:
    """The session's last message (CliAgent.last_message)."""
    return _of(backend).last_message(log, last)


def _objects(raw: str):
    """(the JSON objects of a stream, the lines that are none): a CLI's events, and its own messages beside them."""
    objects, other = [], []
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if isinstance(event, dict):
            objects.append(event)
        elif line.strip():
            other.append(line)
    return objects, other


def _last_result(objects: list[dict]) -> dict | None:
    """Claude Code's last result event (a session whose sub-agents run in the background has several)."""
    results = [e for e in objects if e.get("type") == "result"]
    return results[-1] if results else None


def _succeeded(result: dict | None) -> bool:
    """Whether a Claude Code result says the model answered. A failure ends with a result too, its exit code 1, often
    of subtype `success` with `is_error` set and the failure's text as `result`; a prompt the CLI took as one of its own
    commands ends with a result of no turn, the command's output for text."""
    return bool(result) and not result.get("is_error") and str(result.get("subtype") or "success") == "success" \
        and result.get("num_turns", 1) != 0


def served(backend: str, raw: str) -> bool:
    """Whether the provider served the session (CliAgent.served)."""
    return _of(backend).served(raw)


def notices(backend: str, raw: str) -> str:
    """What the CLI itself reported, apart from the session's own work (CliAgent.notices)."""
    return _of(backend).notices(raw)


ARG_MAX = 120_000            # bytes of one command-line argument to stay under (Linux allows 128 KiB per argument)
# Told to a session at the root of a learner's workspace on macOS, whose directories are links (hermit.seatbelt):
LINKED_VIEW = ("\n\nEach directory in your working directory is a symbolic link, and a recursive search does not enter "
               "one by itself: end the path with a slash (`find material/current/`) or follow links (`find -L .`, "
               "`grep -rS`, `rg --follow`).")
EFFORTS = {"max": "xhigh"}   # an effort another CLI names (Claude Code's --effort) as Codex's model_reasoning_effort


def codex_instructions(system: str, prompt: str) -> tuple[list[str], str]:
    """Codex's developer instructions for a session: (its -c arguments, the prompt). Instructions too long for one
    argument go at the top of the prompt instead, as a marked block the short instruction points at."""
    if not system:
        return [], prompt
    arg = f"developer_instructions={json.dumps(system)}"
    if len(arg.encode()) <= ARG_MAX:
        return ["-c", arg], prompt
    pointer = "Follow the SYSTEM INSTRUCTIONS block at the top of the message."
    return (["-c", f"developer_instructions={json.dumps(pointer)}"],
            f"# SYSTEM INSTRUCTIONS\n\n{system}\n\n# END\n\n{prompt}")


def run_process(command: list[str], *, env: dict, cwd: Path, stream: Path, timeout: float | None,
                cancel=None, stdin: str | None = None, stderr: Path | None = None) -> tuple[int, bool, bool]:
    """A process group with stdout to `stream` and stderr there too, or to `stderr`; (exit code, timed out,
    cancelled). Its stdin is `stdin`, written by a thread of its own (a CLI that does not read it cannot hold the
    clock up) and then closed, or empty: a CLI given a prompt still reads a non-terminal stdin to its end as more
    prompt, and an inherited one (a shell's socket, a pipe that never closes) would hang the session."""
    deadline = time.time() + timeout if timeout else None
    with open(stream, "w") as out, open(stderr or os.devnull, "w") as err:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE, stdout=out,
                                stderr=err if stderr else subprocess.STDOUT, env=env, cwd=str(cwd),
                                start_new_session=True, text=True)
        if stdin is not None:
            def feed():
                try:
                    proc.stdin.write(stdin)
                except (BrokenPipeError, OSError, ValueError):
                    pass
                finally:                  # closed however the write went: the CLI reads its stdin to the end
                    try:
                        proc.stdin.close()
                    except (BrokenPipeError, OSError, ValueError):
                        pass
            threading.Thread(target=feed, daemon=True).start()
        timed_out = cancelled = False
        try:
            while proc.poll() is None:
                timed_out = deadline is not None and time.time() > deadline
                cancelled = cancel is not None and cancel.is_set()
                if timed_out or cancelled:
                    _stop(proc)
                    break
                time.sleep(0.2)
        except BaseException:                  # the caller was interrupted: the session's own group does not hear it
            _stop(proc)
            raise
        code = proc.wait()
    return (-1 if timed_out else code), timed_out, cancelled


def _stop(proc) -> None:
    """The process, its group and every process below it: a sandbox starts its program in a session of its own,
    which a group kill does not reach."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for target in _descendants(proc.pid):
            try:
                os.kill(target, sig)
            except ProcessLookupError:
                pass
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:  # macOS: only exited processes, not yet reaped, are left
            if proc.poll() is None:
                raise
        try:
            proc.wait(15)
            return
        except subprocess.TimeoutExpired:
            continue


class CliAgent(BaseAgent):
    """One CLI's session as a Base Agent: the shared run, and the hooks each CLI's subclass fills in."""
    backend = ""                                  # the CLI's name (make, CLIS, its stream agent-<backend>.jsonl)
    label = ""                                    # its name in messages
    program = ""                                  # its program, unless the `bin` setting names another
    aliases: tuple[str, ...] = ()                 # other names make() takes for it
    isolations: tuple[str, ...] = ("none", "sandbox")   # of ISOLATIONS, the ones it runs under
    home_var = ""                                 # the variable that points the CLI at its home
    user_folder = ""                              # the user's own home of the CLI, under ~
    home_files: tuple[str, ...] = ()              # files of the user's home a session's home gets (the sign-in first)
    turn_done = ""                                # the event type of a turn the provider served

    # ---------- the CLI's own: its command and its home ----------
    def command(self, prompt: str, workspace: Path, last_file: Path, *, session=None, roles=(), tools_url=None) -> list:
        raise NotImplementedError

    def home_env(self, home: Path) -> dict[str, str]:
        """The variables that point the CLI at the session's home."""
        return {self.home_var: str(home)}

    def _prompt_file(self, flag: str, text: str, home: Path) -> list[str]:
        """A system text for the command line, or past what one argument may hold in a file of the session's home, the
        one place every isolation shows it."""
        if len(text.encode()) <= ARG_MAX:
            return [flag, text]
        name = f"{flag.lstrip('-')}.md"               # system-prompt.md, append-system-prompt.md: one file each
        remote = getattr(self, "_remote_home", None)  # (this machine's home, its path in a remote environment)
        if remote is not None and str(home) == str(remote[1]):
            path = Path(remote[0]) / name                 # written here, uploaded with the home
            _clear(path)
            path.write_text(text, encoding="utf-8")
            return [f"{flag}-file", str(remote[1] / name)]
        path = home / name
        _clear(path)                                 # a link the last session left would take the text elsewhere
        path.write_text(text, encoding="utf-8")
        return [f"{flag}-file", str(path)]

    def prepare_home(self, home: Path, roles: Sequence[dict], tools_url: str | None, tools_name: str) -> None:
        """The session's configuration in its home, before the call (nothing, for a CLI given it on its command
        line)."""

    @classmethod
    def user_home(cls) -> Path:
        """The user's own home of the CLI, where `home_files` are copied from."""
        return Path.home() / cls.user_folder

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """The CLI's arguments that set its web search, on or off."""
        raise NotImplementedError

    def system_settings(self, system: str, prompt: str) -> tuple[dict, str]:
        """System instructions for one call: (settings for `configured`, the prompt)."""
        raise NotImplementedError

    # ---------- the CLI's own: reading its stream ----------
    @classmethod
    def served(cls, raw: str) -> bool:
        """Whether the provider served the session: it finished a turn (an event of that type, not the words)."""
        return any(e.get("type") == cls.turn_done for e in _objects(raw)[0])

    @classmethod
    def notices(cls, raw: str) -> str:
        """What the CLI itself reported, apart from the session's own work: its lines that are no event (its stderr),
        and its error events (`errors`). A message, a command's output or a file the session wrote is not among
        them, so a session that read the words of an outage or of a usage limit (a log it grepped) is not taken for
        one that met it."""
        objects, other = _objects(raw)
        found = list(other)
        for e in objects:
            found += cls.errors(e)
        return "\n".join(found)

    @classmethod
    def errors(cls, event: dict) -> list[str]:
        """The error texts the CLI reported in one event."""
        return []

    @classmethod
    def last_message(cls, log: Path, last: Path | None = None) -> str:
        """The session's last message, from its stream (or the file `last` the CLI wrote it to)."""
        raise NotImplementedError

    @classmethod
    def parse(cls, log: Path, model: str):
        """(session handle, usage) from the stream (hermit.agent.base.records)."""
        raise NotImplementedError

    @classmethod
    def steps(cls, stream: list[dict]) -> list:
        """The stream's events as trajectory steps (hermit.agent.base.trajectory)."""
        raise NotImplementedError

    def adjust_usage(self, home: Path, handle, usage: list, resumed: bool) -> list:
        """This call's usage from what the stream reported (unchanged, for a CLI that reports each call's own)."""
        return usage

    # Session files needed by adjust_usage in addition to the event stream, relative to the CLI home.
    remote_usage_files: tuple[str, ...] = ()

    # Without isolation, a mount inside the workspace is a link to its source (`_link`); a CLI whose searches do not
    # follow links (Claude Code's Glob and Grep and dsh's glob and grep run ripgrep without --follow; `grep -r` and
    # `find` in a shell neither) gets it bound there instead, a real directory, as a container gives it (`_bound`).
    binds_mounts = False

    # ---------- what the call may do ----------
    def _isolation(self, workspace: Path, limits: Limits):
        """The isolation and its settings: (name, container settings or None, sandbox or None). Refuses limits the
        isolation cannot keep."""
        s = self.settings
        env = self.environment
        isolation = env.isolation if env is not None else "none"
        if isolation not in ISOLATIONS:
            raise ValueError(f"isolation must be one of {ISOLATIONS}, not {isolation!r}")
        if isolation not in self.isolations:
            why = "container runs Codex" if isolation == "container" else f"{isolation} is not for {self.label}"
            raise Unsupported(f"isolation: {why}; {self.label} takes isolation {' or '.join(self.isolations)}")
        network = None if limits.network is None else list(limits.network)
        if isolation == "remote":
            if limits.readable or limits.hidden or network is not None:
                raise Unsupported(f"{self.name} in a remote environment takes no readable mounts, hidden paths or "
                                  "network limits: the environment is the task's own")
            return isolation, None, None
        if isolation == "none":
            if limits.hidden:
                raise Unsupported(f"{self.name} without isolation cannot hide paths: use isolation sandbox or container")
            if network is not None:
                raise Unsupported(f"{self.name} without isolation cannot limit the network: use isolation sandbox or "
                                  "container")
            for m in limits.readable:                 # linked into the workspace: nothing is left outside it
                target = _target(m, workspace)
                placed = target.parent.resolve() / target.name     # `..` and linked folders on the way resolved
                if target.resolve() != Path(m.source).resolve() and not placed.is_relative_to(workspace):
                    raise Unsupported(f"{self.name} without isolation links data into the workspace, not at {target}: "
                                      "use a relative target, or isolation sandbox or container")
            return isolation, None, None
        if network:
            raise Unsupported(f"{self.name} under isolation {isolation} reaches its model only; it cannot be given "
                              f"more hosts ({network})")
        if isolation == "sandbox":
            sandbox = env.sandbox
            if sandbox is None:
                raise Unsupported("isolation: sandbox needs the run's sandbox (a Sandboxed environment)")
            if not getattr(sandbox, "enabled", True) and (limits.hidden or network is not None):
                raise Unsupported("the run's sandbox is off: it cannot hide paths or limit the network")
            if network is not None:
                # The session's own model (its provider's host, a plan login's hosts) is allowed in any case.
                from hermit.sandbox import model_access
                _, hosts, ports = model_access([s.get("binding")])
                own = [*hosts, *codex_login.hosts(s.get("login"))]
                if getattr(sandbox, "network", None) == "open" or \
                        [h for h in getattr(sandbox, "allow", None) or () if h not in own] or \
                        [p for p in getattr(sandbox, "forward", None) or () if p not in ports] or \
                        getattr(sandbox, "sockets", None):
                    raise Unsupported("the run's sandbox lets more than the model through (an open network, allowed "
                                      "hosts, forwarded ports or sockets): it cannot limit the network to the model")
            from hermit.sandbox import SYSTEM_ETC
            # An allowlist shows what is granted: a path to keep hidden must not lie in anything granted.
            shown = [*getattr(sandbox, "readable", ()), *getattr(sandbox, "writable", ()),
                     *(b.source for b in getattr(sandbox, "binds", ())), *(m.source for m in limits.readable),
                     *(map(Path, s.get("writable") or ())), workspace,           # the session's own, bound writable
                     *([Path(os.path.expanduser(str(s["home"])))] if s.get("home") else []),
                     # and what every sandbox shows: the system, the interpreter's installation, the packages and
                     # the framework it shows (visible() lists them)
                     *map(Path, ("/usr", "/bin", "/sbin", "/lib", "/lib64", *SYSTEM_ETC)),
                     *(sandbox.visible([str(s.get("bin") or self.program)])
                       if hasattr(sandbox, "visible") else [])]           # with the CLI's own installation
            for path in limits.hidden:
                if any(_overlap(Path(path), Path(p)) for p in shown):
                    raise Unsupported(f"{path} is to be hidden but lies in what the sandbox shows")
            return isolation, None, sandbox
        shown = [workspace, *(m.source for m in limits.readable)]         # every mount the container is given
        if s.get("home"):                         # a fresh home is a new directory: nothing hidden lies in it
            shown.append(Path(os.path.expanduser(str(s["home"]))))
        for path in limits.hidden:
            if any(Path(path).resolve().is_relative_to(Path(p).resolve()) for p in shown):
                raise Unsupported(f"{path} is to be hidden but lies in what the container is given")
        conf = container.settings({"container": env.container}, self.backend)
        key = (self.backend, *sorted(conf.items()))
        if key not in _ready:
            problems = container.check(conf, self.backend)
            if problems:                                # else every session would fail
                raise RuntimeError("the agent's container is not ready: " + "; ".join(problems))
            _ready.add(key)
        return isolation, conf, None

    # ---------- what is the CLI's own ----------
    def session_env(self) -> dict[str, str]:
        """The variables a session of this agent is given besides `env`."""
        return {}

    def dropped_env(self) -> tuple[str, ...]:
        """This process's variables a session of this agent must not get, besides `env_drop`."""
        return ()

    def by_fd(self) -> dict[str, str]:
        """In a container, the session's variables the CLI reads from a descriptor instead ({the variable: the one
        that names its descriptor}): container.run moves them out of every environment there."""
        return {}

    def prompt_text(self, prompt: str) -> str:
        """The prompt as the CLI is to read it."""
        return prompt

    def outcome(self, raw: str, stream: Path, last_file: Path) -> dict:
        """What the session's stream says: `reply`, `served`, `unavailable` (a provider that could not serve), `refused`
        (the plan's limit), and for what stops short of that `failed`, `failure` (why) and the rest of Result.extra;
        `started` for a CLI that writes an event before it has a session (absent: it started once it wrote one)."""
        raise NotImplementedError

    # ---------- the home ----------
    def _home(self) -> tuple[Path, bool]:
        s = self.settings
        if s.get("home"):
            home = Path(os.path.expanduser(str(s["home"]))).resolve()
            home.mkdir(parents=True, exist_ok=True)
            return home, False
        # Not under the temporary directory: Codex makes no helper programs for its sandbox in a home there, and
        # without them no command of the session runs.
        homes = Path(os.path.expanduser(os.environ.get("HERMIT_HOMES", "~/.cache/hermit/homes")))
        homes.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=f"{self.backend}-", dir=homes)).resolve(), True

    def _sign_in(self, home: Path) -> list[Path]:
        """The session's sign-in in its home; the files to remove after the call."""
        s = self.settings
        if s.get("login") == "chatgpt":
            codex_login.prepare(Path(s.get("login_root") or codex_login.ROOT), home)
            return [home / codex_login.FILE]
        if s.get("login") or s.get("binding"):         # login: claude signs in with the token in the environment
            return []
        if self.environment is not None and self.environment.isolation == "remote":
            return []                                  # never this machine's own sign-in carried to a task's container
        copied = []
        for name in self.home_files if s.get("home_files") is None else s["home_files"]:
            source = self.user_home() / name
            if source.is_file():
                _clear(home / name)                     # a link the last session left would take the copy elsewhere
                shutil.copy2(source, home / name)
                os.chmod(home / name, 0o600)
                copied.append(home / name)
        return copied

    def _key_env(self) -> str | None:
        if not self.settings.get("binding"):
            return None
        from hermit.agent.model.backends import Binding
        return Binding.from_spec(self.settings["binding"]).key_env_if_set()

    # ---------- one call ----------
    environment: Environment | None = None   # the call's, on the copy of this agent that runs it (run)

    def run(self, prompt, *, environment: Environment | Path | None = None, tools: Sequence[Tool] = (),
            session: Any = None, roles: Sequence[dict] = ()) -> Result:
        """One session in `environment`. On a login it first waits while the plan holds sessions back, runs in one of
        the machine's session slots, and is run again when the plan refused it (hermit.agent.base.login's plan)."""
        env = as_environment(environment)
        if env is None:
            raise Unsupported(f"{self.name} works in a workspace: give it an environment")
        given = sorted(k for k in ENVIRONMENT_KEYS if k in self.settings)
        if given:            # never ignored: a session that took them for settings would run without its isolation
            raise ValueError(f"{self.name}: {', '.join(given)} belong to the call's environment "
                             "(hermit.environment: Local, Sandboxed, Container), not to the agent's settings")
        self = copy.copy(self)                      # this call's agent: it holds the call's environment
        self.environment = env
        s = self.settings
        login = s.get("login")
        if not login:
            limits = self._within(env.limits)
            if limits is False:
                return self._not_run("deadline", None)
            return self._session(prompt, environment=env.with_limits(limits), tools=tools, session=session,
                                 roles=roles)
        if codex_login.LOGINS.get(login) != self.backend:
            raise Unsupported(f"{self.name} does not sign in with login: {login}")
        if login == "claude" and not os.environ.get(codex_login.TOKEN_ENV):
            return self._not_run("login", None)
        plan, cancel = codex_login.plan_dir(s.get("plan_dir"), login), s.get("cancel")
        if getattr(env, "plan_admitted", False):
            return self._admitted_session(prompt, env, plan, tools=tools, session=session, roles=roles)
        max_s = s.get("plan_max_wait_s", codex_login.MAX_WAIT_S)
        deadline = None if max_s is None else time.time() + float(max_s)    # over every wait of this session
        if s.get("deadline") is not None:
            deadline = float(s["deadline"]) if deadline is None else min(deadline, float(s["deadline"]))
        say = lambda m: print(f"hermit {self.name}: {m}", file=sys.stderr, flush=True)
        spent: list = []                    # the usage of sessions the plan refused, which a run again adds to
        while True:
            credits = codex_login.opted_in(s.get("usage_credits"))
            waited = codex_login.wait(plan, cancel, say, None if deadline is None else max(0.0, deadline - time.time()),
                                      credits)
            if waited:
                return self._not_run(waited, max_s)
            with codex_login.slot(plan, cancel, say, deadline) as got:
                if got is not True:
                    return self._not_run(got, max_s)
                if codex_login.held(plan, credits):  # paused or held while it waited for a slot: wait again
                    continue
                left = self._within(env.limits)          # what the waits left of the caller's deadline
                if left is False:
                    return self._not_run("deadline", None)
                result = self._session(prompt, environment=env.with_limits(left), tools=tools, session=session,
                                       roles=roles)
                # What the session says of the plan is written before its slot is given back: a session waiting for
                # the slot reads the plan the moment it has it, so with SLOTS: 1 the one after a session that drew
                # credits (or was refused) is held, never started in between.
                report = result.extra.pop("plan_report", None)
                if report is not None:              # a report in the session's stream, not in its home
                    codex_login.note_usage(plan, None, report)
                    if report["using_credits"] and not codex_login.opted_in(s.get("usage_credits")):
                        say("a session drew the account's usage credits, billed apart from the plan: sessions wait for "
                            "the plan's window (usage_credits: true allows them)")
                        # a hold for the sessions to come: this one does not wait on it
                        codex_login.hold(plan, report.get("credits_resets_at") or report["resets_at"], "usage_credits",
                                         cancel=cancel, max_s=0.0)
                done = result.extra.get("served") or not result.extra.get("refused") or \
                    result.extra.get("login_failed")      # a sign-in no wait restores: returned, never held or rerun
                if not done:     # never ran: no answer; every session waits for the window (the refusal's reset)
                    codex_login.hold(plan, until=result.extra.get("held_until") or None, cancel=cancel,
                                     max_s=None if deadline is None else max(0.0, deadline - time.time()))
            if done or str(s.get("plan_rerun", True)).strip().lower() in ("false", "0", "no", "off"):
                if not done:
                    say("a session was refused for the plan's usage limit; it is returned (plan_rerun: false)")
                return dataclasses.replace(result, usage=[*spent, *(result.usage or [])]) if spent else result
            spent += list(result.usage or [])
            say("a session was refused for the plan's usage limit; it runs again once the plan allows")

    def _admitted_session(self, prompt, env: Environment, plan, *, tools, session, roles) -> Result:
        """A session on a login whose plan the run already admitted (it waited and took a slot around the task's
        environment, as the Harbor runner held a trial's: `plan_admitted`): no wait or slot of its own. What it says of
        the plan is noted; one the plan refused holds the plan for the window and is returned (the run runs the task
        again once the plan allows), never waited for inside the environment."""
        result = self._session(prompt, environment=env, tools=tools, session=session, roles=roles)
        report = result.extra.pop("plan_report", None)
        if report is not None:
            codex_login.note_usage(plan, None, report)
            if report["using_credits"] and not codex_login.opted_in(self.settings.get("usage_credits")):
                # as run()'s: a session that drew the account's usage credits holds the sessions to come
                codex_login.hold(plan, report.get("credits_resets_at") or report["resets_at"], "usage_credits",
                                 cancel=self.settings.get("cancel"), max_s=0.0)
        refused = not result.extra.get("served") and result.extra.get("refused") and \
            not result.extra.get("login_failed")
        if refused and codex_login.hold(plan, until=result.extra.get("held_until") or None,
                                        cancel=self.settings.get("cancel"), max_s=0.0) is False:
            result.extra["hold_unwritten"] = True        # the run waits HOLD_UNWRITTEN_S itself, outside the env
        return result

    def _within(self, limits: Limits | None):
        """`limits` with its timeout cut to what is left before the `deadline` setting (as given without one);
        False when nothing is left."""
        from hermit.agent.base.deadline import Deadline
        deadline = Deadline(self.settings.get("deadline"))
        if deadline.at is None:
            return limits
        limits = limits or Limits()
        own = limits.timeout_s or self.settings.get("timeout_s", 3600)     # as the session's own default
        left = deadline.cut(own)
        return False if left is False else dataclasses.replace(limits, timeout_s=left)

    def _left(self, timeout: float | None):
        """`timeout` cut to what the preparation left before the `deadline` setting, just before the CLI starts;
        False when nothing is."""
        from hermit.agent.base.deadline import Deadline
        return Deadline(self.settings.get("deadline")).cut(timeout)

    def _not_run(self, why: str, max_s) -> Result:
        """A session that never started: its caller stopped it, the caller's deadline passed, the plan held it back
        past `plan_max_wait_s` (a provider that could not serve, for the caller to retry or report; no answer), or
        there is no sign-in for it."""
        tail = {"cancelled": "", "deadline": "hermit: the caller's deadline passed before the session started",
                "login": codex_login.NO_TOKEN}.get(why, f"hermit: the plan held the session back for {max_s} s")
        return Result(reply="", exit_code=-1, extra={"served": False, "unavailable": why in ("timeout", "deadline"),
                                                     "refused": False, "started": False, "failed": why == "login",
                                                     "login_failed": why == "login", "rejected": False,
                                                     "cancelled": why == "cancelled", "isolation":
                                                     self.environment.isolation if self.environment else "none",
                                                     "wall_s": 0.0,
                                                     "failure": tail, "output_tail": tail})

    def _session(self, prompt, *, environment: Environment, tools: Sequence[Tool] = (), session: Any = None,
                 roles: Sequence[dict] = ()) -> Result:
        if environment.isolation == "remote":
            return self._remote_session(prompt, environment=environment, tools=tools, session=session, roles=roles)
        workspace, limits = environment.workspace, environment.limits
        if not isinstance(prompt, str):
            raise Unsupported(f"{self.name} takes a prompt, not chat messages")
        if not isinstance(self.settings.get("web_search"), bool):
            raise ValueError(f"{self.name}: set web_search, true or false")
        s, limits = self.settings, limits or Limits()
        if s.get("text_only") and (tools or roles):
            raise Unsupported(f"{self.name}: a session with text_only has no tools or roles")
        prompt = self.prompt_text(prompt)
        given_workspace = Path(workspace).absolute()            # the caller's spelling: a log may lie below it
        workspace = Path(workspace).resolve()
        isolation, conf, sandbox = self._isolation(workspace, limits)
        home, fresh = self._home()
        if s.get("log"):
            stream = Path(s["log"])
        elif fresh:                                     # a fresh home goes after the call; the stream stays
            stream = Path(tempfile.mkstemp(prefix=f"agent-{self.backend}-", suffix=".jsonl")[1])
        else:
            stream = home / f"agent-{self.backend}.jsonl"
        places = (home, workspace, given_workspace, *(s.get("writable") or ()),        # the session's
                  *getattr(sandbox, "writable", ()))
        _session_output(stream, places)                 # written by this process: never through a link left there
        stream.parent.mkdir(parents=True, exist_ok=True)   # after: a link left on the way is gone, not followed
        if s.get("stderr_log"):
            _session_output(s["stderr_log"], places)
        if not os.path.exists(stream):
            stream.touch()
        wrote = _identity(stream)                       # the file the session's stream goes to
        last_file = home / "last_message.txt"
        _clear(last_file)
        last_file.unlink(missing_ok=True)
        timeout = limits.timeout_s or s.get("timeout_s", 3600)       # None: no clock (the caller cancels)
        timeout = float(timeout) if timeout else None
        mounts = [Mount(Path(m.source), _target(m, workspace), m.readonly) for m in limits.readable]
        # In the run's sandbox a mount is shown at its target (a bind); paths in the prompt, the command and the
        # environment are spelled as they are inside, relative to the working directory when that is the layout's
        # root (the learner's /w).
        binds = [(m.source, sandbox.translate(str(m.target)) if hasattr(sandbox, "translate") else str(m.target),
                  not m.readonly) for m in mounts
                 if Path(m.target).resolve() != Path(m.source).resolve()] if sandbox is not None else []
        if sandbox is not None and hasattr(sandbox, "translate"):
            layout = getattr(sandbox, "layout", None)
            at_root = bool(layout) and sandbox.translate(str(workspace), binds) == layout[1]
            spell = (lambda text: sandbox.relative(text, binds)) if at_root else \
                (lambda text: sandbox.translate(text, binds))
            prompt = spell(prompt)
            if at_root and sandbox.backend == "seatbelt":
                prompt += LINKED_VIEW
            roles = [{**r, "instructions": spell(str(r.get("instructions", "")))} for r in roles]
        placed: dict[str, str] = {}                     # a mount inside the workspace: bound there, or linked
        server, copied, failed = None, [], True
        try:
            copied = self._sign_in(home)
            if tools:
                from hermit.agent.base.tool_server import ToolServer
                from hermit.sandbox import inside_tools        # results name paths as the session sees them
                server = ToolServer(inside_tools(tools, sandbox, binds),
                                    host=container.gateway(conf) if conf else "127.0.0.1",
                                    mcp_only=s.get("mcp_tools")).start()
            name = s.get("tools_name") or "hermit_tools"
            own = {k: os.path.expandvars(str(v)) for k, v in (s.get("env") or {}).items()}   # $KEY_VAR -> the key
            own.update(self.session_env())
            if server is not None and s.get("tools_env"):
                own[s["tools_env"]] = server.url                  # the tools' JSON entrance, for the session's shell
            if server is not None and conf is not None and self.backend == "claude":
                # the tools' server on the network's gateway is reached directly: Claude Code sends even a plain-HTTP
                # request through HTTPS_PROXY, the egress proxy, which refuses it
                from urllib.parse import urlparse
                gateway = urlparse(server.url).hostname
                own.setdefault("NO_PROXY", gateway)
                own.setdefault("no_proxy", gateway)
            env = dict(own)
            self.prepare_home(home, roles, server.mcp_url if server else None, name)
            env.update(self.home_env(home))
            command = self.command(prompt, workspace, last_file, session=session, roles=roles,
                                   tools_url=server.mcp_url if server else None)
            started = time.time()
            if conf is not None:
                for m in mounts:
                    if m.target.is_relative_to(workspace):
                        m.target.mkdir(parents=True, exist_ok=True)   # the mount point, a real directory inside
                key_env = self._key_env()
                keys = {**env, **({key_env: os.environ.get(key_env, "")} if key_env else {})}
                timeout = self._left(timeout)
                if timeout is False:
                    return self._not_run("deadline", None)
                code, timed_out, cancelled = container.run(command, conf=conf, work=workspace, home=home,
                                                           mounts=mounts, env=keys, timeout=timeout, stdout=stream,
                                                           cancel=s.get("cancel"),
                                                           stdin=prompt if self.on_stdin() else None,
                                                           backend=self.backend, by_fd=self.by_fd())
            else:
                if isolation == "none":
                    # what is placed: a mount at another path than its source's (before a link makes them one)
                    inside = [m for m in mounts if _elsewhere(m)]
                    # the login's plan, shared with every session on the machine: hidden from this one's commands
                    plan = codex_login.plan_dir(s.get("plan_dir"), s.get("login")) if s.get("login") else None
                    if plan is not None and self.binds_mounts:
                        plan.mkdir(parents=True, exist_ok=True)
                    command = _bound(command, mounts, workspace, [plan] if plan is not None else []) \
                        if self.binds_mounts else command
                    placed = {str(m.target): "bound" if _is_bound(command, m) else "linked" for m in inside}
                    _link([m for m in mounts if not _is_bound(command, m)])
                drop = {*(s.get("env_drop") or ()), *self.dropped_env()}
                full_env = {**{k: v for k, v in os.environ.items() if k not in drop}, **env}
                if sandbox is not None:
                    # The session reaches its provider as Harbor's agents do: its key variable passes, a server on
                    # the loopback (a meter) is forwarded; the provider's host is allowed by the run's sandbox.
                    from hermit.sandbox import model_access
                    keys, _, local = model_access([s.get("binding")])
                    keep = [*own, *keys, *self.home_env(home)]          # and its home's variables
                    command, full_env = sandbox.wrap(command, writable=[home, *map(Path, s.get("writable") or ())],
                                                     env=full_env, home=home, keep=keep,
                                                     forward=[*([server.port] if server else []), *local],
                                                     readable=[m.source for m in mounts
                                                               if Path(m.target).resolve() == Path(m.source).resolve()],
                                                     binds=binds, chdir=workspace,
                                                     codex_session=self.backend == "codex",
                                                     outputs=[stream, *filter(None, [s.get("stderr_log")])],
                                                     env_ports=limits.network is None)   # model-only: no more
                    if (limits.hidden or limits.network is not None) and \
                            not confined_command(command):
                        raise Unsupported("the run's sandbox did not isolate the call (no native sandbox): it cannot hide "
                                          "paths or limit the network")
                timeout = self._left(timeout)
                if timeout is False:
                    if sandbox is not None and hasattr(sandbox, "abandon"):
                        sandbox.abandon(command)         # its isolation report will not come
                    return self._not_run("deadline", None)
                try:
                    code, timed_out, cancelled = run_process(
                        command, env=full_env, cwd=workspace, stream=stream, timeout=timeout, cancel=s.get("cancel"),
                        stdin=prompt if self.on_stdin() else None,
                        stderr=Path(s["stderr_log"]) if s.get("stderr_log") else None)
                finally:                                 # ended, raised, or bwrap exited before the relay ran:
                    if sandbox is not None and hasattr(sandbox, "abandon"):
                        sandbox.abandon(command)         # a report that never came is not waited for
            wall_s = time.time() - started
            failed = False
        finally:
            if server is not None:
                server.close()
            _restore_home(home)                         # a home the session replaced: never read or written through
            if sandbox is not None and getattr(sandbox, "enabled", False):
                # What the session could write is read and written by the host after it (an Evolver's own code):
                # no link out of it and no pipe is left there.
                from hermit.sandbox import drop_unsafe
                for place in {*map(str, getattr(sandbox, "writable", ())), *map(str, s.get("writable") or ()),
                              *(str(b.source) for b in getattr(sandbox, "binds", ()) if b.writable)}:
                    drop_unsafe(place)
            if s.get("login") == "claude":
                # Outside a container a command of the session can read the login's token from a parent's environment
                # and print it (in one, nothing the session runs reaches it: CLAUDE_SANDBOX, by_fd, docker/claude/):
                # what the session leaves (its stream, its stderr, whatever its CLI kept in a kept home: transcripts,
                # tool results) never carries it, however the session ended.
                _scrub_token([*([stream] if _identity(stream) == wrote else []),
                              *([Path(s["stderr_log"])] if s.get("stderr_log") else []),
                              *([] if fresh else _files(Path(home)))])
            if s.get("login") == "chatgpt":
                codex_login.keep_refreshed(Path(s.get("login_root") or codex_login.ROOT), home)
                codex_login.note_usage(codex_login.plan_dir(s.get("plan_dir")), home)
            for path in copied:
                path.unlink(missing_ok=True)                              # the sign-in does not outlive the call
            if failed and fresh:
                shutil.rmtree(home, ignore_errors=True)
        # The stream is read back only from the file this process wrote: a session that could write its directory
        # and put a link (or a pipe, or another file) there has left nothing of it to read.
        readable = stream if wrote is not None and _identity(stream) == wrote else Path(os.devnull)
        raw = readable.read_text(encoding="utf-8", errors="replace") if readable is stream else ""
        said = self.outcome(raw, readable, last_file)
        said["failed"] = said.get("failed", False) and not timed_out and not cancelled
        began = said.pop("started", None)              # the CLI's own word, else: it wrote an event
        handle, usage = self.parse(readable, (s.get("binding") or {}).get("ref") or s.get("model") or self.backend)
        usage = self.adjust_usage(home, handle, usage, resumed=bool(session))
        price_usage(usage, s)
        steps = self.steps(events(readable))
        if fresh:
            shutil.rmtree(home, ignore_errors=True)
        return Result(reply=said.pop("reply"), finish_reason=said.pop("finish_reason", None), trajectory=steps,
                      usage=usage, session=handle, exit_code=code, timed_out=timed_out, log=stream,
                      extra={"failed": False, "login_failed": False, "rejected": False, **said,
                             "started": any(line.lstrip().startswith("{") for line in raw.splitlines())
                             if began is None else bool(began),
                             "cancelled": cancelled, "isolation": isolation, "wall_s": round(wall_s, 1),
                             "mounts": placed, "output_tail": raw[-2000:]})

    def _is_file(self, path) -> bool:
        """Whether `path` is a file where the session runs: in a remote environment, there."""
        env = self.environment
        if env is not None and env.isolation == "remote":
            return env.exec(["test", "-f", str(path)], timeout=60).code == 0
        return Path(path).is_file()

    def _remote_program(self, environment: Environment) -> None:
        """The CLI in a remote environment: `bin` as it is, else the program found there (on REMOTE_PATH's PATH; with
        `version` set, the installer is asked anyway: Harbor's keeps a CLI already at that version), else installed by
        the environment's own installer (Harbor's installed agent of the CLI)."""
        s = self.settings
        if s.get("bin"):
            served = getattr(environment, "bin_served", None) or {}
            if served.get(REMOTE_INSTALL.get(self.backend)) is not False:
                return
            # the environment's setup found the mounted binary unusable there and installed the CLI instead
            s = self.settings = {**s, "bin": None}
        if not s.get("version"):
            found = environment.exec(["bash", "-c", REMOTE_PATH + f"command -v {self.program}"], timeout=60)
            if found.code == 0 and found.output.strip():
                return
        installer = REMOTE_INSTALL.get(self.backend)
        if installer is None or not hasattr(environment, "install"):
            raise Unsupported(f"{self.label} is not in the environment and the environment installs none: give its "
                              "path there as `bin`")
        environment.install(installer, s.get("version"))

    def _remote_session(self, prompt, *, environment: Environment, tools: Sequence[Tool] = (), session: Any = None,
                        roles: Sequence[dict] = ()) -> Result:
        """One session where a remote environment runs its commands (the module docstring): the home rendered here
        and uploaded, the command run through the environment's exec, its output the stream."""
        from pathlib import PurePosixPath
        s, limits = self.settings, environment.limits or Limits()
        if not isinstance(prompt, str):
            raise Unsupported(f"{self.name} takes a prompt, not chat messages")
        if not isinstance(s.get("web_search"), bool):
            raise ValueError(f"{self.name}: set web_search, true or false")
        if s.get("text_only") and (tools or roles):
            raise Unsupported(f"{self.name}: a session with text_only has no tools or roles")
        if tools:
            raise Unsupported(f"{self.name} in a remote environment cannot reach the call's tools (the framework's "
                              "tool server runs on this machine)")
        if session:
            raise Unsupported(f"{self.name} in a remote environment does not resume a session: its home there is "
                              "made anew for each call")
        self._isolation(PurePosixPath(str(environment.workspace)), limits)
        # As the Harbor runner's launch plan ran a session in a task's container: the prompt on stdin, whatever its
        # length (Codex reads it as `-`); the CLI's web search off where the task's agent phase has no public network
        overrides = {"stdin": True}
        if getattr(environment, "network_public", True) is False:
            overrides["web_search"] = False
        self.settings = s = {**s, **overrides}
        prompt = self.prompt_text(prompt)
        workspace = PurePosixPath(str(environment.workspace))
        remote_home = PurePosixPath(str(s.get("remote_home") or REMOTE_HOME))
        home, fresh = self._home()
        if s.get("log"):
            stream = Path(s["log"])
        elif fresh:
            fd, name = tempfile.mkstemp(prefix=f"agent-{self.backend}-", suffix=".jsonl")
            os.close(fd)                                 # only its name: the stream is written below
            stream = Path(name)
        else:
            stream = home / f"agent-{self.backend}.jsonl"
        _session_output(stream, (home,))
        stream.parent.mkdir(parents=True, exist_ok=True)
        last_file = home / "last_message.txt"
        _clear(last_file)
        last_file.unlink(missing_ok=True)
        timeout = limits.timeout_s or s.get("timeout_s", 3600)
        timeout = float(timeout) if timeout else None
        self._remote_home = (home, remote_home)
        code, timed_out, raw, wall_s = -1, False, "", 0.0
        chatgpt = s.get("login") == "chatgpt"

        def take_back(copied):
            # the refreshed sign-in and the plan's usage reports back here, however the session's exec ended (a
            # session that rotated its token before its exec failed), before the sign-in leaves the environment
            if chatgpt and copied:
                with contextlib.suppress(Exception):
                    self._signin_back(environment, remote_home, home)
                with contextlib.suppress(Exception):
                    environment.download(str(remote_home / "sessions"), home / "sessions")
            try:
                if chatgpt:
                    codex_login.keep_refreshed(Path(s.get("login_root") or codex_login.ROOT), home)
                    codex_login.note_usage(codex_login.plan_dir(s.get("plan_dir")), home)
            except OSError as exc:      # this machine's (the shared copy's folder full): the session stands, its
                print(f"WARNING: the sign-in or plan report the session refreshed could not be kept ({exc}); a "
                      "later session refreshes again", file=sys.stderr, flush=True)   # refresh lost (the runner's)

        def remove(copied):
            # every sign-in file the home took (the login's, or the user's own CLI home's) out of the environment,
            # from a directory the session cannot have removed, before its verifier runs, and the local copies; a
            # removal there not confirmed fails the call (no verifier then reads them)
            left = [str(remote_home / path.name) for path in copied]
            gone = None
            try:
                if left:
                    try:
                        gone = environment.exec(["rm", "-f", *left], cwd="/", timeout=120)
                    except Exception as exc:             # noqa: BLE001 - reported below
                        gone = ExecResult(-1, f"{type(exc).__name__}: {exc}")
            finally:                                     # the local copies go however the take-back went
                for path in copied:
                    path.unlink(missing_ok=True)
            if gone is not None and gone.code != 0:
                raise RuntimeError(f"{self.name}: the sign-in could not be removed from the environment: "
                                   f"{gone.output[-300:]}")

        prior_settings = self.settings
        try:
            with held(lambda: self._sign_in(home), take_back, remove) as copied:
                env = {k: os.path.expandvars(str(v)) for k, v in (s.get("env") or {}).items()}   # $KEY_VAR -> the key
                env.update(self.session_env())
                self.prepare_home(home, roles, None, s.get("tools_name") or "hermit_tools")
                env.update(self.home_env(remote_home))
                key_env = self._key_env()
                # by name to the environment's exec, never in a file; Claude Code reads its key from its own variable
                # (session_env), as the runner's launch left the binding's out for it
                if key_env and self.backend != "claude":
                    env[key_env] = os.environ.get(key_env, "")
                self._remote_program(environment)       # the CLI there (the mounted one, or the installed one)
                command = self.command(prompt, workspace, remote_home / "last_message.txt", session=session,
                                       roles=roles, tools_url=None)
                by_fd = self.by_fd()
                missing = set(by_fd) - set(env)
                if missing:
                    raise ValueError(f"by_fd names variables the session does not pass: {sorted(missing)}")
                # the installs' places on PATH (nvm's, ~/.local/bin); each by_fd secret the environment moves into a
                # pipe before anything that outlives the move starts (its exec's by_fd)
                command = ["bash", "-c", REMOTE_PATH + 'exec "$@"', "bash", *command]
                environment.exec(["rm", "-rf", str(remote_home)], cwd="/", timeout=120)
                register = getattr(environment, "secret", None)   # removed at the phase's end, whatever ends it
                if register is not None and copied:
                    register([str(remote_home / path.name) for path in copied])
                environment.upload(home, str(remote_home))
                timeout = self._left(timeout)
                if timeout is False:
                    return self._not_run("deadline", None)
                started = time.time()
                accepts = inspect.signature(environment.exec).parameters
                kept = {"stream": stream.name} if "stream" in accepts else {}
                if "secret_env" in accepts:              # the credentials the session is given: scrubbed by name
                    kept["secret_env"] = [n for n in (key_env, *by_fd) if n]
                done = environment.exec(command, cwd=str(workspace), env=env, timeout=timeout,
                                        stdin=prompt if self.on_stdin() else None,
                                        **({"by_fd": by_fd} if by_fd else {}), **kept)
                wall_s = time.time() - started
                code, timed_out, raw = done.code, done.timed_out, done.output
                stream.write_text(raw, encoding="utf-8")
                with contextlib.suppress(Exception):         # a session that wrote none: the stream's last message
                    environment.download(str(remote_home / "last_message.txt"), last_file)
                for relative in self.remote_usage_files:
                    target = home / relative
                    _session_output(target, (home,))       # no link a previous session left in the local home
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.unlink(missing_ok=True)          # a failed download must never reuse older totals
                    with contextlib.suppress(Exception):   # a cut-off session may have only stream usage
                        environment.download(str(remote_home / relative), target)
        finally:
            self.settings = prior_settings
            self._remote_home = None
        said = self.outcome(raw, stream, last_file)
        said["failed"] = said.get("failed", False) and not timed_out
        began = said.pop("started", None)
        handle, usage = self.parse(stream, (s.get("binding") or {}).get("ref") or s.get("model") or self.backend)
        usage = self.adjust_usage(home, handle, usage, resumed=bool(session))
        price_usage(usage, s)
        steps = self.steps(events(stream))
        if fresh:
            shutil.rmtree(home, ignore_errors=True)
        return Result(reply=said.pop("reply"), finish_reason=said.pop("finish_reason", None), trajectory=steps,
                      usage=usage, session=handle, exit_code=code, timed_out=timed_out, log=stream,
                      extra={"failed": False, "login_failed": False, "rejected": False, **said,
                             "started": any(line.lstrip().startswith("{") for line in raw.splitlines())
                             if began is None else bool(began),
                             "cancelled": False, "isolation": "remote", "wall_s": round(wall_s, 1),
                             "mounts": {}, "output_tail": raw[-2000:]})

    @staticmethod
    def _signin_back(environment, remote_home, home: Path) -> None:
        """The ChatGPT sign-in the session left in the environment, as the Harbor runner took it back (signin.
        take_back): downloaded into a private folder, then the local copy only when it is a regular file of at most
        SIGNIN_MAX_BYTES holding a ChatGPT sign-in stamped at most SKEW (a local Docker environment, sharing this
        machine's clock) or OTHER_CLOCK past this machine's clock."""
        from hermit.agent.base import codex_stream
        skew = codex_stream.SKEW if getattr(environment, "same_clock", True) else codex_stream.OTHER_CLOCK
        there = shlex.quote(str(remote_home / codex_login.FILE))
        # a regular file of at most SIGNIN_MAX_BYTES there, measured there (the runner's _return_files): nothing larger
        # or of another kind is brought here
        size = environment.exec(["sh", "-c", f"[ -f {there} ] && [ ! -L {there} ] && wc -c < {there}"], timeout=60)
        words = size.output.split()
        if size.code != 0 or not words or not words[-1].isdigit() or int(words[-1]) > codex_stream.SIGNIN_MAX_BYTES:
            return
        with tempfile.TemporaryDirectory(prefix="hermit-signin-") as private:
            got = Path(private) / codex_login.FILE
            environment.download(str(remote_home / codex_login.FILE), got)
            data = codex_stream.regular_bytes(got, codex_stream.SIGNIN_MAX_BYTES)
            if data is None or not codex_stream.signed_in(data, skew):
                return
            local = home / codex_login.FILE
            fd = os.open(f"{local}.taken", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(f"{local}.taken", local)

    def on_stdin(self) -> bool:
        """Whether the prompt is given on stdin, not on the command line."""
        return bool(self.settings.get("stdin"))

    def instructed(self, system, prompt):
        """This agent for a call that takes `system` as its instructions, where the CLI takes them (system_settings)."""
        settings, prompt = self.system_settings(system, prompt)
        return self.configured(**settings), prompt


class Codex(CliAgent):
    name = backend = program = "codex"
    label = "Codex"
    isolations = ISOLATIONS
    home_var, user_folder = "CODEX_HOME", ".codex"
    home_files = (codex_login.FILE,)
    turn_done = "turn.completed"

    def prepare_home(self, home, roles, tools_url, tools_name):
        variables = {}
        if in_seatbelt(getattr(self.environment, "sandbox", None)):
            # `core` drops what a command needs of the run's sandbox on macOS: where zsh writes a here-document, and
            # which developer tools /usr/bin/git and cc start (hermit.seatbelt)
            from hermit.seatbelt import developer_env
            variables = {"TMPPREFIX": f"{home}/zsh", **developer_env()}
        write_home(home, self.settings, roles, tools_url, tools_name, variables)

    @classmethod
    def user_home(cls) -> Path:
        return codex_login.source().parent

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """Codex's hosted search (`web_search`, `live` or `disabled`): it runs at the provider, so no sandbox,
        container or proxy can stop it, only this setting does."""
        return ["-c", f'web_search="{'live' if enabled else 'disabled'}"']

    def system_settings(self, system, prompt):
        extra, prompt = codex_instructions(system, prompt)
        return {"args": [*(self.settings.get("args") or []), *extra]}, prompt

    @classmethod
    def errors(cls, event):
        """`error`, `turn.failed` and an `error` item, less an older release's notice of a setting of Hermit's own."""
        kind, item = event.get("type"), event.get("item") if isinstance(event.get("item"), dict) else {}
        if kind == "error":
            return [str(event.get("message") or "")]
        if kind == "turn.failed":
            error = event.get("error")
            return [str(error.get("message") if isinstance(error, dict) else error or "")]
        if kind == "item.completed" and item.get("type") == "error" and not codex_own_notice(item):
            return [str(item.get("message") or "")]
        return []

    @classmethod
    def last_message(cls, log, last=None):
        """Codex's `-o` file (never read through a link the session left), else the last message in its stream."""
        if last is not None and not last.is_symlink() and last.is_file() and last.read_text(errors="replace").strip():
            return last.read_text(errors="replace")
        replies = [s.text for s in codex_steps(events(log)) if s.kind == "message"]
        return replies[-1] if replies else ""

    @classmethod
    def parse(cls, log, model):
        return parse_codex(log, model)

    @classmethod
    def steps(cls, stream):
        return codex_steps(stream)

    def adjust_usage(self, home, handle, usage, resumed):
        """Codex reports a thread's running total: a resumed thread's earlier calls are taken off (_this_call)."""
        return [_this_call(home, str(handle), usage[0], resumed=resumed)] if handle and usage else usage

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        s = self.settings
        effort = s.get("effort")
        hooks = self._is_file(workspace / ".codex" / "hooks.json")   # the deployment's hooks, trusted as deployed
        remote = self.environment is not None and self.environment.isolation == "remote"
        # Codex runs each command in a sandbox of its own, which macOS refuses inside the run's (every command would
        # fail): there the run's sandbox is the boundary, as it is for Claude Code.
        bounded = remote or in_seatbelt(getattr(self.environment, "sandbox", None))
        return [str(s.get("bin") or self.program), "exec", "--json", "--skip-git-repo-check",
                "-C", str(s.get("cwd") or workspace),
                "-s", s.get("codex_sandbox") or ("danger-full-access" if bounded else "workspace-write"),
                "-o", str(last_file),
                *(["-m", s["model"]] if s.get("model") else []),
                *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []),
                *(["--dangerously-bypass-hook-trust"] if hooks else []),
                *(["-c", "agents.enabled=true"] if roles else []), *(s.get("args") or []),
                *(["resume", str(session)] if session else []),
                *(["-"] if s.get("stdin") else ["--", prompt])]      # a prompt may begin with a dash

    def outcome(self, raw, stream, last_file):
        notes, done = self.notices(raw), self.served(raw)
        said = {"reply": self.last_message(stream, last_file), "served": done,
                "unavailable": bool(UNAVAILABLE.search(notes)), "refused": codex_login.refused(notes) and not done,
                "failure": notes[-600:]}
        if not done and self.environment is not None and self.environment.isolation == "remote":
            # a session in a task's container, read as the Harbor runner read one (hermit.agent.base.codex_stream):
            # from Codex's own notices only, a lost sign-in or key, the provider, the plan, a refused configuration
            from hermit.agent.base import codex_stream
            rejected = codex_stream.codex_rejected(raw)
            said.update(login_failed=codex_stream.codex_signin_lost(raw),
                        unavailable=codex_stream.codex_unavailable(raw), refused=codex_stream.codex_refused(raw),
                        rejected=bool(rejected))
            if rejected:                                 # what session_verdict reads: Codex's own failure
                said["failure"] = rejected[:600]         # what refused it, its status first (the runner's head)
        elif not done and self.settings.get("strict_reply") and self.settings.get("login") == "chatgpt":
            from hermit.agent.base.codex_stream import codex_signin_lost
            said["login_failed"] = codex_signin_lost(raw)
        return said


class Claude(CliAgent):
    name = backend = program = "claude"
    label = "Claude Code"
    aliases = ("claude-code",)
    home_var, user_folder = "CLAUDE_CONFIG_DIR", ".claude"
    home_files = (".credentials.json",)
    turn_done = "result"
    isolations = ISOLATIONS                       # in a container of its own too (docker/claude/), as Codex

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """Claude Code's WebSearch and WebFetch tools, denied when off."""
        return [] if enabled else ["--disallowedTools", "WebSearch,WebFetch"]

    def system_settings(self, system, prompt):
        """A session that only replies takes `system` in place of the CLI's own instructions, which describe tools it
        does not have; one that works keeps them, and `system` follows them."""
        if self.settings.get("text_only"):
            return {"system_prompt": system}, prompt
        return {"append_system_prompt": system or None}, prompt

    @classmethod
    def errors(cls, event):
        """A failed `result` with its own diagnostics, and an `error` event."""
        kind = event.get("type")
        if kind == "result" and (event.get("is_error") or str(event.get("subtype") or "").startswith("error")):
            errors = event.get("errors")
            return [str(event.get("result") or event.get("subtype") or ""),
                    *([str(x) for x in errors if x] if isinstance(errors, list) else [str(errors)] if errors else [])]
        if kind == "error":
            return [json.dumps(event.get("error") or event, default=str)]
        return []

    @classmethod
    def last_message(cls, log, last=None):
        """The text of its last `result`."""
        text = ""
        for event in events(log):
            if event.get("type") == "result" and isinstance(event.get("result"), str):
                text = event["result"]
        return text

    @classmethod
    def parse(cls, log, model):
        return parse_claude(log, model)

    @classmethod
    def steps(cls, stream):
        return claude_steps(stream)

    @classmethod
    def served(cls, raw):
        """Its last `result` says so: a failure ends with a result too (Claude Code's exit code 1, often of
        subtype `success` with `is_error` set), and a prompt it took for one of its own commands with a result of no
        turn."""
        return _succeeded(_last_result(_objects(raw)[0]))

    binds_mounts = True
    efforts = ("low", "medium", "high", "xhigh", "max")      # what --effort takes; it warns and ignores anything else

    def on_stdin(self):
        """Always: on the command line a prompt that starts with `-` is taken for an option (`--version` prints the
        version, as the session's whole output), and the CLI reads a non-terminal stdin to its end all the same."""
        return True

    def prompt_text(self, prompt):
        """The task's or caller's text, for the model: the CLI runs a prompt that starts with `/` as one of its commands
        (`/cost` never reaches the model, and comes back as a reply), and a leading line break stops that."""
        return f"\n{prompt}" if prompt.startswith("/") else prompt

    def session_env(self):
        s, env = self.settings, {}
        if self.environment is not None and self.environment.isolation == "remote":
            env.update(CLAUDE_REMOTE_ENV)
        if s.get("text_only"):
            env.update(CLAUDE_TEXT_ENV)
        if s.get("login") == "claude":
            named = sorted(set(s.get("env") or ()) & set(CLAUDE_BILLING))
            if named:
                raise Unsupported(f"login: claude is the subscription; `env` names what would pay instead: {named}")
            env.update({**CLAUDE_LOGIN_ENV, codex_login.TOKEN_ENV: os.environ[codex_login.TOKEN_ENV]})
        return env

    def dropped_env(self):
        return (*CLAUDE_BILLING, *CLAUDE_INHERITED) if self.settings.get("login") == "claude" else ()

    def by_fd(self):
        """The login's token, in a container: Claude Code reads it from a descriptor, so neither its environment nor its
        commands' holds it (and the image's CLI is undumpable: nothing beside it reads it from its memory)."""
        return {codex_login.TOKEN_ENV: CLAUDE_TOKEN_FD} if self.settings.get("login") == "claude" else {}

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        s = self.settings
        text = bool(s.get("text_only"))
        args = [str(a) for a in (s.get("args") or [])]
        locked = s.get("login") == "claude"
        contained = self.environment is not None and self.environment.isolation == "container"
        sandboxed = contained and not text                              # its commands in Claude Code's own sandbox
        last = {**(json.loads(CLAUDE_LOCK) if locked else {}),
                **({"sandbox": CLAUDE_SANDBOX, "permissions": CLAUDE_OWN_SETTINGS} if sandboxed else {})}
        if last and any(a == "--settings" or a.startswith("--settings=") for a in args):
            raise Unsupported("login: claude and a working session in a container keep their own --settings last, "
                              "which a later one would replace: give the settings another way")
        if locked and not s.get("model"):          # the CLI's default model differs by sign-in: say which one
            raise Unsupported("login: claude runs the model it is given by name (a Claude Code model name): give one")
        if s.get("effort") and s["effort"] not in self.efforts:   # the CLI would warn and go on at its default
            raise Unsupported(f"Claude Code takes effort {', '.join(self.efforts)}, not {s['effort']!r}")
        mcp = {"mcpServers": {s.get("tools_name") or "hermit_tools": {"type": "http", "url": tools_url}}}
        agents = {r["name"]: {"description": r["description"], "prompt": r["instructions"]} for r in roles}
        stream = (s.get("output_format") or "stream-json") == "stream-json"
        if (locked or text) and (not stream or any(a.startswith("--output-format") for a in args)):
            # the payer, the plan's report and a reply that only replies are read from the stream's events
            raise Unsupported("login: claude and a session that only replies take output_format stream-json alone")
        tools = [] if text else s.get("allowed_tools")
        system = s.get("system_prompt")
        return [str(s.get("bin") or self.program), "-p",
                "--output-format", s.get("output_format") or "stream-json", *(["--verbose"] if stream else []),
                # a working session's hooks in its log: what a hook told the model is not in the stream otherwise
                *(["--include-hook-events"] if stream and not text else []),
                # --restricted refuses bypassPermissions; with no tools no permission is ever asked for
                "--permission-mode", "default" if text else s.get("permission_mode") or "bypassPermissions",
                *(["--model", s["model"]] if s.get("model") else []),
                *(["--effort", s["effort"]] if s.get("effort") else []),
                *(["--restricted", "--strict-mcp-config", "--disable-slash-commands"] if text else []),
                *(["--tools", ",".join(tools)] if tools is not None else []),
                *(["--no-session-persistence"] if text or s.get("persist_session") is False else []),
                *(self._prompt_file("--system-prompt", system, last_file.parent) if system is not None else []),
                *(self._prompt_file("--append-system-prompt", s["append_system_prompt"], last_file.parent)
                  if s.get("append_system_prompt") else []),
                # one list, web search's (web_search_args) and the tools that outlive the session
                "--disallowedTools", ",".join([*([] if s.get("web_search") else ["WebSearch", "WebFetch"]),
                                               *CLAUDE_BEYOND_SESSION]),
                *(["--mcp-config", json.dumps(mcp)] if tools_url else []),
                *(["--agents", json.dumps(agents, ensure_ascii=False)] if agents else []),
                *(["--resume", str(session)] if session else []), *args,
                *(["--settings", json.dumps(last)] if last else [])]

    def outcome(self, raw, stream, last_file):
        """Read from the CLI's own fields: a failed result's `api_error` and status and the failed `assistant` event's
        `error`; its wordings only for a stream without them, and never a message, a command's output or a file."""
        objects, _ = _objects(raw)
        s, result = self.settings, _last_result(objects)
        init = next((e for e in objects if e.get("type") == "system" and e.get("subtype") == "init"), None) or {}
        broke = ([e for e in objects if e.get("type") == "assistant" and (e.get("error") or e.get("is_api_error_message"))]
                 or [{}])[-1]
        done, kind = _succeeded(result), str(broke.get("error") or "")
        result_ = result or {}
        api_error = result_.get("api_error") or broke.get("api_error")
        status = result_.get("api_error_status") or broke.get("api_error_status")
        notes = self.notices(raw)
        # A result's own words; only a stream without one has nothing better than what the CLI printed beside its events.
        errors = result_.get("errors") if isinstance(result_.get("errors"), list) else []
        said = " ".join(map(str, [result_.get("result") or "", *errors])) if result else notes
        problem, login_lost = "", False
        if s.get("login") and str(init.get("apiKeySource") or "none") != "none":
            # The lock and the dropped variables should make this impossible; the bill is what the login is for.
            problem = f"the session paid with {init['apiKeySource']}, not the subscription"
            done, login_lost = False, True
        elif s.get("text_only") and (init.get("tools") or init.get("mcp_servers")):
            problem = "the session was to have no tools, and it reported some"
            done = False
        elif done and s.get("strict_reply") and result_.get("stop_reason") not in (None, "end_turn", "stop_sequence"):
            problem, done = "the session did not finish with a text reply", False
        limit = not done and (api_error == "usage_limit_reached" or (bool(CLAUDE_LIMIT.search(said))
                                                                     and "not your usage limit" not in said.lower()))
        auth = not done and not limit and (kind in CLAUDE_LOGIN_LOST or bool(CLAUDE_AUTH.search(said)))
        busy = not done and not limit and not auth and not problem and (
            kind in CLAUDE_BUSY or api_error == "connection_failed"
            or (isinstance(status, int) and (status == 429 or status >= 500))
            or bool(CLAUDE_DOWN.search(said)) or bool(UNAVAILABLE.search(said)))
        # What a retry cannot change: the request or the model's answer to it. No login means a backend's key: its fault
        # is the run's configuration, not a sign-in to restore.
        login_failed = (auth or login_lost) and bool(s.get("login"))
        rejected = not done and not limit and not busy and not login_failed and (
            auth or bool(problem) or kind in CLAUDE_REJECTED or result_.get("stop_reason") == "refusal"
            or result_.get("terminal_reason") == "prompt_too_long" or status in (400, 404))
        info = (broke.get("api_error_params") or {}).get("rate_limit_info") if isinstance(
            broke.get("api_error_params"), dict) else None
        report = codex_login.claude_report(objects) if s.get("login") == "claude" else None
        reply = ""
        if done:
            # With no tools every assistant message is the reply: the CLI continues a message cut at its output limit
            # by itself, and keeps only the last part (the last text block) as `result`.
            reply = "".join(step.text for step in claude_steps(objects) if step.kind == "message") \
                if s.get("text_only") else _final_turn(objects) or (
                    result_.get("result") if isinstance(result_.get("result"), str) else "")
        used = result_.get("model_usage_since_last_result") or result_.get("modelUsage")
        out = {"reply": reply, "served": done, "unavailable": busy, "refused": limit, "failed": not done,
               "login_failed": login_failed, "rejected": rejected,
               "model_refusal": result_.get("stop_reason") == "refusal",     # the model declined (a retry cannot help)
               "failure": (problem or notes)[-600:],
               "finish_reason": FINISH.get(result_.get("stop_reason"), "stop") if done else None,
               "held_until": (info or {}).get("resetsAt") or (report or {}).get("resets_at"),
               "served_model": next(iter(used)) if isinstance(used, dict) and len(used) == 1 else None}
        return {**out, **({"plan_report": report} if report is not None else {})}


CLAUDE_CONTINUE = "Output token limit hit."   # the CLI's own words when it continues a message cut at its output limit


def _final_turn(objects: list[dict]) -> str:
    """The text of a working session's last turn, the final message as Codex's last message is one: every text block
    the session's own assistant events gave after its last tool call and result, after the last text the harness put
    in the conversation (a Stop hook that sent the model back to work), and after the last turn a result closed (a
    session whose sub-agents work in the background is handed their result in a turn of its own). A message the CLI
    continued past its output limit is one text again. `result` holds only the last block (a message of several, or one
    the CLI continued, loses the rest)."""
    texts: list[str] = []
    glue = closed = False
    for event in objects:
        if event.get("type") == "result" and not event.get("parent_tool_use_id"):
            closed = True                         # a turn ended: what comes after is another turn
            continue
        if event.get("parent_tool_use_id") or event.get("type") not in ("assistant", "user") or event.get("error"):
            continue                              # a sub-agent's, the CLI's own, a failed request's
        if closed:
            texts, glue, closed = [], False, False
        message = event.get("message") if isinstance(event.get("message"), dict) else {}
        blocks = [b for b in message.get("content") or [] if isinstance(b, dict)] \
            if isinstance(message.get("content"), list) else []
        if any(b.get("type") in ("tool_use", "server_tool_use", "tool_result") for b in blocks):
            texts, glue = [], False               # a call or its result: what came before was not the final message
        elif event["type"] == "user":
            said = [str(b.get("text") or "") for b in blocks if b.get("type") == "text"] or (
                [message["content"]] if isinstance(message.get("content"), str) else [])
            if any(s.startswith(CLAUDE_CONTINUE) for s in said):
                glue = True                       # the CLI continues the message it cut
            elif any(s.strip() for s in said):
                texts, glue = [], False           # the harness spoke (a Stop hook's feedback): the model answers again
        else:
            for text in (b["text"] for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str)):
                if glue and texts:
                    texts[-1] += text             # the rest of the message the CLI cut, where it was cut
                else:
                    texts.append(text)
                glue = False
    return "\n\n".join(t for t in texts if t.strip())


PI_PROVIDER = "hermit"      # the models.json provider a bound model is given under
PI_SETTINGS = {"cacheWarming": "off",                    # no provider requests besides the session's own
               "enableInstallTelemetry": False}
PI_COMMAND_TIMEOUT_S = 600  # a bash command's limit when the model gives none (command_timeout_s; Pi's own: none)
PI_COMMAND_LIMIT = """\
// Hermit's: a bash command the model gave no time limit stops after {seconds} s (Pi's own default is none).
export default function (pi) {{
  pi.on("tool_call", async (event) => {{
    if (event.toolName === "bash" && !(event.input.timeout > 0)) event.input.timeout = {seconds};
  }});
}}
"""
PI_PARAMS = ("provider", "image_input", "command_timeout_s")     # a Pi session's settings a method passes on
# The provider's status in Pi's report of a failed request: "503: {...}" or "503 status code (no body)" from chat
# completions, "503 {...}" from the Messages API, "<provider> API error (503): ..." from the Responses API
PI_STATUS = re.compile(r"^(\d{3})\b|API error \((\d{3})\)")
# A provider's stop reason for an answer it declined, as Pi keeps it (rawStopReason): "refusal" or "sensitive" from the
# Messages API, "content_filter" from chat completions, "incomplete.content_filter" from the Responses API
PI_REFUSALS = ("refusal", "content_filter", "sensitive")


class Pi(CliAgent):
    """Pi (`pi --mode json`). Its home is its agent directory (PI_CODING_AGENT_DIR) and its HOME, offline (no catalog,
    update or download requests); a bound model is the models.json provider `hermit`, its key read by Pi from the
    backend's variable; the call's tools are an MCP server whose tools the model is offered directly. Pi reports a
    failed request in its stream and exits 0: whether the session failed is read from the stream (`outcome`). Pi's
    bash has no time limit of its own: a command the model gives none stops after `command_timeout_s` (600 s; 0 for
    none)."""
    name = backend = program = "pi"
    label = "Pi"
    home_var, user_folder = "PI_CODING_AGENT_DIR", ".pi/agent"
    home_files = ("auth.json",)
    turn_done = "agent_settled"
    efforts = ("off", "minimal", "low", "medium", "high", "xhigh", "max")   # --thinking's levels; it ignores others
    sampling = ("temperature", "top_p")     # request fields a session applies (models.json samplingParams)

    def applied_fields(self) -> tuple[str, ...]:
        """The request fields a session applies (the chat endpoint's contract_problems): a bound model's sampling
        fields, which Pi sends to an OpenAI-compatible API as the model's samplingParams; the Messages API ignores
        them, so there a request that asks for one is refused, as on the other CLIs."""
        api = (self.settings.get("provider") or {}).get("api")
        return self.sampling if api in ("openai-completions", "openai-responses") else ()

    @classmethod
    def effort_problem(cls, effort, provider: dict | None) -> str | None:
        """Why a session could not send `effort` as given, or None: a level --thinking does not take (the CLI would
        warn and go on at its default), or xhigh or max for a bound model on the Messages API, which Pi gives high's
        thinking budget. On an OpenAI-compatible API both are sent as named (prepare_home maps them)."""
        if not effort:
            return None
        if effort not in cls.efforts:
            return f"Pi takes effort {', '.join(cls.efforts)}, not {effort!r}"
        if effort in ("xhigh", "max") and (provider or {}).get("api") == "anthropic-messages":
            return f"Pi gives a model on the Messages API high's thinking budget for effort {effort}: take high or lower"
        return None

    def home_env(self, home):
        """Every variable Pi reads goes here, so that it passes the sandbox's filter: its agent directory, its HOME
        (Pi reads ~/.agents/skills), offline, no telemetry; a session directory of the caller's emptied, which Pi
        reads as unset (its sessions stay in the home, where a resume finds them)."""
        return {"PI_CODING_AGENT_DIR": str(home), "HOME": str(home), "PI_OFFLINE": "1", "PI_TELEMETRY": "0",
                "PI_CODING_AGENT_SESSION_DIR": ""}

    @classmethod
    def user_home(cls) -> Path:
        return Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / cls.user_folder)

    def prepare_home(self, home, roles, tools_url, tools_name):
        """models.json (the bound model), mcp.json (the call's tools, offered directly rather than through Pi's code
        mode), settings.json and the extension that limits a command's time. No host path is written in them: a
        sandbox translates only the command, the environment and the prompt."""
        if roles:
            raise Unsupported("pi has no sub-agents: it takes no roles")
        s = self.settings
        _clear(home / "models.json")
        (home / "models.json").unlink(missing_ok=True)
        if s.get("provider"):
            provider = json.loads(json.dumps(s["provider"]))
            effort = s.get("effort")
            problem = self.effort_problem(effort, provider)
            if problem:
                raise Unsupported(problem)
            for model in provider.get("models") or []:
                if effort and effort != "off":                    # --thinking applies to a reasoning model only
                    model["reasoning"] = True
                if effort in ("xhigh", "max") and provider.get("api") in ("openai-completions", "openai-responses"):
                    # sent as named: a model with no map of its own, Pi takes either for high
                    model["thinkingLevelMap"] = {**(model.get("thinkingLevelMap") or {}), effort: effort}
                if s.get("image_input"):      # else Pi sends the model no image (a text-only model refuses them)
                    model["input"] = ["text", "image"]
                # A request's own sampling (cli_answer) over the backend's extra_body; the session's effort over the
                # extra_body's, as a call's fields win on the direct client (Pi applies samplingParams last)
                sampling = {**(model.get("samplingParams") or {}), **(s.get("sampling") or {})}
                if effort:
                    sampling.pop("reasoning_effort", None)
                if sampling:
                    model["samplingParams"] = sampling
                else:
                    model.pop("samplingParams", None)
            (home / "models.json").write_text(json.dumps({"providers": {PI_PROVIDER: provider}}, indent=1))
        # A tool call may take minutes (a Trainer tool runs rollouts): Codex's tool_timeout_sec, not Pi's 60 s
        servers = {tools_name: {"url": tools_url, "exposure": "direct", "timeout": 1800}} if tools_url else {}
        for name, data in (("mcp.json", {"mcpServers": servers}), ("settings.json", PI_SETTINGS)):
            _clear(home / name)
            (home / name).write_text(json.dumps(data, indent=1))
        # Pi's bash runs a command until it ends unless the model gives it a limit (Claude Code's Bash stops one
        # after 2 minutes): an extension where Pi finds its own gives the others command_timeout_s, so one command
        # that never ends (a search of the whole disk) costs that, not the caller's whole limit. The folder is
        # Hermit's alone: what a session left in it is not loaded again.
        limit = float(s.get("command_timeout_s", PI_COMMAND_TIMEOUT_S) or 0)      # 0 or None: no limit
        folder = home / "extensions"
        _clear(folder)                        # a directory or a link
        folder.unlink(missing_ok=True)        # a file
        if limit > 0:
            folder.mkdir()
            (folder / "hermit-command-limit.js").write_text(PI_COMMAND_LIMIT.format(seconds=format(limit, "g")))

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """Pi has no web search: off is its only setting."""
        if enabled:
            raise Unsupported("pi has no web search: set web_search to false")
        return []

    def system_settings(self, system, prompt):
        return {"append_system_prompt": system}, prompt

    @staticmethod
    def _last_assistant(raw: str) -> dict:
        found = {}
        for event in _objects(raw)[0]:
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            if event.get("type") == "message_end" and message.get("role") == "assistant":
                found = message
        return found

    @classmethod
    def served(cls, raw):
        """The session settled, not aborted, and its last request did not fail."""
        settled = [e for e in _objects(raw)[0] if e.get("type") == cls.turn_done]
        return bool(settled) and not settled[-1].get("aborted") and \
            cls._last_assistant(raw).get("stopReason") not in ("error", "aborted")

    @classmethod
    def errors(cls, event):
        """A request that ended in an error or an abort, a retry that gave up, a failed compaction."""
        kind = event.get("type")
        message = event.get("message") if isinstance(event.get("message"), dict) else {}
        if kind == "message_end" and message.get("role") == "assistant" and \
                message.get("stopReason") in ("error", "aborted"):
            return [str(message.get("errorMessage") or f"request {message['stopReason']}")]
        if kind == "auto_retry_end" and not event.get("success"):
            return [str(event.get("finalError") or "retry failed")]
        if kind in ("compaction_end", "extension_error") and (event.get("errorMessage") or event.get("error")):
            return [str(event.get("errorMessage") or event.get("error"))]
        return []

    def outcome(self, raw, stream, last_file):
        """Pi's JSON mode exits 0 however the session ended: one that did not settle, aborted, or whose last request
        failed, was aborted or was cut at the output limit (Pi's text mode exits 1 for each) has failed, and so has a
        session that was to have no tools and ran one. A provider's outage or rate limit is `unavailable` (retried);
        a status no retry can help (a bad request, a key the provider refused) is `rejected`, and so is an answer the
        model declined (a refusal, a content filter), which is also `model_refusal`, as on Claude Code."""
        notes, done = self.notices(raw), self.served(raw)
        last = self._last_assistant(raw)
        cut = last.get("stopReason") == "length"
        if self.settings.get("text_only") and any(e.get("type") == "tool_execution_start" for e in _objects(raw)[0]):
            notes, done = "the session was to have no tools, and it ran one", False
        # the model declined: no retry helps, and the request, answered, has no status (its words are the provider's)
        refusal = not done and str(last.get("rawStopReason") or "").split(".")[-1] in PI_REFUSALS
        found = None if refusal else PI_STATUS.search(str(last.get("errorMessage") or ""))
        code = int(found.group(1) or found.group(2)) if found else None      # the last request's: it decides
        if code is not None:
            unavailable = code == 429 or code >= 500
        else:       # no status: a refusal, or a dropped connection, which Pi retries until it passes or it gives up
            unavailable = not refusal and any(e.get("type") == "auto_retry_end" and not e.get("success")
                                              for e in _objects(raw)[0])
        rejected = not done and (refusal or code is not None and 400 <= code < 500 and code not in (408, 409, 429))
        return {"reply": self.last_message(stream, last_file), "served": done, "unavailable": unavailable,
                "refused": False, "rejected": rejected, "model_refusal": refusal, "failed": not done or cut,
                "finish_reason": "length" if cut else ("stop" if done else None),
                "failure": (notes or ("the reply was cut at its output limit" if cut else "the session did not settle")
                            )[-600:]}

    def adjust_usage(self, home, handle, usage, resumed):
        """A bound model's cost is left to its price (price_usage): Pi's own figure counts a model whose
        models.json entry has no cost as free, and follows no price the caller gave."""
        if self.settings.get("binding"):
            for u in usage:
                u.cost_usd = None
        return usage

    @classmethod
    def last_message(cls, log, last=None):
        """The text of the last assistant message."""
        text = ""
        for event in events(log):
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            if event.get("type") == "message_end" and message.get("role") == "assistant":
                content = message.get("content")
                text = content if isinstance(content, str) else "".join(
                    str(b.get("text") or "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
        return text

    @classmethod
    def parse(cls, log, model):
        return parse_pi(log, model)

    @classmethod
    def steps(cls, stream):
        return pi_steps(stream)

    def _access(self, tools_url) -> list[str]:
        """What a limited session may use: with `text_only` nothing but its prompt; with `allowed_tools` those of Pi's
        own tools and the call's, which an allow-list would otherwise drop."""
        s = self.settings
        if s.get("text_only"):
            return ["--no-tools", "--no-mcp", "--no-extensions", "--no-skills", "--no-prompt-templates",
                    "--no-context-files"]
        names = s.get("allowed_tools")
        if names is None:
            return []
        if not names:
            return ["--no-builtin-tools"]
        return ["--tools", ",".join([*names, *([f"mcp__{s.get('tools_name') or 'hermit_tools'}__*"] if tools_url else [])])]

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        s, home = self.settings, last_file.parent                      # the session's home
        if s.get("effort") and s["effort"] not in self.efforts:        # the CLI would warn and go on at its default
            raise Unsupported(f"Pi takes effort {', '.join(self.efforts)}, not {s['effort']!r}")
        system = s.get("append_system_prompt")
        if system and len(str(system).encode()) > ARG_MAX:               # too long for one argument
            _clear(home / "append_system.md")
            (home / "append_system.md").write_text(str(system))
            system = str(home / "append_system.md")                    # Pi reads a file named here
        resume = _pi_session(home, session) if session else None
        return [str(s.get("bin") or self.program), "--mode", "json",
                *(["--provider", PI_PROVIDER] if s.get("provider") else []),
                *(["--model", s["model"]] if s.get("model") else []),
                *(["--thinking", s["effort"]] if s.get("effort") else []),
                *(["--append-system-prompt", system] if system else []),
                *self.web_search_args(bool(s.get("web_search"))), *self._access(tools_url),
                *(["--no-session"] if s.get("persist_session") is False else []),
                *(["--session", str(resume)] if resume else []), *(s.get("args") or []),
                *([] if s.get("stdin") else ["--", prompt])]


def _pi_session(home: Path, handle) -> Path | None:
    """The file of Pi session `handle` in `home` (sessions/<its directory>/<time>_<id>.jsonl): resumed by its path,
    which Pi opens wherever the session ran (by its id alone, Pi asks on the terminal before it forks a session of
    another directory). None when the home keeps no such regular file: the call starts a new session."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", str(handle)):
        return None
    root = Path(home) / "sessions"
    found = [p for p in root.glob(f"*/*_{handle}.jsonl") if _regular(p) and not p.parent.is_symlink()]
    return sorted(found)[-1] if found else None


class MiniSweAgent(CliAgent):
    """mini-swe-agent (hermit.agent.base.mini_swe_agent): one task in a process of its own
    (hermit.agent.base.mini_swe_agent_run), whose stdout is the stream.

    Settings (given once; `configured(...)` for a call's own), besides CliAgent's isolation, home, timeout_s, env, log,
    bin and stdin:
      model             a litellm model id (the provider's key from its usual variable, or from mini-swe-agent's own
                        global config, whose `.env` is copied into the session's home), unless `binding` is given
      binding           the resolved `<backend>/<model>` reference (hermit.agent.model.backends): its URL, key variable,
                        extra body and price
      model_class       litellm (its bash tool, the default) or litellm_textbased (one ```mswea_bash_command block per
                        response); another provider's model goes through litellm (`openrouter/<model>`)
      effort            sent as litellm's reasoning_effort
      config            a mini-swe-agent config file merged over Hermit's (agent.step_limit, the templates,
                        model.model_kwargs, environment.timeout, ...); not its model name or class, nor its environment
                        class
      step_limit        model calls per task (default 50; the config's agent.step_limit wins)
      price             USD per million tokens (absent: the binding's; without one the cost is unknown)
      web_search        must be false: mini-swe-agent has no web search

    mini-swe-agent has no sub-agents and no resumable session: a call with `roles` or `session` is refused
    (Unsupported), as one under a ChatGPT login is. It runs without isolation or in the run's sandbox, not in a
    container.
    """
    name = backend = "mini-swe-agent"
    label = "mini-swe-agent"
    program = sys.executable                      # the runner is a module of this framework, run by its interpreter
    isolations = ("none", "sandbox")
    home_var, user_folder = "MSWEA_GLOBAL_CONFIG_DIR", ".mini-swe-agent"
    home_files = (".env",)                        # its global config: the keys `mini-extra config` keeps
    binding_classes = ("litellm", "litellm_textbased")   # the model classes that call a binding's endpoint (chat)
    turn_done = "message"                         # an assistant's, which `served` looks for

    def __init__(self, settings: dict | None = None, model: Any = None):
        super().__init__({"stdin": True, "tools_env": "HERMIT_TOOLS_URL", **(settings or {})}, model)

    @classmethod
    def user_home(cls) -> Path:
        """mini-swe-agent's own global config directory: MSWEA_GLOBAL_CONFIG_DIR, else platformdirs' user config
        dir."""
        if os.environ.get("MSWEA_GLOBAL_CONFIG_DIR"):
            return Path(os.environ["MSWEA_GLOBAL_CONFIG_DIR"])
        try:
            from platformdirs import user_config_dir
        except ImportError:                       # mini-swe-agent, which brings platformdirs, is not installed
            return Path.home() / ".config" / "mini-swe-agent"
        return Path(user_config_dir("mini-swe-agent"))

    def run(self, prompt, *, environment=None, tools: Sequence[Tool] = (), session: Any = None,
            roles: Sequence[dict] = ()) -> Result:
        if session is not None:
            raise Unsupported("mini-swe-agent cannot resume a session")
        if roles:
            raise Unsupported("mini-swe-agent has no sub-agents: it takes no roles")
        if self.settings.get("login"):
            raise Unsupported("mini-swe-agent has no login: give a <backend>/<model> reference or a litellm model")
        if self.settings.get("web_search"):
            raise Unsupported("mini-swe-agent has no web search: set web_search false")
        if not (self.settings.get("binding") or self.settings.get("model")):
            raise ValueError("mini-swe-agent needs a model: a <backend>/<model> reference or a litellm model id")
        model_class = self.settings.get("model_class") or "litellm"
        if self.settings.get("binding") and model_class not in self.binding_classes:
            # another class sends what it is given to its own service: the binding's key and URL among it
            raise Unsupported(f"mini-swe-agent's model_class {model_class!r} calls its own service; a "
                              f"<backend>/<model> reference takes {' or '.join(self.binding_classes)}")
        if model_class not in self.binding_classes:
            # the others' messages (the *_response classes': the Responses API's) and errors (openrouter's, portkey's)
            # are not litellm's: their usage, steps and a provider that could not serve would go unread
            raise Unsupported(f"mini-swe-agent's model_class {model_class!r}: Hermit reads "
                              f"{' and '.join(self.binding_classes)} only; another provider's model goes through "
                              "litellm (openrouter/<model>, ...)")
        return super().run(prompt, environment=environment, tools=tools, session=session, roles=roles)

    def prepare_home(self, home, roles, tools_url, tools_name):
        """The task's settings for the runner, in its home: no key (the runner reads the key's variable), of `env`
        only the names (the runner passes those variables to the commands), and no host path, as Pi's: a sandbox
        translates only the command, the environment and the prompt, so the `config` file is read here and the
        system instructions go on the command (a long one in a file, as Claude Code's)."""
        import yaml
        s = self.settings
        run = {k: s[k] for k in ("model", "binding", "model_class", "effort", "step_limit") if s.get(k) is not None}
        if s.get("config"):
            run["config"] = yaml.safe_load(Path(os.path.expanduser(str(s["config"]))).read_text()) or {}
        run["env_names"] = sorted((s.get("env") or {}))
        path = home / "mini-swe-agent.json"
        if os.path.lexists(path) and not _regular(path):
            os.unlink(path)
        path.write_text(json.dumps(run, ensure_ascii=False))

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        s = self.settings
        # -P: the workspace, its working directory, is not on its import path (a task's yaml.py is no `yaml`)
        return [str(s.get("bin") or self.program), "-P", "-m", "hermit.agent.base.mini_swe_agent_run",
                "--settings", str(last_file.with_name("mini-swe-agent.json")), "--cwd", str(s.get("cwd") or workspace),
                "--last", str(last_file), *(["--stdin"] if s.get("stdin") else ["--prompt", prompt]),
                *(self._prompt_file("--system", str(s["system"]), last_file.parent) if s.get("system") else []),
                *(s.get("args") or [])]

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        return []

    def system_settings(self, system, prompt):
        """System instructions go at the end of the system message, with the adapter's block."""
        return {"system": system}, prompt

    @classmethod
    def served(cls, raw: str) -> bool:
        """Whether the provider served the session: it answered, and did not stop serving before the end (an error
        the process marks `unavailable`, as Codex's turn that fails is no turn completed)."""
        objects = _objects(raw)[0]
        return any(e.get("type") == cls.turn_done and (e.get("message") or {}).get("role") == "assistant"
                   for e in objects) and not any(e.get("type") == "error" and e.get("unavailable") for e in objects)

    @classmethod
    def errors(cls, event):
        """The process's error; one from a provider that could not serve reads as such to UNAVAILABLE."""
        if event.get("type") != "error":
            return []
        return [("service unavailable: " if event.get("unavailable") else "") + str(event.get("message") or "")]

    def outcome(self, raw, stream, last_file):
        """The process reports a model call that broke the session off (a context overflow, a provider that stopped
        serving) as an `error` event and exits 1: that session failed, with no answer to judge, as Pi's failed
        request does; one the provider could not serve is run again first. A session ends with mini-swe-agent's
        `exit` message: one that started and has none was cut off (the process killed), and failed too. (At the
        Base Agent's own timeout or cancel CliAgent does not count it failed.)"""
        notes, done = self.notices(raw), self.served(raw)
        objects = _objects(raw)[0]
        ended = any(e.get("type") == "message" and (e.get("message") or {}).get("role") == "exit" for e in objects)
        broke = any(e.get("type") == "error" for e in objects) or (bool(objects) and not ended)
        return {"reply": self.last_message(stream, last_file), "served": done,
                "unavailable": bool(UNAVAILABLE.search(notes)), "refused": False, "failed": broke,
                "failure": notes[-600:]}

    @classmethod
    def last_message(cls, log, last=None):
        """The runner's last-message file (never read through a link the session left): the submission, else the
        last assistant message; else the same from the stream."""
        if last is not None and _regular(last):
            return last.read_text(errors="replace")
        reply = ""
        for event in events(log):
            message = event.get("message") or {}
            if event.get("type") != "message":
                continue
            if message.get("role") == "exit" and message.get("submission"):
                return str(message["submission"])
            if message.get("role") == "assistant" and str(message.get("content") or "").strip():
                reply = str(message["content"])
        return reply

    @classmethod
    def parse(cls, log, model):
        return parse_mini_swe_agent(log, model)

    @classmethod
    def steps(cls, stream):
        return mini_swe_agent_steps(stream)



OPENCODE_PROVIDER = "hermit"      # the config provider a bound model is given under
# Tools a session is not offered: questions for a person (no one answers), its own sub-agents (OpenCode takes no
# roles), code mode (the call's tools are offered directly) and what reaches the network past the run's sandbox.
OPENCODE_DENIED = ("question", "subagent", "execute", "webfetch", "websearch", "opencode_*")
OPENCODE_AGENT = "build"           # the agent a session runs: OpenCode's default, named so no config picks another
# No update or catalog requests, no Claude Code files (~/.claude, .claude/ and their skills). (2.2 reads no variable
# that keeps .agents/skills folders out: the skills a session may load are its permissions', `_held`.)
OPENCODE_ENV = {"OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "OPENCODE_DISABLE_CLAUDE_CODE": "1"}
# OpenCode's reports (its error event's `type`) of a provider that could not serve, which it retries itself first
OPENCODE_OUTAGES = ("provider.rate-limit", "provider.internal", "provider.transport", "provider.timeout")
# ... and of a request that a retry would send to the same refusal (a 402, the account's quota, included)
OPENCODE_REJECTED = ("provider.auth", "provider.quota", "provider.invalid-request", "provider.content-filter",
                     "provider.unsupported-operation")
OPENCODE_UNFINISHED = ("tool-calls", "length", "error", "content-filter")     # a last step's reason that is no answer


def _part(event: dict) -> dict:
    return event.get("part") if isinstance(event.get("part"), dict) else {}


class OpenCode(CliAgent):
    """OpenCode (`opencode run --format json`, 2.2). Its home is its HOME and XDG folders (config, data with its
    sessions, cache, state), with no update, catalog or download requests. A bound model is the config's provider
    `hermit`, its key read by OpenCode from the backend's variable; it runs a model reference only (no login). What
    the session must hold is the inline config (OPENCODE_CONFIG_CONTENT), which outranks a workspace's opencode.json:
    the provider, the permissions, no sharing or snapshots. The call's tools are an MCP server in the home's config
    (OPENCODE_CONFIG), offered directly rather than through code mode. Whether the session failed, and whether its
    provider could not serve, is read from its own error event (`outcome`)."""
    name = backend = program = "opencode"
    label = "OpenCode"
    isolations = ("none", "sandbox", "remote")
    remote_usage_files = ("data/opencode/opencode.db",)
    home_var, user_folder = "XDG_DATA_HOME", ".local/share"
    home_files = ("auth.json",)        # its sign-in (under XDG_DATA_HOME/opencode), never copied: _sign_in
    turn_done = "step_finish"

    def _remote_program(self, environment):
        # Harbor 0.25's npm installer targets OpenCode 1.x, not the 2.2 release binary used by this Base Agent.
        # Use a binary already in the image or mounted by the caller, rather than silently installing another CLI.
        program = self.settings.get("bin")
        if not program:
            found = environment.exec(["bash", "-c", REMOTE_PATH + "command -v opencode"], timeout=60)
            program = found.output.strip()
            if found.code != 0 or not program.startswith("/") or "\n" in program:
                raise Unsupported("OpenCode 2.2 must be installed in the remote image or mounted as `bin`")
        version = environment.exec([str(program), "--version"], timeout=60)
        found = re.search(r"\bv?(\d+\.\d+\.\d+)\b", version.output)
        pinned = self.settings.get("version")
        if version.code != 0 or not found or not found[1].startswith("2.2.") or (pinned and found[1] != str(pinned)):
            raise Unsupported(f"remote OpenCode requires {pinned or '2.2.x'}; install or mount that release as `bin`")
        # Resolve before changing HOME: the session's empty HOME has no installer's .nvm/nvm.sh.
        self.settings = {**self.settings, "bin": program}

    def home_env(self, home):
        """Every variable OpenCode reads goes here, so that it passes the sandbox's filter: its HOME and XDG folders,
        its two configs (the home's file, the inline one), no update, catalog or download requests."""
        return {"HOME": str(home), "XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
                "XDG_CACHE_HOME": str(home / "cache"), "XDG_STATE_HOME": str(home / "state"),
                "OPENCODE_CONFIG": str(home / "opencode.json"),
                "OPENCODE_CONFIG_CONTENT": json.dumps(self._held(home), ensure_ascii=False), **OPENCODE_ENV}

    def dropped_env(self):
        """The caller's own OpenCode settings (another config, database, permission set or search): the session has
        only its home's. And the caller's PWD: OpenCode works in the directory PWD names, before the one it is started
        in (the workspace)."""
        return ("PWD", *(k for k in os.environ if k.startswith("OPENCODE_")))

    @classmethod
    def user_home(cls) -> Path:
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / cls.user_folder) / "opencode"

    def _sign_in(self, home):
        """None: OpenCode runs a model reference, its key read from the backend's variable."""
        s = self.settings
        if s.get("login"):
            raise Unsupported("opencode takes no login: its model is a <backend>/<model> reference")
        if not s.get("provider") or not s.get("model"):
            raise Unsupported("opencode runs a <backend>/<model> reference (agent.model or evolver.model): it signs "
                              "in no other way")
        return []

    def _held(self, home: Path) -> dict:
        """The inline config: the bound model (its reasoning effort), no other provider, the permissions, no update
        check, sharing or snapshots, and the call's system instructions (a file in the home, named by its path, which
        a sandbox spells as it is inside, as it does every variable). The permissions are given to the agent the
        session runs too, which a workspace's (or, outside a sandbox, a parent folder's) config could otherwise give
        its own; its skills are only the ones the `skills` setting names (the deployment's), never one a parent
        folder's .agents/skills offers."""
        s = self.settings
        provider = json.loads(json.dumps(s.get("provider") or {}))
        if s.get("effort") and s["effort"] != "off":
            for entry in (provider.get("models") or {}).values():
                if isinstance(entry, dict):
                    options = entry.setdefault("options", {})
                    options.pop("reasoning_effort", None)              # the effort setting outranks extra_body's
                    options["reasoningEffort"] = s["effort"]
        ref = f"{OPENCODE_PROVIDER}/{s.get('model') or ''}"
        permission = {"*": "allow", "external_directory": "allow", "doom_loop": "allow",
                      **{tool: "deny" for tool in OPENCODE_DENIED},
                      "skill": {"*": "deny", **{str(name): "allow" for name in s.get("skills") or ()}}}
        return {"provider": {OPENCODE_PROVIDER: provider}, "model": ref, "small_model": ref,
                "enabled_providers": [OPENCODE_PROVIDER], "autoupdate": False, "share": "disabled", "snapshot": False,
                "default_agent": OPENCODE_AGENT, "permission": permission,
                "agent": {OPENCODE_AGENT: {"permission": permission}},
                **({"instructions": [str(home / "system.md")]} if s.get("append_system_prompt") else {})}

    def prepare_home(self, home, roles, tools_url, tools_name):
        """The home's config (the call's tools, offered directly, with Codex's tool_timeout_sec rather than
        OpenCode's 30 s: a Trainer tool runs rollouts) and the system instructions' file. No host path is written in
        them: a sandbox translates only the command, the environment and the prompt."""
        if roles:
            raise Unsupported("opencode takes no roles: an adapter's roles stay files its AGENTS.md names")
        servers = {tools_name: {"type": "remote", "url": tools_url, "codemode": False,
                                "timeout": {"execution": 1800 * 1000}}} if tools_url else {}
        _clear(home / "opencode.json")
        (home / "opencode.json").write_text(json.dumps({"mcp": {"servers": servers}}, indent=1))
        _clear(home / "system.md")
        (home / "system.md").unlink(missing_ok=True)
        if self.settings.get("append_system_prompt"):
            (home / "system.md").write_text(str(self.settings["append_system_prompt"]))

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """OpenCode's web search and fetch reach the network past the run's sandbox: off is the only setting."""
        if enabled:
            raise Unsupported("opencode has no web search here: set web_search to false")
        return []

    def system_settings(self, system, prompt):
        return {"append_system_prompt": system}, prompt

    def on_stdin(self):
        return True                    # read to its end (no argument limit), as `opencode run` reads a piped message

    @classmethod
    def _finish(cls, objects) -> str | None:
        finishes = [e for e in objects if e.get("type") == cls.turn_done]
        return _part(finishes[-1]).get("reason") if finishes else None

    @classmethod
    def served(cls, raw):
        """A request ended the session with an answer, and OpenCode reported no error."""
        objects = _objects(raw)[0]
        return not any(e.get("type") == "error" for e in objects) and \
            cls._finish(objects) not in (None, *OPENCODE_UNFINISHED)

    @classmethod
    def errors(cls, event):
        """The error a session ended with (its retries are `retry` events)."""
        if event.get("type") != "error":
            return []
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        return [": ".join(str(x) for x in (error.get("type"), error.get("message")) if x) or "the session failed"]

    def outcome(self, raw, stream, last_file):
        """From OpenCode's own error event: its `type` (provider.rate-limit, provider.internal, provider.transport,
        provider.timeout: a provider that could not serve) and the HTTP status, never its wording."""
        objects = _objects(raw)[0]
        notes, done = self.notices(raw), self.served(raw)
        error = next((e["error"] for e in reversed(objects)
                      if e.get("type") == "error" and isinstance(e.get("error"), dict)), {})
        kind, status = str(error.get("type") or ""), error.get("status")
        status = status if isinstance(status, int) else None
        busy = not done and (kind in OPENCODE_OUTAGES or status == 429 or (status or 0) >= 500)
        cut = self._finish(objects) == "length"
        return {"reply": self.last_message(stream, last_file), "served": done, "unavailable": busy,
                "refused": False, "failed": not done,
                "rejected": not done and not busy and (kind in OPENCODE_REJECTED or status in (400, 401, 403, 404)),
                "finish_reason": "stop" if done else ("length" if cut else None),
                "failure": "" if done else (notes or ("the reply was cut at its output limit" if cut else
                                                      "the session ended without an answer"))[-600:]}

    def adjust_usage(self, home, handle, usage, resumed):
        """With what the stream leaves out: the model calls of OpenCode's compactions (and of the summaries it writes
        ahead of one), in its session's totals (its database) but in no `step_finish`. This call's share of those
        totals (_this_call: a resumed session's earlier calls taken off) is counted where it is more than the
        stream's; a compaction counts as one call (its retries only in its tokens). A bound model's cost is left to
        its price (price_usage): OpenCode counts a model whose config gives no cost as free."""
        s = self.settings
        totals = _opencode_totals(home, str(handle), (s.get("binding") or {}).get("ref") or s.get("model") or
                                  self.backend) if handle else None
        if totals is not None:
            share = _this_call(home, str(handle), totals, resumed=resumed,
                               fields=("input_tokens", "cached_input_tokens", "output_tokens", "calls"))
            counted = usage[0] if usage else type(share)(share.model)
            for f in ("input_tokens", "cached_input_tokens", "output_tokens"):
                setattr(counted, f, max(getattr(counted, f), getattr(share, f)))
            counted.calls += share.calls
            usage = [counted] if counted.calls or counted.input_tokens or counted.output_tokens else []
        if s.get("binding") or s.get("provider"):
            for u in usage:
                u.cost_usd = None
        return usage

    @classmethod
    def last_message(cls, log, last=None):
        """The text of the last message that has any."""
        texts, current = [], None
        for event in events(log):
            if event.get("type") == "text":
                part = _part(event)
                if part.get("messageID") != current:
                    texts, current = [], part.get("messageID")
                texts.append(str(part.get("text") or ""))
        return "".join(texts)

    @classmethod
    def parse(cls, log, model):
        return parse_opencode(log, model)

    @classmethod
    def steps(cls, stream):
        return opencode_steps(stream)

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        """`--standalone`: a server of the session's own, never OpenCode's background service, which other sessions
        (other homes, other workspaces) would share. `--title` names the session, so no request is spent on a title;
        `--thinking` keeps the model's reasoning in the stream. A session handle that is no OpenCode session id
        starts a new session. The prompt is its stdin (on_stdin), never an argument."""
        s = self.settings
        resume = str(session) if session and re.fullmatch(r"ses_[A-Za-z0-9]+", str(session)) else None
        return [str(s.get("bin") or self.program), "run", "--standalone", "--format", "json",
                "-m", f"{OPENCODE_PROVIDER}/{s.get('model') or ''}", "--title", "hermit", "--thinking",
                *self.web_search_args(bool(s.get("web_search"))),
                *(["--session", resume] if resume else []), *(s.get("args") or [])]


def _opencode_totals(home: Path, session: str, model: str):
    """An OpenCode session's running totals as its database (in its home) keeps them: its tokens, counted as
    records._opencode_event counts a request's, and its compactions as `calls`. None where there is none to read
    (no database, no such session, or one OpenCode no longer keeps this way, which is said once). The session could
    write its home: nothing is followed out of it, and the database is read as an immutable file, so SQLite neither
    writes nor opens its -wal and -shm files (OpenCode leaves none when it exits: a session cut off may leave its
    last totals there, and then counts as no more than its stream)."""
    import sqlite3
    from hermit.agent.model.usage import Usage
    db = Path(os.path.abspath(home)) / "data" / "opencode" / "opencode.db"
    if not _regular(db) or not Path(os.path.realpath(db)).is_relative_to(os.path.realpath(home)):
        return None
    try:
        with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro&immutable=1", uri=True)) as c:
            row = c.execute("SELECT tokens_input, tokens_output, tokens_reasoning, tokens_cache_read, "
                            "tokens_cache_write FROM session_v2 WHERE id = ?", (session,)).fetchone()
            compactions = c.execute("SELECT count(*) FROM session_message WHERE session_id = ? AND "
                                    "type = 'compaction'", (session,)).fetchone()[0]
        if row is None:
            return None
        fresh, output, reasoning, read, write = (int(x or 0) for x in row)
        return Usage(model, input_tokens=fresh + read + write, cached_input_tokens=read,
                     output_tokens=output + reasoning, calls=int(compactions))
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError) as e:
        if "opencode_db" not in _WARNED:
            _WARNED.add("opencode_db")
            print(f"hermit: OpenCode's session database could not be read ({e}): the model calls of its compactions "
                  "are not counted in the usage", file=sys.stderr, flush=True)
        return None


DSH_PROVIDER = "hermit"                 # the pi-ai route (`llm-pi-ai`) a bound model is given under
DSH_ROUTE = "deepseek-official"         # dsh's own route, for a model of its own provider (no binding)
DSH_PATCH = "hermit.patch.yml"          # the session's patch layer, in its home (`--patch`)
# Rows of dsh's tree off in every session: no telemetry export, no title request, no plugin list sent along with a
# request to DeepSeek's own API (nor the session log, a row of its own below; such a request still carries dsh's
# anonymous user id and the session's id), so the session's requests are the only ones; and no sub-agents or
# workflows, whose usage dsh's stream does not report (sub-agents are Codex's only when a role asks for them)
DSH_OFF = ("session-telemetry-otel", "session-title-llm", "plugin-package-inventory-deepseek", "tool-subagent",
           "tool-subagent-fork", "tool-subagent-control", "tool-workflow")
DSH_PERMISSION_MODES = ("read-only", "workspace-write", "danger-full-access")
DSH_EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")   # the reasoning levels of dsh's pi-ai routes
DSH_OWN_EFFORTS = ("off", "low", "high", "max")      # those of its own route (DSH_ROUTE, DeepSeek's API): no binding
# The variable a route names for a server that needs no key: a route that names none gets no key from pi-ai under
# the name `hermit`, and dsh refuses the request (PI_AI_ERROR "No API key")
DSH_NO_KEY = "HERMIT_DSH_NO_KEY"
# dsh's cap on the project's instructions as the model is given them (agent-instructions' maxBytes), and what dsh puts
# around one AGENTS.md at the project's root within it (its <system-reminder> block, the block's opening sentences and
# the file's heading, 0.2.2): an AGENTS.md longer than the difference is cut, which dsh tells the model only
DSH_INSTRUCTION_BYTES = 65536
DSH_INSTRUCTION_FRAME = 304
# dsh's report of an MCP row that did not start (`<id> (<package>): <error>`): the session then runs without its tools
DSH_TOOLS_DOWN = re.compile(r"^(mcp-[A-Za-z0-9_-]{1,32}) \(@deepseek-ai/dsh-mcp-client\): (.*)$", re.M)
# The error codes of a run's end for a provider that could not serve it: those dsh retries itself, and a stream the
# provider closed
DSH_OUTAGES = ("RATE_LIMIT", "SERVER", "TIMEOUT", "TRANSPORT", "EMPTY_RESPONSE", "STREAM_CLOSED")
# The session's transcripts as plain JSON lines (dsh compresses them with zstd), so that hermit.redact scrubs a key a
# session wrote from its home as from every record; the row's root is dsh's own, an expression (`!!js`) of the home
# as dsh sees it, which a sandbox shows at another path than this process's
DSH_TRANSCRIPTS = ('{"id": "session-persistence-jsonl", "config": {"root": !!js "dshHomePath(\'sessions\')", '
                   '"compression": "none"}}')
# Where dsh's web search goes, whatever the session's model: DeepSeek's own API, on this key
DSH_SEARCH_HOST, DSH_SEARCH_KEY = "api.deepseek.com", "DEEPSEEK_API_KEY"


def dsh_problems(settings: dict, who: str) -> list[str]:
    """What every session of a dsh agent would refuse of its settings, found before the first one rather than at each
    session, after its task's or its learner step's rollouts: an effort its model's route has not (dsh's own, for a
    model of no binding, has fewer levels than a bound model's pi-ai route) or one with no model to take it; a sandbox
    of dsh's own it has not. A setting the agent does not take is refused rather than dropped: the Evolver runs dsh's
    sandbox off and gives its sessions no instruction file (AgentEvolver.settings), and the adapter's context reaches
    the acting agent as its AGENTS.md. `settings` are the agent's params as bound (the run's default model in; the
    Evolver's method's own params under the run's); `who` is its section of the run config, agent or evolver."""
    effort, mode = settings.get("effort"), settings.get("permission_mode")
    effort = "off" if effort is False else effort                       # YAML reads a bare `off` as false
    levels, route = (DSH_EFFORTS, "a bound model") if settings.get("provider") else \
        (DSH_OWN_EFFORTS, "a model of dsh's own provider (DeepSeek's API)")
    out = []
    if effort is not None and str(effort) not in levels:
        out.append(f"{who}.model.effort is one of {', '.join(levels)} for {route}, not {effort!r}")
    if effort is not None and not settings.get("model"):
        out.append(f"{who}.model.effort needs {who}.model for dsh: it is that model's reasoningEffort")
    if who == "agent" and mode is not None and mode not in DSH_PERMISSION_MODES:
        out.append(f"agent.dsh.permission_mode is one of {', '.join(DSH_PERMISSION_MODES)} (dsh's own sandbox), "
                   f"not {mode!r}")
    if who == "evolver" and mode not in (None, "danger-full-access"):
        out.append("evolver.dsh.permission_mode is not taken: the dsh Evolver runs dsh's own sandbox off "
                   "(danger-full-access), the evolver sandbox being the boundary, as for Codex")
    if settings.get("instruction_files") not in (None, who == "agent"):         # what each takes: its default
        out.append(f"{who}.dsh.instruction_files is not taken: " + (
            "the adapter's context reaches the acting agent as its AGENTS.md" if who == "agent" else
            "the dsh Evolver's sessions read no AGENTS.md (an adapter's is the acting agent's policy)"))
    return out


class Dsh(CliAgent):
    """DeepSeek Harness (`dsh --profile headless --json`). Its home is DSH_HOME and its HOME (dsh reads ~/.agents),
    where dsh makes the headless profile on first use. The session's settings are a patch layer of dsh's own (rows
    of its plugin tree, `--patch`), written in the home: a bound model as the pi-ai route `hermit`, its key read by
    dsh from the backend's variable, made the default model; the call's tools as an MCP server, whose tools the model
    is offered as its own (`mcp__<server>__<tool>`); web search and fetch off unless asked for (search is DeepSeek's
    own service: with a model of another backend, fetch only); no telemetry export and no title request, no
    sub-agents (DSH_OFF); the workspace as the project, as in the run's sandbox: its own skills (.dsh/skills) and
    instructions only, never those of a folder above it (a repository it lies in). dsh runs commands in its own
    sandbox (`permission_mode`, default workspace-write) and is never asked for an approval (`--approval-policy
    never`: what would need one is refused). It exits 0 for a run SIGTERM stopped too: whether the run failed is read
    from its end (`outcome`)."""
    name = backend = program = "dsh"
    label = "DeepSeek Harness"
    home_var, user_folder = "DSH_HOME", ".dsh"
    home_files = (".env",)                        # dsh reads the keys of its own provider from $DSH_HOME/.env
    turn_done = "final"
    binds_mounts = True                           # dsh's glob and grep run ripgrep without --follow

    def home_env(self, home):
        """The variables that set where dsh reads its own files from, here, so that they pass the sandbox's filter:
        its home, HOME, and the shared agents' folder dsh reads skills and AGENTS.md from (~/.agents unless
        DSH_AGENTS_HOME says another), so none of the user's own is read; telemetry off; the placeholder key of a
        server that needs none (DSH_NO_KEY). dsh also reads a `.env` in the working directory (one that sets a name
        dsh keeps for its launch, such as PATH or PYTHONPATH, stops it before it writes an event) and in its home."""
        from hermit.agent.model.backends import PLACEHOLDER_KEY
        return {"DSH_HOME": str(home), "HOME": str(home), "DSH_AGENTS_HOME": str(home / ".agents"),
                "DSH_TELEMETRY_DISABLED": "1", DSH_NO_KEY: PLACEHOLDER_KEY}

    @classmethod
    def user_home(cls) -> Path:
        return Path(os.environ.get("DSH_HOME") or Path.home() / cls.user_folder)

    def dropped_env(self):
        """The caller's own dsh variables (`DSH_*`: another permission mode, a folder of skills, a telemetry endpoint,
        a web provider, ...; and the hosts of DeepSeek's API it reaches, DEEPSEEK_BASE_URL for its own provider's
        requests and DEEPSEEK_SEARCH_BASE_URL for its web search), which would change the session without the
        sandbox: its own are home_env's. They are dropped whatever a sandbox lets through (sandbox.evolver.env,
        environment.env), which may be for the run's other processes: hermit's own DEEPSEEK_BASE_URL moves its
        `deepseek` backend, a chat completions root, and dsh reads it as its own provider's Messages root. A variable
        the session is given (`env`, where `$DEEPSEEK_BASE_URL` is this process's own) still passes."""
        return tuple(name for name in os.environ
                     if name.startswith("DSH_") or name in ("DEEPSEEK_BASE_URL", "DEEPSEEK_SEARCH_BASE_URL"))

    def prepare_home(self, home, roles, tools_url, tools_name):
        """The patch layer (DSH_PATCH): dsh's own rows, by their ids. A row's `config` replaces the row's, so a row is
        given whole (the instructions' maxBytes is dsh's own). No host path is written in it: a sandbox translates
        only the command, the environment and the prompt; the skills' folder is the working directory's, the
        transcripts' root dsh's own expression (DSH_TRANSCRIPTS)."""
        if roles:
            raise Unsupported("dsh: roles are not passed to DeepSeek Harness; give it none")
        if tools_url and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", tools_name):
            raise ValueError(f"dsh takes an MCP server name of 32 characters at most ([A-Za-z0-9_-]), not "
                             f"{tools_name!r}")
        s = self.settings
        rows: list[dict] = [*({"id": row, "disabled": True} for row in DSH_OFF),
                            {"id": "session-log-deepseek", "config": {"enabled": False}},
                            # The workspace is the project, wherever it lies: the skills of its own .dsh/skills only
                            # (not those of the nearest folder above with a .git, a repository the run sits in, nor
                            # the user's), and the instructions of the working directory, the workspace (no root
                            # marker: dsh reads none above it, a repository's or a deployment's around it); none with
                            # instruction_files false (dsh also adds a folder's AGENTS.md below the working directory
                            # when its file tools touch the folder)
                            {"id": "skill-filesystem", "config": {"includeDefaultRoots": False,
                                                                  "customSkillDirs": [".dsh/skills"]}},
                            {"id": "agent-instructions", "config": {
                                "maxBytes": DSH_INSTRUCTION_BYTES if s.get("instruction_files", True) else 0,
                                "projectRootMarkers": []}}]
        binding = s.get("binding") or {}
        if not s.get("web_search"):
            rows.append({"id": "tool-web", "disabled": True})          # web search and fetch, the model's tools
        elif s.get("provider") and (urllib.parse.urlparse(str(binding.get("base_url") or "")).hostname,
                                    binding.get("api_key_env")) != (DSH_SEARCH_HOST, DSH_SEARCH_KEY):
            # dsh's search is DeepSeek's own service (its Messages API on DEEPSEEK_API_KEY), whatever the session's
            # model: with a model reached elsewhere or on another key it would search on another provider and key
            # than the run's, outside its usage. Fetch only, as Codex's hosted search is off for a backend other than
            # OpenAI's
            rows.append({"id": "tool-web", "config": {"search": False, "fetch": True}})
        effort = "off" if s.get("effort") is False else str(s["effort"]) if s.get("effort") else None
        levels = DSH_EFFORTS if s.get("provider") else DSH_OWN_EFFORTS          # a bound model's route, or dsh's own
        if effort and effort not in levels:
            raise ValueError(f"dsh: an effort is one of {', '.join(levels)}"
                             f"{'' if s.get('provider') else ' for a model of its own provider'}, not {effort!r}")
        if effort and not s.get("model"):
            raise ValueError("dsh: an effort needs its model (the `model` setting): it is that model's reasoningEffort")
        default, chosen = {"provider": DSH_ROUTE}, {}
        if s.get("provider"):
            provider = json.loads(json.dumps(s["provider"]))
            provider.setdefault("apiKeyEnv", DSH_NO_KEY)              # a server that needs no key: the placeholder
            for model in provider.get("models") or []:
                if effort:       # a declared model is asked only the levels it lists; off: none, its server's default
                    model.setdefault("reasoningEfforts", False if effort == "off" else {effort: effort})
                if s.get("image_input"):          # else dsh sends the model no image (a text-only model refuses them)
                    model["input"] = ["text", "image"]
                if model.get("id") == s.get("model"):
                    chosen = model
            rows.append({"id": "llm-pi-ai", "config": {"providers": {DSH_PROVIDER: provider}}})
            default["provider"] = DSH_PROVIDER
        if s.get("model"):
            default["model"] = str(s["model"])
            if effort and chosen.get("reasoningEfforts") is not False:    # a model declared with no levels takes none
                default["reasoningEffort"] = effort
            rows.append({"id": "agent-default-model", "config": default})
        elif s.get("provider"):
            raise ValueError("dsh: a provider route needs its model (the `model` setting)")
        if tools_url:
            # failOnStartupError: a server dsh cannot reach fails its row at once (dsh says so on stderr and goes on,
            # and `outcome` fails the session) rather than being retried while the session runs without the tools
            rows.append({"insert": [{"id": f"mcp-{tools_name}", "name": "@deepseek-ai/dsh-mcp-client",
                                     "config": {"serverName": tools_name, "transport": "streamable-http",
                                                "url": tools_url, "toolCallTimeoutMs": 1_800_000,
                                                "failOnStartupError": True}}]})
        _clear(home / DSH_PATCH)
        # JSON is YAML, which dsh reads: a flow sequence, to which the transcripts' row adds its `!!js` root
        text = json.dumps(rows, indent=1)
        (home / DSH_PATCH).write_text(f"{text[:text.rindex(']')].rstrip()},\n {DSH_TRANSCRIPTS}\n]\n")

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """dsh's web search and fetch are a row of its tree, set in the session's patch layer (prepare_home)."""
        return []

    def system_settings(self, system, prompt):
        """dsh takes no system prompt for one run, and its persona text (the system-prompt row) takes only the
        variables `{{provider}}` and `{{model}}`: any other `{{...}}`, which instructions may hold, fails the model's
        step. The instructions go at the top of the prompt instead, as a marked block."""
        return {}, f"# SYSTEM INSTRUCTIONS\n\n{system}\n\n# END\n\n{prompt}"

    @staticmethod
    def _reason(raw: str) -> dict:
        """The last `final` event's reason ({} when there is none: the run never finished)."""
        finals = [e for e in _objects(raw)[0] if e.get("type") == "final"]
        reason = finals[-1].get("reason") if finals else None
        return reason if isinstance(reason, dict) else {}

    @classmethod
    def served(cls, raw):
        """The run's last turn completed (its `final` reason)."""
        return cls._reason(raw).get("kind") == "completed"

    @classmethod
    def outage(cls, raw: str) -> bool:
        """The provider could not serve the run: its `final` event ended it with one of dsh's codes for that
        (DSH_OUTAGES), or with the code dsh's pi-ai adapter gives an error it could not classify (PI_AI_ERROR: an
        overload a provider sends inside a 200 stream, such as the Messages API's `overloaded_error` event, has no
        status) whose words are an outage's (UNAVAILABLE, the words Pi's notices are matched with). Only that event
        says so, not the stream's other lines: a deployed tool server writes on dsh's own stderr, which the stream
        keeps, and a tool's words of an outage are the session's own work."""
        error = cls._reason(raw).get("error")          # dsh's only end with an error is `{"kind": "error", ...}`
        if not isinstance(error, dict):
            return False
        code = error.get("code")
        return code in DSH_OUTAGES or (code == "PI_AI_ERROR" and bool(UNAVAILABLE.search(str(error.get("message")))))

    def outcome(self, raw, stream, last_file):
        """dsh exits 0 for a run whose `final` event is `completed`, and 1 for any other end (an error, an abort, the
        token limit, ...), but also 0 when SIGTERM stops it: a run without a completed end has failed, whatever its
        exit code. So has one whose tools did not start (an MCP row dsh reports inactive): it ran without them. The
        run is `unavailable` only by its end's error (outage): one of dsh's codes for that, or its unclassified
        PI_AI_ERROR with an outage's words. The session started once dsh wrote its `session` event (a usage error is
        an `error` event before any session)."""
        notes, done = self.notices(raw), self.served(raw)
        down = DSH_TOOLS_DOWN.findall(notes)
        failure = f"{down[0][0]} did not start, so the session ran without its tools: {down[0][1]}" if down else \
            notes or "the run did not finish (no completed `final` event)"
        if "CONTEXT_WINDOW_EXCEEDED" in notes and self.settings.get("binding") and \
                not self.settings["binding"].get("context_window"):    # dsh's error line, then what to do
            hint = ("; the backend declares no context_window, so dsh sized the model by its own catalog or, for a "
                    "model it does not know, as 1,000,000 tokens with 128,000 output tokens a request, which a smaller "
                    "server refuses: declare the backend's context_window")
            said = next(line for line in notes.splitlines() if "CONTEXT_WINDOW_EXCEEDED" in line)
            failure = said[:600 - len(hint)] + hint
        return {"reply": self.last_message(stream, last_file), "served": done,
                "unavailable": self.outage(raw), "refused": False, "failed": not done or bool(down),
                "failure": failure[-600:], "started": any(e.get("type") == "session" for e in _objects(raw)[0])}

    @classmethod
    def errors(cls, event):
        """A run that did not complete: an error, as dsh writes it on stderr (`dsh: <code>: <message>`: the code, and
        for dsh's unclassified PI_AI_ERROR its words, tell a provider that could not serve, outage), or any other
        end (aborted, max-tokens, blocked, interrupted, ...); a failure outside a turn."""
        kind = event.get("type")
        reason = event.get("reason") if isinstance(event.get("reason"), dict) else {}
        if kind == "final" and reason.get("kind") not in (None, "completed"):
            error = reason.get("error") if isinstance(reason.get("error"), dict) else {}
            if error.get("code"):
                return [f"dsh: {error['code']}: {error.get('message') or ''}"]
            return [str(error.get("message") or f"run {reason['kind']}")]
        if kind == "error":
            return [str(event.get("message") or "")]
        return []

    @classmethod
    def last_message(cls, log, last=None):
        """The `final` event's answer (dsh's last assistant text, never cut)."""
        text = ""
        for event in events(log):
            if event.get("type") == "final" and isinstance(event.get("text"), str):
                text = event["text"]
        return text

    @classmethod
    def parse(cls, log, model):
        return parse_dsh(log, model)

    @classmethod
    def steps(cls, stream):
        return dsh_steps(stream)

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        """The launcher's options first (the profile, the `--patch` layers: those in `args`, a deployment's, then
        the session's own, which is applied last and so wins), then the headless app's; dsh's launcher reads its
        own options only before the first one it does not know. Under workspace-write the `writable` paths are
        granted to dsh's own sandbox by their real paths, as it requires (an existing directory, no link)."""
        s, home = self.settings, last_file.parent                      # the session's home
        mode = s.get("permission_mode") or "workspace-write"
        if mode not in DSH_PERMISSION_MODES:
            raise ValueError(f"dsh: permission_mode is one of {DSH_PERMISSION_MODES}, not {mode!r}")
        added = []
        for path in s.get("writable") or () if mode == "workspace-write" else ():
            real = os.path.realpath(path)
            if not os.path.isdir(real):
                raise ValueError(f"dsh: a writable path is an existing directory, not {str(path)!r}")
            added += ["--add-dir", real]
        patches, rest = _dsh_args(s.get("args") or [])
        resume = _dsh_session(home, session) if session else None
        return [str(s.get("bin") or self.program), "--profile", "headless", *patches,
                "--patch", str(home / DSH_PATCH), "--json", "--permission-mode", mode,
                "--approval-policy", "never", *added,
                *(["--session-id", resume] if resume else []), *rest,
                *(["-"] if s.get("stdin") else ["--", prompt])]


def _dsh_args(args) -> tuple[list[str], list[str]]:
    """(the `--patch` layers among `args`, the other arguments): dsh's launcher takes a layer only before the app's
    options, so the layers go first, in their order."""
    args, patches, rest, i = [str(a) for a in args], [], [], 0
    while i < len(args):
        if args[i] == "--patch" and i + 1 < len(args):
            patches += args[i:i + 2]
            i += 2
            continue
        (patches if args[i].startswith("--patch=") else rest).append(args[i])
        i += 1
    return patches, rest


def _dsh_session(home: Path, handle) -> str | None:
    """Session `handle` when `home` keeps it (sessions/<its directory>/<id>/): dsh refuses an id it does not know, so
    a call whose session is gone starts a new one. dsh also resumes a session only in the directory it ran in, which
    an AgentEvolver's calls share (a resume elsewhere would fail rather than start over)."""
    if not re.fullmatch(r"session-[A-Za-z0-9-]+", str(handle)):
        return None
    root = Path(home) / "sessions"
    found = [p for p in root.glob(f"*/{handle}") if p.is_dir() and not p.is_symlink() and not p.parent.is_symlink()]
    return str(handle) if found else None


HERMES_PROVIDER = "hermit"              # the config.yaml provider a bound model is given under
HERMES_PLUGIN = "hermit_stream"         # hermit's plugin (hermit.agent.base.hermes_plugin): the session's event stream
HERMES_PLUGIN_SOURCE = Path(__file__).with_name("hermes_plugin")
# The toolsets a session is offered: the shell (and its background processes), the file tools and the to-do list;
# `skills` when it has skills (HERMIT_HERMES_SKILLS), the call's tools by their MCP server's name. Never: web search,
# extraction and the browser (they reach the network past the run's sandbox, through services of their own keys),
# delegation (no roles here), clarify (no one answers), memory, session search, cron, kanban and the rest of Hermes's
# assistant's toolsets
HERMES_TOOLSETS = ("terminal", "file", "todo")
HERMES_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")   # agent.reasoning_effort
# Hermes's auxiliary tasks (side requests of their own), all sent to the session's own model: by default each picks a
# provider of its own (`auto`: OpenRouter, Nous, ... after the main one), past the run's model and its usage
HERMES_AUX_TASKS = ("vision", "web_extract", "compression", "skills_hub", "approval", "mcp", "title_generation",
                    "memory_query_rewrite", "tts_audio_tags", "triage_specifier", "kanban_decomposer",
                    "profile_describer", "goal_judge", "curator", "monitor", "background_review", "moa_reference",
                    "moa_aggregator")
# Hermes's reasons (its classification of a failed request, `reason`) for a provider that could not serve, which it
# retries itself first; and for a request a retry would send to the same refusal
HERMES_OUTAGES = ("rate_limit", "upstream_rate_limit", "overloaded", "server_error", "timeout")
HERMES_REJECTED = ("auth", "auth_permanent", "billing", "model_not_found", "provider_policy_blocked",
                   "content_policy_blocked", "format_error", "context_overflow", "payload_too_large",
                   "ssl_cert_verification")
HERMES_SKILLS_ENV = "HERMIT_HERMES_SKILLS"   # the session's skills folder: its config names it by this variable
HERMES_PARAMS = ("max_turns", "skills_dir")  # a Hermes session's settings a caller passes on
HERMES_CHECKED = 4102444800             # when the home's update check was "made" (2100): Hermes makes no other
HERMES_SETTINGS = "hermit.json"         # beside the plugin: what it is to check and set in the session
# What a kept home (the Evolver's) keeps between calls: Hermes's sessions (its state database, with its write-ahead
# log), hermit's usage ledger and Hermes's logs. Everything else a session could have left there to change the next
# one is removed: a profile Hermes would switch its home to (active_profile, profiles/), a .env or .op.env it loads,
# its identity text (SOUL.md), plugins, hooks, credentials (auth.json, .hermes/), skills, memories and caches
HERMES_MARK = ".hermit-hermes-home"     # a home hermit made: the only kind it clears
HERMES_KEPT = ("state.db", "state.db-wal", "state.db-shm", "usage", "logs", HERMES_MARK)
# Hermes caps a hook's payload (the request it reports) at 50,000 characters, past which the plugin would see no tools
HERMES_PAYLOAD_CHARS = "50000000"
# A catalog of models Hermes reads as fresh (by its mtime) instead of fetching models.dev's, which it does for a model
# of a known provider's host whose context window it is not told: no request besides the model's
HERMES_CATALOG = json.dumps({HERMES_PROVIDER: {"id": HERMES_PROVIDER, "models": {}}})
_HERMES_VERSIONS: dict[str, str | None] = {}


def _hermes_version(program: str) -> str | None:
    """The installed Hermes's version, which its update check's cache must name to be kept (else every session asks
    PyPI), read from its package by the interpreter its launcher names, never by running Hermes (`hermes --version`
    checks for an update itself); once per launcher. None when it cannot be read: Hermes then makes its check."""
    found = shutil.which(program)
    if not found:
        return None
    if found not in _HERMES_VERSIONS:
        version = None
        try:
            with open(found, "rb") as f:
                first = f.readline(512)
            words = first[2:].decode().split() if first.startswith(b"#!") else []
            interpreter = words[1:2] if words and Path(words[0]).name == "env" else words[:1]
            if interpreter:
                out = subprocess.run([*interpreter, "-I", "-c", "from importlib.metadata import version; "
                                      "print(version('hermes-agent'))"], capture_output=True, text=True, timeout=60)
                version = out.stdout.strip() or None if out.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            version = None
        _HERMES_VERSIONS[found] = version
    return _HERMES_VERSIONS[found]


def _hermes_issues(settings: dict) -> list[tuple[str, str]]:
    """(the setting, what is wrong with it) for a Hermes session's effort and turn limit."""
    out, effort = [], settings.get("effort")
    effort = "none" if effort is False else effort          # YAML reads a bare `off`/`no` as false
    if effort is not None and str(effort) not in HERMES_EFFORTS:
        out.append(("model.effort", f"is one of {', '.join(HERMES_EFFORTS)} for Hermes, not {effort!r}"))
    if effort is not None and not settings.get("model"):
        out.append(("model.effort", "needs its model for Hermes: it is that model's reasoning effort"))
    turns = settings.get("max_turns")
    if turns is not None and (isinstance(turns, bool) or not isinstance(turns, int) or turns < 1):
        out.append(("hermes.max_turns", f"is a positive number of model requests a turn, not {turns!r}"))
    return out


def hermes_problems(settings: dict, who: str) -> list[str]:
    """What every session of a hermes agent would refuse of its settings, found before the first one rather than at
    each session, after its task's or its learner step's rollouts: an effort Hermes has not (it would warn and go on
    at its default) or one with no model to take it, a turn limit that is not a positive number, web search.
    `settings` are the agent's params as bound; `who` its section of the run config, agent or evolver."""
    out = [f"{who}.{field} {why}" for field, why in _hermes_issues(settings)]
    if settings.get("web_search"):
        out.append(f"{who}.params.web_search: Hermes has no web search here (its search and extraction services reach "
                   "the network past the run's sandbox, on keys of their own): set it to false")
    return out


class Hermes(CliAgent):
    """Hermes Agent (`hermes chat -Q`, 0.19). Its home is HERMES_HOME and its HOME, holding the session's config.yaml
    (rewritten for every call), its state database (the sessions a resume finds) and hermit's plugin. `chat -Q`
    prints only the reply: the plugin (hermit.agent.base.hermes_plugin, enabled in the config) writes each hook
    Hermes fires (a model request with its text, reasoning, tool calls and usage; a failed request with Hermes's own
    classification; a tool's result; the turn's end) as a JSON line on the session's stdout, the stream hermit keeps.

    A bound model is the config's provider `hermit` (Binding.hermes_provider), its key read by Hermes from the
    backend's variable; Hermes runs a model reference only (no login, no provider of its own). What Hermes would reach
    besides that model is off: its auxiliary tasks go to the same model (HERMES_AUX_TASKS), no fallback provider, no
    tirith download, no update check, no models.dev catalog (HERMES_CATALOG), no memory, no skill-creation nudges or
    background review, no title request (a local server it may still ask for the model's context window). The reply
    is the model's own: Hermes's verifier footer and completion explainer are off. The call's tools are an MCP server Hermes waits for before its first request; the session's own tools
    are HERMES_TOOLSETS. Approvals are never asked (--yolo: Hermes still refuses its hardline commands). The call's
    system instructions are its config's agent.system_prompt, after Hermes's own.

    Hermes reads the project's context file from its working directory (.hermes.md, up to the repository's root, else
    AGENTS.md, CLAUDE.md, .cursorrules: the first found) and no project file of tools or skills: a deployment's
    skills folder is the session's `skills_dir` (hermit.hosts.hermes). `context_files` false (the Evolver's) reads
    none (--ignore-rules; the plugin turns off the subdirectory hints, which --ignore-rules leaves on). Hermes's
    prompt-injection scan replaces a context file it matches with a notice: a session whose context was refused so
    has failed (`tools_down`). A kept home holds only HERMES_KEPT between calls, and a home hermit did not make is
    never cleared. Hermes exits 1 for a failed turn and 130 when a signal stopped it; whether the session
    served is read from the stream (`outcome`). Hermes is a Python program: the caller's PYTHONPATH reaches its own
    interpreter too, as it reaches the session's commands."""
    name = backend = program = "hermes"
    label = "Hermes Agent"
    home_var, user_folder = "HERMES_HOME", ".hermes"
    home_files = (".env",)                        # where Hermes keeps keys; never copied: it signs in through a model
                                                  # reference only (_sign_in), and a session's home holds no .env
    turn_done = "hermes.session_end"
    binds_mounts = True                           # its search_files runs ripgrep without --follow

    def home_env(self, home):
        """Every variable Hermes reads its own files by: its home, HOME (its commands' too: Hermes keeps an HOME
        that is not its profile's) and the XDG folders, so none of the user's own is read; tirith off; the session's
        skills folder (HERMES_SKILLS_ENV), which the config names, as the sandbox spells it."""
        s = self.settings
        return {"HERMES_HOME": str(home), "HOME": str(home), "HERMES_REAL_HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local" / "share"),
                "XDG_CACHE_HOME": str(home / ".cache"), "XDG_STATE_HOME": str(home / ".local" / "state"),
                "TIRITH_ENABLED": "0", "HERMES_PLUGIN_PAYLOAD_MAX_CHARS": HERMES_PAYLOAD_CHARS,
                **({HERMES_SKILLS_ENV: str(s["skills_dir"])} if s.get("skills_dir") else {})}

    @classmethod
    def user_home(cls) -> Path:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / cls.user_folder)

    def dropped_env(self):
        """The caller's own Hermes settings (`HERMES_*`: another home, safe mode, which loads no plugin, yolo, a
        system prompt, ...; `TERMINAL_*`, the backend and working directory of its commands; `TIRITH_*`) and the
        keys of the providers Hermes could fall back to or route a side request to: the session has only its home's
        settings and its model's key (a variable `env` gives still passes)."""
        own = self._key_env()
        return tuple(name for name in os.environ
                     if name != own and (name.startswith(("HERMES_", "TERMINAL_", "TIRITH_")) or
                                         name in HERMES_PROVIDER_KEYS))

    def _sign_in(self, home):
        """None: Hermes runs a model reference, its key read from the backend's variable."""
        s = self.settings
        if s.get("login"):
            raise Unsupported("hermes takes no login: its model is a <backend>/<model> reference")
        if not s.get("provider") or not s.get("model"):
            raise Unsupported("hermes runs a <backend>/<model> reference (agent.model or evolver.model): it signs in "
                              "no other way")
        return []

    def _config(self, tools_url: str | None, tools_name: str) -> dict:
        s = self.settings
        effort = "none" if s.get("effort") is False else s.get("effort")
        binding = s.get("binding") or {}
        model = {"default": str(s["model"]), "provider": HERMES_PROVIDER,
                 **({"context_length": int(binding["context_window"])} if binding.get("context_window") else {}),
                 # the output limit of a request (Hermes reads no provider's own for the session's requests)
                 **({"max_tokens": int(binding["max_output_tokens"])} if binding.get("max_output_tokens") else {})}
        agent = {**({"max_turns": int(s["max_turns"])} if s.get("max_turns") else {}),
                 **({"reasoning_effort": str(effort)} if effort else {}),
                 **({"system_prompt": str(s["append_system_prompt"])} if s.get("append_system_prompt") else {})}
        aux = {task: {"provider": "main", "model": "", "base_url": "", "api_key": ""} for task in HERMES_AUX_TASKS}
        aux["title_generation"]["enabled"] = False
        config = {"model": model, "providers": {HERMES_PROVIDER: json.loads(json.dumps(s["provider"]))},
                  "fallback_providers": [], "plugins": {"enabled": [HERMES_PLUGIN]}, "agent": agent,
                  "auxiliary": aux, "memory": {"memory_enabled": False, "user_profile_enabled": False,
                                               "nudge_interval": 0},
                  "skills": {"creation_nudge_interval": 0,
                             "external_dirs": [f"${{{HERMES_SKILLS_ENV}}}"] if s.get("skills_dir") else []},
                  "curator": {"enabled": False},
                  # the reply is the model's own: no verifier's footer or explanation of Hermes's added to it
                  "display": {"show_reasoning": False, "file_mutation_verifier": False,
                              "turn_completion_explainer": False},
                  "security": {"tirith_enabled": False}, "approvals": {"mode": "off"},
                  # the deployment's context whole (Hermes's default cuts one past a share of the context window)
                  "context_file_max_chars": 1_000_000}
        if tools_url:
            # A tool call may take minutes (a Trainer tool runs rollouts); the first request waits for the server
            config["mcp_servers"] = {tools_name: {"url": tools_url, "timeout": 1800, "connect_timeout": 60}}
            config["mcp_discovery_timeout"] = 60
        return config

    def prepare_home(self, home, roles, tools_url, tools_name):
        """config.yaml (the session's settings, _config), hermit's plugin and its settings (the MCP server it is to
        find in the first request; the subdirectory hints off for a session that reads no context file), a fresh
        model catalog and update check, in a home cleared of everything but HERMES_KEPT and the session's own
        output (its stream, its stderr): a kept home (the Evolver's) holds nothing a session left to change the next
        one. No host path is written in them: a sandbox translates only the command, the environment and the
        prompt."""
        if roles:
            raise Unsupported("hermes takes no roles: an adapter's roles stay files its context names")
        s = self.settings
        if s.get("text_only"):
            raise Unsupported("hermes: a session with no tools (text_only) is not offered")
        if s.get("web_search"):
            raise Unsupported("hermes has no web search here: set web_search to false")
        if tools_url and not re.fullmatch(r"[A-Za-z0-9_]{1,64}", tools_name):
            raise ValueError(f"hermes takes an MCP server name of letters, digits and _, not {tools_name!r}")
        problems = _hermes_issues(s)
        if problems:
            raise ValueError("hermes: " + "; ".join(f"{field.split('.')[-1]} {why}" for field, why in problems))
        import yaml
        own = {f"agent-{self.backend}.jsonl", "last_message.txt",
               *(Path(str(s[k])).name for k in ("log", "stderr_log")
                 if s.get(k) and Path(os.path.abspath(str(s[k]))).parent == Path(os.path.abspath(home)))}
        entries = [e for e in os.listdir(home) if e not in own]
        if entries and not _regular(home / HERMES_MARK):
            raise Unsupported(f"hermes: {home} holds files hermit did not put there, and a session's home is cleared "
                              "before each call: give the session a home of its own (or none, a fresh one)")
        (home / HERMES_MARK).touch()
        for entry in entries:
            if entry not in HERMES_KEPT:
                _clear(home / entry)                  # a directory or a link
                (home / entry).unlink(missing_ok=True)   # a file
        plugin = home / "plugins" / HERMES_PLUGIN
        plugin.mkdir(parents=True)
        for name in ("__init__.py", "plugin.yaml"):   # copied as new files: never the installation's modes
            (plugin / name).write_bytes((HERMES_PLUGIN_SOURCE / name).read_bytes())
        (plugin / HERMES_SETTINGS).write_text(json.dumps({"mcp_servers": [tools_name] if tools_url else [],
                                                          "subdirectory_hints": bool(s.get("context_files", True))}))
        (home / "config.yaml").write_text(yaml.safe_dump(self._config(tools_url, tools_name), sort_keys=False))
        (home / "models_dev_cache.json").write_text(HERMES_CATALOG)
        version = _hermes_version(str(s.get("bin") or self.program))
        if version:                                # no update check: Hermes's cache of one, for this version
            (home / ".update_check").write_text(json.dumps({"ts": HERMES_CHECKED, "behind": 0, "rev": None,
                                                            "ver": version}))

    @classmethod
    def web_search_args(cls, enabled: bool) -> list[str]:
        """Hermes's web search and extraction are services of their own keys, past the run's sandbox: off is the
        only setting (prepare_home refuses on)."""
        if enabled:
            raise Unsupported("hermes has no web search here: set web_search to false")
        return []

    def system_settings(self, system, prompt):
        return {"append_system_prompt": system}, prompt

    @classmethod
    def served(cls, raw):
        """The turn completed (its `hermes.session_end`), with a reply."""
        objects = hermes_events(_objects(raw)[0])
        end = next((e for e in reversed(objects) if e.get("type") == cls.turn_done), None)
        return bool(end and end.get("completed") is True and
                    any(e.get("type") == "hermes.reply" and e.get("text") for e in objects))

    @classmethod
    def notices(cls, raw):
        """Hermes's lines that are no event (its stderr, its notes), without those it writes for every session (its id,
        a resume's note), and the errors of the turn's own events (hermes_events: a reply printed after the turn
        that reads as an event is none)."""
        objects, other = _objects(raw)
        found = [line for line in other
                 if line.strip() and not line.startswith(("session_id: ", "↻ Resumed session ", "↪ "))]
        for e in hermes_events(objects):
            found += cls.errors(e)
        return "\n".join(found)

    @classmethod
    def errors(cls, event):
        """A failed request Hermes gave up on or retried (its reason, status and message); a turn that did not
        complete."""
        kind = event.get("type")
        if kind == "hermes.api_error":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            status = f" (HTTP {event['status_code']})" if event.get("status_code") else ""
            return [f"hermes: {event.get('reason') or 'error'}{status}: {error.get('message') or ''}"]
        if kind == cls.turn_done and event.get("completed") is False:
            return ["hermes: the turn was interrupted" if event.get("interrupted") else
                    "hermes: the turn did not complete (Hermes's turn limit, agent.hermes.max_turns, or no response "
                    "of the model it could use)"]
        return []

    def outcome(self, raw, stream, last_file):
        """From the plugin's events: a session served once its turn completed with a reply. One that did not is
        `unavailable` when its last failed request was one Hermes classed as a provider that could not serve (its
        `reason`: HERMES_OUTAGES, or a 429 or 5xx status), `rejected` when one a retry would meet again
        (HERMES_REJECTED, or a 400, 401, 403 or 404), never by its words. A run that wrote no event (Hermes stopped
        before its plugin loaded: a config it refused, an unknown session) started no session."""
        objects = hermes_events(_objects(raw)[0])
        notes, done = self.notices(raw), self.served(raw)
        error = next((e for e in reversed(objects) if e.get("type") == "hermes.api_error"), {})
        # a request after it (one that answered, or any sent: a reply cut at its output limit answers with no
        # hermes.api_request) means Hermes went on past that failure
        later = error and any(e.get("type") in ("hermes.api_request", "hermes.request_start")
                              for e in objects[objects.index(error) + 1:])
        reason, status = str(error.get("reason") or ""), error.get("status_code")
        status = status if isinstance(status, int) and not later else None
        reason = "" if later else reason
        busy = not done and (reason in HERMES_OUTAGES or status == 429 or (status or 0) >= 500)
        end = next((e for e in reversed(objects) if e.get("type") == self.turn_done), {})
        reply = self.last_message(stream, last_file)
        # the turn limit: the summary Hermes then asks for is the reply (a turn that ended with none met another end)
        cut = end.get("completed") is False and not end.get("interrupted") and bool(reply)
        hermes = objects
        down = self.tools_down(objects)
        if down:                                      # newest first: the cause before Hermes's own lines
            notes = (f"{down}" + (f"\n{notes}" if notes else ""))
        return {"reply": reply if done or cut else "", "served": done,
                "unavailable": busy, "refused": False, "failed": not done or bool(down),
                "rejected": not done and not busy and (reason in HERMES_REJECTED or status in (400, 401, 403, 404)),
                "finish_reason": "stop" if done else ("length" if cut else None),
                "failure": "" if done and not down else (notes or "the session ended without an answer")[-600:],
                "started": bool(hermes)}

    @staticmethod
    def tools_down(objects: list[dict]) -> str | None:
        """Why the session did not run as it was given, though it may have answered, or None: an MCP server hermit
        gave it whose tools its first request did not offer (Hermes waits mcp_discovery_timeout for its servers, then
        goes on without the ones it could not reach); a context file Hermes's prompt-injection scan refused whole (the
        model saw a `[BLOCKED: ...]` notice in its place); subdirectory hints the plugin could not turn off for a
        session that is to read no context file."""
        settings = next((e for e in objects if e.get("type") == "hermes.settings"), {})
        if settings.get("hints_off") is False:
            return ("Hermes's subdirectory hints could not be turned off (not Hermes 0.19?): the session could be "
                    "given a folder's AGENTS.md, which it is to read none of")
        told = next((e for e in objects if e.get("type") == "hermes.request_tools"), None)
        if not told:
            return None
        for item in told.get("blocked") or []:
            if isinstance(item, dict):
                return (f"Hermes's prompt-injection scan refused the context file {item.get('file')} "
                        f"({item.get('findings')}): the session ran without it")
        names = [str(n) for n in told.get("names") or []]
        server = next((str(server) for server in told.get("expected") or []
                       if not any(n.startswith(f"mcp__{server}__") for n in names)), None)
        return None if server is None else (f"the MCP server {server} did not reach the session's first request, so "
                                            "the session ran without its tools")

    def adjust_usage(self, home, handle, usage, resumed):
        """The auxiliary calls' usage (records.parse_hermes: the session's running totals) as this call's share: a
        resumed session's earlier calls taken off (_this_call). A bound model's cost is left to its price
        (price_usage): Hermes's own figure is its catalog's."""
        from hermit.agent.base.records import HERMES_AUX
        if handle and not any(u.model.endswith(HERMES_AUX) for u in usage):
            # a turn that failed reports no end, so neither its auxiliary calls: Hermes's own record of them is read
            usage = [*usage, *_hermes_aux(home, handle, (usage[0].model if usage else str(self.settings.get("model")))
                                          + HERMES_AUX)]
        out = []
        for u in usage:
            if u.model.endswith(HERMES_AUX) and handle:
                u = _this_call(home, f"{handle}.aux", u, resumed=resumed,
                               fields=("input_tokens", "cached_input_tokens", "output_tokens", "calls"))
                if not (u.calls or u.input_tokens or u.output_tokens):
                    continue
            u.cost_usd = None
            out.append(u)
        return out

    @classmethod
    def last_message(cls, log, last=None):
        """The turn's final reply (`hermes.reply`: Hermes's last text, or the summary it asked for at its turn
        limit)."""
        text = ""
        for event in hermes_events(events(log)):
            if event.get("type") == "hermes.reply" and isinstance(event.get("text"), str):
                text = event["text"]
        return text

    @classmethod
    def parse(cls, log, model):
        return parse_hermes(log, model)

    @classmethod
    def steps(cls, stream):
        return hermes_steps(stream)

    def command(self, prompt, workspace, last_file, *, session=None, roles=(), tools_url=None):
        """`chat -Q -q`: one turn, its reply on stdout (and the plugin's events), the session's id on stderr. The
        session's toolsets only (`-t`); `--source tool` marks the session as one a program ran; a session handle the
        home keeps is resumed (Hermes refuses an id it does not know, so one that is gone starts a new session).
        Hermes takes the prompt as an argument only (128 KiB at most): a longer one is refused, not cut."""
        s, home = self.settings, last_file.parent
        if len(prompt.encode()) > ARG_MAX:
            raise Unsupported(f"hermes takes its prompt as one argument, {ARG_MAX} bytes at most: this one is "
                              f"{len(prompt.encode())} (put the rest in a file of the workspace the prompt names)")
        toolsets = [*HERMES_TOOLSETS, *(["skills"] if s.get("skills_dir") else []),
                    *([s.get("tools_name") or "hermit_tools"] if tools_url else [])]
        resume = _hermes_session(home, session) if session else None
        return [str(s.get("bin") or self.program), "chat", "-Q", "--yolo", "--source", "tool", "-t", ",".join(toolsets),
                *([] if s.get("context_files", True) else ["--ignore-rules"]),
                *(["--resume", resume, "--no-restore-cwd"] if resume else []), *(s.get("args") or []), "-q", prompt]


# The variables of the providers Hermes reaches on its own (a fallback, an auxiliary task's `auto` choice): never a
# session's, but for its own model's key
# (ANTHROPIC_AUTH_TOKEN too: the Anthropic SDK of a Messages-API session sends it beside the bound key, to that backend)
HERMES_PROVIDER_KEYS = ("OPENROUTER_API_KEY", "NOUS_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN",
                        "ANTHROPIC_AUTH_TOKEN",
                        "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "DEEPSEEK_API_KEY", "GROQ_API_KEY",
                        "MISTRAL_API_KEY", "FIREWORKS_API_KEY", "TOGETHER_API_KEY", "KIMI_API_KEY", "ZAI_API_KEY",
                        "GLM_API_KEY", "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "HF_TOKEN", "COPILOT_GITHUB_TOKEN",
                        "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "EXA_API_KEY", "FIRECRAWL_API_KEY",
                        "TAVILY_API_KEY", "PARALLEL_API_KEY", "FAL_KEY", "BROWSERBASE_API_KEY")


def _hermes_session(home: Path, handle) -> str | None:
    """Session `handle` when the home's state database keeps it: Hermes refuses an id it does not know, so a call
    whose session is gone starts a new one. The session could write its home: the database and its write-ahead log
    are read as copies in a directory of this process's own (regular files of the home, never through a link), so
    SQLite writes nothing there and sees what the log holds."""
    import sqlite3
    if not re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{6}", str(handle)):
        return None
    with tempfile.TemporaryDirectory(prefix="hermit-hermes-") as tmp:
        for name in ("state.db", "state.db-wal"):
            source = Path(os.path.abspath(home)) / name
            if _regular(source) and Path(os.path.realpath(source)).parent == Path(os.path.realpath(home)):
                shutil.copyfile(source, Path(tmp) / name, follow_symlinks=False)
        if not (Path(tmp) / "state.db").is_file():
            return None
        try:
            with contextlib.closing(sqlite3.connect(Path(tmp) / "state.db")) as c:
                row = c.execute("SELECT 1 FROM sessions WHERE id = ?", (str(handle),)).fetchone()
        except sqlite3.Error:
            return None
    return str(handle) if row else None


def _hermes_aux(home: Path, handle, model: str) -> list:
    """Session `handle`'s auxiliary calls (a compression's summary, ...) as Hermes recorded them in the home's state
    database, running totals as the plugin's `hermes.session_end` reports them: [] when there are none or the database
    cannot be read. Read as copies, as _hermes_session reads it."""
    import sqlite3
    from hermit.agent.model.usage import Usage
    with tempfile.TemporaryDirectory(prefix="hermit-hermes-") as tmp:
        for name in ("state.db", "state.db-wal"):
            source = Path(os.path.abspath(home)) / name
            if _regular(source) and Path(os.path.realpath(source)).parent == Path(os.path.realpath(home)):
                shutil.copyfile(source, Path(tmp) / name, follow_symlinks=False)
        if not (Path(tmp) / "state.db").is_file():
            return []
        try:
            with contextlib.closing(sqlite3.connect(Path(tmp) / "state.db")) as c:
                rows = c.execute("SELECT api_call_count, input_tokens, output_tokens, cache_read_tokens, "
                                 "cache_write_tokens FROM session_model_usage WHERE session_id = ? AND "
                                 "COALESCE(task, '') != ''", (str(handle),)).fetchall()
        except sqlite3.Error:
            return []
    u = Usage(model=model)
    for calls, given, output, read, written in rows:
        u.calls += int(calls or 0)
        u.input_tokens += int(given or 0) + int(read or 0) + int(written or 0)
        u.cached_input_tokens += int(read or 0)
        u.output_tokens += int(output or 0)
    return [u] if u.calls or u.input_tokens or u.output_tokens else []


# Every CLI Base Agent, by each name make() takes for it.
CLIS: dict[str, type[CliAgent]] = {n: c for c in (Codex, Claude, Pi, MiniSweAgent, OpenCode, Dsh, Hermes)
                                   for n in (c.backend, *c.aliases)}


def _this_call(home: Path, handle: str, reported, resumed: bool,
               fields=("input_tokens", "cached_input_tokens", "output_tokens")):
    """This call's usage: Codex reports a thread's running total, so a resumed thread's report counts its earlier
    calls again. The last total of each thread is kept in the home (`usage/<thread>.json`) and taken off. `fields`:
    the running totals (OpenCode's session totals count its compactions too)."""
    from hermit.agent.model.usage import Usage
    ledger = home / "usage" / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', handle)}.json"
    # The session could write its home: a link it left there (the ledger's directory or the ledger) is removed,
    # never followed, and the ledger is written without following one.
    _real_dir(ledger.parent)
    try:
        before = json.loads(ledger.read_text()) if resumed and _regular(ledger) else {}
        before = {f: int(before.get(f, 0)) for f in fields} if isinstance(before, dict) else {}
    except (OSError, ValueError, TypeError, OverflowError):     # OverflowError: a total of 1e1000
        before = {}
    if any(before.get(f, 0) > getattr(reported, f) or before.get(f, 0) < 0 for f in fields):
        before = {}                                 # no earlier total of this thread: the session wrote it
    _clear(ledger)                                  # a link or a pipe left there: removed, never written through
    fd = os.open(ledger, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps({f_: getattr(reported, f_) for f_ in fields}))
    return Usage(reported.model, **{"calls": reported.calls,
                                    **{f: max(0, getattr(reported, f) - int(before.get(f, 0))) for f in fields}},
                 cost_usd=None if before else reported.cost_usd)


def _overlap(a: Path, b: Path) -> bool:
    a, b = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _target(m: Mount, workspace: Path) -> Path:
    """Where a mount is seen: its target, under the workspace when relative."""
    return Path(m.target) if Path(m.target).is_absolute() else workspace / m.target


_BWRAP_BINDS: dict[str, bool] = {}
_WARNED: set[str] = set()                      # what this process has warned of once


def _bwrap_binds() -> str | None:
    """bubblewrap, where it can make a mount namespace here (also inside a run's sandbox, which allows a nested one);
    else None. Asked once per process."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return None
    if bwrap not in _BWRAP_BINDS:
        try:
            _BWRAP_BINDS[bwrap] = subprocess.run([bwrap, "--dev-bind", "/", "/", "--", "true"], capture_output=True,
                                                 timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            _BWRAP_BINDS[bwrap] = False
    return bwrap if _BWRAP_BINDS[bwrap] else None


def _bound(command: list[str], mounts: list[Mount], workspace: Path, hidden: list[Path] = ()) -> list[str]:
    """`command` in a mount namespace of its own in which each mount inside the workspace is its source bound at its
    target (read-only unless the mount says otherwise): a real directory, which `find`, `rg --files` and the CLI's
    own file tools descend into, as in a container; and each of `hidden` (the login's plan, which every session on the
    machine obeys and processes outside any sandbox write) an empty directory of its own, so no command of the session
    can change, lock or forge it. Everything else is as it was (`--dev-bind / /`: the same files, network and
    processes). Without a working bubblewrap the command is returned as it was, and the mounts are linked."""
    inside = [m for m in mounts if _elsewhere(m)]
    bwrap = _bwrap_binds() if inside or hidden else None
    if bwrap is None and hidden and os.environ.get("HA_ADAPTER_SANDBOX_ENFORCE") == "required":
        # In the task sandbox (its worker sets the run's enforce) this cover is all that keeps the session's commands
        # off the plan every session on the machine obeys: a run that requires its sandbox does not run without it.
        raise Unsupported(f"bubblewrap cannot make a mount namespace inside the task sandbox, so the login's plan "
                          f"({', '.join(map(str, hidden))}) cannot be kept from the session's commands; the run's "
                          "sandbox.enforce is required (environment.image runs each session in a container instead)")
    if bwrap is None:
        if inside and "linked" not in _WARNED:
            _WARNED.add("linked")
            print("hermit: bubblewrap cannot make a mount namespace here, so a task's data in the workspace is linked, "
                  "not bound: a search that walks the tree (`grep -r`, `find`, Claude Code's Glob and Grep, dsh's glob "
                  "and grep) does not follow a link",
                  file=sys.stderr, flush=True)
        if hidden and "plan" not in _WARNED:
            _WARNED.add("plan")
            print(f"hermit: bubblewrap cannot make a mount namespace here, so the session's commands can reach the "
                  f"login's plan directory ({', '.join(map(str, hidden))}); its files are never followed through a "
                  f"link, but a command can pause or lift the plan's holds", file=sys.stderr, flush=True)
        return command
    binds = [arg for path in hidden for arg in ("--tmpfs", str(path))]
    for m in inside:
        if m.target.is_symlink():                     # a link an earlier call (or the old way) left
            m.target.unlink()
        if Path(m.source).is_dir():
            m.target.mkdir(parents=True, exist_ok=True)
        else:
            m.target.parent.mkdir(parents=True, exist_ok=True)
            m.target.touch(exist_ok=True)
        binds += ["--ro-bind" if m.readonly else "--bind", str(m.source), str(m.target)]
    return [bwrap, "--die-with-parent", "--dev-bind", "/", "/", *binds, "--chdir", str(workspace), "--", *command]


def _elsewhere(m: Mount) -> bool:
    """Whether a mount is seen at another path than its source's: its target's folders resolved, not the target itself,
    which may be a link an earlier call left (to the source, or elsewhere)."""
    return m.target.parent.resolve() / m.target.name != Path(m.source).resolve()


def _is_bound(command: list[str], m: Mount) -> bool:
    """Whether `command` (from `_bound`) binds the mount at its target."""
    head = command[:command.index("--")] if "--" in command and Path(command[0]).name == "bwrap" else []
    return any(head[i] in ("--ro-bind", "--bind") and head[i + 2] == str(m.target) for i in range(len(head) - 2))


def _link(mounts: list[Mount]) -> None:
    """Without isolation, a mount inside the workspace is a link to its source (a link left from an earlier call is
    replaced)."""
    for m in mounts:
        if m.target.resolve() == Path(m.source).resolve():
            continue
        if m.target.is_symlink():
            m.target.unlink()
        if not m.target.exists():
            m.target.parent.mkdir(parents=True, exist_ok=True)
            m.target.symlink_to(m.source)
