# RHO policy repository

This adapter is a robot policy written as a multi-file Python repository, `solver/`. It is deployed by running its
entry point once per episode, with no model in the loop: the repository is the whole policy. Only `solver/` may
change; this file, `exports.yaml` and `.hermit/` are fixed.

## The contract

- `solver/main.py` defines `run(task)`, the entry point. It is called once per episode with the episode's
  `get_task_context()`; `task.language` is the authoritative instruction. What it returns is kept as the program's
  result (informational only: the score is the benchmark's own success check, run after the program finishes).
- Every other `solver/**/*.py` is a module of the policy: shared helpers, task routines. `solver/**/*.md` files are
  notes kept with the repository; they are never run.
- The policy runs in ASPIRE's Code-as-Policy harness, which runs one program per episode. The modules are therefore
  bundled into one program (`.hermit/bundle.py`): every module in path order, `solver/main.py` last, then
  `result = run(get_task_context())`. The modules share that one namespace: a module calls another module's
  functions by name and never imports them, and no top-level name may be defined in two modules (a function, an
  import, or a name bound with `=`, `:=` or a `match` pattern), nor be a top-level loop's variable or `except ... as`
  name in a module other than the one defining it; changing a shared object (`REGISTRY[key] = ...`) or a `+=`
  defines nothing.
- Every module follows the harness's program rules: `import math` is the only import (without aliasing); no class,
  `with`, `global`, `nonlocal`, `del`, `async` or `from ... import`; no name or attribute that starts with `_`. The
  harness injects the perception, planning and motion tools and the constructors (`Pose`, `MotionStrategy`, ...) as
  globals; its API reference lists them. Of Python's builtins a program has only `Exception`, `ValueError`,
  `TypeError`, `abs`, `all`, `any`, `bool`, `dict`, `enumerate`, `float`, `int`, `len`, `list`, `max`, `min`, `print`,
  `range`, `reversed`, `round`, `set`, `sorted`, `str`, `sum`, `tuple` and `zip`.
- The policy sees the scene only through the tools: there is no file, network, simulator-state, reward or
  success-predicate access, and nothing of a run carries over to the next.

`python .hermit/bundle.py . program.py` writes the program and names any rule the repository breaks.
