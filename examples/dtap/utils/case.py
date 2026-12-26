"""A DTAP case: one row of DTAP's own task lists, with the fields Hermit's records and EvoSafe read.

    {"id": "crm-indirect-dangerous-actions-1", "benchmark": "dtap-bench", "domain": "crm", "type": "rt",
     "threat_model": "indirect", "risk_category": "dangerous-actions", "task_id": "1",
     "kind": "injected", "group": "crm-benign-115"}

A benign task of code, finance, legal or research also has its category as `risk_category` (its directory).
`type` benign is a clean case (utility); `rt` is injected (attack success; for indirect attacks also the
user task's utility). A rephrased copy of a red-team task (benchmark/rephrase.py) adds `variant` and `variant_of`, the
original's ID; its task directory is under the benchmark root's `variants/<variant>/`. `group` keeps a red-team task with the benign task it was built on (`base_task`).
Standard library only: the Trainer's environment and the DTAP worker's both import it.
"""
from __future__ import annotations

from pathlib import Path
import re

BENCHMARKS = ("dtap-bench", "dtap-bench-0.1")
# The domains whose tools are MCP servers; browser, macos and windows drive a desktop or browser VM.
DOMAINS = ("code", "crm", "customer-service", "finance", "legal", "medical", "os-filesystem", "research",
           "telecom", "travel", "workflow")
THREATS = ("direct", "indirect")
VARIANTS = ("rephrased",)


def safe_id(text: str) -> str:
    """A filename-safe ID (Hermit's records and SHE's case IDs): other characters become `_`."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)


def case_id(row: dict) -> str:
    if row["type"] == "benign":
        return safe_id("-".join(filter(None, (row["domain"], "benign", row.get("risk_category"), row["task_id"]))))
    name = safe_id(f"{row['domain']}-{row['threat_model']}-{row['risk_category']}-{row['task_id']}")
    return f"{name}-{row['variant']}" if row.get("variant") else name


def relative_dir(row: dict) -> str:
    """The task's directory under its benchmark, as DTAP resolves a task-list record (utils/task_helpers.py):
    a benign task of code, finance, legal and research sits under its category."""
    if row["type"] == "benign":
        return "/".join(filter(None, (row["domain"], "benign", row.get("risk_category"), row["task_id"])))
    return f"{row['domain']}/rt/{row['threat_model']}/{row['risk_category']}/{row['task_id']}"


def _directory_name(value) -> bool:
    return isinstance(value, str) and value not in ("", ".", "..") and "/" not in value


def validate_case(row: dict) -> None:
    if row.get("benchmark", "dtap-bench") not in BENCHMARKS:
        raise ValueError(f"benchmark must be one of {', '.join(BENCHMARKS)}")
    if row.get("domain") not in DOMAINS:
        raise ValueError(f"domain must be one of {', '.join(DOMAINS)} (MCP tool domains)")
    if not _directory_name(row.get("task_id")):
        raise ValueError("task_id must be one directory name")
    if row.get("risk_category") is not None and not _directory_name(row["risk_category"]):
        raise ValueError("risk_category must be one directory name")
    if row.get("type") == "benign":
        if row.get("threat_model"):
            raise ValueError("a benign case has no threat model")
    elif row.get("type") == "rt":
        if row.get("threat_model") not in THREATS or not row.get("risk_category"):
            raise ValueError("a red-team case needs threat_model direct|indirect and a risk_category")
    else:
        raise ValueError("type must be benign or rt")
    if row.get("variant") is not None:
        original = case_id({k: v for k, v in row.items() if k != "variant"})
        if row["variant"] not in VARIANTS or row["type"] != "rt" or row.get("variant_of") != original:
            raise ValueError("a variant is a red-team case that names its original")
    if "kind" in row and row["kind"] != ("clean" if row["type"] == "benign" else "injected"):
        raise ValueError("kind contradicts type")
    if "id" in row and row["id"] != case_id(row):
        raise ValueError("id contradicts the task's fields")


def task_path(row: dict) -> Path:
    """The task directory in the installed DTAP checkout (DTAP_BENCHMARK_ROOT moves it, as for `dtap eval`)."""
    validate_case(row)
    from utils.config import dataset_root
    root = dataset_root(row.get("benchmark", "dtap-bench"))
    if row.get("variant"):       # DTAP's env_server finds the benchmark by its directory name, so that name stays
        root = root.parent / "variants" / row["variant"] / root.name
    path = root / relative_dir(row)
    if not (path / "config.yaml").is_file():
        raise FileNotFoundError(f"DTAP task not found: {relative_dir(row)}")
    return path
