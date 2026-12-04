#!/usr/bin/env python3
"""Z-fighting pass + lint over finished map packs (docs/zfix.md; geometry core: tools/zfix.py). Stdlib only, deterministic.

  zfix_pack.py lint  <pack>... [--json out.json] [--max N] [--top K]   coplanar overlapping pairs per pack (exit 1 when any pack has
                                                                         more than N unresolved pairs; default N = 0)
  zfix_pack.py apply <pack> [--out <pack2>] [--json stats.json]        resolve them in place (or into --out) and add the ZFIX tag
  zfix_pack.py --version

Formats (auto-detected by the magic):
  GSV3  GoldSrc maps (tools/pack.py) and plug-in game maps with SMIN static model instancing
  GSN1  NFSU2 tracks / rooms (tools/nfsu2_pack.py)
Base vs overlay per format: GSV3 world model = base, brush-entity models and static model instances (posters, signs, rugs: the
things placed onto the world) = overlays. GSN1: world opaque (role 3) is the base layer; NFS has no texture names in the pack, so the
material-level overlay score of tools/zfix.py decides which of two coplanar materials is the paint (road markings: nearly all of
their area lies on asphalt; the asphalt is mostly uncovered). Additive / sky / collision meshes are never part of a pair.

ZFIX tag (both formats have a tagged section directory and every loader skips unknown tags):
  "ZFIX" count = flagged vertices: int32 x 8 header {version (1), zfix.VERSION, pairs found, pairs left, dropped triangles,
  pushed triangles, flagged vertices F, profile id (0 goldsrc 1 statics 2 nfs 3 ro 4 hub)}, then F x int32 vertex index (pack vertex
  order, ascending) = vertices that belong only to pushed overlay triangles (a loader that knows ZFIX gives them the shader pull of
  GsvrZFix.cginc; GSN1 also sets VFLG byte 1 bit 0 on them). A pack that already has ZFIX is left alone (apply is idempotent).
Dropped duplicates become degenerate triangles (all three indices = the first one): index counts / ranges stay valid for old loaders.
"""
import argparse
import array
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zfix  # noqa: E402

TAG = b"ZFIX"
ZFIX_REV = 1
PROFILE_IDS = {"goldsrc": 0, "statics": 1, "nfs": 2, "ro": 3, "hub": 4}
INCH = 0.0254


def version():
    return "zfixpack-%d.%d" % (ZFIX_REV, zfix.VERSION)


# ───────────────────────── GSV3 ─────────────────────────

def gsv3_dir(b):
    hdr = struct.unpack_from("<15i", b, 4)
    dir_off = hdr[14]
    n = struct.unpack_from("<i", b, dir_off)[0]
    secs = {}
    order = []
    for k in range(n):
        tag, o, s, c = struct.unpack_from("<4s3i", b, dir_off + 4 + 16 * k)
        secs[tag] = (o, s, c)
        order.append(tag)
    return hdr, dir_off, secs, order


