The evolving artifact is the policy repository `solver/`; its contract is the adapter's README.md. It is deployed by
running `run(task)` once per episode, with no model in the loop: the repository is the whole policy, and the
diagnostics you are shown are never shown to it.

- The runtime API: `docs/api-reference.md` in each simulator workspace lists the perception, grasping, motion and
  gripper primitives a program may call, and the program rules; the benchmark's page in `docs/` describes the scene,
  the robot and the frames. Read them before changing a routine.
- Read the task from the episode: `task.language` (the episode's `get_task_context()`) is the instruction. Route on
  what it asks, not on a task's name or number.
- Prefer closed-loop routines: after each primitive, observe again and check that the scene changed as intended (the
  object is in the gripper, the drawer is open), and retry or recover when it did not. A routine reports success only
  when the scene shows it.
- Integrity: never special-case a seed, an instance or a scene (a seed in the task's metadata is not for choosing
  behavior), and never read simulator state, rewards or success checks the API does not give. The same repository is
  scored on scenes it was never trained on.
