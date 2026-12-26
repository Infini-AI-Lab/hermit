# RATs skill library

The adapter of RATs (Zhang et al., "Playful Agentic Robot Learning", arXiv:2606.19419;
https://github.com/Playful-RATs/RATs): the skill library L that play builds and evaluation reads, and the rest of the
play-time state the next play iteration resumes from.

- `skills.json`: the library, in RATs' own SkillLibrary format (`skill_library/library.py`). It starts as RATs' LIBERO
  primitive library L0 (`skill_library/libero_skills.json` at 1fd2ef5, the twelve primitives of `FrankaLiberoApi`;
  see `.hermit/UPSTREAM.md`): play starts from no learned skill.
- `state/`: the failure memory M, the retry bank, the proposer's object-skill counts, one digest per play iteration
  (the proposer's task history), the curators' histories and the loop's counters, laid out as RATs' own output
  directory holds them. Internal: an evaluation never reads it.

The `rats` Evolver writes it; the RATs actor runs RATs' own loop on it. See docs/methods/rats.md.
