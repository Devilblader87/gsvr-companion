#!/usr/bin/env python3
"""NFSU2 texture pack (CARS/*/TEXTURES.BIN, frontend platforms) reader. Verified on real 350Z data 2026-11-29.
Walk: 0xB3300000 > 0xB3310000 header (0x33310001 info incl. pack name/path; 0x33310002 key list 8 B each; 0x33310003 slots 24 B:
 key, absFileOffset, encSize, decSize, 256, 0); 0xB3320000 > 0x33320002 pixel pool. Slot blob = JDLZ | HUFF | raw.
Decoded blob = [pixel data (mip chain)] [name pad] [120 B header at len-120]: header +0x00 key, +0x20 u16 w, +0x22 u16 h, +0x26 u8 fmt
 (0x20 BGRA8, 0x22 DXT1, 0x24 DXT3, 0x26 DXT5; fourcc text also near the end), name = C string just before the header."""
import struct, sys
from bchunk import walk
import jdlz, huff
FMT = {0x08: 'P8', 0x20: 'BGRA', 0x22: 'DXT1', 0x24: 'DXT3', 0x26: 'DXT5'}   # 0x08 = 8-bit palettised (track road-paint RDP_*/ARC_SIDEWALK; palette NOT located -> grey ramp)

def blob_decode(b):
    m = b[:4]
    if m == b'JDLZ': return jdlz.decode(b)
    if m == b'HUFF': return huff.decode(b)
    return b

def read_pack(buf):
    """-> list of dict(key,name,w,h,fmt,pixels(top mip bytes))"""
    slots = None
    for d, off, cid, size, k in walk(buf):
        if cid == 0x33310003: slots = (off + 8, size)
    out = []
    if not slots: return out
    p, size = slots
    n = size // 24
    for i in range(n):
        key, o, e, dsz, h, _ = struct.unpack_from('<6I', buf, p + i * 24)
        if e == 0 or o + e > len(buf): continue
        try: r = blob_decode(buf[o:o + e])
        except Exception as ex: out.append({'key': key, 'error': str(ex)}); continue
        P = len(r) - 120
        if P < 0: continue
        w, hh = struct.unpack_from('<HH', r, P + 0x20); fmt = r[P + 0x26]
        name = r[max(0, P - 40):P].rstrip(b'\0'); name = name[name.rfind(b'\0') + 1:].decode('latin1')
        bpp = {0x20: 4}.get(fmt)
        top = w * hh * 4 if fmt == 0x20 else max(1, w // 4) * max(1, hh // 4) * (8 if fmt == 0x22 else 16)
        out.append({'key': key, 'name': name, 'w': w, 'h': hh, 'fmt': fmt, 'pix': r[:top], 'dec': len(r)})
    return out

def to_rgba(t):
    import dxt
    f = t['fmt']
    if f == 0x08:       # P8: palette not found in any chunk of the stream (RC) -> grey ramp of the indices (shape/contrast right, colour not)
        o = bytearray(t['w'] * t['h'] * 4); px = t['pix'][:t['w'] * t['h']]
        flat = min(t['w'], t['h']) >= 256        # asphalt patches: index order is not brightness order -> flat asphalt grey; narrow strips/markings keep the ramp
        for i, v in enumerate(px): g = 96 if flat else v; o[i * 4:i * 4 + 4] = bytes((g, g, g + 4 if flat else g, 255))
        return o
    if f == 0x20: return dxt.decode_bgra(t['pix'], t['w'], t['h'])
    return dxt.decode_dxt(t['pix'], t['w'], t['h'], {0x22: 1, 0x24: 3, 0x26: 5}[f])

def read_raw_packs(buf):
    """Platform/room TPKs (FRONTEND/PLATFORMS/*.BIN) are UNCOMPRESSED: 0xB3310000 has 0x33310004 = array of 124-B entries
    (12 zero B, name[24], key@+36, mip-chain byte size @key+0x14 (k+0x0C = byte offset of the texture in the pool, chains 128-B aligned), top-mip size @key+0x1C, u16 w/h @key+0x20/0x22, fmt u8 @key+0x26)
    and the pixel pool is leaf 0x33320002 of the following 0xB3320000. Returns list of textures like read_pack."""
    res = []; ch = walk(buf)
    ent = [x for x in ch if x[2] == 0x33310004]; pools = [x for x in ch if x[2] == 0x33320002]
    for e, pool in zip(ent, pools):
        raw = buf[e[1] + 8:e[1] + 8 + e[3]]; pb = pool[1] + 8
        while buf[pb] == 0x11: pb += 1          # pool leaf starts with 0x11 alignment filler
        for i in range(len(raw) // 124):
            s0 = i * 124; k = s0 + 36
            name = raw[s0 + 12:s0 + 36].split(b'\0')[0]
            key, = struct.unpack_from('<I', raw, k); pos, = struct.unpack_from('<I', raw, k + 0x0C); off, = struct.unpack_from('<I', raw, k + 0x14); size, = struct.unpack_from('<I', raw, k + 0x1C)
            w, h = struct.unpack_from('<HH', raw, k + 0x20); fmt = raw[k + 0x26]
            if fmt not in FMT or not name: continue
            top = w * h * 4 if fmt == 0x20 else w * h if fmt == 0x08 else max(1, w // 4) * max(1, h // 4) * (8 if fmt == 0x22 else 16)
            res.append({'key': key, 'name': name.decode('latin1'), 'w': w, 'h': h, 'fmt': fmt, 'pix': buf[pb + pos:pb + pos + top], 'dec': off, 'pos': pos})   # k+0x0C = byte offset in the pool (chains are 128-B aligned; NOT simply back to back)
    return res
