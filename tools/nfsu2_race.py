#!/usr/bin/env python3
"""NFSU2 race data for the GSN1 track packs (lane nfs-race, 2026-11-30): event catalog, start grid, AI speed profile, pack tag assembly.
PIL-free, no game data in the repo; vendored into the GSVR companion converter next to nfsu2_pack.py (tools/sync_nfsu2_converter.sh).

New GSN1 track sections (nfsu2pack-3 loaders skip unknown tags; written by nfsu2_pack.encode):
 GRID  n x f32 4 {x, y, z, yaw} (Unity, recentred, on the road): records 0..7 = the 8 start slots of the original TrackPosMarkers (slot 0 = pole
       position of the player, 0..3 = front row, 4..7 = the row behind), record 8 = the start line marker.   count = 9 (or 0 sections: no markers)
 RACE  f32 16: [0] event id [1] kind (see KIND_*) [2] catalog length (m) [3] laps (default, ASSUMPTION: the catalog has none) [4] closed lap (1) or
       point to point (0) [5] opponents (3, UG2 races 4 cars) [6] raw catalog flags [7] lap length of the PATH (m) [8] finish distance along the PATH (m,
       closed: = lap length, open: last node) [9] start line distance along the PATH [10] best AI corner speed cap (m/s) [11] lateral grip assumed by RSPD
       (m/s^2) [12] braking assumed by RSPD (m/s^2) [13..15] 0
 RSPD  n x f32: AI target speed (m/s) at every PATH node (curvature limited, brake-distance corrected); count = PATH nodes

Sources (docs/formats.md update 2026-11-30 race):
 * GLOBAL/GLOBALB.BUN chunk 0x34201 = event catalog: stride 296 B records {u32 ?, u32 event id (4000..4999), u32 type hash, u32 flags, u32 length (m),
   ...}; the display name "(ID) text" sits in the record's string area. flags: 0x01 lap-based circuit (0x71 city circuits: length = lap length),
   0x34 sprint, 0x08 drift, 0x02 drag, 0x800 Street X, 0x2010 Speedway, 0x70 outrun / free roam.
 * TRACKS/ROUTESL4R<r>/TrackPosMarkersAll.bin = 48-B marker records {u32 0x0B, u32 0x0B, u32 type hash, u32 index, f32 x, y, z, u32 0, u16 heading
   (65536 = 360 deg, 0 = +x of the NFS world frame, counter clockwise), u16 flags, u32 event id}: per event 8 start slots (hash 0x8E55C895, index
   0..7) and the start line (hash 0x6A56B90A).
Laps are NOT in the catalog: DEFAULT_LAPS holds the assumption per kind (UG2 lets the player pick) and is easy to override in RACE[3]."""
import math, re, struct

CATALOG_CHUNK = 0x34201
REC = 296
HASH_EVENT = (0xB05E7F4C, 0x9ADE2875)
HASH_SLOT, HASH_LINE = 0x8E55C895, 0x6A56B90A
KIND_CIRCUIT, KIND_SPRINT, KIND_DRAG, KIND_DRIFT, KIND_STREETX, KIND_SPEEDWAY, KIND_OUTRUN, KIND_OTHER = 0, 1, 2, 3, 4, 5, 6, 7
KIND_NAMES = ['circuit', 'sprint', 'drag', 'drift', 'streetx', 'speedway', 'outrun', 'other']
DEFAULT_LAPS = {KIND_CIRCUIT: 3, KIND_SPRINT: 1, KIND_DRAG: 1, KIND_DRIFT: 3, KIND_STREETX: 3, KIND_SPEEDWAY: 3, KIND_OUTRUN: 1, KIND_OTHER: 1}
OPPONENTS = 3
GRID_N = 9
# AI model (documented assumptions, replaceable): 0.9 g cornering, 8 m/s^2 braking, 0.5 g launch handled at runtime, 75 m/s cap (270 km/h)
A_LAT, A_BRAKE, V_CAP = 8.8, 8.0, 75.0


