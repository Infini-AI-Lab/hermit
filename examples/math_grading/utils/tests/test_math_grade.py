"""The math benchmarks' grading (examples/math_grading/utils/grade.py and math_compare.py): the answer is the reply's
last complete `\\boxed{}`; it is right when Math-Verify, run in a process of its own, finds it equal to the reference,
read by its LaTeX extractor alone (never sympy's parse_expr, on the model's text); a comparison past its time limit is
killed and scored 0, and none holds another judge; a reply without an answer is fed back with the agent's own
reason. Uses Math-Verify itself and injects resource failures at its parser and verifier."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("math_verify", reason="python -m pip install -r examples/math_grading/requirements.txt")

UTILS = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"math_grading_{name}", UTILS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


grade, compare = load("grade"), load("math_compare")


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


@pytest.mark.parametrize("given, reference, right", [
    ("070", "70", True),
    ("71", "70", False),
    ("0.5", "\\frac{1}{2}", True),
    ("(3,\\pi/2)", "\\left( 3, \\frac{\\pi}{2} \\right)", True),
])
def test_math_verify_compares_values_in_a_process_of_its_own(given, reference, right):
    assert grade.equal(given, reference) is right


def test_only_math_verifys_latex_extractor_reads_the_models_answer(monkeypatch):
    """Math-Verify's default extractors include one that reads a plain expression with sympy's parse_expr, which runs
    Python; the model's text is compared with the LaTeX extractor alone."""
    import math_verify
    from math_verify import LatexExtractionConfig
    seen, parse = [], math_verify.parse

    def spy(text, **kwargs):
        seen.append(kwargs.get("extraction_config"))
        return parse(text, **kwargs)
    monkeypatch.setattr(math_verify, "parse", spy)
    assert compare.compare("070", "70") is True
    assert len(seen) == 2 and all(c is not None and [type(x) for x in c] == [LatexExtractionConfig] for c in seen)


def test_an_answer_whose_arithmetic_never_ends_holds_no_other_judge():
    """A tower of powers keeps big-integer arithmetic running, which in a judging thread would hold the GIL for every
    other thread and, with Math-Verify's timeouts off there (signal.alarm needs the main thread), never return. In its
    own process Math-Verify's timeouts work: it scores 0 while another comparison goes on."""
    with ThreadPoolExecutor(2) as pool:
        stuck = pool.submit(grade.score, {"id": "t"}, SimpleNamespace(output={"answer": "10^{10^{10}}"}), {"t": {"answer": "70"}}, {"t"})
        assert pool.submit(grade.equal, "070", "70").result(timeout=30) is True
        assert stuck.result(timeout=grade.COMPARE_TIMEOUT_S + 10)["score"] == 0.0


def test_a_comparison_past_its_time_limit_is_killed_and_scores_0(monkeypatch):
    monkeypatch.setattr(grade, "COMPARE_TIMEOUT_S", 0)  # expire immediately, independent of machine speed
    started = time.time()
    result = grade.score({"id": "t"}, SimpleNamespace(output={"answer": "70"}), {"t": {"answer": "70"}}, {"t"})
    assert result["score"] == 0.0 and result["compared"] is False and "70" in result["feedback"]
    assert time.time() - started < 5


def test_the_feedback_names_the_reference_and_why_there_was_no_answer():
    answers = {"t": {"answer": "70"}}
    out = lambda text, **extra: SimpleNamespace(output={**grade.answer(text, {}), **extra})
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
    assert not imported & {"math_verify", "sympy", "latex2sympy2_extended"} and imported <= set(sys.stdlib_module_names)


def test_the_comparisons_answer_is_its_last_line(monkeypatch):
    """A library in the comparison's process may print before it (ANTLR's runtime warns of a version mismatch on
    stdout); the answer is the last line."""
    printed = SimpleNamespace(returncode=0, stdout="ANTLR runtime and generated code versions disagree\n"
                                                   '{"equal": true}\n', stderr="")
    monkeypatch.setattr(grade.subprocess, "run", lambda *a, **k: printed)
    assert grade.equal("070", "70") is True


def test_a_broken_math_verify_installation_stops_the_judge_at_load_time(monkeypatch):
    monkeypatch.setattr(grade, "equal", lambda *args: False)
    with pytest.raises(ImportError, match="requirements.txt"):
        grade.require()


