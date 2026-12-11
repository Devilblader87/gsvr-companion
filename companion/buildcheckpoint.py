"""Thread-local cooperative checkpoints for in-process converter loops.

Every explicit loop iteration is a pause point (N=1); a native call within an
iteration must itself be bounded, as the DXT encoder bounds its block batches.
"""
import contextlib
import threading

_local = threading.local()


def checkpoint():
    callback = getattr(_local, "callback", None)
    if callback is not None:
        callback()


@contextlib.contextmanager
def scope(callback):
    previous = getattr(_local, "callback", None)
    _local.callback = callback
    try:
        yield
    finally:
        _local.callback = previous
