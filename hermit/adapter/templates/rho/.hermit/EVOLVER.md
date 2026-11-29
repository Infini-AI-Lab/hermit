# RHO adapter: structure

The adapter is RHO's candidate (arXiv:2606.16458, §3): a multi-file policy repository, `solver/`, deployed by running
its entry point `solver/main.py: run(task)` once per episode with no model in the loop. Its contract is `README.md`.

| path | what it is |
|---|---|
| `solver/main.py` | the entry point, `run(task)`: called with the episode's `get_task_context()` |
| `solver/**/*.py` | the policy's other modules (helpers, task routines), bundled before `main.py` into one program |
| `solver/**/*.md` | notes kept with the repository, never run |

- The modules share one namespace (the bundled program's): call another module's function by name, never import it;
  no top-level name in two modules.
- Every module keeps the harness's program rules: only `import math`; no class, `with`, `global`, `nonlocal`, `del`,
  `async` or `from` import; no name or attribute starting with `_`.
- At most 64 files of at most 200,000 bytes each; the bundle at most 1,000,000 bytes.
- Fixed: `.hermit/`, `README.md`, `exports.yaml`. `.hermit/check.py` runs `.hermit/bundle.py`'s checks.
