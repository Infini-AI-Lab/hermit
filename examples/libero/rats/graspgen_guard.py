"""GraspGen's ZMQ server (NVlabs/GraspGen client-server/graspgen_server.py) with its requests decoded without pickle.

GraspGen's wire format is msgpack with msgpack_numpy, whose decoder unpickles an array of dtype object
(msgpack_numpy.decode: `kind == b'O'` -> pickle.loads). RATs' programs reach GraspGen's port from the RATs actor's
sandbox, and the server runs outside it: one such request would run its code there. RATs' own client sends point
clouds of floats, which decode as before; an object array is refused, as a request error (the server answers it with
{"error": ...} and serves on). Nothing else of GraspGen changes.

serve.sh starts GraspGen through RATs' own launcher (rats.serving.launch_graspgen_server) with `graspgen-python` as
its interpreter, which runs this file under GraspGen's venv:

    HERMIT_GRASPGEN_PYTHON=<GraspGen>/.venv/bin/python graspgen-python <server script> [its arguments]
"""
from __future__ import annotations

from pathlib import Path
import runpy
import sys


def refuse_object_arrays() -> None:
    """msgpack_numpy's decoder, refusing what it would unpickle (its unpack functions look `decode` up per call)."""
    import msgpack_numpy
    decode = msgpack_numpy.decode

    def guarded(obj, chain=None):
        if isinstance(obj, dict) and obj.get(b"nd") is True and obj.get(b"kind") == b"O":
            raise ValueError("an object array is refused: msgpack_numpy would unpickle it")
        return decode(obj, chain)

    msgpack_numpy.decode = guarded


def main(argv: list[str]) -> None:
    if not argv:
        sys.exit("graspgen_guard.py: GraspGen's server script and its arguments")
    refuse_object_arrays()
    script = argv[0]
    sys.argv = list(argv)
    sys.path[0] = str(Path(script).resolve().parent)       # as `python <script>` sets it
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