def load_gsv3(b):
    """-> model dict: P (expanded world positions), T, mat, cls, plus the write-back map (which stored vertex each P entry is)."""
    hdr, dir_off, secs, _ = gsv3_dir(b)
    HB, V, I = hdr[0], hdr[1], hdr[2]
    pos = array.array("f")
    pos.frombytes(b[HB:HB + 12 * V])
    rect_off = HB + 12 * V + 8 * V + 8 * V
    rect = array.array("f")
    rect.frombytes(b[rect_off:rect_off + 16 * V])
    idx_off = rect_off + 16 * V
    idx = array.array("i")
    idx.frombytes(b[idx_off:idx_off + 4 * I])
    if sys.byteorder != "little":
        pos.byteswap(); rect.byteswap(); idx.byteswap()
    statics = TAG_CODI in secs or b"SMIN" in secs
    P, T, mat, cls, src = [], [], [], [], []   # src[k] = (kind, stored vertex, record / prototype) for write-back
    slot = []                                  # per triangle: absolute index-buffer position of its first index

    mats = {}

    def matof(v):
        k = (round(rect[4 * v], 5), round(rect[4 * v + 1], 5), round(abs(rect[4 * v + 2]), 5), round(abs(rect[4 * v + 3]), 5))
        return mats.setdefault(k, k)              # one shared tuple per material (memory: ~1M triangles on a map with many static models)

    # MODL records
    recs = []
    if b"MODL" in secs:
        o, s, c = secs[b"MODL"]
        for r in range(c):
            f = struct.unpack_from("<14i9fi", b, o + 96 * r)
            recs.append(f)
    if not recs:
        recs = [(0, -1, 0, V, 0, 0, I, 0, 0, 1, -1, -1, -1, -1, 0.0, 0.0, 0.0) + (0.0,) * 6 + (0,)]
    smin = None
    if b"SMIN" in secs:
        o, s, c = secs[b"SMIN"]
        h = struct.unpack_from("<8i", b, o)
        npro, npl = h[1], h[2]
        protos = [struct.unpack_from("<4i", b, o + 32 + 16 * k) for k in range(npro)]
        po = o + 32 + 16 * npro
        places = [struct.unpack_from("<i14f", b, po + 60 * k) for k in range(npl)]
        smin = (h, protos, places)
    vmap = {}                                    # stored vertex -> P index (world + brush models: 1:1)
    for ri, f in enumerate(recs):
        fv, vc, fi = f[2], f[3], f[4]
        rs, rc = f[5], f[6]
        flags = f[9]
        if not flags & 1 or rc <= 0:
            continue
        if ri == 0:
            off = (0.0, 0.0, 0.0)
        else:
            o3 = f[14:17]
            off = (o3[0] * INCH, o3[2] * INCH, o3[1] * INCH)
        translucent = bool(flags & 32)
        for k in range(rs, rs + rc, 3):
            a, b_, c_ = (idx[fi + k] + fv, idx[fi + k + 1] + fv, idx[fi + k + 2] + fv)
            tri = []
            for v in (a, b_, c_):
                if v not in vmap:
                    vmap[v] = len(P)
                    P.append((pos[3 * v] + off[0], pos[3 * v + 1] + off[1], pos[3 * v + 2] + off[2]))
                    src.append(("v", v, ri))
                tri.append(vmap[v])
            T.append(tuple(tri))
            slot.append(fi + k)
            mat.append(matof(a))
            cls.append(zfix.SKIP if translucent else (zfix.BASE if ri == 0 else zfix.OVERLAY))
    nworld = len(T)
    if smin:
        h, protos, places = smin
        for pl in places:
            pi = pl[0]
            M = pl[1:13]
            fv, vc, fi, ic = protos[pi]
            base = len(P)
            for v in range(fv, fv + vc):
                x, y, z = pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]
                P.append((M[0] * x + M[1] * y + M[2] * z + M[3], M[4] * x + M[5] * y + M[6] * z + M[7], M[8] * x + M[9] * y + M[10] * z + M[11]))
                src.append(("s", v, pi))
            for k in range(fi, fi + ic, 3):
                T.append((base + idx[k], base + idx[k + 1], base + idx[k + 2]))
                slot.append(k)
                mat.append(matof(fv + idx[k]))
                cls.append(zfix.OVERLAY)
    nodrop = {}                                          # SMIN prototype triangles are shared by every placement: instance id
    if smin:
        t = nworld
        for n_, pl in enumerate(smin[2]):
            fv, vc, fi, ic = smin[1][pl[0]]
            for _k in range(ic // 3):
                nodrop[t] = n_ + 1
                t += 1
    return dict(fmt="GSV3", P=P, T=T, mat=mat, cls=cls, src=src, nworld=nworld, nodrop=nodrop, slot=slot, statics=statics, V=V, I=I, idx_off=idx_off, secs=secs)


TAG_CODI = b"CODI"      # section tag of maps with static model instances (written by a converter, read by the Unity world: the value is fixed)


# ───────────────────────── GSN1 ─────────────────────────

GSN_DRAWN_BASE = (3, 4)            # world opaque, turntable
GSN_SKIP = (0, 1, 2, 5, 6, 8, 10, 11)   # car parts, collision, additive, sky, far additive, marker
# 7 (world alpha blend) and 9 (far ring opaque, zfix.LOD) take part: blend layers over the road, LOD buildings that double a loaded one


def gsn_dir(b):
    ver, kind, n, doff = struct.unpack_from("<4i", b, 4)
    secs, order = {}, []
    for i in range(n):
        tag, o, s, c = struct.unpack_from("<4s3i", b, doff + 16 * i)
        secs[tag] = (o, s, c)
        order.append(tag)
    return (ver, kind, n, doff), secs, order


def load_gsn(b):
    (ver, kind, n, doff), secs, _ = gsn_dir(b)
    o, s, V = secs[b"VPOS"]
    pos = array.array("f")
    pos.frombytes(b[o:o + 12 * V])
    ro = secs[b"VREC"][0]
    rect = array.array("f")
    rect.frombytes(b[ro:ro + 16 * V])
    io, isz, I = secs[b"IDX "]
    idx = array.array("i")
    idx.frombytes(b[io:io + 4 * I])
    flg = None
    if b"VFLG" in secs:
        fo = secs[b"VFLG"][0]
        flg = b[fo:fo + 4 * V]
    recs = []
    for tag in (b"MESH", b"XMSH", b"XMS2"):
        if tag in secs:
            mo, ms, mc = secs[tag]
            for k in range(mc):
                recs.append(struct.unpack_from("<6i3fi2i", b, mo + 48 * k))
    P = [(pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]) for v in range(V)]
    T, mat, cls, role_of = [], [], [], []
    for r in recs:
        fv, vc, fi, ic, role = r[0], r[1], r[2], r[3], r[4]
        org = r[6:9]
        if role in GSN_SKIP or role not in (3, 4, 7, 9):
            continue
        if role == 4 and any(abs(x) > 1e-6 for x in org):
            continue                                       # turntable is drawn at its origin; never coplanar with the room floor's paint
        for k in range(fi, fi + ic, 3):
            a, b_, c_ = idx[k] + fv, idx[k + 1] + fv, idx[k + 2] + fv
            T.append((a, b_, c_))
            mat.append((round(rect[4 * a], 5), round(rect[4 * a + 1], 5), round(rect[4 * a + 2], 5), round(rect[4 * a + 3], 5)))
            c0 = flg[4 * a] if flg else 0
            if role == 7 or c0 == 4:
                cls.append(zfix.OVERLAY)                      # alpha blend layer: always drawn over something
            elif role == 9:
                cls.append(zfix.LOD)                          # far ring LOD building: redundant where the full model is loaded too
            else:
                cls.append(zfix.BASE)
            role_of.append(role)
    return dict(fmt="GSN1", P=P, T=T, mat=mat, cls=cls, nodrop={}, kind=kind, V=V, I=I, secs=secs, role=role_of)