def classify(flags, name=''):
    n = (name or '').lower()
    if flags & 0x2000: return KIND_SPEEDWAY
    if flags & 0x800: return KIND_STREETX
    if flags & 0x40 and not flags & 0x01: return KIND_OUTRUN
    if flags & 0x01: return KIND_CIRCUIT
    if flags & 0x08: return KIND_DRIFT
    if flags & 0x04 and flags & 0x20: return KIND_SPRINT
    if flags & 0x02: return KIND_DRAG
    if 'sprint' in n: return KIND_SPRINT
    return KIND_OTHER


def read_catalog(globalb):
    """GLOBALB.BUN bytes -> {event id: dict(id, hash, flags, length, kind, name, laps)}. Finds chunk 0x34201 (top level, scanning the chunk headers),
    then the 296-B record chain (records start at an unaligned offset: the first record is found by the plausibility chain id 4000..4999 + known hash)."""
    p = 0; start = end = None
    while p + 8 <= len(globalb):
        cid, size = struct.unpack_from('<II', globalb, p)
        if cid == 0 and size == 0: p += 8; continue
        if cid == CATALOG_CHUNK: start, end = p + 8, p + 8 + size; break
        if p + 8 + size > len(globalb): break
        p += 8 + size
    if start is None: raise ValueError("event catalog chunk 0x34201 not found")
    c = globalb[start:end]

    def ok(o):
        if o < 0 or o + REC > len(c): return False
        ev, h = struct.unpack_from('<2I', c, o + 4)
        return 4000 <= ev < 5000 and h in HASH_EVENT
    first = None
    for o in range(0, len(c) - 3 * REC, 4):
        if ok(o) and ok(o + REC) and ok(o + 2 * REC): first = o; break
    if first is None: raise ValueError("no event record chain in 0x34201")
    while ok(first - REC): first -= REC
    names = {int(m.group(1)): m.group(2).decode('latin1').strip() for m in re.finditer(rb'\((\d{4})\) ([ -~]{3,40})', c)}
    out = {}; o = first
    while ok(o):
        ev, h, flags, length = struct.unpack_from('<4I', c, o + 4)
        nm = names.get(ev, ''); k = classify(flags, nm)
        out[ev] = {'id': ev, 'hash': h, 'flags': flags, 'length': length, 'kind': k, 'name': nm, 'laps': DEFAULT_LAPS[k]}
        o += REC
    return out


def read_markers(b):
    """TrackPosMarkersAll.bin bytes -> {event id: {'slots': [(x, y, z, theta)] x8 (NFS world, theta rad ccw from +x), 'line': (x, y, z, theta)}}.
    Only events with the 8 slots and the line are returned."""
    ev = {}
    for m in re.finditer(b'\x0b\x00\x00\x00\x0b\x00\x00\x00', b):
        q = m.start()
        if q + 48 > len(b): break
        h, idx, x, y, z, _z, ang, _fl, e = struct.unpack_from('<IIfffIHHI', b, q + 8)
        d = ev.setdefault(e, {'slots': {}, 'line': None}); t = ang * 2 * math.pi / 65536.0
        if h == HASH_SLOT and idx < 8: d['slots'][idx] = (x, y, z, t)
        elif h == HASH_LINE: d['line'] = (x, y, z, t)
    return {e: {'slots': [d['slots'][i] for i in range(8)], 'line': d['line']} for e, d in ev.items() if len(d['slots']) == 8 and d['line']}


def grid_floats(mk, conv, origin, height=None):
    """marker dict of one event -> flat list of 9 x (x, y, z, yaw) in Unity coordinates (conv = nfsu2_pack.conv, origin = recentre in NFS world).
    height(x, y, zref) -> road z or None (collision ground under the marker); the marker z is the fallback."""
    out = []
    for x, y, z, th in mk['slots'] + [mk['line']]:
        zz = z
        if height is not None:
            h = height(x, y, z)
            if h is not None and abs(h - z) < 3.0: zz = h
        u = conv(x - origin[0], y - origin[1], zz - origin[2]); d = conv(math.cos(th), math.sin(th), 0.0)
        out += [u[0], u[1], u[2], math.atan2(d[0], d[2])]
    return out


