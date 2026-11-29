"""The RHO policy repository as one cap-harness program: the bundle, and why a repository would not make one.

RHO's candidate is a multi-file policy repository (Repositories-as-Policies, arXiv:2606.16458 §3), deployed by running
its entry point once per episode with no model in the loop (S4). Here it runs in the cap-harness engine (ASPIRE's
Code-as-Policy harness, `cap-harness`), whose program is one file under the harness's program rules (ASPIRE
cap_harness/runtime.py `_ProgramValidator`: only `import math`, without aliasing; no class, with, global, nonlocal,
del, async or `from` import; no name or attribute starting with `_`), with the tools injected as globals. So the
repository's modules share one namespace, the program's: a module calls another's functions by name and never imports
them.

    solver/main.py            the entry point: `run(task)`, given the episode's `get_task_context()`
    solver/**/*.py            the other modules: shared helpers, task routines
    solver/**/*.md            notes kept with the repository (never run)

The bundle is every module in path order with solver/main.py last, each under a comment naming its file, then the
bundle's own entry line, `result = run(get_task_context())`: the harness keeps the program's global `result` as its
public result. A repository bundles (`problems`) when every module parses and keeps the program rules, no top-level name
is defined in two modules (one would silently replace the other), main.py defines `run` taking the task context, and
the repository holds nothing but modules and notes (regular files, no links). `warnings` names what bundles but fails when it runs: a name
neither the program nor the harness defines that is one of Python's builtins the harness withholds (`isinstance`,
`getattr`, `KeyError`, ...; its builtins are cap_harness/runtime.py `_SAFE_BUILTINS`), which stops the program with a
NameError wherever it is evaluated, and a top-level `result`, which the entry line replaces.

    python bundle.py ADAPTER [OUT]    # the program, into OUT (stdout without it); exit 1 with the problems instead

Standard library only: the template check, the acting function and the learner's `bin/bundle` all load this file.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
import os
from pathlib import Path
import sys

REPOSITORY = "solver"
ENTRY = "solver/main.py"
ENTRY_LINE = "result = run(get_task_context())"
# cap_harness/runtime.py: what a program may import, and the builtins it is given
ALLOWED_IMPORTS = frozenset({"math"})
SAFE_BUILTINS = frozenset({"Exception", "ValueError", "TypeError", "abs", "all", "any", "bool", "dict", "enumerate",
                           "float", "int", "len", "list", "max", "min", "print", "range", "reversed", "round", "set",
                           "sorted", "str", "sum", "tuple", "zip"})
FORBIDDEN = (ast.AsyncFunctionDef, ast.Await, ast.ClassDef, ast.Delete, ast.Global, ast.ImportFrom, ast.Nonlocal,
             ast.With)
NOTES = (".md",)
MAX_PROGRAM_BYTES = 1_000_000


def entries(adapter: Path) -> list[tuple[str, str]]:
    """(path, kind) of everything under the repository, a path relative to the adapter (posix), in path order: kind
    `file` (a regular file), `link` or `other`. A linked directory is listed, never entered; __pycache__ is left out."""
    root = Path(adapter) / REPOSITORY
    if root.is_symlink() or not root.is_dir():
        return []
    out = []
    for dirpath, dirnames, filenames in os.walk(root):          # followlinks=False
        base = Path(dirpath)
        for name in list(dirnames):
            if name == "__pycache__" or (base / name).is_symlink():
                dirnames.remove(name)
                if name != "__pycache__":
                    out.append(((base / name).relative_to(adapter).as_posix(), "link"))
        for name in filenames:
            path = base / name
            kind = "link" if path.is_symlink() else "file" if path.is_file() else "other"
            out.append((path.relative_to(adapter).as_posix(), kind))
    return sorted(out)


def files(adapter: Path) -> list[str]:
    """Every regular file of the repository, in path order."""
    return [path for path, kind in entries(adapter) if kind == "file"]


def modules(adapter: Path) -> list[tuple[str, str]]:
    """(path, source) of every module, in the bundle's order: path order, solver/main.py last."""
    names = [p for p in files(adapter) if p.endswith(".py")]
    names = [p for p in names if p != ENTRY] + ([ENTRY] if ENTRY in names else [])
    return [(p, (Path(adapter) / p).read_text(encoding="utf-8", errors="replace")) for p in names]


def rule_problem(tree: ast.AST) -> str | None:
    """Why the harness's program validator would refuse this module, or None."""
    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN):
            return f"{type(node).__name__} is not allowed in generated programs"
        if isinstance(node, ast.Import) and any(a.name not in ALLOWED_IMPORTS or a.asname for a in node.names):
            return "only `import math` is allowed, without aliasing"
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            return "private and dunder attribute access is not allowed"
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            return "private and dunder names are not allowed"
    return None