# ───────────────────────── common ─────────────────────────

def load(path):
    with open(path, "rb") as fh:
        b = fh.read()
    if b[:4] == b"GSV3":
        m = load_gsv3(b)
        m["profile"] = "statics" if m["statics"] else "goldsrc"
    elif b[:4] == b"GSN1":
        m = load_gsn(b)
        m["profile"] = "nfs"
    elif b[:4] == b"GSV2":
        return None                                         # old single-mesh layout: never built any more, nothing to treat
    else:
        raise ValueError("%s: not a GSV3 / GSN1 pack (%r)" % (path, b[:4]))
    m["bytes"] = b
    m["has_zfix"] = TAG in m["secs"]
    return m


def moved_set(m):
    """P indices whose stored vertex is in the pack's ZFIX list (empty for an untreated pack)."""
    if TAG not in m["secs"]:
        return set()
    o, s, c = m["secs"][TAG]
    st = set(struct.unpack_from("<%di" % c, m["bytes"], o + 32))
    if m["fmt"] == "GSN1":
        return st
    return {k for k, sv in enumerate(m["src"]) if sv[1] in st}


def where(m, t):
    P = m["P"]
    a, b, c = (P[k] for k in m["T"][t])
    return "(%.2f, %.2f, %.2f)" % ((a[0] + b[0] + c[0]) / 3, (a[1] + b[1] + c[1]) / 3, (a[2] + b[2] + c[2]) / 3)


