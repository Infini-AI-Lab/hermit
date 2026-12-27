# How the sandbox works

Hermit confines acting workers, sandboxed judges, learner programs, adapter code and declared tools during training,
evaluation and checks. The native process sandbox uses bubblewrap on Linux and Seatbelt on macOS. This page shows how
those sandboxes are built, what is inside each one, and what they do not protect against. The settings are in
[Configuration](../framework/configuration.md#sandboxes); the design and its decisions are in
[Sandbox design](../developer/sandbox-design.md).

The host process (the Trainer, `hermit eval`, `hermit check`) is the only trusted part. It holds the data and split
files, the answers, the judge, the run records and the model credentials, and every handoff between sandboxes goes
through it.

## Roles and sandboxes

Three roles run in three kinds of sandbox. Sandboxes never reach each other; the host copies what passes between
them.

```{raw} html
:file: ../_includes/sandbox-roles.html
```

| Sandbox | Who runs inside | What is inside | Never inside |
|---|---|---|---|
| task | the acting agent, one worker per call; a task's declared tools; a `shared` judge after the agent | the declared task paths, packages and variables; the framework's Python environment; the acting layer; the frozen adapter; its model's key | the data and split files, the judge and its tests, the runs and trees |
| judge | the judge in `shared` mode (a new exec in the task sandbox) or `separate` mode (a fresh sandbox); a task's own verifier script (`hermit.task.verify:script`) in a sandbox of its own in either mode, over the agent's work directory when `shared` | the judge's file and `judge.tests`; `separate`: only the paths `judge.collect` names, copied through a sanitized archive; a verifier script: the task's environment, none of the acting model's grants (its key, its provider's hosts, its forwarded ports) | in `separate` mode, everything else the agent left |
| evolver | the learner's sessions, its roles, the programs it runs | the workspace under `/w`, the learner CLI, what the method declares, its models' keys | the framework's code (unless the method runs it), the data, the judge, the test split |

