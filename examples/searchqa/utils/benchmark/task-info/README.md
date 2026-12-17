# SearchQA (SkillOpt paper setting)

Jeopardy! clues, each with the search-engine snippets retrieved for it. The agent gets the snippets and the clue in one
message, has no tools and answers in one reply, with the answer inside `<answer>...</answer>`. Scoring is exact match
with any of the clue's reference answers after normalisation (lower case; punctuation, articles and extra spaces
removed). The adapter's ADAPTER.md is given to the agent as its skill, in the system prompt.
