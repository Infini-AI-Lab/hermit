"""RAX's skill library (arXiv:2610.22496 §3.4) as a Hermit adapter, merged by RAX's own code.

The adapter holds the library tree of RAX's `services/skill_library.py` (README.md, INDEX.md, skills/<slug>/...), and
that module (upstream/skill_library.py: robot-agent-exploration/rax real/rainbow 36c926c, unchanged) does the work on
both sides of a training step, as it does in RAX between sessions:

- before a session (`prepare`, in the task sandbox): `build` makes a library repository of the adapter's files, and
  RAX's `checkout` clones it into the workspace as `skill-library/`, on the session's branch;
- in the session: the agent's `skill_library_merge` tool is RAX's `merge` against that repository: the same format and
  evidence checks, the same replies, and later commits of the same session see what it merged;
- after it (`collect`): `export` writes what the session merged (a git bundle of the repository's main past its first
  commit) into the run's log, without running git in a repository the agent could write, and none of it when it holds
  the value of a key the session was given (`holds_key`: Hermit's redaction cannot reach a compressed object); every
  git store in the run's directory and its log whose objects hold one loses them (`git_stores`, `scrub`), since the
  run's directory is kept;
- the Evolver (`merge.py`, in the evolver sandbox): `build` makes the same repository of the step's adapter, and RAX's
  `merge` takes in each session's bundle on a branch of its own, checking every changed skill again; a merge whose
  tree the template's check refuses (`problems`: RAX's checks over every skill, which a merge runs only over the
  skills a branch changed, as git names them: a renamed skill's old path is not among them) is undone; the merged tree
  is the next adapter (`write_tree`).

Every repository starts from one commit of the adapter's library files with a fixed author, date and file mode, so a
session and the Evolver that start from the same adapter start from the same commit: RAX's merge base. Only the
library's files are in it (README.md, INDEX.md and skills/); RAX's merge refuses a change outside INDEX.md and skills/.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from types import SimpleNamespace

from hermit.agent.evolver.methods.rax.upstream import skill_library as rax

ROBOT = "libero-panda"                 # the library's robot: RAX keeps one library per robot, named by its directory
ROBOT_NAME = "LIBERO Franka Panda"     # {{ robot.name }} of the continual-learning skill (RAX's facts of a robot)
ROOT_FILES = ("INDEX.md", "README.md")
SKILLS = "skills"
KEEP = "skills/.gitkeep"               # RAX's ensure_library commits it, so every clone has skills/ (git keeps no empty
                                       # directory, and a package keeps no dotfile: the template has no skills/)
BASE_MESSAGE = "The skill library this session started from"
# The first commit's identity: fixed, so the same files give the same commit in every session and in the Evolver
BASE_IDENTITY = {"GIT_AUTHOR_NAME": "rax harness", "GIT_AUTHOR_EMAIL": "harness@rax.local",
                 "GIT_AUTHOR_DATE": "2000-01-01T00:00:00+0000", "GIT_COMMITTER_NAME": "rax harness",
                 "GIT_COMMITTER_EMAIL": "harness@rax.local", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00+0000"}
BUNDLE = "library.bundle"
RECORD = "library.json"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")   # a session's name: its branch is session/<name>


def git(*args: str, cwd: Path, data: bytes | None = None, env: dict | None = None) -> str:
    """git with RAX's environment (no system or user configuration, no prompt), output as text."""
    done = subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, timeout=600,
                          env={**os.environ, **rax.GIT_ENV, **(env or {})})
    if done.returncode:
        raise rax.LibraryError(f"git {' '.join(args)}: {(done.stderr or done.stdout).decode(errors='replace')[:500]}")
    return done.stdout.decode()


def config(name: str) -> SimpleNamespace:
    """The part of RAX's session configuration its library code reads: the session's name (its branch is
    session/<name>) and the robot."""
    if not NAME.match(name):
        raise ValueError(f"{name!r} is not a session name RAX's branch can carry")
    return SimpleNamespace(root=Path("/sessions") / name, robot=ROBOT)