def path_is_closed(pts, tol=40.0):
    """True when the ordered path ends close to its start (a lap): the gap between the last and the first node is below tol metres."""
    return len(pts) > 2 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) < tol


JOINS = (6.0, 12.0, 25.0, 50.0, 100.0, 200.0)


def order_for_event(segs, catalog_len, tol=0.08):
    """Chains the route segments of an event into one route. trackdata.path_order stops at the first gap above `join` metres; many city events (L4RA: ~half of
    the 105) have gaps of 10..150 m between their segments, so the default join (6 m) leaves a fragment (4001: 46 % of its catalog length). The catalog length
    arbitrates: the smallest join in JOINS whose chained length is within `tol` of the catalog length wins; when none is, the default chain. -> (pts, join, ratio)"""
    import trackdata
    best = None
    for j in JOINS:
        pts = trackdata.path_order(segs, join=j)
        if len(pts) < 4: continue
        cl = path_is_closed(pts); tot = cumulative(pts, cl)[1]
        ratio = tot / catalog_len if catalog_len else 0.0
        if catalog_len and abs(ratio - 1.0) <= tol: return pts, j, ratio
        if best is None and j == JOINS[0]: best = (pts, j, ratio)
    return best if best else (trackdata.path_order(segs), JOINS[0], 0.0)


GRAPH_JOINS = (8.0, 15.0, 30.0, 60.0, 100.0, 150.0)
GRAPH_BUDGET = 40000            # DFS expansions per join tolerance
RUNOUT = 120.0                  # open routes: metres kept after the finish (cars brake there)
BACK_STUB = 80.0                # open routes: metres kept behind the start line (the grid stands there)


def _plen(p):
    return sum(math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]) for i in range(1, len(p)))


def _proj(p, x, y):
    """closest point of the open polyline p to (x, y) -> (distance, s along p, segment index)"""
    best = None; s0 = 0.0
    for i in range(len(p) - 1):
        ax, ay = p[i]; bx, by = p[i + 1]; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy
        L = math.sqrt(L2) if L2 > 0 else 0.0
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)) if L2 > 0 else 0.0
        d = math.hypot(ax + dx * t - x, ay + dy * t - y)
        if best is None or d < best[0]: best = (d, s0 + t * L, i)
        s0 += L
    return best if best else (1e18, 0.0, 0)


def _cut(p, s0, s1):
    """sub-polyline of p between the distances s0 < s1 (interpolated ends)"""
    out = []; acc = 0.0
    for i in range(len(p) - 1):
        a, b = p[i], p[i + 1]; L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L <= 0: continue
        at = lambda s: (a[0] + (b[0] - a[0]) * (s - acc) / L, a[1] + (b[1] - a[1]) * (s - acc) / L)
        if not out and acc + L >= s0: out.append(at(max(s0, acc)))
        if out:
            if acc + L >= s1:
                out.append(at(s1)); return out
            out.append(b)
        acc += L
    return out if len(out) > 1 else list(p)


