#!/usr/bin/env python3
"""NFSU2 body paint table + preset rides from GLOBAL/GLOBALB.BUN (verified 2026-11-30 on the owner's install; docs/look2.md).

Car part database = container 0x80034602:
  0x34603 header (60 B): u32 [8] attribute count, [10] key count, [12] 0x3460a record count, [14] part count
  0x34606 string table (part names, attribute strings), 0x3460c u16 attribute lists ([n, attr index x n] ...),
  0x34605 attributes (8 B: u32 key = bStringHash(attribute name), u32 value), 0x3460b sorted attribute keys,
  0x34604 parts (14 B): u32 part name hash, u8 slot, u8 upgrade group (0x20 L1 / 0x40 L2 / 0x60 L3), u16 ?, u16 name offset / 4 (string table),
           u16 attribute list offset (u16 units into 0x3460c), u16 car type (0xFFFF = every car)
Body paints = slot 48 parts GLOSS_* / METAL_* / PEARL*_PAINT / CUSTOMPAINT_* with attributes RED / GREEN / BLUE (0..255, the base colour), 0x6ba02c05
  (= the light material: bStringHash of a GLOBALB 0x135200 material name, e.g. REGPAINTRED / METPAINTSILVER / PEARL / CUSTOMPAINT_n),
  0xebb03e66 (paint type: bStringHash 'GLOSS' / 'METAL' / 'PEARL') and on a few CUSTOMPAINTs a second colour (0xba7dc0 / 0x7c4c1d7 / 0x368a1a6a).
Preset rides = chunk 0x30220 (0x338 B each): +0x08 car name, +0x28 preset name, part hashes from +0x48; the body paint part hash sits at +0x148.
  The 350Z preset DDAY_PLAYER_CAR (the prologue car the player drives) = METAL_L2_COLOR10 (20, 78, 14): the dark green of the reference shots.
Stdlib only (vendored into the GSVR companion converter)."""
import struct
from bchunk import walk
from ug2geom import bhash

K_RED, K_GREEN, K_BLUE = bhash('RED'), bhash('GREEN'), bhash('BLUE')
K_MAT, K_TYPE = 0x6ba02c05, 0xebb03e66
K_RED2, K_GREEN2, K_BLUE2 = 0x00ba7dc0, 0x07c4c1d7, 0x368a1a6a
TYPES = {bhash('GLOSS'): 0, bhash('METAL'): 1, bhash('PEARL'): 2}
TYPE_NAMES = ('gloss', 'metal', 'pearl', 'other')
PAINT_SLOT = 48
BODY_PREFIX = ('GLOSS_', 'METAL_', 'PEARL', 'CUSTOMPAINT_')


def _chunks(buf):
    out = {}
    for d, off, cid, size, k in walk(buf):
        if cid in (0x34603, 0x34604, 0x34605, 0x34606, 0x3460c, 0x30220, 0x135200) and cid not in out:
            out[cid] = (off + 8, size)
    return out


def materials(buf):
    """{bStringHash(name) and record id: name} of the GLOBALB light materials (0x135200, 160 B, name @+0x14, id @+0x0C)."""
    out = {}
    for d, off, cid, size, k in walk(buf):
        if cid == 0x135200 and size >= 0x34:
            r = buf[off + 8:off + 8 + size]
            n = r[0x14:0x34].split(b'\0')[0].decode('latin1')
            out[struct.unpack_from('<I', r, 0x0C)[0]] = n
            out.setdefault(bhash(n), n)
    return out


