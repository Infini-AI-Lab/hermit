"""One comparison of an answer with its reference by Math-Verify, in a process of its own (grade.equal starts it with a
time limit and kills it past that): {"given", "reference"} as JSON on stdin, {"equal": true|false|null} on stdout (null: comparison unfinished). Both are
read as LaTeX, and only as LaTeX: Math-Verify's other extractor reads a plain expression with sympy's parse_expr, which
evaluates Python, and the answer is the model's text. Math-Verify's own timeouts apply here, in this process's main
thread; an answer whose arithmetic never returns (a tower of powers) is what grade.equal's limit is for."""
from __future__ import annotations

import json
import logging
import re
import sys


def compare(given: str, reference: str) -> bool | None:
    from math_verify import LatexExtractionConfig, parse, verify
    from math_verify.errors import TimeoutException
    from sympy import Equality

    # Bare words can parse as products of letters, and equations can lose their left side.
    def untext(value):
        return re.sub(r"^\\text\{([^{}]*)\}$", r"\1", value).strip()

    word = untext(reference)
    if re.fullmatch(r"[A-Za-z]+(?: +[A-Za-z]+)*", word) and len(word) > 1:
        return untext(given) == word
    if given.count("=") > max(1, reference.count("=")):
        return False

    logging.getLogger("math_verify").setLevel(logging.ERROR)

    def extract(text):
        # Normalize percent units before Math-Verify can drop them as trailing text.
        text = re.sub(r"\b(?:percent(?:age)?|pct)\b", "%", text, flags=re.I)
        text = re.sub(r"\\(?:text|mathrm)\s*\{\s*\\?%\s*\}", "%", text)
        # A parser failure can leave only a string fallback, even after a memory error.
        values = parse("$" + text + "$", extraction_config=[LatexExtractionConfig()],
                       fallback_mode="no_fallback", raise_on_error=True)
        if not values:
            return None
        # Evaluate the scale before comparing an integer percentage to a number.
        return values[0].doit() if "%" in text else values[0]

    try:
        gold, pred = extract(reference), extract(given)
        if gold is None or pred is None:
            return None
        if "=" in given and "=" not in reference:
            if not isinstance(pred, Equality) or not pred.lhs.is_Symbol or pred.lhs in pred.rhs.free_symbols:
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