@contextmanager
def located(repository: Path):
    """RAX finds the library at $RAX_SKILL_LIBRARY/<robot>: point it at `repository` for the block."""
    repository = Path(repository)
    if repository.name != ROBOT:
        raise ValueError(f"a library repository is named after its robot ({ROBOT}), not {repository.name}")
    before = os.environ.get(rax.ENVIRONMENT)
    os.environ[rax.ENVIRONMENT] = str(repository.parent)
    try:
        yield repository
    finally:
        if before is None:
            os.environ.pop(rax.ENVIRONMENT, None)
        else:
            os.environ[rax.ENVIRONMENT] = before


def library_files(tree: Path) -> list[str]:
    """The library's files in `tree` (an adapter, or its copy in a workspace): README.md, INDEX.md and every file under
    skills/ (none when there is no skills/: an empty library), as sorted POSIX paths, without Python's caches (the
    __pycache__ directories and .pyc files the deployment leaves out: hermit.hosts.inputs), so an adapter and its
    deployed copy are the same library. A link anywhere is refused: none is ever read through."""
    from hermit.hosts.inputs import CACHES
    tree = Path(tree)
    found = []
    for name in ROOT_FILES:
        path = tree / name
        if path.is_symlink() or not path.is_file():
            raise rax.LibraryError(f"{name} must be a file of the library")
        found.append(name)
    skills = tree / SKILLS
    if skills.is_symlink() or (skills.exists() and not skills.is_dir()):
        raise rax.LibraryError("skills/ must be a directory of the library")
    for directory, dirs, files in os.walk(skills, followlinks=False):     # nothing when skills/ is absent
        here = Path(directory)
        for entry in [*dirs, *files]:
            if (here / entry).is_symlink():
                raise rax.LibraryError(f"{(here / entry).relative_to(tree)}: links are not allowed in the library")
        dirs[:] = [d for d in dirs if d not in CACHES]
        found += [(here / f).relative_to(tree).as_posix() for f in files if not f.endswith(".pyc")]
    return sorted(found)


def build(tree: Path, repository: Path) -> str:
    """A new repository at `repository` (named ROBOT) whose main is one commit of the library's files in `tree`, with
    an empty skills/.gitkeep when `tree` has none (as RAX's ensure_library starts a library): every file 100644, the
    fixed identity and date, so the same files give the same commit. Returns the commit."""
    repository = Path(repository)
    if repository.exists() or repository.is_symlink():
        raise rax.LibraryError(f"{repository} exists: a library repository is made fresh")
    files = library_files(tree)
    repository.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=repository)
    git("config", "user.name", "rax harness", cwd=repository)        # as RAX's ensure_library: its merges commit
    git("config", "user.email", "harness@rax.local", cwd=repository)
    shas = git("hash-object", "-w", "--no-filters", "--stdin-paths", cwd=repository,
               data="".join(str(Path(tree) / f) + "\n" for f in files).encode()).split()
    blobs = dict(zip(files, shas))
    if KEEP not in blobs:
        blobs[KEEP] = git("hash-object", "-w", "--stdin", cwd=repository, data=b"").strip()
    git("update-index", "--add", "--index-info", cwd=repository,
        data="".join(f"100644 {sha}\t{f}\n" for f, sha in sorted(blobs.items())).encode())
    tree_id = git("write-tree", cwd=repository).strip()
    commit = git("commit-tree", tree_id, "-m", BASE_MESSAGE, cwd=repository, env=BASE_IDENTITY).strip()
    git("update-ref", "refs/heads/main", commit, cwd=repository)
    git("reset", "-q", "--hard", "main", cwd=repository)
    return commit


def checkout(repository: Path, name: str, workspace: Path) -> dict:
    """RAX's checkout: the library cloned into `workspace`/skill-library on branch session/<name>."""
    with located(repository):
        return rax.checkout(config(name), workspace)


