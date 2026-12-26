"""The patch `python -m hermit.harbor.dataset prepare` runs on SWE-bench Pro V2's tasks (benchmark.yaml:
dataset.patch), on a download and again on a reuse. It puts the release's locked protocol (scaleapi/SWE-bench_Pro-os,
v2/README.md, "The locked protocol", point 2) into the tasks themselves, with Harbor's own separate verifier:

    The verifier never runs in the agent's sandbox. The locked agents capture the agent's `git diff` as `model.patch`;
    `patch_replay:PatchReplayAgent` applies it to a pristine image and runs the unchanged verifier. Report the
    re-graded number.

As published, each task's verifier runs in the container the agent worked in (`[verifier]` with no environment_mode:
shared), where the agent could have changed what the tests run on (a shimmed python3 or go, an edited
node_modules, a planted hook); the release's own tooling re-grades every trial afterwards with a second Harbor job.
Hermit's agents are its own, not the release's locked agents, so the patch does the same within the one trial:

- `task.toml`: `[verifier] environment_mode = "separate"` (the verifier in a fresh container of the task's image) and a
  `[[verifier.collect]]` command, run in the agent's container once the agent stopped, that writes the agent's change of
  the repository as `/logs/artifacts/model.patch`, the trial's one artifact (`artifacts`), which Harbor puts at the same
  path in the verifier's container. The change is the locked agents' capture (`git add -A`, the index's diff), staged in
  an index of its own (a copy of the agent's, which stays as the agent left it), taken against the commit the repository
  stood at before the agent's first move of HEAD (the first entry of HEAD's reflog; the images inspected ship it empty),
  so that work the agent committed is graded too, and with `--binary`, so that a binary file the agent changed applies;
  git's output is pinned (no color, no external diff or text conversion, the a/ and b/ prefixes) and the agent's
  fsmonitor is not run, whatever the repository's configuration says, and the base commit is written beside the patch
  (`model.base`); the files Hermit's deployment of the adapter puts
  at the repository's root (`DEPLOYED`: the adapter's folder, AGENTS.md or CLAUDE.md, the CLI's settings, skills and
  roles, the deployment's record, the hooks' audit) are left out, so that every arm is graded on the agent's change
  alone. Until the patch is whole and in place, `collect-failed` says the capture did not finish: a capture that fails
  (no repository, a reflog whose first entry names no commit, a git step) or never finishes (Harbor's timeout) leaves
  `collect-failed`, with its reason, and no patch;
- `tests/test.sh`: before its own first step in the repository, the patch applied as `patch_replay` applies it
  (`git apply`, then a three-way apply, then `patch --fuzz=3`); an empty patch (the agent changed nothing) applies
  nothing, which scores 0 as the empty patch does in the release gate. When the capture failed or never finished
  (`collect-failed`, or no patch at all), or its base is not this container's HEAD (a base taken wrongly would grade
  another change), it writes `collect_failed` in reward.json and stops, and the example's judge
  (utils/judge.py) records the trial as no score: a change that was never collected is not the agent's 0. The rest of
  the verifier is the release's, unchanged.

Every other file (the instruction, the image, the tests' lists, the reference solution) is the release's.
"""
from __future__ import annotations

from pathlib import Path
import re

PATCH = "/logs/artifacts/model.patch"
# What Hermit's deployment of an adapter writes at the root of the session's working directory, the repository
# (hermit.hosts.codex and claude_code: the adapter's folder, the context file, the CLI's own places, the deployment's
# record, the tools' audit; and the hook audit and state an adapter's hooks keep there, hook_runner.LOGS_DIR): the
# harness, not the agent's change, so never in the patch the tests are run on. Without this an arm with an adapter
# would be graded on a tree with these files and an arm with none without them, and the deployment's record would carry
# this machine's paths into the patch. No task's reference or test patch touches any of them.
DEPLOYED = ("hermit", "AGENTS.md", "CLAUDE.md", ".codex", ".claude", ".mcp.json", ".hermit-deploy.json",
            ".hermit-hooks", "tool-calls.jsonl")
EXCLUDE = " ".join(f"':(exclude){p}'" for p in DEPLOYED)
FAILED = "/logs/artifacts/collect-failed"     # in place of the patch while the change is not collected
BASE = "/logs/artifacts/model.base"           # the commit the patch is against
GIT = "git -c core.fsmonitor="                 # off: the agent's fsmonitor, a command git would run (empty: a path
                                              # unset before git 2.36, false after)
