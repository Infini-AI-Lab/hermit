Read TASK.md, TOOLS.md and .claude/skills/game-policy/SKILL.md. Use INITIAL.json and the opening RGB
observation in evidence/initial/ to develop policy/policy.py. Each submission starts a fresh 60-second
real-time game with input scheduled every 200 ms, without pause. Inspect actual frames, events and timing,
measure latency and queue behavior, and improve your program. Read frames selectively. Keep analysis scripts
and notes in notes/ across turns. Prior versions are in versions/.

Only the host can run games. Do not inspect private files, game source, DOM or CDP. Official scores and success
flags are unavailable. All calls, including auxiliary and compaction calls, share one cumulative output budget.
Prioritize a working policy. End this turn with exactly SUBMIT to freeze policy/ and play one game, or FINISH
to end development and keep the last submitted version. There is no submit command inside this workspace.
