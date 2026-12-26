This adapter is a RATs skill library (`skills.json`): Code-as-Policy helper functions that RATs learned in play,
each with its docstring, the primitives it calls, its preconditions and effects, and how reliably it has worked
(`usage_count`, `success_count`, `tier`). RATs' planner reads it before it plans a task; entries marked
`"is_primitive": true` document the robot API itself. Prefer `verified` skills, treat `experimental` ones as
evidence from other tasks, and never call a `deprecated` one.