@pytest.mark.parametrize("compared", [False, None])
def test_held_out_feedback_never_includes_the_reference(monkeypatch, compared):
    monkeypatch.setattr(grade, "equal", lambda *args: compared)
    for given in ("", "guess"):
        result = grade.score({"id": "t"}, SimpleNamespace(output={"answer": given}),
                             {"t": {"answer": "private-marker"}}, set())
        assert "private-marker" not in str(result)
        assert result["score"] == 0


def test_an_incomplete_outer_box_does_not_hide_a_complete_inner_box():
    assert grade.last_boxed(r"\boxed{outer \boxed{inner}" + r"\boxed{" * 10000) == "inner"


@pytest.mark.parametrize("given, reference, right", [
    (r"8\%", "8", False),
    ("8", "8%", False),
    (r"8\%", "0.08", True),
    (r"8\text{\%}", "8", False),
    (r"8\text{\%}", "0.08", True),
    ("8 percent", "8", False),
    ("x=9=8", "x=8", False),
    ("x=x+1", "x+1", False),
    ("9=8", "8", False),
    ("8=9=8", "8", False),
    (r"9\equiv 8", "8", False),
    (r"x\equiv 9\equiv 8", "x=8", False),
    ("x=8", "8", True),
    ("on", "no", False),
    ("east", "seat", False),
    ("east", r"\text{east}", True),
])
def test_percentages_equations_and_words_keep_their_meaning(given, reference, right):
    assert compare.compare(given, reference) is right


@pytest.mark.parametrize("given", [
    r"8\mbox{\%}", r"8\textbf{\%}", r"8\textrm{\%}", r"8\textnormal{\%}",
    r"8\,\%", r"8\text{\,\%}", r"8\text{ per cent}", r"8\text{ percent.}",
    r"8\text{per-cent}", r"8\text{per\ cent}", r"8\text{per~cent}", r"8\text{per\,cent}",
    r"8\%\text{.}", r"8\%\text{ per year}", r"8\text{{\%}}", r"8\mbox{{\%}}",
])
def test_formatted_percentages_keep_their_scale(given):
    assert compare.compare(given, "8") is False
    assert compare.compare(given, "0.08") is True
    assert compare.compare("0.08", given) is True


def test_unrecognized_percent_formatting_cannot_turn_into_an_integer():
    assert compare.compare(r"8\textbf{\text{\%}}", "8") is not True
    assert compare.compare(r"8\text{{{\%}}}", "8") is not True


@pytest.mark.parametrize("stage", [
    "math_verify.parser.extract_target_from_pred", "math_verify.parser.parse_latex_cached", "math_verify.grader.sympy_expr_eq",
])
@pytest.mark.parametrize("error", ["timeout", "memory"])
def test_an_internal_limit_is_reported_as_an_unfinished_comparison(monkeypatch, stage, error):
    from math_verify.errors import TimeoutException

    def fail(*args, **kwargs):
        raise (TimeoutException if error == "timeout" else MemoryError)("private-marker")

    monkeypatch.setattr(stage, fail)
    monkeypatch.setattr(grade, "equal", compare.compare)
    result = grade.score({"id": "t"}, SimpleNamespace(output={"answer": "9"}), {"t": {"answer": "8"}}, set())
    assert result == {"score": 0.0, "answered": True, "compared": False,
                      "feedback": "comparison failed to parse or exceeded its time or memory limit"}


@pytest.mark.parametrize("suffix", [
    r"\text{ = 9}", r"\text{ or 9}", r"\text{ million}", r"\approx 1000", "≈1000",
    r"\quad\text{ or 9}", r"\qquad\text{ = 9}", r"\text{ or 9}\,", "~=1000",
    r"\mbox{ billion}", r"\mathrm{million}", r"\text{ million dollars}",
])
def test_a_numeric_prefix_alone_cannot_earn_credit(suffix):
    value = "8" + suffix
    assert compare.compare(value, "8") is not True
    assert compare.compare("8", value) is not True
    assert compare.compare("0" + suffix, "0") is not True


@pytest.mark.parametrize("value", [r"8\text{ cm}", r"8\text{ meters}", r"8\mathrm{kg}", r"8\text{ cm}^2"])
def test_common_measurement_units_can_still_follow_a_number(value):
    assert compare.compare(value, "8") is True
    assert compare.compare("8", value) is True


