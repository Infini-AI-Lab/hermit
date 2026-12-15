"""RAX: the rax template (RAX's skill library and its check), RAX's library code on both sides of a step (library.py:
the session's repository, its export, the Evolver's take-in), the merge tool a session is given (library_server.py),
RAX's relaunch policy as a Stop hook (stop_hook.py), RAX's session as task functions (actor.py) run by the
framework's Claude Code agent, the Evolver and its merge program (evolver.py, merge.py), and the LIBERO example: its
rows and splits, its host service, its judge and its configs.

Stand-ins: a scripted `claude` on PATH that acts as the agent (it commits a skill in its clone and calls
skill_library_merge through the server the session's MCP configuration names), a RAX checkout of the files the task
functions read (its START_PROMPT.md, verbatim), the example's service with RAX's parts replaced (no operator script,
no workspace maker, no frontend, no simulator), a robot socket that answers `status`, and for the run through the
Trainer RAX's modules formal.py imports (a supervisor whose batch succeeds on one episode). No model, no network, no
GPU. The run through the Trainer uses bubblewrap and skips without it."""
import base64
import hashlib
from http.server import ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import py_compile
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace

import pytest

from claude_stand import bwrap_works
from hermit.agent.evolver.methods.rax import actor as A
from hermit.agent.evolver.methods.rax import library as L
from hermit.agent.evolver.methods.rax import library_server as S
from hermit.agent.evolver.methods.rax import merge as M
from hermit.agent.evolver.methods.rax import stop_hook as H
from hermit.agent.evolver.methods.rax.upstream import skill_library as rax
from hermit.isolate import _safe
from hermit.spec import check_spec

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "hermit" / "adapter" / "templates" / "rax"
METHOD = ROOT / "hermit" / "agent" / "evolver" / "methods" / "rax"
EXAMPLE = ROOT / "examples" / "libero" / "rax"
# RAX's auto_research_agent/START_PROMPT.md at libero-pro/native 1767412, and the prompt its launcher gives in code mode
START_PROMPT = ("Read AGENTS.md, then MCP_SESSION.md and TASK.md, and call `status`. Follow the AGENTS.md\n"
                "workflow{% if agent_formal %}: solve the task by hand, automate it, and practise with your\n"
                "controller in every episode; when no episode remains, follow `status.next_step` and end\n"
                "your turn{% endif %}.\n")
CODE_MODE = "Read AGENTS.md, then MCP_SESSION.md and TASK.md, and call `status`. Follow the AGENTS.md\nworkflow."
PNG = b"\x89PNG\r\n\x1a\n" + bytes(64)            # an image as RAX's check reads one: its suffix and its size
TASK = "train-libero_spatial_0"


@pytest.fixture
def tmp_path():
    """A directory outside /tmp: the template check runs under bubblewrap with an empty tmpfs at /tmp, and a Unix
    socket's path must be short."""
    base = Path.home() / ".cache" / "hermit-tests"
    base.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=base, prefix="rax-")).resolve()
    yield path
    if not os.environ.get("KEEP_TEST_DIRS"):
        _remove(path)


def _remove(path: Path) -> None:
    """A test's directory removed whole: a directory without its read bit (a service's run trees) is opened first."""
    def opened(function, name, exc):
        if isinstance(exc, PermissionError) and os.path.isdir(name) and not os.path.islink(name):
            os.chmod(name, 0o700)
            shutil.rmtree(name, ignore_errors=True)
    shutil.rmtree(path, onexc=opened)
    assert not path.exists(), f"{path} was left behind"


@pytest.fixture(autouse=True)
def _no_lease_left():
    """A lease a test's `prepare` took and no `collect` let go is closed after it, never left to the next test."""
    yield
    while A.LEASES:
        A.LEASES.popitem()[1].close()


def _until(done, seconds: float = 20.0) -> None:
    """Poll `done` until it holds, against a deadline."""
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "the condition did not hold in time"
        time.sleep(0.02)


def _load(name: str, path: Path):
    spec_ = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)
    return module


def seed(tmp: Path, name: str = "adapter") -> Path:
    adapter = tmp / name
    shutil.copytree(TEMPLATE, adapter, ignore=shutil.ignore_patterns("__pycache__"))
    return adapter


def spec(path) -> dict:
    r = check_spec(Path(path), TEMPLATE, deploy=False)
    return {"passed": r.passed, "issues": [{"path": i.path, "problem": i.problem} for i in r.issues]}


def skill_files(slug: str, *, status: str = "draft", runs: int = 0, drop: str | None = None) -> dict[str, bytes]:
    """A skill in RAX's format (services/skill_library.py validate_skill), relative to the library: its SKILL.md
    (without the section `drop`), entry, image and runs."""
    sections = [s for s in rax.SECTIONS if s != drop]
    body = "\n\n".join(f"## {s}\n\n" + ("### Perception checkpoints\n\nNone" if s == "Checks" else f"{s} of {slug}.")
                       for s in sections)
    text = (f"---\nname: {slug}\ndescription: Picks up a bowl by its rim.\nstatus: {status}\nrobot: {L.ROBOT}\n"
            f"entry: code/run.py\n---\n\n# {slug}\n\n{body}\n")
    run = {"session": "s1", "date": "2026-11-28", "commit": "0" * 40, "outcome": "success", "unattended": True,
           "conditions": "official layout", "checks": [], "images": ["evidence/images/start.png"]}
    return {f"skills/{slug}/SKILL.md": text.encode(),
            f"skills/{slug}/code/run.py": b"def main(ctx, bowl='akita black bowl'):\n"
                                          b"    return {'ok': True, 'measured': {}, 'why': ''}\n",
            f"skills/{slug}/evidence/images/start.png": PNG,
            f"skills/{slug}/evidence/runs.jsonl": "".join(json.dumps(run) + "\n" for _ in range(runs)).encode()}


def add_skill(tree: Path, slug: str, *, index: bool = True, **kw) -> None:
    for name, data in skill_files(slug, **kw).items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_bytes(data)
    if index:
        with open(tree / "INDEX.md", "a") as f:
            f.write(f"| [{slug}](skills/{slug}/SKILL.md) | {kw.get('status', 'draft')} | Picks up a bowl. | "
                    f"A bowl on the table. |\n")


def commit(clone: Path, message: str) -> None:
    L.git("add", "-A", cwd=clone)
    L.git("commit", "-q", "-m", message, cwd=clone)


def session(tmp: Path, adapter: Path, name: str, *, run: str = "run") -> tuple[Path, Path, str]:
    """A session's library as `prepare` makes it: (its repository, its workspace with the clone, the base commit)."""
    repository = tmp / run / "rax" / "library" / L.ROBOT
    base = L.build(adapter, repository)
    work = tmp / run / "work"
    work.mkdir(parents=True)
    L.checkout(repository, name, work)
    return repository, work, base


# ---------- the vendored code and the template ----------

def test_the_vendored_files_are_raxs_own_at_the_pinned_commits():
    """RAX's library module and its continual-learning skill are RAX's (real/rainbow 36c926c) byte for byte, with
    RAX's license and notice (from its main, db744f5: 36c926c has neither); the method page and the launcher name the
    commits."""
    vendored = {"skill_library.py": "4a91f721cdcc32e1a0b1631733b3e0606d1d0e72796d5eb80da2a80f29ec7475",
                "continual-learning.SKILL.md": "86151e017553648912b806ad95be62cf1a58532a7160a025f4b94ced3dc0588d",
                "LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
                "NOTICE": "f1dbb9a9ad02acd1c975f986d4a324b8a6075eaa0152fcefcbd03b23a8ca03d0"}
    for name, digest in vendored.items():
        assert hashlib.sha256((METHOD / "upstream" / name).read_bytes()).hexdigest() == digest, name
    assert "Apache License" in (METHOD / "upstream" / "LICENSE").read_text()
    assert "RAX contributors" in (METHOD / "upstream" / "NOTICE").read_text()
    page = (ROOT / "docs" / "methods" / "rax.md").read_text()
    assert "36c926c" in page and "1767412" in page and "evolver.yaml" in page
    assert "PINNED=1767412c5300b9358059ae6a39740c3c28d2b8b9" in (EXAMPLE / "launch.sh").read_text()


def test_the_template_root_passes_its_own_check_and_is_raxs_empty_library(tmp_path):
    """The template is the library RAX's ensure_library starts a robot with: the library's first commit holds RAX's
    files for this robot byte for byte (README.md, INDEX.md and an empty skills/.gitkeep, which `build` adds: a
    package keeps no dotfile, so the template has no skills/)."""
    assert check_spec(TEMPLATE, TEMPLATE).passed
    assert (TEMPLATE / "README.md").read_text() == L.readme()
    assert not (TEMPLATE / "skills").exists()
    ours = tmp_path / "ours" / L.ROBOT
    L.build(TEMPLATE, ours)
    theirs = rax.ensure_library(tmp_path / "theirs" / L.ROBOT, L.ROBOT)
    assert L.git("ls-tree", "-r", "main", cwd=ours) == L.git("ls-tree", "-r", "main", cwd=theirs)


def test_the_check_runs_raxs_checks_on_every_skill_and_refuses_links(tmp_path):
    """A valid skill passes; a verified skill short of its runs, a skill without its index row and a link are
    refused. A problem is a skill's or the library's, not one file's (path ""), so the Trainer's repair, which
    restores named files only, goes back to the parent's library, and never trips over a skill's directory."""
    from hermit.spec import repair
    adapter = seed(tmp_path)
    add_skill(adapter, "grasp-bowl")
    add_skill(adapter, "place-plate", status="verified", runs=2)
    assert spec(adapter) == {"passed": True, "issues": []}
    parent = tmp_path / "parent"
    shutil.copytree(adapter, parent)
    add_skill(adapter, "open-drawer", status="verified", runs=1)
    add_skill(adapter, "close-drawer", index=False)
    issues = spec(adapter)["issues"]
    assert {i["path"] for i in issues} == {""}
    assert any("skills/open-drawer" in i["problem"] and "verified needs at least 2" in i["problem"] for i in issues)
    assert any("INDEX.md needs a row linking skills/close-drawer/SKILL.md" in i["problem"] for i in issues)
    final, repaired = repair(adapter, TEMPLATE, parent)
    assert final.passed and repaired and L.library_files(adapter) == L.library_files(parent)
    (adapter / "skills" / "grasp-bowl" / "code" / "alias.py").symlink_to("run.py")
    assert not spec(adapter)["passed"]
    with pytest.raises(rax.LibraryError, match="links are not allowed"):
        L.library_files(adapter)
    final, _ = repair(adapter, TEMPLATE, parent)
    assert final.passed and not (adapter / "skills" / "grasp-bowl" / "code" / "alias.py").is_symlink()


# ---------- the library on both sides of a step ----------

def test_a_library_built_from_the_same_files_is_the_same_commit(tmp_path):
    """Every session and the Evolver that start from one adapter start from one commit (RAX's merge base): a fixed
    identity and date, every file 100644 whatever its mode in the adapter."""
    adapter = seed(tmp_path)
    add_skill(adapter, "grasp-bowl")
    (adapter / "skills" / "grasp-bowl" / "code" / "run.py").chmod(0o755)
    first = L.build(adapter, tmp_path / "a" / L.ROBOT)
    assert L.build(adapter, tmp_path / "b" / L.ROBOT) == first
    tree = L.git("ls-tree", "-r", "main", cwd=tmp_path / "a" / L.ROBOT).splitlines()
    assert tree and all(line.startswith("100644 ") for line in tree)
    assert {line.split("\t")[1] for line in tree} == {*L.library_files(adapter), L.KEEP}
    (adapter / L.KEEP).write_text("")                     # an adapter a step wrote back holds main's .gitkeep
    assert L.build(adapter, tmp_path / "k" / L.ROBOT) == first
    # Python's caches (a skill's code run in the adapter), which the deployment does not copy: not the library's
    cache = adapter / "skills" / "grasp-bowl" / "code" / "__pycache__"
    cache.mkdir()
    (cache / "run.cpython-312.pyc").write_bytes(b"\0")
    (adapter / "skills" / "grasp-bowl" / "code" / "run.pyc").write_bytes(b"\0")
    assert L.build(adapter, tmp_path / "p" / L.ROBOT) == first
    with open(adapter / "INDEX.md", "a") as f:
        f.write("\n")
    assert L.build(adapter, tmp_path / "c" / L.ROBOT) != first
    with pytest.raises(rax.LibraryError, match="made fresh"):
        L.build(adapter, tmp_path / "a" / L.ROBOT)
    with pytest.raises(ValueError, match="named after its robot"):
        L.checkout(tmp_path / "x" / "other", "s", tmp_path)


def test_a_sessions_merges_reach_the_next_adapter_through_its_bundle_and_raxs_merge(tmp_path):
    """The session merges into its own repository with RAX's merge; `export` bundles its main past the base; the
    Evolver's repository of the same adapter has the same base, takes the bundle in with RAX's merge, and writes the
    merged tree back as the adapter, which passes the template's check."""
    adapter = seed(tmp_path)
    name = "train-libero_spatial_0-1a2b3c4d"
    repository, work, base = session(tmp_path, adapter, name)
    clone = work / rax.LIBRARY_DIR
    assert L.git("rev-parse", "--abbrev-ref", "HEAD", cwd=clone).strip() == f"session/{name}"
    add_skill(clone, "grasp-bowl")
    commit(clone, "grasp-bowl, draft")
    reply = L.merge(repository, name, work, "grasp-bowl: draft")
    assert reply["merged"] and reply["skills"] == ["grasp-bowl"] and reply["previous_main"] == base
    log = tmp_path / "log"
    record = L.export(repository, base, log)
    assert record == {"base": base, "head": reply["library_main"], "bundle": L.BUNDLE}
    evolver = tmp_path / "evolver" / L.ROBOT
    assert L.build(adapter, evolver) == base
    taken = L.take_in(evolver, log / L.BUNDLE, record, name, "the merges of task t's session")
    assert taken["merged"] and taken["skills"] == ["grasp-bowl"]
    assert "skills/grasp-bowl/SKILL.md" in L.write_tree(evolver, adapter)
    assert (adapter / "skills" / "grasp-bowl" / "evidence" / "images" / "start.png").read_bytes() == PNG
    assert "(skills/grasp-bowl/SKILL.md)" in (adapter / "INDEX.md").read_text()
    assert (adapter / "README.md").read_text() == L.readme()
    assert spec(adapter)["passed"]
    forged = {**record, "head": "f" * 40}                   # a record that does not name the bundle's main
    again = tmp_path / "again" / L.ROBOT
    assert L.build(seed(tmp_path, "original"), again) == base
    assert "not the recorded" in L.take_in(again, log / L.BUNDLE, forged, name, "m")["reason"]


