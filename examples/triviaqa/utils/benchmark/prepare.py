"""Prepare TriviaQA v1.0 Wikipedia reading comprehension from the authors' RC archive."""
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from reading_qa.prepare import cache, draw, fetch, write

URL = "https://nlp.cs.washington.edu/triviaqa/data/triviaqa-rc.tar.gz"
SHA256 = "ef94fac6db0541e5bb5b27020d067a8b13b1c1ffc52717e836832e02aaed87b9"


def wikipedia(archive, pages):
    """The evidence precedes the questions. Spool only Wikipedia to disk, keyed by exact
    filename (including case and Unicode, even on case-insensitive filesystems)."""
    questions = {}
    with tarfile.open(archive, "r|gz", bufsize=32 * 1024, encoding="utf-8") as tar:
        for member in tar:
            tar.members.clear()  # avoid retaining hundreds of thousands of unrelated web entries
            if not member.isfile():
                continue
            if member.name in ("qa/wikipedia-train.json", "qa/wikipedia-dev.json"):
                rows = json.load(tar.extractfile(member))["Data"]
                questions[member.name] = {r["QuestionId"]: r for r in rows}
            elif member.name.startswith("evidence/wikipedia/"):
                pages.writestr(member.name.removeprefix("evidence/wikipedia/"), tar.extractfile(member).read())
    return questions["qa/wikipedia-train.json"], questions["qa/wikipedia-dev.json"]


def example(row: dict, pages: zipfile.ZipFile) -> tuple[str, str, dict]:
    documents = []
    for page in row["EntityPages"]:
        text = pages.read(page["Filename"]).decode("utf-8")
        documents.append(f"### {page['Title']}\n{text.strip()}")
    if not documents:
        raise ValueError(f"No evidence for {row['QuestionId']}")
    prompt = "## Wikipedia\n\n" + "\n\n".join(documents) + "\n\n## Question\n\n" + row["Question"]
    answer = row["Answer"]
    return row["QuestionId"], prompt, {"answer": answer["Value"],
                                       "answers": answer["NormalizedAliases"] + answer.get("HumanAnswers", [])}


def main():
    archive = fetch(cache("triviaqa"), URL, SHA256)
    with tempfile.TemporaryFile(dir=archive.parent) as spool, zipfile.ZipFile(spool, "w") as pages:
        train, dev = wikipedia(archive, pages)
        splits = draw({k: r["Question"] for k, r in train.items()}, {k: r["Question"] for k, r in dev.items()})
        rows = {**train, **dev}
        write(HERE, splits, (example(rows[tid], pages) for ids in splits.values() for tid in ids))


if __name__ == "__main__":
    main()
