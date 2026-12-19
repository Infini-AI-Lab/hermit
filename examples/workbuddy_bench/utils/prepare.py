"""Prepare the pinned WorkBuddy v1.0 release without invoking the Harbor registry."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import tarfile
import tempfile
import urllib.request

from hermit.harbor import dataset

BASE = Path(__file__).resolve().parents[1]
REVISION = "f68c599c075349ba947b4f3fc3fec5232b0e5bd1"
# An explicitly reviewed log-triage view, not the complete 60-task Security benchmark.
SECURITY_TRIAGE = frozenset({
    "apt-multi-source-correlation-hard-multistep", "edr-bypass-syscall-direct-hard-multistep",
    "firmware-implant-uefi-hard-multistep", "rootkit-ld-preload-hard-multistep",
    "linux-ld-preload-investigation", "linux-ld-preload-rule-gen",
    "windows-dll-proxy-investigation", "windows-dll-proxy-rule-gen",
    "windows-dll-sideload-investigation", "windows-dll-sideload-rule-gen",
})
# Task count, original archive digest, digest of files outside tasks/.
RELEASE = {
    "code": (80, "f60394e44341f45f66af17ba69efc51ceadc61f17c08aa89e4af35b51f6f34e1",
             "89e05ecfd6131081b4ad4a80506fb993dfbb719a82ce71e2d1a34b733a3fcffc"),
    "office": (50, "89d4480b483ca2e0555ba96cc7d73c16c78802b17cd822044d5f7f27ab0558bf",
               "f8d4a50995dfb2e68657bdee4f57ec5ba1da5e3e7cdd23f6281406a935c37bf4"),
    "web": (70, "bf4e0258501a7007d547eeb5f3e9cfb7dd648feaaa4f3dbc23dbae87758e0b66",
            "e0ee4d2bccc82edc1c042ec38875709f0ad5e86b52c8644ca4983db0ff2ef106"),
    "security-triage": (10, "f615f55b2ce68294eca6bef658d3a135978ca1e7f00b8e712292a2738f79c3f3",
                        "e2c3861098eae0b7adbf4e00733d3fa464c5b8c222d234c01d906b5255d4edc0"),
}


def shared_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_symlink():
            raise ValueError(f"unexpected symlink {rel}")
        if rel.parts[0] != "tasks" and "__pycache__" not in rel.parts and path.is_file():
            digest.update(rel.as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def check_tree(root, subset):
    expected, _, shared = RELEASE[subset]
    if not root.is_dir() or root.is_symlink() or shared_digest(root) != shared:
        raise ValueError(f"missing or changed shared files at {root}")
    configs = list(root.glob("tasks/*/task.toml"))
    if subset == "security-triage" and {p.parent.name for p in configs} != SECURITY_TRIAGE:
        raise ValueError("Security triage must contain exactly its reviewed task allowlist")
    if len(configs) != expected:
        raise ValueError(f"expected {expected} tasks, found {len(configs)}")
    lock = BASE / subset / "utils/dataset.lock"
    if lock.exists():
        problems = dataset.check_lock(root / "tasks", lock)
        if problems:
            raise ValueError(str(problems[:3]))


def unpack(archive, target, subset):
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != RELEASE[subset][1]:
            raise ValueError("archive checksum mismatch")
        stream.seek(0)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            with tarfile.open(fileobj=stream, mode="r:gz") as bundle:
                if subset == "security-triage":
                    members = []
                    for member in bundle:
                        parts = PurePosixPath(member.name).parts
                        if not parts or parts[0] != "wb-bench-sec-v1.0" or ".." in parts:
                            raise ValueError("unexpected Security release archive path")
                        if len(parts) > 2 and parts[1] == "tasks" and parts[2] not in SECURITY_TRIAGE:
                            continue
                        members.append(member)
                    bundle.extractall(tmp, members=members, filter="data")
                else:
                    bundle.extractall(tmp, filter="data")
            root = Path(tmp) / ("wb-bench-sec-v1.0" if subset == "security-triage" else target.name)
            check_tree(root, subset)
            root.rename(target)


def prepare(subset, cache, archive=None):
    cache.mkdir(exist_ok=True, parents=True)
    root = cache / f"wb-bench-{subset}-v1.0"
    if not root.exists():
        if archive:
            unpack(archive, root, subset)
        else:
            name = "wb-bench-sec-v1.0" if subset == "security-triage" else root.name
            url = f"https://huggingface.co/datasets/tencent/workbuddy-bench/resolve/{REVISION}/{name}.tar.gz"
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                path = Path(tmp) / "release.tar.gz"
                urllib.request.urlretrieve(url, path)
                unpack(path, root, subset)
    check_tree(root, subset)
    utils = BASE / subset / "utils"
    result = dataset.prepare(utils / "benchmark.yaml", data=str(root / "tasks"))
    if subset == 'web':
        if __package__:
            from .web_runtime import generate
        else:
            from web_runtime import generate
        result['browser_overlay'] = str(generate(root, utils / 'runtime'))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("subset", choices=RELEASE)
    parser.add_argument("--cache", type=Path, default=Path(os.environ.get("WORKBUDDY_ROOT", "~/.cache/hermit/workbuddy")))
    parser.add_argument("--archive", type=Path, help="Use an already downloaded release when populating the cache")
    args = parser.parse_args()
    print(prepare(args.subset, args.cache.expanduser().resolve(), args.archive))