def route_graph(segs, catalog_len, mk=None, closed_hint=None, joins=GRAPH_JOINS, budget=GRAPH_BUDGET):
    """Route of one event over its Paths segment network (lane nfsu2-tracks, 2026-12-01). The L4RA city Paths files hold the race corridor as 30..70
    segments stored in random order, some reversed, with parallel lane duplicates and gaps of 10..150 m at junctions; trackdata.path_order only grows
    the chain at one end from segment 0, so half the events came out as fragments (race_audit: 51 of 105). Here the segment ends are clustered into
    junction vertices (tolerance `join`), parallel duplicates (same two vertices, length within 15 %) are merged, and a bounded DFS over the simple
    paths finds:
      closed (circuits / drift / Street X / speedway): the cycle through the segment under the start line whose length is closest to the catalog length;
      open (sprint / drag): forward from the start line (the side the slot-0 heading points to) the path whose length beyond the line is closest to the
      catalog length (trimmed there + RUNOUT), backward a stub of >= BACK_STUB m for the grid.
    The smallest join whose result is within 8 % of the catalog length wins, else the best ratio. mk = read_markers entry (None: start = longest
    segment, heading = its stored direction). closed_hint None = from the catalog kind (caller). -> dict(pts, closed, join, ratio, finish (open: s of the
    finish along pts, closed: lap length), line (s of the start line), edges) or None when no segment has 2 nodes."""
    segs = [list(s) for s in segs if len(s) >= 2]
    if not segs: return None
    line = (mk['line'][0], mk['line'][1]) if mk else None
    head = mk['slots'][0][3] if mk else None
    seglen = [_plen(s) for s in segs]
    best = None
    for J in joins:
        r = _route_join(segs, seglen, catalog_len, line, head, closed_hint, J, budget)
        if r is None and closed_hint: continue
        if r is None: continue
        r['join'] = J
        err = abs(r['ratio'] - 1.0) if catalog_len else -r['length']
        if catalog_len and not r['closed'] and r['ratio'] < 1.0: err *= 3.0      # an open route short of the catalog length: a larger join may reach it
        if catalog_len and err <= 0.08 and (r['closed'] or r['ratio'] >= 0.995): return r
        if best is None or err < best[0]: best = (err, r)
    if best is None and closed_hint:                 # no lap at any join (L4RA 'SH Drift' events are point to point): open route
        return route_graph(segs, catalog_len, mk, False, joins, budget)
    return best[1] if best else None


def split_tjunctions(segs, J):
    """Splits a segment at an interior node that another segment's end touches (within J m and > J from the segment's own ends): the L4RA SH drift
    routes leave the 2.6 km hill loop in its middle, where the next segment starts."""
    ends = [s[e] for s in segs for e in (0, -1)]
    out = []
    for s in segs:
        cuts = []
        L = len(s)
        acc = [0.0]
        for i in range(1, L): acc.append(acc[-1] + math.hypot(s[i][0] - s[i - 1][0], s[i][1] - s[i - 1][1]))
        for i in range(1, L - 1):
            if acc[i] <= J or acc[-1] - acc[i] <= J: continue
            if any(math.hypot(s[i][0] - e[0], s[i][1] - e[1]) <= J * 0.5 for e in ends): cuts.append(i)
        prev = 0
        for i in cuts:
            if i - prev >= 1: out.append(s[prev:i + 1]); prev = i
        out.append(s[prev:])
    return [s for s in out if len(s) >= 2]