With `judge.mode: host` (the default) the judge runs in the host process on the downloaded output. Three cases run the
acting pipeline in the host process instead of a task sandbox, and each is recorded: `sandbox.enabled: false`, a
Harbor task set (Harbor's container is its environment), and `environment.runner: host` (a task whose own code
isolates what it runs, such as AgentDyn's hooks). With `environment.image`, a Codex or Claude Code acting agent runs
in a Docker container of its own, started by a worker on the host.

## Selecting a native sandbox

`sandbox.backend` defaults to `auto`. On Linux it selects `bwrap` (also spelled `bubblewrap`). On macOS it selects
`seatbelt`. Pin the backend in YAML or on the command line to require that platform. An invalid or incompatible
selection fails during configuration. Docker images and Harbor environments retain their own settings.

```bash
hermit check --config docs/_examples/first_training/run.yaml sandbox.enforce=required
hermit train --config docs/_examples/first_training/run.yaml sandbox.enforce=required
```

Check the run's `sandbox/*.json` records for `enforced: true` and `probe.passed: true`. A missing backend can run
unconfined only with `best_effort`. A failing profile, failed probe or unsupported restriction stops execution.

## Native macOS execution

Hermit uses the system's `/usr/bin/sandbox-exec`. Run from a normal terminal with Hermit's virtual environment
activated. No VM or extra Python environment is needed for the native backend. Apple marks this command deprecated.
A process already in a Seatbelt sandbox may be unable to start another profile.

- Each launch uses a deny-by-default profile, the same Python installation as Hermit, a private `TMPDIR`, and
  the run's file and environment grants. A denied path can raise `PermissionError`. Use `tempfile` or `$TMPDIR`
  for scratch files. A hard-coded `/tmp` is shared by macOS and receives no blanket grant.
- Codex sessions use the system CA bundle at `/private/etc/ssl/cert.pem` when available. Hermit preserves
  `CODEX_CA_CERTIFICATE` and `SSL_CERT_FILE` overrides. A custom bundle outside the readable paths needs a
  separate read grant. TLS verification stays enabled.
- The learner uses a private directory with the same relative names as the Linux workspace. Use the paths in
  `HA_CONTEXT` or the prompt. Each name is a symbolic link, which a recursive search does not enter by itself: end
  the path with a slash (`find material/current/`) or follow links (`find -L`, `grep -rS`, `rg --follow`). A CLI
  learner's prompt says so.
  A task's data mounted in an Acting Agent's workspace is a link too.
  The original authorized paths remain accessible. macOS cannot mount a directory at an arbitrary absolute path.
- A writable directory cannot be renamed or replaced from inside, nor can a directory in it that holds something
  hidden, read-only or granted by itself. A file granted by itself in a writable directory can be edited in place but
  not replaced, which `sed -i`, `git stash` and editors that save by renaming do: grant the directory alone. A
  directory that holds something hidden cannot be cloned (`cp -c`).
- In isolated mode only the declared loopback ports and framework sockets are reachable. The host's allowlist
  proxy mediates access to model providers. The Trainer starts adapter servers separately and gives the worker
  a per-call Unix socket for that frozen adapter. A worker cannot add evidence or learning-material paths.
  A worker with an adapter may also listen on eight loopback ports, chosen for the call, where a CLI agent's adapter
  tools are served, one a session (`tool_ports` in the launch record).
- `environment.network: public` opens IP addresses and name resolution, not the host's Unix sockets (Docker's, the
  ssh agent's). The system's certificate service, which fetches URLs on a caller's behalf, is open there only: under
  the other modes a program that verifies TLS through it (Go's default on macOS) cannot, and one that reads a CA file
  (Python, Node, curl, Codex, Claude Code) can.
- Codex's own command sandbox is a second Seatbelt profile, which macOS refuses, so Hermit's sandbox is the only one:
  Codex sessions run with `danger-full-access` inside it by default. A `codex_sandbox` set to `read-only` or
  `workspace-write` is kept, and every shell command of that session then fails.
- Python judges support shared and collected workspaces. Portable shell verifiers can use `$HERMIT_TESTS` and
  `$HERMIT_VERIFIER_LOGS` with Linux defaults `/tests` and `/logs/verifier`. A separate judge receives rewritten
  workspace paths in structured output. Absolute paths embedded in file contents stay unchanged.
- Seatbelt has no Linux PID or mount namespace. Hermit restricts process inspection and signalling to the launch's
  own processes. All of them are killed when its command ends, when the process that launched it is gone, and on
  Ctrl-C, by a process of the sandbox: a command that kills that one first can leave others behind. The names of
  POSIX shared memory are the machine's, so one call can leave data there for another. Treat in-process Python as
  trusted.
- CPU and file size limits are per process. A run that asks for `memory_mb` (as `examples/web` does) or NVIDIA
  devices is refused when it starts. MWM's fixed mounts, Linux-specific verifier scripts and integrations requiring
  nested confinement (including login plans) still require Linux.
- Not available inside: a server on a loopback port of its own choice (a client of it could reach the host's services
  too), pseudo-terminals, programs that control their terminal (a Python prompt, `less`), account lookups (`whoami`,
  `getpwuid`, `rsync -a`), set-user-ID programs (`ps`), `nohup`, file-change notifications (node's `fs.watch`),
  Xcode's own toolchain, programs that write to `/tmp` whatever `TMPDIR` says (`ed`, `diff <(a) <(b)`), and a script
  without a `#!` line run by its path from zsh (`sh run.sh` works). The Command Line Tools (`git`, `make`, `clang`)
  are, where installed, whether or not Xcode is.

## How one Linux sandbox is built

`hermit/sandbox.py` builds a bubblewrap command line. It is an allowlist: a path, a variable or a
host that is not declared does not exist inside.

```{raw} html
:file: ../_includes/sandbox-build.html
```

The pieces, in the order they are applied:

1. **Process.** `--die-with-parent --new-session --unshare-pid`: the sandbox sees only its own processes, cannot reach
   the host's through `/proc`, and ends when the process that started it ends. `/tmp` is an empty tmpfs each time.
2. **System.** `/usr` read-only, the `/lib`, `/lib64`, `/bin`, `/sbin` links as on the host, and only these `/etc`
   files: `ld.so.cache`, `ld.so.conf(.d)`, `alternatives`, `ssl`, `pki`, `resolv.conf`, `hosts`, `nsswitch.conf`,
   `passwd`, `group`, `localtime`, `crypto-policies`, `os-release`. The user's home is not shown.
3. **Python.** The interpreter hermit runs on, its standard library, and its environment's site directories as
   installed: whatever is installed there can be imported (`pip install 'hermit-harness[sandbox]'` installs numpy,
   pandas, scipy and torch). Not shown:
   - what a `.pth` file adds beside them, such as an editable install's checkout. `environment.packages` names such a
     distribution to show its package and its dependencies;
   - every other interpreter's site directory (a venv's base installation, a system Python under `/usr`): it is
     replaced by an empty directory;
   - the hermit package itself, unless the sandbox runs framework code (`framework`, as CommandEvolver's does).

   The interpreter's other names beside it (`python3` beside `python`) are shown, and when another interpreter comes
   first on `PATH` (hermit started from a virtual environment that is not activated), the interpreter's directory is
   moved to the front inside. A `python3` that a shell or a `#!/usr/bin/env python3` line looks up inside then runs
   on hermit's environment (unless that directory's `python3` is another version, as on the host). The sandbox's own
   command is found on the host's `PATH` before it starts: give a Python command as an absolute path
   (`sys.executable`).
4. **Programs.** A command started by name is run by its real path, except a virtual environment's interpreter whose
   environment is granted (for the sandbox or for the call), does not lie beneath a layout's root (the learner's
   `/w`), is reached from its grant only through links to places shown too, and whose links lead to its
   installation through no linked directory but the system's (`/bin`, `/lib`; not uv's version alias): it runs by its
   own name, so it finds its `pyvenv.cfg` and the environment's packages. Its installation is shown (a CLI under
   `~/.local/bin` and the package it belongs to, the interpreter its `#!` line names), with that installation's
   Python packages emptied, unless the program itself runs on Python (a pipx or venv install keeps its own).
