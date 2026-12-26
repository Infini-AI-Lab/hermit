"""OSWorld's generated Calc evaluator with in-memory guest file fixtures."""
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock

from openpyxl import Workbook

TASK = "libreoffice_calc__357ef137-7eeb-4c80-a3bb-0951f26a8aff"


def check(bundle):
    sys.dont_write_bytecode = True
    tests = bundle.resolve() / "tasks" / TASK / "tests"
    sys.path.insert(0, str(tests))
    import verifier

    evaluator = json.loads((tests / "osworld_task.json").read_text())["evaluator"]
    target = evaluator["options"]["rules"][0]["props"]["value"]["ref"]
    for value, expected in [(target, 1.0), (target + 10, 0.0)]:
        with tempfile.TemporaryDirectory() as tmp:
            workbook = Workbook()
            workbook.active["E3"] = value
            buf = BytesIO()
            workbook.save(buf)
            guest = SimpleNamespace(cache_dir=tmp, controller=Mock(), action_history=["DONE"])
            guest.controller.get_file.return_value = buf.getvalue()
            score = verifier.evaluate(evaluator, guest)
            guest.controller.get_file.assert_called_once_with("/home/user/Multiply_Time_Number.xlsx")
            if score != expected:
                raise AssertionError((expected, score))
            print(f"{TASK} expected={expected} score={score}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
