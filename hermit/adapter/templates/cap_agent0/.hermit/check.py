"""Template check for `cap-agent0` adapters: the skill library is Python the cap-harness engine runs before every
program the coding agent writes, so a library the engine would refuse, or that fails while it is defined, stops every
program of every task.

The surface: `skill_library.py`, top-level function definitions only (a module docstring and `import math` may come
first), and nothing else beside the fixed files. Each function:

- runs under the engine's program rules (ASPIRE cap_harness/runtime.py `_ProgramValidator`): only `import math`, no
  names or attributes starting with `_`, no class, with, global, nonlocal, del, async or await;
- compiles as the engine compiles a program (runtime.py `execute_program`, with its `from __future__ import
  annotations`): some errors only compiling finds (`break` outside a loop, a repeated keyword argument or parameter);
  and parses as Python 3.10, the oldest ASPIRE runs on (its requires-python), so far as this parser tells newer
  grammar (`except*`, type parameters; not a 3.12 f-string that reuses its quote or holds a backslash, nor `a[*b]`:
  only the engine's own Python tells those, and the CaP-Agent0 Evolver asks its validator);
- has a docstring (the acting agent reads the library as each function's signature and docstring), no decorator,
  and literal defaults (a default runs when the library is defined, in every program);
- uses only its own names, the engine's builtins, tools and constructors, a benchmark's namespace, the library's
  other functions, and `math` when the library imports it; its type hints are not checked, for the engine never
  evaluates them (ASPIRE's runtime.py compiles a program with its own `from __future__ import annotations`);
- names no privileged access, and does not take a name that starts with `_` (a program may not call it) or the name
  of a builtin, an engine tool or constructor, `math` or `result` (the program's output);
- is defined once.

The names are those of ASPIRE at fa00f0e, the engine's pinned commit (runtime.py `_SAFE_BUILTINS` and
`_SAFE_CONSTRUCTORS`, api.py `register_tools`); tests/methods/cap_agent0 compares them with a checkout when one is
named.
"""
from __future__ import annotations

import __future__
import ast
from pathlib import Path
import re

LIBRARY = "skill_library.py"
OWN = frozenset({"exports.yaml", "README.md", "interface.py", LIBRARY})
LIBRARY_MAX = 60_000          # bytes: the library goes into every prompt and every program

BUILTINS = frozenset({"Exception", "ValueError", "TypeError", "abs", "all", "any", "bool", "dict", "enumerate",
                      "float", "int", "len", "list", "max", "min", "print", "range", "reversed", "round", "set",
                      "sorted", "str", "sum", "tuple", "zip"})
CONSTRUCTORS = frozenset({"ArmCommand", "MotionStrategy", "Pose", "RobotAction", "SynchronizedTrajectory",
                          "Trajectory"})
TOOLS = frozenset({"get_task_context", "get_observation", "get_robot_state", "segment_text", "segment_points",
                   "mask_to_point_cloud", "crop_point_cloud", "estimate_geometry", "generate_grasps", "solve_ik",
                   "plan_motion", "plan_synchronized_motion", "step", "execute_trajectory", "set_gripper",
                   "set_grippers", "localize_object", "select_grasp", "move_to_joints", "move_to_pose",
                   "move_synchronized", "open_gripper", "close_gripper", "go_home"})
EXTENSIONS = frozenset({"libero", "robosuite", "behavior"})     # each run injects its benchmark's namespace
ENGINE = BUILTINS | CONSTRUCTORS | TOOLS | EXTENSIONS      # what the engine puts in a program's namespace
RESERVED = ENGINE | {"math", "result"}
FORBIDDEN = (ast.AsyncFunctionDef, ast.Await, ast.ClassDef, ast.Delete, ast.Global, ast.ImportFrom, ast.Nonlocal,
             ast.With)
# Privileged access a generated program must never use (ASPIRE's provenance rule, as its aspire template checks it)
PRIVILEGED = re.compile(r"\b(?:env\.sim|sim\.(?:data|model)|sim\.forward|check_success|get_reward|"
                        r"native_env|handle\.env|parsed_problem|eval_predicate|obj_body_id|getattr|setattr)\b")
LITERALS = (ast.Constant, ast.Tuple, ast.List, ast.UnaryOp)
OLDEST_PYTHON = (3, 10)                 # ASPIRE's requires-python (>=3.10,<3.13): its venv may be the oldest


def program_problem(src: str) -> str | None:
    """Why the engine would refuse `src`, or None (the rules of ASPIRE's _ProgramValidator)."""
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return f"does not parse: {exc.msg} (line {exc.lineno})"
    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN):
            return f"{type(node).__name__} is not allowed in generated programs"
        if isinstance(node, ast.Import) and any(a.name != "math" or a.asname for a in node.names):
            return "only `import math` is allowed, without aliasing"
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return "private and dunder attribute access is not allowed"
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            return "private and dunder names are not allowed"
    return None


def compile_problem(src: str) -> str | None:
    """Why the engine's Python would not compile `src`, or None: the validator only parses, and ASPIRE compiles a
    program after it (with `from __future__ import annotations`), on Python 3.10 to 3.12."""
    try:
        ast.parse(src, feature_version=OLDEST_PYTHON)
        compile(src, "<generated-program>", "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        return f"{getattr(exc, 'msg', None) or exc} (line {getattr(exc, 'lineno', None)})"
    return None


def _literal(node) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return (isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(node.operand, ast.Constant)
                and type(node.operand.value) in (int, float, complex))
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_literal(e) for e in node.elts)
    return False


