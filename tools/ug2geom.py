#!/usr/bin/env python3
"""NFSU2 GEOMETRY.BIN parser (car parts / frontend platforms). Verified on real 350Z + Crib01 data 2026-11-29.
Object (container 0x80134010): leaf 0x134011 header: [0x00/0x11 filler] u32 0x16 marker (low 16 bit; high bits are flags) at P (0x0C..0x18), P+4 name hash (bStringHash), P+0x14 bbox min f3, P+0x24 bbox max f3, P+0x34 matrix 4x4, name at P+0x98 (C string);
 leaf 0x134012 texture-slot hashes (8 B each), 0x134013 material hashes (8 B each);
 mesh container 0x80134100: leaf 0x134B01 vertices (car stride 36 B: pos f3, normal f3, u32 BGRA colour, uv f2; room/world stride 24 B: pos f3, u32 colour, uv f2 -- stride auto-detected from index range), 0x134B02 submesh records (60 B:
 +0x0C idxCount, +0x1C materialIdx, +0x20 texSlot, +0x34 idxStart; indices are u16 TRIANGLE LISTS), 0x134B03 u16 indices.
 Leaves start with a variable run of 0x11 filler bytes (alignment)."""
import struct
from bchunk import walk

def strip11(s):
    i = 0
    while i < len(s) and s[i] == 0x11: i += 1
    return s[i:]

def bhash(s):
    h = 0xFFFFFFFF
    for c in s.encode('latin1'): h = (h * 33 + c) & 0xFFFFFFFF
    return h

