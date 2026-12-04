#!/usr/bin/env python3
"""NFSU2 vinyl definitions + baking onto the car skin (nfsu2pack-13, docs/carlook.md "vinyls"). Stdlib only.

What the original data says (verified on the owner's install 2026-12-02, 350Z / Sentra; the exe was not run):
 * The garage part DB (GLOBALB 0x80034602, tools/paints.py) has 899 slot-50 parts, one per *vinyl layer piece*. A piece is
   {name hash, display name, texture stem}: the display name is the shop label ("1A", "STRIPE 1", "USA") and the TEXTURE attribute
   (0xfd35fe70) is an offset / 4 into the part-DB string table whose string is the art stem ("TEAR_002A", "HOOD_STRIPE1",
   "FLAGS_USA").  A vinyl STYLE is one display number plus its A/B/C/D pieces in the same group: "1A" + "1B" + "1C" = TEAR_002
   with three layers.  A piece's mask is <CAR>_<stem>_MASK and its art is <CAR>_<stem> in CARS/<CAR>/VINYLS.BIN.
 * REMAP (0x39dd714) / NUMREMAPCOLOURS (0x6212682b) / NUMCOLOURS (0x564b8cb6) are part attributes; the key names are the
   exe strings of the same hashes.  REMAP=1: the art palette is a colour map (red ramp = colour 0, green = 1, blue = 2);
   REMAP=0: the art palette already holds the final colours (flags, manufacturer logos, ART FACTORY, unique vinyls).
 * VINYLS.BIN is a TPK (not 1786 loose files): 512 x 512 P8.  The masks are fmt 0x08 (palette = grey coverage ramp); the art
   is fmt 0x80 / 0x81 (palette = 256 x BGRA colour, alpha = the original layer shading).  The TPK name field is 24 B and
   truncates long names, so lookups use bStringHash(<CAR>_<stem>[_MASK]) and never the stored name.
 * The 512 x 512 UV layout is exactly the DOORLINE skin layout (docs/carlook.md): mask/art pixels map 1:1 onto the skin.
   DOORLINE_MASK value 128 marks the vinyl-stop areas; vinyl is clipped there.
 * Game composition order (from the exe strings and the car slot mapping in docs/career.md 2e): paint -> up to four vinyl
   layers (car slots 0x40..0x43, colour slots 0x4d..0x5c = VINYL_COLOUR0_0..VINYL_COLOUR3_3) -> DOORLINE detail art / panel
   lines.  Within a style the pieces are painted A -> B -> C -> D; disjoint masks make the order mostly irrelevant but it is
   kept so a future multi-piece design stacks the same way every time.

Baking (chosen over shipping layer textures + a world layer table): a selected style is 1..4 mask + 1..4 art P8 textures
(262 KB each compressed less, but a 512^2 RGBA layer in the pack is 1 MB before downscale).  Baking costs no extra pack
texture, no shader change and no new GSN1 section: the existing CATL skin overlay is the composited paint -> vinyl -> DOORLINE
skin the game itself builds.  A pack carries one player's vinyl choice per car, so the runtime cannot switch it anyway.
"""
import os, re, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tpk, paints                                                    # noqa: E402
from bchunk import walk                                               # noqa: E402
from ug2geom import bhash                                             # noqa: E402

S_VINYL = 50
K_REMAP, K_NUMREMAPCOLOURS, K_NUMCOLOURS, K_TEXTURE = 0x39dd714, 0x6212682b, 0x564b8cb6, 0xfd35fe70
SKIN_PX = 512                                                         # DOORLINE / VINYLS.BIN layout
_DIGITS = re.compile(r'^(\d+)[A-Z]?$')


def _stem(db, p):
    off = db.attributes(p).get(K_TEXTURE)
    if off is None: return None
    o = off * 4
    if o < 0 or o >= len(db.S): return None
    e = db.S.find(b'\0', o)
    return db.S[o:e if e >= 0 else len(db.S)].decode('latin1')


