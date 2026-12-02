"""Generic "Unity game -> GSVR pack" converter (BYOG): reads a player's OWN Unity *_Data folder (read-only), exports one scene as a GUP1 pack that
the world's GsvrUnityPack (UdonSharp) turns back into meshes / materials / colliders / lights / audio. Nothing of the game is ever shipped.

Needs UnityPy (+ Pillow, texture2ddecoder, fmod_toolkit for audio) - imported lazily, so the pure helpers (pack writer / reader, math, shader mapping)
and the tests with a synthetic fixture run with the stdlib only.

CLI:
  python unitygame.py inventory <Game_Data>                       scenes (levelN + build-settings name), object / renderer counts, assets
  python unitygame.py export <Game_Data> --out <file.gup> [--scene level2|auto] [--tex-cap 2048] [--audio-budget-mb 16] [--include-inactive]
  python unitygame.py inspect <file.gup>                          counts of an existing pack

Engine-level only: Unity serialized classes (GameObject, Transform, MeshFilter, MeshRenderer, Mesh, Material, Shader name, Texture2D, AudioClip,
BoxCollider, Light). No game specific names anywhere; per game differences are the shader-name table (SHADER_RULES) and the scene choice.

── GUP1 layout ── little endian, every section 4-byte aligned (header / directory exactly like GSN1, own magic)
 header 32 B: char[4] "GUP1", i32 PACK_REV, i32 kind (20), i32 N sections, i32 dirOffset (32), i32 0, i32 0, i32 0
 directory: N x {char[4] tag, i32 byteOffset, i32 byteSize, i32 count}; unknown tags are skipped by the loader.
 INDX utf-8 JSON {"rev","game","scene","unity","counts":{...},"bounds":[minx,miny,minz,maxx,maxy,maxz]}       (for humans / the world's status text)
 STRS utf-8, names joined by "\\n" (count = n); every other section refers to a name by its index
 MESH n x 8 i32: firstVertex, vertexCount, firstIndex, indexCount, firstSub, subCount, flags (bit0 has normals, bit1 has uv, bit2 has colours), 0
 SUBM n x 2 i32: indexStart (relative to the mesh's firstIndex), indexCount        (one per submesh, triangle lists)
 VPOS f32 x3   VNRM f32 x3 (all vertices, 0 when the mesh has none)   VUV0 f32 x2   VCOL u8 x4 (only when any mesh has colours; else absent)
 IDX  i32 per index, RELATIVE to the mesh's firstVertex (the loader block-copies a mesh's slice)
 MATS n x 24 words: [0] colour texture index (-1), [1] emission texture index (-1), [2] class (CLASS_*), [3] flags (F_*), [4..7] f32 colour rgba,
       [8..10] f32 emission rgb, [11] f32 alpha cutoff, [12..15] f32 tiling x y, offset x y, [16] shader-name string index, [17] material-name string
       index, [18] render queue, [19..23] 0
 TEXI n x 8 i32: width, height, mips, byteOffset (into TEXD), format (0 = RGBA32), flags (bit0 has alpha, bit1 clamp, bit2 point filter), name index, 0
 TEXD RGBA32 mip chains, rows bottom-up (row 0 = v 0, what Texture2D.LoadRawTextureData wants)
 NODE n x 20 words: [0] mesh index, [1] first slot in NMAT, [2] material count, [3] flags (bit0 mesh collider wanted, bit1 static), [4] name index,
       [5] 0, [6..8] f32 world position, [9..12] f32 world rotation quaternion xyzw, [13..15] f32 world scale (negative = mirrored), [16..19] 0
 NMAT i32 material indices of the node slots
 BOXC n x 16 f32: pos xyz, rot xyzw, scale xyz (world), centre xyz, size xyz (collider local)
 LGHT n x 16 f32: type (0 spot 1 directional 2 point), colour rgb, intensity, range, spot angle, pos xyz, rot xyzw, shadows, 0
 AUDI n x 8 i32: sampleRate, channels (always 1), frames, byteOffset (into AUDD), name index, loop hint 0, 0, 0
 AUDD float32 mono samples (-1..1; the loader block-copies them into AudioClip.SetData, no per-sample Udon loop)
── PACK_REV 2 additions (all OPTIONAL: a rev 1 pack, or a scene without lightmaps / text, simply lacks the sections; the loader accepts rev 1 and 2) ──
 MESH flags bit3 = has UV1 (lightmap uv, only written for meshes a lightmapped renderer uses) -> VUV1 f32 x2 per vertex (0 for meshes without)
 LMAP n x 4 words: [0] colour lightmap TEXI index, [1] directional map TEXI index (-1: read but never exported), [2] shadow mask TEXI index (-1: same), [3] f32 RANGE.
      The lightmap texture is the DECODED baked light, linear intensity / RANGE, sRGB-encoded 8 bit RGBA (a=255), clamp, one mip, TEXI flags bit3 set (see lm_*):
      shader: light = tex2D(_LM, uv1 * _LMST.xy + _LMST.zw).rgb * RANGE  (RGBM / dLDR / half / float / RGB9e5 decoded here; BC6H comes out of Pillow already clamped to 0..1).
 NODE word [5] = LMAP index + 1 (0 = not lightmapped), words [16..19] f32 lightmap scale x y / offset x y (Unity's MeshRenderer.lightmapScaleOffset)
 TEXT n x 24 words (TMP / TMP-UGUI / legacy UI.Text): [0] path string index ("Canvas/Panel/Label"), [1] text string index (newline = U+2028: STRS is split on \n),
      [2] f32 font size in TextMeshPro (3D) points (UGUI size x 10: TMP multiplies 3D glyphs by 0.1), [3..6] f32 colour rgba, [7] alignment = h + 4 * v
      (h 0 left 1 centre 2 right 3 justified; v 0 top 1 middle 2 bottom 3 baseline), [8] flags (bit0 UGUI source, bit1 word wrap, bit2 auto size, bit3 rich text, bit4 bold,
      bit5 italic), [9..11] f32 world position of the ALIGNMENT ANCHOR (rect + pivot baked in), [12..15] f32 world quaternion, [16..18] f32 world scale, [19..20] f32 rect
      width / height (informational: the loader's templates have no rect), [21] FONT index (-1), [22] GameObject name string index, [23] 0
 FONT n x 8 words: [0] atlas TEXI index (RGBA32, 1 mip, alpha = glyph / SDF), [1] atlas width, [2] atlas height, [3] point size, [4] padding, [5] name string index, [6] flags
      (bit0 SDF), [7] 0.  Texture only: a TMP_FontAsset's glyph tables cannot be rebuilt in Udon, so the world renders text with its OWN default TMP font.
Coordinates are Unity's own (left handed, y up): VRChat is Unity too, nothing is converted, only baked: every node carries its WORLD transform.
"""
import argparse, hashlib, json, math, os, re, struct, sys, time, zlib

REV = "ugp1-5"
PACK_REV = 2
MIN_PACK_REV = 1
MAGIC = b"GUP1"
KIND = 20
HEADER = 32
DIR_ENTRY = 16
MAX_PACK = 100 * 1024 * 1024               # VRChat string download cap
MESH_W, NODE_W, MAT_W, TEXI_W, AUDI_W, BOXC_W, LGHT_W = 8, 20, 24, 8, 8, 16, 16
LMAP_W, TEXT_W, FONT_W = 4, 24, 8
TEXI_LIGHTMAP = 8                          # TEXI flags bit3: decoded lightmap (sRGB 8 bit, x RANGE)
NEWLINE = "\u2028"                          # newline inside a TEXT string (STRS is split on \n)

CLASS_LIT, CLASS_UNLIT, CLASS_CUTOUT, CLASS_TRANSPARENT, CLASS_EMISSIVE, CLASS_SKIP = 0, 1, 2, 3, 4, 5
CLASS_NAMES = ("lit", "unlit", "cutout", "transparent", "emissive", "skip")
F_ADDITIVE, F_DOUBLE, F_POINT, F_VCOL = 1, 2, 4, 8

# shader name (lower case) substring -> class. First match wins. Mapping is generic (Unity built-in / URP / HDRP / common asset-store names);
# a game with a custom shader falls through to the property based guess in classify().
SHADER_RULES = (
    ("textmeshpro", CLASS_SKIP), ("tmp_", CLASS_SKIP), ("ui/", CLASS_SKIP), ("hidden/", CLASS_SKIP), ("shadow", CLASS_SKIP),
    ("particles/", CLASS_TRANSPARENT), ("particle", CLASS_TRANSPARENT), ("sprites/", CLASS_TRANSPARENT), ("sprite", CLASS_TRANSPARENT),
    ("vertexcolor", CLASS_UNLIT), ("unlit", CLASS_UNLIT), ("skybox", CLASS_UNLIT),
    ("legacy shaders/transparent/cutout", CLASS_CUTOUT), ("legacy shaders/transparent", CLASS_TRANSPARENT), ("alphatest", CLASS_CUTOUT),
    ("fade", CLASS_TRANSPARENT), ("transparent", CLASS_TRANSPARENT), ("cutout", CLASS_CUTOUT),
    ("universal render pipeline/lit", CLASS_LIT), ("universal render pipeline/simple lit", CLASS_LIT), ("universal render pipeline/baked lit", CLASS_LIT),
    ("standard", CLASS_LIT), ("lit", CLASS_LIT), ("diffuse", CLASS_LIT), ("legacy shaders", CLASS_LIT), ("ps1", CLASS_LIT), ("psx", CLASS_LIT),
)

# Unity built-in mesh path ids in "Library/unity default resources" (generated by us: no Unity data involved)
BUILTIN_MESH = {10202: "Cube", 10206: "Cylinder", 10207: "Sphere", 10208: "Capsule", 10209: "Plane", 10210: "Quad"}


class UnityGameError(ValueError):
    pass


# ───────────────────────── pure math (stdlib) ─────────────────────────
def mat_identity():
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def quat_to_mat(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), 0.0],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), 0.0],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), 0.0],
            [0.0, 0.0, 0.0, 1.0]]


def mat_trs(pos, quat, scale):
    r = quat_to_mat(quat)
    m = mat_identity()
    for i in range(3):
        for j in range(3):
            m[i][j] = r[i][j] * scale[j]
        m[i][3] = pos[i]
    return m


