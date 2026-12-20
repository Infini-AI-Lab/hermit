"""Stage a verified Linux CPython 3.13 wheelhouse from Harvey's release lock."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

from packaging.markers import Marker
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import parse_wheel_filename

HERE = Path(__file__).resolve().parent
MACHINES = {"amd64": "x86_64", "arm64": "aarch64"}


def wheels(lock, arch):
    machine = MACHINES[arch]
    platforms = [f"manylinux_2_{i}_{machine}" for i in range(41, 16, -1)] + [f"manylinux2014_{machine}"]
    tags = set(cpython_tags((3, 13), ["cp313"], platforms))
    tags.update(compatible_tags((3, 13), "cp313", platforms))
    packages = {p["name"]: p for p in lock["package"]}
    pending = ["lab-core"]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        package = packages[name]
        for dep in package.get("dependencies", []):
            if "marker" not in dep or Marker(dep["marker"]).evaluate({
                "sys_platform": "linux", "python_full_version": "3.13.0", "python_version": "3.13",
                "platform_machine": machine, "implementation_name": "cpython", "platform_python_implementation": "CPython",
            }):
                pending.append(dep["name"])
        if name == "lab-core":
            continue
        for wheel in package["wheels"]:
            if tags & parse_wheel_filename(wheel["url"].split("/")[-1])[3]:
                yield wheel
                break
        else:
            raise ValueError(f"No compatible wheel: {name}")


def fetch(item):
    url, dest, digest = item
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == digest:
        return
    url = url.replace("https://files.pythonhosted.org", os.getenv("LAB_WHEEL_HOST", "https://files.pythonhosted.org"))
    tmp = dest.with_suffix(".download")
    subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "400", url, "-o", tmp], check=True)
    if hashlib.sha256(tmp.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Checksum mismatch: {dest.name}")
    tmp.replace(dest)
    print(dest.name, flush=True)


def source(repo, dest):
    pin = json.loads((HERE.parent / "dataset.lock").read_text())
    listing = subprocess.check_output(["git", "-C", repo, "ls-tree", "-r", pin["commit"],
                                       "lab_core", "pyproject.toml", "README.md", "LICENSE", "uv.lock"], text=True)
    for entry in listing.splitlines():
        info, name = entry.split("\t")
        data = (repo / name).read_bytes()
        if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != info.split()[2]:
            raise ValueError(f"Modified LAB source: {name}")
        (dest / name).parent.mkdir(exist_ok=True, parents=True)
        (dest / name).write_bytes(data)
    if tomllib.loads((dest / "pyproject.toml").read_text())["project"]["version"] != pin["lab_core"]:
        raise ValueError("Wrong LAB version")


PANDOC = {
    "arm64": "56ed5566ec41d22ec9ee0704e6ac0b98ba102e92384efd5306173a22d314c79a",
    "amd64": "37edb3bbcf722f921a009941bf5874e2e0c09263226c9b4a2d980788cb062ab6",
}


def main(repo, arch, tools):
    cache = HERE / "cache" / arch
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        root = Path(tmp)
        source(repo, root)
        files = list(wheels(tomllib.loads((root / "uv.lock").read_text()), arch))
        downloads = [(w["url"], cache / w["url"].split("/")[-1], w["hash"].split(":")[1]) for w in files]
        downloads.append((f"https://github.com/jgm/pandoc/releases/download/3.11/pandoc-3.11-linux-{arch}.tar.gz",
                          cache / "pandoc.verified", PANDOC[arch]))
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(fetch, sorted(downloads, key=lambda d: d[1].name)))
        context = root / "context"
        context.mkdir()
        for _, path, _ in downloads:
            shutil.copyfile(path, context / path.name)
        # Only package pure Python here. Installation enforces Requires-Python inside Docker.
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--ignore-requires-python",
                        "-w", context, root], check=True)
        base = f"hermit-harvey-tools:phase3-{arch}" if tools else "python:3.13-slim"
        tag = "hermit-harvey-lab:1.4.0" + ("-tools" if tools else "")
        if platform.machine() not in (arch, MACHINES[arch]):
            tag += f"-{arch}"
        subprocess.run(["docker", "build", "--network=none", "--platform", f"linux/{arch}",
                        "--build-arg", f"BASE={base}", "-f", HERE / "Verifier.Dockerfile",
                        "-t", tag, context], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("arch", choices=MACHINES)
    parser.add_argument("--tools", action="store_true")
    args = parser.parse_args()
    main(args.repo, args.arch, args.tools)
