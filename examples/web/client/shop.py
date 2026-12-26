"""The only WebShop code mounted in the agent workspace."""
import json
from pathlib import Path
import socket
import sys


def request(address, **message):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(60)
        sock.connect(str(address))
        sock.sendall(json.dumps(message).encode() + b"\n")
        response = json.loads(sock.makefile("rb").readline())
    if "error" in response:
        raise RuntimeError(response["error"])
    return response


if __name__ == "__main__":
    token = Path(".session").read_text()
    print(json.dumps(request("store/shop.sock", token=token, action=sys.argv[1]), ensure_ascii=False))