5. **Declared paths.** Task paths, the call's work directory, the learner's workspace (bound under `/w`), and the
   collected paths of a `separate` judge. Paths under a bound source are translated in the command, the environment
   and the working directory, so the process sees the names it was told.
6. **`sandbox.hide`.** Each named module or package is covered under every name it is reachable by: a directory by an
   empty one, a file by an empty file, its package's `__pycache__` by an empty directory. Every sandbox except the
   judge's, and the acting agent's for a package `environment.packages` names too: the agent's own, which every
   other sandbox (the learner's, the adapter's, a task's declared tools') still covers. The run passes the list to
   the processes it starts in `HA_SANDBOX_HIDE`, so a sandbox a worker starts covers it too.
7. **Variables.** Only the declared ones (names or patterns such as `MWM_*`), the model key variables of the models
   this sandbox calls, and a fixed set the framework needs: `PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `PYTHONPATH`,
   `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `HA_CONTEXT`, `HA_TOOL_URL`, `HA_SANDBOX_HIDE`. A Claude subscription's token
   (`CLAUDE_CODE_OAUTH_TOKEN`) is none of these: it passes by name with the one call that runs a session on it.
8. **Limits.** `memory_mb`, `file_mb` and `cpu_s` become `RLIMIT_AS`, `RLIMIT_FSIZE` and `RLIMIT_CPU`, set on the
   command by the relay.
