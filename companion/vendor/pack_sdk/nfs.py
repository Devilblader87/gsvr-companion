"""Companion-owned NFS v2 post-pass and deduplicated bundle codec.

The vendored converters remain byte-identical. See docs/NFS_PACK_V2.md for
wire layouts. No game assets or external texture references are embedded here.
"""
import hashlib
import json
import struct
import zlib

from . import unitytex

REVISION = "nfs2-1"
MAX_PACK = 100 * 1024 * 1024
TEXTURES = {b"ATLS", b"ATLB", b"CATL", b"MAPT", b"HUDA"}


def sections(data):
    if len(data) < 32 or data[:4] != b"GSN1":
        raise ValueError("not a GSN1 pack")
    ver, kind, n, off = struct.unpack_from("<4i", data, 4)
    if ver not in (1, 2) or kind not in (1, 2, 3, 4) or not 1 <= n <= 64 or off != 32 or 32 + 16 * n > len(data):
        raise ValueError("bad GSN1 header")
    result, end, seen = [], 32 + 16 * n, set()
    for i in range(n):
        tag, pos, size, count = struct.unpack_from("<4s3i", data, 32 + 16 * i)
        if tag in seen or pos % 4 or pos < end or size < 0 or count < 0 or pos + size > len(data):
            raise ValueError("bad GSN1 section")
        seen.add(tag)
        result.append((tag, data[pos:pos + size], count))
        end = pos + size
    required = {b"NAME", b"MESH", b"VPOS", b"VUV0", b"VREC", b"VCOL", b"IDX "}
    required |= {1: {b"PHYS"}, 3: {b"PATH", b"TRAK"}, 4: {b"TUNE", b"TMNT"}}.get(kind, set())
    if not required <= seen:
        raise ValueError("missing GSN1 sections")
    return result


def write_sections(header, secs):
    body, directory = bytearray(), bytearray()
    start = 32 + 16 * len(secs)
    for tag, payload, count in secs:
        directory += struct.pack("<4s3i", tag, start + len(body), len(payload), count)
        body += payload
        body += b"\0" * (-len(body) % 4)
    return bytes(header + directory + body)


def texture(rgba, w, h, mips):
    if not 1 <= w <= 4096 or not 1 <= h <= 4096 or not 1 <= mips <= 13:
        raise ValueError("bad texture dimensions")
    if len(rgba) != unitytex.tex_bytes(w, h, mips):
        raise ValueError("bad RGBA mip chain")
    fmt = unitytex.FMT_DXT5 if any(a != 255 for a in rgba[3::4]) else unitytex.FMT_DXT1
    return fmt, unitytex.encode_chain(rgba, w, h, mips, fmt)


def convert(data):
    """v1 bytes -> v2 bytes; non-image packs pass through unchanged."""
    magic = data[:4]
    if magic == b"GSN1":
        secs = sections(data)
        if struct.unpack_from("<i", data, 4)[0] != 1:
            raise ValueError("expected a v1 source")
        out = []
        for tag, payload, count in secs:
            if tag in TEXTURES:
                if tag in (b"MAPT", b"HUDA"):
                    w, h = struct.unpack_from("<2i", payload)
                    mips, offset = 1, 8
                    tail = payload[8 + w * h * 4:]
                    raw = payload[8:8 + w * h * 4]
                else:
                    w, h, mips = struct.unpack_from("<3i", payload)
                    offset, tail, raw = 12, b"", payload[12:]
                if tag == b"ATLB":
                    fmt, encoded = unitytex.FMT_DXT5, raw
                else:
                    fmt, encoded = texture(raw, w, h, mips)
                payload = struct.pack("<4i", w, h, mips, fmt) + encoded + tail
            out.append((tag, payload, count))
        head = bytearray(data[:32])
        struct.pack_into("<i", head, 4, 2)
        struct.pack_into("<i", head, 20, 1)  # texture-format words present
        result = write_sections(head, out)
    elif magic == b"GSNA":
        ver, kind, w, h, mips, size, crc = struct.unpack_from("<7I", data, 4)
        if ver != 1 or kind != 1 or size != len(data) or zlib.crc32(data[32:]) != crc:
            raise ValueError("bad GSNA source")
        fmt, encoded = texture(data[32:], w, h, mips)
        result = magic + struct.pack("<8I", 2, kind, w, h, mips, 36 + len(encoded), zlib.crc32(encoded), fmt) + encoded
    elif magic == b"GSNU":
        if len(data) < 44 or struct.unpack_from("<I", data, 4)[0] != 1:
            raise ValueError("bad GSNU source")
        w, h = struct.unpack_from("<2I", data, 8)
        if zlib.crc32(data[44:]) != struct.unpack_from("<I", data, 40)[0]:
            raise ValueError("bad GSNU CRC")
        fmt, encoded = texture(data[44:44 + w * h * 4], w, h, 1)
        body = encoded + data[44 + w * h * 4:]
        head = bytearray(data[:44])
        struct.pack_into("<I", head, 4, 2)
        struct.pack_into("<I", head, 40, zlib.crc32(body))
        result = bytes(head) + struct.pack("<I", fmt) + body
    else:
        return data
    validate(result)
    return result


def _texture_size(w, h, mips, fmt):
    if not 1 <= w <= 4096 or not 1 <= h <= 4096 or not 1 <= mips <= 13 or fmt not in (0, 1, 2):
        raise ValueError("bad v2 texture header")
    return unitytex.tex_bytes(w, h, mips, fmt)


