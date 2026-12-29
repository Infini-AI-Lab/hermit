# Natural Questions
The agent sees the full tokenized page, candidate markers and a query. It has one reply and no tools.
Improve ADAPTER.md to help select the long candidate and minimal short answer spans, answer yes/no,
or abstain when the page lacks an answer. The final `<answer>...</answer>` holds JSON with both keys.
Each decision earns half a point, including correct nulls. Training feedback includes the annotated answer.
