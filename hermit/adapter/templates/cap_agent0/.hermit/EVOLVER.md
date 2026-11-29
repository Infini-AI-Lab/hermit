# CaP-Agent0 adapter: structure

The adapter is CaP-Agent0's skill library (CaP-X, arXiv:2603.22435, §4.1): Python functions that the coding agent's
programs call. The acting agent reads each function's signature and docstring after the API documentation (the
reader `library` in `interface.py`), and the engine runs the library's code before every program.

| path | what it is |
|---|---|
| `skill_library.py` | the library: a module docstring, optionally `import math`, then top-level functions (at most 60,000 bytes) |

- The library runs before every program, so a function the engine would refuse, or one that fails while it is
  defined, stops every program: only `import math`, no classes, `with`, `global`, `nonlocal`, `del`, `async`,
  decorators or names starting with `_`; literal defaults; names from the function itself, the engine (its builtins,
  tools, constructors, `math`) or the library's other functions (type hints aside: the engine never evaluates
  them); a docstring each; no engine name taken; code that compiles as the engine compiles it, as Python 3.10 too
  (`break` outside a loop or a repeated keyword argument stops every program, and on a 3.10 venv so does an f-string
  that reuses its quote). `.hermit/check.py` checks all of it, the grammar as far as Hermit's Python tells (not that
  f-string: the CaP-Agent0 Evolver asks the engine's own validator).
- No other statement at the top level: it would run before every program.
- Fixed: `.hermit/`, `exports.yaml`, `interface.py`, `README.md`.