DIFF = "--binary --no-color --no-ext-diff --no-textconv --src-prefix=a/ --dst-prefix=b/"  # whatever git config says
# The agent's change, as the locked agents capture it (every file added, changed or removed, staged, diffed against a
# base), against the commit before the agent's first move of HEAD (the first entry of HEAD's reflog; none: HEAD). It is
# staged in an index of its own, a copy of the agent's (none: HEAD's tree), so the agent's index (and a lock a git
# command it ran left on it) neither breaks the capture nor is changed by it. FAILED is written first and removed only
# once the patch is whole and in place (written beside it, with its base commit, then moved): a step that fails (no
# repository, a reflog whose first entry names no commit, a git step) writes its reason there, and a capture Harbor
# stops at its timeout_sec leaves it as it was, never a patch cut short. A directory the agent left at either path is
# removed first. Harbor runs collect commands best-effort (its trial.py), so the verifier, not the exit status, carries
# the failure to the verdict (APPLY).
COLLECT = (
    'out=/logs/artifacts; mkdir -p "$out"; '
    'rm -rf "$out/model.patch" "$out/model.patch.partial" "$out/model.base" "$out/collect-failed"; '
    'echo "the capture did not finish" > "$out/collect-failed"; '
    'failed() { echo "$1" > "$out/collect-failed"; echo "collect failed: $1"; exit 1; }; '
    'git config --global --add safe.directory /app 2>/dev/null; '
    'git config --global --add safe.directory /testbed 2>/dev/null; '
    'repo=$(git -C /app rev-parse --show-toplevel 2>/dev/null || git -C /testbed rev-parse --show-toplevel 2>/dev/null) '
    '|| failed "no git repository at /app or /testbed"; '
    'cd "$repo" || failed "cannot enter $repo"; '
    'log=$(git rev-parse --git-path logs/HEAD) || failed "git rev-parse failed"; '
    'if [ -s "$log" ]; then base=$(head -n 1 "$log" | cut -d " " -f 1); '
    'case "$base" in *[!0]*) git cat-file -e "$base^{commit}" 2>/dev/null '
    '|| failed "the reflog\'s first commit $base is missing";; '
    '*) failed "the reflog\'s first entry names no commit, so the base is unknown";; esac; else base=HEAD; fi; '
    'idx=/tmp/hermit-collect-index.$$; rm -f "$idx" "$idx.lock"; '
    'cp "$(git rev-parse --git-path index)" "$idx" 2>/dev/null || GIT_INDEX_FILE="$idx" git read-tree HEAD '
    '|| failed "no index to stage the change in"; '
    f'GIT_INDEX_FILE="$idx" {GIT} add -A || failed "git add -A failed"; '
    f'GIT_INDEX_FILE="$idx" {GIT} diff --cached {DIFF} "$base" -- . {EXCLUDE} '
    '> "$out/model.patch.partial" '
    '|| { rm -f "$out/model.patch.partial"; failed "git diff failed"; }; '
    'git rev-parse "$base^{commit}" > "$out/model.base" || failed "the base commit could not be written"; '
    'mv -f "$out/model.patch.partial" "$out/model.patch" || failed "the patch could not be put in place"; '
    'rm -f "$out/collect-failed" "$idx" "$idx.lock"; wc -c < "$out/model.patch"')
COLLECT_BLOCK = ("\n# Hermit's patch (examples/swebench_pro_v2/utils/patches.py): the agent's change, graded in a fresh "
                 "container\n[[verifier.collect]]\ncommand = " + '"' + COLLECT.replace("\\", "\\\\").replace('"', '\\"')
                 + '"\ntimeout_sec = 300.0\n')
