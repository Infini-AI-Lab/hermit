"""GraspGen's ZMQ server (NVlabs/GraspGen client-server/graspgen_server.py) with the requests refused that would run
code in it or stop it.

RATs' programs reach GraspGen's port from the RATs actor's sandbox, and the server runs outside it, as the user who
started serve.sh. GraspGen's wire format is msgpack with msgpack_numpy, and GraspGen's server loop has two openings:

- msgpack_numpy's decoder builds an array of Python objects from a request: it unpickles one of kind O
  (`pickle.loads`), and builds one of an object type under any other kind, or of a structured type with an object
  field, over the request's own bytes (`np.ndarray(buffer=...)`), whose elements are then pointers the request chose
  and GraspGen reads (`np.asarray(point_cloud, dtype=np.float32)`). Every array whose type holds Python objects is
  refused before it is built.
- The server reads one ZMQ frame of a request and then replies, which ZMQ refuses while the request's other frames are
  unread: the error leaves the server's loop, and GraspGen stops, for every row. A request of more than one frame is
  read whole and answered as an error.

RATs' own client sends point clouds of floats in one frame, which decode and are answered as before; a refused
request is answered with {"error": ...}, as any request GraspGen cannot handle, and the server serves on. Nothing else
of GraspGen changes.

serve.sh starts GraspGen through RATs' own launcher (rats.serving.launch_graspgen_server) with `graspgen-python` as
its interpreter, which runs this file under GraspGen's venv:

    HERMIT_GRASPGEN_PYTHON=<GraspGen>/.venv/bin/python graspgen-python <server script> [its arguments]
"""
from __future__ import annotations

from pathlib import Path
import runpy
import sys

# What the server answers a request of more than one frame (its action is unknown to GraspGen: an error reply)
FRAMES_REFUSED = "refused: a request in more than one ZMQ frame"


def refuse_object_arrays() -> None:
    """msgpack_numpy's decoder, refusing every array whose type holds Python objects before it is built (its unpack
    functions look `decode` up per call)."""
    import msgpack_numpy
    import numpy as np
    decode = msgpack_numpy.decode

    def refusal(obj: dict) -> str | None:
        """Why the array msgpack_numpy would decode from `obj` is refused (its type read as msgpack_numpy reads it),
        or None."""
        if obj.get(b"kind") == b"O":
            return "an array of Python objects is refused (msgpack_numpy would unpickle it)"
        try:
            descr = obj[b"type"]
            if obj.get(b"kind") == b"V":
                descr = [tuple(msgpack_numpy.tostr(t) if type(t) is bytes else t for t in d) for d in descr]
            dtype = np.dtype(msgpack_numpy._unpack_dtype(descr))
        except Exception as exc:                         # noqa: BLE001 - no type numpy reads: nothing to build
            return f"an array of no type numpy reads is refused ({type(exc).__name__})"
        if dtype.hasobject:
            return "an array of Python objects is refused (msgpack_numpy would build it over the request's bytes)"
        return None

    def guarded(obj, chain=None):
        why = refusal(obj) if isinstance(obj, dict) and b"nd" in obj else None
        if why:
            raise ValueError(why)
        return decode(obj, chain)

    msgpack_numpy.decode = guarded


def one_frame_requests() -> None:
    """A reply socket's recv reading a request of more than one frame whole, and handing the server one it answers
    with an error (GraspGen's loop reads one frame with socket.recv, then sends)."""
    import msgpack
    import zmq
    recv = zmq.Socket.recv
    refused = msgpack.packb({"action": FRAMES_REFUSED}, use_bin_type=True)

    def guarded(self, flags=0, copy=True, track=False):
        frame = recv(self, flags, copy=copy, track=track)
        if self.getsockopt(zmq.TYPE) == zmq.REP and self.getsockopt(zmq.RCVMORE):
            while self.getsockopt(zmq.RCVMORE):
                recv(self, flags)
            return refused
        return frame

    zmq.Socket.recv = guarded


def main(argv: list[str]) -> None:
    if not argv:
        sys.exit("graspgen_guard.py: GraspGen's server script and its arguments")
    refuse_object_arrays()
    one_frame_requests()
    script = argv[0]
    sys.argv = list(argv)
    sys.path[0] = str(Path(script).resolve().parent)       # as `python <script>` sets it
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