def catalog(gb):
    """-> list of vinyl pieces {hash, group, name, stem, remap, colours, num_colours} from GLOBALB (or a paints.PartDB)."""
    db = gb if isinstance(gb, paints.PartDB) else paints.PartDB(gb)
    out = []
    for p in db.parts:
        if p[1] != S_VINYL: continue
        stem = _stem(db, p)
        if not stem: continue
        a = db.attributes(p)
        out.append({'hash': p[0], 'group': p[2], 'name': db.name(p), 'stem': stem,
                    'remap': bool(a.get(K_REMAP, 0)), 'colours': int(a.get(K_NUMREMAPCOLOURS, 0)),
                    'num_colours': int(a.get(K_NUMCOLOURS, 0))})
    return out


def style_no(part):
    m = _DIGITS.match(part['name'] or '')
    return int(m.group(1)) if m else None


def _base(part):
    """Art stem without the A/B/C/D piece suffix ("TEAR_002A" -> "TEAR_002"; "LIQUID_802" stays, its A piece has no suffix)."""
    stem, n = part['stem'], style_no(part)
    if n is not None and len(stem) > 1 and stem[-1] in 'ABCD': return stem[:-1]
    return stem


def _layer(part):
    n = part['name'] or ''
    return n[-1] if n and n[-1] in 'ABCD' else 'A'


def style_parts(cat, part):
    """All pieces of one vinyl style in layer order A..D (a single-part style returns just that piece)."""
    n = style_no(part)
    if n is None: return [part]
    base = _base(part)
    out = [q for q in cat if q['group'] == part['group'] and style_no(q) == n and _base(q) == base]
    return sorted(out, key=lambda q: (_layer(q), q['stem']))


def resolve(cat, ident, group=None):
    """Find one vinyl piece by part hash (0x...), GROUP/NAME, display name or art stem ("TRIBAL_000", "TRIBAL_000A").
    GROUP disambiguates the repeated shop labels ("USA" exists as two different vinyls)."""
    s = str(ident).strip()
    if s.lower().startswith('0x'):
        h = int(s, 16)
        hit = [p for p in cat if p['hash'] == h]
        if hit: return hit[0]
        raise ValueError("vinyl part hash %s not in the part DB" % s)
    if (':' in s or '/' in s):
        g, name = re.split(r'[:/]', s, 1)
        try: group = int(g, 0)
        except ValueError: pass
        else: s = name
    if group is not None: cat = [p for p in cat if p['group'] == group]
    key = s.lower()
    exact = [p for p in cat if p['name'].lower() == key or p['stem'].lower() == key]
    if not exact:
        exact = [p for p in cat if p['stem'].lower().startswith(key) and (len(p['stem']) == len(key) or p['stem'][len(key)] in 'ABCD')]
    if len(exact) == 1: return exact[0]
    if exact:                                  # a bare style stem matches all its pieces: they are one style, pick its A piece
        styles = {}
        for p in sorted(exact, key=_layer): styles.setdefault((p['group'], style_no(p), _base(p)), p)
        if len(styles) == 1: return next(iter(styles.values()))
    if not exact: raise ValueError("no vinyl %r in the part DB%s" % (s, '' if group is None else ' (group %d)' % group))
    raise ValueError("vinyl %r is ambiguous: %s (use GROUP/NAME or the exact art stem)" %
                     (s, ', '.join('%d/%s' % (p['group'], p['name']) for p in exact[:12])))


def parse_colours(values):
    """--vinyl-colour values ("r,g,b" or "v", repeatable) -> [(r, g, b), ...]; semicolon lists also accepted."""
    if not values: return []
    if isinstance(values, str): values = [values]
    out = []
    for v in values:
        if isinstance(v, (tuple, list)):                     # already parsed (nfsu2_pack passes tuples to prepare)
            n = [int(x) for x in v]
            if len(n) == 1: n = n * 3
            if len(n) != 3 or any(x < 0 or x > 255 for x in n): raise ValueError("vinyl colour %r: expected r,g,b (0..255)" % (v,))
            out.append(tuple(n)); continue
        for item in str(v).split(';'):
            if not item.strip(): continue
            n = [int(x) for x in item.split(',')]
            if len(n) == 1: n = n * 3
            if len(n) != 3 or any(x < 0 or x > 255 for x in n): raise ValueError("vinyl colour %r: expected r,g,b (0..255)" % item)
            out.append(tuple(n))
    return out


