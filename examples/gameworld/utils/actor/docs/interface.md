# GameWorld: the interface

Your workspace holds:

| Path | What it is |
|---|---|
| `TASK.md` | the task: its objective, the game's rules, its controls, and the actions the game accepts |
| `TOOLS.md` | the commands below |
| `.claude/skills/game-policy/SKILL.md` | the program's contract: `step(frame, state) -> (action, state)`, the action syntax, timing |
| `policy/policy.py`, `policy/assets/` | your program and its files; a neutral program that waits is there to start from |
| `INITIAL.json`, `evidence/initial/` | the first frame of the game, captured before you start |
| `bin/submit` | freezes `policy/` and plays one fresh 60-second game with it; prints the run's feedback |
| `bin/status` | the submits left and the output-token budget |

After a submit, `evidence/round-NN/` holds that game's frames (`frames/`, `frames.jsonl`), the inputs as sent and as
executed (`events.jsonl`), the frames your program actually received (`policy_observations.jsonl`) and
`feedback.json`; `versions/round-NN/policy/` is the program as it was frozen for that game. The feedback has no score
and no success flag: judge progress from the frames.

Your program runs on the host in its own container, without network or subprocesses, with numpy, OpenCV and Pillow.
The game never pauses: it keeps running while your program computes.

When you finish, your last submitted program is played again on games you have not seen.
