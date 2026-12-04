#!/usr/bin/env python3
"""Shared z-fighting core for every GSVR world (docs/zfix.md): finds coplanar overlapping triangles in a triangle soup and
resolves them deterministically. Pure Python stdlib (the frozen companion has no numpy); run under pypy3 for big packs.

Model
  P      list of (x, y, z) vertex positions, metres (Unity space)
  T      list of (a, b, c) vertex indices
  mat    per triangle: material id (atlas rect / texture index; any hashable)
  cls    per triangle: BASE (0) = an ordinary surface, OVERLAY (1) = a known decal / marking / overlay layer (the format says so),
         SKIP (2) = not drawn with depth (sky, additive glow, collision only) - never part of a pair,
         LOD (3) = a far / low-detail copy (NFS far ring): where it lies on a full-detail surface it is redundant -> dropped
  A pair (i, j) is reported when both triangles face the same way (normals within ANGLE_DOT), lie in the same plane (separation
  at the centroid of their overlap <= tol) and their 2D overlap is >= min_area (and >= min_frac of the smaller triangle). Kinds:
    dup       same material, same three corners (0.1 mm): the later triangle is a pure duplicate -> dropped
    lod       a LOD triangle on a base / overlay surface -> the LOD triangle is dropped
    overlay   exactly one side is an overlay (cls OVERLAY, or the material-level overlay score below says so)
    conflict  two base surfaces of different materials in one plane: the lint fails on these; fix() resolves them with the
              material-level overlay score (the material that lies on top of others for the larger share of its own area is
              the overlay; tie -> the higher material id), like hubfix.decoplanar's "move the smaller"
  Same material, partly overlapping, not identical: 'self' (a mesh folded onto itself; pushed like an overlay of itself is
  meaningless, so it is only counted).

fix() never moves a base surface. Overlay triangles are pushed along their own normal by push(size) metres (stacked overlays get
k x push, k = their layer above the base), so the original look is kept (the push is far below what a player can see) while
the depth test always prefers the overlay. Vertices that a non-overlay triangle also uses are NOT moved (that would bend the
base); such overlay triangles are reported as 'pinned' and need the shader pull (GsvrZFix.cginc) - the pack flags them.
Deterministic: every loop runs in index order, every tie breaks on indices / ids, floats are rounded before they are stored.
"""
import math
import os
import sys
import time

VERSION = 1                 # bump when the classification or the push changes (pack caches key on it)
BASE, OVERLAY, SKIP, LOD = 0, 1, 2, 3
ANGLE_DOT = 0.99939         # 2 degrees
NQ = 20                     # normal bucket quantisation (~3 degrees per bin; the exact test is ANGLE_DOT)
D_BIN = 0.05                # plane offset bucket, metres (>> every tolerance)


class Profile:
    """Per world / format tolerances. tol: max plane separation that still z-fights (m). min_area (m2) / min_frac: smallest
    overlap that is reported. push = clamp(per_m x longest edge of the overlay triangle, push_min, push_max) metres."""

    def __init__(self, name, tol=0.004, min_area=4e-4, min_frac=0.02, push_min=0.003, push_max=0.012, per_m=0.002):
        self.name, self.tol, self.min_area, self.min_frac = name, tol, min_area, min_frac
        self.push_min, self.push_max, self.per_m = push_min, push_max, per_m

    def push(self, edge):
        return min(self.push_max, max(self.push_min, self.per_m * edge))