def parse(buf):
    """-> list of dict(name, hash, bmin, bmax, matrix, slots, mats, verts[(pos,nrm,col,uv)], subs[(cnt,texi,mati,start)],
    subflags (one u32 shader-flag word per submesh, +0x38), idx[])"""
    ch = walk(buf); parts = []; cur = None
    for d, off, cid, size, k in ch:
        body = off + 8
        if cid == 0x80134010:
            cur = {'slots': [], 'mats': [], 'verts': [], 'subs': [], 'subflags': [], 'idx': ()}; parts.append(cur)
        elif cur is None: continue
        elif cid == 0x134011:
            s = buf[body:body + size]
            # Header = [alignment filler 0x00/0x11, variable 0x0C..0x1C B] 0x16 marker @P, hash @P+4, bbox min @P+0x14, bbox max @P+0x24, 4x4 matrix @P+0x34, name @P+0x98.
            # (filler aligns the matrix to 16 B; rooms/cars happened to have P=0x0C, track stream objects have 0x0C..0x18 -> fixed offsets misplaced half of the objects)
            P = 0x0C
            for q in range(0, min(0x24, len(s) - 0x98), 4):
                if struct.unpack_from('<I', s, q)[0] & 0xFFFF == 0x16 and all(c in (0, 0x11) for c in s[:q]) and len(s) >= q + 0x98:
                    P = q; break
            cur['hash'] = struct.unpack_from('<I', s, P + 4)[0]
            cur['bmin'] = struct.unpack_from('<3f', s, P + 0x14); cur['bmax'] = struct.unpack_from('<3f', s, P + 0x24)
            cur['matrix'] = struct.unpack_from('<16f', s, P + 0x34)
            cur['name'] = s[P + 0x98:P + 0x98 + 0x3C].split(b'\0')[0].decode('latin1')
        elif cid == 0x134012: cur['slots'] = [struct.unpack_from('<I', buf, body + i * 8)[0] for i in range(size // 8)]
        elif cid == 0x134013: cur['mats'] = [struct.unpack_from('<I', buf, body + i * 8)[0] for i in range(size // 8)]
        elif cid == 0x134B01:
            cur['vb'] = buf[body:body + size]            # raw: _decode_verts finds the 0x11 filler (a first 0x11 byte is vertex data)
        elif cid == 0x134B02:
            sb = buf[body:body + size]; sb = sb[len(sb) - len(sb) // 60 * 60:]      # filler = size % 60 (a record may itself start with 0x11: FOCUS body)
            for r in range(len(sb) // 60):
                f = struct.unpack_from('<15I', sb, r * 60)
                cur['subs'].append((f[3], f[7], f[8], f[13]))
                cur['subflags'].append(f[14])           # +0x38 shader flags (0x40 = worldreflect / road surface)
        elif cid == 0x134B03:
            ib = strip11(buf[body:body + size]); cur['idx'] = struct.unpack('<%dH' % (len(ib) // 2), ib[:len(ib) // 2 * 2])
    for p in parts: _decode_verts(p)
    return parts

def _vb_skip(vb, mx):
    """byte offset of the vertex array in a 0x134B01 leaf body.

    The leaf body starts with a 0x11 run (alignment filler + a per-object header, both all 0x11) that is
    16-byte aligned in the file: the body sits at file offset %16 == 12, so the array starts at
    body + 4 + 16*k. A first vertex byte that is itself 0x11 extends the run, so the run length alone is
    not the offset (TRN_*_CHOP_*: 53 x 0x11 = 52 filler + the 0x11 low byte of the first x coordinate).
    -> (skip, None) or (None, error) when no offset covers the highest index.
    """
    run = 0
    while run < len(vb) and vb[run] == 0x11:
        run += 1
    first = 4 + 16 * ((run - 4) // 16) if run >= 4 else 0     # largest 4+16k <= run (0 for a short run)
    cands = [first] + [first - 16 * k for k in range(1, first // 16 + 1)] + [0]
    for skip in dict.fromkeys(cands):                        # descending filler size, then no filler
        fits = [st for st in (24, 36, 28, 32, 40)            # world: 24 B (pos, BGRA, uv); cars: 36 B (pos, normal, BGRA, uv)
                if (len(vb) - skip) % st == 0 and (len(vb) - skip) // st > mx]
        if fits:
            return skip, max(fits)                           # the widest stride: old behaviour, fewest vertices
    return None, None


def _decode_verts(p):
    vb = p.pop('vb', b''); mx = max(p['idx']) if p['idx'] else -1
    skip, best = _vb_skip(vb, mx)
    if skip is None:                          # unreadable leaf: keep the old fallback (a clear bbox / index error is better than a crash)
        skip, best = 0, 36
    vb = vb[skip:]
    p['skip'] = skip
    p['stride'] = best; n = len(vb) // best
    if best == 36: p['verts'] = [struct.unpack_from('<3f3fI2f', vb, i * 36) for i in range(n)]
    elif best == 24: p['verts'] = [struct.unpack_from('<3f', vb, i * 24) + (0.0, 0.0, 1.0) + struct.unpack_from('<I2f', vb, i * 24 + 12) for i in range(n)]
    else: p['verts'] = [struct.unpack_from('<3f', vb, i * best) + (0.0, 0.0, 1.0, 0, 0.0, 0.0) for i in range(n)]

def tris(part):
    out = []
    for cnt, mat, slot, start in part['subs']:
        ix = part['idx']
        for t in range(start, start + cnt - 2, 3):
            a, b, c = ix[t], ix[t + 1], ix[t + 2]
            if a != b and b != c and a != c: out.append((a, b, c, mat, slot))
    return out

def write_obj(parts, path, scale=1.0):
    L = []; base = 1
    for p in parts:
        L.append('o ' + p['name'] or 'part')
        for v in p['verts']: L.append('v %.5f %.5f %.5f' % (v[0] * scale, v[2] * scale, -v[1] * scale))   # game: X fwd, Y side, Z up -> OBJ Y-up
        for v in p['verts']: L.append('vt %.5f %.5f' % (v[7], 1 - v[8]))
        for v in p['verts']: L.append('vn %.4f %.4f %.4f' % (v[3], v[5], -v[4]))
        for a, b, c, m, s in tris(p):
            L.append('f %d/%d/%d %d/%d/%d %d/%d/%d' % ((base + a,) * 3 + (base + b,) * 3 + (base + c,) * 3))
        base += len(p['verts'])
    open(path, 'w').write('\n'.join(L) + '\n')
