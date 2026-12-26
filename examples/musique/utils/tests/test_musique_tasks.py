"""MuSiQue's task set and judge (utils/benchmark/prepare.py, judge.py): training and validation questions come from the
training set and the test is the whole development set, no answer is marked in what the agent or a learner reads, and a
reply is scored as MuSiQue's official evaluator scores it. The questions are made up, and nothing is stood in for: no
model is called."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermit.common import load_callable
from hermit.config import Config
from hermit.task import Benchmark

UTILS = Path(__file__).resolve().parents[1]


def _row(tid, question, answers, support, **paragraphs):
    return {"id": tid, "question": question, "answer": answers[0], "answer_aliases": answers[1:],
            "question_decomposition": [{"id": i, "question": "#1 >> writer", "answer": "a step's answer"}
                                       for i in (1, 2)],
            "paragraphs": [{"idx": i, "title": title, "paragraph_text": text, "is_supporting": title in support}
                           for i, (title, text) in enumerate(paragraphs.items())]}


ROWS = {"q1": _row("q1", "Who wrote the film?", ["Ann Lee", "A. B. Lee"], ["Film", "Ann"], Film="A film. By Ann.",
                   Dog="A dog barks.", Ann="Ann is a writer."),
        "q2": _row("q2", "In which country is Goa?", ["India"], ["Goa"], Goa="In India.", Oslo="In Norway.")}
SPLITS = {"train": ["q1"], "val": ["q2"], "test": ["q2"]}


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def prepare():
    return _module("musique_prepare", UTILS / "benchmark" / "prepare.py")


@pytest.fixture
def bench(prepare, tmp_path):
    prepare.write(tmp_path, SPLITS, ROWS)
    return tmp_path


@pytest.fixture
def judged(bench):
    (bench / "judge.py").write_text((UTILS / "benchmark" / "judge.py").read_text())
    score = _module("musique_judge", bench / "judge.py").score
    return lambda tid, reply: score({"id": tid}, SimpleNamespace(output=reply))


def test_the_agent_and_the_learner_read_the_paragraphs_and_the_question_only(bench):
    view = load_callable(str(UTILS / "agent" / "musique_fields.py") + ":musique_task", UTILS)
    tasks = Benchmark.load(bench / "tasks", bench / "splits" / "train.txt").tasks
    assert view(tasks["q1"].given()) == {"id": "q1", "prompt": (
        "## Paragraphs\n\n### Film\nA film. By Ann.\n\n### Dog\nA dog barks.\n\n### Ann\nAnn is a writer.\n\n"
        "## Question\n\nWho wrote the film?")}
    given = json.dumps(tasks["q1"].given())                                 # before the view too
    assert "Lee" not in given and "support" not in given and "a step's answer" not in given
    answers = bench / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_training_and_validation_are_drawn_from_the_training_set_and_share_no_single_hop_question(prepare):
    """MuSiQue's questions reuse single-hop questions; a validation question sharing one with a training question would
    reward an instruction that memorised the training feedback (the answer and its paragraphs) on validation alone."""
    def row(i):                                    # every tenth question shares its hop 7 with others
        return {"question_decomposition": [{"id": 7 if i % 10 == 0 else 1000 + i}, {"id": 5000 + i}]}
    train, dev = {f"t{i}": row(i) for i in range(1000)}, [f"d{i}" for i in range(20)]
    splits = prepare.draw(train, dev)
    assert (len(splits["train"]), len(splits["val"]), splits["test"]) == (150, 300, dev)
    drawn = splits["train"] + splits["val"]
    assert len(set(drawn)) == 450 and set(drawn) <= set(train)
    used = set().union(*(prepare.hops(train[i]) for i in splits["train"]))
    assert 7 in used and not any(prepare.hops(train[i]) & used for i in splits["val"])
    # The questions themselves: another seed, or another order, is another benchmark
    assert splits["train"][:4] == ["t137", "t582", "t867", "t821"]
    assert splits["val"][:4] == ["t591", "t361", "t937", "t275"]
    with pytest.raises(SystemExit, match="share no single-hop question"):
        prepare.draw({f"t{i}": {"question_decomposition": [{"id": 7}]} for i in range(1000)}, dev)


def test_a_reply_is_scored_by_exact_match_after_normalisation(judged):
    right = judged("q1", "Ann wrote it. <answer>Bob</answer> No: <answer>the ann LEE.</answer>")     # the last tags
    assert (right["score"], right["f1"], right["tagged"], right["hops"]) == (1.0, 1.0, True, 2)
    named = judged("q1", "I will put it in <answer> tags.\n<answer>Ann Lee</answer>")     # the tag named, then used
    assert (named["score"], named["tagged"]) == (1.0, True)
    partial = judged("q1", "<answer>Ann</answer>")
    assert (partial["score"], partial["f1"]) == (0.0, pytest.approx(2 / 3))
    untagged = judged("q1", "It is in the first paragraph.\nAnn Lee\n")
    assert (untagged["score"], untagged["tagged"]) == (1.0, False)
    assert judged("q1", None)["score"] == judged("q1", "")["score"] == 0.0


def test_an_alias_counts_as_the_answer(judged):
    assert judged("q1", "<answer>A.B. Lee</answer>")["score"] == 0.0         # "ab lee" is not "b lee"
    assert judged("q1", "<answer>A. B. Lee</answer>")["score"] == 1.0
    assert judged("q1", "<answer>B Lee Smith</answer>")["f1"] == pytest.approx(0.8)      # the alias's, the better


def test_the_feedback_names_the_answer_and_shows_only_the_supporting_paragraphs(judged):
    feedback = judged("q1", "<answer>Bob</answer>")["feedback"]
    assert "'Bob' is incorrect. The correct answer is: Ann Lee." in feedback
    assert feedback.endswith("Film | A film. By Ann.\nAnn | Ann is a writer.")
    assert "is correct" in judged("q1", "<answer>Ann Lee</answer>")["feedback"]


def test_a_rerun_makes_a_looser_answer_file_private_again(tmp_path):
    """The answers are the one thing the agent and the learner must not read: a copy left world-readable is narrowed."""
    prepare = _module("musique_prepare_modes", UTILS / "benchmark" / "prepare.py")
    (tmp_path / ".private").mkdir(mode=0o755)
    (tmp_path / ".private" / "answers.jsonl").write_text("")
    (tmp_path / ".private" / "answers.jsonl").chmod(0o644)
    prepare.write(tmp_path, {name: [] for name in SPLITS}, {})
    answers = tmp_path / ".private" / "answers.jsonl"
    assert (answers.stat().st_mode & 0o777, answers.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_a_file_that_is_not_the_pinned_one_is_refused(prepare, tmp_path):
    (tmp_path / "data.jsonl").write_bytes(b"another revision")
    with pytest.raises(SystemExit, match="not the pinned file"):
        prepare.fetch(tmp_path, "data.jsonl", "0" * 64)


@pytest.mark.parametrize("name", ["run", "run_luna", "smoke", "smoke_luna"])
def test_each_config_shows_the_task_sandbox_its_prompt_file(name):
    """The `react` agent reads the prompt inside the task sandbox, and sends the path itself as the system message where
    it cannot see the file: the agent then answers without ever being asked for the tags."""
    config = Config.load(UTILS.parent / "gepa" / f"{name}.yaml")
    prompt = (config.base / config["agent"]["params"]["prompt"]).resolve()
    assert "{context}" in prompt.read_text() and "<answer>" in prompt.read_text()
    assert prompt in [(config.base / path).resolve() for path in config["environment"]["read"]]
