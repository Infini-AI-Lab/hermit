# LIBERO with RAX

Each task is one LIBERO task of RAX's catalog (`libero_spatial_0`..`9`, `libero_object_*`, `libero_goal_*`,
`libero_10_*`) run as one RAX exploration session in code mode (robot-agent-exploration/rax libero-pro/native): a
Franka Panda in LIBERO's official environment, driven through RAX's MCP tools (`libero_step`, 7-D OSC_POSE delta rows
at 20 Hz; `libero_observe`, agentview and wrist RGB-D; `libero_pixel_to_position`; the episode and bundle tools). The
agent explores fresh seeded layouts, solves the task by hand, writes a controller (`code/<project>/controller.py`),
registers, rehearses and submits it; the judge plays the submitted bundle alone on the row's held-out formal layouts
(official LIBERO init states, or LIBERO-Pro's swap states) and scores the share of successful episodes (LIBERO's own
success check). The row's fields: `task`, `split`, `episodes`, `exploration_start`, `formal_collection`,
`formal_first`, `formal_episodes`, `score_label`.

A task's record (learning_material/current/tasks/<id>.json) carries, under `pipeline_extra.task`, the session's facts:
whether it submitted a bundle, its rehearsals, the exploration episodes it used, what its Gemini calls cost
(`gemini_usd`), and what it merged into its skill library (`library`: the bundle in the run's log, `library.json`). The
log (`trajectories/<id>/`) keeps the CLI's stream, the session's notes and code (`session/memory/`, `session/code/`) and
the library bundle.
