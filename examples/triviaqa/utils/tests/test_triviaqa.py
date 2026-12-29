"""A tiny RC archive exercises Wikipedia selection, filename casing, aliases and scoring."""
import io
import json
import tarfile
from types import SimpleNamespace
import zipfile

import pytest

from examples.reading_qa.prepare import write
from examples.triviaqa.utils.benchmark import judge, prepare


def test_only_the_linked_wikipedia_articles_are_shown_in_the_given_order(tmp_path, monkeypatch):
    row = {"QuestionId": "q", "Question": "Which country?", "Answer": {
        "Value": "New Zealand", "NormalizedAliases": ["new zealand"], "HumanAnswers": ["Aotearoa"]},
        "EntityPages": [{"Title": "North", "Filename": "A.txt"}, {"Title": "South", "Filename": "a.txt"}]}
    path = tmp_path / "rc.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        for name, text in [("evidence/web/A.txt", "web"), ("evidence/wikipedia/a.txt", "second"),
                           ("evidence/wikipedia/A.txt", "first"), ("qa/wikipedia-train.json", '{"Data":[]}'),
                           ("qa/wikipedia-dev.json", json.dumps({"Data": [row]}))]:
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
    with zipfile.ZipFile(io.BytesIO(), "w") as spool:
        train, dev = prepare.wikipedia(path, spool)
        assert not train
        tid, prompt, ref = prepare.example(dev["q"], spool)
    assert prompt == "## Wikipedia\n\n### North\nfirst\n\n### South\nsecond\n\n## Question\n\nWhich country?"
    write(tmp_path, {"test": [tid]}, [(tid, prompt, ref)])
    monkeypatch.setattr(judge, "__file__", str(tmp_path / "judge.py"))

    def score(text):
        return judge.score({"id": tid}, SimpleNamespace(output=text))

    assert score("<answer>the New-Zealand</answer>")["score"] == 1
    assert score("thinking\nNew_Zealand")["score"] == 1
    assert score("Aotearoa")["score"] == 1
    assert score("Zealand")["f1"] == pytest.approx(2 / 3)
    assert score("NewZealand")["score"] == 0
    assert score("New Zealand indeed")["feedback"] == "Incorrect."
    assert score("<answer></answer>")["score"] == 0