PROFILES = {
    # NFS: road paint / markings on the asphalt, seen from 1 m eye height across 100s of metres; the push stays <= 1.5 cm
    # (parallax at the car's nose), the rest is the shader pull.
    # tol 5 cm: the game's paint / decal layers float 1-3 cm over the road; with VRChat's near clip capped at 0.05 m a D24 depth
    # step is 3 mm at 50 m and 11 cm at 300 m, so every layer this close z-fights somewhere along a straight
    "nfs": Profile("nfs", tol=0.05, min_area=0.01, push_min=0.004, push_max=0.015, per_m=0.003),
    # maps with static model instances: wall / floor decals, posters, layered surfaces; walking distance
    "statics": Profile("statics", tol=0.004, min_area=0.002, push_min=0.003, push_max=0.010, per_m=0.002),
    # GoldSrc: brush entities flush with the world (func_wall signs, func_illusionary overlays)
    "goldsrc": Profile("goldsrc", tol=0.003, min_area=0.002, push_min=0.002, push_max=0.008, per_m=0.002),
    # RO / ROSE ground overlays (terrain decals, plaza discs)
    "ro": Profile("ro", tol=0.004, min_area=0.004, push_min=0.003, push_max=0.012, per_m=0.002),
    # our own placed things (hub boards, signs): ~2 mm per metre of viewing distance, builder helper uses the same rule
    "hub": Profile("hub", tol=0.002, min_area=0.003, push_min=0.003, push_max=0.02, per_m=0.002),
}


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def tri_geom(P, t):
    """-> (unit normal, plane d, area, longest edge) or None for a degenerate triangle."""
    a, b, c = P[t[0]], P[t[1]], P[t[2]]
    n = _cross(_sub(b, a), _sub(c, a))
    l2 = _dot(n, n)
    if l2 < 1e-14:                      # area < 5e-8 m2
        return None
    ln = math.sqrt(l2)
    n = (n[0] / ln, n[1] / ln, n[2] / ln)
    e = max(_dot(_sub(b, a), _sub(b, a)), _dot(_sub(c, b), _sub(c, b)), _dot(_sub(a, c), _sub(a, c)))
    return n, _dot(n, a), ln * 0.5, math.sqrt(e)


def _basis(n):
    """orthonormal (u, v) in the plane of n, deterministic."""
    ax = min(range(3), key=lambda k: (abs(n[k]), k))
    e = [0.0, 0.0, 0.0]
    e[ax] = 1.0
    u = _cross(n, e)
    lu = math.sqrt(_dot(u, u))
    u = (u[0] / lu, u[1] / lu, u[2] / lu)
    return u, _cross(n, u)


def _clip(poly, a, b):
    """Sutherland-Hodgman: keep the part of poly left of the directed edge a->b (CCW clip polygon)."""
    out = []
    n = len(poly)
    if not n:
        return out
    ex, ey = b[0] - a[0], b[1] - a[1]
    prev = poly[-1]
    ps = ex * (prev[1] - a[1]) - ey * (prev[0] - a[0])
    for cur in poly:
        cs = ex * (cur[1] - a[1]) - ey * (cur[0] - a[0])
        if cs >= 0:
            if ps < 0:
                t = ps / (ps - cs)
                out.append((prev[0] + (cur[0] - prev[0]) * t, prev[1] + (cur[1] - prev[1]) * t))
            out.append(cur)
        elif ps >= 0:
            t = ps / (ps - cs)
            out.append((prev[0] + (cur[0] - prev[0]) * t, prev[1] + (cur[1] - prev[1]) * t))
        prev, ps = cur, cs
    return out


def _area2(poly):
    s = 0.0
    n = len(poly)
    for k in range(n):
        x0, y0 = poly[k]
        x1, y1 = poly[(k + 1) % n]
        s += x0 * y1 - x1 * y0
    return s * 0.5


def _ccw(p):
    return p if _area2(p) >= 0 else [p[0], p[2], p[1]]


