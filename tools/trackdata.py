#!/usr/bin/env python3
"""PIL-free track data readers (event path nodes, stream object placement, section bounds table, collision quads); used by track_view.py / track2obj.py
and vendored into the GSVR companion converter nfsu2_pack.py. Formats: docs/formats.md (verified on L4RC, 2026-11-29)."""
import struct
from bchunk import walk


def path_nodes_buf(b):
    """ROUTESL4R?/Paths<id>.bin bytes -> [(x, y)] of chunk 0x34148 (24-B nodes: f32 x, f32 y, flags, ..., f32 cumulative-like)."""
    for d, o, cid, s, k in walk(b):
        if cid == 0x34148: return [struct.unpack_from('<2f', b, o + 8 + i * 24) for i in range(s // 24)]
    return []


def path_segments_buf(b):
    """-> [[(x, y), ...] per segment]: node byte +8 = segment id (verified on L4RC 4301: 4 segments 0..3; consecutive nodes of a segment are stored together,
    segments are NOT stored in driving order). The u16 pair at +12 is not a simple prev/next link (unknown)."""
    for d, o, cid, s, k in walk(b):
        if cid != 0x34148: continue
        segs = []
        for i in range(s // 24):
            x, y = struct.unpack_from('<2f', b, o + 8 + i * 24); sid = b[o + 8 + i * 24 + 8]
            if not segs or segs[-1][0] != sid: segs.append((sid, []))
            segs[-1][1].append((x, y))
        return [p for _s, p in segs]
    return []


def path_order(segs, join=6.0):
    """Chain the segments into one lap. Start with the first segment, then repeatedly take the unused segment with an END POINT nearest to the current
    end (either its first node, or its last node -> the segment is walked reversed; L4RA city events store segments in random order and some
    reversed, 4014 verified 2026-11-30). Joins farther than `join` metres stop the chain (alternative routes are left out). The lap direction is
    the one in which most nodes are walked in their stored order. Duplicate join points (< 1 m) are dropped. -> ordered [(x, y)]."""
    if not segs: return []
    out = list(segs[0]); used = {0}; fwd = len(segs[0]); rev = 0
    while True:
        ex, ey = out[-1]; best = None
        for i, s in enumerate(segs):
            if i in used or not s: continue
            for flip, p in ((False, s[0]), (True, s[-1])):
                d = (p[0] - ex) ** 2 + (p[1] - ey) ** 2
                if best is None or d < best[0]: best = (d, i, flip)
        if best is None or best[0] > join * join: break
        used.add(best[1]); seg = segs[best[1]][::-1] if best[2] else segs[best[1]]
        if best[2]: rev += len(seg)
        else: fwd += len(seg)
        for p in seg:
            if (p[0] - out[-1][0]) ** 2 + (p[1] - out[-1][1]) ** 2 > 1.0: out.append(p)
    if len(out) > 2 and (out[-1][0] - out[0][0]) ** 2 + (out[-1][1] - out[0][1]) ** 2 < 1.0: out.pop()
    if rev > fwd: out.reverse()
    return out


def path_nodes(inst, reg, ev):
    b = open('%s/TRACKS/ROUTESL4R%s/Paths%s.bin' % (inst, reg, ev), 'rb').read()
    for d, o, cid, s, k in walk(b):
        if cid == 0x34148: return [struct.unpack_from('<2f', b, o + 8 + i * 24) for i in range(s // 24)]

def section_table(inst, reg):
    """L4R<reg>.BUN chunk 0x34152 = SECTION BOUNDS TABLE. Records: u32 0x0B, u32 0x0B, u16 section id, u16 npoints, then f32 bbox min xy, bbox max xy, centre xy, then npoints footprint polygon (x, y) pairs
    (sizes vary; split at the next 0x0B,0x0B marker). Same XY frame as ROUTES Paths nodes and the stream world coordinates. Returns {id: dict(bmin, bmax, centre, poly)}."""
    b = open('%s/TRACKS/L4R%s.BUN' % (inst, reg), 'rb').read(); out = {}
    for d, o, cid, s, k in walk(b):
        if cid != 0x34152: continue
        r = b[o + 8:o + 8 + s]; p = 0
        while p + 12 <= s:
            sid, n = struct.unpack_from('<HH', r, p + 8); q = p + 12
            while q + 8 <= s and struct.unpack_from('<II', r, q) != (11, 11): q += 4
            if q + 8 > s: q = s
            f = struct.unpack_from('<%df' % ((q - p - 12) // 4), r, p + 12)
            out[sid] = {'bmin': f[0:2], 'bmax': f[2:4], 'centre': f[4:6], 'poly': [f[6 + 2 * i:8 + 2 * i] for i in range((len(f) - 6) // 2)]}
            p = q
    return out

def collision_quads(buf):
    """Per-section collision of a STREAML4R?.BUN: top-level 0x80034130 > 0x34134 = 32-B quads: u32 flags (top byte 0x11 ground / 0x51 / 0x01 ...), u16 z base (metres), u16 0xFFFF,
    4 x u16 x/8, 4 x s16 y/8, 4 x s16 dz/256 (z_i = base + dz_i/256; walls use +-127 = vertical extent marker). Verified against visuals: TEMP_ROAD01 z=14.4 -> base 14 + 111/256, start graphic z=29.1 -> 29 + 11/256.
    Returns list of (flags, [(x,y,z)*4]). (0x34131 = section header: id, bbox min/max with z +-127.)"""
    out = []
    ch = walk(buf)
    for d, o, cid, s, k in ch:
        if d != 1 or cid != 0x34134: continue
        r = buf[o + 8:o + 8 + s]
        for i in range(s // 32):
            f = struct.unpack_from('<I2H4H4H4h', r, i * 32)
            # x and y are both SIGNED /8 (L4RA city x < 0 verified 2026-11-30; L4RC only had x > 0)
            zb = f[1] - 65536 if f[1] > 32767 else f[1]        # z base is SIGNED (L4RA harbour roads below 0; was read unsigned -> z 65531, 2026-11-30)
            out.append((f[0], [((f[3 + j] - 65536 if f[3 + j] > 32767 else f[3 + j]) / 8, (f[7 + j] - 65536 if f[7 + j] > 32767 else f[7 + j]) / 8, zb + f[11 + j] / 256) for j in range(4)]))
    return out

def barrier_groups(buf):
    """L4R?.BUN chunk 0x3412f = the collision barrier group table (verified 2026-12-01 on L4RA / L4RC: names match the scenery groups, and every
    group's walls lie under that group's barrier instances): 32-B records {u32 name hash, u32 n, u8 1, char name[23]}. Record k names the group
    whose collision quads carry k in the low flag byte (k = 0 'NONE' = always solid). The game enables the groups of the running event
    (BARRIERS_<ev> + PLAYER_BARRIERS_<ev>); every other group's walls are off (free roam drives through them).
    -> [name per id] ([] when the chunk is missing)."""
    for d, o, cid, s, k in walk(buf):
        if cid != 0x3412f: continue
        out = []
        for i in range(s // 32):
            r = buf[o + 8 + i * 32:o + 8 + (i + 1) * 32]
            out.append(r[9:32].split(b'\0')[0].decode('latin1'))
        return out
    return []


def event_barrier_ids(names, ev):
    """ids (low flag byte of a collision quad) of the event's own barrier groups."""
    want = ('BARRIERS_' + ev).upper(), ('PLAYER_BARRIERS_' + ev).upper()
    return {i for i, n in enumerate(names) if i and n.upper() in want}


def surface_z(quads, x, y, ref):
    """collision surface height at (x, y) closest to ref (flat ground quads only)."""
    best = None
    for fl, q in quads:
        xs = [p[0] for p in q]; ys = [p[1] for p in q]; zs = [p[2] for p in q]
        if (fl >> 24) & 0x0F != 1 or max(zs) - min(zs) > 1.0: continue
        if min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys) and (best is None or abs(sum(zs) / 4 - ref) < abs(best - ref)): best = sum(zs) / 4
    return best

def world_part(p):
    m = p['matrix']; vs = []
    for v in p['verts']:
        x, y, z = v[0], v[1], v[2]
        vs.append((x * m[0] + y * m[4] + z * m[8] + m[12], x * m[1] + y * m[5] + z * m[9] + m[13], x * m[2] + y * m[6] + z * m[10] + m[14]) + tuple(v[3:]))
    q = dict(p); q['verts'] = vs; return q
