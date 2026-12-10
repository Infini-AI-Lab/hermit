`skills.json` is copied without modification from Playful-RATs/RATs:
https://github.com/Playful-RATs/RATs/blob/1fd2ef56857cfde6d5d815fc49a9fe9b0a531beb/skill_library/libero_skills.json

It is the primitive library L0 that RATs' LIBERO play starts from (`scripts/run_rats.py` picks it for a LIBERO config
whose API is not a reduced one, as `env_configs/libero/rats_libero_play.yaml`'s `FrankaLiberoApi`): twelve
documentation entries of the robot API, no learned skill.

Upstream is licensed under Apache-2.0; see UPSTREAM_LICENSE.