CD = 'cd /app 2>/dev/null || cd /testbed 2>/dev/null || { echo "ERROR: Neither /app nor /testbed exists"; exit 1; }\n'
APPLY = (
    "\n# Hermit's patch (examples/swebench_pro_v2/utils/patches.py): this container is a fresh one of the task's image\n"
    "# (the locked protocol's re-grade); the agent's change, collected from its own container, is applied here as\n"
    "# the release's patch_replay applies it. An empty patch applies nothing. A change that could not be collected\n"
    "# (collect-failed, no patch at all, or a patch against another commit than this image's HEAD) is not graded:\n"
    "# reward.json says so (collect_failed), and the example's judge counts no score.\n"
    "git config --global --add safe.directory \"$(pwd)\" 2>/dev/null || true\n"
    "why=\n"
    f"if [ -e {FAILED} ]; then why=\"collect-failed: $(cat {FAILED} 2>/dev/null)\"\n"
    f"elif [ ! -e {PATCH} ]; then why=\"no model.patch\"\n"
    f"elif [ \"$(cat {BASE} 2>/dev/null)\" != \"$(git rev-parse HEAD 2>/dev/null)\" ]; then\n"
    f"    why=\"the patch is against $(cat {BASE} 2>/dev/null || echo 'no recorded base'), not this image's HEAD\"\n"
    "fi\n"
    "if [ -n \"$why\" ]; then\n"
    "    echo \"the agent's change could not be collected: $why\"\n"
    "    mkdir -p /logs/verifier\n"
    "    printf '{\"reward\": 0, \"collect_failed\": 1}\\n' > /logs/verifier/reward.json\n"
    "    exit 1\n"
    "fi\n"
    f"if [ -s {PATCH} ]; then\n"
    f"    git apply --binary --verbose {PATCH} || git apply --binary --3way {PATCH} \\\n"
    f"        || patch --fuzz=3 -p1 -i {PATCH} || echo \"model.patch did not apply\"\n"
    "else\n"
    "    echo \"model.patch is empty: the agent changed nothing, the base state is graded\"\n"
    "fi\n")
MARK = "# Hermit's patch (examples/swebench_pro_v2/utils/patches.py)"
TOML_PUBLISHED = (("artifacts = []\n", f'artifacts = ["{PATCH}"]\n'),
                  ("[verifier]\n", '[verifier]\nenvironment_mode = "separate"\n'),
                  ("collect = []\n", ""))


def _toml(text: str) -> str | None:
    """The task.toml with the locked protocol; None when it already has it. A task.toml in neither form is refused."""
    if MARK in text and 'environment_mode = "separate"' in text and f'artifacts = ["{PATCH}"]' in text:
        return None
    out = text
    for published, patched in TOML_PUBLISHED:
        if len(re.findall(rf"^{re.escape(published)}", out, flags=re.M)) != 1:
            raise ValueError(f"not the task.toml this patch knows: {published.strip()!r} is not there once")
        out = re.sub(rf"^{re.escape(published)}", lambda _: patched, out, count=1, flags=re.M)
    if "environment_mode" in text or "[[verifier.collect]]" in text:
        raise ValueError("not the task.toml this patch knows: it already names a verifier environment or collection")
    return out.rstrip("\n") + "\n" + COLLECT_BLOCK


def _test_sh(text: str) -> str | None:
    """The verifier with the agent's change applied first; None when it already has it."""
    if MARK in text:
        return None
    if text.count(CD) != 1:
        raise ValueError("not the test.sh this patch knows: its step into the repository is not there once")
    return text.replace(CD, CD + APPLY, 1)


def locked_protocol(tasks: Path) -> str:
    """Every task graded in a fresh container of its image from the agent's collected change; what was done.
    Idempotent: a task already patched is left as it is. A task in neither form is refused, with no task changed, so
    that someone reads it first."""
    tasks = Path(tasks)
    dirs = sorted(p.parent for p in tasks.glob("*/task.toml"))
    if not dirs:
        raise ValueError(f"no */task.toml under {tasks}: not SWE-bench Pro V2's tasks")
    edits, done, already = [], 0, 0
    for task in dirs:
        changed = False
        for name, rewrite in (("task.toml", _toml), ("tests/test.sh", _test_sh)):
            path = task / name
            if not path.is_file():
                raise ValueError(f"{task.name} has no {name}: not a SWE-bench Pro V2 task")
            try:
                new = rewrite(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise ValueError(f"{path}: {exc}; read it before running the tasks") from None
            if new is not None:
                edits.append((path, new))
                changed = True
        done, already = done + changed, already + (not changed)
    for path, text in edits:
        path.write_text(text, encoding="utf-8")
    return f"locked protocol (separate verifier, collected model.patch): {done} patched, {already} already patched"
