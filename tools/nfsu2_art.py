#!/usr/bin/env python3
"""NFSU2 (PC) garage art converter, stdlib only.  Reads the player's OWN install (read only), never writes into it, nothing of the game is in git.

  nfsu2_art.py build title --game-root <install> --out art.bin     the title / key art (the woman + the cars + the logo) -> GSNA image pack
  nfsu2_art.py list --game-root <install>                          the art ids this install can build
  nfsu2_art.py check art.bin                                       validate a pack (exit 1 on a problem)
  nfsu2_art.py png art.bin out.png                                 dump level 0 as PNG (preview only)

Source (verified 2026-12-01 on the retail PC install): GLOBAL/GlobalB.lzc (JDLZ) -> texture pack -> "PC_LOAD", 1024 x 1024 BGRA (the PC loading
screen / key art; the picture is squeezed horizontally into the square, the world shows it 4:3).

GSNA pack (little endian): header 32 B = char[4] "GSNA", u32 version 1, u32 kind 1 (image), u32 width, u32 height, u32 mip levels, u32 file size,
u32 crc32 of the data; data = RGBA32 mip chain, level 0 first (row 0 = the image top), every level w/2 x h/2 (box filter) down to 1 x 1 or `mips`.
Udon: ONE Texture2D(w, h, RGBA32, mips > 1) + LoadRawTextureData(bytes after the header) + Apply(false, true).  Flip: Unity textures start at the bottom row,
the world's quad maps v = 1 - row (the builder / GsvrNfsPoster handle it; the pack keeps the image top first like the other GSN1 atlases).
"""
import array, os, struct, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MAGIC = b"GSNA"
HEADER = 32
ART = {"title": ("GLOBAL", "GlobalB.lzc", "PC_LOAD")}       # id -> (folder, file, texture name)
MAX_PX = 2048


class ArtError(ValueError):
    pass


def ci_path(root, *names):
    p = root
    for n in names:
        if not os.path.isdir(p):
            return None
        hit = [f for f in os.listdir(p) if f.lower() == n.lower()]
        if not hit:
            return None
        p = os.path.join(p, hit[0])
    return p


