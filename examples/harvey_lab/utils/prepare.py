"""Convert a Harvey LAB checkout to Hermit task directories with optional private LAB grading.

Run from the Hermit root: python -m examples.harvey_lab.utils.prepare /path/to/harvey-labs
Use --snapshot for an independently verified export without Git metadata. Only environment/documents
belongs in the agent image; tests/task.json is for the separate verifier.
"""
import argparse
import filecmp
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from examples.harvey_lab.utils.image.build import tools_image
from hermit.task.directory import write_task

HERE = Path(__file__).parent
LOCK = json.loads((HERE / "dataset.lock").read_text(encoding="utf-8"))
PROFILES = {"offline": [], "codex": ["chatgpt.com", "auth.openai.com"], "claude": ["api.anthropic.com"]}


def task_id(lab_id: str) -> str:
    return "lab-" + hashlib.sha256(lab_id.encode()).hexdigest()[:20]


def checkout_index(root: Path) -> dict[str, str]:
    """Read only Git tree objects, never fetching the document blobs of a partial clone."""
    if not (root / ".git").exists():
        raise ValueError("expected a LAB checkout; use --snapshot for independently verified exports")
    head = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if head != LOCK["commit"]:
        raise ValueError(f"expected {LOCK['release']} at {LOCK['commit']}, got {head}")
    listing = subprocess.check_output(["git", "-C", root, "ls-tree", "-rz", head, "tasks"])
    index = {}
    for entry in listing.decode().split("\0"):
        if entry:
            info, path = entry.split("\t", 1)
            index[path.removeprefix("tasks/")] = info.split()[2]
    return index


def check_blob(data: bytes, expected: str | None, name: str) -> None:
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != expected:
        raise ValueError(f"file does not match locked release: {name}")


def document_root(lab_id: str, task: dict) -> str:
    location = task.get("docs_dir", "documents")
    if location == "documents":
        return lab_id + "/documents"
    if (location == "../../dms" and lab_id.startswith("firm-knowledge/tasks/")
            and len(lab_id.split("/")) == 3):
        return "firm-knowledge/dms"
    raise ValueError(f"unsupported docs_dir for {lab_id}")


def filename(name: str) -> str:
    if (not isinstance(name, str) or not name.strip() or name in {".", ".."}
            or any(char in "/\\:" or not char.isprintable() for char in name)):
        raise ValueError(f"unsafe filename: {name!r}")
    return name


def require_text(record: dict, *fields: str) -> None:
    for field in fields:
        if not isinstance(record, dict) or not isinstance(record.get(field), str) or not record[field].strip():
            raise ValueError(f"missing or empty {field}")


def validate(task: dict, lab_id: str = "") -> None:
    require_text(task, "title", "instructions")
    tags = task.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise ValueError("invalid tags")
    implicit = lab_id.startswith("contracts/") and "deliverables" not in task
    outputs = task.get("deliverables", {})
    if not isinstance(outputs, dict) or (not outputs and not implicit):
        raise ValueError("expected a nonempty deliverables map")
    for name, target in outputs.items():
        filename(name)
        filename(target)
    criteria = task.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("expected nonempty criteria")
    seen = set()
    for criterion in criteria:
        require_text(criterion, "id", "title", "match_criteria")
        if criterion["id"] in seen:
            raise ValueError("duplicate criterion id")
        seen.add(criterion["id"])
        refs = criterion.get("deliverables", [])
        if not isinstance(refs, list) or any(filename(name) not in outputs for name in refs):
            raise ValueError("invalid criterion deliverables")


def entries(directory: Path) -> list[Path]:
    children = sorted(directory.iterdir())
    for child in children:
        filename(child.name)
        if child.is_symlink() or not (child.is_dir() or child.is_file()):
            raise ValueError(f"expected a regular file or directory: {child}")
    return children


