"""Original Natural Questions, complete document tokens and long-answer candidates.
Use one train shard (1,071 questions) for the 450-question draw and all seven dev shards.
"""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from reading_qa.prepare import cache, draw, fetch, write

URL = ("https://huggingface.co/datasets/google-research-datasets/natural_questions/resolve/"
       "e8103d566bef4154c2c12b17c6095ec5275840cc/default/")
TRAIN = "54d085c361f96b3f0cf13f1192d99bb332942e747ccc629bf96240a10e4fee76"
DEV = [
    "6566a5b9ac5dbe569f77cd7e565908a4194b538353d5dcd6243d7ea15e8e29fa",
    "b919537b9fb8bd4a2cfa3dd4e80d330efd699bae29f0b5d82dd52107949c71bb",
    "5563dcb73c204dc6e35cf74db9c6f66357eb7e546e4f5cbe4bbb6f625574f8db",
    "6eef9059390bd60620d304d666851e696420b1910f2121d31ebd8f9812d7cdd7",
    "e103d41d9821dda8edd5d2f1ee709953a1720d4aaeac08d0c3debfc598b429fb",
    "bcfb9bb030f08a999043f1cc68480e48ae7daccc813a0766a1db1ca00e35ac32",
    "4c82530fa32d129db257f12b1ffdd9f4db208083b701e4937ec5e0221d47e465",
]


def references(annotations: dict) -> dict:
    # NQ's two non-null votes are independent for long and short answers. The training
    # set only has one annotator. Every qualifying annotator's alternative is accepted.
    longs = [a["candidate_index"] for a in annotations["long_answer"] if a["candidate_index"] >= 0]
    shorts = []
    for yes_no, spans in zip(annotations["yes_no_answer"], annotations["short_answers"], strict=True):
        if yes_no != -1:
            shorts.append({0: "no", 1: "yes"}[yes_no])
        elif spans["start_token"]:
            pairs = zip(spans["start_token"], spans["end_token"], strict=True)
            # Repeated offsets inside one annotation count once. Keep each annotator's vote.
            shorts.append([list(pair) for pair in sorted(set(pairs))])
    votes = 1 if len(annotations["long_answer"]) == 1 else 2
    return {"long": sorted(set(longs)) if len(longs) >= votes else [],
            "short": shorts if len(shorts) >= votes else []}


def example(row: dict) -> tuple[str, str, dict]:
    tokens = row["document"]["tokens"]["token"]
    candidates = row["long_answer_candidates"]
    marked = list(tokens)
    bounds = zip(candidates["start_token"], candidates["end_token"], strict=True)
    for i, (start, end) in enumerate(bounds):
        marked[start] = f"[C{i}:{start}-{end}] " + marked[start]
    # The line numbers and candidate markers never count toward NQ token offsets.
    lines = [f"[{i}] " + " ".join(marked[i:i + 10]) for i in range(0, len(marked), 10)]
    prompt = "## Document\n\n" + "\n".join(lines) + "\n\n## Question\n\n" + row["question"]["text"]
    gold = references(row["annotations"])
    gold.update(num_candidates=len(candidates["start_token"]), num_tokens=len(tokens))
    return row["id"], prompt, gold


def rows(paths, full=False):
    import pyarrow.parquet as pq

    columns = ["id", "question.text"]
    if full:
        columns += ["document.tokens.token", "long_answer_candidates.start_token",
                    "long_answer_candidates.end_token", "annotations"]
    for path in paths:
        with pq.ParquetFile(path) as shard:
            for batch in shard.iter_batches(batch_size=32, columns=columns):
                yield from batch.to_pylist()


def main():
    folder = cache("natural_questions")
    train = [fetch(folder, URL + "train-00000-of-00287.parquet", TRAIN)]
    dev = [fetch(folder, URL + f"validation-{i:05}-of-00007.parquet", digest) for i, digest in enumerate(DEV)]
    splits = draw({r["id"]: r["question"]["text"] for r in rows(train)},
                  {r["id"]: r["question"]["text"] for r in rows(dev)})
    selected = set().union(*splits.values())
    write(HERE, splits, (example(r) for r in rows(train + dev, full=True) if r["id"] in selected))


if __name__ == "__main__":
    main()
