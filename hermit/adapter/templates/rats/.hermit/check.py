"""Template check for `rats` adapters: RATs' skill library and its play-time state, as RATs' own loop reads them.

The surface:
    skills.json                       a JSON list of skill records (RATs skill_library/library.py): each with a `name`
                                      that is a Python identifier and unique, `code`, `is_primitive`, a `tier` of
                                      experimental, verified or deprecated, and `usage_count` >= `success_count` >= 0.
                                      A primitive documents the robot API: its code is comments only. A learned
                                      skill's code parses and defines `def <name>` at its top level (the name RATs'
                                      add_skill gives it), and reaches nothing but its arguments, the API functions and
                                      the other skills: no simulator internals (`env.` and `low_level_env.`, RATs' own
                                      forbidden patterns: rats/agents/policy_quality_checker.py), no private or dunder
                                      attribute or name, no exec, eval, compile, open, __import__, globals, locals or
                                      vars, getattr, setattr and delattr only on a plain constant name, and no import
                                      of the interpreter, the file system, processes, the network or the simulator's
                                      packages. This is a screen of what the library hands the next task, not the
                                      boundary: RATs runs its programs in a sandbox (the actor's).
    state/iteration_<n>.json          a play iteration's digest: a JSON object whose `iteration` is n
    state/failure_memory/episodes.json, state/failure_memory/lessons.json          JSON lists
    state/retry_bank/items.json, state/candidate_state/object_skill_counts.json,
    state/memory/curator_history.json, state/memory/skill_curator_history.json, state/loop.json      JSON
    state/scene/scene.json            the scene the last play iteration left: a JSON object naming its `bddl` (a file
                                      beside it) and the custom verifier RATs generated for it
                                      (`custom_verifier_code`, `custom_verifier_goal`: strings)
    state/scene/<name>.bddl           that scene's BDDL, as RATs generated it: one `(define (problem ...)` text
Nothing else lies outside .hermit/, ADAPTER.md, README.md and exports.yaml.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re

OWN = frozenset({"ADAPTER.md", "README.md", "exports.yaml"})
STATE_JSON = frozenset({"state/failure_memory/episodes.json", "state/failure_memory/lessons.json",
                        "state/retry_bank/items.json", "state/candidate_state/object_skill_counts.json",
                        "state/memory/curator_history.json", "state/memory/skill_curator_history.json",
                        "state/loop.json"})
LISTS = frozenset({"state/failure_memory/episodes.json", "state/failure_memory/lessons.json"})
ITERATION = re.compile(r"state/iteration_(\d+)\.json")
SCENE_FILE = "state/scene/scene.json"
SCENE_BDDL = re.compile(r"state/scene/([A-Za-z0-9_][A-Za-z0-9_.-]*\.bddl)")
TIERS = frozenset({"experimental", "verified", "deprecated"})
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# The simulator behind the API: RATs refuses `env.` and `low_level_env.` in a program
PRIVILEGED_NAMES = frozenset({"env", "low_level_env"})
PRIVILEGED_ATTRS = frozenset({"env", "low_level_env", "sim", "physics"})
CALLS = frozenset({"exec", "eval", "compile", "open", "__import__", "globals", "locals", "vars", "breakpoint",
                   "input"})
REFLECTION = frozenset({"getattr", "setattr", "delattr"})
# Modules a skill never imports: the interpreter and its introspection, files, processes, the network, and the
# simulator and RATs itself (the scene behind the API)
MODULES = frozenset({
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "io", "builtins", "importlib", "ctypes", "pickle",
    "marshal", "shelve", "dill", "requests", "urllib", "urllib3", "http", "httpx", "aiohttp", "inspect", "gc",
    "threading", "multiprocessing", "concurrent", "asyncio", "signal", "glob", "fnmatch", "tempfile", "code", "codeop",
    "runpy", "types", "weakref", "traceback", "select", "fcntl", "resource", "pty", "mmap", "zipimport", "pkgutil",
    "site", "sysconfig", "platform", "getpass", "pwd", "zipfile", "tarfile", "sqlite3", "h5py",
    "mujoco", "robosuite", "libero", "bddl", "rats", "skill_library", "scripts", "capx", "torch"})


def code_problem(name: str, code: str) -> str | None:
    """Why a learned skill's code is refused, or None."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"its code does not parse: {exc.msg} (line {exc.lineno})"
    if not any(isinstance(n, ast.FunctionDef) and n.name == name for n in tree.body):
        return f"its code defines no top-level `def {name}`"
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if isinstance(node, ast.ImportFrom) and node.level:
                return "a relative import"
            bad = [m for m in mods if m.split(".")[0] in MODULES]
            if bad:
                return f"it imports {bad[0]}"
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return f"private or dunder attribute access (.{node.attr})"
            if node.attr in PRIVILEGED_ATTRS or (isinstance(node.value, ast.Name)
                                                 and node.value.id in PRIVILEGED_NAMES):
                return f"privileged simulator access (.{node.attr})"
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            return f"a dunder name ({node.id})"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in CALLS:
                return f"it calls {node.func.id}"
            if node.func.id in REFLECTION:
                attr = node.args[1] if len(node.args) > 1 else None
                if not (isinstance(attr, ast.Constant) and isinstance(attr.value, str)
                        and not attr.value.startswith("_") and attr.value not in PRIVILEGED_ATTRS):
                    return f"{node.func.id} on a name that is not a plain constant"
    return None


def comments_only(code: str) -> bool:
    try:
        return not ast.parse(code or "").body
    except SyntaxError:
        return False


