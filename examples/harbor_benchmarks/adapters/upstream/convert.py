"""Run pinned upstream converters in their own Python, separate from Hermit."""
from __future__ import annotations

import argparse
import base64
import binascii
import json
from itertools import islice
from pathlib import Path
import pickletools
import re
import shutil
import sys
import tomllib
from unittest.mock import patch
import zlib

if __package__:
    from .osworld_verified import OS_REF, prepare_verified
else:
    from osworld_verified import OS_REF, prepare_verified

HARBOR_REF = "3fec2719c2e0e4270e55d771df5898557eeba9c0"


def check_id(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
        raise ValueError(f"invalid task identifier: {name!r}")
    return name


def read_rows(source):
    if source.suffix == ".parquet":
        import pyarrow.parquet as pq
        for batch in pq.ParquetFile(source).iter_batches(batch_size=8):
            yield from batch.to_pylist()
    else:
        files = sorted(source.glob("*.jsonl")) if source.is_dir() else [source]
        for path in files:
            with path.open() as f:
                for line in f:
                    if line.strip():
                        yield json.loads(line)


def swebench_multilingual(source, dest, limit):
    from swebench_multilingual import adapter
    rows = list(islice(read_rows(source), limit))
    if len({r["instance_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate instance_id")
    # Use the caller's frozen dataset instead of downloading a moving HEAD.
    with patch.object(adapter, "load_dataset", return_value={"test": rows}):
        converter = adapter.SWEBenchMultilingualAdapter(output_dir=dest)
    for row in rows:
        key = check_id(row["instance_id"])
        converter.generate_task(key, key)
        # Prevent shell evaluation of backticks inside the upstream Python parser.
        script = dest / key / "tests/test.sh"
        raw = script.read_text()
        if raw.count("cat > parser.py <<EOF") != 1:
            raise ValueError(f"{key}: upstream parser changed")
        raw = raw.replace("cat > parser.py <<EOF", "cat > parser.py <<'EOF'")
        # A parser install/import failure is not an incorrect solution.
        footer = "# ----------------------- Reward logging for Harbor"
        if footer not in raw:
            raise ValueError(f"{key}: upstream grading footer changed")
        raw = raw.replace(footer, """if ! grep -Fxq 'SWEBench Multilingual results ends here' "$LOG_FILE"; then
  echo 'SWE-bench grading did not finish' >&2
  exit 2
fi
printf 'Issue verification completed.\\n' > /logs/verifier/feedback.txt
""" + footer)
        script.write_text(raw)
        yield key, row["repo"].lower()


def check_private_cases(value, task_name):
    """Reject an invalid test set before Harbor can silently grade only public examples.

    The release encodes JSON as a single pickled string. Inspect its opcodes,
    never execute a dataset pickle on the host.
    """
    try:
        if isinstance(value, str) and not value.lstrip().startswith("["):
            raw = zlib.decompress(base64.b64decode(value))
            literals = []
            for opcode, arg, _ in pickletools.genops(raw):
                if opcode.name in {"PROTO", "FRAME", "MEMOIZE", "BINPUT", "LONG_BINPUT", "STOP"}:
                    continue
                if not opcode.name.endswith(("UNICODE", "UNICODE8", "BINBYTES", "BINBYTES8")):
                    raise ValueError(f"unexpected opcode {opcode.name}")
                literals.append(arg)
            value, = literals
        cases = json.loads(value) if isinstance(value, (str, bytes)) else value
        if not isinstance(cases, list) or not cases or not all(
            isinstance(c, dict) and isinstance(c.get("input"), str) and isinstance(c.get("output"), str)
            for c in cases
        ):
            raise ValueError("expected at least one input/output pair")
        return cases
    except (ValueError, binascii.Error, zlib.error, TypeError) as exc:
        raise ValueError(f"invalid private cases in {task_name}: {exc}") from exc


def restrict_lcb(task):
    # The upstream environment/tests/config.json includes the private cases.
    # The interactive checker only needs the public cases and function metadata.
    public = task / "environment/tests/config.json"
    full = json.loads((task / "tests/config.json").read_text())
    # Pass the checked literal list to Harbor. Its fallback decoder can
    # otherwise turn an unreadable pickle into an empty set of hidden tests.
    full["private_test_cases"] = check_private_cases(full.get("private_test_cases"), task.name)
    with (task / "tests/config.json").open("w") as stream:
        json.dump(full, stream)
    public.write_text(json.dumps({k: full[k] for k in ("public_test_cases", "metadata") if k in full}))
    # The upstream verifier mutates the submission when injecting imports.
    # Run it on an artifact copy, never in the agent's writable environment.
    import toml
    spec = task / "task.toml"
    cfg = tomllib.loads(spec.read_text())
    cfg["schema_version"] = "1.4"
    cfg["artifacts"] = ["/app/solution.py"]
    cfg["verifier"].update(environment_mode="separate", network_mode="no-network")
    spec.write_text(toml.dumps(cfg))
    script = task / "tests/test.sh"
    script.write_text("""#!/bin/bash
set -eu
mkdir -p /logs/verifier
if [[ ! -s /app/solution.py ]]; then
    echo 0 > /logs/verifier/reward.txt
    echo "Missing submission" > /logs/verifier/feedback.txt
    exit 0
fi
cd /tests
log=$(mktemp)
trap 'rm -f "$log"' EXIT
rc=0
python -u final_test.py > "$log" 2>&1 || rc=$?
if [[ $rc == 0 ]] && tail -1 "$log" | grep -q 'TASK PASSED: All [1-9][0-9]* tests passed!'; then
    echo 1 > /logs/verifier/reward.txt
    echo "All cases passed" > /logs/verifier/feedback.txt
elif [[ $rc == 1 ]] && tail -1 "$log" | grep -q 'TASK FAILED: [1-9][0-9]* out of'; then
    echo 0 > /logs/verifier/reward.txt
    echo "Submission failed" > /logs/verifier/feedback.txt
else
    echo "LiveCodeBench grading did not finish" >&2
    exit 2
fi
""")
    # No oracle comes with the lite dataset. An empty script is not a solution.
    (task / "solution/solve.sh").unlink()
    (task / "solution").rmdir()


def livecodebench(source, dest, limit):
    from adapter import LiveCodeBenchAdapter
    from run_adapter import _to_safe_task_id
    # Compressed private cases occupy several gigabytes in v6. Keep one row in
    # memory. Split by the actual contest date after the complete conversion.
    seen = set()
    for row in islice(read_rows(source), limit):
        key = check_id(_to_safe_task_id(row["question_id"]))
        if key in seen:
            raise ValueError(f"collision in LiveCodeBench ID {key}")
        seen.add(key)
        converter = LiveCodeBenchAdapter(task_dir=dest, dataset=[row], dataset_version_name="release_v6")
        converter.generate_task(row["question_id"], key)
        restrict_lcb(dest / key)
        yield key, str(row["contest_date"])[:10]


def stage_desktop_rewards(script):
    """Only publish the two OSWorld rewards after a successful verifier exit."""
    raw = script.read_text()
    if "set -euo pipefail" not in raw:
        raise ValueError("expected a fail-fast OSWorld verifier")
    for suffix in ("txt", "json"):
        path = f"/logs/verifier/reward.{suffix}"
        if raw.count(path) != 1:
            raise ValueError(f"unexpected OSWorld reward path: {path}")
        raw = raw.replace(path, path + ".pending")
        raw += f"\nmv {path}.pending {path}\n"
    script.write_text(raw)


def add_desktop(task):
    stage_desktop_rewards(task / "tests/test.sh")
    config = json.loads((task / "tests/osworld_task.json").read_text())
    bridge = task / "environment/desktop"
    (bridge / "tests").mkdir(parents=True)
    # Provide initialization steps only. The evaluator stays with the verifier.
    (bridge / "tests/osworld_task.json").write_text(json.dumps({
        k: config[k] for k in ("id", "instruction", "config", "proxy") if k in config
    }))
    shutil.copytree(task / "tests/osworld", bridge / "osworld")
    shutil.copyfile(Path(__file__).with_name("desktop.py"), bridge / "desktop.py")
    with (task / "environment/Dockerfile").open("a") as f:
        f.write("\nCOPY desktop /opt/desktop\n"
                "RUN printf '%s\\n' '#!/bin/sh' 'exec /opt/osworld-verifier/bin/python /opt/desktop/desktop.py \"$@\"' > /usr/local/bin/desktop && chmod +x /usr/local/bin/desktop\n")
    with (task / "instruction.md").open("a") as f:
        f.write("\nUse the desktop command to initialize the guest and view /logs/agent/desktop.png. "
                "Run desktop 'import pyautogui as pg; pg.click(100, 200)' with your chosen guest actions. "
                "Inspect the updated screenshot after each action. Only interact through this guest interface. "
                "Finish with desktop DONE or desktop FAIL.\n")


def osworld(source, dest, limit):
    from osworld.adapter import OsworldAdapter
    # An OSWorld evaluation_examples checkout or a small mirror with the same layout.
    adapter = OsworldAdapter(output_dir=dest, upstream_ref=OS_REF,
                             index_url=(source / "test_all.json").as_uri(),
                             examples_base_url=(source / "examples").as_uri())
    index = json.loads((source / "test_all.json").read_text())
    for domain, ids in index.items():
        check_id(domain)
        for key in ids:
            check_id(key)
    for task in adapter.run(limit=limit, download_oracle_solutions=False):
        add_desktop(task)
        prepare_verified(source.parent, task / "tests")
        yield task.name, task.name.split("__")[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name", choices=("swebench_multilingual", "livecodebench", "osworld"))
    parser.add_argument("root", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    base = args.root / "adapters" / args.name
    sys.path[:0] = [str(base / "src"), str(base)]
    groups = dict(globals()[args.name](args.source.resolve(), args.dest, args.limit))
    (args.dest.parent / "groups.json").write_text(json.dumps(groups, indent=2))
