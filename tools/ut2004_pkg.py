"""UT2004 / UE2 package reader for the GSVR UT2004 converter (stdlib only, read only, nothing of a game is stored).

Package v126/127/128: header, names, imports, exports, tagged properties, cross-package object resolution (`Install`), and the object
readers the converter needs (Texture mips, Palette). Layouts were derived from the format itself (compact indices, tagged properties);
the original reader of the ut2004-vrchat probe (tools/upkg.py) is the base of this file.
"""
import mmap, os, struct

TAG = 0x9E2A83C1
# Texture formats (ETextureFormat)
TEXF_P8, TEXF_RGBA7, TEXF_RGB16, TEXF_DXT1, TEXF_RGB8, TEXF_RGBA8, TEXF_NODATA, TEXF_DXT3, TEXF_DXT5, TEXF_L8, TEXF_G16, TEXF_RRRGGGBBB = range(12)
NON_ACTOR = {"Texture", "Shader", "Combiner", "FinalBlend", "TexPanner", "TexScaler", "TexRotator", "TexOscillator", "TexEnvMap", "ConstantColor",
             "ColorModifier", "OpacityModifier", "MaterialSequence", "MaterialSwitch", "Palette", "StaticMesh", "TexCoordSource", "VariableTexPanner",
             "TerrainInfo_", "Model", "Polys", "Level", "Package", "StaticMeshInstance", "ReachSpec", "Cubemap", "ScriptedTexture", "ProxyBitmapMaterial",
             "BitmapMaterial", "ParticleMaterial", "TexMatrix", "FadeColor", "TexOscillator", "Sound", "Mesh", "LodMesh", "VertMesh", "SkeletalMesh"}


class R:
    def __init__(s, b, o=0):
        s.b, s.o = b, o

    def u8(s):
        v = s.b[s.o]; s.o += 1; return v

    def i32(s):
        v = struct.unpack_from("<i", s.b, s.o)[0]; s.o += 4; return v

    def u32(s):
        v = struct.unpack_from("<I", s.b, s.o)[0]; s.o += 4; return v

    def u16(s):
        v = struct.unpack_from("<H", s.b, s.o)[0]; s.o += 2; return v

    def u64(s):
        v = struct.unpack_from("<Q", s.b, s.o)[0]; s.o += 8; return v

    def f32(s):
        v = struct.unpack_from("<f", s.b, s.o)[0]; s.o += 4; return v

    def cidx(s):
        b = s.u8(); neg = b & 0x80; v = b & 0x3f
        if b & 0x40:
            sh = 6
            while True:
                c = s.u8(); v |= (c & 0x7f) << sh; sh += 7
                if not c & 0x80:
                    break
        return -v if neg else v

    def str(s):
        n = s.cidx()
        if n < 0:
            r = bytes(s.b[s.o:s.o - 2 * n]).decode("utf-16le", "replace"); s.o += -2 * n; return r[:-1]
        r = bytes(s.b[s.o:s.o + n - 1]).decode("latin1") if n > 0 else ""
        s.o += n
        return r


def cidx_bytes(v):
    """compact index encoder (tests / writers)"""
    neg = v < 0; v = abs(v)
    b = (0x80 if neg else 0) | (v & 0x3f)
    v >>= 6
    if v:
        b |= 0x40
    out = bytearray([b])
    while v:
        c = v & 0x7f; v >>= 7
        out.append(c | (0x80 if v else 0))
    return bytes(out)


class PkgError(Exception):
    pass


