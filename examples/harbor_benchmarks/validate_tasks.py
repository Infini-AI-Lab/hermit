"""Run under Harbor's interpreter, without installing Hermit into it."""
from pathlib import Path
import sys

from harbor.models.task.task import Task


def validate(root):
    for path in sorted(root.iterdir()):
        if not path.is_dir():
            raise ValueError(f"unexpected file in tasks: {path}")
        for required in ("instruction.md", "task.toml", "environment/Dockerfile", "tests/test.sh"):
            if not (path / required).is_file() or not (path / required).stat().st_size:
                raise ValueError(f"missing or empty {path / required}")
        Task(task_dir=path)


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
