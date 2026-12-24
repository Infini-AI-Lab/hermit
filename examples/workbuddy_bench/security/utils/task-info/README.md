# WorkBuddy Security

Analyze the supplied binary, source tree, service, logs or artifacts and write the requested report, proof of
concept, detection rule or other deliverable. Follow each public task instruction's output paths and schema. Tasks
are isolated Harbor environments; task-native deterministic verifiers score the result after the agent stops.

This is the complete sixty-task Security v1.0 benchmark across agent security, blackbox testing, whitebox testing,
vulnerability exploitation, security operations and malware analysis. Nine tasks are multi-step: their steps run in
order in one environment, each with its own instruction and verifier, as declared in `task.toml` and `steps/`.
