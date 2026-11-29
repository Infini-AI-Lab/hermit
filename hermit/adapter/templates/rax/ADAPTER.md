# The skill library

`skill-library/` in your workspace is a git clone of this robot's skill library, on your own session branch: the
skills earlier sessions (any task) learned on this robot. The copy of the library under `hermit/rax/` is only the
library as this session started; edit and commit in `skill-library/`. Paths in this section are relative to your
workspace.

After you read `TASK.md` and call `status`, read `skill-library/INDEX.md`: skills earlier sessions learned on this
robot, with code and evidence. Reuse the ones that match before inventing your own
([continual-learning](.agents/skills/continual-learning/SKILL.md)).

**Teach later sessions.** Put every reusable procedure that worked into the skill library as an executable, checked
skill with its evidence and images, or improve the library skill you used; commit on your branch and merge it with
`skill_library_merge`. Do this as soon as a skill is automated (as `draft`), again when it is verified, and always
before the session ends. Follow [continual-learning](.agents/skills/continual-learning/SKILL.md).

On this robot a skill's frames are under `runtime/autonomous_controller/runs/<run>/frames/`, and a run is unattended
when its code ran from start to end with no help from you, as in a rehearsal. A rehearsal and the formal evaluation
run your registered bundle in a sandbox that shows only the bundle's own directory and `api/runtime.py`, never
`skill-library/`: copy into the bundle what it uses of a library skill instead of importing it from there.
