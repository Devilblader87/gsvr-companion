#!/usr/bin/env python3
"""NFSU2 texture pack (CARS/*/TEXTURES.BIN, frontend platforms) reader. Verified on real 350Z data 2026-11-29.
Walk: 0xB3300000 > 0xB3310000 header (0x33310001 info incl. pack name/path; 0x33310002 key list 8 B each; 0x33310003 slots 24 B:
 key, absFileOffset, encSize, decSize, 256, 0); 0xB3320000 > 0x33320002 pixel pool. Slot blob = JDLZ | HUFF | raw.
Decoded blob = [pixel data (mip chain)] [name pad] [120 B header at len-120]: header +0x00 key, +0x20 u16 w, +0x22 u16 h, +0x26 u8 fmt
 (0x20 BGRA8, 0x22 DXT1, 0x24 DXT3, 0x26 DXT5; fourcc text also near the end), name = C string just before the header."""
import hashlib, os, struct, sys, zlib
from bchunk import walk
import jdlz, huff
# TextureInfo (124 B; compressed blobs carry it as the 120-B tail starting at the key): key+0x0C image placement, +0x10 palette placement,
# +0x14 image size, +0x18 palette size, +0x1C base size, +0x20/+0x22 w/h, +0x26 compression, +0x2B TilableUV, +0x31 AlphaUsageType (0 none, 1 punch-through,
# 2 modulated), +0x32 AlphaBlendType (0 copy, 1 blend, 2 additive). Verified 2026-11-30 on L4RC (neon/flare/lit-window textures = additive).
FMT = {0x08: 'P8', 0x20: 'BGRA', 0x22: 'DXT1', 0x24: 'DXT3', 0x26: 'DXT5', 0x80: 'P8', 0x81: 'P8'}
# 0x08 = 8-bit palettised (track road-paint RDP_*/ARC_SIDEWALK; palette when present, else the old grey ramp).
# 0x80 / 0x81 = 8-bit palettised WITH the 1024-B BGRA palette (CARS/<CAR>/VINYLS.BIN vinyl art 0x80 / 0x81, masks 0x08; see tools/vinyls.py).
P8 = (0x08, 0x80, 0x81)

BLOB_CACHE_DIR = None     # set by nfsu2_pack.build(): decompressed TPK blobs are shared between tracks of the same install


def _blob_cached(b):
    """JDLZ / HUFF decompression with a content-addressed on-disk cache (bad / short entries are ignored and rebuilt)."""
    if BLOB_CACHE_DIR is None: return None
    key = hashlib.sha1(b).hexdigest(); path = os.path.join(BLOB_CACHE_DIR, key[:2], key + '.bin')
    try:
        with open(path, 'rb') as fh: data = fh.read()
    except OSError:
        return None
    if len(data) < 12 or data[:4] != b'NBLB' or struct.unpack_from('<I', data, 4)[0] != len(data) - 12 \
            or struct.unpack_from('<I', data, 8)[0] != zlib.crc32(data[12:]): return None
    return data[12:]


def _blob_store(b, data):
    try:
        key = hashlib.sha1(b).hexdigest(); path = os.path.join(BLOB_CACHE_DIR, key[:2], key + '.bin')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = '%s.%d.tmp' % (path, os.getpid())
        with open(tmp, 'wb') as fh: fh.write(b'NBLB' + struct.pack('<2I', len(data) + 12, zlib.crc32(data)) + data)
        os.replace(tmp, path)
    except OSError:
        pass


def blob_decode(b):
    m = b[:4]
    if m not in (b'JDLZ', b'HUFF'): return b
    hit = _blob_cached(b)
    if hit is not None: return hit
    data = jdlz.decode(b) if m == b'JDLZ' else huff.decode(b)
    if BLOB_CACHE_DIR is not None: _blob_store(b, data)
    return data