def _route_join(segs, seglen, cat, line, head, closed_hint, J, budget):
    segs = split_tjunctions(segs, J); seglen = [_plen(s) for s in segs]
    n = len(segs); ends = [segs[i][e] for i in range(n) for e in (0, -1)]
    par = list(range(len(ends)))
    def fd(a):
        while par[a] != a: par[a] = par[par[a]]; a = par[a]
        return a
    for a in range(len(ends)):
        for b in range(a + 1, len(ends)):
            if math.hypot(ends[a][0] - ends[b][0], ends[a][1] - ends[b][1]) <= J: par[fd(a)] = fd(b)
    vid = {}; vert = [vid.setdefault(fd(k), len(vid)) for k in range(len(ends))]
    edges = []                                     # (u, w, length, seg)
    seen = {}
    for i in range(n):
        u, w = vert[2 * i], vert[2 * i + 1]
        if u == w and seglen[i] < 3 * J: continue
        key = (min(u, w), max(u, w)); dup = False
        for k in seen.get(key, ()):
            if abs(edges[k][2] - seglen[i]) <= 0.15 * max(edges[k][2], seglen[i]): dup = True; break
        if dup: continue
        seen.setdefault(key, []).append(len(edges)); edges.append((u, w, seglen[i], i))
    if not edges: return None
    adj = {}
    for k, (u, w, L, i) in enumerate(edges): adj.setdefault(u, []).append(k); adj.setdefault(w, []).append(k)
    # start edge + direction
    if line is not None:
        k0 = min(range(len(edges)), key=lambda k: _proj(segs[edges[k][3]], line[0], line[1])[0])
        _d, s_on, si = _proj(segs[edges[k0][3]], line[0], line[1])
    else:
        k0 = max(range(len(edges)), key=lambda k: edges[k][2]); s_on = 0.0; si = 0
    u0, w0, L0, i0 = edges[k0]; sp = segs[i0]
    if head is not None:
        a, b = sp[si], sp[min(si + 1, len(sp) - 1)]
        fwd = (b[0] - a[0]) * math.cos(head) + (b[1] - a[1]) * math.sin(head) >= 0
    else: fwd = True
    F, B = (w0, u0) if fwd else (u0, w0)           # forward vertex (the heading points to it), back vertex
    ahead = (L0 - s_on) if fwd else s_on            # metres of the start segment beyond the line
    want_closed = closed_hint if closed_hint is not None else True
    cnt = [0]

    def dfs_paths(src, banned, target, lo_cut):
        """simple paths from src (vertex set `banned` excluded); yields (edges [(k, from)], length). target vertex None = every prefix."""
        stack = [(src, [], 0.0, {src})]
        while stack:
            v, pe, ln, vis = stack.pop(); cnt[0] += 1
            if cnt[0] > budget: return
            if target is None or v == target: yield pe, ln
            if target is not None and v == target: continue
            if lo_cut is not None and ln > lo_cut: continue
            for k in adj.get(v, ()):
                if k == k0: continue
                u, w, L, i = edges[k]; nv = w if u == v else u
                if u == w:                                   # a loop segment (starts and ends at this junction): run it once
                    if any(kk == k for kk, _f in pe): continue
                    stack.append((v, pe + [(k, v)], ln + L, vis)); continue
                if nv in vis or nv in banned: continue
                stack.append((nv, pe + [(k, v)], ln + L, vis | {nv}))

    def assemble(start_v, pe):
        out = []; v = start_v
        for k, frm in pe:
            u, w, L, i = edges[k]; s = segs[i] if frm == u else segs[i][::-1]
            for p in s:
                if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1.0: out.append(p)
        return out
    spf = sp if fwd else sp[::-1]                   # start segment in driving direction
    s_line_on = s_on if fwd else L0 - s_on
    if want_closed:
        bestc = None
        if u0 == w0:                                 # one segment is the whole loop
            bestc = ([], 0.0)
        else:
            for pe, ln in dfs_paths(F, set(), B, (cat * 1.25 if cat else None)):
                tot = ln + L0
                e = abs(tot - cat) if cat else -tot
                if bestc is None or e < bestc[2]: bestc = (pe, ln, e)
        if bestc is not None:
            pts = list(spf)
            for p in assemble(F, bestc[0]):
                if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1.0: pts.append(p)
            if len(pts) > 2 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) < 1.0: pts.pop()
            # rotate so the lap starts at the start segment's first node (unchanged) and close it
            tot = _plen(pts) + math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])
            if tot > 3 * J and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) <= J * 1.5 + 1.0:
                return {'pts': pts, 'closed': True, 'ratio': tot / cat if cat else 0.0, 'length': tot, 'finish': tot, 'line': s_line_on,
                        'edges': len(bestc[0]) + 1}
        if closed_hint:                              # a circuit without a cycle at this join: try the next join
            return None
    # open: forward
    bestf = None
    for pe, ln in dfs_paths(F, {B}, None, (cat * 1.3 + RUNOUT if cat else None)):
        tot = ahead + ln
        # the route is trimmed at the catalog length afterwards, so a prefix that reaches it wins over a shorter one (the junction gaps are not in the
        # segment lengths, so a prefix just short of the catalog length is really shorter; grunt test_tracks c, 2026-12-01). A per-junction gap allowance
        # was tried: it pushed real sprints to 60..100 m joins (hops up to 420 m), so only the undershoot weight + the tie break toward the longer prefix.
        e = ((tot - cat) if tot >= cat else 3.0 * (cat - tot) + 1e-3) if cat else -tot
        if bestf is None or e < bestf[2]: bestf = (pe, ln, e)
    fw = assemble(F, bestf[0]) if bestf else []
    used = set([F] + [edges[k][0] for k, _f in (bestf[0] if bestf else [])] + [edges[k][1] for k, _f in (bestf[0] if bestf else [])])
    behind = s_line_on
    bk = []; moved = False
    fwd_tot = ahead + (bestf[1] if bestf else 0.0)
    if cat and fwd_tot < 0.9 * cat:
        # the route continues BEHIND the marked line (L4RA SH drifts: the line marker sits mid-hill, the catalog length = the whole hill run): take the
        # backward path that makes up the missing length; the race then starts at its far end (line moved, the original grid dropped by the caller)
        need = cat - fwd_tot - behind; bestb = None
        for pe, ln in dfs_paths(B, used, None, need * 1.3 + 50):
            e = abs(ln - need)
            if bestb is None or e < bestb[1]: bestb = (pe, e, ln)
        if bestb and abs(behind + bestb[2] + fwd_tot - cat) < abs(fwd_tot - cat):
            bk = assemble(B, bestb[0])[::-1]; moved = True
        elif need > 0 and behind + fwd_tot > fwd_tot:
            moved = True                              # only the start segment's part behind the line
    if not moved and behind < BACK_STUB:
        bestb = None
        for pe, ln in dfs_paths(B, used, None, BACK_STUB * 3):
            e = abs(behind + ln - BACK_STUB * 1.5)
            if bestb is None or e < bestb[1]: bestb = (pe, e)
        if bestb: bk = assemble(B, bestb[0])[::-1]
    pts = []
    for p in bk + list(spf) + fw:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1.0: pts.append(p)
    # line position along pts, trim the far end at line + catalog length + RUNOUT
    _d, sl, _i = _proj(pts, (line[0] if line else spf[0][0]), (line[1] if line else spf[0][1]))
    if moved:                                         # start at the route's beginning: a straight stub behind it for the grid
        dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]; nn = math.hypot(dx, dy) or 1.0
        pts = [(pts[0][0] - dx / nn * BACK_STUB, pts[0][1] - dy / nn * BACK_STUB)] + pts; sl = BACK_STUB
    total = _plen(pts)
    fin = min(total, sl + cat) if cat else total
    if total > fin + RUNOUT: pts = _cut(pts, 0.0, fin + RUNOUT)
    s0 = max(0.0, sl - max(BACK_STUB * 1.5, 0.0))
    if s0 > 1.0:
        pts = _cut(pts, s0, _plen(pts)); sl -= s0; fin -= s0
    fwd_len = fin - sl
    return {'pts': pts, 'closed': False, 'ratio': fwd_len / cat if cat else 0.0, 'length': fwd_len, 'finish': fin, 'line': sl,
            'edges': (len(bestf[0]) if bestf else 0) + 1, 'line_moved': moved}