def _module_scope(body: list[ast.stmt]):
    """The statements that run at a module's top level: its body and the bodies of its top-level `if`, `for`,
    `while`, `try` and `match` blocks, never a function's."""
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.For, ast.While, ast.Try, ast.TryStar)):
            for block in (node.body, node.orelse, getattr(node, "finalbody", [])):
                yield from _module_scope(block)
            for handler in getattr(node, "handlers", []):
                yield from _module_scope(handler.body)
        elif isinstance(node, ast.Match):
            for case in node.cases:
                yield from _module_scope(case.body)


def _evaluated_here(node: ast.AST):
    """Every node under `node` that runs in its scope, in no particular order: all but a function's or a lambda's
    body (a definition's decorators and defaults run where it is defined, and a comprehension's `:=` binds there
    too). A loop, as `ast.walk`, so that no nesting is too deep for it."""
    todo = [node]
    while todo:
        for child in ast.iter_child_nodes(todo.pop()):
            if isinstance(child, (ast.FunctionDef, ast.Lambda)):
                parts = [*getattr(child, "decorator_list", []), *child.args.defaults,
                         *(d for d in child.args.kw_defaults if d is not None)]
            else:
                parts = [child]
            yield from parts
            todo += parts


def _stored(target: ast.expr):
    """The names an assignment target binds: a name, or those of a tuple or list it unpacks. The object of a
    subscript or an attribute (`REGISTRY[key] = ...`) is changed, not bound."""
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            yield from _stored(item)
    elif isinstance(target, ast.Starred):
        yield from _stored(target.value)


def top_level(tree: ast.Module, rebound: bool = False) -> list[tuple[str, int]]:
    """The names a module defines at its top level (the program's globals), with their lines: its functions, the
    names it assigns (`=`, an annotation with a value, `:=`, a `match` pattern's captures) and its imports. With
    `rebound`, also the names it only rebinds there: an augmented assignment's (`COUNT += 1`) and a loop's
    variables."""
    out = []
    for node in _module_scope(tree.body):
        if isinstance(node, ast.FunctionDef):
            out.append((node.name, node.lineno))
        elif isinstance(node, ast.Assign):
            out += [(name, node.lineno) for target in node.targets for name in _stored(target)]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            out += [(name, node.lineno) for name in _stored(node.target)]
        elif rebound and isinstance(node, (ast.AugAssign, ast.For)):
            out += [(name, node.lineno) for name in _stored(node.target)]
        elif isinstance(node, ast.Import):
            out += [(a.name, node.lineno) for a in node.names]
    for node in _evaluated_here(tree):
        if isinstance(node, ast.NamedExpr):
            out += [(name, node.lineno) for name in _stored(node.target)]
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            out.append((node.name, node.lineno))
        elif isinstance(node, ast.MatchMapping) and node.rest:
            out.append((node.rest, node.lineno))
    return out


def rebound_names(tree: ast.Module) -> list[tuple[str, int]]:
    """The names a module rebinds at its top level without defining them, with their lines: its loops' variables,
    and its `except ... as` names (bound for the handler, then deleted)."""
    out = [(name, node.lineno) for node in _module_scope(tree.body) if isinstance(node, ast.For)
           for name in _stored(node.target)]
    return out + [(node.name, node.lineno) for node in _evaluated_here(tree)
                  if isinstance(node, ast.ExceptHandler) and node.name]