def skills_problems(text: str) -> list[str]:
    try:
        skills = json.loads(text)
    except ValueError as exc:
        return [f"not JSON: {exc}"]
    if not isinstance(skills, list):
        return ["the library is a JSON list of skill records"]
    out, seen = [], set()
    for i, s in enumerate(skills):
        if not isinstance(s, dict):
            out.append(f"entry {i} is not an object")
            continue
        name = s.get("name")
        where = f"skill {name!r}" if isinstance(name, str) else f"entry {i}"
        if not isinstance(name, str) or not NAME.fullmatch(name):
            out.append(f"{where}: `name` must be a Python identifier")
            continue
        if name in seen:
            out.append(f"{where}: two entries have this name")
        seen.add(name)
        if not isinstance(s.get("code"), str):
            out.append(f"{where}: `code` must be a string")
            continue
        if not isinstance(s.get("is_primitive", False), bool):
            out.append(f"{where}: `is_primitive` must be true or false")
            continue
        if s.get("tier", "experimental") not in TIERS:
            out.append(f"{where}: `tier` must be one of {', '.join(sorted(TIERS))}")
        counts = [s.get(k, 0) for k in ("usage_count", "success_count")]
        if not all(isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in counts):
            out.append(f"{where}: `usage_count` and `success_count` must be counts")
        elif counts[1] > counts[0]:
            out.append(f"{where}: more successes ({counts[1]}) than uses ({counts[0]})")
        if s.get("is_primitive", False):
            if not comments_only(s["code"]):
                out.append(f"{where}: a primitive documents the API: its code must be comments only")
            continue
        why = code_problem(name, s["code"])
        if why:
            out.append(f"{where}: {why}")
    return out


def state_problem(rel: str, text: str) -> str | None:
    try:
        value = json.loads(text)
    except ValueError as exc:
        return f"not JSON: {exc}"
    m = ITERATION.fullmatch(rel)
    if m:
        if not isinstance(value, dict) or value.get("iteration") != int(m.group(1)):
            return f"an iteration digest is a JSON object whose `iteration` is {int(m.group(1))}"
        if not isinstance(value.get("task_proposal") or {}, dict):
            return "`task_proposal` must be an object"
    elif rel in LISTS and not isinstance(value, list):
        return "a JSON list"
    elif rel == "state/loop.json" and not isinstance(value, dict):
        return "a JSON object"
    elif rel == SCENE_FILE:
        if not isinstance(value, dict) or not isinstance(value.get("bddl"), str) or \
                not SCENE_BDDL.fullmatch(f"state/scene/{value['bddl']}"):
            return "the scene names its `bddl`, a <name>.bddl file beside it"
        if any(not isinstance(value.get(k, ""), str) for k in ("custom_verifier_code", "custom_verifier_goal")):
            return "`custom_verifier_code` and `custom_verifier_goal` are strings"
    return None


def scene_problems(adapter: Path) -> list[dict]:
    """The scene's files: its BDDL, the one scene.json names, a BDDL problem definition."""
    scene = adapter / "state" / "scene"
    if not scene.is_dir():
        return []
    bddls = sorted(p.name for p in scene.iterdir() if SCENE_BDDL.fullmatch(f"state/scene/{p.name}"))
    try:
        named = json.loads((scene / "scene.json").read_text()).get("bddl")
    except (OSError, ValueError, AttributeError):
        named = None
    out = []
    if bddls and named not in bddls:
        out.append({"path": "state/scene", "problem": "its BDDL is not the one scene.json names"})
    elif named and not bddls:
        out.append({"path": SCENE_FILE, "problem": f"names {named}, which is missing"})
    elif len(bddls) > 1:
        out.append({"path": "state/scene", "problem": "one scene: one BDDL file"})
    for name in bddls:
        text = (scene / name).read_text(encoding="utf-8", errors="replace")
        if not re.match(r"(\s*;[^\n]*\n)*\s*\(define\s*\(problem\b", text):
            out.append({"path": f"state/scene/{name}", "problem": "not a BDDL problem definition"})
    return out


def check(adapter_path: str) -> list[dict]:
    adapter = Path(adapter_path).resolve()
    if not (adapter / "skills.json").is_file():
        # Never pass an adapter this check cannot see (under bubblewrap, /tmp is an empty tmpfs).
        return [{"path": "skills.json", "problem": f"no rats adapter at {adapter} (skills.json missing or not "
                                                   "visible)"}]
    issues = []
    for p in sorted(adapter.rglob("*")):
        rel = p.relative_to(adapter).as_posix()
        if "__pycache__" in p.parts or rel.startswith((".hermit/", ".git/")) or rel in OWN:
            continue
        if p.is_symlink() or not (p.is_dir() or p.is_file()):     # a link (to a file or a folder), a pipe, a device
            issues.append({"path": rel, "problem": "not a regular file or folder"})
            continue
        if p.is_dir():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        if rel == "skills.json":
            issues += [{"path": rel, "problem": problem} for problem in skills_problems(text)]
        elif rel in STATE_JSON or ITERATION.fullmatch(rel) or rel == SCENE_FILE:
            why = state_problem(rel, text)
            if why:
                issues.append({"path": rel, "problem": why})
        elif SCENE_BDDL.fullmatch(rel):
            continue                                    # scene_problems
        else:
            issues.append({"path": rel, "problem": f"{rel} is off the adapter's surface (skills.json and RATs' play "
                                                   "state under state/)"})
    return issues + scene_problems(adapter)