def read_pack_cached(path, version=None, cache=True):
    """read_pack(open(path)) with an on-disk decoded-container cache (T6): LOC4DYNTEX.BIN is JDLZ-decoded
    again for every city tile / track of an install; decode it once per converter version + file hash.
    -> the same list as read_pack. A missing / unreadable cache falls back to a normal decode."""
    b = open(path, 'rb').read()
    if not cache:
        return read_pack(b)
    import nfsu2_cache
    if not nfsu2_cache.enabled():
        return read_pack(b)
    k = nfsu2_cache.key('tpk', {'name': os.path.basename(path)}, [('file', path)], version=version)
    return nfsu2_cache.cached('tpk', k, lambda: read_pack(b))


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
        top = w * hh * 4 if fmt == 0x20 else w * hh if fmt in P8 else max(1, w // 4) * max(1, hh // 4) * (8 if fmt == 0x22 else 16)
        ip, pp, _isz, psz = struct.unpack_from('<4I', r, P + 0x0C)
        pal = r[pp - ip:pp - ip + psz] if fmt in P8 and psz and 0 <= pp - ip <= P - psz else None   # P8: palette follows the mip chain in the blob
        out.append({'key': key, 'name': name, 'w': w, 'h': hh, 'fmt': fmt, 'pix': r[:top], 'dec': len(r), 'pal': pal,
                    'alpha_usage': r[P + 0x31], 'alpha_blend': r[P + 0x32], 'tile': r[P + 0x2B]})
    return out

def to_rgba(t):
    import dxt
    f = t['fmt']
    if f in P8 and t.get('pal') and len(t['pal']) >= 1024:       # P8 + its 256 x BGRA palette (TextureInfo PalettePlacement / PaletteSize, verified 2026-11-30;
        pal = t['pal']; o = bytearray(t['w'] * t['h'] * 4)      # 0x80 / 0x81 = VINYLS.BIN art, 0x08 = vinyl mask / road paint)
        lut = [bytes((pal[i * 4 + 2], pal[i * 4 + 1], pal[i * 4], pal[i * 4 + 3])) for i in range(256)]
        o[:] = b''.join(lut[v] for v in t['pix'][:t['w'] * t['h']])
        return o
    if f in P8:         # P8 without a palette (old callers): grey ramp of the indices (shape/contrast right, colour not)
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
        while buf[pb] == 0x11 and pb % 0x80: pb += 1    # 0x11 alignment filler up to the 128-B boundary only (InGameCommon's first texture starts with 0x11 bytes: skipping all of them shifted the pool by 3 B -> garbage DXT, cyan/white barrier neon)
        for i in range(len(raw) // 124):
            s0 = i * 124; k = s0 + 36
            name = raw[s0 + 12:s0 + 36].split(b'\0')[0]
            key, = struct.unpack_from('<I', raw, k); pos, = struct.unpack_from('<I', raw, k + 0x0C); off, = struct.unpack_from('<I', raw, k + 0x14); size, = struct.unpack_from('<I', raw, k + 0x1C)
            w, h = struct.unpack_from('<HH', raw, k + 0x20); fmt = raw[k + 0x26]
            if fmt not in FMT or not name: continue
            top = w * h * 4 if fmt == 0x20 else w * h if fmt == 0x08 else max(1, w // 4) * max(1, h // 4) * (8 if fmt == 0x22 else 16)
            ppos, = struct.unpack_from('<I', raw, k + 0x10); psz, = struct.unpack_from('<I', raw, k + 0x18)
            pal = bytes(buf[pb + ppos:pb + ppos + psz]) if fmt == 0x08 and psz else None     # P8 palettes sit at the start of the pool (TextureInfo +0x34 / +0x3C)
            res.append({'key': key, 'name': name.decode('latin1'), 'w': w, 'h': h, 'fmt': fmt, 'pix': buf[pb + pos:pb + pos + top], 'dec': off, 'pos': pos, 'pal': pal,
                        'alpha_usage': raw[k + 0x31], 'alpha_blend': raw[k + 0x32], 'tile': raw[k + 0x2B]})   # k+0x0C = byte offset in the pool (chains are 128-B aligned; NOT simply back to back)
    return res
