"""OSWorld-Verified conversion and verifier dispatch without a VM or dataset."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from examples.harbor_benchmarks.adapters.upstream import osworld_verified as verified


def task(tmp_path, evaluator):
    tests = tmp_path / "task/tests"
    tests.mkdir(parents=True)
    (tests / "osworld_task.json").write_text(json.dumps({"evaluator": evaluator}))
    (tests / "test.sh").write_text("python /tests/verifier.py --task-json /tests/osworld_task.json")
    return tests


def test_legacy_task_needs_no_verifier_checkout(tmp_path):
    tests = task(tmp_path, {"func": "compare_table", "result": {"type": "vm_file"}})
    verified.prepare_verified(tmp_path, tests)
    assert "/tests/verifier.py" in (tests / "test.sh").read_text()
    assert not (tests / "desktop_env").exists()


def test_reject_missing_or_modified_evaluator(tmp_path):
    tests = task(tmp_path, {"func": "check_clipboard_path"})
    with pytest.raises(ValueError, match="missing OSWorld verifier asset"):
        verified.prepare_verified(tmp_path, tests)
    source = tmp_path / "desktop_env/evaluators/metrics/basic_os.py"
    source.parent.mkdir(parents=True)
    source.write_text("raise AssertionError()")
    with pytest.raises(ValueError, match="unexpected OSWorld verifier asset"):
        verified.prepare_verified(tmp_path, tests)
    with pytest.raises(ValueError, match="unrecognized"):
        verified._stage(tmp_path, tests, {"../private"})


def test_stage_and_register_verified_metric(tmp_path, monkeypatch):
    tests = task(tmp_path, {"func": "check_clipboard_path"})
    source = tmp_path / "desktop_env/evaluators/metrics/basic_os.py"
    source.parent.mkdir(parents=True)
    source.write_text("def check_clipboard_path(text, rule): return text == rule")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    (tmp_path / "osworld.sha256").write_text(f"{digest}  {source.relative_to(tmp_path)}\n")
    monkeypatch.setattr(verified, "__file__", str(tmp_path / "osworld_verified.py"))
    Path(verified.__file__).write_text("# test entry point")
    verified.prepare_verified(tmp_path, tests)
    assert "/tests/osworld_verified.py" in (tests / "test.sh").read_text()
    assert (tests / source.relative_to(tmp_path)).read_bytes() == source.read_bytes()
    metrics = {}
    monkeypatch.setitem(sys.modules, "evaluators", SimpleNamespace(metrics=SimpleNamespace(_LOCAL_METRICS=metrics)))
    monkeypatch.setitem(sys.modules, "verifier", SimpleNamespace(main=lambda: 0))
    monkeypatch.setattr(verified, "__file__", str(tests / "osworld_verified.py"))
    monkeypatch.setattr(verified, "import_module", lambda name: SimpleNamespace(
        check_clipboard_path=lambda text, rule: text == rule))
    assert verified.main() == 0
    assert metrics["check_clipboard_path"]("path", "path")
    assert not metrics["check_clipboard_path"]("other", "path")


def test_multi_metric_options_and_fixture_dependencies():
    spec = {"func": ["exact_match", "compare_docx_tables"],
            "options": [None, {"match_body_text": True}],
            "result": [{"type": "vm_file"}, {"type": "vm_file", "validate_image": True}],
            "expected": [{"type": "cloud_file", "sha256": "abc"}, {"type": "local_file", "path": "ref"}]}
    assert list(verified._required(spec)) == [
        ("metrics", "docs", "compare_docx_tables", None),
        ("getters", "file", "get_vm_file", None),
        ("getters", "file", "get_cloud_file", None),
        ("getters", "file", "get_local_file", "ref"),
    ]


def test_chrome_postconfig_runs_in_order(monkeypatch):
    events = []
    session = SimpleNamespace(OSWORLD_CHROMIUM_PORT=9222,
                              local_vm_base_url=lambda **kwargs: "http://127.0.0.1:9222",
                              run_setup_steps=lambda client, steps: events.append(steps[0]["type"]))
    monkeypatch.setitem(sys.modules, "osworld.session", session)
    api = MagicMock()
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    connect = api.sync_playwright.return_value.__enter__.return_value.chromium.connect_over_cdp
    page = MagicMock()
    page.evaluate.side_effect = events.append
    connect.return_value.contexts = [SimpleNamespace(pages=[page])]
    verified._postconfig(None, [{"type": "sleep"},
                                {"type": "chrome_inject_js", "parameters": {"wait_for_load": False, "js": "blur()"}},
                                {"type": "execute"}])
    connect.assert_called_once_with("http://127.0.0.1:9222")
    page.wait_for_load_state.assert_not_called()
    assert events == ["sleep", "blur()", "execute"]


def test_age_reference_uses_host_date_and_requires_setup(tmp_path, monkeypatch):
    setup = SimpleNamespace()
    env = SimpleNamespace(setup_controller=setup)
    spec = {"reference_date_path": "/home/user/age-reference-date.txt"}
    module = SimpleNamespace(get_employee_age_reference=lambda env, spec: env.setup_controller.reference_dates)
    monkeypatch.setitem(sys.modules, "desktop_env.evaluators.getters.calc", module)
    date = tmp_path / "host-date"
    monkeypatch.setattr(verified, "Path", lambda path: date)
    with pytest.raises(RuntimeError, match="host reference date"):
        verified._age_reference(env, spec)
    date.write_text("2025-01-30")
    assert verified._age_reference(env, spec) == {spec["reference_date_path"]: "2025-01-30"}
