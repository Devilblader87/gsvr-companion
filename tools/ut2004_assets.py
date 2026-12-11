"""UT2004 asset conversion for the GSVR converter: textures (native DXT1 / DXT5, DXT3 -> DXT5, palette / RGBA -> RGBA32), the Material resolver
(Texture / Shader / Combiner / FinalBlend / TexModifiers -> one base texture + flags), static meshes (psk/pskx written by UE Viewer / umodel, MIT,
https://github.com/gildor2/UEViewer) and the umodel runner. Stdlib only. UVs are used unchanged: UE v runs down the image, the raw mip rows are
top-down, and Unity samples raw data the same way, so no flip happens anywhere."""
import hashlib, os, struct, subprocess
from ut2004_pkg import (R, read_texture, TEXF_P8, TEXF_RGB16, TEXF_DXT1, TEXF_RGB8, TEXF_RGBA8, TEXF_DXT3, TEXF_DXT5, TEXF_L8, TEXF_RRRGGGBBB, TEXF_NODATA,
                        TEXF_G16, TEXF_RGBA7)

FMT_RGBA32, FMT_DXT1, FMT_DXT5 = 0, 1, 2          # TEXI word 4 (pack format v2)
TF_ALPHA, TF_CLAMP, TF_TRILINEAR = 1, 2, 32       # TEXI flags


def level_bytes(w, h, fmt):
    if fmt == FMT_RGBA32:
        return w * h * 4
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * (8 if fmt == FMT_DXT1 else 16)


