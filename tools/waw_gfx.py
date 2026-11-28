#!/usr/bin/env python3
"""WaW look for the GSVR map / model packs: normal + specular maps, sun, per-map fog and the vision set (film tweak).

Everything comes from the player's own install (BYOG): the materials' normalMap / specularMap layers (iwds), the
GfxWorld sun, the map script's fog (setExpFog / setVolFog, parsed by waw_mappack.map_script_from) and the map's vision
file (vision/<map>.vision, a rawfile in zone/<lang>/common_mp.ff; vision/default.vision when the map has none).

Image facts (verified on the German retail install, mp_dome, 2026-11-28):
  * normal maps (TS_NORMAL_MAP = 5, layer 0 nameHash 0x59D30D0F "normalMap") are DXT5 with X in ALPHA and Y in GREEN
    (R = G = B); X runs along +u, Y along +v of the texture coordinates (a luminance-gradient check agrees on 56 / 60
    and 55 / 60 materials). The world vertices' tangent = +dP/du and cross(N, T) * binormalSign = +dP/dv (11363 / 11363
    triangles), so  n = x * T + y * B + z * N  with T = dP/du, B = dP/dv, z = sqrt(1 - x^2 - y^2).
  * specular maps (TS_SPECULAR_MAP = 8, layer 0 nameHash 0x34ECCCB3 "specularMap", the converter-made "~name~hash"
    images) are DXT5: RGB = specular colour, A = gloss.
  * ",$identitynormalmap" and other "$" images are engine defaults: flat normal / no specular.

Detail atlas (GSV3 section CDET, the same cell layout as the colour atlas at HALF resolution, so the normalised rects
of the vertices address both): RGBA32, R = normal X, G = normal Y (byte = 127.5 * (v + 1)), B = specular intensity
(Rec. 601 luma of the specular colour), A = gloss; 4 px wrapped gutter (the colour atlas' 8 px halved), CDET_MIPS mips.
Cells without a normal map hold (128, 128, 0, 0) = flat, no specular.

  CDET  int32 hdr[8] = version 1, width, height, mips, cells with a normal map, cells with a specular map, 0, 0
        + the mip chain (RGBA32, level 0 first)
  CGFX  int32 hdr[4] = version 1, float count (CGFX_FLOATS), flags (bit0 sun visibility in the lightmap alpha, bit1 static
        model vertices flagged by a negative rect height, see vertex_rects), 0
        + float[CGFX_FLOATS] (layout: CGFX_FIELDS; directions / positions in Unity axes, distances in metres)

Shader model (GoldSrcVR/CodWorld, mirrored by shade() below for the offline preview): the lightmap keeps its baked
colour (secondary average + sun x N.L of the vertex normal); its alpha holds the sun visibility v (primary lightmap).
The per-pixel normal n' replaces the baked sun term:  L' = L + v * sun * (max(0, n'.s) - max(0, n.s))  (n = the mesh
normal; static model instances carry the floor's lightmap texel, their baked sun term is the floor's: max(0, up.s); the
converter marks their vertices by a negative rect height, vertex_rects, CGFX flags bit 1),
the ambient part is shaded by  0.82 + 0.18 * n'.n  (cavities darker), specular: Blinn-Phong with the gloss power
2^(1 + 9 gloss) x (power + 2) / 8, masked by v, x the map's r_specularcolorscale; plus an ambient reflection term
(specular x Schlick fresnel x ambient). Fog and the film tweak (below) come after, in that order.

Fog (CoD4 / WaW script API):  setExpFog(start, halfway, r, g, b, t): f = 1 - 2^(-(d - start) / halfway)
  setVolFog(start, halfway, halfheight, base, r, g, b, t): density halves every `halfheight` above `base` and is
  ln2 / halfway at the base height; optical depth integrated along the ray (closed form for exponential height fog).
Film tweak (r_filmEnable 1 in the vision file): c = saturate((c - 0.5) * contrast + 0.5 + brightness);
  c = lerp(c, luma, desaturation); c *= lerp(darkTint, lightTint, luma).  Glow / bloom values are kept in CGFX for a
  later post effect (none in VRChat worlds today).

Stdlib only (pypy3 / CPython 3.9+).
"""
import array
import math
import os
import re
import struct
import zlib