def colour_slots(colours, n):
    """Exactly n colours. A missing colour repeats the previous one (no colour -> white). More colours than the style uses are dropped."""
    n = max(1, int(n or 1))
    out = list(colours or [])[:n]
    if not out: out = [(255, 255, 255)]
    while len(out) < n: out.append(out[-1])
    return out


class VinylPack:
    """Lazy reader for one CARS/<CAR>/VINYLS.BIN (TPK). Decodes only the selected art / mask blobs (loading all 1788 with
    tpk.read_pack costs 60 s per car; this is < 5 ms plus one blob per layer)."""

    def __init__(self, car, buf):
        self.car, self.buf, self.cache = car.upper(), buf, {}
        slots = None
        for _d, off, cid, size, _k in walk(buf):
            if cid == 0x33310003: slots = (off + 8, size)
        if slots is None: raise ValueError("%s VINYLS.BIN: no TPK slot table" % car)
        p, size = slots
        self.slot = {}
        for i in range(size // 24):
            key, o, e, _dsz, _h, _z = struct.unpack_from('<6I', buf, p + i * 24)
            if e and o + e <= len(buf): self.slot[key] = (o, e)

    def texture(self, key):
        if key in self.cache: return self.cache[key]
        sl = self.slot.get(key)
        if sl is None: return None
        o, e = sl
        try: r = tpk.blob_decode(self.buf[o:o + e])
        except Exception: return None          # noqa: BLE001 - one broken blob only loses its vinyl
        P = len(r) - 120
        if P < 0: return None
        w, h = struct.unpack_from('<HH', r, P + 0x20); fmt = r[P + 0x26]
        if fmt not in tpk.P8: return None
        ip, pp, _isz, psz = struct.unpack_from('<4I', r, P + 0x0C)
        pal = r[pp - ip:pp - ip + psz] if psz >= 1024 and 0 <= pp - ip <= P - psz else None
        t = {'w': w, 'h': h, 'fmt': fmt, 'pix': r[:w * h], 'pal': pal}
        self.cache[key] = t
        return t

    def _named(self, stem, mask):
        return self.texture(bhash('%s_%s%s' % (self.car, stem, '_MASK' if mask else '')))

    def mask(self, stem):
        """-> (w, h, coverage bytearray) from the P8 mask palette (the palette holds the grey coverage, the indices are arbitrary)."""
        t = self._named(stem, True)
        if not t or not t['pal']: return None
        lut = bytes(t['pal'][i * 4 + 2] for i in range(256))       # BGRA palette -> R (the masks are grey)
        return t['w'], t['h'], bytearray(lut[v] for v in t['pix'])

    def art(self, stem):
        """-> (w, h, RGBA bytearray) of the vinyl art (fmt 0x80 / 0x81 P8 + BGRA palette)."""
        t = self._named(stem, False)
        if not t or not t['pal']: return None
        pal = t['pal']; lut = [bytes((pal[i * 4 + 2], pal[i * 4 + 1], pal[i * 4], pal[i * 4 + 3])) for i in range(256)]
        o = bytearray(t['w'] * t['h'] * 4)
        o[:] = b''.join(lut[v] for v in t['pix'])
        return t['w'], t['h'], o


def _resample(data, sw, sh, tw, th, ch):
    if sw == tw and sh == th: return data
    out = bytearray(tw * th * ch)
    for y in range(th):
        sy = min(sh - 1, y * sh // th)
        for x in range(tw):
            sx = min(sw - 1, x * sw // tw)
            si, di = (sy * sw + sx) * ch, (y * tw + x) * ch
            out[di:di + ch] = data[si:si + ch]
    return out


def _remap(r, g, b, cols):
    """Colour-map one art texel. Red / green / blue ramps are VINYL_COLOUR0 / 1 / 2; neutral texels (white highlights,
    antialias) keep their grey. The ramp level is the dominant channel (the art palette stores shading there)."""
    mx = max(r, g, b)
    if mx == 0: return (0, 0, 0)
    if mx - min(r, g, b) < max(8, mx // 16): return (r, g, b)
    i = 0 if r >= g and r >= b else (1 if g >= b else 2)
    c = cols[min(i, len(cols) - 1)]
    return (c[0] * mx // 255, c[1] * mx // 255, c[2] * mx // 255)


def composite(bottom, top):
    """Normal alpha composite: top over bottom, both unassociated RGBA. Returns a new bytearray."""
    out = bytearray(bottom)
    for i in range(0, len(out), 4):
        sa = top[i + 3]
        if not sa: continue
        da = out[i + 3]
        oa = sa + (da * (255 - sa)) // 255
        if oa <= 0: continue
        den = oa * 255
        out[i] = (top[i] * sa * 255 + out[i] * da * (255 - sa)) // den
        out[i + 1] = (top[i + 1] * sa * 255 + out[i + 1] * da * (255 - sa)) // den
        out[i + 2] = (top[i + 2] * sa * 255 + out[i + 2] * da * (255 - sa)) // den
        out[i + 3] = oa
    return out


def bake(pack, parts, colours, w=SKIN_PX, h=SKIN_PX, stop=None):
    """Selected style pieces -> RGBA overlay in the 512 x 512 DOORLINE layout, transparent elsewhere.
    stop = DOORLINE_MASK grey bytes: 128 (vinyl stop area) clips the vinyl. Colours are the VINYL_COLOUR<layer>_0..3 slots
    (up to 4; the data uses <= 3 remap colours). Layer order A -> B -> C -> D."""
    out = bytearray(w * h * 4)
    for part in parts:
        m = pack.mask(part['stem'])
        a = pack.art(part['stem'])
        if not m or not a: continue
        mw, mh, cov = m
        aw, ah, art = a
        cov = _resample(cov, mw, mh, w, h, 1)
        art = _resample(art, aw, ah, w, h, 4)
        cols = colour_slots(colours, part['colours'])
        remap = part['remap']
        for i in range(w * h):
            al = cov[i]
            if not al: continue
            if stop is not None and stop[i] >= 100: continue
            o = i * 4
            if remap:
                sr, sg, sb = _remap(art[o], art[o + 1], art[o + 2], cols)
            else:
                sr, sg, sb = art[o], art[o + 1], art[o + 2]
            da = out[o + 3]
            oa = al + (da * (255 - al)) // 255
            if oa <= 0: continue
            den = oa * 255
            out[o] = (sr * al * 255 + out[o] * da * (255 - al)) // den
            out[o + 1] = (sg * al * 255 + out[o + 1] * da * (255 - al)) // den
            out[o + 2] = (sb * al * 255 + out[o + 2] * da * (255 - al)) // den
            out[o + 3] = oa
    return out


def prepare(root, car, find_dir, gb, ident, group=None, colours=None):
    """Convert options -> (VinylPack, style parts, colours) for cartex.CarTextures.vinyl or raise a readable ValueError."""
    if not gb: raise ValueError("vinyl %r: GLOBALB.BUN is needed for the vinyl part DB" % ident)
    cat = catalog(gb)
    part = resolve(cat, ident, group)
    parts = style_parts(cat, part)
    path = find_dir(root, 'CARS', car.upper(), 'VINYLS.BIN')
    buf = open(path, 'rb').read()
    cols = colour_slots(parse_colours(colours), max(p['colours'] for p in parts)) if any(p['remap'] for p in parts) else []
    return VinylPack(car, buf), parts, cols, part


def _main(argv):
    if len(argv) >= 2 and argv[0] == 'list':
        cat = catalog(open(os.path.join(argv[1], 'GLOBAL', 'GLOBALB.BUN'), 'rb').read())
        for p in cat:
            print('%3d  %-24s %-28s %s %d' % (p['group'], p['name'], p['stem'], 'remap' if p['remap'] else 'art', p['colours']))
        return 0
    print("usage: vinyls.py list <install>")
    return 2


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))
