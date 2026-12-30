# GameWorld

Each task is one of GameWorld's 170 tasks (34 browser games, five tasks each: arcade, platformer, puzzle, runner,
simulation), as SIGame's pinned catalog lists them. The acting agent is SIGame's developer: it writes
`policy/policy.py`, a program that receives the game's screen every 200 ms and returns the next input, and develops it
with up to eight submissions, each a fresh 60-second real-time game on the task's development seed.
The developer may see points displayed in the game. The host withholds the evaluator's verdict during play.

A task's record (learning_material/current/tasks/<id>.json) carries, under `pipeline_extra.task`:

- `program`: the session's final `policy/policy.py`, as its workspace held it at the end;
- `notes`: the session's `notes.md`.

`judge` carries `development_progress` and `development_success` (SIGame's metric: the best of the session's
submissions, on the development seed), `frozen_progress` and `frozen_games` (the last submitted program on unseen
seeds, one entry a game), `submissions`, and `score`, which is the frozen progress unless the run says otherwise (`scored`).

The record's trajectory directory holds the session's files (`files/`) and its session log. The games' frames are in
the session's workspace (`evidence/`), not in the record.
