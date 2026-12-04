#!/usr/bin/env python3
"""On-disk cache for NFSU2 converter *region context* (T6, docs/conversion_recipes.md 3.4).

The city converter runs one subprocess per streaming tile.  Every one of them used to rebuild the
same region plan (road graph, GroundIndex, scenery counter, traffic routes: ~2 s) and to JDLZ-decode
the same LOC4DYNTEX.BIN container (~2.5 s).  Both are identical for every tile of an install, so the
first process computes them and stores the result here; the other tile processes load it.

BYOG: the cache holds derived data only (no bytes are shipped).  It lives in the companion cache dir
(converter subprocesses run with cwd = that dir) or in $NFSU2_CACHE_DIR.  Nothing under this dir is
ever committed.

Key: cache schema version + converter version (nfsu2_pack.VERSION) + the call parameters + SHA-256
of every input file.  Any converter update or changed game file therefore misses and recomputes.
Cross-process safety: an exclusive file lock (fcntl / msvcrt) around the compute-and-write step; the
file itself is replaced atomically, so a reader never sees a half-written pickle.  A corrupt cache
file is deleted and rebuilt instead of failing the pack build.

Env:
  NFSU2_CACHE_DIR  cache root (default: <cwd>/.nfsu2cache)
  NFSU2_NO_CACHE=1 disable both read and write (the companion can force a cold convert)
"""
import errno, hashlib, json, os, pickle, time, zlib

CACHE_VERSION = 1                      # bump when the key layout or the stored payload changes
ENV_DIR = "NFSU2_CACHE_DIR"
ENV_OFF = "NFSU2_NO_CACHE"
LOCK_TIMEOUT = 600.0                   # seconds; a plan / container build is < 10 s, this is only a guard
STATS = {"plan_hit": 0, "plan_miss": 0, "tpk_hit": 0, "tpk_miss": 0}
_VER = None


def cache_dir():
    """cache root (not created here); $NFSU2_CACHE_DIR wins, else <cwd>/.nfsu2cache (the companion runs converters in its cache dir)."""
    return os.environ.get(ENV_DIR) or os.path.join(os.getcwd(), ".nfsu2cache")


def enabled():
    return os.environ.get(ENV_OFF, "").strip().lower() not in ("1", "true", "yes", "on")


def converter_version():
    """the converter version the cache is keyed by: nfsu2_pack.VERSION + pack revision (lazy import, no cycle at module load)."""
    global _VER
    if _VER is None:
        try:
            import nfsu2_pack as P
            _VER = "%s-r%d" % (P.VERSION, P.PACK_REV)
        except Exception:                                            # noqa: BLE001 - cache must never break a convert
            _VER = "unknown"
    return _VER


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def key(namespace, params, files, version=None):
    """stable cache key. files = [(label, path)] in a fixed order; missing files hash as 'missing' (a file
    appearing / disappearing changes the key too). -> hex digest."""
    h = hashlib.sha256()
    h.update(("nfsu2cache-%d\n%s\n" % (CACHE_VERSION, namespace)).encode())
    h.update(((version if version is not None else converter_version()) + "\n").encode())
    h.update(json.dumps(params, sort_keys=True, default=repr).encode() + b"\n")
    for label, path in files:
        h.update(("%s\0" % label).encode())
        try:
            h.update(_sha256_file(path).encode())
        except (OSError, IOError):
            h.update(b"missing")
        h.update(b"\n")
    return h.hexdigest()


def cache_path(tag, keyhex):
    return os.path.join(cache_dir(), "%s-%s.pkl" % (tag, keyhex))


class FileLock:
    """exclusive advisory lock on <path>.lock, works on POSIX (fcntl.flock) and Windows (msvcrt.locking)."""

    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.path, self.timeout, self.fh = path, timeout, None

    def acquire(self):
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"\0")
                    fh.flush()
                fh.seek(0)
                end = time.monotonic() + self.timeout
                while True:
                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= end:
                            fh.close()
                            return False
                        time.sleep(0.05)
            else:
                import fcntl
                end = time.monotonic() + self.timeout
                while True:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except (OSError, IOError) as e:
                        if e.errno not in (errno.EACCES, errno.EAGAIN):
                            raise
                        if time.monotonic() >= end:
                            fh.close()
                            return False
                        time.sleep(0.05)
            self.fh = fh
            return True
        except Exception:                                            # noqa: BLE001 - fall back to an uncached compute
            fh.close()
            raise

    def release(self):
        fh, self.fh = self.fh, None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def _read(path):
    """-> (value, True) on a valid cache entry, (None, False) on a miss / corrupt entry (corrupt is deleted)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except (OSError, IOError):
        return None, False
    try:
        return pickle.loads(zlib.decompress(raw)), True
    except Exception:                                                # noqa: BLE001 - truncated / old / foreign file
        try:
            os.remove(path)
        except OSError:
            pass
        return None, False


def _write(path, value):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), time.time_ns())
    try:
        with open(tmp, "wb") as fh:
            fh.write(zlib.compress(pickle.dumps(value, 4), 3))
        os.replace(tmp, path)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def cached(tag, keyhex, compute):
    """load <tag>-<key>.pkl or compute it once (file lock, double-checked) and store it atomically."""
    if tag + "_hit" in STATS:
        hit, miss = tag + "_hit", tag + "_miss"
    else:
        hit = miss = None
    path = cache_path(tag, keyhex)
    value, ok = _read(path)
    if ok:
        if hit:
            STATS[hit] += 1
        return value
    lock = FileLock(path + ".lock")
    held = False
    try:
        held = lock.acquire()
    except Exception:                                                # noqa: BLE001 - no lock available: still convert
        held = False
    if not held:                                                     # lock timeout / unsupported FS: compute without caching
        value = compute()
        if miss:
            STATS[miss] += 1
        return value
    try:
        value, ok = _read(path)                                      # another worker may have finished while we waited
        if ok:
            if hit:
                STATS[hit] += 1
            return value
        value = compute()
        try:
            _write(path, value)
        except OSError:
            pass                                                     # read-only cache dir: the pack still builds
        if miss:
            STATS[miss] += 1
        return value
    finally:
        lock.release()


def reset_stats():
    for k in STATS:
        STATS[k] = 0


def stats():
    return dict(STATS)
