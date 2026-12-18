# ALFWorld TextWorld

Use the [ALFWorld TextWorld release](https://github.com/alfworld/alfworld/releases/download/0.4.0/json_2.1.2_tw-pddl.zip).
The tested archive has SHA-256 `eea90499df27b9cb3147d1d1927264146d38194b575e25f70a82875545742dcb`.
Unzip locally, then point the generator at `json_2.1.1/` or its parent. Preserve the
directory structure and the `game.tw-pddl` files. Check the upstream terms before
redistributing any generated tasks.

| Source | Hermit split | Official archive games |
|---|---|---:|
| train | train | 3,553 |
| valid_seen | val | 140 |
| valid_unseen | test | 134 |

`valid_train` is excluded. The mapping is a research protocol. Selecting an adapter on
`valid_seen` means that split cannot also serve as an independent evaluation.
The generator skips unsupported sliced or movable objects and unsolvable games. A limit
round-robins splits and caps the total. IDs hash the release path relative to `json_2.1.1`.

## Generate and check a sample

After running the example setup, run the following from `examples/harbor_benchmarks/`.
Use an unused output path. The limit selects one task from each split. The two
controls run the first training game in fresh Docker environments without a model.

```sh
.local/hermit-env/bin/python bench.py alfworld --source /path/to/json_2.1.1 \
    --limit 3 --out build/alfworld-sample
task=$(head -n 1 build/alfworld-sample/splits/train.txt)
.local/hermit-env/bin/python checks/rollout.py build/alfworld-sample "$task"
.local/hermit-env/bin/python checks/rollout.py build/alfworld-sample "$task" --negative
```

The official walkthrough should score 1. Submitting no actions should score 0.
Remove `--limit 3` and choose another output directory to prepare all eligible tasks.

## Trial protocol

One Harbor trial is one episode of at most 50 accepted actions. Shell agents call `alf` for the
initial observation and `alf "action"` for transitions. The task environment runs a TextWorld
service under the `episode` user. Run the agent as the configured `player` user so
it can access the local socket while the service controls the PDDL file and action log.
Running the agent as root would expose hidden state and allow edits to the log.
Keep the Docker entrypoint intact. The verifier starts in a separate container with no network
and replays the logged actions on a fresh instance, returning 1 only when TextWorld reports
a win. The optional upstream walkthrough lives in `solution/` for the Harbor oracle only.
The text interface gives admissible actions and deterministic object names.

## Native controls

From the Hermit repository root, the default tests exercise generation and replay
without downloading data or launching Docker. For the optional native test, use a
separate environment with pytest, `alfworld==0.4.2`, `textworld[pddl]==1.8.0`
and `fast-downward-textworld==20.6.4`. Source builds require a C/C++ toolchain.
On Linux ARM64, prefer the Docker controls above. The Dockerfile skips the
unrelated Inform 7 compiler installer that lacks a Linux ARM64 binary.

```sh
python -m pytest examples/harbor_benchmarks/utils/tests/test_sim.py -k alfworld
SIM_INTEGRATION=/path/to/json_2.1.1 python -m pytest examples/harbor_benchmarks/utils/tests/test_sim.py -k official_walkthrough
```

The native test checks one game per split, comparing the full walkthrough with a
truncated one. Only the Docker controls check socket access and artifact transfer.
