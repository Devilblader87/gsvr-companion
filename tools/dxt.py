#!/usr/bin/env python3
"""Pure-python DXT1/DXT3/DXT5 + BGRA decode to PNG (no deps)."""
import struct, zlib

def _c565(c):
    r = (c >> 11) & 31; g = (c >> 5) & 63; b = c & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))

def _colors(c0, c1, dxt1):
    a, b = _c565(c0), _c565(c1)
    if c0 > c1 or not dxt1:
        return [a + (255,), b + (255,),
                tuple((2 * x + y) // 3 for x, y in zip(a, b)) + (255,),
                tuple((x + 2 * y) // 3 for x, y in zip(a, b)) + (255,)]
    return [a + (255,), b + (255,), tuple((x + y) // 2 for x, y in zip(a, b)) + (255,), (0, 0, 0, 0)]

def decode_dxt(data, w, h, fmt):
    """fmt: 1,3,5. returns bytearray RGBA."""
    out = bytearray(w * h * 4); bs = 8 if fmt == 1 else 16; p = 0
    for by in range((h + 3) // 4):
        for bx in range((w + 3) // 4):
            blk = data[p:p + bs]; p += bs
            if len(blk) < bs: return out
            cb = blk[-8:]
            c0, c1, idx = struct.unpack('<HHI', cb)
            cols = _colors(c0, c1, fmt == 1)
            alpha = None
            if fmt == 3:
                v = int.from_bytes(blk[:8], 'little'); alpha = [((v >> (4 * i)) & 15) * 17 for i in range(16)]
            elif fmt == 5:
                a0, a1 = blk[0], blk[1]; v = int.from_bytes(blk[2:8], 'little')
                tab = [a0, a1] + ([(( 6 - i) * a0 + (1 + i) * a1) // 7 for i in range(6)] if a0 > a1 else
                                  [((4 - i) * a0 + (1 + i) * a1) // 5 for i in range(4)] + [0, 255])
                alpha = [tab[(v >> (3 * i)) & 7] for i in range(16)]
            for i in range(16):
                x = bx * 4 + (i & 3); y = by * 4 + (i >> 2)
                if x >= w or y >= h: continue
                c = cols[(idx >> (2 * i)) & 3]
                o = (y * w + x) * 4
                out[o:o + 4] = bytes((c[0], c[1], c[2], alpha[i] if alpha else c[3]))
    return out

# ── DXT5 (BC3) encoder, pure Python (nfsu2pack-10: the track atlas is stored compressed, 4x the texels of RGBA32 in the same bytes) ──
_ACODE = (1, 7, 6, 5, 4, 3, 2, 0)      # alpha level 0 (= a1, the minimum) .. 7 (= a0, the maximum) -> BC3 3-bit code
_CCODE = (1, 3, 2, 0)                  # colour level 0 (= c1, the minimum corner) .. 3 (= c0, the maximum corner) -> 2-bit code


def _enc_block(b):
    """b = 64 B RGBA of one 4x4 block (row-major) -> 16 B BC3 block. Colour: bounding-box endpoints (inset 1/16) + projection onto their axis; alpha: min / max
    endpoints, 8 levels."""
    A = b[3::4]; amin = min(A); amax = max(A)
    if amin == amax:
        ab = bytes((amax, amax, 0, 0, 0, 0, 0, 0))
    else:
        rng = amax - amin; half = rng >> 1; v = 0; sh = 0
        for a in A:
            v |= _ACODE[((a - amin) * 7 + half) // rng] << sh; sh += 3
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
    for i in range(16):
        q = (((R[i] - r0) * dr + (G[i] - g0) * dg + (B[i] - b0) * db) * 3 + half) // tm
        v |= _CCODE[0 if q < 0 else (3 if q > 3 else q)] << sh; sh += 2
    return ab + c0.to_bytes(2, 'little') + c1.to_bytes(2, 'little') + v.to_bytes(4, 'little')


def encode_dxt5(rgba, w, h):
    """RGBA bytes (row 0 first, w and h multiples of 4) -> BC3 bytes (block rows in the same order)."""
    if w % 4 or h % 4: raise ValueError("encode_dxt5 needs w, h multiples of 4")
    out = bytearray(); cache = {}; stride = w * 4; enc = _enc_block
    for by in range(h // 4):
        o = by * 4 * stride
        r0 = rgba[o:o + stride]; r1 = rgba[o + stride:o + 2 * stride]; r2 = rgba[o + 2 * stride:o + 3 * stride]; r3 = rgba[o + 3 * stride:o + 4 * stride]
        for x in range(0, stride, 16):
            blk = bytes(r0[x:x + 16] + r1[x:x + 16] + r2[x:x + 16] + r3[x:x + 16])
            e = cache.get(blk)
            if e is None:
                e = enc(blk)
                if len(cache) < 100000: cache[blk] = e
            out += e
    return bytes(out)


def decode_bgra(data, w, h):
    out = bytearray(w * h * 4)
    for i in range(w * h):
        b, g, r, a = data[i * 4:i * 4 + 4]; out[i * 4:i * 4 + 4] = bytes((r, g, b, a))
    return out

def write_png(path, rgba, w, h):
    raw = b''.join(b'\x00' + bytes(rgba[y * w * 4:(y + 1) * w * 4]) for y in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) +
                           ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
