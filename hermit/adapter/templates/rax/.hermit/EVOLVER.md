# RAX adapter: structure

The adapter is RAX's skill library (arXiv:2610.22496, §3.4; robot-agent-exploration/rax real/rainbow 36c926c,
`services/skill_library.py`), with the format RAX's merge enforces:

| path | what it is |
|---|---|
| `INDEX.md` | one table row per skill: `\| [slug](skills/slug/SKILL.md) \| status \| what it does \| when to use \|` |
| `skills/<slug>/SKILL.md` | frontmatter `name` (the folder), `description`, `status` (draft, verified or deprecated), `robot`, `entry`; sections When to use, Preconditions, Procedure, Code, Checks (with `### Perception checkpoints`), Failure modes, Evidence |
| `skills/<slug>/code/*.py` | the entry defines `main(ctx, ...)` returning `{ok, measured, why}` |
| `skills/<slug>/evidence/runs.jsonl` | one JSON object per run, with session, date, commit, outcome, unattended, conditions, checks, images |
| `skills/<slug>/evidence/images/` | jpg or png, at most 400 kB each; at least one per skill |

- `verified` needs at least 2 unattended successful runs with images. A skill is never deleted: it is set to
  `deprecated`, with why. A skill is at most 25 MB, and a file at most 2 MB.
- The `rax` Evolver writes the library only through RAX's merge of what the step's sessions merged; a learner that
  edits it by hand keeps to the same rules (`.hermit/check.py` runs RAX's checks on every skill).
- Fixed: `.hermit/`, `ADAPTER.md`, `README.md`, `exports.yaml`.