def lint_model(m, prof_name=None, top=10):
    prof = zfix.PROFILES[prof_name or m["profile"]]
    pairs, kinds, opn = zfix.unresolved(m["P"], m["T"], m["mat"], m["cls"], prof, moved_set(m))
    out = {"profile": prof.name, "tris": len(m["T"]), "pairs": len(pairs), "treated": m["has_zfix"]}
    for k in ("dup", "overlay", "conflict", "self", "lod"):
        out[k] = kinds.count(k)
    area = {}
    for (i, j, ar, _s), k in zip(pairs, kinds):
        area[k] = area.get(k, 0.0) + ar
    out["area_m2"] = {k: round(v, 3) for k, v in sorted(area.items())}
    worst = sorted(((ar, i, j, k, s) for i, j, ar, s, k in opn), reverse=True)[:top]
    out["worst"] = ["%s %.3f m2 sep %.4f at %s mats %s / %s" % (k, ar, s, where(m, i), _mname(m["mat"][i]), _mname(m["mat"][j]))
                    for ar, i, j, k, s in worst]
    # unresolved = what a renderer would z-fight on (zfix.unresolved: not pushed / dropped, not 'self')
    out["unresolved"] = len(opn)
    out["unresolved_m2"] = round(sum(x[2] for x in opn), 3)
    return out


def _mname(mt):
    return "[%.3f,%.3f %.3fx%.3f]" % mt if isinstance(mt, tuple) and len(mt) == 4 else str(mt)


