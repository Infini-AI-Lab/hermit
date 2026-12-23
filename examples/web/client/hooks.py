"""Start an episode and bind the simulator client into a Codex workspace."""
from pathlib import Path
import shutil

from shop import request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "runtime"


def prepare(task, work):
    session = request(ROOT / "public/shop.sock", token=task["session"], open=True)
    if not session.get("done") and session["instruction"] != task["instruction"]:
        request(ROOT / "public/shop.sock", token=task["session"], close=True)
        raise ValueError("WebShop goal changed, rebuild tasks with this catalogue")
    (work / ".session").write_text(task["session"])
    shutil.copyfile(HERE / "shop.py", work / "shop.py")
    return [{"source": ROOT / "public", "at": "store"}]
