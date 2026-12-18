"""One comparison of an answer with its reference by Math-Verify, in a process of its own (grade.equal starts it with a
time limit and kills it past that): {"given", "reference"} as JSON on stdin, {"equal": true|false|null} on stdout (null: comparison unfinished). Both are
read as LaTeX, and only as LaTeX: Math-Verify's other extractor reads a plain expression with sympy's parse_expr, which
evaluates Python, and the answer is the model's text. Math-Verify's own timeouts apply here, in this process's main
thread; an answer whose arithmetic never returns (a tower of powers) is what grade.equal's limit is for."""
from __future__ import annotations

from dataclasses import replace
import json
import logging
import re
import sys


# Math-Verify's units option removes arbitrary trailing text, including alternatives
# and scale factors. Strip only standalone measurement labels from a numeric answer.
UNIT = re.compile(
    r"(?:mm|cm|m|km|mg|g|kg|ml|L|ft|in|lb|mph|miles?|inches|inch|feet|foot|yards?|"
    r"(?:centi|milli|kilo)?met(?:er|re)s?|seconds?|minutes?|hours?|days?|years?|"
    r"degrees?|dollars?|cents?|units?)"
)


# Protect text and styled variables from symbolic simplification. Only a narrower
# set of wrappers on standalone numbers denotes an optional measurement label.
LABEL = r"\\(?:text[a-z]*|[mh]box|math[a-z]+)\s*\{"
NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+|\\(?:d|t)?frac\{[+-]?[0-9]+\}\{[0-9]+\})"
MEASUREMENT = re.compile(
    rf"(?P<number>{NUMBER})"
    r"(?:\s*\\(?:text|mathrm|mbox)\s*\{\s*([A-Za-z]+)\s*\}|"
    r"(?:\s+|(?=[A-Za-z]{2}))([A-Za-z]+))"
    r"(?:\s*\^\s*(?:\{\s*([+-]?[0-9]+)\s*\}|([+-]?[0-9]+)))?"
)


# Keep rates intact even if neither side has a standalone unit. For instance,
# simplifying both zero products first would make 0 km/h match 0 cm/s.
RATE_UNIT = r"[A-Za-z]+(?:\s*\^\s*(?:[+-]?[0-9]+|\{\s*[+-]?[0-9]+\s*\}))?"
MULTIPLY = r"(?:\\cdot|\\times|[*·×])"
UNIT_PRODUCT = re.compile(
    rf"(?P<factors>{RATE_UNIT}(?:(?:\s*{MULTIPLY}\s*|\s+){RATE_UNIT})*)"
    r"(?:\s*(?:\\right\s*)?[\])}])*"
)
RATE = re.compile(
    rf"{RATE_UNIT}\s*(?:/|\\div|\\per\b)\s*{RATE_UNIT}(?![A-Za-z])"
    rf"|\\[dt]?frac\s*\{{\s*{RATE_UNIT}\s*\}}\s*\{{\s*{RATE_UNIT}\s*\}}"
)


