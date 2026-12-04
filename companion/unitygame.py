"""Generic "Unity game -> GSVR pack" converter (BYOG): reads a player's OWN Unity *_Data folder (read-only), exports one scene as a GUP1 pack that
the world's GsvrUnityPack (UdonSharp) turns back into meshes / materials / colliders / lights / audio. Nothing of the game is ever shipped.

Needs UnityPy (+ Pillow, texture2ddecoder, fmod_toolkit for audio) - imported lazily, so the pure helpers (pack writer / reader, math, shader mapping)
and the tests with a synthetic fixture run with the stdlib only.

CLI:
  python unitygame.py inventory <Game_Data>                       scenes (levelN + build-settings name), object / renderer counts, assets
  python unitygame.py export <Game_Data> --out <file.gup> [--scene level2|auto] [--tex-cap 0] [--part-limit-mb 95] [--include-inactive]
  python unitygame.py dataobjects <Game_Data> --out-dir <dir> [--scene auto] [--all-classes]   JSON + DATA pack of the game's serialized data objects
  python unitygame.py inspect <file.gup>                          counts of an existing pack
  python unitygame.py audit <Game_Data> [--scene level2] [--game <g>] [--pack <file.gup>] [--objects dataobjects.json]
                                                                  every MeshRenderer / material / texture property + pack carry + post-processing
                                                                  + look_source / look_detail / data_gap (what the original actually uses)
  Textures are exported at their ORIGINAL size (only a forced cap for the 100 MB pack limit downscales, reported in textures_capped);
  filter mode (Point / Bilinear / Trilinear), wrap mode (Repeat / Clamp / Mirror), the source mip chain and sRGB vs linear are kept.
  The main colour texture is resolved by the shader's real property (profile override -> known names -> the shader's own 2D albedo
  property), the emission colour by the shader's own emission colour; render-texture screens fall back to the material's own
  fallback texture or emissive colour. Untextured materials keep their colour tint / emission colour, and mesh vertex colours are
  applied (F_VCOL) when the shader uses them or when an untextured mesh carries them; no game-specific names.

PSX port (PSXEffects v1.18.4 as shipped in CloverPit; formulas from the game's compiled DXBC, disassembled with vkd3d-compiler, never from screenshots):
 PS1Shader (DIFF_VERTEX / SPEC_GOURAUD / OPAQUE): vertex light = max(N.L, 0) x _LightColor0 + ShadeSH9(N); pixel: albedo_g = gamma(tex) x _Color x COLOR,
 col_g = albedo_g x 0.96 x (gamma(vertex light) + ShadeSH9(N)) (+ 0.04 x env reflection, + _Emission), out = linear(saturate(col_g) x 1.1), standard linear fog.
 WORLD_SPACE_SNAPPING: world position rounded to (vertexInaccuracy x 0.5) / 2048 game units. Post (Hidden/PS1PostProcessing, DITHER_FAST): gamma colour +
 (1 - {1,9,3,11}/17[row & 3]) x ditherIntensity x 0.01, floor to 2^colorDepth levels. The ambient SH is the scene's stored RenderSettings.m_AmbientProbe
 only in Skybox mode (ENV[28]); Flat mode (CloverPit) uses the flat colour (0.565). Implemented by GsvrUnityLighting.cginc (GsvrLambert gamma mode, GsvrAlbedo, GsvrPsx, GsvrPsxSnap).

Engine-level only: Unity serialized classes (GameObject, Transform, MeshFilter, MeshRenderer, Mesh, Material, Shader name, Texture2D, AudioClip,
BoxCollider, Light, SpriteRenderer / Sprite, LineRenderer). No game specific names anywhere; per game differences are the shader-name table
(SHADER_RULES) and the scene choice. SpriteRenderers become one quad per sprite (size = m_Rect / m_PixelsToUnits, pivot from m_Pivot, UVs =
m_RD.textureRect / atlas size, flipX / flipY, transparent or cutout material, double sided); LineRenderers become one flat triangle strip each
(width = widthMultiplier x first width key, TransformZ in the local XY plane or View towards the profile spawn eye, mitred joins, loop closed).
Both are ordinary pack nodes (new meshes + materials through PackBuilder.add_mesh / add_material / add_node): the GUP1 format is unchanged.
SkinnedMeshRenderer is exported as a STATIC node whose mesh is baked in the pose the scene file stores (World(bone) * bindpose, no animation;
blend shapes are ignored) with an identity node transform; one below a secondary camera (orthographic / RenderTexture) is skipped.

── GUP1 layout ── little endian, every section 4-byte aligned (header / directory exactly like GSN1, own magic)
 header 32 B: char[4] "GUP1", i32 PACK_REV, i32 kind (20), i32 N sections, i32 dirOffset (32), i32 0, i32 0, i32 0
 directory: N x {char[4] tag, i32 byteOffset, i32 byteSize, i32 count}; unknown tags are skipped by the loader.
 INDX utf-8 JSON {"rev","game","scene","unity","counts":{...},"bounds":[minx,miny,minz,maxx,maxy,maxz]}       (for humans / the world's status text)
 STRS utf-8, names joined by "\\n" (count = n); every other section refers to a name by its index
 MESH n x 8 i32: firstVertex, vertexCount, firstIndex, indexCount, firstSub, subCount, flags (bit0 has normals, bit1 has uv, bit2 has colours), 0
 SUBM n x 2 i32: indexStart (relative to the mesh's firstIndex), indexCount        (one per submesh, triangle lists)
 VPOS f32 x3   VNRM f32 x3 (all vertices, 0 when the mesh has none)   VUV0 f32 x2   VCOL u8 x4 (only when any mesh has colours; else absent)
 IDX  i32 per index, RELATIVE to the mesh's firstVertex (the loader block-copies a mesh's slice)
 MATS n x 24 words: [0] colour texture index (-1), [1] emission texture index (-1), [2] class (CLASS_*), [3] flags (F_*: 1 additive, 2 double sided, 4 point, 8 vertex colour, 16 gamma-space lighting), [4..7] f32 colour rgba,
       [8..10] f32 emission rgb, [11] f32 alpha cutoff, [12..15] f32 tiling x y, offset x y, [16] shader-name string index, [17] material-name string
       index, [18] render queue, [19..23] 0
 TEXI n x 8 i32: width, height, mips, byteOffset (into TEXD), format (0 = RGBA32), flags (bit0 has alpha, bit1 clamp, bit2 point filter,
       bit3 decoded lightmap, bit4 linear (not sRGB), bit5 trilinear filter, bit6 mirror wrap), name index, 0
 TEXD RGBA32 mip chains, rows bottom-up (row 0 = v 0, what Texture2D.LoadRawTextureData wants)
 NODE n x 20 words: [0] mesh index, [1] first slot in NMAT, [2] material count, [3] flags (bit0 mesh collider wanted, bit1 static), [4] name index,
       [5] 0, [6..8] f32 world position, [9..12] f32 world rotation quaternion xyzw, [13..15] f32 world scale (negative = mirrored), [16..19] 0
 NMAT i32 material indices of the node slots
 BOXC n x 16 f32: pos xyz, rot xyzw, scale xyz (world), centre xyz, size xyz (collider local)
 LGHT n x 16 f32: type (0 spot 1 directional 2 point), colour rgb, intensity, range, spot angle, pos xyz, rot xyzw, shadows, 0
 AUDI n x 8 i32: sampleRate, channels (always 1), frames, byteOffset (into AUDD), name index, flags (bit0 external), 0, 0
 AUDD float32 mono samples (-1..1; the loader block-copies them into AudioClip.SetData, no per-sample Udon loop)
 MANI (OPTIONAL, rev 3): the extra packs a split export needs (see "Splitting" below). Header 4 i32: version (1), count, 0, 0; then per part 8 i32:
      name STR, kind STR ("audio" / "textures"), size low i32, size high i32 (i64 file bytes), sha1 STR (40 hex chars), record count, 0, 0.
      Entries are in request order; the loader requests packs 1..n from partUrls after the main pack.
 Extra packs use kind 21 (PART_KIND), the same GUP1 header / directory, a PINF section (4 i32: version 1, kind code 1 audio / 2 textures, slice count, 0)
 and either ASLC + APCM (audio slices: n x 3 i32 global clip index / byte offset / byte count; PCM blob) or TSLC + TEXD (texture slices:
      n x 3 i32 global texture index / byte offset / byte count; RGBA mip data). Main TEXI bit7 / AUDI bit0 mark records whose data lives in a part;
      the main pack still carries every record (names / sizes / material indices stay stable), only TEXD / AUDD bytes are split.
 Splitting policy (deterministic): a pack <= --part-limit-mb stays a single main pack. Above that all clips move to AUDIO pack(s) and, while the
 main pack is still over the limit, the highest texture indices move to extra texture pack(s). Every file is <= the limit (95 MB default, below
 VRChat's 100 MB string download cap). Every clip a data object references is exported, regardless of length / count.
── PACK_REV 2 additions (all OPTIONAL: a rev 1 pack, or a scene without lightmaps / text / RenderSettings, simply lacks the sections; the loader accepts rev 1 and 2) ──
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
  ENV  1 x 32 words (OPTIONAL, ignored by older loaders): the scene's RenderSettings, so the loader reproduces the game's lighting environment.
       [0] ambient mode (Unity's value: 0 skybox, 1 trilight, 3 flat, 4 custom), [1] game colour space from PlayerSettings.m_ActiveColorSpace (-1 unknown, 0 gamma, 1 linear),
       [2] skybox material name string index (-1 none), [3] fog on (0/1), [4] fog mode (1 linear, 2 exponential, 3 exponential squared),
       [5..8] f32 fog colour rgba, [9] f32 fog density, [10] f32 fog start distance, [11] f32 fog end distance, [12] f32 ambient intensity,
       [13..16] f32 ambient sky colour rgba (flat ambient uses this field: Unity stores "Ambient Color" in m_AmbientSkyColor), [17..20] f32 ambient equator colour rgba,
       [21..24] f32 ambient ground colour rgba, [25] f32 reflection intensity, [26] reflection bounces, [27] useRadianceAmbientProbe (0/1), [28] 1 = Skybox ambient mode with an all-zero stored ambient probe (no ambient at runtime), [29..31] 0.
       Colours are the serialized (gamma-authored) RenderSettings / Light ColorRGBA values, exactly like Light's [1..3]; Unity's Color properties apply the project's own
       gamma/linear conversion at runtime, so the loader assigns the same numbers (ENV[1] records the game's PlayerSettings colour space; CloverPit is linear).
  LOCT 1 x utf-8 JSON (OPTIONAL, generic for I2 Localization based games; ignored by older loaders): {"langs": ["en","de",...], "t": {"TERM_KEY": ["text per lang", ...]}}.
       Only the terms the game profile asks for ("loc": {"prefixes": [...], "terms": [...]}) are exported (the whole I2 source of a game is megabytes). Read from the game's own
       I2 LanguageSourceAsset(s) (resources / globalgamemanagers); language columns without an I2 code are keyed by their name ("Infos" notes column is dropped).
  DATA  (OPTIONAL, rev 2): every game ScriptableObject / MonoBehaviour serialized field of the scene + asset files, flattened to class + field path
       (nested structs with dots, arrays with [i]); arrays also carry a length row. Header 12 i32: version (1), flags, classes, objects, fields, ints, floats,
       strings, refs, 0, 0, 0. Class records 16 i32: name STR, script STR, kind (0 MonoBehaviour, 1 ScriptableObject), first object / count, first field / count,
       first int / count, first float / count, first string / count, first ref / count, flags. Object records 8 i32: class, name STR, path STR, path id low /
       high, first field / count, flags. Field records 6 i32: class, object, field path STR, type (0 int, 1 float, 2 string, 3 reference, 4 bool, 5 null,
       6 array length, 7 bytes), value index, 0. Pools (little endian): i64 ints, f32 floats, i32 STRS indices, refs as i64 path id + i32 file id.
       References are Unity PPtrs, so a world script can resolve the original asset by path id without the game. The JSON twin (dataobjects.json) keeps the
       nested shape and uses {"$ref": <path id>, "$file": <file id>} / {"$bytes": <base64>} wrappers.
Coordinates are Unity's own (left handed, y up): VRChat is Unity too, nothing is converted, only baked: every node carries its WORLD transform.
"""
import argparse, base64, hashlib, json, math, os, re, struct, sys, time, zlib

REV = "ugp1-9"
PACK_REV = 3
MIN_PACK_REV = 1
MAGIC = b"GUP1"
KIND = 20
PART_KIND = 21
HEADER = 32
DIR_ENTRY = 16
MAX_PACK = 100 * 1024 * 1024               # VRChat string download cap
MAX_PART = 95 * 1024 * 1024                # default per-file budget (main and every extra pack)
MESH_W, NODE_W, MAT_W, TEXI_W, AUDI_W, BOXC_W, LGHT_W = 8, 20, 24, 8, 8, 16, 16
LMAP_W, TEXT_W, FONT_W, ENV_W = 4, 24, 8, 32
MANI_HDR, MANI_W, PINF_W, PART_SLICE_W = 4, 8, 4, 3
PART_AUDIO, PART_TEXTURES = 1, 2
# DATA (optional, rev 2): serialized ScriptableObject / MonoBehaviour fields of the scene + assets. Per class: object / field records plus parallel value pools;
# every leaf is addressed by class + field path (array indices are part of the path, e.g. "columnsRectTr[3].m_PathID" is a reference).
DATA_HDR, DATA_CLASS_W, DATA_OBJ_W, DATA_FIELD_W = 12, 16, 8, 6
DATA_INT, DATA_FLOAT, DATA_STRING, DATA_REF, DATA_BOOL, DATA_NULL, DATA_ARRAY, DATA_BYTES = 0, 1, 2, 3, 4, 5, 6, 7
DATA_MONO, DATA_SCRIPTABLE = 0, 1
# game code only: engine / package MonoBehaviours (Image, TMP_Text, Rewired maps, I2 Loc terms) are not game data and carry huge editor tables.
GAME_ASSEMBLIES = ("Assembly-CSharp", "Assembly-CSharp-firstpass")
DATA_SKIP_NAMESPACES = ("Febucci.", "Crosstales.", "I2.", "Rewired", "Unity.")
TEXI_LIGHTMAP = 8                          # TEXI flags bit3: decoded lightmap (sRGB 8 bit, x RANGE)
TEXI_LINEAR = 16                           # TEXI flags bit4: texture is linear, not sRGB (the loader passes linear=true to the Texture2D ctor)
TEXI_TRILINEAR = 32                        # TEXI flags bit5: FilterMode.Trilinear (bit2 point wins)
TEXI_MIRROR = 64                           # TEXI flags bit6: TextureWrapMode.Mirror (bit1 clamp wins)
TEXI_EXTERNAL = 128                        # TEXI flags bit7: pixel data is in an extra texture pack (TSLC/TEXD)
AUDI_EXTERNAL = 1                          # AUDI word [5] bit0: PCM is in an extra audio pack (ASLC/APCM)
NEWLINE = "\u2028"                          # newline inside a TEXT string (STRS is split on \n)
AMBIENT_SKYBOX, AMBIENT_TRILIGHT, AMBIENT_FLAT, AMBIENT_CUSTOM = 0, 1, 3, 4   # UnityEngine.Rendering.AmbientMode values
FOG_LINEAR, FOG_EXP, FOG_EXP2 = 1, 2, 3    # UnityEngine.FogMode values

CLASS_LIT, CLASS_UNLIT, CLASS_CUTOUT, CLASS_TRANSPARENT, CLASS_EMISSIVE, CLASS_SKIP = 0, 1, 2, 3, 4, 5
CLASS_NAMES = ("lit", "unlit", "cutout", "transparent", "emissive", "skip")
F_ADDITIVE, F_DOUBLE, F_POINT, F_VCOL, F_GAMMA = 1, 2, 4, 8, 16
# F_GAMMA: the material lights in gamma (sRGB) space: PSX / PS1-style retro shaders convert albedo + light to gamma before multiplying (PSXEffects
# PS1Shader: col = albedo_g * (1 - dielectric) * (gamma(N.L * light + SH) + SH), x 1.1, back to linear) and every lit shader of a game whose
# PlayerSettings colour space is Gamma does the same. A linear Lambert of such a game renders dark albedo far too dark (CloverPit cabinet black).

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


def rect_size_of(tr, tid, depth=0):
    """size (w, h) of a RectTransform record (tr[tid] with sd / amin / amax): sizeDelta + anchor span x the parent rect (a non-rect parent = 0)."""
    x = tr.get(tid)
    if x is None or "sd" not in x:
        return (0.0, 0.0)
    pw, ph = rect_size_of(tr, x["father"], depth + 1) if depth < 64 else (0.0, 0.0)
    return (x["sd"][0] + (x["amax"][0] - x["amin"][0]) * pw, x["sd"][1] + (x["amax"][1] - x["amin"][1]) * ph)


def rect_local_pos(tr, tid):
    """effective localPosition of a transform record. A RectTransform's serialized m_LocalPosition x / y is NOT authoritative (Unity rebuilds
    it from the anchors on load and the file often keeps 0, 0): x / y = (anchor point at the own pivot - parent pivot) x parent rect size
    + anchoredPosition; with a non-RectTransform parent the parent rect counts as 0 x 0, so x / y = anchoredPosition. z stays m_LocalPosition.z.
    (CloverPit: the slot machine's TopScreen / MainSreen were placed 2 game units too low, inside the cabinet, from the stale 0, 0.)"""
    x = tr[tid]
    if not x.get("rect") or "ap" not in x:
        return x["p"]
    f = tr.get(x["father"])
    if f is not None and f.get("rect") and "sd" in f:
        pw, ph = rect_size_of(tr, x["father"])
        fpx, fpy = f.get("pv", (0.5, 0.5))
        ax = x["amin"][0] + (x["amax"][0] - x["amin"][0]) * x["pv"][0]
        ay = x["amin"][1] + (x["amax"][1] - x["amin"][1]) * x["pv"][1]
        lx, ly = (ax - fpx) * pw + x["ap"][0], (ay - fpy) * ph + x["ap"][1]
    else:
        lx, ly = x["ap"]
    return (lx, ly, x["p"][2])


def mat_apply(m, p):
    return tuple(sum(m[i][k] * p[k] for k in range(3)) + m[i][3] for i in range(3))


