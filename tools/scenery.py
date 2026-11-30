#!/usr/bin/env python3
"""NFSU2 track scenery instances + event scenery groups (verified 2026-11-30 on L4RA / L4RC of the owner's install; docs/look2.md).

STREAML4R?.BUN: per streaming section one container 0x80034100 next to the geometry blocks:
  0x34101 section header (60 B, +12 u32 section id = letter * 100 + number, e.g. 306; 26xx = the always-loaded sky / far section)
  0x34102 SceneryInfo, 68 B (after 0x11 filler): char name[24], 8 B ?, +32 u32 model hash LOD A, +36 LOD B, +40 LOD Z (far view, 0 = none),
          ..., +60 f32 radius, +64 u32 ?    (model hash = the 0x134011 object header name hash of a geometry object of the stream)
  0x34103 SceneryInstance, 64 B: f32 bbox min xyz, max xyz (world), +24 u16 info index, u16 flags (0x200 = hidden until a scenery group shows it:
          race barriers, start banners), u16, u16, +32 f32 position xyz, +44 s16 rotation 3x3 (rows, 0x2000 = 1.0), +62 pad.
          world = local x * row0 + y * row1 + z * row2 + position (row vectors, the same convention as the object matrices).
The geometry objects' own header matrices are ONE placement of the model; streets reuse a model many times (L4RA: 10,735 objects, 48,270
instances), so the scene is built from the instances.
L4R?.BUN: 0x34107 = scenery overrides, 8 B: u16 section id, u16 instance index, u16 flags, u16 ?; 0x34108 = scenery groups:
  {u32 0x0B, u32 0x0B, char name[32], u32 name hash, u32 0, u32 n, n x u16 override index} (4-byte aligned). Groups per event:
  BARRIERS_<ev> (race barriers XO_TrackBarrierB = the red neon chevron walls + ZPM_<ev>_FW / BW start banners) and PLAYER_BARRIERS_<ev>
  (XO_TrackBarrier_Player, the same chevron wall model); plus FREE_ROAM*, SMOKEABLE.
Stdlib only (vendored into the GSVR companion converter)."""
import struct
from bchunk import walk

HIDDEN = 0x200


def _strip(x):
    i = 0
    while i < len(x) and x[i] == 0x11: i += 1
    return x[i:]


def sections(buf):
    """-> list of dict(id, infos [(name, hA, hB, hZ, radius)], insts [dict(bb, info, flags, pos, rot)])."""
    secs = []; cur = None
    for d, off, cid, size, k in walk(buf):
        if cid == 0x80034100:
            cur = {}; secs.append(cur)
        elif cur is not None and d == 1 and cid in (0x34101, 0x34102, 0x34103):
            cur[cid] = buf[off + 8:off + 8 + size]
    out = []
    for c in secs:
        if 0x34101 not in c or 0x34102 not in c or 0x34103 not in c: continue
        sid = struct.unpack_from('<I', c[0x34101], 12)[0]
        inf = _strip(c[0x34102]); ins = _strip(c[0x34103])
        infos = []
        for i in range(len(inf) // 68):
            r = inf[i * 68:(i + 1) * 68]
            infos.append((r[:24].split(b'\0')[0].decode('latin1'),) + struct.unpack_from('<3I', r, 32) + struct.unpack_from('<f', r, 60))
        insts = []
        for i in range(len(ins) // 64):
            o = i * 64
            bb = struct.unpack_from('<6f', ins, o); ii, fl = struct.unpack_from('<2H', ins, o + 24)
            pos = struct.unpack_from('<3f', ins, o + 32); rot = [v / 8192.0 for v in struct.unpack_from('<9h', ins, o + 44)]
            if ii < len(infos): insts.append({'bb': bb, 'info': ii, 'flags': fl, 'pos': pos, 'rot': rot, 'idx': i})
        out.append({'id': sid, 'infos': infos, 'insts': insts})
    return out


def groups(buf):
    """L4R?.BUN -> ({group name: [(section id, instance index)]}, override count)."""
    ov = None; raw = {}
    for d, off, cid, size, k in walk(buf):
        if cid == 0x34107 and ov is None: ov = buf[off + 8:off + 8 + size]
        elif cid == 0x34108:
            r = buf[off + 8:off + 8 + size]; p = 0
            while p + 0x34 <= size:
                if struct.unpack_from('<II', r, p) != (11, 11): p += 4; continue
                name = r[p + 8:p + 0x28].split(b'\0')[0].decode('latin1')
                n = struct.unpack_from('<I', r, p + 0x30)[0]
                if p + 0x34 + 2 * n > size: break
                raw[name] = struct.unpack_from('<%dH' % n, r, p + 0x34)
                p = (p + 0x34 + 2 * n + 3) & ~3
    ovs = [struct.unpack_from('<4H', ov, 8 * i) for i in range(len(ov) // 8)] if ov else []
    out = {}
    for name, ids in raw.items():
        out[name] = [(ovs[i][0], ovs[i][1]) for i in ids if i < len(ovs)]
    return out, len(ovs)


def event_shown(grp, ev):
    """{(section id, instance index)} that the event's groups show (BARRIERS_<ev>, PLAYER_BARRIERS_<ev>)."""
    out = set()
    for g in ('BARRIERS_' + ev, 'PLAYER_BARRIERS_' + ev):
        out.update(grp.get(g, ()))
    return out


def place(part, inst):
    """model part (local verts) at an instance -> new part dict with world verts (pos + row-vector rotation)."""
    r = inst['rot']; px, py, pz = inst['pos']; vs = []
    for v in part['verts']:
        x, y, z = v[0], v[1], v[2]
        vs.append((x * r[0] + y * r[3] + z * r[6] + px, x * r[1] + y * r[4] + z * r[7] + py, x * r[2] + y * r[5] + z * r[8] + pz) + tuple(v[3:]))
    q = dict(part); q['verts'] = vs; return q


def local_to_world(inst, x, y, z):
    r = inst['rot']; px, py, pz = inst['pos']
    return (x * r[0] + y * r[3] + z * r[6] + px, x * r[1] + y * r[4] + z * r[7] + py, x * r[2] + y * r[5] + z * r[8] + pz)