def compare(given: str, reference: str) -> bool | None:
    from math_verify import LatexExtractionConfig, parse, verify
    from math_verify.errors import TimeoutException
    from sympy import And, Equality

    # Bare words can parse as products of letters, and equations can lose their left side.
    def untext(value):
        return re.sub(r"^\\text\{([^{}]*)\}$", r"\1", value).strip()

    word = untext(reference)
    if re.fullmatch(r"[A-Za-z]+(?: +[A-Za-z]+)*", word) and len(word) > 1:
        return untext(given) == word

    # The LaTeX parser keeps only the left side of an approximation.
    if re.search(r"\\(?:approx[a-z]*|simeq|cong|sim|asymp)(?![a-zA-Z])|[≈≃≅≊≋≒≓∼≍]|~=", given + " " + reference):
        return given.strip() == reference.strip()

    # Reject extra equalities before parsing can collapse a chain like 8=9=8 to 8.
    if given.count("=") > max(1, reference.count("=")):
        return False

    logging.getLogger("math_verify").setLevel(logging.ERROR)

    def zero_measurement(value):
        # Use the same decimal and fraction grammar as measurement extraction.
        # Only inspect the adjacent factor, never a later term across + or -.
        product = re.match(r"(?:[a-zA-Z]\s*=\s*)?(" + NUMBER
                           + rf")(?P<space>\s*)(?P<operator>{MULTIPLY}\s*)?"
                           + r"(?:\\left\s*)?(?P<group>[\s({\[]*)", value)
        if not product:
            return False
        numerator = product[1].partition("}")[0]
        if re.search(r"[1-9]", numerator):
            return False
        tail = value[product.end():]
        if RATE.match(tail):
            return True
        # A grouped label or a product of units (km h^{-1}) can also vanish.
        # Require a complete suffix, leaving later arithmetic and variables alone.
        units = UNIT_PRODUCT.fullmatch(tail)
        if not units:
            return False
        factors = re.sub(MULTIPLY, " ", units["factors"])
        words = re.findall(r"[A-Za-z]+", factors)
        if any(len(word) > 1 for word in words):
            return True
        # Parentheses alone do not turn 0*(m) into a measurement.
        # Keep variable products such as 0x*m out of the unit grammar.
        if not all(UNIT.fullmatch(w) or w in ("s", "h") for w in words):
            return False
        if "[" in product["group"]:
            return True
        if len(words) > 1:
            # Inverse time denotes a rate even after an explicit multiplication.
            if re.search(r"[sh]\s*\^\s*\{?\s*-", factors):
                return True
            if not re.search(MULTIPLY, units["factors"]):
                return True
            return bool(product["space"] and not product["operator"])
        return bool(product["group"].strip() and not product["operator"] and UNIT.fullmatch(words[0]))

    def normalize(text):
        # Normalize percent units before Math-Verify can drop them as trailing text.
        text = re.sub(r"\b(?:per(?:[-~\s]|\\[,;:! ])*cent(?:age)?|pct)\b", "%", text, flags=re.I)
        text = re.sub(r"\\(?:q?quad\b|[,;:! ])|~", " ", text).strip()
        if "%" in text:
            text = re.sub(r"\{\s*(\{\s*\\?%\s*\})\s*\}", r"\1", text)
            text = re.sub(r"\\(?:text[a-z]*|math[a-z]*|mbox)\s*\{\s*\\?%\.?\s*\}", "%", text)
            text = re.sub(r"%\s*\\text\{\s*(?:\.|per year)\s*\}$", "%", text)

        # Keep the label and power until we know whether both answers specify a unit.
        # Unwrap a grouped numeric atom only, never braces inside a fraction.
        grouped = re.match(rf"(\{{+)\s*({NUMBER})\s*(\}}+)", text)
        if grouped and len(grouped[1]) == len(grouped[3]):
            candidate = grouped[2] + text[grouped.end():]
            if (grouped.end() == len(text) or MEASUREMENT.fullmatch(candidate) or RATE.search(candidate)
                    or zero_measurement(candidate)):
                text = candidate
        match = MEASUREMENT.fullmatch(text)
        if match and UNIT.fullmatch(match[2] or match[3]):
            power = match[4] or match[5] or "1"
            digits = power.lstrip("+-0") or "0"
            sign = "-" if power.startswith("-") and digits != "0" else ""
            return match["number"], (match[2] or match[3], sign + digits)
        return text, None

    given, given_unit = normalize(given)
    reference, reference_unit = normalize(reference)
    if given_unit and reference_unit and given_unit != reference_unit:
        return False

    if given_unit or reference_unit:
        # Dropping a label is safe only when the other side is a bare number.
        # An unparsed compound unit can disappear in a product with zero.
        if not all(re.fullmatch(NUMBER, value) for value in (given, reference)):
            return False

    # Unrecognized text may contain another answer. Parsing it as a product can turn it into zero.
    # Do not let a zero factor erase plain words, grouped units or compound
    # measurements. Keep normal arithmetic and simple assignments available.
    scalar = re.fullmatch(NUMBER, reference) or re.fullmatch(NUMBER, given)

    def has_label(value):
        if re.search(LABEL, value) or re.search(r"\b(?:or|and)\b", value, re.I) or zero_measurement(value):
            return True
        if not scalar:
            return False
        # A single variable followed by an operator can cancel to a number.
        # Keep plain words and standalone labels out of symbolic simplification.
        prefix = re.match(r"(?:[a-zA-Z]\s*=\s*)?" + NUMBER + r"[\s{(]*([A-Za-z]+)", value)
        return prefix and (len(prefix[1]) > 1 or not re.match(r"\s*[-+^*/]", value[prefix.end():]))

    if has_label(given) or has_label(reference):
        return given == reference

    def extract(text):
        config = LatexExtractionConfig()
        config = replace(config, normalization_config=replace(config.normalization_config, units=False))
        # A parser failure can leave only a string fallback, even after a memory error.
        values = parse("$" + text + "$", extraction_config=[config],
                       fallback_mode="no_fallback", raise_on_error=True)
        if not values:
            return None
        # Evaluate the scale before comparing an integer percentage to a number.
        return values[0].doit() if "%" in text else values[0]

    try:
        gold, pred = extract(reference), extract(given)
        if gold is None or pred is None:
            return None
        # LaTeX relations such as \equiv can also parse as equalities.
        if isinstance(pred, And) and pred.has(Equality) and not isinstance(gold, And):
            return False
        if isinstance(pred, Equality) and not isinstance(gold, Equality):
            if "=" not in given or not pred.lhs.is_Symbol or pred.lhs in pred.rhs.free_symbols:
                return False
        return bool(verify(gold, pred, raise_on_error=True))
    except (TimeoutException, MemoryError, ValueError, TypeError, ArithmeticError):
        return None


if __name__ == "__main__":
    try:                                # a bound on memory too, on Linux (macOS does not apply it): a power tower's digits would
                                        # fill it, and several judges compare at once
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    except (ImportError, ValueError, OSError):
        pass
    pair = json.loads(sys.stdin.read())
    try:
        result = compare(pair["given"], pair["reference"])
    except MemoryError:                 # past the bound: not comparable, as past the time limit
        result = None
    print(json.dumps({"equal": result}))
