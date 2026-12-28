Find the answer to the search query in the supplied Wikipedia document. Use only this document.

{context}

Each line starts with the zero-based index of its first document token. Each line has ten tokens except possibly the last. An HTML tag, including any attributes, is one token. [C7:120-158] marks candidate 7 spanning tokens 120 through 157. Line numbers and candidate markers are not tokens.

End with <answer>{"long":7,"short":[[132,134]]}</answer> using your own choices. The long answer is the candidate number of the passage, table or list answering the question. The short answer is a list of minimal [start,end) token spans (end excluded), or the string "yes" or "no". Set short to null when only a long answer is possible. If the document does not answer the question, return <answer>{"long":null,"short":null}</answer>.
