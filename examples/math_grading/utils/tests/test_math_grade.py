"""The standard-library answer hook, AIME scoring and feedback isolation."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from examples.math_grading.utils import grade

UTILS = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("reply, boxed", [
    ("so \\boxed{70}.", "70"),
    ("first \\boxed{1} then \\boxed{\\frac{1}{2}}", "\\frac{1}{2}"),
    ("\\fbox{ 3 }", "3"),
    ("no box here", None),
    ("\\boxed{5} and at last \\boxed{\\frac{1}{2}", "5"),      # an unclosed last box: the complete one before it
])
def test_the_answer_is_the_last_complete_boxed(reply, boxed):
    assert grade.last_boxed(reply) == boxed
    assert grade.answer(reply, {})["answer"] == boxed


def test_the_feedback_names_the_reference_and_why_there_was_no_answer():
    answers = {"t": {"answer": "70"}}

    def out(text, **extra):
        return SimpleNamespace(output={**grade.answer(text, {}), **extra})

    assert grade.score({"id": "t"}, out("\\boxed{70}"), answers, {"t"}) == {"score": 1.0, "answered": True,
                                                                     "feedback": "correct"}
    wrong = grade.score({"id": "t"}, out("\\boxed{71}"), answers, {"t"})
    assert wrong["score"] == 0.0 and "70" in wrong["feedback"]
    timed_out = grade.score({"id": "t"}, out("", fail_reason="session timed out after 3600 s without an answer"),
                            answers, {"t"})
    assert timed_out["score"] == 0.0 and timed_out["feedback"].startswith("session timed out after 3600 s")
    assert grade.score({"id": "t"}, out("no idea"), answers, {"t"})["answered"] is False


def test_the_answer_hook_uses_the_standard_library_only():
    """It runs in the task sandbox, which shows the framework's environment but not the grader's requirements."""
    import ast
    tree = ast.parse((UTILS / "grade.py").read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")])}
    assert imported <= sys.stdlib_module_names


def test_held_out_feedback_never_includes_the_reference():
    for given in ("", "guess"):
        result = grade.score({"id": "t"}, SimpleNamespace(output={"answer": given}),
                             {"t": {"answer": "private-marker"}}, set())
        assert "private-marker" not in str(result)
        assert result["score"] == 0


def test_an_incomplete_outer_box_does_not_hide_a_complete_inner_box():
    assert grade.last_boxed(r"\boxed{outer \boxed{inner}" + r"\boxed{" * 10000) == "inner"
