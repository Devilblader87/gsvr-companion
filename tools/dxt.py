#!/usr/bin/env python3
"""Pure-python DXT1/DXT3/DXT5 + BGRA decode to PNG (no deps)."""
import struct, zlib

# 5/6 -> 8 bit channel expansion and the DXT3 4-bit alpha nibble, as lookup tables (decode used to shift/mask per pixel).
_R5 = tuple(((v << 3) | (v >> 2)) for v in range(32))
_G6 = tuple(((v << 2) | (v >> 4)) for v in range(64))
_B5 = tuple(((v << 3) | (v >> 2)) for v in range(32))
_N17 = tuple(v * 17 for v in range(16))
_FF16 = b'\xff' * 16
_PACK16 = struct.Struct('<16I').pack


def _c565(c):
    return (_R5[(c >> 11) & 31], _G6[(c >> 5) & 63], _B5[c & 31])


# colour level -> packed RGBA (A = 255 for the three opaque levels of DXT1 / all BC1 levels; the transparent DXT1 level stays 0).
# Keyed by (endpoint0, endpoint1, is_dxt1): many blocks of one texture share their endpoints (flat asphalt / facades).
_PAL = {}


def _pal(c0, c1, dxt1):
    k = (c0, c1, dxt1)
    v = _PAL.get(k)
    if v is None:
        a = _c565(c0); b = _c565(c1)
        if c0 > c1 or not dxt1:
            c2 = ((2 * a[0] + b[0]) // 3, (2 * a[1] + b[1]) // 3, (2 * a[2] + b[2]) // 3)
            c3 = ((a[0] + 2 * b[0]) // 3, (a[1] + 2 * b[1]) // 3, (a[2] + 2 * b[2]) // 3)
            v = tuple(x[0] | x[1] << 8 | x[2] << 16 | 0xFF000000 for x in (a, b, c2, c3))
        else:
            c2 = ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2, (a[2] + b[2]) // 2)
            v = (a[0] | a[1] << 8 | a[2] << 16 | 0xFF000000, b[0] | b[1] << 8 | b[2] << 16 | 0xFF000000,
                 c2[0] | c2[1] << 8 | c2[2] << 16 | 0xFF000000, 0)
        if len(_PAL) < 200000:            # bounded: a full convert decodes thousands of textures, the cache must not grow forever
            _PAL[k] = v
    return v


def _colors(c0, c1, dxt1):
    """4 RGBA tuples of a DXT1/3/5 colour block (kept for callers / tests; decode_dxt uses the packed table above)."""
    a, b = _c565(c0), _c565(c1)
    if c0 > c1 or not dxt1:
        return [a + (255,), b + (255,),
                tuple((2 * x + y) // 3 for x, y in zip(a, b)) + (255,),
                tuple((x + 2 * y) // 3 for x, y in zip(a, b)) + (255,)]
    return [a + (255,), b + (255,), tuple((x + y) // 2 for x, y in zip(a, b)) + (255,), (0, 0, 0, 0)]


# DXT5 alpha endpoint pair -> 8 levels. 65536 pairs max (2 x u8); shared between all blocks of every texture.
_ATAB = {}


def _atab(a0, a1):
    k = (a0 << 8) | a1
    t = _ATAB.get(k)
    if t is None:
        if a0 > a1:
            t = (a0, a1) + tuple(((6 - i) * a0 + (1 + i) * a1) // 7 for i in range(6))
        else:
            t = (a0, a1) + tuple(((4 - i) * a0 + (1 + i) * a1) // 5 for i in range(4)) + (0, 255)
        _ATAB[k] = t
    return t


def decode_dxt(data, w, h, fmt):
    """fmt: 1,3,5. returns bytearray RGBA. Identical block bytes (flat asphalt, sky, facades) are decoded once per call; every
    block is assembled as one 16 x u32 pack into a preallocated output (no per-pixel bytearray.append)."""
    out = bytearray(w * h * 4); bs = 8 if fmt == 1 else 16; p = 0; cache = {}
    packed = _PACK16
    for by in range((h + 3) // 4):
        y0 = by * 4
        for bx in range((w + 3) // 4):
            blk = data[p:p + bs]; p += bs
            if len(blk) < bs: return out
            px = cache.get(blk)
            if px is None:
                cb = blk[-8:]
                c0, c1, idx = struct.unpack('<HHI', cb)
                cols = _pal(c0, c1, fmt == 1)
                if fmt == 1:
                    px = packed(cols[idx & 3], cols[(idx >> 2) & 3], cols[(idx >> 4) & 3], cols[(idx >> 6) & 3],
                                cols[(idx >> 8) & 3], cols[(idx >> 10) & 3], cols[(idx >> 12) & 3], cols[(idx >> 14) & 3],
                                cols[(idx >> 16) & 3], cols[(idx >> 18) & 3], cols[(idx >> 20) & 3], cols[(idx >> 22) & 3],
                                cols[(idx >> 24) & 3], cols[(idx >> 26) & 3], cols[(idx >> 28) & 3], cols[(idx >> 30) & 3])
                else:
                    if fmt == 3:
                        v = int.from_bytes(blk[:8], 'little'); al = [_N17[(v >> (4 * i)) & 15] for i in range(16)]
                    else:
                        v = int.from_bytes(blk[2:8], 'little'); al = _atab(blk[0], blk[1])
                        al = [al[(v >> (3 * i)) & 7] for i in range(16)]
                    # the palette stores opaque alpha; clear it before OR-ing the per-texel alpha of DXT3 / DXT5
                    px = packed((cols[idx & 3] & 0xFFFFFF) | al[0] << 24, (cols[(idx >> 2) & 3] & 0xFFFFFF) | al[1] << 24,
                                (cols[(idx >> 4) & 3] & 0xFFFFFF) | al[2] << 24, (cols[(idx >> 6) & 3] & 0xFFFFFF) | al[3] << 24,
                                (cols[(idx >> 8) & 3] & 0xFFFFFF) | al[4] << 24, (cols[(idx >> 10) & 3] & 0xFFFFFF) | al[5] << 24,
                                (cols[(idx >> 12) & 3] & 0xFFFFFF) | al[6] << 24, (cols[(idx >> 14) & 3] & 0xFFFFFF) | al[7] << 24,
                                (cols[(idx >> 16) & 3] & 0xFFFFFF) | al[8] << 24, (cols[(idx >> 18) & 3] & 0xFFFFFF) | al[9] << 24,
                                (cols[(idx >> 20) & 3] & 0xFFFFFF) | al[10] << 24, (cols[(idx >> 22) & 3] & 0xFFFFFF) | al[11] << 24,
                                (cols[(idx >> 24) & 3] & 0xFFFFFF) | al[12] << 24, (cols[(idx >> 26) & 3] & 0xFFFFFF) | al[13] << 24,
                                (cols[(idx >> 28) & 3] & 0xFFFFFF) | al[14] << 24, (cols[(idx >> 30) & 3] & 0xFFFFFF) | al[15] << 24)
                px = bytes(px)
                if len(cache) < 250000: cache[blk] = px
            x0 = bx * 4
            if x0 + 4 <= w and y0 + 4 <= h:                 # inner block: four contiguous 4-pixel rows
                for r in range(4):
                    o = ((y0 + r) * w + x0) * 4
                    out[o:o + 16] = px[r * 16:(r + 1) * 16]
            else:                                            # clipped edge block
                for i in range(16):
                    x = x0 + (i & 3); y = y0 + (i >> 2)
                    if x < w and y < h:
                        o = (y * w + x) * 4; out[o:o + 4] = px[i * 4:i * 4 + 4]
    return out

# ── DXT5 (BC3) encoder, pure Python (nfsu2pack-10: the track atlas is stored compressed, 4x the texels of RGBA32 in the same bytes) ──
_ACODE = (1, 7, 6, 5, 4, 3, 2, 0)      # alpha level 0 (= a1, the minimum) .. 7 (= a0, the maximum) -> BC3 3-bit code
_CCODE = (1, 3, 2, 0)                  # colour level 0 (= c1, the minimum corner) .. 3 (= c0, the maximum corner) -> 2-bit code
_AQ = [None] * 256
for _rng in range(1, 256):             # alpha range -> 3-bit code; removes a multiply + floor division per texel
    _half = _rng >> 1
    _AQ[_rng] = bytes((_ACODE[min(7, (da * 7 + _half) // _rng)] if da <= _rng else 0) for da in range(256))
_ACODE_FLAT = bytes((255, 255, 0, 0, 0, 0, 0, 0))


def _enc_block(b):
    """b = 64 B RGBA of one 4x4 block (row-major) -> 16 B BC3 block. Colour: bounding-box endpoints (inset 1/16) + projection onto their axis; alpha: min / max
    endpoints, 8 levels."""
    if b[3::4] == _FF16:                     # opaque block (most road / terrain / structure textures): no alpha scan / division
        ab = _ACODE_FLAT
    else:
        A = b[3::4]; amin = min(A); amax = max(A)
        if amin == amax:
            ab = bytes((amax, amax, 0, 0, 0, 0, 0, 0))
        else:
            tbl = _AQ[amax - amin]; v = 0; sh = 0
            for a in A:
                v |= tbl[a - amin] << sh; sh += 3
            ab = bytes((amax, amin)) + v.to_bytes(6, 'little')
    R = b[0::4]; G = b[1::4]; B = b[2::4]
    r0 = min(R); r1 = max(R); g0 = min(G); g1 = max(G); b0 = min(B); b1 = max(B)
    dr = r1 - r0; dg = g1 - g0; db = b1 - b0
    if dr | dg | db == 0:
        c = ((r0 >> 3) << 11) | ((g0 >> 2) << 5) | (b0 >> 3)
        return ab + c.to_bytes(2, 'little') * 2 + b'\0\0\0\0'
    ir = dr >> 4; ig = dg >> 4; ib = db >> 4
    r0 += ir; r1 -= ir; g0 += ig; g1 -= ig; b0 += ib; b1 -= ib
    dr = r1 - r0; dg = g1 - g0; db = b1 - b0
    c0 = ((r1 >> 3) << 11) | ((g1 >> 2) << 5) | (b1 >> 3); c1 = ((r0 >> 3) << 11) | ((g0 >> 2) << 5) | (b0 >> 3)
    tm = dr * dr + dg * dg + db * db
    if tm == 0 or c0 <= c1:                      # degenerate after the inset / quantisation: one flat colour
        c = (((r0 + r1) >> 4) << 11) | (((g0 + g1) >> 3) << 5) | ((b0 + b1) >> 4)
        return ab + c.to_bytes(2, 'little') * 2 + b'\0\0\0\0'
    half = tm >> 1; v = 0; sh = 0
    cc = _CCODE
    for r, g, bl in zip(R, G, B):
        q = (((r - r0) * dr + (g - g0) * dg + (bl - b0) * db) * 3 + half) // tm
        v |= cc[0 if q < 0 else (3 if q > 3 else q)] << sh; sh += 2
    return ab + c0.to_bytes(2, 'little') + c1.to_bytes(2, 'little') + v.to_bytes(4, 'little')


def encode_dxt5(rgba, w, h, cache=None, blocks=None, mask=None):
    """RGBA bytes (row 0 first, w and h multiples of 4) -> BC3 bytes (block rows in the same order). cache: optional block cache shared between
    the mip levels (a downscaled level repeats blocks of the level above); the encoded bytes do not depend on it. blocks / mask: optional
    pre-encoded 16 B blocks (block-major) and a 1 B per-block flag; set flags pass a source DXT5 block through unchanged instead of encoding."""
    if w % 4 or h % 4: raise ValueError("encode_dxt5 needs w, h multiples of 4")
    if cache is None: cache = {}
    n = (w // 4) * (h // 4)
    out = bytearray(n * 16); o = 0; bi = 0; stride = w * 4; enc = _enc_block
    for by in range(h // 4):
        p = by * 4 * stride
        r0 = rgba[p:p + stride]; r1 = rgba[p + stride:p + 2 * stride]; r2 = rgba[p + 2 * stride:p + 3 * stride]; r3 = rgba[p + 3 * stride:p + 4 * stride]
        for x in range(0, stride, 16):
            if mask is not None and mask[bi]:
                e = blocks[bi * 16:(bi + 1) * 16]
            else:
                blk = bytes(r0[x:x + 16] + r1[x:x + 16] + r2[x:x + 16] + r3[x:x + 16])
                e = cache.get(blk)
                if e is None:
                    e = enc(blk)
                    if len(cache) < 400000: cache[blk] = e
            out[o:o + 16] = e; o += 16; bi += 1
    return bytes(out)


def decode_bgra(data, w, h):
    out = bytearray(w * h * 4)
    out[0::4] = data[2::4]; out[1::4] = data[1::4]; out[2::4] = data[0::4]; out[3::4] = data[3::4]
    return out


def write_png(path, rgba, w, h):
    raw = b''.join(b'\x00' + bytes(rgba[y * w * 4:(y + 1) * w * 4]) for y in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) +
                           ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
