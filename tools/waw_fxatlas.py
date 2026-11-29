#!/usr/bin/env python3
"""DXT5 texture atlas for the CoD FX section (CFX1, tools/waw_fx.py). Python 3 stdlib only.

The codec + atlas code is ported from the GSVR ROSE effects converter (half-life repo companion/rose_conv/rosedds.py +
rose_effects.py Atlas / pack_cells / cell_tex, our own code): the player's DXT blocks are COPIED into the atlas (DXT5 as is,
DXT1 colour blocks + an opaque alpha block, DXT3 alpha re-encoded as interpolated alpha); only DXT1 3-colour blocks that use
transparency and non-DXT images are re-encoded. Every cell is a power of two >= TEX_MIN px, so cells stay 4 px block aligned
in all ATLAS_LEVELS mip levels. Row 0 = the TOP row (file order): uploaded raw, Unity shows the atlas upside down, the CFX1
material rects keep that top-down convention (the shader flips v inside the cell).

Input: IWI files (WaW main/*.iwd images): iwi_dds() turns one into the dict(w, h, fmt, levels) the atlas takes.
"""
import struct

import waw_iwd

ATLAS_LEVELS = 4
TEX_MIN = 32


def _rgb565(c):
    r = (c >> 11) & 31; g = (c >> 5) & 63; b = c & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def decode_dxt(fmt, data, w, h):
    """DXT1/3/5 -> RGBA8 (w*h*4). w,h need not be multiples of 4 (cropped)."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    out = bytearray(w * h * 4)
    bs = 8 if fmt == 'DXT1' else 16
    for by in range(bh):
        for bx in range(bw):
            off = (by * bw + bx) * bs
            blk = data[off:off + bs]
            if fmt == 'DXT1':
                cb = blk
            else:
                cb = blk[8:16]
            c0, c1, bits = struct.unpack_from('<HHI', cb, 0)
            p0, p1 = _rgb565(c0), _rgb565(c1)
            if c0 > c1 or fmt != 'DXT1':
                pal = [p0 + (255,), p1 + (255,),
                       tuple((2 * a + b) // 3 for a, b in zip(p0, p1)) + (255,),
                       tuple((a + 2 * b) // 3 for a, b in zip(p0, p1)) + (255,)]
            else:
                pal = [p0 + (255,), p1 + (255,), tuple((a + b) // 2 for a, b in zip(p0, p1)) + (255,), (0, 0, 0, 0)]
            alpha = None
            if fmt == 'DXT3':
                alpha = [((blk[i >> 1] >> ((i & 1) * 4)) & 15) * 17 for i in range(16)]
            elif fmt == 'DXT5':
                alpha = _dxt5_alpha(blk[:8])
            for py in range(4):
                y = by * 4 + py
                if y >= h:
                    break
                for px in range(4):
                    x = bx * 4 + px
                    if x >= w:
                        break
                    i = py * 4 + px
                    r, g, b, a = pal[(bits >> (2 * i)) & 3]
                    if alpha is not None:
                        a = alpha[i]
                    o = (y * w + x) * 4
                    out[o] = r; out[o + 1] = g; out[o + 2] = b; out[o + 3] = a
    return bytes(out)


def _dxt5_alpha(b8):
    a0, a1 = b8[0], b8[1]
    if a0 > a1:
        tab = [a0, a1] + [((7 - k) * a0 + k * a1) // 7 for k in range(1, 7)]
    else:
        tab = [a0, a1] + [((5 - k) * a0 + k * a1) // 5 for k in range(1, 5)] + [0, 255]
    bits = int.from_bytes(b8[2:8], 'little')
    return [tab[(bits >> (3 * i)) & 7] for i in range(16)]


def _enc_alpha(al):
    """16 alpha values -> 8-byte DXT5 alpha block (8-value interpolation mode)."""
    hi, lo = max(al), min(al)
    if hi == lo:
        return bytes([hi, lo, 0, 0, 0, 0, 0, 0])
    tab = [hi, lo] + [((7 - k) * hi + k * lo) // 7 for k in range(1, 7)]
    bits = 0
    for i, a in enumerate(al):
        best = min(range(8), key=lambda j: abs(tab[j] - a))
        bits |= best << (3 * i)
    return bytes([hi, lo]) + bits.to_bytes(6, 'little')


def _to565(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def _enc_color(px):
    """16 (r,g,b) -> 8-byte colour block in 4-colour mode (c0 > c1)."""
    rs = [p[0] for p in px]; gs = [p[1] for p in px]; bs_ = [p[2] for p in px]
    lo = (min(rs), min(gs), min(bs_)); hi = (max(rs), max(gs), max(bs_))
    c0 = _to565(*hi); c1 = _to565(*lo)
    if c0 == c1:
        return struct.pack('<HHI', c0, c1, 0)
    if c0 < c1:
        c0, c1 = c1, c0
    p0, p1 = _rgb565(c0), _rgb565(c1)
    pal = [p0, p1, tuple((2 * a + b) // 3 for a, b in zip(p0, p1)), tuple((a + 2 * b) // 3 for a, b in zip(p0, p1))]
    bits = 0
    for i, p in enumerate(px):
        best = min(range(4), key=lambda j: (pal[j][0] - p[0]) ** 2 + (pal[j][1] - p[1]) ** 2 + (pal[j][2] - p[2]) ** 2)
        bits |= best << (2 * i)
    return struct.pack('<HHI', c0, c1, bits)


def encode_dxt5(rgba, w, h):
    """RGBA8 (top row first) -> DXT5 blocks. Simple bounding-box endpoint encoder (good enough for atlas fallbacks)."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    out = bytearray()
    for by in range(bh):
        for bx in range(bw):
            px = []; al = []
            for py in range(4):
                y = min(by * 4 + py, h - 1)
                for pxx in range(4):
                    x = min(bx * 4 + pxx, w - 1)
                    o = (y * w + x) * 4
                    px.append((rgba[o], rgba[o + 1], rgba[o + 2])); al.append(rgba[o + 3])
            out += _enc_alpha(al) + _enc_color(px)
    return bytes(out)


