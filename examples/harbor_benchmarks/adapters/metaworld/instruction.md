Write /app/policy.py for the Meta-World Sawyer robot task ENV_NAME.
Define policy(obs) using only the Python 3.11 standard library, no file or network
access. The process restarts on every episode. You may retain state between steps.

obs is a 39-float list. It contains hand xyz, gripper opening, object 1 xyz and
quaternion, object 2 xyz and quaternion (zeros if absent), the previous 18
values, then the current goal xyz. Return a list of four numbers in [-1,1]
for relative x, y, z motion and gripper effort (+ closes and - opens).
Do not print to stdout. Try your policy on a practice episode with
`python /opt/sim.py practice`. The simulator is installed for API inspection.
Each new initial state allows 500 steps, counting a success if the environment
reports success at any step. Your score is the fraction of successful episodes.