# ------------------------------------------------------------------ DXT conversions (pure python, per block)
def _dxt3_alpha_table():
    """(max nibble, min nibble, nibble) -> 3 bit DXT5 index when the 8-alpha mode a0 > a1 is used"""
    t = {}
    for hi in range(16):
        for lo in range(hi + 1):
            a0, a1 = hi * 17, lo * 17
            levels = [a0, a1] + [((7 - k) * a0 + k * a1) // 7 for k in range(1, 7)]
            t[(hi, lo)] = [min(range(8), key=lambda j: abs(levels[j] - n * 17)) for n in range(16)]
    return t


_A3 = None


def dxt3_to_dxt5(data):
    """DXT3 (explicit 4 bit alpha) -> (DXT5 bytes, has_alpha). Colour blocks are kept; alpha endpoints are the block's max / min nibble."""
    global _A3
    if _A3 is None:
        _A3 = _dxt3_alpha_table()
    out = bytearray(len(data)); alpha = False
    for o in range(0, len(data), 16):
        a = data[o:o + 8]
        nib = []
        for b in a:
            nib.append(b & 15); nib.append(b >> 4)
        hi, lo = max(nib), min(nib)
        if hi != 15 or lo != 15:
            alpha = True
        if hi == lo:                                     # flat alpha: a0 = a1, indices 0
            if hi == 0:
                out[o] = 0; out[o + 1] = 0
            else:
                out[o] = hi * 17; out[o + 1] = hi * 17
            out[o + 2:o + 8] = b"\0" * 6
        else:
            tab = _A3[(hi, lo)]
            bits = 0
            for k, n in enumerate(nib):
                bits |= tab[n] << (3 * k)
            out[o] = hi * 17; out[o + 1] = lo * 17
            out[o + 2:o + 8] = bits.to_bytes(6, "little")
        out[o + 8:o + 16] = data[o + 8:o + 16]
    return bytes(out), alpha


def dxt3_opaque(data):
    return all(data[o:o + 8] == b"\xff" * 8 for o in range(0, len(data), 16))


def dxt3_drop_alpha(data):
    out = bytearray()
    for o in range(0, len(data), 16):
        out += data[o + 8:o + 16]
    return bytes(out)


def dxt1_masked_to_dxt5(data):
    """DXT1 with 1 bit alpha (colour0 <= colour1: index 3 = transparent) -> DXT5 (alpha 0 / 255). Colours of 3 colour blocks are swapped into the 4 colour order."""
    out = bytearray(len(data) * 2)
    for bi in range(len(data) // 8):
        o = bi * 8
        c0, c1 = data[o] | data[o + 1] << 8, data[o + 2] | data[o + 3] << 8
        idx = int.from_bytes(data[o + 4:o + 8], "little")
        o2 = bi * 16
        if c0 > c1:                                     # 4 colour mode: opaque block
            out[o2] = 255; out[o2 + 1] = 255
            out[o2 + 2:o2 + 8] = b"\0" * 6
            out[o2 + 8:o2 + 16] = data[o:o + 8]
            continue
        bits = 0; nidx = 0
        for k in range(16):
            v = (idx >> (2 * k)) & 3
            if v == 3:
                bits |= 0 << (3 * k)                    # alpha index 0 = a0 = 0 below
            else:
                bits |= 1 << (3 * k)                    # index 1 = a1 = 255
            if c0 < c1 and v in (0, 1):                 # swap endpoints so c0 > c1: 0 <-> 1
                v = 1 - v
            nidx |= (v if v != 3 else 0) << (2 * k)
        out[o2] = 0; out[o2 + 1] = 255                  # a0 = 0, a1 = 255 (a0 < a1 -> 6 interpolated + 0 / 255 mode)
        out[o2 + 2:o2 + 8] = bits.to_bytes(6, "little")
        lo, hi = min(c0, c1), max(c0, c1)
        out[o2 + 8:o2 + 10] = hi.to_bytes(2, "little"); out[o2 + 10:o2 + 12] = lo.to_bytes(2, "little")
        out[o2 + 12:o2 + 16] = nidx.to_bytes(4, "little")
    return bytes(out)


def _rgba_of(t, data, w, h):
    """one mip of a non DXT texture -> RGBA bytes (R G B A) or None"""
    f = t["fmt"]
    n = w * h
    if f == TEXF_P8 and t["palette"] and len(data) >= n:
        pal = t["palette"]
        tab = [bytes((c[2], c[1], c[0], c[3])) for c in pal]
        tab += [b"\0\0\0\xff"] * (256 - len(tab))
        return b"".join(tab[b] for b in data[:n])
    if f == TEXF_RGBA8 and len(data) >= n * 4:
        out = bytearray(data[:n * 4]); out[0::4], out[2::4] = data[2:n * 4:4], data[0:n * 4:4]; return bytes(out)
    if f == TEXF_RGB8 and len(data) >= n * 3:
        out = bytearray(n * 4); out[0::4], out[1::4], out[2::4] = data[2:n * 3:3], data[1:n * 3:3], data[0:n * 3:3]; out[3::4] = b"\xff" * n; return bytes(out)
    if f == TEXF_L8 and len(data) >= n:
        out = bytearray(n * 4); out[0::4] = data[:n]; out[1::4] = data[:n]; out[2::4] = data[:n]; out[3::4] = b"\xff" * n; return bytes(out)
    if f == TEXF_RGB16 and len(data) >= n * 2:
        out = bytearray()
        for k in range(n):
            v = data[2 * k] | data[2 * k + 1] << 8
            out += bytes((((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31, 255))
        return bytes(out)
    return None


def convert_texture(t, cap=1024, rgba_cap=512):
    """read_texture dict -> pack texture dict(w, h, mips, fmt, flags, data, name) or None.
    cap: largest edge kept (leading mips are dropped). DXT1 / DXT5 pass through untouched; DXT3 becomes DXT5 (or DXT1 when no alpha)."""
    if t["fmt"] in (TEXF_NODATA, TEXF_G16, TEXF_RRRGGGBBB, TEXF_RGBA7) or not t["mips"]:
        return None
    mips = list(t["mips"])
    while len(mips) > 1 and max(mips[0][0], mips[0][1]) > cap:
        mips.pop(0)
    w0, h0 = mips[0][0], mips[0][1]
    f = t["fmt"]
    flags = TF_TRILINEAR | (TF_CLAMP if (t.get("uclamp") or t.get("vclamp")) else 0)
    chain = []
    if f in (TEXF_DXT1, TEXF_DXT3, TEXF_DXT5):
        masked = bool(t.get("masked"))
        if f == TEXF_DXT1:
            fmt = FMT_DXT5 if masked else FMT_DXT1
            conv = (lambda b: dxt1_masked_to_dxt5(b)) if masked else (lambda b: b)
        elif f == TEXF_DXT5:
            fmt, conv = FMT_DXT5, (lambda b: b)
        else:
            opaque = all(dxt3_opaque(m[2]) for m in mips[:1])                  # the base level decides (masks / alpha never appear only at lower levels)
            if opaque:
                fmt, conv = FMT_DXT1, dxt3_drop_alpha
            else:
                fmt, conv = FMT_DXT5, (lambda b: dxt3_to_dxt5(b)[0])
        w, h = w0, h0
        for (mw, mh, d) in mips:
            if (mw, mh) != (w, h):
                break
            src_fmt_bytes = (max(1, (mw + 3) // 4) * max(1, (mh + 3) // 4)) * (8 if f == TEXF_DXT1 else 16)
            if len(d) != src_fmt_bytes:
                break
            chain.append(conv(d)); w, h = max(1, w // 2), max(1, h // 2)
        if fmt in (FMT_DXT5,):
            flags |= TF_ALPHA
        chain = complete_chain(chain, w0, h0, 8 if fmt == FMT_DXT1 else 16)
        data = b"".join(chain)
        return dict(name=t["name"], w=w0, h=h0, mips=len(chain), fmt=fmt, flags=flags, data=data)
    # Map textures default to 512; glyph/UI atlases retain their pixel coordinates.
    while len(mips) > 1 and max(mips[0][0], mips[0][1]) > rgba_cap:
        mips.pop(0)
    w0, h0 = mips[0][0], mips[0][1]
    w, h = w0, h0; alpha = False
    for (mw, mh, d) in mips:
        if (mw, mh) != (w, h):
            break
        rgba = _rgba_of(t, d, mw, mh)
        if rgba is None:
            break
        if not alpha and any(x != 255 for x in rgba[3::4][:4096]):
            alpha = True
        chain.append(rgba); w, h = max(1, w // 2), max(1, h // 2)
    if not chain:
        return None
    chain = complete_chain(chain, w0, h0, 4)
    return dict(name=t["name"], w=w0, h=h0, mips=len(chain), fmt=FMT_RGBA32, flags=flags | (TF_ALPHA if alpha or t.get("masked") else 0), data=b"".join(chain))


def complete_chain(chain, w0, h0, unit):
    """Texture2D with a mip chain wants every level down to 1x1 (the game packages often stop at 4x4 / 4x1): levels that are one block (DXT) / one texel (RGBA32)
    repeat the last level; a chain that stops earlier than that keeps only its base level."""
    full = max(w0, h0).bit_length()
    if len(chain) >= full or len(chain) <= 1:
        return chain
    if len(chain[-1]) == unit:
        return chain + [chain[-1]] * (full - len(chain))
    return chain[:1]


# ------------------------------------------------------------------ material resolver
OB_NORMAL, OB_MASKED, OB_MODULATE, OB_TRANSLUCENT, OB_INVISIBLE, OB_BRIGHTEN, OB_DARKEN = range(7)
FB_OVERWRITE, FB_MODULATE, FB_ALPHABLEND, FB_ALPHAMOD, FB_TRANSLUCENT, FB_DARKEN, FB_BRIGHTEN, FB_INVISIBLE = range(8)
KIND_OPAQUE, KIND_CUTOUT, KIND_ALPHA, KIND_ADDITIVE, KIND_SKIP = "opaque", "cutout", "alpha", "additive", "skip"
MODIFIERS = {"TexPanner", "TexScaler", "TexRotator", "TexOscillator", "TexEnvMap", "TexCoordSource", "VariableTexPanner", "TexMatrix", "ColorModifier",
             "OpacityModifier", "FadeColor", "FinalBlend", "TexCoordSource"}


class Mat:
    """a resolved material: texture (pkg, export index) + flags. key = stable identity (package path)"""

    def __init__(s, key):
        s.key = key
        s.tex = None                  # (Pkg, i) of the base Texture
        s.emissive = None
        s.kind = KIND_OPAQUE
        s.two_sided = False
        s.tile = (1.0, 1.0)           # TexScaler UScale / VScale
        s.color = (1.0, 1.0, 1.0, 1.0)
        s.animated = False
        s.cutoff = 0.5
        s.notes = []

    def dict(s):
        return dict(key=s.key, tex=(s.tex[0].full(s.tex[1]) if s.tex else None), kind=s.kind, two_sided=s.two_sided, tile=s.tile, animated=s.animated)


def resolve_material(inst, pkg, idx, _depth=0, _mat=None, key=None):
    """object reference of material `idx` in `pkg` -> Mat or None. Shader -> Diffuse (+ Opacity / OutputBlending / TwoSided / SelfIllumination),
    Combiner -> Material1 (Material2 when the operation uses it), FinalBlend -> blend mode of Material, TexModifiers -> tiling / animated flag + their Material."""
    rp = inst.resolve(pkg, idx)
    if rp is None or _depth > 8:
        return _mat
    P, i = rp
    e = P.exports[i - 1]
    cls = P.clsname(e)
    m = _mat or Mat(key or (P.name + "." + P.full(i)))
    if cls == "Texture":
        m.tex = m.tex or (P, i)
        d = P.obj_props(i, False)
        if m.kind == KIND_OPAQUE:
            if d.get("bMasked"):
                m.kind = KIND_CUTOUT
            elif d.get("bAlphaTexture"):
                m.kind = KIND_ALPHA
        return m
    d = P.obj_props(i, False)

    def ref(name):
        v = d.get(name)
        return v[1] if isinstance(v, tuple) and v[1] else 0
    if cls == "Cubemap":
        # The pack uses a 2D base texture. Preserve an original cube face for
        # env-map materials instead of silently emitting an untextured surface.
        # UE2 tagged arrays may omit Faces[0]; choose the first stored face.
        faces = d.get("Faces", {})
        if isinstance(faces, tuple):
            faces = {0: faces}
        for _, face in sorted(faces.items()):
            if isinstance(face, tuple) and face[1]:
                resolve_material(inst, P, face[1], _depth + 1, m)
                if m.tex:
                    break
        m.notes.append("cubemap face approximation")
        return m
    if cls == "Shader":
        ob = d.get("OutputBlending", OB_NORMAL)
        m.two_sided = m.two_sided or bool(d.get("TwoSided"))
        if ob == OB_INVISIBLE:
            m.kind = KIND_SKIP
        elif ob == OB_MASKED or ref("Opacity"):
            m.kind = KIND_CUTOUT
        elif ob == OB_TRANSLUCENT or ob == OB_BRIGHTEN:
            m.kind = KIND_ADDITIVE
        elif ob == OB_MODULATE or ob == OB_DARKEN:
            m.kind = KIND_ALPHA
        r = ref("Diffuse")
        if r:
            resolve_material(inst, P, r, _depth + 1, m)
        if ref("SelfIllumination"):
            sub = resolve_material(inst, P, ref("SelfIllumination"), _depth + 1, Mat(m.key + "#si"))
            if sub is not None and sub.tex:
                m.emissive = sub.tex
        return m
    if cls == "Combiner":
        op = d.get("CombineOperation", 0)
        first, second = ref("Material1"), ref("Material2")
        pick = second if op == 1 and second else (first or second)
        if pick:
            resolve_material(inst, P, pick, _depth + 1, m)
        other = (first if pick == second else second) if first and second else 0
        if other and m.tex is None:                  # ut2004pack-12: Material1 is an env map / constant colour (no texture) -> the other operand carries the texture (Shock core, Link glass fx)
            resolve_material(inst, P, other, _depth + 1, m)
        m.notes.append("combiner")
        return m
    if cls == "FinalBlend":
        fb = d.get("FrameBufferBlending", FB_OVERWRITE)
        m.two_sided = m.two_sided or bool(d.get("TwoSided"))
        k = {FB_OVERWRITE: KIND_CUTOUT if d.get("AlphaTest") else None, FB_MODULATE: KIND_ALPHA, FB_ALPHABLEND: KIND_ALPHA, FB_ALPHAMOD: KIND_ALPHA,
             FB_TRANSLUCENT: KIND_ADDITIVE, FB_BRIGHTEN: KIND_ADDITIVE, FB_DARKEN: KIND_ALPHA, FB_INVISIBLE: KIND_SKIP}.get(fb)
        if d.get("AlphaRef"):
            m.cutoff = d["AlphaRef"] / 255.0
        r = ref("Material")
        if r:
            resolve_material(inst, P, r, _depth + 1, m)
        if k:
            m.kind = k
        return m
    if cls in MODIFIERS or cls.startswith("Tex"):
        if cls == "TexScaler":
            m.tile = (float(d.get("UScale", 1.0)) or 1.0, float(d.get("VScale", 1.0)) or 1.0)
        elif cls in ("TexPanner", "TexRotator", "TexOscillator", "VariableTexPanner"):
            m.animated = True
        elif cls == "ColorModifier":
            c = d.get("Color")
            if isinstance(c, bytes) and len(c) == 4:
                m.color = (c[2] / 255.0, c[1] / 255.0, c[0] / 255.0, c[3] / 255.0)
        r = ref("Material")
        if r:
            resolve_material(inst, P, r, _depth + 1, m)
        return m
    if cls == "ConstantColor":
        c = d.get("Color")
        if isinstance(c, bytes) and len(c) == 4:
            m.color = (c[2] / 255.0, c[1] / 255.0, c[0] / 255.0, c[3] / 255.0)
        return m
    if cls == "MaterialSequence":
        return m
    m.notes.append("unknown class " + cls)
    return m


# ------------------------------------------------------------------ psk / pskx reader
def read_psk(path):
    """UE Viewer psk / pskx -> dict(points [xyz UE], wedges [(point, u, v, mat)], faces [(w0, w1, w2, mat, smoothing)], nmats, uv2 [(u, v) per wedge] | None, colors | None).
    Face winding is restored to the engine's (the exporter swaps wedge 0 and 1)."""
    with open(path, "rb") as fh:
        b = fh.read()
    o = 0; chunks = {}
    while o + 32 <= len(b):
        name = b[o:o + 20].split(b"\0")[0].decode("latin1")
        _t, sz, cnt = struct.unpack_from("<iii", b, o + 20)
        chunks[name] = (o + 32, sz, cnt)
        o += 32 + sz * cnt
    if "PNTS0000" not in chunks or "VTXW0000" not in chunks or "FACE0000" not in chunks:
        raise ValueError("not a psk: " + path)
    po, _s, pc = chunks["PNTS0000"]
    points = [struct.unpack_from("<3f", b, po + 12 * k) for k in range(pc)]
    wo, ws, wc = chunks["VTXW0000"]
    wedges = []
    for k in range(wc):
        pi = struct.unpack_from("<H", b, wo + ws * k)[0]
        u, v = struct.unpack_from("<2f", b, wo + ws * k + 4)
        wedges.append((pi, u, v, b[wo + ws * k + 12]))
    fo, fs, fc = chunks["FACE0000"]
    faces = []
    if fs == 12:
        for k in range(fc):
            w0, w1, w2, m, _a, sg = struct.unpack_from("<3HBBI", b, fo + 12 * k)
            faces.append((w1, w0, w2, m, sg))
    else:                                                # pskx 32 bit wedge indices
        for k in range(fc):
            w0, w1, w2, m, _a, sg = struct.unpack_from("<3IBBI", b, fo + fs * k)
            faces.append((w1, w0, w2, m, sg))
    nm = chunks["MATT0000"][2] if "MATT0000" in chunks else (max((f[3] for f in faces), default=-1) + 1)
    uv2 = None
    if "EXTRAUVS0" in chunks:
        eo, es, ec = chunks["EXTRAUVS0"]
        if ec == wc and es == 8:
            uv2 = [struct.unpack_from("<2f", b, eo + 8 * k) for k in range(ec)]
    return dict(points=points, wedges=wedges, faces=faces, nmats=nm, uv2=uv2)


# ------------------------------------------------------------------ umodel runner (UE Viewer; mesh export only)
def find_umodel(hint=None):
    """path of the UE Viewer binary: explicit hint, env UMODEL, tools/UEViewer/umodel next to the work dir, PATH"""
    import shutil
    for c in (hint, os.environ.get("UMODEL"), bundled_umodel(), shutil.which("umodel"), shutil.which("umodel.exe")):
        if c and os.path.isfile(c):
            return c
    return None


def bundled_umodel():
    """umodel shipped next to the converter scripts (companion build: _internal/tools/umodel/umodel[.exe] + SDL2.dll on Windows); None when absent"""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "umodel")
    for n in ("umodel.exe", "umodel"):
        f = os.path.join(d, n)
        if os.path.isfile(f):
            return f
    return None


def export_meshes(umodel, search_dir, pkg_file, out_dir, log=print, timeout=600):
    """umodel -export of every StaticMesh of one package into out_dir/<Pkg>/[<Group>/]<Name>.pskx (no textures / skeletal meshes)."""
    pkg = os.path.basename(pkg_file)
    cmd = [umodel, "-path=" + search_dir, "-game=ut2", "-export", "-notex", "-nomesh", "-noanim", "-novert", "-groups", "-out=" + os.path.abspath(out_dir), pkg]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    if r.returncode != 0:
        tail = r.stdout.decode("latin1", "replace").strip().splitlines()[-1:] or ["?"]
        raise RuntimeError("umodel failed for %s: %s" % (pkg, tail[0][:200]))
    return os.path.join(out_dir, os.path.splitext(pkg)[0])


def mesh_file(out_dir, pkg_name, group_path, name):
    """locate an exported pskx: out/<Pkg>/<Group...>/<Name>.pskx (group path from the object's full name)"""
    d = os.path.join(out_dir, pkg_name, *[g for g in group_path.split(".") if g]) if group_path else os.path.join(out_dir, pkg_name)
    for ext in (".pskx", ".psk"):
        f = os.path.join(d, name + ext)
        if os.path.isfile(f):
            return f
    return None


def file_key(path):
    st = os.stat(path)
    return "%s:%d:%d" % (os.path.basename(path).lower(), st.st_size, int(st.st_mtime))


def sha12(*parts):
    h = hashlib.sha1()
    for p in parts:
        h.update(str(p).encode("utf-8", "replace") + b"\0")
    return h.hexdigest()[:12]
