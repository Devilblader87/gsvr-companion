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
