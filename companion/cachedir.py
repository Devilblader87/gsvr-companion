"""User-selectable cache folder: resolving the chosen path, validating it, and moving an existing cache.

Pure stdlib, no Tk - used by gui.py (Controller) and tested headless (test_cachedir.py).
The chosen folder is used directly as the cache; only a bare drive root (D:\\ or /) is mapped to <root>GSVR\\cache.
"""
import ntpath, os, shutil

MIN_FREE_BYTES = 2 << 30            # warn below 2 GB free
SKIP_SUFFIXES = (".tmp", ".moving")  # half-written builds / copies are never moved


def is_root(p, mod=os.path):
    drive, rest = mod.splitdrive(p)
    if drive and not rest.strip("\\/"):
        return True
    n = mod.normpath(p)
    return mod.dirname(n) == n


def resolve(setting, default, mod=os.path):
    """Setting value ("" = default) -> the folder the companion really uses. A bare drive root gets GSVR\\cache."""
    s = (setting or "").strip()
    if not s:
        return default
    if mod is os.path:
        s = os.path.expanduser(s)
    if is_root(s, mod):
        drive = mod.splitdrive(s)[0]
        return mod.join(drive + mod.sep if drive else mod.normpath(s), "GSVR", "cache")
    return mod.normpath(s)


def _norm(p):
    return os.path.normcase(os.path.realpath(p))


def inside(child, parent):
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def free_bytes(path):
    """Free space of the drive holding `path` (nearest existing parent); None if unknown."""
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def fmt_bytes(n):
    if n is None:
        return "?"
    return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%.0f MB" % (n / 1e6)


def validate(path, game_roots=()):
    """-> (errors, warnings) as message lists for the final folder `path` (already resolved)."""
    errs, warns = [], []
    for g in game_roots:
        if g and inside(path, g):
            errs.append("The cache folder must not be inside a game install (%s)." % g)
            break
    if not errs:
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".gsvr-write-test")
            with open(probe, "w") as fh:
                fh.write("x")
            os.remove(probe)
        except OSError as e:
            errs.append("Cannot write to %s (%s)." % (path, e))
    fb = free_bytes(path)
    if not errs and fb is not None and fb < MIN_FREE_BYTES:
        warns.append("Only %s free on that drive (recommended: at least 2 GB)." % fmt_bytes(fb))
    return errs, warns


def list_files(root):
    """[(relpath, size)] of everything movable below root (no *.tmp)."""
    out = []
    for dp, _dn, fns in os.walk(root):
        for fn in fns:
            if fn.lower().endswith(SKIP_SUFFIXES):
                continue
            p = os.path.join(dp, fn)
            try:
                out.append((os.path.relpath(p, root), os.path.getsize(p)))
            except OSError:
                pass
    return out


def cache_size(root):
    return sum(s for _r, s in list_files(root)) if os.path.isdir(root) else 0


MOVE_MARGIN_BYTES = 10 << 30       # a move needs the cache size + this much free on the target drive (the cache keeps growing, Windows needs room)


def vrchat_running():
    """VRChat process present? An unreadable process list counts as running (the safe answer for a move)."""
    import subprocess, sys
    try:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq VRChat.exe", "/NH"], capture_output=True, text=True, errors="replace", timeout=10,
                               creationflags=0x08000000)
            return "vrchat.exe" in (r.stdout or "").lower()
        r = subprocess.run(["pgrep", "-f", "VRChat"], capture_output=True, text=True, timeout=10)
        return bool((r.stdout or "").strip())
    except Exception:                                   # noqa: BLE001
        return True


def move_check(src, dst, running=vrchat_running):
    """-> (ok, reason, needed_bytes, free_bytes): may the cache in `src` be moved to `dst` now? Refuses while VRChat runs and when the target drive
    lacks the cache size + MOVE_MARGIN_BYTES (what is already in dst from an interrupted earlier move counts as moved)."""
    need = cache_size(src)
    have = cache_size(dst) if os.path.isdir(dst) else 0
    need_more = max(0, need - have)
    free = free_bytes(dst)
    if running():
        return False, "vrchat", need_more, free
    if free is not None and free < need_more + MOVE_MARGIN_BYTES:
        return False, "space", need_more, free
    return True, "", need_more, free


def move_cache(src, dst, progress=None, cancel=None, log=print):
    """Copy src -> dst file by file; every copy is verified by size, and only then the old file is deleted (per file). Resumable: a file that is
    already in dst with the right size (an interrupted earlier move) is not copied again, its old copy is just removed. Cancel / any failure
    stops at once: every file is complete in src OR in dst, never half (copies go to *.moving first).
    Returns (ok, bytes_done, bytes_total)."""
    if not os.path.isdir(src):
        return True, 0, 0
    if _norm(src) == _norm(dst) or inside(dst, src) or inside(src, dst):
        log("[cache] source and target folder overlap - nothing moved")
        return False, 0, 0
    files = list_files(src)
    total = sum(s for _r, s in files)
    done = 0
    try:
        os.makedirs(dst, exist_ok=True)
        for rel, size in files:
            if cancel is not None and cancel.is_set():
                log("[cache] move cancelled - the rest stays in %s (run the move again to continue)" % src)
                return False, done, total
            a, b = os.path.join(src, rel), os.path.join(dst, rel)
            os.makedirs(os.path.dirname(b), exist_ok=True)
            if not (os.path.isfile(b) and os.path.getsize(b) == size):
                part = b + ".moving"
                shutil.copyfile(a, part)
                if os.path.getsize(part) != size or os.path.getsize(a) != size:
                    os.remove(part)
                    raise OSError("size mismatch for %s" % rel)
                os.replace(part, b)
            try:
                os.remove(a)                            # verified: the old copy goes now
            except OSError as e:
                log("[cache] could not delete old %s: %s" % (rel, e))
            done += size
            if progress:
                progress(done, total)
    except OSError as e:
        log("[cache] move failed: %s - nothing is lost, the rest stays in %s (run the move again to continue)" % (e, src))
        return False, done, total
    for dp, _dn, _fn in os.walk(src, topdown=False):
        if dp != src and not os.listdir(dp):
            try:
                os.rmdir(dp)
            except OSError:
                pass
    log("[cache] moved %d files (%s) to %s" % (len(files), fmt_bytes(total), dst))
    return True, done, total
