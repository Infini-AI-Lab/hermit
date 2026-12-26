# MuSiQue-Ans

Multi-hop questions composed from two to four single-hop questions about Wikipedia. The agent gets a question with
twenty paragraphs, the two to four that support the answer among them and the others distractors, in one message (a few
questions have 17 to 19 paragraphs). It has no tools and answers in one reply, with the answer inside
`<answer>...</answer>`. Scoring is exact match with the reference answer or one of its aliases after normalisation
(lower case; punctuation, articles and extra spaces removed). The adapter's ADAPTER.md is given to the agent in its
system prompt, between a line on the task and the line on the answer's form.
