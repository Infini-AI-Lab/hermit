"""LiveMathBench's answer hook (utils/agent/answer.py), judge (utils/benchmark/judge.py) and metrics (utils/gpassk.py).
The hook takes the answer as OpenCompass's math_postprocess_v2 does (the last box, else the "final answer" sentence).
The judge is called as the run calls it, `score(task row, output)`, with a stand-in chat client at the model's edge
(`chat(messages, **kwargs) -> (message, usage)`, the shape hermit.agent.model.llm.ChatClient returns): the judge model
gets OpenCompass's judge prompt at temperature 0 with 8,192 tokens, and its last `\\boxed{yes}` is the score; an
empty extraction still reaches the judge, and a model call that fails raises (a failed judgement, not the agent's 0); its real client
uses an explicit vLLM reference, built without a call. G-Pass@k is checked against counts worked by hand, its thresholds
as integers past k = 24."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermit.agent.model.usage import Usage
from hermit.common import RunOutput
from hermit.config import Config
from hermit.trainer.rollout import run_one

UTILS = Path(__file__).resolve().parents[1]


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Model:
    """A judge model that answers with `reply` and keeps what it was sent."""

    def __init__(self, reply="", error=None, **metadata):
        self.metadata = metadata
        self.reply, self.error, self.calls = reply, error, []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.error:
            raise self.error
        message = {"role": "assistant", "content": self.reply, **self.metadata}
        return message, Usage(model="judge", input_tokens=50, output_tokens=7)


@pytest.fixture
def judge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(UTILS.parents[1]))
    (tmp_path / "judge.py").write_text((UTILS / "benchmark/judge.py").read_text())
    (tmp_path / "splits").mkdir()
    (tmp_path / "splits/train.txt").write_text("")
    (tmp_path / "splits/test.txt").write_text("q1\n")
    (tmp_path / ".private").mkdir()
    (tmp_path / ".private/answers.jsonl").write_text(json.dumps(
        {"id": "q1", "split": "test", "answer": "\\frac{1}{2}", "question": "What is 1/2?",
         "question_type": "Problem-Solving"}) + "\n")
    module = load(tmp_path / "judge.py", "livemathbench_judge")
    monkeypatch.setenv("LIVEMATHBENCH_JUDGE", "vllm/live-test")
    config = Config.load(UTILS.parent / "baseline/codex.yaml")
    module.score = module.build(config, None)
    module.client = module.score.keywords["model"][1]
    return module


HOOK = load(UTILS / "agent" / "answer.py", "livemathbench_answer")


def output(text):
    return SimpleNamespace(output=HOOK.answer(text, {}))


@pytest.mark.parametrize("reply, answer", [
    ("so \\boxed{0.5}", "0.5"),
    ("The answer is 0.5.", "0"),  # OpenCompass splits unboxed text at the first period.
    ("so \\boxed{{1,2}}", "1,2"),                                     # one pair of outer braces stripped
    ("We compute it. The final answer is $\\frac{1}{2}$. Done", "\\frac{1}{2}"),   # no box: the sentence
    ("It is 7. Then more", "Itis7"),                                    # neither: the first sentence, normalized
])
def test_the_answer_is_what_opencompass_takes_from_a_reply(reply, answer):
    assert HOOK.answer(reply, {})["answer"] == answer


def test_the_judge_models_yes_is_the_score_and_it_reads_opencompasss_prompt(judge, monkeypatch):
    model = Model("The two agree. \\boxed{yes}")
    monkeypatch.setattr(judge.client, "chat", model.chat)
    result = judge.score({"id": "q1"}, output("... so \\boxed{0.5}"))
    assert result["score"] == 1.0 and result["feedback"] == "correct" and result["judge_verdict"] == "yes"
    assert result["judge_tokens"] == 57 and result["judge_model"] == "vllm/live-test"
    messages, kwargs = model.calls[0]
    assert messages == [{"role": "user", "content": judge.JUDGE_PROMPT.format(
        question="What is 1/2?", gold_answer="\\frac{1}{2}", answer="0.5")}]
    assert (kwargs["temperature"], kwargs["max_tokens"]) == (0.0, 8192)


@pytest.mark.parametrize("reply", ["\\boxed{no}", "I cannot tell.", "\\boxed{yes} at first, then \\boxed{no}"])
def test_anything_but_a_last_boxed_yes_scores_zero_without_disclosing_the_reference(judge, monkeypatch, reply):
    monkeypatch.setattr(judge.client, "chat", Model(reply).chat)
    result = judge.score({"id": "q1"}, output("\\boxed{0.4}"))
    assert result["score"] == 0.0 and "\\frac{1}{2}" not in result["feedback"]


def test_an_empty_extraction_still_reaches_the_judge(judge, monkeypatch):
    model = Model("\\boxed{no}")
    monkeypatch.setattr(judge.client, "chat", model.chat)
    assert judge.score({"id": "q1"}, output(""))["score"] == 0.0 and len(model.calls) == 1


def test_an_explicit_vllm_reference_uses_the_local_server(judge):
    client = judge.client
    assert client.base_url.rstrip("/") == "http://127.0.0.1:8000/v1" and client.model == "live-test"


def test_a_judge_call_that_fails_raises_rather_than_scoring(judge, monkeypatch):
    monkeypatch.setattr(judge.client, "chat", Model(error=RuntimeError("endpoint down")).chat)
    with pytest.raises(RuntimeError, match="judge request failed") as error:
        judge.score({"id": "q1"}, output("\\boxed{0.5}"))
    assert "endpoint down" not in str(error.value)


def test_interrupted_yes_replies_are_failed_attempts_not_invalid_verdicts(judge, monkeypatch, tmp_path):
    gpassk = load(UTILS / "gpassk.py", "livemathbench_gpassk")
    rows = []
    for metadata in [{}, {"finish_reason": "stop"}, {"finish_reason": "length"},
                     {"finish_reason": "content_filter"}, {"finish_reason": "tool_calls"},
                     {"finish_reason": "function_call"}, {"tool_calls": [{"id": "private-marker"}]}]:
        model = Model(r"private-marker \boxed{yes}", **metadata)
        monkeypatch.setattr(judge.client, "chat", model.chat)
        row = run_one({"id": "q1"}, None, lambda *_: RunOutput(output={"answer": "submission"}), judge.score)
        assert "private-marker" not in str(row)
        rows.append(dict(row, repeat=len(rows) + 1))
    assert [r["status"] for r in rows] == ["ok"] * 2 + ["judge_error"] * 5
    assert [r["judge"]["score"] for r in rows] == [1, 1, 0, 0, 0, 0, 0]
    (tmp_path / "results.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (tmp_path / "summary.json").write_text(json.dumps(
        {"tasks": 1, "repeats": 7, "errors": 5, "mean_score": 2 / 7}))
    result = gpassk.report(tmp_path, 4)
    assert result["failed_attempts"] == 5 and result["invalid_verdicts"] == 0


def test_g_pass_at_k_matches_counts_worked_by_hand():
    gpassk = load(UTILS / "gpassk.py", "livemathbench_gpassk")
    got = gpassk.metrics([(4, 4), (4, 0), (4, 2)], 4)     # all right, none right, two of four right
    assert got["G-Pass@4_0"] == pytest.approx(2 / 3)        # pass@4: any right
    assert got["G-Pass@4_0.5"] == pytest.approx(2 / 3)      # at least two of four
    assert got["G-Pass@4_0.75"] == pytest.approx(1 / 3)     # at least three
    assert got["mG-Pass@4"] == pytest.approx(1 / 3)         # (2/4)(G@4_3/4 + G@4_1)
    assert gpassk.g_pass(8, 4, 4, 4) == pytest.approx(1 / 70)     # all four right: C(4,4)/C(8,4)
    # k = 25: 14/25 as a float is past 0.56, ⌈0.56·25⌉ would be 15, not 14; the count is taken from integers
    assert gpassk.metrics([(25, 14)], 25)["mG-Pass@25"] == pytest.approx(
        2 / 25 * sum(gpassk.g_pass(25, 14, 25, i) for i in range(14, 26)))
    with pytest.raises(ValueError, match="at least k"):
        gpassk.metrics([(2, 1)], 4)


def test_report_requires_a_complete_eval_with_unique_scored_repeats(tmp_path):
    gpassk = load(UTILS / "gpassk.py", "livemathbench_gpassk")
    (tmp_path / "summary.json").write_text(json.dumps(
        {"tasks": 1, "repeats": 2, "errors": 1, "mean_score": 0.5}))
    rows = [{"id": "q", "repeat": 1, "status": "ok", "judge": {"score": 1.0, "extra": {"judge_verdict": "yes"}}},
            {"id": "q", "repeat": 2, "status": "judge_error", "judge": {"score": 0.0}}]

    def report(records, k=1):
        (tmp_path / "results.jsonl").write_text("\n".join(map(json.dumps, records)))
        return gpassk.report(tmp_path, k)

    assert report(rows, 2)["failed_attempts"] == 1
    for label in ("no", None):
        with pytest.raises(ValueError, match="verdict"):
            report([dict(rows[0], judge={"score": 1, "extra": {"judge_verdict": label}}), rows[1]])
    with pytest.raises(ValueError, match="positive"):
        report(rows, 0)
    with pytest.raises(ValueError, match="Incomplete"):
        report(rows[:1])
    with pytest.raises(ValueError, match="duplicate"):
        report([rows[0], rows[0]])
    with pytest.raises(KeyError):
        report([dict(rows[0], judge={}), rows[1]])
    with pytest.raises(ValueError, match="disagree"):
        report([dict(rows[0], judge={"score": 0}), rows[1]])


def test_invalid_verdicts_are_separate_from_wrong_answers_and_execution_errors(tmp_path):
    gpassk = load(UTILS / "gpassk.py", "livemathbench_gpassk")
    (tmp_path / "summary.json").write_text(json.dumps(
        {"tasks": 1, "repeats": 4, "errors": 1, "mean_score": 0.25}))
    rows = [{"id": "q", "repeat": i, "status": status,
             "judge": {"score": int(label == "yes"), "extra": {"judge_verdict": label}}}
            for i, (status, label) in enumerate(
                [("ok", "yes"), ("ok", "no"), ("ok", None), ("judge_error", None)], 1)]
    (tmp_path / "results.jsonl").write_text("\n".join(map(json.dumps, rows)))
    report = gpassk.report(tmp_path, 4)
    assert report["invalid_verdicts"] == 1
    assert report["failed_attempts"] == 1
    assert report["accuracy"] == 0.25 and report["G-Pass@4_0"] == 1