def code_nodes(fn: ast.FunctionDef) -> list[ast.AST]:
    """Every node of `fn` but those of its type hints (its own, a nested function's, a variable's): the engine
    compiles a program with `from __future__ import annotations` (ASPIRE runtime.py, whose flag the program
    inherits), so a hint is text it never evaluates."""
    hints: set[int] = set()
    for node in ast.walk(fn):
        for hint in ([node.annotation] if isinstance(node, (ast.arg, ast.AnnAssign)) else
                     [node.returns] if isinstance(node, ast.FunctionDef) else []):
            if hint is not None:
                hints.update(id(n) for n in ast.walk(hint))
    return [n for n in ast.walk(fn) if id(n) not in hints]


def free_names(fn: ast.FunctionDef) -> set[str]:
    """The names `fn` reads that it never binds (its parameters, assignments, loop and comprehension targets,
    except-as names, match captures, nested functions and lambdas), but in its type hints: what must come from the
    engine or the library."""
    nodes = code_nodes(fn)
    bound: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bound.add(node.id)
        elif isinstance(node, ast.FunctionDef) and node is not fn:
            bound.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.alias):
            bound.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)                       # `case (a, b):`, `case [x, *rest]:`
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bound.add(node.rest)                       # `case {"k": v, **rest}:`
    loads = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return loads - bound


def function_problems(fn: ast.FunctionDef, src: str, library: set[str]) -> list[str]:
    """Why the function `fn` (whose text is `src`) cannot be in the library, beside the names the library defines
    (`library`: its functions, and `math` when it imports it)."""
    out = []
    why = program_problem(src)
    if why:
        out.append(f"the engine would refuse it: {why}")
    elif why := compile_problem(src):
        out.append(f"the engine would not compile it: {why}")
    if fn.name.startswith("_"):
        out.append("a name that starts with `_`: a program may not call it")
    if fn.name in RESERVED:
        out.append(f"`{fn.name}` is the engine's name (a builtin, a tool, a constructor, `math` or `result`)")
    if fn.decorator_list:
        out.append("a decorator runs when the library is defined: none is allowed")
    if not ast.get_docstring(fn):
        out.append("no docstring: the acting agent reads the library as signatures and docstrings")
    defaults = [*fn.args.defaults, *[d for d in fn.args.kw_defaults if d is not None]]
    if any(not _literal(d) for d in defaults):
        out.append("a default that is not a literal runs when the library is defined")
    found = PRIVILEGED.search(src)
    if found:
        out.append(f"it uses privileged access ({found.group(0)})")
    unknown = sorted(free_names(fn) - ENGINE - library)
    if unknown:
        out.append(f"it uses names neither the engine nor the library defines: {', '.join(unknown)}")
    return out


def library_problems(text: str) -> list[str]:
    """Every reason the library `text` cannot be prepended to a program, each naming its function."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"{LIBRARY} does not parse: {exc.msg} (line {exc.lineno})"]
    out = []
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if any(isinstance(n, ast.Import) and [(a.name, a.asname) for a in n.names] == [("math", None)]
           for n in tree.body):
        names.add("math")
    for i, node in enumerate(tree.body):
        if isinstance(node, ast.FunctionDef):
            continue
        if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            continue                                   # the module docstring
        if isinstance(node, ast.Import) and [(a.name, a.asname) for a in node.names] == [("math", None)]:
            continue
        out.append(f"line {node.lineno}: only function definitions (after a docstring and `import math`) may be "
                   f"at the top level: a statement there runs before every program")
    seen = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name in seen:
            out.append(f"`{node.name}` is defined twice")
        seen.add(node.name)
        src = ast.get_source_segment(text, node) or ""
        out += [f"`{node.name}`: {p}" for p in function_problems(node, src, names)]
    why = program_problem(text)
    if why is None and (error := compile_problem(text)):
        why = f"it would not compile: {error}"
    if why and not out:
        out.append(f"the engine would refuse the library: {why}")
    return out


def check(adapter_path: str) -> list[dict]:
    adapter = Path(adapter_path).resolve()
    if not (adapter / "exports.yaml").is_file():
        # Never pass an adapter this check cannot see (under bubblewrap, /tmp is an empty tmpfs).
        return [{"path": LIBRARY, "problem": f"no cap-agent0 adapter at {adapter} (exports.yaml missing or not "
                                            f"visible)"}]
    issues = []
    for p in sorted(adapter.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or ".git" in p.parts:
            continue
        rel = p.relative_to(adapter).as_posix()
        if rel in OWN or rel.startswith(".hermit/"):
            continue
        issues.append({"path": rel, "problem": f"{rel} is off the adapter's surface: the skill library is "
                                               f"{LIBRARY} alone"})
    path = adapter / LIBRARY
    if not path.is_file():
        return issues + [{"path": LIBRARY, "problem": f"{LIBRARY} is missing: it is the skill library (a docstring "
                                                      f"alone is the empty library)"}]
    if path.stat().st_size > LIBRARY_MAX:
        issues.append({"path": LIBRARY, "problem": f"{LIBRARY} is {path.stat().st_size} bytes, past {LIBRARY_MAX}: "
                                                   f"it goes into every prompt and every program"})
    issues += [{"path": LIBRARY, "problem": p} for p in library_problems(path.read_text(encoding="utf-8",
                                                                                         errors="replace"))]
    return issues
