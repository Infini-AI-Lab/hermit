"""A session's workspace read and written by the host without following a link the session left in it (the session
can write anywhere in its workspace; the host service runs as the same user, outside every sandbox). Every directory
below the rollout's own (which the framework made and the sandbox cannot replace) is opened with O_NOFOLLOW, as the
cap-harness engine's simulator service does (examples/cap_harness/utils/agent/sim_service.py)."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat

MAX_BYTES = 64 * 1024 * 1024            # SIGame's limit on a submitted policy/ (materials.snapshot)


def _open_dir(name, parent: int | None = None) -> int:
    # Resolve these POSIX flags at use time so other platforms can collect the tests.
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _ensure_dir(fd: int, name: str) -> None:
    """Create `name` as a directory under `fd`. A link or a non-directory of that name is replaced, not followed."""
    try:
        os.mkdir(name, dir_fd=fd)
        return
    except FileExistsError:
        pass
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
        return
    os.unlink(name, dir_fd=fd)
    os.mkdir(name, dir_fd=fd)


def descend(rollout: Path, parts, create: bool = False) -> int:
    """A descriptor of rollout/<parts...>, no link followed below the rollout; the caller closes it."""
    fd = _open_dir(rollout)
    try:
        for part in parts:
            if create:
                _ensure_dir(fd, part)
            inner = _open_dir(part, fd)
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def copy_out(rollout: Path, parts, dest: Path) -> None:
    """rollout/<parts...> (a directory of the session's) copied into `dest`, which this creates: regular files and
    directories only; a link or a special file is refused, and so is more than MAX_BYTES."""
    total = [0]

    def walk(fd: int, target: Path) -> None:
        target.mkdir()
        for entry in sorted(os.scandir(fd), key=lambda e: e.name):
            if entry.name == "__pycache__":
                continue
            info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                raise ValueError(f"policy_symlinks_forbidden: {entry.name}")
            if stat.S_ISDIR(info.st_mode):
                inner = _open_dir(entry.name, fd)
                try:
                    walk(inner, target / entry.name)
                finally:
                    os.close(inner)
            elif stat.S_ISREG(info.st_mode):
                f = os.open(entry.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(f, "rb") as source:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        raise ValueError(f"policy_special_file_forbidden: {entry.name}")
                    data = source.read(MAX_BYTES + 1)
                total[0] += len(data)
                if total[0] > MAX_BYTES:
                    raise ValueError("policy_bundle_exceeds_64MiB")
                (target / entry.name).write_bytes(data)
            else:
                raise ValueError(f"policy_special_file_forbidden: {entry.name}")

    fd = descend(rollout, parts)
    try:
        walk(fd, Path(dest))
    finally:
        os.close(fd)


def move_in(src: Path, rollout: Path, parts) -> None:
    """The files under `src` (the host's own) moved into rollout/<parts...>, created as needed: each replaces the
    entry of its name (a link the session left is replaced, not followed)."""
    fd = descend(rollout, parts, create=True)
    try:
        _move(Path(src), fd)
    finally:
        os.close(fd)


def _move(src: Path, fd: int) -> None:
    for entry in os.scandir(src):
        if entry.is_symlink():
            continue
        if entry.is_dir():
            _ensure_dir(fd, entry.name)
            inner = _open_dir(entry.name, fd)
            try:
                _move(Path(entry.path), inner)
            finally:
                os.close(inner)
        elif entry.is_file():
            try:
                os.unlink(entry.name, dir_fd=fd)
            except (FileNotFoundError, IsADirectoryError, PermissionError):
                pass
            out = os.open(entry.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
            with os.fdopen(out, "wb") as handle, open(entry.path, "rb") as source:
                shutil.copyfileobj(source, handle)