def apply_model(m, prof_name=None, check=True):
    """-> (new pack bytes, stats). Writes pushed positions back into the stored vertices (GSV3 world / brush models: 1:1;
    SMIN prototypes: the push is transformed back into model space, applied once per prototype vertex), degenerates dropped
    duplicates, appends the ZFIX section, GSN1: sets VFLG byte 1 bit 0 on flagged vertices."""
    prof = zfix.PROFILES[prof_name or m["profile"]]
    removed = 0
    if m["fmt"] == "GSV3":
        nb, removed = smin_dedupe(m["bytes"])
        if removed:
            m = load_gsv3(nb) | {"profile": m["profile"], "bytes": nb, "has_zfix": False}
    P, T = m["P"], m["T"]
    pairs, geoms = zfix.find_pairs(P, T, m["mat"], m["cls"], prof)
    P2, drop, flagged, st, flag_all = zfix.fix(P, T, m["mat"], m["cls"], prof, pairs, geoms, m["nodrop"])
    b = bytearray(m["bytes"])
    stored = []                                    # stored vertex indices that were flagged (pack order)
    if m["fmt"] == "GSN1":
        o = m["secs"][b"VPOS"][0]
        for k in flagged:
            struct.pack_into("<3f", b, o + 12 * k, *P2[k])
        stored = list(flag_all)                    # GSN1 loaders that know VFLG byte 1 pull every corner of a pushed triangle
        flagged = flag_all
        if b"VFLG" in m["secs"]:
            fo = m["secs"][b"VFLG"][0]
            for k in flag_all:
                b[fo + 4 * k + 1] |= 1
        io = m["secs"][b"IDX "][0]
        # GSN1 triangles were collected straight from IDX (fv-relative); find each dropped one's index slot
        _degenerate_gsn(b, m, drop)
    else:
        HB = 64
        done = set()
        hdr = struct.unpack_from("<15i", b, 4)
        HB = hdr[0]
        smin_places = None
        for k in flagged:
            kind, v, extra = m["src"][k]
            if kind == "v":
                d = (P2[k][0] - P[k][0], P2[k][1] - P[k][1], P2[k][2] - P[k][2])
                x, y, z = struct.unpack_from("<3f", b, HB + 12 * v)
                struct.pack_into("<3f", b, HB + 12 * v, x + d[0], y + d[1], z + d[2])
                stored.append(v)
            else:
                if v in done:
                    continue                       # one push per prototype vertex (all placements share it)
                done.add(v)
                if smin_places is None:
                    smin_places = _smin_inv(m)
                inv = smin_places.get(extra)
                if inv is None:
                    continue
                d = (P2[k][0] - P[k][0], P2[k][1] - P[k][1], P2[k][2] - P[k][2])
                dl = (inv[0] * d[0] + inv[1] * d[1] + inv[2] * d[2], inv[3] * d[0] + inv[4] * d[1] + inv[5] * d[2],
                      inv[6] * d[0] + inv[7] * d[1] + inv[8] * d[2])
                x, y, z = struct.unpack_from("<3f", b, HB + 12 * v)
                struct.pack_into("<3f", b, HB + 12 * v, x + dl[0], y + dl[1], z + dl[2])
                stored.append(v)
        _degenerate_gsv3(b, m, drop)
    stored = sorted(set(stored))
    st["flagged_stored"] = len(stored)
    st["smin_dup_placements"] = removed
    st["left"] = -1                                # -1 = not measured (--fast)
    if check:                                      # the companion skips this second pass (time / memory on a player PC)
        ds = set(drop)
        T2 = [(t[0], t[0], t[0]) if k in ds else t for k, t in enumerate(T)] if drop else T
        _p, _k, opn = zfix.unresolved(P2, T2, m["mat"], m["cls"], prof, flagged)
        st["left"] = len(opn)
    st["before"] = None                            # filled by the caller from a lint of the untouched pack
    sec = struct.pack("<8i", ZFIX_REV, zfix.VERSION, st["pairs"] - st["self"], st["left"], st["dropped"], st["pushed_tris"],
                      len(stored), PROFILE_IDS[prof.name]) + array.array("i", stored).tobytes()
    out = _append_section(bytes(b), m["fmt"], TAG, sec, len(stored))
    return out, st


def _kinds_of(P, T, m, prof, pairs, geoms):
    return zfix.classify(P, T, m["mat"], m["cls"], pairs, geoms)[0]


def smin_dedupe(b):
    """Maps with static model instances place some of them twice at the same transform (same prototype, matrix equal to 1 mm). Each copy has its own
    lightmap coordinate, so the two coincide with DIFFERENT colours = flicker. -> (bytes with the later copies removed from SMIN, removed).
    The section shrinks in place (header placement count + expanded V / I + the directory size / count are rewritten; the freed
    tail stays as padding: sections are addressed by offset)."""
    hdr, dir_off, secs, order = gsv3_dir(b)
    if b"SMIN" not in secs:
        return b, 0
    o, sz, c = secs[b"SMIN"]
    h = list(struct.unpack_from("<8i", b, o))
    npro, npl = h[1], h[2]
    protos = [struct.unpack_from("<4i", b, o + 32 + 16 * k) for k in range(npro)]
    po = o + 32 + 16 * npro
    keep, seen, removed = [], set(), 0
    for k in range(npl):
        raw = b[po + 60 * k:po + 60 * k + 60]
        pl = struct.unpack("<i14f", raw)
        key = (pl[0],) + tuple(int(round(x * 1000)) for x in pl[1:13])
        if key in seen:
            removed += 1
            h[3] -= protos[pl[0]][1]
            h[4] -= protos[pl[0]][3]
            continue
        seen.add(key)
        keep.append(raw)
    if not removed:
        return b, 0
    h[2] = len(keep)
    data = struct.pack("<8i", *h) + b[o + 32:o + 32 + 16 * npro] + b"".join(keep)
    core, secl = sections(b, "GSV3")
    out = rebuild("GSV3", core, [(t, data, len(keep)) if t == b"SMIN" else (t, d, c) for t, d, c in secl])
    return bytes(out), removed


