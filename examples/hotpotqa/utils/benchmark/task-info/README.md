# HotpotQA (distractor setting)

Multi-hop questions about Wikipedia. The agent gets a question with ten paragraphs, the two that hold the supporting
facts among them and the others distractors, in one message (a few questions have fewer paragraphs). It has no tools and
answers in one reply, with the answer inside `<answer>...</answer>`. Scoring is exact match with the reference answer
after normalisation (lower case; punctuation, articles and extra spaces removed). The adapter's ADAPTER.md is given to
the agent in its system prompt, between a line on the task and the line on the answer's form.
