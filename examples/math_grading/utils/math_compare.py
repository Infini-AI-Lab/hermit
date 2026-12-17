"""One comparison of an answer with its reference by Math-Verify, in a process of its own (grade.equal starts it with a
time limit and kills it past that): {"given", "reference"} as JSON on stdin, {"equal": true|false|null} on stdout (null: time or memory limit). Both are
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

    # Bare words can parse as products of letters, and equations can lose their left side.
    def untext(value):
        return re.sub(r"^\\text\{([^{}]*)\}$", r"\1", value).strip()

    word = untext(reference)
    if re.fullmatch(r"[A-Za-z]+(?: +[A-Za-z]+)*", word) and len(word) > 2:
        return untext(given) == word
    if "=" in given and "=" not in reference and not re.fullmatch(r"[A-Za-z]\s*=[^=]+", given):
        return False

    logging.getLogger("math_verify").setLevel(logging.ERROR)

    def extract(text):
        values = parse(f"${text}$", extraction_config=[LatexExtractionConfig()], raise_on_error=True)
        # Math-Verify 0.9 can compare an integer percentage as its unscaled numerator.
        if "%" in text:
            return [v if isinstance(v, str) else v.doit() for v in values]
        return values

    try:
        return bool(verify(extract(reference), extract(given), raise_on_error=True))
    except (TimeoutException, MemoryError):
        return None
    except (ValueError, TypeError, ArithmeticError):
        return False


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