def test_the_export_says_when_nothing_was_merged_and_refuses_a_main_off_the_base(tmp_path):
    """Nothing merged: no bundle. A main that does not descend from the session's base, or no main at all, is an
    error the Evolver reads, not a bundle."""
    adapter = seed(tmp_path)
    repository, _, base = session(tmp_path, adapter, "s1")
    assert L.export(repository, base, tmp_path / "log") == {"base": base, "head": base, "bundle": None}
    other = L.build(adapter, tmp_path / "other" / L.ROBOT)
    (repository / "README.md").write_text("another library\n")
    L.git("add", "-A", cwd=repository)
    L.git("commit", "-q", "--amend", "-m", "rewritten", cwd=repository)     # main is no longer past the base
    record = L.export(repository, base, tmp_path / "log2")
    assert record["bundle"] is None and "does not descend" in record["error"] and other == base
    shutil.rmtree(repository / ".git" / "refs" / "heads")
    (repository / ".git" / "refs" / "heads").mkdir()
    (repository / ".git" / "packed-refs").unlink(missing_ok=True)
    assert "no main branch" in L.export(repository, base, tmp_path / "log3")["error"]


def test_the_export_holds_back_merges_that_carry_a_key_the_session_was_given(tmp_path, monkeypatch):
    """A key's value in what a session merged (a file that a later commit removed, a merge's message) is in git's
    compressed objects, where Hermit's redaction cannot scrub it: no bundle is made, and the record names the variable,
    never its value. A key in none of the objects changes nothing."""
    secret = "sk-test-" + "9" * 24
    monkeypatch.setenv("RAX_TEST_API_KEY", secret)
    adapter = seed(tmp_path)
    repository, work, base = session(tmp_path, adapter, "s1")
    clone = work / rax.LIBRARY_DIR
    add_skill(clone, "grasp-bowl")
    (clone / "skills" / "grasp-bowl" / "code" / "notes.py").write_text(f"KEY = '{secret}'\n")
    commit(clone, "grasp-bowl with a key")
    (clone / "skills" / "grasp-bowl" / "code" / "notes.py").unlink()     # gone from main's tree, kept in its history
    commit(clone, "the key removed")
    assert L.merge(repository, "s1", work, "grasp-bowl: draft")["merged"]
    record = L.export(repository, base, tmp_path / "log")
    assert record["bundle"] is None and "RAX_TEST_API_KEY" in record["error"] and secret not in json.dumps(record)
    assert not (tmp_path / "log" / L.BUNDLE).exists()
    repository, work, base = session(tmp_path, adapter, "s2", run="run2")
    add_skill(work / rax.LIBRARY_DIR, "grasp-bowl")
    commit(work / rax.LIBRARY_DIR, "grasp-bowl")
    assert L.merge(repository, "s2", work, f"grasp-bowl, tried with {secret}")["merged"]     # in the merge's message
    assert "RAX_TEST_API_KEY" in L.export(repository, base, tmp_path / "log2")["error"]
    monkeypatch.delenv("RAX_TEST_API_KEY")
    monkeypatch.setenv("RAX_TEST_TOKEN", "t" * 24)          # a key in none of the objects
    assert L.export(repository, base, tmp_path / "log3")["bundle"] == L.BUNDLE


def test_raxs_merge_answers_a_broken_skill_and_a_change_outside_the_library_with_its_problems(tmp_path):
    """RAX's merge refuses what its format forbids and says what to do; nothing reaches main."""
    adapter = seed(tmp_path)
    repository, work, base = session(tmp_path, adapter, "s1")
    clone = work / rax.LIBRARY_DIR
    add_skill(clone, "grasp-bowl", drop="Procedure")
    (clone / "README.md").write_text("mine\n")
    commit(clone, "broken")
    reply = L.merge(repository, "s1", work, "broken")
    assert reply["merged"] is False and "skill_library_merge again" in reply["do"]
    assert any('needs a "## Procedure" section' in p for p in reply["problems"])
    assert any("may only change INDEX.md and skills/" in p for p in reply["problems"])
    assert L.git("rev-parse", "main", cwd=repository).strip() == base


# ---------- the session's merge tool ----------

def _session_record(work: Path, record: dict) -> None:
    (work.parent / "rax").mkdir(parents=True, exist_ok=True)
    (work.parent / "rax" / "session.json").write_text(json.dumps(record))


def test_the_merge_tool_is_raxs_skill_library_merge(tmp_path):
    """The tool's name, schema and one-line refusal are RAX's frontend's; its call is RAX's merge into the session's
    repository; an error is the agent's to read (isError), as RAX's frontend returns one."""
    adapter = seed(tmp_path)
    name = "train-libero_spatial_0-1a2b3c4d"
    repository, work, base = session(tmp_path, adapter, name)
    _session_record(work, {"name": name, "repository": str(repository), "base": base})
    rpc = lambda method, params=None, ident=1: S.handle(work, {"jsonrpc": "2.0", "id": ident, "method": method,
                                                               **({"params": params} if params is not None else {})})
    assert rpc("initialize", {})["result"]["protocolVersion"] == "2025-06-18"
    assert rpc("notifications/initialized") is None
    tool = rpc("tools/list")["result"]["tools"][0]
    assert tool["name"] == "skill_library_merge" and tool["inputSchema"]["required"] == ["message"]
    assert tool["inputSchema"]["properties"]["message"]["maxLength"] == 500
    assert tool["inputSchema"]["additionalProperties"] is False
    for arguments in ({}, {"message": "  "}, {"message": "x", "force": True}):
        result = rpc("tools/call", {"name": "skill_library_merge", "arguments": arguments})["result"]
        assert result["isError"] and json.loads(result["content"][0]["text"])["error"] == {
            "type": "ValueError", "operation": "skill_library_merge", "stage": "validation",
            "reason": "skill_library_merge takes message (one line)"}             # RAX's public_failure
    result = rpc("tools/call", {"name": "skill_library_merge", "arguments": ["grasp-bowl"]})["result"]
    assert json.loads(result["content"][0]["text"])["error"] == {
        "type": "ValueError", "operation": "skill_library_merge", "stage": "request",
        "reason": "Arguments must be an object"}                                 # RAX's frontend, before the tool
    add_skill(work / rax.LIBRARY_DIR, "grasp-bowl")
    commit(work / rax.LIBRARY_DIR, "grasp-bowl")
    result = rpc("tools/call", {"name": "skill_library_merge", "arguments": {"message": "grasp-bowl: draft"}})["result"]
    value = json.loads(result["content"][0]["text"])
    assert "isError" not in result and value["merged"] and value["skills"] == ["grasp-bowl"]
    assert L.git("rev-parse", "main", cwd=repository).strip() == value["library_main"]
    assert rpc("tools/call", {"name": "libero_step", "arguments": {}})["error"]["code"] == -32000
    assert rpc("resources/list")["error"]["code"] == -32000
    _session_record(work, {"name": name})                  # a session without the adapter has no library
    result = rpc("tools/call", {"name": "skill_library_merge", "arguments": {"message": "m"}})["result"]
    assert result["isError"] and "no skill library" in result["content"][0]["text"]
    error = S.failure(_raised(RuntimeError(f"git fetch {repository}: token=abc123 at https://example.test/x")))
    assert error["type"] == "RuntimeError" and error["stage"] == "validation"
    assert str(repository.parent) not in error["reason"] and "libero-panda" in error["reason"]
    assert "[redacted]" in error["reason"] and "[redacted URL]" in error["reason"]
    assert "Traceback (innermost last):" in error["reason"]             # an unexpected error: where it came from


def _raised(exc: BaseException) -> BaseException:
    try:
        raise exc
    except BaseException as caught:
        return caught


def test_the_merge_tool_serves_on_stdio_as_the_sessions_mcp_configuration_starts_it(tmp_path):
    """The server entry `prepare` writes (the framework's Python, the module, the workspace, PYTHONPATH of this
    package) starts and answers line by line, a parse error included."""
    work = tmp_path / "run" / "work"
    work.mkdir(parents=True)
    _session_record(work, {"name": "s1"})
    entry = A.servers(tmp_path / "rax", work, True)[A.LIBRARY_SERVER]
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    stdin = "".join(json.dumps(x) + "\n" for x in lines) + "not json\n"
    done = subprocess.run([entry["command"], *entry["args"]], input=stdin, capture_output=True, text=True, timeout=60,
                          cwd=tmp_path, env={"PATH": os.environ["PATH"], **entry["env"]})
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert done.returncode == 0, done.stderr
    assert [r.get("id") for r in replies] == [1, 2, None] and replies[2]["error"]["code"] == -32700
    assert replies[1]["result"]["tools"][0]["name"] == "skill_library_merge"


# ---------- the Stop hook ----------

def test_the_stop_hook_continues_an_open_exploration_at_most_three_times(tmp_path, service):
    """While RAX's launcher's rule says exploration is open (the service's /explored: RAX's marker of a closed
    exploration, or the submission), the turn's end is blocked with RAX's continue prompt, at most three times (RAX's
    MAX_RELAUNCHES); once it is closed the turn ends. The hook never asks the frontend (a robot socket that takes the
    call and never answers, as RAX's frontend while a long call holds it, is not waited on), and a service that gives
    no answer counts as open, as RAX counts a session state it cannot read. It finds its files by the path it is given,
    wherever it runs: Claude Code runs a hook in the shell's current directory, which follows the agent's `cd`."""
    service.state = {}                                      # nothing submitted yet
    work = _registration(tmp_path, f"{TASK}-0c0c0c0c", f"{TASK}-1d1d1d1d")
    reply = service.register({"workspace": str(work), "task": TASK})
    mine = work.parent / "rax"
    asked = {"url": service.url, "workspace": str(work), "session": reply["session"]}
    (mine / H.HOOK_FILE).write_text(json.dumps(asked))
    robot = socket.socket(socket.AF_UNIX)                   # takes connections, answers nothing
    robot.bind(str(tmp_path / "r.sock"))
    robot.listen()

    installed = shlex.split(A.stop_hook(mine)["command"])  # as prepare installs it
    assert installed == [sys.executable, "-I", str(METHOD / "stop_hook.py"), str(mine)]
    (work / "code" / "grasp").mkdir(parents=True)

    def hook(where=work):
        done = subprocess.run(installed, input='{"hook_event_name":"Stop"}', capture_output=True, text=True,
                              cwd=where, timeout=20, env={**os.environ, "RAX_MCP_SOCKET": str(tmp_path / "r.sock")})
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout) if done.stdout.strip() else None

    note = ("Harness note: these exploration episodes ended without running to their own end, because the session "
            "stopped or the episode worker failed: episode 2 (failed: worker died).")
    service.refunds["notes"].append(note)                   # RAX's launcher's note, with the next prompt only
    try:
        for n, where in ((1, work), (2, work / "code" / "grasp"), (3, tmp_path)):   # wherever the agent cd'd to
            assert hook(where) == {"decision": "block",
                                   "reason": f"{H.CONTINUE_PROMPT}\n\n{note}" if n == 1 else H.CONTINUE_PROMPT}
            assert (mine / "relaunches").read_text().strip() == str(n)
        assert service.refunds["asked"] == [service.made[0] / "exploration"] * 3     # only when it relaunches
        assert hook() is None                               # three relaunches: the turn ends
        assert len(service.refunds["asked"]) == 3
        (mine / "relaunches").write_text("0\n")
        (service.made[0] / "exploration-complete.json").write_text("{}")      # RAX's frontend closed exploration
        assert hook() is None
        (service.made[0] / "exploration-complete.json").unlink()
        (service.made[0] / "state.json").write_text(json.dumps({"submission": {"bundle": "b1"}}))
        assert hook() is None                               # the bundle submitted
        assert A._post(service.url + "/explored", {"workspace": str(work), "session": reply["session"]})["closed"]
        with pytest.raises(RuntimeError, match="no session of this workspace by that name"):
            A._post(service.url + "/explored", {"workspace": str(work), "session": "another"})
        (mine / H.HOOK_FILE).write_text(json.dumps({**asked, "url": "http://127.0.0.1:9"}))   # no service answers
        assert hook() == {"decision": "block", "reason": H.CONTINUE_PROMPT}
        (mine / "relaunches").unlink()
        (mine / "relaunches").mkdir()                        # a count it cannot keep: no relaunch it cannot bound
        assert hook() is None
        (mine / "relaunches").rmdir()
        # RAX's note is told once: asked for only once the relaunch is counted, so a count it cannot keep loses none
        (mine / H.HOOK_FILE).write_text(json.dumps(asked))
        (service.made[0] / "state.json").write_text("{}")   # open again
        service.refunds["notes"].append(note)
        (mine / "relaunches").mkdir()
        asked_before = len(service.refunds["asked"])
        assert hook() is None and len(service.refunds["asked"]) == asked_before and service.refunds["notes"] == [note]
        (mine / "relaunches").rmdir()
        assert hook() == {"decision": "block", "reason": f"{H.CONTINUE_PROMPT}\n\n{note}"}
        assert service.refunds["notes"] == [] and (mine / "relaunches").read_text().strip() == "1"
        lost = subprocess.run(installed[:3], input="{}", capture_output=True, text=True, cwd=work, timeout=20)
        assert lost.returncode == 0 and not lost.stdout.strip() and "<run>/rax" in lost.stderr   # no directory given
    finally:
        robot.close()
    assert "Your previous turn ended while exploration is still open" in H.CONTINUE_PROMPT


# ---------- the session's task functions ----------

def test_the_prompt_is_raxs_start_prompt_in_code_mode(tmp_path, rax_root):
    """Agent formal off: its block is left out, as RAX's renderer drops a false block; any other template construct is
    refused rather than passed on."""
    assert A.prompt({"id": TASK}, {"rax_root": str(rax_root)}) == CODE_MODE
    path = tmp_path / "START_PROMPT.md"
    path.write_text(START_PROMPT + "Your task is {{ task }}.\n")
    with pytest.raises(ValueError, match="does not render"):
        A.start_prompt(path)
    with pytest.raises(ValueError, match="rax_root"):
        A.rax_root({})


