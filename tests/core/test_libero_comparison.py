"""Exercise the LIBERO comparison report with constructed episodes, without a simulator or model."""

import csv
import io
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from examples.libero.comparison import report


SCRIPT = Path(report.__file__)
PROTOCOL = yaml.safe_load(SCRIPT.with_name("protocol.yaml").read_text())
KEYS = list(report.instances(PROTOCOL["evaluation"]))


def test_the_comparison_lists_the_same_sixty_tasks_in_each_of_ten_saved_states():
    result = subprocess.run([sys.executable, str(SCRIPT), "--list-instances"], capture_output=True,
                            text=True, check=True)
    rows = list(csv.DictReader(io.StringIO(result.stdout)))
    assert len(rows) == 600
    for state in range(10):
        group = rows[60 * state:60 * (state + 1)]
        assert {r["init_state"] for r in group} == {str(state)}
        assert {(r["suite"], r["task"]) for r in group} == {
            (f"libero_{suite}_{change}", str(task))
            for suite in ("object", "spatial", "goal") for change in ("swap", "task") for task in range(10)
        }


def test_the_report_keeps_zero_steps_and_rejected_programs_in_the_denominator(tmp_path):
    for name, settings in PROTOCOL["runs"].items():
        with (tmp_path / f"{name}.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["suite", "task", "init_state", "success", "steps", "model_usd", "note"])
            for i, key in enumerate(KEYS):
                if key[:2] == KEYS[0][:2] and settings["evaluation"].get("rejection_counts_as_failure"):
                    writer.writerow([*key, 0, "", 0, "no program: rejected"])
                else:
                    charge = "0.01" if i and settings["evaluation"].get("perception") else "0"
                    writer.writerow([*key, int(i >= 300), int(i > 0), charge, ""])
    result = subprocess.run([sys.executable, str(SCRIPT), "--results", str(tmp_path)],
                            capture_output=True, text=True, check=True)
    rows = {r["method"]: r for r in csv.DictReader(io.StringIO(result.stdout))}
    assert len(rows) == 7
    assert rows["opus 5.5 high+claudecode"]["steps"] == "599"
    rats = rows.pop("RATs")
    assert rats["missing_steps"] == "10"
    assert rats["rate"] == "49.2%" and rats["successes"] == "295"
    assert rats["swap"] == "145" and rats["task"] == "150"
    assert rats["positive_step_episodes"] == rats["steps"] == "590"
    assert rats["in_episode_usd"] == "0.0000"
    assert rows["RAX with perception"]["in_episode_usd"] == "5.9900"
    assert rows["ASPIRE"]["missing_steps"] == "0"
    assert rows["ASPIRE"]["in_episode_usd"] == "0.0000"
    for row in rows.values():
        assert row["rate"] == "50.0%" and row["successes"] == "300"
        assert row["swap"] == row["task"] == "150"
        assert row["positive_step_episodes"] == row["steps"] == "599"


@pytest.mark.parametrize("invalid, message", [
    ({"steps": ""}, "missing steps"), ({"success": "2"}, "success"), ({"steps": "-1"}, "steps outside"),
    ({"model_usd": "0.01"}, "charge"), ({"steps": "281"}, "steps outside"),
    ({"init_state": "10"}, "unexpected"), ({"model_usd": "NaN"}, "charge")
])
def test_a_malformed_episode_cannot_be_scored(invalid, message):
    row = dict(suite="libero_object_swap", task="0", init_state="0", steps="1", success="0", model_usd="0", note="")
    with pytest.raises(ValueError, match=message):
        report.summarize([row | invalid], KEYS[:1], {"max_steps": {"libero_object": 280}})


def test_a_repeated_instance_cannot_replace_a_missing_instance():
    row = dict(suite="libero_object_swap", task="0", init_state="0", steps="1", success="1", model_usd="0", note="")
    with pytest.raises(ValueError, match="duplicate"):
        report.summarize([row, row], KEYS[:2], {"max_steps": 1000})
    with pytest.raises(ValueError, match="missing 1"):
        report.summarize([row], KEYS[:2], {"max_steps": 1000})


@pytest.mark.parametrize("header, row", [
    ("suite,task,init_state,success,steps,model_usd,note,success", "libero_object_swap,0,0,0,12,0,ok,1"),
    ("suite,task,init_state,success,steps,model_usd,note", "libero_object_swap,0,0,0,6,732,0,ok"),
    ("suite,task,init_state,success,steps,model_usd,note", "libero_object_swap,0,0,0,12,0"),
])
def test_the_cli_rejects_ambiguous_columns_before_scoring(tmp_path, header, row):
    (tmp_path / "baseline-no-training.csv").write_text(f"{header}\n{row}\n", encoding="utf-8")
    result = subprocess.run([sys.executable, str(SCRIPT), "--results", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 2
    assert "columns" in result.stderr and result.stdout == ""


@pytest.mark.parametrize("steps, success", [("0", "1"), ("5", "0"), ("", "1")])
def test_a_rejected_rats_program_must_be_a_failure_without_a_step_count(steps, success):
    row = dict(suite="libero_object_swap", task="0", init_state="0", steps=steps, success=success,
               model_usd="0", note="no program: rejected")
    with pytest.raises(ValueError, match="rejected program"):
        report.summarize([row], KEYS[:1], PROTOCOL["runs"]["rats-60-dollar"]["evaluation"])


def test_a_static_rejection_applies_to_every_state_of_the_same_rats_task():
    rejected = dict(suite="libero_object_swap", task="0", init_state="0", steps="", success="0",
                    model_usd="0", note="no program: rejected")
    played = rejected | dict(init_state="1", steps="10", success="1", note="program ran")
    keys = [("libero_object_swap", 0, i) for i in (0, 1)]
    with pytest.raises(ValueError, match="inconsistent rejection"):
        report.summarize([rejected, played], keys, PROTOCOL["runs"]["rats-60-dollar"]["evaluation"])