class Pkg:
    def __init__(s, path):
        s.path = path
        s.name = os.path.splitext(os.path.basename(path))[0]
        fh = open(path, "rb")
        try:
            s.b = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            s.b = fh.read()
        fh.close()
        r = R(s.b)
        if len(s.b) < 36 or r.u32() != TAG:
            raise PkgError("not a UE package: " + path)
        s.ver = r.u16(); s.lic = r.u16(); s.flags = r.u32()
        nc, no, ec, eo, ic, io = [r.u32() for _ in range(6)]
        r.o = no; s.names = []
        for _ in range(nc):
            s.names.append(r.str()); r.u32()
        r.o = io; s.imports = []
        for _ in range(ic):
            cp = r.cidx(); cn = r.cidx(); pk = r.i32(); on = r.cidx()
            s.imports.append((s.names[cp], s.names[cn], pk, s.names[on]))
        r.o = eo; s.exports = []
        for _ in range(ec):
            cl = r.cidx(); sup = r.cidx(); pk = r.i32(); nm = r.cidx(); fl = r.u32(); sz = r.cidx(); off = r.cidx() if sz > 0 else 0
            s.exports.append(dict(cls=cl, sup=sup, pkg=pk, name=s.names[nm], flags=fl, size=sz, off=off))
        s._byfull = None

    def close(s):
        try:
            s.b.close()
        except Exception:
            pass

    def clsname(s, e):
        c = e["cls"]
        return s.imports[-c - 1][3] if c < 0 else (s.exports[c - 1]["name"] if c > 0 else "Class")

    def full(s, i):
        """object index (export > 0, import < 0) -> dotted path Package.Group.Name"""
        if i == 0:
            return ""
        if i < 0:
            im = s.imports[-i - 1]; p = s.full(im[2]) if im[2] else ""
            return (p + "." if p else "") + im[3]
        e = s.exports[i - 1]; p = s.full(e["pkg"]) if e["pkg"] else ""
        return (p + "." if p else "") + e["name"]

    def by_full(s):
        """lower-case path (without the package name) -> export index (1 based)"""
        if s._byfull is None:
            d = {}
            for i in range(1, len(s.exports) + 1):
                d.setdefault(s.full(i).lower(), i)
            s._byfull = d
        return s._byfull

    def find(s, path):
        """'Group.Name' (the package name already stripped) -> export index or 0"""
        return s.by_full().get(path.lower(), 0)

    def props(s, r, end):
        """tagged properties -> dict (arrays with an index -> dict by index). Struct / dynamic array values stay raw bytes."""
        out = {}
        while r.o < end:
            n = s.names[r.cidx()]
            if n == "None":
                break
            info = r.u8(); typ = info & 0xf; szc = (info >> 4) & 7; isarr = info & 0x80
            if typ == 10:
                r.cidx()
            sz = [1, 2, 4, 12, 16][szc] if szc <= 4 else (r.u8() if szc == 5 else (r.u16() if szc == 6 else r.u32()))
            idx = None
            if isarr and typ != 3:
                b = r.u8()
                idx = b if b < 128 else (((b & 0x7f) << 8) | r.u8() if (b & 0xc0) == 0x80 else ((b & 0x3f) << 24) | (r.u8() << 16) | (r.u8() << 8) | r.u8())
            st = r.o
            if typ == 1: v = r.u8()
            elif typ == 2: v = r.i32()
            elif typ == 3: v = bool(isarr); sz = 0
            elif typ == 4: v = r.f32()
            elif typ == 5: v = ("obj", r.cidx())
            elif typ == 6: v = s.names[r.cidx()]
            elif typ == 13: v = r.str()
            else: v = bytes(s.b[st:st + sz])
            r.o = st + sz
            if idx is not None:
                if not isinstance(out.get(n), dict):
                    out[n] = {}
                out[n][idx] = v
            else:
                out[n] = v
        return out

    def obj_props(s, i, actor=None):
        """properties of export i (1 based). Actors carry a 15 byte state frame prefix (cidx node, cidx state, u64, i32, cidx)."""
        e = s.exports[i - 1]
        if e["size"] <= 0:
            return {}
        if actor is None:
            actor = s.clsname(e) not in NON_ACTOR
        r = R(s.b, e["off"])
        if actor:
            if s.b[e["off"]] == 0 and e["size"] < 20:
                return {}
            r.cidx(); r.cidx(); r.o += 12; r.cidx()
        try:
            return s.props(r, e["off"] + e["size"])
        except (IndexError, struct.error):
            return {}

    def sprops(s, raw):
        """struct bytes (a Layers[i] / array element) -> tagged property dict"""
        return s.props(R(raw, 0), len(raw)) if isinstance(raw, (bytes, bytearray)) else {}

    def struct_array(s, raw):
        """dynamic array of tagged-property structs: bytes = cidx count + elements -> [dict]"""
        r = R(raw, 0); n = r.cidx(); out = []
        for _ in range(n):
            if r.o >= len(raw):
                break
            out.append(s.props(r, len(raw)))
        return out

    def obj_array(s, raw):
        r = R(raw, 0); n = r.cidx()
        return [r.cidx() for _ in range(n)]


