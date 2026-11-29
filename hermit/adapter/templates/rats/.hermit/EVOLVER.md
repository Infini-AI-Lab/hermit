# RATs adapter: structure

The adapter is RATs' skill library and the play-time state its next play iteration resumes from (arXiv:2606.19419,
Algorithm 1: the library L and the failure memory M that PROPOSE_TASK, RUN_TASK and UPDATE_MEMORY carry from one
iteration to the next).

| path | what it is |
|---|---|
| `skills.json` | the library L, RATs' SkillLibrary JSON: L0's primitives (documentation entries), then the learned skills, each with `code`, `description`, `api_primitives_used`, `preconditions`, `effects`, `dependent_skills`, `usage_count`, `success_count`, `tier` |
| `state/iteration_<n>.json` | play iteration n's digest: its task proposal, outcome, attempts, skills learned and, after a success, its last program (what RATs' `resume_from` replays into the proposer) |
| `state/failure_memory/` | the failure memory M: `episodes.json`, `lessons.json` |
| `state/retry_bank/items.json` | failed tasks worth retrying |
| `state/candidate_state/object_skill_counts.json` | the (object, skill) attempt counts the novelty score reads |
| `state/memory/` | the memory curator's and the skill curator's histories |
| `state/loop.json` | the counters a continuous RATs run keeps in memory (curation and skill-proposal cadence, the curator's rolling history, the bootstrap task's name, the failure memory's distillation counter) |
| `state/scene/` | the scene the last play iteration left: `scene.json` (its BDDL's name, the custom verifier RATs generated for it) and that BDDL, which the next iteration's process rebuilds |

- A learned skill defines `def <name>` at its top level and reaches only its arguments, the API functions and the other
  skills (`.hermit/check.py`); a primitive's `code` is comments only.
- `state/` is internal: an evaluation reads `skills.json` alone.
- Fixed: `.hermit/`, `ADAPTER.md`, `README.md`, `exports.yaml`.
