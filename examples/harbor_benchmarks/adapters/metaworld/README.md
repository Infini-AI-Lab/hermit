# Meta-World code as policy

Run the generator from `examples/harbor_benchmarks/`. Use the bundled
[`adapters/metaworld/ml45.json`](ml45.json) or supply a JSON file of this form.

```json
[
  {"env": "reach-v3", "split": "train", "seeds": [1, 2]},
  {"env": "sweep-v3", "split": "val", "seeds": [42, 43]},
  {"env": "door-lock-v3", "split": "test", "seeds": [3, 4]}
]
```

Each task family occurs once. Seeds are distinct positive uint32 integers, up to 50 per
family. Seed 0 is reserved for practice. Limits apply across splits in round-robin order.
The bundled manifest follows the 45 development and five held-out family names from
[Meta-World ML45](https://metaworld.farama.org/benchmark/benchmark_descriptions/).
Five development families are reserved for validation, giving 40 train, 5 val and
5 test. We use **goal-observable** tasks with one submitted program per family and an
explicit fixed seed list. This custom protocol differs from the original ML45
few-shot, goal-hidden policy learning benchmark. Report the exact manifest used.
The bundled seeds are public, so treat them as reproducible evaluation conditions.

## Generate and check a sample

After running the example setup, use an unused output directory. These commands
generate all 50 tasks and run only `reach-v3` through Hermit and Harbor in Docker.
The first control moves toward the goal and should score 1. The second keeps the
hand stationary and should score 0. Neither uses a model.

```sh
.local/hermit-env/bin/python bench.py metaworld --source adapters/metaworld/ml45.json \
    --out build/metaworld-sample
.local/hermit-env/bin/python checks/rollout.py build/metaworld-sample metaworld-reach-v3
.local/hermit-env/bin/python checks/rollout.py build/metaworld-sample metaworld-reach-v3 --negative
```

## Trial protocol

The agent writes a Python `policy(obs)` function to `/app/policy.py`, limited to 128 KiB.
The function sees a 39-element list and returns four bounded controls. Only standard
library imports are supported. A temporary policy can be tested using
`python /opt/sim.py practice` inside the agent container. The image removes the package's
scripted reference policies. A separate Harbor container receives the submission at its
original path. It runs one new simulator and a fresh child process per seed, accepting a
success if any of 500 steps sets the simulator's success flag. Reward is the mean of
these binary successes. Malformed, stalled or crashed policies fail their episode.

Use a separate Linux Docker verifier container with networking disabled. The verifier
starts as root inside the container, protects `/tests`, and starts the submitted
Python program under UID and GID 65534 with no supplementary groups. The process
receives observations over stdin and emits controls over stdout. It executes arbitrary
Python, so keep credentials and host mounts out of the verifier. Reserve native runs
for trusted test controls. MuJoCo runs without rendering or GPU passthrough.

## Native controls

From the Hermit repository root, run the offline manifest and action checks.
The optional native test needs pytest and the simulator packages
`metaworld==3.1.2 gymnasium==1.4.0 numpy==2.4.6 packaging` in a compatible
Python environment. The Docker image uses Python 3.11.

```sh
python -m pytest examples/harbor_benchmarks/utils/tests/test_sim.py -k metaworld
SIM_INTEGRATION=1 python -m pytest examples/harbor_benchmarks/utils/tests/test_sim.py -k reaching_policy
```

The test compares a hand-written reach policy against a stationary one on two seeds.
The general task generator does not include oracle policies for all 50 environments.
