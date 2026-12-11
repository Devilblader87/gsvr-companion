"""Converter equivalence: a converter update that provably writes the SAME pack bytes keeps the players' packs.

Every cache key ends in a converter version that is a hash of converter SOURCE TEXT (builder.Converter: the 18 modules of
tools/pack.py; nfsu2 / ut2004 / gtavc: their converter files, gtavc also per pack kind). A pure speed-up therefore changed
the key and every player rebuilt every pack once (and kept the old copy next to it), although not one output byte
differed - e.g. the navigation speed-up of 0.9.67-beta.24 (881592e93) for every Half-Life family map.

canonical(converter, raw) maps the version of THIS build to the oldest version that is proven byte-identical, so the
key - and with it the cache file name, status rows, prune rules, everything that reads `.version` - simply stays the
old one. Unknown versions map to themselves (= today's behaviour: rebuild). The table is data in convequiv_table.py and
is written ONLY by tools/converter_equiv.py, which builds a corpus with both converter trees and adds a row only when
every pack is sha256-identical (docs/design/converter_equiv.md). GSVR_NO_CONV_EQUIV=1 switches the mapping off.
Stdlib only.
"""
import os

try:
    from convequiv_table import TABLE
except Exception:                                  # noqa: BLE001 - a missing / broken table means "no equivalences", never a crash
    TABLE = {}

ENV_OFF = "GSVR_NO_CONV_EQUIV"
MAX_CHAIN = 64


def canonical(converter, raw, table=None):
    """converter = the entry script name ('pack.py', 'nfsu2_pack.py', 'ut2004_pack.py', 'gtavc_pack.py'); raw = the version string
    this build computes. -> the oldest equivalent version, or raw itself."""
    if not raw or os.environ.get(ENV_OFF) == "1":
        return raw
    rows = (TABLE if table is None else table).get(os.path.basename(converter or "")) or {}
    v, seen = raw, set()
    while v in rows and v not in seen and len(seen) < MAX_CHAIN:
        seen.add(v)
        nxt = rows[v]
        if not isinstance(nxt, str) or not nxt:
            break
        v = nxt
    return v


def aliases(converter, version, table=None):
    """Every OTHER version that is byte-identical to `version` (maps to the same oldest version), newest table rows last. A pack
    built under one of them (e.g. by a build released before its row existed) may be adopted under the canonical key."""
    if os.environ.get(ENV_OFF) == "1":
        return []
    t = TABLE if table is None else table
    rows = t.get(os.path.basename(converter or "")) or {}
    root = canonical(converter, version, t)
    return [v for v in rows if v != version and canonical(converter, v, t) == root] + ([root] if root != version else [])


def problems(table=None):
    """-> list of text problems of a table (cycles, bad shapes); [] = fine. Used by tools/converter_equiv.py check and the tests."""
    out = []
    t = TABLE if table is None else table
    if not isinstance(t, dict):
        return ["table is not a dict"]
    for conv, rows in t.items():
        if not isinstance(rows, dict):
            out.append("%s: rows are not a dict" % conv)
            continue
        for new, old in rows.items():
            if not (isinstance(new, str) and isinstance(old, str) and new and old):
                out.append("%s: bad row %r -> %r" % (conv, new, old))
            elif new == old:
                out.append("%s: %s maps to itself" % (conv, new))
        for new in rows:
            v, seen = new, set()
            while v in rows:
                if v in seen:
                    out.append("%s: cycle through %s" % (conv, new))
                    break
                seen.add(v)
                v = rows[v]
    return out