def bound(tree: ast.AST) -> set[str]:
    """Every name the module binds anywhere: definitions, assignments, parameters, loop and handler targets."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            out.add(node.name)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def _parsed(adapter: Path) -> tuple[list[tuple[str, ast.Module]], list[tuple[str, str]]]:
    """Every module's tree, in the bundle's order, and the modules that do not parse."""
    trees, broken = [], []
    for path, source in modules(adapter):
        try:
            trees.append((path, ast.parse(source, filename=path)))
        except SyntaxError as exc:
            broken.append((path, f"{path} does not parse: {exc.msg} (line {exc.lineno})"))
    return trees, broken


def problems(adapter: Path) -> list[tuple[str, str]]:
    """(path, problem) for every reason the repository would not bundle into a program the harness accepts."""
    adapter = Path(adapter)
    out: list[tuple[str, str]] = []
    if (adapter / REPOSITORY).is_symlink():
        return [(REPOSITORY, f"{REPOSITORY}/ is a link: the repository is a folder of regular files")]
    listed = files(adapter)
    if ENTRY not in listed:
        out.append((ENTRY, f"{ENTRY} is missing: it is the policy's entry point, `run(task)`"))
    for path, kind in entries(adapter):
        if kind != "file":
            out.append((path, f"{path} is {'a link' if kind == 'link' else 'not a regular file'}: the repository "
                              "holds regular files only"))
        elif not path.endswith(".py") and not path.endswith(NOTES):
            out.append((path, f"{path}: the repository holds Python modules (run) and Markdown notes (kept, never "
                              "run); the harness reads no other file"))
        else:                                         # a module or a note: text the learner reads and writes
            try:
                (adapter / path).read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                out.append((path, f"{path} is not UTF-8 text"))
    trees, broken = _parsed(adapter)
    out += broken
    defined: dict[str, str] = {}
    for path, tree in trees:
        why = rule_problem(tree)
        if why:
            out.append((path, f"{path} would be refused by the harness's program rules: {why}"))
        for name, line in top_level(tree):
            if name in defined and defined[name] != path and name != "math":
                out.append((path, f"{path}:{line} defines `{name}`, which {defined[name]} defines too: the modules "
                                  "share one namespace, so one would silently replace the other"))
            else:
                defined.setdefault(name, path)
        if path == ENTRY:
            run = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"]
            if not run:
                out.append((path, f"{ENTRY} does not define `run(task)` at its top level"))
            else:
                a = run[-1].args
                positional = len(a.posonlyargs) + len(a.args)
                required = positional - len(a.defaults)
                kw_required = sum(1 for d in a.kw_defaults if d is None)
                if (positional < 1 and not a.vararg) or required > 1 or kw_required:
                    out.append((path, f"{ENTRY}: `run` is called with the episode's task context alone, "
                                      "`run(get_task_context())`"))
    for path, tree in trees:          # modules may share a loop's variable, but not reuse a name another defines
        for name, line in rebound_names(tree):
            if defined.get(name, path) != path:
                out.append((path, f"{path}:{line} rebinds `{name}` (a loop's variable or an `except ... as` name), "
                                  f"which {defined[name]} defines: the modules share one namespace, so it would "
                                  "silently replace or delete it"))
    if not out and len(bundle_text(adapter).encode()) > MAX_PROGRAM_BYTES:
        out.append((REPOSITORY, f"the bundled program is larger than {MAX_PROGRAM_BYTES} bytes"))
    return out


def warnings(adapter: Path) -> list[tuple[str, str]]:
    """(path, warning) for what bundles but fails when it runs."""
    trees, _ = _parsed(Path(adapter))
    names = set().union(*(bound(t) for _, t in trees)) if trees else set()
    withheld = {n for n in dir(builtins) if not n.startswith("_")} - SAFE_BUILTINS - {"True", "False", "None"}
    out = []
    for path, tree in trees:
        used = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                       and n.id in withheld and n.id not in names})
        if used:
            out.append((path, f"{path} uses {', '.join(used)}, which the harness does not give a program (its "
                              f"builtins: {', '.join(sorted(SAFE_BUILTINS))}): the program stops with a NameError "
                              "wherever one is evaluated"))
        for name, line in top_level(tree, rebound=True):
            if name == "result":
                out.append((path, f"{path}:{line} assigns `result` at the top level: the bundle's entry line "
                                  "replaces it with what run(task) returns"))
    return out


def bundle_text(adapter: Path) -> str:
    parts = [f"# RHO policy repository, bundled by .hermit/bundle.py: {len(modules(adapter))} modules of "
             f"{REPOSITORY}/, {ENTRY} last.\n"]
    for path, source in modules(adapter):
        parts.append(f"\n# ---- {path} ----\n{source.rstrip()}\n")
    parts.append(f"\n# ---- entry (the bundle's own line) ----\n{ENTRY_LINE}\n")
    return "".join(parts)


def bundle(adapter: Path) -> str:
    """The repository as one program; ValueError with the problems when it would not bundle."""
    found = problems(adapter)
    if found:
        raise ValueError("; ".join(p for _, p in found))
    return bundle_text(adapter)


def digest(program: str) -> str:
    return hashlib.sha256(program.encode()).hexdigest()


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help") or len(args) > 2:
        print(__doc__.split("\n\n")[0] + "\n\nusage: bundle.py ADAPTER [OUT]", file=sys.stderr)
        return 2
    adapter = Path(args[0])
    found = problems(adapter)
    for _, problem in found:
        print(f"bundle: {problem}", file=sys.stderr)
    if found:
        return 1
    for _, warning in warnings(adapter):
        print(f"bundle: warning: {warning}", file=sys.stderr)
    program = bundle_text(adapter)
    if len(args) == 2:
        Path(args[1]).write_text(program)
        print(f"bundle: {len(modules(adapter))} modules -> {args[1]} ({len(program)} bytes, sha256 "
              f"{digest(program)[:12]})")
    else:
        sys.stdout.write(program)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
