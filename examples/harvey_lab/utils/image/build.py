"""Build Linux LAB verifier images and optional Codex and Claude Code tools."""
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


def tools_image(arch=None):
    if arch is None:
        machine = platform.machine().lower()
        arch = next((key for key, value in MACHINES.items() if machine in (key, value)), None)
        if arch is None:
            raise ValueError(f"Unsupported Docker host architecture: {machine}")
    return f"hermit-harvey-tools:1.4.0-{arch}"


def cli_archives(arch):
    # SHA-512 from the versioned npm packages' dist.integrity, in hexadecimal.
    cpu, codex, claude = {
        "amd64": ("x64",
                  "5cb028696b06393da487397e3f81580cf4e4cc0afd5b45455c569592a945764334b286b5807ff84b4c120f9ec49371c7c248ab0041b3dbf3307a1b1e87e97932",
                  "2cb56b6e8e49e03e3fffa23b7488230728966b5d5c2934b852b8fad4bc84e39e0f47ca1ae239e9f719835ea4e2859f6a77ab6f1a155ac701ef501b0cda1b6a72"),
        "arm64": ("arm64",
                  "2cbe624d08f20cbe18457e38116aa121f110e6e1a79a0c64401252c63652789f0bd4e83cde9765cd4256fcf449efaa1a570395821e875f0b8f12204d10753896",
                  "88c792e0d4dd8cdca9a2a31447e9bfb6b23bd90155685b4dc4a3ba5ac38792c0d4dcaf982cd05cef9f40dddc62cf9a9f200c6ca651257f396a31073e194eea9d"),
    }[arch]
    registry = "https://registry.npmjs.org"
    return [(f"{registry}/@openai/codex/-/codex-0.164.0-linux-{cpu}.tgz", codex),
            (f"{registry}/@anthropic-ai/claude-code-linux-{cpu}/-/claude-code-linux-{cpu}-2.1.353.tgz", claude)]


def build_tools(arch, downloads):
    cache = HERE / "cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        context = Path(tmp)
        for url, digest in cli_archives(arch):
            archive = cache / (url.split("/")[-1] + ".verified")
            fetch((url, archive, digest), algorithm="sha512")
            shutil.copyfile(archive, context / archive.name)
        # Reuse the verified LAB wheels, keeping lab-core out of the agent interpreter.
        docx = "python_docx-1.2.0-py3-none-any.whl"
        fetch(("https://files.pythonhosted.org/packages/d0/00/"
               "1e03a4989fa5795da308cd774f05b704ace555a70f9bf9d3be057b680bcf/" + docx,
               cache / docx, "3fd478f3250fbbbfd3b94fe1e985955737c145627498896a8a6bf81f4baf66c7"))
        shutil.copyfile(cache / docx, context / docx)
        for _, path, _ in downloads:
            if path.suffix == ".whl":
                shutil.copyfile(path, context / path.name)
        subprocess.run(["docker", "build", "--network=none", "--platform", f"linux/{arch}",
                        "-f", HERE / "Dockerfile", "-t", tools_image(arch), context], check=True)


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


def fetch(item, *, algorithm="sha256"):
    def checksum(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, algorithm).hexdigest()

    url, dest, digest = item
    if dest.exists() and checksum(dest) == digest:
        return
    url = url.replace("https://files.pythonhosted.org", os.getenv("LAB_WHEEL_HOST", "https://files.pythonhosted.org"))
    tmp = dest.with_suffix(".download")
    subprocess.run(["curl", "-fsSL", "--retry", "3", "--max-time", "400", url, "-o", tmp], check=True)
    if checksum(tmp) != digest:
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
        if tools:
            build_tools(arch, downloads)
        base = tools_image(arch) if tools else "python:3.13-slim"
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
