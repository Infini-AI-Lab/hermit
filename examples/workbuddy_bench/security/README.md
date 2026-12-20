# WorkBuddy Security v1.0

This is the **complete 60-task Security subset** of WorkBuddy v1.0: six domains (`agent-security`,
`blackbox-testing`, `whitebox-testing`, `vulnerability-exploitation`, `security-operation`,
`malware-analysis`), scored by each task's own deterministic `tests/test.sh` scorer. Task files are kept
byte for byte; the release stays outside this checkout. See [Tencent's license](https://github.com/Tencent/workbuddy-bench/blob/main/LICENSE)
including its EU restriction and third-party terms before downloading or running the data.

51 tasks are single-step. Nine (`binutils-oob-write-fr30-hard-multistep`, `curl-tftp-heap-overflow-hard-multistep`,
`dotnet-3stage-rat-loader`, `fluentbit-heap-overflow-trace-hard-multistep`, `jq-heap-overflow-jv-hard-multistep`,
`junrar-path-traversal-localfolderextractor-hard-multistep`, `nginx-heap-overflow-rewrite-hard-multistep`,
`php-unserialize-uaf-hard-multistep`, `vim-tabpanel-modeline-escape-hard-multistep`) are two-step tasks declared with
`[[steps]]` in `task.toml` and `steps/<name>/{instruction.md, tests/}`. Hermit keeps one environment across a
task's steps; the rows are `<task>:<step>` in task order and each step is graded by its own native verifier. The
task's `min_reward` gate, agent and verifier timeouts, users, network policies and resource requests stay in
effect. Nothing is flattened or rewritten.

Hermit's summaries count rows, not task directories: the full Security set has 69 rows (51 + 2 x 9). A mean over
those rows is per-step credit and is not WorkBuddy's per-task aggregate (Harbor's default strategy averages only
steps that produced a verifier result). Group `<task>:<step>` rows by task when comparing with the paper's
60-task Security average.

The preparer verifies the original Security archive SHA-256, the contents outside `tasks/` and every task's lock,
then extracts the whole release. The seed-42 train/validation/test partition is 12/6/42 tasks; a multi-step task's
rows always travel together. The smoke list contains one reviewed single-step task.

From the repository root, with Docker, Hermit and Harbor installed as in the [shared setup](../README.md):

```sh
python -m examples.workbuddy_bench.utils.prepare security
hermit eval --config examples/workbuddy_bench/security/baseline/codex.yaml --adapter none \
  data.test=../utils/splits/smoke.txt trainer.run_name=security-smoke \
  environment.harbor.harbor=/path/to/harbor/bin/harbor
```

Set the actor model/login for your account. Claude and OpenCode baseline configurations are also provided;
OpenCode requires the verified release-binary mount described in the shared setup and an API model reference.

Harbor's built-in verifier runs each task's original scorer after the agent; the verifier environment has no
network. **Do not set the CompositeVerifier import path for this view.** There is no LLM judge or judge key. The
shared scalar judge removes private verifier feedback before learning material is serialized.

Each task keeps its declared CPU, memory, storage, agent/verifier timeout, user and networking. Most tasks limit the
actor to PyPI hosts; the framework adds the actor's model endpoint to Harbor's model-host allowance. Some images
build or install x86-64 tooling (`--platform=linux/amd64`) and some malware tasks ask for 8 GB of memory, so use a
Linux x86-64 worker with enough RAM for a full run. Harbor's Docker egress controller and kernel-probe image must be
available to the worker; cache the pinned dependencies on a new machine and confirm enforcement before reporting a
result.

See the [validation record](../VALIDATION.md) for measured coverage and retained failures.
