### This workspace

- The repository you improve is `{adapter}/solver/`; its contract is `{adapter}/README.md`. Change only `solver/`:
  `README.md`, `exports.yaml` and `.hermit/` are fixed, and a candidate that changes them, or whose modules break
  the harness's program rules, is rejected before it is scored. The `check_spec` tool runs that check.
- `bin/bundle <file>` (in every simulator workspace below) writes the repository as the one program the harness runs
  and names any rule it breaks; it also warns about what bundles but fails when it runs.
- The policy is scored once per instance, on the simulator, by running the bundled program; nothing you run while
  editing is scored.

### The robot environment

{reaas}