INCH = 0.0254
NORMALMAP = 0x59D30D0F
SPECULARMAP = 0x34ECCCB3
DGUTTER = 4
CDET_MIPS = 3
CDET_VERSION = 1
CGFX_VERSION = 1
CGFX_SUN_ALPHA = 1          # CGFX flags bit0: sun visibility in the lightmap alpha
CGFX_MODEL_FLAG = 2         # CGFX flags bit1: static model vertices carry a negative rect height (vertex_rects)
FLAT = (128, 128, 0, 0)
LUMA = (0.299, 0.587, 0.114)

# CGFX float layout (index: name); the loader (GsvrPackLoader.ReadCodGfx) reads it by these indices
CGFX_FIELDS = (
    "sun_x", "sun_y", "sun_z",                  # 0-2  direction toward the sun (Unity axes, unit)
    "sun_r", "sun_g", "sun_b",                  # 3-5  sun term in sampled lightmap units (x the shader's overbright 2)
    "spec_scale",                               # 6    r_specularcolorscale of the map script (default 1)
    "fog_kind",                                 # 7    0 none, 1 exp, 2 volumetric
    "fog_start", "fog_halfway", "fog_halfheight", "fog_base",   # 8-11 metres (base = Unity y)
    "fog_r", "fog_g", "fog_b",                  # 12-14
    "film_on", "film_contrast", "film_brightness", "film_desat",  # 15-18
    "film_light_r", "film_light_g", "film_light_b",               # 19-21
    "film_dark_r", "film_dark_g", "film_dark_b",                  # 22-24
    "glow_on", "glow_cutoff", "glow_intensity", "glow_sky_bleed",  # 25-28 (kept for a later bloom pass)
    "bump", "spec_gain", "ambient_bump",        # 29-31 strengths (1, 1, 0.18)
)
CGFX_FLOATS = 32
assert len(CGFX_FIELDS) == CGFX_FLOATS


# ───────────────────────── materials ─────────────────────────

def _usable(img):
    return bool(img) and "$" not in img


def material_detail(mi):
    """(normal image, specular image) of the material's layer 0, None where there is none (or an engine default)."""
    if mi is None:
        return None, None
    out = []
    for sem, h in ((5, NORMALMAP), (8, SPECULARMAP)):
        ts = [t for t in mi["textures"] if t["semantic"] == sem]
        t = next((t for t in ts if t["nameHash"] == h), None)
        out.append(t["image"] if t is not None and _usable(t["image"]) else None)
    return out[0], out[1]


def detail_texel(n, s):
    """Normal map texel n (RGBA, X in A, Y in G) + specular texel s (RGBA: colour, gloss) or None -> CDET RGBA."""
    if s is None:
        return (n[3], n[1], 0, 0)
    return (n[3], n[1], min(255, int(LUMA[0] * s[0] + LUMA[1] * s[1] + LUMA[2] * s[2] + 0.5)), s[3])


def decode_normal(b0, b1):
    """CDET R, G bytes -> unit tangent-space normal (x, y, z)."""
    x, y = b0 / 127.5 - 1.0, b1 / 127.5 - 1.0
    z2 = 1.0 - x * x - y * y
    if z2 < 0.0:
        ln = math.sqrt(x * x + y * y)
        return (x / ln, y / ln, 0.0)
    return (x, y, math.sqrt(z2))


def _fetch(md, name, w, h, iwi_level, resize):
    """Decode image `name` at w x h (a stored mip <= max(w, h), resampled nearest) -> RGBA bytes or None."""
    try:
        b = md.read_image(name)
        if b is None:
            return None
        sw, sh, px = iwi_level(b, max(w, h))
    except Exception:                                    # noqa: BLE001 - a missing image leaves the cell flat
        return None
    if (sw, sh) != (w, h):
        px = resize(sw, sh, px, w, h)
    return px