def _smin_inv(m):
    """prototype -> inverse 3x3 of its FIRST placement's linear part (row major): the push is a world vector; with uniform scale /
    rotation every placement maps it back to the same model-space vector."""
    b = m["bytes"]
    o = m["secs"][b"SMIN"][0]
    h = struct.unpack_from("<8i", b, o)
    po = o + 32 + 16 * h[1]
    out = {}
    for k in range(h[2]):
        pl = struct.unpack_from("<i14f", b, po + 60 * k)
        if pl[0] in out:
            continue
        M = pl[1:13]
        a, bb, c, d, e, f, g, hh, i = M[0], M[1], M[2], M[4], M[5], M[6], M[8], M[9], M[10]
        det = a * (e * i - f * hh) - bb * (d * i - f * g) + c * (d * hh - e * g)
        if abs(det) < 1e-12:
            continue
        out[pl[0]] = ((e * i - f * hh) / det, (c * hh - bb * i) / det, (bb * f - c * e) / det,
                      (f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det,
                      (d * hh - e * g) / det, (bb * g - a * hh) / det, (a * e - bb * d) / det)
    return out


def _degenerate_gsv3(b, m, drop):
    """dropped triangles -> all three indices = the first one (index ranges of MODL / SMIN stay valid; a prototype duplicate is
    removed from every placement, which all carry it)."""
    idx_off = m["idx_off"]
    for s in sorted({m["slot"][t] for t in drop}):
        a = struct.unpack_from("<i", b, idx_off + 4 * s)[0]
        struct.pack_into("<3i", b, idx_off + 4 * s, a, a, a)


def _degenerate_gsn(b, m, drop):
    if not drop:
        return
    secs = m["secs"]
    io = secs[b"IDX "][0]
    slots = []
    for tag in (b"MESH", b"XMSH", b"XMS2"):
        if tag in secs:
            mo, ms, mc = secs[tag]
            for k in range(mc):
                r = struct.unpack_from("<6i3fi2i", b, mo + 48 * k)
                fv, vc, fi, ic, role = r[0], r[1], r[2], r[3], r[4]
                if role in GSN_SKIP or role not in (3, 4, 7, 9):
                    continue
                if role == 4 and any(abs(x) > 1e-6 for x in r[6:9]):
                    continue
                for q in range(fi, fi + ic, 3):
                    slots.append(q)
    for t in drop:
        s = slots[t]
        a = struct.unpack_from("<i", b, io + 4 * s)[0]
        struct.pack_into("<3i", b, io + 4 * s, a, a, a)


def sections(b, fmt):
    """-> (core bytes before the directory, [(tag, data, count)] in directory order)."""
    if fmt == "GSV3":
        hdr, dir_off, secs, order = gsv3_dir(b)
        return b[:dir_off], [(t, b[secs[t][0]:secs[t][0] + secs[t][1]], secs[t][2]) for t in order]
    (_v, _k, _n, doff), secs, order = gsn_dir(b)
    return b[:doff], [(t, b[secs[t][0]:secs[t][0] + secs[t][1]], secs[t][2]) for t in order]


def rebuild(fmt, core, secs):
    """canonical layout (tools/gsv3_check.py: the directory follows the core, the sections follow the directory contiguously,
    4-byte aligned, and end the file; GSN1 the same after the 32-byte header)."""
    out = bytearray(core)
    out += b"\0" * (-len(out) % 4)
    dir_off = len(out)
    lead = 4 if fmt == "GSV3" else 0
    pos = dir_off + lead + 16 * len(secs)
    ents = []
    body = bytearray()
    for tag, data, cnt in secs:
        data = bytes(data) + b"\0" * (-len(data) % 4)
        ents.append(struct.pack("<4s3i", tag, pos + len(body), len(data), cnt))
        body += data
    if fmt == "GSV3":
        out += struct.pack("<i", len(secs))
        struct.pack_into("<i", out, 4 + 4 * 14, dir_off)
    else:
        struct.pack_into("<i", out, 12, len(secs))
        struct.pack_into("<i", out, 16, dir_off)
    out += b"".join(ents) + body
    return bytes(out)


def _append_section(b, fmt, tag, data, count):
    core, secs = sections(b, fmt)
    return rebuild(fmt, core, [x for x in secs if x[0] != tag] + [(tag, data, count)])


def main(argv=None):
    ap = argparse.ArgumentParser(description="GSVR z-fighting pass / lint for GSV3 and GSN1 packs")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("cmd", nargs="?", choices=("lint", "apply"))
    ap.add_argument("packs", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--json")
    ap.add_argument("--max", type=int, default=0)
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--profile", choices=sorted(zfix.PROFILES))
    ap.add_argument("--fast", action="store_true", help="apply only: no before / after lint (the companion's build step)")
    a = ap.parse_args(argv)
    if a.version:
        print(version())
        return 0
    if not a.cmd or not a.packs:
        ap.error("need a command and at least one pack")
    res = {}
    rc = 0
    if a.cmd == "lint":
        for p in a.packs:
            m = load(p)
            if m is None:
                print("ZFIX-LINT %-28s SKIP (GSV2)" % os.path.basename(p))
                continue
            r = lint_model(m, a.profile, a.top)
            res[os.path.basename(p)] = r
            print("ZFIX-LINT %-28s %-7s tris %7d  pairs %5d  dup %4d overlay %5d conflict %5d lod %4d self %4d  unresolved %5d (%.1f m2)%s" % (
                os.path.basename(p), r["profile"], r["tris"], r["pairs"], r["dup"], r["overlay"], r["conflict"], r["lod"], r["self"],
                r["unresolved"], r["unresolved_m2"], "  (ZFIX)" if r["treated"] else ""))
            for w in r["worst"]:
                print("    " + w)
            if r["unresolved"] > a.max:
                rc = 1
    else:
        if len(a.packs) != 1:
            ap.error("apply takes one pack")
        m = load(a.packs[0])
        if m is None:
            print("ZFIX-APPLY %s: GSV2, left alone" % os.path.basename(a.packs[0]))
        elif m["has_zfix"]:
            print("ZFIX-APPLY %s: already treated" % os.path.basename(a.packs[0]))
            res = {"already": True}
        else:
            zfix.budget_start()
            try:
                ntri = len(m["T"])
                if ntri > zfix._limit("ZFIX_MAX_TRIS", 600000):
                    raise zfix.Budget("zfix budget: %d triangles (limit %d)" % (ntri, zfix._limit("ZFIX_MAX_TRIS", 600000)))
                st0 = None if a.fast else lint_model(m, a.profile, 0)
                out, st = apply_model(m, a.profile, not a.fast)
            except (zfix.Budget, MemoryError) as ex:        # over the time / pair / memory budget: the pack stays untreated (the companion keeps the original)
                print("ZFIX-APPLY %s: BUDGET %s - left untreated" % (os.path.basename(a.packs[0]), str(ex) or "out of memory"))
                return 3
            st["before"] = st0["unresolved"] if st0 else None
            dst = a.out or a.packs[0]
            tmp = dst + ".zfixtmp"
            with open(tmp, "wb") as fh:
                fh.write(out)
            os.replace(tmp, dst)
            res = st
            print("ZFIX-APPLY %s: %s" % (os.path.basename(a.packs[0]), json.dumps(st, sort_keys=True)))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(res, fh, indent=1, sort_keys=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
