#!/usr/bin/env python3
"""Read-only chunk walker for Black Box NFS .BIN/.BUN files (NFSU2).
Format (community docs, OpenUG2 FORMATS.md / PryHUB): u32 id, u32 size, payload.
id==0 -> padding; id & 0x80000000 -> container (recurse); else leaf."""
import struct, sys

def walk(buf, start=0, end=None, depth=0, out=None):
    end = len(buf) if end is None else end
    out = [] if out is None else out
    p = start
    while p + 8 <= end:
        cid, size = struct.unpack_from('<II', buf, p)
        body = p + 8
        if cid == 0 and size == 0:      # padding word pair
            p += 8; continue
        if body + size > end:           # bounds check (docs: production helpers lack it)
            out.append((depth, p, cid, size, 'TRUNCATED')); break
        container = bool(cid & 0x80000000)
        out.append((depth, p, cid, size, 'C' if container else 'L'))
        if container:
            walk(buf, body, body + size, depth + 1, out)
        p = body + size
    return out

if __name__ == '__main__':
    path = sys.argv[1]; maxd = int(sys.argv[2]) if len(sys.argv) > 2 else 99
    buf = open(path, 'rb').read()
    for d, off, cid, size, k in walk(buf):
        if d <= maxd:
            print('%s0x%08x +0x%x id=0x%08x size=%d %s' % ('  ' * d, off, off, cid, size, k))