class PartDB:
    def __init__(self, buf):
        c = _chunks(buf)
        o, s = c[0x34603]; hdr = struct.unpack_from('<15I', buf, o)
        self.n_attr, self.n_part = hdr[8], hdr[14]
        o, s = c[0x34606]; self.S = buf[o:o + s]
        o, s = c[0x34605]; self.attrs = [struct.unpack_from('<II', buf, o + 8 * i) for i in range(min(self.n_attr, s // 8))]
        o, s = c[0x3460c]; self.L = struct.unpack_from('<%dH' % (s // 2), buf, o)
        o, s = c[0x34604]
        self.parts = [struct.unpack_from('<IBBHHHH', buf, o + 14 * i) for i in range(min(self.n_part, s // 14))]
        self.by_hash = {}
        for p in self.parts: self.by_hash.setdefault(p[0], p)

    def string(self, off):
        e = self.S.find(b'\0', off)
        return self.S[off:e if e >= 0 else len(self.S)].decode('latin1')

    def name(self, p):
        return self.string(p[4] * 4)

    def attributes(self, p):
        o = p[5]
        if o >= len(self.L): return {}
        n = self.L[o]
        return {self.attrs[a][0]: self.attrs[a][1] for a in self.L[o + 1:o + 1 + n] if a < len(self.attrs)}


def body_paints(buf, db=None):
    """-> list of dict(name, rgb, rgb2 (None), type (0 gloss 1 metal 2 pearl 3 other), level (1..3), material, hash) in database order."""
    db = db or PartDB(buf); mats = materials(buf); out = []
    for p in db.parts:
        if p[1] != PAINT_SLOT: continue
        n = db.name(p)
        if not n.startswith(BODY_PREFIX): continue
        a = db.attributes(p)
        if K_RED not in a or K_GREEN not in a or K_BLUE not in a: continue
        rgb2 = (a[K_RED2], a[K_GREEN2], a[K_BLUE2]) if K_RED2 in a and K_GREEN2 in a and K_BLUE2 in a else None
        out.append({'name': n, 'rgb': (a[K_RED] & 255, a[K_GREEN] & 255, a[K_BLUE] & 255),
                    'rgb2': tuple(v & 255 for v in rgb2) if rgb2 else None, 'type': TYPES.get(a.get(K_TYPE), 3),
                    'level': {0x20: 1, 0x40: 2, 0x60: 3}.get(p[2], 0), 'material': mats.get(a.get(K_MAT), ''), 'hash': p[0]})
    return out


def presets(buf, db=None):
    """-> list of dict(car, preset, paint (part name or None)) from chunk 0x30220."""
    db = db or PartDB(buf); c = _chunks(buf)
    if 0x30220 not in c: return []
    o, s = c[0x30220]; out = []
    for i in range(s // 0x338):
        r = buf[o + i * 0x338:o + (i + 1) * 0x338]
        car = r[8:0x28].split(b'\0')[0].decode('latin1'); pn = r[0x28:0x48].split(b'\0')[0].decode('latin1')
        p = db.by_hash.get(struct.unpack_from('<I', r, 0x148)[0])
        out.append({'car': car, 'preset': pn, 'paint': db.name(p) if p else None})
    return out


def default_paint(buf, car, paints=None, db=None):
    """The game's own paint for `car`: its DDAY_PLAYER_CAR preset (the prologue car), else its first *_AI_PRESET / named preset, else the first
    gloss paint of the table. -> (index into paints, preset name or '')."""
    db = db or PartDB(buf); paints = paints if paints is not None else body_paints(buf, db)
    idx = {p['name']: i for i, p in enumerate(paints)}
    pr = [p for p in presets(buf, db) if p['car'].upper() == car.upper() and p['paint'] in idx]
    pr.sort(key=lambda p: (p['preset'] != 'DDAY_PLAYER_CAR', not p['preset'].endswith('_AI_PRESET_1'), p['preset']))
    if pr: return idx[pr[0]['paint']], pr[0]['preset']
    return 0, ''


if __name__ == '__main__':
    import sys
    b = open(sys.argv[1], 'rb').read()
    ps = body_paints(b)
    for i, p in enumerate(ps): print(i, p['name'], p['rgb'], p['rgb2'], TYPE_NAMES[p['type']], 'L%d' % p['level'], p['material'])
    for p in presets(b): print(p)
    for car in sys.argv[2:]: print(car, default_paint(b, car, ps))
