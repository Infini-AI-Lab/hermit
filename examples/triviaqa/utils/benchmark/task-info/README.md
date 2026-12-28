# TriviaQA Wikipedia
The agent gets a trivia question and its supplied Wikipedia articles in one message. It has one reply and
no tools. Improve ADAPTER.md to help find relevant passages and extract concise answers. The judge uses
normalized exact match over accepted aliases and human answers. Training feedback names the reference
answer. Only the answer goes inside `<answer>...</answer>`.