def vec3(v, default=(0.0, 0.0, 0.0)):
    return struct.unpack("<3f", v) if isinstance(v, (bytes, bytearray)) and len(v) == 12 else default


def rot3(v):
    return struct.unpack("<3i", v) if isinstance(v, (bytes, bytearray)) and len(v) == 12 else (0, 0, 0)


class Install:
    """a game install: package name -> file (Textures, StaticMeshes, Maps, ...), objects across packages."""
    DIRS = ("Textures", "StaticMeshes", "Maps", "System", "Animations", "Sounds")

    def __init__(s, root, extra_files=()):
        s.root = root
        s.files = {}
        for d in s.DIRS:
            p = os.path.join(root, d)
            try:
                names = sorted(os.listdir(p))
            except OSError:
                continue
            for f in names:
                ext = os.path.splitext(f)[1].lower()
                if ext in (".utx", ".usx", ".ut2", ".u", ".ukx", ".uax"):
                    s.files.setdefault(os.path.splitext(f)[0].lower(), os.path.join(p, f))
        for f in extra_files:
            s.files[os.path.splitext(os.path.basename(f))[0].lower()] = f
        s.pk = {}

    def package(s, name):
        k = name.lower()
        if k not in s.pk:
            s.pk[k] = Pkg(s.files[k]) if k in s.files else None
        return s.pk[k]

    def add(s, pkg):
        s.pk[pkg.name.lower()] = pkg
        return pkg

    def resolve(s, pkg, idx):
        """object reference (export > 0 / import < 0 of pkg) -> (Pkg, export index) or None. Imports follow their package by name."""
        if idx == 0:
            return None
        if idx > 0:
            return (pkg, idx)
        full = pkg.full(idx)
        top, _, rest = full.partition(".")
        tp = s.package(top)
        if tp is None or not rest:
            return None
        i = tp.find(rest)
        return (tp, i) if i else None

    def ref_path(s, pkg, idx):
        return pkg.full(idx) if idx < 0 else (pkg.name + "." + pkg.full(idx) if idx > 0 else "")

    def close(s):
        for p in s.pk.values():
            if p is not None:
                p.close()


def read_palette(pkg, i):
    e = pkg.exports[i - 1]
    r = R(pkg.b, e["off"]); pkg.props(r, e["off"] + e["size"])
    n = r.cidx()
    return [tuple(pkg.b[r.o + 4 * k:r.o + 4 * k + 4]) for k in range(n)]      # B G R A in the file; callers swap


def read_texture(inst, pkg, i):
    """Texture export -> dict(name, fmt, w, h, mips=[(w, h, bytes)], masked, alpha, clamp, palette). Mips largest first.
    Texture layout (UE2): tagged props, then a mip array: cidx count, per mip { i32 lazy end offset, cidx size, bytes, i32 USize, i32 VSize, u8 UBits, u8 VBits }."""
    e = pkg.exports[i - 1]
    r = R(pkg.b, e["off"])
    d = pkg.props(r, e["off"] + e["size"])
    fmt = d.get("Format", TEXF_P8)
    n = r.cidx()
    mips = []
    for _ in range(n):
        r.i32(); sz = r.cidx(); data = bytes(pkg.b[r.o:r.o + sz]); r.o += sz
        w = r.i32(); h = r.i32(); r.u8(); r.u8()
        mips.append((w, h, data))
    pal = None
    pr = d.get("Palette")
    if fmt == TEXF_P8 and isinstance(pr, tuple):
        rp = inst.resolve(pkg, pr[1])
        if rp is not None:
            pal = read_palette(rp[0], rp[1])
    return dict(name=pkg.full(i), fmt=fmt, w=d.get("USize", mips[0][0] if mips else 0), h=d.get("VSize", mips[0][1] if mips else 0), mips=mips,
                masked=bool(d.get("bMasked")), alpha=bool(d.get("bAlphaTexture")), uclamp=d.get("UClampMode", 0), vclamp=d.get("VClampMode", 0), palette=pal, props=d)