def mat_to_quat(r):
    """rotation matrix (3x3 part, orthonormal) -> (x, y, z, w), w >= 0."""
    t = r[0][0] + r[1][1] + r[2][2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = ((r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, 0.25 * s)
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        s = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        q = (0.25 * s, (r[0][1] + r[1][0]) / s, (r[0][2] + r[2][0]) / s, (r[2][1] - r[1][2]) / s)
    elif r[1][1] > r[2][2]:
        s = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        q = ((r[0][1] + r[1][0]) / s, 0.25 * s, (r[1][2] + r[2][1]) / s, (r[0][2] - r[2][0]) / s)
    else:
        s = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
        q = ((r[0][2] + r[2][0]) / s, (r[1][2] + r[2][1]) / s, 0.25 * s, (r[1][0] - r[0][1]) / s)
    if q[3] < 0:
        q = tuple(-c for c in q)
    return q


def mat_decompose(m):
    """world matrix -> (pos, quat, scale). Mirrored matrices (det < 0) get a negative x scale. Shear is dropped."""
    pos = (m[0][3], m[1][3], m[2][3])
    cols = [[m[i][j] for i in range(3)] for j in range(3)]
    sc = [math.sqrt(sum(c * c for c in col)) for col in cols]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    if det < 0:
        sc[0] = -sc[0]
    r = [[0.0] * 3 for _ in range(3)]
    for j in range(3):
        d = sc[j] if sc[j] != 0 else 1.0
        for i in range(3):
            r[i][j] = m[i][j] / d
    return pos, mat_to_quat(r), tuple(sc)


def mat_apply(m, p):
    return tuple(sum(m[i][k] * p[k] for k in range(3)) + m[i][3] for i in range(3))


# ───────────────────────── shader mapping ─────────────────────────
def classify(shader_name, floats=None, keywords=(), queue=-1, has_emission=False):
    """-> (class, flags-bits) of a material. floats: {name: value}. Pure + deterministic; the unit tests pin it."""
    n = (shader_name or "").lower()
    floats = floats or {}
    kw = set(keywords or ())
    cls = None
    for sub, c in SHADER_RULES:
        if sub in n:
            cls = c
            break
    if cls in (CLASS_LIT, None):                                   # property based refinement (Standard _Mode, URP _Surface / _AlphaClip, keywords)
        mode = floats.get("_Mode")
        if "_ALPHATEST_ON" in kw or floats.get("_AlphaClip", 0) == 1 or mode == 1:
            cls = CLASS_CUTOUT
        elif "_ALPHABLEND_ON" in kw or "_ALPHAPREMULTIPLY_ON" in kw or floats.get("_Surface", 0) == 1 or (mode is not None and mode >= 2):
            cls = CLASS_TRANSPARENT
        elif queue >= 3000:
            cls = CLASS_TRANSPARENT
        elif 2450 <= queue < 3000 and cls is None:
            cls = CLASS_CUTOUT
        elif cls is None:
            cls = CLASS_LIT
    if cls == CLASS_LIT and has_emission:
        cls = CLASS_EMISSIVE
    flags = 0
    if floats.get("_Cull") == 0 or floats.get("_CullMode") == 0:
        flags |= F_DOUBLE
    if floats.get("_DstBlend") == 1 or "_ADDITIVE" in kw or "additive" in n:
        flags |= F_ADDITIVE
        if cls in (CLASS_LIT, CLASS_UNLIT, CLASS_CUTOUT):
            cls = CLASS_TRANSPARENT
    if "ps1" in n or "psx" in n:
        flags |= F_POINT                                           # retro shaders sample point filtered
    return cls, flags


# ───────────────────────── GUP1 writer / reader ─────────────────────────
def _pad4(b):
    return b + b"\0" * (-len(b) % 4)


def write_pack(sections):
    """sections: [(tag, bytes, count)] in order -> bytes. Deterministic (no timestamps)."""
    n = len(sections)
    out = bytearray(struct.pack("<4s7i", MAGIC, PACK_REV, KIND, n, HEADER, 0, 0, 0))
    out += b"\0" * (DIR_ENTRY * n)
    for i, (tag, data, count) in enumerate(sections):
        if len(tag) != 4:
            raise UnityGameError("bad tag " + tag)
        off = len(out)
        out += _pad4(bytes(data))
        struct.pack_into("<4s3i", out, HEADER + i * DIR_ENTRY, tag.encode("ascii"), off, len(data), count)
    if len(out) > MAX_PACK:
        raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap / --audio-budget-mb" % (len(out), MAX_PACK))
    return bytes(out)


def read_pack(b):
    """-> {tag: (bytes, count)}; raises UnityGameError on a bad header / directory (mirror of GsvrUnityPack.LHeaderOk)."""
    if len(b) < HEADER or b[:4] != MAGIC:
        raise UnityGameError("not a GUP1 pack")
    ver, kind, n, doff = struct.unpack_from("<4i", b, 4)
    if not MIN_PACK_REV <= ver <= PACK_REV or kind != KIND or not 1 <= n <= 64 or doff != HEADER or doff + DIR_ENTRY * n > len(b):
        raise UnityGameError("bad GUP1 header")
    out = {}
    for i in range(n):
        tag, off, size, count = struct.unpack_from("<4s3i", b, doff + i * DIR_ENTRY)
        if off < doff + DIR_ENTRY * n or off % 4 or size < 0 or off + size > len(b):
            raise UnityGameError("bad directory entry %d" % i)
        out[tag.decode("ascii")] = (b[off:off + size], count)
    return out


def pack_counts(secs):
    return {t: c for t, (d, c) in secs.items()}


def validate_pack(b):
    """full consistency check (sizes = counts, indices in range, node / material / texture references). Returns the section dict."""
    s = read_pack(b)
    for t in ("INDX", "STRS", "MESH", "SUBM", "VPOS", "VNRM", "VUV0", "IDX ", "MATS", "TEXI", "TEXD", "NODE", "NMAT", "BOXC", "LGHT", "AUDI", "AUDD"):
        if t not in s:
            raise UnityGameError("missing section " + t)
    nm, ns = s["MESH"][1], s["SUBM"][1]
    v, ix = s["VPOS"][1], s["IDX "][1]
    if len(s["VPOS"][0]) != v * 12 or len(s["VNRM"][0]) != v * 12 or len(s["VUV0"][0]) != v * 8 or len(s["IDX "][0]) != ix * 4:
        raise UnityGameError("vertex section size")
    if "VCOL" in s and len(s["VCOL"][0]) != v * 4:
        raise UnityGameError("VCOL size")
    for tag, w, cnt in (("MESH", MESH_W, nm), ("SUBM", 2, ns), ("MATS", MAT_W, s["MATS"][1]), ("TEXI", TEXI_W, s["TEXI"][1]), ("NODE", NODE_W, s["NODE"][1]),
                        ("AUDI", AUDI_W, s["AUDI"][1]), ("BOXC", BOXC_W, s["BOXC"][1]), ("LGHT", LGHT_W, s["LGHT"][1])):
        if len(s[tag][0]) != cnt * w * 4:
            raise UnityGameError(tag + " size")
    meshes = struct.unpack("<%di" % (nm * MESH_W), s["MESH"][0])
    subs = struct.unpack("<%di" % (ns * 2), s["SUBM"][0])
    idx = struct.unpack("<%di" % ix, s["IDX "][0])
    for i in range(nm):
        fv, vc, fi, ic, fs, sc, fl, _ = meshes[i * MESH_W:(i + 1) * MESH_W]
        if fv < 0 or vc < 0 or fv + vc > v or fi < 0 or ic < 0 or fi + ic > ix or fs < 0 or sc < 0 or fs + sc > ns:
            raise UnityGameError("mesh %d range" % i)
        for k in range(fs, fs + sc):
            a, c = subs[k * 2:k * 2 + 2]
            if a < 0 or c < 0 or c % 3 or a + c > ic:
                raise UnityGameError("mesh %d submesh range" % i)
        for t in idx[fi:fi + ic]:
            if not 0 <= t < vc:
                raise UnityGameError("mesh %d index out of range" % i)
    nmat, ntex, nstr = s["MATS"][1], s["TEXI"][1], s["STRS"][1]
    texd = len(s["TEXD"][0])
    ti = struct.unpack("<%di" % (ntex * TEXI_W), s["TEXI"][0])
    for i in range(ntex):
        w, h, mips, off, fmt, fl, nn, _ = ti[i * TEXI_W:(i + 1) * TEXI_W]
        if w < 1 or h < 1 or mips < 1 or fmt != 0 or off < 0 or off + tex_bytes(w, h, mips) > texd or not 0 <= nn < nstr:
            raise UnityGameError("texture %d" % i)
    mw = struct.unpack("<%di" % (nmat * MAT_W), s["MATS"][0])
    for i in range(nmat):
        m = mw[i * MAT_W:(i + 1) * MAT_W]
        if not (-1 <= m[0] < ntex and -1 <= m[1] < ntex and 0 <= m[2] <= CLASS_SKIP):
            raise UnityGameError("material %d" % i)
    nn_, nmatslots = s["NODE"][1], s["NMAT"][1]
    nw = struct.unpack("<%di" % (nn_ * NODE_W), s["NODE"][0])
    nmats = struct.unpack("<%di" % nmatslots, s["NMAT"][0])
    for i in range(nn_):
        n = nw[i * NODE_W:(i + 1) * NODE_W]
        if not (0 <= n[0] < nm and 0 <= n[1] and n[2] >= 0 and n[1] + n[2] <= nmatslots):
            raise UnityGameError("node %d" % i)
        for m in nmats[n[1]:n[1] + n[2]]:
            if not 0 <= m < nmat:
                raise UnityGameError("node %d material" % i)
    _validate_optional(s, nm, v, nn_, nw, ntex, nstr)
    aud = struct.unpack("<%di" % (s["AUDI"][1] * AUDI_W), s["AUDI"][0])
    for i in range(s["AUDI"][1]):
        sr, ch, fr, off = aud[i * AUDI_W:i * AUDI_W + 4]
        if sr < 1 or ch != 1 or fr < 0 or off < 0 or off + fr * 4 > len(s["AUDD"][0]):
            raise UnityGameError("audio %d" % i)
    return s


def _validate_optional(s, nm, v, nn_, nw, ntex, nstr):
    """PACK_REV 2 sections (VUV1 / LMAP / TEXT / FONT, lightmap + text references of meshes and nodes). Mirror of GsvrUnityPack.LValidate rules 11 / 12."""
    meshes = struct.unpack("<%di" % (nm * MESH_W), s["MESH"][0])
    if "VUV1" in s and len(s["VUV1"][0]) != v * 8:
        raise UnityGameError("VUV1 size")
    if "VUV1" not in s and any(meshes[i * MESH_W + 6] & 8 for i in range(nm)):
        raise UnityGameError("mesh flag uv1 without VUV1")
    nlm = s["LMAP"][1] if "LMAP" in s else 0
    if nlm:
        if len(s["LMAP"][0]) != nlm * LMAP_W * 4:
            raise UnityGameError("LMAP size")
        w = struct.unpack("<%di" % (nlm * LMAP_W), s["LMAP"][0])
        f = struct.unpack("<%df" % (nlm * LMAP_W), s["LMAP"][0])
        for i in range(nlm):
            a, b, c = w[i * LMAP_W:i * LMAP_W + 3]
            if not (0 <= a < ntex and -1 <= b < ntex and -1 <= c < ntex) or not 0.0 < f[i * LMAP_W + 3] < 1e6:
                raise UnityGameError("lightmap %d" % i)
    for i in range(nn_):
        lm = nw[i * NODE_W + 5]
        if not 0 <= lm <= nlm:
            raise UnityGameError("node %d lightmap" % i)
    nfont = s["FONT"][1] if "FONT" in s else 0
    if nfont:
        if len(s["FONT"][0]) != nfont * FONT_W * 4:
            raise UnityGameError("FONT size")
        w = struct.unpack("<%di" % (nfont * FONT_W), s["FONT"][0])
        for i in range(nfont):
            r = w[i * FONT_W:(i + 1) * FONT_W]
            if not (0 <= r[0] < ntex and r[1] > 0 and r[2] > 0 and 0 <= r[5] < nstr):
                raise UnityGameError("font %d" % i)
    ntx = s["TEXT"][1] if "TEXT" in s else 0
    if ntx:
        if len(s["TEXT"][0]) != ntx * TEXT_W * 4:
            raise UnityGameError("TEXT size")
        w = struct.unpack("<%di" % (ntx * TEXT_W), s["TEXT"][0])
        f = struct.unpack("<%df" % (ntx * TEXT_W), s["TEXT"][0])
        for i in range(ntx):
            r = w[i * TEXT_W:(i + 1) * TEXT_W]
            fl = f[i * TEXT_W:(i + 1) * TEXT_W]
            if not (0 <= r[0] < nstr and 0 <= r[1] < nstr and -1 <= r[21] < nfont and 0 <= r[22] < nstr and 0 <= r[7] < 16):
                raise UnityGameError("text %d" % i)
            if not all(math.isfinite(x) for x in fl[2:7] + fl[9:21]) or not 0.0 <= fl[2] < 1e5:
                raise UnityGameError("text %d values" % i)


def tex_bytes(w, h, mips):
    t = 0
    for _ in range(mips):
        t += w * h * 4
        w, h = max(1, w // 2), max(1, h // 2)
    return t


# ───────────────────────── pack builder (collects, dedups, writes) ─────────────────────────
class PackBuilder:
    """Collects meshes / materials / textures / nodes with first-use indices (deterministic) and writes the GUP1 bytes."""

    def __init__(self):
        self.names, self._name_ix = [], {}
        self.mesh_keys, self.meshes = {}, []          # key -> index; mesh = dict(v, n, uv, col, subs=[[tri indices]])
        self.mat_keys, self.mats = {}, []
        self.tex_keys, self.texs = {}, []             # tex = dict(w,h,mips,flags,name,data)
        self.nodes, self.nmat = [], []
        self.boxes, self.lights, self.audio = [], [], []
        self.lm_keys, self.lightmaps = {}, []        # lightmap = dict(tex, dir, mask, range)
        self.texts, self.fonts, self.font_keys = [], [], {}
        self.prof = None                              # optional PROF section: utf-8 JSON (see build_profile / docs/unity_game_converter_MODULE.md)

    def name(self, s):
        s = (s or "").replace("\n", " ")
        if s not in self._name_ix:
            self._name_ix[s] = len(self.names)
            self.names.append(s)
        return self._name_ix[s]

    def add_mesh(self, key, build):
        if key not in self.mesh_keys:
            m = build()
            if m is None:
                self.mesh_keys[key] = -1
            else:
                self.mesh_keys[key] = len(self.meshes)
                self.meshes.append(m)
        return self.mesh_keys[key]

    def add_material(self, key, build):
        if key not in self.mat_keys:
            self.mat_keys[key] = len(self.mats)
            self.mats.append(None)
            self.mats[-1] = build()
        return self.mat_keys[key]

    def add_texture(self, key, build):
        if key not in self.tex_keys:
            t = build()
            if t is None:
                self.tex_keys[key] = -1
            else:
                self.tex_keys[key] = len(self.texs)
                self.texs.append(t)
        return self.tex_keys[key]

    def add_node(self, mesh, mats, name, pos, quat, scale, flags=0, lm=None):
        """lm = (lightmap index, (scale x, scale y, offset x, offset y)) or None. Marks the mesh as lightmapped (its UV1 is then written)."""
        self.nodes.append((mesh, len(self.nmat), len(mats), flags, self.name(name), pos, quat, scale, lm))
        self.nmat.extend(mats)
        if lm is not None:
            self.meshes[mesh]["lm"] = True

    def add_lightmap(self, key, build):
        """build() -> dict(tex=<TEXI index>, dir=-1, mask=-1, range=f) or None -> index or -1."""
        if key not in self.lm_keys:
            r = build()
            if r is None:
                self.lm_keys[key] = -1
            else:
                self.lm_keys[key] = len(self.lightmaps)
                self.lightmaps.append(r)
        return self.lm_keys[key]

    def text_string(self, s):
        return self.name(str(s).replace("\r\n", NEWLINE).replace("\n", NEWLINE).replace("\r", NEWLINE))

    def add_font(self, key, build):
        if key not in self.font_keys:
            r = build()
            if r is None:
                self.font_keys[key] = -1
            else:
                self.font_keys[key] = len(self.fonts)
                self.fonts.append(r)
        return self.font_keys[key]

    def add_text(self, path, text, size, color, align, flags, pos, quat, scale, rect, font, name):
        self.texts.append((self.name(path), self.text_string(text), size, tuple(color), align, flags, tuple(pos), tuple(quat), tuple(scale), tuple(rect), font, self.name(name)))

    def build(self, meta):
        vpos, vnrm, vuv, vcol, idx = bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
        mesh_w, sub_w = [], []
        v0 = i0 = 0
        any_col = any(m["col"] for m in self.meshes)
        any_uv1 = any(m.get("lm") and m.get("uv1") for m in self.meshes)
        vuv1 = bytearray()
        mn, mx = [1e30] * 3, [-1e30] * 3
        for m in self.meshes:
            vc = len(m["v"])
            use_uv1 = bool(m.get("lm") and m.get("uv1"))
            fl = (1 if m["n"] else 0) | (2 if m["uv"] else 0) | (4 if m["col"] else 0) | (8 if use_uv1 else 0)
            ic = sum(len(t) for t in m["subs"])
            mesh_w += [v0, vc, i0, ic, len(sub_w) // 2, len(m["subs"]), fl, 0]
            at = 0
            for t in m["subs"]:
                sub_w += [at, len(t)]
                at += len(t)
            for k in range(vc):
                vpos += struct.pack("<3f", *m["v"][k])
                vnrm += struct.pack("<3f", *(m["n"][k] if m["n"] else (0.0, 0.0, 0.0)))
                vuv += struct.pack("<2f", *(m["uv"][k] if m["uv"] else (0.0, 0.0)))
                if any_col:
                    vcol += bytes(m["col"][k]) if m["col"] else b"\xff\xff\xff\xff"
                if any_uv1:
                    vuv1 += struct.pack("<2f", *(m["uv1"][k] if use_uv1 else (0.0, 0.0)))
            for t in m["subs"]:
                idx += struct.pack("<%di" % len(t), *t)
            v0 += vc
            i0 += ic
        mats = bytearray()
        for m in self.mats:
            mats += struct.pack("<4i4f3ff4f3i5i", m["tex"], m["emtex"], m["cls"], m["flags"], *m["color"], *m["emis"], m["cutoff"], *m["st"],
                                m["shader"], m["name"], m["queue"], 0, 0, 0, 0, 0)
        texi, texd = bytearray(), bytearray()
        for t in self.texs:
            texi += struct.pack("<8i", t["w"], t["h"], t["mips"], len(texd), 0, t["flags"], t["name"], 0)
            texd += t["data"]
        nodes = bytearray()
        for (mesh, ms, mc, fl, nm, pos, q, sc, lm) in self.nodes:
            lmi, lst = (lm[0] + 1, lm[1]) if lm is not None and self.meshes[mesh].get("uv1") else (0, (0.0, 0.0, 0.0, 0.0))
            nodes += struct.pack("<6i3f4f3f4f", mesh, ms, mc, fl, nm, lmi, *pos, *q, *sc, *lst)
            for i in range(3):
                mn[i], mx[i] = min(mn[i], pos[i]), max(mx[i], pos[i])
        nmat = struct.pack("<%di" % len(self.nmat), *self.nmat)
        boxc = b"".join(struct.pack("<16f", *b) for b in self.boxes)
        lght = b"".join(struct.pack("<16f", *l) for l in self.lights)
        audi, audd = bytearray(), bytearray()
        for a in self.audio:
            audi += struct.pack("<8i", a["rate"], 1, len(a["pcm"]) // 4, len(audd), a["name"], 0, 0, 0)
            audd += a["pcm"]
        if not self.nodes:
            mn, mx = [0.0] * 3, [0.0] * 3
        meta = dict(meta)
        meta.update(rev=REV, bounds=[round(x, 3) for x in mn + mx],
                    counts=dict(nodes=len(self.nodes), meshes=len(self.meshes), materials=len(self.mats), textures=len(self.texs), vertices=v0,
                                indices=i0, boxes=len(self.boxes), lights=len(self.lights), audio=len(self.audio)))
        for k, n in (("lightmaps", len(self.lightmaps)), ("texts", len(self.texts)), ("fonts", len(self.fonts))):
            if n:
                meta["counts"][k] = n
        indx = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
        strs = "\n".join(self.names).encode("utf-8")
        secs = [("INDX", indx, len(indx)), ("STRS", strs, len(self.names)), ("MESH", struct.pack("<%di" % len(mesh_w), *mesh_w), len(self.meshes)),
                ("SUBM", struct.pack("<%di" % len(sub_w), *sub_w), len(sub_w) // 2), ("VPOS", vpos, v0), ("VNRM", vnrm, v0), ("VUV0", vuv, v0)]
        if any_col:
            secs.append(("VCOL", vcol, v0))
        if any_uv1:
            secs.append(("VUV1", vuv1, v0))
        secs += [("IDX ", idx, i0), ("MATS", mats, len(self.mats)), ("TEXI", texi, len(self.texs)), ("TEXD", texd, len(texd)), ("NODE", nodes, len(self.nodes)),
                 ("NMAT", nmat, len(self.nmat)), ("BOXC", boxc, len(self.boxes)), ("LGHT", lght, len(self.lights)), ("AUDI", audi, len(self.audio)),
                 ("AUDD", audd, len(audd))]
        if self.lightmaps:
            secs.append(("LMAP", b"".join(struct.pack("<3if", l["tex"], l.get("dir", -1), l.get("mask", -1), l["range"]) for l in self.lightmaps), len(self.lightmaps)))
        if self.fonts:
            secs.append(("FONT", b"".join(struct.pack("<8i", f["tex"], f["w"], f["h"], f["point"], f["padding"], f["name"], f["flags"], 0) for f in self.fonts), len(self.fonts)))
        if self.texts:
            tx = bytearray()
            for (path, text, size, col, align, fl, pos, q, sc, rect, font, nm) in self.texts:
                tx += struct.pack("<2i1f4f2i3f4f3f2f3i", path, text, size, *col, align, fl, *pos, *q, *sc, *rect, font, nm, 0)
            secs.append(("TEXT", bytes(tx), len(self.texts)))
        if self.prof:
            secs.append(("PROF", self.prof, 1))
        return write_pack(secs)


def make_material(tex=-1, emtex=-1, cls=CLASS_LIT, flags=0, color=(1, 1, 1, 1), emis=(0, 0, 0), cutoff=0.5, st=(1, 1, 0, 0), shader=0, name=0, queue=-1):
    return dict(tex=tex, emtex=emtex, cls=cls, flags=flags, color=tuple(color), emis=tuple(emis), cutoff=cutoff, st=tuple(st), shader=shader, name=name, queue=queue)


# ───────────────────────── built-in primitives (generated, no Unity data) ─────────────────────────
def _orient(v, n, tris):
    """flip every triangle whose (e1 x e2) points against its vertex normals: Unity's front face has cross(e1, e2) along the normal."""
    out = []
    for i in range(0, len(tris), 3):
        a, b, c = tris[i:i + 3]
        e1 = tuple(v[b][k] - v[a][k] for k in range(3))
        e2 = tuple(v[c][k] - v[a][k] for k in range(3))
        cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        nn = tuple(n[a][k] + n[b][k] + n[c][k] for k in range(3))
        out += [a, b, c] if sum(cr[k] * nn[k] for k in range(3)) >= 0 else [a, c, b]
    return out


def primitive_mesh(kind):
    """-> mesh dict (v, n, uv, col, subs) of a Unity default mesh (cube 1, quad 1, plane 10x10, sphere d=1, cylinder d=1 h=2, capsule d=1 h=2),
    generated here (no Unity data); the winding is checked against the normals."""
    v, n, uv, tris = [], [], [], []
    if kind == "Cube":
        faces = (((0, 0, -1), (1, 0, 0), (0, 1, 0)), ((0, 0, 1), (-1, 0, 0), (0, 1, 0)), ((1, 0, 0), (0, 0, 1), (0, 1, 0)),
                 ((-1, 0, 0), (0, 0, -1), (0, 1, 0)), ((0, 1, 0), (1, 0, 0), (0, 0, 1)), ((0, -1, 0), (1, 0, 0), (0, 0, -1)))
        for nr, a, b in faces:
            base = len(v)
            for (s, t) in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                v.append(tuple(0.5 * nr[i] + 0.5 * s * a[i] + 0.5 * t * b[i] for i in range(3)))
                n.append(nr)
                uv.append(((s + 1) / 2, (t + 1) / 2))
            tris += [base, base + 1, base + 2, base, base + 2, base + 3]
    elif kind in ("Quad", "Plane"):
        h = 0.5 if kind == "Quad" else 5.0
        pts = ((-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0)) if kind == "Quad" else ((-h, 0, -h), (h, 0, -h), (h, 0, h), (-h, 0, h))
        nr = (0, 0, -1) if kind == "Quad" else (0, 1, 0)
        for p, u in zip(pts, ((0, 0), (1, 0), (1, 1), (0, 1))):
            v.append(p); n.append(nr); uv.append(u)
        tris = [0, 1, 2, 0, 2, 3]
    elif kind in ("Sphere", "Capsule"):
        seg, rings = 16, 8
        half = 0.5 if kind == "Capsule" else 0.0
        for i in range(rings + 1):
            a = math.pi * i / rings
            for s in range(seg + 1):
                t = 2 * math.pi * s / seg
                nx, ny, nz = math.cos(t) * math.sin(a), math.cos(a), math.sin(t) * math.sin(a)
                v.append((nx * 0.5, ny * 0.5 + (half if i <= rings // 2 else -half), nz * 0.5))
                n.append((nx, ny, nz))
                uv.append((s / seg, 1 - i / rings))
        for i in range(rings):
            for s in range(seg):
                a, b = i * (seg + 1) + s, (i + 1) * (seg + 1) + s
                tris += [a, a + 1, b, a + 1, b + 1, b]
    elif kind == "Cylinder":
        seg = 16
        for y, ny in ((1.0, 0.0), (-1.0, 0.0)):
            for s in range(seg + 1):
                t = 2 * math.pi * s / seg
                v.append((math.cos(t) * 0.5, y, math.sin(t) * 0.5)); n.append((math.cos(t), 0.0, math.sin(t))); uv.append((s / seg, 1.0 if y > 0 else 0.0))
        for s in range(seg):
            tris += [s, s + 1, seg + 1 + s, s + 1, seg + 2 + s, seg + 1 + s]
        for y, ny in ((1.0, 1.0), (-1.0, -1.0)):
            c = len(v)
            v.append((0.0, y, 0.0)); n.append((0.0, ny, 0.0)); uv.append((0.5, 0.5))
            for s in range(seg + 1):
                t = 2 * math.pi * s / seg
                v.append((math.cos(t) * 0.5, y, math.sin(t) * 0.5)); n.append((0.0, ny, 0.0)); uv.append((0.5 + 0.5 * math.cos(t), 0.5 + 0.5 * math.sin(t)))
            for s in range(seg):
                tris += [c, c + 1 + s, c + 2 + s]
    else:
        return None
    return dict(v=v, n=n, uv=uv, col=None, subs=[_orient(v, n, tris)])


# ───────────────────────── Unity side (UnityPy, lazy) ─────────────────────────
def _unitypy():
    try:
        import UnityPy
    except ImportError as e:
        raise UnityGameError("UnityPy is required for real Unity data (pip install UnityPy): %s" % e)
    return UnityPy


def data_files(data_dir):
    """file names of the Unity data folder that can hold serialized data (levelN, *.assets, globalgamemanagers, resources)."""
    out = []
    for f in sorted(os.listdir(data_dir)):
        p = os.path.join(data_dir, f)
        if os.path.isfile(p) and (f.startswith("level") and f[5:].isdigit() or f.endswith(".assets") or f in ("globalgamemanagers", "unity default resources")):
            out.append(f)
    return out


def scene_names(data_dir):
    """build-settings scene names by build index (list, '' where unknown)."""
    UnityPy = _unitypy()
    p = os.path.join(data_dir, "globalgamemanagers")
    if not os.path.isfile(p):
        return []
    env = UnityPy.load(p)
    for o in env.objects:
        if o.type.name == "BuildSettings":
            try:
                return [os.path.splitext(os.path.basename(s))[0] for s in o.read().scenes]
            except Exception:                                  # noqa: BLE001
                return []
    return []


def inventory(data_dir):
    """scenes (levelN) with object counts + asset file list; cheap enough to run in the companion for the world's status text."""
    UnityPy = _unitypy()
    names = scene_names(data_dir)
    inv = {"data_dir": os.path.basename(os.path.normpath(data_dir)), "scenes": [], "assets": []}
    for f in data_files(data_dir):
        p = os.path.join(data_dir, f)
        if f.startswith("level"):
            env = UnityPy.load(p)
            cnt = {}
            for o in env.objects:
                cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
            ix = int(f[5:])
            inv["unity"] = str(env.objects[0].assets_file.unity_version) if env.objects else ""
            inv["scenes"].append(dict(file=f, index=ix, name=names[ix] if ix < len(names) else "", objects=sum(cnt.values()),
                                      gameobjects=cnt.get("GameObject", 0), meshrenderers=cnt.get("MeshRenderer", 0), meshfilters=cnt.get("MeshFilter", 0),
                                      skinned=cnt.get("SkinnedMeshRenderer", 0), colliders=sum(v for k, v in cnt.items() if k.endswith("Collider")),
                                      lights=cnt.get("Light", 0), particles=cnt.get("ParticleSystem", 0), canvases=cnt.get("Canvas", 0)))
        else:
            env = UnityPy.load(p)
            cnt = {}
            for o in env.objects:
                cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
            inv["assets"].append(dict(file=f, size=os.path.getsize(p), meshes=cnt.get("Mesh", 0), textures=cnt.get("Texture2D", 0),
                                      materials=cnt.get("Material", 0), shaders=cnt.get("Shader", 0), audio=cnt.get("AudioClip", 0)))
    inv["scenes"].sort(key=lambda s: s["index"])
    return inv


def pick_scene(inv):
    """the main gameplay scene: the level with the most mesh renderers (menus / loading scenes are UI only)."""
    sc = [s for s in inv["scenes"] if s["meshrenderers"] > 0]
    if not sc:
        raise UnityGameError("no scene with mesh renderers")
    return max(sc, key=lambda s: (s["meshrenderers"], s["gameobjects"], -s["index"]))["file"]


def input_files(data_dir, scene_file):
    """files the export reads (scene + all asset files + their .resS / .resource streams) -> [(name, size)]; cache key input."""
    out = []
    for f in sorted(os.listdir(data_dir)):
        p = os.path.join(data_dir, f)
        if not os.path.isfile(p):
            continue
        if f == scene_file or f.endswith((".assets", ".resS", ".resource")) or f in ("globalgamemanagers", "unity default resources"):
            out.append((f, os.path.getsize(p)))
    return out


def cache_key(data_dir, scene_file, opts):
    """converter rev + sha1 over the input files' content + options -> short hex (deterministic)."""
    h = hashlib.sha1()
    h.update(("%s|%s|%s" % (REV, scene_file, json.dumps(opts, sort_keys=True))).encode())
    for f, size in input_files(data_dir, scene_file):
        h.update(("%s:%d:" % (f, size)).encode())
        with open(os.path.join(data_dir, f), "rb") as fh:
            while True:
                b = fh.read(1 << 20)
                if not b:
                    break
                h.update(b)
    return h.hexdigest()[:16]


def _ptr_key(ptr):
    """(asset file name, path id) of a PPtr, or None."""
    if not ptr or not getattr(ptr, "path_id", 0):
        return None
    try:
        o = ptr.deref()
        return (os.path.basename(o.assets_file.name), o.path_id)
    except Exception:                                          # noqa: BLE001
        return ("?%d" % getattr(ptr, "file_id", 0), ptr.path_id)


def _mesh_from_unity(mesh_obj):
    from UnityPy.helpers.MeshHelper import MeshHandler
    h = MeshHandler(mesh_obj)
    h.process()
    if not h.m_Vertices:
        return None
    v = [tuple(float(c) for c in p[:3]) for p in h.m_Vertices]
    n = [tuple(float(c) for c in p[:3]) for p in h.m_Normals] if h.m_Normals and len(h.m_Normals) == len(v) else None
    uv = [tuple(float(c) for c in p[:2]) for p in h.m_UV0] if h.m_UV0 and len(h.m_UV0) == len(v) else None
    uv1 = [tuple(float(c) for c in p[:2]) for p in h.m_UV1] if getattr(h, "m_UV1", None) and len(h.m_UV1) == len(v) else None
    col = [tuple(int(max(0, min(255, round(c if c > 1.0 or isinstance(c, int) else c * 255)))) for c in p[:4]) for p in h.m_Colors] \
        if h.m_Colors and len(h.m_Colors) == len(v) else None
    subs = [[int(i) for tri in sub for i in tri] for sub in h.get_triangles()]
    if not subs or not any(subs):
        return None
    return dict(v=v, n=n, uv=uv, col=col, subs=subs, uv1=uv1)


def _decode_texture(tex_obj, cap, flags_default=0, with_mips=True):
    """Texture2D -> dict(w, h, mips, flags, data) (RGBA32, rows bottom-up, box-filtered mip chain) or None."""
    from PIL import Image
    try:
        img = tex_obj.image
    except Exception:                                          # noqa: BLE001
        return None
    if img is None or img.width < 1 or img.height < 1:
        return None
    img = img.convert("RGBA")
    if max(img.size) > cap:
        k = cap / max(img.size)
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.BOX)
    img = img.transpose(Image.FLIP_TOP_BOTTOM)                 # UnityPy returns top-down, Texture2D raw data is bottom-up
    w, h = img.size
    has_alpha = img.getchannel("A").getextrema()[0] < 255
    data = bytearray(img.tobytes())
    mips, cur = 1, img
    point = bool(getattr(tex_obj, "m_TextureSettings", None) and tex_obj.m_TextureSettings.m_FilterMode == 0) or bool(flags_default & 4)
    while (cur.width > 1 or cur.height > 1) and not point and with_mips:             # point filtered (pixel art / retro) textures keep one level: no blur, 25 % smaller
        cur = cur.resize((max(1, cur.width // 2), max(1, cur.height // 2)), Image.BOX)
        data += cur.tobytes()
        mips += 1
    fl = (1 if has_alpha else 0) | (2 if getattr(tex_obj, "m_TextureSettings", None) and tex_obj.m_TextureSettings.m_WrapU == 1 else 0) \
        | (4 if getattr(tex_obj, "m_TextureSettings", None) and tex_obj.m_TextureSettings.m_FilterMode == 0 else 0)
    return dict(w=w, h=h, mips=mips, flags=fl | flags_default, data=bytes(data))


def _decode_audio(clip, rate_cap):
    """AudioClip -> dict(rate, pcm int16 mono) or None (needs fmod_toolkit)."""
    import io, wave, array
    try:
        samples = clip.samples
    except Exception:                                          # noqa: BLE001
        return None
    if not samples:
        return None
    wav = samples[sorted(samples)[0]]
    try:
        with wave.open(io.BytesIO(wav)) as w:
            ch, sw, sr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(nf)
    except Exception:                                          # noqa: BLE001
        return None
    if sw != 2 or ch < 1:
        return None
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    mono = [int(sum(a[i:i + ch]) / ch) for i in range(0, len(a) - ch + 1, ch)] if ch > 1 else list(a)
    step = max(1, sr // rate_cap)
    if step > 1:
        mono = [int(sum(mono[i:i + step]) / len(mono[i:i + step])) for i in range(0, len(mono), step)]
        sr //= step
    return dict(rate=sr, pcm=struct.pack("<%df" % len(mono), *[x / 32768.0 for x in mono]))


# ───────────────────────── baked lightmaps (decode to 8 bit sRGB x RANGE) ─────────────────────────
# Unity stores baked light in one of: RGBM (8 bit, alpha = multiplier, 34.49 * a^2.2 * linear rgb: PC "normal quality" on old / mobile targets), dLDR (double LDR:
# 4.59 * linear rgb, alpha 255), or real HDR (BC6H, RGBAHalf, RGBAFloat, RGB9e5: PC default "normal / high quality"). UnityPy hands every format back as clamped 8 bit
# except that its half / float readers are wrong for HDR, so half / float / RGB9e5 are read from the raw bytes here; BC6H goes through Pillow and is therefore CLAMPED to
# 0..1 (documented limitation: baked light above 1.0 is lost; MODULE note). All decoders return top-down linear floats (rgb), encode_lightmap() stores them as
# sRGB 8 bit / RANGE so the loader's texture (sRGB sampled) gives linear light again and the shader multiplies by RANGE.
LM_FMT_HALF, LM_FMT_FLOAT, LM_FMT_E5, LM_FMT_BC6H = 17, 20, 22, 24
RGBM_K, DLDR_K = 34.493242, 4.594794                 # 5^2.2, 2^2.2 (linear colour space; the gamma space decode is the same product up to the sRGB / 2.2 curve difference)


def _srgb_to_lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _lin_to_srgb8(v):
    v = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
    return int(round(255.0 * (v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)))


_LIN = [_srgb_to_lin(i) for i in range(256)]
_A22 = [(i / 255.0) ** 2.2 for i in range(256)]
_ENC = [_lin_to_srgb8(i / 4095.0) for i in range(4096)]


def lm_detect_encoding(rgba_bytes):
    """'dldr' when the alpha channel is (almost) all 255 (double LDR never writes alpha), else 'rgbm'."""
    a = rgba_bytes[3::4]
    return "dldr" if not a or min(a) >= 250 else "rgbm"


def lm_decode_8bit(rgba_bytes, enc):
    """RGBA8 (top-down) -> array('f') of linear r, g, b per pixel. enc: 'rgbm' | 'dldr' | 'hdr8' (a value already in linear 0..1, e.g. BC6H through Pillow)."""
    import array
    n = len(rgba_bytes) // 4
    out = array.array("f", bytes(12 * n))
    if enc == "rgbm":
        for i in range(n):
            m = RGBM_K * _A22[rgba_bytes[4 * i + 3]]
            out[3 * i] = m * _LIN[rgba_bytes[4 * i]]
            out[3 * i + 1] = m * _LIN[rgba_bytes[4 * i + 1]]
            out[3 * i + 2] = m * _LIN[rgba_bytes[4 * i + 2]]
    elif enc == "dldr":
        for i in range(n):
            out[3 * i] = DLDR_K * _LIN[rgba_bytes[4 * i]]
            out[3 * i + 1] = DLDR_K * _LIN[rgba_bytes[4 * i + 1]]
            out[3 * i + 2] = DLDR_K * _LIN[rgba_bytes[4 * i + 2]]
    elif enc == "hdr8":
        for i in range(n):
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = rgba_bytes[4 * i] / 255.0, rgba_bytes[4 * i + 1] / 255.0, rgba_bytes[4 * i + 2] / 255.0
    else:
        raise UnityGameError("lightmap encoding " + str(enc))
    return out


def lm_decode_raw_hdr(data, w, h, fmt):
    """RGBAHalf / RGBAFloat / RGB9e5Float raw bytes (Unity row order = bottom-up) -> top-down array('f') linear rgb."""
    import array
    n = w * h
    out = array.array("f", bytes(12 * n))
    if fmt == LM_FMT_HALF:
        v = struct.unpack("<%de" % (4 * n), data[:8 * n])
        for i in range(n):
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = v[4 * i], v[4 * i + 1], v[4 * i + 2]
    elif fmt == LM_FMT_FLOAT:
        v = struct.unpack("<%df" % (4 * n), data[:16 * n])
        for i in range(n):
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = v[4 * i], v[4 * i + 1], v[4 * i + 2]
    elif fmt == LM_FMT_E5:
        for i, (e,) in enumerate(struct.iter_unpack("<I", data[:4 * n])):
            sc = 2.0 ** ((e >> 27) - 24)
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = (e & 0x1FF) * sc, ((e >> 9) & 0x1FF) * sc, ((e >> 18) & 0x1FF) * sc
    else:
        raise UnityGameError("hdr format %s" % fmt)
    rows = [out[3 * w * y:3 * w * (y + 1)] for y in range(h)]            # bottom-up -> top-down
    res = array.array("f")
    for r in reversed(rows):
        res.extend(r)
    return res


def lm_range(lin):
    """RANGE of one lightmap: 99.9th percentile of the brightest channel (sampled), at least 1.0, at most 64."""
    mx = sorted(max(lin[i], lin[i + 1], lin[i + 2]) for i in range(0, len(lin) - 2, 3 * max(1, len(lin) // 3 // 200000))) or [0.0]
    return max(1.0, min(64.0, mx[min(len(mx) - 1, int(len(mx) * 0.999))]))


def lm_encode(lin, w, h, rng, cap):
    """linear floats (top-down) -> dict(w, h, data RGBA8 bottom-up sRGB of light / rng), box-downscaled to cap."""
    from PIL import Image
    inv = 4095.0 / rng
    buf = bytearray(4 * w * h)
    for i in range(w * h):
        r, g, b = lin[3 * i], lin[3 * i + 1], lin[3 * i + 2]
        buf[4 * i] = _ENC[min(4095, int(r * inv + 0.5)) if r > 0 else 0]
        buf[4 * i + 1] = _ENC[min(4095, int(g * inv + 0.5)) if g > 0 else 0]
        buf[4 * i + 2] = _ENC[min(4095, int(b * inv + 0.5)) if b > 0 else 0]
        buf[4 * i + 3] = 255
    img = Image.frombytes("RGBA", (w, h), bytes(buf))
    if max(img.size) > cap:
        k = cap / max(img.size)
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.BOX)
    img = img.transpose(Image.FLIP_TOP_BOTTOM)
    return dict(w=img.width, h=img.height, data=img.tobytes())


def _decode_lightmap(tex_obj, cap, encoding="auto"):
    """Texture2D lightmap -> dict(w, h, mips=1, flags, data, range, encoding) or None."""
    try:
        fmt = int(getattr(tex_obj.m_TextureFormat, "value", tex_obj.m_TextureFormat))
        if fmt in (LM_FMT_HALF, LM_FMT_FLOAT, LM_FMT_E5):
            w, h = tex_obj.m_Width, tex_obj.m_Height
            lin = lm_decode_raw_hdr(bytes(tex_obj.image_data), w, h, fmt)
            enc = "hdr"
        else:
            img = tex_obj.image.convert("RGBA")
            w, h = img.size
            raw = img.tobytes()
            enc = ("hdr8" if fmt == LM_FMT_BC6H else lm_detect_encoding(raw)) if encoding == "auto" else encoding
            lin = lm_decode_8bit(raw, enc)
    except Exception:                                          # noqa: BLE001
        return None
    rng = lm_range(lin)
    r = lm_encode(lin, w, h, rng, cap)
    return dict(w=r["w"], h=r["h"], mips=1, flags=2 | TEXI_LIGHTMAP, data=r["data"], range=rng, encoding=enc)


# ───────────────────────── text (TextMeshPro 3D / UGUI, legacy UI.Text) ─────────────────────────
TEXT_KINDS = {("TMPro", "TextMeshPro"): "tmp3d", ("TMPro", "TextMeshProUGUI"): "tmpui", ("UnityEngine.UI", "Text"): "ugui"}
TMP_H = {1: 0, 2: 1, 4: 2, 8: 3, 16: 0, 32: 1}                  # HorizontalAlignmentOptions flags -> h (left centre right justified; flush -> left, geometry -> centre)
TMP_V = {256: 0, 512: 1, 1024: 2, 2048: 3, 4096: 1, 8192: 0}    # VerticalAlignmentOptions flags -> v (top middle bottom baseline; geometry -> middle, capline -> top)
UI_FONT_FACTOR = 10.0                                           # UGUI glyph size s == 3D TextMeshPro size s * 10 (TMP: m_fontScale * 0.1 unless orthographic)


def _text_generator(data_dir, unity_version):
    """UnityPy TypeTreeGenerator for the game's MonoBehaviour types (Mono: Managed/*.dll, IL2CPP: GameAssembly + metadata) or None (not installed / failed)."""
    try:
        from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
        g = TypeTreeGenerator(str(unity_version))
        if os.path.isdir(os.path.join(data_dir, "Managed")):
            g.load_local_dll_folder(os.path.join(data_dir, "Managed"))
        else:
            g.load_local_game(os.path.dirname(os.path.normpath(data_dir)))
        return g
    except Exception:                                          # noqa: BLE001
        return None


def _mono_typetree(o, gen, asm, ns, cls):
    return o.read_typetree(gen.get_nodes_up(asm, (ns + "." + cls) if ns else cls))


def _color4(c, default=(1.0, 1.0, 1.0, 1.0)):
    try:
        return (float(c["r"]), float(c["g"]), float(c["b"]), float(c["a"]))
    except Exception:                                          # noqa: BLE001
        return default


def text_fields(kind, t):
    """serialized TMP / UI.Text typetree dict -> dict(text, size, color, h, v, wrap, auto, rich, bold, italic, font_ptr); size in TextMeshPro 3D points."""
    if kind == "ugui":
        fd = t.get("m_FontData", {})
        al = int(fd.get("m_Alignment", 0))
        return dict(text=str(t.get("m_Text", "")), size=float(fd.get("m_FontSize", 14)) * UI_FONT_FACTOR, color=_color4(t.get("m_Color")), h=al % 3, v=min(2, al // 3),
                    wrap=int(fd.get("m_HorizontalOverflow", 0)) == 0, auto=bool(fd.get("m_BestFit", 0)), rich=bool(fd.get("m_RichText", 1)),
                    bold=int(fd.get("m_FontStyle", 0)) in (1, 3), italic=int(fd.get("m_FontStyle", 0)) in (2, 3), font_ptr=None)
    size = float(t.get("m_fontSize", 36))
    auto = bool(t.get("m_enableAutoSizing", 0))
    if auto and float(t.get("m_fontSizeMax", 0)) > 0:
        size = float(t["m_fontSizeMax"])                    # auto size shrinks from the maximum only when the text does not fit: the maximum is the better guess
    if kind == "tmpui":
        size *= UI_FONT_FACTOR
    ha, va = t.get("m_HorizontalAlignment"), t.get("m_VerticalAlignment")
    if ha is None:                                          # TMP 1.x / 2.x: one m_textAlignment bit field
        ta = int(t.get("m_textAlignment", 257))
        ha, va = ta & 0xFF, ta & 0xFF00
    wrap = bool(t.get("m_TextWrappingMode", t.get("m_enableWordWrapping", 0)))
    st = int(t.get("m_fontStyle", 0))
    return dict(text=str(t.get("m_text", "")), size=size, color=_color4(t.get("m_fontColor")), h=TMP_H.get(int(ha), 0), v=TMP_V.get(int(va), 0), wrap=wrap,
                auto=auto, rich=bool(t.get("m_isRichText", 1)), bold=bool(st & 1), italic=bool(st & 2), font_ptr=t.get("m_fontAsset"))


def text_anchor_local(h, v, w, hgt, pivot):
    """local position of the alignment anchor of a w x hgt rect with the given pivot (rect space: x right, y up, pivot = origin)."""
    fx = {0: 0.0, 1: 0.5, 2: 1.0, 3: 0.0}[h]
    fy = {0: 1.0, 1: 0.5, 2: 0.0, 3: 0.0}[v]
    return ((fx - pivot[0]) * w, (fy - pivot[1]) * hgt, 0.0)


def _font_atlas(o, tree, gen, cap, pb, rep):
    """index into pb.fonts of the TMP_FontAsset a text uses (atlas texture only) or -1. Seam for the tests."""
    ptr = tree.get("font_ptr") if isinstance(tree, dict) else None
    if not ptr or not ptr.get("m_PathID") or cap <= 0 or gen is None:
        return -1
    try:
        from UnityPy.classes import PPtr
        fo = PPtr(m_FileID=ptr["m_FileID"], m_PathID=ptr["m_PathID"], assetsfile=o.assets_file).deref()
        key = (os.path.basename(fo.assets_file.name), fo.path_id)
    except Exception:                                          # noqa: BLE001
        return -1

    def build():
        try:
            ft = _mono_typetree(fo, gen, "Unity.TextMeshPro", "TMPro", "TMP_FontAsset")
            at = ft.get("m_AtlasTextures") or []
            if not at or not at[0].get("m_PathID"):
                return None
            tex = PPtr(m_FileID=at[0]["m_FileID"], m_PathID=at[0]["m_PathID"], assetsfile=fo.assets_file).deref().read()
            r = _decode_texture(tex, cap, 0, with_mips=False)
            if r is None:
                return None
            face = ft.get("m_FaceInfo", {})
            pad = int(ft.get("m_AtlasPadding", 0))
            sdf = int(ft.get("m_AtlasRenderMode", 0)) >= 4096
            nm = fo.read(check_read=False).m_Name if hasattr(fo, "read") else "font"
            return dict(tex=pb.add_texture(("font",) + key, lambda: dict(r, name=pb.name(nm + "_atlas"))), w=r["w"], h=r["h"], point=int(face.get("m_PointSize", 0)),
                        padding=pad, name=pb.name(nm), flags=1 if sdf else 0)
        except Exception:                                      # noqa: BLE001
            return None
    return pb.add_font(key, build)


# ───────────────────────── per-game profile (data only; the converter and the loader stay game-agnostic) ─────────────────────────
PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "unitygame_profiles")
PLACEHOLDER_TEXT = re.compile(r"^\s*(a{3,}\W*|(as|sd|df|pp)[a-z]*|lorem.*|new text|text|label|sample( text)?|todo|xxx+|name of .* here|.* here( .*)?)\s*$", re.I)


def load_profile(game):
    """companion/unitygame_profiles/<game>.json -> dict ({} when the game has no profile)."""
    p = os.path.join(PROFILE_DIR, game + ".json")
    if not os.path.isfile(p):
        return {}
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def text_hidden(profile, path, text):
    """'' = keep, else why the text is dropped: 'placeholder' (generic regex for editor dummy strings) or 'profile' (profile texts.keep_prefixes / hide_regex)."""
    cfg = (profile or {}).get("texts", {})
    keep = cfg.get("keep_prefixes")
    if keep and not any(path.startswith(k) for k in keep):
        return "profile"
    if any(re.search(r, path) for r in cfg.get("hide_regex", ())):
        return "profile"
    if cfg.get("auto_placeholder", True) and (PLACEHOLDER_TEXT.match(text or "") or re.search(r"(?i)\b(a{6,}|asdf?|sdfsdf)", text or "")):
        return "placeholder"
    return ""


def build_profile(profile, goi, tr, world, rep):
    """PROF section bytes: auto-detected generic facts (player camera -> eye height / scale / spawn) overlaid with the game's profile file.
    Auto: the enabled perspective Camera that renders to the screen (no target texture) with the highest depth. eye height = camera world y - profile floor_y (default 0);
    scale = profile eye_height_m (default 1.6, a VRChat avatar) / eye height. Profile keys win over auto keys (e.g. scale, spawn)."""
    prof = dict(profile or {})
    best = None
    for gid, g in goi.items():
        for c in g.get("Camera", []):
            d = c.read()
            if not getattr(d, "m_Enabled", 1) or d.orthographic or d.m_TargetTexture.path_id != 0 or "Transform" not in g:
                continue
            key = (float(d.m_Depth), -gid)
            if best is None or key > best[0]:
                best = (key, gid, d)
    if best is not None:
        _, gid, d = best
        pos, quat, _sc = mat_decompose(world(goi[gid]["Transform"]))
        floor_y = float(prof.get("floor_y", 0.0))
        eye = float(pos[1]) - floor_y
        target = float(prof.get("eye_height_m", 1.6))
        fwd = mat_apply(quat_to_mat(quat), (0.0, 0.0, 1.0))
        yaw = math.degrees(math.atan2(fwd[0], fwd[2]))
        auto = dict(camera=dict(name=goi[gid].get("name", ""), pos=[round(float(v), 5) for v in pos], quat=[round(float(v), 6) for v in quat], fov=round(float(d.field_of_view), 3),
                                eye_height=round(eye, 5)),
                    scale=round(target / eye, 6) if eye > 0.01 else 1.0,
                    spawn=dict(pos=[round(float(pos[0]), 5), floor_y, round(float(pos[2]), 5)], yaw=round(yaw, 3)))
        rep["auto_camera"] = auto["camera"]
        for k, v in auto.items():
            prof.setdefault(k, v)
    prof.pop("extra_textures", None)
    return json.dumps(prof, sort_keys=True, separators=(",", ":")).encode("utf-8") if prof else None


def export_scene(data_dir, scene_file="auto", **kw):
    """export_scene_once, retried with a halved texture cap (down to 128) while the pack is over the 100 MB string download cap."""
    cap = kw.pop("tex_cap", 2048)
    while True:
        try:
            data, rep = export_scene_once(data_dir, scene_file, tex_cap=cap, **kw)
        except UnityGameError as e:
            if "string download cap" in str(e) and cap > 128:
                cap //= 2
                continue
            raise
        rep["tex_cap"] = cap
        return data, rep


def export_scene_once(data_dir, scene_file="auto", tex_cap=2048, audio_budget_mb=12, include_inactive=False, audio_rate_cap=22050, audio_max_s=10.0, log=print,
                      lm_cap=1024, lm_encoding="auto", text=True, screen_ui_text=False, font_atlas_cap=512, extra_textures=(), profile=None):
    """-> (pack bytes, report dict). Read-only on data_dir. Deterministic for the same input + options."""
    UnityPy = _unitypy()
    inv = inventory(data_dir) if scene_file == "auto" else None
    if scene_file == "auto":
        scene_file = pick_scene(inv)
    env = UnityPy.load(os.path.join(data_dir, scene_file))
    sc_names = scene_names(data_dir)
    pb = PackBuilder()
    objs = sorted(env.objects, key=lambda o: o.path_id)
    by_id = {o.path_id: o for o in objs}
    comps = {}                                                 # go path id -> {type name: [reader objects]}
    if profile and not extra_textures:
        extra_textures = tuple(profile.get("extra_textures", ()))
    rep = dict(skipped_inactive=0, skipped_disabled=0, skipped_skinned=0, skipped_nomesh=0, skipped_skip_class=0, particles=0, textures_failed=0,
               meshes_failed=0, static_batched=0, lightmapped_nodes=0, lightmap_no_uv1=0, texts=0, texts_skipped_screen_ui=0, texts_skipped_inactive=0,
               texts_disabled=0)
    tr, goi = {}, {}
    lm_settings = None
    for o in objs:
        t = o.type.name
        if t in ("Transform", "RectTransform"):
            d = o.read()
            tr[o.path_id] = dict(go=d.m_GameObject.path_id, father=d.m_Father.path_id, p=(d.m_LocalPosition.x, d.m_LocalPosition.y, d.m_LocalPosition.z),
                                 q=(d.m_LocalRotation.x, d.m_LocalRotation.y, d.m_LocalRotation.z, d.m_LocalRotation.w),
                                 s=(d.m_LocalScale.x, d.m_LocalScale.y, d.m_LocalScale.z), rect=(t == "RectTransform"))
            if t == "RectTransform" and getattr(d, "m_SizeDelta", None) is not None:
                v2 = lambda a, dflt=(0.0, 0.0): (float(a.x), float(a.y)) if a is not None else dflt        # noqa: E731
                tr[o.path_id].update(sd=v2(d.m_SizeDelta), pv=v2(getattr(d, "m_Pivot", None), (0.5, 0.5)), amin=v2(getattr(d, "m_AnchorMin", None)), amax=v2(getattr(d, "m_AnchorMax", None)))
            goi.setdefault(d.m_GameObject.path_id, {})["Transform"] = o.path_id
        elif t == "GameObject":
            d = o.read()
            goi.setdefault(o.path_id, {}).update(name=d.m_Name, active=bool(d.m_IsActive))
        elif t in ("MeshFilter", "MeshRenderer", "BoxCollider", "MeshCollider", "Light", "SkinnedMeshRenderer", "ParticleSystemRenderer", "Canvas", "Camera"):
            g = o.read().m_GameObject.path_id
            goi.setdefault(g, {}).setdefault(t, []).append(o)
        elif t == "MonoBehaviour" and text:
            try:
                d = o.read(check_read=False)
                sc = d.m_Script.read()
                kind = TEXT_KINDS.get((sc.m_Namespace, sc.m_ClassName))
            except Exception:                                  # noqa: BLE001
                kind = None
            if kind:
                goi.setdefault(d.m_GameObject.path_id, {}).setdefault("Text", []).append((o, kind, sc.m_AssemblyName, sc.m_Namespace, sc.m_ClassName, bool(d.m_Enabled)))
        elif t == "LightmapSettings":
            lm_settings = o
    world_cache = {}

    def world(tid):
        if tid in world_cache:
            return world_cache[tid]
        chain, cur = [], tid
        while cur and cur in tr and cur not in world_cache:
            chain.append(cur)
            cur = tr[cur]["father"]
        m = world_cache.get(cur) if cur in world_cache else mat_identity()
        for t in reversed(chain):
            x = tr[t]
            m = mat_mul(m, mat_trs(x["p"], x["q"], x["s"]))
            world_cache[t] = m
        return world_cache[tid]

    def active(gid):
        seen = set()
        while gid and gid not in seen:
            seen.add(gid)
            g = goi.get(gid)
            if not g or not g.get("active", True):
                return False
            t = g.get("Transform")
            if t is None:
                return True
            f = tr[t]["father"]
            gid = tr[f]["go"] if f in tr else 0
        return True

    def tex_ix(ptr, flags_default=0):
        k = _ptr_key(ptr)
        if k is None:
            return -1

        def build():
            try:
                t = ptr.read()
            except Exception:                                  # noqa: BLE001
                rep["textures_failed"] += 1
                return None
            r = _decode_texture(t, tex_cap, flags_default)
            if r is None:
                rep["textures_failed"] += 1
                return None
            r["name"] = pb.name(getattr(t, "m_Name", "") or "tex%d" % k[1])
            return r
        return pb.add_texture(k, build)

    def mat_ix(ptr):
        k = _ptr_key(ptr)
        if k is None:
            return -1

        def build():
            try:
                m = ptr.read()
            except Exception:                                  # noqa: BLE001
                return make_material(cls=CLASS_LIT)
            try:
                sh = m.m_Shader.read()
                shn = (getattr(sh, "m_ParsedForm", None) and sh.m_ParsedForm.m_Name) or getattr(sh, "m_Name", "") or ""
            except Exception:                                  # noqa: BLE001
                shn = ""
            sp = m.m_SavedProperties
            floats = {k2: float(v) for k2, v in sp.m_Floats}
            cols = {k2: (v.r, v.g, v.b, v.a) for k2, v in sp.m_Colors}
            texs = {k2: v for k2, v in sp.m_TexEnvs}
            kws = list(getattr(m, "m_ValidKeywords", None) or []) + str(getattr(m, "m_ShaderKeywords", "") or "").split()
            emis = cols.get("_EmissionColor", cols.get("_Emission", (0, 0, 0, 1)))[:3]
            em_t = texs.get("_EmissionMap")
            has_em = max(emis) > 0.01 or "_EMISSION" in kws and em_t is not None and em_t.m_Texture.path_id != 0
            queue = getattr(m, "m_CustomRenderQueue", -1)
            cls, fl = classify(shn, floats, kws, queue, has_em)
            main = None
            for nm in ("_MainTex", "_BaseMap", "_BaseColorMap", "_Albedo"):
                if nm in texs and texs[nm].m_Texture.path_id:
                    main = texs[nm]
                    break
            color = cols.get("_Color", cols.get("_BaseColor", (1, 1, 1, 1)))
            st = (main.m_Scale.x, main.m_Scale.y, main.m_Offset.x, main.m_Offset.y) if main is not None else (1, 1, 0, 0)
            return make_material(tex=tex_ix(main.m_Texture) if main is not None else -1, emtex=tex_ix(em_t.m_Texture) if has_em and em_t is not None else -1,
                                 cls=cls, flags=fl | (F_VCOL if "vertexcolor" in shn.lower() else 0), color=color, emis=emis,
                                 cutoff=floats.get("_Cutoff", 0.5), st=st, shader=pb.name(shn), name=pb.name(getattr(m, "m_Name", "")), queue=queue)
        return pb.add_material(k, build)

    def mesh_ix(ptr):
        if ptr is None or not getattr(ptr, "path_id", 0):
            return -1
        if ptr.file_id != 0 and ptr.path_id in BUILTIN_MESH and "default resources" in _ext_name(env, ptr):
            kind = BUILTIN_MESH[ptr.path_id]
            return pb.add_mesh(("builtin", kind), lambda: primitive_mesh(kind))
        k = _ptr_key(ptr)

        def build():
            try:
                m = _mesh_from_unity(ptr.read())
            except Exception as e:                             # noqa: BLE001
                log("mesh %s failed: %s" % (k, str(e)[:80]))
                m = None
            if m is None:
                rep["meshes_failed"] += 1
            return m
        return pb.add_mesh(k, build)

    # baked lightmaps: scene-level LightmapSettings.m_Lightmaps[i] = colour (+ optional directional / shadow mask) textures; a renderer picks one by m_LightmapIndex
    lm_list, lm_info = [], dict(encodings={}, dir_ignored=0, mask_ignored=0, clamped_bc6h=0)
    if lm_settings is not None:
        try:
            lm_list = list(lm_settings.read().m_Lightmaps)
        except Exception:                                      # noqa: BLE001
            lm_list = []

    def lightmap_ix(i):
        if not 0 <= i < len(lm_list):                          # 65535 = none, 65534 = unlit / realtime
            return -1
        e = lm_list[i]

        def build():
            ptr = getattr(e, "m_Lightmap", None)
            if _ptr_key(ptr) is None:
                return None
            try:
                t = ptr.read()
            except Exception:                                  # noqa: BLE001
                return None
            r = _decode_lightmap(t, min(lm_cap, tex_cap), lm_encoding)
            if r is None:
                rep["textures_failed"] += 1
                return None
            lm_info["encodings"][r["encoding"]] = lm_info["encodings"].get(r["encoding"], 0) + 1
            if r["encoding"] == "hdr8":
                lm_info["clamped_bc6h"] += 1
            lm_info["dir_ignored"] += 1 if _ptr_key(getattr(e, "m_DirLightmap", None)) else 0
            lm_info["mask_ignored"] += 1 if _ptr_key(getattr(e, "m_ShadowMask", None)) else 0
            r["name"] = pb.name("lightmap%d" % i)
            ti = pb.add_texture(("lm", i), lambda: r)
            return dict(tex=ti, range=r["range"]) if ti >= 0 else None
        return pb.add_lightmap(i, build)

    def rect_size(tid, depth=0):
        x = tr.get(tid)
        if x is None or "sd" not in x:
            return (0.0, 0.0)
        pw, ph = rect_size(x["father"], depth + 1) if depth < 64 else (0.0, 0.0)
        return (x["sd"][0] + (x["amax"][0] - x["amin"][0]) * pw, x["sd"][1] + (x["amax"][1] - x["amin"][1]) * ph)

    def screen_space(gid):
        """True when the topmost Canvas above gid renders in screen space (overlay / camera): no place in a 3D scene."""
        top, seen = None, set()
        while gid and gid not in seen:
            seen.add(gid)
            g = goi.get(gid)
            if not g:
                break
            if g.get("Canvas"):
                top = g["Canvas"][0]
            t = g.get("Transform")
            f = tr[t]["father"] if t in tr else 0
            gid = tr[f]["go"] if f in tr else 0
        return top is not None and int(getattr(top.read(), "m_RenderMode", 2)) in (0, 1)

    def node_path(gid):
        parts, seen = [], set()
        while gid and gid not in seen:
            seen.add(gid)
            g = goi.get(gid)
            if not g:
                break
            parts.append(g.get("name", ""))
            t = g.get("Transform")
            f = tr[t]["father"] if t in tr else 0
            gid = tr[f]["go"] if f in tr else 0
        return "/".join(reversed(parts))

    gen = [None, False]                                        # TypeTreeGenerator (built on the first text), tried flag

    def text_gen():
        if not gen[1]:
            gen[1] = True
            gen[0] = _text_generator(data_dir, objs[0].assets_file.unity_version) if objs else None
            if gen[0] is None:
                rep["texts_no_typetree_generator"] = True
        return gen[0]

    # nodes: every renderer of an active, enabled game object, in path-id order
    for gid in sorted(goi):
        g = goi[gid]
        if "Transform" not in g or "name" not in g:
            continue
        if not include_inactive and not active(gid):
            if "MeshRenderer" in g:
                rep["skipped_inactive"] += 1
            continue
        if g.get("SkinnedMeshRenderer"):
            rep["skipped_skinned"] += len(g["SkinnedMeshRenderer"])
        rep["particles"] += len(g.get("ParticleSystemRenderer", []))
        wm = world(g["Transform"])
        pos, quat, scale = mat_decompose(wm)
        for r in g.get("MeshRenderer", []):
            rd = r.read()
            if not rd.m_Enabled:
                rep["skipped_disabled"] += 1
                continue
            flt = g.get("MeshFilter")
            if not flt:
                rep["skipped_nomesh"] += 1
                continue
            mi = mesh_ix(flt[0].read().m_Mesh)
            if mi < 0:
                rep["skipped_nomesh"] += 1
                continue
            sb = getattr(rd, "m_StaticBatchInfo", None)
            mats = [mat_ix(p) for p in rd.m_Materials]
            mats = [m for m in mats if m >= 0] or [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
            if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                rep["skipped_skip_class"] += 1
                continue
            if sb is not None and getattr(sb, "subMeshCount", 0):
                rep["static_batched"] += 1                     # combined mesh: vertices already world space, slices handled by submesh ranges below
            col = g.get("MeshCollider")
            lm = None
            li = int(getattr(rd, "m_LightmapIndex", 65535))
            if 0 <= li < len(lm_list):
                lmi = lightmap_ix(li) if pb.meshes[mi].get("uv1") else -1
                if lmi >= 0:
                    to = getattr(rd, "m_LightmapTilingOffset", None)
                    lm = (lmi, (float(to.x), float(to.y), float(to.z), float(to.w)) if to is not None else (1.0, 1.0, 0.0, 0.0))
                    rep["lightmapped_nodes"] += 1
                elif not pb.meshes[mi].get("uv1"):
                    rep["lightmap_no_uv1"] += 1
            pb.add_node(mi, mats, g["name"], pos, quat, scale, (1 if col else 0) | (2 if getattr(rd, "m_StaticBatchInfo", None) else 0), lm)
        for (to, kind, asm, ns, cls, enabled) in g.get("Text", []):
            if not enabled:
                rep["texts_disabled"] += 1
                continue
            if not include_inactive and not active(gid):
                rep["texts_skipped_inactive"] += 1
                continue
            if kind != "tmp3d" and not screen_ui_text and screen_space(gid):
                rep["texts_skipped_screen_ui"] += 1
                continue
            gn = text_gen()
            if gn is None:
                continue
            try:
                tf = text_fields(kind, _mono_typetree(to, gn, asm, ns, cls))
            except Exception:                                  # noqa: BLE001
                rep["texts_failed"] = rep.get("texts_failed", 0) + 1
                continue
            why = text_hidden(profile, node_path(gid), tf["text"])
            if why:
                rep["texts_hidden_" + why] = rep.get("texts_hidden_" + why, 0) + 1
                continue
            w, hh = rect_size(g["Transform"])
            pv = tr[g["Transform"]].get("pv", (0.5, 0.5))
            apos = mat_apply(wm, text_anchor_local(tf["h"], tf["v"], w, hh, pv))
            font = _font_atlas(to, tf, gn, font_atlas_cap, pb, rep) if kind != "ugui" else -1
            pb.add_text(node_path(gid), tf["text"], tf["size"], tf["color"], tf["h"] + 4 * tf["v"],
                        (1 if kind != "tmp3d" else 0) | (2 if tf["wrap"] else 0) | (4 if tf["auto"] else 0) | (8 if tf["rich"] else 0) | (16 if tf["bold"] else 0) | (32 if tf["italic"] else 0),
                        apos, quat, scale, (w, hh), font, g["name"])
            rep["texts"] += 1
            rep["text_kinds"] = dict(rep.get("text_kinds", {}), **{kind: rep.get("text_kinds", {}).get(kind, 0) + 1})
        for b in g.get("BoxCollider", []):
            d = b.read()
            if getattr(d, "m_Enabled", 1) and not getattr(d, "m_IsTrigger", 0):
                pb.boxes.append(tuple(pos) + tuple(quat) + tuple(scale) + (d.m_Center.x, d.m_Center.y, d.m_Center.z, d.m_Size.x, d.m_Size.y, d.m_Size.z))
        for l in g.get("Light", []):
            d = l.read()
            if not getattr(d, "m_Enabled", 1):
                continue
            c = d.m_Color
            typ = {0: 0, 1: 1, 2: 2}.get(d.m_Type, 2)
            pb.lights.append((float(typ), c.r, c.g, c.b, d.m_Intensity, d.m_Range, d.m_SpotAngle) + tuple(pos) + tuple(quat) + (float(d.m_Shadows.m_Type if hasattr(d.m_Shadows, "m_Type") else 0), 0.0))
    # extra textures: named Texture2Ds of the data folder's asset files that no scene material references (per game: icons the game draws from code,
    # e.g. CloverPit's slot symbols); they only extend the texture table, the world finds them by name (GsvrUnityPack.names / textures)
    if extra_textures:
        want = set(extra_textures)
        for f in data_files(data_dir):
            if f.startswith("level") or not want:
                continue
            try:
                e2 = UnityPy.load(os.path.join(data_dir, f))
            except Exception:                                  # noqa: BLE001
                continue
            for o in sorted(e2.objects, key=lambda o: o.path_id):
                if o.type.name != "Texture2D":
                    continue
                t = o.read()
                nm = getattr(t, "m_Name", "") or ""
                if nm not in want:
                    continue
                want.discard(nm)

                def build_extra(t=t, nm=nm):
                    r = _decode_texture(t, tex_cap, 0)
                    if r is None:
                        rep["textures_failed"] += 1
                        return None
                    r["name"] = pb.name(nm)
                    return r
                pb.add_texture(("extra", nm), build_extra)
        rep["extra_textures_missing"] = sorted(want)
    # audio: every clip of the data folder's asset files, name order, mono + rate cap, until the budget is used (the world picks by name)
    budget = int(audio_budget_mb * 1024 * 1024)
    used = 0
    clips = []
    for f in data_files(data_dir):
        if f.startswith("level"):
            continue
        try:
            e2 = UnityPy.load(os.path.join(data_dir, f))
        except Exception:                                      # noqa: BLE001
            continue
        for o in sorted(e2.objects, key=lambda o: o.path_id):
            if o.type.name == "AudioClip":
                clips.append((f, o))
    clips = [(float(getattr(o.read(), "m_Length", 0) or 0), o.read().m_Name, f, o) for f, o in clips]
    clips.sort(key=lambda c: (c[0], c[1], c[2], c[3].path_id))          # short effects first: the budget buys many sounds, not one music loop
    seen_names = set()
    for length, nm, f, o in clips:
        if nm in seen_names or length > audio_max_s or length <= 0:
            continue
        a = _decode_audio(o.read(), audio_rate_cap)
        if a is None or used + len(a["pcm"]) > budget:
            continue
        seen_names.add(nm)
        used += len(a["pcm"])
        pb.audio.append(dict(rate=a["rate"], pcm=a["pcm"], name=pb.name(nm)))
    ix = int(scene_file[5:]) if scene_file.startswith("level") and scene_file[5:].isdigit() else -1
    meta = dict(game=os.path.basename(os.path.dirname(os.path.normpath(data_dir))) if False else "", scene=scene_file,
                scene_name=sc_names[ix] if 0 <= ix < len(sc_names) else "", unity=str(objs[0].assets_file.unity_version) if objs else "")
    pb.prof = build_profile(profile, goi, tr, world, rep)
    data = pb.build(meta)
    rep.update(pack_bytes=len(data), scene=scene_file, counts=json.loads(read_pack(data)["INDX"][0])["counts"], audio_bytes=used)
    rep["font_atlas_bytes"] = sum(len(pb.texs[f["tex"]]["data"]) for f in pb.fonts)
    rep["lightmaps"] = dict(scene_lightmaps=len(lm_list), exported=len(pb.lightmaps), nodes=rep.pop("lightmapped_nodes"), no_uv1=rep.pop("lightmap_no_uv1"),
                            bytes=sum(len(pb.texs[l["tex"]]["data"]) for l in pb.lightmaps), **lm_info)
    return data, rep


def _ext_name(env, ptr):
    """lower-case name of the external asset file a PPtr of the scene points to ('' when local / unknown)."""
    try:
        return os.path.basename(env.assets[0].externals[ptr.file_id - 1].path).lower() if ptr.file_id > 0 else ""
    except Exception:                                          # noqa: BLE001
        return ""



# ───────────────────────── install detection (companion ownership entry) ─────────────────────────
def is_data_dir(path):
    """a Unity player data folder: <Game>_Data with globalgamemanagers (or data.unity3d) + level0 / sharedassets."""
    return bool(path) and os.path.isdir(path) and (os.path.isfile(os.path.join(path, "globalgamemanagers")) or os.path.isfile(os.path.join(path, "data.unity3d")))


def find_data_dir(root):
    """the *_Data folder of a game install (root itself when it already is one), None when there is none."""
    if is_data_dir(root):
        return root
    try:
        for e in sorted(os.listdir(root)):
            p = os.path.join(root, e)
            if e.endswith("_Data") and is_data_dir(p):
                return p
    except OSError:
        pass
    return None


def describe(data_dir):
    """cheap facts for the companion's /index.json: scripting backend (Mono Managed/Assembly-CSharp.dll vs IL2CPP il2cpp_data), loose levelN scenes or bundled data.unity3d."""
    return dict(backend="il2cpp" if os.path.isdir(os.path.join(data_dir, "il2cpp_data")) else ("mono" if os.path.isfile(os.path.join(data_dir, "Managed", "Assembly-CSharp.dll")) else "unknown"),
                loose_scenes=sorted(f for f in os.listdir(data_dir) if f.startswith("level") and f[5:].isdigit()),
                bundled=os.path.isfile(os.path.join(data_dir, "data.unity3d")))

# ───────────────────────── cached build (companion) ─────────────────────────
SPEC_PREFIX = "unity"


def parse_spec(spec):
    """'unity.<game>.<scene>' (game: [a-z0-9_]{1,24}, scene: 'main' or levelN) -> (game, scene) or None. Mirrors the companion's other models= specs."""
    import re
    m = re.match(r"^unity\.([a-z0-9_]{1,24})\.(main|level[0-9]{1,3})$", spec or "")
    return (m.group(1), m.group(2)) if m else None


def build_cached(data_dir, cache_dir, scene="auto", log=print, **opts):
    """cache key = converter rev + input file contents + options. -> dict(path, size, key, cached, report)."""
    os.makedirs(cache_dir, exist_ok=True)
    if scene in ("auto", "main"):
        scene = pick_scene(inventory(data_dir))
    key = "unity-%s-%s" % (scene, cache_key(data_dir, scene, opts))
    final = os.path.join(cache_dir, key + ".gup")
    if os.path.isfile(final):
        try:
            with open(final, "rb") as fh:
                validate_pack(fh.read())
            return dict(path=final, size=os.path.getsize(final), key=key, cached=True, report=None)
        except UnityGameError as e:
            log("unitygame: cached pack rejected (%s), rebuilding" % e)
    data, rep = export_scene(data_dir, scene, log=log, **opts)
    validate_pack(data)
    tmp = final + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, final)
    return dict(path=final, size=len(data), key=key, cached=False, report=rep)


# ───────────────────────── companion wiring (ownership / index / GAME-FOLDERS row / pack builder; mirrors nfsu2.py) ─────────────────────────
MOD = "unity"
# known Unity games: id (the <game> of unity.<game>.<scene>) -> Steam app, install folder, data folder. The converter itself stays
# game-agnostic; this table is the only per-game knowledge the companion needs to find an install.
GAMES = {"cloverpit": dict(appid=3314790, name="CloverPit", folder="CloverPit", data="CloverPit_Data",)}
NAME = " / ".join(g["name"] for g in GAMES.values())
HINT = "CloverPit not found: install it via Steam (app 3314790) or start the companion with --unity-root <folder>"


def is_install(root):
    return find_data_dir(root) is not None


def _game_of(root, data):
    """the GAMES id an install root / its data folder belongs to (folder or data-dir name), None when unknown."""
    db, rb = os.path.basename(os.path.normpath(data)), os.path.basename(os.path.normpath(root))
    return next((gid for gid in sorted(GAMES) if db == GAMES[gid]["data"] or rb == GAMES[gid]["folder"]), None)


def _steam_installs(steam_root=None):
    """install folders of the known games from the Steam manifests (appmanifest_<appid>.acf with StateFullyInstalled)."""
    try:
        import steam                                       # companion module; absent when unitygame runs as a plain CLI
    except ImportError:
        return []
    root = steam_root if steam_root is not None else steam.find_steam_root()
    out = []
    for lib in steam.library_folders(root) if root else []:
        for gid in sorted(GAMES):
            m = steam.read_manifest(lib, GAMES[gid]["appid"])
            if not m or not m["installed"]:
                continue
            p = os.path.join(lib, "steamapps", "common", m["installdir"] or GAMES[gid]["folder"])
            if is_install(p):
                out.append((p, "steam"))
    return out


def find_installs(manual=(), steam_root=None):
    """-> [{root, source, game}] every distinct install, manual roots (--unity-root, a folder the player chose) first."""
    found, seen = [], set()

    def add(root, source):
        if not root:
            return
        root = os.path.normpath(root.strip().strip('"'))
        k = os.path.normcase(os.path.realpath(root))
        if k in seen or not is_install(root):
            return
        seen.add(k)
        found.append({"root": root, "source": source, "game": _game_of(root, find_data_dir(root))})

    for r in manual or ():
        add(r, "manual")
    for root, source in _steam_installs(steam_root):
        add(root, source)
    return found


def ownership(manual=None, steam_root=None):
    """-> {"unity": {...}} in the shape of the other games' ownership entries (+ "installs")."""
    ent = {"appid": GAMES["cloverpit"]["appid"], "name": NAME, "allowed": False, "source": "manual-override" if manual else "steam",
           "game_root": None, "reason": "no %s install found (Steam app %d or --unity-root)" % (NAME, GAMES["cloverpit"]["appid"]), "installs": []}
    try:
        found = find_installs(manual, steam_root)
    except Exception as e:                                  # noqa: BLE001 - a broken folder must not stop the other games
        found = []
        ent["reason"] = "install search failed: %s" % str(e)[:120]
    if found:
        f = found[0]
        ent.update(allowed=True, game_root=f["root"], installs=found, source="manual-override" if f["source"] == "manual" else f["source"],
                   reason="%s install" % f["source"])
    return {MOD: ent}


def build_index(own):
    """-> {"unity": {appid, name, game_root, maps: {}, games: [ids]}} for an allowed install (no map route: the packs go through models=)."""
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    games = sorted({f["game"] for f in e.get("installs", []) if f.get("game")})
    return {MOD: {"appid": e["appid"], "name": e["name"], "game_root": e["game_root"], "maps": {}, "games": games}}


def game_entry(own):
    """GAME-FOLDERS row (games.py) for the GUI table: found / root / source."""
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [], "setting": "unity_root", "hint": ""}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "steam": "steam-manifest"}.get(e.get("source"), "install-folder")
    else:
        g["hint"] = HINT
    return g


class CompanionBuilder:
    """models=unity.<game>.<scene> -> build_cached (in-process: this module IS the converter, no subprocess). Same build() signature as
    models.ModelBuilder / nfsu2.PackBuilder, so models.run_job drives it; game_root is the install root (the *_Data folder is found in it)."""

    def __init__(self):
        self.converter, self.template = os.path.abspath(__file__), "unitygame.build_cached {spec}"
        self.version = "v-" + hashlib.sha1(("unitygame|" + REV).encode()).hexdigest()[:12]

    def mod_version(self, mod):
        return self.version

    def build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        spec = parse_spec(mod)
        if spec is None:
            raise RuntimeError("bad unity pack spec (unity.<game>.<scene>, e.g. unity.cloverpit.main)")
        game, scene = spec
        if game not in GAMES:
            raise RuntimeError("unknown unity game '%s'" % game)
        data = find_data_dir(game_root)
        if data is None:
            raise RuntimeError("no Unity *_Data folder in this install")
        prof = load_profile(game)
        r = build_cached(data, cache_dir, scene, log=log, extra_textures=tuple(prof.get("extra_textures", ())), profile=prof)
        return dict(path=r["path"], size=r["size"], key=r["key"], cached=r["cached"], seconds=round(time.monotonic() - t0, 3))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inventory"); a.add_argument("data")
    e = sub.add_parser("export"); e.add_argument("data"); e.add_argument("--out", required=True); e.add_argument("--scene", default="auto")
    e.add_argument("--tex-cap", type=int, default=2048); e.add_argument("--audio-budget-mb", type=float, default=12.0); e.add_argument("--include-inactive", action="store_true")
    e.add_argument("--lm-cap", type=int, default=1024, help="max lightmap edge (box downscale)"); e.add_argument("--lm-encoding", default="auto", choices=("auto", "rgbm", "dldr", "hdr8"))
    e.add_argument("--game", default="", help="per-game profile companion/unitygame_profiles/<game>.json"); e.add_argument("--no-text", action="store_true"); e.add_argument("--screen-ui-text", action="store_true", help="also export texts of screen-space canvases (HUD)")
    e.add_argument("--font-atlas-cap", type=int, default=512, help="TMP font atlas edge cap, 0 = no font atlases")
    i = sub.add_parser("inspect"); i.add_argument("pack")
    a = ap.parse_args(argv)
    if a.cmd == "inventory":
        print(json.dumps(inventory(a.data), indent=1, sort_keys=True))
    elif a.cmd == "export":
        data, rep = export_scene(a.data, a.scene, tex_cap=a.tex_cap, audio_budget_mb=a.audio_budget_mb, include_inactive=a.include_inactive,
                                 lm_cap=a.lm_cap, lm_encoding=a.lm_encoding, text=not a.no_text, screen_ui_text=a.screen_ui_text, font_atlas_cap=a.font_atlas_cap, profile=load_profile(a.game) if a.game else None)
        validate_pack(data)
        with open(a.out, "wb") as fh:
            fh.write(data)
        print(json.dumps(rep, indent=1, sort_keys=True))
    else:
        with open(a.pack, "rb") as fh:
            s = validate_pack(fh.read())
        print(json.dumps({t: [len(d), c] for t, (d, c) in s.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