def merge(repository: Path, name: str, workspace: Path, message: str) -> dict:
    """RAX's merge (its harness tool `skill_library_merge`): the session branch of `workspace`/skill-library checked and
    merged into the repository's main."""
    with located(repository):
        return rax.merge(config(name), workspace, message)


def _head(git_dir: Path, ref: str) -> str | None:
    """A branch's commit read from a repository's files as data (its loose ref, else packed-refs), as RAX's merge reads
    a clone's branch: no git runs there."""
    loose = git_dir / "refs" / "heads" / ref
    if loose.is_file() and not loose.is_symlink():
        value = loose.read_text().strip()
        return value if re.fullmatch(r"[0-9a-f]{40}", value) else None
    packed = git_dir / "packed-refs"
    if packed.is_file() and not packed.is_symlink():
        for line in packed.read_text().splitlines():
            if line.endswith(f" refs/heads/{ref}"):
                value = line.split()[0]
                return value if re.fullmatch(r"[0-9a-f]{40}", value) else None
    return None


def export(repository: Path, base: str, out: Path) -> dict:
    """What a session merged into its library repository (which the agent could write): its main past `base`, as a git
    bundle in `out`. The repository's objects are copied without links (RAX's _copy_objects) into a fresh repository
    with no configuration or hooks of the agent's, and the bundle is made there. Returns the record the Evolver
    reads."""
    record = {"base": base, "head": None, "bundle": None}
    git_dir = Path(repository) / ".git"
    head = _head(git_dir, "main") if git_dir.is_dir() and not git_dir.is_symlink() else None
    record["head"] = head
    if head is None:
        record["error"] = "the library repository has no main branch"
        return record
    if head == base:
        return record                                       # nothing merged: no bundle
    with tempfile.TemporaryDirectory(prefix="rax-export-") as scratch:
        bare = Path(scratch) / "library.git"
        bare.mkdir()
        rax._copy_objects(git_dir / "objects", bare / "objects")
        (bare / "refs" / "heads").mkdir(parents=True)
        (bare / "refs" / "heads" / "main").write_text(head + "\n")
        (bare / "HEAD").write_text("ref: refs/heads/main\n")
        (bare / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
        try:
            ancestor = git("merge-base", "--is-ancestor", base, head, cwd=bare) is not None
        except rax.LibraryError:
            ancestor = False
        if not ancestor:
            record["error"] = "the library's main does not descend from the commit the session started from"
            return record
        held = holds_key(bare, base, head)
        if held:
            record["error"] = (f"the session's merges hold the value of {held}, which git keeps compressed where "
                               "Hermit's redaction cannot scrub it: none of them is exported")
            return record
        Path(out).mkdir(parents=True, exist_ok=True)
        git("bundle", "create", "-q", str(Path(out).resolve() / BUNDLE), "main", f"^{base}", cwd=bare)
    record["bundle"] = BUNDLE
    return record


def holds_key(repository: Path, base: str | None = None, head: str | None = None) -> str | None:
    """The name of a key-like variable of this process (hermit.redact.key_values: the keys the session was given)
    whose value is in one of the objects from `base` to `head` (their commits, trees and files, read one by one), or
    in any object of the repository when no range is given, or None. Hermit scrubs key values out of the files a run
    keeps; a git object is compressed, out of its reach."""
    from hermit.redact import key_values
    values = key_values()
    if not values:
        return None
    if head is None:
        command, ids = ["git", "cat-file", "--batch-all-objects", "--batch"], ""
    else:
        command = ["git", "cat-file", "--batch"]
        ids = git("rev-list", "--objects", "--no-object-names", head, f"^{base}", cwd=repository)
    with tempfile.TemporaryFile() as given:
        given.write(ids.encode())
        given.seek(0)
        reader = subprocess.Popen(command, cwd=repository, stdin=given,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env={**os.environ, **rax.GIT_ENV})
        read_all = False
        try:
            while header := reader.stdout.readline():
                parts = header.split()
                if len(parts) != 3:
                    raise rax.LibraryError(f"git cat-file: {header[:200]!r}")
                content = reader.stdout.read(int(parts[2]))
                reader.stdout.read(1)                       # the newline after each object
                held = next((name for name, value in values.items() if value in content), None)
                if held:
                    return held
            read_all = True
        finally:
            if not read_all:
                reader.kill()
            reader.stdout.close()
            reader.wait()
        if reader.returncode:
            raise rax.LibraryError(f"git cat-file exited {reader.returncode}")
    return None


def is_store(path: Path) -> bool:
    """Whether a directory is a git store, as git tells one: a HEAD and an objects/ directory (a .git, a bare
    repository, a submodule's store in .git/modules), neither it nor its objects/ a link."""
    path = Path(path)
    objects = path / "objects"
    try:
        return (not path.is_symlink() and path.is_dir() and os.path.lexists(path / "HEAD") and objects.is_dir()
                and not objects.is_symlink())
    except OSError:                                         # one that cannot be looked at cannot be read either
        return False


def _real_directory(path: Path) -> bool:
    try:
        return not path.is_symlink() and path.is_dir()
    except OSError:
        return False


def git_stores(top: Path) -> list[Path]:
    """Every git store under `top` (`top` included, and a store inside another), found without following a link; a
    directory that cannot be listed is passed over."""
    found = []
    if not _real_directory(Path(top)):
        return found
    for directory, dirs, _ in os.walk(top, followlinks=False):
        here = Path(directory)
        if is_store(here):
            found.append(here)
        dirs[:] = sorted(d for d in dirs if _real_directory(here / d))
    return found


def scrub(store: Path) -> str | None:
    """A git store kept with a run's directory (the session's library repository's, its clone's, or one the agent
    made): when one of its objects holds the value of a key the session was given (`holds_key`), or they cannot be
    read to tell, its objects/ is removed, since Hermit's redaction scrubs the files a run keeps as text, and git's
    objects are compressed; the rest of the store (its refs and logs: text) stays, and is scrubbed. The objects are read
    from a copy without links (RAX's _copy_objects), as `export` reads them: no git runs in the agent's repository.
    Returns what was found (the variable's name, or why the objects could not be read), or None."""
    from hermit.redact import key_values
    store = Path(store)
    if not is_store(store) or not key_values():
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="rax-scan-") as scratch:
            bare = Path(scratch) / "objects.git"
            bare.mkdir()
            rax._copy_objects(store / "objects", bare / "objects")
            (bare / "refs").mkdir()
            (bare / "HEAD").write_text("ref: refs/heads/main\n")
            (bare / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = true\n")
            held = holds_key(bare)
    except (rax.LibraryError, OSError, subprocess.SubprocessError) as exc:
        held = f"unreadable ({type(exc).__name__})"
    if held:
        shutil.rmtree(store / "objects", ignore_errors=True)
        if os.path.lexists(store / "objects"):
            held += "; its objects/ could not be removed"
    return held


def take_in(repository: Path, bundle: Path, record: dict, name: str, message: str) -> dict:
    """The Evolver's side: a session's bundle, fetched as data into a fresh clone of the Evolver's repository on branch
    session/<name>, merged by RAX's merge (every changed skill checked again). Returns RAX's reply."""
    with tempfile.TemporaryDirectory(prefix="rax-take-in-") as scratch:
        workspace = Path(scratch) / "workspace"
        clone = workspace / rax.LIBRARY_DIR
        workspace.mkdir()
        git("clone", "-q", "--no-hardlinks", str(Path(repository).resolve()), str(clone), cwd=workspace)
        git("fetch", "-q", "--no-tags", str(Path(bundle).resolve()), f"refs/heads/main:refs/heads/session/{name}",
            cwd=clone)
        fetched = git("rev-parse", f"refs/heads/session/{name}", cwd=clone).strip()
        if fetched != record.get("head"):
            return {"merged": False, "reason": f"the bundle's main is {fetched}, not the recorded {record.get('head')}"}
        reply = merge(repository, name, workspace, message)
        if reply.get("merged"):
            # RAX's merge checks the skills a branch changed, as git names them (a renamed skill's old path is not
            # among them); the adapter must pass the template's check over every skill: a merge it refuses (INDEX.md
            # gone, a link, a skill another uses renamed) is undone, and the step goes on without it
            try:
                tree = Path(scratch) / "merged"
                main_tree(repository, tree)
                found = problems(tree)
            except (rax.LibraryError, subprocess.SubprocessError, OSError) as exc:
                found = [f"{type(exc).__name__}: {exc}"]
            if found:
                git("reset", "-q", "--hard", str(reply["previous_main"]), cwd=repository)
                return {"merged": False, "head": reply.get("head"), "problems": found[:20],
                        "reason": f"RAX's merge took it in, but the merged library fails the template's check: "
                                  f"{found[0]}"[:500]}
        return reply


def problems(tree: Path) -> list[str]:
    """The library's problems as the template's check finds them (.hermit/check.py): its files (`library_files`: the
    root files, no link) and RAX's `validate_tree` over every skill (RAX's merge checks a branch's changed ones)."""
    try:
        files = library_files(tree)
    except rax.LibraryError as exc:
        return [str(exc)]
    found, _ = rax.validate_tree(Path(tree), [f for f in files if f != "README.md"])
    return found


def main_tree(repository: Path, into: Path) -> list[str]:
    """The repository's main written out into `into` (a new directory); returns its library files (`library_files`,
    which refuses a tree that is no library)."""
    into = Path(into)
    into.mkdir()
    archive = subprocess.run(["git", "archive", "--format=tar", "main"], cwd=repository, capture_output=True,
                             timeout=600, env={**os.environ, **rax.GIT_ENV})
    if archive.returncode:
        raise rax.LibraryError("git archive failed: " + archive.stderr.decode(errors="replace")[:300])
    subprocess.run(["tar", "-x", "-C", str(into)], input=archive.stdout, check=True, timeout=600)
    return library_files(into)


def write_tree(repository: Path, adapter: Path) -> list[str]:
    """The repository's main as the adapter's library: INDEX.md and skills/ replaced by main's (README.md is the
    template's, which no merge changes). Returns the library files now in the adapter."""
    adapter = Path(adapter)
    with tempfile.TemporaryDirectory(prefix="rax-tree-") as scratch:
        tree = Path(scratch) / "tree"
        files = main_tree(repository, tree)
        if (adapter / SKILLS).is_symlink():
            (adapter / SKILLS).unlink()
        shutil.rmtree(adapter / SKILLS, ignore_errors=True)
        if (tree / SKILLS).is_dir():                      # main may hold no skills/ (a session deleted its .gitkeep)
            shutil.copytree(tree / SKILLS, adapter / SKILLS)
        shutil.copyfile(tree / "INDEX.md", adapter / "INDEX.md")
    return files


def read_record(directory: Path) -> dict | None:
    """The export record `collect` wrote into a run's log (RECORD), or None."""
    path = Path(directory) / RECORD
    if path.is_symlink() or not path.is_file():
        return None
    try:
        value = json.loads(path.read_text())
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def readme() -> str:
    """The library's README as RAX's ensure_library writes it for this robot (its id: RAX's config.robot)."""
    return rax.README.format(robot=ROBOT, sections=", ".join(f"`## {s}`" for s in rax.SECTIONS),
                             run_keys=", ".join(f"`{k}`" for k in rax.RUN_KEYS),
                             image_kb=rax.MAX_IMAGE_BYTES // 1000, verified=rax.VERIFIED_MIN_RUNS)


def continual_learning_skill() -> str:
    """RAX's continual-learning agent skill (real/rainbow), rendered for this robot: its one variable is the robot's
    name (`{{ robot.name }}`)."""
    text = (Path(__file__).resolve().parent / "upstream" / "continual-learning.SKILL.md").read_text()
    return text.replace("{{ robot.name }}", ROBOT_NAME)