def validate(data):
    if not 8 <= len(data) <= MAX_PACK:
        raise ValueError("bad v2 pack size")
    if struct.unpack_from("<I", data, 4)[0] != 2:
        raise ValueError("bad v2 version")
    magic = data[:4]
    if magic == b"GSN1":
        if struct.unpack_from("<I", data, 20)[0] != 1:
            raise ValueError("bad v2 format flag")
        for tag, payload, count in sections(data):
            if tag in TEXTURES:
                if len(payload) < 16:
                    raise ValueError("short texture header")
                w, h, mips, fmt = struct.unpack_from("<4i", payload)
                extra = 32 if tag == b"MAPT" else 0
                if len(payload) != 16 + _texture_size(w, h, mips, fmt) + extra:
                    raise ValueError("bad texture size")
                if tag in (b"MAPT", b"HUDA") and mips != 1:
                    raise ValueError("bad HUD/map mips")
                if tag not in (b"MAPT", b"HUDA") and count != mips:
                    raise ValueError("bad atlas mip count")
    elif magic == b"GSNA":
        if len(data) < 36:
            raise ValueError("short GSNA")
        _, kind, w, h, mips, size, crc, fmt = struct.unpack_from("<8I", data, 4)
        if kind != 1 or size != len(data) or size != 36 + _texture_size(w, h, mips, fmt) or zlib.crc32(data[36:]) != crc:
            raise ValueError("bad GSNA v2")
    elif magic == b"GSNU":
        if len(data) < 48:
            raise ValueError("short GSNU")
        _, w, h, ng, nk, nc, _, tl, jl, crc, fmt = struct.unpack_from("<11I", data, 4)
        size = 48 + _texture_size(w, h, 1, fmt) + ng * 16 + nk * 4 + nc * 8 + tl + jl
        if len(data) != size or zlib.crc32(data[48:]) != crc:
            raise ValueError("bad GSNU v2")
    elif magic == b"GSB2":
        unpack_bundle(data)
    else:
        raise ValueError("unknown v2 pack")
    return len(data)


def chunks(data):
    """Split at texture boundaries; concatenation reconstructs the exact pack."""
    if data[:4] == b"GSN1":
        sections(data)
        n = struct.unpack_from("<i", data, 12)[0]
        cuts = {0, len(data)}
        for i in range(n):
            tag, pos, size, _ = struct.unpack_from("<4s3i", data, 32 + 16 * i)
            if tag in TEXTURES:
                cuts.update((pos, pos + size))
        cuts = sorted(cuts)
        return [data[a:b] for a, b in zip(cuts, cuts[1:])]
    if data[:4] in (b"GSNA", b"GSNU"):
        head = 36 if data[:4] == b"GSNA" else 48
        if data[:4] == b"GSNA":
            w, h, mips = struct.unpack_from("<3I", data, 12)
            fmt = struct.unpack_from("<I", data, 32)[0]
        else:
            w, h = struct.unpack_from("<2I", data, 8)
            mips, fmt = 1, struct.unpack_from("<I", data, 44)[0]
        end = head + _texture_size(w, h, mips, fmt)
        return [data[:head], data[head:end], data[end:]]
    return [data]


def bundle(specs, packs):
    if not 1 <= len(specs) == len(packs) <= 24:
        raise ValueError("bad bundle count")
    pool, ids, entries = [], {}, []
    for spec, pack in zip(specs, packs):
        refs = []
        for chunk in chunks(pack):
            # Bytes as keys guarantee exact deduplication (including texture metadata).
            if chunk not in ids:
                ids[chunk] = len(pool)
                pool.append(chunk)
            refs.append(ids[chunk])
        entries.append(dict(spec=spec, size=len(pack), chunks=refs, sha256=hashlib.sha256(pack).hexdigest()))
    manifest = json.dumps(dict(packs=entries, sizes=[len(c) for c in pool]), separators=(",", ":")).encode()
    result = struct.pack("<4s3I", b"GSB2", 2, len(manifest), len(pool)) + manifest + b"".join(pool)
    validate(result)
    return result


def unpack_bundle(data):
    """Reference reader; bounds + expansion cap checked before reconstruction."""
    if len(data) < 16 or len(data) > MAX_PACK:
        raise ValueError("bad bundle size")
    magic, ver, length, count = struct.unpack_from("<4s3I", data)
    if magic != b"GSB2" or ver != 2 or not 0 < length <= min(len(data) - 16, 1024 * 1024) or not 1 <= count <= 4096:
        raise ValueError("bad bundle header")
    try:
        manifest = json.loads(data[16:16 + length])
        sizes, entries = manifest["sizes"], manifest["packs"]
        if len(sizes) != count or not 1 <= len(entries) <= 24 or any(type(n) is not int or n < 0 for n in sizes):
            raise ValueError("bad bundle manifest")
        if sum(sizes) + 16 + length != len(data) or sum(e["size"] for e in entries) > MAX_PACK:
            raise ValueError("bad bundle total")
        pool, pos = [], 16 + length
        for size in sizes:
            pool.append(data[pos:pos + size]); pos += size
        result, seen = [], set()
        for e in entries:
            spec, refs, size = e["spec"], e["chunks"], e["size"]
            if not isinstance(spec, str) or spec in seen or not isinstance(refs, list) or not 1 <= len(refs) <= 256:
                raise ValueError("bad bundle entry")
            seen.add(spec)
            if any(type(r) is not int or not 0 <= r < count for r in refs) or sum(sizes[r] for r in refs) != size:
                raise ValueError("bad bundle references")
            pack = b"".join(pool[r] for r in refs)
            if hashlib.sha256(pack).hexdigest() != e["sha256"]:
                raise ValueError("bad bundle digest")
            if pack[:4] in (b"GSN1", b"GSNA", b"GSNU"):
                validate(pack)
            result.append((spec, pack))
        return result
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError) as ex:
        raise ValueError("bad bundle manifest") from ex