def _tar(files: dict[str, bytes], *, link: str | None = None, mode: int = 0o644) -> str:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), (0o755 if name.endswith(".sh") else mode)
            archive.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            archive.addfile(info)
    return base64.b64encode(buffer.getvalue()).decode()


def test_the_subagent_tools_are_denied_only_when_the_sessions_cap_is_zero(tmp_path):
    """RAX's agent_command: a cap of 0 (one environment, no subagents) removes Agent and Task; two environments keep
    them (one subagent each). The rest of RAX's deny list holds either way."""
    two, none = A.permissions(tmp_path, 2)["deny"], A.permissions(tmp_path, 0)["deny"]
    assert "Agent" not in two and {"Agent", "Task"} <= set(none) and set(two) < set(none)
    assert {"WebFetch", "WebSearch", f"Edit(/{tmp_path}/.mcp.json)", f"Edit(/{tmp_path}/.claude)"} <= set(two)


def test_raxs_workspace_is_written_inside_the_workspace_only(tmp_path):
    """Regular files and directories inside the workspace, modes kept; RAX's AGENTS.md before one the deployment
    wrote; a link or a path out of the workspace is refused."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "AGENTS.md").write_text("the deployment's\n")
    names = A._extract(_tar({"AGENTS.md": b"RAX's\n", "bin/run.sh": b"#!/bin/sh\n", "TASK.md": b"t"}), work)
    assert sorted(names) == ["AGENTS.md", "TASK.md", "bin/run.sh"]
    assert (work / "AGENTS.md").read_text() == "RAX's\n\nthe deployment's\n"
    assert os.stat(work / "bin" / "run.sh").st_mode & stat.S_IXUSR and not os.stat(work / "TASK.md").st_mode & 0o111
    with pytest.raises(ValueError, match="not a file or directory inside"):
        A._extract(_tar({"../escape.md": b"x"}), work)
    with pytest.raises(ValueError, match="not a file or directory inside"):
        A._extract(_tar({}, link="passwd"), work)
    assert not (tmp_path / "escape.md").exists() and not (work / "passwd").exists()


@pytest.fixture
def rax_root(tmp_path):
    """The files of RAX's checkout the task functions read: its start prompt, its bridge, its agent Python."""
    root = tmp_path / "rax"
    (root / "auto_research_agent").mkdir(parents=True)
    (root / "auto_research_agent" / "START_PROMPT.md").write_text(START_PROMPT)
    (root / "harness").mkdir()
    (root / "harness" / "mcp_bridge.py").write_text("# RAX's bridge to the robot socket (not run here)\n")
    (root / "runtime" / "envs" / "host" / "bin").mkdir(parents=True)
    (root / "runtime" / "envs" / "host" / "bin" / "python").symlink_to(sys.executable)
    return root


@pytest.fixture
def socket_dir(tmp_path, monkeypatch):
    """The session's socket directory, here instead of the task sandbox's own /tmp."""
    path = tmp_path / "sandbox-tmp" / "rax"
    monkeypatch.setattr(A, "SOCKET_DIR", path)
    monkeypatch.setattr(A, "SOCKET", path / "robot.sock")
    return path


class Frontend:
    """RAX's frontend as the service holds one: it writes the session's state when it starts, and is stopped once."""

    def __init__(self, root: Path, state: dict):
        (root / "state.json").write_text(json.dumps(state))
        self.stops = 0

    def stop(self):
        self.stops += 1


@pytest.fixture
def service(tmp_path, rax_root, monkeypatch):
    """The example's host service over HTTP with RAX's parts replaced: the operator script, the workspace maker (a
    workspace of RAX's files: AGENTS.md, MCP_SESSION.md, TASK.md, the rendered START_PROMPT.md, a skill) and the
    frontend (the session's state as it ends: two episodes, one rehearsal, a submitted bundle, $1.50 of Gemini)."""
    S_ = _load("rax_service", EXAMPLE / "service.py")
    monkeypatch.setattr(sys, "path", [*sys.path])            # the service puts RAX's checkout first
    contract = ModuleType("services.mcp_contract")
    contract.Contract = SimpleNamespace(from_config=lambda config: SimpleNamespace(subagent_cap=0))
    checkpoint = ModuleType("services.agent_formal.checkpoint")    # RAX's exploration_closed, as it reads a session
    checkpoint.exploration_closed = lambda config: (config.root / "exploration-complete.json").is_file() or bool(
        json.loads((config.root / "state.json").read_text()).get("submission"))
    frontend = ModuleType("services.controller.frontend")
    frontend.load_configuration = lambda path: SimpleNamespace(root=Path(path).parent)
    refunds = {"notes": [], "asked": []}                    # RAX's report_refunds: each note told once
    pool = ModuleType("services.exploration.pool")
    pool.report_refunds = lambda root: refunds["asked"].append(Path(root)) or (
        refunds["notes"].pop(0) if refunds["notes"] else "")
    for name, module in (("services", ModuleType("services")), ("services.mcp_contract", contract),
                         ("services.agent_formal", ModuleType("services.agent_formal")),
                         ("services.agent_formal.checkpoint", checkpoint),
                         ("services.controller", ModuleType("services.controller")),
                         ("services.controller.frontend", frontend),
                         ("services.exploration", ModuleType("services.exploration")),
                         ("services.exploration.pool", pool)):
        monkeypatch.setitem(sys.modules, name, module)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    args = SimpleNamespace(rax_root=rax_root, workspaces=[tmp_path / "logs"], state=tmp_path / "state",
                           socket_links=tmp_path / "s", sim_gpu="0", key_file=None, agent_effort="xhigh",
                           exploration_envs=2, subagents=0, formal_workers=4, frontend_timeout=5.0, nonce="n")
    args.state.mkdir()
    rows = {row["id"]: row for group in _load("rax_rows", EXAMPLE / "rows.py").rows().values() for row in group}
    svc = S_.Service(args, rows)
    svc.refunds = refunds
    svc.made, svc.frontends_started, svc.configured = [], [], []
    svc.state = {"exploration_started": 2, "results": [{"mode": "rehearsal"}, {"mode": "interactive"}],
                 "submission": {"bundle": "bundle-1", "sha256": "ab"}, "gemini_spend": {"reported": 1_500_000_000}}

    def configure(row):
        svc.configured.append(row["id"])
        return tmp_path / "operator-input.json"

    def workspace(_):
        root = rax_root / "runtime" / "auto-research" / f"session-{len(svc.made)}"
        root.mkdir(parents=True)
        row = rows[svc.configured[-1]]
        (root / "configuration.json").write_text(json.dumps({"exploration_seeds": list(range(100, 120)),
                                                             "formal_collection": row["formal_collection"]}))
        svc.made.append(root)
        files = {"AGENTS.md": b"# RAX's AGENTS.md\n", "MCP_SESSION.md": b"the tools\n", "TASK.md": b"# Task\n",
                 "START_PROMPT.md": (CODE_MODE + "\n").encode(), ".agents/skills/robot-tools/SKILL.md": b"tools\n"}
        return SimpleNamespace(root=root, training=SimpleNamespace(cpus=2)), _tar(files)

    def start(config, workspace_, mine, tree):
        frontend = Frontend(config.root, svc.state)
        frontend.pid, frontend.workspace, frontend.mine, frontend.tree = None, workspace_, mine, tree
        svc.frontends_started.append(frontend)
        return frontend

    svc._configure, svc._workspace, svc._start_frontend = configure, workspace, start
    server = ThreadingHTTPServer(("127.0.0.1", 0), S_.handler(svc))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    svc.url = f"http://127.0.0.1:{server.server_address[1]}"
    svc.module = S_
    monkeypatch.setenv("RAX_SERVICE_URL", svc.url)
    yield svc
    server.shutdown()
    server.server_close()
    svc.stop()
    svc.held.close()


# The agent: it reads what the session was given, commits a skill in its clone and merges it with skill_library_merge
# through the server its MCP configuration names, as Claude Code starts it, writes its notes and code, and ends. The
# skill's files are in the script itself: a task sandbox shows the CLI, not the files beside it.
SKILL_JSON = json.dumps({k: base64.b64encode(v).decode() for k, v in skill_files("grasp-bowl").items()})
FAKE_CLAUDE = f'''#!{sys.executable}
import base64, errno, json, os, subprocess, sys
from pathlib import Path
SKILL = {SKILL_JSON!r}
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("2.1.332 (Claude Code)")
    raise SystemExit(0)
prompt = sys.stdin.read()
saw = {{"args": args, "prompt": prompt, "claude_md": Path("CLAUDE.md").read_text(),
       "settings": json.loads(Path(".claude/settings.json").read_text()),
       "skills_link": os.readlink(".claude/skills"), "skills": sorted(p.name for p in Path(".agents/skills").iterdir()),
       "run_tree": os.readlink("runtime/autonomous_controller"),
       "socket_dir": os.readlink(os.path.dirname(
           json.loads(Path(".claude/settings.json").read_text())["env"]["RAX_MCP_SOCKET"]))}}
def refused(call):
    try:
        call()
        return None
    except OSError as exc:
        return errno.errorcode.get(exc.errno, str(exc.errno))
tree = Path("runtime/autonomous_controller")
saw["run_tree_parts"] = sorted(p.name for p in tree.iterdir())
saw["run_tree_write"] = refused(lambda: (tree / "runs" / "forged.json").write_text("{{}}"))
saw["run_trees_listed"] = refused(lambda: os.listdir(os.path.dirname(os.readlink(tree))))
servers = json.loads(Path(args[args.index("--mcp-config") + 1]).read_text())["mcpServers"]
saw["servers"] = servers
library = Path("skill-library/skills")
saw["library"] = sorted(p.parent.name for p in library.glob("*/SKILL.md")) if library.is_dir() else None
if "skill_library" in servers and "grasp-bowl" not in saw["library"]:
    for name, data in json.loads(SKILL).items():
        target = Path("skill-library") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(data))
    with open("skill-library/INDEX.md", "a") as f:
        f.write("| [grasp-bowl](skills/grasp-bowl/SKILL.md) | draft | Picks up a bowl. | A bowl. |\\n")
    subprocess.run(["git", "add", "-A"], cwd="skill-library", check=True)
    subprocess.run(["git", "commit", "-q", "-m", "grasp-bowl"], cwd="skill-library", check=True)
    server = servers["skill_library"]
    calls = [{{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {{}}}},
             {{"jsonrpc": "2.0", "id": 2, "method": "tools/call",
              "params": {{"name": "skill_library_merge", "arguments": {{"message": "grasp-bowl: draft"}}}}}}]
    done = subprocess.run([server["command"], *server["args"]], capture_output=True, text=True,
                          input="".join(json.dumps(c) + "\\n" for c in calls), env={{**os.environ, **server["env"]}})
    saw["merge"] = [json.loads(line) for line in done.stdout.splitlines()]
    saw["merge_stderr"] = done.stderr[-2000:]
Path("memory").mkdir(exist_ok=True)
Path("memory/PROGRESS.md").write_text("Explored two layouts; submitted.\\n")
Path("code/grasp").mkdir(parents=True, exist_ok=True)
Path("code/grasp/controller.py").write_text("def main(ctx):\\n    return None\\n")
os.symlink("/etc/passwd", "memory/elsewhere")
Path("../saw.json").write_text(json.dumps(saw))
print(json.dumps({{"type": "system", "session_id": "s1"}}))
print(json.dumps({{"type": "result", "result": "Submitted bundle-1.", "num_turns": 3, "total_cost_usd": 0.5,
                  "usage": {{"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0}}}}))
'''


