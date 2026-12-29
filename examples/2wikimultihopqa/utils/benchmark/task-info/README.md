# 2WikiMultiHopQA
The agent gets a question and the original shuffled Wikipedia paragraphs. It has one reply and no tools.
Improve ADAPTER.md to help find supporting sentences, follow relations and make comparisons. The judge
scores the final answer by normalized exact match with aliases. Feedback on training questions includes
the reference answer and supporting sentences. Only the answer goes inside `<answer>...</answer>`.
