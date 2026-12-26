"""Supply OSWorld-Verified features missing in the pinned Harbor converter.

Preparation only copies digest-checked files. The entry point in /tests registers
the additional functions before handing control to Harbor's original verifier.
"""
from __future__ import annotations

import hashlib
from importlib import import_module
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

OS_REF = "824274da89357f35f0be3d2dcb5c1f568c0ebf80"
METRICS = {
    "check_clipboard_path": "basic_os",
    "check_continuation_line_indent_no_bullet": "slides",
    "check_line_include_exclude": "general",
    "check_nfl_super_bowl_liv": "nfl",
    "check_thunderbird_smtp_only": "thunderbird",
    "check_url_and_content_include": "general",
    "compare_animated_images": "animation",
    "compare_docx_paper_records": "docs",
    "compare_epub_semantic": "others",
    "compare_image_to_video_frames": "vlc",
    "compare_pdf_form_fields": "chrome",
    "compare_pptx_files_robust": "slides",
    "compare_pptx_files_tolerant": "slides",
    "compare_references_gain": "docs",
    "compare_table_records": "table",
    "python_test_suite_score": "vscode",
}
# The older implementations either reject or silently ignore these options.
METRIC_OPTIONS = {
    "compare_docx_files": ("docs", {"font_size_pt", "strict_fuzzy", "strict_content", "strip_whitespace"}),
    "compare_docx_files_and_ignore_new_lines": ("docs", {"allow_escaped_newlines"}),
    "compare_docx_tables": ("docs", {"match_body_text", "ignore_case_rows"}),
    "compare_pptx_files": ("slides", {"normalize_quotes", "examine_image_content_on_slides",
                                       "require_bold_text", "color_tolerance"}),
    "compare_text_file": ("vscode", {"ignore_lines"}),
}
GETTER_OPTIONS = {
    "cloud_file": ("file", "sha256"),
    "cookie_data": ("chrome", "source"),
    "pdf_from_url": ("chrome", "print_options"),
    "vm_file": ("file", "validate_image"),
}
GETTERS = {
    "active_tab_url_and_body_text": "chrome",
    "employee_age_reference": "calc",
    "local_file": "file",
    "python_test_suite_result": "python",
}
FIXTURE_KEYS = {"employee_age_reference": "source", "local_file": "path",
                "python_test_suite_result": "test_suite"}


def _items(value):
    return value if isinstance(value, list) else [value]


def _required(evaluator):
    options = _items(evaluator.get("options"))
    for i, name in enumerate(_items(evaluator["func"])):
        if name in METRICS:
            yield "metrics", METRICS[name], name, None
        elif name in METRIC_OPTIONS and i < len(options):
            module, keys = METRIC_OPTIONS[name]
            if keys.intersection(options[i] or {}):
                yield "metrics", module, name, None
    for key in ("result", "expected"):
        for spec in _items(evaluator.get(key)):
            if not spec:
                continue
            name = spec["type"]
            if name in GETTERS:
                fixture = spec[FIXTURE_KEYS[name]] if name in FIXTURE_KEYS else None
                yield "getters", GETTERS[name], "get_" + name, fixture
            elif name in GETTER_OPTIONS:
                module, option = GETTER_OPTIONS[name]
                if option in spec:
                    yield "getters", module, "get_" + name, None


