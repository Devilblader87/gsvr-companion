"""Optional native kernel for the collision traces of tools/navgen.py (Clip.contents / Clip._trace1).

navgen's flood and the node graph's link / walk passes spend about half of a big map's build time in two small
functions (cProfile 2026-12-10, docs/research/converter_pack_pipeline_2026-12-10.md). tools/native/gstrace.c is the same
code in C with the same expression order in IEEE doubles, so every result is bit-identical; measured 2.15x on the
navigation stages of a big map, same pack bytes.

Rules (Bestandsschutz):
  * The Python code in navgen.py stays the reference and the DEFAULT. The library is used only with GSVR_NATIVE_TRACE=1
    in the environment, only when tools/native/gstrace.{dll,so,dylib} loads, and only after a self-test on THIS map:
    SELFTEST_N pseudo-random segments and points through both implementations, compared bit for bit (fraction, plane
    normal incl. the sign of zero, start-solid / all-solid, leaf contents). One difference -> Python for the whole
    map and one line on stderr.
  * Nothing else changes: the callers, their order and their arithmetic stay in Python.
Stdlib only (ctypes is imported when the library is first wanted).
"""
import os
import struct
import sys

ENV = "GSVR_NATIVE_TRACE"
SELFTEST_N = 1500
HERE = os.path.dirname(os.path.abspath(__file__))
_LIB = [None, False]            # [library or None, tried]
_PACK = struct.Struct("<4d2?").pack


def enabled():
    return os.environ.get(ENV, "") == "1"


def lib_names():
    if sys.platform == "win32":
        return ("gstrace.dll",)
    if sys.platform == "darwin":
        return ("gstrace.dylib", "gstrace.so")
    return ("gstrace.so",)


def load(folder=None):
    """-> the ctypes library or None (missing file, wrong architecture, no ctypes: all mean 'use Python')."""
    if folder is None and _LIB[1]:
        return _LIB[0]
    lib = None
    try:
        import ctypes
        d = folder or os.path.join(HERE, "native")
        for name in lib_names():
            p = os.path.join(d, name)
            if os.path.isfile(p):
                lib = ctypes.CDLL(p)
                D = ctypes.c_double
                lib.gs_contents.argtypes = [ctypes.c_void_p, ctypes.c_int, D, D, D]
                lib.gs_contents.restype = ctypes.c_int
                lib.gs_trace1.argtypes = [ctypes.c_void_p, ctypes.c_int, D, D, D, D, D, D, ctypes.c_void_p]
                lib.gs_trace1.restype = ctypes.c_int
                break
    except Exception:                              # noqa: BLE001 - an optional speed-up must never cost the map
        lib = None
    if folder is None:
        _LIB[0], _LIB[1] = lib, True
    return lib


def _bind(clip, lib):
    """-> (contents, _trace1) closures over C arrays of the clip's planes / nodes (the arrays live as long as the closures)."""
    import ctypes
    from array import array

    class ClipT(ctypes.Structure):
        _fields_ = [(n, ctypes.c_void_p) for n in ("px", "py", "pz", "pd", "pt", "npl", "c0", "c1")]
    keep = [array("d", getattr(clip, n)) for n in ("px", "py", "pz", "pd")] + [array("i", getattr(clip, n)) for n in ("pt", "npl", "c0", "c1")]
    ct = ClipT(*[k.buffer_info()[0] for k in keep])
    ctx = ctypes.addressof(ct)
    out = (ctypes.c_double * 4)()
    outp = ctypes.addressof(out)
    gs_contents, gs_trace1 = lib.gs_contents, lib.gs_trace1

    def contents(num, x, y, z, _keep=(keep, ct)):
        return gs_contents(ctx, num, x, y, z)

    def _trace1(head, x1, y1, z1, x2, y2, z2):
        fl = gs_trace1(ctx, head, x1, y1, z1, x2, y2, z2, outp)
        return [out[0], out[1], out[2], out[3], bool(fl & 1), bool(fl & 2)]
    return contents, _trace1


def _samples(clip, n):
    """Deterministic test segments inside (and a little around) the world model: (head, a, b) with long, short and vertical ones."""
    mn, mx = clip.models[0][2], clip.models[0][3]
    lo = [min(mn[k], mx[k]) - 64.0 for k in range(3)]
    span = [max(abs(mx[k] - mn[k]), 256.0) + 128.0 for k in range(3)]
    heads = [h for h in clip.world if h is not None]
    for m in clip.models[1:9]:                      # a few brush models too (their trees are tiny and hit other code paths)
        heads += [h for h in m[0] if h is not None]
    s = 0x2545F491

    def rnd():
        nonlocal s
        s = (s * 1103515245 + 12345) & 0x7FFFFFFF
        return s / 2147483648.0
    for i in range(n):
        a = [lo[k] + span[k] * rnd() for k in range(3)]
        kind = i % 4
        if kind == 0:
            b = [lo[k] + span[k] * rnd() for k in range(3)]
        elif kind == 1:
            b = [a[0], a[1], a[2] - 9999.9 * rnd()]
        elif kind == 2:
            b = [a[k] + 64.0 * (rnd() - 0.5) for k in range(3)]
        else:
            b = [float(round(a[0] / 16.0) * 16), float(round(a[1] / 16.0) * 16), a[2] + 72.0]      # on-plane coordinates
        yield heads[i % len(heads)], a, b


def selftest(clip, contents, trace1, n=SELFTEST_N):
    """True when the candidate functions give the class's Python results bit for bit on n samples."""
    cls = type(clip)
    for head, a, b in _samples(clip, n):
        want = cls._trace1(clip, head, a[0], a[1], a[2], b[0], b[1], b[2])
        got = trace1(head, a[0], a[1], a[2], b[0], b[1], b[2])
        if _PACK(*want) != _PACK(*got):
            return False
        if cls.contents(clip, head, b[0], b[1], b[2]) != contents(head, b[0], b[1], b[2]):
            return False
    return True


def detach(clip):
    for k in ("contents", "_trace1"):
        clip.__dict__.pop(k, None)
    clip.__dict__["native"] = False


def attach(clip, lib=None, force=False):
    """Switch one navgen.Clip to the native kernel -> True when it is active. No-op (False) unless enabled() or force."""
    detach(clip)
    if not (force or enabled()):
        return False
    try:
        lib = lib or load()
        if lib is None or not clip.npl:
            return False
        contents, trace1 = _bind(clip, lib)
        if not selftest(clip, contents, trace1):
            sys.stderr.write("gstrace: self-test mismatch - using the Python traces for this map\n")
            return False
        clip.__dict__["contents"], clip.__dict__["_trace1"] = contents, trace1
        clip.__dict__["native"] = True
        return True
    except Exception as ex:                        # noqa: BLE001
        sys.stderr.write("gstrace: %s - using the Python traces\n" % (str(ex)[:120],))
        detach(clip)
        return False