def mip_down(rgba, w, h):
    """2 x 2 box filter of an RGBA32 image (bytes) -> (bytes, w2, h2)"""
    w2, h2 = max(1, w // 2), max(1, h // 2)
    if w == 1 or h == 1:
        return bytes(rgba[:w2 * h2 * 4]) if w * h >= w2 * h2 else bytes(rgba), w2, h2
    out = bytearray(w2 * h2 * 4)
    row = w * 4
    for y in range(h2):
        r0 = rgba[(2 * y) * row:(2 * y + 1) * row]
        r1 = rgba[(2 * y + 1) * row:(2 * y + 2) * row]
        for c in range(4):
            out[y * w2 * 4 + c:(y + 1) * w2 * 4:4] = bytes(
                (a + b + d + e + 2) >> 2 for a, b, d, e in zip(r0[c::8], r0[c + 4::8], r1[c::8], r1[c + 4::8]))
    return bytes(out), w2, h2


def encode_pack(rgba, w, h, mips=0):
    """RGBA32 level 0 -> GSNA bytes (mips = 0: the full chain)."""
    if w < 1 or h < 1 or w > MAX_PX or h > MAX_PX or len(rgba) != w * h * 4:
        raise ArtError("bad image size")
    levels = [bytes(rgba)]
    cw, ch = w, h
    while (mips == 0 or len(levels) < mips) and (cw > 1 or ch > 1):
        nxt, cw, ch = mip_down(levels[-1], cw, ch)
        levels.append(nxt)
    data = b"".join(levels)
    return MAGIC + struct.pack("<7I", 1, 1, w, h, len(levels), HEADER + len(data), zlib.crc32(data) & 0xFFFFFFFF) + data


def decode_pack(b, check_crc=True):
    """GSNA bytes -> (w, h, mips, level0 RGBA bytes); ArtError on any problem (header, size, crc, data bounds)"""
    if len(b) < HEADER or b[:4] != MAGIC:
        raise ArtError("not a GSNA pack")
    ver, kind, w, h, mips, size, crc = struct.unpack_from("<7I", b, 4)
    if ver != 1 or kind != 1:
        raise ArtError("unsupported GSNA version / kind")
    if not (1 <= w <= MAX_PX and 1 <= h <= MAX_PX) or not 1 <= mips <= 12 or size != len(b):
        raise ArtError("bad GSNA header")
    need, cw, ch = 0, w, h
    for _ in range(mips):
        need += cw * ch * 4
        cw, ch = max(1, cw // 2), max(1, ch // 2)
    if HEADER + need != len(b):
        raise ArtError("GSNA data size does not match the mip chain")
    if check_crc and zlib.crc32(b[HEADER:]) & 0xFFFFFFFF != crc:
        raise ArtError("GSNA crc mismatch")
    return w, h, mips, bytes(b[HEADER:HEADER + w * h * 4])


def validate_header(path):
    """companion check (companion/nfsu2.py validate_pack) -> file size"""
    with open(path, "rb") as fh:
        b = fh.read()
    decode_pack(b)
    return len(b)


def find_source(root, art_id):
    if art_id not in ART:
        raise ArtError("unknown art id '%s' (%s)" % (art_id, ", ".join(sorted(ART))))
    folder, name, tex = ART[art_id]
    p = ci_path(root, folder, name)
    if not p:
        raise ArtError("%s/%s not in this install" % (folder, name))
    return p, tex


def arts_in(root):
    return [i for i in ART if ci_path(root, ART[i][0], ART[i][1])]


def read_texture(path, tex_name):
    """the named texture of a (possibly JDLZ compressed) texture pack file -> (rgba bytes, w, h)"""
    import jdlz, tpk
    with open(path, "rb") as fh:
        buf = fh.read()
    if buf[:4] == b"JDLZ":
        buf = jdlz.decode(buf)
    for fn in (tpk.read_pack, tpk.read_raw_packs):
        try:
            texs = fn(buf)
        except Exception:
            texs = []
        for t in texs:
            if t.get("name") == tex_name and t.get("pix"):
                return bytes(tpk.to_rgba(t)), t["w"], t["h"]
    raise ArtError("texture %s not found in %s" % (tex_name, os.path.basename(path)))


def force_opaque(rgba):
    """the key art has no transparency; a DXT / BGRA alpha of 0 would punch holes in the poster"""
    out = bytearray(rgba)
    out[3::4] = b"\xff" * (len(out) // 4)
    return bytes(out)


def build(art_id, root, out):
    path, tex = find_source(root, art_id)
    rgba, w, h = read_texture(path, tex)
    pack = encode_pack(force_opaque(rgba), w, h)
    tmp = out + ".part"
    with open(tmp, "wb") as fh:
        fh.write(pack)
    os.replace(tmp, out)
    return len(pack), w, h


def write_png(path, rgba, w, h):
    raw = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def main(argv):
    a = list(argv)

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1] if i + 1 < len(a) else default
            del a[i:i + 2]
            return v
        return default
    try:
        root = opt("--game-root")
        out = opt("--out")
        if not a or a[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        cmd = a[0]
        if cmd == "build" and len(a) >= 2 and root and out:
            size, w, h = build(a[1], root, out)
            print("nfsu2_art: %s %dx%d -> %s (%d bytes)" % (a[1], w, h, out, size))
            return 0
        if cmd == "list" and root:
            print("\n".join(arts_in(root)))
            return 0
        if cmd == "check" and len(a) >= 2:
            print("ok", validate_header(a[1]))
            return 0
        if cmd == "png" and len(a) >= 3:
            with open(a[1], "rb") as fh:
                w, h, _m, px = decode_pack(fh.read())
            write_png(a[2], px, w, h)
            return 0
        print("usage: nfsu2_art.py build <id> --game-root <install> --out <file> | list --game-root <install> | check <file> | png <file> <out.png>", file=sys.stderr)
        return 2
    except ArtError as e:
        print("nfsu2_art: " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