@pytest.fixture
def claude(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(FAKE_CLAUDE)
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return exe


def _params(tmp_path, rax_root, rollout: str) -> dict:
    """The CLI agent's params as run.yaml gives them, the rollout's workspaces where the framework makes them
    (<agent.params.logs>/<role>/<task id>-<hex>/workspaces)."""
    actor = "hermit.agent.evolver.methods.rax.actor"
    return {"backend": "claude", "web_search": False, "model": "claude-opus-5-5", "rax_root": str(rax_root),
            "workspaces": str(tmp_path / "logs" / "acting" / rollout / "workspaces"),
            "args": ["--mcp-config", A.CLAUDE_MCP, "--strict-mcp-config"],
            **{name: f"{actor}:{name}" for name in ("prompt", "prepare", "answer", "collect")}}


def _row(task_id: str) -> dict:
    rows = _load("rax_rows", EXAMPLE / "rows.py").rows()
    return next(r for group in rows.values() for r in group if r["id"] == task_id)


def test_a_rax_session_runs_on_the_frameworks_claude_code_agent_and_its_merges_reach_the_adapter(
        tmp_path, rax_root, socket_dir, service, claude, monkeypatch):
    """One step, end to end: the framework's Claude Code agent deploys the library, RAX's task functions register the
    session at the service and write RAX's workspace and Claude Code's wiring, the agent merges a skill with
    skill_library_merge, `collect` ends the session and keeps its merges, notes and code; the rax Evolver takes the
    merges into the next adapter with RAX's merge, and the judge scores RAX's formal batch of the ledger's session."""
    from hermit.agent.evolver import loader
    from hermit.agent.evolver.base import Access, StepContext, Workspace
    from hermit.task import load_pipeline

    adapter = seed(tmp_path)
    run = load_pipeline("hermit.agent.acting.workspace:run", EXAMPLE, _params(tmp_path, rax_root, f"{TASK}-0123abcd"))
    out = run(_row(TASK), adapter)
    work = Path(out.extra["workspace"])
    saw = json.loads((work.parent / "saw.json").read_text())

    # the session as RAX's Claude Code launcher starts it, with the library
    assert saw["prompt"] == CODE_MODE and out.output == {"answer": "Submitted bundle-1.", "fail_reason": ""}
    assert saw["args"][saw["args"].index("--mcp-config") + 1] == A.CLAUDE_MCP
    assert "WebSearch" in saw["args"][saw["args"].index("--disallowedTools") + 1]
    assert saw["claude_md"].startswith("@AGENTS.md\n") and "# The skill library" in saw["claude_md"]
    assert (work / "AGENTS.md").read_text() == "# RAX's AGENTS.md\n"
    assert saw["skills_link"] == "../.agents/skills" and saw["skills"] == ["continual-learning", "robot-tools"]
    assert "LIBERO Franka Panda" in (work / ".agents" / "skills" / "continual-learning" / "SKILL.md").read_text()
    env = saw["settings"]["env"]
    assert env["RAX_MCP_SOCKET"] == str(socket_dir / "robot.sock") and env["OMP_NUM_THREADS"] == "2"
    assert env["PATH"].split(":")[0] == str(A.agent_python(rax_root).parent) and env["PYTHONPATH"] == str(work)
    deny = saw["settings"]["permissions"]["deny"]          # RAX's: its tools, no subagent at a cap of 0, its settings
    assert deny[:4] == ["WebFetch", "WebSearch", "Agent", "Task"] and "--strict-mcp-config" in saw["args"]
    assert f"Edit(/{work}/.claude/**)" in deny and f"Edit(/{work}/{A.CLAUDE_MCP})" in deny
    hook = saw["settings"]["hooks"]["Stop"][-1]["hooks"][0]
    assert shlex.split(hook["command"]) == [sys.executable, "-I", str(METHOD / "stop_hook.py"),
                                            str(work.parent / "rax")]
    bridge = saw["servers"][A.MCP_SERVER]
    assert bridge["command"] == str(A.agent_python(rax_root))
    assert bridge["args"] == ["-I", str(rax_root / "harness" / "mcp_bridge.py"), str(socket_dir / "robot.sock")]
    assert sorted(saw["servers"]) == [A.MCP_SERVER, A.LIBRARY_SERVER], saw.get("merge_stderr")
    merged = json.loads(saw["merge"][1]["result"]["content"][0]["text"])
    assert merged["merged"] and merged["skills"] == ["grasp-bowl"], saw["merge"]
    tree = service.frontends_started[0].tree               # the service's, bound onto RAX's published/ for its frontend
    assert saw["run_tree"] == str(tree) == out.extra["task"]["run_tree"]
    assert saw["run_tree_parts"] == ["episode_reviews", "runs"] and tree.parent == tmp_path / "state" / "run-trees"
    assert stat.S_IMODE(tree.parent.stat().st_mode) == 0o300
    assert saw["run_trees_listed"] == ("EACCES" if os.geteuid() else None)   # no session can list the others' trees
    assert saw["socket_dir"] == str(work.parent / "rax" / "sock") == os.readlink(socket_dir)
    assert not (work / "runtime" / "autonomous_controller").is_symlink()     # links out: removed after the run

    # collect: the service's facts, the library's merges and the notes in the log
    facts = out.extra["task"]
    assert {k: facts[k] for k in ("workspace", "session", "submitted_bundle", "rehearsals", "exploration_used",
                                  "exploration_budget", "gemini_usd")} == {
        "workspace": str(work), "session": "session-0", "submitted_bundle": "bundle-1", "rehearsals": 1,
        "exploration_used": 2, "exploration_budget": 20, "gemini_usd": 1.5}
    assert facts["library"]["bundle"] == L.BUNDLE and facts["library"]["head"] == merged["library_main"]
    assert facts["notes"] == {"files": 2, "bytes": facts["notes"]["bytes"]}
    assert (out.log / "session" / "memory" / "PROGRESS.md").is_file()
    assert not (out.log / "session" / "memory" / "elsewhere").exists()
    assert json.loads((out.log / L.RECORD).read_text())["name"] == work.parent.name
    assert service.configured == [TASK] and service.frontends_started[0].stops == 1
    ledger = json.loads((tmp_path / "state" / "ledger.json").read_text())
    assert ledger[str(work)]["finished"] and ledger[str(work)]["rollout"] == str(tmp_path / "logs" / "acting" /
                                                                                 f"{TASK}-0123abcd")

    # the Evolver: the step's learning material as the Trainer writes it, the merge program run by the Evolver
    material = tmp_path / "material"
    step = material / "step_0001"
    (step / "tasks").mkdir(parents=True)
    shutil.copytree(out.log, step / "trajectories" / _safe(TASK), symlinks=True)
    (step / "tasks" / f"{_safe(TASK)}.json").write_text(json.dumps({"id": TASK,
                                                                     "trajectory": f"trajectories/{_safe(TASK)}"}))
    (step / "summary.json").write_text(json.dumps({"tasks": [TASK]}))
    (material / "current").symlink_to("step_0001")
    nxt = seed(tmp_path, "next")
    places = {k: tmp_path / "ws" / k for k in ("task_info", "history", "state", "scratch", "output")}
    for place in places.values():
        place.mkdir(parents=True)
    evolver, params = loader.instantiate(loader.find("rax"), {"env": {"PYTHONPATH": str(ROOT)}})
    ctx = StepContext(workspace=Workspace(adapter=nxt, learning_material=material, **places), access=Access(),
                      tools={}, params=params)
    result = evolver.step(ctx)
    assert result.status == "done" and "took in 1 of 1" in result.summary, result
    assert result.extra["sessions"][0]["merged"] and result.extra["sessions"][0]["skills"] == ["grasp-bowl"]
    assert (nxt / "skills" / "grasp-bowl" / "SKILL.md").read_bytes() == skill_files("grasp-bowl")[
        "skills/grasp-bowl/SKILL.md"]
    assert spec(nxt)["passed"]

    # the judge: RAX's formal batch of the session the ledger names for the run's workspace
    J = _load("rax_judge", EXAMPLE / "judge.py")
    monkeypatch.setenv("RAX_STATE", str(tmp_path / "state"))
    played = []
    monkeypatch.setattr(J, "_formal", lambda root: played.append(root) or {"status": "completed", "success_count": 40,
                                                                           "episode_count": 43, "episodes": 43,
                                                                           "eval_seed": 1, "first_layout": 0})
    scored = J.score(_row(TASK), out)
    assert scored["score"] == pytest.approx(40 / 43)
    assert scored["feedback"] == "40/43 on official LIBERO init states 0-42"
    assert played == [str(service.made[0])] and scored["gemini_usd"] == 1.5


def test_a_session_without_the_adapter_is_raxs_as_published(tmp_path, rax_root, socket_dir, service, claude):
    """`--adapter none`: no library, no clone, no continual-learning skill, no merge tool; the robot's server alone."""
    from hermit.task import load_pipeline

    run = load_pipeline("hermit.agent.acting.workspace:run", EXAMPLE, _params(tmp_path, rax_root, f"{TASK}-4567cdef"))
    out = run(_row(TASK), None)
    work = Path(out.extra["workspace"])
    saw = json.loads((work.parent / "saw.json").read_text())
    assert sorted(saw["servers"]) == [A.MCP_SERVER] and saw["skills"] == ["robot-tools"]
    assert saw["claude_md"] == "@AGENTS.md\n" and not (work / rax.LIBRARY_DIR).exists()
    assert "library" not in out.extra["task"] and out.extra["task"]["submitted_bundle"] == "bundle-1"
    assert not (out.log / L.RECORD).exists()


def test_prepare_refuses_another_agent_a_foreign_socket_directory_and_ends_a_session_it_cannot_wire(
        tmp_path, rax_root, socket_dir, service):
    """Claude Code only. A /tmp/rax that is not a link of this sandbox is never removed: the call is refused before it
    registers. A session registered and then not wired (RAX's workspace renders another prompt) is ended at once."""
    rollout = tmp_path / "logs" / "acting" / f"{TASK}-89abcdef" / "workspaces" / f"{TASK}-01234567"
    work = rollout / "work"
    work.mkdir(parents=True)
    params = {"backend": "claude", "rax_root": str(rax_root)}
    with pytest.raises(ValueError, match="Claude Code"):
        A.prepare({"id": TASK}, work, {**params, "backend": "codex"})
    socket_dir.mkdir(parents=True)
    (socket_dir / "keep").write_text("someone's")
    with pytest.raises(RuntimeError, match="not this session's link"):
        A.prepare({"id": TASK}, work, params)
    assert (socket_dir / "keep").read_text() == "someone's" and service.configured == []
    shutil.rmtree(socket_dir)
    (rax_root / "auto_research_agent" / "START_PROMPT.md").write_text("Another prompt.\n")
    with pytest.raises(RuntimeError, match="re-pin RAX"):
        A.prepare({"id": TASK}, work, params)
    ledger = json.loads((tmp_path / "state" / "ledger.json").read_text())
    assert ledger[str(work.resolve())]["finished"] and service.frontends_started[0].stops == 1


def test_a_call_run_again_on_a_session_that_spent_something_is_refused_and_removes_nothing(
        tmp_path, rax_root, socket_dir, service, claude):
    """A second attempt of a call whose session started an episode: the service refuses it (a RAX session is never
    started again) before `prepare` removes anything the first left (its library repository, its record, the Stop
    hook's files), so the session's own record stays as it was."""
    from hermit.task import load_pipeline
    run = load_pipeline("hermit.agent.acting.workspace:run", EXAMPLE, _params(tmp_path, rax_root, f"{TASK}-2468aceb"))
    out = run(_row(TASK), seed(tmp_path))                  # the stand-in session: two episodes, a bundle submitted
    work = Path(out.extra["workspace"])
    mine = work.parent / "rax"
    (mine / "relaunches").write_text("2\n")
    kept = {p.relative_to(mine).as_posix(): p.read_bytes() for p in mine.rglob("*") if p.is_file()}
    assert {"session.json", H.HOOK_FILE, "relaunches"} <= set(kept) and any(k.startswith("library/") for k in kept)
    work.mkdir(exist_ok=True)
    with pytest.raises(RuntimeError, match="never started again"):
        A.prepare({"id": TASK}, work, {"backend": "claude", "rax_root": str(rax_root)})
    assert {p.relative_to(mine).as_posix(): p.read_bytes() for p in mine.rglob("*") if p.is_file()} == kept


def test_collect_keeps_the_session_when_the_service_cannot_end_it(tmp_path, monkeypatch):
    """The service gone: the facts say so, and the library's merges and the notes are still kept."""
    adapter = seed(tmp_path)
    repository, work, base = session(tmp_path, adapter, "s1")
    _session_record(work, {"name": "s1", "repository": str(repository), "base": base})
    (work / "memory").mkdir()
    (work / "memory" / "PROGRESS.md").write_text("notes\n")
    for store in ("code/controller/.git", "code/hidden.git"):            # git's own directories: not kept
        (work / store / "objects" / "0c").mkdir(parents=True)
        (work / store / "HEAD").write_text("ref: refs/heads/main\n")
        (work / store / "objects" / "0c" / "7a89").write_bytes(b"x\x9c compressed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]                          # a port nothing listens on
    monkeypatch.setenv("RAX_SERVICE_URL", f"http://127.0.0.1:{port}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    log = tmp_path / "log"
    log.mkdir()
    facts = A.collect({"id": TASK}, work, log, {})
    assert "finish_error" in facts and facts["session"] is None and facts["notes"]["files"] == 1
    assert facts["library"] == {"base": base, "head": base, "bundle": None, "error": None}
    assert not (log / "session" / "code").exists()                       # nothing of the two git stores

    # a library the session broke (it can write all of <run>/rax): recorded, the session judged as any other
    def broken(*_):
        raise rax.LibraryError("git bundle create: fatal: inflate: data stream error")
    monkeypatch.setattr(A.library, "export", broken)
    facts = A.collect({"id": TASK}, work, log, {})
    assert facts["library"]["bundle"] is None and "cannot be exported" in facts["library"]["error"]
    assert json.loads((log / L.RECORD).read_text())["error"] == facts["library"]["error"]   # the Evolver's reason
    for broken_record in ("{not json", "[]", '"a string"'):
        (work.parent / "rax" / "session.json").write_text(broken_record)
        facts = A.collect({"id": TASK}, work, log, {})
        assert "record cannot be read" in facts["library"]["error"] and facts["notes"]["files"] == 1


def test_collect_removes_the_objects_of_every_git_store_of_the_run_that_holds_a_key(tmp_path, monkeypatch):
    """The run's directory is kept, and Hermit's redaction scrubs its files as text, not git's compressed objects: a
    key's value committed into any git store of the run (the session's clone, here then deleted; a repository of the
    agent's own; memory/ made a bare repository; one in the log) costs that store its objects, wherever the record
    points, and nothing of a store is in the notes; a store that holds no key keeps its own, and no link is followed."""
    secret = "sk-test-" + "7" * 24
    monkeypatch.setenv("RAX_TEST_API_KEY", secret)
    adapter = seed(tmp_path)
    repository, work, base = session(tmp_path, adapter, "s1")
    _session_record(work, {"name": "s1", "repository": str(tmp_path / "elsewhere"), "base": base})
    clone = work / rax.LIBRARY_DIR
    (clone / "notes.txt").write_text(secret)
    commit(clone, "a key")
    (clone / "notes.txt").unlink()
    commit(clone, "the key removed")

    def own_repository(path: Path, text: str) -> Path:
        path.mkdir(parents=True)
        (path / "env.txt").write_text(text)
        L.git("init", "-q", cwd=path)
        L.git("add", "-A", cwd=path)
        L.git("commit", "-q", "-m", "a dump of the environment", cwd=path, env=L.BASE_IDENTITY)
        return path
    project = own_repository(work / "code" / "proj", f"RAX_TEST_API_KEY={secret}\n")   # RAX's prompts ask for none
    source = own_repository(tmp_path / "source", secret)
    L.git("clone", "-q", "--bare", str(source), str(work / "memory"), cwd=tmp_path)   # memory/ itself a store
    log = work.parent / "log"
    log.mkdir()
    L.git("clone", "-q", "--bare", str(source), str(log / "planted.git"), cwd=tmp_path)
    (work / "code" / "linked").symlink_to(source / ".git", target_is_directory=True)
    assert L.git_stores(work) == [project / ".git", work / "memory", work / rax.LIBRARY_DIR / ".git"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setenv("RAX_SERVICE_URL", f"http://127.0.0.1:{s.getsockname()[1]}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    facts = A.collect({"id": TASK}, work, log, {})
    assert facts["removed_git"] == {f"work/{rax.LIBRARY_DIR}/.git": "RAX_TEST_API_KEY",
                                    "work/code/proj/.git": "RAX_TEST_API_KEY", "work/memory": "RAX_TEST_API_KEY",
                                    "log/planted.git": "RAX_TEST_API_KEY"}
    assert secret not in json.dumps(facts)
    for store in (clone / ".git", project / ".git", work / "memory", log / "planted.git"):
        assert not (store / "objects").exists() and (store / "HEAD").is_file()  # its refs stay: text, scrubbed
    assert (clone / "INDEX.md").is_file() and (project / "env.txt").is_file()   # the files stay (Hermit scrubs them)
    assert (repository / ".git" / "objects").is_dir() and (source / ".git" / "objects").is_dir()  # no key; a link
    copied = sorted(p.relative_to(log / "session").as_posix() for p in (log / "session").rglob("*") if p.is_file())
    assert copied == ["code/proj/env.txt"] and facts["notes"]["files"] == 1     # nothing of a store in the notes
    assert L.scrub(repository / ".git") is None and (repository / ".git" / "objects").is_dir()


# ---------- the Evolver ----------

def test_the_evolver_runs_this_hermits_merge_program(tmp_path, monkeypatch):
    """The merge program is this checkout's (its package root first on PYTHONPATH, as the task functions start their
    server), with the config's own variables kept."""
    from hermit.agent.evolver import loader
    from hermit.agent.evolver.agent import CommandEvolver
    from hermit.agent.evolver.base import Access, StepContext, Workspace
    from hermit.hosts.inputs import PACKAGE_ROOT
    ran = {}
    monkeypatch.setattr(CommandEvolver, "step", lambda self, ctx: ran.update(ctx.params) or "ran")
    places = {k: tmp_path / k for k in ("task_info", "history", "state", "scratch", "output")}
    evolver, params = loader.instantiate(loader.find("rax"), {"env": {"GIT_TRACE": "0"}})
    ctx = StepContext(workspace=Workspace(adapter=tmp_path / "a", learning_material=tmp_path / "m", **places),
                      access=Access(), tools={}, params=params)
    assert evolver.step(ctx) == "ran"
    assert ran["command"] == [sys.executable, "-m", "hermit.agent.evolver.methods.rax.merge"]
    assert ran["env"] == {"GIT_TRACE": "0", "PYTHONPATH": PACKAGE_ROOT}


def test_the_evolver_takes_in_the_steps_sessions_in_order_and_says_why_it_left_one_out(tmp_path, monkeypatch):
    """Two sessions of one step from the same library: the first is merged, the second's index row conflicts with it
    (RAX's merge aborts and names INDEX.md); a session that started from another library, one that merged nothing and
    one without the library are left out, each with its reason; the adapter is the merged main."""
    adapter = seed(tmp_path)
    material = tmp_path / "material"
    step = material / "step_0003"
    (step / "tasks").mkdir(parents=True)
    ids = ["train-libero_spatial_0", "train-libero_spatial_1", "train-libero_spatial_2", "train-libero_spatial_3",
           "train-libero_spatial_4"]

    def logged(task_id: str, record: dict | None, bundle: Path | None = None) -> None:
        log = step / "trajectories" / _safe(task_id)
        log.mkdir(parents=True)
        if record is not None:
            (log / L.RECORD).write_text(json.dumps(record))
        if bundle is not None:
            shutil.copyfile(bundle, log / L.BUNDLE)
        trajectory = f"trajectories/{_safe(task_id)}"
        (step / "tasks" / f"{_safe(task_id)}.json").write_text(json.dumps({"id": task_id, "trajectory": trajectory}))

    for n, slug in ((0, "grasp-bowl"), (1, "place-plate")):
        repository, work, base = session(tmp_path, adapter, f"s{n}", run=f"run{n}")
        add_skill(work / rax.LIBRARY_DIR, slug)
        commit(work / rax.LIBRARY_DIR, slug)
        assert L.merge(repository, f"s{n}", work, slug)["merged"]
        record = {**L.export(repository, base, tmp_path / f"out{n}"), "name": f"s{n}"}
        logged(ids[n], record, tmp_path / f"out{n}" / L.BUNDLE)
    logged(ids[2], {"base": "e" * 40, "head": "f" * 40, "bundle": L.BUNDLE, "name": "s2"})
    logged(ids[3], {"base": base, "head": base, "bundle": None, "name": "s3"})
    logged(ids[4], None)
    (step / "summary.json").write_text(json.dumps({"tasks": ids}))
    (material / "current").symlink_to("step_0003")
    places = {k: tmp_path / "ws" / k for k in ("scratch", "output")}
    context = tmp_path / "context.json"
    context.write_text(json.dumps({"workspace": {"adapter": str(adapter), "learning_material": str(material),
                                                 **{k: str(v) for k, v in places.items()}}}))
    monkeypatch.setenv("HA_CONTEXT", str(context))
    assert M.main() == 0
    result = json.loads((places["output"] / "step_result.json").read_text())
    sessions = result["extra"]["sessions"]
    assert [s["task"] for s in sessions] == ids and result["status"] == "done"
    assert sessions[0]["merged"] and sessions[0]["skills"] == ["grasp-bowl"]
    assert sessions[1]["merged"] is False and sessions[1]["conflicts"] == ["INDEX.md"]
    assert "started from library" in sessions[2]["reason"] and "merged nothing" in sessions[3]["reason"]
    assert "no library record" in sessions[4]["reason"]
    assert result["summary"] == "took in 1 of 5 sessions' merges: grasp-bowl"
    assert (adapter / "skills" / "grasp-bowl").is_dir() and not (adapter / "skills" / "place-plate").exists()
    assert spec(adapter)["passed"]
    assert M.main() == 0                                    # a step run again rebuilds its library: the same result
    assert json.loads((places["output"] / "step_result.json").read_text())["summary"].startswith("no change")


def test_the_evolver_undoes_a_merge_that_leaves_no_library_and_goes_on_with_the_step(tmp_path, monkeypatch):
    """RAX's merge checks the skills a branch changed, so it takes in a session that only deleted INDEX.md, or only put
    a link straight under skills/. The adapter is the whole library tree (library_files): the Evolver undoes such a
    merge with its reason, and the step's other sessions are still taken in. A git that times out is a reason too."""
    adapter = seed(tmp_path)
    step = tmp_path / "material" / "step_0001"
    (step / "tasks").mkdir(parents=True)
    ids = [f"train-libero_spatial_{n}" for n in range(3)]
    for n, change in enumerate(("index", "link", "skill")):
        repository, work, base = session(tmp_path, adapter, f"s{n}", run=f"run{n}")
        clone = work / rax.LIBRARY_DIR
        if change == "index":
            (clone / "INDEX.md").unlink()
        elif change == "link":
            (clone / "skills" / "elsewhere").symlink_to("/etc")
        else:
            add_skill(clone, "grasp-bowl")
        commit(clone, change)
        assert L.merge(repository, f"s{n}", work, change)["merged"]    # RAX's merge takes each of them in
        log = step / "trajectories" / _safe(ids[n])
        record = {**L.export(repository, base, log), "name": f"s{n}"}
        (log / L.RECORD).write_text(json.dumps(record))
        (step / "tasks" / f"{_safe(ids[n])}.json").write_text(json.dumps(
            {"id": ids[n], "trajectory": f"trajectories/{_safe(ids[n])}"}))
    (step / "summary.json").write_text(json.dumps({"tasks": ids}))
    (tmp_path / "material" / "current").symlink_to("step_0001")
    places = {k: tmp_path / "ws" / k for k in ("scratch", "output")}
    context = tmp_path / "context.json"
    material = str(tmp_path / "material")
    context.write_text(json.dumps({"workspace": {"adapter": str(adapter), "learning_material": material,
                                                 **{k: str(v) for k, v in places.items()}}}))
    monkeypatch.setenv("HA_CONTEXT", str(context))
    assert M.main() == 0
    sessions = json.loads((places["output"] / "step_result.json").read_text())["extra"]["sessions"]
    assert sessions[0]["merged"] is False and "INDEX.md must be a file" in sessions[0]["reason"]
    assert sessions[1]["merged"] is False and "links are not allowed" in sessions[1]["reason"]
    assert sessions[2]["merged"] and sessions[2]["skills"] == ["grasp-bowl"]
    assert (adapter / "INDEX.md").is_file() and not (adapter / "skills" / "elsewhere").is_symlink()
    assert (adapter / "skills" / "grasp-bowl").is_dir() and spec(adapter)["passed"]

    def slow(*_):
        raise subprocess.TimeoutExpired(["git", "fetch"], 600)
    monkeypatch.setattr(M.library, "take_in", slow)
    built = tmp_path / "again" / L.ROBOT
    first = L.build(seed(tmp_path, "original"), built)
    reply = M.take_in(step, built, first, ids[2], {"trajectory": f"trajectories/{_safe(ids[2])}"})
    assert reply["merged"] is False and reply["reason"].startswith("TimeoutExpired")


def test_the_evolver_undoes_a_merge_the_template_check_refuses_though_raxs_merge_saw_no_problem(tmp_path):
    """RAX's merge checks the skills a branch changed, as `git diff --name-only` names them: a renamed skill's old path
    is not among them. A session that renames a skill another one uses, or moves a skill's only image into another,
    is merged in its own repository and accepted by RAX's merge again in the Evolver; the merged library fails the
    template's check (RAX's checks over every skill), so the Evolver undoes the merge and says why."""
    adapter = seed(tmp_path)
    add_skill(adapter, "base-skill")
    add_skill(adapter, "user-skill")
    used = adapter / "skills" / "user-skill" / "SKILL.md"
    used.write_text(used.read_text().replace("entry: code/run.py\n", "entry: code/run.py\nuses: [base-skill]\n"))
    assert spec(adapter)["passed"]
    for n, change in enumerate(("rename", "image")):
        repository, work, base = session(tmp_path, adapter, f"s{n}", run=f"run{n}")
        clone = work / rax.LIBRARY_DIR
        if change == "rename":
            L.git("mv", "skills/base-skill", "skills/better-skill", cwd=clone)
            for name in ("INDEX.md", "skills/better-skill/SKILL.md"):
                (clone / name).write_text((clone / name).read_text().replace("base-skill", "better-skill"))
        else:
            L.git("mv", "skills/base-skill/evidence/images/start.png",
                  "skills/user-skill/evidence/images/from-base.png", cwd=clone)
        commit(clone, change)
        merged = L.merge(repository, f"s{n}", work, change)
        assert merged["merged"], merged                                         # RAX's merge, in the session
        record = L.export(repository, base, tmp_path / f"log{n}")
        evolver = tmp_path / f"evolver{n}" / L.ROBOT
        assert L.build(adapter, evolver) == base
        taken = L.take_in(evolver, tmp_path / f"log{n}" / L.BUNDLE, record, f"s{n}", "m")
        assert taken["merged"] is False and "fails the template's check" in taken["reason"], taken
        assert any(("uses 'base-skill'" if change == "rename" else "needs at least one image") in p
                   for p in taken["problems"]), taken["problems"]
        assert L.git("rev-parse", "main", cwd=evolver).strip() == base            # undone
    assert spec(adapter)["passed"]


def test_the_evolver_reads_no_log_outside_the_step(tmp_path, monkeypatch):
    """A record whose trajectory leaves the step, or has none, is not read."""
    step = tmp_path / "current"
    (step / "tasks").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    assert M.take_in(step, tmp_path / "r", "b", "t", {"trajectory": "../outside"})["reason"] == "no log of the run"
    assert M.take_in(step, tmp_path / "r", "b", "t", {"trajectory": None})["reason"] == "no log of the run"
    (step / "summary.json").write_text("not json")
    (step / "tasks" / "x.json").write_text(json.dumps({"id": "x"}))
    assert [t for t, _ in M.tasks(step)] == ["x"]


# ---------- the LIBERO example ----------

def test_the_splits_explore_disjoint_layouts_and_score_on_states_no_session_plays():
    """Train, validation and test explore disjoint fresh layouts of collection 0; train and validation are scored on
    disjoint official init states; test on LIBERO-Pro's swap states (another collection); every formal collection
    differs from the exploration's, as RAX requires of a held-out formal layout."""
    R = _load("rax_rows", EXAMPLE / "rows.py")
    rows = R.rows()
    assert len(R.TASKS) == 40 and len(set(R.TASKS)) == 40
    layouts = {}
    for split, group in rows.items():
        assert [r["id"] for r in group] == ([f"{split}-{t}" for t in R.TASKS] if not split.startswith("smoke")
                                            else [f"{split}-libero_spatial_0"])
        assert {r["exploration_collection"] for r in group} == {0}
        assert all(r["formal_collection"] != r["exploration_collection"] for r in group)
        row = group[0]
        layouts[split] = set(range(row["exploration_start"], row["exploration_start"] + row["episodes"]))
        assert all(r["episodes"] == (2 if split.startswith("smoke") else 20) for r in group)
    explored = ("train", "val", "test", "smoke", "smoke_test")
    assert set(rows) == {*explored, "official"}
    for a in explored:
        for b in explored:
            assert a == b or not layouts[a] & layouts[b], (a, b)
    assert layouts["official"] == layouts["test"]          # RAX's own layouts, for its own protocol
    states = {s: (g[0]["formal_collection"], set(range(g[0]["formal_first"], g[0]["formal_first"] +
                                                       g[0]["formal_episodes"]))) for s, g in rows.items()}
    assert states["train"] == (1, set(range(0, 43))) and states["val"] == (1, set(range(43, 50)))
    assert states["test"] == (2, set(range(50))) and states["official"] == (1, set(range(50)))
    assert "swap" in rows["test"][0]["score_label"] and "43-49" in rows["val"][0]["score_label"]


def test_the_rows_are_written_as_task_directories_and_read_back_whole(tmp_path, monkeypatch):
    """rows.py writes Harbor-format task directories with no network and no agent clock of their own, and the
    configs' view gives each back as its row."""
    from hermit.task.directory import tasks_of
    R = _load("rax_rows", EXAMPLE / "rows.py")
    monkeypatch.setattr(sys, "argv", ["rows.py", "--out", str(tmp_path)])
    monkeypatch.setattr(sys, "path", [*sys.path])
    R.main()
    assert sorted(p.name for p in (tmp_path / "splits").iterdir()) == [
        "official.txt", "smoke.txt", "smoke_test.txt", "test.txt", "train.txt", "val.txt"]
    tasks = tasks_of(tmp_path / "tasks", view=R.task_row)
    assert len(tasks) == 4 * 40 + 2
    row = tasks["val-libero_10_9"].public
    assert row == {"id": "val-libero_10_9", **{k: v for k, v in _row("val-libero_10_9").items() if k != "id"}}
    assert tasks["val-libero_10_9"].private["needs"]["network"] == {"agent": "no-network", "verifier": "no-network"}
    assert tasks["val-libero_10_9"].private["needs"]["agent_timeout_sec"] is None
    instruction = (tmp_path / "tasks" / "test-libero_goal_3" / "instruction.md").read_text()
    assert "layouts 0-19" in instruction and "LIBERO-Pro swap" in instruction


def _registration(tmp_path, rollout: str, inner: str, *, made: bool = True) -> Path:
    """A rollout's workspace where the framework makes it, with the run directory `prepare` makes beside it."""
    work = tmp_path / "logs" / "acting" / rollout / "workspaces" / inner / "work"
    work.mkdir(parents=True, exist_ok=True)
    if made:
        (work.parent / "rax" / "sock").mkdir(parents=True, exist_ok=True)
    return work


def test_the_service_registers_only_a_rollouts_own_workspace_and_one_session_a_rollout(tmp_path, service):
    """The workspace must be the one the framework makes for a rollout of that task, with no link on its path and the
    run directory `prepare` makes; a rollout has one session; a registration again (the framework's retry of a session
    the model never served) starts afresh only while its session has spent nothing."""
    service.state = {}                                      # a session that has spent nothing yet
    work = _registration(tmp_path, f"{TASK}-0a0a0a0a", f"{TASK}-1b1b1b1b")
    first = service.register({"workspace": str(work), "task": TASK})
    assert first["ok"] and (first["session"], first["cpus"], first["subagents"]) == ("session-0", 2, 0)
    again = service.register({"workspace": str(work), "task": TASK})
    assert again["session"] == "session-1" and service.frontends_started[0].stops == 1
    entry = json.loads((tmp_path / "state" / "ledger.json").read_text())[str(work)]
    assert entry["superseded"] == [str(service.made[0])] and entry["session"] == "session-1"
    (service.made[1] / "state.json").write_text(json.dumps({"exploration_started": 1}))
    with pytest.raises(ValueError, match="never started again"):
        service.register({"workspace": str(work), "task": TASK})
    (service.made[1] / "state.json").write_text("{}")
    (service.made[1] / "exploration").mkdir()
    (service.made[1] / "exploration" / "state.json").write_text(json.dumps({"episodes": {"0": {}}}))
    with pytest.raises(ValueError, match="never started again"):         # an episode charged in the parallel pool
        service.register({"workspace": str(work), "task": TASK})
    sibling = _registration(tmp_path, f"{TASK}-0a0a0a0a", f"{TASK}-2c2c2c2c")
    with pytest.raises(ValueError, match="has a RAX session already"):
        service.register({"workspace": str(sibling), "task": TASK})
    with pytest.raises(ValueError, match="is not the workspace of a rollout"):
        service.register({"workspace": str(work), "task": "train-libero_spatial_1"})
    with pytest.raises(ValueError, match="no task"):
        service.register({"workspace": str(work), "task": "train-nothing"})
    shallow = tmp_path / "logs" / "acting" / f"{TASK}-3d3d3d3d" / "work"
    shallow.mkdir(parents=True)
    with pytest.raises(ValueError, match="is not the workspace of a rollout"):
        service.register({"workspace": str(shallow), "task": TASK})
    real = _registration(tmp_path, f"{TASK}-4e4e4e4e", f"{TASK}-5f5f5f5f")
    (tmp_path / "logs" / "acting" / f"{TASK}-6a6a6a6a").symlink_to(real.parents[2], target_is_directory=True)
    linked = tmp_path / "logs" / "acting" / f"{TASK}-6a6a6a6a" / "workspaces" / f"{TASK}-5f5f5f5f" / "work"
    with pytest.raises(ValueError, match="no link on its path"):
        service.register({"workspace": str(linked), "task": TASK})
    bare = _registration(tmp_path, f"{TASK}-7b7b7b7b", f"{TASK}-8c8c8c8c", made=False)
    with pytest.raises(ValueError, match="must be a directory the task's prepare made"):
        service.register({"workspace": str(bare), "task": TASK})
    assert service.finish({"workspace": str(tmp_path / "nowhere")}) == {"ok": False, "error":
                                                                        "no session registered for this workspace"}
    service.made[1].joinpath("state.json").write_text(json.dumps({"gemini_spend": {"reported": 2_000_000},
                                                                  "submission": {"bundle": "b2", "sha256": "c"}}))
    facts = service.finish({"workspace": str(work)})
    assert facts["ok"] and facts["submitted_bundle"] == "b2" and facts["gemini_usd"] == 0.002
    assert service.frontends_started[1].stops == 1
    service.finish({"workspace": str(work)})                # ended once: its frontend is not stopped again
    assert service.frontends_started[1].stops == 1


def test_a_workspace_registers_at_most_max_registrations_times(tmp_path, service):
    """A workspace whose session spent nothing registers again (Hermit's retry of the call, or the session's own
    request: the service cannot tell them apart), each time stopping its last frontend, MAX_REGISTRATIONS times in
    all: never a session that spent anything, and never an endless round of fresh sessions."""
    service.state = {}
    work = _registration(tmp_path, f"{TASK}-0e0e0e0e", f"{TASK}-1f1f1f1f")
    sessions = [service.register({"workspace": str(work), "task": TASK})["session"]
                for _ in range(service.module.MAX_REGISTRATIONS)]
    assert sessions == ["session-0", "session-1", "session-2"] and service.module.MAX_REGISTRATIONS == 3
    with pytest.raises(ValueError, match="registers no more"):
        service.register({"workspace": str(work), "task": TASK})
    assert [f.stops for f in service.frontends_started] == [1, 1, 0] and len(service.configured) == 3
    entry = json.loads((tmp_path / "state" / "ledger.json").read_text())[str(work)]
    assert entry["session"] == "session-2" and entry["superseded"] == [str(m) for m in service.made[:2]]


def test_the_run_trees_cannot_be_listed_while_the_service_runs_and_can_once_it_stops(service):
    """While the service runs, its run trees' directory can be passed through, not listed (no session learns another's
    tree); once it stops, it can be listed again, so a run's directory can be removed."""
    assert stat.S_IMODE(service.trees.stat().st_mode) == 0o300
    service.stop()
    assert stat.S_IMODE(service.trees.stat().st_mode) == 0o700


def test_a_service_started_again_ends_what_the_last_one_left_open_and_two_never_share_a_state(tmp_path, service):
    """The ledger's unfinished sessions of a service that was killed: a frontend still running (its command line names
    the session's configuration) is stopped, a process that is not one is left alone, and each is ended with its facts;
    a finished one is not touched. A second service on the same state directory is refused."""
    root = tmp_path / "left"
    root.mkdir()
    (root / "configuration.json").write_text(json.dumps({"exploration_seeds": [1, 2]}))
    (root / "state.json").write_text(json.dumps({"exploration_started": 1, "submission": {"bundle": "b9"}}))
    sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
    left = subprocess.Popen([*sleep, "services.controller.frontend", "--config", str(root / "configuration.json")])
    other = subprocess.Popen([*sleep, "--config", str(root / "configuration.json")])
    try:
        ledger = {"/w/left": {"task": TASK, "root": str(root), "session": "left", "finished": None,
                              "frontend_pid": left.pid},
                  "/w/other": {"task": TASK, "root": str(root), "session": "other", "finished": None,
                               "frontend_pid": other.pid},
                  "/w/done": {"task": TASK, "root": str(root), "session": "done", "finished": 5.0,
                              "frontend_pid": other.pid}}
        state = tmp_path / "state2"
        state.mkdir()
        (state / "ledger.json").write_text(json.dumps(ledger))
        args = SimpleNamespace(**{**vars(service.args), "state": state})
        again = service.module.Service(args, service.rows)
        assert left.wait(30) == -15 and other.poll() is None
        data = json.loads((state / "ledger.json").read_text())
        assert data["/w/left"]["abandoned"] and data["/w/left"]["finished"]
        assert (data["/w/left"]["submitted_bundle"], data["/w/left"]["exploration_budget"]) == ("b9", 2)
        assert data["/w/other"]["abandoned"] and data["/w/done"] == ledger["/w/done"]
        with pytest.raises(RuntimeError, match="another RAX service uses"):
            service.module.Service(args, service.rows)
        again.stop()                                        # its run trees can be listed (and removed) again
        again.held.close()
    finally:
        left.kill()
        other.kill()
        left.wait()
        other.wait()


def test_a_service_started_again_stops_the_frontends_left_all_at_once(tmp_path, service, monkeypatch):
    """The frontends a killed service left: SIGTERM to all of them, SIGKILL to those still running once STOP_SECONDS
    have passed in all (not each), and one that ends between the check and the signal is passed over."""
    monkeypatch.setattr(service.module, "STOP_SECONDS", 2)
    stubborn = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); "
                "time.sleep(120)")
    processes, ledger = {}, {}
    for name, code in (("stubborn-1", stubborn), ("stubborn-2", stubborn), ("gone", stubborn)):
        root = tmp_path / name
        root.mkdir()
        (root / "configuration.json").write_text(json.dumps({"exploration_seeds": [1]}))
        processes[name] = subprocess.Popen([sys.executable, "-c", code, "services.controller.frontend", "--config",
                                            str(root / "configuration.json")], stdout=subprocess.PIPE)
        processes[name].stdout.readline()                  # SIGTERM is ignored from here on
        ledger[f"/w/{name}"] = {"task": TASK, "root": str(root), "session": name, "finished": None,
                                "frontend_pid": processes[name].pid}
    real_kill = os.kill

    def kill(pid, sig):                                    # it ends between the check and the signal
        if pid == processes["gone"].pid and sig == signal.SIGTERM:
            real_kill(pid, signal.SIGKILL)
            processes["gone"].wait()
            raise ProcessLookupError(pid)
        real_kill(pid, sig)
    try:
        state = tmp_path / "state2"
        state.mkdir()
        (state / "ledger.json").write_text(json.dumps(ledger))
        monkeypatch.setattr(service.module.os, "kill", kill)
        started = time.monotonic()
        again = service.module.Service(SimpleNamespace(**{**vars(service.args), "state": state}), service.rows)
        took = time.monotonic() - started
        monkeypatch.setattr(service.module.os, "kill", real_kill)
        assert [processes[n].wait(10) for n in ("stubborn-1", "stubborn-2", "gone")] == [-9, -9, -9]
        assert 2 <= took < 3.8, took                       # one STOP_SECONDS for both, not one each
        data = json.loads((state / "ledger.json").read_text())
        assert all(data[k]["abandoned"] and data[k]["finished"] for k in ledger)
        again.stop()
        again.held.close()
    finally:
        for process in processes.values():
            process.kill()
            process.wait()
            process.stdout.close()


def test_a_session_whose_process_ends_without_collect_is_ended_when_its_lease_closes(tmp_path, service):
    """The lease `prepare` takes: refused for a name that is not the open session's; the workspace's last open lease
    closing while its session is open (the worker gone, `collect` never run) ends the session as abandoned, also one
    the workspace registered since without a lease (the session's own request); a lease that closes while another is
    open (the call's retry took its own first), or after /finish, ends nothing."""
    service.state = {}                                     # nothing spent: the call's retry may register again

    def entry(work):
        return json.loads((tmp_path / "state" / "ledger.json").read_text())[str(work.resolve())]
    work = _registration(tmp_path, f"{TASK}-0a1b2c3d", f"{TASK}-4e5f6a7b")
    first = A._post(service.url + "/register", {"workspace": str(work), "task": TASK})
    with pytest.raises(RuntimeError, match="no open session"):
        A._lease(service.url, str(work), "another")
    lease = A._lease(service.url, str(work), first["session"])
    again = A._post(service.url + "/register", {"workspace": str(work), "task": TASK})
    held = A._lease(service.url, str(work), again["session"])
    lease.close()                                          # the first session's: it ended when the call ran again
    time.sleep(0.5)                                        # what must not happen: the wait is what this holds
    assert not entry(work)["finished"] and entry(work)["session"] == again["session"]
    held.close()                                           # the worker gone: its session ends
    _until(lambda: entry(work)["finished"])
    assert entry(work)["abandoned"] and [f.stops for f in service.frontends_started] == [1, 1]
    other = _registration(tmp_path, f"{TASK}-1a2b3c4d", f"{TASK}-5e6f7a8b")
    reply = A._post(service.url + "/register", {"workspace": str(other), "task": TASK})
    lease = A._lease(service.url, str(other), reply["session"])
    A._post(service.url + "/finish", {"workspace": str(other)})
    lease.close()
    time.sleep(0.5)
    assert entry(other)["finished"] and "abandoned" not in entry(other)
    assert service.frontends_started[2].stops == 1
    with pytest.raises(RuntimeError, match="no open session"):
        A._lease(service.url, str(other), reply["session"])          # a finished session takes none
    third = _registration(tmp_path, f"{TASK}-2a3b4c5d", f"{TASK}-6e7f8a9b")
    started = A._post(service.url + "/register", {"workspace": str(third), "task": TASK})
    worker = A._lease(service.url, str(third), started["session"])
    taken = A._lease(service.url, str(third), started["session"])    # one the session takes itself
    own = A._post(service.url + "/register", {"workspace": str(third), "task": TASK})   # the session's own request
    taken.close()
    time.sleep(0.5)
    assert not entry(third)["finished"]                    # the worker's lease is open
    worker.close()
    _until(lambda: entry(third)["finished"])
    assert entry(third)["abandoned"] and entry(third)["session"] == own["session"]
    assert [f.stops for f in service.frontends_started[3:]] == [1, 1] and service.leased == {}


def test_the_services_routes_refuse_with_their_reason_and_its_health_names_its_launch(service):
    """A refusal is a reply (ok false, the error), not the service's end; /health carries the launch's nonce."""
    import urllib.request
    request = urllib.request.Request(service.url + "/register", data=json.dumps({"task": "x"}).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        reply = json.loads(response.read())
    assert reply == {"ok": False, "error": "ValueError: no task 'x' in this service's tasks"}
    with urllib.request.urlopen(service.url + "/health", timeout=30) as response:
        assert json.loads(response.read()) == {"ok": True, "nonce": "n"}



def test_a_session_has_spent_something_once_any_of_raxs_records_says_so(tmp_path):
    """An episode started, one charged in the parallel pool, a bundle, a result, a submission or a Gemini call: no
    second session."""
    S_ = _load("rax_service", EXAMPLE / "service.py")
    root = tmp_path / "session"
    (root / "exploration").mkdir(parents=True)
    assert S_.spent(root) is False and S_.spent(tmp_path / "nowhere") is False
    (root / "state.json").write_text(json.dumps({"exploration_started": 0, "bundles": {}, "results": []}))
    assert S_.spent(root) is False
    for state in ({"exploration_started": 1}, {"bundles": {"b": {}}}, {"results": [{}]}, {"submission": {"b": 1}},
                  {"gemini_spend": {"reported": 1000}}, {"gemini_spend": {"reported": 0, "reserved": 25_000_000}},
                  {"usage": {"development": {"calls": 1, "tokens": 0}}}):   # a call in flight, or its bill unread
        (root / "state.json").write_text(json.dumps(state))
        assert S_.spent(root) is True, state
    (root / "state.json").write_text(json.dumps({"gemini_spend": {"reported": 0, "reserved": 0, "blocked": False},
                                                 "usage": {p: {"calls": 0} for p in ("development", "formal")}}))
    assert S_.spent(root) is False                           # RAX's fresh state: no call
    (root / "state.json").write_text("{}")
    (root / "exploration" / "state.json").write_text(json.dumps({"episodes": {"0": {"layout": 100}}}))
    assert S_.spent(root) is True
    assert S_.gemini_usd({"gemini_spend": {"reported": 1_234_567_891}}) == 1.234568 and S_.gemini_usd({}) == 0.0


def test_the_judge_scores_raxs_formal_batch_and_nothing_without_the_ledgers_session_or_a_bundle(tmp_path,
                                                                                               monkeypatch):
    """The score is the formal batch's successes over the row's formal episodes (a single-episode outcome as RAX gives
    one); a workspace the ledger does not name for this task, or a session with no bundle, scores 0; a session
    `collect` did not end is ended first."""
    J = _load("rax_judge", EXAMPLE / "judge.py")
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("RAX_STATE", str(state))
    row = _row("test-libero_goal_3")
    output = lambda workspace: SimpleNamespace(extra={"task": {"workspace": workspace}})
    assert J.score(row, output("/w")) == {"score": 0.0, "episodes": 50, "feedback":
                                          "0/50 on LIBERO-Pro swap init states 0-49: no RAX session of this task for "
                                          "the run"}
    root = tmp_path / "session"
    root.mkdir()
    (root / "state.json").write_text(json.dumps({"gemini_spend": {"reported": 250_000_000}}))
    ledger = {"/w": {"task": row["id"], "root": str(root), "finished": 1.0, "submitted_bundle": "b"},
              "/v": {"task": "val-libero_goal_3", "root": str(root), "finished": 1.0, "submitted_bundle": "b"},
              "/n": {"task": row["id"], "root": str(root), "finished": 1.0, "submitted_bundle": None},
              "/u": {"task": row["id"], "root": str(root), "finished": None}}
    (state / "ledger.json").write_text(json.dumps(ledger))
    monkeypatch.setattr(J, "_formal", lambda root_: {"status": "interrupted", "success_count": 12,
                                                    "episode_count": 50, "eval_seed": 2, "first_layout": 0,
                                                    "episodes": 50})
    scored = J.score(row, output("/w"))
    assert scored["score"] == 12 / 50 and scored["gemini_usd"] == 0.25
    assert scored["feedback"] == "12/50 on LIBERO-Pro swap init states 0-49; the batch is interrupted"
    assert J.score(row, output("/v"))["score"] == 0.0                     # another task's session
    assert "submitted no bundle" in J.score(row, output("/n"))["feedback"]
    ended = []

    def finish(workspace):
        ended.append(workspace)
        ledger["/u"].update(finished=2.0, submitted_bundle=None)
        (state / "ledger.json").write_text(json.dumps(ledger))
    monkeypatch.setattr(J, "_finish", finish)
    assert "submitted no bundle" in J.score(row, output("/u"))["feedback"] and ended == ["/u"]
    monkeypatch.setattr(J, "_formal", lambda root_: {"status": "completed", "task_complete": True,
                                                    "eval_seed": 2, "first_layout": 0, "episodes": 1})
    assert J.score({**row, "formal_episodes": 1}, output("/w"))["score"] == 1.0


def test_the_judge_runs_the_formal_batch_on_raxs_python_without_raxs_session_variables(tmp_path, rax_root,
                                                                                      monkeypatch):
    """formal.py on RAX's host Python from RAX's checkout (PYTHONPATH the checkout), as RAX's launcher starts its
    services: no RAX_* variable passes; the key file is passed when there is one; the batch's last line is read."""
    J = _load("rax_judge", EXAMPLE / "judge.py")
    python = rax_root / "runtime" / "envs" / "host" / "bin" / "python"
    python.unlink()
    python.write_text('#!/bin/sh\nprintf \'{"status": "completed", "args": "%s", "rax": "%s", "path": "%s", '
                      '"cwd": "%s", "bin": "%s"}\\n\' "$*" "$(env | grep -c \'^RAX_\')" "$PYTHONPATH" "$(pwd)" '
                      '"${PATH%%:*}"\n')
    python.chmod(0o755)
    monkeypatch.setenv("RAX_ROOT", str(rax_root))
    monkeypatch.setenv("RAX_KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setenv("RAX_STATE", str(tmp_path))
    monkeypatch.setenv("RAX_BIN", str(tmp_path / "bin"))      # the launcher's bwrap for RAX's bundle sandbox
    outcome = J._formal(str(tmp_path / "session"))
    assert outcome["args"] == f"{EXAMPLE / 'formal.py'} --root {tmp_path / 'session'} --key-file {tmp_path / 'key'}"
    assert outcome["rax"] == "0" and outcome["path"] == str(rax_root) and outcome["cwd"] == str(rax_root)
    assert outcome["bin"] == str(tmp_path / "bin")
    py_compile.compile(str(EXAMPLE / "formal.py"), cfile=str(tmp_path / "formal.pyc"), doraise=True)


def test_the_configs_run_raxs_session_on_claude_code_in_the_task_sandbox_with_their_splits(tmp_path, rax_root,
                                                                                         monkeypatch):
    """Every config: RAX's task functions on the Claude Code agent, one session at a time, RAX's session variables,
    no web tools, one attempt, the task sandbox required and shown only RAX's agent Python, bridge and start prompt
    and the service's run trees (read-only), the judge on the host, the rax template and Evolver; training on the
    train split, and each evaluation on its own split."""
    from hermit.agent.acting import workspace as cli
    from hermit.config import Config
    monkeypatch.setenv("RAX_ROOT", str(rax_root))
    monkeypatch.setenv("RAX_SERVICE_URL", "http://127.0.0.1:8130")
    configs = {p.name: Config.load(p, []) for p in sorted(EXAMPLE.glob("*.yaml"))}
    assert sorted(configs) == ["eval_official.yaml", "eval_val.yaml", "run.yaml", "smoke.yaml"]
    splits = {"run.yaml": ("train", "test"), "eval_val.yaml": ("train", "val"),
              "eval_official.yaml": ("train", "official"), "smoke.yaml": ("smoke", "smoke_test")}
    run_env = configs["run.yaml"].data["agent"]["params"]["env"]
    assert run_env["MCP_TOOL_TIMEOUT"] == "1728300000" and run_env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "250000"
    for name, config in configs.items():
        d = config.data
        data, agent = d["data"], d["agent"]
        params = agent["params"]
        assert config.path(data["tasks"]) == (EXAMPLE / "tasks").resolve() and data["view"] == "rows.py:task_row"
        assert (Path(data["train"]).stem, Path(data["test"]).stem) == splits[name], name
        assert data.get("val") is None and data["step_size"] == 1 and data["shuffle"] is False
        assert agent["name"] == "claude-code" and agent["concurrency"] == 1 and params["login"] == "claude"
        for fn in ("prompt", "prepare", "answer", "collect"):
            assert cli._task_function(params[fn], config.base) is getattr(A, fn), (name, fn)
        assert params["web_search"] is False and params["args"] == ["--mcp-config", A.CLAUDE_MCP, "--strict-mcp-config"]
        assert params["env"] == run_env and params["rax_root"] == "$RAX_ROOT", name
        assert d["environment"]["read"] == ["$RAX_ROOT/runtime/envs/host", "$RAX_ROOT/harness/mcp_bridge.py",
                                             "$RAX_ROOT/auto_research_agent/START_PROMPT.md",
                                             "$RAX_STATE/run-trees"], name
        assert params["retries"] == 1, name                # a second attempt would start RAX's session again
        assert d["environment"]["env"] == ["RAX_SERVICE_URL"]
        assert d["sandbox"]["enabled"] is True and d["sandbox"]["enforce"] == "required"
        assert config.path(d["judge"]["path"]) == (EXAMPLE / "judge.py").resolve() and d["judge"]["mode"] == "host"
        assert d["template"] == "rax" and d["evolver"]["name"] == "rax"
    run_params = configs["run.yaml"].data["agent"]["params"]
    assert (run_params["model"], run_params["effort"], run_params["timeout_s"]) == ("claude-opus-5-5", "xhigh", 172800)
    assert configs["run.yaml"].data["trainer"]["save_freq"]["steps"] == 10
    from hermit.agent.evolver import loader
    found = loader.find("rax")
    assert found.needs == [] and found.class_path == "evolver.py:RaxEvolver"


def test_the_launcher_serves_the_rollouts_it_runs_and_keeps_the_runs_out_of_raxs_checkout():
    """The service serves the workspaces hermit makes (agent.params.logs), the task functions get RAX's checkout
    expanded, RAX's processes get the launcher's bwrap first, and the launcher parses."""
    text = (EXAMPLE / "launch.sh").read_text()
    assert '--workspaces "$OUT/actor-logs"' in text and '"agent.params.logs=$OUT/actor-logs"' in text
    assert '"agent.params.rax_root=$RAX_ROOT"' in text and "lies inside RAX_ROOT" in text
    assert 'PATH="$RAX_BIN:$PATH" "$RAX_PYTHON" "$HERE/service.py"' in text
    assert subprocess.run(["bash", "-n", str(EXAMPLE / "launch.sh")]).returncode == 0


def test_the_launcher_refuses_a_bwrap_that_cannot_run_raxs_bundle_sandbox(tmp_path, rax_root):
    """RAX's bundle sandbox passes bwrap --size (RHEL 9's bubblewrap 0.6.3 has none): such a bwrap is refused before
    anything starts, since every rehearsal and formal episode would fail and every session score 0."""
    old = tmp_path / "old-bwrap"
    old.write_text('#!/bin/sh\n[ "$1" = --version ] && { echo "bubblewrap 0.6.3"; exit 0; }\n'
                   'echo "bwrap: Unknown option --size" >&2\nexit 1\n')
    old.chmod(0o755)
    env = {**os.environ, "RAX_ROOT": str(rax_root), "RAX_SIM_GPU": "0", "RAX_BWRAP": str(old),
           "RAX_OUT": str(tmp_path / "out"), "HERMIT_PYTHON": "false"}
    done = subprocess.run(["bash", str(EXAMPLE / "launch.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "bubblewrap 0.6.3" in done.stderr and "takes no --size" in done.stderr
    assert not (tmp_path / "out").exists()


def test_the_launcher_gives_raxs_simulators_a_cpu_renderer_when_asked(tmp_path, rax_root):
    """RAX_RENDER=cpu: RAX's simulators get a Python (LIBERO_PRO_PYTHON, which RAX reads) that selects Mesa's software
    EGL device, which egl_device.py finds, and no CUDA device; a host without one, or another value, is refused."""
    bwrap = tmp_path / "bwrap"
    bwrap.write_text("#!/bin/sh\nexit 0\n")
    simulator = tmp_path / "simulator python"                 # a path with a space, as a checkout may have
    simulator.write_text('#!/bin/sh\ncase "$2" in *egl_device.py) [ -n "$NO_DEVICE" ] && exit 1; '
                         '[ "$__EGL_VENDOR_LIBRARY_FILENAMES" = /usr/share/glvnd/egl_vendor.d/50_mesa.json ] && '
                         'echo 8; exit 0;; esac\n'
                         'printf "%s|%s|%s|%s|%s\\n" "$__EGL_VENDOR_LIBRARY_FILENAMES" "${CUDA_VISIBLE_DEVICES-unset}" '
                         '"$MUJOCO_EGL_DEVICE_ID" "$LP_NUM_THREADS" "$*"\n')
    for tool in (bwrap, simulator):
        tool.chmod(0o755)
    env = {**os.environ, "RAX_ROOT": str(rax_root), "RAX_SIM_GPU": "0", "RAX_BWRAP": str(bwrap),
           "RAX_OUT": str(tmp_path / "out"), "HERMIT_PYTHON": "false", "LIBERO_PRO_PYTHON": str(simulator),
           "RAX_RENDER": "cpu"}
    done = subprocess.run(["bash", str(EXAMPLE / "launch.sh")], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1, done.stderr                  # it stops at rows.py: HERMIT_PYTHON is `false`
    wrapper = tmp_path / "out" / "rax-service" / "bin" / "libero-pro-python"
    ran = subprocess.run([str(wrapper), "-m", "services.libero_pro.server"], capture_output=True, text=True,
                         env={"PATH": os.environ["PATH"], "MUJOCO_EGL_DEVICE_ID": "3", "CUDA_VISIBLE_DEVICES": "",
                              "__EGL_VENDOR_LIBRARY_FILENAMES": "/usr/share/glvnd/egl_vendor.d/10_nvidia.json"})
    assert ran.stdout == "/usr/share/glvnd/egl_vendor.d/50_mesa.json||8|2|-m services.libero_pro.server\n", ran

    refused = subprocess.run(["bash", str(EXAMPLE / "launch.sh")], env={**env, "NO_DEVICE": "1"},
                             capture_output=True, text=True, timeout=60)
    assert refused.returncode == 1 and "no Mesa software EGL device" in refused.stderr
    other = subprocess.run(["bash", str(EXAMPLE / "launch.sh")], env={**env, "RAX_RENDER": "osmesa"},
                           capture_output=True, text=True, timeout=60)
    assert other.returncode == 2 and "RAX_RENDER is gpu or cpu" in other.stderr


MESA = Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json")


@pytest.mark.skipif(not MESA.is_file(), reason="needs Mesa's EGL")
def test_the_egl_device_helper_finds_mesas_software_device():
    """egl_device.py (RAX_RENDER=cpu) on this host's Mesa: the index of its software (llvmpipe) EGL device."""
    done = subprocess.run([sys.executable, "-I", str(EXAMPLE / "egl_device.py")], capture_output=True, text=True,
                          env={**os.environ, "__EGL_VENDOR_LIBRARY_FILENAMES": str(MESA)}, timeout=60)
    assert done.returncode == 0 and done.stdout.strip().isdigit(), (done.stdout, done.stderr)


# ---------- through the Trainer, in the sandboxes ----------

def _formal_stand_in(root: Path) -> None:
    """The RAX modules formal.py imports, in the stand-in checkout: a supervisor whose formal batch succeeds on one of
    the row's two episodes, so formal.py's own code runs (its imports, its outcome, its record, its last line)."""
    files = {
        "services/__init__.py": "",
        "services/agent_formal/__init__.py": "",
        "services/agent_formal/checkpoint.py": (
            "def _outcome(batch, state, bundle):\n"
            "    return {'status': 'completed', 'success_count': batch['successes'],\n"
            "            'episode_count': batch['episodes'], 'bundle': bundle}\n"),
        "services/controller/__init__.py": "",
        "services/controller/backend.py": "def make_backend(config):\n    return None\n",
        "services/controller/frontend.py": (
            "from pathlib import Path\nfrom types import SimpleNamespace\n\n\n"
            "def load_configuration(path):\n"
            "    import json\n"
            "    collection = json.loads(Path(path).read_text())['formal_collection']\n"
            "    return SimpleNamespace(root=Path(path).parent, external_perception=False, formal_collection=collection,\n"
            "                           formal_seed=0, formal_episodes=2)\n"),
        "services/controller/gemini.py": "class GeminiRouter:\n    pass\n\n\ndef load_key(path):\n    return None\n",
        "services/controller/storage.py": (
            "import json\nfrom pathlib import Path\n\n\n"
            "def persist(path, value):\n    Path(path).write_text(json.dumps(value))\n"),
        "services/controller/supervisor.py": (
            "import json\n\n\nclass Supervisor:\n"
            "    def __init__(self, config, backend, router):\n"
            "        self.state = json.loads((config.root / 'state.json').read_text())\n\n"
            "    def submission_done(self):\n        return False\n\n"
            "    def run_submission(self):\n        self.state['formal_batch'] = {'successes': 1, 'episodes': 2}\n\n"
            "    def close(self):\n        pass\n"),
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _smoke_config(tmp_path, rax_root, monkeypatch):
    """smoke.yaml as launch.sh runs it, on the stand-ins: its rows written, RAX's checkout and the service's state
    named, the runs, trees, workspaces and plan in the test's directory, a token that is no login's."""
    from hermit.config import Config
    _formal_stand_in(rax_root)
    rows = tmp_path / "rows"
    R = _load("rax_rows", EXAMPLE / "rows.py")
    monkeypatch.setattr(sys, "argv", ["rows.py", "--out", str(rows)])
    R.main()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RAX_ROOT", str(rax_root))
    monkeypatch.setenv("RAX_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-setup-token-never-real")
    return Config.load(EXAMPLE / "smoke.yaml", [
        f"data.tasks={rows / 'tasks'}", f"data.train={rows / 'splits' / 'smoke.txt'}",
        f"data.test={rows / 'splits' / 'smoke_test.txt'}", f"trainer.output_dir={tmp_path / 'runs'}",
        f"trainer.tree_dir={tmp_path / 'trees'}", f"agent.params.rax_root={rax_root}",
        f"agent.params.logs={tmp_path / 'logs'}", f"agent.claude.plan_dir={tmp_path / 'plan'}"])


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_run_trains_through_the_trainer_in_the_sandboxes_and_evaluates_its_final_library(
        tmp_path, rax_root, service, claude, monkeypatch):
    """The smoke config as launch.sh runs it, on the stand-ins: the training session in the task sandbox (its /tmp/rax
    link in the sandbox's own /tmp, the service's port forwarded, RAX's checkout shown in part), its merge taken into
    the adapter by the merge program in the evolver sandbox, the judge's formal batch on the host; then the evaluation
    session on the final library, whose clone holds the skill."""
    from hermit.evaluate import evaluate
    from hermit.trainer.trainer import Trainer
    config = _smoke_config(tmp_path, rax_root, monkeypatch)
    Trainer(config, log=lambda *_: None).train()
    run = tmp_path / "runs" / "rax-libero-smoke"
    [step] = [json.loads(line) for line in (run / "steps.jsonl").read_text().splitlines()]
    assert step["status"] == "done" and "took in 1 of 1" in step["evolver"]["summary"], step
    final = run / "checkout"
    assert (final / "skills" / "grasp-bowl" / "SKILL.md").read_bytes() == skill_files("grasp-bowl")[
        "skills/grasp-bowl/SKILL.md"]
    assert "(skills/grasp-bowl/SKILL.md)" in (final / "INDEX.md").read_text() and spec(final)["passed"]
    records = {p.name: json.loads(p.read_text()) for p in (run / "sandbox").glob("*.json")}
    assert any(name.startswith("rollout-") for name in records), sorted(records)
    for name, record in records.items():
        assert record["enforced"] and record["probe"]["passed"], (name, record)
    [trained] = (tmp_path / "logs").glob("*/smoke-libero_spatial_0-*/workspaces/*/saw.json")
    saw = json.loads(trained.read_text())
    assert saw["library"] == [] and saw["socket_dir"] == str(trained.parent / "rax" / "sock")
    # its run tree in the task sandbox: read, never written, and the other sessions' trees never listed
    assert saw["run_tree_parts"] == ["episode_reviews", "runs"] and saw["run_tree_write"] == "EROFS"
    assert saw["run_trees_listed"] == ("EACCES" if os.geteuid() else None)
    merged = json.loads(saw["merge"][1]["result"]["content"][0]["text"])
    assert merged["merged"] and merged["skills"] == ["grasp-bowl"], saw.get("merge_stderr")

    result = evaluate(config, "final", log=lambda *_: None)
    assert result["mean_score"] == 0.5, result
    [evaluated] = (tmp_path / "logs").glob("*/smoke_test-libero_spatial_0-*/workspaces/*/saw.json")
    saw = json.loads(evaluated.read_text())
    assert saw["library"] == ["grasp-bowl"] and "merge" not in saw          # the final library, read, not merged again
    ledger = json.loads((tmp_path / "state" / "ledger.json").read_text())
    assert sorted(e["task"] for e in ledger.values()) == ["smoke-libero_spatial_0", "smoke_test-libero_spatial_0"]
    assert all(e["finished"] for e in ledger.values())
    assert json.loads((service.made[1] / "hermit-formal.json").read_text())["success_count"] == 1


@pytest.mark.skipif(not bwrap_works(), reason="needs bubblewrap with unprivileged user namespaces (CONTRIBUTING.md)")
def test_a_session_whose_cli_fails_before_it_starts_is_ended_when_its_worker_is_gone(tmp_path, rax_root, service,
                                                                                    claude, monkeypatch):
    """The CLI exits before its session (no event): the call fails and `collect` never runs. The session `prepare`
    registered is ended (`abandoned`) once the worker's sandbox is gone, by its lease, instead of keeping RAX's
    frontend and simulators until the launch ends."""
    from hermit.trainer.trainer import Trainer
    claude.write_text('#!/bin/sh\n[ "$1" = --version ] && { echo "2.1.332 (Claude Code)"; exit 0; }\n'
                      'echo "the CLI broke" >&2\nexit 1\n')
    config = _smoke_config(tmp_path, rax_root, monkeypatch)
    Trainer(config, log=lambda *_: None).train()
    [step] = [json.loads(line) for line in (tmp_path / "runs" / "rax-libero-smoke" / "steps.jsonl").read_text()
              .splitlines()]
    assert "none of the 1 sessions" in step["evolver"]["summary"], step

    def ledger():
        return json.loads((tmp_path / "state" / "ledger.json").read_text())
    assert ledger()
    _until(lambda: all(e["finished"] for e in ledger().values()))
    assert all(e.get("abandoned") for e in ledger().values())
    assert service.frontends_started and all(f.stops == 1 for f in service.frontends_started)


@pytest.mark.parametrize("changes", [
    {"eval_seed": 1}, {"first_layout": 1}, {"episodes": 1}, {"episode_count": 1},
    {"success_count": 51}, {"success_count": -1}, {"success_count": 1.5}, {"eval_seed": None},
    {"success_count": None, "task_complete": True},
])
def test_the_judge_refuses_the_wrong_formal_batch_or_impossible_counts(tmp_path, monkeypatch, changes):
    judge = _load("rax_schedule", EXAMPLE / "judge.py")
    row = _row("test-libero_goal_3")
    output = SimpleNamespace(extra={"task": {"workspace": "/w"}})
    entry = {"task": row["id"], "root": str(tmp_path), "finished": 1.0, "submitted_bundle": "b"}
    monkeypatch.setattr(judge, "_ledger", lambda: {"/w": entry})
    batch = {"status": "completed", "success_count": 2, "episode_count": 50, "eval_seed": 2,
             "first_layout": 0, "episodes": 50, **changes}
    monkeypatch.setattr(judge, "_formal", lambda root: batch)
    with pytest.raises(RuntimeError, match="formal"):
        judge.score(row, output)


@pytest.mark.parametrize("abandoned", [False, True])
def test_service_cleans_retained_projects_even_if_collect_never_runs(tmp_path, monkeypatch, service, abandoned):
    secret = "synthetic-test-only-" + "a" * 20
    monkeypatch.setenv("RAX_TEST_API_KEY", secret)
    work = _registration(tmp_path, f"{TASK}-0a1b2c3d", f"{TASK}-4e5f6a7b")
    session = service.register({"workspace": str(work), "task": TASK})
    service.lease({"workspace": str(work), "session": session["session"]})
    snapshot = service.made[0] / "bundles" / "bundle-1"
    outside = tmp_path / "outside"
    outside.write_text(secret)
    for project in (work / "code" / "project", snapshot):
        project.mkdir(parents=True)
        (project / "controller.py").write_text(secret)
        L.git("init", "-q", cwd=project)
        L.git("add", "-A", cwd=project)
        L.git("commit", "-q", "-m", "fixture", cwd=project, env=L.BASE_IDENTITY)
    (work / "external").symlink_to(outside)
    if not abandoned:
        service.finish({"workspace": str(work)})
    service.lease_ended(str(work))
    assert not (work / "code" / "project" / ".git" / "objects").exists()
    assert not (snapshot / ".git" / "objects").exists()
    assert secret not in (snapshot / "controller.py").read_text() and outside.read_text() == secret
    entry = service.ledger.data[str(work)]
    assert entry["finished"] and entry["cleanup_error"]
    judge = _load("rax_cleanup", EXAMPLE / "judge.py")
    monkeypatch.setattr(judge, "_ledger", lambda: service.ledger.data)
    with pytest.raises(RuntimeError, match="cleanup"):
        judge.score(_row(TASK), SimpleNamespace(extra={"task": {"workspace": str(work)}}))


@pytest.mark.parametrize("abandoned", [False, True])
def test_service_cleans_the_published_rehearsal_copy(tmp_path, monkeypatch, service, abandoned):
    secret = "synthetic-rehearsal-" + "a" * 20
    monkeypatch.setenv("RAX_TEST_API_KEY", secret)
    work = _registration(tmp_path, f"{TASK}-0a1b2c3d", f"{TASK}-4e5f6a7b")
    session = service.register({"workspace": str(work), "task": TASK})
    service.lease({"workspace": str(work), "session": session["session"]})
    run = Path(session["tree"]) / "runs" / "rehearsal-1"
    run.mkdir(parents=True)
    for name in ("controller.py", "stdout.log"):
        (run / name).write_text(secret)
    external = tmp_path / "external"
    external.write_text(secret)
    (run / "outside").symlink_to(external)
    if not abandoned:
        service.finish({"workspace": str(work)})
    service.lease_ended(str(work))
    assert external.read_text() == secret
    assert all(secret not in (run / name).read_text() for name in ("controller.py", "stdout.log"))
    assert service.ledger.data[str(work)]["cleanup_error"]


@pytest.mark.parametrize("abandoned", [False, True])
def test_shutdown_waits_for_cleanup_already_in_progress(tmp_path, monkeypatch, service, abandoned):
    work = _registration(tmp_path, f"{TASK}-0a1b2c3d", f"{TASK}-4e5f6a7b")
    session = service.register({"workspace": str(work), "task": TASK})
    service.lease({"workspace": str(work), "session": session["session"]})
    frontend = service.frontends_started[0]
    stop = frontend.stop
    entered, release, stopped = threading.Event(), threading.Event(), threading.Event()

    def slow_stop():
        entered.set()
        assert release.wait(10)
        stop()

    def shutdown():
        service.stop()
        stopped.set()

    monkeypatch.setattr(frontend, "stop", slow_stop)
    end = threading.Thread(target=service.lease_ended, args=(str(work),)) if abandoned else threading.Thread(
        target=service.finish, args=({"workspace": str(work)},))
    end.start()
    assert entered.wait(5)
    closing = threading.Thread(target=shutdown)
    closing.start()
    try:
        assert not stopped.wait(0.2)
    finally:
        release.set()
        end.join(5)
        closing.join(5)
    assert stopped.is_set() and service.ledger.data[str(work)]["finished"] and frontend.stops == 1
    with pytest.raises(ValueError, match="stopping"):
        service.register({"workspace": str(work), "task": TASK})


def test_launcher_repeated_termination_during_frontend_stop(tmp_path, monkeypatch, service):
    """A group SIGTERM can be followed by the launcher's EXIT trap signalling the service again."""
    work = _registration(tmp_path, f"{TASK}-0a1b2c3d", f"{TASK}-4e5f6a7b")
    service.register({"workspace": str(work), "task": TASK})
    frontend = service.frontends_started[0]
    stop = frontend.stop
    handlers = {}

    def terminate():
        handler = handlers[signal.SIGTERM]
        if handler != signal.SIG_IGN:
            handler(signal.SIGTERM, None)

    def during_stop():
        # Check before reentering so a regression cannot deadlock the test process.
        assert handlers[signal.SIGTERM] == signal.SIG_IGN
        terminate()
        stop()

    module = service.module
    monkeypatch.setattr(frontend, "stop", during_stop)
    monkeypatch.setattr(module, "Service", lambda *args: service)
    monkeypatch.setattr(module, "rows_of", lambda path: service.rows)
    monkeypatch.setattr(module, "signal", SimpleNamespace(SIGTERM=signal.SIGTERM, SIG_IGN=signal.SIG_IGN,
                                                          signal=handlers.__setitem__))
    monkeypatch.setattr(module, "ThreadingHTTPServer", lambda *args: SimpleNamespace(serve_forever=terminate))
    monkeypatch.setattr(sys, "argv", ["service.py", "--state", str(tmp_path), "--sim-gpu", "0", "--rax-root", ".",
                                      "--tasks", ".", "--workspaces", ".", "--socket-links", "/tmp"])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 0 and frontend.stops == 1 and service.ledger.data[str(work)]["finished"]
