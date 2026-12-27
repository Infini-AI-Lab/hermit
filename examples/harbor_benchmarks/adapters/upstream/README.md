# Prepare OSWorld-Verified

Run these commands from `examples/harbor_benchmarks` after [setup](../../README.md#first-run-without-a-model).
Use a fresh destination for the checkout.

```bash
src=.local/osworld-verified
git clone --no-checkout --filter=blob:none https://github.com/xlang-ai/OSWorld.git "$src"
git -C "$src" sparse-checkout set evaluation_examples desktop_env/evaluators
git -C "$src" checkout --detach 824274da89357f35f0be3d2dcb5c1f568c0ebf80
.local/hermit-env/bin/python bench.py osworld --source "$src/evaluation_examples" --out build/osworld
.local/hermit-env/bin/python check.py build/osworld
```

[Harbor's adapter](https://github.com/harbor-framework/harbor/tree/3fec2719c2e0e4270e55d771df5898557eeba9c0/adapters/osworld)
does not implement every [Verified evaluator](https://github.com/xlang-ai/OSWorld/tree/824274da89357f35f0be3d2dcb5c1f568c0ebf80/desktop_env/evaluators)
or support every option used by this release. Keep both directories at their original
relative paths. A mirror of only the JSON files is insufficient. Conversion checks
the required modules, test suites and reference files against [pinned hashes](osworld.sha256)
and copies them only into the affected tasks' verifier directories. It defers the
optional OCR import for document metrics. Missing or modified inputs stop preparation.

The [guest bridge](desktop.py) records the UTC date on the host for the Calc age task.
The [verifier entry point](osworld_verified.py) uses the recorded date and handles Chrome
postprocessing in the order specified by the [official setup](https://github.com/xlang-ai/OSWorld/blob/824274da89357f35f0be3d2dcb5c1f568c0ebf80/desktop_env/controllers/setup.py).
Preparation needs no additional downloads once the checkout is available.
Running a task still requires KVM and access to the assets and services it uses.