@pytest.mark.parametrize("value", [r"8\text{ million}", r"\pi\approx 3.14"])
def test_a_matching_complete_answer_with_a_label_or_approximation_gets_credit(value):
    assert compare.compare(value, value) is True


@pytest.mark.parametrize("given, reference", [
    (r"8\text{ cents}", r"8\text{ dollars}"), (r"8\text{ km}", r"8\text{ cm}"),
    (r"8\text{ cm}^2", r"8\text{ cm}"), ("8 km", "8 cm"), ("8km", "8cm"),
])
def test_two_explicit_units_must_agree(given, reference):
    assert compare.compare(given, reference) is False


def test_matching_units_allow_different_latex_formatting():
    assert compare.compare(r"8\,\mathrm{cm}^{2}", r"8\text{ cm}^2") is True


@pytest.mark.parametrize("suffix", [
    r"\quad\mathsf{ or 9}", r"\mathtt{ = 9}", r"\hbox{ or 9}\,", r"\mathnormal{ or 9}",
])
def test_zero_cannot_absorb_an_alternative_in_a_formatted_label(suffix):
    assert compare.compare("0" + suffix, "0") is False
    assert compare.compare("0", "0" + suffix) is False


@pytest.mark.parametrize("given, reference", [
    ("0 cm^4", "0 cm"), ("0 cm^{-1}", "0 cm"), ("0 cm ^ { 2 }", "0 cm"),
    (r"0\mathsf{cm}", "0 km"), ("0 cm^2", "0 cm^3"),
])
def test_zero_does_not_hide_a_conflicting_measurement(given, reference):
    assert compare.compare(given, reference) is False
    assert compare.compare(reference, given) is False


def test_matching_measurements_keep_their_power_across_spacing_and_braces():
    assert compare.compare(r"8\,\mathrm{cm} ^ { 4 }", "8 cm^4") is True


@pytest.mark.parametrize("value, reference", [
    ("{0} km", "0 cm"), ("{0} cm^3", "0 cm^2"), (r"0\,\frac{km}{h}", "0 cm"),
    ("8 ≃ 9", "8"), ("8 ≅ 9", "8"), ("0 ≃ 9", "0"), (r"8\simeq 9", "8"),
    (r"8\cong 9", "8"), (r"0\,\frac{km}{h}", "0"), ("{0} km", "{0} cm"),
])
def test_grouping_and_other_relations_cannot_hide_conflicts(value, reference):
    assert compare.compare(value, reference) is False
    assert compare.compare(reference, value) is False


@pytest.mark.parametrize("value", ["{0} cm", "{{0}} cm", "0", r"\frac{0}{2}"])
def test_grouped_numbers_and_fractions_can_match_a_measurement(value):
    assert compare.compare(value, "0 cm") is True


@pytest.mark.parametrize("value, reference, expected", [
    (r"8\approxeq 1000", "8", False), ("0 km/h", "0 cm/s", False), ("{0} km/h", "0", False),
    (r"0\frac{km}{h}", r"0\frac{cm}{s}", False), ("0 m/s^2", "0 m/s", False),
    ("{0} km/h", "0 km/h", True),
])
def test_approximate_relations_and_compound_units_keep_their_meaning(value, reference, expected):
    assert compare.compare(value, reference) is expected
    assert compare.compare(reference, value) is expected


@pytest.mark.parametrize("given, reference, expected", [
    ("2x/3", r"\frac{2x}{3}", True), ("2x/4", "x/2", True),
    (r"0\cdot\frac{km}{h}", "0", False), (r"0\times\frac{km}{h}", "0", False),
    (r"0(\frac{km}{h})", "0", False),
])
def test_rates_do_not_shadow_variable_division(given, reference, expected):
    assert compare.compare(given, reference) is expected
    assert compare.compare(reference, given) is expected


@pytest.mark.parametrize("given, reference, expected", [
    (r"0\frac{m}{s^2}", r"0\frac{m}{s^3}", False), ("0 km/hr", "0 cm/hr", False),
    (r"0\frac{m}{s^{2}}", r"0\frac{m}{s^{3}}", False),
    (r"\frac{x+1}{2}-\frac{x-1}{2}", "1", True),
])
def test_rate_powers_are_preserved_without_blocking_algebraic_cancellation(given, reference, expected):
    assert compare.compare(given, reference) is expected
    assert compare.compare(reference, given) is expected


