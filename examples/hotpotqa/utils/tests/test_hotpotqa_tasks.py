"""HotpotQA's task set and judge (utils/benchmark/prepare.py, judge.py): the questions are drawn as the GEPA paper's
artifact draws them, no answer is marked in what the agent or a learner reads, and a reply is scored as HotpotQA's
official evaluator scores it. The questions are made up, and nothing is stood in for: no model is called."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermit.common import load_callable
from hermit.config import Config
from hermit.task import Benchmark

UTILS = Path(__file__).resolve().parents[1]


def _row(tid, question, answer, support, **paragraphs):
    return {"id": tid, "question": question, "answer": answer, "type": "bridge",
            "supporting_facts": {"title": support, "sent_id": [0] * len(support)},
            "context": {"title": list(paragraphs), "sentences": list(paragraphs.values())}}


ROWS = {"q1": _row("q1", " Who wrote the film?", "Ann Lee", ["Film", "Ann"], Film=["A film.", " By Ann."],
                   Dog=["A dog barks."], Ann=["Ann is a writer."]),
        "q2": _row("q2", "Are both in Asia?", "yes", ["Goa"], Goa=["In India."], Oslo=["In Norway."])}
SPLITS = {"train": ["q1"], "val": ["q2"], "test": ["q2"]}


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def prepare():
    return _module("hotpotqa_prepare", UTILS / "benchmark" / "prepare.py")


@pytest.fixture
def bench(prepare, tmp_path):
    prepare.write(tmp_path, SPLITS, ROWS)
    return tmp_path


@pytest.fixture
def judged(bench):
    (bench / "judge.py").write_text((UTILS / "benchmark" / "judge.py").read_text())
    score = _module("hotpotqa_judge", bench / "judge.py").score
    return lambda tid, reply: score({"id": tid}, SimpleNamespace(output=reply))


def test_the_agent_and_the_learner_read_the_paragraphs_and_the_question_only(bench):
    view = load_callable(str(UTILS / "agent" / "hotpotqa_fields.py") + ":hotpotqa_task", UTILS)
    tasks = Benchmark.load(bench / "tasks", bench / "splits" / "train.txt").tasks
    assert view(tasks["q1"].given()) == {"id": "q1", "prompt": (
        "## Paragraphs\n\n### Film\nA film. By Ann.\n\n### Dog\nA dog barks.\n\n### Ann\nAnn is a writer.\n\n"
        "## Question\n\nWho wrote the film?")}
    given = json.dumps(tasks["q1"].given())                                 # before the view too
    assert "Ann Lee" not in given and "support" not in given and "bridge" not in given
    answers = bench / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_each_split_is_the_artifacts_draw_from_its_own_part_of_the_training_set(prepare):
    splits = prepare.draw([str(i) for i in range(1000)])
    assert {name: len(set(ids)) for name, ids in splits.items()} == {"train": 150, "val": 300, "test": 300}
    ranges = {"test": range(0, 400), "val": range(400, 800), "train": range(800, 1000)}   # the artifact's 40/40/20
    assert all(int(i) in ranges[name] for name, ids in splits.items() for i in ids)
    # What the artifact's trim_dataset (random.Random(), seed(1), sample) draws first from each part
    assert {name: ids[:4] for name, ids in splits.items()} == {
        "train": ["834", "945", "995", "816"], "val": ["468", "691", "791", "432"], "test": ["68", "291", "391", "32"]}


def test_a_reply_is_scored_by_exact_match_after_normalisation(judged):
    right = judged("q1", "Ann wrote it. <answer>Bob</answer> No: <answer>the ann LEE.</answer>")     # the last tags
    assert (right["score"], right["f1"], right["tagged"], right["type"]) == (1.0, 1.0, True, "bridge")
    named = judged("q1", "I will put it in <answer> tags.\n<answer>Ann Lee</answer>")     # the tag named, then used
    assert (named["score"], named["tagged"]) == (1.0, True)
    partial = judged("q1", "<answer>Ann</answer>")
    assert (partial["score"], partial["f1"]) == (0.0, pytest.approx(2 / 3))
    untagged = judged("q1", "It is in the first paragraph.\nAnn Lee\n")
    assert (untagged["score"], untagged["tagged"]) == (1.0, False)
    assert judged("q1", None)["score"] == judged("q1", "")["score"] == 0.0


def test_a_yes_or_no_answer_gets_no_partial_credit(judged):
    assert judged("q2", "<answer>Yes</answer>")["score"] == 1.0
    assert judged("q2", "<answer>yes both are</answer>")["f1"] == 0.0        # the official evaluator's rule
    assert judged("q1", "<answer>no</answer>")["f1"] == 0.0


def test_the_feedback_names_the_answer_and_shows_only_the_supporting_paragraphs(judged):
    feedback = judged("q1", "<answer>Bob</answer>")["feedback"]
    assert "'Bob' is incorrect. The correct answer is: Ann Lee." in feedback
    assert feedback.endswith("Film | A film. By Ann.\nAnn | Ann is a writer.")
    assert "is correct" in judged("q1", "<answer>Ann Lee</answer>")["feedback"]


def test_a_rerun_makes_a_looser_answer_file_private_again(tmp_path):
    """The answers are the one thing the agent and the learner must not read: a copy left world-readable is narrowed."""
    prepare = _module("hotpotqa_prepare_modes", UTILS / "benchmark" / "prepare.py")
    (tmp_path / ".private").mkdir(mode=0o755)
    (tmp_path / ".private" / "answers.jsonl").write_text("")
    (tmp_path / ".private" / "answers.jsonl").chmod(0o644)
    prepare.write(tmp_path, {name: [] for name in SPLITS}, {})
    answers = tmp_path / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_a_file_that_is_not_the_pinned_one_is_refused(prepare, tmp_path):
    (tmp_path / "data.parquet").write_bytes(b"another revision")
    with pytest.raises(SystemExit, match="not the pinned file"):
        prepare.fetch(tmp_path, "data.parquet", "0" * 64)


@pytest.mark.parametrize("name", ["run", "run_luna", "smoke", "smoke_luna"])
def test_each_config_shows_the_task_sandbox_its_prompt_file(name):
    """The `react` agent reads the prompt inside the task sandbox, and sends the path itself as the system message where
    it cannot see the file: the agent then answers without ever being asked for the tags."""
    config = Config.load(UTILS.parent / "gepa" / f"{name}.yaml")
    prompt = (config.base / config["agent"]["params"]["prompt"]).resolve()
    assert "{context}" in prompt.read_text() and "<answer>" in prompt.read_text()
    assert prompt in [(config.base / path).resolve() for path in config["environment"]["read"]]