def orient_route(pts, mk):
    """The game's start grid decides the driving direction (trackdata.path_order only guesses it from the stored node order: L4RA 4011 came out reversed, 177 deg
    off the slot heading). Reverses `pts` when the route direction at the node nearest to the start line marker opposes the heading of slot 0.
    mk = one event of read_markers (NFS world frame); None = unchanged. -> (pts, reversed)"""
    if not mk or len(pts) < 3: return pts, False
    lx, ly, _lz, _lt = mk['line']; sx, sy, _sz, th = mk['slots'][0]
    i = min(range(len(pts)), key=lambda k: (pts[k][0] - lx) ** 2 + (pts[k][1] - ly) ** 2)
    a = pts[i - 1] if i > 0 else pts[i]; b = pts[i + 1] if i + 1 < len(pts) else pts[i]
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx * math.cos(th) + dy * math.sin(th) < 0: return pts[::-1], True
    return pts, False


def cumulative(pts, closed):
    """-> (cum list per node, total length (closed: incl. the closing segment))"""
    cum = [0.0]
    for i in range(1, len(pts)): cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1] + (math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) if closed else 0.0)
    return cum, total


def _at(pts, cum, total, closed, s):
    n = len(pts)
    if closed: s %= total
    else: s = min(max(s, 0.0), cum[-1])
    lo, hi = 0, n
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if cum[mid] <= s: lo = mid
        else: hi = mid
    i = lo; j = (i + 1) % n
    b = cum[j] if j else total
    if not closed and i == n - 1: return pts[i]
    t = (s - cum[i]) / (b - cum[i]) if b - cum[i] > 1e-6 else 0.0
    return (pts[i][0] + (pts[j][0] - pts[i][0]) * t, pts[i][1] + (pts[j][1] - pts[i][1]) * t)


