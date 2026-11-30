#!/usr/bin/env python3
"""EA 'HUFF' decoder (NFSU2 TEXTURES.BIN blobs). Derived from the shipped SPEED2.EXE decoder (FUN_00573840, REA/Ghidra 2026-11-29) and verified on real blobs.
Wrapper: 'HUFF' u16 ver(0x1001) u16 0 u32 decSize u32 encSize-16; then the stream (MSB-first bitstream):
  u16 flags (0x30FB none / 0x32FB byte-delta / 0x34FB double byte-delta; |0x8000 = 32-bit size, |0x0100 = extra size field)
  size (3 bytes BE, or 4 if 0x8000), [skip same width if 0x100], u8 ESC symbol,
  canonical Huffman table: for len=1..: count via NUM(); stop when code space is full
  symbols (sum counts): each NUM() d -> pick the (d+1)-th still-unused byte value after the previous pick
  data: Huffman symbols; ESC then NUM()=n: n>0 -> repeat previous byte n times; n==0 -> bit: 1=end, 0=raw 8-bit literal.
  NUM(): k zeros, a 1, then k+2 bits b -> b + (1<<(k+2)) - 4."""
import struct

class Bits:
    def __init__(s, b, p=0): s.b = b; s.p = p * 8
    def read(s, n):
        v = 0
        for _ in range(n):
            byte = s.b[s.p >> 3] if (s.p >> 3) < len(s.b) else 0
            v = (v << 1) | ((byte >> (7 - (s.p & 7))) & 1); s.p += 1
        return v
    def num(s):
        k = 0
        while s.read(1) == 0:
            k += 1
            if k > 30: raise ValueError('bad NUM')
        n = k + 2
        return s.read(n) + (1 << n) - 4

def decode_stream(buf, p=0):
    br = Bits(buf, p)
    flags = br.read(16)
    wide = bool(flags & 0x8000)
    size = br.read(32 if wide else 24)
    if flags & 0x100: br.read(32 if wide else 24)
    esc = br.read(8)
    counts = [0]; first = [0]; cum = [0]; code = 0; tot = 0; L = 0
    while True:
        L += 1
        c = br.num(); counts.append(c)
        first.append(code * 2 - 0)   # first code at this length (canonical)
        code = code * 2 + c; cum.append(tot); tot += c
        if c and ((code << (16 - L)) & 0xFFFF) == 0: break
        if L > 24: raise ValueError('bad table')
    maxlen = L
    # canonical first codes: first[L] = (first_end[L-1]) * 2 ; recompute cleanly
    fc = [0] * (maxlen + 1); c0 = 0
    for l in range(1, maxlen + 1):
        fc[l] = c0 * 2; c0 = fc[l] + counts[l]
    used = [False] * 256; syms = []; last = 255
    for _ in range(tot):
        d = br.num() + 1
        while d:
            last = (last + 1) & 255
            if not used[last]: d -= 1
        used[last] = True; syms.append(last)
    out = bytearray()
    while len(out) < size + 4:
        code = 0; l = 0
        while True:
            code = (code << 1) | br.read(1); l += 1
            if l > maxlen: raise ValueError('bad code at out %d' % len(out))
            if counts[l] and 0 <= code - fc[l] < counts[l]:
                sym = syms[cum[l] + code - fc[l]]; break
        if sym != esc: out.append(sym); continue
        n = br.num()
        if n:
            out.extend(bytes((out[-1],)) * n)
        elif br.read(1): break
        else: out.append(br.read(8))
    out = out[:size]
    f = flags & 0x7FFF
    if f == 0x32FB:
        a = 0
        for i in range(len(out)): a = (a + out[i]) & 255; out[i] = a
    elif f == 0x34FB:
        a = b = 0
        for i in range(len(out)): a = (a + out[i]) & 255; b = (b + a) & 255; out[i] = b
    return bytes(out)

def decode(buf):
    assert buf[:4] == b'HUFF', 'not HUFF'
    out = decode_stream(buf, 16)
    dec = struct.unpack_from('<I', buf, 8)[0]
    assert len(out) == dec, (len(out), dec)
    return out
