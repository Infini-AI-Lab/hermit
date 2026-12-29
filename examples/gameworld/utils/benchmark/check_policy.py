"""Check the actual SIGame policy worker with one synthetic frame and no model or browser.

Use SIGame's Python with its services running and idle. The policy below is fixed by this
check. The host reads booleans only, never imports the policy and never reads credentials.
"""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Timer
from types import SimpleNamespace

from PIL import Image
from gpa.coding.materials import snapshot
from gpa.config import load_config
from gpa.execution.docker import preflight
from gpa.execution.resources import MIB
from gpa.execution.services import active_session
from gpa.realtime.policies import ProcessPolicy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from engine import PolicyHost  # noqa: E402


POLICY = '''
import errno
import os
from pathlib import Path
import socket

def step(frame, state):
    root = Path.cwd()
    checks = {
        "policy_readable": (root / "policy.py").is_file(),
        "host_marker_hidden": not (root.parent / "private-marker").exists(),
        "non_root": os.getuid() != 0,
    }
    scratch = root / "scratch" / "probe"
    scratch.write_text("ok")
    checks["scratch_writable"] = scratch.read_text() == "ok"
    try:
        (root / "new-file").touch()
        checks["policy_read_only"] = False
    except OSError as exc:
        checks["policy_read_only"] = exc.errno in (errno.EROFS, errno.EACCES)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            checks["inet_socket_denied"] = False
    except PermissionError:
        checks["inet_socket_denied"] = True
    return checks, state
'''


def main():
    preflight()
    session = active_session()
    if session is None:
        raise SystemExit("Start SIGame services before running the policy check.")
    config = load_config(Path(os.environ["SIGAME_ROOT"]) / "configs/single_agent.json", task_id="01_05")
    data = BytesIO()
    Image.new("RGB", (2, 2)).save(data, format="JPEG")
    frame = SimpleNamespace(identity=1, data=data.getvalue())
    with session.activity("probe"), session.group(768 * MIB, timeout=30) as group, TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "private-marker").touch()
        source = root / "source"
        source.mkdir()
        (source / "policy.py").write_text(POLICY)
        snapshot(source, root / "policy")
        host = PolicyHost(session, group, config, root)
        with session.play(group, browser=False) as slot:
            with closing(ProcessPolicy(host, root / "policy", root, prepaid=slot)) as worker:
                stop = Event()
                deadline = Timer(15, stop.set)
                deadline.start()
                try:
                    replies = worker.decide(frame, {}, SimpleNamespace(stop=stop))
                finally:
                    deadline.cancel()
                    deadline.join()
    if not replies or not isinstance(replies[0], dict):
        raise SystemExit("The policy check did not return a result.")
    checks = replies[0]
    print(json.dumps(checks, sort_keys=True))
    if len(checks) != 6 or not all(value is True for value in checks.values()):
        raise SystemExit("The policy isolation check failed.")


if __name__ == "__main__":
    main()