def _stage(root, tests, paths):
    pins = Path(__file__).with_name("osworld.sha256").read_text().splitlines()
    digests = {name: digest for digest, name in (line.split() for line in pins)}
    for name in sorted(paths):
        if name not in digests:
            raise ValueError(f"unrecognized OSWorld verifier asset: {name}")
        src = root / name
        hint = f"Use the complete OSWorld checkout at {OS_REF} (see adapters/upstream/README.md)"
        if not src.is_file() or not src.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"missing OSWorld verifier asset: {src}. {hint}")
        data = src.read_bytes()
        if hashlib.sha256(data).hexdigest() != digests[name]:
            raise ValueError(f"unexpected OSWorld verifier asset: {src}. {hint}")
        if name.endswith("/metrics/docs.py"):
            # Like Harbor, defer OCR until the unrelated image-text metric needs it.
            data = data.replace(b"\nimport easyocr\n", b"\n").replace(
                b"            reader = easyocr.Reader", b"            import easyocr\n            reader = easyocr.Reader")
        target = tests / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def prepare_verified(root, tests):
    evaluator = json.loads((tests / "osworld_task.json").read_text())["evaluator"]
    files = set()
    for kind, module, _, fixture in _required(evaluator):
        files.add(f"desktop_env/evaluators/{kind}/{module}.py")
        if fixture is not None:
            files.add(fixture)
        if kind == "metrics" and module in {"chrome", "general", "others", "table", "thunderbird"}:
            files.add("desktop_env/evaluators/metrics/utils.py")
        if module == "others":
            files.add("desktop_env/evaluators/metrics/general.py")
        if module in {"file", "vlc"}:
            files.add("desktop_env/evaluators/image_utils.py")
    if not files and not any(s["type"] == "chrome_inject_js" for s in evaluator.get("postconfig") or []):
        return
    _stage(root, tests, files)
    script = tests / "test.sh"
    raw = script.read_text()
    if raw.count("/tests/verifier.py") != 1:
        raise ValueError("unexpected OSWorld verifier entry point")
    shutil.copyfile(__file__, tests / "osworld_verified.py")
    script.write_text(raw.replace("/tests/verifier.py", "/tests/osworld_verified.py"))


def _postconfig(client, steps, **kwargs):
    from osworld.session import OSWORLD_CHROMIUM_PORT, local_vm_base_url, run_setup_steps

    for step in steps:
        if step["type"] != "chrome_inject_js":
            run_setup_steps(client, [step], **kwargs)
            continue
        from playwright.sync_api import sync_playwright
        params = step["parameters"]
        url = local_vm_base_url(container_port=OSWORLD_CHROMIUM_PORT)
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(url)
            try:
                pages = [page for context in browser.contexts for page in context.pages]
                if pages:
                    page = pages[params.get("target_index", 0)]
                    if params.get("wait_for_load", True):
                        page.wait_for_load_state("load", timeout=params.get("timeout", 60) * 1000)
                    page.evaluate(params["js"])
            finally:
                browser.close()


def _age_reference(env, spec):
    from desktop_env.evaluators.getters.calc import get_employee_age_reference
    try:
        date = Path("/run/osworld-reference-date").read_text()
    except OSError as exc:
        raise RuntimeError("OSWorld host reference date was not initialized") from exc
    env.setup_controller.reference_dates = {spec["reference_date_path"]: date}
    return get_employee_age_reference(env, spec)


def _vm_image(env, spec):
    from desktop_env.evaluators.getters.file import get_vm_file
    import httpx

    # OSWorld's strict image reader distinguishes a missing submission from
    # a failed VM request. Harbor's default get_file swallows both exceptions.
    def get_file(path, *, strict=False):
        if not strict:
            return env.controller.get_file(path)
        try:
            return env.controller._client.file(path)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            return None

    controller = SimpleNamespace(get_file=get_file)
    return get_vm_file(SimpleNamespace(controller=controller, cache_dir=env.cache_dir), spec)


def main():
    import verifier
    from evaluators import metrics

    tests = Path(__file__).resolve().parent
    evaluator = json.loads((tests / "osworld_task.json").read_text())["evaluator"]
    for kind, module, name, _ in _required(evaluator):
        fn = getattr(import_module(f"desktop_env.evaluators.{kind}.{module}"), name)
        if kind == "metrics":
            metrics._LOCAL_METRICS[name] = fn
        elif name == "get_employee_age_reference":
            verifier.getters.get_employee_age_reference = _age_reference
        elif name == "get_vm_file":
            verifier.getters.get_vm_file = _vm_image
        elif name == "get_local_file":
            # Official fixtures are relative to the checkout, here mounted at /tests.
            verifier.getters.get_local_file = lambda env, spec, load=fn: load(
                env, dict(spec, path=str(tests / spec["path"])))
        else:
            setattr(verifier.getters, name, fn)
    verifier.run_setup_steps = _postconfig
    return verifier.main()


if __name__ == "__main__":
    raise SystemExit(main())
