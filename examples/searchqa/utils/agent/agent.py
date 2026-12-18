"""SearchQA as in the SkillOpt paper's direct chat (skillopt.envs.searchqa.rollout): one model call with no tools, the
answer inside <answer>...</answer>. The framework's `react` agent makes the call; what is SearchQA's own is the system
message, which SkillOpt's `_build_system` writes: the adapter's context under a "## Skill" heading, and neither heading
nor gap where there is none (`--adapter none`)."""
from __future__ import annotations

from skillopt.envs.searchqa.rollout import _build_system

from hermit.agent.acting.react import ReactAgent


class SearchQAAgent(ReactAgent):
    def system_prompt(self, task: dict, context: str) -> str:
        return _build_system(context)
