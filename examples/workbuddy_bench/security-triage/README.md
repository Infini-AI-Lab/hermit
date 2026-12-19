# Reviewed Security triage view

This is **10 of the 60 Security v1.0 tasks**, covering incident-log investigation, forensic-summary analysis and
detection-rule generation. It is a separate, reviewed view, not a full Security baseline or a reproduction of the
paper's Security aggregate. The allowlist is in [prepare.py](../utils/prepare.py).

The preparer verifies the original Security archive SHA-256 and extracts only those task directories plus the
release metadata. The task lock checks every retained task's bytes. Other tasks are not indexed or executed.
The seed-42 2/1/7 train/validation/test partition belongs to this ten-task view. Task names that contain
`hard-multistep` are single-step in these tasks' actual configurations; no step sequence is flattened.

From the repository root, with Docker, Hermit and Harbor installed as in the [shared setup](../README.md):

```sh
python -m examples.workbuddy_bench.utils.prepare security-triage
hermit eval --config examples/workbuddy_bench/security-triage/baseline/codex.yaml --adapter none \
  data.test=../utils/splits/smoke.txt trainer.run_name=security-triage-smoke \
  environment.harbor.harbor=/path/to/harbor/bin/harbor
```

Set the actor model/login for your account. Claude and OpenCode baseline configurations are also provided;
OpenCode requires the verified release-binary mount described in the shared setup.

Harbor's built-in verifier runs each task's original `tests/test.sh` and scorer as root. It uploads the private
tests only after acting. **Do not set the CompositeVerifier import path for this view.** There is no LLM judge or
judge key. The shared scalar judge removes private verifier feedback before learning material is serialized.

The run keeps each task's declared CPU, memory, storage, agent timeout, verifier timeout and networking. Some
tasks restrict the actor to PyPI hosts; the framework adds the actor's model endpoint to Harbor's model-host
allowance. The verifier has no network. Do not replace these policies with public networking to make a run pass.

Harbor's Docker egress controller and kernel-probe image must be available to the worker. A timed-out image pull
can make its capability probe report that dynamic network control is unavailable. Cache the pinned dependencies
on a new machine and confirm enforcement before reporting a result. The recorded smoke scored 0.8144 on one
task; a separate zero-model-call check verified allowlisted access, blocked non-allowlisted access and `deny-all`.
See the [validation record](../VALIDATION.md) for coverage and retained setup failures.

The remainder of Security is outside this view. In particular, this contribution does not implement the release's
actual multi-step tasks or cryptographic-protection bypass tasks, and cannot close the entire Security request.