def discover(directory: Path):
    children = entries(directory)
    config = directory / "task.json"
    if config in children:
        if not config.is_file():
            raise ValueError(f"not a file: {config}")
        yield directory
        return
    for child in children:
        if child.is_dir():
            yield from discover(child)


def tree(directory: Path):
    for child in entries(directory):
        yield child
        if child.is_dir():
            yield from tree(child)


def check_readable(path: Path) -> None:
    """The container's agent is another user (10001): what a private umask checked out, it could not read, and its
    attempt would be graded as if it had."""
    needed = 0o055 if path.is_dir() else 0o044      # its group may be the file's
    if path.stat().st_mode & needed != needed:
        raise ValueError(f"the container's agent cannot read {path}: run chmod -R a+rX on the checkout's tasks directory")


def grading_seconds(calls: int, parallel: int) -> int:
    """Half an hour, or a minute a judge call when a large rubric needs longer (up to 1,114 criteria)."""
    return max(1800, 60 * calls // parallel)


def runtime(directory: Path, documents: Path, profile: str, judge: str | None = None) -> dict:
    """Bind exactly one input tree, not its parent or any other task's data."""
    directory.mkdir()
    shutil.copyfile(HERE / "Dockerfile", directory / "Dockerfile")
    mount = {"type": "bind", "source": str(documents.resolve()).replace("$", "$$"),
             "target": "/workspace/documents", "read_only": True, "bind": {"create_host_path": False}}
    main = {"volumes": [mount]}
    if judge in ("single", "dual"):
        image = "hermit-harvey-lab:1.4.0" if profile == "offline" else "hermit-harvey-lab:1.4.0-tools"
        main["build"] = {"args": {"BASE": image}}
    elif profile != "offline":
        main["build"] = {"args": {"BASE": tools_image()}}
    (directory / "docker-compose.yaml").write_text(json.dumps({"services": {"main": main}}, indent=2) + "\n")
    hosts = PROFILES[profile]
    return {"user": "10001", "network_mode": "allowlist" if hosts else "no-network", "allowed_hosts": hosts}


def convert(source: Path, lab_id: str, stage: Path, *, index: dict[str, str] | None = None,
            profile: str | None = None, judge: str | None = None, verified: set[Path] | None = None) -> None:
    raw = (source / "task.json").read_bytes()
    if index is not None:
        check_blob(raw, index.get(lab_id + "/task.json"), lab_id)
    task = json.loads(raw)
    validate(task, lab_id)
    prefix = document_root(lab_id, task)
    documents = source.parent.parent / "dms" if prefix == "firm-knowledge/dms" else source / "documents"
    if documents.is_symlink() or not documents.is_dir():
        raise ValueError(f"missing documents: {source}")
    expected = {name for name in index if name.startswith(prefix + "/")} if index is not None else set()
    target = stage / task_id(lab_id)
    target.mkdir()
    public = target / "environment" / "documents"
    if not profile:
        public.mkdir(parents=True)
    if not profile or verified is None or documents not in verified:
        if profile:
            check_readable(documents)
        for document in tree(documents):
            dest = public / document.relative_to(documents)
            if profile:
                check_readable(document)
            if document.is_dir():
                if not profile:
                    dest.mkdir()
                continue
            if document.stat().st_nlink != 1:
                raise ValueError(f"hard-linked document: {document}")
            if not profile:
                with document.open("rb") as original, dest.open("xb") as copy:
                    shutil.copyfileobj(original, copy)
            if index is not None:
                name = prefix + "/" + document.relative_to(documents).as_posix()
                check_blob((document if profile else dest).read_bytes(), index.get(name), name)
                expected.discard(name)
        if expected:
            raise ValueError(f"missing locked document: {min(expected)}")
        if verified is not None:
            verified.add(documents)
    if judge is not None and (not profile or judge not in ("single", "dual", "subscription")):
        raise ValueError("grading requires a runtime profile and a supported judge mode")
    agent = runtime(target / "environment", documents, profile, judge) if profile else {}
    outputs = task.get("deliverables", {})
    # LAB grades six criteria at a time, one judge after the other. A subscription capture makes no calls here.
    calls = len(task["criteria"]) * {"single": 1, "dual": 2}.get(judge, 0)
    instruction = task["instructions"].strip() + "\n\nRead documents in /workspace/documents/. "
    if outputs:
        instruction += "Write the following files to /workspace/output/:\n"
        instruction += "\n".join(f"- {name}" for name in sorted(outputs.values()))
    else:
        instruction += "Write the requested files to /workspace/output/."
    write_task(target, instruction,
               metadata={"lab_id": lab_id, "tags": task.get("tags", []), "deliverables": outputs},
               environment={"network_mode": "no-network", "memory_mb": 4096},
               agent={"timeout_sec": 3600, **agent},
               verifier={"environment_mode": "separate", "timeout_sec": grading_seconds(calls, 6)})
    config = target / "task.toml"
    config.write_text('artifacts = ["/workspace/output"]\n' + config.read_text(encoding="utf-8"), encoding="utf-8")
    private = target / "tests"
    private.mkdir(mode=0o700)
    (private / "task.json").write_bytes(raw)
    if judge:
        for name in (("test.sh",) if judge == "subscription" else ("test.sh", "grade.py")):
            shutil.copyfile(HERE / "verifier" / name, private / name)
        (private / "mode").write_text(judge + "\n")


def prepare(root: Path, destination: Path, *, snapshot: bool = False, selection: Path | None = None,
            profile: str | None = None, judge: str | None = None) -> int:
    source = root / "tasks"
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"expected a tasks directory under {root}")
    index = None if snapshot else checkout_index(root)
    selected = None
    if selection is not None:
        names = selection.read_text(encoding="utf-8").splitlines()
        selected = set(names)
        if not names or len(selected) != len(names):
            raise ValueError("expected distinct task IDs in selection")
    if destination.is_symlink() or destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("unsafe destination")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".prepare-") as temporary:
        stage = Path(temporary) / "tasks"
        stage.mkdir(mode=0o700)
        count = 0
        verified = set()
        for directory in discover(source):
            lab_id = directory.relative_to(source).as_posix()
            if selected is not None:
                if lab_id not in selected:
                    continue
                selected.remove(lab_id)
            if lab_id == ".":
                raise ValueError("task must have a relative ID under tasks/")
            try:
                convert(directory, lab_id, stage, index=index, profile=profile, judge=judge, verified=verified)
            except ValueError as error:
                raise ValueError(f"{lab_id}: {error}") from error
            count += 1
        if selected:
            raise ValueError(f"missing selected task: {min(selected)}")
        if not count:
            raise ValueError("no LAB tasks found")
        if destination.exists():
            previous = {path.relative_to(destination) for path in tree(destination)}
            for path in tree(stage):
                relative = path.relative_to(stage)
                existing = destination / relative
                if (relative not in previous or path.is_dir() != existing.is_dir()
                        or (path.is_file() and not filecmp.cmp(path, existing, shallow=False))):
                    raise FileExistsError(f"different output at {relative}; choose a fresh destination")
                previous.remove(relative)
            if previous:
                raise FileExistsError("unexpected files in destination")
        else:
            stage.rename(destination)
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path, default=HERE / "tasks")
    parser.add_argument("--selection", type=Path, help="selected.txt containing original LAB IDs")
    parser.add_argument("--profile", choices=PROFILES, help="generate a local Docker runtime with read-only mounts; "
                        "without it each task gets its own copy of its documents (about 130 GB for all tasks)")
    parser.add_argument("--judge", choices=("single", "dual", "subscription"), help="install private LAB verifier")
    parser.add_argument("--snapshot", action="store_true", help="skip Git revision check for verified exports")
    args = parser.parse_args()
    count = prepare(args.root, args.out, snapshot=args.snapshot, selection=args.selection, profile=args.profile, judge=args.judge)
    print(f"Prepared {count} tasks in {args.out}")
