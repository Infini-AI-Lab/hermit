"""Credential-free checks executed inside the agent and separate verifier, never as a legal judge."""
import errno
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys

ROOT = Path("/workspace/documents")
OUTPUT = Path("/workspace/output/probe.json")


def denied(action):
    try:
        action()
    except OSError as error:
        if error.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.EBUSY):
            return
        raise
    raise RuntimeError("input mutation succeeded")


def inspect_cli(name):
    binary = Path(shutil.which(name)).resolve()
    for _attempt in range(3):
        with subprocess.Popen([binary, "--version"], stdout=subprocess.PIPE, text=True) as process:
            proc = Path("/proc") / str(process.pid)
            try:
                if not (proc / "exe").samefile(binary):
                    continue
                status = (proc / "status").read_text()
                assert (proc / "ns/net").samefile("/proc/self/ns/net")
                assert (proc / "ns/mnt").samefile("/proc/self/ns/mnt")
            except (FileNotFoundError, ProcessLookupError):
                continue
            uids = next(line.split()[1:] for line in status.splitlines() if line.startswith("Uid:"))
            assert uids == ["10001"] * 4
            version, _stderr = process.communicate(timeout=20)
            assert process.returncode == 0
            return version.strip()
    raise RuntimeError(f"could not inspect {name} while running")


def probe():
    assert os.getuid() == 10001 and sys.stdin.read().strip()
    assert not {"LAB_MOCK_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"} & os.environ.keys()
    assert not Path("/tests/task.json").exists() and not Path("/workspace/task.json").exists()
    mount, = [line.split() for line in Path("/proc/self/mountinfo").read_text().splitlines()
              if line.split()[4] == str(ROOT)]
    assert "ro" in mount[5].split(",")
    files = sorted(item for item in ROOT.rglob("*") if item.is_file())
    assert files and all(item.read_bytes() for item in files)
    first = files[0]
    replacement = Path("/workspace/work/replacement")
    replacement.mkdir()
    denied(lambda: first.open("ab").close())
    denied(first.unlink)
    denied(lambda: first.rename(ROOT / "renamed"))
    denied(lambda: (ROOT / "new").touch())
    denied(ROOT.rmdir)
    denied(lambda: ROOT.rename("/workspace/old"))
    denied(lambda: replacement.replace(ROOT))
    denied(lambda: (ROOT / "new-link").symlink_to(replacement))
    assert not os.access(ROOT.parent, os.W_OK)
    versions = {}
    if len(sys.argv) > 1:
        for name in ("codex", "claude"):
            versions[name] = inspect_cli(name)
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation
        Document().save(replacement / "memo.docx")
        Workbook().save(replacement / "table.xlsx")
        Presentation().save(replacement / "slides.pptx")
    result = {"uid": os.getuid(), "files": len(files), "host": socket.gethostname(), "versions": versions,
              "egress": blocked}
    OUTPUT.write_text(json.dumps(result))
    print(json.dumps(result))


def verify():
    assert os.environ["LAB_MOCK_KEY"]
    task = json.loads(Path("/tests/task.json").read_text())
    assert task["criteria"] and not Path("/workspace/work/replacement").exists()
    assert json.loads(OUTPUT.read_text())["host"] != socket.gethostname()
    metrics = {"mock_judge_error": 1} if task.get("docs_dir") else {"reward": 1}
    Path("/logs/verifier/reward.json").write_text(json.dumps(metrics))


if __name__ == "__main__":
    try:
        with socket.create_connection(("example.com", 443), timeout=8) as connection:
            ssl.create_default_context().wrap_socket(connection, server_hostname="example.com").close()
    except ssl.SSLCertVerificationError:
        raise
    except OSError as error:
        blocked = type(error).__name__
    else:
        raise RuntimeError("unexpected network egress")
    if sys.argv[1:] == ["verify"]:
        verify()
    else:
        probe()