def curvature(pts, cum, total, closed, s, win=12.0):
    """turning angle between the chords [s-win, s] and [s, s+win] / the distance of their midpoints = 1 / radius (rad / m) at path distance s"""
    if not closed:                      # open route: shrink the window at both ends (a clamped point would give a zero chord and a bogus turn)
        win = min(win, s, cum[-1] - s)
        if win < 1.0: return 0.0
    a = _at(pts, cum, total, closed, s - win); b = _at(pts, cum, total, closed, s); c = _at(pts, cum, total, closed, s + win)
    h1 = math.atan2(b[1] - a[1], b[0] - a[0]); h2 = math.atan2(c[1] - b[1], c[0] - b[0])
    d = (h2 - h1 + math.pi) % (2 * math.pi) - math.pi
    ln = math.hypot(b[0] - a[0], b[1] - a[1]) + math.hypot(c[0] - b[0], c[1] - b[1])
    return abs(d) / (ln / 2.0) if ln > 1e-6 else 0.0      # the heading changes between the two chord midpoints = ln / 2 apart


def speed_profile(pts, closed, a_lat=A_LAT, a_brake=A_BRAKE, vcap=V_CAP, vmin=6.0, step=4.0):
    """AI target speed per path node (m/s): v = sqrt(a_lat / kappa) (kappa = curvature over +-12 m), capped to vcap and floored to vmin, then a backward
    brake pass (v[i] <= sqrt(v[i+1]^2 + 2 a_brake ds)) over a resampled path (closed: two laps so the seam is consistent), sampled back at the nodes."""
    cum, total = cumulative(pts, closed)
    if total <= 0: return [vcap] * len(pts)
    m = max(8, int(total / step)); ds = total / m if closed else cum[-1] / m
    s_ = [i * ds for i in range(m + 1)]
    v = []
    for s in s_:
        k = curvature(pts, cum, total, closed, s)
        v.append(vcap if k < 1e-5 else max(vmin, min(vcap, math.sqrt(a_lat / k))))
    rounds = 2 if closed else 1
    for _ in range(rounds):
        for i in range(m - 1 if not closed else m, -1, -1):
            j = (i + 1) % (m + 1) if closed else i + 1
            if j > m or (closed and j == i): continue
            v[i] = min(v[i], math.sqrt(v[j] * v[j] + 2 * a_brake * ds))
    if not closed: v[m] = min(v[m], vcap)
    out = []
    for c in cum:
        f = min(max(c / ds, 0.0), m - 1e-9); i = int(f); t = f - i
        out.append(v[i] + (v[min(i + 1, m)] - v[i]) * t)
    return out


