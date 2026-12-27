"""ChartQA and DocVQA task conversion, split boundaries and scoring.
One-pixel PNGs and tiny labelled records exercise the generated verifier without Docker.
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import zlib

import pytest

from hermit.harbor.dataset import index

from examples.harbor_benchmarks.adapters import chartqa, document_qa, docvqa
from examples.harbor_benchmarks.adapters.document_qa.verify import anls, relaxed_accuracy


def image(color: int) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, color]))) + chunk(b"IEND", b""))


class TestVisionTasks:
    @pytest.fixture(autouse=True)
    def workspace(self, tmp_path):
        self.root = tmp_path
        self.dest = self.root / "tasks"
        self.dest.mkdir()

    def chart(self, split, color, kind="human"):
        folder = self.root / "ChartQA Dataset" / split
        (folder / "png").mkdir(parents=True, exist_ok=True)
        (folder / "png" / "plot.png").write_bytes(image(color))
        row = dict(query="Which segment?", label="Private's Answer", imgname="plot.png")
        (folder / f"{split}_{kind}.json").write_text(json.dumps([row]))

    def doc(self, split, docs):
        folder = self.root / split
        folder.mkdir(exist_ok=True)
        rows = []
        for number, doc in docs:
            filename = f"doc-{number}.png"
            (folder / filename).write_bytes(image(number))
            rows.append(dict(image=filename, questionId=number, docId=doc,
                             question="Which region?", answers=["South", "North"]))
        (folder / f"{split}_v1.0.json").write_text(json.dumps({"data": rows}))

    def grade(self, name, response=None):
        task = self.dest / name
        answer = self.root / f"{name}.answer"
        if response is not None:
            answer.write_text(response, encoding="utf-8")
        logs = self.root / "logs"
        subprocess.run([sys.executable, "-I", str(task / "tests/verify.py"), str(answer), str(logs)],
                       check=True)
        return float((logs / "reward.txt").read_text())

    def test_chartqa_scores_both_sources_without_exposing_references(self):
        self.chart("val", 1)
        self.chart("val", 1, "augmented")
        splits = chartqa.prepare(self.root, self.dest)
        assert splits["val"] == ["chartqa-val-human-000000", "chartqa-val-augmented-000000"]
        task = self.dest / splits["val"][0]
        assert (task / "environment/image.png").read_bytes() == image(1)
        for filename in ("instruction.md", "task.toml", "environment/question.txt", "environment/Dockerfile"):
            assert "Private's Answer" not in (task / filename).read_text()
        public = index(self.dest)
        assert len(public) == 2 and "Private's Answer" not in json.dumps(public)
        assert all(row["network"] == {"agent": "no-network", "verifier": "no-network"} for row in public)
        assert self.grade(splits["val"][1], "Private's Answer") == 1
        assert self.grade(task.name) == 0
        assert self.grade(task.name, "PRIVATE'S ANSWER\n") == 1
        assert self.grade(task.name, "incorrect") == 0
        assert "Private" not in (self.root / "logs/feedback.txt").read_text()

    def test_chartqa_smoke_keeps_splits_and_limits_all_tasks(self):
        for i, split in enumerate(("train", "val", "test")):
            self.chart(split, i)
            self.chart(split, i, "augmented")
        splits = chartqa.prepare(self.root, self.dest, limit=3)
        assert [len(splits[s]) for s in ("train", "val", "test")] == [1, 1, 1]

    def test_chartqa_rejects_duplicate_image_across_splits(self):
        self.chart("val", 5)
        self.chart("test", 5)
        with pytest.raises(ValueError):
            chartqa.prepare(self.root, self.dest)

    def test_chartqa_preserves_only_the_known_release_overlap(self, monkeypatch):
        # Official train/png/4877.png and test/png/4258.png have the same bytes.
        fp = "d12338b845535639852314a86e861d56944ac79305799591a49b08dd3ccda9cf"
        ids = ["chartqa-train-human-000100", "chartqa-test-human-000060"]

        def questions(folder, split, kind):
            for name in ids:
                if name.startswith(f"chartqa-{split}-{kind}-"):
                    yield document_qa.Question(name, "Q", folder, ["A"], split, kind)

        monkeypatch.setattr(chartqa, "questions", questions)
        monkeypatch.setattr(document_qa, "write_task", lambda *args: fp)
        assert chartqa.prepare(self.root, self.dest) == {"train": ids[:1], "val": [], "test": ids[1:]}
        ids.append("chartqa-train-human-000102")
        with pytest.raises(ValueError, match="Image shared"):
            chartqa.prepare(self.root, self.dest)
        ids.pop()
        fp = "0" * 64
        with pytest.raises(ValueError, match="Image shared"):
            chartqa.prepare(self.root, self.dest)

    def test_docvqa_keeps_pages_of_a_document_together_and_accepts_alternative_answers(self):
        self.doc("train", [(1, 20), (2, 20), (3, 30)])
        self.doc("val", [(4, 40)])
        splits = docvqa.prepare(self.root, self.dest)
        assert splits["test"] == ["docvqa-4"]
        assert splits["val"] and splits["train"]
        assert any({"docvqa-1", "docvqa-2"}.issubset(s) for s in splits.values())
        assert self.grade("docvqa-4", "north") == 1
        assert self.grade("docvqa-4", "soutx") == pytest.approx(0.8)

    def test_docvqa_rejects_unlabelled_examples(self):
        self.doc("val", [(4, 40)])
        index = self.root / "val/val_v1.0.json"
        records = json.loads(index.read_text())
        records["data"][0]["answers"] = []
        index.write_text(json.dumps(records))
        with pytest.raises(ValueError):
            docvqa.prepare(self.root, self.dest)

    def test_docvqa_rejects_out_of_bounds_image(self):
        self.doc("train", [(1, 2)])
        index = self.root / "train/train_v1.0.json"
        index.write_text(index.read_text().replace("doc-1.png", "../outside"))
        with pytest.raises(ValueError):
            docvqa.prepare(self.root, self.dest)

    def test_chartqa_tolerates_five_percent_relative_error_for_nonzero_numbers(self):
        for ref, answer, expected in (("100", "105", 1), ("100", "106", 0), ("25%", "0.25", 1),
                                      ("1", "1.05", 1), ("1", "0.95", 1), ("100%", "105%", 1),
                                      ("1", "1.0500000001", 0), ("1", "0.9499999999", 0),
                                      ("-10", "-10.5", 1), ("0", "0.0", 0), ("0", "0", 1),
                                      ("10", "_10", 0), ("10", "1__0", 0), ("10", "1_0", 1),
                                      ("0", "0.001", 0), ("ABC", "aBc", 1), ("9", "NaN", 0)):
            assert relaxed_accuracy(ref, answer) == expected, (ref, answer)

    def test_docvqa_requires_a_normalized_distance_below_one_half(self):
        assert anls("abc", "ABC") == 1
        assert anls("ab", "ac") == 0
        assert anls("xyz", "") == 0
        assert anls("abc", "ab") == pytest.approx(2 / 3)
        assert anls("abcd", "abcde") == pytest.approx(0.8)

    def test_docvqa_excludes_every_training_page_of_a_held_out_document(self):
        self.doc("train", [(1, 10), (2, 10), (3, 20), (4, 30)])
        self.doc("val", [(5, 10), (6, 40)])
        population = {}
        splits = docvqa.prepare(self.root, self.dest, population=population)
        assert population == {"train": 4, "excluded": 2, "holdout": 2}
        assert splits["test"] == ["docvqa-5", "docvqa-6"]
        assert set(splits["train"] + splits["val"]) == {"docvqa-3", "docvqa-4"}
        assert len(splits["val"]) == 1
        assert {p.name for p in self.dest.iterdir()} == set(sum(splits.values(), []))