def mat_inverse(m):
    """4x4 inverse (Gauss-Jordan); a singular matrix returns the identity. Used to bring the spawn eye into a node's local space
    (LineRenderer View alignment)."""
    a = [[float(m[i][j]) for j in range(4)] + [1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    for c in range(4):
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            return mat_identity()
        if p != c:
            a[c], a[p] = a[p], a[c]
        d = a[c][c]
        a[c] = [v / d for v in a[c]]
        for r in range(4):
            if r != c and a[r][c] != 0.0:
                k = a[r][c]
                a[r] = [a[r][i] - k * a[c][i] for i in range(8)]
    return [[a[i][j + 4] for j in range(4)] for i in range(4)]
def mat_apply_dir(m, v):
    """direction (no translation) through the upper 3x3 of m, renormalised (what a normal needs after skinning)."""
    out = [sum(m[i][k] * v[k] for k in range(3)) for i in range(3)]
    n = math.sqrt(sum(c * c for c in out))
    return tuple(c / n for c in out) if n > 1e-12 else (0.0, 0.0, 0.0)


def mat4_rows(m):
    """UnityPy Matrix4x4f / a flat 16-float row-major sequence / a 4x4 nested sequence -> [[row0], ..., [row3]].
    UnityPy names the fields e00..e33 with e03 / e13 / e23 = the translation column (row-major, checked against CloverPit bind poses:
    World(bone) * bindpose reproduces the SkinnedMeshRenderer's world matrix only in this order)."""
    if m is None:
        return None
    if hasattr(m, "e00"):
        return [[float(getattr(m, "e%d%d" % (i, j))) for j in range(4)] for i in range(4)]
    try:
        rows = list(m)
    except TypeError:
        return None
    if len(rows) == 16 and all(isinstance(c, (int, float)) for c in rows):
        flat = [float(c) for c in rows]                        # Unity serialized bind pose: 16 floats, row-major
        return [flat[i * 4:(i + 1) * 4] for i in range(4)]
    if len(rows) == 4 and all(isinstance(r, (list, tuple)) and len(r) == 4 for r in rows):
        return [[float(c) for c in r] for r in rows]
    return None


# ───────────────────────── shader mapping ─────────────────────────
# Albedo / main colour texture properties, best first. Games use different names for the same slot (_MainTex, URP's _BaseMap, custom
# shaders' _MainTexture / _AlbedoMap / ...); the converter never guesses from a fixed list alone: see albedo_candidates().
ALBEDO_NAMES = ("_MainTex", "_BaseMap", "_BaseColorMap", "_BaseColorTexture", "_BaseTex", "_Albedo", "_AlbedoMap", "_AlbedoTexture",
                "_MainTexture", "_Diffuse", "_DiffuseMap", "_DiffuseTexture", "_ColorMap", "_ColorTexture", "_ColourMap", "_Tex", "_Texture")
EMISSION_NAMES = ("_EmissionMap", "_EmissiveMap", "_EmissionTexture", "_EmissiveTexture", "_GlowMap", "_EmissionTex")
# words that mark a texture property as NOT the albedo slot (normal maps, masks, detail maps, ...)
TEX_NOT_ALBEDO = ("normal", "bump", "specular", "gloss", "metallic", "metal", "occlusion", "smoothness", "height", "parallax",
                  "emission", "emissive", "glow", "detail", "mask", "cube", "reflection", "lod", "lightmap", "shadow", "dirt",
                  "noise", "dissolve", "alpha", "transparency", "depth", "velocity", "distortion")
EMISSION_WORDS = ("emission", "emissive", "glow", "selfillum", "self-illum")


def shader_props(shader):
    """SerializedShader / m_ParsedForm -> dict(name, textures=[(name, description)], colors=[(name, description)]) of the properties the
    shader DECLARES. textures only lists 2D texture properties (m_TexDim == 2, cubemaps / arrays excluded). {} when there is no parsed form."""
    pf = getattr(shader, "m_ParsedForm", None) if shader is not None else None
    if pf is None:
        return dict(name="", textures=[], colors=[])
    out = dict(name=str(getattr(pf, "m_Name", "") or ""), textures=[], colors=[])
    try:
        props = pf.m_PropInfo.m_Props
    except Exception:                                          # noqa: BLE001
        return out
    for p in props or ():
        try:
            typ = int(getattr(p, "m_Type", -1))
        except Exception:                                      # noqa: BLE001
            continue
        nm = str(getattr(p, "m_Name", "") or "")
        desc = str(getattr(p, "m_Description", "") or "")
        if typ == 4:
            dim = getattr(getattr(p, "m_DefTexture", None), "m_TexDim", 2)
            try:
                dim = int(dim or 2)
            except Exception:                                  # noqa: BLE001
                dim = 2
            if dim == 2:
                out["textures"].append((nm, desc))
        elif typ == 0:
            out["colors"].append((nm, desc))
    return out


def _words(name, desc):
    return (str(name or "") + " " + str(desc or "")).lower().replace("_", " ")


def albedo_rank(name, desc):
    """0 = known albedo name / description says Albedo-Diffuse-Main, 1 = neutral, None = never albedo (normal / mask / emission / ...)."""
    w = _words(name, desc)
    if any(k in w for k in TEX_NOT_ALBEDO):
        return None
    if name in ALBEDO_NAMES:
        return 0
    if any(k in w for k in ("albedo", "diffuse", "base color", "base colour", "base map", "main texture", "main colour", "main color", "tint")):
        return 0
    return 1


def _profile_list(profile, key, name):
    """profile textures.<key> is {name: prop | [props]} (key albedo / emission / albedo_by_material / emission_by_material); a plain list or
    string under albedo / emission is the "default" entry."""
    tex = (profile or {}).get("textures", {}) or {}
    v = tex.get(key)
    if isinstance(v, (list, tuple)) or isinstance(v, str):
        v = v if name == "default" else None
    elif isinstance(v, dict):
        v = v.get(name)
    else:
        v = None
    if isinstance(v, str):
        return [v]
    return list(v or ())


def albedo_candidates(shader, material_props, profile=None, material_name=""):
    """ordered texture property names to try for the albedo slot.
    1. per-game profile overrides (material name, then shader name, then "default"), 2. known names, 3. the shader's own 2D texture
    properties scored by their name / Inspector description (albedo / diffuse / main first, normal maps / masks / emission excluded),
    4. any remaining material texture property in material order (shader metadata missing)."""
    out = []
    out += _profile_list(profile, "albedo_by_material", material_name)
    sp = shader_props(shader)
    out += _profile_list(profile, "albedo", sp["name"])
    out += _profile_list(profile, "albedo", "default")
    out += list(ALBEDO_NAMES)
    ranked = [(albedo_rank(nm, desc), i, nm) for i, (nm, desc) in enumerate(sp["textures"])]
    out += [nm for r, i, nm in sorted(x for x in ranked if x[0] is not None)]
    out += [nm for nm, _env in material_props]
    seen, res = set(), []
    for nm in out:
        if nm and nm not in seen:
            seen.add(nm)
            res.append(nm)
    return res


def emission_candidates(shader, material_props, profile=None, material_name=""):
    """ordered texture property names to try for the emission slot (profile override, known names, shader 2D props that say emission)."""
    out = _profile_list(profile, "emission_by_material", material_name)
    sp = shader_props(shader)
    out += _profile_list(profile, "emission", sp["name"])
    out += _profile_list(profile, "emission", "default")
    out += list(EMISSION_NAMES)
    out += [nm for nm, desc in sp["textures"] if any(k in _words(nm, desc) for k in EMISSION_WORDS)]
    out += [nm for nm, _env in material_props if any(k in _words(nm, "") for k in EMISSION_WORDS)]
    seen, res = set(), []
    for nm in out:
        if nm and nm not in seen:
            seen.add(nm)
            res.append(nm)
    return res


def pick_texture_prop(candidates, material_props, usable=None):
    """first candidate that exists on the material and passes usable(name) (a decodable Texture2D); else the first candidate that merely
    exists (so its tiling / offset still describe the intended slot); else ''."""
    have = [nm for nm, _env in material_props]
    if usable is not None:
        for nm in candidates:
            if nm in have and usable(nm):
                return nm
    for nm in candidates:
        if nm in have:
            return nm
    return ""


def pick_color_prop(shader, cols, role="albedo"):
    """material colour property for `role` ('albedo' base tint or 'emission'); '' when the material has none. The emission pick prefers the
    shader's own emission colour (e.g. PSXEffects' _Emission) and, among several, the brightest value (a legacy _EmissionColor often stays 0)."""
    names = list(cols)
    sp = shader_props(shader)
    if role == "emission":
        cand = [nm for nm, desc in sp["colors"] if any(k in _words(nm, desc) for k in EMISSION_WORDS)]
        cand += list(EMISSION_NAMES) + ["_EmissionColor", "_EmissiveColor", "_Emission", "_Emissive"]
        best, best_v = "", -1.0
        for nm in cand:
            if nm not in names:
                continue
            v = cols[nm]
            try:
                lum = max(float(v[0]), float(v[1]), float(v[2]))
            except Exception:                                  # noqa: BLE001
                continue
            if lum > best_v:
                best, best_v = nm, lum
        return best
    for nm in ("_BaseColor", "_Color", "_TintColor", "_MainColor", "_AlbedoColor", "_DiffuseColor"):
        if nm in names:
            return nm
    for nm, desc in sp["colors"]:
        if any(k in _words(nm, desc) for k in ("color", "colour", "tint", "albedo", "diffuse")) and nm in names:
            return nm
    for nm, _desc in sp["colors"]:
        if nm in names:
            return nm
    return ""


# shaders whose compiled fragment program multiplies the albedo by the mesh vertex colour although nothing in the name / properties says so
# (verified on the disassembly): PSXEffects/PS1Shader (DXBC ps_4_0: albedo_gamma x _Color x COLOR before the lighting)
VCOL_SHADERS = ("psxeffects/ps1shader",)
VCOL_WORDS = ("vertexcolor", "vertex color", "vertexcolour", "vertex colour", "vertex-color", "vertex_colour", "vcol")


def shader_uses_vertex_color(shader_name="", keywords=(), floats=None, material_props=(), shader=None):
    """True when a material's shader consumes the mesh vertex colours (a generic engine-level rule, no game names):
    shader name / description says vertex colour, a `_VERTEX_COLOR`-style keyword is set, a `_VCol` / `_UseVertexColor` float is on, or
    the shader / material declares a vertex-colour property. A plain "VertexLit" lighting model is NOT vertex colour."""
    n = (shader_name or "").lower()
    if any(w in n for w in VCOL_WORDS) and "vertexlit" not in n:
        return True
    if n in VCOL_SHADERS:
        return True
    kw = " ".join(str(k) for k in (keywords or ())).lower()
    if any(w.replace(" ", "_") in kw for w in VCOL_WORDS) or "vertex_color" in kw:
        return True
    for k, v in (floats or {}).items():
        if any(w in k.lower().replace("_", "") for w in ("vcol", "usevertexcolor", "vertexcolors")):
            try:
                if float(v) > 0:
                    return True
            except (TypeError, ValueError):
                pass
    for nm, desc in shader_props(shader)["colors"]:
        if any(w in _words(nm, desc) for w in VCOL_WORDS):
            return True
    for nm, _env in material_props:
        if any(w in nm.lower().replace("_", "") for w in ("vertexcolor", "vcol")):
            return True
    return False


def texi_flags(has_alpha=False, filter_mode=1, wrap_u=0, wrap_v=0, color_space=-1, flags_default=0):
    """TEXI flag bits from Unity's texture import settings (FilterMode 0 Point 1 Bilinear 2 Trilinear, TextureWrapMode 0 Repeat 1 Clamp
    2 Mirror 3 MirrorOnce, m_ColorSpace 0 linear / 1 sRGB). Lightmap / caller bits stay in flags_default."""
    fl = 1 if has_alpha else 0
    if int(wrap_u) == 1 or int(wrap_v) == 1:
        fl |= 2                                                # clamp (one wrap mode per texture in the pack)
    elif int(wrap_u) in (2, 3) or int(wrap_v) in (2, 3):
        fl |= TEXI_MIRROR
    if int(filter_mode) == 0:
        fl |= 4                                                # point
    elif int(filter_mode) == 2:
        fl |= TEXI_TRILINEAR
    if int(color_space) == 0:
        fl |= TEXI_LINEAR                                      # Unity m_ColorSpace 0 = linear, 1 = sRGB
    return fl | flags_default


def mip_levels(w, h, count):
    """number of mip levels for a w x h chain: min(requested count, levels until 1x1). count <= 0 / None = full chain."""
    full, cw, ch = 1, int(w), int(h)
    while cw > 1 or ch > 1:
        cw = max(1, cw // 2)
        ch = max(1, ch // 2)
        full += 1
    if not count or int(count) < 1:
        return full
    return max(1, min(full, int(count)))


def texture_stats(texs):
    """summary of the decoded textures (counts by filter / wrap / mips / colour space, largest source edge, downscaled ones)."""
    st = dict(count=0, point=0, bilinear=0, trilinear=0, clamp=0, mirror=0, repeat=0, linear=0, srgb=0, unknown_colorspace=0,
              with_mips=0, downscaled=0, max_src=[0, 0])
    for t in texs:
        fl = int(t.get("flags", 0))
        st["count"] += 1
        if fl & 4:
            st["point"] += 1
        elif fl & TEXI_TRILINEAR:
            st["trilinear"] += 1
        else:
            st["bilinear"] += 1
        if fl & 2:
            st["clamp"] += 1
        elif fl & TEXI_MIRROR:
            st["mirror"] += 1
        else:
            st["repeat"] += 1
        if t.get("srgb") is True:
            st["srgb"] += 1
        elif t.get("srgb") is False:
            st["linear"] += 1
        else:
            st["unknown_colorspace"] += 1
        if int(t.get("mips", 1)) > 1:
            st["with_mips"] += 1
        if t.get("capped"):
            st["downscaled"] += 1
        sw, sh = int(t.get("src_w", t.get("w", 0))), int(t.get("src_h", t.get("h", 0)))
        if max(sw, sh) > max(st["max_src"]):
            st["max_src"] = [sw, sh]
    return st


def classify(shader_name, floats=None, keywords=(), queue=-1, has_emission=False, color_space=-1):
    """-> (class, flags-bits) of a material. floats: {name: value}. color_space: the game's PlayerSettings colour space (0 gamma, 1 linear, -1 unknown).
    Pure + deterministic; the unit tests pin it."""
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
    if floats.get("_Cull") == 0 or floats.get("_CullMode") == 0 or floats.get("_Cul") == 0:   # _Cul: PSXEffects PS1Shader's cull property
        flags |= F_DOUBLE
    if floats.get("_DstBlend") == 1 or "_ADDITIVE" in kw or "additive" in n:
        flags |= F_ADDITIVE
        if cls in (CLASS_LIT, CLASS_UNLIT, CLASS_CUTOUT):
            cls = CLASS_TRANSPARENT
    if "ps1" in n or "psx" in n:
        flags |= F_POINT                                           # retro shaders sample point filtered
    if cls in (CLASS_LIT, CLASS_CUTOUT, CLASS_EMISSIVE, CLASS_TRANSPARENT) and ("ps1" in n or "psx" in n or int(color_space) == 0):
        flags |= F_GAMMA                                           # lighting maths in gamma space (see F_GAMMA)
    return cls, flags


# ───────────────────────── GUP1 writer / reader ─────────────────────────
def _pad4(b):
    return b + b"\0" * (-len(b) % 4)


def write_pack(sections, kind=KIND, limit=None):
    """sections: [(tag, bytes, count)] in order -> bytes. Deterministic (no timestamps). `kind` 20 = main, 21 = extra part;
    `limit` defaults to the VRChat string cap for a main pack and to MAX_PART for a part."""
    n = len(sections)
    lim = MAX_PACK if limit is None else int(limit)
    out = bytearray(struct.pack("<4s7i", MAGIC, PACK_REV, kind, n, HEADER, 0, 0, 0))
    out += b"\0" * (DIR_ENTRY * n)
    for i, (tag, data, count) in enumerate(sections):
        if len(tag) != 4:
            raise UnityGameError("bad tag " + tag)
        off = len(out)
        out += _pad4(bytes(data))
        struct.pack_into("<4s3i", out, HEADER + i * DIR_ENTRY, tag.encode("ascii"), off, len(data), count)
    if len(out) > lim:
        raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap / --part-limit-mb" % (len(out), lim))
    return bytes(out)


def _pack_size(sections):
    """exact bytes write_pack would produce (header + directory + padded sections)."""
    return HEADER + DIR_ENTRY * len(sections) + sum((len(bytes(d)) + 3) & ~3 for _t, d, _c in sections)


def read_pack(b, expected_kind=KIND):
    """-> {tag: (bytes, count)}; raises UnityGameError on a bad header / directory (mirror of GsvrUnityPack.LHeaderOk)."""
    if len(b) < HEADER or b[:4] != MAGIC:
        raise UnityGameError("not a GUP1 pack")
    ver, kind, n, doff = struct.unpack_from("<4i", b, 4)
    if not MIN_PACK_REV <= ver <= PACK_REV or kind != expected_kind or not 1 <= n <= 64 or doff != HEADER or doff + DIR_ENTRY * n > len(b):
        raise UnityGameError("bad GUP1 header")
    out = {}
    for i in range(n):
        tag, off, size, count = struct.unpack_from("<4s3i", b, doff + i * DIR_ENTRY)
        if off < doff + DIR_ENTRY * n or off % 4 or size < 0 or off + size > len(b):
            raise UnityGameError("bad directory entry %d" % i)
        out[tag.decode("ascii")] = (b[off:off + size], count)
    return out


def read_part_pack(b):
    """a GUP1 extra pack (kind 21) -> section dict."""
    return read_pack(b, PART_KIND)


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
        ext = bool(fl & TEXI_EXTERNAL)
        if w < 1 or h < 1 or mips < 1 or fmt != 0 or off < 0 or not 0 <= nn < nstr or (not ext and off + tex_bytes(w, h, mips) > texd):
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
        sr, ch, fr, off, _nm, fl = aud[i * AUDI_W:i * AUDI_W + 6]
        ext = bool(fl & AUDI_EXTERNAL)
        if sr < 1 or ch != 1 or fr < 0 or off < 0 or (not ext and off + fr * 4 > len(s["AUDD"][0])):
            raise UnityGameError("audio %d" % i)
    _validate_manifest(s, nstr)
    return s


def _validate_optional(s, nm, v, nn_, nw, ntex, nstr):
    """PACK_REV 2 sections (VUV1 / LMAP / TEXT / FONT / ENV, lightmap + text references of meshes and nodes, the scene RenderSettings). Mirror of GsvrUnityPack.LValidate rules 11 / 12 / 13."""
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
    if "ENV " in s:
        if s["ENV "][1] != 1 or len(s["ENV "][0]) != ENV_W * 4:
            raise UnityGameError("ENV size")
        iw = struct.unpack("<5i", s["ENV "][0][:20])
        fw = struct.unpack("<%df" % ENV_W, s["ENV "][0])
        if iw[0] not in (AMBIENT_SKYBOX, AMBIENT_TRILIGHT, AMBIENT_FLAT, AMBIENT_CUSTOM) or iw[1] not in (-1, 0, 1):
            raise UnityGameError("ENV mode / colour space")
        if not -1 <= iw[2] < nstr or iw[3] not in (0, 1) or iw[4] not in (FOG_LINEAR, FOG_EXP, FOG_EXP2):
            raise UnityGameError("ENV skybox / fog")
        if not all(math.isfinite(x) for x in fw[5:26]) or fw[12] < 0.0 or fw[9] < 0.0 or fw[10] < 0.0 or fw[11] < fw[10] or fw[25] < 0.0:
            raise UnityGameError("ENV values")
    _validate_data(s, nstr)


def _validate_data(s, nstr):
    """optional DATA: header, per-class / per-object / per-field records, pool slices and every string reference."""
    if "DATA" not in s:
        return
    b, cnt = s["DATA"]
    if len(b) < DATA_HDR * 4:
        raise UnityGameError("DATA header")
    ver, _fl, nc, no, nf, ni, nfl, ns, nr = struct.unpack_from("<9i", b, 0)
    if ver != 1 or cnt != nf or min(nc, no, nf, ni, nfl, ns, nr) < 0:
        raise UnityGameError("DATA header values")
    need = DATA_HDR * 4 + nc * DATA_CLASS_W * 4 + no * DATA_OBJ_W * 4 + nf * DATA_FIELD_W * 4 + ni * 8 + nfl * 4 + ns * 4 + nr * 12
    if len(b) != need:
        raise UnityGameError("DATA size")
    co = DATA_HDR * 4
    oo = co + nc * DATA_CLASS_W * 4
    fo = oo + no * DATA_OBJ_W * 4
    io = fo + nf * DATA_FIELD_W * 4
    fl_o = io + ni * 8
    so = fl_o + nfl * 4
    ro = so + ns * 4
    cw = struct.unpack("<%di" % (nc * DATA_CLASS_W), b[co:oo]) if nc else ()
    ow = struct.unpack("<%di" % (no * DATA_OBJ_W), b[oo:fo]) if no else ()
    fw = struct.unpack("<%di" % (nf * DATA_FIELD_W), b[fo:io]) if nf else ()
    for i in range(nc):
        r = cw[i * DATA_CLASS_W:(i + 1) * DATA_CLASS_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] < nstr and r[2] in (DATA_MONO, DATA_SCRIPTABLE)):
            raise UnityGameError("DATA class %d" % i)
        if not (0 <= r[3] and 0 <= r[4] and r[3] + r[4] <= no and 0 <= r[5] and 0 <= r[6] and r[5] + r[6] <= nf):
            raise UnityGameError("DATA class %d ranges" % i)
        for k, n in ((7, ni), (8, nfl), (9, ns), (10, nr)):
            if not (0 <= r[k] and 0 <= r[k + 4] and r[k] + r[k + 4] <= n):
                raise UnityGameError("DATA class %d pool" % i)
    for i in range(no):
        r = ow[i * DATA_OBJ_W:(i + 1) * DATA_OBJ_W]
        if not (0 <= r[0] < nc and 0 <= r[1] < nstr and 0 <= r[2] < nstr and 0 <= r[5] and 0 <= r[6] and r[5] + r[6] <= nf):
            raise UnityGameError("DATA object %d" % i)
    for i in range(nf):
        r = fw[i * DATA_FIELD_W:(i + 1) * DATA_FIELD_W]
        if not (0 <= r[0] < nc and 0 <= r[1] < no and 0 <= r[2] < nstr and 0 <= r[3] <= DATA_BYTES):
            raise UnityGameError("DATA field %d" % i)
        t, vi = r[3], r[4]
        lim = ni if t in (DATA_INT, DATA_BOOL, DATA_ARRAY) else nfl if t == DATA_FLOAT else ns if t in (DATA_STRING, DATA_BYTES) else nr if t == DATA_REF else 0
        if t == DATA_NULL:
            if vi != -1:
                raise UnityGameError("DATA field %d null value" % i)
        elif not 0 <= vi < lim:
            raise UnityGameError("DATA field %d value" % i)
    for i in range(ns):
        if not 0 <= struct.unpack_from("<i", b, so + i * 4)[0] < nstr:
            raise UnityGameError("DATA string %d" % i)
    for i in range(nr):
        if struct.unpack_from("<i", b, ro + i * 12 + 8)[0] < 0:
            raise UnityGameError("DATA reference %d" % i)



def _manifest_entries(sections_or_bytes):
    """MANI -> [(name, kind, size, sha, count)] ([] when the pack has no MANI)."""
    sec = sections_or_bytes
    if isinstance(sec, (bytes, bytearray)):
        sec = read_pack(bytes(sec))
    if "MANI" not in sec:
        return []
    b = sec["MANI"][0]
    n = sec["MANI"][1]
    if len(b) != MANI_HDR * 4 + n * MANI_W * 4:
        raise UnityGameError("MANI size")
    names = sec["STRS"][0].decode("utf-8").split("\n")
    out = []
    for i in range(n):
        w = struct.unpack_from("<%di" % MANI_W, b, MANI_HDR * 4 + i * MANI_W * 4)
        size = w[2] | ((w[3] & 0xFFFFFFFF) << 32)
        out.append(dict(name=names[w[0]], kind=names[w[1]], size=size, sha=names[w[4]], count=w[5]))
    return out


def _validate_manifest(s, nstr):
    """optional MANI: header, per-entry name / kind / sha references, positive size, non-negative record count."""
    if "MANI" not in s:
        return
    b, cnt = s["MANI"]
    if cnt < 0 or cnt > 64 or len(b) != MANI_HDR * 4 + cnt * MANI_W * 4:
        raise UnityGameError("MANI size")
    ver, n = struct.unpack_from("<2i", b, 0)
    if ver != 1 or n != cnt:
        raise UnityGameError("MANI header")
    for i in range(n):
        w = struct.unpack_from("<%di" % MANI_W, b, MANI_HDR * 4 + i * MANI_W * 4)
        size = w[2] | ((w[3] & 0xFFFFFFFF) << 32)
        if not (0 <= w[0] < nstr and 0 <= w[1] < nstr and 0 <= w[4] < nstr and w[5] >= 0):
            raise UnityGameError("MANI entry %d" % i)
        if size <= 0 or w[6] != 0 or w[7] != 0:
            raise UnityGameError("MANI entry %d values" % i)


def _part_slices(s, tag):
    """ASLC / TSLC -> [(global index, byte offset, byte count)]."""
    if tag not in s:
        raise UnityGameError("missing " + tag)
    b, n = s[tag]
    if len(b) != n * PART_SLICE_W * 4:
        raise UnityGameError(tag + " size")
    out = []
    for i in range(n):
        g, off, ln = struct.unpack_from("<3i", b, i * PART_SLICE_W * 4)
        out.append((g, off, ln))
    return out


def validate_part(b, main_sections=None):
    """full consistency check of an extra pack (kind 21); main_sections enables the global index / size checks. Returns the section dict."""
    s = read_part_pack(b)
    if "PINF" not in s or s["PINF"][1] != 1 or len(s["PINF"][0]) != PINF_W * 4:
        raise UnityGameError("PINF")
    ver, kind, cnt, _r = struct.unpack("<4i", s["PINF"][0])
    if ver != 1 or kind not in (PART_AUDIO, PART_TEXTURES) or cnt < 0:
        raise UnityGameError("PINF values")
    if kind == PART_AUDIO:
        tag, blob = "ASLC", "APCM"
    else:
        tag, blob = "TSLC", "TEXD"
    slices = _part_slices(s, tag)
    if len(slices) != cnt or blob not in s:
        raise UnityGameError("part records")
    blob_len = len(s[blob][0])
    if main_sections is not None:
        if kind == PART_AUDIO:
            aud = struct.unpack("<%di" % (main_sections["AUDI"][1] * AUDI_W), main_sections["AUDI"][0])
            for g, off, ln in slices:
                if not 0 <= g < main_sections["AUDI"][1] or ln % 4 or off < 0 or off + ln > blob_len:
                    raise UnityGameError("audio slice")
                frames = aud[g * AUDI_W + 2]
                if ln != frames * 4:
                    raise UnityGameError("audio slice frames")
        else:
            ti = struct.unpack("<%di" % (main_sections["TEXI"][1] * TEXI_W), main_sections["TEXI"][0])
            for g, off, ln in slices:
                if not 0 <= g < main_sections["TEXI"][1] or off < 0 or off + ln > blob_len:
                    raise UnityGameError("texture slice")
                w, h, mips = ti[g * TEXI_W:g * TEXI_W + 3]
                if ln != tex_bytes(w, h, mips):
                    raise UnityGameError("texture slice bytes")
    else:
        for _g, off, ln in slices:
            if off < 0 or ln < 0 or off + ln > blob_len:
                raise UnityGameError("part slice")
    return s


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
        self.env = None                               # optional ENV record: the scene's RenderSettings (see build_env)
        self.loct = None                              # optional LOCT section: utf-8 JSON of the profile-selected I2 localization terms (see i2_terms)
        self.prof = None                              # optional PROF section: utf-8 JSON (see build_profile / docs/unity_game_converter_MODULE.md)
        self.vertex_colour_mats = 0                   # materials that got F_VCOL because their (untextured) mesh carries vertex colours
        self.data = None                              # optional DATA section: merged data-object records (see collect_data_objects)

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

    def _sections(self, meta, tex_in_main=None, aud_in_main=None, mani=None):
        """all GUP1 sections. tex_in_main / aud_in_main = None means every record carries its data; a set of indices moves the
        remaining TEXD / AUDD bytes to an extra pack (TEXI bit7 / AUDI flag bit0) while the records stay in the main pack."""
        vpos, vnrm, vuv, vcol, idx = bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
        mesh_w, sub_w = [], []
        v0 = i0 = 0
        any_col = any(m["col"] for m in self.meshes)
        # a mesh's vertex colours are part of its look: an untextured material on such a mesh must apply them, even when the shader name
        # does not advertise vertex colour (ProBuilder-style meshes, baked tint / alpha tables). Materials with their own texture keep the
        # texture rule (a shader that ignores vertex colours must not suddenly darken a textured surface).
        for (mesh, ms, mc, _fl, _nm, _pos, _q, _sc, _lm) in self.nodes:
            if mesh < 0 or not self.meshes[mesh]["col"]:
                continue
            for k in range(mc):
                mat = self.mats[self.nmat[ms + k]]
                if mat["tex"] < 0 and mat["emtex"] < 0 and not (mat["flags"] & F_VCOL):
                    mat["flags"] |= F_VCOL
                    self.vertex_colour_mats += 1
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
        for i, t in enumerate(self.texs):
            if tex_in_main is not None and i not in tex_in_main:
                texi += struct.pack("<8i", t["w"], t["h"], t["mips"], 0, 0, t["flags"] | TEXI_EXTERNAL, t["name"], 0)
                continue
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
        for i, a in enumerate(self.audio):
            if aud_in_main is not None and i not in aud_in_main:
                audi += struct.pack("<8i", a["rate"], 1, len(a["pcm"]) // 4, 0, a["name"], AUDI_EXTERNAL, 0, 0)
                continue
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
        data_bytes = None
        if self.data is not None and PACK_REV >= 2:
            data_bytes, dcounts = data_section(self.data, self.name)
            meta["counts"]["data_classes"] = dcounts["classes"]
            meta["counts"]["data_objects"] = dcounts["objects"]
            meta["counts"]["data_fields"] = dcounts["fields"]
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
        if self.env is not None and PACK_REV >= 2:
            if len(self.env) != ENV_W:
                raise UnityGameError("ENV record %d words != %d" % (len(self.env), ENV_W))
            secs.append(("ENV ", struct.pack("<5i4f3f1f4f4f4f1f2i4i", *self.env), 1))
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
        if data_bytes is not None and PACK_REV >= 2:
            secs.append(("DATA", data_bytes, meta["counts"]["data_fields"]))
        if self.loct:
            secs.append(("LOCT", self.loct, 1))
        if mani:
            secs.append(("MANI", bytes(mani), (len(mani) - MANI_HDR * 4) // (MANI_W * 4)))
        return secs

    def build(self, meta):
        return write_pack(self._sections(meta))

    @staticmethod
    def _slice_groups(indices, sizes, limit, reserve):
        """greedy deterministic groups of indices whose payload bytes + reserve fit into limit."""
        groups, cur, used = [], [], 0
        for i in indices:
            sz = sizes[i]
            if sz + reserve > limit:
                raise UnityGameError("part item %d needs %d bytes > %d (string download cap)" % (i, sz + reserve, limit))
            if cur and used + sz + reserve > limit:
                groups.append(cur)
                cur, used = [], 0
            cur.append(i)
            used += sz
        if cur:
            groups.append(cur)
        return groups

    def _part(self, kind, name, indices, blob_tag, slice_tag, payload):
        table = bytearray()
        off = 0
        for i in indices:
            data = payload[i]
            table += struct.pack("<3i", i, off, len(data))
            off += len(data)
        pinf = struct.pack("<4i", 1, kind, len(indices), 0)
        secs = [("PINF", pinf, 1), (slice_tag, bytes(table), len(indices)), (blob_tag, b"".join(payload[i] for i in indices), off)]
        b = write_pack(secs, kind=PART_KIND, limit=MAX_PART * 4)      # the caller checks the real limit after building the manifest
        return dict(name=name, kind=("audio" if kind == PART_AUDIO else "textures"), size=len(b), sha=hashlib.sha1(b).hexdigest(),
                    count=len(indices), bytes=b)

    def build_bundle(self, meta, part_limit=MAX_PART):
        """-> (main pack bytes, [part dict(name, kind, size, sha, count, bytes)]). A pack over part_limit is split: clips go to
        AUDIO pack(s), then the highest texture indices go to texture pack(s), until the main pack fits; every file is <= part_limit."""
        all_secs = self._sections(meta)
        if _pack_size(all_secs) <= part_limit:
            return write_pack(all_secs, limit=part_limit), []
        reserve = min(64 * 1024, max(1024, part_limit // 16))
        all_tex = list(range(len(self.texs)))
        all_aud = list(range(len(self.audio)))
        tex_sel = set(all_tex)
        aud_sel = set()
        fixed = _pack_size(self._sections(meta, set(), set()))
        if fixed > part_limit - reserve:
            raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap" % (fixed, part_limit))
        data_sum = sum(len(t["data"]) for t in self.texs)
        for i in sorted(all_tex, reverse=True):
            if fixed + data_sum <= part_limit - reserve:
                break
            tex_sel.discard(i)
            data_sum -= len(self.texs[i]["data"])
        while True:
            ext_tex = [i for i in all_tex if i not in tex_sel]
            ext_aud = [i for i in all_aud if i not in aud_sel]
            tex_sizes = {i: len(self.texs[i]["data"]) for i in ext_tex}
            aud_sizes = {i: len(self.audio[i]["pcm"]) for i in ext_aud}
            parts = []
            pres = min(64 * 1024, max(1024, part_limit // 16))
            for n, group in enumerate(self._slice_groups(ext_tex, tex_sizes, part_limit, pres)):
                parts.append(self._part(PART_TEXTURES, "tex-%d" % n, group, "TEXD", "TSLC", [self.texs[i]["data"] for i in all_tex]))
            for n, group in enumerate(self._slice_groups(ext_aud, aud_sizes, part_limit, pres)):
                parts.append(self._part(PART_AUDIO, "audio-%d" % n, group, "APCM", "ASLC", [self.audio[i]["pcm"] for i in all_aud]))
            for p in parts:
                if p["size"] > part_limit:
                    raise UnityGameError("part %s %d bytes > %d (string download cap)" % (p["name"], p["size"], part_limit))
            mani = bytearray(struct.pack("<4i", 1, len(parts), 0, 0))
            for p in parts:
                mani += struct.pack("<8i", self.name(p["name"]), self.name(p["kind"]), p["size"] & 0xFFFFFFFF, (p["size"] >> 32) & 0xFFFFFFFF,
                                    self.name(p["sha"]), p["count"], 0, 0)
            secs = self._sections(meta, tex_sel, aud_sel, bytes(mani))
            main = write_pack(secs, limit=part_limit)
            if len(main) <= part_limit:
                return main, parts
            removable = [i for i in all_tex if i in tex_sel]
            if not removable:
                raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap" % (len(main), part_limit))
            tex_sel.discard(max(removable))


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


# ───────────────────────── sprites / lines -> flat meshes (generated, no pack change) ─────────────────────────
def sprite_mesh(rect_wh, pixels_to_units, pivot, uv_rect, tex_size, flip_x=False, flip_y=False):
    """SpriteRenderer -> mesh dict: one quad in the node's local XY plane (Unity sprites face -Z), vertices counter-clockwise seen
    from -Z. rect_wh = sprite m_Rect (w, h) in pixels, pivot = (x, y) normalised (0..1), uv_rect = (x, y, w, h) in atlas pixels,
    tex_size = (w, h) of the atlas texture. UVs are m_RD.textureRect / texture size; flipX / flipY mirror them."""
    ppu = float(pixels_to_units or 0.0) or 100.0
    w, h = float(rect_wh[0]) / ppu, float(rect_wh[1]) / ppu
    px, py = float(pivot[0]), float(pivot[1])
    x0, x1 = -px * w, (1.0 - px) * w
    y0, y1 = -py * h, (1.0 - py) * h
    tw, th = float(tex_size[0]) or 1.0, float(tex_size[1]) or 1.0
    u0, v0 = float(uv_rect[0]) / tw, float(uv_rect[1]) / th
    u1, v1 = (float(uv_rect[0]) + float(uv_rect[2])) / tw, (float(uv_rect[1]) + float(uv_rect[3])) / th
    if flip_x:
        u0, u1 = u1, u0
    if flip_y:
        v0, v1 = v1, v0
    v = [(x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0)]
    return dict(v=v, n=[(0.0, 0.0, -1.0)] * 4, uv=[(u0, v0), (u1, v0), (u1, v1), (u0, v1)], col=None, subs=[[0, 1, 2, 0, 2, 3]])


def line_mesh(points, width, loop=False, alignment=1, eye=None):
    """LineRenderer -> mesh dict: one flat triangle strip of `points` (node local space). width = widthMultiplier x first width-curve
    key. alignment 1 = TransformZ: the strip lies in the node's local XY plane (offset = (-dy, dx, 0)); alignment 0 = View: the
    offset is perpendicular to the segment AND to the direction towards `eye` (a point in the same local space; None falls back to
    the local XY plane). Joins are mitred (average of the neighbouring normals) and the mitre length is clamped to 2 x width."""
    pts = [(float(p[0]), float(p[1]), float(p[2])) for p in points]
    n = len(pts)
    width = float(width)
    if n < 2 or width <= 1e-9 or (loop and n < 3):
        return None
    segs = [(i, (i + 1) % n) for i in range(n)] if loop else [(i, i + 1) for i in range(n - 1)]
    dirs, segn = [], []
    for (i, j) in segs:
        dx, dy, dz = pts[j][0] - pts[i][0], pts[j][1] - pts[i][1], pts[j][2] - pts[i][2]
        L = math.sqrt(dx * dx + dy * dy + dz * dz)
        d = (dx / L, dy / L, dz / L) if L > 1e-9 else (1.0, 0.0, 0.0)
        dirs.append(d)
        nv = None
        if int(alignment) == 0 and eye is not None:
            mx, my, mz = (pts[i][0] + pts[j][0]) * 0.5, (pts[i][1] + pts[j][1]) * 0.5, (pts[i][2] + pts[j][2]) * 0.5
            ex, ey, ez = eye[0] - mx, eye[1] - my, eye[2] - mz
            nv = (d[1] * ez - d[2] * ey, d[2] * ex - d[0] * ez, d[0] * ey - d[1] * ex)        # d x e
            ln = math.sqrt(nv[0] ** 2 + nv[1] ** 2 + nv[2] ** 2)
            nv = (nv[0] / ln, nv[1] / ln, nv[2] / ln) if ln > 1e-6 else None
        if nv is None:                                          # TransformZ / View fallback: perpendicular inside local XY
            xy = math.hypot(d[0], d[1])
            nv = (-d[1] / xy, d[0] / xy, 0.0) if xy > 1e-9 else (1.0, 0.0, 0.0)
        segn.append(nv)
    half = width * 0.5
    offs = []
    for i in range(n):
        if not loop and i == 0:
            off = tuple(c * half for c in segn[0])
        elif not loop and i == n - 1:
            off = tuple(c * half for c in segn[-1])
        else:
            a, b = segn[(i - 1) % len(segn)], segn[i % len(segn)]
            mx, my, mz = a[0] + b[0], a[1] + b[1], a[2] + b[2]
            ln = math.sqrt(mx * mx + my * my + mz * mz)
            m = (mx / ln, my / ln, mz / ln) if ln > 1e-6 else b
            den = max(m[0] * b[0] + m[1] * b[1] + m[2] * b[2], 0.05)
            length = min(half / den, 2.0 * width)               # mitre clamp: never longer than 2 x width
            off = tuple(c * length for c in m)
        offs.append(off)
    # per-point plane normal: -cross(segment direction, offset direction) = the strip's front (-Z for a TransformZ line in XY)
    nrms = []
    for i in range(n):
        si = i if (loop or i < n - 1) else i - 1
        d = dirs[si]
        o = offs[i]
        ln = math.sqrt(o[0] ** 2 + o[1] ** 2 + o[2] ** 2)
        if ln <= 1e-9:
            nrms.append((0.0, 0.0, -1.0))
            continue
        ox, oy, oz = o[0] / ln, o[1] / ln, o[2] / ln
        nn = (d[1] * oz - d[2] * oy, d[2] * ox - d[0] * oz, d[0] * oy - d[1] * ox)               # d x o
        nn = (-nn[0], -nn[1], -nn[2])
        if int(alignment) == 0 and eye is not None:
            ex, ey, ez = eye[0] - pts[i][0], eye[1] - pts[i][1], eye[2] - pts[i][2]
            if nn[0] * ex + nn[1] * ey + nn[2] * ez < 0:
                nn = (-nn[0], -nn[1], -nn[2])
        nrms.append(nn)
    dist = [0.0]
    for (i, j) in segs[:max(0, n - 1)]:
        dist.append(dist[-1] + math.dist(pts[i], pts[j]))
    total = dist[-1] or 1.0
    v, uv = [], []
    for i, p in enumerate(pts):
        o = offs[i]
        u = dist[i] / total if i < len(dist) else 1.0
        v.append((p[0] + o[0], p[1] + o[1], p[2] + o[2])); uv.append((u, 1.0))
        v.append((p[0] - o[0], p[1] - o[1], p[2] - o[2])); uv.append((u, 0.0))
    tris = []
    for (i, j) in segs:
        a, b, c, d2 = 2 * i, 2 * i + 1, 2 * j, 2 * j + 1
        tris += [a, c, d2, a, d2, b]
    nout = [nrms[i] for i in range(n) for _ in range(2)]
    return dict(v=v, n=nout, uv=uv, col=None, subs=[tris])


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
        if not os.path.isfile(p) or f.startswith("._"):          # macOS resource forks of a copied install are not game data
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


def _ptr_type_name(ptr):
    """Unity class name of the object a PPtr points at ('' when unreadable): 'Texture2D', 'RenderTexture', ..."""
    if not ptr or not getattr(ptr, "path_id", 0):
        return ""
    try:
        o = ptr.deref()
        tn = getattr(getattr(o, "type", None), "name", "")
        if tn:
            return str(tn)
    except Exception:                                          # noqa: BLE001
        pass
    try:
        return ptr.read().__class__.__name__
    except Exception:                                          # noqa: BLE001
        return ""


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
    # skinning: UnityPy 1.25 exposes (variable length) bone index / weight tuples on the MeshHandler
    bi = bw = None
    idx, wts = getattr(h, "m_BoneIndices", None), getattr(h, "m_BoneWeights", None)
    if idx and wts and len(idx) == len(v) and len(wts) == len(v):
        bi = [tuple(int(i) for i in p) for p in idx]
        bw = [tuple(float(x) for x in p) for p in wts]
    return dict(v=v, n=n, uv=uv, col=col, subs=subs, uv1=uv1, bi=bi, bw=bw)


def bake_skinned_mesh(mesh, bone_world, bind_poses, render_matrix):
    """STATIC bake of a skinned mesh in the pose stored in the scene file (no animation / blend shapes).

    For every vertex with bone weights (the MeshHandler's bone indices / weights, see _mesh_from_unity):
        v_world = sum_i w_i * (World(bone_i) * bindpose_i) * v
    normals use the same weighted matrices' 3x3 part and are renormalised; vertices without any usable weight (mesh without skin data,
    or a mesh whose renderer lists no bones) fall back to the rigid transform World(renderer transform) * v. bind_poses are mesh
    m_BindPose entries (row-major, see mat4_rows). Returns a new mesh dict (same uv / colours / submeshes) without the bone fields."""
    verts = list(mesh.get("v") or ())
    normals = mesh.get("n")
    bi, bw = mesh.get("bi"), mesh.get("bw")
    skinned = bool(bone_world and bind_poses and bi is not None and bw is not None and len(bi) == len(verts) and len(bw) == len(verts))
    combos = []
    if skinned:
        for i in range(min(len(bone_world), len(bind_poses))):
            w, bp = bone_world[i], bind_poses[i]
            combos.append(mat_mul(w, bp) if w is not None and bp is not None else None)
    out_v, out_n = [], []
    for k, p in enumerate(verts):
        m, total = None, 0.0
        if skinned:
            acc = [[0.0] * 4 for _ in range(4)]
            for bidx, w in zip(bi[k], bw[k]):
                try:
                    bidx, w = int(bidx), float(w)
                except (TypeError, ValueError):
                    continue
                if w == 0.0 or not 0 <= bidx < len(combos) or combos[bidx] is None:
                    continue
                src = combos[bidx]
                for i in range(4):
                    row, srow = acc[i], src[i]
                    row[0] += w * srow[0]
                    row[1] += w * srow[1]
                    row[2] += w * srow[2]
                    row[3] += w * srow[3]
                total += w
            if total > 0.0:
                m = acc
        if m is None:                                          # no bone weights / no bones: rigid world transform
            m = render_matrix
        out_v.append(mat_apply(m, p))
        if normals and k < len(normals):
            out_n.append(mat_apply_dir(m, normals[k]))
    out = dict(mesh)
    out["v"] = out_v
    out["n"] = out_n if normals else None
    out.pop("bi", None)
    out.pop("bw", None)
    return out


def _decode_texture(tex_obj, cap=0, flags_default=0, with_mips=True):
    """Texture2D -> dict(w, h, mips, flags, data, ...) (RGBA32, rows bottom-up, box-filtered mip chain) or None.
    cap <= 0 / None = the ORIGINAL size (no downscaling); a positive cap is a forced downscale (pack size limit) and is reported in
    dict(src_w, src_h, capped). The texture's own import settings are kept: filter mode (Point / Bilinear / Trilinear), wrap mode
    (Repeat / Clamp / Mirror), mip count (m_MipCount, one level when the texture has no mips) and sRGB vs linear (m_ColorSpace)."""
    from PIL import Image
    try:
        img = tex_obj.image
    except Exception:                                          # noqa: BLE001
        return None
    if img is None or img.width < 1 or img.height < 1:
        return None
    img = img.convert("RGBA")
    src_w, src_h = img.size
    capped = False
    if cap and max(img.size) > int(cap):
        k = float(cap) / max(img.size)
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.BOX)
        capped = True
    img = img.transpose(Image.FLIP_TOP_BOTTOM)                 # UnityPy returns top-down, Texture2D raw data is bottom-up
    w, h = img.size
    has_alpha = img.getchannel("A").getextrema()[0] < 255
    data = bytearray(img.tobytes())
    ts = getattr(tex_obj, "m_TextureSettings", None)
    count = getattr(tex_obj, "m_MipCount", None)
    if count is None:                                          # older serializations: m_MipMap tells whether mips exist at all
        count = 0 if getattr(tex_obj, "m_MipMap", True) else 1
    want = mip_levels(w, h, count) if with_mips else 1
    mips, cur = 1, img
    while mips < want and (cur.width > 1 or cur.height > 1):
        cur = cur.resize((max(1, cur.width // 2), max(1, cur.height // 2)), Image.BOX)
        data += cur.tobytes()
        mips += 1
    fl = texi_flags(has_alpha, int(getattr(ts, "m_FilterMode", 1) if ts is not None else 1),
                    int(getattr(ts, "m_WrapU", 0) if ts is not None else 0),
                    int(getattr(ts, "m_WrapV", 0) if ts is not None else 0),
                    getattr(tex_obj, "m_ColorSpace", -1) if getattr(tex_obj, "m_ColorSpace", None) is not None else -1,
                    flags_default)
    cs = getattr(tex_obj, "m_ColorSpace", None)
    return dict(w=w, h=h, mips=mips, flags=fl, data=bytes(data), src_w=src_w, src_h=src_h, capped=capped,
                srgb=None if cs is None else int(cs) != 0, filter=int(getattr(ts, "m_FilterMode", 1) if ts is not None else 1),
                wrap=[int(getattr(ts, "m_WrapU", 0) if ts is not None else 0), int(getattr(ts, "m_WrapV", 0) if ts is not None else 0)])


def _img_texture(img, point=True, name=-1):
    """PIL RGBA image (top-down) -> pack texture dict (RGBA32 bottom-up, full box mip chain), like _decode_texture."""
    from PIL import Image
    img = img.convert("RGBA").transpose(Image.FLIP_TOP_BOTTOM)
    w, h = img.size
    data, cur, mips = bytearray(img.tobytes()), img, 1
    want = mip_levels(w, h, 0)
    while mips < want and (cur.width > 1 or cur.height > 1):
        cur = cur.resize((max(1, cur.width // 2), max(1, cur.height // 2)), Image.BOX)
        data += cur.tobytes()
        mips += 1
    has_alpha = img.getchannel("A").getextrema()[0] < 255
    return dict(w=w, h=h, mips=mips, flags=texi_flags(has_alpha, 0 if point else 1, 1, 1), data=bytes(data), src_w=w, src_h=h, capped=False, name=name)


def render_prefab_icons(data_dir, spec, log=print):
    """Generic: icons of game prefabs whose look is a (skinned) 3D model the game shows through its own camera (CloverPit: the reel symbols
    rendered by the slot's orthographic ScreenCamera into a RenderTexture). spec (profile "icon_renders"):
      file: asset file holding the prefabs; size: icon pixels; center [x, y] + extent: the prefab-space square rendered (view from -Z, x right, y up,
      orthographic, like a camera looking +Z); items {icon name: prefab GameObject name or {"prefab": name, "fit": true, "pad": 0.1}}.
    A dict item with fit=true ignores the spec-wide center / extent and derives them from the prefab's own mesh bounds in that view: center =
    bounds centre, extent = max(width, height) x (1 + pad). Only MeshRenderer / SkinnedMeshRenderer geometry counts (SpriteRenderer glows do not
    widen the icon); a prefab whose root has no renderer contributes through its renderer children.
    Every MeshRenderer / SkinnedMeshRenderer (bind pose) below the prefab root is rasterised with a z-buffer, its main texture sampled point-filtered and
    its emission map added (albedo x _Color + emission x _EmissionColor, unlit: the painted colours); SpriteRenderers (e.g. a shadow glow) are drawn
    first as textured quads with their colour. -> {icon name: PIL RGBA image}. Read-only on the game files."""
    import numpy as np
    from PIL import Image
    UnityPy = _unitypy()
    env = UnityPy.load(os.path.join(data_dir, spec["file"]))
    size = int(spec.get("size", 128))
    cx, cy = (float(v) for v in spec.get("center", (0.0, 0.0)))
    ext = float(spec.get("extent", 1.0))
    tr, gobj, go_t = {}, {}, {}
    rends = []
    for o in env.objects:
        t = o.type.name
        if t in ("Transform", "RectTransform"):
            d = o.read()
            tr[o.path_id] = d
            go_t[d.m_GameObject.path_id] = o.path_id
        elif t == "GameObject":
            gobj[o.path_id] = o
        elif t in ("MeshRenderer", "SkinnedMeshRenderer", "SpriteRenderer"):
            rends.append(o)

    def wm(tid, stop):
        d = tr[tid]
        m = mat_trs((d.m_LocalPosition.x, d.m_LocalPosition.y, d.m_LocalPosition.z), (d.m_LocalRotation.x, d.m_LocalRotation.y, d.m_LocalRotation.z, d.m_LocalRotation.w),
                    (d.m_LocalScale.x, d.m_LocalScale.y, d.m_LocalScale.z))
        if tid == stop:
            return mat_identity()                              # prefab space = the root's local space
        f = d.m_Father.path_id
        return mat_mul(wm(f, stop), m) if f in tr else m

    def under(tid, root):
        seen = set()
        while tid in tr and tid not in seen:
            if tid == root:
                return True
            seen.add(tid)
            tid = tr[tid].m_Father.path_id
        return False

    texcache = {}

    def tex_arr(ptr):
        k = _ptr_key(ptr)
        if k is None:
            return None
        if k not in texcache:
            try:
                texcache[k] = np.asarray(ptr.read().image.convert("RGBA"), dtype=np.float32) / 255.0
            except Exception:                                  # noqa: BLE001
                texcache[k] = None
        return texcache[k]

    def mat_info(mp):
        try:
            m = mp.read()
        except Exception:                                      # noqa: BLE001
            return None
        sp = m.m_SavedProperties
        texs = {k: v for k, v in sp.m_TexEnvs}
        cols = {k: (v.r, v.g, v.b, v.a) for k, v in sp.m_Colors}
        main = texs.get("_MainTex")
        em = texs.get("_EmissionMap")
        kw = set(getattr(m, "m_ValidKeywords", None) or []) | set(str(getattr(m, "m_ShaderKeywords", "") or "").split())
        return dict(main=tex_arr(main.m_Texture) if main is not None else None, color=np.array(cols.get("_Color", (1, 1, 1, 1)), dtype=np.float32),
                    em=tex_arr(em.m_Texture) if (em is not None and "_EMISSION" in kw) else None,
                    emc=np.array((cols.get("_EmissionColor") or cols.get("_Emission") or (0, 0, 0, 1))[:3], dtype=np.float32))

    def sample(arr, u, v):
        h, w = arr.shape[:2]
        x = np.clip((np.mod(u, 1.0) * w).astype(np.int32), 0, w - 1)
        y = np.clip(((1.0 - np.mod(v, 1.0)) * h).astype(np.int32), 0, h - 1)
        return arr[y, x]

    out = {}
    for icon, item in spec.get("items", {}).items():
        if isinstance(item, dict):
            prefab, fit, pad = item.get("prefab", ""), bool(item.get("fit")), float(item.get("pad", 0.0))
        else:
            prefab, fit, pad = item, False, 0.0
        root_go = next((g for g in gobj.values() if g.read().m_Name == prefab), None)
        if root_go is None or root_go.path_id not in go_t:
            log("icon_renders: prefab %r not found" % prefab)
            continue
        root = go_t[root_go.path_id]
        rgba = np.zeros((size, size, 4), dtype=np.float32)
        zbuf = np.full((size, size), np.inf, dtype=np.float32)
        tris = []                                             # (sprite first) -> list of (verts3, uvs, mat or sprite colour, kind)
        fit_verts = []                                        # prefab-space mesh vertices for the fit bounds (no sprites)
        for r in rends:
            d = r.read()
            gid = d.m_GameObject.path_id
            if gid not in go_t or not under(go_t[gid], root) or not getattr(d, "m_Enabled", 1):
                continue
            m = wm(go_t[gid], root)
            if r.type.name == "SpriteRenderer":
                try:
                    spr = d.m_Sprite.read()
                    arr = tex_arr(spr.m_RD.texture)
                    w_u = spr.m_Rect.width / spr.m_PixelsToUnits
                    h_u = spr.m_Rect.height / spr.m_PixelsToUnits
                except Exception:                              # noqa: BLE001
                    continue
                c = d.m_Color
                q = [mat_apply(m, p) for p in ((-w_u / 2, -h_u / 2, 0), (w_u / 2, -h_u / 2, 0), (w_u / 2, h_u / 2, 0), (-w_u / 2, h_u / 2, 0))]
                uv = [(0, 0), (1, 0), (1, 1), (0, 1)]
                info = dict(main=arr, color=np.array((c.r, c.g, c.b, c.a), dtype=np.float32), em=None, emc=np.zeros(3, np.float32), sprite=True)
                tris.append((0, [q[0], q[1], q[2]], [uv[0], uv[1], uv[2]], info))
                tris.append((0, [q[0], q[2], q[3]], [uv[0], uv[2], uv[3]], info))
                continue
            mesh_ptr = d.m_Mesh if r.type.name == "SkinnedMeshRenderer" else None
            if mesh_ptr is None:
                go = gobj[gid].read()
                for c in go.m_Component:
                    x = c.component.deref() if hasattr(c, "component") else None
                    if x is not None and x.type.name == "MeshFilter":
                        mesh_ptr = x.read().m_Mesh
            try:
                mesh = _mesh_from_unity(mesh_ptr.read())
            except Exception:                                  # noqa: BLE001
                mesh = None
            if not mesh or not mesh["uv"]:
                continue
            vw = [mat_apply(m, v) for v in mesh["v"]]
            if fit:
                fit_verts.extend(vw)
            for si, sub in enumerate(mesh["subs"]):
                info = mat_info(d.m_Materials[min(si, len(d.m_Materials) - 1)]) if d.m_Materials else None
                if info is None:
                    continue
                for t in range(0, len(sub) - 2, 3):
                    a, b, c2 = sub[t], sub[t + 1], sub[t + 2]
                    tris.append((1, [vw[a], vw[b], vw[c2]], [mesh["uv"][a], mesh["uv"][b], mesh["uv"][c2]], info))
        icx, icy, iext = cx, cy, ext
        if fit and fit_verts:
            x0, x1 = min(v[0] for v in fit_verts), max(v[0] for v in fit_verts)
            y0, y1 = min(v[1] for v in fit_verts), max(v[1] for v in fit_verts)
            if x1 - x0 > 1e-9 or y1 - y0 > 1e-9:
                icx, icy, iext = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) * (1.0 + pad)
        ys, xs = np.mgrid[0:size, 0:size]
        px = icx - iext / 2 + (xs + 0.5) / size * iext
        py = icy + iext / 2 - (ys + 0.5) / size * iext
        tris.sort(key=lambda x: x[0])
        for kind, v, uv, info in tris:
            (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = v
            den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(den) < 1e-12:
                continue
            w0 = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / den
            w1 = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / den
            w2 = 1.0 - w0 - w1
            inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            if not inside.any():
                continue
            z = w0 * z0 + w1 * z1 + w2 * z2
            u = w0 * uv[0][0] + w1 * uv[1][0] + w2 * uv[2][0]
            vv = w0 * uv[0][1] + w1 * uv[1][1] + w2 * uv[2][1]
            col = sample(info["main"], u, vv) * info["color"] if info["main"] is not None else np.broadcast_to(info["color"], u.shape + (4,)).copy()
            if info.get("sprite"):                             # alpha-blended glow under the models, no depth
                a = col[..., 3:4] * inside[..., None]
                rgba[..., :3] = rgba[..., :3] * (1 - a) + col[..., :3] * a
                rgba[..., 3:4] = rgba[..., 3:4] + a * (1 - rgba[..., 3:4])
                continue
            if info["em"] is not None:
                col = col.copy()
                col[..., :3] = np.clip(col[..., :3] + sample(info["em"], u, vv)[..., :3] * info["emc"], 0, 1)
            draw = inside & (z < zbuf) & (col[..., 3] >= 0.5)
            zbuf[draw] = z[draw]
            rgba[draw, :3] = col[draw, :3]
            rgba[draw, 3] = 1.0
        out[icon] = Image.fromarray((np.clip(rgba, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")
    return out


def _tmp_font_chain(primary_key, primary_ft, fallbacks_of):
    """TMP fallback order: depth first, each font's own m_FallbackFontAssetTable in list order, duplicates / cycles skipped.
    primary_key is the first font; fallbacks_of(key, typetree) -> [(key, typetree)]."""
    out, seen = [], {primary_key}

    def walk(key, ft):
        for fk, fft in fallbacks_of(key, ft):
            if fk in seen:
                continue
            seen.add(fk)
            out.append((fk, fft))
            walk(fk, fft)
    walk(primary_key, primary_ft)
    return out


def _tmp_glyph_table(fonts):
    """fonts = [(typetree, [atlas descriptor])] in fallback order; a descriptor is {tex: texture name, atlas: [w, h]} and a glyph's own
    m_AtlasIndex selects one of its font's descriptors. A character takes the FIRST font in the chain that has it. -> (g, atlases).
    g[unicode] = [x, y, w, h, bearingX, bearingY, advance]; a glyph from a non-primary atlas gets the atlas index appended (8th value),
    so the existing 7-value primary entries stay exactly as old worlds read them (glyph rect in atlas pixels, y from the BOTTOM)."""
    g, atlases = {}, []
    for ft, descs in fonts:
        off = len(atlases)
        atlases.extend(descs)
        gl = {gg["m_Index"]: gg for gg in ft.get("m_GlyphTable", [])}
        for c in ft.get("m_CharacterTable", []):
            uni = str(int(c["m_Unicode"]))
            if uni in g:
                continue
            gg = gl.get(c["m_GlyphIndex"])
            if gg is None:
                continue
            m, r = gg["m_Metrics"], gg["m_GlyphRect"]
            vals = [r["m_X"], r["m_Y"], r["m_Width"], r["m_Height"], round(m["m_HorizontalBearingX"], 3),
                    round(m["m_HorizontalBearingY"], 3), round(m["m_HorizontalAdvance"], 3)]
            ai = off + int(gg.get("m_AtlasIndex", 0) or 0)
            if ai:
                vals.append(ai)
            g[uni] = vals
    return g, atlases


def tmp_glyph_fonts(data_dir, spec, gen, log=print):
    """Generic: TextMesh Pro fonts a world draws itself (Udon cannot build a TMP_FontAsset, so the world lays out glyph quads on the game's SDF atlas).
    spec (profile "glyph_fonts"): {font name: {"file": asset file}}. -> {font name: ([(atlas texture object, texture key, descriptor)], info dict for PROF)}.
    A character missing from the font is taken from the first asset in its m_FallbackFontAssetTable chain that has it (depth first, TMP order),
    so e.g. FontMain's U+20AC comes from 'FontMain Cyrillic'. info = {tex: "<name>_atlas", atlas: [w, h], atlases: [{tex, atlas}, ...],
    point, line, asc, desc, pad, sdf, g: {unicode: [x, y, w, h, bearingX, bearingY, advance(, atlas index)]}} (primary atlas is index 0;
    the old tex / atlas / g keys are unchanged for it)."""
    UnityPy = _unitypy()
    out = {}
    for fname, fs in (spec or {}).items():
        if fname.startswith("_"):
            continue
        env = UnityPy.load(os.path.join(data_dir, fs["file"]))
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read(check_read=False)
                if d.m_Name != fname or d.m_Script.read().m_ClassName != "TMP_FontAsset":
                    continue
                ft = _mono_typetree(o, gen, "Unity.TextMeshPro", "TMPro", "TMP_FontAsset")
            except Exception:                                  # noqa: BLE001
                continue
            ats0 = ft.get("m_AtlasTextures") or []
            if not ats0 or not ats0[0].get("m_PathID"):
                continue
            from UnityPy.classes import PPtr

            def atlases_of(fo, ftt, base):
                texs = ftt.get("m_AtlasTextures") or []
                res = []
                for i, a in enumerate(texs):
                    desc = dict(tex=base + "_atlas" if i == 0 else base + "_atlas%d" % i,
                                atlas=[int(ftt.get("m_AtlasWidth", 0)), int(ftt.get("m_AtlasHeight", 0))])
                    tobj = key = None
                    if a.get("m_PathID"):
                        try:
                            tobj = PPtr(m_FileID=a["m_FileID"], m_PathID=a["m_PathID"], assetsfile=fo.assets_file).deref()
                            key = (os.path.basename(tobj.assets_file.name), tobj.path_id)
                        except Exception:                  # noqa: BLE001
                            tobj = key = None
                    res.append((tobj, key, desc))
                return res

            font_obj = {(os.path.basename(o.assets_file.name), o.path_id): o}
            font_meta = {}

            def fallbacks_of(key, ftt):
                res = []
                src = font_obj[key]
                for a in ftt.get("m_FallbackFontAssetTable") or []:
                    if not a.get("m_PathID"):
                        continue
                    try:
                        fo = PPtr(m_FileID=a["m_FileID"], m_PathID=a["m_PathID"], assetsfile=src.assets_file).deref()
                        fd = fo.read(check_read=False)
                        if fd.m_Script.read().m_ClassName != "TMP_FontAsset":
                            continue
                        fk = (os.path.basename(fo.assets_file.name), fo.path_id)
                        fft = _mono_typetree(fo, gen, "Unity.TextMeshPro", "TMPro", "TMP_FontAsset")
                        font_obj[fk] = fo
                        font_meta[fk] = (fo, fd.m_Name)
                        res.append((fk, fft))
                    except Exception:                      # noqa: BLE001 - a broken fallback pointer must not hide the primary font
                        continue
                return res

            chain = [(ft, o, fname)] + [(fft, font_meta[k][0], font_meta[k][1]) for k, fft in _tmp_font_chain(
                (os.path.basename(o.assets_file.name), o.path_id), ft, fallbacks_of)]
            entries, fonts = [], []
            for ftt, fo, base in chain:
                ats = atlases_of(fo, ftt, base)
                entries.extend(ats)
                fonts.append((ftt, [desc for _t, _k, desc in ats]))
            table, atlases = _tmp_glyph_table(fonts)
            face = ft.get("m_FaceInfo", {})
            out[fname] = (entries, dict(
                tex=atlases[0]["tex"], atlas=atlases[0]["atlas"], atlases=atlases, point=face.get("m_PointSize", 0),
                line=round(face.get("m_LineHeight", 0), 3), asc=round(face.get("m_AscentLine", 0), 3), desc=round(face.get("m_DescentLine", 0), 3),
                pad=int(ft.get("m_AtlasPadding", 0)), sdf=int(ft.get("m_AtlasRenderMode", 0)) >= 4096, g=table))
            break
        else:
            log("glyph_fonts: TMP font %r not found in %s" % (fname, fs.get("file")))
    return out


def tmp_sprite_icons(data_dir, spec, gen, log=print):
    """Generic: sprites of a TMP_SpriteAsset (inline "<sprite name=...>" icons of the game's texts) cropped to their own textures.
    spec (profile "tmp_sprites"): {"file", "asset": sprite asset name, "names": [...]} -> {"TMPSprite_<name>": PIL RGBA image}."""
    UnityPy = _unitypy()
    out = {}
    if not spec:
        return out
    env = UnityPy.load(os.path.join(data_dir, spec["file"]))
    want = set(spec.get("names", ()))
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read(check_read=False)
            if d.m_Name != spec["asset"] or d.m_Script.read().m_ClassName != "TMP_SpriteAsset":
                continue
            tt = _mono_typetree(o, gen, "Unity.TextMeshPro", "TMPro", "TMP_SpriteAsset")
        except Exception:                                      # noqa: BLE001
            continue
        from UnityPy.classes import PPtr
        sheet = PPtr(m_FileID=tt["spriteSheet"]["m_FileID"], m_PathID=tt["spriteSheet"]["m_PathID"], assetsfile=o.assets_file).deref().read().image.convert("RGBA")
        gl = {g["m_Index"]: g for g in (tt.get("m_GlyphTable") or tt.get("m_SpriteGlyphTable") or [])}
        for c in tt.get("m_SpriteCharacterTable", []):
            if c.get("m_Name") not in want:
                continue
            g = gl.get(c["m_GlyphIndex"])
            if g is None:
                continue
            r = g["m_GlyphRect"]
            x, y, w, h = r["m_X"], r["m_Y"], r["m_Width"], r["m_Height"]
            m = g.get("m_Metrics", {})
            img = sheet.crop((x, sheet.height - y - h, x + w, sheet.height - y))   # GlyphRect y counts from the bottom
            img.info["metrics"] = [w, h, m.get("m_HorizontalBearingX", 0.0), m.get("m_HorizontalBearingY", float(h)), m.get("m_HorizontalAdvance", float(w)),
                                   (tt.get("m_FaceInfo") or {}).get("m_PointSize", 0) or h]
            out["TMPSprite_" + c["m_Name"]] = img
        break
    missing = want - {k[len("TMPSprite_"):] for k in out}
    if missing:
        log("tmp_sprites: missing %s" % sorted(missing))
    return out


def _audio_resource(clip, data_dir=""):
    """raw bytes of an AudioClip resource (m_Resource.m_Source / offset / size) or its inline m_AudioData."""
    res = getattr(clip, "m_Resource", None)
    if res is not None and data_dir:
        src = getattr(res, "m_Source", "") or ""
        off = int(getattr(res, "m_Offset", 0) or 0)
        size = int(getattr(res, "m_Size", 0) or 0)
        p = os.path.join(data_dir, src)
        if size > 0 and src and os.path.isfile(p):
            with open(p, "rb") as fh:
                fh.seek(off)
                b = fh.read(size)
            if b:
                return b
    ad = getattr(clip, "m_AudioData", None)
    return bytes(ad) if ad else None


def _pcm_from_wav(wav, rate_cap):
    """WAV bytes -> dict(rate, pcm float32 mono) (RMS-free channel average + box rate reduction) or None."""
    import io, wave, array
    try:
        with wave.open(io.BytesIO(bytes(wav))) as w:
            ch, sw, sr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(nf)
    except Exception:                                          # noqa: BLE001
        return None
    if ch < 1 or sw not in (1, 2):
        return None
    a = array.array("h")
    if sw == 1:
        a = array.array("h", ((b - 128) << 8 for b in raw))
    else:
        a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    mono = [int(sum(a[i:i + ch]) / ch) for i in range(0, len(a) - ch + 1, ch)] if ch > 1 else list(a)
    step = max(1, sr // rate_cap)
    if step > 1:
        mono = [int(sum(mono[i:i + step]) / len(mono[i:i + step])) for i in range(0, len(mono), step)]
        sr //= step
    return dict(rate=sr, pcm=struct.pack("<%df" % len(mono), *[x / 32768.0 for x in mono]))


def _decode_audio(clip, rate_cap, data_dir=""):
    """AudioClip -> dict(rate, pcm float32 mono) or None. Tries the clip's raw resource first (a plain WAV is parsed here, so clips
    FMOD rejects still decode), then UnityPy's fmod_toolkit samples path. Needs data_dir for streamed (m_Resource) clips."""
    raw = None
    try:
        raw = _audio_resource(clip, data_dir)
    except Exception:                                          # noqa: BLE001
        raw = None
    if raw and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        r = _pcm_from_wav(raw, rate_cap)
        if r is not None:
            return r
    if raw:
        try:                                                   # FSB5 / Ogg / m4a: decode the resource we read ourselves (no environment reader needed)
            import fmod_toolkit
            smp = fmod_toolkit.raw_to_wav(raw, getattr(clip, "m_Name", "clip"), int(getattr(clip, "m_Channels", 1) or 2),
                                          int(getattr(clip, "m_Frequency", 44100) or 44100))
            r = _pcm_from_wav(smp[sorted(smp)[0]], rate_cap) if smp else None
            if r is not None:
                return r
        except Exception:                                      # noqa: BLE001
            pass
    try:
        samples = clip.samples
    except Exception:                                          # noqa: BLE001
        return None
    if not samples:
        return None
    return _pcm_from_wav(samples[sorted(samples)[0]], rate_cap)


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
        mdir = os.path.join(data_dir, "Managed")
        if os.path.isdir(mdir):
            # one DLL at a time (UnityPy's load_local_dll_folder stops at the first file it cannot load, e.g. macOS "._X.dll" resource
            # forks of a copied install or a native plugin in Managed/ -> no type trees at all -> a pack without DATA / TEXT / FONT)
            ok = 0
            for f in sorted(os.listdir(mdir)):
                if not f.lower().endswith(".dll") or f.startswith("._"):
                    continue
                try:
                    with open(os.path.join(mdir, f), "rb") as fh:
                        g.load_dll(fh.read())
                    ok += 1
                except Exception:                              # noqa: BLE001
                    pass
            if ok == 0:
                return None
        else:
            g.load_local_game(os.path.dirname(os.path.normpath(data_dir)))
        return g
    except Exception:                                          # noqa: BLE001
        return None


def _mono_typetree(o, gen, asm, ns, cls):
    return o.read_typetree(gen.get_nodes_up(asm, (ns + "." + cls) if ns else cls))


# ───────────────────────── data objects (ScriptableObject / MonoBehaviour serialized fields -> DATA) ─────────────────────────
# The game's own data often lives in serialized fields, not code. This collects every game MonoBehaviour (and ScriptableObject asset, which UnityPy also
# reports as type MonoBehaviour with m_GameObject = 0), flattens nested structs / arrays into field paths ("symbolsData[2].spawnChance") and stores the leaves
# in per-class parallel value pools (ints / floats / strings / references). The JSON is for humans and the companion's report; the DATA pack section is what
# the world reads (GsvrUnityPack.DataInt / DataFloat / DataString / DataRef by class + field).
_DATA_SKIP = frozenset(("m_ObjectHideFlags", "m_CorrespondingSourceObject", "m_PrefabInstance", "m_PrefabAsset", "m_GameObject", "m_Script", "m_Name"))
_DATA_MAX_DEPTH = 64


def _i64(v):
    """wrap a Python int to a signed 64 bit value (Unity path ids and .NET long fields)."""
    v = int(v) & ((1 << 64) - 1)
    return v - (1 << 64) if v >= (1 << 63) else v


def _i32(v):
    """wrap a Python int to a signed 32 bit word (object record path id halves)."""
    v = int(v) & 0xFFFFFFFF
    return v - (1 << 32) if v >= (1 << 31) else v


def _data_ptr(v):
    return isinstance(v, dict) and "m_FileID" in v and "m_PathID" in v


def _norm_data_value(v, depth=0):
    """UnityPy typetree value -> JSON-safe value: PPtr -> {"$ref": pathId, "$file": fileId}, bytes -> {"$bytes": base64}, non-finite float -> null."""
    if depth > _DATA_MAX_DEPTH:
        return None
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, (bytes, bytearray)):
        return {"$bytes": base64.b64encode(bytes(v)).decode("ascii")}
    if _data_ptr(v):
        return {"$ref": _i64(v.get("m_PathID", 0)), "$file": int(v.get("m_FileID", 0))}
    if isinstance(v, (list, tuple)):
        return [_norm_data_value(x, depth + 1) for x in v]
    if isinstance(v, dict):
        return {str(k): _norm_data_value(x, depth + 1) for k, x in v.items()}
    return str(v)


def _flatten_data(tree, prefix=""):
    """normalised tree -> [(field path, DATA_* type, value)]. Arrays also get one ARRAY row carrying their length (world side iterates without guessing)."""
    out = []
    if isinstance(tree, dict) and "$ref" in tree and "$file" in tree and len(tree) == 2:
        if prefix:
            out.append((prefix, DATA_REF, tree))
    elif isinstance(tree, dict) and "$bytes" in tree and len(tree) == 1:
        if prefix:
            out.append((prefix, DATA_BYTES, tree["$bytes"]))
    elif isinstance(tree, dict):
        for k, v in tree.items():
            out += _flatten_data(v, (prefix + "." + k) if prefix else k)
    elif isinstance(tree, list):
        if prefix:
            out.append((prefix, DATA_ARRAY, len(tree)))
        for i, v in enumerate(tree):
            out += _flatten_data(v, "%s[%d]" % (prefix, i))
    elif tree is None:
        if prefix:
            out.append((prefix, DATA_NULL, None))
    elif isinstance(tree, bool):
        if prefix:
            out.append((prefix, DATA_BOOL, 1 if tree else 0))
    elif isinstance(tree, int):
        if prefix:
            out.append((prefix, DATA_INT, _i64(tree)))
    elif isinstance(tree, float):
        if prefix:
            out.append((prefix, DATA_FLOAT, tree))
    elif isinstance(tree, str):
        if prefix:
            out.append((prefix, DATA_STRING, tree))
    return out


def _iter_data_refs(tree):
    """every {"$ref", "$file"} wrapper of a normalised data tree."""
    if isinstance(tree, dict):
        if "$ref" in tree and "$file" in tree:
            yield tree
            return
        for v in tree.values():
            yield from _iter_data_refs(v)
    elif isinstance(tree, list):
        for v in tree:
            yield from _iter_data_refs(v)


def referenced_clip_keys(records, clip_keys, externals_by_file):
    """(asset file, path id) of every AudioClip a data-object reference points at. `clip_keys` = all (file, path id) AudioClip keys,
    `externals_by_file` = file name -> external file names (PPtr m_FileID order). Pure; the export uses it to select the audio set."""
    out = set()
    for r in records:
        base = os.path.basename(r.get("file", ""))
        ext = externals_by_file.get(base, ())
        for ref in _iter_data_refs(r.get("tree")):
            fid = int(ref.get("$file", 0) or 0)
            if fid == 0:
                target = base
            elif 0 < fid <= len(ext):
                target = ext[fid - 1]
            else:
                continue
            key = (target, _i64(ref.get("$ref", 0)))
            if key in clip_keys:
                out.add(key)
    return out


def _externals_of(objs):
    """basenames of a file's external assets in PPtr m_FileID order (from its first object's assets_file)."""
    try:
        return [os.path.basename(x.path) for x in objs[0].assets_file.externals]
    except Exception:                                          # noqa: BLE001
        return []


def data_objects_from_objects(objs, file_name="", gen=None, go_path=None, go_name=None, include_assemblies=GAME_ASSEMBLIES, rep=None):
    """one loaded file -> data-object records. `go_path(gid)` / `go_name(gid)` describe the scene hierarchy (assets use the file name). Read-only."""
    out = []
    if gen is None:
        return out
    for o in objs:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read(check_read=False)
            sc = d.m_Script.read()
        except Exception:                                          # noqa: BLE001
            if rep is not None:
                rep["data_unreadable"] = rep.get("data_unreadable", 0) + 1
            continue
        asm, ns, cls = getattr(sc, "m_AssemblyName", "") or "", getattr(sc, "m_Namespace", "") or "", getattr(sc, "m_ClassName", "") or ""
        if include_assemblies and (asm not in include_assemblies or any(ns.startswith(p) for p in DATA_SKIP_NAMESPACES)):
            if rep is not None:
                rep["data_skipped_engine"] = rep.get("data_skipped_engine", 0) + 1
            continue
        full = (ns + "." + cls) if ns else cls
        try:
            tree = _mono_typetree(o, gen, asm, ns, cls)
        except Exception:                                          # noqa: BLE001
            if rep is not None:
                rep["data_no_typetree"] = rep.get("data_no_typetree", 0) + 1
            continue
        if not isinstance(tree, dict):
            continue
        go = getattr(d, "m_GameObject", None)
        gid = int(getattr(go, "path_id", 0) or 0)
        name = str(tree.get("m_Name", "") or "")
        path = ""
        if gid:
            path = go_path(gid) if go_path else ""
            if not name and go_name:
                name = go_name(gid) or ""
            if not path:
                path = (file_name + ":" + str(gid)) if file_name else ""
            if not name and path:
                name = path.rsplit("/", 1)[-1]
        else:
            path = (file_name + ":" + name) if file_name else name
        fields = {k: _norm_data_value(v) for k, v in tree.items() if k not in _DATA_SKIP}
        out.append(dict(cls=full, script=(asm + ":" + full) if asm else full, kind=DATA_SCRIPTABLE if not gid else DATA_MONO,
                        file=file_name, path_id=int(o.path_id), name=name, path=path, tree=fields))
        if rep is not None:
            rep["data_records"] = rep.get("data_records", 0) + 1
            if not gid:
                rep["data_scriptable"] = rep.get("data_scriptable", 0) + 1
    return out


def _scene_paths(objs):
    """(go path id -> hierarchy path, go path id -> name) from one scene's Transform / GameObject objects."""
    tr, names = {}, {}
    for o in objs:
        t = o.type.name
        if t in ("Transform", "RectTransform"):
            try:
                d = o.read()
                tr[o.path_id] = (int(d.m_GameObject.path_id), int(d.m_Father.path_id))
            except Exception:                                      # noqa: BLE001
                pass
        elif t == "GameObject":
            try:
                names[o.path_id] = str(o.read().m_Name or "")
            except Exception:                                      # noqa: BLE001
                pass
    by_go = {g: tid for tid, (g, _f) in tr.items()}

    def path(gid):
        parts, seen = [], set()
        while gid and gid not in seen:
            seen.add(gid)
            parts.append(names.get(gid, ""))
            tid = by_go.get(gid)
            if tid is None or tid not in tr:
                break
            father = tr[tid][1]
            gid = tr[father][0] if father in tr else 0
        return "/".join(reversed(parts))

    return path, (lambda gid: names.get(gid, ""))


def merge_data_records(records):
    """flat records -> {classes: [{name, script, kind, objects: [...]}], counts} (class name sorted, objects by file / path id)."""
    by = {}
    for r in records:
        by.setdefault(r["cls"], []).append(r)
    classes = []
    for name in sorted(by):
        rs = sorted(by[name], key=lambda r: (r["file"], r["path_id"]))
        classes.append(dict(name=name, script=rs[0]["script"], kind=rs[0]["kind"], objects=rs))
    fields = sum(len(_flatten_data(o["tree"])) for c in classes for o in c["objects"])
    return dict(classes=classes, counts=dict(classes=len(classes), objects=len(records), fields=fields,
                                             scriptable=sum(1 for r in records if r["kind"] == DATA_SCRIPTABLE)))


def collect_data_objects(data_dir, scene_file="auto", include_assemblies=GAME_ASSEMBLIES, files=None, log=print):
    """read the scene + its asset files (read-only) -> merged data objects. Uses UnityPy's TypeTreeGenerator with the game's Managed DLLs."""
    UnityPy = _unitypy()
    if scene_file in ("auto", "main"):
        scene_file = pick_scene(inventory(data_dir))
    if files is None:
        files = [scene_file] + [f for f in data_files(data_dir) if not f.startswith("level") and f not in ("globalgamemanagers", "unity default resources")]
    rep = {}
    records = []
    gen = None
    for f in files:
        p = os.path.join(data_dir, f)
        try:
            env = UnityPy.load(p)
        except Exception as e:                                     # noqa: BLE001
            log("dataobjects: cannot load %s: %s" % (f, str(e)[:80]))
            continue
        objs = sorted(env.objects, key=lambda o: o.path_id)
        if gen is None and objs:
            gen = _text_generator(data_dir, str(objs[0].assets_file.unity_version))
            if gen is None:
                raise UnityGameError("dataobjects: no TypeTreeGenerator (Managed/*.dll missing? install UnityPy + the game's Managed folder)")
        path, goname = (_scene_paths(objs) if f == scene_file else (None, None))
        records += data_objects_from_objects(objs, f, gen=gen, go_path=path, go_name=goname, include_assemblies=include_assemblies, rep=rep)
    merged = merge_data_records(records)
    merged.update(scene=scene_file, files=files, report=rep)
    return merged


def data_json(merged, meta=None):
    """compact JSON document (one line): rev / counts / per class the script, kind and every object with its nested fields."""
    doc = dict(rev="gup1-data-1", scene=merged.get("scene", ""), counts=merged["counts"], classes={})
    if meta:
        doc.update({k: v for k, v in meta.items() if k not in ("classes", "counts")})
    for c in merged["classes"]:
        doc["classes"][c["name"]] = dict(
            script=c["script"], kind=("scriptable" if c["kind"] == DATA_SCRIPTABLE else "monobehaviour"),
            objects=[dict(file=o["file"], path_id=o["path_id"], name=o["name"], path=o["path"], fields=o["tree"]) for o in c["objects"]])
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def data_section(merged, namer):
    """merged records -> (DATA bytes, counts). Layout: header 12 i32, class records 16 i32, object records 8 i32, field records 6 i32,
    then the parallel pools: i64 ints, f32 floats, i32 STRS indices, and refs (i64 path id + i32 file id)."""
    ints, floats, strs, refs = [], [], [], []
    classes, objects, fields = [], [], []
    field_names = set()
    for c in merged["classes"]:
        ci = len(classes)
        obj_first, field_first = len(objects), len(fields)
        int_first, float_first, str_first, ref_first = len(ints), len(floats), len(strs), len(refs)
        for o in c["objects"]:
            oi = len(objects)
            of_first = len(fields)
            for path, typ, val in _flatten_data(o["tree"]):
                field_names.add(path)
                if typ in (DATA_INT, DATA_BOOL, DATA_ARRAY):
                    vi = len(ints)
                    ints.append(_i64(val))
                elif typ == DATA_FLOAT:
                    vi = len(floats)
                    floats.append(float(val))
                elif typ in (DATA_STRING, DATA_BYTES):
                    vi = len(strs)
                    strs.append(namer(str(val)))
                elif typ == DATA_REF:
                    vi = len(refs)
                    refs.append((_i64(val.get("$ref", 0)), int(val.get("$file", 0))))
                else:
                    vi = -1
                fields.append((ci, oi, namer(path), typ, vi, 0))
            objects.append((ci, namer(o["name"]), namer(o["path"]), _i32(o["path_id"] & 0xFFFFFFFF), _i32((o["path_id"] >> 32) & 0xFFFFFFFF),
                            of_first, len(fields) - of_first, 1 if (o["kind"] == DATA_SCRIPTABLE or c["kind"] == DATA_SCRIPTABLE) else 0))
        classes.append((namer(c["name"]), namer(c["script"]), c["kind"], obj_first, len(objects) - obj_first, field_first, len(fields) - field_first,
                        int_first, float_first, str_first, ref_first, len(ints) - int_first, len(floats) - float_first, len(strs) - str_first, len(refs) - ref_first, 0))
    hdr = struct.pack("<12i", 1, 0, len(classes), len(objects), len(fields), len(ints), len(floats), len(strs), len(refs), 0, 0, 0)
    ctab = struct.pack("<%di" % (len(classes) * DATA_CLASS_W), *[w for r in classes for w in r]) if classes else b""
    otab = struct.pack("<%di" % (len(objects) * DATA_OBJ_W), *[w for r in objects for w in r]) if objects else b""
    ftab = struct.pack("<%di" % (len(fields) * DATA_FIELD_W), *[w for r in fields for w in r]) if fields else b""
    ipool = struct.pack("<%dq" % len(ints), *ints) if ints else b""
    fpool = struct.pack("<%df" % len(floats), *floats) if floats else b""
    spool = struct.pack("<%di" % len(strs), *strs) if strs else b""
    rpool = b"".join(struct.pack("<qi", pid, fid) for pid, fid in refs)
    counts = dict(classes=len(classes), objects=len(objects), fields=len(fields), field_names=len(field_names), ints=len(ints), floats=len(floats),
                  strings=len(strs), refs=len(refs), scriptable=sum(1 for o in objects if o[7] & 1))
    return hdr + ctab + otab + ftab + ipool + fpool + spool + rpool, counts


def decode_data_section(b, names):
    """DATA bytes -> {classes: [{name, script, kind, objects: [{name, path, path_id, fields: {path: value}}]}], counts} for tools / tests (mirror of ReadData)."""
    ver, _fl, nc, no, nf, ni, nfl, ns, nr = struct.unpack_from("<9i", b, 0)
    co, oo = DATA_HDR * 4, DATA_HDR * 4 + nc * DATA_CLASS_W * 4
    fo = oo + no * DATA_OBJ_W * 4
    io = fo + nf * DATA_FIELD_W * 4
    flp, sp, rp = io + ni * 8, io + ni * 8 + nfl * 4, io + ni * 8 + nfl * 4 + ns * 4
    cw = [struct.unpack_from("<%di" % DATA_CLASS_W, b, co + i * DATA_CLASS_W * 4) for i in range(nc)]
    ow = [struct.unpack_from("<%di" % DATA_OBJ_W, b, oo + i * DATA_OBJ_W * 4) for i in range(no)]
    fw = [struct.unpack_from("<%di" % DATA_FIELD_W, b, fo + i * DATA_FIELD_W * 4) for i in range(nf)]
    ints = struct.unpack_from("<%dq" % ni, b, io) if ni else ()
    floats = struct.unpack_from("<%df" % nfl, b, flp) if nfl else ()
    strs = [names[struct.unpack_from("<i", b, sp + i * 4)[0]] for i in range(ns)]
    refs = [struct.unpack_from("<qi", b, rp + i * 12) for i in range(nr)]
    value = lambda t, v: ints[v] if t in (DATA_INT, DATA_BOOL, DATA_ARRAY) else floats[v] if t == DATA_FLOAT else \
        strs[v] if t in (DATA_STRING, DATA_BYTES) else refs[v] if t == DATA_REF else None
    classes = []
    for ci, c in enumerate(cw):
        objs = []
        for oi in range(c[3], c[3] + c[4]):
            o = ow[oi]
            fields = {names[fw[i][2]]: value(fw[i][3], fw[i][4]) for i in range(o[5], o[5] + o[6])}
            objs.append(dict(name=names[o[1]], path=names[o[2]], path_id=(o[4] << 32) | (o[3] & 0xFFFFFFFF), fields=fields))
        classes.append(dict(name=names[c[0]], script=names[c[1]], kind=c[2], objects=objs))
    return dict(classes=classes, counts=dict(classes=nc, objects=no, fields=nf, ints=ni, floats=nfl, strings=ns, refs=nr))


def _color4(c, default=(1.0, 1.0, 1.0, 1.0)):
    try:
        return (float(c["r"]), float(c["g"]), float(c["b"]), float(c["a"]))
    except Exception:                                          # noqa: BLE001
        return default


def _rgba(v, default=(0.0, 0.0, 0.0, 1.0)):
    """Unity RenderSettings / Light ColorRGBA (attribute object) or typetree dict -> (r, g, b, a); default when absent."""
    if v is None:
        return default
    try:
        return (float(v.r), float(v.g), float(v.b), float(v.a))
    except Exception:                                          # noqa: BLE001
        return _color4(v, default)


def _fattr(o, name, default):
    try:
        v = getattr(o, name)
        return default if v is None else float(v)
    except Exception:                                          # noqa: BLE001
        return default


def ambient_probe_zero(rs):
    """True when RenderSettings stores an ambient probe (m_AmbientProbe, the L2 SH baked from the sky) whose 27 coefficients are all zero and the
    radiance probe is off. Only meaningful in Skybox ambient mode (0): in Flat / Trilight mode Unity builds the ambient SH from the colours at
    runtime, so the stored probe is ignored (CloverPit: Flat 0.565 with a zero stored probe - the trailer shows the ATM face, which gets no
    direct light, clearly lit, so the flat ambient IS applied; the 2026-12-03 zero-ambient reading was wrong)."""
    p = getattr(rs, "m_AmbientProbe", None)
    if p is None or bool(_fattr(rs, "m_UseRadianceAmbientProbe", 0.0)):
        return False
    vals = []

    def walk(v, depth=0):
        if depth > 4:
            return
        if isinstance(v, (int, float)):
            vals.append(float(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x, depth + 1)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, depth + 1)
        else:                                                  # UnityPy generated classes use slots: read the public attributes
            for k in dir(v):
                if k.startswith("_"):
                    continue
                x = getattr(v, k, None)
                if isinstance(x, (int, float, dict, list, tuple)):
                    walk(x, depth + 1)
    walk(p)
    return len(vals) >= 27 and all(abs(x) < 1e-9 for x in vals)


def env_record(rs, color_space=-1, skybox=-1):
    """RenderSettings -> ENV tuple (ENV_W words, layout in the module docstring) or None when the scene has no readable RenderSettings.
    Values are the game's serialized numbers: no brightness is invented. m_AmbientSkyColor is the flat ambient colour (Unity writes the Inspector's
    "Ambient Color" there even when the legacy m_AmbientLight field is empty), m_AmbientMode is Unity's raw enum value (0 / 1 / 3 / 4)."""
    if rs is None:
        return None
    try:
        mode = int(rs.m_AmbientMode)
    except Exception:                                          # noqa: BLE001
        return None
    sky = getattr(rs, "m_AmbientSkyColor", None)
    if sky is None:
        sky = getattr(rs, "m_AmbientLight", None)
    if sky is None:                                            # review: no serialized ambient colour -> no ENV (never an invented black ambient)
        return None
    fog = bool(_fattr(rs, "m_Fog", 0.0))
    rec = (mode, int(color_space), int(skybox), 1 if fog else 0, int(_fattr(rs, "m_FogMode", FOG_LINEAR)),
           *_rgba(getattr(rs, "m_FogColor", None), (0.0, 0.0, 0.0, 1.0)),
           _fattr(rs, "m_FogDensity", 0.01), _fattr(rs, "m_LinearFogStart", 0.0), _fattr(rs, "m_LinearFogEnd", 300.0),
           _fattr(rs, "m_AmbientIntensity", 1.0),
           *_rgba(sky), *_rgba(getattr(rs, "m_AmbientEquatorColor", None)), *_rgba(getattr(rs, "m_AmbientGroundColor", None)),
           _fattr(rs, "m_ReflectionIntensity", 1.0), int(_fattr(rs, "m_ReflectionBounces", 0)), int(bool(_fattr(rs, "m_UseRadianceAmbientProbe", 0.0))),
           1 if (mode == 0 and ambient_probe_zero(rs)) else 0, 0, 0, 0)   # the stored probe only feeds the shaders in Skybox mode
    if len(rec) != ENV_W:
        raise UnityGameError("ENV record %d words != %d" % (len(rec), ENV_W))
    return rec


def player_color_space(data_dir):
    """PlayerSettings.m_ActiveColorSpace of the game (0 gamma, 1 linear, -1 unknown / no globalgamemanagers). Read-only."""
    p = os.path.join(data_dir, "globalgamemanagers")
    if not os.path.isfile(p):
        return -1
    try:
        env = _unitypy().load(p)
        for o in env.objects:
            if o.type.name == "PlayerSettings":
                try:
                    t = o.read_typetree(check_read=False)
                except TypeError:                              # test doubles with the old signature
                    t = o.read_typetree()
                v = t.get("m_ActiveColorSpace")
                return int(v) if v is not None else -1
    except Exception:                                          # noqa: BLE001 - colour space is informational
        pass
    return -1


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


def _alpha_only_white(r, tex):
    """Alpha8 textures (TMP SDF atlases) decode as rgb 0; Unity shaders that read only .a do not care, a world shader multiplying rgb does:
    keep the alpha, make rgb white (in place on the texture dict, every mip)."""
    if r is None or int(getattr(tex, "m_TextureFormat", -1)) != 1:
        return r
    import numpy as np
    a = np.frombuffer(r["data"], dtype=np.uint8).copy().reshape(-1, 4)
    a[:, :3] = 255
    r["data"] = a.tobytes()
    return r


def _font_atlas(o, tree, gen, cap, pb, rep):
    """index into pb.fonts of the TMP_FontAsset a text uses (atlas texture only) or -1. Seam for the tests.
    cap 0 = the atlas' original size, a positive cap = forced downscale, negative = no font atlases."""
    ptr = tree.get("font_ptr") if isinstance(tree, dict) else None
    if not ptr or not ptr.get("m_PathID") or cap < 0 or gen is None:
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
            r = _alpha_only_white(_decode_texture(tex, cap, 0, with_mips=False), tex)
            if r is None:
                return None
            if r.get("capped"):
                rep["textures_capped"].append(dict(name=fo.read(check_read=False).m_Name + " atlas", kind="font atlas",
                                                  src=[r["src_w"], r["src_h"]], size=[r["w"], r["h"]], cap=cap))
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


# ───────────────────────── I2 Localization terms (LOCT section) ─────────────────────────
def _i2_align4(p): return p + ((4 - (p % 4)) % 4)


def _i2_str(d, p):
    n = struct.unpack_from("<i", d, p)[0]
    p += 4
    return d[p:p + n].decode("utf-8", errors="replace"), _i2_align4(p + n)


def _i2_term(d, p):
    term, p = _i2_str(d, p)
    p += 4                                                    # term type
    nl = struct.unpack_from("<i", d, p)[0]
    p += 4
    langs = []
    for _ in range(nl):
        t, p = _i2_str(d, p)
        langs.append(t)
    nf = struct.unpack_from("<i", d, p)[0]
    p = _i2_align4(p + 4 + nf)
    nt = struct.unpack_from("<i", d, p)[0]
    p += 4
    for _ in range(nt):
        _, p = _i2_str(d, p)
    return term, langs, p


def _i2_source(raw):
    """LanguageSourceAsset MonoBehaviour raw bytes -> (terms {term: [text per language column]}, languages [(name, code)])."""
    p = 12 + 4 + 12                                           # m_GameObject pptr, m_Enabled (+pad), m_Script pptr
    _, p = _i2_str(raw, p)                                    # m_Name
    p += 3 * 4                                                # three aligned bools
    n = struct.unpack_from("<i", raw, p)[0]
    p += 4
    terms = {}
    for _ in range(n):
        t, langs, p = _i2_term(raw, p)
        terms[t] = langs
    p += 4                                                    # CaseInsensitiveTerms
    p += 4                                                    # OnMissingTranslation
    _, p = _i2_str(raw, p)                                    # mTerm_AppName
    nl = struct.unpack_from("<i", raw, p)[0]
    p += 4
    languages = []
    for _ in range(nl):
        name, p = _i2_str(raw, p)
        code, p = _i2_str(raw, p)
        p = _i2_align4(p + 1)
        languages.append((name, code))
    return terms, languages


def i2_terms(data_dir, log=print):
    """All I2 Localization terms of a Unity game: ({term: [text per column]}, [language key per column]) or (None, None). Generic: finds every MonoBehaviour whose script class is
    LanguageSourceAsset (the I2 asset is a serialized ScriptableObject in resources.assets / globalgamemanagers.assets)."""
    UnityPy = _unitypy()
    env = UnityPy.load(data_dir)
    scripts = set()
    for o in env.objects:
        if o.type.name == "MonoScript":
            if getattr(o.read(), "m_ClassName", "") == "LanguageSourceAsset":
                scripts.add((o.assets_file.name, o.path_id))
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        h = o.read_typetree(check_read=False)
        sc = h["m_Script"]
        try:
            ref = o.assets_file.externals[sc["m_FileID"] - 1].name if sc["m_FileID"] > 0 else o.assets_file.name
        except Exception:                                      # noqa: BLE001
            ref = o.assets_file.name
        if (ref, sc["m_PathID"]) not in scripts:
            continue
        try:
            terms, languages = _i2_source(o.get_raw_data())
        except Exception as e:                                 # noqa: BLE001
            log("i2: source parse failed: %s" % e)
            continue
        codes = [c for _, c in languages]
        keys = [c if c and codes.count(c) == 1 else n for n, c in languages]
        return terms, keys
    return None, None


def build_loct(data_dir, profile, rep):
    """LOCT section bytes (utf-8 JSON) for the terms the profile selects, or None."""
    cfg = (profile or {}).get("loc")
    if not cfg:
        return None
    terms, keys = i2_terms(data_dir)
    if not terms:
        rep["loc"] = dict(terms=0, note="no I2 LanguageSourceAsset found")
        return None
    pre = tuple(cfg.get("prefixes", ()))
    names = set(cfg.get("terms", ()))
    drop = set(cfg.get("drop_langs", ["Infos"]))
    cols = [i for i, k in enumerate(keys) if k not in drop]
    out = {}
    for t in sorted(terms):
        if t in names or (pre and t.startswith(pre)):
            tx = terms[t]
            out[t] = [tx[i] if i < len(tx) else "" for i in cols]
    rep["loc"] = dict(terms=len(out), langs=[keys[i] for i in cols])
    return json.dumps({"langs": [keys[i] for i in cols], "t": out}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")



def _goi_path(goi, tr, gid):
    """hierarchy path ("A/B/C") of a game object id ("" for the scene root / unknown)."""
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


def _goi_by_path(goi, tr, path):
    """game object id whose hierarchy path ("A/B/C") equals path, or None (first in id order)."""
    for gid in sorted(goi):
        if "Transform" in goi[gid] and goi[gid].get("name") == path.rsplit("/", 1)[-1] and _goi_path(goi, tr, gid) == path:
            return gid
    return None


PSX_FIELDS = (("colorDepth", "color_depth", 5), ("dithering", "dithering", 1), ("ditherIntensity", "dither_intensity", 1),
              ("ditherThreshold", "dither_threshold", 1), ("maxDarkness", "max_darkness", 0), ("vertexInaccuracy", "vertex_inaccuracy", 0),
              ("worldSpaceSnapping", "world_snapping", 0))


def psx_effect(objs, gid, gen, path):
    """PROF "psx" of the PSXEffects component on game object gid, or None (absent / disabled / postProcessing 0).
    Reuses audit_postprocess's reading (MonoBehaviour -> m_Script class name -> generated typetree); gen is a TypeTreeGenerator,
    a callable returning one (built lazily) or None. VRChat worlds cannot run camera post effects, so the GsvrUnity* shaders apply
    the colour depth / ordered dither per material base pass: an APPROXIMATION of the game camera's full-frame effect (the forward
    add pass and the composite are not quantised again; the result is per-object, not the final rendered frame)."""
    if not objs or not gid:
        return None
    for o in objs:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read(check_read=False)
            if d.m_GameObject.path_id != gid:
                continue
            sc = d.m_Script.read()
            if sc.m_ClassName != "PSXEffects" or not getattr(d, "m_Enabled", 1):
                continue
        except Exception:                                      # noqa: BLE001
            continue
        g = gen() if callable(gen) else gen
        if g is None:
            return None
        try:
            t = _mono_typetree(o, g, sc.m_AssemblyName, sc.m_Namespace, sc.m_ClassName) or {}
        except Exception:                                      # noqa: BLE001
            return None
        if int(t.get("postProcessing") or 0) != 1:
            continue

        out = {}
        for key, k, dflt in PSX_FIELDS:
            v = t.get(key, dflt)
            if isinstance(v, bool):
                v = int(v)
            elif not isinstance(v, (int, float)):
                v = dflt
            out[k] = v
        out["_src"] = "PSXEffects component on %s" % path
        return out
    return None


def build_profile(profile, goi, tr, world, rep, objs=None, gen=None):
    """PROF section bytes: auto-detected generic facts (player camera -> eye height / scale / spawn) overlaid with the game's profile file.
    Auto: the enabled perspective Camera that renders to the screen (no target texture) with the highest depth. eye height = camera world y - profile floor_y (default 0);
    scale = profile eye_height_m (default 1.6, a VRChat avatar) / eye height. PSXEffects on that camera -> "psx" (colour depth / dither, see psx_effect:
    the loader quantises per material base pass, an approximation of the camera's final-frame effect, since VRChat has no camera post effects).
    Profile keys win over auto keys (e.g. scale, spawn, psx)."""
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
        back = float(prof.get("spawn_back_m", 0.0))      # metres to stand further BEHIND the game camera (CloverPit: 1.2 m -> 2.0 m from the machine)
        if back > 0 and auto["scale"] > 0:
            fl = math.hypot(fwd[0], fwd[2]) or 1.0
            k = back / auto["scale"] / fl
            auto["spawn"]["pos"] = [round(float(pos[0]) - fwd[0] * k, 5), floor_y, round(float(pos[2]) - fwd[2] * k, 5)]
        node = prof.pop("spawn_node", None)
        if node:                                         # the game's real play position: a camera anchor the game's camera script moves to (profile _src)
            sgid = _goi_by_path(goi, tr, node)
            if sgid is None:
                rep["spawn_node_missing"] = node
            else:
                spos, squat, _s2 = mat_decompose(world(goi[sgid]["Transform"]))
                sf = mat_apply(quat_to_mat(squat), (0.0, 0.0, 1.0))
                auto["spawn"] = dict(pos=[round(float(spos[0]), 5), floor_y, round(float(spos[2]), 5)], yaw=round(math.degrees(math.atan2(sf[0], sf[2])), 3),
                                     eye=[round(float(v), 5) for v in spos], node=node)
                auto["camera"]["play_pos"] = [round(float(v), 5) for v in spos]
                auto["camera"]["play_quat"] = [round(float(v), 6) for v in squat]
                prof.pop("spawn_back_m", None)
        rep["auto_camera"] = auto["camera"]
        psx = psx_effect(objs, gid, gen, _goi_path(goi, tr, gid))
        if psx:
            rep["psx"] = psx
            prof["psx"] = dict(psx, **(prof.get("psx") or {}))   # merged per key: a profile file key wins over the component's value
        for k, v in auto.items():
            prof.setdefault(k, v)
    prof.pop("extra_textures", None)
    prof.pop("skip_lights", None)
    prof.pop("inactive_at_start", None)
    prof.pop("handled_by_world", None)
    prof.pop("icon_renders", None)
    prof.pop("tmp_sprites", None)
    return json.dumps(prof, sort_keys=True, separators=(",", ":")).encode("utf-8") if prof else None


def export_bundle(data_dir, scene_file="auto", **kw):
    """export_scene_once at the textures' ORIGINAL size -> (main bytes, [part dict(name, kind, size, sha, count, bytes)], report).
    Only when the MAIN pack would exceed --part-limit-mb (95) is a downscale cap forced (2048 -> 1024 -> ... -> 128); the report's
    textures_capped lists every affected texture."""
    cap = int(kw.pop("tex_cap", 0) or 0)
    log = kw.get("log", print)
    while True:
        try:
            main, parts, rep = export_scene_once(data_dir, scene_file, tex_cap=cap, **kw)
        except UnityGameError as e:
            if "string download cap" in str(e):
                nxt = 2048 if cap <= 0 or cap > 2048 else cap // 2
                if nxt >= 128:
                    log("unitygame: pack over the part limit, retrying with --tex-cap %d (textures_capped lists the loss)" % nxt)
                    cap = nxt
                    continue
            raise
        rep["tex_cap"] = cap
        return main, parts, rep


def export_scene(data_dir, scene_file="auto", **kw):
    """-> (main pack bytes, report). Extra packs (when the export splits) are described in report["parts"]; call export_bundle to
    get their bytes as well."""
    data, _parts, rep = export_bundle(data_dir, scene_file, **kw)
    return data, rep


def export_scene_once(data_dir, scene_file="auto", tex_cap=0, audio_budget_mb=12, include_inactive=False, audio_rate_cap=22050, audio_max_s=10.0, log=print,
                      lm_cap=1024, lm_encoding="auto", text=True, screen_ui_text=False, font_atlas_cap=0, extra_textures=(), profile=None, data=True,
                      part_limit_mb=95):
    """-> (main pack bytes, [part dict(...)], report dict). Read-only on data_dir. Deterministic for the same input + options.
    audio_budget_mb / audio_max_s are kept for call compatibility and never drop a clip: every AudioClip a data object references is exported."""
    UnityPy = _unitypy()
    inv = inventory(data_dir) if scene_file == "auto" else None
    if scene_file == "auto":
        scene_file = pick_scene(inv)
    env = UnityPy.load(os.path.join(data_dir, scene_file))
    sc_names = scene_names(data_dir)
    pb = PackBuilder()
    objs = sorted(env.objects, key=lambda o: o.path_id)
    externals_by_file = {os.path.basename(scene_file): _externals_of(objs)}   # PPtr m_FileID -> file name for data refs
    by_id = {o.path_id: o for o in objs}
    comps = {}                                                 # go path id -> {type name: [reader objects]}
    if profile and not extra_textures:
        extra_textures = tuple(profile.get("extra_textures", ()))
    rep = dict(skipped_inactive=0, skipped_disabled=0, skipped_skinned=0, skinned_exported=0, skinned_skipped_secondary_camera=0,
               skinned_blendshapes_ignored=0, skipped_nomesh=0, skipped_skip_class=0, particles=0, textures_failed=0,
               meshes_failed=0, static_batched=0, lightmapped_nodes=0, lightmap_no_uv1=0, texts=0, texts_skipped_screen_ui=0, texts_skipped_inactive=0,
               texts_disabled=0, textures_capped=[], material_textures=0, materials_with_texture=0,
               sprites_exported=0, lines_exported=0, sprites_sliced_ignored=0, sprites_skipped={}, lines_skipped={})
    tr, goi = {}, {}
    lm_settings = None
    rs_obj = None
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
                if getattr(d, "m_AnchoredPosition", None) is not None:
                    tr[o.path_id]["ap"] = v2(d.m_AnchoredPosition)
            goi.setdefault(d.m_GameObject.path_id, {})["Transform"] = o.path_id
        elif t == "GameObject":
            d = o.read()
            goi.setdefault(o.path_id, {}).update(name=d.m_Name, active=bool(d.m_IsActive))
        elif t in ("MeshFilter", "MeshRenderer", "BoxCollider", "MeshCollider", "Light", "SkinnedMeshRenderer", "ParticleSystemRenderer", "Canvas", "Camera",
                   "SpriteRenderer", "LineRenderer"):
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
        elif t == "RenderSettings":
            rs_obj = o
    world_cache = {}
    usable_cache = {}
    game_cs = player_color_space(data_dir)                     # 0 gamma: every lit material of the game lights in gamma space (F_GAMMA)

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
            m = mat_mul(m, mat_trs(rect_local_pos(tr, t), x["q"], x["s"]))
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
            tname = getattr(t, "m_Name", "") or ""
            r["name"] = pb.name(tname or "tex%d" % k[1])
            if r.get("capped"):
                rep["textures_capped"].append(dict(name=tname, src=[r["src_w"], r["src_h"]], size=[r["w"], r["h"]], cap=tex_cap))
            return r
        return pb.add_texture(k, build)

    def texture_usable(env):
        """true when a material texture slot points at a Texture2D (not a RenderTexture / null); decode failures are handled by tex_ix."""
        p = getattr(env, "m_Texture", None)
        k = _ptr_key(p)
        if k is None:
            return False
        if k in usable_cache:
            return usable_cache[k]
        ok = _ptr_type_name(p) == "Texture2D"
        usable_cache[k] = ok
        return ok

    def mat_raw(ptr):
        """material pointer -> raw look (shader name, keywords, floats, colours, texture envs, queue) or None. Shared by meshes,
        sprites and lines so all three classify a material the same way."""
        if _ptr_key(ptr) is None:
            return None
        try:
            m = ptr.read()
        except Exception:                                  # noqa: BLE001
            return None
        shobj, shn = None, ""
        try:
            shobj = m.m_Shader.read()
            shn = (getattr(shobj, "m_ParsedForm", None) and shobj.m_ParsedForm.m_Name) or getattr(shobj, "m_Name", "") or ""
        except Exception:                                  # noqa: BLE001
            shobj = None
        sp = getattr(m, "m_SavedProperties", None)
        floats = {k2: float(v) for k2, v in (getattr(sp, "m_Floats", None) or [])} if sp is not None else {}
        cols = {k2: (v.r, v.g, v.b, v.a) for k2, v in (getattr(sp, "m_Colors", None) or [])} if sp is not None else {}
        texs = {k2: v for k2, v in (getattr(sp, "m_TexEnvs", None) or [])} if sp is not None else {}
        return dict(shn=shn, shobj=shobj, matname=getattr(m, "m_Name", "") or "", floats=floats, cols=cols, texs=texs,
                    props=list(texs.items()), kws=list(getattr(m, "m_ValidKeywords", None) or []) + str(getattr(m, "m_ShaderKeywords", "") or "").split(),
                    queue=getattr(m, "m_CustomRenderQueue", -1))

    def mat_main(r):
        """the material's albedo texture env -> (property name, env dict with m_Texture / m_Scale / m_Offset) or ('', None)."""
        if r is None:
            return "", None
        nm = pick_texture_prop(albedo_candidates(r["shobj"], r["props"], profile, r["matname"]), r["props"],
                               lambda n: texture_usable(r["texs"][n]))
        return nm, (r["texs"].get(nm) if nm else None)

    def mat_color(r):
        if r is None:
            return (1.0, 1.0, 1.0, 1.0)
        nm = pick_color_prop(r["shobj"], r["cols"], "albedo")
        return r["cols"].get(nm) or (1.0, 1.0, 1.0, 1.0)

    def mat_ix(ptr):
        k = _ptr_key(ptr)
        if k is None:
            return -1

        def build():
            raw = mat_raw(ptr)
            if raw is None:
                return make_material(cls=CLASS_LIT)
            shobj, shn, matname = raw["shobj"], raw["shn"], raw["matname"]
            floats, cols, texs, props, kws, queue = raw["floats"], raw["cols"], raw["texs"], raw["props"], raw["kws"], raw["queue"]
            # albedo: the shader's real main-colour property (profile override -> known names -> shader 2D props -> material order)
            main_nm, main = mat_main(raw)
            main_ok = main is not None and texture_usable(main)
            # a higher-priority albedo slot that points at a RenderTexture: the chosen main is that screen's fallback texture
            if main_ok and any(nm != main_nm and nm in texs and _ptr_key(texs[nm].m_Texture) is not None and not texture_usable(texs[nm])
                               for nm in albedo_candidates(shobj, props, profile, matname)):
                rep["screen_fallback_texture"] = rep.get("screen_fallback_texture", 0) + 1
            # render-texture / screen material: the albedo slot points at a non-Texture2D object (RenderTexture, ...) -> use the material's
            # own fallback texture (its emission map or a *fallback / placeholder / screen* 2D property), else its original emissive colour.
            # A slot that is simply empty (solid-colour material) is left alone: there is no original texture to recover.
            main_ptr = getattr(main, "m_Texture", None) if main is not None else None
            needs_fallback = main is not None and _ptr_key(main_ptr) is not None and not main_ok
            screen_fb = ""
            if needs_fallback:
                for nm in emission_candidates(shobj, props, profile, matname):
                    env = texs.get(nm)
                    if env is not None and texture_usable(env):
                        screen_fb = nm
                        break
                if not screen_fb:
                    hints = ("fallback", "placeholder", "default", "off", "screen", "monitor", "display", "background", "backdrop", "bg")
                    screen_fb = next((nm for nm, env in props if texture_usable(env) and any(h in _words(nm, "") for h in hints)), "")
                if screen_fb:
                    main_nm, main, main_ok = screen_fb, texs[screen_fb], True
                    rep["screen_fallback_texture"] = rep.get("screen_fallback_texture", 0) + 1
            emis_nm = pick_texture_prop(emission_candidates(shobj, props, profile, matname), props, lambda n: texture_usable(texs[n]))
            emis_env = texs.get(emis_nm) if emis_nm else None
            emis_ok = emis_env is not None and texture_usable(emis_env)
            emis_col_nm = pick_color_prop(shobj, cols, "emission")
            emis4 = cols.get(emis_col_nm) or cols.get("_EmissionColor", (0, 0, 0, 1))
            emis = emis4[:3]
            has_em = max(emis) > 0.01 or ("_EMISSION" in kws and emis_ok)
            col_nm = pick_color_prop(shobj, cols, "albedo")
            color = cols.get(col_nm) or (1, 1, 1, 1)
            if needs_fallback and not screen_fb and max(emis) > 0.01:
                color = (emis[0], emis[1], emis[2], 1.0)       # screen without a texture: its own emissive colour, not dark grey
                rep["screen_emissive_fallback"] = rep.get("screen_emissive_fallback", 0) + 1
            cls, fl = classify(shn, floats, kws, queue, has_em, game_cs)
            if needs_fallback and not screen_fb and max(emis) > 0.01 and cls in (CLASS_LIT, CLASS_UNLIT):
                cls = CLASS_EMISSIVE
            st = (main.m_Scale.x, main.m_Scale.y, main.m_Offset.x, main.m_Offset.y) if main is not None else (1, 1, 0, 0)
            rep["material_textures"] = rep.get("material_textures", 0) + 1
            if main_ok:
                rep["materials_with_texture"] = rep.get("materials_with_texture", 0) + 1
            use_vcol = shader_uses_vertex_color(shn, kws, floats, props, shobj)
            if use_vcol:
                rep["materials_vertex_colour"] = rep.get("materials_vertex_colour", 0) + 1
            return make_material(tex=tex_ix(main.m_Texture) if main is not None and main_ok else -1,
                                 emtex=tex_ix(emis_env.m_Texture) if has_em and emis_env is not None else -1,
                                 cls=cls, flags=fl | (F_VCOL if use_vcol else 0), color=color, emis=emis,
                                 cutoff=floats.get("_Cutoff", 0.5), st=st, shader=pb.name(shn), name=pb.name(matname), queue=queue)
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

    def skinned_mesh_ix(sr, rd, ptr, render_matrix):
        """baked (world space) mesh of a SkinnedMeshRenderer. The cache key carries the renderer path id: the same mesh skinned
        under different bones / poses gives different geometry."""
        if ptr is None or not getattr(ptr, "path_id", 0):
            return -1
        k = ("skinned", _ptr_key(ptr), int(getattr(sr, "path_id", 0)))

        def build():
            try:
                mobj = ptr.read()
                m = _mesh_from_unity(mobj)
            except Exception as e:                             # noqa: BLE001
                log("skinned mesh %s failed: %s" % (k, str(e)[:80]))
                m = None
            if m is None:
                rep["meshes_failed"] += 1
                return None
            bones = [world(getattr(p, "path_id", 0)) for p in (getattr(rd, "m_Bones", None) or [])]
            bps = [mat4_rows(bp) for bp in (getattr(mobj, "m_BindPose", None) or [])]
            shapes = getattr(getattr(mobj, "m_Shapes", None), "shapes", None)
            if shapes is None and isinstance(getattr(mobj, "m_Shapes", None), (list, tuple)):
                shapes = mobj.m_Shapes
            if shapes:
                rep["skinned_blendshapes_ignored"] += len(shapes)
            return bake_skinned_mesh(m, bones, bps, render_matrix)
        return pb.add_mesh(k, build)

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
            r = _decode_lightmap(t, lm_cap if not tex_cap else min(lm_cap, tex_cap), lm_encoding)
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

    # profile "inactive_at_start": hierarchy paths the game's own code switches off before the first frame (SetActive(false) in Awake / Start /
    # an init method; see the profile's _src). Their renderers AND lights are left out, exactly as the player first sees the scene.
    # "skip_lights" (older key) drops only the lights below those paths.
    start_off_prefixes = tuple((profile or {}).get("inactive_at_start", ()) or ())
    skip_light_prefixes = tuple((profile or {}).get("skip_lights", ()) or ()) + start_off_prefixes

    def _under(p, prefixes):
        return any(p == x or p.startswith(x.rstrip("/") + "/") for x in prefixes)

    def under_secondary_camera(gid):
        """true when gid sits below a Camera that renders into a RenderTexture or is an orthographic overlay / UI camera (its private
        stage, e.g. CloverPit's reel ScreenCamera)."""
        return secondary_camera_above(gid)

    def secondary_camera_above(gid):
        """True when a Camera above gid renders into a RenderTexture or is orthographic (a private stage, e.g. CloverPit's reel
        ScreenCamera and the UI camera). Such models are not part of the player's 3D scene."""
        cur, seen = gid, set()
        while cur and cur not in seen:
            seen.add(cur)
            g2 = goi.get(cur) or {}
            for c in g2.get("Camera", []):
                try:
                    cd = c.read()
                    if getattr(getattr(cd, "m_TargetTexture", None), "path_id", 0) != 0 or cd.orthographic:
                        return True
                except Exception:                              # noqa: BLE001
                    pass
            t = g2.get("Transform")
            f = tr[t]["father"] if t in tr else 0
            cur = tr[f]["go"] if f in tr else 0
        return False

    def light_skipped(gid):
        """a Light that does not light the player's view: (1) it sits below a secondary Camera (renders into a RenderTexture or is an
        orthographic overlay / UI camera: its private stage, e.g. CloverPit's reel ScreenCamera and the UI camera's stats light), or (2) the
        game profile's "skip_lights" path prefixes (lights the game's own code switches off at start, see the profile's _src)."""
        p = node_path(gid)
        if _under(p, skip_light_prefixes):
            return True
        return under_secondary_camera(gid)

    # profile "handled_by_world": hierarchy paths the world scene draws itself (e.g. a screen frame CpMachine builds from profile
    # grid.frame); their SpriteRenderer / LineRenderer are left out of the pack.
    handled_prefixes = tuple((profile or {}).get("handled_by_world", ()) or ())

    def skip_count(kind, why):
        d = rep[kind + "_skipped"]
        d[why] = d.get(why, 0) + 1

    def tex_size(ti):
        """(w, h) of an already-built texture record at its SOURCE size (UVs are in source pixels even when the pack capped it)."""
        if ti < 0 or ti >= len(pb.texs):
            return None
        t = pb.texs[ti]
        return (float(t.get("src_w") or t["w"]), float(t.get("src_h") or t["h"]))

    def sprite_cutout(raw):
        if raw is None:
            return False
        words = " ".join(str(k) for k in raw["kws"]).lower()
        name = (raw["shn"] or "").lower()
        return any(w in words or w in name for w in ("cutout", "alphatest", "alpha test"))

    def gradient_first(g):
        """first colour-gradient key: rgb from key0, alpha from the first alpha key (key0's alpha when the serialization has no
        separate alpha keys)."""
        if g is None:
            return (1.0, 1.0, 1.0, 1.0)
        ck = getattr(g, "key0", None)
        if ck is None:
            keys = getattr(g, "m_ColorKeys", None) or []
            ck = getattr(keys[0], "color", keys[0]) if keys else None
        rgba = (float(ck.r), float(ck.g), float(ck.b), float(ck.a)) if ck is not None else (1.0, 1.0, 1.0, 1.0)
        ak = getattr(g, "m_AlphaKeys", None) or []
        if ak:
            a0 = getattr(ak[0], "alpha", getattr(ak[0], "a", None))
            if a0 is not None:
                rgba = rgba[:3] + (float(a0),)
        return rgba

    def eye_world():
        """the player's view position used by LineRenderer View alignment: profile spawn eye (PROF spawn.eye) -> profile spawn node ->
        auto player camera (the same camera build_profile picks). None when the scene has neither."""
        sp = (profile or {}).get("spawn")
        if isinstance(sp, dict) and sp.get("eye"):
            return tuple(float(v) for v in sp["eye"])
        node = (profile or {}).get("spawn_node")
        if node:
            sgid = _goi_by_path(goi, tr, node)
            if sgid is not None and "Transform" in goi.get(sgid, {}):
                return mat_decompose(world(goi[sgid]["Transform"]))[0]
        best = None
        for gid2, g2 in goi.items():
            for c in g2.get("Camera", []):
                try:
                    cd = c.read()
                except Exception:                          # noqa: BLE001
                    continue
                if not getattr(cd, "m_Enabled", 1) or cd.orthographic or cd.m_TargetTexture.path_id != 0 or "Transform" not in g2:
                    continue
                key = (float(cd.m_Depth), -gid2)
                if best is None or key > best[0]:
                    best = (key, gid2)
        return mat_decompose(world(goi[best[1]]["Transform"]))[0] if best is not None else None

    eye_cache = []

    def player_eye():
        if not eye_cache:
            eye_cache.append(eye_world())
        return eye_cache[0]
        return secondary_camera_above(gid)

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
            if g.get("SpriteRenderer"):
                skip_count("sprites", "inactive")
            if g.get("LineRenderer"):
                skip_count("lines", "inactive")
            continue
        if start_off_prefixes and _under(node_path(gid), start_off_prefixes):
            rep["skipped_inactive_at_start"] = (rep.get("skipped_inactive_at_start", 0) + len(g.get("MeshRenderer", [])) + len(g.get("Light", []))
                                                + len(g.get("SpriteRenderer", [])) + len(g.get("LineRenderer", [])))
            for _ in g.get("SpriteRenderer", []):
                skip_count("sprites", "inactive_at_start")
            for _ in g.get("LineRenderer", []):
                skip_count("lines", "inactive_at_start")
            rep["skipped_inactive_at_start"] += len(g.get("SkinnedMeshRenderer", []))  # key set just above
            rep["skipped_skinned"] += len(g.get("SkinnedMeshRenderer", []))
            continue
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
        # SpriteRenderer: one quad in the node's local XY plane (Unity sprites face -Z), the sprite texture through tex_ix
        for srobj in g.get("SpriteRenderer", []):
            try:
                sd = srobj.read()
            except Exception:                                  # noqa: BLE001
                skip_count("sprites", "read_failed")
                continue
            if not getattr(sd, "m_Enabled", 1):
                skip_count("sprites", "disabled")
                continue
            if under_secondary_camera(gid):
                skip_count("sprites", "secondary_camera")
                continue
            if handled_prefixes and _under(node_path(gid), handled_prefixes):
                skip_count("sprites", "handled_by_world")
                continue
            if int(getattr(sd, "m_DrawMode", 0) or 0) != 0:     # 9-slice / tiled: not representable by one quad
                rep["sprites_sliced_ignored"] += 1
                skip_count("sprites", "sliced")
                continue
            sp_ptr = getattr(sd, "m_Sprite", None)
            if _ptr_key(sp_ptr) is None:
                skip_count("sprites", "no_sprite")
                continue
            try:
                spr = sp_ptr.read()
            except Exception:                                  # noqa: BLE001
                skip_count("sprites", "read_failed")
                continue
            srd = getattr(spr, "m_RD", None)
            if srd is not None and not hasattr(srd, "texture") and hasattr(srd, "read"):
                try:
                    srd = srd.read()
                except Exception:                              # noqa: BLE001
                    srd = None
            srect = getattr(spr, "m_Rect", None)
            trect = getattr(srd, "textureRect", None) if srd is not None else None
            if srect is None:
                srect = trect
            rw = float(getattr(srect, "width", 0.0) or 0.0)
            rh = float(getattr(srect, "height", 0.0) or 0.0)
            if rw <= 0.0 or rh <= 0.0:
                skip_count("sprites", "no_rect")
                continue
            if trect is None:
                trect = srect
            uv_rect = (float(getattr(trect, "x", 0.0)), float(getattr(trect, "y", 0.0)),
                       float(getattr(trect, "width", rw)), float(getattr(trect, "height", rh)))
            ti = tex_ix(getattr(srd, "texture", None) if srd is not None else None)
            ts = tex_size(ti) or (max(rw, uv_rect[0] + uv_rect[2]), max(rh, uv_rect[1] + uv_rect[3]))
            pv = getattr(spr, "m_Pivot", None)
            pivot = (float(getattr(pv, "x", 0.5)), float(getattr(pv, "y", 0.5))) if pv is not None else (0.5, 0.5)
            mesh = sprite_mesh((rw, rh), float(getattr(spr, "m_PixelsToUnits", 100.0) or 100.0), pivot, uv_rect, ts,
                               bool(getattr(sd, "m_FlipX", False)), bool(getattr(sd, "m_FlipY", False)))
            smats = getattr(sd, "m_Materials", None) or []
            sraw = mat_raw(smats[0] if smats else getattr(sd, "m_Material", None))
            sc = getattr(sd, "m_Color", None)
            mc = mat_color(sraw)
            scol = ((float(sc.r) * mc[0], float(sc.g) * mc[1], float(sc.b) * mc[2], float(sc.a) * mc[3]) if sc is not None else mc)
            scls = CLASS_CUTOUT if sprite_cutout(sraw) else CLASS_TRANSPARENT
            sshn = sraw["shn"] if sraw is not None else "Sprites/Default"
            snm = sraw["matname"] if sraw is not None else "Sprite"
            mi = pb.add_mesh(("sprite", gid, ti), lambda mesh=mesh: mesh)
            smat = pb.add_material(("sprite", ti, scls, tuple(round(v, 4) for v in scol)),
                                   lambda ti=ti, scls=scls, scol=scol, sshn=sshn, snm=snm: make_material(
                                       tex=ti, cls=scls, flags=F_DOUBLE, color=scol, shader=pb.name(sshn), name=pb.name(snm)))
            pb.add_node(mi, [smat], g["name"], pos, quat, scale)
            rep["sprites_exported"] += 1
        # LineRenderer: one flat triangle strip (TransformZ inside the local XY plane / View towards the player's eye)
        for lrobj in g.get("LineRenderer", []):
            try:
                ld = lrobj.read()
            except Exception:                                  # noqa: BLE001
                skip_count("lines", "read_failed")
                continue
            if not getattr(ld, "m_Enabled", 1):
                skip_count("lines", "disabled")
                continue
            if under_secondary_camera(gid):
                skip_count("lines", "secondary_camera")
                continue
            if handled_prefixes and _under(node_path(gid), handled_prefixes):
                skip_count("lines", "handled_by_world")
                continue
            pts = getattr(ld, "m_Positions", None) or []
            loop = bool(getattr(ld, "m_Loop", False))
            params = getattr(ld, "m_Parameters", None)
            if params is not None:
                wmul = getattr(params, "widthMultiplier", None)
                wmul = 1.0 if wmul is None else float(wmul)
                wcurve = getattr(params, "widthCurve", None)
                al = getattr(params, "alignment", None)
                align = 1 if al is None else int(al)
                grad = getattr(params, "colorGradient", None)
            else:                                              # legacy serialization
                wmul = float(getattr(ld, "m_WidthMultiplier", 1.0) or 1.0)
                wcurve = getattr(ld, "m_WidthCurve", None)
                align = 1
                grad = getattr(ld, "m_ColorGradient", None)
            keys = getattr(wcurve, "m_Curve", None) if wcurve is not None else None
            width = wmul * (float(getattr(keys[0], "value", 1.0)) if keys else 1.0)
            p3 = [(float(p.x), float(p.y), float(p.z)) for p in pts]
            if len(p3) < 2 or (loop and len(p3) < 3):
                skip_count("lines", "few_points")
                continue
            if width <= 1e-9:
                skip_count("lines", "zero_width")
                continue
            world_space = bool(getattr(ld, "m_UseWorldSpace", False))
            lwm = mat_identity() if world_space else wm
            eye_l = None
            if align == 0:                                     # View: same eye build_profile records for the player
                ew = player_eye()
                if ew is not None:
                    eye_l = ew if world_space else mat_apply(mat_inverse(wm), ew)
            mesh = line_mesh(p3, width, loop, align, eye_l)
            if mesh is None:
                skip_count("lines", "degenerate")
                continue
            lmats = getattr(ld, "m_Materials", None) or []
            lraw = mat_raw(lmats[0] if lmats else getattr(ld, "m_Material", None))
            _, lmain = mat_main(lraw)
            lti = tex_ix(lmain.m_Texture) if lmain is not None and texture_usable(lmain) else -1
            if lraw is not None:
                ecol = lraw["cols"].get(pick_color_prop(lraw["shobj"], lraw["cols"], "emission"))
                has_em = ecol is not None and max(ecol[:3]) > 0.01
                lcls, lfl = classify(lraw["shn"], lraw["floats"], lraw["kws"], lraw["queue"], has_em, game_cs)
            else:
                lcls, lfl = CLASS_UNLIT, 0
            if lcls == CLASS_SKIP:
                skip_count("lines", "skip_class")
                continue
            lfl |= F_DOUBLE
            g4 = gradient_first(grad)
            mc = mat_color(lraw)
            lcol = (g4[0] * mc[0], g4[1] * mc[1], g4[2] * mc[2], g4[3] * mc[3])
            lshn = lraw["shn"] if lraw is not None else "Sprites/Default"
            lnm = lraw["matname"] if lraw is not None else "Line"
            mi = pb.add_mesh(("line", gid), lambda mesh=mesh: mesh)
            lmat = pb.add_material(("line", lti, lcls, lfl, tuple(round(v, 4) for v in lcol)),
                                   lambda lti=lti, lcls=lcls, lfl=lfl, lcol=lcol, lshn=lshn, lnm=lnm: make_material(
                                       tex=lti, cls=lcls, flags=lfl, color=lcol, shader=pb.name(lshn), name=pb.name(lnm)))
            lpos, lquat, lscale = mat_decompose(lwm)
            pb.add_node(mi, [lmat], g["name"], lpos, lquat, lscale)
            rep["lines_exported"] += 1
        # skinned renderers: bake the stored pose into a static world-space mesh, identity node transform (no animation in the pack)
        for sr in g.get("SkinnedMeshRenderer", []):
            rd = sr.read()
            if not getattr(rd, "m_Enabled", 1):
                rep["skipped_disabled"] += 1
                rep["skipped_skinned"] += 1
                continue
            if secondary_camera_above(gid):
                rep["skinned_skipped_secondary_camera"] += 1
                rep["skipped_skinned"] += 1
                continue
            mp = getattr(rd, "m_Mesh", None)
            if mp is None or not getattr(mp, "path_id", 0):
                rep["skipped_nomesh"] += 1
                rep["skipped_skinned"] += 1
                continue
            mi = skinned_mesh_ix(sr, rd, mp, wm)
            if mi < 0:
                rep["skipped_nomesh"] += 1
                rep["skipped_skinned"] += 1
                continue
            mats = [mat_ix(p) for p in (getattr(rd, "m_Materials", None) or [])]
            mats = [m for m in mats if m >= 0] or [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
            if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                rep["skipped_skip_class"] += 1
                rep["skipped_skinned"] += 1
                continue
            pb.add_node(mi, mats, g["name"], (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
            rep["skinned_exported"] += 1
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
            font = _font_atlas(to, tf, gn, font_atlas_cap if font_atlas_cap else tex_cap, pb, rep) if kind != "ugui" else -1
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
            if light_skipped(gid):
                rep["lights_skipped"] = rep.get("lights_skipped", 0) + 1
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
                    if r.get("capped"):
                        rep["textures_capped"].append(dict(name=nm, src=[r["src_w"], r["src_h"]], size=[r["w"], r["h"]], cap=tex_cap))
                    return r
                pb.add_texture(("extra", nm), build_extra)
        rep["extra_textures_missing"] = sorted(want)
    icon_spec = (profile or {}).get("icon_renders")
    if icon_spec:
        try:
            icons = render_prefab_icons(data_dir, icon_spec, log)
        except ImportError:                                    # a broken install (frozen build without numpy): never cache an icon-less pack under the full key
            raise
        except Exception as e:                                 # noqa: BLE001 - icons are optional decoration of the pack
            log("icon_renders failed: %s" % str(e)[:120])
            icons = {}
        for nm, img in sorted(icons.items()):
            pb.add_texture(("icon", nm), lambda img=img, nm=nm: _img_texture(img, True, pb.name(nm)))
        rep["icon_renders"] = sorted(icons)
    gfont_info, sprite_m = {}, {}
    if (profile or {}).get("glyph_fonts") or (profile or {}).get("tmp_sprites"):
        gn2 = _text_generator(data_dir, objs[0].assets_file.unity_version) if objs else None
        if gn2 is not None:
            for fname, (atlas_entries, info) in tmp_glyph_fonts(data_dir, profile.get("glyph_fonts"), gn2, log).items():
                added = []
                for tex, key, desc in atlas_entries:
                    if tex is None or key is None:
                        added.append(-1)
                        continue

                    def build_atlas(tex=tex, desc=desc):
                        tobj = tex.read()
                        r = _alpha_only_white(_decode_texture(tobj, 0, 0, with_mips=False), tobj)   # SDF atlas: full size, one level (crisp threshold)
                        if r is not None:
                            r["name"] = pb.name(desc["tex"])
                        return r
                    added.append(pb.add_texture(("font",) + key, build_atlas))
                if added and added[0] >= 0:
                    gfont_info[fname] = info
            for nm, img in sorted(tmp_sprite_icons(data_dir, profile.get("tmp_sprites"), gn2, log).items()):
                if pb.add_texture(("tmpsprite", nm), lambda img=img, nm=nm: _img_texture(img, False, pb.name(nm))) >= 0:
                    sprite_m[nm] = [round(float(v), 3) for v in img.info.get("metrics", [])]     # w, h, bearingX, bearingY, advance, sprite point size
            rep["glyph_fonts"] = sorted(gfont_info)
    ix = int(scene_file[5:]) if scene_file.startswith("level") and scene_file[5:].isdigit() else -1
    meta = dict(game=os.path.basename(os.path.dirname(os.path.normpath(data_dir))) if False else "", scene=scene_file,
                scene_name=sc_names[ix] if 0 <= ix < len(sc_names) else "", unity=str(objs[0].assets_file.unity_version) if objs else "")
    if rs_obj is not None:
        try:
            rsd = rs_obj.read()
        except Exception:                                  # noqa: BLE001
            rsd = None
        sky_name = ""
        try:
            sm = getattr(rsd, "m_SkyboxMaterial", None)
            if sm is not None and getattr(sm, "path_id", 0):
                sky_name = getattr(sm.read(), "m_Name", "") or ""
        except Exception:                                  # noqa: BLE001
            sky_name = ""
        cs = player_color_space(data_dir)
        pb.env = env_record(rsd, cs, pb.name(sky_name) if sky_name else -1)
        if pb.env is not None:
            rep["environment"] = dict(ambient_mode=pb.env[0], color_space=cs, fog=bool(pb.env[3]), fog_mode=pb.env[4],
                                      reflection_intensity=round(pb.env[25], 6), skybox=sky_name)
    rep["lights"] = dict(exported=len(pb.lights), shadows=sum(1 for l in pb.lights if int(l[14]) > 0))
    recs = []
    if data and PACK_REV >= 2:
        try:
            gn = text_gen()
            recs = data_objects_from_objects(objs, scene_file, gen=gn, go_path=node_path, go_name=lambda g: goi.get(g, {}).get("name", ""), rep=rep) if gn else []
            if gn is None:
                rep["data_no_typetree_generator"] = True
            for f in data_files(data_dir):
                if f.startswith("level") or f in ("globalgamemanagers", "unity default resources"):
                    continue
                try:
                    e2 = UnityPy.load(os.path.join(data_dir, f))
                except Exception:                              # noqa: BLE001
                    continue
                recs += data_objects_from_objects(sorted(e2.objects, key=lambda o: o.path_id), f, gen=gn, rep=rep) if gn else []
            merged = merge_data_records(recs)
            if merged["counts"]["objects"]:
                pb.data = merged
            dobj = dict(merged["counts"])
            for k in ("data_records", "data_scriptable", "data_skipped_engine", "data_no_typetree", "data_unreadable"):
                if k in rep:
                    dobj[k] = rep[k]
            rep["dataobjects"] = dobj
        except UnityGameError:
            raise
        except Exception as e:                                 # noqa: BLE001 - data export must never break the scene pack
            rep["dataobjects"] = {"error": str(e)[:160]}
    # audio: every AudioClip a data-object reference points at (all of them: no length cap, no budget, duplicate names kept). A game without
    # data objects falls back to every AudioClip of the asset files. The world still looks clips up by name; order is deterministic.
    used = 0
    clip_list = []
    clip_keys = set()
    audio_envs = [env]                                         # keep the environments alive: o.read() / samples need their resource readers
    for f in [scene_file] + [n for n in data_files(data_dir) if not n.startswith("level")]:
        try:
            e2 = env if f == scene_file else UnityPy.load(os.path.join(data_dir, f))
        except Exception:                                      # noqa: BLE001
            continue
        if e2 is not env:
            audio_envs.append(e2)
        objs2 = sorted(e2.objects, key=lambda o: o.path_id)
        externals_by_file[os.path.basename(f)] = _externals_of(objs2)
        for o in objs2:
            if o.type.name == "AudioClip":
                key = (os.path.basename(f), int(o.path_id))
                clip_keys.add(key)
                clip_list.append((f, o, key))
    referenced = referenced_clip_keys(recs, clip_keys, externals_by_file)
    selected = [c for c in clip_list if c[2] in referenced] if referenced else list(clip_list)
    selected.sort(key=lambda c: (os.path.basename(c[0]), c[2][1]))
    failed = []
    for f, o, key in selected:
        try:
            d = o.read()
        except Exception:                                      # noqa: BLE001
            failed.append(key[0] + ":" + str(key[1]))
            continue
        nm = getattr(d, "m_Name", "") or ("clip%d" % key[1])
        a = _decode_audio(d, audio_rate_cap, data_dir)
        if a is None:
            failed.append(nm)
            continue
        used += len(a["pcm"])
        pb.audio.append(dict(rate=a["rate"], pcm=a["pcm"], name=pb.name(nm)))
    rep["audio_total"] = len(clip_list)
    rep["audio_referenced"] = len(referenced)
    rep["audio_unreferenced"] = max(0, len(clip_list) - len(referenced))
    rep["audio_count"] = len(pb.audio)
    rep["audio_failed"] = failed
    pb.prof = build_profile(dict(profile or {}, glyph_fonts=gfont_info, tmp_sprite_metrics=sprite_m) if (gfont_info or sprite_m) else profile, goi, tr, world, rep,
                            objs=objs, gen=text_gen)
    pb.loct = build_loct(data_dir, profile, rep)
    limit = int(part_limit_mb * 1024 * 1024)
    data, parts = pb.build_bundle(meta, part_limit=limit)
    validate_pack(data)
    for p in parts:
        validate_part(p["bytes"], read_pack(data))
    rep.update(pack_bytes=len(data), scene=scene_file, counts=json.loads(read_pack(data)["INDX"][0])["counts"], audio_bytes=used)
    rep["part_limit"] = limit
    rep["parts"] = [dict(name=p["name"], kind=p["kind"], size=p["size"], sha=p["sha"], count=p["count"]) for p in parts]
    rep["pack_total_bytes"] = len(data) + sum(p["size"] for p in parts)
    rep["materials_vertex_colour"] = rep.get("materials_vertex_colour", 0) + pb.vertex_colour_mats
    rep["font_atlas_bytes"] = sum(len(pb.texs[f["tex"]]["data"]) for f in pb.fonts)
    rep["lightmaps"] = dict(scene_lightmaps=len(lm_list), exported=len(pb.lightmaps), nodes=rep.pop("lightmapped_nodes"), no_uv1=rep.pop("lightmap_no_uv1"),
                            bytes=sum(len(pb.texs[l["tex"]]["data"]) for l in pb.lightmaps), **lm_info)
    rep["textures_stats"] = texture_stats(pb.texs)
    return data, parts, rep


# ───────────────────────── texture / post-processing audit (docs + texaudit.tsv) ─────────────────────────
AUDIT_COLUMNS = ("path", "gameobject_id", "renderer_id", "renderer_index", "active", "enabled", "mesh", "node_exported", "material_slot",
                 "material", "shader", "class", "queue", "texture_property", "texture_role", "texture_name", "texture_type", "width", "height",
                 "src_width", "src_height", "filter", "wrap_u", "wrap_v", "srgb", "mips", "albedo_property", "albedo_property_legacy",
                 "carried", "carried_legacy", "in_pack", "renderer_textured", "renderer_textured_legacy", "note",
                 "look_source", "look_detail", "data_gap")


def _fmt_rgba(c):
    return "(" + ", ".join("%.4g" % float(x) for x in c) + ")"


def _mesh_colour_meta(mesh_ptr):
    """vertex colours of a MeshFilter's mesh -> dict(count, rgb_lo, rgb_hi, alpha_lo, alpha_hi) or None. Same reader as the exporter."""
    if mesh_ptr is None or _ptr_key(mesh_ptr) is None:
        return None
    try:
        from UnityPy.helpers.MeshHelper import MeshHandler
        m = mesh_ptr.read()
        h = MeshHandler(m)
        h.process()
        cols = h.m_Colors
        if not cols or (h.m_Vertices and len(cols) != len(h.m_Vertices)):
            return None
        rgb = [[float(c[i]) for c in cols] for i in range(3)]
        return dict(count=len(cols), rgb_lo=[min(v) for v in rgb], rgb_hi=[max(v) for v in rgb],
                    alpha_lo=min(float(c[3]) for c in cols), alpha_hi=max(float(c[3]) for c in cols))
    except Exception:                                      # noqa: BLE001
        return None


SCREEN_WORDS = ("screen", "monitor", "display", "television", "billboard")
NON_SCREEN_WORDS = ("cable", "mask", "power", "strip", "plug", "frame", "border")
SCREEN_FIELDS = ("screen", "monitor", "display", "texture", "tex", "text", "rawimage", "rendertexture", "maintexture")


def _field_tokens(name):
    """'mainScreenRendererImage' -> ['main', 'screen', 'renderer', 'image'] (camelCase / PascalCase words, lower case)."""
    return [w.lower() for w in re.findall(r"[A-Z]?[a-z0-9]+", str(name or ""))]


def object_export_index(objects):
    """data-object export ({"classes": {name: {"objects": [{path, fields, ...}]}}}) -> {hierarchy path: [(script, fields), ...]}."""
    by_path = {}
    for cls, c in (objects or {}).get("classes", {}).items():
        for o in c.get("objects", []):
            by_path.setdefault(o.get("path", ""), []).append((cls, o.get("fields", {})))
    return by_path


def runtime_gap(path, objects):
    """The script that owns a runtime-only screen surface, or ''. A renderer whose own name (or its immediate parent) names a screen /
    monitor / display and whose hierarchy has a MonoBehaviour with screen / texture / render / text fields cannot get its content from the
    scene data: the script creates it at runtime (RenderTexture / world-space UI / TMP text). Generic: only hierarchy paths and script field
    names are used. Cable masks / frames / plugs over a screen are not screens themselves."""
    if not objects:
        return ""
    parts = (path or "").split("/")
    own = parts[-1].lower() if parts else ""
    parent = parts[-2].lower() if len(parts) > 1 else ""
    if any(w in own for w in NON_SCREEN_WORDS):
        return ""
    if not any(w in own for w in SCREEN_WORDS) and not any(w in parent for w in SCREEN_WORDS):
        return ""
    by_path = objects if isinstance(objects, dict) and all(isinstance(v, list) for v in objects.values()) else object_export_index(objects)
    for i in range(len(parts), 0, -1):
        pref = "/".join(parts[:i])
        for cls, fields in by_path.get(pref, []):
            hits = [k for k in fields if any(t in SCREEN_FIELDS for t in _field_tokens(k))]
            if hits:
                return "%s (runtime %s)" % (cls, ", ".join(hits[:4]))
    return ""


def material_look(color_nm, color, emis_nm, emis, has_main, main_name, mesh_col, use_vcol, data_gap=""):
    """What gives a material slot its look: texture, material colour / emission colour property, mesh vertex colours, invisibility, or a
    runtime script. -> dict(look_source, look_detail, data_gap). Generic; the audit writes it for every row."""
    parts, detail = [], []
    if has_main:
        parts.append("texture")
        detail.append("%s=%s" % (main_name or "main", main_name or ""))
    if use_vcol and mesh_col:
        parts.append("vertex colour")
        detail.append("vertex colours %d verts (rgb %s..%s, alpha %.3g..%.3g)" % (
            mesh_col["count"], _fmt_rgba(mesh_col["rgb_lo"]), _fmt_rgba(mesh_col["rgb_hi"]), mesh_col["alpha_lo"], mesh_col["alpha_hi"]))
    if max(emis) > 0.01:
        parts.append("emission colour")
        detail.append("%s=%s" % (emis_nm or "_EmissionColor", _fmt_rgba(tuple(emis) + (1.0,))))
    white = all(abs(float(color[i]) - 1.0) < 1e-4 for i in range(3))
    if not has_main and float(color[3]) < 0.01:
        parts.insert(0, "invisible")
        detail.insert(0, "%s=%s (alpha < 1/100)" % (color_nm or "_Color", _fmt_rgba(color)))
    elif not white:
        parts.append("material colour (black)" if max(float(x) for x in color[:3]) <= 0.002 else "material colour")
        detail.append("%s=%s" % (color_nm or "_Color", _fmt_rgba(color)))
    elif not has_main and not (use_vcol and mesh_col) and max(emis) <= 0.01:
        parts.append("material colour (white)")
        detail.append("%s=%s" % (color_nm or "_Color", _fmt_rgba(color)))
    if data_gap:
        parts.append("runtime script")
        detail.append(data_gap)
    return dict(look_source=" + ".join(dict.fromkeys(parts)) or "untextured", look_detail="; ".join(detail), data_gap=data_gap)


def _audit_index(env):
    """scene index for the audit: transforms, game objects (names / active / transform), component lists, paths."""
    tr, goi = {}, {}
    for o in env.objects:
        t = o.type.name
        if t in ("Transform", "RectTransform"):
            d = o.read()
            tr[o.path_id] = dict(go=d.m_GameObject.path_id, father=d.m_Father.path_id)
            goi.setdefault(d.m_GameObject.path_id, {})["Transform"] = o.path_id
        elif t == "GameObject":
            d = o.read()
            goi.setdefault(o.path_id, {}).update(name=d.m_Name, active=bool(d.m_IsActive))
        elif t in ("MeshFilter", "MeshRenderer", "SkinnedMeshRenderer", "BoxCollider", "MeshCollider", "Light", "Canvas", "Camera",
                   "ParticleSystemRenderer"):
            g = o.read().m_GameObject.path_id
            goi.setdefault(g, {}).setdefault(t, []).append(o)

    def path(gid):
        parts, seen = [], set()
        while gid and gid not in seen:
            seen.add(gid)
            g = goi.get(gid)
            if not g:
                break
            parts.append(g.get("name", ""))
            tid = g.get("Transform")
            f = tr[tid]["father"] if tid in tr else 0
            gid = tr[f]["go"] if f in tr else 0
        return "/".join(reversed(parts))

    def active(gid):
        seen = set()
        while gid and gid not in seen:
            seen.add(gid)
            g = goi.get(gid)
            if not g or not g.get("active", True):
                return False
            tid = g.get("Transform")
            if tid is None:
                return True
            f = tr[tid]["father"]
            gid = tr[f]["go"] if f in tr else 0
        return True
    return goi, tr, path, active


def _legacy_albedo(texs):
    """the converter's pre-audit rule: _MainTex / _BaseMap / _BaseColorMap / _Albedo with a non-null pointer (no shader metadata,
    no fallback, no profile). Used to report untextured -> textured."""
    for nm in ("_MainTex", "_BaseMap", "_BaseColorMap", "_Albedo"):
        env = texs.get(nm)
        if env is not None and _ptr_key(getattr(env, "m_Texture", None)) is not None:
            return nm
    return ""


def _tex_meta(ptr):
    """texture audit facts of a material texture slot: name / class / size / filter / wrap / colour space / mips / decodable."""
    out = dict(name="", type="", w="", h="", filter="", wrap_u="", wrap_v="", srgb="", mips="", image=False)
    tn = _ptr_type_name(ptr)
    out["type"] = tn
    if not tn:
        return out
    try:
        t = ptr.read()
    except Exception:                                          # noqa: BLE001
        return out
    out["name"] = str(getattr(t, "m_Name", "") or "")
    out["w"] = int(getattr(t, "m_Width", 0) or 0)
    out["h"] = int(getattr(t, "m_Height", 0) or 0)
    ts = getattr(t, "m_TextureSettings", None)
    f = int(getattr(ts, "m_FilterMode", -1)) if ts is not None else -1
    out["filter"] = {0: "Point", 1: "Bilinear", 2: "Trilinear"}.get(f, str(f))
    wu = int(getattr(ts, "m_WrapU", -1)) if ts is not None else -1
    wv = int(getattr(ts, "m_WrapV", -1)) if ts is not None else -1
    out["wrap_u"] = {0: "Repeat", 1: "Clamp", 2: "Mirror", 3: "MirrorOnce"}.get(wu, str(wu))
    out["wrap_v"] = {0: "Repeat", 1: "Clamp", 2: "Mirror", 3: "MirrorOnce"}.get(wv, str(wv))
    cs = getattr(t, "m_ColorSpace", None)
    out["srgb"] = "" if cs is None else ("sRGB" if int(cs) != 0 else "linear")
    mc = getattr(t, "m_MipCount", None)
    out["mips"] = "" if mc is None else int(mc)
    if tn == "Texture2D":
        if hasattr(t, "image"):                            # real UnityPy object
            try:
                out["image"] = t.image is not None
            except Exception:                              # noqa: BLE001
                out["image"] = False
        else:                                              # synthetic / abstract object model in the tests
            out["image"] = True
    return out


def audit_scene(data_dir, scene_file="auto", profile=None, include_inactive=False, pack=None, objects=None, log=print):
    """-> (rows, summary). One TSV row per MeshRenderer / material slot / texture property of the scene (ALL non-null texture properties
    plus the resolved albedo slot, even when empty). `carried` says whether the converter's export carries that texture; the legacy
    columns show what the pre-audit rule (_MainTex & co. only) did, so `textures_gained` is the untextured -> textured count.
    `objects` = optional data-object export (dict or path): its MonoBehaviours name the runtime screen scripts (look_source / data_gap)."""
    UnityPy = _unitypy()
    if scene_file == "auto":
        scene_file = pick_scene(inventory(data_dir))
    if isinstance(objects, str):
        with open(objects, encoding="utf-8") as fh:
            objects = json.load(fh)
    obj_index = object_export_index(objects) if objects else None
    env = UnityPy.load(os.path.join(data_dir, scene_file))
    goi, tr, path, active = _audit_index(env)
    rows = []
    summary = dict(scene=scene_file, renderers=0, exported_renderers=0, exported_textured=0, exported_untextured=0,
                   legacy_textured=0, legacy_untextured=0, textures_gained=0, textures_lost=0, gained_renderers=[], lost_renderers=[],
                   material_slots=0, materials=0, materials_with_main_texture=0, shaders={}, texture_properties={}, texture_types={},
                   texture_settings={}, renderers_without_texture=[], screen_fallback_texture=0, screen_emissive_fallback=0,
                   renderers_with_vertex_colour=0, look_sources={}, data_gaps=[])
    mat_cls = {}
    mat_names = set()
    tex_cache = {}
    pack_mats = {}
    if pack:
        try:
            with open(pack, "rb") as fh:
                sec = read_pack(fh.read())
            names = sec["STRS"][0].decode("utf-8").split("\n")
            mb = sec["MATS"][0]
            for i in range(sec["MATS"][1]):
                w = struct.unpack_from("<24i", mb, i * 96)
                pack_mats.setdefault(names[w[17]], [False, False])
                pack_mats[names[w[17]]][0] = pack_mats[names[w[17]]][0] or w[0] >= 0
                pack_mats[names[w[17]]][1] = pack_mats[names[w[17]]][1] or w[1] >= 0
        except Exception as e:                                 # noqa: BLE001
            log("audit: pack %s not readable: %s" % (pack, e))

    def meta(ptr):
        k = _ptr_key(ptr)
        if k not in tex_cache:
            tex_cache[k] = _tex_meta(ptr)
        return tex_cache[k]

    def usable(ptr):
        m = meta(ptr)
        return m["type"] == "Texture2D" and m["image"]

    for gid in sorted(goi):
        g = goi[gid]
        if "MeshRenderer" not in g or "Transform" not in g:
            continue
        p = path(gid)
        act = active(gid)
        flt = g.get("MeshFilter")
        meshname = ""
        mesh_col = None
        if flt:
            try:
                meshobj = flt[0].read().m_Mesh
                meshname = str(getattr(meshobj.read(), "m_Name", "") or "") if getattr(meshobj, "path_id", 0) else ""
                mesh_col = _mesh_colour_meta(meshobj)
            except Exception:                                  # noqa: BLE001
                meshname = ""
        if mesh_col:
            summary["renderers_with_vertex_colour"] += 1
        gap = runtime_gap(p, obj_index)
        for ri, r in enumerate(g["MeshRenderer"]):
            rd = r.read()
            rb, ra = [], []
            row0 = len(rows)
            mats_here = []
            gaps_here = []
            for si, mp in enumerate(rd.m_Materials):
                if not getattr(mp, "path_id", 0):
                    rows.append(dict(path=p, gameobject_id=gid, renderer_id=r.path_id, renderer_index=ri, active=act, enabled=bool(rd.m_Enabled),
                                     mesh=meshname, node_exported="no", material_slot=si, material="<null>", shader="", **{"class": ""},
                                     queue="", texture_property="", texture_role="", texture_name="", texture_type="", width="", height="",
                                     src_width="", src_height="", filter="", wrap_u="", wrap_v="", srgb="", mips="", albedo_property="",
                                     albedo_property_legacy="", carried="no", carried_legacy="no", renderer_textured="no",
                                     renderer_textured_legacy="no", note="empty material slot", look_source="", look_detail="", data_gap=""))
                    continue
                m = mp.read()
                shobj = None
                try:
                    shobj = m.m_Shader.read()
                    shn = (getattr(shobj, "m_ParsedForm", None) and shobj.m_ParsedForm.m_Name) or getattr(shobj, "m_Name", "") or ""
                except Exception:                              # noqa: BLE001
                    shn = ""
                mname = str(getattr(m, "m_Name", "") or "")
                sp = m.m_SavedProperties
                cols = {k2: (v.r, v.g, v.b, v.a) for k2, v in sp.m_Colors}
                floats = {k2: float(v) for k2, v in sp.m_Floats}
                texs = {k2: v for k2, v in sp.m_TexEnvs}
                props = list(texs.items())
                kws = list(getattr(m, "m_ValidKeywords", None) or []) + str(getattr(m, "m_ShaderKeywords", "") or "").split()
                emis_col_nm = pick_color_prop(shobj, cols, "emission")
                emis = (cols.get(emis_col_nm) or (0, 0, 0, 1))[:3]
                alb_nm = pick_texture_prop(albedo_candidates(shobj, props, profile, mname), props, lambda n: usable(texs[n].m_Texture))
                leg_nm = _legacy_albedo(texs)
                em_nm = pick_texture_prop(emission_candidates(shobj, props, profile, mname), props, lambda n: usable(texs[n].m_Texture))
                em_ok = bool(em_nm) and usable(texs[em_nm].m_Texture)
                has_em = max(emis) > 0.01 or ("_EMISSION" in kws and em_ok)
                queue = getattr(m, "m_CustomRenderQueue", -1)
                cls, _fl = classify(shn, floats, kws, queue, has_em)
                # screen / render-texture fallback exactly like mat_ix
                main_ptr = getattr(texs.get(alb_nm), "m_Texture", None) if alb_nm else None
                needs_fb = main_ptr is not None and _ptr_key(main_ptr) is not None and not usable(main_ptr)
                fb_nm = ""
                if needs_fb:
                    for nm in emission_candidates(shobj, props, profile, mname):
                        if nm in texs and usable(texs[nm].m_Texture):
                            fb_nm = nm
                            break
                    if not fb_nm:
                        hints = ("fallback", "placeholder", "default", "off", "screen", "monitor", "display", "background", "backdrop", "bg")
                        fb_nm = next((nm for nm, e in props if usable(e.m_Texture) and any(h in _words(nm, "") for h in hints)), "")
                    if fb_nm:
                        alb_nm = fb_nm
                main_ok = bool(alb_nm) and alb_nm in texs and usable(texs[alb_nm].m_Texture)
                if main_ok and any(nm != alb_nm and nm in texs and _ptr_key(texs[nm].m_Texture) is not None and not usable(texs[nm].m_Texture)
                                   for nm in albedo_candidates(shobj, props, profile, mname)):
                    summary["screen_fallback_texture"] += 1
                if needs_fb and not fb_nm and max(emis) > 0.01:
                    summary["screen_emissive_fallback"] += 1
                leg_ok = bool(leg_nm) and usable(texs[leg_nm].m_Texture)
                rb.append(main_ok)
                ra.append(leg_ok)
                mats_here.append(shn)
                mat_cls[(r.path_id, si)] = cls
                mat_names.add(mname)
                summary["material_slots"] += 1
                summary["materials_with_main_texture"] += 1 if main_ok else 0
                col_nm = pick_color_prop(shobj, cols, "albedo")
                color = cols.get(col_nm) or (1, 1, 1, 1)
                use_vcol = shader_uses_vertex_color(shn, kws, floats, props, shobj) or (mesh_col is not None and not main_ok and not (has_em and em_ok))
                mgap = gap if not main_ok else ""
                if mgap:
                    gaps_here.append(mgap)
                look = material_look(col_nm, color, emis_col_nm, emis, main_ok, alb_nm, mesh_col, use_vcol, mgap)
                ls = look["look_source"]
                summary["look_sources"][ls] = summary["look_sources"].get(ls, 0) + 1
                base = dict(path=p, gameobject_id=gid, renderer_id=r.path_id, renderer_index=ri, active=act, enabled=bool(rd.m_Enabled),
                            mesh=meshname, material_slot=si, material=mname, shader=shn, **{"class": CLASS_NAMES[cls] if 0 <= cls < len(CLASS_NAMES) else cls},
                            queue=queue, albedo_property=alb_nm, albedo_property_legacy=leg_nm, **look)
                listed = set()
                for nm, e in props:
                    ptr = getattr(e, "m_Texture", None)
                    if _ptr_key(ptr) is None:
                        continue
                    tm = meta(ptr)
                    role = "main" if nm == alb_nm else ("emission" if nm == em_nm and has_em else "other")
                    carried = "yes (main)" if nm == alb_nm and main_ok else ("yes (emission)" if nm == em_nm and has_em and em_ok else "no")
                    carried_legacy = "yes (legacy main)" if nm == leg_nm and leg_ok else "no"
                    note = ""
                    if tm["type"] not in ("Texture2D", ""):
                        note = "%s is not a Texture2D: cannot be packed" % tm["type"]
                    elif tm["type"] == "Texture2D" and not tm["image"]:
                        note = "image decode failed"
                    elif role == "other":
                        note = "property not exported (the pack carries the main + emission slots)"
                    rows.append(dict(base, texture_property=nm, texture_role=role, texture_name=tm["name"], texture_type=tm["type"], width=tm["w"],
                                     height=tm["h"], src_width=tm["w"], src_height=tm["h"], filter=tm["filter"], wrap_u=tm["wrap_u"],
                                     wrap_v=tm["wrap_v"], srgb=tm["srgb"], mips=tm["mips"], carried=carried, carried_legacy=carried_legacy, note=note))
                    listed.add(nm)
                if alb_nm and alb_nm not in listed:
                    rows.append(dict(base, texture_property=alb_nm, texture_role="main", texture_name="", texture_type="", width="", height="",
                                     src_width="", src_height="", filter="", wrap_u="", wrap_v="", srgb="", mips="", carried="no",
                                     carried_legacy="no", note="albedo slot empty: solid colour (original _Color)"))
                    empty_row = True
                else:
                    empty_row = False
                if not listed and not empty_row:
                    rows.append(dict(base, texture_property="", texture_role="", texture_name="", texture_type="", width="", height="",
                                     src_width="", src_height="", filter="", wrap_u="", wrap_v="", srgb="", mips="", carried="no",
                                     carried_legacy="no", note="material sets no texture property"))
            node_exported = (bool(act) or include_inactive) and bool(rd.m_Enabled) and bool(meshname)
            cls_list = [mat_cls.get((r.path_id, si), 0) for si in range(len(rd.m_Materials))]
            node_exported = node_exported and any(c != CLASS_SKIP for c in cls_list)
            tex_new = node_exported and any(rb)
            tex_old = node_exported and any(ra)
            if node_exported and not tex_new:
                summary["data_gaps"].extend(gaps_here)
            summary["renderers"] += 1
            summary["exported_renderers"] += 1 if node_exported else 0
            summary["exported_textured"] += 1 if tex_new else 0
            summary["exported_untextured"] += 1 if node_exported and not tex_new else 0
            summary["legacy_textured"] += 1 if tex_old else 0
            summary["legacy_untextured"] += 1 if node_exported and not tex_old else 0
            if node_exported and tex_new and not tex_old:
                summary["textures_gained"] += 1
                summary["gained_renderers"].append(p)
            if node_exported and tex_old and not tex_new:
                summary["textures_lost"] += 1
                summary["lost_renderers"].append(p)
            if node_exported and not tex_new:
                summary["renderers_without_texture"].append(p)
            for rr in rows[row0:]:
                rr["node_exported"] = "yes" if node_exported else "no"
                rr["renderer_textured"] = "yes" if tex_new else "no"
                rr["renderer_textured_legacy"] = "yes" if tex_old else "no"
            for shn2 in mats_here:
                summary["shaders"][shn2] = summary["shaders"].get(shn2, 0) + 1
    summary["materials"] = len(mat_names)
    # property / setting histograms + worst-case texture settings
    for rr in rows:
        if pack_mats:
            role = rr.get("texture_role")
            pm = pack_mats.get(rr.get("material", ""), [False, False])
            rr["in_pack"] = "yes" if (role == "main" and pm[0]) or (role == "emission" and pm[1]) else (
                "n/a (renderer not exported)" if rr.get("node_exported") != "yes" else "no")
        else:
            rr["in_pack"] = ""
        if rr["texture_property"]:
            k = rr["texture_property"]
            summary["texture_properties"][k] = summary["texture_properties"].get(k, 0) + 1
        if rr["texture_type"]:
            summary["texture_types"][rr["texture_type"]] = summary["texture_types"].get(rr["texture_type"], 0) + 1
        for k in ("filter", "wrap_u", "wrap_v", "srgb", "mips"):
            if rr[k] not in ("", None):
                d = summary["texture_settings"].setdefault(k, {})
                d[str(rr[k])] = d.get(str(rr[k]), 0) + 1
    summary["textures_gained_renderers"] = summary.pop("gained_renderers")
    summary["textures_lost_renderers"] = summary.pop("lost_renderers")
    summary["data_gaps"] = sorted(set(summary["data_gaps"]))
    for rr in rows:
        rr.setdefault("look_source", "")
        rr.setdefault("look_detail", "")
        rr.setdefault("data_gap", "")
    return rows, summary


def pp_overrides(tree):
    """PostProcessEffectSettings typetree dict -> {parameter: value} of the parameters the profile overrides (overrideState = 1)."""
    out = {}
    for k, v in (tree or {}).items():
        if k in ("m_GameObject", "m_Script", "m_Name", "active", "enabled") or not isinstance(v, dict):
            continue
        if v.get("overrideState") in (1, True):
            out[k] = v.get("value")
    return out


def audit_postprocess(data_dir, scene_file="auto", log=print):
    """Post-processing of the scene: PostProcessVolume / URP Volume profiles (every effect + overridden parameters), PostProcessLayer
    settings and hand-written camera effects (e.g. PSXEffects' pixelation / dither). Read-only; {} when the scene has none."""
    UnityPy = _unitypy()
    if scene_file == "auto":
        scene_file = pick_scene(inventory(data_dir))
    env = UnityPy.load(os.path.join(data_dir, scene_file))
    ver = str(env.objects[0].assets_file.unity_version) if env.objects else ""
    gen = _text_generator(data_dir, ver)
    out = dict(scene=scene_file, volumes=[], layers=[], camera_effects=[], notes=[])

    def tree_of(o, script):
        if gen is None:
            return None
        try:
            ns, cls, asm = script.m_Namespace, script.m_ClassName, script.m_AssemblyName
            return _mono_typetree(o, gen, asm, ns, cls)
        except Exception as e:                                 # noqa: BLE001
            out["notes"].append("%s:%s not readable (%s)" % (script.m_ClassName, getattr(o, "path_id", 0), str(e)[:80]))
            return None

    for o in sorted(env.objects, key=lambda x: x.path_id):
        if o.type.name != "MonoBehaviour":
            continue
        try:
            d = o.read(check_read=False)
            script = d.m_Script.read()
            go = d.m_GameObject.read()
        except Exception:                                      # noqa: BLE001
            continue
        cls = script.m_ClassName
        if cls in ("PostProcessVolume", "Volume"):
            t = tree_of(o, script) or {}
            ent = dict(component=cls, game_object=str(getattr(go, "m_Name", "")), is_global=t.get("isGlobal"), weight=t.get("weight"),
                       priority=t.get("priority"), blend_distance=t.get("blendDistance"), profile="", effects=[])
            prof_ptr = t.get("sharedProfile") or t.get("profile")
            if prof_ptr and prof_ptr.get("m_PathID"):
                try:
                    from UnityPy.classes import PPtr
                    po = PPtr(m_FileID=prof_ptr["m_FileID"], m_PathID=prof_ptr["m_PathID"], assetsfile=o.assets_file).deref()
                    ent["profile"] = str(getattr(po.read(check_read=False), "m_Name", "") or "")
                    pscript = po.read(check_read=False).m_Script.read()
                    pt = _mono_typetree(po, gen, pscript.m_AssemblyName, pscript.m_Namespace, pscript.m_ClassName) if gen is not None else {}
                    for s in (pt or {}).get("settings", []):
                        if not s.get("m_PathID"):
                            continue
                        so = PPtr(m_FileID=s["m_FileID"], m_PathID=s["m_PathID"], assetsfile=po.assets_file).deref()
                        sd = so.read(check_read=False)
                        ss = sd.m_Script.read()
                        st = _mono_typetree(so, gen, ss.m_AssemblyName, ss.m_Namespace, ss.m_ClassName) if gen is not None else {}
                        if st is None:
                            continue
                        ent["effects"].append(dict(effect=ss.m_ClassName, active=bool(st.get("active", 0)), enabled=bool((st.get("enabled") or {}).get("value", 0)),
                                                   overrides=pp_overrides(st)))
                except Exception as e:                         # noqa: BLE001
                    out["notes"].append("profile not readable (%s)" % str(e)[:100])
            out["volumes"].append(ent)
        elif cls == "PostProcessLayer":
            t = tree_of(o, script) or {}
            out["layers"].append(dict(component=cls, game_object=str(getattr(go, "m_Name", "")),
                                      antialiasing_mode=t.get("antialiasingMode"), stop_nan=t.get("stopNaNPropagation"),
                                      fog=(t.get("fog") or {}).get("enabled"),
                                      volume_layer=(t.get("volumeLayer") or {}).get("m_Bits")))
        elif isinstance(cls, str) and (cls in ("PSXEffects", "CameraPostProcessController") or "pixel" in cls.lower() or "postprocess" in cls.lower()):
            t = tree_of(o, script) or {}
            fields = {k: v for k, v in t.items() if not isinstance(v, dict) and k not in ("m_GameObject", "m_Script", "m_Name")}
            out["camera_effects"].append(dict(component=cls, game_object=str(getattr(go, "m_Name", "")), fields=fields))
    return out


# ───────────────────────── install detection (companion ownership entry) ─────────────────────────
def _ext_name(env, ptr):
    """lower-case name of the external asset file a PPtr of the scene points to ('' when local / unknown)."""
    try:
        return os.path.basename(env.assets[0].externals[ptr.file_id - 1].path).lower() if ptr.file_id > 0 else ""
    except Exception:                                          # noqa: BLE001
        return ""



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


def part_path(final, key, name):
    """cache path of one extra pack next to the main pack (<key>.<name>.gup)."""
    return os.path.join(os.path.dirname(final), "%s.%s.gup" % (key, name))


def _cached_parts(final, key, main, log):
    """the part files a cached main pack's MANI lists -> [dict(name, kind, size, sha, count, path)]; raises when any is missing / bad."""
    secs = read_pack(main)
    out = []
    for e in _manifest_entries(secs):
        p = part_path(final, key, e["name"])
        if not os.path.isfile(p) or os.path.getsize(p) != e["size"]:
            raise UnityGameError("missing / wrong sized part %s" % e["name"])
        with open(p, "rb") as fh:
            b = fh.read()
        validate_part(b, secs)
        if hashlib.sha1(b).hexdigest() != e["sha"]:
            raise UnityGameError("part %s sha mismatch" % e["name"])
        out.append(dict(e, path=p))
    return out


def build_cached(data_dir, cache_dir, scene="auto", log=print, **opts):
    """cache key = converter rev + input file contents + options. -> dict(path, size, key, cached, parts, report)."""
    os.makedirs(cache_dir, exist_ok=True)
    opts.setdefault("part_limit_mb", 95.0)
    if scene in ("auto", "main"):
        scene = pick_scene(inventory(data_dir))
    key = "unity-%s-%s" % (scene, cache_key(data_dir, scene, opts))
    final = os.path.join(cache_dir, key + ".gup")
    if os.path.isfile(final):
        try:
            with open(final, "rb") as fh:
                main = fh.read()
            validate_pack(main)
            parts = _cached_parts(final, key, main, log)
            return dict(path=final, size=os.path.getsize(final), key=key, cached=True, parts=parts, report=None)
        except UnityGameError as e:
            log("unitygame: cached pack rejected (%s), rebuilding" % e)
    data, parts, rep = export_bundle(data_dir, scene, log=log, **opts)
    validate_pack(data)
    tmp = final + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, final)
    out = []
    for p in parts:
        dst = part_path(final, key, p["name"])
        tmp = dst + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(p["bytes"])
        os.replace(tmp, dst)
        out.append(dict(name=p["name"], kind=p["kind"], size=p["size"], sha=p["sha"], count=p["count"], path=dst))
    return dict(path=final, size=len(data), key=key, cached=False, parts=out, report=rep)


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

    def __init__(self, part_limit_mb=95.0):
        self.converter, self.template = os.path.abspath(__file__), "unitygame.build_cached {spec}"
        self.part_limit_mb = float(part_limit_mb)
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
        if not prof:          # beta.9 staging: profile JSON not bundled -> a pack without lever / grid / HUD; never serve that silently
            raise RuntimeError("unity profile %s.json missing in %s (broken install)" % (game, PROFILE_DIR))
        try:
            import TypeTreeGeneratorAPI                    # noqa: F401  (DATA / TEXT / FONT need the game's MonoBehaviour type trees)
        except ImportError as e:
            raise RuntimeError("TypeTreeGeneratorAPI missing (broken install): the pack would have no game data: %r" % (e,))
        r = build_cached(data, cache_dir, scene, log=log, extra_textures=tuple(prof.get("extra_textures", ())), profile=prof,
                         part_limit_mb=self.part_limit_mb)
        rep = r.get("report") or {}
        if rep.get("data_no_typetree_generator"):        # the game's DLLs did not load: never serve / cache a pack without DATA / TEXT / FONT
            for p in [r["path"]] + [x.get("path") for x in r.get("parts", []) if x.get("path")]:
                try:
                    os.remove(p)
                except OSError:
                    pass
            raise RuntimeError("the game's Managed/*.dll type trees could not be loaded (TypeTreeGeneratorAPI) - pack not built")
        return dict(path=r["path"], size=r["size"], key=r["key"], cached=r["cached"], parts=r.get("parts", []),
                    seconds=round(time.monotonic() - t0, 3))


def write_tsv(path, columns, rows):
    """write rows (dicts) as a tab separated table; values are flattened (lists / dicts -> JSON) and tabs / newlines are escaped."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\t".join(columns) + "\n")
        for r in rows:
            cells = []
            for c in columns:
                v = r.get(c, "")
                if isinstance(v, (list, tuple, dict)):
                    v = json.dumps(v, sort_keys=True)
                v = str(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")
                cells.append(v)
            fh.write("\t".join(cells) + "\n")


def pp_rows(pp):
    """audit_postprocess() -> flat TSV rows (volume / effect / parameter = value)."""
    rows = []
    for vol in pp.get("volumes", []):
        rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect="(volume)", active="", parameter="profile",
                         value=vol.get("profile") or "none", note="global=%s weight=%s priority=%s" % (vol.get("is_global"), vol.get("weight"), vol.get("priority"))))
        if not vol["effects"]:
            rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect="(none)", active="", parameter="", value="",
                             note="profile: " + (vol.get("profile") or "none")))
        for e in vol["effects"]:
            rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect=e["effect"], active=e["active"], parameter="",
                             value="", note="enabled=%s" % e["enabled"]))
            for k, v in e["overrides"].items():
                rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect=e["effect"], active=e["active"], parameter=k,
                                 value=json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v, note="override"))
    for l in pp.get("layers", []):
        rows.append(dict(component=l["component"], game_object=l["game_object"], effect="PostProcessLayer", active="",
                         parameter="settings", value=json.dumps({k: v for k, v in l.items() if k not in ("component", "game_object")}, sort_keys=True), note=""))
    for c in pp.get("camera_effects", []):
        rows.append(dict(component=c["component"], game_object=c["game_object"], effect=c["component"], active="",
                         parameter="settings", value=json.dumps(c["fields"], sort_keys=True), note="camera effect"))
    for n in pp.get("notes", []):
        rows.append(dict(component="", game_object="", effect="", active="", parameter="", value="", note=n))
    return rows


PP_COLUMNS = ("component", "game_object", "effect", "active", "parameter", "value", "note")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inventory"); a.add_argument("data")
    e = sub.add_parser("export"); e.add_argument("data"); e.add_argument("--out", required=True); e.add_argument("--scene", default="auto")
    e.add_argument("--tex-cap", type=int, default=0, help="force a texture edge cap (0 = original size; only the part limit makes the converter downscale)")
    e.add_argument("--part-limit-mb", type=float, default=95.0, help="max bytes of the main pack and of every extra pack (default 95, below VRChat's 100 MB cap)")
    e.add_argument("--audio-budget-mb", type=float, default=0.0, help="deprecated / ignored: every referenced clip is exported (no dropping)")
    e.add_argument("--include-inactive", action="store_true")
    e.add_argument("--lm-cap", type=int, default=1024, help="max lightmap edge (box downscale)"); e.add_argument("--lm-encoding", default="auto", choices=("auto", "rgbm", "dldr", "hdr8"))
    e.add_argument("--game", default="", help="per-game profile companion/unitygame_profiles/<game>.json"); e.add_argument("--no-text", action="store_true"); e.add_argument("--screen-ui-text", action="store_true", help="also export texts of screen-space canvases (HUD)")
    e.add_argument("--font-atlas-cap", type=int, default=0, help="force a TMP font atlas edge cap (0 = original size / follow --tex-cap, negative = no font atlases)")
    e.add_argument("--no-data", action="store_true", help="skip the optional DATA section (serialized ScriptableObject / MonoBehaviour fields)")
    d = sub.add_parser("dataobjects"); d.add_argument("data"); d.add_argument("--out-dir", required=True); d.add_argument("--scene", default="auto")
    d.add_argument("--game", default="", help="name in the JSON metadata / profile id"); d.add_argument("--all-classes", action="store_true",
                                                                                                    help="also export engine / package MonoBehaviours (huge editor tables; default: game assemblies only)")
    i = sub.add_parser("inspect"); i.add_argument("pack")
    au = sub.add_parser("audit"); au.add_argument("data"); au.add_argument("--scene", default="auto"); au.add_argument("--game", default="")
    au.add_argument("--out", default="texaudit.tsv", help="texture audit TSV (one row per MeshRenderer / material / texture property)")
    au.add_argument("--pp-out", default="", help="optional post-processing TSV")
    au.add_argument("--pack", default="", help="optional exported .gup: writes/verifies the in_pack column (does the pack carry that texture?)")
    au.add_argument("--objects", default="", help="optional data-object export (.json): names the runtime screen script in data_gap")
    au.add_argument("--include-inactive", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "inventory":
        print(json.dumps(inventory(a.data), indent=1, sort_keys=True))
    elif a.cmd == "dataobjects":
        merged = collect_data_objects(a.data, a.scene, include_assemblies=() if a.all_classes else GAME_ASSEMBLIES)
        meta = dict(game=a.game, scene=merged["scene"], scene_name="", unity="")
        try:
            inv = inventory(a.data)
            meta["unity"] = inv.get("unity", "")
            sc = [s for s in inv["scenes"] if s["file"] == merged["scene"]]
            meta["scene_name"] = sc[0]["name"] if sc else ""
        except Exception:                                      # noqa: BLE001 - metadata only
            pass
        os.makedirs(a.out_dir, exist_ok=True)
        jb = data_json(merged, meta)
        jp = os.path.join(a.out_dir, "dataobjects.json")
        with open(jp, "wb") as fh:
            fh.write(jb)
        pb = PackBuilder()
        pb.data = merged
        pack = pb.build(dict(game=a.game, scene=merged["scene"], scene_name=meta["scene_name"], unity=meta["unity"]))
        validate_pack(pack)
        gp = os.path.join(a.out_dir, "dataobjects.gup")
        with open(gp, "wb") as fh:
            fh.write(pack)
        print(json.dumps(dict(json=jp, json_bytes=len(jb), pack=gp, pack_bytes=len(pack), counts=merged["counts"], report=merged["report"]), indent=1, sort_keys=True))
    elif a.cmd == "audit":
        prof = load_profile(a.game) if a.game else None
        rows, summ = audit_scene(a.data, a.scene, profile=prof, include_inactive=a.include_inactive, pack=a.pack or None,
                                 objects=a.objects or None)
        if a.out:
            write_tsv(a.out, AUDIT_COLUMNS, rows)
        pp = audit_postprocess(a.data, a.scene)
        if a.pp_out:
            write_tsv(a.pp_out, PP_COLUMNS, pp_rows(pp))
        print(json.dumps(dict(audit=summ, postprocess=pp), indent=1, sort_keys=True, default=str))
    elif a.cmd == "export":
        data, parts, rep = export_bundle(a.data, a.scene, tex_cap=a.tex_cap, include_inactive=a.include_inactive,
                                         lm_cap=a.lm_cap, lm_encoding=a.lm_encoding, text=not a.no_text, screen_ui_text=a.screen_ui_text,
                                         font_atlas_cap=a.font_atlas_cap, part_limit_mb=a.part_limit_mb,
                                         profile=load_profile(a.game) if a.game else None, data=not a.no_data)
        validate_pack(data)
        with open(a.out, "wb") as fh:
            fh.write(data)
        for p in parts:
            pth = part_path(a.out, os.path.splitext(os.path.basename(a.out))[0], p["name"])
            with open(pth, "wb") as fh:
                fh.write(p["bytes"])
        rep["part_files"] = [part_path(a.out, os.path.splitext(os.path.basename(a.out))[0], p["name"]) for p in parts]
        print(json.dumps(rep, indent=1, sort_keys=True))
    else:
        with open(a.pack, "rb") as fh:
            s = validate_pack(fh.read())
        print(json.dumps({t: [len(d), c] for t, (d, c) in s.items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
