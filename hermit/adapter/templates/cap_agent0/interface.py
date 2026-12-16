"""The reader of a `cap-agent0` adapter: the skill library as the acting agent sees it, and as the engine runs it.

`library(query, task)` is the adapter's context tool (exports.yaml): the harness calls it once per task, before the
agent's first model call. Its `text` is the library's documentation in the format cap-x documents an API
(capx/integrations/base_api.py `ApiBase.combined_doc`: each function's name and signature, then its docstring under
"  Doc:"), which the acting agent appends to the API documentation of its prompt (cap-x lists its synthesized skills
as functions of the API, FrankaLiberoApiReducedSkillLibrary). Its `source` is the library's code, which the agent puts
before every program it runs. The library is parsed, never run, here.
"""
from __future__ import annotations

import ast
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIBRARY = "skill_library.py"


def _annotation(node) -> str:
    return ast.unparse(node) if node is not None else ""


def _param(arg: ast.arg, default) -> str:
    """One parameter as inspect.Signature prints it: `name: annotation = default`, or `name=default`."""
    text = arg.arg
    if arg.annotation is not None:
        text += f": {_annotation(arg.annotation)}"
    if default is not None:
        text += (" = " if arg.annotation is not None else "=") + ast.unparse(default)
    return text


def signature(fn: ast.FunctionDef) -> str:
    """`(a, b: float = 0.1, *, c=2) -> list`, as str(inspect.signature(fn)) gives it."""
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    defaults = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    parts = [_param(arg, d) for arg, d in zip(positional, defaults)]
    if a.posonlyargs:
        parts.insert(len(a.posonlyargs), "/")
    if a.vararg is not None:
        parts.append("*" + _param(a.vararg, None))
    elif a.kwonlyargs:
        parts.append("*")
    parts += [_param(arg, d) for arg, d in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg is not None:
        parts.append("**" + _param(a.kwarg, None))
    returns = f" -> {_annotation(fn.returns)}" if fn.returns is not None else ""
    return f"({', '.join(parts)}){returns}"


def functions(source: str) -> list[ast.FunctionDef]:
    return [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)]


def combined_doc(source: str) -> str:
    """The library's functions in cap-x's combined_doc format, in the file's order."""
    lines: list[str] = []
    for fn in functions(source):
        doc = ast.get_docstring(fn) or ""       # cleaned as inspect.getdoc cleans it
        lines.append(f"{fn.name}{signature(fn)}")
        if doc:
            lines.append("  Doc:")
            lines.extend(f"    {ln}" for ln in doc.splitlines())
        lines.append("")
    return "\n".join(lines).strip()


def library(query: str = "", task: dict | None = None) -> dict:
    path = HERE / LIBRARY
    source = path.read_text(encoding="utf-8") if path.is_file() else ""
    names = [fn.name for fn in functions(source)] if source.strip() else []
    return {"text": combined_doc(source) if names else "", "source": source if names else "", "functions": names}
