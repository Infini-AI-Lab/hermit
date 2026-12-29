"""Prepare the April 2021 2WikiMultiHopQA release, including its Wikidata aliases."""
import json
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from reading_qa.prepare import cache, draw, fetch, write

URL = "https://dl.dropboxusercontent.com/s/ms2m13252h6xubs/data_ids_april7.zip"
SHA256 = "95df2bf56fdabe034e27aebc580e02264232203cf52552f9efe8a919e5529eef"


def example(row: dict, aliases: dict) -> tuple[str, str, dict]:
    paragraphs = "\n\n".join(f"### {title}\n{' '.join(sentences)}" for title, sentences in row["context"])
    prompt = f"## Paragraphs\n\n{paragraphs}\n\n## Question\n\n{row['question']}"
    support = {(title, i) for title, i in row["supporting_facts"]}
    sentences = [f"{title} | {s}" for title, paragraph in row["context"]
                 for i, s in enumerate(paragraph) if (title, i) in support]
    answers = [row["answer"], *aliases.get(row["answer_id"], [])]
    return row["_id"], prompt, {"answer": row["answer"], "answers": answers, "type": row["type"],
                                "support": "\n".join(sentences)}


def main():
    import ijson

    with zipfile.ZipFile(fetch(cache("2wikimultihopqa"), URL, SHA256)) as archive:
        def rows(name):
            with archive.open(name) as f:
                yield from ijson.items(f, "item")

        with archive.open("id_aliases.json") as f:
            aliases = {a["Q_id"]: a["aliases"] + a["demonyms"] for a in map(json.loads, f)}
        # Keep just the training questions in memory on the first pass.
        train = {r["_id"]: r["question"] for r in rows("train.json")}
        dev = {r["_id"]: r["question"] for r in rows("dev.json")}
        splits = draw(train, dev)
        selected = set().union(*splits.values())
        examples = (example(r, aliases) for name in ("train.json", "dev.json")
                    for r in rows(name) if r["_id"] in selected)
        write(HERE, splits, examples)


if __name__ == "__main__":
    main()