@pytest.mark.parametrize("given, reference, expected", [
    (r"\frac{0}{2}\frac{km}{h}", "0", False),
    (r"\frac{0}{1} m/s", r"\frac{0}{1} cm/s", False),
    (r"0+\frac{x}{y}", r"\frac{x}{y}", True),
    (r"0+x/y", "x/y", True),
    ("0 [km/h]", "0 [cm/s]", False),
    (r"0\,[m/s^2]", r"0\,[m/s^3]", False),
])
def test_zero_coefficients_only_guard_rates_in_the_same_product(given, reference, expected):
    assert compare.compare(given, reference) is expected
    assert compare.compare(reference, given) is expected


@pytest.mark.parametrize("left, right", [
    ("0 [cm]", "0 [km]"), ("0 (km)", "0 (cm)"), ("0 km h^{-1}", "0 cm s^{-1}"),
    ("0 [km h^{-1}]", "0"), (r"0\cdot km h^{-1}", "0"), ("0 [m s^{-2}]", "0"),
    ("0 [unknown]", "0"), ("0 [kg m]", "0"), (r"0\cdot cm", r"0\cdot km"),
    (r"{0}\,[km h^{-1}]", "0"), (r"0\left[cm\right]", r"0\left[km\right]"),
])
def test_zero_cannot_erase_grouped_labels_or_compound_units(left, right):
    assert compare.compare(left, right) is False
    assert compare.compare(right, left) is False


@pytest.mark.parametrize("expression, scalar", [
    ("2x-2x+1", "1"), ("2x-2x", "0"), ("2x+3-2x", "3"),
    (r"2x-2x+\frac{1}{3}", r"\frac{1}{3}"), ("2x^2-2x^2+4", "4"),
    (r"0\cdot x", "0"), ("0*x*y", "0"), ("0*m", "0"), ("0*m^2", "0"), ("2*x-2*x+1", "1"),
])
def test_variable_terms_can_cancel_to_a_scalar(expression, scalar):
    assert compare.compare(expression, scalar) is True
    assert compare.compare(scalar, expression) is True
    assert compare.compare(expression + "+1", scalar) is False


def test_the_grading_process_preserves_units_and_allows_cancellation():
    assert grade.equal("0 [km h^{-1}]", "0") is False
    assert grade.equal("2x-2x+1", "1") is True


@pytest.mark.parametrize("separator", ["*", "·", "×", r"\cdot ", r"\times ", r"\,"])
def test_zero_preserves_compound_units_across_multiplication_signs(separator):
    for left, right in [
        (f"0 m^2{separator}kg", "0"),
        (f"0 m^2{separator}s^{{-2}}", "0"),
        (f"0 [km{separator}h^{{-1}}]", "0"),
        (f"0 [km{separator}h^{{-1}}]", f"0 [cm{separator}s^{{-1}}]"),
        (f"0 m{separator}s", "0"),
        (rf"0\cdot m{separator}s^{{-2}}", "0"),
        (f"0*(m{separator}s^{{-2}})", "0"),
    ]:
        assert compare.compare(left, right) is False
        assert compare.compare(right, left) is False


@pytest.mark.parametrize("factor", ["m", "g", "L", "x", "m^2", "m^{2}", "m*x", "x*m", "m x", "m+1"])
def test_parentheses_do_not_turn_explicit_variable_products_into_measurements(factor):
    for expression in (f"0*({factor})", rf"0\cdot ({factor})", rf"0\times\left({factor}\right)"):
        assert compare.compare(expression, "0") is True
        assert compare.compare("0", expression) is True
        assert compare.compare(expression, "1") is False


@pytest.mark.parametrize("expression, expected", [
    ("0*(m)", "0*m"), ("0*(m^2)", "0*m^2"), ("0*m*x", "0"), ("0*m*g", "0"),
    ("0m*x", "0"), ("0x*m", "0"), ("0 x*m", "0"), ("0 m*x", "0"), ("0m*g", "0"),
    ("0*(m^2)+5", "5"), ("0*m+2x-2x", "0"), ("2x/3-2x/3+5", "5"),
])
def test_algebraic_products_keep_their_value_across_grouping_and_cancellation(expression, expected):
    assert compare.compare(expression, expected) is True
    assert compare.compare(expected, expression) is True


def test_the_child_grader_distinguishes_an_explicit_variable_from_a_compound_unit():
    assert grade.equal(r"0 m^2\cdot kg", "0") is False
    assert grade.equal(r"0\cdot (m)", "0") is True