def race_floats(ev, info, closed, lap_len, finish_s, line_s, vmax, laps=None):
    k = info['kind'] if info else KIND_OTHER
    r = [float(ev), float(k), float(info['length'] if info else 0), float(laps if laps else (info['laps'] if info else 1)), 1.0 if closed else 0.0,
         float(OPPONENTS), float(info['flags'] if info else 0), lap_len, finish_s, line_s, vmax, A_LAT, A_BRAKE, 0.0, 0.0, 0.0]
    return r


def closed_kind(info):
    """catalog entry -> True (lap kinds: circuit, drift, Street X, speedway), False (sprint, drag), None (unknown: the route search decides)"""
    if not info: return None
    return info['kind'] in (KIND_CIRCUIT, KIND_DRIFT, KIND_STREETX, KIND_SPEEDWAY)


def synth_markers(pts_nfs, closed, line_s, z=0.0):
    """A start grid in the TrackPosMarkers layout for an event whose own grid does not stand at the route start (the L4RA SH drifts: line moved to the
    route start, route_graph line_moved): the line at line_s, 8 slots in 2 rows of 4 behind it (front row 2.9 m, rows 5.6 m apart, lanes 3.5 m - the
    spacing of the game's own grids, docs/formats.md), heading = the route direction there. -> marker dict like read_markers (NFS world, theta ccw from +x)."""
    cum, total = cumulative(pts_nfs, closed)
    def at(s):
        a = _at(pts_nfs, cum, total, closed, s - 1.0); b = _at(pts_nfs, cum, total, closed, s + 1.0); c = _at(pts_nfs, cum, total, closed, s)
        return c, math.atan2(b[1] - a[1], b[0] - a[0])
    (lx, ly), th = at(line_s)
    slots = []
    for i in range(8):
        back = 2.9 + 5.6 * (i // 4); lane = (i % 4 - 1.5) * 3.5
        (px, py), t2 = at(line_s - back)
        slots.append((px - math.sin(t2) * lane, py + math.cos(t2) * lane, z, t2))
    return {'slots': slots, 'line': (lx, ly, z, th)}


def race_sections(root_files, ev, pts_nfs, closed, lap_len, line_s, conv, origin, height=None, finish=None, drop_grid=False):
    """Assembles the extra pack data of a track (called by nfsu2_pack.build_track). root_files(kind) -> bytes: 'globalb' / 'markers' (or None).
    pts_nfs = ordered path nodes (NFS world x, y). Returns {'grid': [f32...] or None, 'race': [16 f32], 'rspd': [f32 per node]}. Never raises on missing
    data: no catalog = kind other, no markers = no GRID."""
    info = None; mk = None
    try: info = read_catalog(root_files('globalb')).get(int(ev))
    except (ValueError, OSError, TypeError, struct.error): pass
    try: mk = read_markers(root_files('markers')).get(int(ev))
    except (ValueError, OSError, TypeError, struct.error): pass
    prof = speed_profile(pts_nfs, closed)
    cum, total = cumulative(pts_nfs, closed)
    if closed or finish is None: finish = lap_len if closed else cum[-1]
    if drop_grid and pts_nfs:                       # the game's grid is not at the route start: our own grid at the (moved) line
        mk = synth_markers(pts_nfs, closed, line_s, origin[2])
    return {'grid': grid_floats(mk, conv, origin, height) if mk else None,
            'race': race_floats(int(ev), info, closed, lap_len, finish, line_s, max(prof) if prof else V_CAP, laps=None if closed else 1),
            'rspd': prof, 'info': info}


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2: print(__doc__); sys.exit(2)
    root = sys.argv[1]
    cat = read_catalog(open(root + '/GLOBAL/GLOBALB.BUN', 'rb').read())
    for e, i in sorted(cat.items()): print(e, KIND_NAMES[i['kind']], i['length'], hex(i['flags']), i['name'])
