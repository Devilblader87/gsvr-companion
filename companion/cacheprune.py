"""Stale converter-version packs in the cache folder (comp-perf, 2026-12-10). Stdlib only.

Every pack file is <stem>-<16 hex input hash>-<version>[-z<8 hex>][-<tail>...]<ext> (version = v-<12 hex> / s-<12 hex>: the converter that built it).
A converter update never hits the old keys again, so they are dead weight (the owner PC held ~15 GB of gtavc packs of 15 old converter versions;
builder.prune_cache only knew *.bin of the HL family). Rule, per pack (stem + tail + extension), independent of which builder is active:
  keep every file of the NEWEST version of that pack (newest = the version whose newest file is most recent; a cache hit touches its file),
  keep the single newest file of the other versions (the "previous" pack), delete the rest.
So the current pack is never deleted, a pack whose game is not installed right now keeps its newest copy, and nothing is guessed from builder state.
Files that do not look like a versioned pack (work folders, *.tmp / *.part / *.moving / *.prezfix, rose / ro packs, json settings) are never touched.
  python3 companion/cacheprune.py <cache dir> [--apply]      dry run by default"""
import os, re, sys

PACK = re.compile(r"^(?P<stem>.+?)-(?P<hash>[0-9a-f]{16})-(?P<ver>[vs]-[0-9a-f]{12})(?P<z>-z[0-9a-f]{8})?(?P<tail>(?:-[a-z0-9]{1,8})*)(?P<ext>\.[a-z0-9]{2,6})$")
SKIP_EXT = (".tmp", ".part", ".moving", ".prezfix", ".bak", ".lock", ".log")


def scan(cache_dir):
    """[(stem key, version, mtime, size, name)] of every versioned pack directly inside cache_dir"""
    out = []
    try:
        it = os.scandir(cache_dir)
    except OSError:
        return out
    with it:
        for e in it:
            try:
                if not e.is_file() or e.name.lower().endswith(SKIP_EXT):
                    continue
                m = PACK.match(e.name)
                if not m:
                    continue
                st = e.stat()
                out.append(((m["stem"], m["tail"], m["ext"]), m["ver"], st.st_mtime, st.st_size, e.name))
            except OSError:
                continue
    return out


def plan(cache_dir, files=None):
    """-> [(name, size)] to delete"""
    groups = {}
    for key, ver, mt, size, name in (files if files is not None else scan(cache_dir)):
        groups.setdefault(key, {}).setdefault(ver, []).append((mt, size, name))
    doomed = []
    for key, vers in groups.items():
        if len(vers) < 2:
            continue
        order = sorted(vers, key=lambda v: max(f[0] for f in vers[v]), reverse=True)       # newest version first
        keep_prev = None
        for v in order[1:]:
            fs = sorted(vers[v], reverse=True)
            if keep_prev is None:
                keep_prev = fs[0][2]                                                         # the previous pack: its newest file
                doomed += [(n, s) for _m, s, n in fs[1:]]
            else:
                doomed += [(n, s) for _m, s, n in fs]
    return doomed


def prune(cache_dir, log=print, apply=True, files=None):
    """-> (files removed / planned, bytes)"""
    doomed = plan(cache_dir, files)
    freed = 0
    n = 0
    for name, size in doomed:
        if apply:
            try:
                os.remove(os.path.join(cache_dir, name))
            except OSError:
                continue
            if name.endswith(".bin"):
                try:
                    os.remove(os.path.join(cache_dir, name[:-4] + ".deps.json"))
                except OSError:
                    pass
        n += 1
        freed += size
    if n:
        log("cache: %s %d packs of older converter versions (%.1f GB)" % ("removed" if apply else "would remove", n, freed / 1e9))
    return n, freed


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    n, b = prune(sys.argv[1], apply="--apply" in sys.argv)
    print("%d files, %.2f GB %s" % (n, b / 1e9, "removed" if "--apply" in sys.argv else "(dry run)"))
