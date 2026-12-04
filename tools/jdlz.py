#!/usr/bin/env python3
"""JDLZ decompressor (EA/Black Box LZ77 variant), VALIDATED 2026-11-29 against GlobalB.lzc -> GLOBALB.BUN (8,008,064 B, byte-identical).
Header (16 B): 'JDLZ', u8 ver(2), u8 0x10, u16 0, u32 decSize, u32 encSize(incl. header). Body = two flag streams:
  flags1 (LSB first): 0 = literal byte, 1 = back-reference. flags2 (consumed only on references): 1 = SHORT, 0 = LONG.
  Both flag bytes are loaded (|0x100 marker) at the top of a token when their marker is 1; flags1 first, then flags2.
  SHORT (2 B): len = (((b0>>4)<<8)|b1)+3, dist = (b0&15)+1      (dist 1..16, len up to 4098)
  LONG  (2 B): len = (b0&31)+3,           dist = (((b0>>5)<<8)|b1)+17  (dist 17..2064, len 3..34)

comp-jdlz (2026-12-04): pure-Python decode now copies slices / repeated runs instead of appending byte by byte (a run of up to 8
literal flag bits is one slice; an overlapping back-reference is the last `dist` bytes repeated), reading the input through a
memoryview. The output is byte-identical (tools/test_jdlz.py round-trips synthetic streams against a reference decoder)."""
import struct

def decode(buf):
    src = memoryview(buf)
    assert src[:4].tobytes() == b'JDLZ', 'not JDLZ'
    dec = struct.unpack_from('<I', src, 8)[0]
    out = bytearray(); f1 = f2 = 1; p = 16; n = len(src)
    while len(out) < dec and p < n:
        if f1 == 1: f1 = src[p] | 0x100; p += 1
        if f2 == 1: f2 = src[p] | 0x100; p += 1
        if f1 & 1:
            b0, b1 = src[p], src[p + 1]; p += 2
            if f2 & 1: ln = (((b0 >> 4) << 8) | b1) + 3; dist = (b0 & 15) + 1
            else:      ln = (b0 & 31) + 3; dist = (((b0 >> 5) << 8) | b1) + 17
            f2 >>= 1
            if dist >= ln:                                  # no overlap: one slice copy
                s = len(out) - dist
                out.extend(out[s:s + ln])
            else:                                           # overlap: the last `dist` bytes are the repeating period
                chunk = out[-dist:]
                q, r = divmod(ln, dist)
                if q: out.extend(chunk * q)
                if r: out.extend(chunk[:r])
            f1 >>= 1
        else:                                               # a run of literal flag bits = one slice copy
            run = (f1 & -f1).bit_length() - 1                   # trailing zero bits: the next literal tokens
            run = min(run, n - p)
            if run > 1:
                out.extend(src[p:p + run]); p += run; f1 >>= run
            else:
                out.append(src[p]); p += 1; f1 >>= 1
    return bytes(out[:dec])

if __name__ == '__main__':
    import sys
    open(sys.argv[2], 'wb').write(decode(open(sys.argv[1], 'rb').read()))
