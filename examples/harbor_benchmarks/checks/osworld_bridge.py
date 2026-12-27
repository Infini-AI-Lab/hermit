"""Load the generated CLI + OSWorldSession. Replay HTTP responses without a guest or network."""
import asyncio
import base64
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import httpx

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


async def check(task, logs):
    root = task / "environment/desktop"
    sys.path.insert(0, str(root))
    try:
        # Never leave a __pycache__ in a locked build context.
        sys.dont_write_bytecode = True
        desktop = importlib.import_module("desktop")
        desktop.ROOT = root
        public = json.loads((root / "tests/osworld_task.json").read_text())
        assert "evaluator" not in public
        assert "evaluator" in json.loads((task / "tests/osworld_task.json").read_text())
        assert [x["type"] for x in public["config"]] == ["download", "open"]
        calls = []

        async def respond(request, *args, **kwargs):
            path = request.url.path
            calls.append(path)
            if path == "/screenshot":
                return httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}, request=request)
            if request.method == "GET":
                return httpx.Response(200, content=b"mock file", request=request)
            if path == "/execute":
                cmd = json.loads(request.content)["command"][-1]
                assert "pyautogui.click(12, 16)" in cmd
            return httpx.Response(200, json={"status": "success", "returncode": 0}, request=request)

        with (patch.dict(os.environ, {"OSWORLD_DOWNLOAD_CACHE_DIR": str(logs / "cache")}),
              patch.object(httpx.AsyncClient, "send", side_effect=respond)):
            await desktop.run("", logs)
            await desktop.run("pyautogui.click(12, 16)", logs)
            await desktop.run("DONE", logs)
            try:
                await desktop.run("WAIT", logs)
            except RuntimeError as err:
                assert "episode has ended" in str(err)
            else:
                raise AssertionError("post-terminal action accepted")
        for path in ("/screen_size", "/setup/upload", "/setup/open_file", "/execute"):
            assert calls.count(path) == 1, calls
        assert calls.count("/screenshot") == 3
        assert (logs / "desktop.png").read_bytes() == PNG
        trace = json.loads((logs / "trajectory.json").read_text())
        assert trace["action_history"] == ["pyautogui.click(12, 16)", "DONE"]
        print("PASS", task.name, "simulated HTTP")
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    tasks = sorted((Path(sys.argv[1]) / "tasks").glob("libreoffice_*"))
    assert tasks
    for task in tasks:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(check(task.resolve(), Path(tmp)))