def encode_dxt1(rgba, w, h):
    """RGBA8 -> DXT1 blocks (alpha ignored, 4-colour mode only)."""
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    out = bytearray()
    for by in range(bh):
        for bx in range(bw):
            px = []
            for py in range(4):
                y = min(by * 4 + py, h - 1)
                for pxx in range(4):
                    x = min(bx * 4 + pxx, w - 1)
                    o = (y * w + x) * 4
                    px.append((rgba[o], rgba[o + 1], rgba[o + 2]))
            out += _enc_color(px)
    return bytes(out)


def downsample2(rgba, w, h):
    """Box filter to (w//2, h//2) (min 1)."""
    nw, nh = max(1, w // 2), max(1, h // 2)
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        for x in range(nw):
            acc = [0, 0, 0, 0]
            for dy in (0, 1):
                for dx in (0, 1):
                    xx = min(w - 1, x * 2 + dx); yy = min(h - 1, y * 2 + dy)
                    o = (yy * w + xx) * 4
                    for k in range(4):
                        acc[k] += rgba[o + k]
            o = (y * nw + x) * 4
            for k in range(4):
                out[o + k] = acc[k] >> 2
    return bytes(out), nw, nh


def dxt3_to_dxt5(data):
    """DXT3 blocks -> DXT5 blocks (colour block copied, 4-bit alpha re-encoded as 8-bit interpolated alpha)."""
    n = len(data) // 16
    out = bytearray(n * 16)
    for i in range(n):
        blk = data[i * 16:i * 16 + 16]
        al = [((blk[j >> 1] >> ((j & 1) * 4)) & 15) * 17 for j in range(16)]
        out[i * 16:i * 16 + 8] = _enc_alpha(al)
        out[i * 16 + 8:i * 16 + 16] = blk[8:16]
    return bytes(out)


def dxt1_to_dxt5(data, w, h):
    """DXT1 -> DXT5 (opaque alpha). 3-colour-mode blocks (c0 <= c1) are re-encoded because DXT5 has no such mode."""
    n = len(data) // 8
    out = bytearray(n * 16)
    for i in range(n):
        blk = data[i * 8:i * 8 + 8]
        c0, c1 = struct.unpack_from('<HH', blk, 0)
        out[i * 16:i * 16 + 8] = bytes([255, 255, 0, 0, 0, 0, 0, 0])
        if c0 > c1:
            out[i * 16 + 8:i * 16 + 16] = blk
        else:
            dec = decode_dxt('DXT1', blk, 4, 4)
            px = [(dec[k * 4], dec[k * 4 + 1], dec[k * 4 + 2]) for k in range(16)]
            out[i * 16 + 8:i * 16 + 16] = _enc_color(px)
    return bytes(out)




def pack_cells(sizes, width=2048):
    """power-of-two rectangles -> (atlas width, height, [(x, y)]): guillotine packing, the largest first (height, then width), each into the free rectangle lowest / leftmost
    where it fits. Every origin is a sum of edges >= TEX_MIN, so the cells stay block aligned in every mip level. The width shrinks to the smallest power of two that is
    still >= the widest cell and >= the square root of the total area (small test atlases); the height is rounded up to a multiple of 4 x 2^(ATLAS_LEVELS - 1)."""
    if not sizes:
        return 0, 0, []
    area = sum(w * h for w, h in sizes)
    w = TEX_MIN
    while w < width and (w < max(s[0] for s in sizes) or w * w < area):
        w *= 2
    w = min(w, width)
    order = sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0], i))
    INF = 1 << 30
    free = [(0, 0, w, INF)]
    pos = [None] * len(sizes)
    top = 0
    for i in order:
        sw, sh = sizes[i]
        best = None
        for fi, (fx, fy, fw, fh) in enumerate(free):
            if sw <= fw and sh <= fh and (best is None or (fy, fx) < (free[best][1], free[best][0])):
                best = fi
        fx, fy, fw, fh = free.pop(best)
        pos[i] = (fx, fy)
        top = max(top, fy + sh)
        if fw - sw > 0:
            free.append((fx + sw, fy, fw - sw, sh))
        if fh - sh > 0:
            free.append((fx, fy + sh, fw, fh - sh if fh < INF else INF))
    al = 4 << (ATLAS_LEVELS - 1)
    return w, (top + al - 1) // al * al, pos