def overlap(P, ti, tj, gi):
    """2D overlap of triangles ti, tj in the plane of ti -> (area m2, separation m at the overlap centroid along ti's normal)."""
    n, d = gi[0], gi[1]
    u, v = _basis(n)
    pi = _ccw([(_dot(P[k], u), _dot(P[k], v)) for k in ti])
    pj = _ccw([(_dot(P[k], u), _dot(P[k], v)) for k in tj])
    poly = pi
    for k in range(3):
        poly = _clip(poly, pj[k], pj[(k + 1) % 3])
        if len(poly) < 3:
            return 0.0, 0.0
    ar = _area2(poly)
    if ar <= 0:
        return 0.0, 0.0
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    # height of tj's plane over the centroid, measured along n
    a, b, c = P[tj[0]], P[tj[1]], P[tj[2]]
    nj = _cross(_sub(b, a), _sub(c, a))
    q = (u[0] * cx + v[0] * cy + n[0] * d, u[1] * cx + v[1] * cy + n[1] * d, u[2] * cx + v[2] * cy + n[2] * d)
    den = _dot(nj, n)
    if abs(den) < 1e-12:
        return 0.0, 0.0
    t = _dot(nj, _sub(a, q)) / den          # q + t n lies in tj's plane
    return ar, t


class Budget(RuntimeError):
    """the z-fighting pass ran over its time / pair / memory budget: the caller leaves the pack untreated (zfix_pack exits 3)"""