def detail_cells(md, mats_by_image, cells, iwi_level, resize, log=print):
    """{colour image: (dw, dh, CDET rgba)} for the colour atlas cells `cells` {image: (w, h)} (half size each).
    mats_by_image: {colour image: material info} (the first material that uses that colour map)."""
    out = {}
    nn = ns = 0
    for img, (w, h) in sorted(cells.items()):
        dw, dh = max(4, w // 2), max(4, h // 2)
        nimg, simg = material_detail(mats_by_image.get(img))
        npx = _fetch(md, nimg, dw, dh, iwi_level, resize) if nimg else None
        if npx is None:
            out[img] = (dw, dh, None)
            continue
        nn += 1
        spx = _fetch(md, simg, dw, dh, iwi_level, resize) if simg else None
        ns += spx is not None
        px = bytearray(dw * dh * 4)
        px[0::4] = npx[3::4]
        px[1::4] = npx[1::4]
        if spx is not None:
            r, g, b = spx[0::4], spx[1::4], spx[2::4]
            px[2::4] = bytes(min(255, (299 * r[k] + 587 * g[k] + 114 * b[k] + 500) // 1000) for k in range(dw * dh))
            px[3::4] = spx[3::4]
        out[img] = (dw, dh, px)
    log(f"  detail maps: {nn} normal, {ns} specular of {len(cells)} atlas cells")
    return out, nn, ns


def build_detail_atlas(cells, AW, AH, pos):
    """Half-resolution twin of the colour atlas: cell (x, y, w, h) -> (x / 2, y / 2, w / 2, h / 2) with a DGUTTER px
    wrapped gutter. cells {image: (dw, dh, rgba or None)} keyed like pos. -> [level bytes] (CDET_MIPS levels)."""
    DW, DH = AW // 2, AH // 2
    lvl0 = bytearray(bytes(FLAT) * (DW * DH))
    for name, (x0, y0, w, h) in pos.items():
        dw, dh, px = cells[name]
        if px is None:
            continue
        x0 //= 2
        y0 //= 2
        assert (dw, dh) == (max(4, w // 2), max(4, h // 2)), name
        row = 4 * dw
        g = min(DGUTTER, dw, dh)
        for yy in range(-g, dh + g):
            sy = yy % dh
            src = px[row * sy:row * (sy + 1)]
            line = src[row - 4 * g:] + src + src[:4 * g]
            o = 4 * ((y0 + yy) * DW + x0 - g)
            lvl0[o:o + len(line)] = line
    levels = [lvl0]
    w, h = DW, DH
    for _ in range(1, CDET_MIPS):
        src = levels[-1]
        nw, nh = max(1, w // 2), max(1, h // 2)
        dst = bytearray(nw * nh * 4)
        for y in range(nh):
            r0 = 4 * w * (2 * y)
            r1 = r0 + 4 * w
            o = 4 * nw * y
            for x in range(nw):
                a = r0 + 8 * x
                b = r1 + 8 * x
                for c in range(4):
                    dst[o + c] = (src[a + c] + src[a + 4 + c] + src[b + c] + src[b + 4 + c] + 2) >> 2
                o += 4
        levels.append(dst)
        w, h = nw, nh
    return levels


def detail_bytes(AW, AH):
    return sum(max(1, (AW // 2) >> l) * max(1, (AH // 2) >> l) * 4 for l in range(CDET_MIPS))


def cdet_section(levels, AW, AH, n_normal, n_spec):
    hdr = struct.pack("<8i", CDET_VERSION, AW // 2, AH // 2, CDET_MIPS, n_normal, n_spec, 0, 0)
    return hdr + b"".join(bytes(x) for x in levels)


# ───────────────────────── vision / fog ─────────────────────────

VISION_DEFAULTS = {"r_filmEnable": "0", "r_filmContrast": "1", "r_filmBrightness": "0", "r_filmDesaturation": "0.2",
                   "r_filmLightTint": "1 1 1", "r_filmDarkTint": "1 1 1", "r_glow": "0", "r_glowBloomCutoff": "0.99",
                   "r_glowBloomIntensity0": "0.36", "r_glowSkyBleedIntensity0": "0.29"}


def parse_vision(text):
    """Vision file text ('r_name  "value"' per line) -> {dvar: value string}."""
    out = {}
    for m in re.finditer(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s+"([^"]*)"', text or "", re.M):
        out[m.group(1)] = m.group(2)
    return out


def find_rawfile(ff_path, name, chunk=1 << 20):
    """Text of rawfile `name` in a fastfile, by a streaming search of the decompressed zone (no full walk, no cache):
    the RawFile header {-1 name, len, -1 buffer} is followed by the name and the text (len bytes + NUL). None = absent."""
    key = name.encode("latin-1") + b"\0"
    try:
        f = open(ff_path, "rb")
    except OSError:
        return None
    with f:
        if f.read(8) != b"IWffu100":
            return None
        f.read(4)
        z = zlib.decompressobj()
        buf = b""
        while True:
            data = f.read(chunk)
            buf += z.decompress(data) if data else z.flush()
            i = buf.find(key)
            while i >= 0:
                if i >= 12 and buf[i - 12:i - 8] == b"\xff\xff\xff\xff" and buf[i - 4:i] == b"\xff\xff\xff\xff":
                    ln = struct.unpack_from("<i", buf, i - 8)[0]
                    start = i + len(key)
                    while len(buf) < start + ln and data:
                        data = f.read(chunk)
                        buf += z.decompress(data) if data else z.flush()
                    if 0 <= ln and len(buf) >= start + ln:
                        return buf[start:start + ln].decode("latin-1")
                i = buf.find(key, i + 1)
            if not data:
                return None
            buf = buf[-(len(key) + 16):]


def map_vision(ff_path, name, log=print):
    """(vision file name, {dvar: value}) of the map: vision/<map>.vision from common_mp.ff next to the map's ff, else
    vision/default.vision, else the engine defaults."""
    common = os.path.join(os.path.dirname(os.path.abspath(ff_path)), "common_mp.ff")
    for vn in (f"vision/{name}.vision", "vision/default.vision"):
        t = find_rawfile(common, vn) if os.path.isfile(common) else None
        if t is not None:
            return vn, dict(VISION_DEFAULTS, **parse_vision(t))
    log("  vision: common_mp.ff has no vision file for the map - engine defaults")
    return None, dict(VISION_DEFAULTS)


def _f(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _v3(s, d=(1.0, 1.0, 1.0)):
    p = (s or "").split()
    return tuple(_f(x) for x in p[:3]) if len(p) >= 3 else d


def spec_scale(gsc_text):
    m = re.search(r'setdvar\s*\(\s*"r_specularcolorscale"\s*,\s*"([^"]*)"', gsc_text or "", re.I)
    return _f(m.group(1), 1.0) if m else 1.0


def gfx_params(sun_dir, sun_color, sun_gain, fog, vision, spec=1.0):
    """CGFX floats (CGFX_FIELDS). sun_dir / sun_color: GfxWorld sunLight (game axes, toward the sun); fog: the map
    script's {"kind", "start", "halfway", ("halfheight", "base"), "rgb"} or None; vision: {dvar: value}."""
    v = [0.0] * CGFX_FLOATS
    d = (sun_dir[0], sun_dir[2], sun_dir[1])
    ln = math.sqrt(sum(x * x for x in d)) or 1.0
    v[0:3] = [x / ln for x in d]
    v[3:6] = [c * sun_gain * 128.0 / 255.0 for c in sun_color]
    v[6] = spec
    if fog:
        v[7] = 2.0 if fog["kind"] == "vol" else 1.0
        v[8] = fog["start"] * INCH
        v[9] = max(1.0, fog["halfway"]) * INCH
        v[10] = max(1.0, fog.get("halfheight", 0.0) or 1.0) * INCH
        v[11] = fog.get("base", 0.0) * INCH
        v[12:15] = list(fog["rgb"][:3])
    on = _f(vision.get("r_filmEnable")) > 0.5
    v[15] = 1.0 if on else 0.0
    v[16] = _f(vision.get("r_filmContrast"), 1.0)
    v[17] = _f(vision.get("r_filmBrightness"), 0.0)
    v[18] = _f(vision.get("r_filmDesaturation"), 0.0)
    v[19:22] = list(_v3(vision.get("r_filmLightTint")))
    v[22:25] = list(_v3(vision.get("r_filmDarkTint")))
    v[25] = 1.0 if _f(vision.get("r_glow")) > 0.5 else 0.0
    v[26] = _f(vision.get("r_glowBloomCutoff"), 0.99)
    v[27] = _f(vision.get("r_glowBloomIntensity0"), 0.0)
    v[28] = _f(vision.get("r_glowSkyBleedIntensity0"), 0.0)
    v[29], v[30], v[31] = 1.0, 1.0, 0.18
    return v


def cgfx_section(vals, sun_in_alpha=True, model_flag=False):
    assert len(vals) == CGFX_FLOATS
    flags = (CGFX_SUN_ALPHA if sun_in_alpha else 0) | (CGFX_MODEL_FLAG if model_flag else 0)
    return struct.pack("<4i", CGFX_VERSION, CGFX_FLOATS, flags, 0) + struct.pack(f"<{CGFX_FLOATS}f", *vals)


# Static model vertices (xmodel instances baked into the world mesh, SMIN prototypes) carry ONE lightmap texel (the floor below):
# uv1 is the same on all three corners. GoldSrcVR/CodWorld used to detect them from screen-space derivatives of uv1 (sum < 1e-7),
# but the GPU's perspective-correct fp32 interpolation of a constant is not exact: uv1 jitters by 1-2 ulp (6e-8 at 0.5..1) per
# pixel, so 20-80 % of the pixels of a model whose floor texel lies at uv1 >= 0.5 flipped to the world branch (sun term of the
# wrong normal, cut by max(0, ...)) -> the black / bright speckle and stripes on crates, scaffolds and foliage (Stefan
# 2026-11-28, "Rauschen"). The converter therefore marks them explicitly: rect height < 0 (the shader uses abs(h)); the CGFX flag
# bit tells the shader that the pack carries the mark (older packs keep the derivative test).
def vertex_rects(rects, rimg, flag_models):
    """Per-vertex atlas rects (x, y, w, h) as float32 array: rimg[k] = image id, ~id (< 0) for a static model vertex; with
    flag_models the model vertices get -h (CodWorld: model = rect.w < 0), else the plain rect."""
    out = array.array("f")
    for k in rimg:
        x, y, w, h = rects[~k if k < 0 else k]
        out.extend((x, y, w, -h if (k < 0 and flag_models) else h))
    return out


def rect_model(h):
    """CodWorld's test on the vertex rect height: a static model vertex (lit by its floor's lightmap texel)."""
    return h < 0.0


def read_cgfx(data):
    ver, n, flags, _ = struct.unpack_from("<4i", data, 0)
    if ver != CGFX_VERSION or n != CGFX_FLOATS or len(data) != 16 + 4 * n:
        raise ValueError("CGFX header")
    vals = struct.unpack_from(f"<{n}f", data, 16)
    return dict(zip(CGFX_FIELDS, vals)), flags


# ───────────────────────── shading (reference for the shaders + the offline preview) ─────────────────────────

def fog_amount(g, eye, p):
    """Fog fraction 0..1 between the eye and p (Unity metres) for CGFX dict g (GoldSrcVR/CodWorld CodFog)."""
    kind = int(g["fog_kind"] + 0.5)
    if kind == 0:
        return 0.0
    d = math.sqrt(sum((p[k] - eye[k]) ** 2 for k in range(3)))
    L = max(0.0, d - g["fog_start"])
    if L <= 0.0:
        return 0.0
    tau = math.log(2.0) * L / g["fog_halfway"]
    if kind == 2:
        hh = g["fog_halfheight"]
        h0, h1 = eye[1] - g["fog_base"], p[1] - g["fog_base"]
        f0, f1 = 2.0 ** (-max(h0, 0.0) / hh), 2.0 ** (-max(h1, 0.0) / hh)
        dh = h1 - h0
        avg = f0 if abs(dh) < 1e-3 * hh else (f0 - f1) / (math.log(2.0) / hh * dh)
        tau *= max(0.0, avg)
    return 1.0 - math.exp(-tau)


def film(g, c):
    """Film tweak of colour c (0..1 floats, gamma space) for CGFX dict g."""
    if g["film_on"] < 0.5:
        return c
    c = [min(1.0, max(0.0, (x - 0.5) * g["film_contrast"] + 0.5 + g["film_brightness"])) for x in c]
    lum = LUMA[0] * c[0] + LUMA[1] * c[1] + LUMA[2] * c[2]
    dz = g["film_desat"]
    c = [x + (lum - x) * dz for x in c]
    dk = (g["film_dark_r"], g["film_dark_g"], g["film_dark_b"])
    lt = (g["film_light_r"], g["film_light_g"], g["film_light_b"])
    return [min(1.0, max(0.0, c[k] * (dk[k] + (lt[k] - dk[k]) * lum))) for k in range(3)]


def _n3(a):
    ln = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]) or 1.0
    return (a[0] / ln, a[1] / ln, a[2] / ln)


def perturb(N, T, B, tn):
    """World normal from the tangent-space normal tn with the frame T (dP/du), B (dP/dv), N (all unit-ish)."""
    return _n3(tuple(tn[0] * T[k] + tn[1] * B[k] + tn[2] * N[k] for k in range(3)))


def shade(g, diffuse, lm, sunvis, N, Np, V, det, model=False):
    """One pixel of GoldSrcVR/CodWorld before fog / film: diffuse (0..1 rgb), lm (sampled lightmap rgb, 0..1 as the
    texture returns it), sunvis (lightmap alpha 0..1), N mesh normal, Np perturbed normal, V unit vector toward the
    eye, det (spec intensity 0..1, gloss 0..1). -> rgb 0..1 (gamma space, x the overbright 2 like the HL shader)."""
    s = (g["sun_x"], g["sun_y"], g["sun_z"])
    sun = (g["sun_r"], g["sun_g"], g["sun_b"])
    nd = max(0.0, s[1]) if model else max(0.0, sum(N[k] * s[k] for k in range(3)))
    nd2 = max(0.0, sum(Np[k] * s[k] for k in range(3)))
    amb = [max(0.0, lm[k] - sunvis * sun[k] * nd) for k in range(3)]
    ab = 1.0 - g["ambient_bump"] + g["ambient_bump"] * max(0.0, sum(Np[k] * N[k] for k in range(3)))
    light = [amb[k] * ab + sunvis * sun[k] * (nd + (nd2 - nd) * g["bump"]) for k in range(3)]
    c = [diffuse[k] * light[k] * 2.0 for k in range(3)]
    spec_i, gloss = det
    if spec_i > 0.0 and g["spec_scale"] > 0.0:
        H = _n3(tuple(s[k] + V[k] for k in range(3)))
        pw = 2.0 ** (1.0 + 9.0 * gloss)
        sp = max(0.0, sum(Np[k] * H[k] for k in range(3))) ** pw * (pw + 2.0) / 8.0 * nd2
        fr = 0.04 + 0.96 * (1.0 - max(0.0, sum(Np[k] * V[k] for k in range(3)))) ** 5
        ks = spec_i * g["spec_scale"] * g["spec_gain"]
        lum_amb = (amb[0] + amb[1] + amb[2]) / 3.0
        c = [c[k] + ks * (sunvis * sun[k] * 2.0 * sp + fr * lum_amb * 2.0) for k in range(3)]
    return [min(1.0, x) for x in c]


# ───────────────────────── model packs (codwaw_pack.py GSX1 chunk CNS1) ─────────────────────────

def detail_rgba(npx, spx, n):
    """CDET / CNS1 texels of n pixels from a decoded normal map (RGBA, X in A, Y in G) and specular map (or None)."""
    px = bytearray(n * 4)
    px[0::4] = npx[3::4]
    px[1::4] = npx[1::4]
    if spx is not None:
        r, g, b = spx[0::4], spx[1::4], spx[2::4]
        px[2::4] = bytes(min(255, (299 * r[k] + 587 * g[k] + 114 * b[k] + 500) // 1000) for k in range(n))
        px[3::4] = spx[3::4]
    return px


def model_detail_atlas(read, textures, rects, aw, ah, src):
    """Half-resolution detail atlas twin of a GSM1 colour atlas (codwaw_pack.pack_atlas rects, clamped uvs: edge-extended
    gutter). read(image, w, h) -> RGBA bytes at w x h or None; textures {key: (w, h, rgba)}; src {key: (normal image,
    specular image)}. -> (dw, dh, [levels], normals, speculars)."""
    DW, DH = aw // 2, ah // 2
    img = bytearray(bytes(FLAT) * (DW * DH))
    nn = ns = 0
    for k, (x, y, w, h) in sorted(rects.items()):
        nimg, simg = src.get(k, (None, None))
        if not _usable(nimg):
            continue
        dw, dh = max(1, w // 2), max(1, h // 2)
        npx = read(nimg, dw, dh)
        if npx is None:
            continue
        spx = read(simg, dw, dh) if _usable(simg) else None
        nn += 1
        ns += spx is not None
        px = detail_rgba(npx, spx, dw * dh)
        g = 4
        x0, y0 = x // 2, y // 2
        for yy in range(-g, dh + g):
            sy = min(dh - 1, max(0, yy))
            row = px[4 * dw * sy:4 * dw * (sy + 1)]
            line = bytes(row[0:4]) * g + bytes(row) + bytes(row[4 * (dw - 1):4 * dw]) * g
            lo = max(0, x0 - g)
            cut = lo - (x0 - g)
            o = 4 * ((y0 + yy) * DW + lo)
            if 0 <= y0 + yy < DH:
                seg = line[4 * cut:4 * cut + 4 * (DW - lo)]
                img[o:o + len(seg)] = seg
    levels = [img]
    w, h = DW, DH
    for _ in range(1, CDET_MIPS):
        s = levels[-1]
        nw, nh = max(1, w // 2), max(1, h // 2)
        d = bytearray(nw * nh * 4)
        for yy in range(nh):
            r0 = 4 * w * (2 * yy)
            r1 = r0 + 4 * w
            o = 4 * nw * yy
            for xx in range(nw):
                a = r0 + 8 * xx
                b = r1 + 8 * xx
                for c in range(4):
                    d[o + c] = (s[a + c] + s[a + 4 + c] + s[b + c] + s[b + 4 + c] + 2) >> 2
                o += 4
        levels.append(d)
        w, h = nw, nh
    return DW, DH, levels, nn, ns


def enc_cns1(o):
    """CNS1 payload: int32 hdr[8] = version 1, width, height, mips, normal maps, specular maps, 0, 0 + RGBA32 mip chain."""
    data = b"".join(bytes(x) for x in o["levels"])
    return struct.pack("<8i", 1, o["w"], o["h"], len(o["levels"]), o["normals"], o["speculars"], 0, 0) + data


def dec_cns1(p):
    ver, w, h, mips, nn, ns, _, _ = struct.unpack_from("<8i", p, 0)
    if ver != 1 or not 1 <= w <= 4096 or not 1 <= h <= 4096 or not 1 <= mips <= 4:
        raise ValueError("CNS1 header")
    sizes = [max(1, w >> l) * max(1, h >> l) * 4 for l in range(mips)]
    if len(p) != 32 + sum(sizes):
        raise ValueError("CNS1 size")
    levels, o = [], 32
    for s in sizes:
        levels.append(p[o:o + s])
        o += s
    return {"w": w, "h": h, "levels": levels, "normals": nn, "speculars": ns}