9. **GPUs.** `/dev` holds no GPU by default: CUDA finds no device, and EGL renders in software where the system
   has Mesa's llvmpipe (none: no EGL device at all).
   `environment.gpu: [8]` shows NVIDIA GPU 8 (the N of `/dev/nvidia<N>`, a GPU's Minor Number in `nvidia-smi -q`)
   and no other GPU's device: its device, the driver's `nvidiactl` and, when present, `nvidia-uvm` (CUDA needs
   it; the host's driver creates it on first CUDA use), `nvidia-modeset` and `nvidia-caps` (MIG), and read-only
   what CUDA and EGL read to find it: `/sys/devices`, `/sys/bus/pci`, `/sys/module/nvidia`,
   `/sys/module/nvidia_uvm`. Those `/sys` entries describe every PCI device, the other GPUs too (information, no
   access). These binds are made with the system's (after `/usr`). Inside, the shown GPUs count from 0, so a
   program selects them as `cuda:0` or `MUJOCO_EGL_DEVICE_ID=0`, not by their numbers on the host (do not pass the
   host's `CUDA_VISIBLE_DEVICES`). A GPU the machine lacks refuses the call. NVIDIA only; not with
   `environment.image`. Where nothing is confined (`sandbox.enabled: false`, `environment.runner: host`, or
   `enforce: best_effort` without bubblewrap) every GPU is there, as everything else is.

## Network

```{raw} html
:file: ../_includes/sandbox-network.html
```

- `no-network` and `allowlist` give the sandbox its own network namespace with loopback only. The ports it needs (its
  model server or meter, the tool endpoint, the loopback URLs in its environment, the allowlist proxy) are forwarded
  over Unix sockets by `hermit/sandbox_relay.py`. A URL in the command's arguments is never forwarded: a prompt can
  carry the learner's text.
- The allowlist proxy forwards CONNECT and plain HTTP only to the allowed hosts: the model providers of this sandbox's
  models and the declared `allowed_hosts`. On a machine whose only way out is an egress proxy (`HTTPS_PROXY`,
  `http://` or `https://`), it goes out through that proxy, except to the hosts `NO_PROXY` names.
- `public` is the host's network, unfiltered.

## The check before every start

Before the command starts, the relay checks from inside that an outside connection fails (with an isolated network),
that every forwarded port answers, and that the run's secrets and the home's `.ssh` and `.bashrc` are absent. If the
check fails, the command does not start. Each start of a task, judge, tool or learner sandbox in a run writes a
record, `sandbox/<role>-<n>.json` in the run directory: what was bound and under which names, the forwarded ports,
the variables passed, and the check (`hermit eval` writes its own beside its results). `hermit check`'s probes and
the strict spec and render sandboxes keep none.

## Models and keys

A sandbox gets the keys of the models it calls, the way Harbor gives its agents theirs: the key variable passes in, the
provider's host is allowed, and a model server or meter on the loopback is forwarded. A Codex ChatGPT login is copied
in and its hosts are allowed. A Claude subscription (`login: claude`) is not copied: its token passes by name with the
call that runs the session, so neither the sandbox's other commands nor its judge get it, and `api.anthropic.com` is
allowed.

What the run keeps is scrubbed of every key value (`hermit/redact.py`): each value of a key-like variable of the
Trainer (`..._API_KEY`, `..._KEY`, `..._TOKEN`, `..._SECRET`, at least 16 characters) becomes `<VARIABLE>`, in file
contents and in file names. [Sandbox design](../developer/sandbox-design.md#models-and-keys) lists everything that is
scrubbed and when.

## The evolver's workspace

The learner's working directory is `/w`:

```text
/w/adapter      the working copy (writable)          /w/state       state across calls (writable)
/w/material     the learning material                /w/scratch     scratch (writable)
/w/task-info    the task description                 /w/output      output (writable)
/w/history      the adapter's history                /w/root        the template's root
/w/method       the Evolver's directory              /w/validation, /w/environment/<name>  evolver_access
/w/agent-logs   run_agent's copies of the logs
```

A method can declare a view of its own instead. MWM shows its native names (`/w` as the adapter, `/evidence`,
`/environment`, `/skills`, `/patterns`, `/world-model`). RRSI gives each proposer and role its own directory, and
harness2 gives each session its own. The adapter leaves the sandbox as a copy made inside it and then sanitized:
links that point outside, special files and setuid bits are dropped.

## Running a command in a sandbox yourself

A launcher that hands another program a command prefix can run a command in a sandbox made from a JSON spec of
`Sandbox` fields:

```bash
python -m hermit.sandbox '{"readable": ["/data/corpus", "/home/me/jobs"], "writable": ["/home/me/out"],
  "network": "isolated", "env_allow": [], "chdir": "/home/me/jobs"}' -- "$(which python)" job.py
```

`env_allow` lists the variables that pass besides the few every sandbox needs (`PATH`, `HOME`, ...); left out,
every variable of the calling process passes.

The run's `sandbox.hide` (from `HA_SANDBOX_HIDE`) applies here too. The Lean swarm's agent jails and compiles use it
(`examples/lean_swarm/launch.py`).

## Warnings

:::{warning}
**Agents and learners can read their model keys.** A sandbox holds the keys of the models it calls, as Harbor's agents
do, and a Claude Code session on a Claude subscription its token. The run's own outputs are scrubbed, but what a sandbox
sends to its allowed hosts is not inspected, and neither is what a process writes outside its declared paths.
:::

:::{warning}
**What a sandbox can import depends on the machine.** Packages come from the environment hermit runs in, so two
machines with different packages give different sandboxes; each start's record lists what was bound. Install the
`sandbox` extra for a common base. An editable checkout is not shown unless `environment.packages` names it.
:::

:::{warning}
**Scoring code inside the agent's own package is visible.** `sandbox.hide` can cover a scoring module only if the
agent does not import it. When a benchmark's environment and scoring share one package, the agent sees the scoring:
ServeLearnBench (`servelearnbench`), AgentDyn (its judge predicates live beside its tasks), CL-Bench (its runner
grades each question beside the host it plays), and OfficeQA (SkillOpt's rollout imports its evaluator). Naming the
package in both `sandbox.hide` and `environment.packages` still keeps it from the learner and from the adapter's own
code, which run in other sandboxes; ServeLearnBench's examples do. It does not for an acting agent that runs
commands the learner wrote: a CLI agent runs the adapter's hooks and skills' scripts in its own sandbox.
:::

:::{warning}
**Some settings remove the boundary.** `sandbox.enabled: false` confines nothing and holds nothing back.
`sandbox.enforce: best_effort` runs unconfined when the selected native backend is missing and only records it. `network: public` is
the host's network. `environment.runner: host` runs the pipeline in the Trainer's process. None of these is for
reported results.
:::

:::{warning}
**Model web search.** Web search runs at the model
provider, outside any sandbox; only the CLI's `web_search` setting turns it off.
:::

:::{warning}
**Containers cover less of this page.** With `environment.image` only a Codex or Claude Code acting agent is supported,
and the container holds its image's own packages: `sandbox.hide` does not reach them. The `shared` and `separate` judge
modes need the native task sandbox. With an image, a Harbor task set or `runner: host`, the judge runs on the host.
:::

:::{warning}
**Linux temporary files.** Each bubblewrap sandbox gets an empty `/tmp`. Write what must outlive the call to the work
directory or a declared writable path. DeepSeek Harness's own sandbox (`workspace-write`, the default of
`agent.dsh.permission_mode`) lets its commands and file tools write only the workspace and `/tmp`, so not a declared
writable path elsewhere. Where it uses bubblewrap, each command gets an empty `/tmp` of its own, so it sees neither
what another command or a file tool left there nor a path declared under `/tmp` outside the workspace: to read such
a path, keep it elsewhere or mount it inside the workspace
(`agent.params.mounts: [{source: <the path>, at: <its path in the workspace>}]`).
:::