def _limit(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


_T0 = [None]


def budget_start():
    _T0[0] = time.monotonic()


def budget_check(npairs=0, where=""):
    """raise Budget when the pass ran longer than ZFIX_MAX_SECONDS (240), found more than ZFIX_MAX_PAIRS (2 000 000) coplanar pairs, or this process's peak memory
    went over ZFIX_MAX_MB (4096; where the resource module exists). 2026-12-02: a 277k-triangle track used 22 GB / minutes on a 32 GB PC."""
    if _T0[0] is None:
        _T0[0] = time.monotonic()
    el = time.monotonic() - _T0[0]
    if el > _limit("ZFIX_MAX_SECONDS", 240):
        raise Budget("zfix budget: %.0f s (limit %d) %s" % (el, _limit("ZFIX_MAX_SECONDS", 240), where))
    if npairs > _limit("ZFIX_MAX_PAIRS", 2000000):
        raise Budget("zfix budget: %d pairs (limit %d) %s" % (npairs, _limit("ZFIX_MAX_PAIRS", 2000000), where))
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        mb = rss / (1024.0 * 1024.0) if sys.platform == "darwin" else rss / 1024.0
        if mb > _limit("ZFIX_MAX_MB", 4096):
            raise Budget("zfix budget: %d MB (limit %d) %s" % (mb, _limit("ZFIX_MAX_MB", 4096), where))
    except ImportError:
        pass


def find_pairs(P, T, mat, cls, prof, geoms=None):
    """-> (pairs, geoms). pairs: sorted list of (i, j, area, separation) with i < j, same facing, coplanar within prof.tol,
    overlap >= prof.min_area and >= prof.min_frac of the smaller triangle."""
    if geoms is None:
        geoms = [None if cls[t] == SKIP else tri_geom(P, T[t]) for t in range(len(T))]
    buckets = {}
    for t, g in enumerate(geoms):
        if g is None:
            continue
        n, d = g[0], g[1]
        if not (n[0] == n[0] and n[1] == n[1] and n[2] == n[2] and d == d and abs(d) < 1.0e12):
            continue                                     # NaN / inf geometry: left alone
        key = (int(round(n[0] * NQ)), int(round(n[1] * NQ)), int(round(n[2] * NQ)))
        buckets.setdefault(key, {}).setdefault(int(math.floor(d / D_BIN)), []).append(t)
    pairs = []
    for key in sorted(buckets):
        dmap = buckets[key]
        for db in sorted(dmap):
            group = list(dmap[db])
            nxt = dmap.get(db + 1)            # db-1 is handled when db-1 is the base bin
            if nxt:
                group += nxt
            if len(group) < 2:
                continue
            _pairs_in_group(P, T, geoms, group, set(dmap[db]), prof, pairs)
            budget_check(len(pairs), "find_pairs")
    pairs = sorted(set(pairs))
    return pairs, geoms


def _pairs_in_group(P, T, geoms, group, home, prof, out):
    """multi-level grid over the dominant-axis projection: each triangle sits on the level where its box spans <= 2 x 2 cells."""
    n0 = geoms[group[0]][0]
    ax = max(range(3), key=lambda k: (abs(n0[k]), -k))
    o0, o1 = [k for k in range(3) if k != ax]
    base = 0.25
    boxes = {}
    grid = {}
    for t in group:
        a, b, c = P[T[t][0]], P[T[t][1]], P[T[t][2]]
        x0, x1 = min(a[o0], b[o0], c[o0]), max(a[o0], b[o0], c[o0])
        y0, y1 = min(a[o1], b[o1], c[o1]), max(a[o1], b[o1], c[o1])
        ext = max(x1 - x0, y1 - y0)
        if not (ext == ext and ext < 1.0e6 and abs(x0) < 1.0e9 and abs(y0) < 1.0e9):
            continue                                     # NaN / inf / garbage coordinates: no grid cell range (a 1e9 m box once asked for billions of cells = tens of GB)
        lvl = 0
        while base * (1 << lvl) < ext and lvl < 20:
            lvl += 1
        cs = base * (1 << lvl)
        gx0, gx1 = int(math.floor(x0 / cs)), int(math.floor(x1 / cs))
        gy0, gy1 = int(math.floor(y0 / cs)), int(math.floor(y1 / cs))
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 64:
            continue                                     # cannot happen below level 20 for a sane box (<= 2 x 2 cells); bounded anyway
        boxes[t] = (x0, x1, y0, y1, lvl)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((lvl, gx, gy), []).append(t)
    levels = sorted({b[4] for b in boxes.values()})
    for k, t in enumerate(group):
        if (k & 1023) == 0:
            budget_check(len(out), "group of %d" % len(group))
        if t not in boxes:
            continue
        x0, x1, y0, y1, lt = boxes[t]
        seen = set()
        for lvl in levels:
            if lvl < lt:
                continue
            cs = base * (1 << lvl)
            for gx in range(int(math.floor(x0 / cs)), int(math.floor(x1 / cs)) + 1):
                for gy in range(int(math.floor(y0 / cs)), int(math.floor(y1 / cs)) + 1):
                    for s in grid.get((lvl, gx, gy), ()):
                        if s == t or s in seen:
                            continue
                        seen.add(s)
                        if t not in home and s not in home:
                            continue                     # both from the next bin: that bin's own pass reports them
                        bx = boxes[s]
                        if bx[0] > x1 or bx[1] < x0 or bx[2] > y1 or bx[3] < y0:
                            continue
                        if bx[4] == lt and s < t:
                            continue                     # same level: test each pair once (from the lower index)
                        _test(P, T, geoms, min(s, t), max(s, t), prof, out)


def _test(P, T, geoms, i, j, prof, out):
    gi, gj = geoms[i], geoms[j]
    if _dot(gi[0], gj[0]) < ANGLE_DOT:
        return
    if abs(gi[1] - gj[1]) > prof.tol + 0.02 * max(gi[3], gj[3]):      # cheap reject (2 degrees over the triangle size)
        return
    ar, sep = overlap(P, T[i], T[j], gi)
    if ar < prof.min_area or ar < prof.min_frac * min(gi[2], gj[2]) or abs(sep) > prof.tol:
        return
    out.append((i, j, round(ar, 6), round(sep, 5)))


def _same_corners(P, ti, tj):
    a = sorted((round(P[k][0], 4), round(P[k][1], 4), round(P[k][2], 4)) for k in ti)
    b = sorted((round(P[k][0], 4), round(P[k][1], 4), round(P[k][2], 4)) for k in tj)
    return a == b


def classify(P, T, mat, cls, pairs, geoms):
    """-> (kinds, tops) parallel to pairs: kind 'dup' / 'overlay' / 'conflict' / 'self', top = the triangle of the pair that
    fix() pushes (None for dup / self). Material-level overlay score decides conflicts."""
    tot = {}
    for t, g in enumerate(geoms):
        if g is not None:
            tot[mat[t]] = tot.get(mat[t], 0.0) + g[2]
    lay = {}                                   # (mat a, mat b) -> overlap area
    for i, j, ar, _s in pairs:
        if mat[i] != mat[j]:
            lay[(mat[i], mat[j])] = lay.get((mat[i], mat[j]), 0.0) + ar
            lay[(mat[j], mat[i])] = lay.get((mat[j], mat[i]), 0.0) + ar

    def score(m, other):
        return lay.get((m, other), 0.0) / max(tot.get(m, 1e-9), 1e-9)

    kinds, tops = [], []
    for i, j, ar, _s in pairs:
        if mat[i] == mat[j]:
            kinds.append("dup" if _same_corners(P, T[i], T[j]) else "self")
            tops.append(None)
            continue
        ci, cj = cls[i], cls[j]
        if (ci == LOD) != (cj == LOD):
            kinds.append("lod")
            tops.append(None)
            continue
        if ci == OVERLAY and cj != OVERLAY:
            kinds.append("overlay"); top, bot = i, j
        elif cj == OVERLAY and ci != OVERLAY:
            kinds.append("overlay"); top, bot = j, i
        else:
            kinds.append("conflict" if ci != OVERLAY else "overlay")
            si, sj = score(mat[i], mat[j]), score(mat[j], mat[i])
            if (si, _mkey(mat[i])) > (sj, _mkey(mat[j])):
                top, bot = i, j
            else:
                top, bot = j, i
        tops.append(top)
    return kinds, tops


def _mkey(m):
    return (str(type(m)), m) if not isinstance(m, tuple) else ("t", m)


def fix(P, T, mat, cls, prof, pairs=None, geoms=None, nodrop=None):
    """Resolve the pairs. Returns (P2, drop, moved, stats, flag_all): P2 = new positions (list, same length), drop = sorted
    triangle indices to remove (exact duplicates, LOD copies), moved = sorted vertex indices that were pushed (they belong only to
    pushed triangles), flag_all = every corner of every pushed triangle (the shader-pull flag: a corner shared with the base is
    pulled too, which only moves that base corner's depth, never its image). Base triangles keep their positions."""
    nodrop = nodrop or {}                         # triangles that cannot be removed (shared instance prototypes)
    if pairs is None:
        pairs, geoms = find_pairs(P, T, mat, cls, prof)
    kinds, tops = classify(P, T, mat, cls, pairs, geoms)
    # nodrop: triangle -> instance id of a shared prototype; a duplicate inside ONE instance is a duplicate of the prototype itself
    drop = sorted({max(i, j) for (i, j, _a, _s), k in zip(pairs, kinds) if k == "dup" and nodrop.get(i) == nodrop.get(j)}
                  | {(i if cls[i] == LOD else j) for (i, j, _a, _s), k in zip(pairs, kinds) if k == "lod"})
    dropset = set(drop)
    # layers: a pushed triangle sits one push above the highest pushed triangle below it (in index order)
    below = {}
    for (i, j, _a, _s), top in zip(pairs, tops):
        if top is not None and i not in dropset and j not in dropset:
            below.setdefault(top, set()).add(j if top == i else i)
    layer = {}

    def lay(t, depth=0):
        if t in layer:
            return layer[t]
        if t not in below or depth > 16:
            layer[t] = 0
            return 0
        layer[t] = 0                              # cycle guard
        v = 1 + max(lay(b, depth + 1) for b in sorted(below[t]))
        layer[t] = v
        return v

    pushed = sorted(t for t in below if t not in dropset)
    for t in pushed:
        lay(t)
    users = {}
    for t, tri in enumerate(T):
        if t in dropset:
            continue
        for k in tri:
            users.setdefault(k, []).append(t)
    # grow each pushed triangle to its whole flat patch (same material, same plane, sharing corners: the rest of a GoldSrc face fan,
    # the other half of a quad) so the patch moves as one piece instead of pinning the shared corners
    pset = set(pushed)
    todo = list(pushed)
    while todo:
        t = todo.pop()
        g = geoms[t]
        for k in T[t]:
            for u in users[k]:
                if u in pset or u in dropset or mat[u] != mat[t] or cls[u] == SKIP:
                    continue
                gu = geoms[u] if geoms[u] is not None else tri_geom(P, T[u])
                if gu is None or _dot(gu[0], g[0]) < ANGLE_DOT or abs(gu[1] - g[1]) > prof.tol:
                    continue
                pset.add(u)
                layer[u] = layer.get(t, 1)
                todo.append(u)
    pushed = sorted(pset)
    move = {}                                     # vertex -> (dx, dy, dz) (the largest push wins, deterministic order)
    pinned = 0
    for t in pushed:
        g = geoms[t]
        dist = prof.push(g[3]) * max(1, layer[t])
        free = [k for k in T[t] if all(u in pset for u in users[k])]
        if len(free) < 3:
            pinned += 1
        for k in free:
            cur = move.get(k)
            if cur is None or dist > cur[0]:
                move[k] = (dist, g[0])
    P2 = list(P)
    for k in sorted(move):
        dist, n = move[k]
        p = P[k]
        P2[k] = (p[0] + n[0] * dist, p[1] + n[1] * dist, p[2] + n[2] * dist)
    flag_all = sorted({k for t in pushed for k in T[t]})
    stats = {"pairs": len(pairs), "dup": kinds.count("dup"), "overlay": kinds.count("overlay"), "conflict": kinds.count("conflict"),
             "self": kinds.count("self"), "lod": kinds.count("lod"), "dropped": len(drop), "pushed_tris": len(pushed), "pinned_tris": pinned,
             "moved_verts": len(move), "max_layer": max([layer[t] for t in pushed] or [0])}
    stats["flag_all"] = len(flag_all)
    return P2, drop, sorted(move), stats, flag_all



def unresolved(P, T, mat, cls, prof, moved=(), pairs=None, geoms=None):
    """-> (pairs, kinds, open) for a pack as it is now. A pair is resolved when its top triangle was pushed (all three corners in
    `moved`, the ZFIX list) or when one side is gone (degenerate after a drop). 'self' pairs (one material folded onto itself:
    the same colour on both, no visible flicker) are never counted as open."""
    mv = set(moved)
    if pairs is None:
        pairs, geoms = find_pairs(P, T, mat, cls, prof)
    kinds, tops = classify(P, T, mat, cls, pairs, geoms)
    opn = []
    for (i, j, ar, s), k, top in zip(pairs, kinds, tops):
        if k == "self":
            continue
        done = False
        for t in (i, j):
            if all(v in mv for v in T[t]):
                done = True
        if not done:
            opn.append((i, j, ar, s, k))
    return pairs, kinds, opn


# ── mirrors of the shader / builder rules (unity/Assets/GoldSrcVR/Shaders/GsvrZFix.cginc, Editor/GsvrZGap.cs); tools/test_zfix.py ──
ZPULL_STEPS, ZPULL_MIN, ZPULL_MAXFRAC = 6.0, 0.002, 0.02


def depth_step(dist, near, bits=24):
    """one step of a fixed-point depth buffer at dist metres (reversed or not: ~dist^2 / (near * 2^bits))."""
    return dist * dist / (max(near, 0.001) * float(1 << bits))


def pull_metres(dist, near):
    """GsvrZPullMetres: the view-ray pull of a flagged overlay vertex."""
    return min(ZPULL_MIN + ZPULL_STEPS * depth_step(dist, near), dist * ZPULL_MAXFRAC)


def builder_gap(view_dist):
    """GsvrZGap.Gap: minimum gap of a placed layer read from view_dist metres."""
    return max(0.002, 0.002 * max(0.0, view_dist))


def near_ok(near):
    return 0.03 - 1e-6 <= near <= 0.05 + 1e-6
