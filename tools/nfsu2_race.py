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


def race_sections(root_files, ev, pts_nfs, closed, lap_len, line_s, conv, origin, height=None):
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
    finish = lap_len if closed else cum[-1]
    return {'grid': grid_floats(mk, conv, origin, height) if mk else None,
            'race': race_floats(int(ev), info, closed, lap_len, finish, line_s, max(prof) if prof else V_CAP),
            'rspd': prof, 'info': info}


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2: print(__doc__); sys.exit(2)
    root = sys.argv[1]
    cat = read_catalog(open(root + '/GLOBAL/GLOBALB.BUN', 'rb').read())
    for e, i in sorted(cat.items()): print(e, KIND_NAMES[i['kind']], i['length'], hex(i['flags']), i['name'])
