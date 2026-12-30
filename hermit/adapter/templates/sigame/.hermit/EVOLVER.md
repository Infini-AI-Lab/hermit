# SIGame

Edit only policy/. The runner freezes the entire directory, including assets, for one real-time game.
The entry point is policy/policy.py with step(frame, state). The game service checks the bundle and executes
it in SIGame's policy container. A bad program costs one submission. Keep development notes outside the adapter.