def _pow2_floor(n):
    p = 1
    while p * 2 <= n:
        p *= 2
    return p


def _dxt1_block_to_dxt5(blk):
    """one DXT1 block -> DXT5: a 4-colour block (c0 > c1, or a 3-colour block that uses only indices 0 / 1) keeps its colour block exactly with an opaque alpha block;
    a 3-colour block using the mid colour / transparency is re-encoded from its pixels (DXT5 decodes the colour block in 4-colour mode only)"""
    c0, c1, bits = struct.unpack_from('<HHI', blk, 0)
    if c0 > c1:
        return b'\xff\xff\x00\x00\x00\x00\x00\x00' + bytes(blk)
    used2 = any(((bits >> (2 * i)) & 3) >= 2 for i in range(16))
    if not used2:
        return b'\xff\xff\x00\x00\x00\x00\x00\x00' + bytes(blk)
    return encode_dxt5(decode_dxt('DXT1', bytes(blk), 4, 4), 4, 4)


def to_dxt5_level(fmt, data, w, h):
    """one DDS level (fmt 'DXT1' / 'DXT3' / 'DXT5' / 'RGBA', w and h multiples of 4) -> DXT5 blocks"""
    if fmt == 'DXT5':
        return bytes(data)
    if fmt == 'DXT1':
        return b''.join(_dxt1_block_to_dxt5(data[i:i + 8]) for i in range(0, (w // 4) * (h // 4) * 8, 8))
    if fmt == 'DXT3':
        return dxt3_to_dxt5(data)
    return encode_dxt5(data, w, h)


def _levels_from_rgba(px, w, h):
    out = []
    for lv in range(ATLAS_LEVELS):
        out.append(encode_dxt5(px, w, h))
        if lv + 1 < ATLAS_LEVELS:
            px, w, h = downsample2(px, w, h)
    return out


def cell_tex(dds, tex_max=512, stats=None):
    """parse_dds result -> dict(w, h, levels): the first mip level whose edges fit tex_max; power-of-two edges >= TEX_MIN keep the client's blocks (and its own mip levels),
    anything else is decoded, scaled to power-of-two edges in [TEX_MIN, tex_max] (box halving / nearest) and encoded with box-filtered mips."""
    w, h, fmt = dds['w'], dds['h'], dds['fmt']
    lv = 0
    while lv + 1 < len(dds['levels']) and (max(1, w >> lv) > tex_max or max(1, h >> lv) > tex_max):
        lv += 1
    lw, lh = max(1, w >> lv), max(1, h >> lv)
    p2 = lw == _pow2_floor(lw) and lh == _pow2_floor(lh)
    if p2 and TEX_MIN <= lw <= tex_max and TEX_MIN <= lh <= tex_max and fmt != 'RGBA':
        have = min(ATLAS_LEVELS, len(dds['levels']) - lv)
        levels = [to_dxt5_level(fmt, dds['levels'][lv + k], lw >> k, lh >> k) for k in range(have)]
        if have < ATLAS_LEVELS:          # the client's file has fewer mip levels: the rest box-filtered from its smallest one
            k = have - 1
            px, mw, mh = decode_dxt(fmt, dds['levels'][lv + k], lw >> k, lh >> k), lw >> k, lh >> k
            while len(levels) < ATLAS_LEVELS:
                px, mw, mh = downsample2(px, mw, mh)
                levels.append(encode_dxt5(px, mw, mh))
        if stats is not None:
            stats.copied += 1
        return dict(w=lw, h=lh, levels=levels)
    data = dds['levels'][lv]
    px = data if fmt == 'RGBA' else decode_dxt(fmt, data, lw, lh)
    tw = max(TEX_MIN, min(tex_max, _pow2_floor(lw)))
    th = max(TEX_MIN, min(tex_max, _pow2_floor(lh)))
    while lw >= 2 * tw and lh >= 2 * th:
        px, lw, lh = downsample2(px, lw, lh)
    if (lw, lh) != (tw, th):
        px = resize_nearest(px, lw, lh, tw, th)
    return dict(w=tw, h=th, levels=_levels_from_rgba(px, tw, th))


def halve_tex(t):
    """a cell texture one mip level down (its level 1 becomes level 0, one more level from box filtering) -> False when it is already TEX_MIN"""
    if t['w'] // 2 < TEX_MIN or t['h'] // 2 < TEX_MIN:
        return False
    w, h = t['w'] // 2, t['h'] // 2
    last_w, last_h = w >> (ATLAS_LEVELS - 2), h >> (ATLAS_LEVELS - 2)
    px = decode_dxt('DXT5', t['levels'][-1], last_w, last_h)
    px, nw, nh = downsample2(px, last_w, last_h)
    t['levels'] = t['levels'][1:] + [encode_dxt5(px, nw, nh)]
    t['w'], t['h'] = w, h
    return True


def resize_nearest(px, w, h, nw, nh):
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        sy = min(h - 1, y * h // nh)
        for x in range(nw):
            sx = min(w - 1, x * w // nw)


# ---- IWI input + the atlas
_IWI_FMT = {0x0B: "DXT1", 0x0C: "DXT3", 0x0D: "DXT5"}


def iwi_dds(b):
    """IWI bytes -> dict(w, h, fmt 'DXT1'|'DXT3'|'DXT5'|'RGBA', levels=[level 0 (largest) first]); the IWI stores the
    smallest mip first. Uncompressed formats are decoded to RGBA (one level)."""
    hd = waw_iwd.iwi_header(b)
    fmt, w0, h0 = hd["format"], hd["width"], hd["height"]
    if fmt not in _IWI_FMT:
        _, w, h, rgba = waw_iwd.decode_iwi(b)
        return dict(w=w, h=h, fmt="RGBA", levels=[bytes(rgba)])
    n, w, h = 1, w0, h0
    while w > 1 or h > 1:
        w, h, n = max(1, w // 2), max(1, h // 2), n + 1
    sizes = [waw_iwd.mip_bytes(fmt, max(1, w0 >> k), max(1, h0 >> k)) for k in range(n)]
    total = sum(sizes)
    data = b[len(b) - total:] if total <= len(b) - 28 else None
    if data is None:                    # fewer mips stored than a full chain: only level 0 (the file's last bytes)
        return dict(w=w0, h=h0, fmt=_IWI_FMT[fmt], levels=[bytes(b[len(b) - sizes[0]:])])
    levels, o = [None] * n, 0
    for k in range(n - 1, -1, -1):      # file order: smallest mip first
        levels[k] = bytes(data[o:o + sizes[k]])
        o += sizes[k]
    return dict(w=w0, h=h0, fmt=_IWI_FMT[fmt], levels=levels)


class Atlas:
    """FX images -> one DXT5 atlas of power-of-two cells (row 0 = top). add(key, iwi bytes, tex_max) -> cell index or None."""

    def __init__(self, width=2048, max_h=1024):
        self.cells = {}
        self.tex = []
        self.width = width
        self.max_h = max_h
        self.missing = 0
        self.halved = 0
        self.copied = 0
        self._enc = None

    def add(self, key, iwi, tex_max):
        if key in self.cells:
            return self.cells[key]
        try:
            t = cell_tex(iwi_dds(iwi), tex_max, self)
        except Exception:          # noqa: BLE001 - one bad image: its effects draw nothing
            self.missing += 1
            self.cells[key] = None
            return None
        self.cells[key] = len(self.tex)
        self.tex.append(t)
        self._enc = None
        return self.cells[key]

    def layout(self):
        while True:
            w, h, pos = pack_cells([(t['w'], t['h']) for t in self.tex], self.width)
            if h <= self.max_h:
                return w, h, pos
            big = max(range(len(self.tex)), key=lambda i: (self.tex[i]['w'] * self.tex[i]['h'], -i))
            if not halve_tex(self.tex[big]):
                return w, h, pos
            self.halved += 1

    def encode(self):
        """-> (w, h, [DXT5 level bytes], [(x, y, w, h) per cell]) or None without cells"""
        if not self.tex:
            return None
        if self._enc is not None:
            return self._enc
        aw, ah, pos = self.layout()
        levels = []
        for lv in range(ATLAS_LEVELS):
            lw, lh = aw >> lv, ah >> lv
            bw = lw // 4
            out = bytearray((lw // 4) * (lh // 4) * 16)
            for t, (x, y) in zip(self.tex, pos):
                tb = (t['w'] >> lv) // 4
                th = (t['h'] >> lv) // 4
                src = t['levels'][lv]
                bx, by = (x >> lv) // 4, (y >> lv) // 4
                for row in range(th):
                    o = ((by + row) * bw + bx) * 16
                    out[o:o + tb * 16] = src[row * tb * 16:(row + 1) * tb * 16]
            levels.append(bytes(out))
        self._enc = (aw, ah, levels, [(x, y, t['w'], t['h']) for t, (x, y) in zip(self.tex, pos)])
        return self._enc
