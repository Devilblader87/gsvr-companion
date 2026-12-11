"""Generic "Unity game -> GSVR pack" converter (BYOG): reads a player's OWN Unity *_Data folder (read-only), exports one scene as a GUP1 pack that
the world's GsvrUnityPack (UdonSharp) turns back into meshes / materials / colliders / lights / audio. Nothing of the game is ever shipped.

Needs UnityPy (+ Pillow, texture2ddecoder, fmod_toolkit for audio) - imported lazily, so the pure helpers (pack writer / reader, math, shader mapping)
and the tests with a synthetic fixture run with the stdlib only.

CLI:
  python unitygame.py detect <Game_Data>                          scripting backend (Mono / IL2CPP), Unity version, supported + localized notice (JSON)
  python unitygame.py inventory <Game_Data>                       scenes (levelN + build-settings name), object / renderer counts, assets
                                                                  (an IL2CPP install returns the early facts + the notice, no scene read)
  python unitygame.py list-scenes <Game_Data>                     auto scene ranking (loose levelN + Addressables bundle scenes, active
                                                                  renderers, build index, name hints, dependency counts) with reasons
  python unitygame.py graph <Game_Data>                           read-only asset graph: sources (scene / prefab / bundle / resources /
                                                                  streaming), scenes, entry prefabs, Addressables catalogs (JSON)
  python unitygame.py export <Game_Data> --out <file.gup> [--scene level2|<bundle>|auto] [--tex-cap 0] [--part-limit-mb 95]
                                                                  [--include-inactive] [--list-scenes] [--no-bundles]
                                                                  [--dungeon-doors] DunGen tile / doorway section (DUNG)
                                                                  IL2CPP is refused unless --allow-il2cpp / profile "il2cpp"; --dummy-assemblies <dir> feeds Cpp2IL dll_empty output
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
 MESH n x 8 i32: firstVertex, vertexCount, firstIndex, indexCount, firstSub, subCount, flags (bit0 has normals, bit1 has uv, bit2 has colours, bit5 common pack), 0
 SUBM n x 2 i32: indexStart (relative to the mesh's firstIndex), indexCount        (one per submesh, triangle lists)
 VPOS f32 x3   VNRM f32 x3 (all vertices, 0 when the mesh has none)   VUV0 f32 x2   VCOL u8 x4 (only when any mesh has colours; else absent)
 IDX  i32 per index, RELATIVE to the mesh's firstVertex (the loader block-copies a mesh's slice)
 MATS n x 24 words: [0] colour texture index (-1), [1] emission texture index (-1), [2] class (CLASS_*), [3] flags (F_*: 1 additive, 2 double sided, 4 point, 8 vertex colour, 16 gamma-space lighting, 32 HDRP alpha clip, 64 HDRP transparent, 128 HDRP unlit, 256 HDRP decal), [4..7] f32 colour rgba,
       [8..10] f32 emission rgb, [11] f32 alpha cutoff, [12..15] f32 tiling x y, offset x y, [16] shader-name string index, [17] material-name string
       index, [18] render queue, [19..23] HDRP Lit family extras: normal texture index, mask texture index, f32 normal scale / metallic / smoothness (0 for every other class)
 TEXI n x 8 i32: width, height, mips, byteOffset (into TEXD; signed i32, so an inline TEXD stays <= 2 GiB and a larger pixel set uses the
       TSLC + TEXD texture parts below), format (0 = RGBA32), flags (bit0 has alpha, bit1 clamp, bit2 point filter,
       bit3 decoded lightmap, bit4 linear (not sRGB), bit5 trilinear filter, bit6 mirror wrap, bit8 common pack), name index, 0
 TEXD RGBA32 mip chains, rows bottom-up (row 0 = v 0, what Texture2D.LoadRawTextureData wants)
 NODE n x 20 words: [0] mesh index, [1] first slot in NMAT, [2] material count, [3] flags (bit0 mesh collider wanted, bit1 static), [4] name index,
       [5] 0, [6..8] f32 world position, [9..12] f32 world rotation quaternion xyzw, [13..15] f32 world scale (negative = mirrored), [16..19] 0
 NMAT i32 material indices of the node slots
 BOXC n x 16 f32: pos xyz, rot xyzw, scale xyz (world), centre xyz, size xyz (collider local); enabled non-trigger boxes only
 CAPS (OPTIONAL) n x 16 f32: pos xyz, rot xyzw, scale xyz (world), centre xyz, radius, height, direction | 4 = trigger
 SPHR (OPTIONAL) n x 16 f32: pos xyz, rot xyzw, scale xyz (world), centre xyz, radius, trigger (0/1), 0, 0
 RBOD (OPTIONAL, data only) n x 24 words: [0] name STR, [1] flags (bit0 useGravity, bit1 isKinematic, bit2 detectCollisions),
      [2] constraints (RigidbodyConstraints), [3] collision detection mode, [4] interpolation, [5..7] f32 mass / drag / angularDrag,
      [8..10] f32 world position, [11..14] f32 world rotation xyzw, [15..17] f32 world scale, [18..20] f32 maxAngularVelocity /
      maxDepenetrationVelocity / sleepThreshold, [21..23] 0. A Rigidbody has no transform of its own: the world transform is its GameObject's.
 JOIN (OPTIONAL, data only) n x 40 words: [0] name STR, [1] hierarchy path STR, [2] type (0 fixed, 1 hinge, 2 spring, 3 character,
      4 configurable), [3] flags (bit0 enablePreprocessing, bit1 enableCollision, bit2 autoConfigureConnectedAnchor), [4] connected body
      path STR (-1 none), [5..7] f32 world position, [8..11] world rotation, [12..14] world scale, [15..17] anchor, [18..20] connected
      anchor, [21..23] axis, [24..26] secondary axis (character / configurable swing axis), [27..30] f32 breakForce / breakTorque /
      massScale / connectedMassScale, [31..39] f32 type specific (hinge limits / spring / target; spring min / max / tolerance; character
      twist / swing limits; unused slots are 0). Joint references are by hierarchy path, never a pack index.
 LGHT n x 16 f32: type (0 spot 1 directional 2 point), colour rgb, intensity, range, spot angle, pos xyz, rot xyzw, shadows, 0
 AUDI n x 8 i32: sampleRate, channels (always 1), frames, byteOffset (into AUDD), name index, flags (bit0 external, bit1 common), 0, 0
 AUDD float32 mono samples (-1..1; the loader block-copies them into AudioClip.SetData, no per-sample Udon loop)
 MANI (OPTIONAL, rev 3): the extra packs a split export needs (see "Splitting" below). Header 4 i32: version (1), count, 0, 0; then per part 8 i32:
      name STR, kind STR ("audio" / "textures" / "meshes"), size low i32, size high i32 (i64 file bytes), sha1 STR (40 hex chars), record count, 0, 0.
      Entries are in request order; the loader requests packs 1..n from partUrls after the main pack.
 Extra packs use kind 21 (PART_KIND), the same GUP1 header / directory, a PINF section (4 i32: version 1, kind code 1 audio / 2 textures / 3 meshes, slice count, 0)
 and either ASLC + APCM (audio slices: n x 3 i32 global clip index / byte offset / byte count; PCM blob), TSLC + TEXD (texture slices:
      n x 3 i32 global texture index / byte offset / byte count; RGBA mip data) or MSLC + MVPS + MVNM + MVUV + MVCL + MVU1 + MIDX (mesh slices:
      n x 8 i32 global mesh index / byte offsets into MVPS / MVNM / MVUV / MVCL / MVU1 / MIDX / 0; each blob holds that mesh's own vertex /
      index stream, an absent stream has offset -1). Main TEXI bit7 / AUDI bit0 / MESH flag bit4 mark records whose data lives in a part;
      the main pack still carries every record (names / sizes / material indices stay stable), only TEXD / AUDD / VPOS / VNRM / VUV0 / VCOL /
      VUV1 / IDX bytes are split. A mesh marked external has MESH words [0] and [2] = -1 and word [7] = its mesh part ordinal + 1.
 CREF (OPTIONAL, common mode only): assets used by 2+ scenes of one game live once in <game>_common.gup. Header 4 i32: version 1, count, 0, 0;
       one 4-i32 record per shared asset: type (1 texture, 2 mesh, 3 audio), local TEXI / MESH / AUDI index, content-hash STR, 0. The record keeps
       its metadata and gets TEXI bit8 / MESH bit5 / AUDI bit1; its payload is absent from TEXD / vertex arrays / AUDD (and from any extra part).
       <game>_common.gup is GUP1 kind 22: the normal MESH / TEXI / AUDI tables with one copy per shared asset, plus CMNI (one 4-i32 record per
       asset: type, table index, content-hash STR, 0). A pack without CREF is unchanged; older readers skip the unknown section.
 Splitting policy (deterministic): a pack <= --part-limit-mb stays a single main pack. Above that all clips move to AUDIO pack(s), then the
 lowest-priority mesh geometry (highest mesh indices first) moves to MESH pack(s), then the highest texture indices move to extra texture
 pack(s), until the main pack fits; every file is <= the limit (95 MB default, below VRChat's 100 MB string download cap). Every clip a data
 object references is exported, regardless of length / count. A pack without MANI never uses the split layout, so older loaders keep reading it.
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
  ANIM  (OPTIONAL): animation as data the world can play later. Clips = transform curves (position / quaternion rotation / euler / scale) decoded from
       Mecanim muscle clips (streamed + dense + constant keys) or read from legacy AnimationClip curves; controllers = layers, states (default state, motion
       clip index), transitions (from / to / duration / exit time) and conditions / parameters. Exported curves are keyframe-reduced (keys reconstructable
       by linear / hermite interpolation within pos 0.5 mm / rot 0.1 deg / scale 0.1 % are dropped) and rotation tracks are made sign-continuous; the
       optional half flag stores key values as IEEE half (compact 3-word records). See anim_section() for the exact records.
  PART  (OPTIONAL): ParticleSystem data the world can play later: main (lifetime / speed / size / rotation / gravity / start colour), emission
       (rate over time / distance, burst count), shape, colour over lifetime gradient keys, size over lifetime curve keys, renderer mode + material index and
       the texture-sheet (UV module) tiles. Unsupported modules are counted in the export report, never silently dropped.
  SKIN  (OPTIONAL, ignored by older loaders): SkinnedMeshRenderer skin data. Header 12 i32: version 1, flags, skin / bone / weight-vertex /
       bind-pose counts, then the four byte offsets (skins, bones, bind poses, weights) relative to the section start, 0, 0. Skin records
       12 i32: mesh index, renderer node-path STR, first bone, bone count, root bone (-1 none), first weight, weight count, first bind pose,
       bind-pose count, flags (0), 0, 0. Bone records 12 words: name STR, parent bone index (-1 root; any other bone of the same skin,
       NOT necessarily a lower index: Unity does not guarantee parent-first m_Bones order, the validator checks acyclicity), local position
       xyz / quaternion xyzw / scale xyz f32. Bind poses 16 f32 (row-major 4x4, one per bone). Weight records 8 words: 4 i32 bone indices
       (relative to the skin's bone list) + 4 f32 weights, normalised (an unweighted vertex is all 0 / 0); unused influences are index 0 /
       weight 0. Classic fixed 4-influence skin data and the variable-bone-weights blob both go through normalize_skin_weights (4 strongest,
       renormalised). A skin whose source bone TRS / bind pose is non-finite is dropped and counted (skins_skipped_bad_transform) instead of
       aborting the pack. Little endian, 4-byte aligned like every section. Meshes are still baked exactly as before; SKIN only adds the
       original skin data next to them (see skin_section).
   TERR  (OPTIONAL, ignored by older loaders): Unity Terrain data + a ready-made heightmap mesh per Terrain. Header 16 i32: version 1,
       flags (bit0 heights, bit1 holes, bit2 splat maps, bit3 mesh nodes, bit4 downsampled), terrain / tree-instance / detail-instance /
       layer / splat counts, byte offsets (from the section start) for TREC / THMP / TSPL / TLAY / THOL / TTRS / TGRS, u16 height count, 0.
       TREC 32 i32: NODE index (-1), name STR, world position / rotation / scale, size xyz, source and packed heightmap resolution, source
       sample stride, first height (u16 index into THMP), splat resolution, first layer / layer count, flags, MATS index, basemap distance,
       first tree / count, first detail / count, splat control TEXI, hole byte offset into THOL, hole resolution.
       THMP = uint16 height samples (row-major, x fastest; normalized 0..65535), optionally resampled to a per-game cap. THOL = packed hole
       bitmap (bit 1 = hole). TSPL 8 i32: terrain, control TEXI, resolution, layer count, first layer, flags, 0, 0. TLAY 12 words:
       diffuse / normal / mask TEXI, flags, tile x/y, tile offset x/y, metallic, smoothness, normal scale, 0. Detail / tree instances are
       counted only (TTRS / TGRS offsets are 0). Every Terrain also gets an ordinary MESH + NODE record (grid triangulation, LOD by
       `--terrain-tris`, holes cut, MeshCollider flag) using the first layer's diffuse texture, so the existing mesh path renders and
       collides immediately. Terrain meshes are not duplicated by TERR.
  DATA  (OPTIONAL, rev 2): every game ScriptableObject / MonoBehaviour serialized field of the scene + asset files, flattened to class + field path
       (nested structs with dots, arrays with [i]); arrays also carry a length row. Header 12 i32: version (1), flags, classes, objects, fields, ints, floats,
       strings, refs, 0, 0, 0. Class records 16 i32: name STR, script STR, kind (0 MonoBehaviour, 1 ScriptableObject), first object / count, first field / count,
       first int / count, first float / count, first string / count, first ref / count, flags. Object records 8 i32: class, name STR, path STR, path id low /
       high, first field / count, flags. Field records 6 i32: class, object, field path STR, type (0 int, 1 float, 2 string, 3 reference, 4 bool, 5 null,
       6 array length, 7 bytes), value index, 0. Pools (little endian): i64 ints, f32 floats, i32 STRS indices, refs as i64 path id + i32 file id.
       References are Unity PPtrs, so a world script can resolve the original asset by path id without the game. The JSON twin (dataobjects.json) keeps the
       nested shape and uses {"$ref": <path id>, "$file": <file id>} / {"$bytes": <base64>} wrappers.
   PREF (OPTIONAL, rev 4): GameObject roots of the asset files (sharedassetsN / resources) that are NOT placed in the scene: one record per root,
        8 i32: root name STR, first PNOD index, node count, root path id low / high, source asset file STR, 0, 0.
   PNOD (OPTIONAL, rev 4): one prefab hierarchy node, 24 words: mesh index (-1 empty), first PNMT slot, slot count, flags (bit0 MeshCollider,
        bit1 inactive at start, bit2 BoxCollider), node name STR, parent PNOD index (-1 root), local pos xyz, local quat xyzw, local scale xyz,
        BoxCollider centre xyz + size xyz, 0, 0. Preorder (parent < child). PNMT (OPTIONAL) = flat material index slots.
        The loader instantiates one on demand: InstantiatePrefab(name, parent) / InstantiatePrefabAt(index, parent).
    DUNG (OPTIONAL, PACK_REV stays 3): DunGen-style tile doorway data from the asset files, for the fixed-layout interior bake. Header 10 i32:
         version (1), flags (0), tile / doorway / socket / tileset / tile-ref / flow / flow-ref counts, 0. Then:
         TILE n x 16 words: name STR, source file STR, path id low / high, bounds centre xyz, bounds extent xyz, first doorway / count,
              flags (bit0 serialized bounds override, bit1 allow rotation, bit2 entrance, bit3 exit, bit4 bounds computed from renderers),
              first tile-ref / count, 0.
         DOOR n x 16 words: tile index, name STR (path below the tile root), socket index (-1), flags (bit0 connector prefab weights,
              bit1 connector scene objects, bit2 blocker prefab weights, bit3 blocker scene objects, bit4 avoid rotating door prefab,
              bit5 avoid rotating blocker prefab, bit6 hide conditional objects, bit7 entrance, bit8 exit, bit9 obsolete socket group),
              local position xyz, local quaternion xyzw (relative to the tile root), connector count, blocker count, path id low / high, 0.
         SOCK n x 6 words: name STR, size x / y f32 (Unity's DoorwaySocket.size), flags, 0, 0.
         TSET n x 8 words: name STR, source file STR, path id low / high, first tile-ref / count, flags, 0.
         TREF n x 4 words (shared by TILE and TSET ranges): tileset index, tile index (-1 unresolved), main-path weight f32, branch-path weight f32.
         FLOW n x 8 words: name STR, source file STR, path id low / high, first flow-ref / count, flags, 0.
         FREF n x 2 words: tileset index, 0. Flow refs are the TileSets of the flow's nodes / line archetypes (duplicates removed).
         `dungeon_layout_chain()` matches socket-compatible doorways and returns world transforms for a tile chain; see `decode_dungeon_section()`.
Coordinates are Unity's own (left handed, y up): VRChat is Unity too, nothing is converted, only baked: every node carries its WORLD transform.
"""

import cacheguard
from cacheguard import open_cache as open
from buildcheckpoint import checkpoint
from unitycache import cached_scan, fingerprint, parsed_nodes, parsed_nodes_single_flight, flat_nodes, typedb_key, typedb_for, set_typedb_dir, flush_typedbs
import argparse, base64, builtins, gc, hashlib, json, math, os, re, struct, sys, threading, time, zlib
try:
    from . import unitytex
except ImportError:                                            # run as a script / flat import
    import unitytex
try:
    from .vendor import pack_sdk as _pack_sdk                  # gsvr-frameworks common/pack-sdk @ 69272cf5a395d55bd87d82385ec93aabf5c9937e, see companion/vendor/pack_sdk/PINNED.json
except ImportError:                                            # run as a script / flat import
    from vendor import pack_sdk as _pack_sdk

REV = "ugp1-19"
RENDERER_REV = "ugp1-20"
RENDERER_OPT_INS = ("lod0_only", "skip_shadows_only", "skip_force_rendering_off")


def profile_revision(profile=None):
    """Keep legacy games byte/cache compatible; visibility corrections are opt-in."""
    cfg = (profile or {}).get("renderers", {}) or {}
    return RENDERER_REV if any(cfg.get(k, False) for k in RENDERER_OPT_INS) else REV


TEX_CAP_DEFAULT = 2048                         # v2 default texture edge cap (DXT)
TEX_MEM_BUDGET_MB = 1500                       # texture bytes (as built in VRAM terms) above which the cap drops to 1024
PACK_REV = 4                                   # highest header version this converter / validator understands (the loader accepts <= its PackRev)
PACK_WRITE_REV = 3                             # header version written by default: stays 3 (old readers). New optional sections need no bump.
PACK_REV_DXT = 4                               # packs that contain DXT textures (TEXI fmt 1 / 2, pack format v2) are written as header version 4: an old
                                               # loader (PackRev 3) then refuses the pack cleanly instead of reading compressed bytes as RGBA32
_PACKVER = __import__("threading").local()     # per-thread header version override while a v2 export runs (see export_scene_once)
MIN_PACK_REV = 1
MAGIC = b"GUP1"
KIND = 20
PART_KIND = 21
HEADER = 32
DIR_ENTRY = 16
MAX_PACK = 100 * 1024 * 1024               # VRChat string download cap
MAX_PART = 95 * 1024 * 1024                # default per-file budget (main and every extra pack)
MAX_I32 = 0x7FFFFFFF                       # directory sizes / TEXI+TSLC byte offsets are signed i32: a section or TEXD blob must stay <= 2 GiB - 1
MESH_W, NODE_W, MAT_W, TEXI_W, AUDI_W, BOXC_W, LGHT_W = 8, 20, 24, 8, 8, 16, 16
CAPS_W, SPHR_W, RBOD_W, JOIN_W = 16, 16, 24, 40
LMAP_W, TEXT_W, FONT_W, ENV_W = 4, 24, 8, 32
PREF_W, PNOD_W = 8, 24
DUNG_HDR, DUNG_TILE_W, DUNG_DOOR_W, DUNG_SOCK_W = 10, 16, 16, 6
DUNG_TSET_W, DUNG_TREF_W, DUNG_FLOW_W, DUNG_FREF_W = 8, 4, 8, 2
DUNG_TILE_BOUNDS_OVERRIDE, DUNG_TILE_ALLOW_ROTATION, DUNG_TILE_ENTRANCE, DUNG_TILE_EXIT, DUNG_TILE_BOUNDS_COMPUTED = 1, 2, 4, 8, 16
DUNG_DOOR_CONNECTOR_WEIGHTS, DUNG_DOOR_CONNECTOR_SCENE, DUNG_DOOR_BLOCKER_WEIGHTS, DUNG_DOOR_BLOCKER_SCENE = 1, 2, 4, 8
DUNG_DOOR_AVOID_ROTATE_DOOR, DUNG_DOOR_AVOID_ROTATE_BLOCKER, DUNG_DOOR_HIDE_CONDITIONAL = 16, 32, 64
DUNG_DOOR_ENTRANCE, DUNG_DOOR_EXIT, DUNG_DOOR_OBSOLETE_SOCKET_GROUP = 128, 256, 512
DUNGEON_CLASS_TILE, DUNGEON_CLASS_DOORWAY, DUNGEON_CLASS_SOCKET = "Tile", "Doorway", "DoorwaySocket"
DUNGEON_CLASS_TILESET, DUNGEON_CLASS_FLOW = "TileSet", "DungeonFlow"
DUNGEON_CLASSES = (DUNGEON_CLASS_TILE, DUNGEON_CLASS_DOORWAY, DUNGEON_CLASS_SOCKET, DUNGEON_CLASS_TILESET, DUNGEON_CLASS_FLOW)
MANI_HDR, MANI_W, PINF_W, PART_SLICE_W = 4, 8, 4, 3
PREF_COLLIDER, PREF_INACTIVE, PREF_BOX = 1, 2, 4
# ANIM (optional): clips / tracks / keys + AnimatorController layers / states / transitions / conditions / parameters.
ANIM_HDR, ANIM_CLIP_W, ANIM_TRACK_W, ANIM_KEY_W = 20, 8, 8, 8
ANIM_CTRL_W, ANIM_STATE_W, ANIM_TRANS_W, ANIM_COND_W, ANIM_PARAM_W = 12, 8, 8, 4, 4
ANIM_CH_POS, ANIM_CH_ROT, ANIM_CH_EULER, ANIM_CH_SCALE = 0, 1, 2, 3
ANIM_F_LEGACY, ANIM_F_LOOP = 1, 2
# ANOW (optional, separate section so older readers - whose ANIM / PART validators demand an exact size - simply skip it): Animator / Animation owners
# + the scene nodes below each owner. PBRS (optional): particle bursts. Both revisions leave PACK_REV at 3.
ANOW_HDR, ANOW_OWNER_W, ANOW_LINK_W = 4, 20, 4
ANOW_KIND_ANIMATOR, ANOW_KIND_ANIMATION = 0, 1
ANOW_SRC_SCENE, ANOW_SRC_PREFAB = 0, 1
ANOW_F_ENABLED, ANOW_F_PLAY, ANOW_F_ACTIVE = 1, 2, 4
PBRS_HDR, PBRS_W = 4, 8
ANIM_T_ANYSTATE = -1                                    # transition.from: any-state transition
# ANIM header flags (word 1). Old readers ignore it; a default export sets only bit0 (reduced) and keeps the full-float key layout.
ANIM_HF_REDUCED, ANIM_HF_HALF = 1, 2                    # bit0 keys were reduced, bit1 key values are IEEE half (3-word key records)
ANIM_KEY_HALF_W = 3                                     # time f32 + 4 x f16 = 12 bytes (compact half layout)
# keyframe reduction tolerances (measured against linear / hermite reconstruction between the keys that stay)
ANIM_REDUCE_POS_TOL = 0.0005                            # 0.5 mm in Unity units (metres)
ANIM_REDUCE_ROT_TOL = 0.1                               # 0.1 degree
ANIM_REDUCE_SCALE_TOL = 0.001                           # 0.1 % of the scale value
# PART (optional): one ParticleSystem record + colour-over-lifetime gradient keys + size-over-lifetime curve keys.
PART_HDR, PART_W, PART_COLOR_W, PART_SIZE_W = 8, 80, 8, 4
PART_F_LOOP, PART_F_PREWARM, PART_F_PLAY, PART_F_EMISSION, PART_F_SHAPE, PART_F_COLOR, PART_F_SIZE, PART_F_UV = 1, 2, 4, 8, 16, 32, 64, 128
# PEFX (optional, additive): effect TEMPLATES. A PART record with PART_F_TEMPLATE is a definition only (loaders with PEFX support never build it in place; it is pooled and spawned by name
# at runtime: muzzle flashes, impacts, trails). Header 4 i32 (version 1, effect count, 0, 0), record 4 words: name STR, first PART record, emitter count, pool size (0 = loader default).
# Old loaders skip the unknown tag; they would build template records in place (hidden at the origin: a template has no PART_F_PLAY), so mixed old / new use is harmless.
PEFX_HDR, PEFX_W, PART_F_TEMPLATE = 4, 4, 256
# VATX / VBON (optional, additive): vertex-animation-texture assets (common/vat-animation). VATX header 4 i32 (version 1, asset count, clip count, 0); asset record 20 words:
# name STR, mesh, material (-1), tex0, tex1 (-1), format (0 packed, 1 half, 2 bone), width, height, rows per frame, total frames, first clip, clip count, first VBON vertex (-1),
# f32 bounds min xyz, f32 bounds size xyz, material count (consecutive MATS records from `material`, one per submesh). Clip record 5 words: name STR, start frame, frames, f32 fps, loop (0 / 1). VBON = 8 f32 per vertex (4 bone ids, 4 weights) for bone format meshes.
# VAT textures: TEXI fmt 0 RGBA32 or 3 RGBAHalf, flags clamp | point | linear | TEXI_VAT, 1 mip (never DXT / resized / mipped). The material keeps class 0 (old loaders show a static lit mesh).
VATX_HDR, VATX_ASSET_W, VATX_CLIP_W, VBON_W = 4, 20, 5, 8
TEXI_VAT, TEXI_FMT_HALF = 512, 3
VAT_PACKED, VAT_HALF, VAT_BONE = 0, 1, 2
# SKIN (optional): SkinnedMeshRenderer skin data: one record per renderer, per-bone hierarchy / bind-pose records and 4-influence weights per vertex.
SKIN_HDR, SKIN_W, SKIN_BONE_W, SKIN_BIND_W, SKIN_VERT_W = 12, 12, 12, 16, 8
# TERR (optional): Unity Terrain data + a ready-made heightmap mesh per terrain. The section is self contained (old readers skip the unknown
# tag). Heights are the original uint16 samples (optionally resampled to a per-game cap); splat / layer textures are references into TEXI.
TERR_HDR, TERR_REC_W, TERR_SPLAT_W, TERR_LAYER_W = 16, 32, 8, 12
TERR_F_HEIGHTS, TERR_F_HOLES, TERR_F_SPLAT, TERR_F_MESH, TERR_F_DOWNSAMPLED = 1, 2, 4, 8, 16
TERR_LAYER_F_DIFFUSE, TERR_LAYER_F_NORMAL, TERR_LAYER_F_MASK = 1, 2, 4
TERR_DEFAULT_TRIS, TERR_DEFAULT_HEIGHT_CAP = 65536, 0       # per terrain: render / collision mesh triangles, heightmap edge (0 = source)
PARTICLE_MODULES = ("InitialModule", "EmissionModule", "ShapeModule", "ColorModule", "SizeModule", "UVModule")
MSLC_W = 8
PART_AUDIO, PART_TEXTURES, PART_MESHES = 1, 2, 3
PART_KIND_NAMES = {PART_AUDIO: "audio", PART_TEXTURES: "textures", PART_MESHES: "meshes"}
# DATA (optional, rev 2): serialized ScriptableObject / MonoBehaviour fields of the scene + assets. Per class: object / field records plus parallel value pools;
# every leaf is addressed by class + field path (array indices are part of the path, e.g. "columnsRectTr[3].m_PathID" is a reference).
DATA_HDR, DATA_CLASS_W, DATA_OBJ_W, DATA_FIELD_W = 12, 16, 8, 6
DATA_INT, DATA_FLOAT, DATA_STRING, DATA_REF, DATA_BOOL, DATA_NULL, DATA_ARRAY, DATA_BYTES = 0, 1, 2, 3, 4, 5, 6, 7
DATA_MONO, DATA_SCRIPTABLE = 0, 1
# game code only: engine / package MonoBehaviours (Image, TMP_Text, Rewired maps, I2 Loc terms) are not game data and carry huge editor tables.
# The assembly list is discovered per install (ScriptingAssemblies.json + Managed/*.dll); only the .NET / Unity / Mono engine assemblies are
# excluded by prefix, never a fixed list of game assembly names (asmdef games put their scripts in ADVR.dll, Game.dll, ...).
FALLBACK_GAME_ASSEMBLIES = ("Assembly-CSharp", "Assembly-CSharp-firstpass")   # install without ScriptingAssemblies.json / Managed (tests, stripped builds)
ENGINE_ASSEMBLY_PREFIXES = ("unity", "system", "mono", "mscorlib", "netstandard")
ENGINE_ASSEMBLY_NAMES = ("accessibility", "i18n", "nunit", "boo", "novell", "excss")
ENGINE_ASSEMBLY_DOTTED = ("microsoft.", "windows.")
DATA_SKIP_NAMESPACES = ("Febucci.", "Crosstales.", "I2.", "Rewired", "Unity.")
TEXI_LIGHTMAP = 8                          # TEXI flags bit3: decoded lightmap (sRGB 8 bit, x RANGE)
TEXI_LINEAR = 16                           # TEXI flags bit4: texture is linear, not sRGB (the loader passes linear=true to the Texture2D ctor)
TEXI_TRILINEAR = 32                        # TEXI flags bit5: FilterMode.Trilinear (bit2 point wins)
TEXI_MIRROR = 64                           # TEXI flags bit6: TextureWrapMode.Mirror (bit1 clamp wins)
TEXI_EXTERNAL = 128                        # TEXI flags bit7: pixel data is in an extra texture pack (TSLC/TEXD)
MESH_EXTERNAL = 16                         # MESH flags bit4: vertex / index streams are in an extra mesh pack (MSLC + MV*/MIDX)
AUDI_EXTERNAL = 1                          # AUDI word [5] bit0: PCM is in an extra audio pack (ASLC/APCM)
# COMMON (optional, PACK_REV stays 3): one shared pack per game holds assets used by 2+ scenes; a scene record keeps its metadata
# but carries no payload and points at the shared copy by content hash (CREF). Same idea as TEXI_EXTERNAL / MESH_EXTERNAL, but the
# payload lives in <game>_common.gup instead of a per-scene part. Old readers skip the unknown CREF tag; a common-mode scene pack
# only draws those assets when the common pack is present.
TEXI_COMMON = 256                          # TEXI flags bit8: pixel data is in the game's common pack (CREF)
MESH_COMMON = 32                           # MESH flags bit5: vertex / index streams are in the common pack (CREF)
AUDI_COMMON = 2                            # AUDI word [5] bit1: PCM is in the common pack (CREF)
COMMON_KIND = 22                           # GUP1 kind of <game>_common.gup
COMMON_TEXTURE, COMMON_MESH, COMMON_AUDIO = 1, 2, 3
CREF_HDR, CREF_W = 4, 4                    # CREF: header (version, count, 0, 0) + record (type, local index, hash STR, 0)
CMNI_W = 4                                 # CMNI (common pack): record (type, common table index, hash STR, 0)
NEWLINE = "\u2028"                          # newline inside a TEXT string (STRS is split on \n)
JOINT_TYPES = ("FixedJoint", "HingeJoint", "SpringJoint", "CharacterJoint", "ConfigurableJoint")   # JOIN word [2]
SCENE_RENDERER_TYPES = ("MeshRenderer", "SkinnedMeshRenderer", "SpriteRenderer", "LineRenderer")   # raw scene renderers that become NODE records
SCENE_RENDERER_KEYS = dict(zip(SCENE_RENDERER_TYPES, ("mesh", "skinned", "sprites", "lines")))
# Scene names that usually belong to menus / boot / loading flows. They still convert when explicitly selected, but `auto` ranks them below
# every non-hinted scene (a big inactive menu library must not beat the playable scene). Lower case substrings.
SCENE_LOW_NAME_HINTS = ("menu", "init", "loading", "samplescene")
AMBIENT_SKYBOX, AMBIENT_TRILIGHT, AMBIENT_FLAT, AMBIENT_CUSTOM = 0, 1, 3, 4   # UnityEngine.Rendering.AmbientMode values
FOG_LINEAR, FOG_EXP, FOG_EXP2 = 1, 2, 3    # UnityEngine.FogMode values

CLASS_LIT, CLASS_UNLIT, CLASS_CUTOUT, CLASS_TRANSPARENT, CLASS_EMISSIVE, CLASS_SKIP = 0, 1, 2, 3, 4, 5
CLASS_HDRPLIT = 6
CLASS_NAMES = ("lit", "unlit", "cutout", "transparent", "emissive", "skip", "hdrplit")
F_ADDITIVE, F_DOUBLE, F_POINT, F_VCOL, F_GAMMA = 1, 2, 4, 8, 16
# HDRP Lit family flags (class CLASS_HDRPLIT). The class says "use GsvrUnityHdrpLit": these flags select the surface / shading
# variant that the world shader evaluates from float properties (Udon cannot enable shader keywords). F_DECAL marks an HDRP/Decal
# material that is exported for a later decal pass but not drawn as geometry: its class stays CLASS_SKIP.
F_CLIP, F_BLEND, F_UNLIT, F_DECAL = 32, 64, 128, 256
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
    # custom / Shader Graph names the rules above miss (lc-render-fix 2026-12-06): the class the property guess already chose for them, now explicit
    ("grass", CLASS_CUTOUT), ("foliage", CLASS_CUTOUT), ("water", CLASS_TRANSPARENT), ("additive", CLASS_TRANSPARENT),
)

# Unity built-in mesh path ids in "Library/unity default resources" (generated by us: no Unity data involved)
BUILTIN_MESH = {10202: "Cube", 10206: "Cylinder", 10207: "Sphere", 10208: "Capsule", 10209: "Plane", 10210: "Quad"}


class UnityGameError(ValueError):
    pass


class UnsupportedGameError(UnityGameError):
    """A Unity install was found but its scripting backend cannot be converted yet (IL2CPP today).

    Carries the cheap early-detection facts (backend / unity version / data dir) and a localized message. Raised by
    check_supported() before any scene, asset or cache work starts, so a conversion never fails halfway."""

    def __init__(self, data_dir="", info=None, lang=None):
        self.data_dir = data_dir
        self.info = info if isinstance(info, dict) else describe(data_dir)
        self.backend = self.info.get("backend", "unknown")
        self.unity = self.info.get("unity") or self.info.get("unity_version") or ""
        self.supported = bool(self.info.get("supported", self.backend != "il2cpp"))
        super().__init__(self.info.get("message") or unsupported_message(self.info, lang=lang))


# ───────────────────────── build progress (companion log + status.json "build") ─────────────────────────
# Stages of one Unity conversion, in order, with their rough share of the run time. The names in the first column are what the companion
# log shows; the tokens are what buildprog's @progress protocol (no spaces) gets, so status.json "build" carries stage + pct.
PROGRESS_STAGES = (("typetree load", "typetree", 2), ("prefabs", "prefabs", 10), ("objects", "objects", 38), ("meshes", "meshes", 15),
                   ("textures DXT", "textures", 15), ("audio", "audio", 15), ("write", "write", 5))
PROGRESS_EVERY_S = 30.0
PROGRESS_LINE = "unity build %s %s %d%% (%d s)"


class BuildProgress:
    """Progress of one Unity conversion: the converter log line `unity build <spec> <stage> <pct>% (<s> s)` at every stage change and at least
    every `every` seconds, the @plan / @progress lines buildprog.TRACKER publishes as status.json "build" (stage + pct for the Labs load room),
    and a final `ready ... (built in N s)` / `error ...` line. A scheduler checkpoint (buildsched.Scheduler.checkpoint) is called on every
    update, so an in-process build can be paused (resumable) when the world changes. Pure stdlib; a test passes log/clock/feed fakes."""

    def __init__(self, spec, log=print, feed=None, checkpoint=None, clock=time.monotonic, every=PROGRESS_EVERY_S, heartbeat=True):
        self.spec, self.log, self.feed, self.checkpoint = str(spec or "unity"), log, feed, checkpoint
        self.clock, self.every, self.heartbeat_on = clock, float(every), bool(heartbeat)
        self.t0 = clock()
        self.stage, self.pct = "", 0
        self.last_log = -1e9
        self.finished = False
        self._stop = __import__("threading").Event()
        self._thread = None

    def _weight(self, label):
        for i, (name, token, weight) in enumerate(PROGRESS_STAGES):
            checkpoint()
            if label == name:
                base = sum(w for _n, _t, w in PROGRESS_STAGES[:i])
                return base, weight, token
        return None, None, None

    def start(self):
        if self.feed is not None:
            try:
                self.feed("@plan " + " ".join("%s=%d" % (token, weight) for _n, token, weight in PROGRESS_STAGES))
            except Exception:                                  # noqa: BLE001 - progress never breaks a build
                pass
        if self.heartbeat_on:
            self._thread = __import__("threading").Thread(target=self._heartbeat, name="unity-progress", daemon=True)
            self._thread.start()
        return self

    def _heartbeat(self):
        while not self._stop.wait(5.0):
            checkpoint()
            self.poll()

    def poll(self):
        """emit the current line when `every` seconds passed (the heartbeat thread calls this for a long single stage)"""
        if not self.finished and self.stage and self.clock() - self.last_log >= self.every:
            self._emit(force=True)

    def set(self, stage, done=1, total=1):
        """stage started / progressed: done of total items. Updates the overall pct (stage weights, monotonic) and the status feed.
        Blocks in the scheduler checkpoint while the build is paused."""
        if self.finished or stage not in [s[0] for s in PROGRESS_STAGES]:
            return self.pct
        base, weight, token = self._weight(stage)
        frac = 0.0 if not total else max(0.0, min(float(done) / float(total), 1.0))
        pct = int(round(base + weight * frac))
        self.pct = max(self.pct, min(pct, 100))
        first = stage != self.stage
        self.stage = stage
        if self.feed is not None:
            try:
                self.feed("@progress %s %d %d" % (token, max(0, int(done)), max(1, int(total))))
            except Exception:                                  # noqa: BLE001
                pass
        if first or self.clock() - self.last_log >= self.every:
            self._emit(force=True)
        if self.checkpoint is not None:
            try:
                self.checkpoint()
            except Exception:                                  # noqa: BLE001 - a scheduler hiccup never breaks the conversion
                pass
        return self.pct

    def _emit(self, force=False):
        now = self.clock()
        if not force and now - self.last_log < self.every:
            return
        self.last_log = now
        try:
            self.log(PROGRESS_LINE % (self.spec, self.stage or "start", self.pct, int(max(0.0, now - self.t0))))
        except Exception:                                      # noqa: BLE001
            pass

    def finish(self, ok=True, detail="", error=None):
        """stop the heartbeat and log the final line: `ready ... (built in N s)` or `error after N s: ...`"""
        if self.finished:
            return
        self.finished = True
        self._stop.set()
        sec = int(round(max(0.0, self.clock() - self.t0)))
        try:
            if ok:
                self.log("unity build %s ready%s (built in %d s)" % (self.spec, (" " + str(detail)) if detail else "", sec))
            else:
                self.log(("unity build %s error after %d s: %s" % (self.spec, sec, str(error or "?")[:300]))[:500])
        except Exception:                                      # noqa: BLE001
            pass
        if self.feed is not None:
            try:
                self.feed("@progress write 1 1")
            except Exception:                                  # noqa: BLE001
                pass



# ───────────────────────── pure math (stdlib) ─────────────────────────
def mat_identity():
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def vec3_of(v, default=(0.0, 0.0, 0.0)):
    """Unity Vector3-like -> tuple of finite floats; a missing / invalid / non-finite value returns default."""
    try:
        out = (float(v.x), float(v.y), float(v.z))
    except Exception:                                          # noqa: BLE001
        return tuple(default)
    return out if all(math.isfinite(x) for x in out) else tuple(default)


def field_float(obj, path, default=0.0):
    """dotted UnityPy field accessor (e.g. "m_Limits.m_Min") -> float; any missing / non-numeric part returns default."""
    for p in path.split("."):
        checkpoint()
        obj = getattr(obj, p, None)
        if obj is None:
            return float(default)
    try:
        v = float(obj)
    except (TypeError, ValueError):
        return float(default)
    return v if math.isfinite(v) else float(default)


def field_int(obj, path, default=0):
    """dotted UnityPy field accessor -> int; any missing / non-numeric part returns default."""
    for p in path.split("."):
        checkpoint()
        obj = getattr(obj, p, None)
        if obj is None:
            return int(default)
    try:
        return int(obj)
    except (TypeError, ValueError):
        return int(default)


def field_bool(obj, path, default=False):
    """dotted UnityPy field accessor -> bool; None / missing returns default (Unity fields are often absent on newer versions)."""
    for p in path.split("."):
        checkpoint()
        obj = getattr(obj, p, None)
        if obj is None:
            return bool(default)
    return bool(obj)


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
        checkpoint()
        for j in range(3):
            checkpoint()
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
        checkpoint()
        d = sc[j] if sc[j] != 0 else 1.0
        for i in range(3):
            checkpoint()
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
        checkpoint()
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            return mat_identity()
        if p != c:
            a[c], a[p] = a[p], a[c]
        d = a[c][c]
        a[c] = [v / d for v in a[c]]
        for r in range(4):
            checkpoint()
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
EMISSION_NAMES = ("_EmissionMap", "_EmissiveMap", "_EmissiveColorMap", "_EmissionTexture", "_EmissiveTexture", "_GlowMap", "_EmissionTex")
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
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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
            checkpoint()
            if nm in have and usable(nm):
                return nm
    for nm in candidates:
        checkpoint()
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
            checkpoint()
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
        checkpoint()
        if nm in names:
            return nm
    for nm, desc in sp["colors"]:
        checkpoint()
        if any(k in _words(nm, desc) for k in ("color", "colour", "tint", "albedo", "diffuse")) and nm in names:
            return nm
    for nm, _desc in sp["colors"]:
        checkpoint()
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
        checkpoint()
        if any(w in k.lower().replace("_", "") for w in ("vcol", "usevertexcolor", "vertexcolors")):
            try:
                if float(v) > 0:
                    return True
            except (TypeError, ValueError):
                pass
    for nm, desc in shader_props(shader)["colors"]:
        checkpoint()
        if any(w in _words(nm, desc) for w in VCOL_WORDS):
            return True
    for nm, _env in material_props:
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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


# ───────────────────────── HDRP Lit family ─────────────────────────
# HDRP/Lit (and LayeredLit layer 0) plus HDRP/Unlit and HDRP/Decal. The converter maps their PBR inputs onto one world
# family (CLASS_HDRPLIT) instead of the generic lit/emissive guess: the shader reads _BaseColor/_BaseColorMap,
# _NormalMap/_NormalScale, _MaskMap (R metallic, G AO, B detail, A smoothness), _Metallic/_Smoothness fallbacks,
# _EmissiveColor/_EmissiveColorMap, _AlphaCutoff/surface type, double-sided and the base-map tiling/offset. Textures are
# exported unchanged (same TEXI/TEXD path, no channel repack). A decal is exported with F_DECAL and class CLASS_SKIP: it is
# counted, never drawn as geometry, so a later decal pass can consume it.
HDRP_LIT_SHADER = "hdrp/lit"
HDRP_LAYEREDLIT_SHADER = "hdrp/layeredlit"
HDRP_UNLIT_SHADER = "hdrp/unlit"
HDRP_DECAL_SHADER = "hdrp/decal"
HDRP_BASE_MAPS_LIT = ("_BaseColorMap", "_BaseMap", "_MainTex")
HDRP_BASE_MAPS_UNLIT = ("_UnlitColorMap", "_UnlitColorTexture", "_BaseColorMap", "_MainTex")
HDRP_NORMAL_MAPS = ("_NormalMap", "_NormalMapOS", "_BumpMap")
HDRP_MASK_MAPS = ("_MaskMap",)
HDRP_EMISSIVE_MAPS = ("_EmissiveColorMap", "_EmissiveMap", "_EmissionMap")
HDRP_BASE_COLORS_LIT = ("_BaseColor", "_Color")
HDRP_BASE_COLORS_UNLIT = ("_UnlitColor", "_Color")
HDRP_EMISSIVE_COLORS = ("_EmissiveColor", "_EmissionColor")


def is_hdrp_shader(shader_name):
    """true for the HDRP shaders the HDRP Lit family handles (Lit / LayeredLit / Unlit / Decal; exact names, case-insensitive)."""
    n = (shader_name or "").strip().lower()
    return n in (HDRP_LIT_SHADER, HDRP_LAYEREDLIT_SHADER, HDRP_UNLIT_SHADER, HDRP_DECAL_SHADER)


def hdrp_surface(floats=None, keywords=(), queue=-1):
    """HDRP surface type -> 'opaque' / 'cutout' / 'transparent' from _SurfaceType, _AlphaTestEnabled, keywords and queue."""
    floats = floats or {}
    kw = set(keywords or ())
    try:
        surface = int(floats.get("_SurfaceType", 0) or 0)
    except (TypeError, ValueError):
        surface = 0
    if surface == 1 or "_SURFACE_TYPE_TRANSPARENT" in kw or (queue is not None and int(queue) >= 3000):
        return "transparent"
    try:
        clip_on = (int(floats.get("_AlphaTestEnabled", 0) or 0) == 1 or int(floats.get("_AlphaCutoffEnable", 0) or 0) == 1
                   or int(floats.get("_AlphaClip", 0) or 0) == 1)
    except (TypeError, ValueError):
        clip_on = False
    if clip_on or "_ALPHATEST_ON" in kw:
        return "cutout"
    return "opaque"


def _hpick(candidates, names):
    """first candidate present on the material, else the first candidate (the caller may still look for a fallback slot)."""
    names = set(names or ())
    for nm in candidates:
        checkpoint()
        if nm in names:
            return nm
    return candidates[0] if candidates else ""


def hdrp_material_info(shader_name, floats=None, cols=None, texture_names=(), keywords=(), queue=-1):
    """Pure HDRP material mapping (no UnityPy): shader name + serialized properties -> the HDRP Lit family fields.

    Returns None for a non-HDRP shader. Otherwise a dict with family ('hdrp_lit' / 'hdrp_unlit' / 'hdrp_decal'), the exact
    property names to read, resolved scalar fallbacks and surface / double-sided flags. The converter reads those names from
    the material; a later decal pass can use the same record. Nothing is guessed from a game name.
    """
    n = (shader_name or "").strip().lower()
    if not is_hdrp_shader(n):
        return None
    floats = floats or {}
    cols = cols or {}
    names = list(texture_names or ())
    unlit = n == HDRP_UNLIT_SHADER
    decal = n == HDRP_DECAL_SHADER
    if decal:
        family = "hdrp_decal"
    elif unlit:
        family = "hdrp_unlit"
    else:
        family = "hdrp_lit"
    surface = hdrp_surface(floats, keywords, queue)
    try:
        cull = floats.get("_CullMode", 2)
        cull = 2 if cull is None else float(cull)
        double_sided = int(floats.get("_DoubleSidedEnable", 0) or 0) == 1 or cull == 0.0
    except (TypeError, ValueError):
        double_sided = False
    if "_DOUBLESIDED_ON" in set(keywords or ()):
        double_sided = True
    base_maps = HDRP_BASE_MAPS_UNLIT if unlit else HDRP_BASE_MAPS_LIT
    base_colors = HDRP_BASE_COLORS_UNLIT if unlit else HDRP_BASE_COLORS_LIT
    # a decal's base colour map is the projected albedo; keep the Lit names, not the Unlit ones
    if decal:
        base_maps, base_colors = HDRP_BASE_MAPS_LIT, HDRP_BASE_COLORS_LIT

    def fval(name, default):
        try:
            v = float(floats.get(name, default))
            return v if math.isfinite(v) else float(default)
        except (TypeError, ValueError):
            return float(default)

    return dict(
        family=family, unlit=unlit, decal=decal, surface=surface, double_sided=double_sided,
        base_map=_hpick(base_maps, names), base_maps=base_maps,
        base_color=_hpick(base_colors, cols), base_colors=base_colors,
        normal_map=_hpick(HDRP_NORMAL_MAPS, names), normal_scale=fval("_NormalScale", 1.0),
        mask_map=_hpick(HDRP_MASK_MAPS, names),
        metallic=fval("_Metallic", 0.0), smoothness=fval("_Smoothness", 0.5),
        emissive_map=_hpick(HDRP_EMISSIVE_MAPS, names), emissive_color=_hpick(HDRP_EMISSIVE_COLORS, cols),
        alpha_cutoff=fval("_AlphaCutoff", 0.5),
    )


HDR_EMISSION_CAP = 2.0                                      # HDRP emissive colours are physical (nits / exposure) and reach 25+; the world shader adds them unscaled


def tame_hdr_emission(rgb, cap=HDR_EMISSION_CAP):
    """HDRP _EmissiveColor is an HDR value (LC LEDs 13..25, windows 13). Added as-is it saturates every pixel it touches to a solid colour
    (the cyan floors of the LC Labs render). Scale the colour down so its largest channel is at most cap; the hue is kept. Pure."""
    m = max(float(rgb[0]), float(rgb[1]), float(rgb[2]))
    if m <= cap or not math.isfinite(m):
        return (float(rgb[0]), float(rgb[1]), float(rgb[2])) if math.isfinite(m) else (0.0, 0.0, 0.0)
    k = cap / m
    return (float(rgb[0]) * k, float(rgb[1]) * k, float(rgb[2]) * k)


MASK_AO_MIN_MEAN = 0.15                                      # HDRP _MaskMap G (ambient occlusion): a mean below this is a packing bug, not occlusion


def mask_map_degenerate(means):
    """means: (r, g, b, a) channel means 0..1 of a HDRP _MaskMap -> True when its G (AO) channel is ~0 (a smoothness-only / unpacked
    texture bound as mask): the world shader multiplies ambient by G and renders the mesh solid black (LC player suits)."""
    return means is not None and float(means[1]) < MASK_AO_MIN_MEAN


def hdrp_remap_scalars(floats):
    """(metallic, smoothness) fallbacks when the mask map is not used: HDRP lerps the mask by the remap ranges, a constant range
    (min == max) is the exact value, otherwise the range centre."""
    floats = floats or {}

    def f(n, d):
        try:
            v = float(floats.get(n, d))
            return v if math.isfinite(v) else d
        except (TypeError, ValueError):
            return d
    met = f("_Metallic", 0.0)
    smo = f("_Smoothness", 0.5)
    if "_SmoothnessRemapMin" in floats and "_SmoothnessRemapMax" in floats:
        smo = 0.5 * (f("_SmoothnessRemapMin", smo) + f("_SmoothnessRemapMax", smo))
    if "_MetallicRemapMax" in floats and "_MetallicRemapMin" in floats:
        met = 0.5 * (f("_MetallicRemapMin", 0.0) + f("_MetallicRemapMax", met))
    return min(1.0, max(0.0, met)), min(1.0, max(0.0, smo))


def classify(shader_name, floats=None, keywords=(), queue=-1, has_emission=False, color_space=-1):
    """-> (class, flags-bits) of a material. floats: {name: value}. color_space: the game's PlayerSettings colour space (0 gamma, 1 linear, -1 unknown).
    Pure + deterministic; the unit tests pin it."""
    n = (shader_name or "").lower()
    floats = floats or {}
    kw = set(keywords or ())
    hdrp = hdrp_material_info(shader_name, floats, None, (), keywords, queue)
    if hdrp is not None:
        # The HDRP Lit family owns its surface / shading selection: class says "GsvrUnityHdrpLit", the flags carry which variant.
        fl = (F_DOUBLE if hdrp["double_sided"] else 0) | (F_DECAL if hdrp["decal"] else 0)
        if hdrp["decal"]:
            return CLASS_SKIP, fl
        if hdrp["unlit"]:
            fl |= F_UNLIT
        if hdrp["surface"] == "cutout":
            fl |= F_CLIP
        elif hdrp["surface"] == "transparent":
            fl |= F_BLEND
        return CLASS_HDRPLIT, fl
    cls = None
    for sub, c in SHADER_RULES:
        checkpoint()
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
def _f32bits(v):
    """float -> IEEE-754 bits as a signed i32 word (MATS extras carry float uniforms in int words)."""
    return struct.unpack("<i", struct.pack("<f", float(v)))[0]


def _check_i32_offset(label, off, size=0):
    """signed i32 byte offsets / sizes (TEXI -> TEXD, TSLC slices, directory entries) must not wrap. -> clear exporter error."""
    if off < 0 or size < 0 or off > MAX_I32 - size:
        raise UnityGameError("%s byte offset %d (+%d bytes) exceeds signed int32 (%d, 2 GiB): split the pack (--part-limit-mb) or lower --tex-cap"
                             % (label, off, size, MAX_I32))


class _TexdWriter:
    """small append-only TEXD sink (tell / write); tests substitute a counting mock so a >2 GiB layout is exercised without 2 GiB of bytes."""
    def __init__(self):
        self.buf = bytearray()

    def tell(self):
        return len(self.buf)

    def write(self, data):
        self.buf += data


def _texture_sections(texs, tex_in_main=None, writer=None):
    """-> (TEXI bytes, TEXD writer). tex_in_main = None keeps every texture inline; a set puts the other records in the external
    TEXI bit7 form (offset 0, data in a TSLC/TEXD part). TEXI word 3 is a signed i32 offset: an inline TEXD over 2 GiB is refused
    here instead of wrapping to a negative / corrupt offset."""
    texi = bytearray()
    w = _TexdWriter() if writer is None else writer
    for i, t in enumerate(texs):
        checkpoint()
        if tex_in_main is not None and i not in tex_in_main:
            texi += struct.pack("<8i", t["w"], t["h"], t["mips"], 0, t.get("fmt", 0), t["flags"] | TEXI_EXTERNAL, t["name"], 0)
            continue
        data = t["data"]
        off = w.tell()
        _check_i32_offset("TEXD", off, len(data))
        texi += struct.pack("<8i", t["w"], t["h"], t["mips"], off, t.get("fmt", 0), t["flags"], t["name"], 0)
        w.write(data)
    return bytes(texi), w


def write_pack(sections, kind=KIND, limit=None):
    """sections: [(tag, bytes, count)] in order -> bytes. Deterministic (no timestamps). `kind` 20 = main, 21 = extra part;
    `limit` defaults to the VRChat string cap for a main pack and to MAX_PART for a part.
    The directory envelope itself is written by the vendored gsvr-frameworks pack-sdk writer (companion/vendor/pack_sdk,
    pinned in PINNED.json); explicit version / flags keep the historical header bytes of every old pack."""
    n = len(sections)
    lim = MAX_PACK if limit is None else int(limit)
    rows, off = [], HEADER + DIR_ENTRY * n
    for tag, data, count in sections:
        checkpoint()
        if len(tag) != 4:
            raise UnityGameError("bad tag " + tag)
        data = bytes(data)
        if len(data) > MAX_I32:
            raise UnityGameError("section %s is %d bytes > signed int32 (%d): split the pack (--part-limit-mb) or lower --tex-cap"
                                 % (tag, len(data), MAX_I32))
        _check_i32_offset("section " + tag, off, len(data))
        off += (len(data) + 3) & ~3
        rows.append(_pack_sdk.Section(tag, data, count))
    try:
        out = _pack_sdk.write(rows, magic=MAGIC, kind=int(kind), version=getattr(_PACKVER, "v", PACK_WRITE_REV),
                              flags=(0, 0, 0), limit=MAX_I32)
    except _pack_sdk.PackError as ex:
        raise UnityGameError(str(ex))
    if len(out) > lim:
        raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap / --part-limit-mb" % (len(out), lim))
    return out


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
        checkpoint()
        tag, off, size, count = struct.unpack_from("<4s3i", b, doff + i * DIR_ENTRY)
        if off < doff + DIR_ENTRY * n or off % 4 or size < 0 or off + size > len(b):
            raise UnityGameError("bad directory entry %d" % i)
        out[tag.decode("ascii")] = (b[off:off + size], count)
    return out


def read_part_pack(b):
    """a GUP1 extra pack (kind 21) -> section dict."""
    return read_pack(b, PART_KIND)


def read_common_pack(b):
    """a GUP1 common pack (kind 22) -> section dict."""
    return read_pack(b, COMMON_KIND)


def validate_common_pack(b):
    """common pack: the normal base-section checks plus CMNI (one content hash per texture / mesh / audio record)."""
    return validate_pack(b, COMMON_KIND)


def common_manifest(b):
    """common pack bytes -> [dict(type='texture'|'mesh'|'audio', index, hash)] (deterministic CMNI order)."""
    s = read_common_pack(b)
    names = s["STRS"][0].decode("utf-8").split("\n")
    out = []
    for i in range(s["CMNI"][1]):
        checkpoint()
        typ, ix, hs, _r = struct.unpack_from("<%di" % CMNI_W, s["CMNI"][0], i * CMNI_W * 4)
        out.append(dict(type={COMMON_TEXTURE: "texture", COMMON_MESH: "mesh", COMMON_AUDIO: "audio"}[typ], index=ix, hash=names[hs]))
    return out


def pack_counts(secs):
    return {t: c for t, (d, c) in secs.items()}


def validate_pack(b, expected_kind=KIND):
    """full consistency check (sizes = counts, indices in range, node / material / texture references). Returns the section dict.
    `expected_kind` 22 validates a common pack (same base sections + CMNI)."""
    s = read_pack(b, expected_kind)
    for t in ("INDX", "STRS", "MESH", "SUBM", "VPOS", "VNRM", "VUV0", "IDX ", "MATS", "TEXI", "TEXD", "NODE", "NMAT", "BOXC", "LGHT", "AUDI", "AUDD"):
        checkpoint()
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
        checkpoint()
        if len(s[tag][0]) != cnt * w * 4:
            raise UnityGameError(tag + " size")
    meshes = struct.unpack("<%di" % (nm * MESH_W), s["MESH"][0])
    subs = struct.unpack("<%di" % (ns * 2), s["SUBM"][0])
    idx = struct.unpack("<%di" % ix, s["IDX "][0])
    for i in range(nm):
        checkpoint()
        fv, vc, fi, ic, fs, sc, fl, part = meshes[i * MESH_W:(i + 1) * MESH_W]
        if vc < 0 or ic < 0 or fs < 0 or sc < 0 or fs + sc > ns:
            raise UnityGameError("mesh %d range" % i)
        if fl & MESH_COMMON:                                    # streams live in the game's common pack (CREF)
            if fv != -1 or fi != -1 or part != 0 or fl & MESH_EXTERNAL:
                raise UnityGameError("mesh %d common record" % i)
        elif fl & MESH_EXTERNAL:                                # streams live in a mesh part: no range in the main arrays
            if fv != -1 or fi != -1 or part < 1:
                raise UnityGameError("mesh %d external record" % i)
        else:
            if part != 0 or fv < 0 or fi < 0 or fv + vc > v or fi + ic > ix:
                raise UnityGameError("mesh %d range" % i)
        for k in range(fs, fs + sc):
            checkpoint()
            a, c = subs[k * 2:k * 2 + 2]
            if a < 0 or c < 0 or c % 3 or a + c > ic:
                raise UnityGameError("mesh %d submesh range" % i)
        for t in (idx[fi:fi + ic] if not (fl & (MESH_EXTERNAL | MESH_COMMON)) else ()):
            checkpoint()
            if not 0 <= t < vc:
                raise UnityGameError("mesh %d index out of range" % i)
    nmat, ntex, nstr = s["MATS"][1], s["TEXI"][1], s["STRS"][1]
    texd = len(s["TEXD"][0])
    ti = struct.unpack("<%di" % (ntex * TEXI_W), s["TEXI"][0])
    for i in range(ntex):
        checkpoint()
        w, h, mips, off, fmt, fl, nn, _ = ti[i * TEXI_W:(i + 1) * TEXI_W]
        ext = bool(fl & TEXI_EXTERNAL)
        common = bool(fl & TEXI_COMMON)
        if w < 1 or h < 1 or mips < 1 or fmt not in (0, 1, 2, TEXI_FMT_HALF) or off < 0 or not 0 <= nn < nstr:
            raise UnityGameError("texture %d" % i)
        if common and (ext or off != 0):
            raise UnityGameError("texture %d common record" % i)
        if not ext and not common and off + tex_bytes(w, h, mips, fmt) > texd:
            raise UnityGameError("texture %d" % i)
    mw = struct.unpack("<%di" % (nmat * MAT_W), s["MATS"][0])
    for i in range(nmat):
        checkpoint()
        m = mw[i * MAT_W:(i + 1) * MAT_W]
        if not (-1 <= m[0] < ntex and -1 <= m[1] < ntex and 0 <= m[2] <= CLASS_HDRPLIT):
            raise UnityGameError("material %d" % i)
        if m[2] == CLASS_HDRPLIT:                           # words 19..23 carry the HDRP Lit textures / scalars
            if not (-1 <= m[19] < ntex and -1 <= m[20] < ntex):
                raise UnityGameError("material %d hdrp texture" % i)
            for k in (21, 22, 23):
                checkpoint()
                if not math.isfinite(struct.unpack("<f", struct.pack("<i", m[k]))[0]):
                    raise UnityGameError("material %d hdrp scalar" % i)
    nn_, nmatslots = s["NODE"][1], s["NMAT"][1]
    nw = struct.unpack("<%di" % (nn_ * NODE_W), s["NODE"][0])
    nmats = struct.unpack("<%di" % nmatslots, s["NMAT"][0])
    for i in range(nn_):
        checkpoint()
        n = nw[i * NODE_W:(i + 1) * NODE_W]
        if not (0 <= n[0] < nm and 0 <= n[1] and n[2] >= 0 and n[1] + n[2] <= nmatslots):
            raise UnityGameError("node %d" % i)
        for m in nmats[n[1]:n[1] + n[2]]:
            checkpoint()
            if not 0 <= m < nmat:
                raise UnityGameError("node %d material" % i)
    _validate_prefabs(s, nm, nmat, nstr)
    _validate_optional(s, nm, v, nn_, nw, ntex, nstr, nmat)
    _validate_terrain(s, nm, nn_, ntex, nstr, nmat)
    _validate_skin(s, nm, meshes, nstr)
    _validate_dungeon(s, nstr)
    _validate_physics(s, nstr)
    aud = struct.unpack("<%di" % (s["AUDI"][1] * AUDI_W), s["AUDI"][0])
    for i in range(s["AUDI"][1]):
        checkpoint()
        sr, ch, fr, off, _nm, fl = aud[i * AUDI_W:i * AUDI_W + 6]
        ext = bool(fl & AUDI_EXTERNAL)
        common = bool(fl & AUDI_COMMON)
        if sr < 1 or ch != 1 or fr < 0 or off < 0:
            raise UnityGameError("audio %d" % i)
        if common and (ext or off != 0):
            raise UnityGameError("audio %d common record" % i)
        if not ext and not common and off + fr * 4 > len(s["AUDD"][0]):
            raise UnityGameError("audio %d" % i)
    _validate_common_refs(s, ntex, nm, s["AUDI"][1], nstr)
    _validate_manifest(s, nstr)
    if expected_kind == COMMON_KIND:
        _validate_common_manifest(s, ntex, nm, s["AUDI"][1], nstr)
    mesh_parts = sum(1 for e in _manifest_entries(s) if e["kind"] == "meshes")
    for i in range(nm):
        checkpoint()
        if meshes[i * MESH_W + 6] & MESH_EXTERNAL and not 0 < meshes[i * MESH_W + 7] <= mesh_parts:
            raise UnityGameError("mesh %d part ordinal" % i)
    return s


def _validate_common_refs(s, ntex, nmesh, naudio, nstr):
    """optional CREF: one (type, local record index, content hash) per asset whose payload lives in the game's common pack.
    Every record with TEXI_COMMON / MESH_COMMON / AUDI_COMMON flag must have exactly one CREF entry and vice versa."""
    common = {COMMON_TEXTURE: set(), COMMON_MESH: set(), COMMON_AUDIO: set()}
    ti = struct.unpack("<%di" % (ntex * TEXI_W), s["TEXI"][0])
    for i in range(ntex):
        checkpoint()
        if ti[i * TEXI_W + 5] & TEXI_COMMON:
            common[COMMON_TEXTURE].add(i)
    meshes = struct.unpack("<%di" % (nmesh * MESH_W), s["MESH"][0])
    for i in range(nmesh):
        checkpoint()
        if meshes[i * MESH_W + 6] & MESH_COMMON:
            common[COMMON_MESH].add(i)
    aud = struct.unpack("<%di" % (naudio * AUDI_W), s["AUDI"][0])
    for i in range(naudio):
        checkpoint()
        if aud[i * AUDI_W + 5] & AUDI_COMMON:
            common[COMMON_AUDIO].add(i)
    if "CREF" not in s:
        if any(common.values()):
            raise UnityGameError("common asset without CREF")
        return
    b, cnt = s["CREF"]
    if cnt < 0 or len(b) != CREF_HDR * 4 + cnt * CREF_W * 4:
        raise UnityGameError("CREF size")
    ver, n = struct.unpack_from("<2i", b, 0)
    if ver != 1 or n != cnt or struct.unpack_from("<2i", b, 8) != (0, 0):
        raise UnityGameError("CREF header")
    seen = set()
    bounds = {COMMON_TEXTURE: ntex, COMMON_MESH: nmesh, COMMON_AUDIO: naudio}
    for i in range(n):
        checkpoint()
        typ, ix, hs, _r = struct.unpack_from("<%di" % CREF_W, b, CREF_HDR * 4 + i * CREF_W * 4)
        if typ not in bounds or not 0 <= ix < bounds[typ] or not 0 <= hs < nstr:
            raise UnityGameError("CREF entry %d" % i)
        if (typ, ix) in seen or ix not in common[typ]:
            raise UnityGameError("CREF entry %d target" % i)
        seen.add((typ, ix))
        h = s["STRS"][0].decode("utf-8").split("\n")[hs]
        if len(h) != 40 or any(c not in "0123456789abcdef" for c in h):
            raise UnityGameError("CREF entry %d hash" % i)
    if seen != {(t, i) for t, ix in common.items() for i in ix}:
        raise UnityGameError("CREF missing entry")


def _validate_common_manifest(s, ntex, nmesh, naudio, nstr):
    """CMNI of a common pack: exactly one (type, table index, content hash) for every texture / mesh / audio record."""
    if "CMNI" not in s:
        raise UnityGameError("common pack without CMNI")
    b, cnt = s["CMNI"]
    if cnt < 0 or len(b) != cnt * CMNI_W * 4:
        raise UnityGameError("CMNI size")
    bounds = {COMMON_TEXTURE: ntex, COMMON_MESH: nmesh, COMMON_AUDIO: naudio}
    names = s["STRS"][0].decode("utf-8").split("\n")
    seen = set()
    for i in range(cnt):
        checkpoint()
        typ, ix, hs, _r = struct.unpack_from("<%di" % CMNI_W, b, i * CMNI_W * 4)
        if typ not in bounds or not 0 <= ix < bounds[typ] or not 0 <= hs < nstr:
            raise UnityGameError("CMNI entry %d" % i)
        if (typ, ix) in seen:
            raise UnityGameError("CMNI entry %d duplicate" % i)
        seen.add((typ, ix))
        h = names[hs]
        if len(h) != 40 or any(c not in "0123456789abcdef" for c in h):
            raise UnityGameError("CMNI entry %d hash" % i)
    if seen != {(t, i) for t, n in bounds.items() for i in range(n)}:
        raise UnityGameError("CMNI incomplete")


def _validate_prefabs(s, nm, nmat, nstr):
    """optional PREF / PNOD / PNMT: root name + path id + node range, prefab-local node records (parent index / mesh / slots / box) and the flat material slot list."""
    if "PREF" not in s:
        return
    for t in ("PNOD", "PNMT"):
        checkpoint()
        if t not in s:
            raise UnityGameError("PREF without " + t)
    npf, npn, nslot = s["PREF"][1], s["PNOD"][1], s["PNMT"][1]
    if len(s["PREF"][0]) != npf * PREF_W * 4 or len(s["PNOD"][0]) != npn * PNOD_W * 4 or len(s["PNMT"][0]) != nslot * 4:
        raise UnityGameError("PREF / PNOD / PNMT size")
    pf = struct.unpack("<%di" % (npf * PREF_W), s["PREF"][0])
    for i in range(npf):
        checkpoint()
        r = pf[i * PREF_W:(i + 1) * PREF_W]
        first, count = r[1], r[2]
        if not (0 <= r[0] < nstr and 0 <= r[5] < nstr and count > 0 and first >= 0 and first + count <= npn):
            raise UnityGameError("prefab %d" % i)
    pn = struct.unpack("<%di" % (npn * PNOD_W), s["PNOD"][0])
    fl = struct.unpack("<%df" % (npn * PNOD_W), s["PNOD"][0])
    for i in range(npn):
        checkpoint()
        r = pn[i * PNOD_W:(i + 1) * PNOD_W]
        mesh, ms, mc, flags, name, parent = r[:6]
        if not (-1 <= mesh < nm and 0 <= ms and mc >= 0 and ms + mc <= nslot and 0 <= name < nstr):
            raise UnityGameError("prefab node %d" % i)
        if parent != -1 and not 0 <= parent < i:
            raise UnityGameError("prefab node %d parent" % i)
        if flags & ~(PREF_COLLIDER | PREF_INACTIVE | PREF_BOX):
            raise UnityGameError("prefab node %d flags" % i)
        if not all(math.isfinite(x) for x in fl[i * PNOD_W + 6:i * PNOD_W + 22]):
            raise UnityGameError("prefab node %d values" % i)
    slots = struct.unpack("<%di" % nslot, s["PNMT"][0])
    for m in slots:
        checkpoint()
        if not 0 <= m < nmat:
            raise UnityGameError("prefab material slot")


def _validate_optional(s, nm, v, nn_, nw, ntex, nstr, nmat):
    """PACK_REV 2 sections (VUV1 / LMAP / TEXT / FONT / ENV, lightmap + text references of meshes and nodes, the scene RenderSettings). Mirror of GsvrUnityPack.LValidate rules 11 / 12 / 13."""
    meshes = struct.unpack("<%di" % (nm * MESH_W), s["MESH"][0])
    if "VUV1" in s and len(s["VUV1"][0]) != v * 8:
        raise UnityGameError("VUV1 size")
    if "VUV1" not in s and any(meshes[i * MESH_W + 6] & 8 and not meshes[i * MESH_W + 6] & (MESH_EXTERNAL | MESH_COMMON) for i in range(nm)):
        raise UnityGameError("mesh flag uv1 without VUV1")
    nlm = s["LMAP"][1] if "LMAP" in s else 0
    if nlm:
        if len(s["LMAP"][0]) != nlm * LMAP_W * 4:
            raise UnityGameError("LMAP size")
        w = struct.unpack("<%di" % (nlm * LMAP_W), s["LMAP"][0])
        f = struct.unpack("<%df" % (nlm * LMAP_W), s["LMAP"][0])
        for i in range(nlm):
            checkpoint()
            a, b, c = w[i * LMAP_W:i * LMAP_W + 3]
            if not (0 <= a < ntex and -1 <= b < ntex and -1 <= c < ntex) or not 0.0 < f[i * LMAP_W + 3] < 1e6:
                raise UnityGameError("lightmap %d" % i)
    for i in range(nn_):
        checkpoint()
        lm = nw[i * NODE_W + 5]
        if not 0 <= lm <= nlm:
            raise UnityGameError("node %d lightmap" % i)
    nfont = s["FONT"][1] if "FONT" in s else 0
    if nfont:
        if len(s["FONT"][0]) != nfont * FONT_W * 4:
            raise UnityGameError("FONT size")
        w = struct.unpack("<%di" % (nfont * FONT_W), s["FONT"][0])
        for i in range(nfont):
            checkpoint()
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
            checkpoint()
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
    _validate_anim(s, nstr)
    _validate_particles(s, nstr, nmat)
    _validate_anow(s, nstr, s["NODE"][1] if "NODE" in s else 0, struct.unpack_from("<i", s["ANIM"][0], 20)[0] if "ANIM" in s else 0,
                   struct.unpack_from("<i", s["ANIM"][0], 8)[0] if "ANIM" in s else 0, s["PREF"][1] if "PREF" in s else 0)
    _validate_pbrs(s, struct.unpack_from("<i", s["PART"][0], 4)[0] if "PART" in s else 0)
    _validate_pefx(s, nstr, struct.unpack_from("<i", s["PART"][0], 4)[0] if "PART" in s else 0)
    _validate_vatx(s, nstr, nmat, ntex)
    _validate_data(s, nstr)


def _anim_info(b, nstr):
    """ANIM header -> (counts, offsets, half_keys) or raises UnityGameError. 20 i32: version 1, flags, clip / track / key / controller / state /
    transition / condition / parameter counts, then the eight byte offsets, then 0, 0. Flag bit1 switches the key records from
    ANIM_KEY_W = 8 to the compact ANIM_KEY_HALF_W = 3 words."""
    if len(b) < ANIM_HDR * 4:
        raise UnityGameError("ANIM header")
    w = struct.unpack_from("<%di" % ANIM_HDR, b, 0)
    if w[0] != 1 or min(w[2:10]) < 0 or w[1] & ~(ANIM_HF_REDUCED | ANIM_HF_HALF):
        raise UnityGameError("ANIM header values")
    key_w = ANIM_KEY_HALF_W if w[1] & ANIM_HF_HALF else ANIM_KEY_W
    need = (ANIM_HDR * 4 + w[2] * ANIM_CLIP_W * 4 + w[3] * ANIM_TRACK_W * 4 + w[4] * key_w * 4 + w[5] * ANIM_CTRL_W * 4
            + w[6] * ANIM_STATE_W * 4 + w[7] * ANIM_TRANS_W * 4 + w[8] * ANIM_COND_W * 4 + w[9] * ANIM_PARAM_W * 4)
    if len(b) != need:
        raise UnityGameError("ANIM size")
    offs = [ANIM_HDR * 4, 0, 0, 0, 0, 0, 0, 0]
    o = ANIM_HDR * 4
    sizes = (ANIM_CLIP_W, ANIM_TRACK_W, key_w, ANIM_CTRL_W, ANIM_STATE_W, ANIM_TRANS_W, ANIM_COND_W, ANIM_PARAM_W)
    for i in range(8):
        checkpoint()
        offs[i] = o
        if w[10 + i] != o:
            raise UnityGameError("ANIM offset %d" % i)
        o += w[2 + i] * sizes[i] * 4
    return w[2:10], offs, bool(w[1] & ANIM_HF_HALF)


def _validate_anim(s, nstr):
    """optional ANIM: header, every clip / track / key / controller / state / transition / condition / parameter record and its STR /
    cross-record references (clip first track, controller state ranges, transition state / condition ranges)."""
    if "ANIM" not in s:
        return
    counts, offs, half_keys = _anim_info(s["ANIM"][0], nstr)
    nc, nt, nk, nctrl, nst, ntr, ncd, npm = counts
    b = s["ANIM"][0]
    cw = struct.unpack_from("<%di" % (nc * ANIM_CLIP_W), b, offs[0]) if nc else ()
    for i in range(nc):
        checkpoint()
        r = cw[i * ANIM_CLIP_W:(i + 1) * ANIM_CLIP_W]
        if not (0 <= r[0] < nstr and 0 <= r[5] <= nt and r[6] >= 0 and r[5] + r[6] <= nt):
            raise UnityGameError("ANIM clip %d" % i)
        f = struct.unpack_from("<3f", b, offs[0] + i * ANIM_CLIP_W * 4 + 4)
        if not all(math.isfinite(x) for x in f) or f[0] <= 0.0 or f[2] < f[1]:
            raise UnityGameError("ANIM clip %d values" % i)
    tw = struct.unpack_from("<%di" % (nt * ANIM_TRACK_W), b, offs[1]) if nt else ()
    for i in range(nt):
        checkpoint()
        r = tw[i * ANIM_TRACK_W:(i + 1) * ANIM_TRACK_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] <= ANIM_CH_SCALE and 0 <= r[2] <= nk and r[3] >= 0 and r[2] + r[3] <= nk):
            raise UnityGameError("ANIM track %d" % i)
    kw = struct.unpack_from("<%df" % (nk * ANIM_KEY_W), b, offs[2]) if nk and not half_keys else ()
    if half_keys:
        for i in range(nk):
            checkpoint()
            t, a, b2, c2, d2 = struct.unpack_from("<f4e", b, offs[2] + i * ANIM_KEY_HALF_W * 4)
            if not all(math.isfinite(x) for x in (t, a, b2, c2, d2)):
                raise UnityGameError("ANIM key %d" % i)
    else:
        for i in range(nk):
            checkpoint()
            if not all(math.isfinite(x) for x in kw[i * ANIM_KEY_W:i * ANIM_KEY_W + 5]):
                raise UnityGameError("ANIM key %d" % i)
    ctw = struct.unpack_from("<%di" % (nctrl * ANIM_CTRL_W), b, offs[3]) if nctrl else ()
    state_ranges = []
    for i in range(nctrl):
        checkpoint()
        r = ctw[i * ANIM_CTRL_W:(i + 1) * ANIM_CTRL_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] and -1 <= r[2] < nst and 0 <= r[3] <= nst and 0 <= r[4] and r[3] + r[4] <= nst
                and 0 <= r[5] <= ntr and 0 <= r[6] and r[5] + r[6] <= ntr and 0 <= r[7] <= npm and 0 <= r[8] and r[7] + r[8] <= npm):
            raise UnityGameError("ANIM controller %d" % i)
        if r[2] != -1 and not r[3] <= r[2] < r[3] + r[4]:
            raise UnityGameError("ANIM controller %d default" % i)
        state_ranges.append((r[1], r[3], r[3] + r[4]))
    stw = struct.unpack_from("<%di" % (nst * ANIM_STATE_W), b, offs[4]) if nst else ()
    for i in range(nst):
        checkpoint()
        r = stw[i * ANIM_STATE_W:(i + 1) * ANIM_STATE_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] < nctrl and -1 <= r[2] < nc):
            raise UnityGameError("ANIM state %d" % i)
        if not math.isfinite(struct.unpack_from("<f", b, offs[4] + i * ANIM_STATE_W * 4 + 16)[0]):
            raise UnityGameError("ANIM state %d speed" % i)
    trw = struct.unpack_from("<%di" % (ntr * ANIM_TRANS_W), b, offs[5]) if ntr else ()
    for i in range(ntr):
        checkpoint()
        r = trw[i * ANIM_TRANS_W:(i + 1) * ANIM_TRANS_W]
        if not (0 <= r[0] < nctrl and -1 <= r[1] and -1 <= r[2] and 0 <= r[6] <= ncd and r[7] >= 0 and r[6] + r[7] <= ncd):
            raise UnityGameError("ANIM transition %d" % i)
        layer, sfirst, slast = state_ranges[r[0]]
        if r[1] != -1 and not sfirst <= r[1] < slast:
            raise UnityGameError("ANIM transition %d from" % i)
        if r[2] != -1 and not sfirst <= r[2] < slast:
            raise UnityGameError("ANIM transition %d to" % i)
        f = struct.unpack_from("<2f", b, offs[5] + i * ANIM_TRANS_W * 4 + 16)
        if not all(math.isfinite(x) for x in f):
            raise UnityGameError("ANIM transition %d values" % i)
    cdw = struct.unpack_from("<%di" % (ncd * ANIM_COND_W), b, offs[6]) if ncd else ()
    for i in range(ncd):
        checkpoint()
        r = cdw[i * ANIM_COND_W:(i + 1) * ANIM_COND_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] <= 7) or not math.isfinite(struct.unpack_from("<f", b, offs[6] + i * ANIM_COND_W * 4 + 8)[0]):
            raise UnityGameError("ANIM condition %d" % i)
    pmw = struct.unpack_from("<%di" % (npm * ANIM_PARAM_W), b, offs[7]) if npm else ()
    for i in range(npm):
        checkpoint()
        r = pmw[i * ANIM_PARAM_W:(i + 1) * ANIM_PARAM_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] <= 9) or not math.isfinite(struct.unpack_from("<f", b, offs[7] + i * ANIM_PARAM_W * 4 + 8)[0]):
            raise UnityGameError("ANIM parameter %d" % i)


def _particle_info(b, nstr, nmat):
    """PART header -> (counts, offsets) or raises UnityGameError. 8 i32: version, particle count, colour / size key count, offsets, 0."""
    if len(b) < PART_HDR * 4:
        raise UnityGameError("PART header")
    w = struct.unpack_from("<%di" % PART_HDR, b, 0)
    if w[0] != 1 or w[1] < 0 or w[2] < 0 or w[3] < 0:
        raise UnityGameError("PART header values")
    need = PART_HDR * 4 + w[1] * PART_W * 4 + w[2] * PART_COLOR_W * 4 + w[3] * PART_SIZE_W * 4
    if len(b) != need:
        raise UnityGameError("PART size")
    o = PART_HDR * 4
    offs = [o, o + w[1] * PART_W * 4, o + w[1] * PART_W * 4 + w[2] * PART_COLOR_W * 4]
    if [w[4], w[5], w[6]] != offs:
        raise UnityGameError("PART offsets")
    return w[1:4], offs


def _validate_particles(s, nstr, nmat):
    """optional PART: header, particle records (material / colour and size key ranges, finite values), gradient and size key records."""
    if "PART" not in s:
        return
    counts, offs = _particle_info(s["PART"][0], nstr, nmat)
    np, ncol, nsz = counts
    b = s["PART"][0]
    for i in range(np):
        checkpoint()
        r = struct.unpack_from("<%di" % PART_W, b, offs[0] + i * PART_W * 4)
        if not (0 <= r[0] < nstr and -1 <= r[47] < nmat and 0 <= r[63] <= ncol and 0 <= r[64] and r[63] + r[64] <= ncol
                and 0 <= r[65] <= nsz and 0 <= r[66] and r[65] + r[66] <= nsz):
            raise UnityGameError("PART particle %d" % i)
        fl = struct.unpack_from("<%df" % PART_W, b, offs[0] + i * PART_W * 4)
        check = fl[2:19] + fl[20:28] + fl[29:35] + fl[38:45] + (fl[53], fl[54], fl[58], fl[59], fl[61], fl[62]) + fl[67:77]
        if not all(math.isfinite(x) for x in check):
            raise UnityGameError("PART particle %d values" % i)
    for i in range(ncol):
        checkpoint()
        f = struct.unpack_from("<5f", b, offs[1] + i * PART_COLOR_W * 4)
        if not all(math.isfinite(x) for x in f) or not 0.0 <= f[0] <= 1.0:
            raise UnityGameError("PART colour %d" % i)
    for i in range(nsz):
        checkpoint()
        f = struct.unpack_from("<2f", b, offs[2] + i * PART_SIZE_W * 4)
        if not all(math.isfinite(x) for x in f) or not 0.0 <= f[0] <= 1.0:
            raise UnityGameError("PART size %d" % i)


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
        checkpoint()
        r = cw[i * DATA_CLASS_W:(i + 1) * DATA_CLASS_W]
        if not (0 <= r[0] < nstr and 0 <= r[1] < nstr and r[2] in (DATA_MONO, DATA_SCRIPTABLE)):
            raise UnityGameError("DATA class %d" % i)
        if not (0 <= r[3] and 0 <= r[4] and r[3] + r[4] <= no and 0 <= r[5] and 0 <= r[6] and r[5] + r[6] <= nf):
            raise UnityGameError("DATA class %d ranges" % i)
        for k, n in ((7, ni), (8, nfl), (9, ns), (10, nr)):
            checkpoint()
            if not (0 <= r[k] and 0 <= r[k + 4] and r[k] + r[k + 4] <= n):
                raise UnityGameError("DATA class %d pool" % i)
    for i in range(no):
        checkpoint()
        r = ow[i * DATA_OBJ_W:(i + 1) * DATA_OBJ_W]
        if not (0 <= r[0] < nc and 0 <= r[1] < nstr and 0 <= r[2] < nstr and 0 <= r[5] and 0 <= r[6] and r[5] + r[6] <= nf):
            raise UnityGameError("DATA object %d" % i)
    for i in range(nf):
        checkpoint()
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
        checkpoint()
        if not 0 <= struct.unpack_from("<i", b, so + i * 4)[0] < nstr:
            raise UnityGameError("DATA string %d" % i)
    for i in range(nr):
        checkpoint()
        if struct.unpack_from("<i", b, ro + i * 12 + 8)[0] < 0:
            raise UnityGameError("DATA reference %d" % i)



def _validate_physics(s, nstr):
    """optional CAPS / SPHR / RBOD / JOIN (gap 7): finite records, in-range string references, plausible enum values."""
    for tag, w in (("CAPS", CAPS_W), ("SPHR", SPHR_W)):
        checkpoint()
        if tag not in s:
            continue
        b, cnt = s[tag]
        if len(b) != cnt * w * 4:
            raise UnityGameError(tag + " size")
        f = struct.unpack("<%df" % (cnt * w), b)
        for i in range(cnt):
            checkpoint()
            r = f[i * w:(i + 1) * w]
            if not all(math.isfinite(x) for x in r):
                raise UnityGameError("%s %d values" % (tag, i))
            if r[13] < 0.0 or (tag == "CAPS" and r[14] < 0.0):
                raise UnityGameError("%s %d radius / height" % (tag, i))
            meta = r[14] if tag == "SPHR" else r[15]
            if meta != int(meta) or meta not in ((0, 1) if tag == "SPHR" else (0, 1, 2, 4, 5, 6)):
                raise UnityGameError("%s %d trigger / direction" % (tag, i))
    if "RBOD" in s:
        b, cnt = s["RBOD"]
        if len(b) != cnt * RBOD_W * 4:
            raise UnityGameError("RBOD size")
        iw = struct.unpack("<%di" % (cnt * RBOD_W), b)
        fw = struct.unpack("<%df" % (cnt * RBOD_W), b)
        for i in range(cnt):
            checkpoint()
            r, f = iw[i * RBOD_W:(i + 1) * RBOD_W], fw[i * RBOD_W:(i + 1) * RBOD_W]
            if not (0 <= r[0] < nstr and 0 <= r[2] <= 255 and 0 <= r[3] <= 4 and 0 <= r[4] <= 2 and r[1] & ~7 == 0):
                raise UnityGameError("RBOD %d fields" % i)
            if f[5] < 0.0 or f[6] < 0.0 or f[7] < 0.0 or not all(math.isfinite(x) for x in f[5:]):
                raise UnityGameError("RBOD %d values" % i)
    if "JOIN" in s:
        b, cnt = s["JOIN"]
        if len(b) != cnt * JOIN_W * 4:
            raise UnityGameError("JOIN size")
        iw = struct.unpack("<%di" % (cnt * JOIN_W), b)
        fw = struct.unpack("<%df" % (cnt * JOIN_W), b)
        for i in range(cnt):
            checkpoint()
            r, f = iw[i * JOIN_W:(i + 1) * JOIN_W], fw[i * JOIN_W:(i + 1) * JOIN_W]
            if not (0 <= r[0] < nstr and 0 <= r[1] < nstr and 0 <= r[2] <= 4 and r[3] & ~7 == 0 and -1 <= r[4] < nstr):
                raise UnityGameError("JOIN %d fields" % i)
            if not all(math.isfinite(x) for x in f[5:]):
                raise UnityGameError("JOIN %d values" % i)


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
        checkpoint()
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
        checkpoint()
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
        checkpoint()
        g, off, ln = struct.unpack_from("<3i", b, i * PART_SLICE_W * 4)
        out.append((g, off, ln))
    return out


def _validate_mesh_part(s, cnt, main_sections):
    """MSLC + MVPS / MVNM / MVUV / MVCL / MVU1 / MIDX: one record per mesh slice; stream lengths follow the main MESH record."""
    tags = ("MVPS", "MVNM", "MVUV", "MVCL", "MVU1", "MIDX")
    if "MSLC" not in s or s["MSLC"][1] != cnt or len(s["MSLC"][0]) != cnt * MSLC_W * 4:
        raise UnityGameError("MSLC size")
    for t in tags:
        checkpoint()
        if t not in s:
            raise UnityGameError("missing " + t)
        if len(s[t][0]) != s[t][1]:
            raise UnityGameError(t + " size")
    recs = struct.unpack("<%di" % (cnt * MSLC_W), s["MSLC"][0])
    nm = main_sections["MESH"][1] if main_sections is not None else -1
    meshes = struct.unpack("<%di" % (nm * MESH_W), main_sections["MESH"][0]) if main_sections is not None else ()
    for i in range(cnt):
        checkpoint()
        r = recs[i * MSLC_W:(i + 1) * MSLC_W]
        g = r[0]
        if g < 0 or (nm >= 0 and g >= nm):
            raise UnityGameError("mesh slice %d index" % i)
        if r[7] != 0:
            raise UnityGameError("mesh slice %d reserved" % i)
        if nm < 0:
            for k, t in enumerate(tags):
                checkpoint()
                off = r[k + 1]
                if off != -1 and not 0 <= off <= len(s[t][0]):
                    raise UnityGameError("mesh slice %d %s offset" % (i, t))
            continue
        fv, vc, fi, ic, _fs, _sc, fl, _p = meshes[g * MESH_W:(g + 1) * MESH_W]
        if not (fl & MESH_EXTERNAL) or fv != -1 or fi != -1:
            raise UnityGameError("mesh slice %d not external" % i)
        want = (vc * 12, vc * 12 if fl & 1 else 0, vc * 8 if fl & 2 else 0, vc * 4 if fl & 4 else 0, vc * 8 if fl & 8 else 0, ic * 4)
        for k, (t, need) in enumerate(zip(tags, want)):
            checkpoint()
            off = r[k + 1]
            if need:
                if off < 0 or off + need > len(s[t][0]):
                    raise UnityGameError("mesh slice %d %s range" % (i, t))
            elif off != -1:
                raise UnityGameError("mesh slice %d %s unused" % (i, t))
        base = r[6]
        if base >= 0:
            idx = struct.unpack_from("<%di" % ic, s["MIDX"][0], base)
            for t in idx:
                checkpoint()
                if not 0 <= t < vc:
                    raise UnityGameError("mesh slice %d index value" % i)
    return s


def validate_part(b, main_sections=None):
    """full consistency check of an extra pack (kind 21); main_sections enables the global index / size checks. Returns the section dict."""
    s = read_part_pack(b)
    if "PINF" not in s or s["PINF"][1] != 1 or len(s["PINF"][0]) != PINF_W * 4:
        raise UnityGameError("PINF")
    ver, kind, cnt, _r = struct.unpack("<4i", s["PINF"][0])
    if ver != 1 or kind not in (PART_AUDIO, PART_TEXTURES, PART_MESHES) or cnt < 0:
        raise UnityGameError("PINF values")
    if kind == PART_AUDIO:
        tag, blob = "ASLC", "APCM"
    elif kind == PART_TEXTURES:
        tag, blob = "TSLC", "TEXD"
    else:
        return _validate_mesh_part(s, cnt, main_sections)
    slices = _part_slices(s, tag)
    if len(slices) != cnt or blob not in s:
        raise UnityGameError("part records")
    blob_len = len(s[blob][0])
    if main_sections is not None:
        if kind == PART_AUDIO:
            aud = struct.unpack("<%di" % (main_sections["AUDI"][1] * AUDI_W), main_sections["AUDI"][0])
            for g, off, ln in slices:
                checkpoint()
                if not 0 <= g < main_sections["AUDI"][1] or ln % 4 or off < 0 or off + ln > blob_len:
                    raise UnityGameError("audio slice")
                frames = aud[g * AUDI_W + 2]
                if ln != frames * 4:
                    raise UnityGameError("audio slice frames")
        elif kind == PART_TEXTURES:
            ti = struct.unpack("<%di" % (main_sections["TEXI"][1] * TEXI_W), main_sections["TEXI"][0])
            for g, off, ln in slices:
                checkpoint()
                if not 0 <= g < main_sections["TEXI"][1] or off < 0 or off + ln > blob_len:
                    raise UnityGameError("texture slice")
                w, h, mips = ti[g * TEXI_W:g * TEXI_W + 3]
                if ln != tex_bytes(w, h, mips, ti[g * TEXI_W + 4]):
                    raise UnityGameError("texture slice bytes")
    else:
        for _g, off, ln in slices:
            checkpoint()
            if off < 0 or ln < 0 or off + ln > blob_len:
                raise UnityGameError("part slice")
    return s


def tex_bytes(w, h, mips, fmt=0):
    """byte size of a texture's mip chain: fmt 0 RGBA32, 1 DXT1, 2 DXT5 (pack format v2, see unitytex.py)."""
    return unitytex.tex_bytes(w, h, mips, fmt)


# ───────────────────────── animation (ANIM) ─────────────────────────
def _optr(v):
    """UnityPy OffsetPtr -> its data (other objects, including StreamedClip with a `.data` uint list, pass through unchanged)."""
    return v.data if v is not None and type(v).__name__ == "OffsetPtr" else v


def anim_path_hash(path):
    """Unity's transform path hash (CRC32 of the UTF-8 hierarchy path, same as SevenZip.CRC / zlib.crc32)."""
    return zlib.crc32(str(path).encode("utf-8")) & 0xFFFFFFFF


def streamed_clip_frames(streamed):
    """Unity StreamedClip -> [(time, [(curve index, (coeff0..3))])], plus the interpolated inSlope of every key (AssetStudio's
    StreamedClip.ReadData). The streamed keys are sparse keys at real key times; coeff[3] is the value, coeff[2] the out slope."""
    data = bytearray()
    for x in (getattr(streamed, "data", None) or ()):
        checkpoint()
        data += struct.pack("<I", int(x) & 0xFFFFFFFF)
    out, pos = [], 0
    while pos + 8 <= len(data):
        checkpoint()
        t, n = struct.unpack_from("<fi", data, pos)
        pos += 8
        if n < 0 or pos + n * 20 > len(data):
            raise UnityGameError("streamed animation clip: bad key count %d" % n)
        keys = []
        for _ in range(n):
            checkpoint()
            idx = struct.unpack_from("<i", data, pos)[0]
            coeff = struct.unpack_from("<4f", data, pos + 4)
            pos += 20
            keys.append((idx, coeff))
        out.append((t, keys))
    for fi in range(2, len(out) - 1):
        checkpoint()
        t, keys = out[fi]
        for k, (idx, coeff) in enumerate(keys):
            checkpoint()
            for pi in range(fi - 1, -1, -1):
                checkpoint()
                pt, pre = out[pi]
                pk = next((x for x in pre if x[0] == idx), None)
                if pk is not None:
                    c0, c1, c2, c3 = pk[1][:4]          # pre-frames may already carry an in-slope slot
                    dx = max(t - pt, 0.0001)
                    dy = coeff[3] - c3
                    length = 1.0 / (dx * dx)
                    d1 = c2 * dx
                    _in_slope = (dy + dy + dy - d1 - d1 - c1 / length) / dx
                    break
    return out


def anim_binding_at(bindings, index):
    """GenericBinding of a curve index (AssetStudio AnimationClipBindingConstant.FindBinding): a Transform binding spans 3 (position /
    euler / scale) or 4 (rotation) curves; every other binding is one curve."""
    curves = 0
    for b in bindings or ():
        checkpoint()
        ty = getattr(b, "typeID", None)
        if ty is None:
            ty = getattr(b, "classID", None)
        attr = int(getattr(b, "attribute", 0) or 0)
        if ty == 4:
            curves += 3 if attr in (1, 3, 4) else (4 if attr == 2 else 1)
        else:
            curves += 1
        if curves > index:
            return b
    return None


def _track_add(tracks, path, channel, time, vals):
    if not path:
        return
    tracks.setdefault((path, channel), []).append((float(time), tuple(float(v) for v in vals)))


# ── animation curve cleanup: quaternion sign continuity + keyframe reduction ──
def _quat4(v):
    q = tuple(float(x) for x in v[:4])
    return q + (0.0,) * (4 - len(q))


def _quat_unit(q):
    n = math.sqrt(sum(x * x for x in q))
    return tuple(x / n for x in q) if n > 1e-12 else (0.0, 0.0, 0.0, 1.0)


def quat_continuity(keys):
    """Make a quaternion track sign-continuous: q and -q are the same rotation, but lerping between opposite
    hemispheres spins the long way round. Every key whose dot with the previous (already fixed) key is negative is
    negated. Non-rotation tracks pass through unchanged."""
    out, prev = [], None
    for t, v in keys:
        checkpoint()
        q = _quat4(v)
        if prev is not None and sum(a * b for a, b in zip(prev, q)) < 0.0:
            q = tuple(-x for x in q)
        out.append((float(t), q))
        prev = q
    return out


def quat_angle_deg(a, b):
    """Angle in degrees between two (not necessarily unit) quaternions, sign-insensitive."""
    qa, qb = _quat_unit(_quat4(a)), _quat_unit(_quat4(b))
    d = abs(sum(x * y for x, y in zip(qa, qb)))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))


def _lerp_values(channel, a, b, u):
    if channel == ANIM_CH_ROT:
        return _quat_unit(tuple(x + (y - x) * u for x, y in zip(a, b)))
    return tuple(x + (y - x) * u for x, y in zip(a, b))


def _track_tangents(keys):
    """Per-key component tangents (central difference, one-sided at the ends) for hermite reconstruction."""
    n = len(keys)
    out = []
    for i in range(n):
        checkpoint()
        if n < 2:
            out.append(tuple(0.0 for _ in keys[i][1]))
            continue
        i0, i1 = (i - 1, i + 1) if 0 < i < n - 1 else ((0, 1) if i == 0 else (n - 2, n - 1))
        dt = keys[i1][0] - keys[i0][0]
        if dt <= 0.0:
            out.append(tuple(0.0 for _ in keys[i][1]))
        else:
            out.append(tuple((b - a) / dt for a, b in zip(keys[i0][1], keys[i1][1])))
    return out


def _hermite_values(channel, p0, p1, m0, m1, dt, u):
    """Cubic hermite between two keys (p0/p1 values, m0/m1 tangents per second); rotations are normalised."""
    h00 = 2.0 * u ** 3 - 3.0 * u ** 2 + 1.0
    h10 = u ** 3 - 2.0 * u ** 2 + u
    h01 = -2.0 * u ** 3 + 3.0 * u ** 2
    h11 = u ** 3 - u ** 2
    v = tuple(h00 * a + h10 * dt * ma + h01 * b + h11 * dt * mb for a, b, ma, mb in zip(p0, p1, m0, m1))
    return _quat_unit(v) if channel == ANIM_CH_ROT else v


def _curve_error(channel, got, want):
    """Reconstruction error: metres for position, degrees for rotation / euler, relative ratio for scale."""
    if channel == ANIM_CH_ROT:
        return quat_angle_deg(got, want)
    if channel == ANIM_CH_EULER:
        return max(abs(a - b) for a, b in zip(got, want)) if got else 0.0
    if channel == ANIM_CH_SCALE:
        return max((abs(a - b) / max(abs(a), abs(b), 1e-9) for a, b in zip(got, want)), default=0.0)
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(got, want))) if got else 0.0


def _hermite_curve_ok(cur, original, channel, tol):
    """True when every original key is reproduced within tol by hermite interpolation between the surviving keys
    (tangents are re-derived from `cur`, i.e. from the data a player would actually have)."""
    if len(cur) < 2:
        return True
    tangents = _track_tangents(cur)
    j = 0
    for t, v in original:
        checkpoint()
        while j + 1 < len(cur) - 1 and t > cur[j + 1][0]:
            checkpoint()
            j += 1
        a, b = cur[j], cur[j + 1]
        dt = b[0] - a[0]
        if dt <= 0.0:
            continue
        u = max(0.0, min(1.0, (t - a[0]) / dt))
        got = _hermite_values(channel, a[1], b[1], tangents[j], tangents[j + 1], dt, u)
        if _curve_error(channel, got, v) > tol:
            return False
    return True


def _reduce_track_hermite(keys, channel, tol):
    """Greedy single-key removal for smooth curves: a key goes only while the surviving-key hermite curve still
    reproduces every original key within tol (endpoints never go)."""
    cur = list(keys)
    changed = True
    while changed:
        checkpoint()
        changed = False
        i = 1
        while i < len(cur) - 1:
            checkpoint()
            cand = cur[:i] + cur[i + 1:]
            if _hermite_curve_ok(cand, keys, channel, tol):
                cur = cand
                changed = True
            else:
                i += 1
    return cur


def reduce_track_keys(keys, channel, pos_tol=ANIM_REDUCE_POS_TOL, rot_tol=ANIM_REDUCE_ROT_TOL,
                      scale_tol=ANIM_REDUCE_SCALE_TOL, mode="linear"):
    """Drop keys that a surviving-key interpolation reproduces within tolerance. Endpoints always stay. `mode="linear"`
    uses a Ramer-Douglas-Peucker sweep over straight lerp segments; `mode="hermite"` removes single keys while cubic
    hermite interpolation between the survivors reproduces every original key (tangents from the survivors). Rotation
    tracks are made sign-continuous first, and rotation errors are measured as angles."""
    keys = sorted(((float(t), tuple(float(x) for x in v)) for t, v in keys), key=lambda k: k[0])
    if channel == ANIM_CH_ROT:
        keys = quat_continuity(keys)
    if len(keys) < 3:
        return keys
    tol = (pos_tol if channel == ANIM_CH_POS else scale_tol if channel == ANIM_CH_SCALE else rot_tol)
    if str(mode).lower() == "hermite":
        return _reduce_track_hermite(keys, channel, tol)
    colored = [(t, v, channel) for t, v in keys]
    keep = [False] * len(colored)
    keep[0] = keep[-1] = True
    stack = [(0, len(colored) - 1)]
    while stack:
        checkpoint()
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        worst, worst_err = -1, 0.0
        dt = colored[hi][0] - colored[lo][0]
        for k in range(lo + 1, hi):
            checkpoint()
            u = 0.0 if dt <= 0.0 else max(0.0, min(1.0, (colored[k][0] - colored[lo][0]) / dt))
            got = _lerp_values(channel, colored[lo][1], colored[hi][1], u)
            err = _curve_error(channel, got, colored[k][1])
            if err > worst_err:
                worst, worst_err = k, err
        if worst >= 0 and worst_err > tol:
            keep[worst] = True
            stack.append((lo, worst))
            stack.append((worst, hi))
    return [keys[i] for i in range(len(keys)) if keep[i]]


def reduce_animation_clip(clip, rep=None, pos_tol=ANIM_REDUCE_POS_TOL, rot_tol=ANIM_REDUCE_ROT_TOL,
                          scale_tol=ANIM_REDUCE_SCALE_TOL, mode="linear"):
    """Return a copy of a decoded clip with every track reduced; fills rep with cumulative key counts / ratio."""
    clips = reduce_animation_clips([clip], rep, pos_tol=pos_tol, rot_tol=rot_tol, scale_tol=scale_tol, mode=mode)
    return clips[0]


def reduce_animation_clips(clips, rep=None, pos_tol=ANIM_REDUCE_POS_TOL, rot_tol=ANIM_REDUCE_ROT_TOL,
                           scale_tol=ANIM_REDUCE_SCALE_TOL, mode="linear"):
    out, before, after = [], 0, 0
    for clip in clips:
        checkpoint()
        tracks = []
        for tr in (clip.get("tracks") or ()):
            checkpoint()
            keys = tr.get("keys") or ()
            before += len(keys)
            reduced = reduce_track_keys(keys, int(tr.get("channel", 0)), pos_tol=pos_tol, rot_tol=rot_tol,
                                        scale_tol=scale_tol, mode=mode)
            after += len(reduced)
            tracks.append(dict(tr, keys=reduced))
        out.append(dict(clip, tracks=tracks))
    if rep is not None:
        rep["anim_keys_before"] = rep.get("anim_keys_before", 0) + before
        rep["anim_keys_after"] = rep.get("anim_keys_after", 0) + after
        rep["anim_keys_removed"] = rep.get("anim_keys_removed", 0) + (before - after)
        total_before = rep["anim_keys_before"]
        rep["anim_key_reduction"] = (float(total_before - rep["anim_keys_after"]) / total_before) if total_before else 0.0
    return out


def decode_animation_clip(d, path_map=None, rep=None):
    """AnimationClip (UnityPy object already read) -> dict(name, sample_rate, start, stop, flags, tracks=[dict(path, channel, keys)]).
    Legacy clips are read from m_PositionCurves / m_RotationCurves / m_EulerCurves / m_ScaleCurves. Mecanim clips decode the compressed
    muscle clip (streamed + dense + constant) into the same transform tracks; non-Transform bindings (humanoid muscles) are skipped and
    counted in rep["anim_skipped_curves"]."""
    rep = rep if rep is not None else {}
    path_map = path_map or {}
    name = str(getattr(d, "m_Name", "") or "")
    sample_rate = float(getattr(d, "m_SampleRate", 0.0) or 0.0) or 30.0
    legacy = bool(getattr(d, "m_Legacy", False))
    mid = getattr(d, "m_MuscleClip", None)
    stop = float(getattr(mid, "m_StopTime", 0.0) or 0.0) if mid is not None else 0.0
    start = float(getattr(mid, "m_StartTime", 0.0) or 0.0) if mid is not None else 0.0
    wrap = int(getattr(d, "m_WrapMode", 0) or 0)
    loop = bool(getattr(mid, "m_LoopTime", False)) if mid is not None else False
    flags = (ANIM_F_LEGACY if legacy else 0) | (ANIM_F_LOOP if (loop or wrap == 2) else 0)
    tracks = {}

    def skip(why):
        key = "anim_skipped_" + why
        rep[key] = rep.get(key, 0) + 1

    if legacy:
        if getattr(d, "m_CompressedRotationCurves", None):
            skip("compressed_legacy")
        if getattr(d, "m_FloatCurves", None):
            skip("legacy_float_curves")
        if getattr(d, "m_PPtrCurves", None):
            skip("legacy_pptr_curves")
        for b in (getattr(d, "m_PositionCurves", None) or ()):
            checkpoint()
            for k in (getattr(getattr(b, "curve", None), "m_Curve", None) or ()):
                checkpoint()
                v = k.value if hasattr(k, "value") else k.get("value")
                t = k.time if hasattr(k, "time") else k.get("time")
                _track_add(tracks, getattr(b, "path", ""), ANIM_CH_POS, t, (v.x, v.y, v.z) if hasattr(v, "x") else v[:3])
        for b in (getattr(d, "m_RotationCurves", None) or ()):
            checkpoint()
            for k in (getattr(getattr(b, "curve", None), "m_Curve", None) or ()):
                checkpoint()
                v = k.value if hasattr(k, "value") else k.get("value")
                t = k.time if hasattr(k, "time") else k.get("time")
                _track_add(tracks, getattr(b, "path", ""), ANIM_CH_ROT, t, (v.x, v.y, v.z, v.w) if hasattr(v, "x") else v[:4])
        for b in (getattr(d, "m_EulerCurves", None) or ()):
            checkpoint()
            for k in (getattr(getattr(b, "curve", None), "m_Curve", None) or ()):
                checkpoint()
                v = k.value if hasattr(k, "value") else k.get("value")
                t = k.time if hasattr(k, "time") else k.get("time")
                _track_add(tracks, getattr(b, "path", ""), ANIM_CH_EULER, t, (v.x, v.y, v.z) if hasattr(v, "x") else v[:3])
        for b in (getattr(d, "m_ScaleCurves", None) or ()):
            checkpoint()
            for k in (getattr(getattr(b, "curve", None), "m_Curve", None) or ()):
                checkpoint()
                v = k.value if hasattr(k, "value") else k.get("value")
                t = k.time if hasattr(k, "time") else k.get("time")
                _track_add(tracks, getattr(b, "path", ""), ANIM_CH_SCALE, t, (v.x, v.y, v.z) if hasattr(v, "x") else v[:3])
    else:
        try:
            clip = _optr(mid.m_Clip) if mid is not None else None
        except Exception:                                  # noqa: BLE001
            clip = None
        if clip is None:
            skip("clips")
        else:
            bindings = [b for b in ((getattr(getattr(d, "m_ClipBindingConstant", None), "genericBindings", None) or ()))]
            if not bindings:
                skip("bindings")
            streamed = _optr(getattr(clip, "m_StreamedClip", None))
            dense = _optr(getattr(clip, "m_DenseClip", None))
            const = _optr(getattr(clip, "m_ConstantClip", None))
            stream_count = int(getattr(streamed, "curveCount", 0) or 0) if streamed is not None else 0

            def read_curve(index, t, values, offset, curve_ix):
                b = anim_binding_at(bindings, index)
                if b is None:
                    return 1
                ty = getattr(b, "typeID", None)
                if ty is None:
                    ty = getattr(b, "classID", None)
                attr = int(getattr(b, "attribute", 0) or 0)
                if ty == 4 and attr in (1, 2, 3, 4):
                    path = path_map.get(int(getattr(b, "path", 0) or 0))
                    n = 4 if attr == 2 else 3
                    if not path:
                        skip("unresolved_paths")
                        return n
                    if offset + curve_ix + n > len(values):
                        skip("short_values")
                        return n
                    ch = {1: ANIM_CH_POS, 2: ANIM_CH_ROT, 3: ANIM_CH_SCALE, 4: ANIM_CH_EULER}[attr]
                    _track_add(tracks, path, ch, t, values[offset + curve_ix:offset + curve_ix + n])
                    return n
                skip("humanoid" if ty == 95 else ("type%d" % int(ty or 0)))
                return 1

            if streamed is not None:
                frames = streamed_clip_frames(streamed)
                for fi in range(1, len(frames) - 1):
                    checkpoint()
                    t, keys = frames[fi]
                    vals = [k[1][3] for k in keys]
                    ci = 0
                    while ci < len(keys):
                        checkpoint()
                        ci += read_curve(keys[ci][0], t, vals, 0, ci)
            if dense is not None:
                fc = int(getattr(dense, "m_FrameCount", 0) or 0)
                dc = int(getattr(dense, "m_CurveCount", 0) or 0)
                sr = float(getattr(dense, "m_SampleRate", 0.0) or 0.0) or sample_rate
                bt = float(getattr(dense, "m_BeginTime", 0.0) or 0.0)
                arr = getattr(dense, "m_SampleArray", None) or ()
                for fi in range(fc):
                    checkpoint()
                    t = bt + fi / sr
                    off = fi * dc
                    ci = 0
                    while ci < dc:
                        checkpoint()
                        ci += read_curve(stream_count + ci, t, arr, off, ci)
            if const is not None:
                data = getattr(const, "data", None) or ()
                if data:
                    for t in (0.0, stop):
                        checkpoint()
                        ci = 0
                        while ci < len(data):
                            checkpoint()
                            ci += read_curve(stream_count + int(getattr(dense, "m_CurveCount", 0) or 0) + ci, t, data, 0, ci)
    out_tracks = []
    for (path, ch), keys in sorted(tracks.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        checkpoint()
        keys.sort(key=lambda k: k[0])
        clean = []
        for t, v in keys:
            checkpoint()
            if clean and abs(clean[-1][0] - t) < 1e-7:
                clean[-1] = (t, v)
            else:
                clean.append((t, v))
        if not clean:
            continue
        if ch == ANIM_CH_ROT:
            clean = quat_continuity(clean)
        out_tracks.append(dict(path=path, channel=ch, keys=clean))
    if not out_tracks:
        skip("no_tracks")
    if rep is not None:
        rep["anim_tracks"] = rep.get("anim_tracks", 0) + len(out_tracks)
        rep["anim_keys"] = rep.get("anim_keys", 0) + sum(len(t["keys"]) for t in out_tracks)
        if legacy:
            rep["anim_legacy_clips"] = rep.get("anim_legacy_clips", 0) + 1
        else:
            rep["anim_mecanim_clips"] = rep.get("anim_mecanim_clips", 0) + 1
    return dict(name=name, sample_rate=sample_rate, start=start, stop=stop, flags=flags, tracks=out_tracks)


def animator_controller_records(ctrl, clip_index, rep=None):
    """AnimatorController (UnityPy object already read) -> [dict(name, layer, default_state, states, transitions, params)] (one per layer).
    State names come from the controller's m_TOS hash table; a state's motion is its single blend-tree node's clip index (into the
    controller's m_AnimationClips) mapped through clip_index. Blend trees and extra state-machine layers are counted when unsupported."""
    rep = rep if rep is not None else {}
    cc = getattr(ctrl, "m_Controller", None)
    if cc is None:
        return []
    tos = {}
    for pair in (getattr(ctrl, "m_TOS", None) or ()):
        checkpoint()
        try:
            tos[int(pair[0])] = str(pair[1])
        except Exception:                                  # noqa: BLE001
            pass
    clip_ptrs = list(getattr(ctrl, "m_AnimationClips", None) or ())
    values = _optr(getattr(cc, "m_Values", None))
    defaults = _optr(getattr(cc, "m_DefaultValues", None))
    defaults = defaults if defaults is not None else type("D", (), {})()
    params = []
    for v in (getattr(values, "m_ValueArray", None) or ()):
        checkpoint()
        pid = int(getattr(v, "m_ID", 0) or 0)
        ptype = int(getattr(v, "m_Type", 0) or 0)
        idx = int(getattr(v, "m_Index", 0) or 0)
        name = tos.get(pid, "#%u" % pid)
        default = 0.0
        try:
            if ptype == 1:
                default = float((getattr(defaults, "m_FloatValues", None) or ())[idx])
            elif ptype == 3:
                default = float((getattr(defaults, "m_IntValues", None) or ())[idx])
            elif ptype == 4:
                default = 1.0 if (getattr(defaults, "m_BoolValues", None) or ())[idx] else 0.0
        except Exception:                                  # noqa: BLE001
            default = 0.0
        params.append(dict(name=name, type=ptype, default=default))
    layers = list(getattr(cc, "m_LayerArray", None) or ())
    machines = list(getattr(cc, "m_StateMachineArray", None) or ())
    out = []
    for li, lp in enumerate(layers or [type("L", (), {"data": type("L", (), {"m_StateMachineIndex": 0})()})]):
        checkpoint()
        layer = _optr(lp)
        smi = int(getattr(layer, "m_StateMachineIndex", 0) or 0)
        if not 0 <= smi < len(machines):
            rep["anim_skipped_layers"] = rep.get("anim_skipped_layers", 0) + 1
            continue
        sm = _optr(machines[smi])
        states = []
        for st in (getattr(sm, "m_StateConstantArray", None) or ()):
            checkpoint()
            sd = _optr(st)
            name_id = int(getattr(sd, "m_NameID", 0) or 0)
            motion = -1
            blends = list(getattr(sd, "m_BlendTreeConstantArray", None) or ())
            if len(blends) == 1:
                nodes = list(getattr(_optr(blends[0]), "m_NodeArray", None) or ())
                if len(nodes) == 1:
                    cid = getattr(_optr(nodes[0]), "m_ClipID", -1)
                    cid = -1 if cid is None else int(cid)
                    if 0 <= cid < len(clip_ptrs):
                        motion = clip_index.get(_ptr_key(clip_ptrs[cid]), -1)
                    elif cid >= 0:
                        rep["anim_skipped_blend_nodes"] = rep.get("anim_skipped_blend_nodes", 0) + 1
                elif nodes:
                    rep["anim_skipped_blend_trees"] = rep.get("anim_skipped_blend_trees", 0) + 1
            elif len(blends) > 1:
                rep["anim_skipped_blend_trees"] = rep.get("anim_skipped_blend_trees", 0) + 1
            states.append(dict(name=tos.get(name_id, "#%u" % name_id), motion=motion,
                               flags=int(bool(getattr(sd, "m_Loop", False))), speed=float(getattr(sd, "m_Speed", 1.0) or 1.0)))
        transitions = []

        def add_transition(td, frm):
            conds = []
            for c in (getattr(td, "m_ConditionConstantArray", None) or ()):
                checkpoint()
                cd = _optr(c)
                eid = int(getattr(cd, "m_EventID", 0) or 0)
                mode = int(getattr(cd, "m_ConditionMode", 0) or 0)
                if not 0 <= mode <= 6:                     # e.g. Unity NotEqual (7): ANIM has no slot for it -> drop the WHOLE transition,
                    rep["anim_invalid_condition_mode"] = rep.get("anim_invalid_condition_mode", 0) + 1
                    return                                 # never export it with a missing (= looser, earlier-firing) condition
                conds.append(dict(param=tos.get(eid, "#%u" % eid), mode=mode,
                                  threshold=float(getattr(cd, "m_EventThreshold", 0.0) or 0.0)))
            fl = ((1 if getattr(td, "m_HasExitTime", False) else 0) | (2 if getattr(td, "m_HasFixedDuration", False) else 0)
                  | (4 if getattr(td, "m_Mute", False) else 0) | (8 if getattr(td, "m_Solo", False) else 0)
                  | (16 if frm == ANIM_T_ANYSTATE else 0))
            to = getattr(td, "m_DestinationState", -1)
            to_state = -1 if to is None else int(to)
            if to_state < -1 or to_state >= len(states):
                rep["anim_invalid_transition_dest"] = rep.get("anim_invalid_transition_dest", 0) + 1
                return
            transitions.append(dict(from_state=frm, to_state=to_state,
                                    flags=fl, duration=float(getattr(td, "m_TransitionDuration", 0.0) or 0.0),
                                    exit_time=float(getattr(td, "m_ExitTime", 0.0) or 0.0), conditions=conds))

        for si, st in enumerate(getattr(sm, "m_StateConstantArray", None) or ()):
            checkpoint()
            sd = _optr(st)
            for td in (getattr(sd, "m_TransitionConstantArray", None) or ()):
                checkpoint()
                add_transition(_optr(td), si)
        for td in (getattr(sm, "m_AnyStateTransitionConstantArray", None) or ()):
            checkpoint()
            add_transition(_optr(td), ANIM_T_ANYSTATE)
        default = int(getattr(sm, "m_DefaultState", -1) or 0)
        cname = str(getattr(ctrl, "m_Name", "") or "")
        if li and len(layers) > 1:
            cname = "%s [%d]" % (cname, li)
        out.append(dict(name=cname, layer=li, default_state=default if 0 <= default < len(states) else -1,
                        states=states, transitions=transitions, params=list(params)))
    return out


def _f16(v):
    """Round a finite value to the nearest IEEE half (clamped to the half range); non-finite -> 0."""
    v = float(v)
    if not math.isfinite(v):
        return 0.0
    v = max(-65504.0, min(65504.0, v))
    return struct.unpack("<e", struct.pack("<e", v))[0]


def anim_section(anim, namer, half=None):
    """anim dict(clips / controllers) -> (ANIM bytes, count = key records). Layout: header 20 i32 (version 1, flags, counts,
    offsets), ANIM_CLIP_W = 8 i32, ANIM_TRACK_W = 8, ANIM_KEY_W = 8 (full) / ANIM_KEY_HALF_W = 3 (half flag), ANIM_CTRL_W = 12,
    ANIM_STATE_W = 8, ANIM_TRANS_W = 8, ANIM_COND_W = 4, ANIM_PARAM_W = 4. A full key is time + 4 f32 values (extra values 0);
    a half key is time f32 + 4 f16. `half` defaults to anim["half"], `reduced` only sets the informational header flag."""
    clips = list(anim.get("clips", [])) if anim else []
    ctrls = list(anim.get("controllers", [])) if anim else []
    if half is None:
        half = bool(anim.get("half", False)) if anim else False
    else:
        half = bool(half)
    flags = (ANIM_HF_REDUCED if anim and anim.get("reduced") else 0) | (ANIM_HF_HALF if half else 0)
    key_w = ANIM_KEY_HALF_W if half else ANIM_KEY_W
    clip_rows, track_rows, key_rows = [], [], []
    for c in clips:
        checkpoint()
        first = len(track_rows)
        for t in c.get("tracks", []):
            checkpoint()
            kfirst = len(key_rows)
            for (kt, kv) in t.get("keys", []):
                checkpoint()
                v = list(kv) + [0.0] * (4 - len(kv))
                key_rows.append((float(kt), v[0], v[1], v[2], v[3]))
            track_rows.append((namer(t.get("path", "")), int(t.get("channel", 0)), kfirst, len(t.get("keys", []))))
        clip_rows.append((namer(c.get("name", "")), float(c.get("sample_rate", 30.0)), float(c.get("start", 0.0)), float(c.get("stop", 0.0)),
                          int(c.get("flags", 0)), first, len(c.get("tracks", []))))
    st_rows, tr_rows, cd_rows, pm_rows, ct_rows = [], [], [], [], []
    for c in ctrls:
        checkpoint()
        sbase, tbase, pbase = len(st_rows), len(tr_rows), len(pm_rows)
        for p in c.get("params", []):
            checkpoint()
            pm_rows.append((namer(p.get("name", "")), int(p.get("type", 0)), float(p.get("default", 0.0)), 0))
        for s in c.get("states", []):
            checkpoint()
            st_rows.append((namer(s.get("name", "")), len(ct_rows), int(s.get("motion", -1)), int(s.get("flags", 0)), float(s.get("speed", 1.0)), 0, 0, 0))
        for t in c.get("transitions", []):
            checkpoint()
            cfirst = len(cd_rows)
            for cond in t.get("conditions", []):
                checkpoint()
                cd_rows.append((namer(cond.get("param", "")), int(cond.get("mode", 0)), float(cond.get("threshold", 0.0)), 0))
            frm = int(t.get("from_state", ANIM_T_ANYSTATE))
            to = int(t.get("to_state", -1))
            tr_rows.append((len(ct_rows), sbase + frm if frm >= 0 else ANIM_T_ANYSTATE, sbase + to if to >= 0 else -1,
                            int(t.get("flags", 0)), float(t.get("duration", 0.0)), float(t.get("exit_time", 0.0)), cfirst, len(t.get("conditions", []))))
        default = int(c.get("default_state", -1))
        ct_rows.append((namer(c.get("name", "")), int(c.get("layer", 0)), sbase + default if default >= 0 else -1,
                        sbase, len(c.get("states", [])), tbase, len(c.get("transitions", [])), pbase, len(c.get("params", [])), 0, 0, 0))
    offsets = [0] * 8
    o = ANIM_HDR * 4
    for i, rows in enumerate((clip_rows, track_rows, key_rows, ct_rows, st_rows, tr_rows, cd_rows, pm_rows)):
        checkpoint()
        offsets[i] = o
        o += len(rows) * (ANIM_CLIP_W if i == 0 else ANIM_TRACK_W if i == 1 else key_w if i == 2 else ANIM_CTRL_W if i == 3
                          else ANIM_STATE_W if i == 4 else ANIM_TRANS_W if i == 5 else ANIM_COND_W if i == 6 else ANIM_PARAM_W) * 4
    hdr = struct.pack("<20i", 1, flags, len(clip_rows), len(track_rows), len(key_rows), len(ct_rows), len(st_rows), len(tr_rows),
                      len(cd_rows), len(pm_rows), *offsets, 0, 0)
    out = bytearray(hdr)
    for (nm, sr, st, sp, fl, first, cnt) in clip_rows:
        checkpoint()
        out += struct.pack("<i3f4i", nm, sr, st, sp, fl, first, cnt, 0)
    for (pth, ch, first, cnt) in track_rows:
        checkpoint()
        out += struct.pack("<6i2i", pth, ch, first, cnt, 0, 0, 0, 0)
    if half:
        for (t, a, b, c2, d2) in key_rows:
            checkpoint()
            out += struct.pack("<f4e", t, _f16(a), _f16(b), _f16(c2), _f16(d2))
    else:
        for (t, a, b, c2, d2) in key_rows:
            checkpoint()
            out += struct.pack("<5f3i", t, a, b, c2, d2, 0, 0, 0)
    for (nm, layer, default, sfirst, scount, tfirst, tcount, pfirst, pcount, a, b, c2) in ct_rows:
        checkpoint()
        out += struct.pack("<12i", nm, layer, default, sfirst, scount, tfirst, tcount, pfirst, pcount, a, b, c2)
    for (nm, ctrl, motion, fl, speed, a, b, c2) in st_rows:
        checkpoint()
        out += struct.pack("<4i1f3i", nm, ctrl, motion, fl, speed, a, b, c2)
    for (ctrl, frm, to, fl, dur, exit_t, cfirst, ccnt) in tr_rows:
        checkpoint()
        out += struct.pack("<4i2f2i", ctrl, frm, to, fl, dur, exit_t, cfirst, ccnt)
    for (pnm, mode, thr, z) in cd_rows:
        checkpoint()
        out += struct.pack("<2ifi", pnm, mode, thr, z)
    for (pnm, ptype, default, z) in pm_rows:
        checkpoint()
        out += struct.pack("<3ii", pnm, ptype, 0, z) if False else struct.pack("<2i1f1i", pnm, ptype, default, z)
    return bytes(out), len(key_rows)


def anow_section(owners, links, namer):
    """owners -> (ANOW bytes, owner count). Header 4 i32 (version 1, owners, links, 0). Owner = ANOW_OWNER_W (20) words: kind (0 Animator, 1 Animation),
    source (0 scene, 1 prefab), prefab index (PREF record, -1 scene), owner path STR (scene: full GameObject path; prefab: path below the prefab root,
    "" = the root), controller index (first layer's ANIM controller, -1), clip index (Animation component default clip, -1), flags (1 enabled,
    2 play automatically, 4 active in the scene), speed f32, world pos xyz, quat xyzw, scale xyz f32 (scene owners; prefab owners 0 / identity), 0.
    Link = 4 words: owner index, scene NODE index, path of that node below the owner STR, 0 (the scene is exported flat; links let the world
    re-parent the flat renderer nodes under the rebuilt Animator hierarchy)."""
    out = bytearray(struct.pack("<4i", 1, len(owners), len(links), 0))
    for o in owners:
        checkpoint()
        pos, quat, scl = o.get("pos", (0.0, 0.0, 0.0)), o.get("quat", (0.0, 0.0, 0.0, 1.0)), o.get("scale", (1.0, 1.0, 1.0))
        out += struct.pack("<7i1f10f2i", int(o["kind"]), int(o["source"]), int(o.get("prefab", -1)), namer(o.get("path", "")), int(o.get("controller", -1)),
                           int(o.get("clip", -1)), int(o.get("flags", 0)), float(o.get("speed", 1.0)), *[float(x) for x in pos], *[float(x) for x in quat],
                           *[float(x) for x in scl], 0, 0)
    for (oi, ni, rel) in links:
        checkpoint()
        out += struct.pack("<4i", oi, ni, namer(rel), 0)
    return bytes(out), len(owners)


def pbrs_section(bursts):
    """bursts [(particle index, time, min count, max count, cycles, interval, probability)] -> (PBRS bytes, count). Header 4 i32 (version 1, bursts, 0, 0);
    record 8 words: particle, time f32, min count f32, max count f32, cycles i32 (0 = infinite), interval f32, probability f32, 0."""
    out = bytearray(struct.pack("<4i", 1, len(bursts), 0, 0))
    for (pi, t, mn, mx, cyc, itv, prob) in bursts:
        checkpoint()
        out += struct.pack("<i3f1i2f1i", int(pi), float(t), float(mn), float(mx), int(cyc), float(itv), float(prob), 0)
    return bytes(out), len(bursts)


def pefx_section(effects):
    """effects [(name STR index, first PART record, emitter count, pool size)] -> (PEFX bytes, count).
    Layout implementation: vendored pack_sdk.layouts.pefx_section."""
    return _pack_sdk.pefx_section(effects)


def vatx_section(assets, namer):
    """assets [dict(name, mesh, material, tex0, tex1, format, width, height, rows, frames, clips [(name, start, frames, fps, loop)], bone_first, bmin, bsize)] -> (VATX bytes, asset count).
    Layout implementation: vendored pack_sdk.layouts.vatx_section."""
    return _pack_sdk.vatx_section(assets, namer)


def _validate_vatx(s, nstr, nmat, ntex):
    """optional VATX / VBON: mirror of GsvrUnityPack.LVatInfo (rule 18)."""
    if "VATX" not in s:
        if "VBON" in s:
            raise UnityGameError("VBON without VATX")
        return
    b = s["VATX"][0]
    if len(b) < VATX_HDR * 4:
        raise UnityGameError("VATX header")
    ver, na, nc, _z = struct.unpack_from("<4i", b, 0)
    if ver != 1 or na < 0 or nc < 0 or len(b) != VATX_HDR * 4 + na * VATX_ASSET_W * 4 + nc * VATX_CLIP_W * 4:
        raise UnityGameError("VATX size")
    nbon = 0
    if "VBON" in s:
        nbon = len(s["VBON"][0]) // (VBON_W * 4)
        if len(s["VBON"][0]) != nbon * VBON_W * 4:
            raise UnityGameError("VBON size")
    meshes = struct.unpack("<%di" % (s["MESH"][1] * MESH_W), s["MESH"][0])
    texi = struct.unpack("<%di" % (ntex * TEXI_W), s["TEXI"][0])
    ao = VATX_HDR * 4
    co = ao + na * VATX_ASSET_W * 4
    for i in range(na):
        checkpoint()
        w = struct.unpack_from("<20i", b, ao + i * VATX_ASSET_W * 4)
        nm, me, ma, t0, t1, fmt, tw, th, rows, frames, cf, cc, vb = w[:13]
        mcnt = w[19]
        if mcnt < 0 or (ma < 0 and mcnt != 0) or (ma >= 0 and (mcnt < 1 or ma + mcnt > nmat)):
            raise UnityGameError("VATX asset %d material range" % i)
        fl = struct.unpack_from("<6f", b, ao + i * VATX_ASSET_W * 4 + 52)
        if not (0 <= nm < nstr and 0 <= me < s["MESH"][1] and -1 <= ma < nmat and 0 <= t0 < ntex and -1 <= t1 < ntex):
            raise UnityGameError("VATX asset %d reference" % i)
        if not (0 <= fmt <= VAT_BONE and tw >= 1 and th >= 1 and rows >= 1 and frames >= 1 and cf >= 0 and cc >= 1 and cf + cc <= nc):
            raise UnityGameError("VATX asset %d fields" % i)
        vc = meshes[me * MESH_W + 1]
        if fmt != VAT_BONE and (tw * rows < vc or th != frames * rows):
            raise UnityGameError("VATX asset %d texture does not cover vertices x frames" % i)
        if fmt in (VAT_PACKED, VAT_HALF) and t1 < 0:
            raise UnityGameError("VATX asset %d needs tex1" % i)
        if fmt == VAT_BONE and not (0 <= vb <= nbon - vc):
            raise UnityGameError("VATX asset %d VBON range" % i)
        if fmt != VAT_BONE and (texi[t0 * TEXI_W + 5] & 22) != 22:
            raise UnityGameError("VATX asset %d texture must be clamp + point + linear" % i)
        if any(f != f or abs(f) == float("inf") for f in fl):
            raise UnityGameError("VATX asset %d bounds" % i)
        for k in range(cf, cf + cc):
            checkpoint()
            cn, cs, cfr, fps, lp = struct.unpack_from("<3ifi", b, co + k * VATX_CLIP_W * 4)
            if not (0 <= cn < nstr and cs >= 0 and cfr >= 1 and cs + cfr <= frames and fps > 0 and lp in (0, 1)):
                raise UnityGameError("VATX asset %d clip %d" % (i, k))


def _validate_pefx(s, nstr, npart):
    """optional PEFX: exact size, names in the string table, every effect a non-empty range of PART records that all carry PART_F_TEMPLATE."""
    if "PEFX" not in s:
        return
    b = s["PEFX"][0]
    if len(b) < PEFX_HDR * 4:
        raise UnityGameError("PEFX header")
    ver, n, _a, _b = struct.unpack_from("<4i", b, 0)
    if ver != 1 or n < 0 or len(b) != PEFX_HDR * 4 + n * PEFX_W * 4:
        raise UnityGameError("PEFX size")
    flags = {}
    if "PART" in s and npart:
        pb = s["PART"][0]
        _c, offs = _particle_info(pb, nstr, 1 << 30)
        for i in range(npart):
            checkpoint()
            flags[i] = struct.unpack_from("<i", pb, offs[0] + i * PART_W * 4 + 4)[0]
    for i in range(n):
        checkpoint()
        nm, first, cnt, pool = struct.unpack_from("<4i", b, PEFX_HDR * 4 + i * PEFX_W * 4)
        if not (0 <= nm < nstr and 0 <= first and cnt >= 1 and first + cnt <= npart and 0 <= pool <= 64):
            raise UnityGameError("PEFX effect %d" % i)
        if any(not (flags.get(k, 0) & PART_F_TEMPLATE) for k in range(first, first + cnt)):
            raise UnityGameError("PEFX effect %d: record without PART_F_TEMPLATE" % i)


def _validate_anow(s, nstr, nnode, nctrl, nclip, npref):
    if "ANOW" not in s:
        return
    b = s["ANOW"][0]
    if len(b) < ANOW_HDR * 4:
        raise UnityGameError("ANOW header")
    ver, no, nl, _z = struct.unpack_from("<4i", b, 0)
    if ver != 1 or no < 0 or nl < 0 or len(b) != ANOW_HDR * 4 + no * ANOW_OWNER_W * 4 + nl * ANOW_LINK_W * 4:
        raise UnityGameError("ANOW size")
    for i in range(no):
        checkpoint()
        r = struct.unpack_from("<7i", b, ANOW_HDR * 4 + i * ANOW_OWNER_W * 4)
        f = struct.unpack_from("<13f", b, ANOW_HDR * 4 + i * ANOW_OWNER_W * 4 + 28)
        if not (r[0] in (0, 1) and r[1] in (0, 1) and -1 <= r[2] < npref and 0 <= r[3] < nstr and -1 <= r[4] < nctrl and -1 <= r[5] < nclip) \
                or not all(math.isfinite(x) for x in f):
            raise UnityGameError("ANOW owner %d" % i)
        if r[1] == 1 and r[2] < 0:
            raise UnityGameError("ANOW owner %d prefab" % i)
    base = ANOW_HDR * 4 + no * ANOW_OWNER_W * 4
    for i in range(nl):
        checkpoint()
        oi, ni, rel, _z = struct.unpack_from("<4i", b, base + i * ANOW_LINK_W * 4)
        if not (0 <= oi < no and 0 <= ni < nnode and 0 <= rel < nstr):
            raise UnityGameError("ANOW link %d" % i)


def _validate_pbrs(s, npart):
    if "PBRS" not in s:
        return
    b = s["PBRS"][0]
    if len(b) < PBRS_HDR * 4:
        raise UnityGameError("PBRS header")
    ver, n, _a, _b = struct.unpack_from("<4i", b, 0)
    if ver != 1 or n < 0 or len(b) != PBRS_HDR * 4 + n * PBRS_W * 4:
        raise UnityGameError("PBRS size")
    for i in range(n):
        checkpoint()
        pi, t, mn, mx, cyc, itv, prob, _z = struct.unpack_from("<i3f1i2f1i", b, PBRS_HDR * 4 + i * PBRS_W * 4)
        if not (0 <= pi < npart and cyc >= 0 and all(math.isfinite(x) for x in (t, mn, mx, itv, prob)) and t >= 0 and 0 <= mn <= mx):
            raise UnityGameError("PBRS burst %d" % i)


def _curve_key_list(curve, fallback=0.0):
    """MinMaxCurve dict -> [(time, value)] from maxCurve.m_Curve; state 0/3 with no curve keys gives one key at time 0."""
    if not isinstance(curve, dict):
        return []
    keys = ((curve.get("maxCurve") or {}).get("m_Curve") or [])
    if keys:
        return [(float(k.get("time", 0.0)), float(k.get("value", 0.0))) for k in keys]
    return [(0.0, float(curve.get("scalar", fallback) or 0.0))]


def gradient_keys(g):
    """Unity gradient dict -> [(time 0..1, (r,g,b,a))], merging independent colour and alpha key times (up to 8 each)."""
    if not isinstance(g, dict):
        return []
    def samp(kind, nkey, t):
        n = int(g.get(nkey, 0) or 0)
        pts = []
        for i in range(min(8, n)):
            checkpoint()
            ct = float(g.get(kind + "time%d" % i, 0) or 0) / 65535.0
            key = g.get("key%d" % i) or {}
            pts.append((ct, key))
        pts.sort(key=lambda p: p[0])
        if not pts:
            c = g.get("key0") or {}
            return (float(c.get("r", 1.0)), float(c.get("g", 1.0)), float(c.get("b", 1.0)), float(c.get("a", 1.0)))
        if t <= pts[0][0]:
            c = pts[0][1]
        elif t >= pts[-1][0]:
            c = pts[-1][1]
        else:
            c = pts[-1][1]
            for i in range(1, len(pts)):
                checkpoint()
                if t <= pts[i][0]:
                    a, b = pts[i - 1], pts[i]
                    u = 0.0 if b[0] <= a[0] else (t - a[0]) / (b[0] - a[0])
                    c = {k: float(a[1].get(k, 0.0)) * (1.0 - u) + float(b[1].get(k, 0.0)) * u for k in ("r", "g", "b", "a")}
                    break
        return (float(c.get("r", 1.0)), float(c.get("g", 1.0)), float(c.get("b", 1.0)), float(c.get("a", 1.0)))
    times = set()
    for kind, nkey in (("c", "m_NumColorKeys"), ("a", "m_NumAlphaKeys")):
        checkpoint()
        n = int(g.get(nkey, 0) or 0)
        for i in range(min(8, n)):
            checkpoint()
            times.add(float(g.get(kind + "time%d" % i, 0) or 0) / 65535.0)
    if not times:
        times = {0.0, 1.0}
    out = []
    for t in sorted(times):
        checkpoint()
        col = samp("c", "m_NumColorKeys", t)
        alp = samp("a", "m_NumAlphaKeys", t)
        out.append((t, (col[0], col[1], col[2], alp[3])))
    return out


def particle_section(particles, namer):
    """particles -> (PART bytes, count = particle records). Header 8 i32 (version, count, colour keys, size keys, offsets, 0);
    each record is PART_W i32 (see the field order in the docstring), colour keys 8 i32 (time + rgba), size keys 4 i32 (time, value).
    Layout implementation: vendored pack_sdk.layouts.particle_section."""
    return _pack_sdk.particle_section(particles, namer)


def skin_section(skins, namer):
    """skins -> (SKIN bytes, count = skin records). Header 12 i32: version 1, flags, skin / bone / weight-vertex / bind-pose counts,
    then the four byte offsets (skins, bones, bind poses, vertex weights) relative to the section start, 0, 0. Every record is
    little endian and starts on a 4-byte boundary (all fields are i32 / f32).
      skin  12 words: mesh index, renderer node-path STR, first bone, bone count, root bone (-1 none), first weight, weight count,
                      first bind pose, bind-pose count, flags (0), 0, 0
      bone  12 words: name STR, parent bone index (-1 root; any other bone of the same skin, not necessarily lower), local position xyz
                      (f32), local rotation xyzw (f32), local scale xyz (f32)
      bind  16 f32  : one row-major 4x4 matrix per bone
      weight 8 words: 4 i32 bone indices (relative to the skin's bone list) + 4 f32 weights, normalised, unused = index 0 / weight 0
    """
    rows, bone_rows, bind_rows, weight_rows = [], [], [], []
    for s in skins:
        checkpoint()
        bones = list(s.get("bones") or ())
        weights = list(s.get("weights") or ())
        bindposes = list(s.get("bindposes") or ())
        if not bones or len(bindposes) != len(bones):
            raise UnityGameError("SKIN bind poses %d != bones %d" % (len(bindposes), len(bones)))
        if any(len(w) != 2 or len(w[0]) != 4 or len(w[1]) != 4 for w in weights):
            raise UnityGameError("SKIN weight record")
        first_bone = len(bone_rows)
        first_weight = len(weight_rows)
        first_bind = len(bind_rows)
        for b in bones:
            checkpoint()
            p = tuple(b.get("pos", (0.0, 0.0, 0.0)))
            q = tuple(b.get("quat", (0.0, 0.0, 0.0, 1.0)))
            sc = tuple(b.get("scale", (1.0, 1.0, 1.0)))
            bone_rows.append((namer(b.get("name", "")), int(b.get("parent", -1)), *p, *q, *sc))
        for bp in bindposes:
            checkpoint()
            if len(bp) == 16 and all(isinstance(v, (int, float)) for v in bp):
                bind_rows.append(tuple(float(v) for v in bp))      # flat row-major (what parse_skin_section returns)
            elif len(bp) == 4 and all(len(r) == 4 for r in bp):
                bind_rows.append(tuple(float(v) for r in bp for v in r))
            else:
                raise UnityGameError("SKIN bind pose")
        weight_rows.extend((tuple(int(i) for i in w[0]), tuple(float(v) for v in w[1])) for w in weights)
        rows.append((int(s.get("mesh", -1)), namer(s.get("name", "")), first_bone, len(bones), int(s.get("root", -1)),
                     first_weight, len(weights), first_bind, len(bindposes), int(s.get("flags", 0)), 0, 0))
    o = SKIN_HDR * 4
    off_skin = o
    o += len(rows) * SKIN_W * 4
    off_bone = o
    o += len(bone_rows) * SKIN_BONE_W * 4
    off_bind = o
    o += len(bind_rows) * SKIN_BIND_W * 4
    off_weight = o
    o += len(weight_rows) * SKIN_VERT_W * 4
    out = bytearray(struct.pack("<12i", 1, 0, len(rows), len(bone_rows), len(weight_rows), len(bind_rows),
                                off_skin, off_bone, off_bind, off_weight, 0, 0))
    for r in rows:
        checkpoint()
        out += struct.pack("<12i", *r)
    for (name, parent, px, py, pz, qx, qy, qz, qw, sx, sy, sz) in bone_rows:
        checkpoint()
        out += struct.pack("<2i10f", name, parent, px, py, pz, qx, qy, qz, qw, sx, sy, sz)
    for bp in bind_rows:
        checkpoint()
        out += struct.pack("<16f", *bp)
    for (indices, wts) in weight_rows:
        checkpoint()
        out += struct.pack("<4i4f", *indices, *wts)
    return bytes(out), len(rows)


def parse_skin_section(b, nstr):
    """optional SKIN bytes -> dict(version, flags, count, bone_count, vertex_count, bindpose_count, offsets, skins=[...]).
    Raises UnityGameError on a bad header / size / record range; `_validate_skin` adds the semantic (mesh, weight, hierarchy) checks."""
    if len(b) < SKIN_HDR * 4:
        raise UnityGameError("SKIN header")
    w = struct.unpack_from("<12i", b, 0)
    version, flags, nskin, nbone, nvert, nbind = w[:6]
    if version != 1 or flags != 0 or min(nskin, nbone, nvert, nbind) < 0:
        raise UnityGameError("SKIN header values")
    need = SKIN_HDR * 4 + nskin * SKIN_W * 4 + nbone * SKIN_BONE_W * 4 + nbind * SKIN_BIND_W * 4 + nvert * SKIN_VERT_W * 4
    if len(b) != need:
        raise UnityGameError("SKIN size")
    expect = [SKIN_HDR * 4]
    for cnt, width in ((nskin, SKIN_W), (nbone, SKIN_BONE_W), (nbind, SKIN_BIND_W), (nvert, SKIN_VERT_W)):
        checkpoint()
        expect.append(expect[-1] + cnt * width * 4)
    off_skin, off_bone, off_bind, off_weight = w[6:10]
    if [off_skin, off_bone, off_bind, off_weight] != expect[:4]:
        raise UnityGameError("SKIN offsets")
    sk = struct.unpack_from("<%di" % (nskin * SKIN_W), b, off_skin) if nskin else ()
    skins = []
    for i in range(nskin):
        checkpoint()
        r = sk[i * SKIN_W:(i + 1) * SKIN_W]
        mesh, name, first_bone, bone_count, root, first_weight, weight_count, first_bind, bind_count, fl, _z0, _z1 = r
        if not (0 <= name < nstr and first_bone >= 0 and bone_count > 0 and first_bone + bone_count <= nbone
                and -1 <= root < bone_count and first_weight >= 0 and weight_count >= 0 and first_weight + weight_count <= nvert
                and first_bind >= 0 and bind_count == bone_count and first_bind + bind_count <= nbind
                and fl == 0):
            raise UnityGameError("SKIN record %d" % i)
        bones = []
        for k in range(bone_count):
            checkpoint()
            q = struct.unpack_from("<2i10f", b, off_bone + (first_bone + k) * SKIN_BONE_W * 4)
            if not 0 <= q[0] < nstr:
                raise UnityGameError("SKIN bone %d name" % (first_bone + k))
            bones.append(dict(name=q[0], parent=q[1], pos=(q[2], q[3], q[4]), quat=(q[5], q[6], q[7], q[8]), scale=(q[9], q[10], q[11])))
        bindposes = [struct.unpack_from("<16f", b, off_bind + (first_bind + k) * SKIN_BIND_W * 4) for k in range(bind_count)]
        weights = []
        for k in range(weight_count):
            checkpoint()
            q = struct.unpack_from("<4i4f", b, off_weight + (first_weight + k) * SKIN_VERT_W * 4)
            weights.append((q[:4], q[4:]))
        skins.append(dict(mesh=mesh, name=name, root=root, first_bone=first_bone, bone_count=bone_count,
                          first_weight=first_weight, weight_count=weight_count, first_bind=first_bind, bindpose_count=bind_count,
                          flags=fl, bones=bones, bindposes=bindposes, weights=weights))
    return dict(version=version, flags=flags, count=nskin, bone_count=nbone, vertex_count=nvert, bindpose_count=nbind,
                offsets=dict(skins=off_skin, bones=off_bone, bindposes=off_bind, weights=off_weight), skins=skins)


def _validate_skin(s, nm, meshes, nstr):
    """optional SKIN: mesh / vertex ranges, one bind pose per bone, finite hierarchy / matrices, acyclic hierarchy (parent indices
    may point forward: Unity does not guarantee parent-first m_Bones order), 4 in-range weights summing to 1 (or all four 0 / 0 for
    a vertex without any usable influence)."""
    if "SKIN" not in s:
        return
    p = parse_skin_section(s["SKIN"][0], nstr)
    if p["count"] != s["SKIN"][1] or p["count"] < 1:
        raise UnityGameError("SKIN count")
    for i, sk in enumerate(p["skins"]):
        checkpoint()
        mesh = sk["mesh"]
        if not 0 <= mesh < nm:
            raise UnityGameError("SKIN mesh %d" % i)
        if sk["weight_count"] != meshes[mesh * MESH_W + 1]:
            raise UnityGameError("SKIN vertex count %d" % i)
        if sk["bindpose_count"] != sk["bone_count"]:
            raise UnityGameError("SKIN bind poses %d" % i)
        for k, b in enumerate(sk["bones"]):
            # Unity does not guarantee parent-first m_Bones order, so a parent may be any OTHER bone of this skin.
            checkpoint()
            if b["parent"] != -1 and (not 0 <= b["parent"] < sk["bone_count"] or b["parent"] == k):
                raise UnityGameError("SKIN bone %d parent" % i)
            if not all(math.isfinite(x) for x in b["pos"] + b["quat"] + b["scale"]):
                raise UnityGameError("SKIN bone %d values" % i)
        for k in range(sk["bone_count"]):                    # parent indices are in range: reject cycles explicitly
            checkpoint()
            seen, node = {k}, sk["bones"][k]["parent"]
            while node != -1:
                checkpoint()
                if node in seen:
                    raise UnityGameError("SKIN bone %d cycle" % i)
                seen.add(node)
                node = sk["bones"][node]["parent"]
        for bp in sk["bindposes"]:
            checkpoint()
            if not all(math.isfinite(x) for x in bp):
                raise UnityGameError("SKIN bind pose %d" % i)
        for k, (indices, wts) in enumerate(sk["weights"]):
            checkpoint()
            if not all(0 <= x < sk["bone_count"] for x in indices):
                raise UnityGameError("SKIN weight %d index" % i)
            if not all(math.isfinite(x) and x >= 0.0 for x in wts):
                raise UnityGameError("SKIN weight %d values" % i)
            if all(x == 0.0 for x in wts):                     # unweighted vertex (static bake uses the renderer transform): 0 / 0 x4
                if any(indices):
                    raise UnityGameError("SKIN weight %d unused index" % i)
                continue
            if abs(sum(wts) - 1.0) > 1e-3:
                raise UnityGameError("SKIN weight %d sum" % i)
            for kk in range(4):
                checkpoint()
                if wts[kk] == 0.0 and indices[kk] != 0:
                    raise UnityGameError("SKIN weight %d unused index" % i)


# ───────────────────────── DunGen-style tile doorways (optional DUNG section) ─────────────────────────
def _dung_bounds_pair(tile):
    """tile dict -> (centre xyz, extent xyz) from `bounds` ({centre, extent} / [centre, extent]) or centre / extent keys."""
    bounds = tile.get("bounds")
    if isinstance(bounds, dict):
        c, e = bounds.get("centre") or bounds.get("center") or (0, 0, 0), bounds.get("extent") or (0, 0, 0)
    elif isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        c, e = bounds
    else:
        c, e = tile.get("center") or tile.get("centre") or (0, 0, 0), tile.get("extent") or (0, 0, 0)
    c, e = tuple(float(x) for x in c), tuple(float(x) for x in e)
    return (c + (0.0,) * (3 - len(c)))[:3], (e + (0.0,) * (3 - len(e)))[:3]


def _dung_door_flags(door):
    """door dict booleans (has_connector_prefabs, has_connector_scene_objects, ...) + an explicit `flags` mask -> one flag word."""
    fl = int(door.get("flags", 0) or 0)
    for key, bit in (("has_connector_prefabs", DUNG_DOOR_CONNECTOR_WEIGHTS), ("has_connector_scene_objects", DUNG_DOOR_CONNECTOR_SCENE),
                     ("has_blocker_prefabs", DUNG_DOOR_BLOCKER_WEIGHTS), ("has_blocker_scene_objects", DUNG_DOOR_BLOCKER_SCENE),
                     ("avoid_rotating_door_prefab", DUNG_DOOR_AVOID_ROTATE_DOOR), ("avoid_rotating_blocker_prefab", DUNG_DOOR_AVOID_ROTATE_BLOCKER),
                     ("hide_conditional_objects", DUNG_DOOR_HIDE_CONDITIONAL), ("entrance", DUNG_DOOR_ENTRANCE), ("exit", DUNG_DOOR_EXIT),
                     ("obsolete_socket_group", DUNG_DOOR_OBSOLETE_SOCKET_GROUP)):
        checkpoint()
        if door.get(key):
            fl |= bit
    return fl


def _dung_socket_name_size(value):
    if isinstance(value, dict):
        return str(value.get("name", "") or ""), tuple(float(x) for x in (value.get("size") or (0.0, 0.0)))[:2]
    return (str(value or ""), (0.0, 0.0))


def dungeon_section(dungeon, namer):
    """DunGen tile / doorway records -> (DUNG bytes, tile count). Records are dictionaries as returned by `collect_dungeon_tiles`:
    tiles [{name, file, path_id, bounds / center+extent, flags, doorways: [{name, pos, quat, socket, flags, path_id, connector_count,
    blocker_count}]}], sockets [{name, size}], tilesets [{name, file, path_id, tile_refs: [{tileset, tile, main, branch}]}],
    flows [{name, file, path_id, tilesets: [tileset names / indices]}]. Indices are resolved by name here (first match wins)."""
    dungeon = dungeon or {}
    tiles = list(dungeon.get("tiles") or ())
    sockets_in = list(dungeon.get("sockets") or ())
    tilesets = list(dungeon.get("tilesets") or ())
    flows = list(dungeon.get("flows") or ())

    def tile_index(value):
        if isinstance(value, dict):
            value = value.get("tile", value.get("name"))
        if isinstance(value, int):
            return value if 0 <= value < len(tiles) else -1
        for i, t in enumerate(tiles):
            checkpoint()
            if str(t.get("name", "")) == str(value):
                return i
        return -1

    def tileset_index(value):
        if isinstance(value, dict):
            value = value.get("tileset", value.get("name"))
        if isinstance(value, int):
            return value if 0 <= value < len(tilesets) else -1
        for i, t in enumerate(tilesets):
            checkpoint()
            if str(t.get("name", "")) == str(value):
                return i
        return -1

    # sockets: explicit list first, then any socket a doorway names
    socket_names, socket_sizes, socket_ix = [], [], {}

    def add_socket(value):
        name, size = _dung_socket_name_size(value)
        if name in socket_ix:
            return socket_ix[name]
        socket_ix[name] = len(socket_names)
        socket_names.append(name)
        socket_sizes.append(size)
        return socket_ix[name]

    for s in sockets_in:
        checkpoint()
        add_socket(s)
    for t in tiles:
        checkpoint()
        for d in (t.get("doorways") or ()):
            checkpoint()
            val = d.get("socket", d.get("socket_name", ""))
            if val not in ("", None):
                add_socket(val if isinstance(val, dict) else {"name": str(val), "size": d.get("socket_size") or (0.0, 0.0)})

    def ref_fields(r):
        if isinstance(r, dict):
            return (tileset_index(r.get("tileset", r.get("tileset_index"))), tile_index(r.get("tile", r.get("tile_index"))),
                    float(r.get("main", r.get("main_path_weight", 0.0)) or 0.0), float(r.get("branch", r.get("branch_path_weight", 0.0)) or 0.0))
        if len(r) >= 3:
            return tileset_index(r[0]), tile_index(r[1]), float(r[2]), float(r[3] if len(r) > 3 else 0.0)
        return tileset_index(r[0]), -1, 0.0, 0.0

    # tileset ranges, then tile-owned ranges (both point into the same TREF table)
    trefs, tileset_ranges, tile_ranges = [], [], []
    for i, ts in enumerate(tilesets):
        checkpoint()
        first = len(trefs)
        for r in (ts.get("tile_refs") or ()):
            checkpoint()
            tsi, ti, main, branch = ref_fields(r)
            trefs.append((i, ti, main, branch))
        tileset_ranges.append((first, len(trefs) - first))
    for i, t in enumerate(tiles):
        checkpoint()
        first = len(trefs)
        for r in (t.get("tile_refs") or ()):
            checkpoint()
            tsi, ti, main, branch = ref_fields(r)
            trefs.append((tsi, i, main, branch))
        tile_ranges.append((first, len(trefs) - first))

    tile_bytes, door_bytes, door_count = bytearray(), bytearray(), 0
    for i, t in enumerate(tiles):
        checkpoint()
        c, e = _dung_bounds_pair(t)
        fl = int(t.get("flags", 0) or 0)
        for key, bit in (("bounds_override", DUNG_TILE_BOUNDS_OVERRIDE), ("allow_rotation", DUNG_TILE_ALLOW_ROTATION),
                         ("entrance", DUNG_TILE_ENTRANCE), ("exit", DUNG_TILE_EXIT), ("bounds_computed", DUNG_TILE_BOUNDS_COMPUTED)):
            checkpoint()
            if t.get(key):
                fl |= bit
        first_d = door_count
        for d in (t.get("doorways") or ()):
            checkpoint()
            pos = tuple(float(x) for x in (d.get("pos") or d.get("local_pos") or (0, 0, 0)))
            quat = tuple(float(x) for x in (d.get("quat") or d.get("local_rot") or d.get("rot") or (0, 0, 0, 1)))
            sock = d.get("socket", d.get("socket_name", ""))
            sn = _dung_socket_name_size(sock)[0] if isinstance(sock, dict) else str(sock or "")
            sidx = socket_ix.get(sn, -1)
            pid = int(d.get("path_id", 0) or 0)
            door_bytes += struct.pack("<4i7f5i", i, namer(str(d.get("name", ""))), sidx, _dung_door_flags(d), *pos[:3], *quat[:4],
                                      int(d.get("connector_count", 0) or 0), int(d.get("blocker_count", 0) or 0),
                                      _i32(pid & 0xFFFFFFFF), _i32((pid >> 32) & 0xFFFFFFFF), 0)
            door_count += 1
        pid = int(t.get("path_id", 0) or 0)
        tile_bytes += struct.pack("<4i6f6i", namer(str(t.get("name", ""))), namer(str(t.get("file", ""))), _i32(pid & 0xFFFFFFFF),
                                  _i32((pid >> 32) & 0xFFFFFFFF), *c, *e, first_d, door_count - first_d, fl, *tile_ranges[i], 0)

    tset_bytes = bytearray()
    for i, ts in enumerate(tilesets):
        checkpoint()
        pid = int(ts.get("path_id", 0) or 0)
        first, count = tileset_ranges[i]
        tset_bytes += struct.pack("<8i", namer(str(ts.get("name", ""))), namer(str(ts.get("file", ""))), _i32(pid & 0xFFFFFFFF),
                                  _i32((pid >> 32) & 0xFFFFFFFF), first, count, int(ts.get("flags", 0) or 0), 0)
    flow_bytes, flow_refs = bytearray(), []
    for f in flows:
        checkpoint()
        first = len(flow_refs)
        for v in (f.get("tilesets") or ()):
            checkpoint()
            tsi = tileset_index(v)
            if tsi >= 0:
                flow_refs.append((tsi, 0))
        pid = int(f.get("path_id", 0) or 0)
        flow_bytes += struct.pack("<8i", namer(str(f.get("name", ""))), namer(str(f.get("file", ""))), _i32(pid & 0xFFFFFFFF),
                                  _i32((pid >> 32) & 0xFFFFFFFF), first, len(flow_refs) - first, int(f.get("flags", 0) or 0), 0)
    tref_bytes = b"".join(struct.pack("<2i2f", tsi, ti, float(main), float(branch)) for (tsi, ti, main, branch) in trefs)
    fref_bytes = b"".join(struct.pack("<2i", *pair) for pair in flow_refs)
    out = struct.pack("<%di" % DUNG_HDR, 1, 0, len(tiles), door_count, len(socket_names), len(tilesets), len(trefs), len(flows),
                      len(flow_refs), 0)
    out += bytes(tile_bytes) + bytes(door_bytes)
    for i in range(len(socket_names)):
        checkpoint()
        out += struct.pack("<i2f3i", namer(socket_names[i]), socket_sizes[i][0], socket_sizes[i][1], 0, 0, 0)
    out += bytes(tset_bytes) + tref_bytes + bytes(flow_bytes) + fref_bytes
    return out, len(tiles)


def decode_dungeon_section(b, names):
    """DUNG bytes + STRS name list -> dict(version, flags, tiles, doorways, sockets, tilesets, tile_refs, flows, flow_refs, counts).
    Tile records get `doorways` / `tile_refs` index lists; doorway records get `socket_name` / `socket_size`. For tools / tests / the
    layout helper (the Udon side can read the flat words the same way)."""
    ver, fl, nt, nd, nsk, nts, ntr, nf, nfr = struct.unpack_from("<9i", b, 0)
    o = DUNG_HDR * 4
    tw = struct.unpack_from("<%di" % (nt * DUNG_TILE_W), b, o) if nt else ()
    o += nt * DUNG_TILE_W * 4
    dw = struct.unpack_from("<%di" % (nd * DUNG_DOOR_W), b, o) if nd else ()
    df = struct.unpack_from("<%df" % (nd * DUNG_DOOR_W), b, o) if nd else ()
    o += nd * DUNG_DOOR_W * 4
    sw = struct.unpack_from("<%di" % (nsk * DUNG_SOCK_W), b, o) if nsk else ()
    sf = struct.unpack_from("<%df" % (nsk * DUNG_SOCK_W), b, o) if nsk else ()
    o += nsk * DUNG_SOCK_W * 4
    tsw = struct.unpack_from("<%di" % (nts * DUNG_TSET_W), b, o) if nts else ()
    o += nts * DUNG_TSET_W * 4
    trw = struct.unpack_from("<%di" % (ntr * DUNG_TREF_W), b, o) if ntr else ()
    trf = struct.unpack_from("<%df" % (ntr * DUNG_TREF_W), b, o) if ntr else ()
    o += ntr * DUNG_TREF_W * 4
    fw = struct.unpack_from("<%di" % (nf * DUNG_FLOW_W), b, o) if nf else ()
    o += nf * DUNG_FLOW_W * 4
    frw = struct.unpack_from("<%di" % (nfr * DUNG_FREF_W), b, o) if nfr else ()
    sockets = []
    for i in range(nsk):
        checkpoint()
        r, rf = sw[i * DUNG_SOCK_W:(i + 1) * DUNG_SOCK_W], sf[i * DUNG_SOCK_W:(i + 1) * DUNG_SOCK_W]
        sockets.append(dict(name=names[r[0]], size=(rf[1], rf[2]), flags=r[3]))
    doorways = []
    for i in range(nd):
        checkpoint()
        r, rf = dw[i * DUNG_DOOR_W:(i + 1) * DUNG_DOOR_W], df[i * DUNG_DOOR_W:(i + 1) * DUNG_DOOR_W]
        sidx = r[2]
        doorways.append(dict(tile=r[0], name=names[r[1]], socket=sidx, socket_name=(sockets[sidx]["name"] if 0 <= sidx < len(sockets) else ""),
                             socket_size=(sockets[sidx]["size"] if 0 <= sidx < len(sockets) else (0.0, 0.0)), flags=r[3],
                             pos=(rf[4], rf[5], rf[6]), quat=(rf[7], rf[8], rf[9], rf[10]), connector_count=r[11], blocker_count=r[12],
                             path_id=(r[14] << 32) | (r[13] & 0xFFFFFFFF)))
    tiles = []
    for i in range(nt):
        checkpoint()
        r, rf = tw[i * DUNG_TILE_W:(i + 1) * DUNG_TILE_W], struct.unpack_from("<%df" % DUNG_TILE_W, b, DUNG_HDR * 4 + i * DUNG_TILE_W * 4)
        tiles.append(dict(name=names[r[0]], file=names[r[1]], path_id=(r[3] << 32) | (r[2] & 0xFFFFFFFF),
                          bounds=dict(centre=(rf[4], rf[5], rf[6]), extent=(rf[7], rf[8], rf[9])),
                          center=(rf[4], rf[5], rf[6]), extent=(rf[7], rf[8], rf[9]),
                          first_doorway=r[10], doorway_count=r[11], flags=r[12], first_tile_ref=r[13], tile_ref_count=r[14],
                          doorways=[], tile_refs=[]))
    for di, d in enumerate(doorways):
        checkpoint()
        if 0 <= d["tile"] < nt:
            tiles[d["tile"]]["doorways"].append(di)
    tilesets = []
    for i in range(nts):
        checkpoint()
        r = tsw[i * DUNG_TSET_W:(i + 1) * DUNG_TSET_W]
        tilesets.append(dict(name=names[r[0]], file=names[r[1]], path_id=(r[3] << 32) | (r[2] & 0xFFFFFFFF),
                             first_tile_ref=r[4], tile_ref_count=r[5], flags=r[6], tile_refs=[]))
    tile_refs = []
    for i in range(ntr):
        checkpoint()
        r, rf = trw[i * DUNG_TREF_W:(i + 1) * DUNG_TREF_W], trf[i * DUNG_TREF_W:(i + 1) * DUNG_TREF_W]
        tile_refs.append(dict(tileset=r[0], tile=r[1], main=rf[2], branch=rf[3]))
    for i, ts in enumerate(tilesets):
        checkpoint()
        ts["tile_refs"] = list(range(ts["first_tile_ref"], ts["first_tile_ref"] + ts["tile_ref_count"]))
    for ti, t in enumerate(tiles):
        checkpoint()
        t["tile_refs"] = [i for i, r in enumerate(tile_refs) if r["tile"] == ti]
    flows = []
    for i in range(nf):
        checkpoint()
        r = fw[i * DUNG_FLOW_W:(i + 1) * DUNG_FLOW_W]
        flows.append(dict(name=names[r[0]], file=names[r[1]], path_id=(r[3] << 32) | (r[2] & 0xFFFFFFFF),
                          first_tileset=r[4], tileset_count=r[5], flags=r[6]))
    flow_refs = [dict(tileset=frw[i], reserved=frw[i + 1]) for i in range(0, len(frw), DUNG_FREF_W)]
    for f in flows:
        checkpoint()
        f["tilesets"] = [flow_refs[i]["tileset"] for i in range(f["first_tileset"], f["first_tileset"] + f["tileset_count"])]
    return dict(version=ver, flags=fl, tiles=tiles, doorways=doorways, sockets=sockets, tilesets=tilesets, tile_refs=tile_refs,
                flows=flows, flow_refs=flow_refs,
                counts=dict(tiles=nt, doorways=nd, sockets=nsk, tilesets=nts, tile_refs=ntr, flows=nf, flow_refs=nfr))


def _validate_dungeon(s, nstr):
    """optional DUNG: exact size, header counts, per-record string / index / range / flag checks and finite transforms."""
    if "DUNG" not in s:
        return
    b, cnt = s["DUNG"]
    if len(b) < DUNG_HDR * 4:
        raise UnityGameError("DUNG size")
    ver, fl, nt, nd, nsk, nts, ntr, nf, nfr, _r = struct.unpack_from("<10i", b, 0)
    if ver != 1 or fl != 0 or nt != cnt or min(nt, nd, nsk, nts, ntr, nf, nfr) < 0:
        raise UnityGameError("DUNG header")
    need = (DUNG_HDR + nt * DUNG_TILE_W + nd * DUNG_DOOR_W + nsk * DUNG_SOCK_W + nts * DUNG_TSET_W + ntr * DUNG_TREF_W
            + nf * DUNG_FLOW_W + nfr * DUNG_FREF_W) * 4
    if len(b) != need:
        raise UnityGameError("DUNG size")
    try:
        d = decode_dungeon_section(b, s["STRS"][0].decode("utf-8").split("\n"))
    except (struct.error, IndexError, UnicodeDecodeError):
        raise UnityGameError("DUNG records")
    for i, t in enumerate(d["tiles"]):
        checkpoint()
        if not (0 <= t["first_doorway"] <= nd and t["doorway_count"] >= 0 and t["first_doorway"] + t["doorway_count"] <= nd):
            raise UnityGameError("DUNG tile %d doorways" % i)
        if t["flags"] & ~(DUNG_TILE_BOUNDS_OVERRIDE | DUNG_TILE_ALLOW_ROTATION | DUNG_TILE_ENTRANCE | DUNG_TILE_EXIT | DUNG_TILE_BOUNDS_COMPUTED):
            raise UnityGameError("DUNG tile %d flags" % i)
        if not all(math.isfinite(x) for x in t["center"] + t["extent"]):
            raise UnityGameError("DUNG tile %d bounds" % i)
        if not (0 <= t["first_tile_ref"] <= ntr and t["tile_ref_count"] >= 0 and t["first_tile_ref"] + t["tile_ref_count"] <= ntr):
            raise UnityGameError("DUNG tile %d refs" % i)
    for i, door in enumerate(d["doorways"]):
        checkpoint()
        if not 0 <= door["tile"] < nt or not (-1 <= door["socket"] < nsk):
            raise UnityGameError("DUNG doorway %d" % i)
        if door["flags"] & ~0x3FF:
            raise UnityGameError("DUNG doorway %d flags" % i)
        if not all(math.isfinite(x) for x in door["pos"] + door["quat"]) or door["connector_count"] < 0 or door["blocker_count"] < 0:
            raise UnityGameError("DUNG doorway %d values" % i)
    for i, sock in enumerate(d["sockets"]):
        checkpoint()
        if not all(math.isfinite(x) and x >= 0.0 for x in sock["size"]):
            raise UnityGameError("DUNG socket %d size" % i)
    for i, ts in enumerate(d["tilesets"]):
        checkpoint()
        if not (0 <= ts["first_tile_ref"] <= ntr and ts["tile_ref_count"] >= 0 and ts["first_tile_ref"] + ts["tile_ref_count"] <= ntr):
            raise UnityGameError("DUNG tileset %d refs" % i)
    for i, r in enumerate(d["tile_refs"]):
        checkpoint()
        if not (0 <= r["tileset"] < nts and -1 <= r["tile"] < nt) or not (math.isfinite(r["main"]) and math.isfinite(r["branch"])):
            raise UnityGameError("DUNG tile ref %d" % i)
    for i, f in enumerate(d["flows"]):
        checkpoint()
        if not (0 <= f["first_tileset"] <= nfr and f["tileset_count"] >= 0 and f["first_tileset"] + f["tileset_count"] <= nfr):
            raise UnityGameError("DUNG flow %d refs" % i)
    for i, r in enumerate(d["flow_refs"]):
        checkpoint()
        if not 0 <= r["tileset"] < nts:
            raise UnityGameError("DUNG flow ref %d" % i)


def _dung_doorway_for(tile, door):
    pos = tuple(float(x) for x in (door.get("pos") or door.get("local_pos") or (0.0, 0.0, 0.0)))
    quat = tuple(float(x) for x in (door.get("quat") or door.get("local_rot") or door.get("rot") or (0.0, 0.0, 0.0, 1.0)))
    return pos, quat


def _dung_socket_match(a, b):
    """0 = exact socket match, 1 = wildcard (one side without a socket), -1 = incompatible."""
    an, bn = str(a.get("socket_name") or ""), str(b.get("socket_name") or "")
    if an and bn and an != bn:
        return -1
    asz, bsz = a.get("socket_size") or (0.0, 0.0), b.get("socket_size") or (0.0, 0.0)
    if (asz[0] > 0.0 or asz[1] > 0.0) and (bsz[0] > 0.0 or bsz[1] > 0.0):
        if abs(asz[0] - bsz[0]) > 1e-3 or abs(asz[1] - bsz[1]) > 1e-3:
            return -1
    return 0 if (an and bn) else 1


def dungeon_layout_chain(dungeon, chain, start_pos=(0.0, 0.0, 0.0), start_quat=(0.0, 0.0, 0.0, 1.0)):
    """Place a tile chain so every next tile's doorway faces the previous tile's doorway. `dungeon` is the decoded DUNG dict (or any
    dict with tiles / doorways lists); `chain` entries are tile indices, tile names, or dicts {"tile": index / name}. Doorways are
    matched by socket name and size (a doorway without a socket is a wildcard); each doorway of a placed tile is used at most once.
    Returns {"ok", "placements": [{tile, name, pos, quat, matrix, entry, exit}], "reason", "used"} (backtracking: a later chain step
    may choose a different doorway pair, so a chain is not rejected by the first greedy choice)."""
    tiles = list((dungeon or {}).get("tiles") or ())
    flat_doors = list((dungeon or {}).get("doorways") or ())
    if not chain:
        return dict(ok=True, placements=[], reason="", used=[])

    def tile_index(value):
        if isinstance(value, dict):
            value = value.get("tile", value.get("name"))
        if isinstance(value, int):
            if 0 <= value < len(tiles):
                return value
            raise UnityGameError("chain tile index %d out of range" % value)
        for i, t in enumerate(tiles):
            checkpoint()
            if str(t.get("name", "")) == str(value):
                return i
        raise UnityGameError("chain tile %r not found" % (value,))

    def doors_of(ti):
        t = tiles[ti]
        idx = t.get("doorways")
        if idx is None:
            return [i for i, d in enumerate(flat_doors) if d.get("tile") == ti]
        return [i for i in idx if 0 <= i < len(flat_doors)]

    order = [tile_index(v) for v in chain]
    rot180 = quat_to_mat((0.0, 1.0, 0.0, 0.0))
    failed_at = [len(order) - 1]

    def recurse(step, placements, used):
        if step == len(order):
            return list(placements)
        ti = order[step]
        if step == 0:
            m = mat_trs(tuple(float(x) for x in start_pos), tuple(float(x) for x in start_quat), (1.0, 1.0, 1.0))
            pos, quat, _sc = mat_decompose(m)
            p = dict(tile=ti, name=tiles[ti].get("name", ""), pos=pos, quat=quat, matrix=m, entry=-1, exit=-1)
            return recurse(1, [p], set())
        prev = placements[-1]
        prev_doors = [i for i in doors_of(prev["tile"]) if (step - 1, i) not in used]
        next_doors = doors_of(ti)
        cand = []
        for pi in prev_doors:
            checkpoint()
            for ni in next_doors:
                checkpoint()
                rank = _dung_socket_match(flat_doors[pi], flat_doors[ni])
                if rank >= 0:
                    cand.append((rank, pi, ni))
        if not cand:
            failed_at[0] = step
            return None
        for _rank, pi, ni in sorted(cand):
            checkpoint()
            pp, pq = _dung_doorway_for(tiles[prev["tile"]], flat_doors[pi])
            np_, nq = _dung_doorway_for(tiles[ti], flat_doors[ni])
            pm = mat_trs(pp, pq, (1.0, 1.0, 1.0))
            nm = mat_trs(np_, nq, (1.0, 1.0, 1.0))
            target = mat_mul(mat_mul(mat_trs(prev["pos"], prev["quat"], (1.0, 1.0, 1.0)), pm), rot180)
            mnext = mat_mul(target, mat_inverse(nm))
            pos, quat, sc = mat_decompose(mnext)
            if not all(math.isfinite(x) for x in pos + quat):
                continue
            p = dict(tile=ti, name=tiles[ti].get("name", ""), pos=pos, quat=quat, matrix=mnext, entry=ni, exit=-1)
            old_exit = prev.get("exit", -1)
            prev["exit"] = pi
            used2 = set(used)
            used2.add((step - 1, pi))
            used2.add((step, ni))
            got = recurse(step + 1, placements + [p], used2)
            if got is not None:
                return got
            prev["exit"] = old_exit
        return None

    try:
        got = recurse(0, [], set())
    except UnityGameError as e:
        return dict(ok=False, placements=[], reason=str(e), used=[])
    if got is None:
        return dict(ok=False, placements=[], reason="no socket-compatible doorway pair at step %d" % failed_at[0], used=[])
    used = sorted({(i, p["entry"]) for i, p in enumerate(got) if p.get("entry", -1) >= 0}
                  | {(i, p["exit"]) for i, p in enumerate(got) if p.get("exit", -1) >= 0})
    return dict(ok=True, placements=got, reason="", used=used)



# ───────────────────────── Unity Terrain (TERR, optional) ─────────────────────────
def _tget(o, *names, default=None):
    """field of a UnityPy object OR of the dict / SimpleNamespace object model the tests use; first non-None wins."""
    if o is None:
        return default
    for n in names:
        checkpoint()
        try:
            v = o.get(n) if isinstance(o, dict) else getattr(o, n)
        except Exception:                                      # noqa: BLE001
            continue
        if v is not None:
            return v
    return default


def _tvec3(v, default=(0.0, 0.0, 0.0)):
    if v is None:
        return tuple(default)
    if isinstance(v, (tuple, list)) and len(v) >= 3:
        out = (float(v[0]), float(v[1]), float(v[2]))
    else:
        try:
            out = (float(v.x), float(v.y), float(v.z))
        except Exception:                                      # noqa: BLE001
            return tuple(default)
    return out if all(math.isfinite(x) for x in out) else tuple(default)


def _tvec2(v, default=(1.0, 1.0)):
    if v is None:
        return tuple(default)
    if isinstance(v, (tuple, list)) and len(v) >= 2:
        out = (float(v[0]), float(v[1]))
    else:
        try:
            out = (float(v.x), float(v.y))
        except Exception:                                      # noqa: BLE001
            return tuple(default)
    return out if all(math.isfinite(x) for x in out) else tuple(default)


def _theights(raw, count):
    """Unity heightmap samples -> list of count uint16 values (the serialized blob is little-endian ushorts; UnityPy exposes a list)."""
    if isinstance(raw, (bytes, bytearray, memoryview)):
        b = bytes(raw)
        n = min(count, len(b) // 2)
        out = list(struct.unpack("<%dH" % n, b[:2 * n]))
        return out + [0] * (count - n)
    out = []
    for v in list(raw or ())[:count]:
        checkpoint()
        try:
            out.append(max(0, min(65535, int(round(float(v))))))
        except (TypeError, ValueError):
            out.append(0)
    return out + [0] * (count - len(out))


def terrain_heightmap(td):
    """TerrainData -> dict(res, heights, holes, holes_res, size) or None.
    `heights` is res x res uint16 (row = z, column = x, x fastest), `holes` is a res x res 0/1 byte map when the data has holes.
    Size is TerrainData.size: x / z are world metres, y is the height multiplier (heights / 65535 * y). Without m_Size the serialized
    m_Heightmap.m_Scale is the x / z sample spacing and the y height multiplier."""
    hm = _tget(td, "m_Heightmap", "m_Heightmap")
    if hm is None:
        return None
    raw = _tget(hm, "m_Heights", default=())
    res = int(_tget(hm, "m_Resolution", default=0) or 0)
    if res <= 0:
        res = math.isqrt(len(raw)) if raw else 0
    if res < 2 or not raw or len(raw) < res * res:
        return None
    heights = _theights(raw, res * res)
    size = _tget(td, "m_Size")
    if size is None:
        # Unity serializes TerrainData without m_Size: m_Heightmap.m_Scale is the sample spacing in x / z and the height multiplier in y.
        scale = _tvec3(_tget(hm, "m_Scale"), (1.0, 1.0, 1.0))
        size = (scale[0] * (res - 1), scale[1], scale[2] * (res - 1))
    size = _tvec3(size, (float(res - 1), 1.0, float(res - 1)))
    if size[0] <= 0.0 or size[2] <= 0.0:
        size = (max(size[0], 1.0), max(size[1], 1.0), max(size[2], 1.0))
    holes = _tget(hm, "m_Holes", default=())
    hres = int(_tget(hm, "m_HolesResolution", default=0) or 0)
    hlist = list(holes) if holes else []
    if hlist and hres <= 0:
        hres = math.isqrt(len(hlist))
    if hlist and hres >= 2:
        # Terrain holes are serialized at their own resolution; resample nearest to the heightmap grid the mesh uses.
        mask = bytearray(res * res)
        for z in range(res):
            checkpoint()
            sz = min(hres - 1, z * hres // res)
            for x in range(res):
                checkpoint()
                sx = min(hres - 1, x * hres // res)
                if hlist[sz * hres + sx] > 0:
                    mask[z * res + x] = 1
        return dict(res=res, heights=heights, holes=bytes(mask), holes_res=res, size=size, hole_source_res=hres)
    return dict(res=res, heights=heights, holes=b"", holes_res=0, size=size, hole_source_res=0)


def terrain_sample_indices(res, packed):
    """source heightmap indices of a `packed` x `packed` vertex grid; both edges are always included (nearest source sample)."""
    res, packed = int(res), max(2, int(packed))
    span, seg = res - 1, packed - 1
    if seg <= 0 or span <= 0:
        return [0] * packed
    return [min(span, (k * span + seg // 2) // seg) for k in range(packed)]


def terrain_mesh_resolution(res, tri_cap):
    """LOD by cap: the largest grid (res x res at most) whose two triangles per cell stay within `tri_cap`."""
    res = max(2, int(res))
    try:
        cap = int(tri_cap or 0)
    except (TypeError, ValueError):
        cap = 0
    if cap <= 0:
        return res
    max_seg = max(1, int(math.sqrt(cap / 2.0)))
    return max(2, min(res, max_seg + 1))


def pack_terrain_holes(holes, res):
    """res x res 0/1 hole map -> packed bitmap (bit 1 = hole; LSB first). Empty when there is no hole."""
    if not holes or not any(holes):
        return b""
    out = bytearray((int(res) * int(res) + 7) // 8)
    for i, v in enumerate(holes):
        checkpoint()
        if v:
            out[i >> 3] |= 1 << (i & 7)
    return bytes(out)


def terrain_grid_mesh(heights, res, size, packed_res, holes=None, tile=(1.0, 1.0), tile_offset=(0.0, 0.0)):
    """heightmap grid -> pack mesh dict (node local space, terrain corner at the origin) + stats.
    x / z span TerrainData.size.x / .z, y = height / 65535 * size.y. Normals are central differences. Triangles are clockwise from above
    (Unity front faces). A triangle is cut when any of its three source samples is a hole (conservative: no geometry over a hole).
    UV0 = world x / tile.x + offset.x, world z / tile.y + offset.y (the first terrain layer's tiling)."""
    res, packed_res = int(res), max(2, int(packed_res))
    idx = terrain_sample_indices(res, packed_res)
    rows = packed_res
    hs = [heights[iz * res + ix] for iz in idx for ix in idx]
    sx, sy, sz = float(size[0]), float(size[1]), float(size[2])
    dx, dz = sx / (rows - 1), sz / (rows - 1)
    tx = float(tile[0]) if float(tile[0]) > 1e-9 else 1.0
    tz = float(tile[1]) if float(tile[1]) > 1e-9 else 1.0
    ox, oz = float(tile_offset[0]), float(tile_offset[1])
    v, nrm, uv = [], [], []
    for j in range(rows):
        checkpoint()
        for i in range(rows):
            checkpoint()
            x, z = i * dx, j * dz
            y = hs[j * rows + i] / 65535.0 * sy
            v.append((x, y, z))
            hl = hs[j * rows + max(0, i - 1)]
            hr = hs[j * rows + min(rows - 1, i + 1)]
            hb = hs[max(0, j - 1) * rows + i]
            hf = hs[min(rows - 1, j + 1) * rows + i]
            gx = (hr - hl) / (dx * (2 if 0 < i < rows - 1 else 1)) * (sy / 65535.0)
            gz = (hf - hb) / (dz * (2 if 0 < j < rows - 1 else 1)) * (sy / 65535.0)
            ln = math.sqrt(gx * gx + 1.0 + gz * gz)
            nrm.append((-gx / ln, 1.0 / ln, -gz / ln))
            uv.append((x / tx + ox, z / tz + oz))
    tris, cut = [], 0
    seg = rows - 1
    hole = holes or b""
    for j in range(seg):
        checkpoint()
        for i in range(seg):
            checkpoint()
            ix0, ix1 = idx[i], idx[i + 1]
            iz0, iz1 = idx[j], idx[j + 1]
            a, b, c, d = j * rows + i, (j + 1) * rows + i, j * rows + i + 1, (j + 1) * rows + i + 1
            tri1 = ((iz0, ix0), (iz1, ix0), (iz0, ix1))
            tri2 = ((iz0, ix1), (iz1, ix0), (iz1, ix1))
            if not hole or not any(hole[z0 * res + x0] for z0, x0 in tri1):
                tris += [a, b, c]
            else:
                cut += 1
            if not hole or not any(hole[z0 * res + x0] for z0, x0 in tri2):
                tris += [c, b, d]
            else:
                cut += 1
    mesh = dict(v=v, n=nrm, uv=uv, col=None, subs=[tris] if tris else [])
    return dict(mesh=mesh, vertices=len(v), triangles=len(tris) // 3, cells=seg * seg, cut_triangles=cut,
                packed_res=rows, source_res=res)


def terrain_section(terrains, namer):
    """TERR section bytes. Header 16 i32: version 1, flags, terrain / tree / detail / layer / splat counts, byte offsets for TREC / THMP /
    TSPL / TLAY / THOL / TTRS / TGRS, u16 height count, 0. Every offset is from the section start.
    TREC 32 i32: node, name STR, position xyz / rotation xyzw / scale xyz, size xyz, source + packed heightmap resolution, source sample
    stride, height offset (u16 index into THMP), splat resolution, first layer / layer count, flags, material MATS, basemap distance,
    first tree / tree count, first detail / detail count, splat TEXI, holes byte offset into THOL, holes resolution.
    TSPL 8 i32 per terrain with a control map: terrain index, control TEXI, resolution, layer count, first layer, flags, 0, 0.
    TLAY 12 words: diffuse / normal / mask TEXI, flags, tile x/y, offset x/y, metallic, smoothness, normal scale, 0.
    THMP = uint16 height samples; THOL = packed hole bitmap (bit 1 = hole)."""
    n = len(terrains)
    thmp, thol, trec, tspl, tlay = bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
    tree_total = detail_total = layer_total = splat_count = 0
    gflags = TERR_F_HEIGHTS | TERR_F_MESH
    for ti, t in enumerate(terrains):
        checkpoint()
        hb = bytes(t.get("heights") or b"")
        h_off = len(thmp) // 2
        thmp += hb
        holes = bytes(t.get("holes") or b"")
        hole_off = len(thol)
        if holes:
            gflags |= TERR_F_HOLES
        thol += holes
        layers = list(t.get("layers") or ())
        first_layer = len(tlay) // (TERR_LAYER_W * 4)
        for l in layers:
            checkpoint()
            tlay += struct.pack("<4i4f4f", int(l.get("diffuse", -1)), int(l.get("normal", -1)), int(l.get("mask", -1)),
                                int(l.get("flags", 0)), float(l.get("tile", (1.0, 1.0))[0]), float(l.get("tile", (1.0, 1.0))[1]),
                                float(l.get("offset", (0.0, 0.0))[0]), float(l.get("offset", (0.0, 0.0))[1]),
                                float(l.get("metallic", 0.0)), float(l.get("smoothness", 0.0)), float(l.get("normal_scale", 1.0)), 0.0)
        splat_tex = int(t.get("splat_tex", -1))
        splat_res = int(t.get("splat_res", 0))
        if splat_tex >= 0:
            splat_count += 1
            gflags |= TERR_F_SPLAT
            tspl += struct.pack("<8i", ti, splat_tex, splat_res, len(layers), first_layer, int(t.get("splat_flags", 0)), 0, 0)
        flags = int(t.get("flags", 0))
        if int(t.get("packed_res", int(t.get("res", 0)))) < int(t.get("res", 0)):
            flags |= TERR_F_DOWNSAMPLED
            gflags |= TERR_F_DOWNSAMPLED
        trees = int(t.get("tree_count", 0))
        details = int(t.get("detail_count", 0))
        first_tree, first_detail = tree_total, detail_total
        tree_total += trees
        detail_total += details
        layer_total += len(layers)
        trec += struct.pack("<2i3f4f3f3f9if7i", int(t.get("node", -1)), namer(t.get("name", "")),
                            *t.get("pos", (0.0, 0.0, 0.0)), *t.get("quat", (0.0, 0.0, 0.0, 1.0)), *t.get("scale", (1.0, 1.0, 1.0)),
                            *t.get("size", (0.0, 0.0, 0.0)), int(t.get("res", 0)), int(t.get("packed_res", 0)),
                            max(1, int(t.get("stride", 1))), h_off, splat_res, first_layer, len(layers), flags,
                            int(t.get("material", -1)), float(t.get("basemap", 0.0)),
                            first_tree, trees, first_detail, details,
                            splat_tex, hole_off, int(t.get("holes_res", 0)))
    off = TERR_HDR * 4
    trec_off = off
    off += len(trec)
    tspl_off = off
    off += len(tspl)
    tlay_off = off
    off += len(tlay)
    thmp_off = off
    off += len(thmp)
    thol_off = off
    off += len(thol)
    hdr = struct.pack("<16i", 1, gflags, n, tree_total, detail_total, layer_total, splat_count,
                      trec_off, thmp_off, tspl_off, tlay_off, thol_off, 0, 0, len(thmp) // 2, 0)
    return bytes(hdr + trec + tspl + tlay + thmp + thol)


def parse_terrain_section(b, nstr):
    """TERR bytes -> dict (same shape the section writer consumes, heights unpacked for inspection / tests)."""
    if len(b) < TERR_HDR * 4:
        raise UnityGameError("TERR header")
    w = struct.unpack_from("<16i", b, 0)
    if w[0] != 1:
        raise UnityGameError("TERR version")
    n = w[2]
    trec_off, thmp_off, tspl_off, tlay_off, thol_off = w[7:12]
    out = dict(version=1, flags=w[1], count=n, trees=w[3], details=w[4], layers=w[5], splats=w[6], heights=w[14],
               terrains=[], layers_list=[], splats_list=[])
    for i in range(n):
        checkpoint()
        r = struct.unpack_from("<2i3f4f3f3f9if7i", b, trec_off + i * TERR_REC_W * 4)
        res, packed, stride, hoff, splat_res, first_layer, nlayer, fl = r[15:23]
        cnt = packed * packed
        heights = list(struct.unpack_from("<%dH" % cnt, b, thmp_off + hoff * 2)) if cnt else []
        hole_res = r[31]
        hole_len = (hole_res * hole_res + 7) // 8 if fl & TERR_F_HOLES else 0
        holes = b[thol_off + r[30]:thol_off + r[30] + hole_len]
        out["terrains"].append(dict(node=r[0], name=r[1], pos=r[2:5], quat=r[5:9], scale=r[9:12], size=r[12:15],
                                    res=res, packed_res=packed, stride=stride, height_offset=hoff, splat_res=splat_res,
                                    first_layer=first_layer, layer_count=nlayer, flags=fl, material=r[23], basemap=r[24],
                                    first_tree=r[25], tree_count=r[26], first_detail=r[27], detail_count=r[28],
                                    splat_tex=r[29], holes_offset=r[30], holes_res=hole_res, heights=heights, holes=holes))
    for i in range(w[6]):
        checkpoint()
        r = struct.unpack_from("<8i", b, tspl_off + i * TERR_SPLAT_W * 4)
        out["splats_list"].append(dict(terrain=r[0], tex=r[1], res=r[2], layer_count=r[3], first_layer=r[4], flags=r[5]))
    for i in range(w[5]):
        checkpoint()
        r = struct.unpack_from("<4i4f4f", b, tlay_off + i * TERR_LAYER_W * 4)
        out["layers_list"].append(dict(diffuse=r[0], normal=r[1], mask=r[2], flags=r[3], tile=r[4:6], offset=r[6:8],
                                       metallic=r[8], smoothness=r[9], normal_scale=r[10]))
    return out


def _validate_terrain(s, nm, nn_, ntex, nstr, nmat):
    """optional TERR: header, records, height / hole / layer / splat ranges and cross references."""
    if "TERR" not in s:
        return
    b, cnt = s["TERR"]
    if len(b) < TERR_HDR * 4 or cnt < 0:
        raise UnityGameError("TERR size")
    w = struct.unpack_from("<16i", b, 0)
    if w[0] != 1 or w[1] & ~(TERR_F_HEIGHTS | TERR_F_HOLES | TERR_F_SPLAT | TERR_F_MESH | TERR_F_DOWNSAMPLED):
        raise UnityGameError("TERR header")
    if w[2] != cnt or min(w[2:7]) < 0:
        raise UnityGameError("TERR counts")
    trec_off, thmp_off, tspl_off, tlay_off, thol_off = w[7:12]
    if not (TERR_HDR * 4 <= trec_off <= tspl_off <= tlay_off <= thmp_off <= thol_off <= len(b)):
        raise UnityGameError("TERR offsets")
    if trec_off + cnt * TERR_REC_W * 4 != tspl_off or tspl_off + w[6] * TERR_SPLAT_W * 4 != tlay_off \
            or tlay_off + w[5] * TERR_LAYER_W * 4 != thmp_off or thol_off + (len(b) - thol_off) != len(b):
        raise UnityGameError("TERR layout")
    if w[12] != 0 or w[13] != 0 or w[15] != 0:
        raise UnityGameError("TERR reserved")
    if w[14] * 2 != thol_off - thmp_off:
        raise UnityGameError("TERR THMP size")
    for i in range(cnt):
        checkpoint()
        r = struct.unpack_from("<2i3f4f3f3f9if7i", b, trec_off + i * TERR_REC_W * 4)
        node, name = r[0], r[1]
        res, packed, stride, hoff, splat_res, first_layer, nlayer, fl = r[15:23]
        if not (-1 <= node < nn_) or not 0 <= name < nstr or res < 2 or packed < 2 or stride < 1:
            raise UnityGameError("TERR record %d" % i)
        if not (-1 <= r[23] < nmat) or not (0 <= first_layer and nlayer >= 0 and first_layer + nlayer <= w[5]):
            raise UnityGameError("TERR record %d material / layer range" % i)
        if hoff < 0 or hoff + packed * packed > w[14]:
            raise UnityGameError("TERR record %d heights" % i)
        if not all(math.isfinite(x) for x in r[2:15]) or not all(math.isfinite(x) for x in (r[24],)):
            raise UnityGameError("TERR record %d values" % i)
        if fl & ~(TERR_F_HEIGHTS | TERR_F_HOLES | TERR_F_SPLAT | TERR_F_MESH | TERR_F_DOWNSAMPLED):
            raise UnityGameError("TERR record %d flags" % i)
        holes_res = r[31]
        if fl & TERR_F_HOLES:
            if holes_res < 2 or r[30] < 0 or r[30] + (holes_res * holes_res + 7) // 8 > len(b) - thol_off:
                raise UnityGameError("TERR record %d holes" % i)
        elif r[30] != 0 or holes_res != 0:
            raise UnityGameError("TERR record %d holes unused" % i)
        if not (-1 <= r[29] < ntex) or (fl & TERR_F_SPLAT and r[29] < 0):
            raise UnityGameError("TERR record %d splat" % i)
        if r[25] < 0 or r[26] < 0 or r[27] < 0 or r[28] < 0 or r[25] + r[26] > w[3] or r[27] + r[28] > w[4]:
            raise UnityGameError("TERR record %d instance range" % i)
    for i in range(w[6]):
        checkpoint()
        r = struct.unpack_from("<8i", b, tspl_off + i * TERR_SPLAT_W * 4)
        if not (0 <= r[0] < cnt and 0 <= r[1] < ntex and r[2] >= 0 and 0 <= r[3] and 0 <= r[4] and r[4] + r[3] <= w[5]):
            raise UnityGameError("TERR splat %d" % i)
    for i in range(w[5]):
        checkpoint()
        r = struct.unpack_from("<4i4f4f", b, tlay_off + i * TERR_LAYER_W * 4)
        if not (-1 <= r[0] < ntex and -1 <= r[1] < ntex and -1 <= r[2] < ntex):
            raise UnityGameError("TERR layer %d textures" % i)
        if r[3] & ~(TERR_LAYER_F_DIFFUSE | TERR_LAYER_F_NORMAL | TERR_LAYER_F_MASK) or not all(math.isfinite(x) for x in r[4:11]):
            raise UnityGameError("TERR layer %d values" % i)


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
        self.capsules, self.spheres, self.rigidbodies, self.joints = [], [], [], []
        self.lm_keys, self.lightmaps = {}, []        # lightmap = dict(tex, dir, mask, range)
        self.texts, self.fonts, self.font_keys = [], [], {}
        self.env = None                               # optional ENV record: the scene's RenderSettings (see build_env)
        self.loct = None                              # optional LOCT section: utf-8 JSON of the profile-selected I2 localization terms (see i2_terms)
        self.prof = None                              # optional PROF section: utf-8 JSON (see build_profile / docs/unity_game_converter_MODULE.md)
        self.vertex_colour_mats = 0                   # materials that got F_VCOL because their (untextured) mesh carries vertex colours
        self.data = None                              # optional DATA section: merged data-object records (see collect_data_objects)
        self.prefabs = []                             # PREF root records: dict(name, file, id, first, count)
        self.pnodes = []                              # PNOD records: (mesh, firstSlot, slots, flags, name, parent, pos, quat, scale, box)
        self.pnmat = []                               # PNMT flat material index list
        self.scene_meshes = set()                     # meshes used by scene nodes (never moved to an external mesh pack)
        self.prefab_meshes = set()                    # meshes first seen through a prefab node
        self.anim = None                              # optional ANIM section: dict(clips=[...], controllers=[...]) (see anim_section)
        self.particles = []                           # optional PART section: ParticleSystem records (see particle_section)
        self.vats, self.vat_bone = [], bytearray()   # optional VATX / VBON sections: asset dicts (see add_vat), bone rows
        self.effects = []                             # optional PEFX section: (name, first particle, count, pool) over template particles (PART_F_TEMPLATE)
        self.anim_owners, self.anim_links = [], []    # optional ANOW section (see anow_section)
        self.bursts = []                              # optional PBRS section: (particle, time, min, max, cycles, interval, probability)
        self.skins = []                               # optional SKIN section: SkinnedMeshRenderer records (see skin_section)
        self.dungeon = None                           # optional DUNG section: DunGen tile / doorway data (see dungeon_section)
        self.terrains = []                            # optional TERR section: Unity Terrain records + heightmap mesh (see terrain_section)
        self.extra = []                               # optional extra sections [(4 char tag, bytes, count)] appended after the standard ones (UTGP of tools/ut2004_pack.py; old loaders skip unknown tags)

    def name(self, s):
        s = (s or "").replace("\n", " ")
        if s not in self._name_ix:
            self._name_ix[s] = len(self.names)
            self.names.append(s)
        return self._name_ix[s]

    def add_vat_texture(self, key, name, w, h, data, half=False):
        """VAT data texture: exact RGBA32 / RGBAHalf bytes, clamp + point + linear, one mip, TEXI_VAT (never DXT / resized)."""
        return self.add_texture(key, lambda: dict(w=int(w), h=int(h), mips=1, flags=2 | 4 | TEXI_LINEAR | TEXI_VAT, fmt=TEXI_FMT_HALF if half else 0, data=bytes(data),
                                                  src_w=int(w), src_h=int(h), capped=False, name=self.name(name)))

    def add_vat(self, name, mesh, material, bake, key=None, material_count=1):
        """VAT asset of a vat_baker.bake_rig result over `mesh` (pack mesh index, vertex order = the bake's) and `material` (MATS index, class 0 / lit: the loader swaps in its VAT template).
        -> asset index. Textures go through add_vat_texture, clips become the clip table, bone format rows go to VBON."""
        m = bake["meta"]
        key = key or name
        fmt = dict(packed=VAT_PACKED, half=VAT_HALF, bone=VAT_BONE)[m["format"]]
        tx = bake["textures"]
        t0 = self.add_vat_texture(("vat", key, 0), name + ".vat0", tx["tex0"]["w"], tx["tex0"]["h"], tx["tex0"]["data"], tx["tex0"]["kind"] == "rgbahalf")
        t1 = self.add_vat_texture(("vat", key, 1), name + ".vat1", tx["tex1"]["w"], tx["tex1"]["h"], tx["tex1"]["data"]) if "tex1" in tx else -1
        first = -1
        if fmt == VAT_BONE:
            first = len(self.vat_bone) // (VBON_W * 4)
            mesh_d = bake["mesh"]
            for ids, ws in zip(mesh_d["uv2"], mesh_d["uv3"]):
                checkpoint()
                self.vat_bone += struct.pack("<8f", *ids, *ws)
        self.vats.append(dict(name=name, mesh=int(mesh), material=int(material), material_count=(int(material_count) if material >= 0 else 0), tex0=t0, tex1=t1, format=fmt, width=m["width"], height=m["height"], rows=m.get("rows_per_frame", 1),
                              frames=m["total_frames"], bone_first=first, bmin=m.get("bounds_min", (0, 0, 0)), bsize=m.get("bounds_size", (1, 1, 1)),
                              clips=[(c["name"], c["start"], c["frames"], c["fps"], c["loop"]) for c in m["clips"]]))
        self.prefab_meshes.add(int(mesh))
        return len(self.vats) - 1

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
        if mesh >= 0:
            self.scene_meshes.add(mesh)
        if lm is not None:
            self.meshes[mesh]["lm"] = True

    def add_skin(self, mesh, name, bones, weights, bindposes, root=-1):
        """SKIN record: mesh index + renderer node path + per-bone hierarchy / bind poses + one 4-influence record per vertex."""
        self.skins.append(dict(mesh=int(mesh), name=name, root=int(root), bones=list(bones), weights=list(weights),
                               bindposes=list(bindposes), flags=0))

    def add_prefab(self, name, file, path_id, first, count):
        """PREF root: a GameObject hierarchy of an asset file (not placed in the scene) that the world can instantiate by name / path id."""
        self.prefabs.append(dict(name=self.name(name), file=self.name(file), id=int(path_id), first=first, count=count))

    def add_prefab_node(self, mesh, mats, name, parent, pos, quat, scale, flags=0, box=None):
        """PNOD record in prefab-local space: parent = absolute PNOD index (-1 = the root), box = (centre xyz, size xyz) or None."""
        idx = len(self.pnodes)
        self.pnodes.append((mesh, len(self.pnmat), len(mats), flags, self.name(name), parent, pos, quat, scale, box))
        self.pnmat.extend(mats)
        if mesh >= 0:
            self.prefab_meshes.add(mesh)
        return idx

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

    def add_terrain(self, rec):
        """TERR record (dict) for one Terrain; layer / height / hole data is written by terrain_section at pack time."""
        self.terrains.append(rec)

    def _sections(self, meta, tex_in_main=None, aud_in_main=None, mani=None, mesh_in_main=None, mesh_part=None):
        """all GUP1 sections. tex_in_main / aud_in_main / mesh_in_main = None means every record carries its data; a set of indices moves
        the remaining TEXD / AUDD / vertex+index bytes to an extra pack (TEXI bit7 / AUDI flag bit0 / MESH flag bit4) while the records
        stay in the main pack. mesh_part maps an external mesh index -> its 0-based mesh part ordinal (MESH word [7] = ordinal + 1)."""
        ext = set() if mesh_in_main is None else set(range(len(self.meshes))) - set(mesh_in_main)
        if ext and mesh_part is None:
            raise UnityGameError("external meshes without mesh part ordinals")
        vpos, vnrm, vuv, vcol, idx = bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
        mesh_w, sub_w = [], []
        v0 = i0 = 0
        tot_v = tot_i = 0
        main_meshes = [i for i in range(len(self.meshes)) if i not in ext]
        any_col = any(self.meshes[i]["col"] for i in main_meshes)
        # a mesh's vertex colours are part of its look: an untextured material on such a mesh must apply them, even when the shader name
        # does not advertise vertex colour (ProBuilder-style meshes, baked tint / alpha tables). Materials with their own texture keep the
        # texture rule (a shader that ignores vertex colours must not suddenly darken a textured surface).
        # scene nodes index NMAT, prefab nodes index PNMT; both feed the same material table.
        for recs, slots in ((self.nodes, self.nmat), (self.pnodes, self.pnmat)):
            checkpoint()
            for rec in recs:
                checkpoint()
                mesh, ms, mc = rec[0], rec[1], rec[2]
                if mesh < 0 or not self.meshes[mesh]["col"]:
                    continue
                for k in range(mc):
                    checkpoint()
                    mat = self.mats[slots[ms + k]]
                    if mat["tex"] < 0 and mat["emtex"] < 0 and not (mat["flags"] & F_VCOL):
                        mat["flags"] |= F_VCOL
                        self.vertex_colour_mats += 1
        any_uv1 = any(self.meshes[i].get("lm") and self.meshes[i].get("uv1") for i in main_meshes)
        vuv1 = bytearray()
        mn, mx = [1e30] * 3, [-1e30] * 3
        for mi, m in enumerate(self.meshes):
            checkpoint()
            vc = len(m["v"])
            use_uv1 = bool(m.get("lm") and m.get("uv1"))
            fl = (1 if m["n"] else 0) | (2 if m["uv"] else 0) | (4 if m["col"] else 0) | (8 if use_uv1 else 0)
            ic = sum(len(t) for t in m["subs"])
            if mi in ext:
                mesh_w += [-1, vc, -1, ic, len(sub_w) // 2, len(m["subs"]), fl | MESH_EXTERNAL, int(mesh_part[mi]) + 1]
            else:
                mesh_w += [v0, vc, i0, ic, len(sub_w) // 2, len(m["subs"]), fl, 0]
                for k in range(vc):
                    checkpoint()
                    vpos += struct.pack("<3f", *m["v"][k])
                    vnrm += struct.pack("<3f", *(m["n"][k] if m["n"] else (0.0, 0.0, 0.0)))
                    vuv += struct.pack("<2f", *(m["uv"][k] if m["uv"] else (0.0, 0.0)))
                    if any_col:
                        vcol += bytes(m["col"][k]) if m["col"] else b"\xff\xff\xff\xff"
                    if any_uv1:
                        vuv1 += struct.pack("<2f", *(m["uv1"][k] if use_uv1 else (0.0, 0.0)))
                for t in m["subs"]:
                    checkpoint()
                    idx += struct.pack("<%di" % len(t), *t)
                v0 += vc
                i0 += ic
            at = 0
            for t in m["subs"]:
                checkpoint()
                sub_w += [at, len(t)]
                at += len(t)
            tot_v += vc
            tot_i += ic
        mats = bytearray()
        for m in self.mats:
            # words 19..23: HDRP Lit extras (normal map index, mask map index, normal scale / metallic / smoothness as f32 bits).
            # They stay 0 for every other class, so older pack layouts are byte-identical there.
            checkpoint()
            if m["cls"] == CLASS_HDRPLIT:
                extras = (m["normal_tex"], m["mask_tex"], _f32bits(m["normal_scale"]), _f32bits(m["metallic"]), _f32bits(m["smoothness"]))
            elif m.get("detail_tex", -1) >= 0:            # optional detail layer of the lit / unlit / cutout families (UT2004): detail texture + 1, f32 UV scale bits
                extras = (m["detail_tex"] + 1, _f32bits(m.get("detail_scale", 8.0)), 0, 0, 0)
            else:
                extras = (0, 0, 0, 0, 0)
            mats += struct.pack("<4i4f3ff4f3i5i", m["tex"], m["emtex"], m["cls"], m["flags"], *m["color"], *m["emis"], m["cutoff"], *m["st"],
                                m["shader"], m["name"], m["queue"], *extras)
        texi, texd_writer = _texture_sections(self.texs, tex_in_main)
        texd = bytes(texd_writer.buf)
        nodes = bytearray()
        for (mesh, ms, mc, fl, nm, pos, q, sc, lm) in self.nodes:
            checkpoint()
            lmi, lst = (lm[0] + 1, lm[1]) if lm is not None and self.meshes[mesh].get("uv1") else (0, (0.0, 0.0, 0.0, 0.0))
            nodes += struct.pack("<6i3f4f3f4f", mesh, ms, mc, fl, nm, lmi, *pos, *q, *sc, *lst)
            for i in range(3):
                checkpoint()
                mn[i], mx[i] = min(mn[i], pos[i]), max(mx[i], pos[i])
        nmat = struct.pack("<%di" % len(self.nmat), *self.nmat)
        boxc = b"".join(struct.pack("<16f", *b) for b in self.boxes)
        caps = b"".join(struct.pack("<16f", *c) for c in self.capsules)
        sphr = b"".join(struct.pack("<16f", *c) for c in self.spheres)
        rbod = b"".join(struct.pack("<5i3f10f6f", *r[:8], *r[8:18], *r[18:24]) for r in self.rigidbodies)
        join = b"".join(struct.pack("<5i35f", *j[:5], *j[5:40]) for j in self.joints)
        lght = b"".join(struct.pack("<16f", *l) for l in self.lights)
        audi, audd = bytearray(), bytearray()
        for i, a in enumerate(self.audio):
            checkpoint()
            if aud_in_main is not None and i not in aud_in_main:
                audi += struct.pack("<8i", a["rate"], 1, len(a["pcm"]) // 4, 0, a["name"], AUDI_EXTERNAL, 0, 0)
                continue
            audi += struct.pack("<8i", a["rate"], 1, len(a["pcm"]) // 4, len(audd), a["name"], 0, 0, 0)
            audd += a["pcm"]
        if not self.nodes:
            mn, mx = [0.0] * 3, [0.0] * 3
        meta = dict(meta)
        meta.update(rev=getattr(self, "revision", REV), bounds=[round(x, 3) for x in mn + mx],
                    counts=dict(nodes=len(self.nodes), meshes=len(self.meshes), materials=len(self.mats), textures=len(self.texs), vertices=tot_v,
                                indices=tot_i, boxes=len(self.boxes), lights=len(self.lights), audio=len(self.audio)))
        if self.prefabs:
            meta["counts"]["prefabs"] = len(self.prefabs)
            meta["counts"]["prefab_nodes"] = len(self.pnodes)
        for k, n in (("lightmaps", len(self.lightmaps)), ("texts", len(self.texts)), ("fonts", len(self.fonts)), ("capsules", len(self.capsules)),
                     ("spheres", len(self.spheres)), ("rigidbodies", len(self.rigidbodies)), ("joints", len(self.joints)), ("mesh_parts", len(set(mesh_part.values())) if ext else 0)):
            checkpoint()
            if n:
                meta["counts"][k] = n
        if self.anim and (self.anim.get("clips") or self.anim.get("controllers")):
            meta["counts"]["animation_clips"] = len(self.anim.get("clips") or ())
            meta["counts"]["animation_tracks"] = sum(len(c.get("tracks") or ()) for c in (self.anim.get("clips") or ()))
            meta["counts"]["animation_controllers"] = len(self.anim.get("controllers") or ())
        if self.particles:
            meta["counts"]["particles"] = len(self.particles)
        if self.skins:
            meta["counts"]["skins"] = len(self.skins)
            meta["counts"]["skin_bones"] = sum(len(s.get("bones") or ()) for s in self.skins)
            meta["counts"]["skin_vertices"] = sum(len(s.get("weights") or ()) for s in self.skins)
        if self.dungeon and (self.dungeon.get("tiles") or ()):
            meta["counts"]["dungeon_tiles"] = len(self.dungeon.get("tiles") or ())
            meta["counts"]["dungeon_doorways"] = sum(len(t.get("doorways") or ()) for t in (self.dungeon.get("tiles") or ()))
            for t in (self.dungeon.get("tiles") or ()):
                checkpoint()
                self.name(t.get("name", ""))
                self.name(t.get("file", ""))
                for dr in (t.get("doorways") or ()):
                    checkpoint()
                    self.name(dr.get("name", ""))
                    sv = dr.get("socket", dr.get("socket_name", ""))
                    self.name(_dung_socket_name_size(sv)[0] if isinstance(sv, dict) else str(sv or ""))
            for so in (self.dungeon.get("sockets") or ()):
                checkpoint()
                self.name(so.get("name", ""))
            for ts in (self.dungeon.get("tilesets") or ()):
                checkpoint()
                self.name(ts.get("name", ""))
                self.name(ts.get("file", ""))
            for fl in (self.dungeon.get("flows") or ()):
                checkpoint()
                self.name(fl.get("name", ""))
                self.name(fl.get("file", ""))
        if self.terrains:
            meta["counts"]["terrains"] = len(self.terrains)
            meta["counts"]["terrain_triangles"] = sum(int(t.get("triangles", 0)) for t in self.terrains)
            meta["counts"]["terrain_vertices"] = sum(int(t.get("vertices", 0)) for t in self.terrains)
            meta["counts"]["terrain_layers"] = sum(len(t.get("layers") or ()) for t in self.terrains)
            meta["counts"]["terrain_trees"] = sum(int(t.get("tree_count", 0)) for t in self.terrains)
            meta["counts"]["terrain_details"] = sum(int(t.get("detail_count", 0)) for t in self.terrains)
        data_bytes = None
        if self.data is not None and PACK_WRITE_REV >= 2:
            data_bytes, dcounts = data_section(self.data, self.name)
            meta["counts"]["data_classes"] = dcounts["classes"]
            meta["counts"]["data_objects"] = dcounts["objects"]
            meta["counts"]["data_fields"] = dcounts["fields"]
        if self.anim:
            for c in (self.anim.get("clips") or ()):
                checkpoint()
                self.name(c.get("name", ""))
                for t in (c.get("tracks") or ()):
                    checkpoint()
                    self.name(t.get("path", ""))
            for c in (self.anim.get("controllers") or ()):
                checkpoint()
                self.name(c.get("name", ""))
                for s in (c.get("states") or ()):
                    checkpoint()
                    self.name(s.get("name", ""))
                for t in (c.get("transitions") or ()):
                    checkpoint()
                    for cond in (t.get("conditions") or ()):
                        checkpoint()
                        self.name(cond.get("param", ""))
                for p in (c.get("params") or ()):
                    checkpoint()
                    self.name(p.get("name", ""))
        if self.particles:
            for p in self.particles:
                checkpoint()
                self.name(p.get("name", ""))
        for e in self.effects:
            checkpoint()
            if isinstance(e[0], str):
                self.name(e[0])
        for a in self.vats:
            checkpoint()
            self.name(a["name"])
            for c in a["clips"]:
                checkpoint()
                self.name(c[0])
        if self.skins:
            for sk in self.skins:
                checkpoint()
                self.name(sk.get("name", ""))
                for b in (sk.get("bones") or ()):
                    checkpoint()
                    self.name(b.get("name", ""))
        if self.terrains:
            for t in self.terrains:
                checkpoint()
                self.name(t.get("name", ""))
        indx = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
        strs = "\n".join(self.names).encode("utf-8")
        secs = [("INDX", indx, len(indx)), ("STRS", strs, len(self.names)), ("MESH", struct.pack("<%di" % len(mesh_w), *mesh_w), len(self.meshes)),
                ("SUBM", struct.pack("<%di" % len(sub_w), *sub_w), len(sub_w) // 2), ("VPOS", vpos, v0), ("VNRM", vnrm, v0), ("VUV0", vuv, v0)]
        if any_col:
            secs.append(("VCOL", vcol, v0))
        if any_uv1:
            secs.append(("VUV1", vuv1, v0))
        secs += [("IDX ", idx, i0), ("MATS", mats, len(self.mats)), ("TEXI", texi, len(self.texs)), ("TEXD", texd, len(texd)), ("NODE", nodes, len(self.nodes)),
                 ("NMAT", nmat, len(self.nmat)), ("BOXC", boxc, len(self.boxes))]
        if self.capsules:
            secs.append(("CAPS", caps, len(self.capsules)))
        if self.spheres:
            secs.append(("SPHR", sphr, len(self.spheres)))
        if self.rigidbodies:
            secs.append(("RBOD", rbod, len(self.rigidbodies)))
        if self.joints:
            secs.append(("JOIN", join, len(self.joints)))
        secs += [("LGHT", lght, len(self.lights)), ("AUDI", audi, len(self.audio)), ("AUDD", audd, len(audd))]
        if self.env is not None and PACK_WRITE_REV >= 2:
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
                checkpoint()
                tx += struct.pack("<2i1f4f2i3f4f3f2f3i", path, text, size, *col, align, fl, *pos, *q, *sc, *rect, font, nm, 0)
            secs.append(("TEXT", bytes(tx), len(self.texts)))
        if self.prof:
            secs.append(("PROF", self.prof, 1))
        if data_bytes is not None and PACK_WRITE_REV >= 2:
            secs.append(("DATA", data_bytes, meta["counts"]["data_fields"]))
        if self.anim and (self.anim.get("clips") or self.anim.get("controllers")):
            ab, acount = anim_section(self.anim, self.name)
            secs.append(("ANIM", ab, acount))
            meta["counts"]["animation_clips"] = len(self.anim.get("clips") or ())
            meta["counts"]["animation_tracks"] = sum(len(c.get("tracks") or ()) for c in (self.anim.get("clips") or ()))
            meta["counts"]["animation_controllers"] = len(self.anim.get("controllers") or ())
        if self.particles:
            pbytes, pcount = particle_section(self.particles, self.name)
            secs.append(("PART", pbytes, pcount))
            meta["counts"]["particles"] = pcount
        if self.anim_owners:
            ob, ocount = anow_section(self.anim_owners, self.anim_links, self.name)
            secs.append(("ANOW", ob, ocount))
            meta["counts"]["animation_owners"] = ocount
        if self.effects:
            eb, ecount = pefx_section([(self.name(e[0]) if isinstance(e[0], str) else e[0], e[1], e[2], e[3]) for e in self.effects])
            secs.append(("PEFX", eb, ecount))
            meta["counts"]["particle_effects"] = ecount
        if self.vats:
            vb, vcount = vatx_section(self.vats, self.name)
            secs.append(("VATX", vb, vcount))
            meta["counts"]["vat_assets"] = vcount
            if self.vat_bone:
                secs.append(("VBON", bytes(self.vat_bone), len(self.vat_bone) // (VBON_W * 4)))
        if self.bursts:
            bb, bcount = pbrs_section(self.bursts)
            secs.append(("PBRS", bb, bcount))
            meta["counts"]["particle_bursts"] = bcount
        if self.skins:
            sbytes, scount = skin_section(self.skins, self.name)
            secs.append(("SKIN", sbytes, scount))
        if self.dungeon and (self.dungeon.get("tiles") or ()):
            dbytes, dcount = dungeon_section(self.dungeon, self.name)
            secs.append(("DUNG", dbytes, dcount))
        if self.terrains:
            secs.append(("TERR", terrain_section(self.terrains, self.name), len(self.terrains)))
        if self.loct:
            secs.append(("LOCT", self.loct, 1))
        if self.prefabs:
            pref = bytearray()
            for p in self.prefabs:
                checkpoint()
                pref += struct.pack("<8i", p["name"], p["first"], p["count"], _i32(p["id"] & 0xFFFFFFFF), _i32((p["id"] >> 32) & 0xFFFFFFFF), p["file"], 0, 0)
            secs.append(("PREF", bytes(pref), len(self.prefabs)))
            pn = bytearray()
            for (mesh, ms, mc, fl, nm, parent, pos, q, sc, box) in self.pnodes:
                checkpoint()
                b = box if box is not None else ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
                pn += struct.pack("<6i10f6f2i", mesh, ms, mc, fl, nm, parent, *pos, *q, *sc, *b[0], *b[1], 0, 0)
            secs.append(("PNOD", bytes(pn), len(self.pnodes)))
            secs.append(("PNMT", struct.pack("<%di" % len(self.pnmat), *self.pnmat), len(self.pnmat)))
        for tag, blob, cnt in self.extra:
            checkpoint()
            secs.append((tag, bytes(blob), cnt))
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
            checkpoint()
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
            checkpoint()
            data = payload[i]
            _check_i32_offset(slice_tag, off, len(data))
            table += struct.pack("<3i", i, off, len(data))
            off += len(data)
        pinf = struct.pack("<4i", 1, kind, len(indices), 0)
        secs = [("PINF", pinf, 1), (slice_tag, bytes(table), len(indices)), (blob_tag, b"".join(payload[i] for i in indices), off)]
        b = write_pack(secs, kind=PART_KIND, limit=MAX_I32)          # the caller checks the real part_limit after building the manifest
        return dict(name=name, kind=PART_KIND_NAMES[kind], size=len(b), sha=hashlib.sha1(b).hexdigest(),
                    count=len(indices), bytes=b)

    def _mesh_part(self, name, indices):
        """one mesh extra pack: MSLC table + per-stream blobs (only the streams a mesh actually has; offset -1 otherwise)."""
        tags = ("MVPS", "MVNM", "MVUV", "MVCL", "MVU1", "MIDX")
        blobs = {t: bytearray() for t in tags}
        table = bytearray()
        for i in indices:
            checkpoint()
            m = self.meshes[i]
            use_uv1 = bool(m.get("lm") and m.get("uv1"))
            stream = {
                "MVPS": b"".join(struct.pack("<3f", *p) for p in m["v"]),
                "MVNM": b"".join(struct.pack("<3f", *n) for n in m["n"]) if m["n"] else b"",
                "MVUV": b"".join(struct.pack("<2f", *uv) for uv in m["uv"]) if m["uv"] else b"",
                "MVCL": b"".join(bytes(c) for c in m["col"]) if m["col"] else b"",
                "MVU1": b"".join(struct.pack("<2f", *uv) for uv in m["uv1"]) if use_uv1 else b"",
                "MIDX": b"".join(struct.pack("<%di" % len(t), *t) for t in m["subs"]),
            }
            offs = []
            for t in tags:
                checkpoint()
                off = len(blobs[t]) if stream[t] else -1
                if off >= 0:
                    _check_i32_offset("mesh part " + t, off, len(stream[t]))
                offs.append(off)
                blobs[t] += stream[t]
            table += struct.pack("<8i", i, *offs, 0)
        pinf = struct.pack("<4i", 1, PART_MESHES, len(indices), 0)
        secs = [("PINF", pinf, 1), ("MSLC", bytes(table), len(indices))] + [(t, bytes(blobs[t]), len(blobs[t])) for t in tags]
        b = write_pack(secs, kind=PART_KIND, limit=MAX_I32)
        return dict(name=name, kind=PART_KIND_NAMES[PART_MESHES], size=len(b), sha=hashlib.sha1(b).hexdigest(),
                    count=len(indices), bytes=b)

    def _mesh_main_size(self, i, any_col, any_uv1):
        """bytes mesh i adds to the MAIN vertex / index streams (normals / uv0 are always present there, zero-filled)."""
        m = self.meshes[i]
        return len(m["v"]) * (32 + (4 if any_col else 0) + (8 if any_uv1 else 0)) + sum(len(t) for t in m["subs"]) * 4

    def _mesh_part_size(self, i):
        """bytes mesh i adds to a mesh part (only the streams it has)."""
        m = self.meshes[i]
        vc = len(m["v"])
        use_uv1 = bool(m.get("lm") and m.get("uv1"))
        return vc * (12 + (12 if m["n"] else 0) + (8 if m["uv"] else 0) + (4 if m["col"] else 0) + (8 if use_uv1 else 0)) + \
            sum(len(t) for t in m["subs"]) * 4

    def build_bundle(self, meta, part_limit=MAX_PART):
        """-> (main pack bytes, [part dict(name, kind, size, sha, count, bytes)]). A pack over part_limit is split: clips go to
        AUDIO pack(s), then the highest mesh indices' geometry goes to MESH pack(s), then the highest texture indices go to texture
        pack(s), until the main pack fits; every file is <= part_limit. No split -> the exact old single-pack bytes.
        A TEXD blob / section may not exceed signed int32 (2 GiB): an uncapped texture set is split into texture parts even when
        part_limit is set higher, and an impossible single slice is refused with a clear error instead of a wrapped offset."""
        part_limit = min(int(part_limit), MAX_I32)
        tex_total = sum(len(t["data"]) for t in self.texs)
        if tex_total <= part_limit:                              # a larger TEXD cannot fit: skip the unsplit probe / 2 GiB allocation
            all_secs = self._sections(meta)
            if _pack_size(all_secs) <= part_limit:
                return write_pack(all_secs, limit=part_limit), []
        reserve = min(64 * 1024, max(1024, part_limit // 16))
        all_tex = list(range(len(self.texs)))
        all_aud = list(range(len(self.audio)))
        all_mesh = list(range(len(self.meshes)))
        aud_sel = set()
        any_col = any(m["col"] for m in self.meshes)
        any_uv1 = any(m.get("lm") and m.get("uv1") for m in self.meshes)
        fixed = _pack_size(self._sections(meta, set(), set(), mesh_in_main=set(), mesh_part={i: 0 for i in all_mesh}))
        if fixed > part_limit - reserve:
            raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap / --part-limit-mb" % (fixed, part_limit))
        # 1. mesh geometry: drop the highest mesh indices first while every texture + clip is already out
        mesh_sel = set(all_mesh)
        mesh_bytes = sum(self._mesh_main_size(i, any_col, any_uv1) for i in all_mesh)
        while mesh_sel and fixed + mesh_bytes > part_limit - reserve:
            checkpoint()
            i = max(mesh_sel)
            mesh_sel.discard(i)
            mesh_bytes -= self._mesh_main_size(i, any_col, any_uv1)
        # 2. textures: keep the highest-quality (lowest index) textures in the main pack as long as it fits
        tex_sel = set(all_tex)
        base = _pack_size(self._sections(meta, set(), set(), mesh_in_main=mesh_sel, mesh_part={i: 0 for i in all_mesh if i not in mesh_sel}))
        data_sum = sum(len(t["data"]) for t in self.texs)
        for i in sorted(all_tex, reverse=True):
            checkpoint()
            if base + data_sum <= part_limit - reserve:
                break
            tex_sel.discard(i)
            data_sum -= len(self.texs[i]["data"])
        while True:
            checkpoint()
            ext_tex = [i for i in all_tex if i not in tex_sel]
            ext_aud = [i for i in all_aud if i not in aud_sel]
            ext_mesh = [i for i in all_mesh if i not in mesh_sel]
            tex_sizes = {i: len(self.texs[i]["data"]) for i in ext_tex}
            aud_sizes = {i: len(self.audio[i]["pcm"]) for i in ext_aud}
            mesh_sizes = {i: self._mesh_part_size(i) for i in ext_mesh}
            parts = []
            pres = min(64 * 1024, max(1024, part_limit // 16))
            for n, group in enumerate(self._slice_groups(ext_tex, tex_sizes, part_limit, pres)):
                checkpoint()
                parts.append(self._part(PART_TEXTURES, "tex-%d" % n, group, "TEXD", "TSLC", [self.texs[i]["data"] for i in all_tex]))
            mesh_groups = self._slice_groups(ext_mesh, mesh_sizes, part_limit, pres)
            mesh_part = {}
            for n, group in enumerate(mesh_groups):
                checkpoint()
                for i in group:
                    checkpoint()
                    mesh_part[i] = n
                parts.append(self._mesh_part("mesh-%d" % n, group))
            for n, group in enumerate(self._slice_groups(ext_aud, aud_sizes, part_limit, pres)):
                checkpoint()
                parts.append(self._part(PART_AUDIO, "audio-%d" % n, group, "APCM", "ASLC", [self.audio[i]["pcm"] for i in all_aud]))
            for p in parts:
                checkpoint()
                if p["size"] > part_limit:
                    raise UnityGameError("part %s %d bytes > %d (string download cap)" % (p["name"], p["size"], part_limit))
            mani = bytearray(struct.pack("<4i", 1, len(parts), 0, 0))
            for p in parts:
                checkpoint()
                mani += struct.pack("<8i", self.name(p["name"]), self.name(p["kind"]), p["size"] & 0xFFFFFFFF, (p["size"] >> 32) & 0xFFFFFFFF,
                                    self.name(p["sha"]), p["count"], 0, 0)
            secs = self._sections(meta, tex_sel, aud_sel, bytes(mani), mesh_sel, mesh_part)
            main = write_pack(secs, limit=MAX_PACK * 4)      # fallback loop below trims textures / meshes until it fits part_limit
            if len(main) <= part_limit:
                return main, parts
            removable = [i for i in all_tex if i in tex_sel]
            if removable:
                tex_sel.discard(max(removable))
                continue
            if mesh_sel:
                mesh_sel.discard(max(mesh_sel))
                continue
            raise UnityGameError("pack %d bytes > %d (string download cap): lower --tex-cap / --part-limit-mb" % (len(main), part_limit))


def make_material(tex=-1, emtex=-1, cls=CLASS_LIT, flags=0, color=(1, 1, 1, 1), emis=(0, 0, 0), cutoff=0.5, st=(1, 1, 0, 0), shader=0, name=0, queue=-1,
                  normal_tex=-1, mask_tex=-1, normal_scale=1.0, metallic=0.0, smoothness=0.5):
    return dict(tex=tex, emtex=emtex, cls=cls, flags=flags, color=tuple(color), emis=tuple(emis), cutoff=cutoff, st=tuple(st), shader=shader, name=name, queue=queue,
                normal_tex=normal_tex, mask_tex=mask_tex, normal_scale=normal_scale, metallic=metallic, smoothness=smoothness)


# ───────────────────────── shared "common pack" (assets used by 2+ scenes) ─────────────────────────
def _common_digest(tag, chunks):
    h = hashlib.sha1()
    h.update(tag)
    for c in chunks:
        checkpoint()
        h.update(c)
    return h.hexdigest()


def texture_content_hash(w, h, mips, flags, data, fmt=0):
    """stable content id of a texture payload: dimensions + sampling / colour-space flags + pixels (never the asset name)."""
    head = struct.pack("<4i", w, h, mips, flags & ~(TEXI_EXTERNAL | TEXI_COMMON))
    return _common_digest(b"TEX1", (head + struct.pack("<i", fmt) if fmt else head, bytes(data)))


def mesh_content_hash(flags, m):
    """stable content id of built geometry: stream presence flags, vertices / normals / UV / colours / UV1 and the submesh split."""
    h = hashlib.sha1()
    h.update(b"MESH1")
    h.update(struct.pack("<2i", flags & (1 | 2 | 4 | 8), len(m["v"])))
    for p in m["v"]:
        checkpoint()
        h.update(struct.pack("<3f", *p))
    for p in (m.get("n") or ()):
        checkpoint()
        h.update(struct.pack("<3f", *p))
    for p in (m.get("uv") or ()):
        checkpoint()
        h.update(struct.pack("<2f", *p))
    for c in (m.get("col") or ()):
        checkpoint()
        h.update(bytes(c))
    for p in (m.get("uv1") or ()):
        checkpoint()
        h.update(struct.pack("<2f", *p))
    for t in m["subs"]:
        checkpoint()
        h.update(struct.pack("<i", len(t)))
        h.update(struct.pack("<%di" % len(t), *t))
    return h.hexdigest()


def audio_content_hash(rate, pcm):
    """stable content id of decoded PCM: sample rate + mono float samples (the clip name is not part of the id)."""
    return _common_digest(b"AUDI1", (struct.pack("<2i", int(rate), len(pcm) // 4), bytes(pcm)))


def _part_bytes(p):
    return p.get("bytes") if isinstance(p, dict) else p


def _scene_assets(sections, parts):
    """collect every texture / mesh / audio payload a scene pack carries (main TEXD / vertex arrays / AUDD or a kind-21 part) and
    give it a content hash. -> {"texture"|"mesh"|"audio": {local index: asset dict}}. Already-common records are rejected: a scene
    pack is deduped once, from a normal export."""
    names = sections["STRS"][0].decode("utf-8").split("\n") if sections["STRS"][1] else []
    parsed = []
    for p in parts:
        checkpoint()
        ps = read_part_pack(_part_bytes(p))
        ver, kind, cnt, _r = struct.unpack("<4i", ps["PINF"][0])
        if ver != 1 or kind not in (PART_AUDIO, PART_TEXTURES, PART_MESHES) or cnt < 0:
            raise UnityGameError("part PINF values")
        parsed.append((ps, kind, cnt))
    tex_slices, aud_slices, mesh_slices = {}, {}, {}
    for pid, (ps, kind, cnt) in enumerate(parsed):
        checkpoint()
        if kind == PART_TEXTURES:
            for g, off, ln in _part_slices(ps, "TSLC"):
                checkpoint()
                tex_slices[g] = (pid, off, ln)
        elif kind == PART_AUDIO:
            for g, off, ln in _part_slices(ps, "ASLC"):
                checkpoint()
                aud_slices[g] = (pid, off, ln)
        else:
            recs = struct.unpack("<%di" % (cnt * MSLC_W), ps["MSLC"][0])
            for j in range(cnt):
                checkpoint()
                mesh_slices[recs[j * MSLC_W]] = (pid, j)
    out = dict(texture={}, mesh={}, audio={})
    # textures
    ti = struct.unpack("<%di" % (sections["TEXI"][1] * TEXI_W), sections["TEXI"][0])
    texd = sections["TEXD"][0]
    for i in range(sections["TEXI"][1]):
        checkpoint()
        w, h, mips, off, fmt, fl, nn, _pad = ti[i * TEXI_W:(i + 1) * TEXI_W]
        if fl & TEXI_COMMON:
            raise UnityGameError("texture %d already common" % i)
        need = tex_bytes(w, h, mips, fmt)
        if fl & TEXI_EXTERNAL:
            if i not in tex_slices:
                raise UnityGameError("texture %d missing part slice" % i)
            pid, poff, pln = tex_slices[i]
            data = parsed[pid][0]["TEXD"][0][poff:poff + pln]
        else:
            data = texd[off:off + need]
        if len(data) != need:
            raise UnityGameError("texture %d payload" % i)
        et = fl & ~TEXI_EXTERNAL
        out["texture"][i] = dict(hash=texture_content_hash(w, h, mips, et, data, fmt), w=w, h=h, mips=mips, flags=et, fmt=fmt,
                                 name=names[nn] if 0 <= nn < len(names) else "", data=bytes(data))
    # audio
    aud = struct.unpack("<%di" % (sections["AUDI"][1] * AUDI_W), sections["AUDI"][0])
    audd = sections["AUDD"][0]
    for i in range(sections["AUDI"][1]):
        checkpoint()
        rate, ch, frames, off, nm, fl, _a, _b = aud[i * AUDI_W:(i + 1) * AUDI_W]
        if fl & AUDI_COMMON:
            raise UnityGameError("audio %d already common" % i)
        need = frames * 4
        if fl & AUDI_EXTERNAL:
            if i not in aud_slices:
                raise UnityGameError("audio %d missing part slice" % i)
            pid, poff, pln = aud_slices[i]
            data = parsed[pid][0]["APCM"][0][poff:poff + pln]
        else:
            data = audd[off:off + need]
        if len(data) != need:
            raise UnityGameError("audio %d payload" % i)
        out["audio"][i] = dict(hash=audio_content_hash(rate, data), rate=rate, frames=frames, pcm=bytes(data),
                               name=names[nm] if 0 <= nm < len(names) else "")
    # meshes
    mesh_recs = struct.unpack("<%di" % (sections["MESH"][1] * MESH_W), sections["MESH"][0])
    subs = struct.unpack("<%di" % (sections["SUBM"][1] * 2), sections["SUBM"][0])
    for i in range(sections["MESH"][1]):
        checkpoint()
        rec = mesh_recs[i * MESH_W:(i + 1) * MESH_W]
        if rec[6] & MESH_COMMON:
            raise UnityGameError("mesh %d already common" % i)
        if rec[6] & MESH_EXTERNAL:
            if i not in mesh_slices:
                raise UnityGameError("mesh %d missing part slice" % i)
            pid, j = mesh_slices[i]
            ps = parsed[pid][0]
            r = struct.unpack_from("<%di" % MSLC_W, ps["MSLC"][0], j * MSLC_W * 4)
            m = _mesh_from_part_streams(ps, r, rec, subs)
        else:
            m = _mesh_from_main_streams(sections, rec, subs, i)
        out["mesh"][i] = dict(hash=mesh_content_hash(rec[6], m), v=m["v"], n=m["n"], uv=m["uv"], col=m["col"], uv1=m["uv1"],
                              subs=m["subs"], flags=rec[6] & ~(MESH_EXTERNAL | MESH_COMMON))
    return out


def _mesh_from_main_streams(sections, rec, subs, index):
    fv, vc, fi, ic, fs, sc, fl, _part = rec
    vpos, vnrm, vuv = sections["VPOS"][0], sections["VNRM"][0], sections["VUV0"][0]
    vcol = sections["VCOL"][0] if "VCOL" in sections else None
    vuv1 = sections["VUV1"][0] if "VUV1" in sections else None
    idxb = sections["IDX "][0]

    def p3(buf, k):
        return struct.unpack_from("<3f", buf, k * 12)

    def p2(buf, k):
        return struct.unpack_from("<2f", buf, k * 8)
    v = [p3(vpos, fv + k) for k in range(vc)]
    n = [p3(vnrm, fv + k) for k in range(vc)] if fl & 1 else None
    uv = [p2(vuv, fv + k) for k in range(vc)] if fl & 2 else None
    col = [bytes(vcol[(fv + k) * 4:(fv + k) * 4 + 4]) for k in range(vc)] if fl & 4 else None
    uv1 = [p2(vuv1, fv + k) for k in range(vc)] if fl & 8 else None
    if (fl & 4 and col is None) or (fl & 8 and uv1 is None):
        raise UnityGameError("mesh %d stream section" % index)
    tris = []
    for k in range(fs, fs + sc):
        checkpoint()
        a, c = subs[k * 2:k * 2 + 2]
        tris.append(list(struct.unpack_from("<%di" % c, idxb, (fi + a) * 4)))
    return dict(v=v, n=n, uv=uv, col=col, uv1=uv1, subs=tris)


def _mesh_from_part_streams(ps, r, rec, subs):
    fv, vc, fi, ic, fs, sc, fl, _part = rec
    g, op, on, ou, oc, ou1, oi, _z = r
    if g < 0:
        raise UnityGameError("mesh part global index")

    def p3(buf, off, k):
        return struct.unpack_from("<3f", buf, off + k * 12)

    def p2(buf, off, k):
        return struct.unpack_from("<2f", buf, off + k * 8)
    vps, vnm, vuv = ps["MVPS"][0], ps["MVNM"][0], ps["MVUV"][0]
    vcl, vu1, midx = ps["MVCL"][0], ps["MVU1"][0], ps["MIDX"][0]
    v = [p3(vps, op, k) for k in range(vc)]
    n = [p3(vnm, on, k) for k in range(vc)] if fl & 1 else None
    uv = [p2(vuv, ou, k) for k in range(vc)] if fl & 2 else None
    col = [bytes(vcl[oc + k * 4:oc + k * 4 + 4]) for k in range(vc)] if fl & 4 else None
    uv1 = [p2(vu1, ou1, k) for k in range(vc)] if fl & 8 else None
    if (fl & 4 and col is None) or (fl & 8 and uv1 is None):
        raise UnityGameError("mesh part stream section")
    tris = []
    for k in range(fs, fs + sc):
        checkpoint()
        a, c = subs[k * 2:k * 2 + 2]
        tris.append(list(struct.unpack_from("<%di" % c, midx, oi + a * 4)))
    return dict(v=v, n=n, uv=uv, col=col, uv1=uv1, subs=tris)


def _shared_common_assets(assets_by_scene):
    """-> {"texture"|"mesh"|"audio": set(content hash)} for every asset that appears in at least two scenes (a scene that uses the
    same payload twice still counts once)."""
    counts = {}
    for assets in assets_by_scene:
        checkpoint()
        for kind in ("texture", "mesh", "audio"):
            checkpoint()
            for h in {a["hash"] for a in assets[kind].values()}:
                checkpoint()
                counts[(kind, h)] = counts.get((kind, h), 0) + 1
    out = {k: set() for k in ("texture", "mesh", "audio")}
    for (kind, h), n in counts.items():
        checkpoint()
        if n >= 2:
            out[kind].add(h)
    return out


def _collect_common_assets(assets_by_scene, shared):
    """one representative asset per shared hash (first scene in export order; deterministic)."""
    out = {k: {} for k in ("texture", "mesh", "audio")}
    for assets in assets_by_scene:
        checkpoint()
        for kind in ("texture", "mesh", "audio"):
            checkpoint()
            for a in assets[kind].values():
                checkpoint()
                if a["hash"] in shared[kind]:
                    out[kind].setdefault(a["hash"], a)
    return out


def _build_common_pack(common_assets, game=""):
    """assemble <game>_common.gup: normal MESH / TEXI / AUDI tables hold one copy of every shared asset, CMNI maps each stable
    content hash to its table index. Deterministic (sorted hashes)."""
    pb = PackBuilder()
    pb.revision = profile_revision(load_profile(game))
    records = []
    for h in sorted(common_assets["texture"]):
        checkpoint()
        a = common_assets["texture"][h]
        pb.add_texture(("common", h), lambda a=a: dict(w=a["w"], h=a["h"], mips=a["mips"], flags=a["flags"], fmt=a.get("fmt", 0),
                                                        name=pb.name(a["name"]), data=a["data"]))
        records.append((COMMON_TEXTURE, pb.tex_keys[("common", h)], h))
    for h in sorted(common_assets["mesh"]):
        checkpoint()
        a = common_assets["mesh"][h]

        def build_mesh(a=a):
            m = dict(v=[tuple(p) for p in a["v"]], n=[tuple(p) for p in (a["n"] or ())] or None,
                     uv=[tuple(p) for p in (a["uv"] or ())] or None, col=[bytes(c) for c in (a["col"] or ())] or None,
                     subs=[list(t) for t in a["subs"]], uv1=[tuple(p) for p in (a["uv1"] or ())] or None)
            if m["uv1"]:
                m["lm"] = True
            return m
        pb.add_mesh(("common", h), build_mesh)
        records.append((COMMON_MESH, pb.mesh_keys[("common", h)], h))
    for h in sorted(common_assets["audio"]):
        checkpoint()
        a = common_assets["audio"][h]
        pb.audio.append(dict(rate=a["rate"], pcm=a["pcm"], name=pb.name(a["name"])))
        records.append((COMMON_AUDIO, len(pb.audio) - 1, h))
    cmni = bytearray()
    for typ, ix, h in records:
        checkpoint()
        cmni += struct.pack("<%di" % CMNI_W, typ, ix, pb.name(h), 0)
    meta = dict(game=game, scene="common", scene_name="common", unity="")
    secs = pb._sections(meta)
    secs.append(("CMNI", bytes(cmni), len(records)))
    data = write_pack(secs, kind=COMMON_KIND, limit=MAX_PACK * 64)   # a common pack is a local shared file; not split by this mode
    return data, dict(textures=len(common_assets["texture"]), meshes=len(common_assets["mesh"]), audio=len(common_assets["audio"]),
                      records=len(records))


def _append_names(sections, strings):
    """append missing STRS entries, keeping every existing index stable. -> (names, {name: index})."""
    b, cnt = sections["STRS"]
    names = b.decode("utf-8").split("\n") if cnt else []
    ix = {s: i for i, s in enumerate(names)}
    for s in strings:
        checkpoint()
        if s not in ix:
            ix[s] = len(names)
            names.append(s)
    sections["STRS"] = ("\n".join(names).encode("utf-8"), len(names))
    return names, ix


def _rebuild_texture_part(ps, shared):
    keep = []
    for g, off, ln in _part_slices(ps, "TSLC"):
        checkpoint()
        if g not in shared:
            keep.append((g, ps["TEXD"][0][off:off + ln]))
    if not keep:
        return None, 0
    table, blob, off = bytearray(), bytearray(), 0
    for g, data in keep:
        checkpoint()
        table += struct.pack("<3i", g, off, len(data))
        blob += data
        off += len(data)
    secs = [("PINF", struct.pack("<4i", 1, PART_TEXTURES, len(keep), 0), 1), ("TSLC", bytes(table), len(keep)), ("TEXD", bytes(blob), len(blob))]
    return write_pack(secs, kind=PART_KIND, limit=MAX_PART * 4), len(keep)


def _rebuild_audio_part(ps, shared):
    keep = []
    for g, off, ln in _part_slices(ps, "ASLC"):
        checkpoint()
        if g not in shared:
            keep.append((g, ps["APCM"][0][off:off + ln]))
    if not keep:
        return None, 0
    table, blob, off = bytearray(), bytearray(), 0
    for g, data in keep:
        checkpoint()
        table += struct.pack("<3i", g, off, len(data))
        blob += data
        off += len(data)
    secs = [("PINF", struct.pack("<4i", 1, PART_AUDIO, len(keep), 0), 1), ("ASLC", bytes(table), len(keep)), ("APCM", bytes(blob), len(blob))]
    return write_pack(secs, kind=PART_KIND, limit=MAX_PART * 4), len(keep)


def _rebuild_mesh_part(ps, shared, mesh_recs):
    tags = ("MVPS", "MVNM", "MVUV", "MVCL", "MVU1", "MIDX")
    cnt = ps["MSLC"][1]
    recs = struct.unpack("<%di" % (cnt * MSLC_W), ps["MSLC"][0])
    keep = []
    for j in range(cnt):
        checkpoint()
        g = recs[j * MSLC_W]
        if g in shared:
            continue
        rec = mesh_recs[g * MESH_W:(g + 1) * MESH_W]
        vc, ic, fl = rec[1], rec[3], rec[6]
        want = {"MVPS": vc * 12, "MVNM": vc * 12 if fl & 1 else 0, "MVUV": vc * 8 if fl & 2 else 0,
                "MVCL": vc * 4 if fl & 4 else 0, "MVU1": vc * 8 if fl & 8 else 0, "MIDX": ic * 4}
        streams = {}
        for k, t in enumerate(tags):
            checkpoint()
            need, off = want[t], recs[j * MSLC_W + 1 + k]
            if need:
                if off < 0 or off + need > len(ps[t][0]):
                    raise UnityGameError("mesh part %d %s range" % (j, t))
                streams[t] = ps[t][0][off:off + need]
            else:
                streams[t] = b""
        keep.append((g, streams))
    if not keep:
        return None, 0
    blobs = {t: bytearray() for t in tags}
    table = bytearray()
    for g, streams in keep:
        checkpoint()
        offs = []
        for t in tags:
            checkpoint()
            offs.append(len(blobs[t]) if streams[t] else -1)
            blobs[t] += streams[t]
        table += struct.pack("<8i", g, *offs, 0)
    secs = [("PINF", struct.pack("<4i", 1, PART_MESHES, len(keep), 0), 1), ("MSLC", bytes(table), len(keep))]
    secs += [(t, bytes(blobs[t]), len(blobs[t])) for t in tags]
    return write_pack(secs, kind=PART_KIND, limit=MAX_PART * 4), len(keep)


def _rebuild_parts(parts, mesh_recs, shared):
    """drop shared assets from every extra pack, renumber mesh part ordinals and rebuild MANI metadata."""
    parsed = []
    for p in parts:
        checkpoint()
        raw = _part_bytes(p)
        ps = read_part_pack(raw)
        ver, kind, cnt, _r = struct.unpack("<4i", ps["PINF"][0])
        name = p.get("name") if isinstance(p, dict) else ("part-%d" % len(parsed))
        parsed.append((ps, kind, cnt, name))
    new_parts, ord_map, mesh_ord = [], {}, 0
    for n, (ps, kind, cnt, name) in enumerate(parsed):
        checkpoint()
        data = None
        count = 0
        if kind == PART_TEXTURES:
            data, count = _rebuild_texture_part(ps, shared["texture"])
            pname = name or "tex-%d" % n
        elif kind == PART_AUDIO:
            data, count = _rebuild_audio_part(ps, shared["audio"])
            pname = name or "audio-%d" % n
        else:
            old = mesh_ord
            mesh_ord += 1
            data, count = _rebuild_mesh_part(ps, shared["mesh"], mesh_recs)
            pname = name or "mesh-%d" % n
            if data is not None:
                ord_map[old] = sum(1 for q in new_parts if q["kind"] == "meshes")
        if data is not None:
            new_parts.append(dict(name=pname, kind=PART_KIND_NAMES[kind], size=len(data), sha=hashlib.sha1(data).hexdigest(),
                                  count=count, bytes=data))
    return new_parts, ord_map


def _rewrite_scene_for_common(sections, parts, assets, shared):
    """scene pack -> (new main bytes, new parts). Shared records keep their index / metadata but lose their payload and get the
    COMMON flag + a CREF content-hash entry; every other record / part is preserved byte-for-byte where it is not shifted."""
    shared_tex = {i for i, a in assets["texture"].items() if a["hash"] in shared["texture"]}
    shared_mesh = {i for i, a in assets["mesh"].items() if a["hash"] in shared["mesh"]}
    shared_audio = {i for i, a in assets["audio"].items() if a["hash"] in shared["audio"]}
    mesh_recs = list(struct.unpack("<%di" % (sections["MESH"][1] * MESH_W), sections["MESH"][0]))
    new_parts, ord_map = _rebuild_parts(parts, mesh_recs, dict(texture=shared_tex, mesh=shared_mesh, audio=shared_audio))
    # textures
    ti = struct.unpack("<%di" % (sections["TEXI"][1] * TEXI_W), sections["TEXI"][0])
    texd = bytearray()
    new_ti = []
    for i in range(sections["TEXI"][1]):
        checkpoint()
        w, h, mips, off, fmt, fl, nn, _pad = ti[i * TEXI_W:(i + 1) * TEXI_W]
        if i in shared_tex:
            new_ti += [w, h, mips, 0, fmt, (fl & ~TEXI_EXTERNAL) | TEXI_COMMON, nn, 0]
        elif fl & TEXI_EXTERNAL:
            new_ti += [w, h, mips, 0, fmt, fl, nn, 0]
        else:
            data = assets["texture"][i]["data"]
            new_ti += [w, h, mips, len(texd), fmt, fl, nn, 0]
            texd += data
    # audio
    aud = struct.unpack("<%di" % (sections["AUDI"][1] * AUDI_W), sections["AUDI"][0])
    audd = bytearray()
    new_aud = []
    for i in range(sections["AUDI"][1]):
        checkpoint()
        rate, ch, frames, off, nm, fl, a0, a1 = aud[i * AUDI_W:(i + 1) * AUDI_W]
        if i in shared_audio:
            new_aud += [rate, ch, frames, 0, nm, (fl & ~AUDI_EXTERNAL) | AUDI_COMMON, a0, a1]
        elif fl & AUDI_EXTERNAL:
            new_aud += [rate, ch, frames, 0, nm, fl, a0, a1]
        else:
            data = assets["audio"][i]["pcm"]
            new_aud += [rate, ch, frames, len(audd), nm, fl, a0, a1]
            audd += data
    # meshes: only remaining internal geometry is copied; external records keep their (renumbered) part ordinal
    internal = [i for i in range(len(mesh_recs) // MESH_W)
                if i not in shared_mesh and not (mesh_recs[i * MESH_W + 6] & MESH_EXTERNAL)]
    any_col = any(mesh_recs[i * MESH_W + 6] & 4 for i in internal)
    any_uv1 = any(mesh_recs[i * MESH_W + 6] & 8 for i in internal)
    vpos, vnrm, vuv, vcol, vuv1, idxb = bytearray(), bytearray(), bytearray(), bytearray(), bytearray(), bytearray()
    new_mesh, v0, i0 = [], 0, 0
    for i in range(len(mesh_recs) // MESH_W):
        checkpoint()
        fv, vc, fi, ic, fs, sc, fl, part = mesh_recs[i * MESH_W:(i + 1) * MESH_W]
        if i in shared_mesh:
            new_mesh += [-1, vc, -1, ic, fs, sc, (fl & ~MESH_EXTERNAL) | MESH_COMMON, 0]
        elif fl & MESH_EXTERNAL:
            np = ord_map.get(part - 1)
            if np is None:
                raise UnityGameError("mesh %d lost its part" % i)
            new_mesh += [-1, vc, -1, ic, fs, sc, fl, np + 1]
        else:
            a = assets["mesh"][i]
            new_mesh += [v0, vc, i0, ic, fs, sc, fl, 0]
            for k in range(vc):
                checkpoint()
                vpos += struct.pack("<3f", *a["v"][k])
                vnrm += struct.pack("<3f", *(a["n"][k] if a["n"] else (0.0, 0.0, 0.0)))
                vuv += struct.pack("<2f", *(a["uv"][k] if a["uv"] else (0.0, 0.0)))
                if any_col:
                    vcol += bytes(a["col"][k]) if a["col"] else b"\xff\xff\xff\xff"
                if any_uv1:
                    vuv1 += struct.pack("<2f", *(a["uv1"][k] if a["uv1"] else (0.0, 0.0)))
            for t in a["subs"]:
                checkpoint()
                idxb += struct.pack("<%di" % len(t), *t)
            v0 += vc
            i0 += ic
    # CREF hashes + new part shas are appended to STRS (no existing string index moves)
    crefs = []
    for typ, idxs, store in ((COMMON_TEXTURE, sorted(shared_tex), assets["texture"]), (COMMON_MESH, sorted(shared_mesh), assets["mesh"]),
                             (COMMON_AUDIO, sorted(shared_audio), assets["audio"])):
        checkpoint()
        for i in idxs:
            checkpoint()
            crefs.append((typ, i, store[i]["hash"]))
    _names, nix = _append_names(sections, [h for _t, _i, h in crefs] + [p["sha"] for p in new_parts] + [p["name"] for p in new_parts] + [p["kind"] for p in new_parts])
    cref = bytearray(struct.pack("<4i", 1, len(crefs), 0, 0))
    for typ, i, h in crefs:
        checkpoint()
        cref += struct.pack("<4i", typ, i, nix[h], 0)
    mani = None
    if new_parts:
        mani = bytearray(struct.pack("<4i", 1, len(new_parts), 0, 0))
        for p in new_parts:
            checkpoint()
            mani += struct.pack("<8i", nix[p["name"]], nix[p["kind"]], p["size"] & 0xFFFFFFFF, (p["size"] >> 32) & 0xFFFFFFFF,
                                nix[p["sha"]], p["count"], 0, 0)
    repl = {
        "MESH": (struct.pack("<%di" % len(new_mesh), *new_mesh), len(new_mesh) // MESH_W),
        "SUBM": sections["SUBM"],
        "VPOS": (bytes(vpos), v0), "VNRM": (bytes(vnrm), v0), "VUV0": (bytes(vuv), v0),
        "IDX ": (bytes(idxb), i0),
        "TEXI": (struct.pack("<%di" % len(new_ti), *new_ti), len(new_ti) // TEXI_W), "TEXD": (bytes(texd), len(texd)),
        "AUDI": (struct.pack("<%di" % len(new_aud), *new_aud), len(new_aud) // AUDI_W), "AUDD": (bytes(audd), len(audd)),
        "STRS": sections["STRS"],
    }
    if any_col:
        repl["VCOL"] = (bytes(vcol), v0)
    if any_uv1:
        repl["VUV1"] = (bytes(vuv1), v0)
    out = []
    for tag, val in sections.items():
        checkpoint()
        if tag in ("CREF", "MANI"):
            continue
        if tag in ("VCOL", "VUV1"):
            if tag in repl:
                out.append((tag, repl[tag][0], repl[tag][1]))
            continue
        rv = repl.get(tag, val)
        out.append((tag, rv[0], rv[1]))
    if crefs:
        out.append(("CREF", bytes(cref), len(crefs)))
    if mani is not None:
        out.append(("MANI", bytes(mani), len(new_parts)))
    main = write_pack(out, limit=MAX_PACK)
    return main, new_parts


def make_material(tex=-1, emtex=-1, cls=CLASS_LIT, flags=0, color=(1, 1, 1, 1), emis=(0, 0, 0), cutoff=0.5, st=(1, 1, 0, 0), shader=0, name=0, queue=-1,
                  normal_tex=-1, mask_tex=-1, normal_scale=1.0, metallic=0.0, smoothness=0.5):
    return dict(tex=tex, emtex=emtex, cls=cls, flags=flags, color=tuple(color), emis=tuple(emis), cutoff=cutoff, st=tuple(st), shader=shader, name=name, queue=queue,
                normal_tex=normal_tex, mask_tex=mask_tex, normal_scale=normal_scale, metallic=metallic, smoothness=smoothness)


# ───────────────────────── built-in primitives (generated, no Unity data) ─────────────────────────
def _orient(v, n, tris):
    """flip every triangle whose (e1 x e2) points against its vertex normals: Unity's front face has cross(e1, e2) along the normal."""
    out = []
    for i in range(0, len(tris), 3):
        checkpoint()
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
            checkpoint()
            base = len(v)
            for (s, t) in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                checkpoint()
                v.append(tuple(0.5 * nr[i] + 0.5 * s * a[i] + 0.5 * t * b[i] for i in range(3)))
                n.append(nr)
                uv.append(((s + 1) / 2, (t + 1) / 2))
            tris += [base, base + 1, base + 2, base, base + 2, base + 3]
    elif kind in ("Quad", "Plane"):
        h = 0.5 if kind == "Quad" else 5.0
        pts = ((-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0)) if kind == "Quad" else ((-h, 0, -h), (h, 0, -h), (h, 0, h), (-h, 0, h))
        nr = (0, 0, -1) if kind == "Quad" else (0, 1, 0)
        for p, u in zip(pts, ((0, 0), (1, 0), (1, 1), (0, 1))):
            checkpoint()
            v.append(p); n.append(nr); uv.append(u)
        tris = [0, 1, 2, 0, 2, 3]
    elif kind in ("Sphere", "Capsule"):
        seg, rings = 16, 8
        half = 0.5 if kind == "Capsule" else 0.0
        for i in range(rings + 1):
            checkpoint()
            a = math.pi * i / rings
            for s in range(seg + 1):
                checkpoint()
                t = 2 * math.pi * s / seg
                nx, ny, nz = math.cos(t) * math.sin(a), math.cos(a), math.sin(t) * math.sin(a)
                v.append((nx * 0.5, ny * 0.5 + (half if i <= rings // 2 else -half), nz * 0.5))
                n.append((nx, ny, nz))
                uv.append((s / seg, 1 - i / rings))
        for i in range(rings):
            checkpoint()
            for s in range(seg):
                checkpoint()
                a, b = i * (seg + 1) + s, (i + 1) * (seg + 1) + s
                tris += [a, a + 1, b, a + 1, b + 1, b]
    elif kind == "Cylinder":
        seg = 16
        for y, ny in ((1.0, 0.0), (-1.0, 0.0)):
            checkpoint()
            for s in range(seg + 1):
                checkpoint()
                t = 2 * math.pi * s / seg
                v.append((math.cos(t) * 0.5, y, math.sin(t) * 0.5)); n.append((math.cos(t), 0.0, math.sin(t))); uv.append((s / seg, 1.0 if y > 0 else 0.0))
        for s in range(seg):
            checkpoint()
            tris += [s, s + 1, seg + 1 + s, s + 1, seg + 2 + s, seg + 1 + s]
        for y, ny in ((1.0, 1.0), (-1.0, -1.0)):
            checkpoint()
            c = len(v)
            v.append((0.0, y, 0.0)); n.append((0.0, ny, 0.0)); uv.append((0.5, 0.5))
            for s in range(seg + 1):
                checkpoint()
                t = 2 * math.pi * s / seg
                v.append((math.cos(t) * 0.5, y, math.sin(t) * 0.5)); n.append((0.0, ny, 0.0)); uv.append((0.5 + 0.5 * math.cos(t), 0.5 + 0.5 * math.sin(t)))
            for s in range(seg):
                checkpoint()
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
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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
        checkpoint()
        dist.append(dist[-1] + math.dist(pts[i], pts[j]))
    total = dist[-1] or 1.0
    v, uv = [], []
    for i, p in enumerate(pts):
        checkpoint()
        o = offs[i]
        u = dist[i] / total if i < len(dist) else 1.0
        v.append((p[0] + o[0], p[1] + o[1], p[2] + o[2])); uv.append((u, 1.0))
        v.append((p[0] - o[0], p[1] - o[1], p[2] - o[2])); uv.append((u, 0.0))
    tris = []
    for (i, j) in segs:
        checkpoint()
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


def _assembly_stem(name):
    """'ADVR.dll' / 'Managed/ADVR.dll' -> 'ADVR' (the m_AssemblyName MonoScript stores)."""
    n = os.path.basename(str(name or "").strip())
    return n[:-4] if n.lower().endswith(".dll") else n


def is_engine_assembly(name):
    """True for Unity / .NET / Mono framework assemblies. Rule based on the assembly name, not a game-name list."""
    n = _assembly_stem(name)
    low = n.lower()
    if not n:
        return True
    if low.startswith(ENGINE_ASSEMBLY_PREFIXES):
        return True
    return low in ENGINE_ASSEMBLY_NAMES or low.startswith(ENGINE_ASSEMBLY_DOTTED) or low.startswith(("i18n.", "nunit.", "boo.", "novell."))


def game_assemblies(data_dir, profile=None):
    """Assembly stems of the game's own scripts: ScriptingAssemblies.json names + Managed/*.dll minus the engine / .NET / Mono assemblies.
    A profile may pin the list with `game_assemblies` (per-game fact; the generic rule is the default). Deterministic (sorted)."""
    pinned = (profile or {}).get("game_assemblies") if isinstance(profile, dict) else None
    if pinned is not None:
        return tuple(sorted({_assembly_stem(n) for n in pinned if _assembly_stem(n)}))
    names = set()
    p = os.path.join(data_dir, "ScriptingAssemblies.json")
    try:
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
        names.update(_assembly_stem(n) for n in doc.get("names", ()))
    except (OSError, ValueError):
        pass
    try:
        names.update(_assembly_stem(f) for f in os.listdir(os.path.join(data_dir, "Managed")) if f.lower().endswith(".dll"))
    except OSError:
        pass
    out = tuple(sorted({n for n in names if n and not is_engine_assembly(n)}))
    return out or FALLBACK_GAME_ASSEMBLIES


def data_files(data_dir):
    """file names of the Unity data folder that can hold serialized data (levelN, *.assets, globalgamemanagers, resources)."""
    out = []
    for f in sorted(os.listdir(data_dir)):
        checkpoint()
        p = os.path.join(data_dir, f)
        if os.path.isfile(p) and (f.startswith("level") and f[5:].isdigit() or f.endswith(".assets") or f in ("globalgamemanagers", "unity default resources")):
            out.append(f)
    return out


# A plain Unity AssetBundle / Addressables bundle starts with one of these container signatures.
BUNDLE_MAGIC = (b"UnityFS", b"UnityWeb", b"UnityRaw", b"UnityArchive")


def is_asset_bundle(path):
    """True when `path` starts with a plain Unity bundle signature (not an Addressables catalog / settings JSON)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return False
    return head.startswith(BUNDLE_MAGIC)


# ───────────────────────── Addressables catalogs (catalog.json / catalog.bin / content_state) ─────────────────────────
# A shipped Addressables build usually carries a catalog next to its bundles (<data>/StreamingAssets/aa). The catalog is
# the only place that says which address (a prefab, scene, texture, ...) lives in which bundle. Reading it gives the
# bundle-backed part of a game an address -> bundle -> object mapping (Subnautica: 5,470 bundles / 4.69 GB, only 250
# GameObjects in the serialized player data). Both the JSON catalog (Addressables 1.x `m_*DataString` blobs) and the
# binary catalog (BinaryStorageBuffer, magic 0x0de38942) are read here with the stdlib only.
CATALOG_RE = re.compile(r"^catalog(?:_[0-9a-f]{8,})?\.(?:json|bin)$", re.I)
CONTENT_STATE_RE = re.compile(r"^(?:addressables_)?content_state(?:\.(?:bin|json))?$", re.I)
_BINARY_CATALOG_MAGIC = (0x0DE38942, 0x4289E30D)


def _read_7bit(data, pos):
    """BinaryFormatter 7-bit encoded int at `pos` -> (value, next_pos)."""
    value = shift = 0
    while pos < len(data) and shift < 35:
        checkpoint()
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7
    return None, pos


def _binary_formatter_strings(data):
    """strings of a .NET BinaryFormatter stream (addressables_content_state.bin) -> [str].

    Addressables serializes its content state with BinaryFormatter. Parsing the complete object graph would need the
    editor assemblies; the bundle ids this reader cares about are BinaryObjectString records (0x06) / BinaryLibrary
    names (0x0C), so read those length-prefixed UTF-8 strings directly. Unknown records are skipped byte by byte."""
    out, seen = [], set()
    i = 0
    while i < len(data) - 5:
        checkpoint()
        rec = data[i]
        if rec in (0x06, 0x0C):
            n, j = _read_7bit(data, i + 5)          # 4-byte object / library id, then the string length
            if n and 0 < n <= min(4096, len(data) - j):
                chunk = data[j:j + n]
                try:
                    s = chunk.decode("utf-8")
                except UnicodeDecodeError:
                    s = ""
                if s and s not in seen and all(c >= " " or c in "\t\r\n" for c in s):
                    seen.add(s)
                    out.append(s)
                if s:
                    i = j + n
                    continue
        i += 1
    return out


def _catalog_obj(raw, off):
    """one SerializationUtilities object (Addressables JSON key / extra-data blob) -> value.

    Types 0-7 are AsciiString, UnicodeString, UInt16, UInt32, Int32, Hash128, Type, JsonObject. JSON objects are kept as
    dicts when parseable; Hash128 is returned as its 32-char hex text."""
    if raw is None or off is None or off < 0 or off >= len(raw):
        return None
    t = raw[off]
    off += 1
    try:
        if t in (0, 1):
            n = struct.unpack_from("<i", raw, off)[0]
            if n < 0 or off + 4 + n > len(raw):
                return None
            b = raw[off + 4:off + 4 + n]
            return b.decode("ascii" if t == 0 else "utf-16le", "replace")
        if t == 2:
            return struct.unpack_from("<H", raw, off)[0]
        if t == 3:
            return struct.unpack_from("<I", raw, off)[0]
        if t == 4:
            return struct.unpack_from("<i", raw, off)[0]
        if t == 5:
            n = raw[off]
            return raw[off + 1:off + 1 + n].decode("ascii", "replace")
        if t == 6:
            n = raw[off]
            return raw[off + 1:off + 1 + n].decode("ascii", "replace")
        if t == 7:
            an = raw[off]
            off += 1
            assembly = raw[off:off + an].decode("ascii", "replace")
            off += an
            cn = raw[off]
            off += 1
            cls = raw[off:off + cn].decode("ascii", "replace")
            off += cn
            n = struct.unpack_from("<i", raw, off)[0]
            off += 4
            text = raw[off:off + n].decode("utf-16le", "replace")
            try:
                val = json.loads(text)
            except ValueError:
                val = text
            return dict(assembly=assembly, class_name=cls, value=val)
    except (struct.error, IndexError):
        return None
    return None


def _json_catalog(raw):
    """Addressables JSON catalog -> {locator_id, build_result_hash, keys: {address: [location]}, ...}.

    m_KeyDataString / m_BucketDataString / m_EntryDataString / m_ExtraDataString are base64 blobs in the 1.x format;
    the very old `m_Keys` array plus the entry table is accepted as a fallback. `m_InternalIdPrefixes` is expanded the
    same way the runtime does (first '#' split; a '#' already present in a path is kept)."""
    doc = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict):
        raise ValueError("catalog is not a JSON object")
    if not any(k in doc for k in ("m_KeyDataString", "m_BucketDataString", "m_EntryDataString", "m_Keys", "m_InternalIds", "m_LocatorId")):
        raise ValueError("not an Addressables catalog JSON object")
    internal_ids = [str(v) for v in (doc.get("m_InternalIds") or [])]
    providers = [str(v) for v in (doc.get("m_ProviderIds") or [])]
    rtypes = doc.get("m_resourceTypes") or []
    prefixes = [str(v) for v in (doc.get("m_InternalIdPrefixes") or [])]

    def resource_type(i):
        if not (0 <= i < len(rtypes)) or not isinstance(rtypes[i], dict):
            return ""
        return str(rtypes[i].get("m_ClassName") or "")

    keys, buckets = [], []
    try:
        kd = base64.b64decode(doc.get("m_KeyDataString") or "")
        bd = base64.b64decode(doc.get("m_BucketDataString") or "")
        ed = base64.b64decode(doc.get("m_EntryDataString") or "")
        xd = base64.b64decode(doc.get("m_ExtraDataString") or "")
    except (ValueError, TypeError) as e:
        raise ValueError("catalog base64 data: %s" % e)
    if bd:
        n = struct.unpack_from("<i", bd, 0)[0]
        bi = 4
        for _ in range(n):
            checkpoint()
            off = struct.unpack_from("<i", bd, bi)[0]
            bi += 4
            ec = struct.unpack_from("<i", bd, bi)[0]
            bi += 4
            ents = list(struct.unpack_from("<%di" % ec, bd, bi))
            bi += 4 * ec
            buckets.append((off, ents))
    if kd:
        for off, _ents in buckets:
            checkpoint()
            keys.append(_catalog_obj(kd, off))
    if not buckets and doc.get("m_Keys"):
        keys = list(doc.get("m_Keys") or [])
        buckets = [(-1, []) for _ in keys]
    if not ed:
        return dict(locator_id=str(doc.get("m_LocatorId") or ""), build_result_hash=str(doc.get("m_BuildResultHash") or ""),
                    format="json", keys={}, locations=[], provider_ids=providers, resource_types=[resource_type(i) for i in range(len(rtypes))],
                    internal_ids=internal_ids, key_count=len(keys), entry_count=0)

    entry_count = struct.unpack_from("<i", ed, 0)[0]
    raw_entries = []
    for i in range(entry_count):
        checkpoint()
        ii, pi, di, _dh, xi, ki, ti = struct.unpack_from("<7i", ed, 4 + i * 28)
        raw_entries.append((ii, pi, di, xi, ki, ti))
    # buckets are key index -> entry indexes; build locations first so dependency keys can point at them.
    locations = []
    for i, (ii, pi, di, xi, ki, ti) in enumerate(raw_entries):
        checkpoint()
        internal_id = internal_ids[ii] if 0 <= ii < len(internal_ids) else ""
        if prefixes and "#" in internal_id:
            pre, rest = internal_id.split("#", 1)
            if pre.isdigit() and int(pre) < len(prefixes):
                internal_id = prefixes[int(pre)] + rest
        data = _catalog_obj(xd, xi) if xi >= 0 else None
        locations.append(dict(internal_id=internal_id, provider=providers[pi] if 0 <= pi < len(providers) else "",
                              resource_type=resource_type(ti), primary_key=str(keys[ki]) if 0 <= ki < len(keys) else "",
                              data=data, dependency_key=di, dependencies=[], entry=i))
    by_key = {}
    for ki, (_off, ents) in enumerate(buckets):
        checkpoint()
        if ki < len(keys):
            by_key[str(keys[ki])] = [locations[j] for j in ents if 0 <= j < len(locations)]
    if doc.get("m_Keys"):                       # pre-bucket catalogs: the primary key is the only bucket we know
        for loc in locations:
            checkpoint()
            bucket = by_key.get(loc["primary_key"])
            if bucket is not None and all(x is not loc for x in bucket):
                bucket.append(loc)
    for loc in locations:
        checkpoint()
        di = loc.pop("dependency_key", -1)
        if 0 <= di < len(keys):
            loc["dependencies"] = by_key.get(str(keys[di]), [])
    keymap = {}
    for ki, (_off, ents) in enumerate(buckets):
        checkpoint()
        if ki < len(keys):
            keymap[str(keys[ki])] = [locations[j] for j in ents if 0 <= j < len(locations)]
    return dict(locator_id=str(doc.get("m_LocatorId") or ""), build_result_hash=str(doc.get("m_BuildResultHash") or ""),
                format="json", keys=keymap, locations=locations,
                provider_ids=providers, resource_types=[resource_type(i) for i in range(len(rtypes))],
                internal_ids=internal_ids, key_count=len(keys), entry_count=entry_count)


class _BinaryCatalogReader:
    """reader for the Addressables BinaryStorageBuffer catalog (magic 0x0de38942; versions 1-3).

    Offsets are byte positions; strings can be ASCII / UTF-16, basic or dynamic (a linked list of path parts joined by
    the separator stored in a string object). The implementation mirrors Runtime/Utility/SerializationUtilities.cs and
    the ContentCatalogData / ResourceLocation read paths of com.unity.addressables."""

    def __init__(self, raw):
        self.raw, self.pos, self.version = raw, 0, 1
        self.cache = {}

    def _need(self, n):
        if self.pos < 0 or self.pos + n > len(self.raw):
            raise ValueError("binary catalog: offset %d past end" % self.pos)

    def i32(self):
        self._need(4)
        v = struct.unpack_from("<i", self.raw, self.pos)[0]
        self.pos += 4
        return v

    def u32(self):
        self._need(4)
        v = struct.unpack_from("<I", self.raw, self.pos)[0]
        self.pos += 4
        return v

    def byte(self):
        self._need(1)
        v = self.raw[self.pos]
        self.pos += 1
        return v

    def _basic_string(self, off, unicode):
        self.pos = off - 4
        n = self.i32()
        self._need(max(0, n))
        b = self.raw[self.pos:self.pos + n]
        self.pos += n
        return b.decode("utf-16le" if unicode else "ascii", "replace")

    def string(self, enc, sep="\0"):
        if enc == 0xFFFFFFFF:
            return None
        if enc in self.cache:
            return self.cache[enc]
        unicode = bool(enc & 0x80000000)
        dynamic = bool(enc & 0x40000000) and sep != "\0"
        off = enc & 0x3FFFFFFF
        if not dynamic:
            val = self._basic_string(off, unicode)
        else:
            self.pos = off
            parts = []
            while True:
                checkpoint()
                part_off = self.u32()
                next_off = self.u32()
                parts.append(self.string(part_off, "\0"))
                if next_off == 0xFFFFFFFF:
                    break
                self.pos = next_off
            val = parts[0] if len(parts) == 1 else (sep.join(reversed(parts)) if self.version > 1 else sep.join(parts))
        self.cache[enc] = val
        return val

    def offsets(self, enc):
        if enc == 0xFFFFFFFF:
            return []
        if enc in self.cache:
            return self.cache[enc]
        self.pos = enc - 4
        n = self.i32()
        if n < 0 or n % 4:
            raise ValueError("binary catalog: bad offset array")
        self._need(n)
        vals = list(struct.unpack_from("<%dI" % (n // 4), self.raw, self.pos))
        self.pos += n
        self.cache[enc] = vals
        return vals

    def string_object(self, off, sep):
        """string object: [uint stringOffset][byte separator] at `off`."""
        if off == 0xFFFFFFFF:
            return None
        self.pos = off
        string_off = self.u32()
        ch = self.byte()
        return self.string(string_off, chr(ch) if ch else "\0")

    def serialized_type(self, off):
        self.pos = off
        a, c = self.u32(), self.u32()
        return self.string(a, "."), self.string(c, ".")

    def object(self, off):
        """SerializedObjectDecoder.DecodeV2 -> python value (str/int/bool/hash/AssetBundleRequestOptions dict)."""
        if off == 0xFFFFFFFF:
            return None
        self.pos = off
        type_off, obj_off = self.u32(), self.u32()
        assembly, cls = self.serialized_type(type_off)
        is_default = obj_off == 0xFFFFFFFF
        if cls == "System.String":
            return None if is_default else self.string_object(obj_off, "\0")
        if cls == "System.Int32":
            if is_default:
                return 0
            self.pos = obj_off
            return self.i32()
        if cls == "System.Int64":
            if is_default:
                return 0
            self._need(8)
            return struct.unpack_from("<q", self.raw, obj_off)[0]
        if cls == "System.Boolean":
            return False if is_default else bool(self.raw[obj_off])
        if cls == "UnityEngine.Hash128":
            if is_default:
                return None
            self._need(16)
            return self.raw[obj_off:obj_off + 16].hex()
        if cls and cls.endswith("AssetBundleRequestOptions"):
            if is_default:
                return None
            self.pos = obj_off
            hash_off, name_off, crc, size = self.u32(), self.u32(), self.u32(), self.u32()
            # commonInfo offset follows; only bundle name / size / hash are needed here.
            return dict(hash=self.raw[hash_off:hash_off + 16].hex() if hash_off != 0xFFFFFFFF else "",
                        bundle=self.string(name_off, "_"), crc=crc, size=size)
        return dict(assembly=assembly, class_name=cls)

    def location(self, off):
        if off == 0xFFFFFFFF:
            return None
        if off in self.cache and isinstance(self.cache[off], dict):
            return self.cache[off]
        self.pos = off
        pk, ii, pi, deps, dh, data, typ = self.u32(), self.u32(), self.u32(), self.u32(), self.i32(), self.u32(), self.u32()
        assembly, cls = self.serialized_type(typ)
        loc = dict(internal_id=self.string(ii, "/"), provider=self.string(pi, "."),
                   resource_type=cls or "", primary_key=self.string(pk, "/"), data=self.object(data),
                   dependency_hash=dh, dependencies=[], assembly=assembly)
        self.cache[off] = loc
        loc["dependencies"] = [self.location(o) for o in self.offsets(deps)]
        return loc


def _binary_catalog(raw):
    """Addressables binary catalog -> same shape as `_json_catalog`."""
    if len(raw) < 24:
        raise ValueError("binary catalog: too small")
    r = _BinaryCatalogReader(raw)
    magic, version = r.i32(), r.i32()
    if magic not in _BINARY_CATALOG_MAGIC:
        raise ValueError("binary catalog: bad magic")
    if not 1 <= version <= 3:
        raise ValueError("binary catalog: unsupported version %d" % version)
    r.version = version
    keys_off, id_off = r.u32(), r.u32()
    r.u32()                                      # instance provider
    r.u32()                                      # scene provider
    r.u32()                                      # resource provider array
    build_off = 0xFFFFFFFF if version == 1 and keys_off == 0x20 else r.u32()
    locator = r.string(id_off)
    build = r.string(build_off)
    offsets = r.offsets(keys_off)
    keymap, locations, seen = {}, [], set()
    for i in range(0, len(offsets) - 1, 2):
        checkpoint()
        key = r.object(offsets[i])
        locs = [r.location(o) for o in r.offsets(offsets[i + 1])]

        def walk(loc):
            if id(loc) in seen:
                return
            seen.add(id(loc))
            locations.append(loc)
            for d in loc.get("dependencies") or ():
                checkpoint()
                walk(d)
        for loc in locs:
            checkpoint()
            walk(loc)
        keymap[str(key)] = locs
    providers, rtypes = [], []
    for loc in locations:
        checkpoint()
        if loc["provider"] and loc["provider"] not in providers:
            providers.append(loc["provider"])
        if loc["resource_type"] and loc["resource_type"] not in rtypes:
            rtypes.append(loc["resource_type"])
    return dict(locator_id=locator or "", build_result_hash=build or "", format="binary", keys=keymap, locations=locations,
                provider_ids=providers, resource_types=rtypes, internal_ids=[loc["internal_id"] for loc in locations],
                key_count=len(keymap), entry_count=len(locations))


def read_addressables_catalog(path):
    """read one Addressables catalog.json / catalog.bin -> {format, locator_id, keys, locations, ...}.

    `keys` maps an address (always str) to the resource locations registered for it; a location has internal_id,
    provider, resource_type, data (AssetBundleRequestOptions for bundles), dependencies and primary_key."""
    with open(path, "rb") as fh:
        raw = fh.read()
    stripped = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"{"):
        return _json_catalog(stripped)
    if raw[:4] and struct.unpack_from("<I", raw, 0)[0] in _BINARY_CATALOG_MAGIC:
        return _binary_catalog(raw)
    raise ValueError("not an Addressables catalog: %s" % os.path.basename(path))


def _addressables_files(data_dir, pattern):
    """catalog / content-state files under <data>/StreamingAssets -> sorted data-dir-relative paths."""
    root = os.path.join(data_dir, "StreamingAssets")
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        checkpoint()
        dirnames.sort()
        for f in sorted(filenames):
            checkpoint()
            if pattern.match(f):
                out.append(os.path.relpath(os.path.join(dirpath, f), data_dir).replace(os.sep, "/"))
    return sorted(out)


def addressables_catalog_files(data_dir):
    """catalog.json / catalog.bin files of an install -> sorted data-dir-relative paths."""
    return _addressables_files(data_dir, CATALOG_RE)


def addressables_content_state_files(data_dir):
    """addressables_content_state.bin / content_state.json files -> sorted data-dir-relative paths."""
    return _addressables_files(data_dir, CONTENT_STATE_RE)


def _streaming_file_index(data_dir):
    """every file under StreamingAssets -> {lower basename: [data-dir-relative path]} (bundle path resolution)."""
    root = os.path.join(data_dir, "StreamingAssets")
    idx = {}
    if not os.path.isdir(root):
        return idx
    for dirpath, dirnames, filenames in os.walk(root):
        checkpoint()
        dirnames.sort()
        for f in filenames:
            checkpoint()
            rel = os.path.relpath(os.path.join(dirpath, f), data_dir).replace(os.sep, "/")
            idx.setdefault(f.lower(), []).append(rel)
    for v in idx.values():
        checkpoint()
        v.sort()
    return idx


def _resolve_bundle_file(data_dir, catalog_rel, internal_id, bundle_name, index):
    """catalog bundle reference -> existing data-dir-relative bundle file ('' when it is not installed)."""
    def clean(s):
        s = re.sub(r"\{[^}]*\}", "", str(s or "")).replace("\\", "/").strip()
        return s.lstrip("/")
    cands = []
    for s in (internal_id, bundle_name):
        checkpoint()
        c = clean(s)
        if c:
            cands.append(c)
    bases = [data_dir, os.path.join(data_dir, "StreamingAssets")]
    if catalog_rel:
        cd = os.path.dirname(os.path.join(data_dir, catalog_rel))
        bases += [cd, os.path.dirname(cd), os.path.join(cd, "..")]
    for c in cands:
        checkpoint()
        for base in bases:
            checkpoint()
            p = os.path.normpath(os.path.join(base, c))
            if os.path.isfile(p):
                return os.path.relpath(p, data_dir).replace(os.sep, "/")
    for c in cands:
        checkpoint()
        key = c.rsplit("/", 1)[-1].lower()
        for k in (key, key + ".bundle"):
            checkpoint()
            hits = index.get(k) or []
            if len(hits) == 1:
                return hits[0]
            if hits:
                # prefer the candidate whose tail matches the catalog path (platform sub-folder)
                tail = c.lower().replace("\\", "/")
                for hit in hits:
                    checkpoint()
                    if hit.lower().endswith(tail):
                        return hit
                return hits[0]
    return ""


def _is_bundle_location(loc):
    """an Addressables location that is itself an AssetBundle (its internal id is the bundle path)."""
    provider = str(loc.get("provider") or "")
    rtype = str(loc.get("resource_type") or "")
    return provider.endswith("AssetBundleProvider") or rtype.endswith("IAssetBundleResource")


def _bundle_locations(loc, seen=None):
    """all AssetBundle locations reachable through a resource location's dependencies (direct bundle first)."""
    seen = seen if seen is not None else set()
    if id(loc) in seen:
        return []
    seen.add(id(loc))
    if _is_bundle_location(loc):
        return [loc]
    out = []
    for d in loc.get("dependencies") or ():
        checkpoint()
        out.extend(_bundle_locations(d, seen))
    return out


def _bundle_id(loc):
    return str(loc.get("internal_id") or "")


def _bundle_name(loc):
    data = loc.get("data")
    if not isinstance(data, dict):
        return ""
    if data.get("bundle"):
        return str(data.get("bundle") or "")
    value = data.get("value")
    if isinstance(value, dict):
        return str(value.get("m_BundleName") or value.get("bundleName") or "")
    return ""


def _content_state_bundles(path):
    """content_state -> {'format', 'bundle_ids'} (BinaryFormatter bundle ids or JSON string values)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{"):
        try:
            doc = json.loads(raw.decode("utf-8-sig"))
        except ValueError as e:
            raise ValueError("content state JSON: %s" % e)
        strings = []

        def walk(v):
            if isinstance(v, str):
                strings.append(v)
            elif isinstance(v, dict):
                for x in v.values():
                    checkpoint()
                    walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    checkpoint()
                    walk(x)
        walk(doc)
        fmt = "json"
    else:
        strings = _binary_formatter_strings(raw)
        fmt = "binary"
    out = []
    for s in strings:
        checkpoint()
        low = s.lower().replace("\\", "/")
        if ".bundle" in low or ".unity3d" in low or ".assetbundle" in low or (("/standalone" in low or "/aa/" in low) and "/" in low):
            out.append(s)
    return dict(format=fmt, bundle_ids=sorted(set(out)))


def addressables_data(data_dir):
    """read-only addressables map of an install -> {catalogs, content_state, addresses, bundles, ...}.

    Every catalog key (address) is resolved through its resource locations / dependencies to the bundle file(s) that
    are actually installed. `addresses` is [{address, bundles, bundle_refs, provider, resource_type}], `bundle_refs`
    maps an unresolved/raw bundle id to {file, bundle_name, addresses}, and `bundles` is the sorted set of installed
    bundle files referenced by a catalog or a content state. No Unity serialized file is opened here."""
    catalogs, states, addresses = [], [], {}
    bundle_refs = {}
    index = None
    resolved_cache = {}

    def resolve(rel, internal_id, bundle_name):
        key = (rel, internal_id or "", bundle_name or "")
        if key not in resolved_cache:
            idx = index if index is not None else _streaming_file_index(data_dir)
            resolved_cache[key] = _resolve_bundle_file(data_dir, rel, internal_id, bundle_name, idx)
        return resolved_cache[key]

    def ref(internal_id, bundle_name, rel, address=None, source=""):
        key = internal_id or rel or bundle_name
        if not key:
            return ""
        rec = bundle_refs.setdefault(key, dict(file="", bundle_name=bundle_name or "", addresses=[], sources=[]))
        if rel:
            rec["file"] = rel
        if source and source not in rec["sources"]:
            rec["sources"].append(source)
        if address:
            rec["addresses"].append(address)
        return key

    for rel in addressables_catalog_files(data_dir):
        checkpoint()
        entry = dict(file=rel, format="", locator_id="", build_result_hash="", address_count=0, bundle_count=0,
                     resolved_bundles=0, unresolved_bundles=0, error="")
        try:
            cat = read_addressables_catalog(os.path.join(data_dir, rel))
        except (OSError, ValueError, struct.error) as e:
            entry["error"] = str(e)[:160]
            catalogs.append(entry)
            continue
        if index is None:
            index = _streaming_file_index(data_dir)
        entry.update(format=cat["format"], locator_id=cat.get("locator_id", ""), build_result_hash=cat.get("build_result_hash", ""),
                     address_count=cat.get("key_count", len(cat.get("keys") or {})), bundle_count=0)
        cat_bundle_ids = set()
        for address, locs in (cat.get("keys") or {}).items():
            checkpoint()
            svc = dict(bundles=[], bundle_refs=[], provider="", resource_type="")
            svc_seen = set()
            for loc in locs or ():
                checkpoint()
                if not svc["provider"]:
                    svc["provider"] = str(loc.get("provider") or "")
                    svc["resource_type"] = str(loc.get("resource_type") or "")
                for bl in _bundle_locations(loc):
                    checkpoint()
                    bid = _bundle_id(bl)
                    bname = _bundle_name(bl)
                    if not bid and not bname:
                        continue
                    key = bid or bname
                    cat_bundle_ids.add(key)
                    resolved = resolve(rel, bid, bname)
                    if key not in svc_seen:
                        svc_seen.add(key)
                        ref(key, bname, resolved, str(address), rel)
                    if resolved and resolved not in svc["bundles"]:
                        svc["bundles"].append(resolved)
                    if key not in svc["bundle_refs"]:
                        svc["bundle_refs"].append(key)
            rec = addresses.setdefault(str(address), dict(address=str(address), bundles=[], bundle_refs=[], provider="",
                                                           resource_type=""))
            for b in svc["bundles"]:
                checkpoint()
                if b not in rec["bundles"]:
                    rec["bundles"].append(b)
            for b in svc["bundle_refs"]:
                checkpoint()
                if b not in rec["bundle_refs"]:
                    rec["bundle_refs"].append(b)
            if svc["provider"] and not rec["provider"]:
                rec["provider"] = svc["provider"]
                rec["resource_type"] = svc["resource_type"]
        entry["bundle_count"] = len(cat_bundle_ids)
        entry["resolved_bundles"] = sum(1 for bid in cat_bundle_ids if bundle_refs.get(bid, {}).get("file"))
        entry["unresolved_bundles"] = entry["bundle_count"] - entry["resolved_bundles"]
        catalogs.append(entry)

    for rel in addressables_content_state_files(data_dir):
        checkpoint()
        entry = dict(file=rel, format="", bundle_count=0, resolved_bundles=0, error="")
        try:
            st = _content_state_bundles(os.path.join(data_dir, rel))
        except (OSError, ValueError) as e:
            entry["error"] = str(e)[:160]
            states.append(entry)
            continue
        if index is None:
            index = _streaming_file_index(data_dir)
        for bid in st["bundle_ids"]:
            checkpoint()
            resolved = resolve(rel, bid, "")
            ref(bid, "", resolved, None, rel)
        entry.update(format=st["format"], bundle_count=len(st["bundle_ids"]),
                     resolved_bundles=sum(1 for bid in st["bundle_ids"] if bundle_refs.get(bid, {}).get("file")))
        states.append(entry)

    bundles = sorted({rec["file"] for rec in bundle_refs.values() if rec.get("file")})
    for rec in bundle_refs.values():
        checkpoint()
        rec["addresses"] = sorted(set(rec["addresses"]))
        rec["sources"].sort()
    address_list = [addresses[k] for k in sorted(addresses)]
    for rec in address_list:
        checkpoint()
        rec["bundles"].sort()
        rec["bundle_refs"].sort()
    return dict(catalogs=catalogs, content_state=states, addresses=address_list, bundles=bundles,
                bundle_refs=bundle_refs,
                address_count=len(address_list),
                bundle_count=len(bundle_refs),
                resolved_bundle_count=len(bundles),
                unresolved=[k for k, v in sorted(bundle_refs.items()) if not v.get("file")])


def _bundle_files_on_disk(data_dir):
    """plain AssetBundle / Addressables bundle files under <data>/StreamingAssets -> sorted data-dir-relative paths.

    A real bundle header (`UnityFS` / `UnityWeb` / ...) is the strongest signal; the `.bundle` / `.unity3d` extensions and
    the conventional `AssetBundles` folder also cover platform builds whose stripped bundle header is opaque. Catalogs,
    content states, JSON settings, manifests and other StreamingAssets sidecars are skipped."""
    root = os.path.join(data_dir, "StreamingAssets")
    if not os.path.isdir(root):
        return []
    sidecars = (".json", ".xml", ".txt", ".hash", ".info", ".manifest", ".dat", ".bin")
    bundle_dirs = ("assetbundles", "addressables", "aa", "bundles")
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        checkpoint()
        dirnames.sort()
        for f in sorted(filenames):
            checkpoint()
            p = os.path.join(dirpath, f)
            if not os.path.isfile(p):
                continue
            low = f.lower()
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            in_bundle_dir = any(part.lower() in bundle_dirs for part in rel.split("/")[:-1])
            sidecar = low.endswith(sidecars) or bool(CATALOG_RE.match(f)) or bool(CONTENT_STATE_RE.match(f))
            if is_asset_bundle(p) or low.endswith((".bundle", ".unity3d", ".assetbundle")) or (in_bundle_dir and not sidecar):
                out.append(os.path.relpath(p, data_dir).replace(os.sep, "/"))
    return sorted(out)


def streaming_bundles(data_dir):
    """AssetBundle / Addressables bundle files that can feed scene export -> sorted data-dir-relative paths.

    Streaming content is not part of the serialized `levelN` / `*.assets` set, so without this a game that ships its
    prefabs and scenes in bundles (Subnautica's `StreamingAssets/aa` + `StreamingAssets/AssetBundles`) exports nothing.
    The disk scan is combined with every bundle referenced by an Addressables catalog / content state, so an opaque
    bundle in an unconventional folder is still treated as a source. Uninstalled catalog references are ignored."""
    out = set(_bundle_files_on_disk(data_dir))
    try:
        out.update(addressables_data(data_dir).get("bundles") or ())
    except (OSError, ValueError, struct.error):
        pass
    return sorted(out)


# ───────────────────────── Addressables / AssetBundle scene input ─────────────────────────
# A shipped Addressables build keeps every scene inside a bundle. The bundle's PreloadData names its CAB dependencies and every
# serialized file carries an `externals` table; a CAB name is resolved to the bundle file whose header contains that CAB. The
# index below reads bundle headers (and the small PreloadData / AssetBundle objects) once per data folder and caches only names.
_BUNDLE_INDEX_CACHE = {}
_BUNDLE_CLOSURE_CACHE = {}


def _cab_key(name):
    """CAB / external path -> lower-case basename ('archive:/CAB-x/CAB-x' -> 'cab-x')."""
    return os.path.basename(str(name or "").replace("\\", "/")).lower()


def _is_cab_name(name):
    return _cab_key(name).startswith("cab-")


def _bundle_scene_assets(env):
    """scene asset paths ('Assets/Scenes/Foo.unity') of one loaded bundle, from its AssetBundle.m_Container entries."""
    out = []
    for o in env.objects:
        checkpoint()
        if o.type.name != "AssetBundle":
            continue
        try:
            d = o.read()
        except Exception:                                      # noqa: BLE001 - a broken AssetBundle object must not hide the scene
            continue
        for kv in getattr(d, "m_Container", None) or ():
            checkpoint()
            try:
                key = kv[0] if isinstance(kv, (tuple, list)) else getattr(kv, "first", None) or getattr(kv, "key", None)
            except (IndexError, TypeError):
                key = None
            if key and str(key).lower().endswith(".unity") and str(key) not in out:
                out.append(str(key))
    return out


def _bundle_index_signature(data_dir, bundles):
    """cheap invalidation signature: bundle count, total size and newest mtime (no content read)."""
    total = 0
    newest = 0
    for rel in bundles:
        checkpoint()
        try:
            st = os.stat(os.path.join(data_dir, rel))
        except OSError:
            continue
        total += st.st_size
        newest = max(newest, st.st_mtime_ns)
    return (len(bundles), total, newest)


def bundle_index(data_dir, refresh=False):
    """CAB-name -> bundle-file index plus per-bundle PreloadData / externals / scene assets.

    One header pass over every bundle from `streaming_bundles()`; only names and dependency sets are kept (the decompressed
    bundle data is released immediately). Cached per data folder until a bundle file is added / removed / resized. Returned:
        bundles        sorted data-dir-relative bundle paths
        cab_to_bundle  {'cab-...': bundle path}
        dependencies   {bundle: set(cab names from PreloadData)}
        externals      {bundle: set(cab names from every serialized file externals)}
        scenes         [{bundle, asset, name, size}] scene assets (.unity container entries)
        errors         [{bundle, error}] unreadable bundles (the rest of the index stays usable)"""
    data_dir = os.fspath(data_dir)
    key = os.path.abspath(data_dir)
    bundles = streaming_bundles(data_dir)
    sig = _bundle_index_signature(data_dir, bundles)
    hit = _BUNDLE_INDEX_CACHE.get(key)
    if hit and not refresh and hit["signature"] == sig:
        return hit
    UnityPy = _unitypy()
    cab_to_bundle, dependencies, externals, scenes, errors = {}, {}, {}, [], []
    for rel in bundles:
        checkpoint()
        p = os.path.join(data_dir, rel)
        try:
            env = UnityPy.load(p)
        except Exception as e:                             # noqa: BLE001 - one unreadable bundle is reported, not fatal
            errors.append(dict(bundle=rel, error=str(e)[:160]))
            continue
        deps, exts = set(), set()
        try:
            assets = getattr(env, "assets", None) or ()
        except Exception:                                  # noqa: BLE001
            assets = ()
        for a in assets:
            checkpoint()
            n = _cab_key(getattr(a, "name", ""))
            if n:
                cab_to_bundle.setdefault(n, rel)
            for e in getattr(a, "externals", None) or ():
                checkpoint()
                n2 = _cab_key(getattr(e, "path", None) or getattr(e, "name", None))
                if _is_cab_name(n2):
                    exts.add(n2)
        try:
            objs = list(env.objects)
        except Exception:                                  # noqa: BLE001
            objs = []
        for o in objs:
            checkpoint()
            t = o.type.name
            if t == "PreloadData":
                try:
                    for x in getattr(o.read(), "m_Dependencies", None) or ():
                        checkpoint()
                        n = _cab_key(x)
                        if _is_cab_name(n):
                            deps.add(n)
                except Exception:                          # noqa: BLE001 - a broken PreloadData just contributes no deps
                    continue
        scenes_here = _bundle_scene_assets(env)
        for asset in scenes_here:
            checkpoint()
            scenes.append(dict(bundle=rel, asset=asset, name=os.path.splitext(os.path.basename(asset))[0],
                               size=os.path.getsize(p)))
        dependencies[rel] = deps
        externals[rel] = exts
        try:                                               # release the decompressed bundle before the next one
            env.files.clear()
            env.cabs.clear()
        except Exception:                                  # noqa: BLE001
            pass
        del env
    index = dict(data_dir=data_dir, signature=sig, bundles=bundles, cab_to_bundle=cab_to_bundle,
                 dependencies=dependencies, externals=externals, scenes=scenes, errors=errors,
                 scene_bundles={s["bundle"] for s in scenes})
    _BUNDLE_INDEX_CACHE[key] = index
    _BUNDLE_CLOSURE_CACHE.clear()
    return index


def bundle_scene_entries(index):
    """scene records of one bundle index -> [{bundle, asset, name, size}] (deduplicated, bundle / asset sorted)."""
    seen, out = set(), []
    for s in (index or {}).get("scenes") or ():
        checkpoint()
        k = (s.get("bundle"), s.get("asset"))
        if k in seen:
            continue
        seen.add(k)
        out.append(dict(s))
    out.sort(key=lambda s: (str(s.get("bundle") or ""), str(s.get("asset") or "")))
    return out


def bundle_scene_ref(data_dir, scene_file, index=None):
    """scene_file (bundle path, .unity asset path or scene name) -> bundle scene record, or None for a loose level / plain bundle."""
    if not scene_file:
        return None
    idx = index or bundle_index(data_dir)
    key = str(scene_file)
    if re.fullmatch(r"level[0-9]+", key) and not os.path.isfile(os.path.join(data_dir, key)):
        paths = build_scene_paths(data_dir)
        ix = int(key[5:])
        if ix < len(paths):
            key = paths[ix].replace("\\", "/")
    entries = bundle_scene_entries(idx)
    for s in entries:                                         # exact bundle path: first scene of that bundle
        checkpoint()
        if key == s["bundle"]:
            return s
    for s in entries:
        checkpoint()
        if key == s["asset"] or key == s["name"]:
            return s
    # also accept a data-dir-relative / absolute path to the bundle
    norm = os.path.normpath(key).replace(os.sep, "/")
    for s in entries:
        checkpoint()
        if norm == s["bundle"] or norm.endswith("/" + s["bundle"]):
            return s
    for s in entries:
        checkpoint()
        if key.lower() == s["asset"].lower():
            return s
    return None


def bundle_scene_closure(data_dir, scene_file, index=None, strict=True, with_missing=False):
    """recursive CAB closure of one scene bundle -> (sorted bundle paths including the scene bundle, dependency count).

    Starts from the scene bundle's PreloadData dependencies and every serialized-file `externals`, maps each `cab-...` to its
    bundle through `bundle_index`, and follows the graph breadth-first. Cycles terminate on the visited CAB set. Missing CABs
    raise a clear UnityGameError with `strict` (default); strict=False keeps the partial closure for inventory reporting.
    `with_missing=True` appends the missing CAB names to the result: (closure, dependency_count, missing)."""
    idx = index or bundle_index(data_dir)
    ref = bundle_scene_ref(data_dir, scene_file, index=idx)
    start = ref["bundle"] if ref else str(scene_file)
    key = (os.path.abspath(os.fspath(data_dir)), start, idx.get("signature"))
    if strict and not with_missing and key in _BUNDLE_CLOSURE_CACHE:
        return _BUNDLE_CLOSURE_CACHE[key]
    known = set(idx.get("bundles") or ())
    start_set = set(idx.get("dependencies", {}).get(start) or ()) | set(idx.get("externals", {}).get(start) or ())
    seen_cabs, closure, queue, missing = set(), {start} if start in known else set(), [], []
    pending = start_set
    while True:
        checkpoint()
        for cab in sorted(pending):
            checkpoint()
            if cab in seen_cabs:
                continue
            seen_cabs.add(cab)
            b = idx.get("cab_to_bundle", {}).get(cab)
            if not b:
                missing.append(cab)
                continue
            if b not in closure:
                closure.add(b)
                queue.append(b)
        if not queue:
            break
        b = queue.pop(0)
        pending = set(idx.get("dependencies", {}).get(b) or ()) | set(idx.get("externals", {}).get(b) or ())
    if missing and strict:
        raise UnityGameError("bundle scene %s: dependency CAB not found in any bundle header: %s%s (missing bundle file?)" % (
            start, ", ".join(missing[:3]), "" if len(missing) <= 3 else " (+%d more)" % (len(missing) - 3)))
    out = sorted(closure)
    result = (out, max(0, len(out) - 1))
    if strict:
        _BUNDLE_CLOSURE_CACHE[key] = result
    if with_missing:
        return result + (sorted(missing),)
    return result


def prepare_bundle_scene(data_dir, scene_file, index=None, allow_missing=False):
    """load one scene bundle and every dependency bundle with is_dependency=True -> (environment, info dict).

    Dependency bundles register their CABs for PPtr resolution but do not appear in Environment.objects, so the exporter sees
    only the scene bundle's own 14,944 / 171,987 objects. The caller owns the environment and must call `_release_env()` after
    the export (peak memory is roughly the union of the closure's decompressed blocks)."""
    idx = index or bundle_index(data_dir)
    ref = scene_file if isinstance(scene_file, dict) else bundle_scene_ref(data_dir, scene_file, index=idx)
    if not ref:
        raise UnityGameError("not a bundle scene: %s" % scene_file)
    UnityPy = _unitypy()
    bundle = ref["bundle"]
    env = UnityPy.load(os.path.join(data_dir, bundle))
    if allow_missing:
        closure, deps, missing = bundle_scene_closure(data_dir, bundle, index=idx, strict=False, with_missing=True)
    else:
        closure, deps = bundle_scene_closure(data_dir, bundle, index=idx)
        missing = []
    loaded, errors = 0, []
    for rel in closure:
        checkpoint()
        if rel == bundle:
            continue
        try:
            f = env.load_file(os.path.join(data_dir, rel), is_dependency=True)
        except Exception as e:                             # noqa: BLE001 - a dependency that fails to load is a clear error
            errors.append(dict(bundle=rel, error=str(e)[:160]))
            continue
        if f is None:
            errors.append(dict(bundle=rel, error="not found"))
        else:
            loaded += 1
    if errors:
        first = errors[0]
        raise UnityGameError("bundle scene %s: dependency bundle %s could not be loaded: %s" % (
            bundle, first["bundle"], first["error"]))
    info = dict(bundle=bundle, asset=ref.get("asset", ""), name=ref.get("name", ""), dependencies=deps,
                closure_bundles=len(closure), bundles_loaded=loaded, missing_cabs=len(missing),
                missing_sample=missing[:5])
    return env, info


def _release_env(env):
    """drop one loaded environment (bundle + dependency readers) so the next scene starts from a clean heap."""
    if env is None:
        return
    try:
        env.files.clear()
    except Exception:                                      # noqa: BLE001
        pass
    try:
        env.cabs.clear()
    except Exception:                                      # noqa: BLE001
        pass
    gc.collect()


def _peak_rss_mb():
    """process peak RSS in MB (macOS ru_maxrss is bytes, Linux is KiB), or None when resource is unavailable."""
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(float(r) / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 1)
    except Exception:                                      # noqa: BLE001
        return None


def build_scene_paths(data_dir):
    """BuildSettings order is the world's levelN numbering, including scenes inside archives."""
    for filename in ("globalgamemanagers", "data.unity3d"):
        checkpoint()
        path = os.path.join(data_dir, filename)
        if not os.path.isfile(path):
            continue
        env = _unitypy().load(path)
        try:
            for obj in env.objects:
                checkpoint()
                if obj.type.name == "BuildSettings":
                    try:
                        scenes = list(obj.read().scenes)
                    except Exception:                          # noqa: BLE001 - try the archive metadata next
                        continue
                    if scenes:
                        return scenes
        finally:
            _release_env(env)
    return []


def cached_build_scene_paths(data_dir, cache_dir, refresh=False):
    """Small persistent catalogue; only the background scan may refresh via UnityPy."""
    if not cache_dir:
        return []
    data_dir = os.path.abspath(os.fspath(data_dir))
    signature = []
    for filename in ("globalgamemanagers", "data.unity3d"):
        checkpoint()
        path = os.path.join(data_dir, filename)
        try:
            st = os.stat(path)
            signature.append([path, st.st_mtime_ns, st.st_size])
        except OSError:
            signature.append([path, None, None])
    key = hashlib.sha1(data_dir.encode()).hexdigest()
    cache = os.path.join(cache_dir, "unity-build-scenes-" + key + ".json")
    try:
        with open(cache, encoding="utf-8") as fh:
            hit = json.load(fh)
        if (isinstance(hit, dict) and hit.get("signature") == signature
                and isinstance(hit.get("scenes"), list)
                and all(isinstance(s, str) for s in hit["scenes"])):
            return hit["scenes"]
    except (OSError, ValueError, TypeError):
        pass
    if not refresh:
        return []
    scenes = build_scene_paths(data_dir)
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cache + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(dict(signature=signature, scenes=scenes), fh)
        os.replace(cache + ".tmp", cache)
    except OSError:
        pass
    return scenes


def scene_names(data_dir):
    """build-settings scene names by build index (list, '' where unknown)."""
    return [os.path.splitext(os.path.basename(s.replace("\\", "/")))[0]
            for s in build_scene_paths(data_dir)]


def scene_pack_keys(data_dir, build_paths=()):
    """Request keys, preserving the loose-level catalogue without loading UnityPy."""
    loose = [n for n in os.listdir(data_dir) if re.fullmatch(r"level[0-9]+", n)
             and os.path.isfile(os.path.join(data_dir, n))]
    if loose:
        return sorted(loose, key=lambda n: int(n[5:]))
    return ["level%d" % i for i, path in enumerate(build_paths) if path]


def load_scene_env(data_dir, scene_file):
    """Select one serialized level inside data.unity3d; keep siblings for PPtr resolution only."""
    path = os.path.join(data_dir, scene_file)
    archive = os.path.join(data_dir, "data.unity3d")
    if os.path.isfile(path) or not re.fullmatch(r"level[0-9]+", scene_file) or not os.path.isfile(archive):
        return _unitypy().load(path)
    env = _unitypy().load(archive)
    assets = list(env.assets)
    selected = [a for a in assets if os.path.basename(a.name) == scene_file]
    if not selected:
        _release_env(env)
        raise UnityGameError("scene %s missing from data.unity3d" % scene_file)
    for asset in assets:
        checkpoint()
        asset.is_dependency = asset not in selected
    return env


def _scene_renderer_counts(env):
    """(raw, active) renderer counts of one scene env, keyed mesh / skinned / sprites / lines.

    `active` is the GameObject hierarchy's active flag at load time (the same rule as the export's `skipped_inactive`), not the
    component's m_Enabled: a disabled renderer still counts as active, exactly like the coverage tables. Missing / unreadable
    transforms count as active so a broken object cannot hide a scene."""
    raw = dict.fromkeys(("mesh", "skinned", "sprites", "lines"), 0)
    active = dict(raw)
    tr, go_active, go_tf, comps = {}, {}, {}, []
    for o in env.objects:
        checkpoint()
        t = o.type.name
        try:
            if t == "GameObject":
                go_active[o.path_id] = bool(o.read().m_IsActive)
            elif t in ("Transform", "RectTransform"):
                d = o.read()
                gid = d.m_GameObject.path_id
                tr[o.path_id] = (gid, d.m_Father.path_id)
                go_tf[gid] = o.path_id
            elif t in SCENE_RENDERER_TYPES:
                comps.append((SCENE_RENDERER_KEYS[t], o.read().m_GameObject.path_id))
                raw[SCENE_RENDERER_KEYS[t]] += 1
        except Exception:                                      # noqa: BLE001 - inventory must not fail on one broken object
            continue

    def is_active(gid):
        seen = set()
        while gid and gid not in seen:
            checkpoint()
            seen.add(gid)
            if not go_active.get(gid, True):
                return False
            t = go_tf.get(gid)
            f = tr[t][1] if t in tr else 0
            gid = tr[f][0] if f in tr else 0
        return True

    for key, gid in comps:
        checkpoint()
        if is_active(gid):
            active[key] += 1
    return raw, active


def material_family_summary(data_dir):
    """Whole-install material mapping: how many of the install's serialized Material objects map to the HDRP Lit family
    (CLASS_HDRPLIT: HDRP/Lit, HDRP/LayeredLit layer 0, HDRP/Unlit), how many are decals (F_DECAL, exported for a later
    pass) and how many fall back to the generic classifier. Pure read-only UnityPy scan of the install's asset files.

    This is the `material_families` block of `unitygame.py inventory`; it is not part of scene selection / export and is only
    run by the explicit inventory command (scanning every Material costs a few seconds on a large game)."""
    UnityPy = _unitypy()
    out = dict(materials=0, readable=0, hdrp_family=0, hdrp_lit=0, hdrp_layeredlit=0, hdrp_unlit=0, hdrp_decal=0, fallback=0,
               hdrp_opaque=0, hdrp_cutout=0, hdrp_transparent=0, hdrp_double_sided=0,
               hdrp_base_map=0, hdrp_normal_map=0, hdrp_mask_map=0, hdrp_emissive_map=0,
               by_class={}, by_shader={}, fallback_shaders={}, unreadable=0)
    for f in data_files(data_dir):
        checkpoint()
        try:
            env = UnityPy.load(os.path.join(data_dir, f))
        except Exception:                                      # noqa: BLE001 - one unreadable asset file must not fail inventory
            continue
        for o in env.objects:
            checkpoint()
            if o.type.name != "Material":
                continue
            out["materials"] += 1
            try:
                m = o.read()
                shobj = m.m_Shader.read() if getattr(m, "m_Shader", None) else None
                shn = ((getattr(shobj, "m_ParsedForm", None) and shobj.m_ParsedForm.m_Name) or getattr(shobj, "m_Name", "") or "") if shobj else ""
            except Exception:                                  # noqa: BLE001
                out["unreadable"] += 1
                continue
            if not shn:
                out["unreadable"] += 1
                continue
            out["readable"] += 1
            sp = getattr(m, "m_SavedProperties", None)
            floats = {k: float(v) for k, v in (getattr(sp, "m_Floats", None) or [])} if sp is not None else {}
            cols = {k: (v.r, v.g, v.b, v.a) for k, v in (getattr(sp, "m_Colors", None) or [])} if sp is not None else {}
            texs = {k: v for k, v in (getattr(sp, "m_TexEnvs", None) or [])} if sp is not None else {}
            kws = list(getattr(m, "m_ValidKeywords", None) or []) + str(getattr(m, "m_ShaderKeywords", "") or "").split()
            hdrp = hdrp_material_info(shn, floats, cols, list(texs), kws, getattr(m, "m_CustomRenderQueue", -1))
            out["by_shader"][shn] = out["by_shader"].get(shn, 0) + 1
            if hdrp is None:
                out["fallback"] += 1
                out["fallback_shaders"][shn] = out["fallback_shaders"].get(shn, 0) + 1
                cls, _fl = classify(shn, floats, kws, getattr(m, "m_CustomRenderQueue", -1))
                out["by_class"][CLASS_NAMES[cls]] = out["by_class"].get(CLASS_NAMES[cls], 0) + 1
                continue
            out["hdrp_family"] += 1
            if not hdrp["decal"]:
                if hdrp["surface"] == "cutout":
                    out["hdrp_cutout"] += 1
                elif hdrp["surface"] == "transparent":
                    out["hdrp_transparent"] += 1
                else:
                    out["hdrp_opaque"] += 1
            if hdrp["double_sided"]:
                out["hdrp_double_sided"] += 1
            if hdrp["decal"]:
                out["hdrp_decal"] += 1
            elif hdrp["unlit"]:
                out["hdrp_unlit"] += 1
            elif HDRP_LAYEREDLIT_SHADER in shn.lower():
                out["hdrp_layeredlit"] += 1
            else:
                out["hdrp_lit"] += 1
            def has_tex(nm):
                env = texs.get(nm) if nm else None
                return env is not None and _ptr_key(getattr(env, "m_Texture", None)) is not None
            out["hdrp_base_map"] += 1 if has_tex(hdrp["base_map"]) else 0
            out["hdrp_normal_map"] += 1 if has_tex(hdrp["normal_map"]) else 0
            out["hdrp_mask_map"] += 1 if has_tex(hdrp["mask_map"]) else 0
            out["hdrp_emissive_map"] += 1 if has_tex(hdrp["emissive_map"]) else 0
    out["by_shader"] = dict(sorted(out["by_shader"].items(), key=lambda kv: (-kv[1], kv[0])))
    out["fallback_shaders"] = dict(sorted(out["fallback_shaders"].items(), key=lambda kv: (-kv[1], kv[0])))
    out["by_class"] = dict(sorted(out["by_class"].items()))
    return out


# Scene ranking (auto scene pick). The weights are deliberately small compared with a renderer: a playable level keeps
# its geometry rank even when it also contains a camera / player rig, and a menu cannot win on its camera alone.
SCENE_CAMERA_BONUS = 10
SCENE_CHARACTER_BONUS = 20
SCENE_PLAYER_TAG_BONUS = 40
SCENE_PREFAB_INSTANCE_BONUS = 1
SCENE_UI_ONLY_PENALTY = 1000


def _scene_activity(env):
    """active scene contents: renderers, cameras / CharacterControllers / player-tagged objects, UI, renderer names.

    A component counts only when its GameObject is active all the way up the hierarchy and the component itself is
    enabled. This is what the exporter actually emits, so menu / staging scenes whose renderers are all inactive do not
    win the scene auto-pick just because they serialize thousands of prefab instances. UI counts are the active Canvas /
    CanvasRenderer objects (used to recognise a menu that has no world geometry at all)."""
    active, gos, fathers, tags, comps = {}, {}, {}, {}, []
    for o in env.objects:
        checkpoint()
        t = o.type.name
        try:
            if t == "GameObject":
                d = o.read()
                gos[o.path_id] = str(getattr(d, "m_Name", "") or "")
                active[o.path_id] = bool(getattr(d, "m_IsActive", True))
                tags[o.path_id] = str(getattr(d, "m_TagString", "") or "")
            elif t in ("Transform", "RectTransform"):
                d = o.read()
                fathers[o.path_id] = (int(d.m_GameObject.path_id), int(d.m_Father.path_id))
            elif t in ("MeshRenderer", "SkinnedMeshRenderer", "Camera", "CharacterController", "Canvas", "CanvasRenderer"):
                comps.append((t, o))
        except Exception:                                      # noqa: BLE001
            if t == "GameObject":
                active.setdefault(o.path_id, True)
    by_go = {g: tid for tid, (g, _f) in fathers.items()}

    def live(gid):
        seen = set()
        while gid and gid not in seen:
            checkpoint()
            seen.add(gid)
            if not active.get(gid, True):
                return False
            tid = by_go.get(gid)
            if tid is None:
                return True
            father = fathers[tid][1]
            gid = fathers[father][0] if father in fathers else 0
        return True

    mesh = skinned = cameras = controllers = canvases = canvas_renderers = 0
    renderer_names = []
    for t, o in comps:
        checkpoint()
        try:
            d = o.read()
            if not getattr(d, "m_Enabled", 1):
                continue
            gid = int(d.m_GameObject.path_id)
        except Exception:                                      # noqa: BLE001
            continue
        if not live(gid):
            continue
        if t == "MeshRenderer":
            mesh += 1
            renderer_names.append(gos.get(gid, ""))
        elif t == "SkinnedMeshRenderer":
            skinned += 1
            renderer_names.append(gos.get(gid, ""))
        elif t == "Camera":
            cameras += 1
        elif t == "CharacterController":
            controllers += 1
        elif t == "Canvas":
            canvases += 1
        elif t == "CanvasRenderer":
            canvas_renderers += 1
    player = sum(1 for gid, tag in tags.items() if tag.lower() == "player" and live(gid))
    ui_objects = canvases + canvas_renderers
    return dict(active_meshrenderers=mesh, active_skinned=skinned, active_renderers=mesh + skinned,
                cameras=cameras, character_controllers=controllers, player_tagged=player,
                canvases=canvases, canvas_renderers=canvas_renderers, ui_objects=ui_objects,
                ui_only=(mesh + skinned == 0 and ui_objects > 0), active_renderer_names=renderer_names)


def _scene_active_renderers(env):
    """(active MeshRenderers, active SkinnedMeshRenderers) of a scene environment (see _scene_activity)."""
    a = _scene_activity(env)
    return a["active_meshrenderers"], a["active_skinned"]


def _scene_raw_renderers(s):
    """serialized renderer count of one inventory scene: raw_renderers, the combined `renderers` dict / count, or the
    older per-type fields. Bundle scenes and old hand-built inventories both work."""
    if s.get("raw_renderers") is not None:
        return int(s.get("raw_renderers") or 0)
    if "renderers" in s:
        r = s.get("renderers")
        if isinstance(r, dict):
            raw = r.get("raw")
            if isinstance(raw, dict):
                return sum(int(v or 0) for v in raw.values())
            return int(r.get("raw_total") or 0)
        return int(r or 0)
    return (int(s.get("meshrenderers") or 0) + int(s.get("skinned") or 0)
            + int(s.get("spriterenderers") or 0) + int(s.get("linerenderers") or 0))


def _scene_live_renderers(s):
    """renderers that are active + enabled; an inventory without the field (hand-built / older JSON) assumes all are live."""
    if s.get("active_renderers") is not None:
        return int(s.get("active_renderers") or 0)
    return _scene_raw_renderers(s)


def _scene_renderer_stats(s):
    """(active, raw) renderer counts of an inventory scene entry (fallback for hand-written / older inventory dicts)."""
    return _scene_live_renderers(s), _scene_raw_renderers(s)


def _scene_prefab_instances(s):
    """referenced prefab instances of one scene. `asset_graph` writes `prefab_instances`; hand-built / old records may use
    one of the generic spellings, otherwise 0."""
    for key in ("prefab_instances", "prefab_refs", "referenced_prefabs", "prefab_count", "refs"):
        checkpoint()
        if key in s:
            try:
                return max(0, int(s.get(key) or 0))
            except (TypeError, ValueError):
                return 0
    return 0


def _scene_ui_only(s):
    """a menu / pure UI scene: no active world renderer and active Canvas / CanvasRenderer objects.
    `ui_only` from inventory is authoritative; otherwise derive it from the same fields."""
    if "ui_only" in s:
        return bool(s.get("ui_only"))
    ui = int(s.get("active_canvases") or 0) + int(s.get("active_canvas_renderers") or 0)
    return _scene_live_renderers(s) == 0 and ui > 0


def scene_name_hint(name):
    """the low-priority scene-name hint matched by `name` ('menu', 'init', 'loading', 'samplescene'), or ''."""
    low = str(name or "").lower()
    for hint in SCENE_LOW_NAME_HINTS:
        checkpoint()
        if hint in low:
            return hint
    return ""


def scene_rank_parts(s):
    """score parts of one scene: active renderers + referenced prefab instances + playable-object bonuses - UI penalty.
    Pure / deterministic; `rank_scenes` pins it and the export report carries the same numbers."""
    active = _scene_live_renderers(s)
    prefabs = _scene_prefab_instances(s)
    cameras = int(s.get("active_cameras", s.get("cameras", 0)) or 0)
    controllers = int(s.get("active_character_controllers", s.get("character_controllers", 0)) or 0)
    players = int(s.get("active_player_tagged", s.get("player_tagged", 0)) or 0)
    ui_only = _scene_ui_only(s)
    score = (active + prefabs * SCENE_PREFAB_INSTANCE_BONUS + cameras * SCENE_CAMERA_BONUS
             + controllers * SCENE_CHARACTER_BONUS + players * SCENE_PLAYER_TAG_BONUS
             - (SCENE_UI_ONLY_PENALTY if ui_only else 0))
    return dict(active_renderers=active, prefab_instances=prefabs, cameras=cameras, character_controllers=controllers,
                player_tagged=players, ui_only=ui_only, score=score)


def _scene_reasons(s, active, raw):
    """human-readable reasons for one scene's rank (same text the --list-scenes table prints)."""
    idx = int(s.get("index", -1))
    name = s.get("name") or ""
    hint = scene_name_hint(name)
    reasons = []
    if not (active or raw):
        reasons.append("no renderer components")
    if hint:
        reasons.append("name %r matches %r -> low priority" % (name, hint))
    elif idx in (0, 1):
        reasons.append("build index %d (early-scene tie-break)" % idx)
    else:
        reasons.append("build index %d" % idx)
    if active:
        reasons.append("active renderers %d of %d" % (active, raw))
    else:
        reasons.append("no active renderers (raw %d)" % raw)
    if s.get("bundle_scene"):
        deps = s.get("dependencies")
        reasons.append("bundle scene, %s dependency bundles" % ("?" if deps is None else deps))
        if s.get("missing_cabs"):
            reasons.append("%d dependency CABs missing" % int(s["missing_cabs"]))
    return reasons


def rank_scenes(inv, graph=None):
    """scenes ranked for the auto pick: highest scene_rank_parts score first.

    `inv` is an inventory dict (the normal call) or an `asset_graph` result; a data directory path is also accepted and
    builds the graph first. Bundle scenes listed by `inventory` rank exactly like loose levelN scenes. The returned list
    holds a copy of every scene record plus `rank` (1-based), `score`, `score_parts`, `reasons` and `low_priority`.
    Ties keep the old order: more active renderers, more serialized renderers, more GameObjects, lower build index.
    Raises UnityGameError when there is no scene at all."""
    if isinstance(inv, (str, bytes, os.PathLike)):
        graph = graph or asset_graph(os.fspath(inv))
        inv = graph
    if not isinstance(inv, dict):
        inv = {}
    if "sources" in inv and "scenes" in inv:                   # asset_graph result
        graph = graph or inv
    scenes = [dict(s) for s in (inv.get("scenes") or [])]
    if not scenes:
        raise UnityGameError("no scene with mesh renderers")
    # an asset graph refines each scene with the prefab instances it references (and the scene objects rebuilt from them)
    if graph:
        by_file = {s.get("file"): s for s in (graph.get("scenes") or []) if isinstance(s, dict)}
        for s in scenes:
            checkpoint()
            g = by_file.get(s.get("file"))
            if g and "prefab_instances" in g and "prefab_instances" not in s:
                s["prefab_instances"] = g["prefab_instances"]
    for s in scenes:
        checkpoint()
        s["score_parts"] = scene_rank_parts(s)
        s["score"] = s["score_parts"]["score"]
        active, raw = _scene_renderer_stats(s)
        s["active_renderers"], s["raw_renderers"] = active, raw
        s["low_priority"] = bool(scene_name_hint(s.get("name") or ""))
        s["reasons"] = _scene_reasons(s, active, raw)

    def key(s):
        active, raw = _scene_renderer_stats(s)
        return (1 if (active or raw) else 0,                 # an empty bootstrap scene never beats a hinted scene with content
                0 if s["low_priority"] else 1,               # menu / init / loading / SampleScene names rank last
                s["score"], active, raw,
                int(s.get("gameobjects") or 0), -int(s.get("index") or 0), str(s.get("file") or ""))
    scenes.sort(key=key, reverse=True)
    for i, s in enumerate(scenes):
        checkpoint()
        s["rank"] = i + 1
    return scenes


def format_scene_ranking(inv):
    """`--list-scenes` text: rank, build index / bundle file, scene name, active/raw renderer counts, dependency count and
    the reasons for the rank. Loose levelN scenes and Addressables bundle scenes share one table."""
    lines = ["%-4s %-40s %-24s %-9s %-9s %-6s %s" % ("rank", "file", "scene", "active", "raw", "deps", "reasons")]
    for e in rank_scenes(inv):
        checkpoint()
        deps = e.get("dependencies")
        lines.append("%-4d %-40s %-24s %-9d %-9d %-6s %s" % (
            e["rank"], str(e["file"])[:40], (e.get("name") or "?")[:24], e["active_renderers"], e["raw_renderers"],
            "-" if deps is None else deps, "; ".join(e.get("reasons") or ())))
    return "\n".join(lines)


def scene_rank_report(ranked):
    """compact, JSON-safe ranked list for the coverage / export report."""
    out = []
    for s in ranked:
        checkpoint()
        p = s.get("score_parts") or scene_rank_parts(s)
        out.append(dict(rank=int(s.get("rank") or len(out) + 1), file=s.get("file", ""), name=s.get("name", ""),
                        index=int(s.get("index") or 0), score=int(p["score"]), active_renderers=int(p["active_renderers"]),
                        prefab_instances=int(p["prefab_instances"]), cameras=int(p["cameras"]),
                        character_controllers=int(p["character_controllers"]), player_tagged=int(p["player_tagged"]),
                        ui_only=bool(p["ui_only"]), bundle_scene=bool(s.get("bundle_scene")),
                        dependencies=(None if s.get("dependencies") is None else int(s["dependencies"])),
                        missing_cabs=int(s.get("missing_cabs") or 0)))
    return out


def pick_scene(inv):
    """the main gameplay scene: the top-ranked level from rank_scenes (see scene_rank_parts).

    Active renderers carry the rank; referenced prefab instances and camera / CharacterController / player-tagged
    objects add a small playable-scene bonus, while a UI-only menu (no world renderer, only Canvas objects) is pushed
    below real levels. Raw MeshRenderer counts no longer decide: Racket: Nx `WaveContent` has 4,422 raw but 6 active
    renderers while the playable `Play` has the most active geometry. Addressables scene bundles are candidates exactly
    like loose levelN files. A game whose only scenes are menus / pre-start screens still falls back to its first scene
    so prefab / bundle content can be exported instead of aborting on `no scene with mesh renderers`."""
    ranked = rank_scenes(inv)
    # an incomplete bundle copy (missing dependency CABs) is still listed, but it must not win the auto pick over a
    # scene that actually has its inputs. If it is the only candidate it is still returned (the export then gives the
    # clear missing-CAB error / --allow-missing-bundles opt-in).
    def complete(s):
        return not (s.get("bundle_scene") and s.get("missing_cabs"))
    live = [s for s in ranked if _scene_live_renderers(s) > 0 and complete(s)]
    if live:
        return live[0]["file"]
    with_geo = [s for s in ranked if _scene_raw_renderers(s) > 0 and complete(s)]
    if with_geo:
        return with_geo[0]["file"]
    return min(ranked, key=lambda s: int(s.get("index") or 0))["file"]


@cached_scan
def inventory(data_dir, allow_il2cpp=False, material_families=False):
    """scenes (loose levelN + Addressables bundle scenes) with object / renderer counts, dependency counts and asset file list;
    cheap enough to run in the companion for the world's status text.

    An IL2CPP install returns the early-detection facts plus an empty scene / asset list and a localized message; it never tries
    to read scenes. Mono / unknown installs keep the previous behavior. `allow_il2cpp=True` (CLI --allow-il2cpp / profile
    "il2cpp") is the explicit opt-in that reads the scene counts of an IL2CPP install for a verified export.
    `material_families=True` adds the whole-install material mapping (see material_family_summary); the explicit inventory
    command sets it, automatic scene selection does not (the scan is not needed to pick a scene)."""
    info = describe(data_dir)
    if not info.get("supported", True) and not (allow_il2cpp and info.get("backend") == BACKEND_IL2CPP):
        return dict(data_dir=os.path.basename(os.path.normpath(data_dir)), scenes=[], assets=[], scene_rank=[],
                    backend=info["backend"], unity=info["unity"], unity_version=info["unity_version"], version=info["version"],
                    supported=False, il2cpp=True, message=info["message"], reason=info["reason"],
                    dummy_assemblies=info.get("dummy_assemblies", ""), dummy_dlls=info.get("dummy_dlls", 0))
    UnityPy = _unitypy()
    names = scene_names(data_dir)
    inv = {"data_dir": os.path.basename(os.path.normpath(data_dir)), "scenes": [], "assets": [], "scene_rank": [],
           "backend": info["backend"], "unity": info["unity"], "unity_version": info["unity_version"], "version": info["version"],
           "supported": bool(info.get("supported", True)), "il2cpp": bool(info.get("il2cpp")),
           "export_allowed": bool(allow_il2cpp and info.get("il2cpp")),
           "dummy_assemblies": info.get("dummy_assemblies", ""), "dummy_dlls": info.get("dummy_dlls", 0)}
    for f in data_files(data_dir):
        checkpoint()
        p = os.path.join(data_dir, f)
        if f.startswith("level"):
            env = UnityPy.load(p)
            cnt = {}
            for o in env.objects:
                checkpoint()
                cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
            ix = int(f[5:])
            rraw, ractive = _scene_renderer_counts(env)
            act = _scene_activity(env)
            inv["unity"] = str(env.objects[0].assets_file.unity_version) if env.objects else ""
            inv["scenes"].append(dict(file=f, index=ix, name=names[ix] if ix < len(names) else "", objects=sum(cnt.values()),
                                      gameobjects=cnt.get("GameObject", 0), meshrenderers=cnt.get("MeshRenderer", 0), meshfilters=cnt.get("MeshFilter", 0),
                                      skinned=cnt.get("SkinnedMeshRenderer", 0),
                                      active_meshrenderers=act["active_meshrenderers"], active_skinned=act["active_skinned"],
                                      active_renderers=act["active_renderers"],
                                      cameras=act["cameras"], character_controllers=act["character_controllers"],
                                      player_tagged=act["player_tagged"], active_canvases=act["canvases"],
                                      active_canvas_renderers=act["canvas_renderers"], ui_only=act["ui_only"],
                                      colliders=sum(v for k, v in cnt.items() if k.endswith("Collider")),
                                      capsules=cnt.get("CapsuleCollider", 0), spheres=cnt.get("SphereCollider", 0), rigidbodies=cnt.get("Rigidbody", 0),
                                      joints=sum(cnt.get(t, 0) for t in JOINT_TYPES),
                                      lights=cnt.get("Light", 0), particles=cnt.get("ParticleSystem", 0), canvases=cnt.get("Canvas", 0),
                                      raw_renderers=sum(rraw.values()), renderers=dict(raw=rraw, active=ractive)))
        else:
            env = UnityPy.load(p)
            cnt = {}
            for o in env.objects:
                checkpoint()
                cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
            inv["assets"].append(dict(file=f, size=os.path.getsize(p), meshes=cnt.get("Mesh", 0), textures=cnt.get("Texture2D", 0),
                                      materials=cnt.get("Material", 0), shaders=cnt.get("Shader", 0), audio=cnt.get("AudioClip", 0)))
    # Addressables / AssetBundle scenes: listed next to loose levelN files with the size of their dependency closure.
    try:
        bidx = bundle_index(data_dir)
    except (OSError, ValueError, UnityGameError):
        bidx = None
    if bidx:
        for n, sc in enumerate(bundle_scene_entries(bidx)):
            checkpoint()
            rel = sc["bundle"]
            try:
                env = UnityPy.load(os.path.join(data_dir, rel))
                cnt = {}
                for o in env.objects:
                    checkpoint()
                    cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
                act = _scene_activity(env)
                rraw, ractive = _scene_renderer_counts(env)
                closure, deps, missing = bundle_scene_closure(data_dir, rel, index=bidx, strict=False, with_missing=True)
                err = ""
            except Exception as e:                             # noqa: BLE001 - one unreadable scene bundle must not hide the others
                cnt, act, rraw, ractive, closure, deps, missing, err = {}, dict.fromkeys(
                    ("active_meshrenderers", "active_skinned", "active_renderers", "cameras", "character_controllers",
                     "player_tagged", "canvases", "canvas_renderers", "ui_only"), 0), dict.fromkeys(("mesh", "skinned", "sprites", "lines"), 0), \
                    dict.fromkeys(("mesh", "skinned", "sprites", "lines"), 0), [], None, [], str(e)[:120]
            rec = dict(file=rel, index=1000 + n, name=sc.get("name", ""), bundle_scene=True, bundle=rel,
                       scene_asset=sc.get("asset", ""), objects=sum(cnt.values()), gameobjects=cnt.get("GameObject", 0),
                       meshrenderers=cnt.get("MeshRenderer", 0), meshfilters=cnt.get("MeshFilter", 0),
                       skinned=cnt.get("SkinnedMeshRenderer", 0),
                       active_meshrenderers=act.get("active_meshrenderers", 0), active_skinned=act.get("active_skinned", 0),
                       active_renderers=act.get("active_renderers", 0), cameras=act.get("cameras", 0),
                       character_controllers=act.get("character_controllers", 0), player_tagged=act.get("player_tagged", 0),
                       active_canvases=act.get("canvases", 0), active_canvas_renderers=act.get("canvas_renderers", 0),
                       ui_only=act.get("ui_only", False),
                       colliders=sum(v for k, v in cnt.items() if k.endswith("Collider")),
                       lights=cnt.get("Light", 0), particles=cnt.get("ParticleSystem", 0), canvases=cnt.get("Canvas", 0),
                       raw_renderers=sum(rraw.values()), renderers=dict(raw=rraw, active=ractive),
                       bundle_size=sc.get("size", 0), dependencies=deps, closure_bundles=len(closure) if closure else 0,
                       missing_cabs=len(missing), dependency_error=err)
            inv["scenes"].append(rec)
    inv["scenes"].sort(key=lambda s: s["index"])
    try:
        inv["scene_rank"] = scene_rank_report(rank_scenes(inv))
    except UnityGameError:
        inv["scene_rank"] = []
    if material_families:
        try:
            inv["material_families"] = material_family_summary(data_dir)
        except Exception as e:                                 # noqa: BLE001 - inventory must stay useful if the scan fails
            inv["material_families"] = dict(error=str(e)[:200])
    return inv


def _prefab_roots(env):
    """entry prefabs of one asset / bundle environment: every GameObject root whose hierarchy carries a renderer or a
    usable collider (the same content test the exporter uses). Returns sorted [{name, file, path_id, nodes, renderers,
    colliders}] — the `file` is filled in by `asset_graph`."""
    tr, gos, rends, colls = {}, {}, set(), set()
    for o in env.objects:
        checkpoint()
        t = o.type.name
        try:
            if t in ("Transform", "RectTransform"):
                d = o.read()
                tr[o.path_id] = (int(d.m_GameObject.path_id), int(d.m_Father.path_id))
            elif t == "GameObject":
                d = o.read()
                gos[o.path_id] = str(getattr(d, "m_Name", "") or "")
            elif t in ("MeshRenderer", "SkinnedMeshRenderer"):
                d = o.read()
                if getattr(d, "m_Enabled", 1):
                    rends.add(int(d.m_GameObject.path_id))
            elif t == "MeshCollider":
                d = o.read()
                if getattr(d, "m_Enabled", 1):
                    colls.add(int(d.m_GameObject.path_id))
            elif t == "BoxCollider":
                d = o.read()
                if getattr(d, "m_Enabled", 1) and not getattr(d, "m_IsTrigger", 0):
                    colls.add(int(d.m_GameObject.path_id))
        except Exception:                                      # noqa: BLE001
            continue
    children = {}
    for tid, (_g, father) in tr.items():
        checkpoint()
        children.setdefault(father, []).append(tid)
    for v in children.values():
        checkpoint()
        v.sort()
    out = []
    roots = sorted((tid for tid, (g, father) in tr.items() if not father and g in gos),
                   key=lambda tid: (gos.get(tr[tid][0], ""), tid))
    for rtid in roots:
        checkpoint()
        nodes = renderers = colliders = 0
        stack, seen = [rtid], set()
        while stack:
            checkpoint()
            tid = stack.pop()
            if tid in seen or tid not in tr:
                continue
            seen.add(tid)
            gid = tr[tid][0]
            if gid not in gos:
                continue
            nodes += 1
            if gid in rends:
                renderers += 1
            if gid in colls:
                colliders += 1
            stack.extend(children.get(tid, ()))
        if not (renderers or colliders):
            continue
        out.append(dict(name=gos.get(tr[rtid][0], ""), path_id=int(tr[rtid][0]), nodes=nodes,
                        renderers=renderers, colliders=colliders))
    return out


def _prefab_name_match(name, names):
    """scene GameObject name -> known entry-prefab root name (`Foo`, `Foo(Clone)` / `Foo (Clone)`)."""
    name = str(name or "")
    if name in names:
        return True
    for suffix in ("(Clone)", " (Clone)"):
        checkpoint()
        if name.endswith(suffix) and name[:-len(suffix)].strip() in names:
            return True
    return False


def _source_kind(file):
    """data-folder file -> asset_graph source kind (scene | prefab | resources; bundles / StreamingAssets are added by
    asset_graph itself)."""
    base = os.path.basename(str(file)).lower()
    rel = str(file).replace(os.sep, "/").lower()
    if base.startswith("resources") or base in ("globalgamemanagers", "globalgamemanagers.assets", "unity default resources") \
            or "/resources/" in ("/" + rel):
        return "resources"
    return "prefab"


def _streaming_files(data_dir, skip=()):
    """non-bundle files under StreamingAssets (manifests, raw streaming data) -> sorted data-dir-relative paths.
    `skip` holds catalog / content-state files that get their own source rows."""
    root = os.path.join(data_dir, "StreamingAssets")
    if not os.path.isdir(root):
        return []
    out = []
    bundles = set(streaming_bundles(data_dir))
    skip = set(skip)
    for dirpath, dirnames, filenames in os.walk(root):
        checkpoint()
        dirnames.sort()
        for f in sorted(filenames):
            checkpoint()
            p = os.path.join(dirpath, f)
            if not os.path.isfile(p):
                continue
            rel = os.path.relpath(p, data_dir).replace(os.sep, "/")
            if rel in bundles or rel in skip or is_asset_bundle(p) or f.lower().endswith((".bundle", ".unity3d", ".assetbundle")):
                continue
            out.append(rel)
    return sorted(out)


def asset_graph(data_dir):
    """read-only content graph of a Unity install -> {sources, scenes, entry_prefabs, addressables}.

    sources: one row per serialized file / bundle / catalog / StreamingAssets file:
        kind             scene | prefab | bundle | catalog | content_state | resources | streaming
        file             data-dir-relative path ("/" separated)
        objects          serialized object count
        renderers_active active + enabled MeshRenderer / SkinnedMeshRenderer count (scene hierarchy rules)
        refs             entry prefabs this source contributes (prefab / resources / bundle); for a scene: the number of
                         active renderer objects named after a graph entry prefab (referenced prefab instances)
        objects_by_type  (bundle sources) serialized object counts by Unity class
        addresses        (bundle sources) catalog addresses that resolve to this bundle
        format / address_count / bundle_count  (catalog and content_state sources)
    scenes: the inventory scene records plus `prefab_instances` (the same scene `refs` value).
    entry_prefabs: every instantiable prefab root [{name, file, path_id, nodes, renderers, colliders}], sorted.
    addressables: the catalog reader result (address -> bundle -> contained objects via the bundle source rows).
    The graph never writes into the install; it only reads serialized files. IL2CPP installs return empty lists."""
    inv = inventory(data_dir)
    if not inv.get("supported", True):
        return dict(sources=[], scenes=[], entry_prefabs=[], supported=False, backend=inv.get("backend", "unknown"),
                    unity=inv.get("unity", ""), message=inv.get("message", ""))
    UnityPy = _unitypy()
    addr = addressables_data(data_dir)
    addresses_by_bundle = {}
    for rec in addr.get("addresses") or ():
        checkpoint()
        for b in rec.get("bundles") or ():
            checkpoint()
            addresses_by_bundle.setdefault(b, []).append(rec["address"])
    for v in addresses_by_bundle.values():
        checkpoint()
        v.sort()
    sources, entry = [], []

    def scan(rel, kind):
        p = os.path.join(data_dir, rel)
        try:
            env = UnityPy.load(p)
        except Exception:                                  # noqa: BLE001 - unreadable / encrypted source still shows as a row
            row = dict(kind=kind, file=rel, objects=0, renderers_active=0, refs=0)
            if kind == "bundle":
                row.update(objects_by_type={}, addresses=addresses_by_bundle.get(rel, []))
            sources.append(row)
            return
        roots = _prefab_roots(env)
        act = _scene_activity(env)
        counts = {}
        for o in env.objects:
            checkpoint()
            t = o.type.name
            counts[t] = counts.get(t, 0) + 1
        row = dict(kind=kind, file=rel, objects=len(env.objects), renderers_active=act["active_renderers"],
                   refs=len(roots), objects_by_type=counts)
        if kind == "bundle":
            row["addresses"] = addresses_by_bundle.get(rel, [])
        sources.append(row)
        for r in roots:
            checkpoint()
            e = dict(r)
            e["file"] = rel
            entry.append(e)

    for f in data_files(data_dir):
        checkpoint()
        if f.startswith("level") and f[5:].isdigit():
            continue
        scan(f, _source_kind(f))
    for rel in streaming_bundles(data_dir):
        checkpoint()
        scan(rel, "bundle")
    catalog_rows = []
    for c in addr.get("catalogs") or ():
        checkpoint()
        if c.get("error"):
            continue
        catalog_rows.append(dict(kind="catalog", file=c["file"], objects=0, renderers_active=0, refs=0,
                                 format=c.get("format", ""), address_count=int(c.get("address_count") or 0),
                                 bundle_count=int(c.get("bundle_count") or 0), resolved_bundles=int(c.get("resolved_bundles") or 0),
                                 locator_id=c.get("locator_id", ""), build_result_hash=c.get("build_result_hash", "")))
    for c in addr.get("content_state") or ():
        checkpoint()
        if c.get("error"):
            continue
        catalog_rows.append(dict(kind="content_state", file=c["file"], objects=0, renderers_active=0, refs=0,
                                 format=c.get("format", ""), bundle_count=int(c.get("bundle_count") or 0),
                                 resolved_bundles=int(c.get("resolved_bundles") or 0)))
    sources.extend(catalog_rows)
    for rel in _streaming_files(data_dir, skip={c["file"] for c in catalog_rows}):
        checkpoint()
        sources.append(dict(kind="streaming", file=rel, objects=0, renderers_active=0, refs=0))

    prefab_names = {r["name"] for r in entry}
    scenes = []
    for s in inv["scenes"]:
        checkpoint()
        env = UnityPy.load(os.path.join(data_dir, s["file"]))
        act = _scene_activity(env)
        hits = sum(1 for name in act["active_renderer_names"] if _prefab_name_match(name, prefab_names))
        rec = dict(s)
        rec["prefab_instances"] = hits
        scenes.append(rec)
        sources.append(dict(kind="scene", file=s["file"], objects=int(s.get("objects") or 0),
                            renderers_active=_scene_live_renderers(s), refs=hits))
    order = {"scene": 0, "catalog": 1, "content_state": 2, "prefab": 3, "bundle": 4, "resources": 5, "streaming": 6}
    sources.sort(key=lambda r: (order.get(r["kind"], 9), str(r["file"])))
    entry.sort(key=lambda r: (str(r.get("file") or ""), str(r.get("name") or ""), int(r.get("path_id") or 0)))
    # the report keeps the address -> bundle map and per-bundle source rows; the raw unresolved/bundle_refs lists are
    # summarized (the complete data stays in addressables_data(), which the graph is built from).
    graph_addr = {k: v for k, v in addr.items() if k not in ("bundle_refs", "unresolved", "addresses")}
    graph_addr["addresses"] = [r for r in (addr.get("addresses") or ()) if r.get("bundles")]
    graph_addr["address_count"] = int(addr.get("address_count") or 0)
    graph_addr["unmapped_address_count"] = graph_addr["address_count"] - len(graph_addr["addresses"])
    graph_addr["bundle_refs"] = {k: dict(file=v.get("file", ""), bundle_name=v.get("bundle_name", ""),
                                         sources=v.get("sources", []), address_count=len(v.get("addresses") or ()))
                                 for k, v in (addr.get("bundle_refs") or {}).items()}
    graph_addr["unresolved"] = list(addr.get("unresolved") or ())[:64]
    graph_addr["unresolved_count"] = len(addr.get("unresolved") or ())
    return dict(sources=sources, scenes=scenes, entry_prefabs=entry, addressables=graph_addr)


def input_files(data_dir, scene_file):
    """files the export reads (scene + all asset files + their .resS / .resource streams + StreamingAssets bundles) -> [(name, size)];
    cache key input."""
    out = []
    for f in sorted(os.listdir(data_dir)):
        checkpoint()
        p = os.path.join(data_dir, f)
        if not os.path.isfile(p) or f.startswith("._"):          # macOS resource forks of a copied install are not game data
            continue
        if f == scene_file or f.endswith((".assets", ".resS", ".resource")) or f in ("globalgamemanagers", "unity default resources"):
            out.append((f, os.path.getsize(p)))
    if (re.fullmatch(r"level[0-9]+", scene_file)
            and not os.path.isfile(os.path.join(data_dir, scene_file))
            and os.path.isfile(os.path.join(data_dir, "data.unity3d"))):
        out.append(("data.unity3d", os.path.getsize(os.path.join(data_dir, "data.unity3d"))))
    for f in streaming_bundles(data_dir):
        checkpoint()
        p = os.path.join(data_dir, f)
        if os.path.isfile(p):
            out.append((f, os.path.getsize(p)))
    for f in list(addressables_catalog_files(data_dir)) + list(addressables_content_state_files(data_dir)):
        checkpoint()
        p = os.path.join(data_dir, f)
        if os.path.isfile(p) and all(x[0] != f for x in out):
            out.append((f, os.path.getsize(p)))
    return out


def cache_key(data_dir, scene_file, opts):
    """converter rev + sha1 over the input files' content + options -> short hex (deterministic)."""
    h = hashlib.sha1()
    h.update(("%s|%s|%s" % (profile_revision(opts.get("profile")), scene_file, json.dumps(opts, sort_keys=True))).encode())
    for f, size in input_files(data_dir, scene_file):
        checkpoint()
        h.update(("%s:%d:" % (f, size)).encode())
        with open(os.path.join(data_dir, f), "rb") as fh:
            while True:
                checkpoint()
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


def renderer_key(reader):
    """File-qualified renderer identity; path IDs alone collide across bundle files."""
    return (os.path.basename(reader.assets_file.name), reader.path_id)


def lod_excluded_renderers(objects, profile=None):
    """Keep the first serialized LOD of enabled groups, independent of object names.

    Disabled groups do not control renderer visibility. A renderer shared with any
    LOD0 remains visible, including when another group's lower LOD references it.
    """
    if not ((profile or {}).get("renderers", {}) or {}).get("lod0_only", False):
        return set()
    keep, lower = set(), set()
    for obj in objects:
        checkpoint()
        if obj.type.name != "LODGroup":
            continue
        group = obj.read()
        if not getattr(group, "m_Enabled", True):
            continue
        for index, lod in enumerate(getattr(group, "m_LODs", ()) or ()):
            checkpoint()
            for entry in getattr(lod, "renderers", ()) or ():
                checkpoint()
                key = _ptr_key(getattr(entry, "renderer", entry))
                if key is not None:
                    (keep if index == 0 else lower).add(key)
    return lower - keep


def renderer_visibility_reason(reader, data, excluded=(), profile=None, path=""):
    """Engine visibility first; optional profile path exclusions for runtime facts."""
    cfg = (profile or {}).get("renderers", {}) or {}
    if cfg.get("skip_force_rendering_off", False) and (getattr(data, "m_ForceRenderingOff", False) or getattr(data, "forceRenderingOff", False)):
        return "force_rendering_off"
    if cfg.get("skip_shadows_only", False) and getattr(data, "m_CastShadows", 1) == 3:
        return "shadows_only"
    if excluded and renderer_key(reader) in excluded:
        return "lod"
    if path and any(path == p or path.startswith(p + "/") for p in cfg.get("hide_paths", ())):
        return "hidden_path"
    return ""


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


def normalize_skin_weights(indices, weights, bone_count):
    """One Unity vertex's bone influences -> exactly 4 (index tuple, weight tuple), or None when no usable influence exists.

    Unity's fixed `m_Skin` (BoneWeights4: 4 indices + 4 weights) and the variable-bone-weights blob (an arbitrary number of influences
    per vertex) both arrive here as index / weight sequences. Invalid (negative / NaN / non-finite) and out-of-range influences are
    dropped, the 4 strongest are kept (stable order for equal weights), the rest are truncated and the kept weights are renormalised
    to sum 1. Unused slots are index 0 / weight 0, exactly the SKIN record contract. The default 0 / 0 slot is also what a vertex
    without any usable weight gets (the static bake falls back to the renderer transform)."""
    pairs = []
    for bidx, w in zip(indices or (), weights or ()):
        checkpoint()
        try:
            bidx, w = int(bidx), float(w)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(w) or w <= 0.0 or not 0 <= bidx < int(bone_count):
            continue
        pairs.append((bidx, w))
    if not pairs:
        return None
    pairs.sort(key=lambda p: -p[1])                            # Python's sort is stable: equal weights keep Unity's order
    top = pairs[:4]
    total = sum(w for _, w in top)
    if total <= 0.0 or not math.isfinite(total):
        return None
    out_i, out_w = [0, 0, 0, 0], [0.0, 0.0, 0.0, 0.0]
    for k, (bidx, w) in enumerate(top):
        checkpoint()
        out_i[k], out_w[k] = bidx, w / total
    return tuple(out_i), tuple(out_w)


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
            checkpoint()
            w, bp = bone_world[i], bind_poses[i]
            combos.append(mat_mul(w, bp) if w is not None and bp is not None else None)
    out_v, out_n = [], []
    for k, p in enumerate(verts):
        checkpoint()
        m, total = None, 0.0
        if skinned:
            acc = [[0.0] * 4 for _ in range(4)]
            for bidx, w in zip(bi[k], bw[k]):
                checkpoint()
                try:
                    bidx, w = int(bidx), float(w)
                except (TypeError, ValueError):
                    continue
                if w == 0.0 or not 0 <= bidx < len(combos) or combos[bidx] is None:
                    continue
                src = combos[bidx]
                for i in range(4):
                    checkpoint()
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


# ───────────────────────── leaf cache (beta.26): converted results shared by every level of a game ─────────────────────────
# Prefab / material textures are re-encoded for every level although they are the same pixels. The cache stores the DXT chain keyed by the content hash of the
# RGBA input + the encoder identity (unitytex.py source + numpy version), so a hit returns exactly the bytes the encoder would produce (byte-identical packs)
# and any converter change simply misses. Folder: <cache dir>/unity-leaf (set by build_cached; GSVR_UNITY_LEAF_DIR overrides, GSVR_UNITY_LEAF=0 disables).
# Files are not packs (cacheprune never sees them: it only scans files directly in the cache dir); the folder is bounded by an LRU trim (hit = mtime touch).
LEAF_MAX_BYTES = int(float(os.environ.get("GSVR_UNITY_LEAF_MAX_GB", "3") or 3) * (1 << 30))
_LEAF = dict(dir=os.environ.get("GSVR_UNITY_LEAF_DIR", ""), ver=None, trimmed=set(), lock=__import__("threading").Lock(), hits=0, misses=0)


def set_leaf_dir(directory):
    """folder of the cross-level leaf cache ('' = off). build_cached points it at <cache dir>/unity-leaf."""
    if not os.environ.get("GSVR_UNITY_LEAF_DIR"):
        _LEAF["dir"] = directory or ""


def _leaf_enabled():
    return bool(_LEAF["dir"]) and os.environ.get("GSVR_UNITY_LEAF", "1").strip().lower() not in ("0", "false", "no", "off")


def _leaf_version():
    if _LEAF["ver"] is None:
        h = hashlib.sha1(b"leaf1")
        try:
            import numpy
            h.update(numpy.__version__.encode())
        except Exception:                                      # noqa: BLE001
            h.update(b"nonumpy")
        try:
            with builtins.open(unitytex.__file__.replace(".pyc", ".py"), "rb") as fh:
                h.update(fh.read())
        except Exception:                                      # noqa: BLE001
            h.update(("unitytex:" + str(getattr(unitytex, "__file__", ""))).encode())
        _LEAF["ver"] = h.hexdigest()[:16]
    return _LEAF["ver"]


def _leaf_key(kind, fmt, w, h, mips, data):
    if not _leaf_enabled():
        return None
    hh = hashlib.sha1(("%s|%s|%d|%d|%d|%d|%d|" % (_leaf_version(), kind, fmt, w, h, mips, len(data))).encode())
    hh.update(bytes(data) if not isinstance(data, (bytes, bytearray, memoryview)) else data)
    return "%s-%s" % (kind, hh.hexdigest())


def _leaf_path(key):
    return os.path.join(_LEAF["dir"], key + ".leaf")


def leaf_get(key):
    """cached bytes or None (missing / truncated / hash mismatch = miss; never an error)."""
    if key is None:
        return None
    p = _leaf_path(key)
    try:
        with builtins.open(p, "rb") as fh:
            b = fh.read()
        if len(b) < 28 or b[:4] != b"GLF1":
            raise ValueError("header")
        n = struct.unpack("<Q", b[4:12])[0]
        body = b[28:]
        if n != len(body) or hashlib.sha1(body).digest()[:16] != b[12:28]:
            raise ValueError("sum")
    except Exception:                                          # noqa: BLE001
        _LEAF["misses"] += 1
        return None
    try:
        os.utime(p, None)
    except OSError:
        pass
    _LEAF["hits"] += 1
    return body


def leaf_put(key, data):
    if key is None:
        return
    d = _LEAF["dir"]
    try:
        os.makedirs(d, exist_ok=True)
        data = bytes(data)
        tmp = os.path.join(d, "%s.%d.%d.tmp" % (key, os.getpid(), threading.get_ident()))
        with builtins.open(tmp, "wb") as fh:
            fh.write(b"GLF1" + struct.pack("<Q", len(data)) + hashlib.sha1(data).digest()[:16] + data)
        os.replace(tmp, _leaf_path(key))
    except Exception:                                          # noqa: BLE001 - a cache that cannot be written is just a miss
        return
    leaf_trim(d)


def leaf_trim(directory, max_bytes=None, force=False):
    """LRU trim to max_bytes (default LEAF_MAX_BYTES): oldest mtime first. Runs at most once per folder per process unless forced."""
    with _LEAF["lock"]:
        if directory in _LEAF["trimmed"] and not force:
            return 0
        _LEAF["trimmed"].add(directory)
    cap = LEAF_MAX_BYTES if max_bytes is None else max_bytes
    files = []
    try:
        for e in os.scandir(directory):
            checkpoint()
            if e.is_file() and e.name.endswith(".leaf"):
                st = e.stat()
                files.append((st.st_mtime, st.st_size, e.path))
    except OSError:
        return 0
    total = sum(f[1] for f in files)
    freed = 0
    for _mt, sz, fp in sorted(files):
        checkpoint()
        if total <= cap:
            break
        try:
            os.remove(fp)
            total -= sz
            freed += sz
        except OSError:
            pass
    return freed


def compress_texture(r, enabled=True, stats=None):
    """pack format v2: re-encode a decoded RGBA32 texture dict (the _decode_texture result) as DXT1 / DXT5 when unitytex.choose_format says so.
    The dict gets fmt (0 / 1 / 2) and data in that format; fmt stays 0 (RGBA32) for lightmaps, tiny, point-filtered pixel art and sizes that are
    not a multiple of 4. A failure (no numpy) keeps RGBA32."""
    if r is None:
        return r
    r.setdefault("fmt", 0)
    if not enabled:
        return r
    fmt = unitytex.choose_format(r["w"], r["h"], bool(r["flags"] & 1), bool(r["flags"] & 4), bool(r["flags"] & TEXI_LIGHTMAP))
    if fmt == 0:
        return r
    try:
        before = len(r["data"])
        lk = _leaf_key("dxt", fmt, r["w"], r["h"], r["mips"], r["data"])
        enc = leaf_get(lk)
        if enc is None:
            enc = unitytex.encode_chain(r["data"], r["w"], r["h"], r["mips"], fmt)
            leaf_put(lk, enc)
        r["data"] = enc
        r["fmt"] = fmt
        if stats is not None:
            stats["dxt"] = stats.get("dxt", 0) + 1
            stats["rgba_bytes"] = stats.get("rgba_bytes", 0) + before
            stats["dxt_bytes"] = stats.get("dxt_bytes", 0) + len(r["data"])
    except ImportError:
        pass
    return r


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
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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
            checkpoint()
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
    all_items = dict(spec.get("items", {}))
    cd = spec.get("charm_defaults") or {}                      # "charm_items": {icon name: prefab name} rendered fitted at their own (smaller) size
    for icon, prefab in sorted((spec.get("charm_items") or {}).items()):
        checkpoint()
        if icon not in all_items:
            all_items[icon] = dict(prefab=prefab, fit=bool(cd.get("fit", True)), pad=float(cd.get("pad", 0.1)), size=int(cd.get("size", size)))
    for icon, item in all_items.items():
        checkpoint()
        isz = int(item.get("size", size)) if isinstance(item, dict) else size
        if isinstance(item, dict):
            prefab, fit, pad = item.get("prefab", ""), bool(item.get("fit")), float(item.get("pad", 0.0))
        else:
            prefab, fit, pad = item, False, 0.0
        root_go = next((g for g in gobj.values() if g.read().m_Name == prefab), None)
        if root_go is None or root_go.path_id not in go_t:
            log("icon_renders: prefab %r not found" % prefab)
            continue
        root = go_t[root_go.path_id]
        rgba = np.zeros((isz, isz, 4), dtype=np.float32)
        zbuf = np.full((isz, isz), np.inf, dtype=np.float32)
        tris = []                                             # (sprite first) -> list of (verts3, uvs, mat or sprite colour, kind)
        fit_verts = []                                        # prefab-space mesh vertices for the fit bounds (no sprites)
        for r in rends:
            checkpoint()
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
                    checkpoint()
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
                checkpoint()
                info = mat_info(d.m_Materials[min(si, len(d.m_Materials) - 1)]) if d.m_Materials else None
                if info is None:
                    continue
                for t in range(0, len(sub) - 2, 3):
                    checkpoint()
                    a, b, c2 = sub[t], sub[t + 1], sub[t + 2]
                    tris.append((1, [vw[a], vw[b], vw[c2]], [mesh["uv"][a], mesh["uv"][b], mesh["uv"][c2]], info))
        icx, icy, iext = cx, cy, ext
        if fit and fit_verts:
            x0, x1 = min(v[0] for v in fit_verts), max(v[0] for v in fit_verts)
            y0, y1 = min(v[1] for v in fit_verts), max(v[1] for v in fit_verts)
            if x1 - x0 > 1e-9 or y1 - y0 > 1e-9:
                icx, icy, iext = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) * (1.0 + pad)
        ys, xs = np.mgrid[0:isz, 0:isz]
        px = icx - iext / 2 + (xs + 0.5) / isz * iext
        py = icy + iext / 2 - (ys + 0.5) / isz * iext
        tris.sort(key=lambda x: x[0])
        for kind, v, uv, info in tris:
            checkpoint()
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
            checkpoint()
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
        checkpoint()
        off = len(atlases)
        atlases.extend(descs)
        gl = {gg["m_Index"]: gg for gg in ft.get("m_GlyphTable", [])}
        for c in ft.get("m_CharacterTable", []):
            checkpoint()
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
        checkpoint()
        if fname.startswith("_"):
            continue
        env = UnityPy.load(os.path.join(data_dir, fs["file"]))
        for o in env.objects:
            checkpoint()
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
                    checkpoint()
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
                    checkpoint()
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
                checkpoint()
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
        checkpoint()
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
            checkpoint()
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


def _pcm_from_wav_py(wav, rate_cap):
    """Pure Python reference (beta.25 code, kept for the byte-identity tests and as the no-numpy fallback). WAV bytes -> dict(rate, pcm float32 mono) (RMS-free channel average + box rate reduction) or None."""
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




def _wav_parse(wav):
    """WAV bytes -> (channels, sample width, rate, raw frames) or None (not a readable PCM WAV)."""
    import io, wave
    try:
        with wave.open(io.BytesIO(bytes(wav))) as w:
            return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())
    except Exception:                                          # noqa: BLE001
        return None


def _pcm_mix_np(raw, ch, sw, step):
    """numpy mix of interleaved 8 / 16 bit PCM -> float32 LE mono bytes. Same arithmetic as the Python loops of _pcm_from_wav_py:
    8 bit = (b - 128) << 8, channel average = int(sum / ch) (truncation toward zero), box reduction = int(sum / len(chunk)) with a shorter last chunk,
    then x / 32768.0 packed as float32."""
    import numpy as np
    if sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.int32) - 128) << 8
    else:
        if len(raw) % 2:
            raise ValueError("buffer size must be a multiple of element size")      # what array.frombytes raised
        a = np.frombuffer(raw, dtype="<i2")
    a = a.astype(np.int64)
    if ch > 1:
        n = (len(a) // ch) * ch
        mono = np.trunc(a[:n].reshape(-1, ch).sum(axis=1) / float(ch)).astype(np.int64)
    else:
        mono = a
    if step > 1:
        full = (len(mono) // step) * step
        parts = []
        if full:
            parts.append(np.trunc(mono[:full].reshape(-1, step).sum(axis=1) / float(step)).astype(np.int64))
        if full < len(mono):
            tail = mono[full:]
            parts.append(np.array([int(tail.sum() / len(tail))], dtype=np.int64))
        mono = np.concatenate(parts) if parts else mono[:0]
    return (mono.astype(np.float64) / 32768.0).astype("<f4").tobytes()


# Optional Rust kernel (tools/native/rust/gsvr_pcm, built by tools/native/build_rust.sh): opt-in with GSVR_RUST_PCM=1, default OFF. The library is a plain
# C-ABI shared library loaded with ctypes (gsvr_pcm.dll in the Windows build: <bundle>/tools/native, gsvr_pcm.dylib / .so from a source tree). Missing file,
# wrong architecture, wrong ABI number or a failed self-test (32 random WAV shapes against the numpy path, byte compare) all mean "numpy", silently.
_RUST_PCM = [None, False]            # [mix function or None, tried]


def _rust_pcm_dirs():
    here = os.path.dirname(os.path.abspath(__file__))
    ds = [os.environ.get("GSVR_RUST_PCM_DIR", "")]
    if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"):
        ds.append(os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), "tools", "native"))
    ds += [os.path.join(os.path.dirname(here), "tools", "native"), os.path.join(here, "tools", "native")]
    return [d for d in ds if d]


def _rust_pcm_load():
    """-> mix(raw, ch, sw, step) -> float32 LE bytes, or None."""
    if _RUST_PCM[1]:
        return _RUST_PCM[0]
    _RUST_PCM[1] = True
    if sys.byteorder != "little":
        return None
    try:
        import ctypes
        names = ("gsvr_pcm.dll",) if sys.platform == "win32" else (("gsvr_pcm.dylib", "gsvr_pcm.so") if sys.platform == "darwin" else ("gsvr_pcm.so",))
        lib = None
        for d in _rust_pcm_dirs():
            checkpoint()
            for n in names:
                checkpoint()
                fp = os.path.join(d, n)
                if os.path.isfile(fp):
                    lib = ctypes.CDLL(fp)
                    break
            if lib is not None:
                break
        if lib is None:
            return None
        lib.gsvr_pcm_abi.restype = ctypes.c_uint32
        if lib.gsvr_pcm_abi() != 1:
            return None
        lib.gsvr_pcm_out_len.argtypes = [ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        lib.gsvr_pcm_out_len.restype = ctypes.c_int64
        lib.gsvr_pcm_mix.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t]
        lib.gsvr_pcm_mix.restype = ctypes.c_int64

        def mix(raw, ch, sw, step):
            raw = bytes(raw)
            n = lib.gsvr_pcm_out_len(len(raw), ch, sw, step)
            if n < 0:
                raise OSError("gsvr_pcm: bad arguments")
            buf = ctypes.create_string_buffer(max(1, 4 * n))
            got = lib.gsvr_pcm_mix(raw, len(raw), ch, sw, step, ctypes.cast(buf, ctypes.c_void_p), n)
            if got != n:
                raise OSError("gsvr_pcm: mix failed")
            return buf.raw[:4 * n]
        import random
        rnd = random.Random(26)
        for _ in range(32):                                    # self-test: the library must reproduce the numpy path exactly
            checkpoint()
            ch, sw, step = rnd.choice((1, 2, 3, 6)), rnd.choice((1, 2)), rnd.choice((1, 2, 3, 4, 7))
            raw = bytes(rnd.randrange(256) for _k in range(rnd.randrange(0, 700) * ch * sw))
            if mix(raw, ch, sw, step) != _pcm_mix_np(raw, ch, sw, step):
                return None
        _RUST_PCM[0] = mix
    except Exception:                                          # noqa: BLE001 - an optional speed-up must never cost a conversion
        _RUST_PCM[0] = None
    return _RUST_PCM[0]


def _pcm_rust():
    if os.environ.get("GSVR_RUST_PCM", "").strip().lower() not in ("1", "true", "yes"):
        return None
    return _rust_pcm_load()


def rust_pcm_smoke(out_path):
    """win_smoke item `rust_pcm`: writes {env, loaded, cases, equal} to out_path. rc 0 = env off (nothing required) or (library loaded AND every case equals the Python reference); rc 1 otherwise."""
    import json, random, struct
    env_on = os.environ.get("GSVR_RUST_PCM", "").strip().lower() in ("1", "true", "yes")
    lib = _pcm_rust()
    rnd = random.Random(26)
    cases = 0; bad = 0
    for ch, bits, rate in ((1, 8, 8000), (2, 16, 44100), (2, 16, 48000), (6, 16, 48000), (1, 16, 22050)):
        checkpoint()
        n = 3000
        raw = bytes(rnd.randrange(256) for _ in range(n * ch * (bits // 8)))
        wav = b"RIFF" + struct.pack("<I", 36 + len(raw)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, ch, rate, rate * ch * bits // 8, ch * bits // 8, bits) + b"data" + struct.pack("<I", len(raw)) + raw
        a = _pcm_from_wav(wav, 22050); b = _pcm_from_wav_py(wav, 22050)
        cases += 1
        if (a is None) != (b is None) or (a is not None and (a["rate"] != b["rate"] or bytes(memoryview(a["pcm"])) != bytes(memoryview(b["pcm"])))):
            bad += 1
    res = {"env": env_on, "loaded": lib is not None, "cases": cases, "mismatch": bad}
    with open(out_path, "w") as f:
        json.dump(res, f)
    print("rust_pcm_smoke", json.dumps(res))
    return 0 if (bad == 0 and (lib is not None or not env_on)) else 1


def _pcm_from_wav(wav, rate_cap):
    """WAV bytes -> dict(rate, pcm float32 mono) (RMS-free channel average + box rate reduction) or None. numpy path; byte-identical to _pcm_from_wav_py."""
    hdr = _wav_parse(wav)
    if hdr is None:
        return None
    ch, sw, sr, raw = hdr
    if ch < 1 or sw not in (1, 2):
        return None
    step = max(1, sr // rate_cap)
    if step > 1:
        sr //= step
    mix = _pcm_rust()
    if mix is not None:
        try:
            if sw == 2 and len(raw) % 2:
                raise ValueError("buffer size must be a multiple of element size")
            return dict(rate=sr, pcm=mix(raw, ch, sw, step))
        except ValueError:
            raise
        except Exception:                                      # noqa: BLE001 - any native failure -> numpy
            pass
    return dict(rate=sr, pcm=_pcm_mix_np(raw, ch, sw, step))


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
            checkpoint()
            m = RGBM_K * _A22[rgba_bytes[4 * i + 3]]
            out[3 * i] = m * _LIN[rgba_bytes[4 * i]]
            out[3 * i + 1] = m * _LIN[rgba_bytes[4 * i + 1]]
            out[3 * i + 2] = m * _LIN[rgba_bytes[4 * i + 2]]
    elif enc == "dldr":
        for i in range(n):
            checkpoint()
            out[3 * i] = DLDR_K * _LIN[rgba_bytes[4 * i]]
            out[3 * i + 1] = DLDR_K * _LIN[rgba_bytes[4 * i + 1]]
            out[3 * i + 2] = DLDR_K * _LIN[rgba_bytes[4 * i + 2]]
    elif enc == "hdr8":
        for i in range(n):
            checkpoint()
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
            checkpoint()
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = v[4 * i], v[4 * i + 1], v[4 * i + 2]
    elif fmt == LM_FMT_FLOAT:
        v = struct.unpack("<%df" % (4 * n), data[:16 * n])
        for i in range(n):
            checkpoint()
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = v[4 * i], v[4 * i + 1], v[4 * i + 2]
    elif fmt == LM_FMT_E5:
        for i, (e,) in enumerate(struct.iter_unpack("<I", data[:4 * n])):
            checkpoint()
            sc = 2.0 ** ((e >> 27) - 24)
            out[3 * i], out[3 * i + 1], out[3 * i + 2] = (e & 0x1FF) * sc, ((e >> 9) & 0x1FF) * sc, ((e >> 18) & 0x1FF) * sc
    else:
        raise UnityGameError("hdr format %s" % fmt)
    rows = [out[3 * w * y:3 * w * (y + 1)] for y in range(h)]            # bottom-up -> top-down
    res = array.array("f")
    for r in reversed(rows):
        checkpoint()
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
        checkpoint()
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


def _load_dll_folder(gen, dll_dir, log=None):
    """Load every *.dll one by one; an assembly TypeTreeGenerator cannot load is skipped and logged, the rest keep working.
    Returns {dll file: error} (empty when all loaded)."""
    failed = {}
    try:
        files = sorted(f for f in os.listdir(dll_dir) if f.lower().endswith(".dll") and not f.startswith("._"))   # "._X.dll" = macOS resource fork of a copied install
    except OSError:
        return failed
    for f in files:
        checkpoint()
        try:
            with open(os.path.join(dll_dir, f), "rb") as fh:
                gen.load_dll(fh.read())
        except Exception as e:                                 # noqa: BLE001 - one bad assembly must not lose the others
            failed[f] = str(e)[:160]
            if log:
                log("dataobjects: TypeTreeGenerator cannot load %s (%s); assembly skipped" % (f, failed[f]))
    return failed


TYPEDB_FLUSH_EVERY = 50                                        # new classes buffered before the type database file is rewritten


class _TypeTreeGen:
    """TypeTreeGenerator facade: records the DLLs that failed to load and logs a type tree that the native generator cannot build
    (a missing reference assembly, e.g. an editor-only dll) once per class instead of failing the whole DATA export.

    Some TypeTreeGeneratorAPI builds return None from `get_nodes_up` (the native call logs an internal error but does not raise), so
    the facade falls back to the same generator's JSON form and builds the UnityPy node tree from it. A class that fails both ways is
    logged once and skipped.

    Two layout bugs are repaired here, both seen on Unity 2022 Mono games:
    * `string[]` is emitted as a `string` node whose Array data child is `string`; UnityPy then reads the array as ONE length-prefixed
      C# string (its `FUNCTION_READ_MAP["string"]` branch) and the next fields desync. Rename that parent node to `vector`, the type
      the generator already uses for every other List / T[] layout.
    * a multidimensional array (`float[,,]`) is emitted as a scalar even though Unity does not serialize it at all. The default
      AssetsTools backend therefore cannot read StartOfRound / RoundManager. A lazy AssetStudio tree (the same assembly / class
      layout, different serializer) is used per class when the primary tree still desyncs; it omits the non-serialized member."""

    def __init__(self, gen, log=None, unity_version=""):
        self._gen, self.log = gen, log
        self._unity_version = str(unity_version or "")
        self._dll_dir = ""
        self._dll_fingerprint = None
        self._alt_gen = None
        self._alt_failed = False
        self._typedbs = {}
        self.load_errors, self.node_errors = {}, {}
        self.read_fallbacks = {}

    def load_dll_folder(self, dll_dir):
        self._dll_dir = dll_dir or ""
        self._dll_fingerprint = fingerprint(dll_dir) if dll_dir else None
        self.load_errors = _load_dll_folder(self._gen, dll_dir, self.log)
        return self.load_errors

    @staticmethod
    def _drop_repeated_managed_refs(root):
        """TypeTreeGeneratorAPI emits a `ManagedReferencesRegistry` block after every class in the inheritance chain, but Unity
        serializes only one (at the end). Drop the earlier root-level blocks: without this, a ScriptableObject whose base class
        also has the registry reads past its own data (the Megabonk decomp export uses the same workaround)."""
        kids = list(getattr(root, "m_Children", None) or ()) if root is not None else []
        refs = [i for i, c in enumerate(kids) if getattr(c, "m_Type", "") == "ManagedReferencesRegistry"]
        if len(refs) <= 1:
            return root
        keep = refs[-1]
        root.m_Children = [c for i, c in enumerate(kids) if i == keep or getattr(c, "m_Type", "") != "ManagedReferencesRegistry"]
        return root

    @staticmethod
    def _repair_string_arrays(root):
        """Turn a generated `string` node that really is a `string[]` into `vector` (recursive, bottom-up). The root then carries
        `_repaired_string_arrays` so the reader can skip the native boost path, which silently reads an empty array as one empty
        string (4 bytes, same size, no error) and a non-empty one as a desync. Returns the root."""
        def walk(n):
            changed = False
            for c in getattr(n, "m_Children", None) or ():
                checkpoint()
                changed = walk(c) or changed
            if getattr(n, "m_Type", "") == "string":
                kids = list(getattr(n, "m_Children", None) or ())
                if len(kids) == 1 and getattr(kids[0], "m_Type", "") == "Array":
                    data = list(getattr(kids[0], "m_Children", None) or ())
                    if len(data) >= 2 and getattr(data[1], "m_Type", "") == "string":
                        n.m_Type = "vector"
                        changed = True
            if changed:
                try:
                    n._repaired_string_arrays = True
                except Exception:                              # noqa: BLE001 - exotic / frozen node type
                    pass
            return changed
        walk(root)
        return root

    @staticmethod
    def _nodes_from_json(gen, asm, full):
        from UnityPy.helpers.TypeTreeNode import TypeTreeNode
        raw = gen.get_nodes_as_json(asm, full)
        if not raw:
            raise ValueError("empty type tree JSON")
        nodes = json.loads(raw)
        if not isinstance(nodes, list) or not nodes:
            raise ValueError("empty type tree")
        return TypeTreeNode.from_list(nodes)

    @staticmethod
    def _nodes_from(gen, asm, full, db=None):
        """repaired node tree of one class. With a persistent type database `db` the raw generator output (before the repairs, which
        mutate it) is read from / written to disk, so a later level / companion start does not run the generator for that class again."""
        nodes = None
        if db is not None:
            try:
                cached = db.get(asm, full)
                if cached:
                    from UnityPy.helpers.TypeTreeNode import TypeTreeNode
                    nodes = TypeTreeNode.from_list(cached)
            except Exception:                                  # noqa: BLE001 - a bad database entry is regenerated, never an error
                nodes = None
        if nodes is None:
            native = None
            try:
                nodes = gen.get_nodes_up(asm, full)
            except Exception as e:                             # noqa: BLE001 - retry through the JSON twin below
                native, nodes = e, None
            if nodes is None:
                try:
                    nodes = _TypeTreeGen._nodes_from_json(gen, asm, full)
                except Exception as e:                         # noqa: BLE001
                    raise (native or e)
            if db is not None:
                try:
                    db.put(asm, full, flat_nodes(nodes))
                except Exception:                              # noqa: BLE001 - the database is an optimisation only
                    pass
        return _TypeTreeGen._repair_string_arrays(_TypeTreeGen._drop_repeated_managed_refs(nodes))

    def _typedb(self, backend="primary"):
        """persistent type database of this DLL folder + Unity version (None: disabled / no DLL folder)."""
        if not self._dll_dir or not self._unity_version:
            return None
        if backend not in self._typedbs:
            self._typedbs[backend] = typedb_for(typedb_key(self._dll_dir, self._unity_version, backend))
        return self._typedbs[backend]

    def _note_db_write(self, db):
        if db is not None and db.pending() >= TYPEDB_FLUSH_EVERY:
            db.flush()

    def get_nodes_up(self, asm, full):
        try:
            if self._dll_fingerprint is not None:
                db = self._typedb("primary")

                def build():
                    nodes = self._nodes_from(self._gen, asm, full, db=db) if db is not None else self._nodes_from(self._gen, asm, full)
                    self._note_db_write(db)
                    return nodes
                return parsed_nodes_single_flight((self._dll_fingerprint, self._unity_version, asm, full), build)
            return self._nodes_from(self._gen, asm, full)
        except Exception as err:                               # noqa: BLE001
            key = (str(asm or ""), str(full or ""))
            if key not in self.node_errors:
                self.node_errors[key] = str(err)[:160]
                if self.log:
                    self.log("dataobjects: TypeTreeGenerator cannot build %s:%s (%s); class skipped" % (key[0] or "?", key[1] or "?", self.node_errors[key]))
            raise err

    def _alternate_generator(self):
        """Lazy second class-layout backend, loaded from the same DLL folder. Empty / broken = None (primary stays in use)."""
        if self._alt_gen is not None:
            return self._alt_gen
        if self._alt_failed or not self._dll_dir or not self._unity_version:
            return None
        try:
            from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
            alt = TypeTreeGenerator(self._unity_version, "AssetStudio")
            _load_dll_folder(alt, self._dll_dir, self.log)
            self._alt_gen = alt
            return alt
        except Exception as e:                                 # noqa: BLE001 - optional fallback, primary still works
            self._alt_failed = True
            if self.log:
                self.log("dataobjects: alternate TypeTreeGenerator unavailable (%s)" % str(e)[:120])
            return None

    def alt_nodes_up(self, asm, full):
        """Nodes from the alternate assembly layout, or None when it is unavailable / also cannot build the class."""
        alt = self._alternate_generator()
        if alt is None:
            return None
        try:
            db = self._typedb("alt")
            nodes = self._nodes_from(alt, asm, full, db=db) if db is not None else self._nodes_from(alt, asm, full)
            self._note_db_write(db)
            return nodes
        except Exception:                                      # noqa: BLE001 - caller keeps the primary error
            return None

    def note_read_fallback(self, asm, full, how):
        self.read_fallbacks[str(asm or "") + ":" + str(full or "")] = how

    def __getattr__(self, name):
        return getattr(self._gen, name)


def dummy_assembly_dir(data_dir, dummy_assemblies=""):
    """folder of Cpp2IL dummy assemblies for an IL2CPP install ('' when none). An explicit path wins; otherwise `<install>/dummy`,
    `<data>/dummy` and `dummy` next to the install folder are accepted, so a game prepared once works without repeating the flag."""
    if dummy_assemblies:
        p = os.path.abspath(os.path.expanduser(str(dummy_assemblies)))
        return p if os.path.isdir(p) else ""
    d = os.path.abspath(str(data_dir or "."))
    root = os.path.dirname(d)
    for p in (os.path.join(root, "dummy"), os.path.join(os.path.dirname(root), "dummy"), os.path.join(d, "dummy")):
        checkpoint()
        if os.path.isdir(p):
            return p
    return ""


_TTG_LAST_ERROR = [""]      # the last reason _text_generator returned None (shown in the build error: the converter used to swallow it)


def _text_generator(data_dir, unity_version, log=None, dummy_assemblies=""):
    """UnityPy TypeTreeGenerator for the game's MonoBehaviour types or None (not installed / failed).

    Mono: Managed/*.dll. IL2CPP: the Cpp2IL dummy assemblies (dll_empty output, generated outside git) are fed through the same
    per-file loader as a Mono game, so the normal TypeTreeGenerator path works unchanged. Without dummy assemblies an IL2CPP install
    gets no generator and the export skips MonoBehaviours with a counted log (built-in types still export)."""
    try:
        from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
        g = _TypeTreeGen(TypeTreeGenerator(str(unity_version)), log, str(unity_version))
        mdir = os.path.join(data_dir, "Managed")
        if os.path.isdir(mdir):
            g.load_dll_folder(mdir)
        elif describe(data_dir).get("backend") == BACKEND_IL2CPP:
            ddir = dummy_assembly_dir(data_dir, dummy_assemblies)
            if not ddir:
                if log:
                    log("dataobjects: IL2CPP: no dummy assemblies (Cpp2IL dll_empty); MonoBehaviours skipped")
                return None
            g.load_dll_folder(ddir)
            if log:
                log("dataobjects: IL2CPP: loaded dummy assemblies from %s" % ddir)
        else:
            try:
                g.load_local_game(os.path.dirname(os.path.normpath(data_dir)))
            except Exception as e:                             # noqa: BLE001
                if log:
                    log("dataobjects: TypeTreeGenerator cannot load the game (%s)" % str(e)[:120])
                return None
        return g
    except Exception as e:                                     # noqa: BLE001
        import traceback
        _TTG_LAST_ERROR[0] = "%s: %s" % (type(e).__name__, str(e)[:300])
        if log:
            log("dataobjects: no TypeTreeGenerator (%s)" % _TTG_LAST_ERROR[0])
            log("dataobjects: " + " | ".join(traceback.format_exc().strip().splitlines()[-4:])[:600])
        return None


def _read_typetree_python(o, nodes):
    """Fallback reader for a tree the native (boost) reader mis-sizes: UnityPy's pure-Python value walk from the object's raw bytes.
    The boost reader rejects some valid layouts (e.g. the 3 padding bytes after MonoBehaviour.m_Enabled), while this path returns
    exactly `byte_size` bytes once `_TypeTreeGen._repair_string_arrays` fixed an array-of-string node."""
    from UnityPy.helpers import TypeTreeHelper
    from UnityPy.streams import EndianBinaryReader
    raw = o.get_raw_data()
    reader = EndianBinaryReader(raw, endian=o.reader.endian)
    tree = TypeTreeHelper.read_value(nodes, reader, TypeTreeHelper.TypeTreeConfig(True, o.assets_file, False))
    if reader.Position != len(raw):
        raise ValueError("typetree read %d of %d bytes" % (reader.Position, len(raw)))
    return tree


def _mono_typetree(o, gen, asm, ns, cls):
    """Read one MonoBehaviour tree, with per-class fallbacks for generator layout bugs:
    1. a repaired `string[]` tree is read with the pure-Python reader (the boost reader can silently turn an empty array into ''),
    2. a wrong boost size is retried with the same tree in pure Python,
    3. the alternate AssetStudio assembly layout is the last resort (it omits non-serialized members such as `float[,,]`)."""
    full = (ns + "." + cls) if ns else cls
    note = getattr(gen, "note_read_fallback", None)
    primary = None
    try:
        nodes = gen.get_nodes_up(_assembly_stem(asm), full)
    except Exception as e:                                    # noqa: BLE001 - the alternate layout may still build the class
        nodes, primary = None, e
    if nodes is not None:
        repaired = bool(getattr(nodes, "_repaired_string_arrays", False))
        if not repaired:
            try:
                return o.read_typetree(nodes)
            except Exception as e:                            # noqa: BLE001 - try the tolerant paths below
                primary = primary or e
        try:
            value = _read_typetree_python(o, nodes)
            if note:
                note(asm, full, "python")
            return value
        except Exception:                                     # noqa: BLE001 - alternate layout is the last resort
            pass
    alt = getattr(gen, "alt_nodes_up", None)
    alt_nodes = alt(asm, full) if alt else None
    if alt_nodes is not None:
        alt_repaired = bool(getattr(alt_nodes, "_repaired_string_arrays", False))
        readers = [_read_typetree_python, o.read_typetree] if alt_repaired else [o.read_typetree, _read_typetree_python]
        for reader in readers:
            checkpoint()
            try:
                value = reader(o, alt_nodes) if reader is _read_typetree_python else reader(alt_nodes)
                if note:
                    note(asm, full, "alternate")
                return value
            except Exception:                                 # noqa: BLE001 - try the next reader
                continue
    raise (primary or ValueError("cannot read %s" % full))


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
    """normalised tree -> [(field path, DATA_* type, value)]. Arrays also get one ARRAY row carrying their length (world side iterates without guessing).
    A resolved cross-file reference emits the target file / class / name as STRING rows next to the REF row, so DATA itself carries the
    answer to `(path id, file id)` (a PPtr file id is local to the source file's externals list)."""
    out = []
    if isinstance(tree, dict) and "$ref" in tree and "$file" in tree:
        if prefix:
            out.append((prefix, DATA_REF, tree))
            for key in ("$target_file", "$target_class", "$target_name"):
                checkpoint()
                if tree.get(key):
                    out.append((prefix + "." + key, DATA_STRING, str(tree[key])))
    elif isinstance(tree, dict) and "$bytes" in tree and len(tree) == 1:
        if prefix:
            out.append((prefix, DATA_BYTES, tree["$bytes"]))
    elif isinstance(tree, dict):
        for k, v in tree.items():
            checkpoint()
            out += _flatten_data(v, (prefix + "." + k) if prefix else k)
    elif isinstance(tree, list):
        if prefix:
            out.append((prefix, DATA_ARRAY, len(tree)))
        for i, v in enumerate(tree):
            checkpoint()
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
            checkpoint()
            yield from _iter_data_refs(v)
    elif isinstance(tree, list):
        for v in tree:
            checkpoint()
            yield from _iter_data_refs(v)


def referenced_clip_keys(records, clip_keys, externals_by_file):
    """(asset file, path id) of every AudioClip a data-object reference points at. `clip_keys` = all (file, path id) AudioClip keys,
    `externals_by_file` = file name -> external file names (PPtr m_FileID order). Pure; the export uses it to select the audio set."""
    out = set()
    for r in records:
        checkpoint()
        base = os.path.basename(r.get("file", ""))
        ext = externals_by_file.get(base, ())
        for ref in _iter_data_refs(r.get("tree")):
            checkpoint()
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


def ref_target_file(source_file, file_id, externals_by_file):
    """PPtr file id -> the target serialized file name. 0 = the source file, 1..n = that entry of the source externals list.
    '' when the id is outside the list (a broken / stripped reference)."""
    src = os.path.basename(str(source_file or ""))
    fid = int(file_id or 0)
    if fid == 0:
        return src
    ext = externals_by_file.get(src, ()) if externals_by_file else ()
    if 0 < fid <= len(ext):
        return os.path.basename(str(ext[fid - 1]))
    return ""


def resolve_data_refs(records, externals_by_file):
    """Walk every PPtr of every DATA record and resolve its local m_FileID through the source file's externals list. Adds
    `$target_file` (external refs) and, when the target is itself an exported data object, `$target_class` / `$target_name`.
    Returns count keys for the export report; records are mutated in place (no game values are copied)."""
    index = {(os.path.basename(str(r.get("file", ""))), _i64(r.get("path_id", 0))): r for r in records}
    stats = dict(data_refs=0, data_refs_resolved=0, data_refs_external=0, data_refs_target_exported=0, data_refs_unresolved=0)
    for r in records:
        checkpoint()
        src = os.path.basename(str(r.get("file", "")))
        for ref in _iter_data_refs(r.get("tree")):
            checkpoint()
            stats["data_refs"] += 1
            fid = int(ref.get("$file", 0) or 0)
            target = ref_target_file(src, fid, externals_by_file)
            if not target:
                stats["data_refs_unresolved"] += 1
                continue
            stats["data_refs_resolved"] += 1
            if fid:
                stats["data_refs_external"] += 1
                ref["$target_file"] = target
            tgt = index.get((target, _i64(ref.get("$ref", 0))))
            if tgt is not None:
                stats["data_refs_target_exported"] += 1
                ref["$target_class"] = tgt.get("cls", "")
                if tgt.get("name"):
                    ref["$target_name"] = tgt["name"]
    return stats


def data_objects_from_objects(objs, file_name="", gen=None, go_path=None, go_name=None, include_assemblies=(), rep=None):
    """one loaded file -> data-object records. `go_path(gid)` / `go_name(gid)` describe the scene hierarchy (assets use the file name). Read-only.
    `include_assemblies`: assembly stems to read; empty / None = every assembly (--all-classes)."""
    out = []
    if gen is None:
        return out
    include_assemblies = {_assembly_stem(a) for a in include_assemblies or ()}
    for o in objs:
        checkpoint()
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
        if include_assemblies and (_assembly_stem(asm) not in include_assemblies or any(ns.startswith(p) for p in DATA_SKIP_NAMESPACES)):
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
        checkpoint()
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
            checkpoint()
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
        checkpoint()
        by.setdefault(r["cls"], []).append(r)
    classes = []
    for name in sorted(by):
        checkpoint()
        rs = sorted(by[name], key=lambda r: (r["file"], r["path_id"]))
        classes.append(dict(name=name, script=rs[0]["script"], kind=rs[0]["kind"], objects=rs))
    fields = sum(len(_flatten_data(o["tree"])) for c in classes for o in c["objects"])
    return dict(classes=classes, counts=dict(classes=len(classes), objects=len(records), fields=fields,
                                             scriptable=sum(1 for r in records if r["kind"] == DATA_SCRIPTABLE)))


def collect_data_objects(data_dir, scene_file="auto", include_assemblies=None, files=None, log=print, profile=None,
                         allow_il2cpp=False, dummy_assemblies=""):
    """read the scene + its asset files (read-only) -> merged data objects. Uses UnityPy's TypeTreeGenerator with the game's Managed DLLs.
    include_assemblies None = discover the game's assemblies (game_assemblies); () = every assembly (--all-classes).
    IL2CPP: an explicit allow_il2cpp / profile "il2cpp" is required; the Cpp2IL dummy assemblies stand in for Managed/*.dll."""
    allow, dummy = il2cpp_options(profile, allow_il2cpp, dummy_assemblies)
    info = check_supported(data_dir, allow_il2cpp=allow)       # IL2CPP: refuse before reading scenes unless opted in
    UnityPy = _unitypy()
    if include_assemblies is None:
        include_assemblies = game_assemblies(data_dir, profile)
    if scene_file in ("auto", "main"):
        scene_file = pick_scene(inventory(data_dir, allow_il2cpp=allow))
    if files is None:
        files = [scene_file] + [f for f in data_files(data_dir) if not f.startswith("level") and f not in ("globalgamemanagers", "unity default resources")] \
            + streaming_bundles(data_dir)
    rep = dict(backend=info.get("backend", ""), il2cpp=bool(info.get("il2cpp")))
    records = []
    externals_by_file = {}
    gen = None
    for f in files:
        checkpoint()
        p = os.path.join(data_dir, f)
        try:
            env = UnityPy.load(p)
        except Exception as e:                                     # noqa: BLE001
            log("dataobjects: cannot load %s: %s" % (f, str(e)[:80]))
            continue
        objs = sorted(env.objects, key=lambda o: o.path_id)
        externals_by_file[os.path.basename(f)] = _externals_of(objs)
        if gen is None and objs:
            gen = _text_generator(data_dir, str(objs[0].assets_file.unity_version), log=log, dummy_assemblies=dummy)
            if gen is None:
                if info.get("il2cpp"):
                    n = sum(1 for o in objs if o.type.name == "MonoBehaviour")
                    rep["data_il2cpp_skipped"] = rep.get("data_il2cpp_skipped", 0) + n
                    log("dataobjects: IL2CPP: no dummy assemblies; %d MonoBehaviours of %s skipped" % (n, f))
                    continue
                raise UnityGameError("dataobjects: no TypeTreeGenerator (Managed/*.dll missing? install UnityPy + the game's Managed folder)")
            if include_assemblies:
                broken = {_assembly_stem(f) for f in getattr(gen, "load_errors", {})}
                skipped = sorted(set(include_assemblies) & broken)
                # `()` would mean "every assembly" downstream: keep an impossible name so a fully broken list exports nothing
                include_assemblies = tuple(a for a in include_assemblies if a not in broken) or ("__no_game_assembly__",)
                if skipped:
                    rep["data_assemblies_skipped"] = skipped
        path, goname = (_scene_paths(objs) if f == scene_file else (None, None))
        records += data_objects_from_objects(objs, f, gen=gen, go_path=path, go_name=goname, include_assemblies=include_assemblies, rep=rep)
    rep.update(resolve_data_refs(records, externals_by_file))
    if gen is not None and getattr(gen, "read_fallbacks", None):
        rep["data_typetree_fallback"] = dict(sorted(gen.read_fallbacks.items()))
    rep["data_assemblies"] = list(include_assemblies)
    merged = merge_data_records(records)
    merged.update(scene=scene_file, files=files, report=rep, assemblies=list(include_assemblies))
    return merged


def data_json(merged, meta=None):
    """compact JSON document (one line): rev / counts / per class the script, kind and every object with its nested fields."""
    doc = dict(rev="gup1-data-1", scene=merged.get("scene", ""), counts=merged["counts"], classes={})
    if meta:
        doc.update({k: v for k, v in meta.items() if k not in ("classes", "counts")})
    for c in merged["classes"]:
        checkpoint()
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
        checkpoint()
        ci = len(classes)
        obj_first, field_first = len(objects), len(fields)
        int_first, float_first, str_first, ref_first = len(ints), len(floats), len(strs), len(refs)
        for o in c["objects"]:
            checkpoint()
            oi = len(objects)
            of_first = len(fields)
            for path, typ, val in _flatten_data(o["tree"]):
                checkpoint()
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
        checkpoint()
        objs = []
        for oi in range(c[3], c[3] + c[4]):
            checkpoint()
            o = ow[oi]
            fields = {names[fw[i][2]]: value(fw[i][3], fw[i][4]) for i in range(o[5], o[5] + o[6])}
            objs.append(dict(name=names[o[1]], path=names[o[2]], path_id=(o[4] << 32) | (o[3] & 0xFFFFFFFF), fields=fields))
        classes.append(dict(name=names[c[0]], script=names[c[1]], kind=c[2], objects=objs))
    return dict(classes=classes, counts=dict(classes=nc, objects=no, fields=nf, ints=ni, floats=nfl, strings=ns, refs=nr))


def _dungeon_aabb(center, extent, rel, acc):
    """expand acc = [minx,miny,minz,maxx,maxy,maxz] by the 8 corners of a local AABB transformed by `rel`."""
    for sx in (-1.0, 1.0):
        checkpoint()
        for sy in (-1.0, 1.0):
            checkpoint()
            for sz in (-1.0, 1.0):
                checkpoint()
                p = mat_apply(rel, (center[0] + sx * extent[0], center[1] + sy * extent[1], center[2] + sz * extent[2]))
                for i in range(3):
                    checkpoint()
                    acc[i] = min(acc[i], p[i])
                    acc[i + 3] = max(acc[i + 3], p[i])


def _dungeon_script(o):
    """MonoBehaviour -> (assembly, namespace, class, data) or None. Reads only the script pointer."""
    try:
        d = o.read(check_read=False)
        sc = d.m_Script.read()
        return str(getattr(sc, "m_AssemblyName", "") or ""), str(getattr(sc, "m_Namespace", "") or ""), str(getattr(sc, "m_ClassName", "") or ""), d
    except Exception:                                          # noqa: BLE001
        return None


def _dungeon_pptr_key(pptr, file, exts):
    """Unity PPtr -> (asset file basename, path id) or None (out-of-range external)."""
    if not isinstance(pptr, dict) or "m_PathID" not in pptr:
        return None
    fid = int(pptr.get("m_FileID", 0) or 0)
    if fid == 0:
        target = file
    elif 0 < fid <= len(exts):
        target = exts[fid - 1]
    else:
        return None
    return (target, _i64(pptr.get("m_PathID", 0)))


def _dungeon_walk_tileset_refs(node):
    """yield every PPtr in a "TileSets" list (flows keep them on nodes and on line archetypes)."""
    if isinstance(node, dict):
        for k, v in node.items():
            checkpoint()
            if k == "TileSets" and isinstance(v, (list, tuple)):
                for x in v:
                    checkpoint()
                    if isinstance(x, dict) and "m_PathID" in x:
                        yield x
            else:
                yield from _dungeon_walk_tileset_refs(v)
    elif isinstance(node, (list, tuple)):
        for x in node:
            checkpoint()
            yield from _dungeon_walk_tileset_refs(x)


def collect_dungeon_tiles(data_dir, files=None, gen=None, log=print, rep=None):
    """Read the game's asset files (read-only) and return DunGen-style tile prefab / doorway / socket / TileSet / DungeonFlow records:
    {tiles: [{name, file, path_id, bounds, center, extent, flags, bounds_source, doorways: [...]}], sockets: [...],
     tilesets: [{name, file, path_id, tile_refs: [...]}], flows: [{name, file, path_id, tilesets: [...]}]}.

    A tile is a prefab root (the topmost Transform) with a `Tile`-class MonoBehaviour anywhere below it. Doorways are the `Doorway`
    components below that root; their position / rotation are relative to the root. Bounds are the serialized TileBoundsOverride when
    the Tile asks for it, otherwise an AABB of the renderer meshes (m_LocalAABB) plus the doorway origins. Nothing is written to disk."""
    UnityPy = _unitypy()
    if files is None:
        files = [f for f in data_files(data_dir) if f.endswith(".assets")]
    envs, tables, sockets_raw, tset_raw, flow_raw = [], {}, [], [], []
    rep = rep if rep is not None else {}
    failed = 0
    for f in files:
        checkpoint()
        try:
            env = UnityPy.load(os.path.join(data_dir, f))
            objs = sorted(env.objects, key=lambda o: o.path_id)
        except Exception as e:                                 # noqa: BLE001
            failed += 1
            log("dungeons: cannot load %s: %s" % (f, str(e)[:80]))
            continue
        envs.append(env)
        atr, go, comp, sos = {}, {}, {}, []
        for o in objs:
            checkpoint()
            t = o.type.name
            try:
                if t in ("Transform", "RectTransform"):
                    d = o.read()
                    atr[o.path_id] = dict(go=d.m_GameObject.path_id, father=d.m_Father.path_id,
                                          p=(d.m_LocalPosition.x, d.m_LocalPosition.y, d.m_LocalPosition.z),
                                          q=(d.m_LocalRotation.x, d.m_LocalRotation.y, d.m_LocalRotation.z, d.m_LocalRotation.w),
                                          s=(d.m_LocalScale.x, d.m_LocalScale.y, d.m_LocalScale.z), rect=(t == "RectTransform"))
                    if t == "RectTransform" and getattr(d, "m_SizeDelta", None) is not None:
                        v2 = lambda a, dflt=(0.0, 0.0): (float(a.x), float(a.y)) if a is not None else dflt     # noqa: E731
                        atr[o.path_id].update(sd=v2(d.m_SizeDelta), pv=v2(getattr(d, "m_Pivot", None), (0.5, 0.5)),
                                              amin=v2(getattr(d, "m_AnchorMin", None)), amax=v2(getattr(d, "m_AnchorMax", None)))
                        if getattr(d, "m_AnchoredPosition", None) is not None:
                            atr[o.path_id]["ap"] = v2(d.m_AnchoredPosition)
                elif t == "GameObject":
                    d = o.read()
                    go[o.path_id] = dict(name=str(d.m_Name or ""), active=bool(getattr(d, "m_IsActive", True)))
                elif t in ("MeshFilter", "MeshRenderer", "SkinnedMeshRenderer"):
                    gid = o.read().m_GameObject.path_id
                    comp.setdefault(gid, {}).setdefault(t, []).append(o)
                elif t == "MonoBehaviour":
                    sc = _dungeon_script(o)
                    if sc is None:
                        continue
                    asm, ns, cls, d = sc
                    if cls not in DUNGEON_CLASSES:
                        continue
                    gid = int(getattr(getattr(d, "m_GameObject", None), "path_id", 0) or 0)
                    rec = (f, o, asm, ns, cls)
                    if gid:
                        comp.setdefault(gid, {}).setdefault(cls, []).append(rec)
                    else:
                        sos.append(rec)
            except Exception:                                  # noqa: BLE001 - one broken object must not kill the scan
                continue
        exts = _externals_of(objs)
        tables[f] = dict(atr=atr, go=go, comp=comp, sos=sos, exts=exts, objs=objs)
        sockets_raw.extend((f, r) for r in sos if r[4] == DUNGEON_CLASS_SOCKET)
        tset_raw.extend((f, r) for r in sos if r[4] == DUNGEON_CLASS_TILESET)
        flow_raw.extend((f, r) for r in sos if r[4] == DUNGEON_CLASS_FLOW)
    if not tables:
        rep.update(dungeon_files=0, dungeon_files_failed=failed)
        return dict(tiles=[], sockets=[], tilesets=[], flows=[])
    if gen is None:
        first_tab = next(iter(tables.values()))
        version = first_tab["objs"][0].assets_file.unity_version if first_tab["objs"] else ""
        gen = _text_generator(data_dir, str(version), log=log)
        if gen is None:
            rep.update(dungeon_files=len(tables), dungeon_files_failed=failed, dungeon_no_typetree_generator=True)
            log("dungeons: no TypeTreeGenerator; tile / doorway classes skipped")
            return dict(tiles=[], sockets=[], tilesets=[], flows=[])

    def tree_of(rec):
        f, o, asm, ns, cls = rec
        return _mono_typetree(o, gen, asm, ns, cls)

    def world_of(tab, tid, cache, depth=0):
        if tid in cache:
            return cache[tid]
        x = tab["atr"].get(tid)
        if x is None:
            return mat_identity()
        if depth > 256:
            return mat_identity()
        base = world_of(tab, x["father"], cache, depth + 1) if x["father"] else mat_identity()
        m = mat_mul(base, mat_trs(rect_local_pos(tab["atr"], tid), x["q"], x["s"]))
        cache[tid] = m
        return m

    def root_tid(tab, tid):
        seen = set()
        while tid in tab["atr"] and tab["atr"][tid]["father"] in tab["atr"] and tid not in seen:
            checkpoint()
            seen.add(tid)
            tid = tab["atr"][tid]["father"]
        return tid

    def relpath(tab, tid, root):
        parts, seen = [], set()
        while tid and tid != root and tid in tab["atr"] and tid not in seen:
            checkpoint()
            seen.add(tid)
            parts.append(tab["go"].get(tab["atr"][tid]["go"], {}).get("name", ""))
            tid = tab["atr"][tid]["father"]
        return "/".join(reversed(parts))

    by_go = {}
    for f, tab in tables.items():
        checkpoint()
        by_go[f] = {x["go"]: tid for tid, x in tab["atr"].items()}

    # sockets: unique by name (a game may keep the same socket asset in several files)
    sockets, socket_key, socket_name = [], {}, {}
    for f, rec in sockets_raw:
        checkpoint()
        try:
            tree = tree_of(rec)
        except Exception:                                      # noqa: BLE001
            continue
        name = str(tree.get("m_Name", "") or "")
        size = tree.get("size") or {}
        sz = (float(size.get("x", 0.0) or 0.0), float(size.get("y", 0.0) or 0.0))
        key = _dungeon_pptr_key({"m_FileID": 0, "m_PathID": rec[1].path_id}, f, tables[f]["exts"])
        if name in socket_name:
            si = socket_name[name]
        else:
            si = len(sockets)
            socket_name[name] = si
            sockets.append(dict(name=name, size=sz, file=f, path_id=int(rec[1].path_id)))
        socket_key[key] = si
    tiles, tile_key, tile_meta = [], {}, []
    bounds_stats = dict(override=0, computed=0, missing=0)
    for f, tab in tables.items():
        checkpoint()
        for gid, comps in tab["comp"].items():
            checkpoint()
            tlist = comps.get(DUNGEON_CLASS_TILE) or []
            if not tlist:
                continue
            tid = by_go[f].get(gid)
            if tid is None:
                continue
            rtid = root_tid(tab, tid)
            root_gid = tab["atr"][rtid]["go"] if rtid in tab["atr"] else gid
            root_name = tab["go"].get(root_gid, {}).get("name", "")
            key = (f, root_gid)
            if key in tile_key:
                continue
            rec = tlist[0]
            try:
                tree = tree_of(rec)
            except Exception:                                  # noqa: BLE001
                tree = {}
            name = root_name or str(tree.get("m_Name", "") or "") or ("tile%d" % int(root_gid))
            wcache = {}
            root_world = world_of(tab, rtid, wcache)
            inv_root = mat_inverse(root_world)
            doorways = []
            for dgid, dcomps in tab["comp"].items():
                checkpoint()
                for drec in (dcomps.get(DUNGEON_CLASS_DOORWAY) or []):
                    checkpoint()
                    dtid = by_go[f].get(dgid)
                    if dtid is None or root_tid(tab, dtid) != rtid:
                        continue
                    try:
                        dtree = tree_of(drec)
                    except Exception:                          # noqa: BLE001
                        dtree = {}
                    rel = mat_mul(inv_root, world_of(tab, dtid, wcache))
                    pos, quat, _sc = mat_decompose(rel)
                    sock_ref = dtree.get("socket")
                    skey = _dungeon_pptr_key(sock_ref, f, tab["exts"]) if isinstance(sock_ref, dict) else None
                    sidx = socket_key.get(skey, -1)
                    sname = sockets[sidx]["name"] if 0 <= sidx < len(sockets) else ""
                    dname = relpath(tab, dtid, rtid) or tab["go"].get(dgid, {}).get("name", "") or ("doorway%d" % int(dgid))
                    conn_w = len(dtree.get("ConnectorPrefabWeights") or ())
                    conn_s = len(dtree.get("ConnectorSceneObjects") or ())
                    blk_w = len(dtree.get("BlockerPrefabWeights") or ())
                    blk_s = len(dtree.get("BlockerSceneObjects") or ())
                    dflags = 0
                    for bit, yes in ((DUNG_DOOR_CONNECTOR_WEIGHTS, conn_w), (DUNG_DOOR_CONNECTOR_SCENE, conn_s),
                                     (DUNG_DOOR_BLOCKER_WEIGHTS, blk_w), (DUNG_DOOR_BLOCKER_SCENE, blk_s)):
                        checkpoint()
                        if yes:
                            dflags |= bit
                    if dtree.get("AvoidRotatingDoorPrefab"):
                        dflags |= DUNG_DOOR_AVOID_ROTATE_DOOR
                    if dtree.get("AvoidRotatingBlockerPrefab"):
                        dflags |= DUNG_DOOR_AVOID_ROTATE_BLOCKER
                    if dtree.get("hideConditionalObjects"):
                        dflags |= DUNG_DOOR_HIDE_CONDITIONAL
                    if int(dtree.get("socketGroup_obsolete", -1) or -1) >= 0:
                        dflags |= DUNG_DOOR_OBSOLETE_SOCKET_GROUP
                    doorways.append(dict(name=dname, pos=pos, quat=quat, socket=sname, socket_size=(sockets[sidx]["size"] if 0 <= sidx < len(sockets) else (0.0, 0.0)),
                                         flags=dflags, path_id=int(drec[1].path_id), connector_count=conn_w + conn_s, blocker_count=blk_w + blk_s,
                                         tile=tid, game_object=dgid))
            # entrance / exit markers: PPtrs to a doorway, in both the legacy field and the lists
            ent_ids, exit_ids = set(), set()
            for k, target in (("Entrance", ent_ids), ("Entrances", ent_ids), ("Exit", exit_ids), ("Exits", exit_ids)):
                checkpoint()
                v = tree.get(k)
                vals = v if isinstance(v, (list, tuple)) else [v]
                for p in vals:
                    checkpoint()
                    if isinstance(p, dict) and "m_PathID" in p and int(p.get("m_PathID", 0) or 0):
                        target.add(_i64(p.get("m_PathID", 0)))
            for d in doorways:
                checkpoint()
                if d["path_id"] in ent_ids:
                    d["flags"] |= DUNG_DOOR_ENTRANCE
                if d["path_id"] in exit_ids:
                    d["flags"] |= DUNG_DOOR_EXIT
            # bounds
            bflag = DUNG_TILE_BOUNDS_OVERRIDE if tree.get("OverrideAutomaticTileBounds") else 0
            if bflag:
                b = tree.get("TileBoundsOverride") or {}
                c = b.get("m_Center") or {}
                e = b.get("m_Extent") or {}
                center = (float(c.get("x", 0.0) or 0.0), float(c.get("y", 0.0) or 0.0), float(c.get("z", 0.0) or 0.0))
                extent = (float(e.get("x", 0.0) or 0.0), float(e.get("y", 0.0) or 0.0), float(e.get("z", 0.0) or 0.0))
                bounds_stats["override"] += 1
            else:
                acc = [1e30, 1e30, 1e30, -1e30, -1e30, -1e30]
                anyp = False
                for rgid, rcomps in tab["comp"].items():
                    checkpoint()
                    rts = []
                    for tname in ("MeshRenderer", "SkinnedMeshRenderer"):
                        checkpoint()
                        for robj in (rcomps.get(tname) or []):
                            checkpoint()
                            rts.append((tname, robj))
                    if not rts:
                        continue
                    r_tid = by_go[f].get(rgid)
                    if r_tid is None or root_tid(tab, r_tid) != rtid:
                        continue
                    rel = mat_mul(inv_root, world_of(tab, r_tid, wcache))
                    for tname, robj in rts:
                        checkpoint()
                        try:
                            rd = robj.read()
                            mp = rd.m_Mesh if tname == "SkinnedMeshRenderer" else None
                            if mp is None:
                                flt = (rcomps.get("MeshFilter") or [])
                                mp = flt[0].read().m_Mesh if flt else None
                            md = mp.read() if mp is not None else None
                            aabb = getattr(md, "m_LocalAABB", None) if md is not None else None
                            if aabb is None:
                                continue
                            cc, ee = aabb.m_Center, aabb.m_Extent
                            _dungeon_aabb((float(cc.x), float(cc.y), float(cc.z)), (float(ee.x), float(ee.y), float(ee.z)), rel, acc)
                            anyp = True
                        except Exception:                  # noqa: BLE001
                            continue
                for d in doorways:
                    checkpoint()
                    p = d["pos"]
                    for i in range(3):
                        checkpoint()
                        acc[i] = min(acc[i], p[i])
                        acc[i + 3] = max(acc[i + 3], p[i])
                    anyp = True
                if anyp and acc[0] <= acc[3]:
                    center = tuple((acc[i] + acc[i + 3]) * 0.5 for i in range(3))
                    extent = tuple((acc[i + 3] - acc[i]) * 0.5 for i in range(3))
                    bounds_stats["computed"] += 1
                    bflag |= DUNG_TILE_BOUNDS_COMPUTED
                else:
                    center, extent = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
                    bounds_stats["missing"] += 1
            tfl = bflag
            if tree.get("AllowRotation"):
                tfl |= DUNG_TILE_ALLOW_ROTATION
            if ent_ids:
                tfl |= DUNG_TILE_ENTRANCE
            if exit_ids:
                tfl |= DUNG_TILE_EXIT
            tile_index = len(tiles)
            tiles.append(dict(name=name, file=f, path_id=int(root_gid), bounds=dict(centre=center, extent=extent), center=center,
                              extent=extent, flags=tfl, bounds_source=("override" if bflag & DUNG_TILE_BOUNDS_OVERRIDE else "computed"),
                              doorways=doorways, tile_refs=[], bounds_override=bool(bflag & DUNG_TILE_BOUNDS_OVERRIDE),
                              allow_rotation=bool(tfl & DUNG_TILE_ALLOW_ROTATION)))
            tile_key[key] = tile_index
            tile_meta.append((f, root_gid, tile_index))
            tile_meta.append((f, rec[1].path_id, tile_index))     # some TileSet weights point at the Tile component, most at the root GameObject
    tkey_comp = {(f, pid): ti for f, pid, ti in tile_meta}
    # TileSets (weights -> Tile components)
    tilesets, tset_key = [], {}
    unresolved = 0
    for f, rec in tset_raw:
        checkpoint()
        try:
            tree = tree_of(rec)
        except Exception:                                      # noqa: BLE001
            continue
        name = str(tree.get("m_Name", "") or "")
        refs = []
        for w in (((tree.get("TileWeights") or {}).get("Weights")) or ()):
            checkpoint()
            v = w.get("Value") or w.get("Tile")
            k = _dungeon_pptr_key(v, f, tables[f]["exts"]) if isinstance(v, dict) else None
            ti = tkey_comp.get(k, -1)
            if ti < 0:
                unresolved += 1
            refs.append(dict(tile=ti, main=float(w.get("MainPathWeight", 0.0) or 0.0), branch=float(w.get("BranchPathWeight", 0.0) or 0.0)))
        key = _dungeon_pptr_key({"m_FileID": 0, "m_PathID": rec[1].path_id}, f, tables[f]["exts"])
        tset_key[key] = len(tilesets)
        tilesets.append(dict(name=name, file=f, path_id=int(rec[1].path_id), tile_refs=refs))
    for ts in tilesets:
        checkpoint()
        for r in ts["tile_refs"]:
            checkpoint()
            if 0 <= r["tile"] < len(tiles):
                tiles[r["tile"]]["tile_refs"].append(dict(tileset=ts["name"], tile=r["tile"], main=r["main"], branch=r["branch"]))
    flows, flow_unresolved = [], 0
    for f, rec in flow_raw:
        checkpoint()
        try:
            tree = tree_of(rec)
        except Exception:                                      # noqa: BLE001
            continue
        name = str(tree.get("m_Name", "") or "")
        refs, seen = [], set()
        for p in _dungeon_walk_tileset_refs(tree):
            checkpoint()
            k = _dungeon_pptr_key(p, f, tables[f]["exts"])
            tsi = tset_key.get(k, -1)
            if tsi < 0:
                flow_unresolved += 1
            elif tsi not in seen:
                seen.add(tsi)
                refs.append(tilesets[tsi]["name"])
        flows.append(dict(name=name, file=f, path_id=int(rec[1].path_id), tilesets=refs))
    rep.update(dungeon_files=len(tables), dungeon_files_failed=failed, dungeon_tiles=len(tiles),
               dungeon_doorways=sum(len(t["doorways"]) for t in tiles), dungeon_sockets=len(sockets), dungeon_tilesets=len(tilesets),
               dungeon_flows=len(flows), dungeon_unresolved_tile_refs=unresolved, dungeon_unresolved_flow_refs=flow_unresolved,
               dungeon_bounds_override=bounds_stats["override"], dungeon_bounds_computed=bounds_stats["computed"],
               dungeon_bounds_missing=bounds_stats["missing"])
    return dict(tiles=tiles, sockets=sockets, tilesets=tilesets, flows=flows)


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
                checkpoint()
                walk(x, depth + 1)
        elif isinstance(v, (list, tuple)):
            for x in v:
                checkpoint()
                walk(x, depth + 1)
        else:                                                  # UnityPy generated classes use slots: read the public attributes
            for k in dir(v):
                checkpoint()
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
            checkpoint()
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


def _compress_font(r, tex_fmt):
    """SDF font atlas (alpha = distance, RGB white): DXT5 keeps the 8 bit alpha endpoints per 4x4 block (BC4-like, the usual SDF choice) at a quarter of the RGBA32 size."""
    return compress_texture(r, tex_fmt == "dxt") if r is not None else r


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


def _font_atlas(o, tree, gen, cap, pb, rep, tex_fmt="dxt"):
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
            r = _compress_font(_alpha_only_white(_decode_texture(tex, cap, 0, with_mips=False), tex), tex_fmt)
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
        checkpoint()
        t, p = _i2_str(d, p)
        langs.append(t)
    nf = struct.unpack_from("<i", d, p)[0]
    p = _i2_align4(p + 4 + nf)
    nt = struct.unpack_from("<i", d, p)[0]
    p += 4
    for _ in range(nt):
        checkpoint()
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
        checkpoint()
        t, langs, p = _i2_term(raw, p)
        terms[t] = langs
    p += 4                                                    # CaseInsensitiveTerms
    p += 4                                                    # OnMissingTranslation
    _, p = _i2_str(raw, p)                                    # mTerm_AppName
    nl = struct.unpack_from("<i", raw, p)[0]
    p += 4
    languages = []
    for _ in range(nl):
        checkpoint()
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
        checkpoint()
        if o.type.name == "MonoScript":
            if getattr(o.read(), "m_ClassName", "") == "LanguageSourceAsset":
                scripts.add((o.assets_file.name, o.path_id))
    for o in env.objects:
        checkpoint()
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
        checkpoint()
        if t in names or (pre and t.startswith(pre)):
            tx = terms[t]
            out[t] = [tx[i] if i < len(tx) else "" for i in cols]
    rep["loc"] = dict(terms=len(out), langs=[keys[i] for i in cols])
    return json.dumps({"langs": [keys[i] for i in cols], "t": out}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")



def _goi_path(goi, tr, gid):
    """hierarchy path ("A/B/C") of a game object id ("" for the scene root / unknown)."""
    parts, seen = [], set()
    while gid and gid not in seen:
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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
            checkpoint()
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
        checkpoint()
        for c in g.get("Camera", []):
            checkpoint()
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
            checkpoint()
            prof.setdefault(k, v)
    prof.pop("extra_textures", None)
    prof.pop("skip_lights", None)
    prof.pop("inactive_at_start", None)
    prof.pop("material_swaps", None)
    prof.pop("handled_by_world", None)
    prof.pop("icon_renders", None)
    prof.pop("tmp_sprites", None)
    return json.dumps(prof, sort_keys=True, separators=(",", ":")).encode("utf-8") if prof else None


def export_bundle(data_dir, scene_file="auto", progress=None, **kw):
    """export_scene_once at the textures' ORIGINAL size -> (main bytes, [part dict(name, kind, size, sha, count, bytes)], report).
    Only when the MAIN pack would exceed --part-limit-mb (95) is a downscale cap forced (2048 -> 1024 -> ... -> 128); the report's
    textures_capped lists every affected texture. `progress` (BuildProgress) receives the stage updates."""
    cap = int(kw.pop("tex_cap", 0) or 0)
    log = kw.get("log", print)
    if kw.get("tex_fmt", "dxt") == "dxt" and cap <= 0:
        cap = TEX_CAP_DEFAULT                                  # pack format v2 default: DXT, at most 2048 px (memory tight -> 1024 below)
    mem_mb = float(kw.pop("tex_mem_budget_mb", TEX_MEM_BUDGET_MB) or 0)
    while True:
        checkpoint()
        try:
            main, parts, rep = export_scene_once(data_dir, scene_file, tex_cap=cap, progress=progress, **kw)
        except UnityGameError as e:
            if "string download cap" in str(e) or "signed int32" in str(e):
                nxt = 2048 if cap <= 0 or cap > 2048 else cap // 2
                if nxt >= 128:
                    log("unitygame: pack over the part limit, retrying with --tex-cap %d (textures_capped lists the loss)" % nxt)
                    cap = nxt
                    continue
            raise
        tb = rep.get("texture_format", {}).get("total_bytes", 0)
        if mem_mb > 0 and tb > mem_mb * 1048576 and cap > 1024 and kw.get("tex_fmt", "dxt") == "dxt":
            log("unitygame: textures %.0f MB > memory budget %.0f MB, retrying with --tex-cap 1024" % (tb / 1048576.0, mem_mb))
            cap = 1024
            continue
        rep["tex_cap"] = cap
        return main, parts, rep


def export_scene(data_dir, scene_file="auto", **kw):
    """-> (main pack bytes, report). Extra packs (when the export splits) are described in report["parts"]; call export_bundle to
    get their bytes as well."""
    data, _parts, rep = export_bundle(data_dir, scene_file, **kw)
    return data, rep


def export_common(data_dir, scenes, out_dir="", game="", log=print, **opts):
    """Export several scenes of ONE game with a shared <game>_common.gup.

    Every texture / mesh / audio payload that appears in 2+ of the exported scenes is written to the common pack once (by stable
    content hash) and removed from each scene pack; the scene keeps its record / index and gets a CREF entry. Everything else is
    exported exactly like export_bundle (including the normal 95 MB split). -> dict:
      common (bytes or None), common_info, scenes [{scene, main, parts, report, before_bytes, after_bytes, common_refs, paths}],
      report {before_bytes, after_bytes, saved_bytes, common {...}, scenes {...}}.
    `out_dir` (optional) writes "<game>_common.gup" and "<game>_<scene>.gup" (+ their part files).
    """
    scenes = list(dict.fromkeys(scenes or ()))
    if not scenes:
        raise UnityGameError("export_common needs at least one scene")
    built = []
    for sc in scenes:
        checkpoint()
        main, parts, rep = export_bundle(data_dir, sc, log=log, **opts)
        built.append(dict(scene=sc, main=main, parts=parts, report=rep))
    parsed = [read_pack(b["main"]) for b in built]
    assets = [_scene_assets(s, b["parts"]) for s, b in zip(parsed, built)]
    shared = _shared_common_assets(assets)
    common_assets = _collect_common_assets(assets, shared)
    common_bytes = None
    common_info = dict(textures=0, meshes=0, audio=0, records=0)
    if any(shared.values()):
        common_bytes, common_info = _build_common_pack(common_assets, game or "game")
        validate_common_pack(common_bytes)
    before_total = sum(len(b["main"]) + sum(p["size"] for p in b["parts"]) for b in built)
    paths, scene_report, after_total = [], {}, 0
    for b, s, a in zip(built, parsed, assets):
        checkpoint()
        if common_bytes is None:
            new_main, new_parts = b["main"], b["parts"]
        else:
            new_main, new_parts = _rewrite_scene_for_common(s, b["parts"], a, shared)
            validate_pack(new_main)
            for p in new_parts:
                checkpoint()
                validate_part(p["bytes"], read_pack(new_main))
        before = len(b["main"]) + sum(p["size"] for p in b["parts"])
        after = len(new_main) + sum(p["size"] for p in new_parts)
        after_total += after
        nrefs = sum(1 for kind in ("texture", "mesh", "audio") for x in a[kind].values() if x["hash"] in shared[kind])
        scene_report[b["scene"]] = dict(before_bytes=before, after_bytes=after, common_refs=nrefs,
                                        parts_before=len(b["parts"]), parts_after=len(new_parts))
        b["main"], b["parts"] = new_main, new_parts
    after_total += len(common_bytes) if common_bytes else 0
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        stem = game or "game"
        if common_bytes is not None:
            cp = os.path.join(out_dir, "%s_common.gup" % stem)
            with open(cp, "wb") as fh:
                fh.write(common_bytes)
            paths.append(cp)
        for b in built:
            checkpoint()
            sp = os.path.join(out_dir, "%s_%s.gup" % (stem, b["scene"]))
            with open(sp, "wb") as fh:
                fh.write(b["main"])
            b["path"] = sp
            b["part_paths"] = []
            key = os.path.splitext(os.path.basename(sp))[0]
            for p in b["parts"]:
                checkpoint()
                pp = part_path(sp, key, p["name"])
                with open(pp, "wb") as fh:
                    fh.write(p["bytes"])
                b["part_paths"].append(pp)
            paths.append(sp)
    rep = dict(before_bytes=before_total, after_bytes=after_total, saved_bytes=before_total - after_total,
               common=dict(bytes=len(common_bytes) if common_bytes else 0, **common_info), scenes=scene_report)
    return dict(common=common_bytes, common_info=common_info,
                scenes=[dict(scene=b["scene"], main=b["main"], parts=b["parts"], report=b["report"],
                             before_bytes=scene_report[b["scene"]]["before_bytes"], after_bytes=scene_report[b["scene"]]["after_bytes"],
                             common_refs=scene_report[b["scene"]]["common_refs"], path=b.get("path"), part_paths=b.get("part_paths", []))
                        for b in built],
                report=rep, paths=paths)


def export_scene_once(data_dir, scene_file="auto", tex_cap=0, audio_budget_mb=12, include_inactive=False, audio_rate_cap=22050, audio_max_s=10.0, log=print,
                      lm_cap=1024, lm_encoding="auto", text=True, screen_ui_text=False, font_atlas_cap=0, extra_textures=(), profile=None, data=True,
                      part_limit_mb=95, prefabs=True, anim_reduce=True, anim_hermite=False, anim_half=False, allow_il2cpp=False,
                      dummy_assemblies="", bundles=True, allow_missing_bundles=False, dungeon_doors=False,
                      terrain=True, terrain_tris=TERR_DEFAULT_TRIS, terrain_height_cap=TERR_DEFAULT_HEIGHT_CAP, tex_fmt="dxt", progress=None):
    """-> (main pack bytes, [part dict(...)], report dict). Read-only on data_dir. Deterministic for the same input + options.
    audio_budget_mb / audio_max_s are kept for call compatibility and never drop a clip: every AudioClip a data object references is exported.
    IL2CPP: an explicit allow_il2cpp / profile "il2cpp" is required; built-in types export regardless, MonoBehaviours need the Cpp2IL dummy assemblies.
    progress (BuildProgress, optional): typetree load -> objects -> meshes -> textures DXT -> audio -> write stage lines / status feed."""
    allow, dummy = il2cpp_options(profile, allow_il2cpp, dummy_assemblies)
    info = check_supported(data_dir, allow_il2cpp=allow)       # IL2CPP: clear early error, no partial pack
    UnityPy = _unitypy()
    if progress is not None:
        progress.set("typetree load", 0, 1)
    inv = inventory(data_dir, allow_il2cpp=allow) if scene_file == "auto" else None
    if scene_file == "auto":
        scene_file = pick_scene(inv)
    if inv is None:                                            # explicit scene: the coverage report still carries the ranked list
        try:
            inv = inventory(data_dir)
        except Exception:                                      # noqa: BLE001 - ranking is report metadata, never a reason to fail the export
            inv = None
    # Addressables / AssetBundle scene: a bundle path or its .unity asset path is prepared with its full CAB closure. The
    # dependency bundles are loaded with is_dependency=True, so they resolve PPtrs without becoming export objects.
    bundle_scene_info, bundle_idx = None, None
    if bundles and scene_file not in data_files(data_dir):
        try:
            bundle_idx = bundle_index(data_dir)
            ref = bundle_scene_ref(data_dir, scene_file, index=bundle_idx)
        except UnityGameError:
            raise
        except (OSError, ValueError):
            ref = None
        if ref:
            env, bundle_scene_info = prepare_bundle_scene(data_dir, ref, index=bundle_idx,
                                                          allow_missing=allow_missing_bundles)
    if bundle_scene_info is None:
        env = load_scene_env(data_dir, scene_file)
    sc_names = scene_names(data_dir)
    if progress is not None:
        progress.set("typetree load", 1, 1)
    pb = PackBuilder()
    pb.revision = profile_revision(profile)
    objs = sorted(env.objects, key=lambda o: o.path_id)
    if bundle_scene_info:
        externals_by_file = {}
        for a in getattr(env, "assets", None) or ():
            checkpoint()
            a_objs = [o for o in objs if getattr(o, "assets_file", None) is a]
            if a_objs:
                externals_by_file[os.path.basename(getattr(a, "name", ""))] = _externals_of(a_objs)
    else:
        externals_by_file = {os.path.basename(scene_file): _externals_of(objs)}   # PPtr m_FileID -> file name for data refs
    lod_excluded = lod_excluded_renderers(objs, profile)
    by_id = {o.path_id: o for o in objs}
    comps = {}                                                 # go path id -> {type name: [reader objects]}
    if profile and not extra_textures:
        extra_textures = tuple(profile.get("extra_textures", ()))
    terrain_cfg = dict((profile or {}).get("terrain", {}) or {})
    if "heightmap_cap" in terrain_cfg:
        terrain_height_cap = int(terrain_cfg.get("heightmap_cap") or 0)
    if "mesh_tris" in terrain_cfg:
        terrain_tris = int(terrain_cfg.get("mesh_tris") or 0)
    terrain = bool(terrain)
    ddir = dummy_assembly_dir(data_dir, dummy) if info.get("il2cpp") else ""
    try:
        dlls = sum(1 for f in os.listdir(ddir) if f.lower().endswith(".dll")) if ddir else 0
    except OSError:
        dlls = 0
    rep = dict(backend=info.get("backend", ""), il2cpp=bool(info.get("il2cpp")), il2cpp_export=bool(allow and info.get("il2cpp")),
               dummy_assemblies=ddir, dummy_dlls=dlls, texture_format=dict(mode=tex_fmt),
               skipped_inactive=0, skipped_disabled=0, skipped_skinned=0, skinned_exported=0, skinned_skipped_secondary_camera=0,
               skinned_blendshapes_ignored=0, skins_exported=0, skins_skipped_no_weights=0, skins_skipped_bad_transform=0, skin_bones=0, skin_vertices=0,
               skipped_nomesh=0, skipped_skip_class=0, particles=0, textures_failed=0,
               meshes_failed=0, static_batched=0, lightmapped_nodes=0, lightmap_no_uv1=0, texts=0, texts_skipped_screen_ui=0, texts_skipped_inactive=0,
               texts_disabled=0, textures_capped=[], material_textures=0, materials_with_texture=0,
               colliders_capsule=0, colliders_sphere=0, rigidbodies=0, joints=0,
               sprites_exported=0, lines_exported=0, sprites_sliced_ignored=0, sprites_skipped={}, lines_skipped={},
               prefabs=0, prefab_nodes=0, prefab_roots_skipped=0, prefab_meshes=0, prefab_materials=0, prefab_colliders=0, prefab_errors=0,
               bundle_files=0, bundles_loaded=0, bundle_errors=0, bundle_prefabs=0, bundle_prefab_nodes=0,
               catalog_files=0, catalog_bundles=0, catalog_addresses=0, content_state_files=0,
               scene_rank=[], bundle_scene=None, peak_rss_mb=None,
               terrain=dict(count=0, meshes=0, triangles=0, vertices=0, heightmaps=0, heightmap_bytes=0, holes=0, splat_textures=0,
                            layers=0, trees=0, details=0, section_bytes=0, skipped=0, records=[]))
    # Raw renderer accounting: every scene MeshRenderer / SkinnedMeshRenderer / SpriteRenderer / LineRenderer is either exported as a
    # NODE or skipped for exactly one reason. `renderers.skipped` is the cause histogram (e.g. a scene with "205 of 549" nodes shows
    # inactive / disabled / secondary-camera / no-mesh counts here instead of only the per-type scalars below).
    rep["renderers"] = dict(raw=dict(mesh=0, skinned=0, sprites=0, lines=0, total=0),
                            exported=dict(mesh=0, skinned=0, sprites=0, lines=0, total=0),
                            skipped={})
    if inv is not None:
        try:
            rep["scene_rank"] = scene_rank_report(rank_scenes(inv))
        except UnityGameError:
            rep["scene_rank"] = []
    if bundle_scene_info:
        rep["bundle_scene"] = dict(bundle_scene_info)
    tr, goi = {}, {}
    lm_settings = None
    rs_obj = None
    for o in objs:
        checkpoint()
        t = o.type.name
        if t in SCENE_RENDERER_KEYS:
            rep["renderers"]["raw"][SCENE_RENDERER_KEYS[t]] += 1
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
            goi.setdefault(o.path_id, {}).update(name=d.m_Name, active=bool(d.m_IsActive), layer=int(getattr(d, "m_Layer", 0) or 0),
                                                   tag=int(getattr(d, "m_Tag", 0) or 0))
        elif t in ("MeshFilter", "MeshRenderer", "BoxCollider", "CapsuleCollider", "SphereCollider", "MeshCollider", "Rigidbody", "Light",
                   "SkinnedMeshRenderer", "ParticleSystemRenderer", "ParticleSystem", "Animator", "Animation", "Canvas", "Camera", "SpriteRenderer",
                   "LineRenderer", "Terrain", "TerrainCollider"):
            g = o.read().m_GameObject.path_id
            goi.setdefault(g, {}).setdefault(t, []).append(o)
        elif t in JOINT_TYPES:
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
            checkpoint()
            chain.append(cur)
            cur = tr[cur]["father"]
        m = world_cache.get(cur) if cur in world_cache else mat_identity()
        for t in reversed(chain):
            checkpoint()
            x = tr[t]
            m = mat_mul(m, mat_trs(rect_local_pos(tr, t), x["q"], x["s"]))
            world_cache[t] = m
        return world_cache[tid]

    def active(gid):
        seen = set()
        while gid and gid not in seen:
            checkpoint()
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
            r = compress_texture(_decode_texture(t, tex_cap, flags_default), tex_fmt == "dxt", rep["texture_format"])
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

    shader_memo = {}

    def _read_shader(sptr):
        """m_Shader PPtr -> parsed Shader object, parsed once per (file, path id) per level (a Shader typetree is large; hundreds of
        materials share a few dozen shaders and every consumer only reads it). Failures are cached as the same exception."""
        k = _ptr_key(sptr)
        if k is None:
            return sptr.read()
        hit = shader_memo.get(k)
        if hit is None:
            try:
                hit = (True, sptr.read())
            except Exception as e:                         # noqa: BLE001
                hit = (False, e)
            shader_memo[k] = hit
        if not hit[0]:
            raise hit[1]
        return hit[1]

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
            shobj = _read_shader(m.m_Shader)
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

    mask_stat_cache = {}

    def mask_means(ptr):
        """(r, g, b, a) channel means of a Texture2D (64x64 downsample) or None when it cannot be decoded; cached per texture."""
        k = _ptr_key(ptr)
        if k in mask_stat_cache:
            return mask_stat_cache[k]
        res = None
        try:
            im = ptr.read().image.convert("RGBA").resize((64, 64))
            px = list(im.getdata())
            n = float(len(px)) * 255.0
            res = tuple(sum(p[c] for p in px) / n for c in range(4))
        except Exception:                                      # noqa: BLE001
            res = None
        mask_stat_cache[k] = res
        return res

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
            hdrp = hdrp_material_info(shn, floats, cols, [nm for nm, _env in props], kws, queue)
            # albedo: the shader's real main-colour property (profile override -> known names -> shader 2D props -> material order)
            main_nm, main = mat_main(raw)
            if hdrp is not None:
                # exact HDRP base map wins over the generic guess (still keeps the RenderTexture fallback path below)
                hnm = pick_texture_prop(hdrp["base_maps"], props, lambda n: texture_usable(texs[n]))
                if hnm:
                    main_nm, main = hnm, texs[hnm]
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
                    checkpoint()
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
            if hdrp is not None:
                hnm = pick_texture_prop((hdrp["emissive_map"],), props, lambda n: texture_usable(texs[n]))
                if hnm:
                    emis_nm = hnm
            emis_env = texs.get(emis_nm) if emis_nm else None
            emis_ok = emis_env is not None and texture_usable(emis_env)
            emis_col_nm = pick_color_prop(shobj, cols, "emission")
            emis4 = cols.get(emis_col_nm) or cols.get("_EmissionColor", (0, 0, 0, 1))
            if hdrp is not None and hdrp["emissive_color"] in cols:
                emis4 = cols[hdrp["emissive_color"]]
            emis = emis4[:3]
            has_em = max(emis) > 0.01 or ("_EMISSION" in kws and emis_ok)
            col_nm = pick_color_prop(shobj, cols, "albedo")
            color = cols.get(col_nm) or (1, 1, 1, 1)
            if hdrp is not None and hdrp["base_color"] in cols:
                color = cols[hdrp["base_color"]]
            if hdrp is not None and emis_ok:
                has_em = True
            if needs_fallback and not screen_fb and max(emis) > 0.01:
                color = (emis[0], emis[1], emis[2], 1.0)       # screen without a texture: its own emissive colour, not dark grey
                rep["screen_emissive_fallback"] = rep.get("screen_emissive_fallback", 0) + 1
            cls, fl = classify(shn, floats, kws, queue, has_em, game_cs)
            if needs_fallback and not screen_fb and max(emis) > 0.01 and cls in (CLASS_LIT, CLASS_UNLIT):
                cls = CLASS_EMISSIVE
            normal_tex = mask_tex = -1
            normal_scale, metallic, smoothness = 1.0, 0.0, 0.5
            cutoff = floats.get("_Cutoff", 0.5)
            if hdrp is not None:
                # HDRP Lit family: pass the normal / mask textures through unchanged (same TEXI/TEXD path, no re-encode) and
                # carry the scalar fallbacks the world shader needs. The normal / mask envs use the material's own tiling.
                def hdrp_tex(cands):
                    nm = pick_texture_prop(cands, props, lambda n: texture_usable(texs[n]))
                    env = texs.get(nm) if nm else None
                    return tex_ix(env.m_Texture) if env is not None and texture_usable(env) else -1
                normal_tex = hdrp_tex(HDRP_NORMAL_MAPS)
                mask_tex = hdrp_tex(HDRP_MASK_MAPS)
                normal_scale, metallic, smoothness = hdrp["normal_scale"], hdrp["metallic"], hdrp["smoothness"]
                if mask_tex >= 0:
                    mnm = pick_texture_prop(HDRP_MASK_MAPS, props, lambda n: texture_usable(texs[n]))
                    if mask_map_degenerate(mask_means(texs[mnm].m_Texture)):
                        mask_tex = -1                          # unpacked mask: keep the scalars, never let G=0 black the mesh out
                        metallic, smoothness = hdrp_remap_scalars(floats)
                        rep["hdrp_mask_dropped_degenerate"] = rep.get("hdrp_mask_dropped_degenerate", 0) + 1
                if max(emis) > HDR_EMISSION_CAP:
                    emis = tame_hdr_emission(emis)
                    rep["hdrp_emission_tamed"] = rep.get("hdrp_emission_tamed", 0) + 1
                cutoff = hdrp["alpha_cutoff"]
                rep["hdrp_materials"] = rep.get("hdrp_materials", 0) + 1
                rep["hdrp_" + hdrp["family"][5:]] = rep.get("hdrp_" + hdrp["family"][5:], 0) + 1
                if normal_tex >= 0:
                    rep["hdrp_normal_maps"] = rep.get("hdrp_normal_maps", 0) + 1
                if mask_tex >= 0:
                    rep["hdrp_mask_maps"] = rep.get("hdrp_mask_maps", 0) + 1
                if hdrp["decal"]:
                    rep["hdrp_decals"] = rep.get("hdrp_decals", 0) + 1
                if hdrp["surface"] == "cutout":
                    rep["hdrp_cutout"] = rep.get("hdrp_cutout", 0) + 1
                elif hdrp["surface"] == "transparent":
                    rep["hdrp_transparent"] = rep.get("hdrp_transparent", 0) + 1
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
                                 cutoff=cutoff, st=st, shader=pb.name(shn), name=pb.name(matname), queue=queue,
                                 normal_tex=normal_tex, mask_tex=mask_tex, normal_scale=normal_scale, metallic=metallic, smoothness=smoothness)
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

    skin_raw = {}

    def skinned_mesh_ix(sr, rd, ptr, render_matrix):
        """baked (world space) mesh of a SkinnedMeshRenderer. The cache key carries the renderer path id: the same mesh skinned
        under different bones / poses gives different geometry. The raw MeshHandler dict (bone indices / weights) is kept for SKIN."""
        if ptr is None or not getattr(ptr, "path_id", 0):
            return -1, None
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
            skin_raw[k] = dict(obj=mobj, mesh=m)
            bones = [world(getattr(p, "path_id", 0)) for p in (getattr(rd, "m_Bones", None) or [])]
            bps = [mat4_rows(bp) for bp in (getattr(mobj, "m_BindPose", None) or [])]
            shapes = getattr(getattr(mobj, "m_Shapes", None), "shapes", None)
            if shapes is None and isinstance(getattr(mobj, "m_Shapes", None), (list, tuple)):
                shapes = mobj.m_Shapes
            if shapes:
                rep["skinned_blendshapes_ignored"] += len(shapes)
            return bake_skinned_mesh(m, bones, bps, render_matrix)
        return pb.add_mesh(k, build), k

    def skin_record_from(rd, mi, key, tmap, bone_name_of, renderer_name):
        """SKIN record for one already-baked SkinnedMeshRenderer: raw weights -> 4 normalised influences, the renderer's m_Bones
        hierarchy (local TRS + nearest bone parent) and m_BindPose. Returns (record, None) or (None, reason) so the caller reports
        and drops a skin instead of aborting the pack: reason "no_weights" (no usable influence) or "bad_transform" (a non-finite
        bone TRS / bind pose from the scene, which the validator would reject)."""
        raw = skin_raw.get(key)
        if mi < 0 or not raw:
            return None, "no_weights"
        m, mobj = raw.get("mesh") or {}, raw.get("obj")
        verts = m.get("v") or ()
        bi, bw = m.get("bi"), m.get("bw")
        if not bi or not bw or len(bi) != len(verts) or len(bw) != len(verts):
            return None, "no_weights"
        tids = [int(getattr(p, "path_id", 0) or 0) for p in (getattr(rd, "m_Bones", None) or [])]
        nb = len(tids)
        if nb <= 0:
            return None, "no_weights"
        weights, any_weight = [], False
        for k in range(len(verts)):
            checkpoint()
            r = normalize_skin_weights(bi[k], bw[k], nb)
            if r is None:
                r = ((0, 0, 0, 0), (0.0, 0.0, 0.0, 0.0))
            else:
                any_weight = True
            weights.append(r)
        if not any_weight:
            return None, "no_weights"
        bone_slot = {}
        for i, t in enumerate(tids):
            checkpoint()
            if t and t not in bone_slot:
                bone_slot[t] = i
        bones = []
        for k, t in enumerate(tids):
            checkpoint()
            x = tmap.get(t)
            if x is None:
                bones.append(dict(name="", parent=-1, pos=(0.0, 0.0, 0.0), quat=(0.0, 0.0, 0.0, 1.0), scale=(1.0, 1.0, 1.0)))
                continue
            try:
                trs_ok = all(math.isfinite(float(v)) for v in tuple(x["p"]) + tuple(x["q"]) + tuple(x["s"]))
            except (TypeError, ValueError):
                trs_ok = False
            if not trs_ok:
                return None, "bad_transform"
            parent, f, seen = -1, x["father"], set()
            while f and f in tmap and f not in seen:
                checkpoint()
                seen.add(f)
                if f in bone_slot:
                    parent = bone_slot[f]
                    break
                f = tmap[f]["father"]
            if parent == k:                                    # defensive: a corrupt cyclic scene graph must not self-parent
                parent = -1
            bones.append(dict(name=bone_name_of(x["go"]), parent=parent, pos=x["p"], quat=x["q"], scale=x["s"]))
        try:
            bps = [mat4_rows(bp) for bp in (getattr(mobj, "m_BindPose", None) or [])]
            bps_ok = not any(bp is None for bp in bps) and all(math.isfinite(float(v)) for bp in bps for row in bp for v in row)
        except (TypeError, ValueError):
            bps_ok = False
        if not bps_ok:
            return None, "bad_transform"
        if len(bps) > nb:
            bps = bps[:nb]
        elif len(bps) < nb:
            bps = bps + [mat_identity() for _ in range(nb - len(bps))]
        rp = getattr(rd, "m_RootBone", None)
        rid = int(getattr(rp, "path_id", 0) or 0)
        root = bone_slot.get(rid, -1) if rid else -1
        return dict(mesh=mi, name=renderer_name, root=root, bones=bones, weights=weights, bindposes=bps), None

    def skin_for_renderer(rd, mi, key, gid):
        return skin_record_from(rd, mi, key, tr, lambda g: goi.get(g, {}).get("name", ""),
                                node_path(gid) or goi.get(gid, {}).get("name", "") or "")

    def terrain_for(gid, g, pos, quat, scale):
        """one Terrain component -> TERR record + a render / collision mesh node on the ordinary MESH / NODE path."""
        for tobj in g.get("Terrain", []):
            checkpoint()
            try:
                tdobj = tobj.read()
            except Exception as e:                             # noqa: BLE001
                rep["terrain"]["skipped"] += 1
                log("terrain %s read failed: %s" % (gid, str(e)[:80]))
                continue
            if not int(_tget(tdobj, "m_Enabled", default=1) or 0):
                rep["terrain"]["skipped"] += 1
                continue
            tdptr = _tget(tdobj, "m_TerrainData")
            if _ptr_key(tdptr) is None:
                rep["terrain"]["skipped"] += 1
                continue
            try:
                td = tdptr.read()
            except Exception as e:                             # noqa: BLE001
                rep["terrain"]["skipped"] += 1
                log("terrain %s data failed: %s" % (gid, str(e)[:80]))
                continue
            info = terrain_heightmap(td)
            if info is None:
                rep["terrain"]["skipped"] += 1
                continue
            res = int(info["res"])
            hcap = int(terrain_height_cap or 0)
            packed_h = res if hcap <= 1 or hcap >= res else hcap
            hidx = terrain_sample_indices(res, packed_h)
            heights = info["heights"]
            hbytes = b"".join(struct.pack("<H", heights[iz * res + ix]) for iz in hidx for ix in hidx)
            stride = max(1, int(round((res - 1) / float(max(1, packed_h - 1)))))
            splatdb = _tget(td, "m_SplatDatabase")
            layer_ptrs = list(_tget(splatdb, "m_TerrainLayers", default=()) or ())
            if not layer_ptrs:
                layer_ptrs = list(_tget(td, "m_TerrainLayers", default=()) or ())
            layers = []
            first_tile, first_off = (1.0, 1.0), (0.0, 0.0)
            for lp in layer_ptrs:
                checkpoint()
                try:
                    ld = lp.read()
                except Exception:                              # noqa: BLE001
                    continue
                diff = tex_ix(_tget(ld, "m_DiffuseTexture"))
                norm = tex_ix(_tget(ld, "m_NormalMapTexture"), TEXI_LINEAR)
                mask = tex_ix(_tget(ld, "m_MaskMapTexture"), TEXI_LINEAR)
                tile = _tvec2(_tget(ld, "m_TileSize"), (1.0, 1.0))
                off = _tvec2(_tget(ld, "m_TileOffset"), (0.0, 0.0))
                if not layers:
                    first_tile, first_off = tile, off
                layers.append(dict(diffuse=diff, normal=norm, mask=mask,
                                   flags=(TERR_LAYER_F_DIFFUSE if diff >= 0 else 0) | (TERR_LAYER_F_NORMAL if norm >= 0 else 0)
                                         | (TERR_LAYER_F_MASK if mask >= 0 else 0),
                                   tile=tile, offset=off, metallic=float(_tget(ld, "m_Metallic", default=0.0) or 0.0),
                                   smoothness=float(_tget(ld, "m_Smoothness", default=0.0) or 0.0),
                                   normal_scale=float(_tget(ld, "m_NormalScale", default=1.0) or 1.0)))
            alpha_ptrs = list(_tget(splatdb, "m_AlphaTextures", default=()) or _tget(splatdb, "m_ControlTextures", default=()) or ())
            splat_tex = tex_ix(alpha_ptrs[0], TEXI_LINEAR | 2) if alpha_ptrs else -1
            splat_res = int(_tget(splatdb, "m_AlphamapResolution", default=0) or 0)
            if splat_res <= 0 and alpha_ptrs:
                try:
                    a = alpha_ptrs[0].read()
                    splat_res = int(getattr(getattr(a, "image", None), "width", 0) or getattr(a, "m_Width", 0) or 0)
                except Exception:                              # noqa: BLE001
                    splat_res = 0
            dd = _tget(td, "m_DetailDatabase") or _tget(td, "m_TreeDatabase")
            trees = len(_tget(dd, "m_TreeInstances", default=()) or ())
            detail_list = _tget(dd, "m_DetailInstances", default=None)
            if detail_list is not None and len(detail_list) > 0:
                details = len(detail_list)
            else:
                details = 0
                for p in (_tget(dd, "m_Patches", default=()) or ()):
                    checkpoint()
                    cov = _tget(p, "coverage", default=()) or ()
                    details += sum(1 for v in cov if v)
            mres = terrain_mesh_resolution(res, terrain_tris)
            gm = terrain_grid_mesh(heights, res, info["size"], mres, info["holes"], first_tile, first_off)
            if layers and layers[0]["diffuse"] >= 0:
                first_diff = layers[0]["diffuse"]
                material = pb.add_material(("terrain", first_diff), lambda first_diff=first_diff: make_material(
                    tex=first_diff, cls=CLASS_LIT, color=(1.0, 1.0, 1.0, 1.0), st=(1.0, 1.0, 0.0, 0.0),
                    shader=pb.name("Terrain/Mesh"), name=pb.name("Terrain")))
            else:
                material = mat_ix(_tget(tdobj, "m_MaterialTemplate"))
                if material < 0:
                    material = pb.add_material(("terrain-default",), lambda: make_material(
                        cls=CLASS_LIT, shader=pb.name("Terrain/Mesh"), name=pb.name("Terrain")))
            mi = pb.add_mesh(("terrain", _ptr_key(tdptr), res, mres, int(terrain_tris or 0)), lambda gm=gm: gm["mesh"])
            node = -1
            if mi >= 0 and gm["triangles"] > 0:
                node = len(pb.nodes)
                pb.add_node(mi, [material], g.get("name", "") or "Terrain", pos, quat, scale, 1)   # bit0: MeshCollider wanted
            holes = pack_terrain_holes(info["holes"], res)
            rec = dict(node=node, name=g.get("name", "") or "Terrain", pos=pos, quat=quat, scale=scale, size=info["size"],
                       res=res, packed_res=packed_h, stride=stride, heights=hbytes, holes=holes, holes_res=res if holes else 0,
                       layers=layers, splat_tex=splat_tex, splat_res=splat_res,
                       flags=TERR_F_HEIGHTS | TERR_F_MESH | (TERR_F_SPLAT if splat_tex >= 0 else 0) | (TERR_F_HOLES if holes else 0),
                       material=material, basemap=float(_tget(tdobj, "m_SplatMapDistance", default=0.0) or 0.0),
                       tree_count=trees, detail_count=details, triangles=gm["triangles"], vertices=gm["vertices"])
            pb.add_terrain(rec)
            tr_ = rep["terrain"]
            tr_["count"] += 1
            tr_["meshes"] += 1 if node >= 0 else 0
            tr_["triangles"] += gm["triangles"]
            tr_["vertices"] += gm["vertices"]
            tr_["heightmaps"] += 1
            tr_["heightmap_bytes"] += len(hbytes)
            tr_["holes"] += 1 if holes else 0
            tr_["splat_textures"] += 1 if splat_tex >= 0 else 0
            tr_["layers"] += len(layers)
            tr_["trees"] += trees
            tr_["details"] += details
            tr_["records"].append(dict(node=node, name=rec["name"], res=res, packed_res=packed_h, mesh_res=mres,
                                       triangles=gm["triangles"], vertices=gm["vertices"], layers=len(layers),
                                       splat_tex=splat_tex, splat_res=splat_res, trees=trees, details=details,
                                       heightmap_bytes=len(hbytes), holes=bool(holes), material=material,
                                       size=[round(float(x), 3) for x in info["size"]]))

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
            checkpoint()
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
            checkpoint()
            seen.add(gid)
            g = goi.get(gid)
            if not g:
                break
            parts.append(g.get("name", ""))
            t = g.get("Transform")
            f = tr[t]["father"] if t in tr else 0
            gid = tr[f]["go"] if f in tr else 0
        return "/".join(reversed(parts))

    prefab_animators = []                                 # (prefab index, kind, path below the prefab root, Animator / Animation object): ANOW prefab owners
    # animation binding path hashes: Unity stores CRC32(name) for every transform. AssetStudio indexes the full hierarchy path and all of
    # its suffixes (a clip can be authored relative to any ancestor); the same rule is used here, so a generic clip's track path resolves
    # to the node path the world already knows.
    anim_paths = {}
    for gid in goi:
        checkpoint()
        if "Transform" not in goi[gid] or "name" not in goi[gid]:
            continue
        p = node_path(gid)
        while p:
            checkpoint()
            anim_paths.setdefault(anim_path_hash(p), p)
            k = p.find("/")
            if k < 0:
                break
            p = p[k + 1:]

    def typetree(o):
        """full serialized typetree of UnityPy object `o` (module fields the generated classes do not expose)."""
        try:
            if hasattr(o, "read_typetree"):
                return o.read_typetree()
            return o.read().read_typetree()
        except Exception:                                  # noqa: BLE001
            return None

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
            checkpoint()
            seen.add(cur)
            g2 = goi.get(cur) or {}
            for c in g2.get("Camera", []):
                checkpoint()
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

    def skip_renderer(kind, why, n=1):
        """unified renderer skip histogram (kind: mesh / skinned / sprites / lines; why: inactive, disabled, ...)."""
        d = rep["renderers"]["skipped"]
        d[why] = d.get(why, 0) + n

    def skip_count(kind, why, n=1):
        d = rep[kind + "_skipped"]
        d[why] = d.get(why, 0) + n
        skip_renderer(kind, why, n)

    # render-visibility filters (profile opt-in, so packs of other games stay byte-identical):
    #   "cull_by_camera_mask": true  -> renderers on a layer the game's MainCamera-tagged camera does not draw (trigger volumes, map-radar proxies,
    #                                   collider helpers) are not exported; "hide_layers": [ids] adds explicit layers.
    #   "hide_materials": ["name"]   -> a renderer whose materials are ALL in this list (debug materials the game never shows) is not exported.
    hide_layer_set, hide_mat_names = set(), set((profile or {}).get("hide_materials", []) or [])
    for _l in (profile or {}).get("hide_layers", []) or []:
        checkpoint()
        hide_layer_set.add(int(_l))
    if (profile or {}).get("cull_by_camera_mask"):
        _best = None
        for _gid2, _g2 in goi.items():
            checkpoint()
            if _g2.get("tag") != 5 and str(_g2.get("name", "")).replace(" ", "").lower() != "maincamera":   # tag 5 = MainCamera (built games often store 0)
                continue
            for _c in _g2.get("Camera", []):
                checkpoint()
                try:
                    _cd = _c.read()
                except Exception:                              # noqa: BLE001
                    continue
                if getattr(_cd, "orthographic", 0):
                    continue
                _key = (-float(_cd.m_Depth), _gid2)
                if _best is None or _key < _best[0]:
                    _best = (_key, int(_cd.m_CullingMask.m_Bits) & 0xFFFFFFFF)
        if _best is not None and _best[1] != 0xFFFFFFFF:
            hide_layer_set.update(i for i in range(32) if not (_best[1] >> i) & 1)
            rep["cull_mask_hidden_layers"] = sorted(hide_layer_set)

    def renderer_hidden(gid, mat_ptrs=()):
        """-> reason string when the profile filters hide this renderer, else ''."""
        if hide_layer_set and goi[gid].get("layer", 0) in hide_layer_set:
            return "hidden_layer"
        if hide_mat_names and mat_ptrs:
            try:
                if all(mp.read().m_Name in hide_mat_names for mp in mat_ptrs if getattr(mp, "path_id", 0)):
                    return "hidden_material"
            except Exception:                                  # noqa: BLE001
                pass
        return ""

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
            checkpoint()
            for c in g2.get("Camera", []):
                checkpoint()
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
            gen[0] = _text_generator(data_dir, objs[0].assets_file.unity_version, log=log, dummy_assemblies=dummy) if objs else None
            if gen[0] is None:
                rep["texts_no_typetree_generator"] = True
        return gen[0]

    # profile "material_swaps": {node path: material name}. The scene file stores a material the game's own code replaces before the first frame
    # (e.g. ATMScript.Start -> buttonMeshRend.sharedMaterial = buttonDefaultMaterial); the replacement is looked up among the scene's renderer materials.
    swaps = dict((profile or {}).get("material_swaps", {}) or {})
    swap_ptrs = {}

    def swap_ptr(name):
        if not swap_ptrs:
            for g2 in goi.values():
                checkpoint()
                for r2 in g2.get("MeshRenderer", []):
                    checkpoint()
                    try:
                        for mp in r2.read().m_Materials:
                            checkpoint()
                            if _ptr_key(mp) is not None:
                                swap_ptrs.setdefault(mp.read().m_Name, mp)
                    except Exception:                          # noqa: BLE001
                        pass
            swap_ptrs.setdefault("", None)
        return swap_ptrs.get(name)

    # plain StreamingAssets bundles are read like asset files: their prefab/scene roots become PREF records and their
    # MonoBehaviours / AudioClips / named textures join the DATA / AUDI / extra-texture tables below.
    bundle_files = streaming_bundles(data_dir) if bundles else []
    if bundle_scene_info:                                    # the selected scene bundle is the active scene, never a PREF source
        bundle_files = [b for b in bundle_files if b != bundle_scene_info["bundle"]]
    rep["bundle_files"] = len(bundle_files)
    if bundles:
        try:
            adata = addressables_data(data_dir)
        except (OSError, ValueError, struct.error):
            adata = {}
        rep["catalog_files"] = len([c for c in adata.get("catalogs") or () if not c.get("error")])
        rep["catalog_bundles"] = len(adata.get("bundles") or ())
        rep["catalog_addresses"] = int(adata.get("address_count") or 0)
        rep["content_state_files"] = len([c for c in adata.get("content_state") or () if not c.get("error")])

    # prefab assets: GameObject roots in the asset files (sharedassetsN / resources) and in plain StreamingAssets AssetBundles
    # (classic bundles + Addressables content) that are not placed in the scene. Their whole hierarchy becomes a PREF record
    # (root name + path id), PNOD / PNMT records carry hierarchy / local transforms / mesh / material / collider data, and their
    # meshes / materials / textures join the normal tables. The world can instantiate any root by name / path id.
    if prefabs:
        pf_mats = set()
        sources = [(af, os.path.join(data_dir, af)) for af in data_files(data_dir)
                   if af != scene_file and not af.startswith("level") and af not in ("globalgamemanagers", "unity default resources")]
        sources += [(bf, os.path.join(data_dir, bf)) for bf in bundle_files]
        bundle_set = set(bundle_files)
        # The prefab pass converts every prefab (meshes, materials, DXT textures) of every asset file: on a big game it is the longest
        # part of a level and the same for every level. Report it as its own stage with real progress (files + roots done / 1000).
        _pf_n = max(1, len(sources))

        def _pf_progress(fi, ri=0, rn=1):
            if progress is not None:
                progress.set("prefabs", int(1000 * (fi + ri / float(max(1, rn))) / _pf_n), 1000)
        _pf_progress(0)
        for _pf_i, (af, a_path) in enumerate(sources):
            checkpoint()
            _pf_progress(_pf_i)
            is_bundle = af in bundle_set
            try:
                aenv = UnityPy.load(a_path)
            except Exception as e:                              # noqa: BLE001 - one unreadable/encrypted bundle must not break the pack
                rep["prefab_errors"] += 1
                if is_bundle:
                    rep["bundle_errors"] = rep.get("bundle_errors", 0) + 1
                    log("bundle %s failed: %s" % (af, str(e)[:100]))
                continue
            if is_bundle:
                rep["bundles_loaded"] = rep.get("bundles_loaded", 0) + 1
            a_objs = sorted(aenv.objects, key=lambda o: o.path_id)
            prefab_lod_excluded = lod_excluded_renderers(a_objs, profile)
            atr, agoi = {}, {}
            for o in a_objs:
                checkpoint()
                t = o.type.name
                if t in ("Transform", "RectTransform"):
                    try:
                        d = o.read()
                    except Exception:                          # noqa: BLE001
                        continue
                    atr[o.path_id] = dict(go=d.m_GameObject.path_id, father=d.m_Father.path_id, p=(d.m_LocalPosition.x, d.m_LocalPosition.y, d.m_LocalPosition.z),
                                          q=(d.m_LocalRotation.x, d.m_LocalRotation.y, d.m_LocalRotation.z, d.m_LocalRotation.w),
                                          s=(d.m_LocalScale.x, d.m_LocalScale.y, d.m_LocalScale.z), rect=(t == "RectTransform"))
                    if t == "RectTransform" and getattr(d, "m_SizeDelta", None) is not None:
                        v2 = lambda a, dflt=(0.0, 0.0): (float(a.x), float(a.y)) if a is not None else dflt     # noqa: E731
                        atr[o.path_id].update(sd=v2(d.m_SizeDelta), pv=v2(getattr(d, "m_Pivot", None), (0.5, 0.5)), amin=v2(getattr(d, "m_AnchorMin", None)),
                                              amax=v2(getattr(d, "m_AnchorMax", None)))
                        if getattr(d, "m_AnchoredPosition", None) is not None:
                            atr[o.path_id]["ap"] = v2(d.m_AnchoredPosition)
                elif t == "GameObject":
                    try:
                        d = o.read()
                    except Exception:                          # noqa: BLE001
                        continue
                    agoi[o.path_id] = dict(name=d.m_Name, active=bool(d.m_IsActive))
                elif t in ("MeshFilter", "MeshRenderer", "SkinnedMeshRenderer", "BoxCollider", "MeshCollider", "Animator", "Animation"):
                    try:
                        g = o.read().m_GameObject.path_id
                    except Exception:                          # noqa: BLE001
                        continue
                    agoi.setdefault(g, {}).setdefault(t, []).append(o)
            achildren = {}
            for tid, x in atr.items():
                checkpoint()
                achildren.setdefault(x["father"], []).append(tid)
            for v in achildren.values():
                checkpoint()
                v.sort()
            lw_cache = {}

            def alocal(tid):
                if tid in lw_cache:
                    return lw_cache[tid]
                x = atr.get(tid)
                if x is None:
                    return mat_identity()
                base = alocal(x["father"]) if x["father"] else mat_identity()
                m = mat_mul(base, mat_trs(rect_local_pos(atr, tid), x["q"], x["s"]))
                lw_cache[tid] = m
                return m

            roots = [tid for tid, x in atr.items() if not x["father"] and x["go"] in agoi]
            roots.sort(key=lambda tid: (agoi[atr[tid]["go"]].get("name", ""), tid))
            for _pf_r, rtid in enumerate(roots):
                checkpoint()
                if _pf_r % 4 == 0:
                    _pf_progress(_pf_i, _pf_r, len(roots))
                nodes, seen = [], set()

                def collect(tid, parent_local, depth=0):
                    if depth > 256 or tid in seen or tid not in atr:
                        return
                    seen.add(tid)
                    gid = atr[tid]["go"]
                    if gid not in agoi:
                        return
                    mine = len(nodes)
                    nodes.append((gid, tid, parent_local))
                    for ct in achildren.get(tid, []):
                        checkpoint()
                        collect(ct, mine, depth + 1)

                collect(rtid, -1)
                if not any(agoi.get(g, {}).get("MeshRenderer") or agoi.get(g, {}).get("SkinnedMeshRenderer")
                           or agoi.get(g, {}).get("BoxCollider") or agoi.get(g, {}).get("MeshCollider")
                           for g, _t, _pl in nodes):
                    rep["prefab_roots_skipped"] += 1
                    continue
                try:
                    first = len(pb.pnodes)
                    for (gid, tid, parent_local) in nodes:
                        checkpoint()
                        g = agoi.get(gid, {})
                        x = atr[tid]
                        lpos = rect_local_pos(atr, tid)
                        flags = 0 if g.get("active", True) else PREF_INACTIVE
                        mesh, mats, baked, skin_key = -1, [], False, None
                        mrs = [r for r in g.get("MeshRenderer", [])
                               if not renderer_visibility_reason(r, r.read(), prefab_lod_excluded, profile)]
                        srs = [r for r in g.get("SkinnedMeshRenderer", [])
                               if not renderer_visibility_reason(r, r.read(), prefab_lod_excluded, profile)]
                        if mrs:
                            rd = mrs[0].read()
                            flt = g.get("MeshFilter")
                            if flt:
                                try:
                                    mi = mesh_ix(flt[0].read().m_Mesh)
                                except Exception:              # noqa: BLE001
                                    mi = -1
                                if mi >= 0:
                                    mats = [m for m in (mat_ix(p) for p in (getattr(rd, "m_Materials", None) or [])) if m >= 0]
                                    if not mats:
                                        mats = [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
                                    if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                                        rep["prefab_skipped_skip_class"] = rep.get("prefab_skipped_skip_class", 0) + 1
                                        mats = []
                                    else:
                                        mesh = mi
                        elif srs:
                            sr = srs[0]
                            try:
                                rd = sr.read()
                            except Exception:              # noqa: BLE001
                                rd = None
                            mp = getattr(rd, "m_Mesh", None) if rd is not None else None
                            if mp is not None and getattr(mp, "path_id", 0):
                                pm = alocal(x["father"]) if x["father"] else mat_identity()
                                inv = mat_inverse(pm)
                                ltrs = mat_trs(lpos, x["q"], x["s"])
                                key = ("prefab_skinned", af, gid, int(getattr(sr, "path_id", 0)))
                                skin_key = key

                                def build_pf_skin(mp=mp, rd=rd, inv=inv, ltrs=ltrs, key=key):
                                    try:
                                        mobj = mp.read()
                                        m = _mesh_from_unity(mobj)
                                    except Exception as e:     # noqa: BLE001
                                        log("prefab skinned mesh %s failed: %s" % (key, str(e)[:80]))
                                        m = None
                                    if m is None:
                                        rep["meshes_failed"] += 1
                                        return None
                                    skin_raw[key] = dict(obj=mobj, mesh=m)
                                    bones = [mat_mul(inv, alocal(getattr(bp, "path_id", 0))) for bp in (getattr(rd, "m_Bones", None) or [])]
                                    bps = [mat4_rows(bp) for bp in (getattr(mobj, "m_BindPose", None) or [])]
                                    return bake_skinned_mesh(m, bones, bps, ltrs)
                                mi = pb.add_mesh(key, build_pf_skin)
                                if mi >= 0:
                                    mats = [m for m in (mat_ix(p) for p in (getattr(rd, "m_Materials", None) or [])) if m >= 0]
                                    if not mats:
                                        mats = [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
                                    if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                                        rep["prefab_skipped_skip_class"] = rep.get("prefab_skipped_skip_class", 0) + 1
                                        mats = []
                                    else:
                                        mesh, baked = mi, True
                        box = None
                        for mc in g.get("MeshCollider", []):
                            checkpoint()
                            try:
                                md = mc.read()
                            except Exception:              # noqa: BLE001
                                continue
                            if getattr(md, "m_Enabled", 1):
                                flags |= PREF_COLLIDER
                                rep["prefab_colliders"] += 1
                        for bc in g.get("BoxCollider", []):
                            checkpoint()
                            try:
                                bd = bc.read()
                            except Exception:              # noqa: BLE001
                                continue
                            if getattr(bd, "m_Enabled", 1) and not getattr(bd, "m_IsTrigger", 0):
                                flags |= PREF_BOX
                                box = ((float(bd.m_Center.x), float(bd.m_Center.y), float(bd.m_Center.z)),
                                       (float(bd.m_Size.x), float(bd.m_Size.y), float(bd.m_Size.z)))
                                rep["prefab_colliders"] += 1
                        if mesh >= 0:
                            rep["prefab_meshes"] += 1
                            pf_mats.update(mats)
                        if baked:                          # skinned mesh is baked in the parent's space -> identity node transform
                            pb.add_prefab_node(mesh, mats, g.get("name", ""), (first + parent_local) if parent_local >= 0 else -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), flags, box)
                        else:
                            p, q, s = mat_decompose(mat_trs(lpos, x["q"], x["s"]))
                            pb.add_prefab_node(mesh, mats, g.get("name", ""), (first + parent_local) if parent_local >= 0 else -1, p, q, s, flags, box)
                        if baked and mesh >= 0 and skin_key is not None:
                            sk, why = skin_record_from(rd, mesh, skin_key, atr, lambda g: agoi.get(g, {}).get("name", ""),
                                                       agoi.get(gid, {}).get("name", ""))
                            if sk is not None:
                                pb.add_skin(sk["mesh"], sk["name"], sk["bones"], sk["weights"], sk["bindposes"], root=sk["root"])
                                rep["skins_exported"] += 1
                                rep["skin_bones"] += len(sk["bones"])
                                rep["skin_vertices"] += len(sk["weights"])
                            else:
                                rep["skins_skipped_" + why] += 1
                    if len(pb.pnodes) > first:
                        root_name = agoi.get(atr[rtid]["go"], {}).get("name", "") or ("prefab%d" % rtid)
                        pf_index = len(pb.prefabs)
                        pb.add_prefab(root_name, af, atr[rtid]["go"], first, len(pb.pnodes) - first)
                        rel_names = []
                        for (gid2, _t2, pl2) in nodes:
                            checkpoint()
                            rel_names.append(((rel_names[pl2] + "/") if pl2 >= 0 else "") + agoi.get(gid2, {}).get("name", ""))
                        for full2 in rel_names:                       # prefab clips resolve their path hashes against the prefab hierarchy too
                            checkpoint()
                            p2 = full2
                            while p2:
                                checkpoint()
                                anim_paths.setdefault(anim_path_hash(p2), p2)
                                k2 = p2.find("/")
                                if k2 < 0:
                                    break
                                p2 = p2[k2 + 1:]
                        for ni2, (gid2, _t2, pl2) in enumerate(nodes):
                            checkpoint()
                            for kind2, tname2 in ((ANOW_KIND_ANIMATOR, "Animator"), (ANOW_KIND_ANIMATION, "Animation")):
                                checkpoint()
                                for co2 in agoi.get(gid2, {}).get(tname2, []):
                                    checkpoint()
                                    rel2 = rel_names[ni2].split("/", 1)[1] if "/" in rel_names[ni2] else ""
                                    prefab_animators.append((pf_index, kind2, rel2, co2))
                        rep["prefabs"] += 1
                        rep["prefab_nodes"] += len(pb.pnodes) - first
                        if is_bundle:
                            rep["bundle_prefabs"] = rep.get("bundle_prefabs", 0) + 1
                            rep["bundle_prefab_nodes"] = rep.get("bundle_prefab_nodes", 0) + len(pb.pnodes) - first
                except Exception as e:                     # noqa: BLE001 - a broken prefab must not break the scene pack
                    rep["prefab_errors"] += 1
                    log("prefab %s/%s failed: %s" % (af, rtid, str(e)[:100]))
        _pf_progress(_pf_n)
        rep["prefab_materials"] = len(pf_mats)
        rep["prefab_meshes_unique"] = len(pb.prefab_meshes)

    # DunGen-style tiles / doorways (optional DUNG section): prefab roots with a Tile component in the asset files. Off by default because
    # it re-reads the asset files (the exporter's normal prefab / DATA passes already keep the scene pack independent of it).
    if dungeon_doors:
        try:
            dg = text_gen()
            drows = collect_dungeon_tiles(data_dir, gen=dg, log=log, rep=rep)
            if drows.get("tiles"):
                pb.dungeon = drows
                rep["dungeon_section"] = dict(tiles=len(drows["tiles"]), doorways=sum(len(t.get("doorways") or ()) for t in drows["tiles"]),
                                              sockets=len(drows.get("sockets") or ()), tilesets=len(drows.get("tilesets") or ()),
                                              flows=len(drows.get("flows") or ()))
        except UnityGameError:
            raise
        except Exception as e:                                 # noqa: BLE001 - a game without DunGen must still export its scene
            rep["dungeon_error"] = str(e)[:160]

    # nodes: every renderer of an active, enabled game object, in path-id order
    node_gids, _cur_gid = [], [0]                         # scene NODE index -> owning GameObject id (ANOW links)
    _orig_add_node = pb.add_node

    def _tracked_add_node(*a, **k):
        node_gids.append(_cur_gid[0])
        return _orig_add_node(*a, **k)
    pb.add_node = _tracked_add_node
    if progress is not None:
        progress.set("objects", 0, max(1, len(goi)))
    for _pi, gid in enumerate(sorted(goi)):
        checkpoint()
        g = goi[gid]
        if progress is not None and (_pi % 16 == 0 or _pi + 1 == len(goi)):
            progress.set("objects", _pi + 1, max(1, len(goi)))
        _cur_gid[0] = gid
        if "Transform" not in g or "name" not in g:
            for tname, key in SCENE_RENDERER_KEYS.items():
                checkpoint()
                if g.get(tname):
                    skip_renderer(key, "no_transform", len(g[tname]))
            continue
        if not include_inactive and not active(gid):
            skip_renderer("mesh", "inactive", len(g.get("MeshRenderer", [])))
            skip_renderer("skinned", "inactive", len(g.get("SkinnedMeshRenderer", [])))
            if "MeshRenderer" in g:
                rep["skipped_inactive"] += 1
            if g.get("SpriteRenderer"):
                skip_count("sprites", "inactive", len(g["SpriteRenderer"]))
            if g.get("LineRenderer"):
                skip_count("lines", "inactive", len(g["LineRenderer"]))
            continue
        if start_off_prefixes and _under(node_path(gid), start_off_prefixes):
            skip_renderer("mesh", "inactive_at_start", len(g.get("MeshRenderer", [])))
            skip_renderer("skinned", "inactive_at_start", len(g.get("SkinnedMeshRenderer", [])))
            rep["skipped_inactive_at_start"] = (rep.get("skipped_inactive_at_start", 0) + len(g.get("MeshRenderer", [])) + len(g.get("Light", []))
                                                + len(g.get("SpriteRenderer", [])) + len(g.get("LineRenderer", [])))
            for _ in g.get("SpriteRenderer", []):
                checkpoint()
                skip_count("sprites", "inactive_at_start")
            for _ in g.get("LineRenderer", []):
                checkpoint()
                skip_count("lines", "inactive_at_start")
            rep["skipped_inactive_at_start"] += len(g.get("SkinnedMeshRenderer", []))  # key set just above
            rep["skipped_skinned"] += len(g.get("SkinnedMeshRenderer", []))
            continue
        rep["particles"] += len(g.get("ParticleSystemRenderer", []))
        wm = world(g["Transform"])
        pos, quat, scale = mat_decompose(wm)
        if terrain and g.get("Terrain"):
            terrain_for(gid, g, pos, quat, scale)
        for r in g.get("MeshRenderer", []):
            checkpoint()
            rd = r.read()
            why = renderer_visibility_reason(r, rd, lod_excluded, profile, node_path(gid))
            if why:
                rep["skipped_" + why] = rep.get("skipped_" + why, 0) + 1
                skip_renderer("mesh", why)
                continue
            if not rd.m_Enabled:
                rep["skipped_disabled"] += 1
                skip_renderer("mesh", "disabled")
                continue
            flt = g.get("MeshFilter")
            if not flt:
                rep["skipped_nomesh"] += 1
                skip_renderer("mesh", "nomesh")
                continue
            mi = mesh_ix(flt[0].read().m_Mesh)
            if mi < 0:
                rep["skipped_nomesh"] += 1
                skip_renderer("mesh", "nomesh")
                continue
            _why = renderer_hidden(gid, list(rd.m_Materials))
            if _why:
                rep["skipped_" + _why] = rep.get("skipped_" + _why, 0) + 1
                skip_renderer("mesh", _why)
                continue
            sb = getattr(rd, "m_StaticBatchInfo", None)
            mat_ptrs = list(rd.m_Materials)
            sw = swaps.get(node_path(gid)) if swaps else None
            if sw and swap_ptr(sw) is not None:
                mat_ptrs = [swap_ptr(sw)] * max(1, len(mat_ptrs))
                rep["material_swaps"] = rep.get("material_swaps", 0) + 1
            mats = [mat_ix(p) for p in mat_ptrs]
            mats = [m for m in mats if m >= 0] or [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
            if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                rep["skipped_skip_class"] += 1
                skip_renderer("mesh", "skip_class")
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
            rep["renderers"]["exported"]["mesh"] += 1
        # SpriteRenderer: one quad in the node's local XY plane (Unity sprites face -Z), the sprite texture through tex_ix
        for srobj in g.get("SpriteRenderer", []):
            checkpoint()
            try:
                sd = srobj.read()
            except Exception:                                  # noqa: BLE001
                skip_count("sprites", "read_failed")
                continue
            why = renderer_visibility_reason(srobj, sd, lod_excluded, profile, node_path(gid))
            if why:
                skip_count("sprites", why)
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
            rep["renderers"]["exported"]["sprites"] += 1
        # LineRenderer: one flat triangle strip (TransformZ inside the local XY plane / View towards the player's eye)
        for lrobj in g.get("LineRenderer", []):
            checkpoint()
            try:
                ld = lrobj.read()
            except Exception:                                  # noqa: BLE001
                skip_count("lines", "read_failed")
                continue
            why = renderer_visibility_reason(lrobj, ld, lod_excluded, profile, node_path(gid))
            if why:
                skip_count("lines", why)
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
            rep["renderers"]["exported"]["lines"] += 1
        # skinned renderers: bake the stored pose into a static world-space mesh, identity node transform (no animation in the pack)
        for sr in g.get("SkinnedMeshRenderer", []):
            checkpoint()
            rd = sr.read()
            why = renderer_visibility_reason(sr, rd, lod_excluded, profile, node_path(gid))
            if why:
                rep["skipped_" + why] = rep.get("skipped_" + why, 0) + 1
                skip_renderer("skinned", why)
                rep["skipped_skinned"] += 1
                continue
            if not getattr(rd, "m_Enabled", 1):
                rep["skipped_disabled"] += 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", "disabled")
                continue
            _why = renderer_hidden(gid, list(getattr(rd, "m_Materials", None) or ()))
            if _why:
                rep["skipped_" + _why] = rep.get("skipped_" + _why, 0) + 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", _why)
                continue
            if secondary_camera_above(gid):
                rep["skinned_skipped_secondary_camera"] += 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", "secondary_camera")
                continue
            mp = getattr(rd, "m_Mesh", None)
            if mp is None or not getattr(mp, "path_id", 0):
                rep["skipped_nomesh"] += 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", "nomesh")
                continue
            mi, ski = skinned_mesh_ix(sr, rd, mp, wm)
            if mi < 0:
                rep["skipped_nomesh"] += 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", "nomesh")
                continue
            mats = [mat_ix(p) for p in (getattr(rd, "m_Materials", None) or [])]
            mats = [m for m in mats if m >= 0] or [pb.add_material(("default",), lambda: make_material(cls=CLASS_LIT))]
            if all(pb.mats[m]["cls"] == CLASS_SKIP for m in mats):
                rep["skipped_skip_class"] += 1
                rep["skipped_skinned"] += 1
                skip_renderer("skinned", "skip_class")
                continue
            pb.add_node(mi, mats, g["name"], (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
            sk, why = skin_for_renderer(rd, mi, ski, gid)
            rep["renderers"]["exported"]["skinned"] += 1
            if sk is not None:
                pb.add_skin(sk["mesh"], sk["name"], sk["bones"], sk["weights"], sk["bindposes"], root=sk["root"])
                rep["skins_exported"] += 1
                rep["skin_bones"] += len(sk["bones"])
                rep["skin_vertices"] += len(sk["weights"])
            else:
                rep["skins_skipped_" + why] += 1
            rep["skinned_exported"] += 1
        for (to, kind, asm, ns, cls, enabled) in g.get("Text", []):
            checkpoint()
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
            font = _font_atlas(to, tf, gn, font_atlas_cap if font_atlas_cap else tex_cap, pb, rep, tex_fmt) if kind != "ugui" else -1
            pb.add_text(node_path(gid), tf["text"], tf["size"], tf["color"], tf["h"] + 4 * tf["v"],
                        (1 if kind != "tmp3d" else 0) | (2 if tf["wrap"] else 0) | (4 if tf["auto"] else 0) | (8 if tf["rich"] else 0) | (16 if tf["bold"] else 0) | (32 if tf["italic"] else 0),
                        apos, quat, scale, (w, hh), font, g["name"])
            rep["texts"] += 1
            rep["text_kinds"] = dict(rep.get("text_kinds", {}), **{kind: rep.get("text_kinds", {}).get(kind, 0) + 1})
        for b in g.get("BoxCollider", []):
            checkpoint()
            d = b.read()
            if getattr(d, "m_Enabled", 1) and not getattr(d, "m_IsTrigger", 0):
                pb.boxes.append(tuple(pos) + tuple(quat) + tuple(scale) + (d.m_Center.x, d.m_Center.y, d.m_Center.z, d.m_Size.x, d.m_Size.y, d.m_Size.z))
        for c in g.get("CapsuleCollider", []):
            checkpoint()
            d = c.read()
            if getattr(d, "m_Enabled", 1) is False:
                continue
            cen = vec3_of(getattr(d, "m_Center", None))
            trig = 1 if field_bool(d, "m_IsTrigger", False) else 0
            direction = field_int(d, "m_Direction", 1)
            if direction not in (0, 1, 2):
                direction = 1
            pb.capsules.append(tuple(pos) + tuple(quat) + tuple(scale) + cen + (field_float(d, "m_Radius", 0.5), field_float(d, "m_Height", 2.0),
                                                                               float(direction + 4 * trig)))
            rep["colliders_capsule"] += 1
        for s in g.get("SphereCollider", []):
            checkpoint()
            d = s.read()
            if getattr(d, "m_Enabled", 1) is False:
                continue
            cen = vec3_of(getattr(d, "m_Center", None))
            pb.spheres.append(tuple(pos) + tuple(quat) + tuple(scale) + cen + (field_float(d, "m_Radius", 0.5),
                                                                              1.0 if field_bool(d, "m_IsTrigger", False) else 0.0, 0.0))
            rep["colliders_sphere"] += 1
        for r in g.get("Rigidbody", []):
            checkpoint()
            d = r.read()
            if getattr(d, "m_Enabled", 1) is False:
                continue
            flags = (1 if field_bool(d, "m_UseGravity", True) else 0) | (2 if field_bool(d, "m_IsKinematic", False) else 0) | \
                    (4 if field_bool(d, "m_DetectCollisions", True) else 0)
            cons = field_int(d, "m_Constraints")
            cdm = field_int(d, "m_CollisionDetectionMode")
            itp = field_int(d, "m_Interpolation")
            pb.rigidbodies.append([pb.name(g.get("name", "")), flags, cons if 0 <= cons <= 255 else 0, cdm if 0 <= cdm <= 4 else 0,
                                   itp if 0 <= itp <= 2 else 0, field_float(d, "m_Mass", 1.0), field_float(d, "m_Drag", 0.0),
                                   field_float(d, "m_AngularDrag", 0.05), *pos, *quat, *scale,
                                   field_float(d, "m_MaxAngularVelocity", 7.0), field_float(d, "m_MaxDepenetrationVelocity", 1.0),
                                   field_float(d, "m_SleepThreshold", 0.005), 0.0, 0.0, 0.0])
            rep["rigidbodies"] += 1
        for jt in JOINT_TYPES:
            checkpoint()
            for j in g.get(jt, []):
                checkpoint()
                d = j.read()
                if getattr(d, "m_Enabled", 1) is False:
                    continue
                typ = JOINT_TYPES.index(jt)
                cpath = -1
                cb = getattr(d, "m_ConnectedBody", None)
                try:
                    if cb is not None and getattr(cb, "path_id", 0):
                        cg = getattr(cb.read(), "m_GameObject", None)
                        if cg is not None and getattr(cg, "path_id", 0) in goi:
                            cpath = pb.name(node_path(cg.path_id))
                except Exception:                          # noqa: BLE001 - a joint into another file: keep it reference-free
                    cpath = -1
                flags = (1 if field_bool(d, "m_EnablePreprocessing", True) else 0) | (2 if field_bool(d, "m_EnableCollision", False) else 0) | \
                        (4 if field_bool(d, "m_AutoConfigureConnectedAnchor", True) else 0)
                anchor = vec3_of(getattr(d, "m_Anchor", None))
                canchor = vec3_of(getattr(d, "m_ConnectedAnchor", None))
                axis = vec3_of(getattr(d, "m_Axis", None), (1.0, 0.0, 0.0) if typ in (1, 4) else (0.0, 1.0, 0.0))
                secondary = vec3_of(getattr(d, "m_SecondaryAxis", None), (0.0, 0.0, 1.0))
                extra = [0.0] * 9
                if typ == 1:                               # hinge: limits / spring / motor
                    extra = [field_float(d, "m_Limits.m_Min", -180.0), field_float(d, "m_Limits.m_Max", 180.0),
                             field_float(d, "m_Spring.m_Spring", 0.0), field_float(d, "m_Spring.m_Damper", 0.0),
                             field_float(d, "m_Spring.m_TargetPosition", 0.0), field_float(d, "m_Motor.m_TargetVelocity", 0.0), 0.0, 0.0, 0.0]
                elif typ == 2:                             # spring
                    extra = [field_float(d, "m_MinDistance"), field_float(d, "m_MaxDistance"), field_float(d, "m_Tolerance", 0.025),
                             field_float(d, "m_Spring", 10.0), field_float(d, "m_Damper", 0.0), 0.0, 0.0, 0.0, 0.0]
                elif typ == 3:                             # character: twist / swing limits
                    extra = [field_float(d, "m_LowTwistLimit.m_Limit", -45.0), field_float(d, "m_HighTwistLimit.m_Limit", 45.0),
                             field_float(d, "m_Swing1Limit.m_Limit", 45.0), field_float(d, "m_Swing2Limit.m_Limit", 45.0),
                             field_float(d, "m_TwistLimitSpring.m_Spring", 0.0), field_float(d, "m_TwistLimitSpring.m_Damper", 0.0),
                             field_float(d, "m_SwingLimitSpring.m_Spring", 0.0), field_float(d, "m_SwingLimitSpring.m_Damper", 0.0), 0.0]
                elif typ == 4:                             # configurable: first linear / angular limits
                    extra = [field_float(d, "m_LinearLimit.m_Limit"), field_float(d, "m_AngularXLimit.m_Limit"),
                             field_float(d, "m_AngularYLimit.m_Limit"), field_float(d, "m_AngularZLimit.m_Limit"),
                             field_float(d, "m_LinearLimitSpring.m_Spring"), field_float(d, "m_LinearLimitSpring.m_Damper"),
                             field_float(d, "m_AngularXLimitSpring.m_Spring"), field_float(d, "m_AngularXLimitSpring.m_Damper"), 0.0]
                pb.joints.append([pb.name(g.get("name", "")), pb.name(node_path(gid)), typ, flags, cpath,
                                  *pos, *quat, *scale, *anchor, *canchor, *axis, *secondary,
                                  field_float(d, "m_BreakForce", 0.0), field_float(d, "m_BreakTorque", 0.0),
                                  field_float(d, "m_MassScale", 1.0), field_float(d, "m_ConnectedMassScale", 1.0), *extra])
                rep["joints"] += 1
        for l in g.get("Light", []):
            checkpoint()
            d = l.read()
            if not getattr(d, "m_Enabled", 1):
                continue
            if light_skipped(gid):
                rep["lights_skipped"] = rep.get("lights_skipped", 0) + 1
                continue
            c = d.m_Color
            typ = {0: 0, 1: 1, 2: 2}.get(d.m_Type, 2)
            pb.lights.append((float(typ), c.r, c.g, c.b, d.m_Intensity, d.m_Range, d.m_SpotAngle) + tuple(pos) + tuple(quat) + (float(d.m_Shadows.m_Type if hasattr(d.m_Shadows, "m_Type") else 0), 0.0))
        # ParticleSystem: main / emission / shape / colour- and size-over-lifetime / renderer material + texture sheet as data.
        for psobj in g.get("ParticleSystem", []):
            checkpoint()
            try:
                pd = psobj.read()
                ptree = typetree(psobj)
            except Exception:                              # noqa: BLE001
                rep["particles_failed"] = rep.get("particles_failed", 0) + 1
                continue
            if ptree is None:
                rep["particles_failed"] = rep.get("particles_failed", 0) + 1
                continue
            if not getattr(pd, "playOnAwake", True):
                rep["particles_skipped_not_playing"] = rep.get("particles_skipped_not_playing", 0) + 1
            rnds = g.get("ParticleSystemRenderer", [])
            rnd = rnds[0] if rnds else None
            rtree, rd = None, None
            if rnd is not None:
                try:
                    rd = rnd.read()
                    rtree = typetree(rnd)
                except Exception:                          # noqa: BLE001
                    rd = rtree = None
            if rd is not None and not getattr(rd, "m_Enabled", 1):
                rep["particles_skipped_disabled"] = rep.get("particles_skipped_disabled", 0) + 1
                continue
            ini = ptree.get("InitialModule") or {}
            em = ptree.get("EmissionModule") or {}
            shp = ptree.get("ShapeModule") or {}
            col = ptree.get("ColorModule") or {}
            siz = ptree.get("SizeModule") or {}
            uv = ptree.get("UVModule") or {}

            def mm(c):
                c = c or {}
                return (int(c.get("minMaxState", 0) or 0), float(c.get("scalar", 0.0) or 0.0), float(c.get("minScalar", 0.0) or 0.0))

            def c4(c, dflt=(1.0, 1.0, 1.0, 1.0)):
                c = c or {}
                return (float(c.get("r", dflt[0])), float(c.get("g", dflt[1])), float(c.get("b", dflt[2])), float(c.get("a", dflt[3])))
            sc = ini.get("startColor") or {}
            sc_min = c4(sc.get("minColor") or (sc.get("maxGradient") or {}).get("key0"))
            sc_max = c4(sc.get("maxColor") or (sc.get("maxGradient") or {}).get("key0"), sc_min)
            rate = mm(em.get("rateOverTime"))
            dist = mm(em.get("rateOverDistance"))
            bursts = int(em.get("m_BurstCount", len(em.get("m_Bursts") or ())) or 0)
            radius = shp.get("radius") or {}
            sh_scale = shp.get("m_Scale") or {}
            colors = []
            if col.get("enabled"):
                grad = col.get("gradient") or {}
                colors = gradient_keys(grad.get("maxGradient") or grad.get("minGradient") or {})
            sizes = []
            if siz.get("enabled"):
                sizes = _curve_key_list(siz.get("curve"))
                if siz.get("separateAxes"):
                    rep["particle_skipped_size_separate_axes"] = rep.get("particle_skipped_size_separate_axes", 0) + 1
            for mod_name, mod in ptree.items():
                checkpoint()
                if mod_name.endswith("Module") and mod_name not in PARTICLE_MODULES and isinstance(mod, dict) and mod.get("enabled"):
                    key = "particle_skipped_" + mod_name
                    rep[key] = rep.get(key, 0) + 1
            uv_sprites = uv.get("sprites") or []
            if uv.get("enabled") and any((x or {}).get("sprite", {}).get("m_PathID") for x in uv_sprites):
                rep["particle_sprite_sheets_ignored"] = rep.get("particle_sprite_sheets_ignored", 0) + 1
            mats = getattr(rd, "m_Materials", None) or () if rd is not None else ()
            mat = mat_ix(mats[0]) if mats else -1
            for bu in (em.get("m_Bursts") or ()):
                checkpoint()
                try:
                    cc = bu.get("countCurve")
                    if isinstance(cc, dict):
                        mx_ = float(cc.get("scalar", 0.0) or 0.0)
                        mn_ = float(cc.get("minScalar", mx_) or 0.0) if int(cc.get("minMaxState", 0) or 0) == 3 else mx_
                    else:
                        mn_ = float(bu.get("minCount", bu.get("cnt", 0)) or 0)
                        mx_ = float(bu.get("maxCount", mn_) or 0)
                    pb.bursts.append((len(pb.particles), max(0.0, float(bu.get("time", 0.0) or 0.0)), min(mn_, mx_), max(mn_, mx_),
                                      int(bu.get("cycleCount", 1) or 0), float(bu.get("repeatInterval", 0.0) or 0.0), float(bu.get("probability", 1.0) if bu.get("probability") is not None else 1.0)))
                    rep["particle_bursts"] = rep.get("particle_bursts", 0) + 1
                except Exception:                      # noqa: BLE001
                    rep["particle_bursts_failed"] = rep.get("particle_bursts_failed", 0) + 1
            fl = ((PART_F_LOOP if getattr(pd, "looping", False) else 0) | (PART_F_PREWARM if getattr(pd, "prewarm", False) else 0)
                  | (PART_F_PLAY if getattr(pd, "playOnAwake", True) else 0) | (PART_F_EMISSION if em.get("enabled") else 0)
                  | (PART_F_SHAPE if shp.get("enabled") else 0) | (PART_F_COLOR if col.get("enabled") else 0)
                  | (PART_F_SIZE if siz.get("enabled") else 0) | (PART_F_UV if uv.get("enabled") else 0))
            pb.particles.append(dict(
                name=node_path(gid), flags=fl, duration=float(getattr(pd, "lengthInSec", 0.0) or 0.0),
                simulation_speed=float(getattr(pd, "simulationSpeed", 1.0) or 1.0),
                life_state=mm(ini.get("startLifetime"))[0], life_scalar=mm(ini.get("startLifetime"))[1], life_min=mm(ini.get("startLifetime"))[2],
                speed_state=mm(ini.get("startSpeed"))[0], speed_scalar=mm(ini.get("startSpeed"))[1], speed_min=mm(ini.get("startSpeed"))[2],
                size_state=mm(ini.get("startSize"))[0], size_scalar=mm(ini.get("startSize"))[1], size_min=mm(ini.get("startSize"))[2],
                rot_state=mm(ini.get("startRotation"))[0], rot_scalar=mm(ini.get("startRotation"))[1], rot_min=mm(ini.get("startRotation"))[2],
                gravity_state=mm(ini.get("gravityModifier"))[0], gravity_scalar=mm(ini.get("gravityModifier"))[1], gravity_min=mm(ini.get("gravityModifier"))[2],
                max_particles=int(ini.get("maxNumParticles", 0) or 0), start_color_min=sc_min, start_color_max=sc_max,
                emission_enabled=1 if em.get("enabled") else 0, rate_state=rate[0], rate_scalar=rate[1], rate_min=rate[2],
                dist_state=dist[0], dist_scalar=dist[1], dist_min=dist[2], burst_count=bursts,
                shape_enabled=1 if shp.get("enabled") else 0, shape_type=int(shp.get("type", 0) or 0), shape_angle=float(shp.get("angle", 0.0) or 0.0),
                shape_radius=float(radius.get("value", 0.0) or 0.0), shape_thickness=float(shp.get("radiusThickness", 1.0) or 0.0),
                shape_arc=float((shp.get("arc") or {}).get("value", 360.0) or 360.0),
                shape_scale=(float(sh_scale.get("x", 1.0)), float(sh_scale.get("y", 1.0)), float(sh_scale.get("z", 1.0))),
                align=1 if shp.get("alignToDirection") else 0,
                render_mode=int((rtree or {}).get("m_RenderMode", 0) or 0), material=mat,
                uv_enabled=1 if uv.get("enabled") else 0, uv_mode=int(uv.get("mode", 0) or 0), uv_tiles_x=int(uv.get("tilesX", 1) or 1),
                uv_tiles_y=int(uv.get("tilesY", 1) or 1), uv_animation=int(uv.get("animationType", 0) or 0), uv_fps=float(uv.get("fps", 30.0) or 30.0),
                uv_cycles=float(uv.get("cycles", 1.0) or 1.0), uv_row_mode=int(uv.get("rowMode", 0) or 0), uv_row_index=int(uv.get("rowIndex", 0) or 0),
                uv_frame_state=mm(uv.get("frameOverTime"))[0], uv_frame_scalar=mm(uv.get("frameOverTime"))[1], uv_frame_min=mm(uv.get("frameOverTime"))[2],
                uv_start_state=mm(uv.get("startFrame"))[0], uv_start_scalar=mm(uv.get("startFrame"))[1], uv_start_min=mm(uv.get("startFrame"))[2],
                colors=colors, sizes=sizes, pos=pos, quat=quat, scale=scale,
                move_with_transform=int(getattr(pd, "moveWithTransform", 0) or 0)))
            rep["particles_exported"] = rep.get("particles_exported", 0) + 1
    # animation: clips referenced by the scene's AnimatorControllers (+ legacy Animation components) and the controllers themselves
    if progress is not None:
        progress.set("meshes", 1, 1)
    ctrl_objs, clip_objs = {}, {}
    owner_src = []                                        # (source, prefab index, gid or rel path, kind, component data, controller key, clip key)

    def add_controller(cp):
        ck = _ptr_key(cp)
        if ck is None or ck in ctrl_objs:
            return ck
        try:
            cd = cp.deref().read()
            ctrl_objs[ck] = cd
            for clip_ptr in (getattr(cd, "m_AnimationClips", None) or ()):
                checkpoint()
                key = _ptr_key(clip_ptr)
                if key is not None and key not in clip_objs:
                    clip_objs[key] = clip_ptr.deref()
        except Exception:                              # noqa: BLE001
            rep["anim_failed_controllers"] = rep.get("anim_failed_controllers", 0) + 1
        return ck

    def add_clips(ad):
        first_key = None
        for clip_ptr in (getattr(ad, "m_Animations", None) or ()):
            checkpoint()
            key = _ptr_key(clip_ptr)
            if key is not None and key not in clip_objs:
                clip_objs[key] = clip_ptr.deref()
        dp = getattr(ad, "m_Animation", None)
        if dp is not None and _ptr_key(dp) is not None:
            first_key = _ptr_key(dp)
            if first_key not in clip_objs:
                try:
                    clip_objs[first_key] = dp.deref()
                except Exception:                      # noqa: BLE001
                    first_key = None
        if first_key is None:
            for clip_ptr in (getattr(ad, "m_Animations", None) or ()):
                checkpoint()
                first_key = _ptr_key(clip_ptr)
                break
        return first_key

    for gid in sorted(goi):
        checkpoint()
        if not include_inactive and not active(gid):
            continue
        for ao in goi[gid].get("Animator", []):
            checkpoint()
            try:
                ad = ao.read()
            except Exception:                          # noqa: BLE001
                continue
            ck = _ptr_key(getattr(ad, "m_Controller", None))
            owner_src.append((ANOW_SRC_SCENE, -1, gid, ANOW_KIND_ANIMATOR, ad, ck, None))
            if not getattr(ad, "m_Enabled", 1):
                rep["animators_skipped_disabled"] = rep.get("animators_skipped_disabled", 0) + 1
                continue
            if ck is not None:
                add_controller(ad.m_Controller)
        for anobj in goi[gid].get("Animation", []):
            checkpoint()
            try:
                ad = anobj.read()
                clk = add_clips(ad)
                owner_src.append((ANOW_SRC_SCENE, -1, gid, ANOW_KIND_ANIMATION, ad, None, clk))
            except Exception:                          # noqa: BLE001
                rep["anim_failed_clips"] = rep.get("anim_failed_clips", 0) + 1
    for (pfi, kind, rel, co) in prefab_animators:
        checkpoint()
        try:
            ad = co.read()
            if kind == ANOW_KIND_ANIMATOR:
                ck = _ptr_key(getattr(ad, "m_Controller", None))
                owner_src.append((ANOW_SRC_PREFAB, pfi, rel, kind, ad, ck, None))
                if getattr(ad, "m_Enabled", 1) and ck is not None:
                    add_controller(ad.m_Controller)
            else:
                clk = add_clips(ad)
                owner_src.append((ANOW_SRC_PREFAB, pfi, rel, kind, ad, None, clk))
        except Exception:                              # noqa: BLE001
            rep["anim_failed_prefab_owners"] = rep.get("anim_failed_prefab_owners", 0) + 1
    clip_index, clips = {}, []
    for key in sorted(clip_objs, key=lambda k: (str(k[0]), int(k[1]))):
        checkpoint()
        try:
            d = clip_objs[key].read()
            clip = decode_animation_clip(d, anim_paths, rep)
            if anim_reduce:
                clip = reduce_animation_clip(clip, rep, mode="hermite" if anim_hermite else "linear")
            clips.append(clip)
            clip_index[key] = len(clips) - 1
        except Exception:                              # noqa: BLE001
            rep["anim_failed_clips"] = rep.get("anim_failed_clips", 0) + 1
    controllers, ctrl_first = [], {}
    for key in sorted(ctrl_objs, key=lambda k: (str(k[0]), int(k[1]))):
        checkpoint()
        try:
            recs = animator_controller_records(ctrl_objs[key], clip_index, rep)
            if recs:
                ctrl_first[key] = len(controllers)
            controllers.extend(recs)
        except Exception:                              # noqa: BLE001
            rep["anim_failed_controllers"] = rep.get("anim_failed_controllers", 0) + 1
    # ANOW: owners (+ the flat scene nodes below each scene owner, with their path below it)
    npaths = {}
    for (src, pfi, where, kind, ad, ck, clk) in owner_src:
        checkpoint()
        enabled = bool(getattr(ad, "m_Enabled", 1))
        ci = ctrl_first.get(ck, -1) if ck is not None else -1
        cl = clip_index.get(clk, -1) if clk is not None else -1
        if ci < 0 and cl < 0:
            rep["anim_owners_unresolved"] = rep.get("anim_owners_unresolved", 0) + 1
            continue
        fl = (ANOW_F_ENABLED if enabled else 0) | (ANOW_F_PLAY if (kind == ANOW_KIND_ANIMATOR or getattr(ad, "m_PlayAutomatically", 1)) else 0)
        row = dict(kind=kind, source=src, prefab=pfi, controller=ci, clip=cl, speed=float(getattr(ad, "m_Speed", 1.0) or 1.0) if kind == ANOW_KIND_ANIMATOR else 1.0)
        if src == ANOW_SRC_SCENE:
            wm = world(goi[where]["Transform"])
            p_, q_, s_ = mat_decompose(wm)
            row.update(path=node_path(where), pos=p_, quat=q_, scale=s_, flags=fl | ANOW_F_ACTIVE)
            oi = len(pb.anim_owners)
            pb.anim_owners.append(row)
            base = row["path"]
            if len(node_gids) == len(pb.nodes):
                for ni, ng in enumerate(node_gids):
                    checkpoint()
                    if ng not in goi:
                        continue
                    if ng not in npaths:
                        npaths[ng] = node_path(ng)
                    np_ = npaths[ng]
                    if np_ == base:
                        pb.anim_links.append((oi, ni, ""))
                    elif np_.startswith(base + "/"):
                        pb.anim_links.append((oi, ni, np_[len(base) + 1:]))
        else:
            row.update(path=where, flags=fl)
            pb.anim_owners.append(row)
    if bundle_scene_info and bundle_scene_info.get("missing_cabs"):
        # a partial install (explicit --allow-missing-bundles) can have broken parent transforms: keep the ANIM data table but
        # do not emit owner records that a loader could not validate against the missing hierarchy.
        if pb.anim_owners:
            rep["anim_owners_skipped_missing_bundles"] = len(pb.anim_owners)
        pb.anim_owners, pb.anim_links = [], []
    if clips or controllers:
        pb.anim = dict(clips=clips, controllers=controllers, reduced=bool(anim_reduce), half=bool(anim_half))
    anim_keys = sum(len(t["keys"]) for c in clips for t in c["tracks"])
    rep["animation"] = dict(clips=len(clips), tracks=sum(len(c["tracks"]) for c in clips),
                            keys=anim_keys, keys_before=rep.get("anim_keys_before", anim_keys), keys_after=anim_keys,
                            key_reduction=rep.get("anim_key_reduction", 0.0), controllers=len(controllers),
                            states=sum(len(c["states"]) for c in controllers), transitions=sum(len(c["transitions"]) for c in controllers))
    if anim_reduce:
        rep["anim_keys"] = anim_keys
    # extra textures: named Texture2Ds of the data folder's asset files that no scene material references (per game: icons the game draws from code,
    # e.g. CloverPit's slot symbols); they only extend the texture table, the world finds them by name (GsvrUnityPack.names / textures)
    if progress is not None:
        progress.set("textures DXT", 1, 1)
    if extra_textures:
        want = set(extra_textures)
        for f in list(data_files(data_dir)) + list(bundle_files):
            checkpoint()
            if f.startswith("level") or not want:
                continue
            try:
                e2 = UnityPy.load(os.path.join(data_dir, f))
            except Exception:                                  # noqa: BLE001
                continue
            for o in sorted(e2.objects, key=lambda o: o.path_id):
                checkpoint()
                if o.type.name != "Texture2D":
                    continue
                t = o.read()
                nm = getattr(t, "m_Name", "") or ""
                if nm not in want:
                    continue
                want.discard(nm)

                def build_extra(t=t, nm=nm):
                    r = compress_texture(_decode_texture(t, tex_cap, 0), tex_fmt == "dxt", rep["texture_format"])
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
            checkpoint()
            pb.add_texture(("icon", nm), lambda img=img, nm=nm: _img_texture(img, True, pb.name(nm)))
        rep["icon_renders"] = sorted(icons)
    gfont_info, sprite_m = {}, {}
    if (profile or {}).get("glyph_fonts") or (profile or {}).get("tmp_sprites"):
        gn2 = _text_generator(data_dir, objs[0].assets_file.unity_version, log=log, dummy_assemblies=dummy) if objs else None
        if gn2 is not None:
            for fname, (atlas_entries, info) in tmp_glyph_fonts(data_dir, profile.get("glyph_fonts"), gn2, log).items():
                checkpoint()
                added = []
                for tex, key, desc in atlas_entries:
                    checkpoint()
                    if tex is None or key is None:
                        added.append(-1)
                        continue

                    def build_atlas(tex=tex, desc=desc):
                        tobj = tex.read()
                        r = _compress_font(_alpha_only_white(_decode_texture(tobj, 0, 0, with_mips=False), tobj), tex_fmt)   # SDF atlas: full size, one level (crisp threshold)
                        if r is not None:
                            r["name"] = pb.name(desc["tex"])
                        return r
                    added.append(pb.add_texture(("font",) + key, build_atlas))
                if added and added[0] >= 0:
                    gfont_info[fname] = info
            for nm, img in sorted(tmp_sprite_icons(data_dir, profile.get("tmp_sprites"), gn2, log).items()):
                checkpoint()
                if pb.add_texture(("tmpsprite", nm), lambda img=img, nm=nm: _img_texture(img, False, pb.name(nm))) >= 0:
                    sprite_m[nm] = [round(float(v), 3) for v in img.info.get("metrics", [])]     # w, h, bearingX, bearingY, advance, sprite point size
            rep["glyph_fonts"] = sorted(gfont_info)
    ix = int(scene_file[5:]) if scene_file.startswith("level") and scene_file[5:].isdigit() else -1
    meta = dict(game=os.path.basename(os.path.dirname(os.path.normpath(data_dir))) if False else "", scene=scene_file,
                scene_name=(bundle_scene_info.get("name") if bundle_scene_info else
                            (sc_names[ix] if 0 <= ix < len(sc_names) else "")),
                unity=str(objs[0].assets_file.unity_version) if objs else "")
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
    if data and PACK_WRITE_REV >= 2:
        try:
            gn = text_gen()
            game_asm = game_assemblies(data_dir, profile)
            if gn is not None:
                broken = {_assembly_stem(f) for f in getattr(gn, "load_errors", {})}
                skipped = sorted(set(game_asm) & broken)
                # `()` means "every assembly" downstream; a list that lost every entry must export nothing instead
                game_asm = tuple(a for a in game_asm if a not in broken) or ("__no_game_assembly__",)
                if skipped:
                    rep["data_assemblies_skipped"] = skipped
            rep["data_assemblies"] = list(game_asm)
            recs = data_objects_from_objects(objs, scene_file, gen=gn, go_path=node_path, go_name=lambda g: goi.get(g, {}).get("name", ""),
                                             include_assemblies=game_asm, rep=rep) if gn else []
            externals_by_file = {os.path.basename(scene_file): _externals_of(objs)}
            if gn is None:
                rep["data_no_typetree_generator"] = True
                if info.get("il2cpp"):
                    n = sum(1 for o in objs if o.type.name == "MonoBehaviour")
                    rep["data_il2cpp_skipped"] = n
                    log("unitygame: IL2CPP: no dummy assemblies; %d MonoBehaviours skipped, built-in types still exported" % n)
            for f in data_files(data_dir):
                checkpoint()
                if f.startswith("level") or f in ("globalgamemanagers", "unity default resources"):
                    continue
                try:
                    e2 = UnityPy.load(os.path.join(data_dir, f))
                except Exception:                              # noqa: BLE001
                    continue
                e2_objs = sorted(e2.objects, key=lambda o: o.path_id)
                externals_by_file[os.path.basename(f)] = _externals_of(e2_objs)
                recs += data_objects_from_objects(e2_objs, f, gen=gn, include_assemblies=game_asm, rep=rep) if gn else []
            for f in bundle_files:
                checkpoint()
                try:
                    e2 = UnityPy.load(os.path.join(data_dir, f))
                except Exception:                              # noqa: BLE001 - one unreadable bundle must not break DATA
                    continue
                e2_objs = sorted(e2.objects, key=lambda o: o.path_id)
                externals_by_file[os.path.basename(f)] = _externals_of(e2_objs)
                recs += data_objects_from_objects(e2_objs, f, gen=gn, include_assemblies=game_asm, rep=rep) if gn else []
            rep.update(resolve_data_refs(recs, externals_by_file))
            if gn is not None and getattr(gn, "read_fallbacks", None):
                rep["data_typetree_fallback"] = dict(sorted(gn.read_fallbacks.items()))
            merged = merge_data_records(recs)
            if merged["counts"]["objects"]:
                pb.data = merged
            dobj = dict(merged["counts"])
            for k in ("data_records", "data_scriptable", "data_skipped_engine", "data_no_typetree", "data_unreadable",
                      "data_assemblies", "data_assemblies_skipped", "data_typetree_fallback", "data_refs", "data_refs_resolved",
                      "data_refs_external", "data_refs_target_exported", "data_refs_unresolved"):
                checkpoint()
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
    for f in [scene_file] + [n for n in data_files(data_dir) if not n.startswith("level")] + list(bundle_files):
        checkpoint()
        try:
            e2 = env if f == scene_file else UnityPy.load(os.path.join(data_dir, f))
        except Exception:                                      # noqa: BLE001
            continue
        objs2 = sorted(e2.objects, key=lambda o: o.path_id)
        # keep an environment alive only when it holds clips: a full Addressables tree (GBs of bundles) must not stay in RAM
        if e2 is not env and any(o.type.name == "AudioClip" for o in objs2):
            audio_envs.append(e2)
        externals_by_file[os.path.basename(f)] = _externals_of(objs2)
        for o in objs2:
            checkpoint()
            if o.type.name == "AudioClip":
                key = (os.path.basename(f), int(o.path_id))
                clip_keys.add(key)
                clip_list.append((f, o, key))
    referenced = referenced_clip_keys(recs, clip_keys, externals_by_file)
    selected = [c for c in clip_list if c[2] in referenced] if referenced else list(clip_list)
    selected.sort(key=lambda c: (os.path.basename(c[0]), c[2][1]))
    if progress is not None:
        progress.set("audio", 0, max(1, len(selected)))
    failed = []
    for _ai, (f, o, key) in enumerate(selected):
        checkpoint()
        if progress is not None and (_ai % 4 == 0 or _ai + 1 == len(selected)):
            progress.set("audio", _ai + 1, max(1, len(selected)))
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
    rep["texture_format"]["total_bytes"] = sum(len(t["data"]) for t in pb.texs)
    rep["texture_format"]["dxt1"] = sum(1 for t in pb.texs if t.get("fmt") == 1)
    rep["texture_format"]["dxt5"] = sum(1 for t in pb.texs if t.get("fmt") == 2)
    rep["texture_format"]["rgba32"] = sum(1 for t in pb.texs if not t.get("fmt"))
    _PACKVER.v = PACK_REV_DXT if rep["texture_format"]["dxt1"] + rep["texture_format"]["dxt5"] else PACK_WRITE_REV
    if progress is not None:
        progress.set("write", 0, 1)
    try:
        data, parts = pb.build_bundle(meta, part_limit=limit)
    finally:
        _PACKVER.v = PACK_WRITE_REV
    if progress is not None:
        progress.set("write", 1, 1)
    validate_pack(data)
    for p in parts:
        checkpoint()
        validate_part(p["bytes"], read_pack(data))
    _sec = read_pack(data)
    rep.update(pack_bytes=len(data), scene=scene_file, counts=json.loads(_sec["INDX"][0])["counts"], audio_bytes=used)
    if "TERR" in _sec:
        rep["terrain"]["section_bytes"] = len(_sec["TERR"][0])
    rr = rep["renderers"]
    rr["raw"]["total"] = sum(rr["raw"][k] for k in ("mesh", "skinned", "sprites", "lines"))
    rr["exported"]["total"] = sum(rr["exported"][k] for k in ("mesh", "skinned", "sprites", "lines"))
    skipped_total = sum(rr["skipped"].values())
    accounted = rr["exported"]["total"] + skipped_total
    if rr["raw"]["total"] > accounted:                    # a renderer path without a reason would hide the cause: make it visible
        rr["skipped"]["unaccounted"] = rr["raw"]["total"] - accounted
        skipped_total += rr["skipped"]["unaccounted"]
    rr["skipped"]["total"] = skipped_total
    rep["part_limit"] = limit
    rep["parts"] = [dict(name=p["name"], kind=p["kind"], size=p["size"], sha=p["sha"], count=p["count"]) for p in parts]
    rep["pack_total_bytes"] = len(data) + sum(p["size"] for p in parts)
    rep["materials_vertex_colour"] = rep.get("materials_vertex_colour", 0) + pb.vertex_colour_mats
    rep["font_atlas_bytes"] = sum(len(pb.texs[f["tex"]]["data"]) for f in pb.fonts)
    rep["lightmaps"] = dict(scene_lightmaps=len(lm_list), exported=len(pb.lightmaps), nodes=rep.pop("lightmapped_nodes"), no_uv1=rep.pop("lightmap_no_uv1"),
                            bytes=sum(len(pb.texs[l["tex"]]["data"]) for l in pb.lightmaps), **lm_info)
    rep["textures_stats"] = texture_stats(pb.texs)
    rep["peak_rss_mb"] = _peak_rss_mb()
    if bundle_scene_info and rep["peak_rss_mb"] is not None:
        log("unitygame: bundle scene %s, %d dependency bundles, peak RSS %.1f MB" % (
            bundle_scene_info["name"], bundle_scene_info["dependencies"], rep["peak_rss_mb"]))
    if bundle_scene_info:
        for e in audio_envs:
            checkpoint()
            if e is not env:
                _release_env(e)
        _release_env(env)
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
        checkpoint()
        for o in c.get("objects", []):
            checkpoint()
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
        checkpoint()
        pref = "/".join(parts[:i])
        for cls, fields in by_path.get(pref, []):
            checkpoint()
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
        checkpoint()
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
            checkpoint()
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
            checkpoint()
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
        checkpoint()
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


def audit_scene(data_dir, scene_file="auto", profile=None, include_inactive=False, pack=None, objects=None, log=print,
                allow_il2cpp=False, dummy_assemblies=""):
    """-> (rows, summary). One TSV row per MeshRenderer / material slot / texture property of the scene (ALL non-null texture properties
    plus the resolved albedo slot, even when empty). `carried` says whether the converter's export carries that texture; the legacy
    columns show what the pre-audit rule (_MainTex & co. only) did, so `textures_gained` is the untextured -> textured count.
    `objects` = optional data-object export (dict or path): its MonoBehaviours name the runtime screen scripts (look_source / data_gap)."""
    allow, _dummy = il2cpp_options(profile, allow_il2cpp, dummy_assemblies)
    check_supported(data_dir, allow_il2cpp=allow)              # IL2CPP: refuse before scene / material audit unless opted in
    UnityPy = _unitypy()
    if scene_file == "auto":
        scene_file = pick_scene(inventory(data_dir, allow_il2cpp=allow))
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
            slots = struct.unpack("<%di" % sec["NMAT"][1], sec["NMAT"][0]) if "NMAT" in sec else ()
            for mi in sorted(set(slots)):                      # only materials the SCENE nodes use (prefab-only materials share names)
                checkpoint()
                if not 0 <= mi < sec["MATS"][1]:
                    continue
                w = struct.unpack_from("<24i", mb, mi * 96)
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
        checkpoint()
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
            checkpoint()
            rd = r.read()
            rb, ra = [], []
            row0 = len(rows)
            mats_here = []
            gaps_here = []
            for si, mp in enumerate(rd.m_Materials):
                checkpoint()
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
                        checkpoint()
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
                    checkpoint()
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
                checkpoint()
                rr["node_exported"] = "yes" if node_exported else "no"
                rr["renderer_textured"] = "yes" if tex_new else "no"
                rr["renderer_textured_legacy"] = "yes" if tex_old else "no"
            for shn2 in mats_here:
                checkpoint()
                summary["shaders"][shn2] = summary["shaders"].get(shn2, 0) + 1
    summary["materials"] = len(mat_names)
    # property / setting histograms + worst-case texture settings
    for rr in rows:
        checkpoint()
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
            checkpoint()
            if rr[k] not in ("", None):
                d = summary["texture_settings"].setdefault(k, {})
                d[str(rr[k])] = d.get(str(rr[k]), 0) + 1
    summary["textures_gained_renderers"] = summary.pop("gained_renderers")
    summary["textures_lost_renderers"] = summary.pop("lost_renderers")
    summary["data_gaps"] = sorted(set(summary["data_gaps"]))
    for rr in rows:
        checkpoint()
        rr.setdefault("look_source", "")
        rr.setdefault("look_detail", "")
        rr.setdefault("data_gap", "")
    return rows, summary


def pp_overrides(tree):
    """PostProcessEffectSettings typetree dict -> {parameter: value} of the parameters the profile overrides (overrideState = 1)."""
    out = {}
    for k, v in (tree or {}).items():
        checkpoint()
        if k in ("m_GameObject", "m_Script", "m_Name", "active", "enabled") or not isinstance(v, dict):
            continue
        if v.get("overrideState") in (1, True):
            out[k] = v.get("value")
    return out


def audit_postprocess(data_dir, scene_file="auto", log=print, allow_il2cpp=False, dummy_assemblies=""):
    """Post-processing of the scene: PostProcessVolume / URP Volume profiles (every effect + overridden parameters), PostProcessLayer
    settings and hand-written camera effects (e.g. PSXEffects' pixelation / dither). Read-only; {} when the scene has none."""
    UnityPy = _unitypy()
    if scene_file == "auto":
        scene_file = pick_scene(inventory(data_dir, allow_il2cpp=allow_il2cpp))
    env = UnityPy.load(os.path.join(data_dir, scene_file))
    ver = str(env.objects[0].assets_file.unity_version) if env.objects else ""
    gen = _text_generator(data_dir, ver, dummy_assemblies=dummy_assemblies)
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
        checkpoint()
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
                        checkpoint()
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
    """lower-case name of the external asset file a PPtr points to ('' when local / unknown). file_id counts in the externals of the file the POINTER
    lives in (a prefab inside sharedassets1.assets has other externals than the scene), so that file is asked first; env.assets[0] (the scene) only
    when the pointer does not know its file (field log 2026-12-05: Cube / Sphere / Capsule / Quad pointers of prefabs failed as 'no attribute objects')."""
    fid = getattr(ptr, "file_id", 0)
    if fid <= 0:
        return ""
    cands = []
    for attr in ("assetsfile", "assets_file"):
        checkpoint()
        af = getattr(ptr, attr, None)
        if af is not None:
            cands.append(af)
    try:
        cands.append(env.assets[0])
    except Exception:                                          # noqa: BLE001
        pass
    for af in cands:
        checkpoint()
        try:
            return os.path.basename(af.externals[fid - 1].path).lower()
        except Exception:                                      # noqa: BLE001
            continue
    return ""



# ───────────────────────── early install detection (no UnityPy, no scene read) ─────────────────────────
# IL2CPP players ship GameAssembly.dll / .so / .dylib (usually in the install root) and a global-metadata.dat under
# <Game>_Data/il2cpp_data/Metadata, and they have NO Managed/Assembly-CSharp.dll. Mono players are the opposite. This is checked
# before inventory / export / build_cached touch anything, so an unsupported install gets a clear message instead of a half build.
GAMEASSEMBLY_NAMES = ("GameAssembly.dll", "GameAssembly.so", "GameAssembly.dylib")
METADATA_NAMES = ("global-metadata.dat",)
MANAGED_ASSEMBLY = os.path.join("Managed", "Assembly-CSharp.dll")
BACKEND_MONO, BACKEND_IL2CPP, BACKEND_UNKNOWN = "mono", "il2cpp", "unknown"
_UNITY_VERSION_RE = re.compile(rb"(?<![0-9])((?:19|20)[0-9]{2}\.[0-9]+\.[0-9]+[abfp][0-9]+)(?![0-9])")


def _any_file(dirs, names):
    for d in dirs:
        checkpoint()
        for n in names:
            checkpoint()
            if os.path.isfile(os.path.join(d, n)):
                return os.path.join(d, n)
    return ""


def il2cpp_artifacts(data_dir):
    """-> {game_assembly, global_metadata, il2cpp_dir, managed} paths/flags for a data folder (or its install root parent).

    The metadata lives at <data>/il2cpp_data/Metadata/global-metadata.dat on Windows/Linux players; GameAssembly is next to the
    data folder (parent) or, in synthetic / trimmed layouts, inside it. Both locations are accepted. No file is read."""
    d = os.path.abspath(str(data_dir or "."))
    dirs = [d]
    parent = os.path.dirname(d)
    if parent and parent != d:
        dirs.append(parent)
    in_data = [d, os.path.join(d, "il2cpp_data", "Metadata")]
    in_parent = [os.path.join(parent, "il2cpp_data", "Metadata")] if parent and parent != d else []
    assembly = _any_file(dirs, GAMEASSEMBLY_NAMES)
    metadata = _any_file(in_data + in_parent, METADATA_NAMES)
    il2cpp_dir = any(os.path.isdir(os.path.join(x, "il2cpp_data")) for x in dirs)
    managed = os.path.isfile(os.path.join(d, MANAGED_ASSEMBLY))
    return dict(game_assembly=assembly, global_metadata=metadata, il2cpp_dir=il2cpp_dir, managed=managed)


def detect_backend(data_dir):
    """'il2cpp' / 'mono' / 'unknown' from file names only.

    IL2CPP: GameAssembly + global-metadata.dat and no Managed/Assembly-CSharp.dll (the real layout), or a legacy il2cpp_data dir.
    Mono: Managed/Assembly-CSharp.dll. Mixed / incomplete installs stay 'unknown' rather than guessing."""
    a = il2cpp_artifacts(data_dir)
    if a["il2cpp_dir"] or (a["game_assembly"] and a["global_metadata"] and not a["managed"]):
        return BACKEND_IL2CPP
    if a["managed"]:
        return BACKEND_MONO
    return BACKEND_UNKNOWN


def _version_in_file(path, limit=4096):
    try:
        with open(path, "rb") as fh:
            b = fh.read(limit)
    except OSError:
        return ""
    m = _UNITY_VERSION_RE.search(b)
    return m.group(1).decode("ascii") if m else ""


def unity_version(data_dir):
    """Unity version string (e.g. '2022.3.62f1') from the serialized-file / bundle header, '' when not known.

    Reads only the first 4 KiB of globalgamemanagers (or data.unity3d): the serialized-file header stores the version right after
    the fixed-size header. Also checks UnityPlayer.dll for unusual bundled layouts. Pure stdlib, so this runs before UnityPy."""
    d = os.path.abspath(str(data_dir or "."))
    for name in ("globalgamemanagers", "data.unity3d", "UnityPlayer.dll"):
        checkpoint()
        v = _version_in_file(os.path.join(d, name))
        if v:
            return v
    return ""


def unsupported_message(info=None, lang=None):
    """Localized 'IL2CPP game: not supported yet' notice (i18n_catalog, EN/DE/JA/KO/ZH). English is the hard fallback."""
    try:
        import i18n
        code = i18n.normalize(lang) if lang else i18n.lang()
        env = os.environ.get("GSVR_LANG")
        if not lang and env and code == "en":               # plain CLI with GSVR_LANG set
            code = i18n.normalize(env)
        return i18n.tr_in(code, "unity.il2cpp")
    except Exception:                                       # noqa: BLE001 - converter must work as a standalone file too
        return "IL2CPP game: not supported yet"


def il2cpp_options(profile=None, allow=False, dummy_assemblies=""):
    """-> (allow_il2cpp, dummy_dir) from the CLI flag / profile.

    IL2CPP stays detected and refused by default. A profile enables the export with `"il2cpp": true` (or
    `"il2cpp": {"export": true, "dummy_assemblies": "..."}`); the CLI flag is the per-run equivalent. `dummy_assemblies` may be a
    folder (the Cpp2IL `--output-as dll_empty` result); without one `<install>/dummy` / `<data>/dummy` is used."""
    cfg = (profile or {}).get("il2cpp") if isinstance(profile, dict) else None
    enabled = bool(allow)
    dummy = str(dummy_assemblies or "")
    if isinstance(cfg, dict):
        enabled = enabled or bool(cfg.get("export", cfg.get("enabled", False)))
        dummy = dummy or str(cfg.get("dummy_assemblies", cfg.get("dummy", "")) or "")
    elif cfg:
        enabled = True
    if not dummy and isinstance(profile, dict):
        dummy = str(profile.get("il2cpp_dummy_assemblies", "") or "")
    return enabled, dummy


def describe(data_dir):
    """Cheap early facts for the companion / CLI / index: scripting backend, Unity version, IL2CPP markers, support state.

    Returns {"backend": mono|il2cpp|unknown, "unity": "2022.3.62f1" ("" unknown), "unity_version" (same), "version" (same),
    "supported": False for IL2CPP, "il2cpp": bool, "game_assembly" / "global_metadata" / "managed": bool, plus the previous
    loose_scenes / bundled hints. Never loads UnityPy and never reads scene / asset data. `dummy_assemblies` / `dummy_dlls`
    report a Cpp2IL dummy folder when one exists, without changing the detection result."""
    data_dir = str(data_dir or "")
    art = il2cpp_artifacts(data_dir)
    backend = detect_backend(data_dir)
    ver = unity_version(data_dir)
    try:
        loose = sorted(f for f in os.listdir(data_dir) if f.startswith("level") and f[5:].isdigit()) if os.path.isdir(data_dir) else []
    except OSError:
        loose = []
    ddir = dummy_assembly_dir(data_dir) if backend == BACKEND_IL2CPP else ""
    dlls = 0
    if ddir:
        try:
            dlls = sum(1 for f in os.listdir(ddir) if f.lower().endswith(".dll"))
        except OSError:
            dlls = 0
    out = dict(backend=backend, unity=ver, unity_version=ver, version=ver,
               supported=backend != "il2cpp", il2cpp=backend == "il2cpp",
               game_assembly=bool(art["game_assembly"]), global_metadata=bool(art["global_metadata"]),
               managed=bool(art["managed"]), loose_scenes=loose,
               bundled=os.path.isfile(os.path.join(data_dir, "data.unity3d")) if os.path.isdir(data_dir) else False,
               dummy_assemblies=ddir, dummy_dlls=dlls)
    if not out["supported"]:
        out["message"] = out["reason"] = unsupported_message(out)
    return out


def check_supported(data_dir, allow_il2cpp=False):
    """Early guard: -> describe() facts for a supported (Mono / generic) install, raises UnsupportedGameError for IL2CPP.

    `allow_il2cpp=True` (CLI --allow-il2cpp / profile "il2cpp") is the explicit opt-in that lets the generic export run on an
    IL2CPP install; the detection itself keeps reporting supported=False."""
    info = describe(data_dir)
    if not info.get("supported", True) and not (allow_il2cpp and info.get("backend") == BACKEND_IL2CPP):
        raise UnsupportedGameError(data_dir, info)
    return info


def is_data_dir(path):
    """a Unity player data folder: <Game>_Data with globalgamemanagers (or data.unity3d) + level0 / sharedassets.

    A trimmed IL2CPP layout that only has GameAssembly + global-metadata.dat is accepted too, so the companion can report it
    as an unsupported IL2CPP install instead of 'not found'."""
    if not path or not os.path.isdir(path):
        return False
    if os.path.isfile(os.path.join(path, "globalgamemanagers")) or os.path.isfile(os.path.join(path, "data.unity3d")):
        return True
    a = il2cpp_artifacts(path)
    return bool(a["il2cpp_dir"]) or (bool(a["game_assembly"]) and bool(a["global_metadata"]))


def find_data_dir(root):
    """the *_Data folder of a game install (root itself when it already is one), None when there is none."""
    if is_data_dir(root):
        return root
    try:
        for e in sorted(os.listdir(root)):
            checkpoint()
            p = os.path.join(root, e)
            if e.endswith("_Data") and is_data_dir(p):
                return p
    except OSError:
        pass
    return None

# ───────────────────────── cached build (companion) ─────────────────────────
SPEC_PREFIX = "unity"


def parse_spec(spec):
    """'unity.<game>.<scene>' (game: [a-z0-9_]{1,24}, scene: 'main' or levelN) -> (game, scene) or None. Mirrors the companion's other models= specs."""
    import re
    m = re.match(r"^unity\.([a-z0-9_]{1,24})\.(main|level[0-9]{1,3})(?:@v2)?$", spec or "")
    return (m.group(1), m.group(2)) if m else None


V2_SUFFIX = "@v2"          # internal spec suffix: the companion maps a request with fmt=2 (pack format v2 / DXT) to <spec>@v2; an old world (no fmt) keeps the v1 pack


def spec_fmt(spec):
    """2 for a spec the companion marked @v2 (the world sent fmt=2 and understands pack format v2), else 1 (v1: RGBA32 textures, header version 3)."""
    return 2 if str(spec or "").endswith(V2_SUFFIX) else 1


def cache_prefix(v2):
    """cache file prefix: unity2 = pack format v2 (DXT), unity = v1 (RGBA32). Both may exist side by side; a v2 build never deletes v1 packs."""
    return "unity2" if v2 else "unity"


def part_path(final, key, name):
    """cache path of one extra pack next to the main pack (<key>.<name>.gup)."""
    return os.path.join(os.path.dirname(final), "%s.%s.gup" % (key, name))


def _cached_parts(final, key, main, log):
    """the part files a cached main pack's MANI lists -> [dict(name, kind, size, sha, count, path)]; raises when any is missing / bad."""
    secs = read_pack(main)
    out = []
    for e in _manifest_entries(secs):
        checkpoint()
        p = part_path(final, key, e["name"])
        if not os.path.isfile(p) or cacheguard.size(p) != e["size"]:
            raise UnityGameError("missing / wrong sized part %s" % e["name"])
        with open(p, "rb") as fh:
            b = fh.read()
        validate_part(b, secs)
        if hashlib.sha1(b).hexdigest() != e["sha"]:
            raise UnityGameError("part %s sha mismatch" % e["name"])
        out.append(dict(e, path=p))
    return out


_REBUILDING = set()
_REBUILD_LOCK = __import__("threading").Lock()


def stale_keys(cache_dir, scene, keep_key, pfx="unity"):
    """cache keys of other (older converter rev / options) packs of this scene: unity-<scene>-<key>.gup files whose key != keep_key."""
    pre, out = "%s-%s-" % (pfx, scene), set()
    keep_key = str(keep_key).rsplit("-", 1)[-1]                # build_cached passes the full "unity-<scene>-<hash>" key
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return out
    for n in names:
        checkpoint()
        if n.startswith(pre) and n.endswith(".gup"):
            k = n[len(pre):].split(".", 1)[0]
            if re.fullmatch(r"[0-9a-f]{16}", k) and k != keep_key:
                out.add(k)
    return out


STALE_GRACE_S = 1800        # a replaced pack (main + parts) is kept this long after it was last served: a world that fetched the old main pack is still
                            # downloading its parts (P1 2026-12-05: the background rebuild deleted them under a running download)


def _stale_key_busy(cache_dir, pre, now, grace_s):
    """True when any file of the cache key `pre` (main pack + parts) was touched (served / cache hit) within grace_s."""
    try:
        for n in os.listdir(cache_dir):
            checkpoint()
            if n == pre + ".gup" or (n.startswith(pre + ".") and n.endswith(".gup")):
                try:
                    if now - os.path.getmtime(os.path.join(cache_dir, n)) < grace_s:
                        return True
                except OSError:
                    pass
    except OSError:
        pass
    return False


def cleanup_stale(cache_dir, scene, keep_key, log=print, pfx="unity", grace_s=None, now=None):
    """delete every main pack + part file of this scene that belongs to another cache key (the v1 / older packs a v2 build replaced), but only
    keys nobody touched for `grace_s` (default STALE_GRACE_S): a key still in use stays and is removed by a later call (the next request / build).
    -> bytes freed. Never raises (a file still being served on Windows stays until the next cleanup)."""
    freed = 0
    grace_s = STALE_GRACE_S if grace_s is None else grace_s
    now = time.time() if now is None else now
    for k in stale_keys(cache_dir, scene, keep_key, pfx):
        checkpoint()
        pre = "%s-%s-%s" % (pfx, scene, k)
        if grace_s > 0 and _stale_key_busy(cache_dir, pre, now, grace_s):
            continue
        for n in os.listdir(cache_dir):
            checkpoint()
            if n == pre + ".gup" or n.startswith(pre + ".") and n.endswith(".gup") or n == pre + ".gup.tmp":
                fp = os.path.join(cache_dir, n)
                try:
                    sz = os.path.getsize(fp)
                    os.remove(fp)
                    freed += sz
                except OSError:
                    pass
    if freed:
        log("unitygame: removed %.1f MB of replaced packs of %s" % (freed / 1048576.0, scene))
    return freed


def _find_stale(cache_dir, scene, keep_key, log, pfx="unity", fallback=()):
    """newest still-valid older pack of this scene (+ its parts) as a build_cached result with stale=True, or None. `fallback` = other
    prefixes (a v2 request may be served a v1 pack while its own pack builds: a v2 loader reads both); a v1 request never gets a v2 pack."""
    best = None
    for pf in (pfx,) + tuple(fallback):
        checkpoint()
        for k in stale_keys(cache_dir, scene, keep_key if pf == pfx else "", pf):
            checkpoint()
            fp = os.path.join(cache_dir, "%s-%s-%s.gup" % (pf, scene, k))
            if _is_v1_prefix(pf) and _pack_header_ver(fp) >= PACK_REV_DXT:
                continue                                       # a v1 request never gets a v2 pack (belt and braces: migrate_v2_prefix moves them)
            if os.path.isfile(fp) and (best is None or (pf == pfx and best[2] != pfx) or (pf == best[2] and os.path.getmtime(fp) > os.path.getmtime(best[1]))):
                best = (k, fp, pf)
        if best is not None and best[2] == pfx:
            break
    if best is None:
        return None
    try:
        with open(best[1], "rb") as fh:
            main = fh.read()
        validate_pack(main)
        parts = _cached_parts(best[1], "%s-%s-%s" % (best[2], scene, best[0]), main, log)
        _touch_pack(best[1], parts)
        return dict(path=best[1], size=cacheguard.size(best[1]), key="%s-%s-%s" % (best[2], scene, best[0]), cached=True, parts=parts, report=None, stale=True)
    except (UnityGameError, OSError):
        return None


V1_KEEP_DAYS = 14


def _is_v1_prefix(pf):
    """'unity' / 'unity-<game>' (v1 cache), not 'unity2' / 'unity2-<game>'"""
    return pf == "unity" or pf.startswith("unity-")


LEGACY_NOGAME_RE = re.compile(r"^unity2?-(?:main|level[0-9]{1,3})-[0-9a-f]{16}(?:\..*)?\.gup(?:\.tmp)?$")


def migrate_legacy_nogame(cache_dir, log=print, now=None, grace_s=None):
    """Packs written before the game id was part of the cache name (unity-<scene>-<key>.gup, unity2-<scene>-<key>.gup) cannot be assigned to a game
    (two games share scene names like level2): they are never served again and are deleted once unused for the grace time. -> bytes freed."""
    now = time.time() if now is None else now
    grace_s = STALE_GRACE_S if grace_s is None else grace_s
    freed = 0
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return 0
    for n in names:
        checkpoint()
        if LEGACY_NOGAME_RE.match(n):
            fp = os.path.join(cache_dir, n)
            try:
                if now - os.path.getmtime(fp) >= grace_s:
                    sz = os.path.getsize(fp)
                    os.remove(fp)
                    freed += sz
            except OSError:
                pass
    if freed:
        log("unitygame: removed %.1f MB of packs without a game id in the name (replaced by unity[2]-<game>-<scene>-...)" % (freed / 1048576.0))
    return freed


def _touch_pack(final, parts):
    """mark a pack (main + parts) as used now: v1 packs are only deleted when no v1 world asked for them for V1_KEEP_DAYS."""
    for fp in [final] + [p.get("path") for p in parts or [] if p.get("path")]:
        checkpoint()
        try:
            os.utime(fp, None)
        except OSError:
            pass


def cleanup_unused_v1(cache_dir, log=print, days=V1_KEEP_DAYS, now=None):
    """delete v1 (prefix unity-) pack files not used (served / cache hit, mtime) for `days` days. -> bytes freed."""
    now = time.time() if now is None else now
    freed = 0
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return 0
    for n in names:
        checkpoint()
        if n.startswith("unity-") and n.endswith(".gup"):
            fp = os.path.join(cache_dir, n)
            try:
                if now - os.path.getmtime(fp) > days * 86400:
                    sz = os.path.getsize(fp)
                    os.remove(fp)
                    freed += sz
            except OSError:
                pass
    if freed:
        log("unitygame: removed %.1f MB of v1 packs no world asked for in %d days" % (freed / 1048576.0, days))
    return freed


MIGRATE_KEEP_S = 1800       # a pack whose game cannot be derived from it is kept this long after the migration first saw it, then deleted
MIGRATE_MARK = ".unity_game_migrate.json"
PACK_GAME_RE = re.compile(r"^(unity2?)-(.+)-([0-9a-f]{16})(\..*)?\.gup(?:\.tmp)?$")


def _pack_section_json(path, tags=("INDX", "PROF")):
    """read only the named sections of a .gup file (header + directory, no full pack in memory) -> {tag: parsed JSON or None}."""
    out = {}
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEADER)
            if len(head) < HEADER or head[:4] != MAGIC:
                return out
            _ver, _kind, n, doff = struct.unpack_from("<4i", head, 4)
            if not 1 <= n <= 64 or doff != HEADER:
                return out
            fh.seek(doff)
            dirb = fh.read(DIR_ENTRY * n)
            if len(dirb) < DIR_ENTRY * n:
                return out
            for i in range(n):
                checkpoint()
                tag, off, size, _count = struct.unpack_from("<4s3i", dirb, i * DIR_ENTRY)
                name = tag.decode("ascii", "replace")
                if name not in tags or size < 0 or size > 64 * 1024 * 1024:
                    continue
                fh.seek(off)
                try:
                    out[name] = json.loads(fh.read(size).decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    out[name] = None
    except OSError:
        return out
    return out


def _game_from_spec(spec):
    """'unity.lethal.level3' / 'unity.cloverpit.main@v2' -> 'lethal' / 'cloverpit' (None when it is not a unity spec)."""
    bits = str(spec or "").lower().split(".", 2)
    if len(bits) >= 2 and bits[0] == MOD:
        g = re.sub(r"[^a-z0-9_]", "", bits[1])[:24]
        return g if g and g != "any" else None
    return None


def pack_game(path):
    """The game id stored in a pack: INDX "game" -> PROF "game" -> a sidecar .json next to it ("game" or "spec"). None when not derivable."""
    secs = _pack_section_json(path)
    for tag in ("INDX", "PROF"):
        checkpoint()
        d = secs.get(tag)
        if isinstance(d, dict):
            g = re.sub(r"[^a-z0-9_]", "", str(d.get("game") or "").lower())[:24]
            if g and g != "any":
                return g
            g = _game_from_spec(d.get("spec"))
            if g:
                return g
    for side in (path[:-4] + ".json", path + ".json"):
        checkpoint()
        try:
            with open(side, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(d, dict):
            g = re.sub(r"[^a-z0-9_]", "", str(d.get("game") or "").lower())[:24]
            g = g or _game_from_spec(d.get("spec"))
            if g and g != "any":
                return g
    return None


def _marker_load(cache_dir):
    try:
        with open(os.path.join(cache_dir, MIGRATE_MARK), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return {str(k): float(v) for k, v in d.items() if isinstance(v, (int, float))}
    except (OSError, ValueError, AttributeError):
        return {}


def _marker_save(cache_dir, d):
    try:
        tmp = os.path.join(cache_dir, MIGRATE_MARK + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, sort_keys=True)
        os.replace(tmp, os.path.join(cache_dir, MIGRATE_MARK))
    except OSError:
        pass


def migrate_game_names(cache_dir, log=print, now=None, keep_s=MIGRATE_KEEP_S):
    """beta.15 cache-name migration: the name scheme changed from unity-<scene>-<key> / unity2-<scene>-<key> to
    unity-<game>-<scene>-<key> / unity2-<game>-<scene>-<key> (content identical). RENAME the old packs (+ their part files) so a 10 min
    conversion is not thrown away, instead of deleting them. The game comes from the pack itself (INDX / PROF "game", else a sidecar json);
    a pack whose game is not derivable is kept `keep_s` seconds after the migration first saw it, then deleted.
    -> dict(renamed, kept, removed, freed). Never raises (a file in use on Windows stays for the next call)."""
    now = time.time() if now is None else now
    renamed, kept, removed, freed = 0, 0, 0, 0
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return dict(renamed=0, kept=0, removed=0, freed=0)
    marks = _marker_load(cache_dir)
    seen = set()
    for n in sorted(names):
        checkpoint()
        m = PACK_GAME_RE.match(n)
        if not m or m.group(4):                                   # part files follow their main pack; never treat one as a main
            continue
        old_pfx, rest, key = m.group(1), m.group(2), m.group(3)
        main = os.path.join(cache_dir, n)
        game = pack_game(main)
        stem = "%s-%s-%s" % (old_pfx, rest, key)
        if game:
            if stem.startswith("%s-%s-" % (old_pfx, game)):
                continue                                      # already the game-id name scheme with the right game
            scene_rest = rest[4:] if rest.startswith("any-") else rest   # packs built without a game id: unity-any-<scene>-...
            new_pfx = "unity2" if _pack_header_ver(main) >= PACK_REV_DXT else old_pfx
            new_stem = "%s-%s-%s-%s" % (new_pfx, game, scene_rest, key)
            target = os.path.join(cache_dir, new_stem + ".gup")
            if os.path.exists(target):
                seen.add(n)
                marks.setdefault(n, now)
                kept += 1
                continue
            did = True
            for mm in names:
                checkpoint()
                if mm == stem + ".gup" or mm == stem + ".gup.tmp" or mm == stem + ".json" or \
                        (mm.startswith(stem + ".") and mm.endswith((".gup", ".gup.tmp", ".json"))):
                    dst = os.path.join(cache_dir, new_stem + mm[len(stem):])
                    try:
                        if os.path.exists(dst):
                            did = False
                            break
                        os.replace(os.path.join(cache_dir, mm), dst)
                    except OSError:
                        did = False
                        break
            if did:
                renamed += 1
                marks.pop(n, None)
                log("unitygame: renamed %s -> %s (same content, new cache name scheme)" % (n, new_stem + ".gup"))
            else:
                seen.add(n)
                marks.setdefault(n, now)
                kept += 1
            continue
        seen.add(n)
        first = marks.setdefault(n, now)
        if now - first >= keep_s:
            try:
                for mm in names:
                    checkpoint()
                    if mm == stem + ".gup" or mm == stem + ".gup.tmp" or mm == stem + ".json" or \
                            (mm.startswith(stem + ".") and mm.endswith((".gup", ".gup.tmp", ".json"))):
                        fp = os.path.join(cache_dir, mm)
                        sz = os.path.getsize(fp)
                        os.remove(fp)
                        freed += sz
                removed += 1
                marks.pop(n, None)
            except OSError:
                pass
        else:
            kept += 1
    marks = {k: v for k, v in marks.items() if k in seen}
    if marks:
        _marker_save(cache_dir, marks)
    else:
        try:
            os.remove(os.path.join(cache_dir, MIGRATE_MARK))
        except OSError:
            pass
    if renamed:
        log("unitygame: cache migration renamed %d pack(s) to the game-id name scheme" % renamed)
    if removed:
        log("unitygame: cache migration removed %d pack(s) of unknown game (%.1f MB)" % (removed, freed / 1048576.0))
    return dict(renamed=renamed, kept=kept, removed=removed, freed=freed)


def _pack_header_ver(path):
    """header version of a .gup file (struct "<4s7i" second int), 0 when unreadable / not a pack."""
    try:
        with open(path, "rb") as fh:
            h = fh.read(8)
        if len(h) == 8 and h[:4] == MAGIC:
            return struct.unpack("<i", h[4:8])[0]
    except OSError:
        pass
    return 0


def migrate_v2_prefix(cache_dir, log=print):
    """A pack with header version 4 (DXT = pack format v2) under the v1 prefix `unity-` (written by 0.9.67-beta.12.dev1, before the fmt negotiation) is a
    v2 pack: it moves to `unity2-` together with its part files and is never served to a fmt-less (v1) request again (field log 2026-12-05 02:27: the
    old 99 MB v2 pack was served to the standalone CloverPit world as 'the older pack'). -> number of main packs moved. Never raises."""
    moved = 0
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return 0
    for n in names:
        checkpoint()
        if not (n.startswith("unity-") and n.endswith(".gup")) or n.count(".") != 1:       # main packs only: unity-<scene>-<16 hex>.gup
            continue
        main = os.path.join(cache_dir, n)
        if _pack_header_ver(main) < PACK_REV_DXT:
            continue
        stem = n[:-4]
        new = "unity2-" + stem[len("unity-"):]
        try:
            if os.path.exists(os.path.join(cache_dir, new + ".gup")):         # a real v2 pack of that key already exists: the misplaced one is a duplicate
                os.remove(main)
            else:
                for m in names:
                    checkpoint()
                    if m == stem + ".gup" or (m.startswith(stem + ".") and m.endswith(".gup")):
                        os.replace(os.path.join(cache_dir, m), os.path.join(cache_dir, new + m[len(stem):]))
                moved += 1
        except OSError:
            continue
    if moved:
        log("unitygame: moved %d v2 pack(s) (header 4) from the v1 prefix unity- to unity2-" % moved)
    return moved


@cacheguard.protected_build
def build_cached(data_dir, cache_dir, scene="auto", log=print, stale_ok=False, progress=None, on_build=None, **opts):
    """cache key = converter rev + input file contents + options; file names unity[2]-<game>-<scene>-<key>.gup (the game id keeps two games with the
    same levelN apart: stale lookup / cleanup never cross games). `game` (kwarg, not part of the key) defaults to 'any'.
    `progress` (BuildProgress, optional) gets the stage lines / status.json "build" feed; a reporter is created for the log when absent.
    on_build() is called only when the cache misses (a cache hit never reaches the scheduler; it is called before the converter starts).
    -> dict(path, size, key, cached, parts, report)."""
    game = re.sub(r"[^a-z0-9_]", "", str(opts.pop("game", "") or "any").lower())[:24] or "any"
    allow, dummy = il2cpp_options(opts.get("profile"), opts.get("allow_il2cpp", False), opts.get("dummy_assemblies", ""))
    opts["allow_il2cpp"], opts["dummy_assemblies"] = allow, dummy
    check_supported(data_dir, allow_il2cpp=allow)              # IL2CPP: detected before cache / conversion work
    os.makedirs(cache_dir, exist_ok=True)
    set_leaf_dir(os.path.join(cache_dir, "unity-leaf"))        # cross-level leaf cache (DXT chains), same lifetime as the cache folder
    if not os.environ.get("GSVR_TYPEDB_DIR"):
        set_typedb_dir(os.path.join(cache_dir, "typetree"))    # persistent type database: later levels / companion starts skip the generator
    migrate_game_names(cache_dir, log)
    migrate_v2_prefix(cache_dir, log)
    migrate_legacy_nogame(cache_dir, log)
    opts.setdefault("part_limit_mb", 95.0)
    if scene in ("auto", "main"):
        scene = pick_scene(inventory(data_dir, allow_il2cpp=allow))
    v2 = opts.get("tex_fmt", "dxt") == "dxt"
    pfx = cache_prefix(v2) + "-" + game
    key = "%s-%s-%s" % (pfx, scene, cache_key(data_dir, scene, opts))
    final = os.path.join(cache_dir, key + ".gup")
    if os.path.isfile(final):
        try:
            with open(final, "rb") as fh:
                main = fh.read()
            validate_pack(main)
            parts = _cached_parts(final, key, main, log)
            cleanup_stale(cache_dir, scene, key, log, pfx)
            _touch_pack(final, parts)
            return dict(path=final, size=cacheguard.size(final), key=key, cached=True, parts=parts, report=None)
        except UnityGameError as e:
            log("unitygame: cached pack rejected (%s), rebuilding" % e)
    if stale_ok:                                               # serve the older pack while the new format builds in the background (no blank screen)
        st = _find_stale(cache_dir, scene, key, log, pfx, fallback=("unity-" + game,) if v2 else ())
        if st is not None:
            tag = (os.path.abspath(cache_dir), scene, pfx)
            with _REBUILD_LOCK:
                fresh = tag not in _REBUILDING
                _REBUILDING.add(tag)
            if fresh:
                def _bg():
                    import buildsched
                    scheduler, work = buildsched.SCHED, [None]
                    def begin_rebuild():
                        work[0] = scheduler.begin("unity.%s.%s" % (game, scene), game="unity." + game, kind=buildsched.BG)
                        scheduler.attach_inproc(work[0])
                    progress = BuildProgress("unity.%s.%s" % (game, scene), log=log,
                                             checkpoint=lambda: scheduler.checkpoint(work[0]))
                    try:
                        build_cached(data_dir, cache_dir, scene, log=log, stale_ok=False, game=game,
                                     on_build=begin_rebuild, progress=progress, **opts)
                    except Exception as e:                     # noqa: BLE001
                        log("unitygame: background rebuild of %s failed: %r (the older pack stays)" % (scene, e))
                    finally:
                        scheduler.finish(work[0])
                        with _REBUILD_LOCK:
                            _REBUILDING.discard(tag)
                __import__("threading").Thread(target=_bg, name="unity-rebuild", daemon=True).start()
                log("unitygame: serving the older pack of %s while the new format builds" % scene)
            return st
    if on_build is not None:
        try:
            on_build()                                     # scheduler begin: only a REAL conversion takes a converter slot
        except Exception as e:                             # noqa: BLE001 - a scheduler failure must not break the build
            log("unitygame: scheduler begin failed: %r" % (e,))
    if progress is None:
        progress = BuildProgress("unity.%s.%s" % (game, scene), log=log)
    progress.start()
    try:
        from buildcheckpoint import scope as checkpoint_scope
        with checkpoint_scope(progress.checkpoint):
            data, parts, rep = export_bundle(data_dir, scene, log=log, progress=progress, **opts)
        validate_pack(data)
        tmp = final + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, final)
        out = []
        for p in parts:
            checkpoint()
            dst = part_path(final, key, p["name"])
            tmp = dst + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(p["bytes"])
            os.replace(tmp, dst)
            out.append(dict(name=p["name"], kind=p["kind"], size=p["size"], sha=p["sha"], count=p["count"], path=dst))
        cleanup_stale(cache_dir, scene, key, log, pfx)
        if v2:
            cleanup_unused_v1(cache_dir, log)
        progress.finish(True, detail="%d bytes" % len(data))
        return dict(path=final, size=len(data), key=key, cached=False, parts=out, report=rep)
    except BaseException as e:
        progress.finish(False, error=e)
        raise
    finally:
        try:
            flush_typedbs()
        except Exception:                                      # noqa: BLE001 - the database is an optimisation only
            pass


# ───────────────────────── companion wiring (ownership / index / GAME-FOLDERS row / pack builder; mirrors nfsu2.py) ─────────────────────────
MOD = "unity"
# known Unity games: id (the <game> of unity.<game>.<scene>) -> Steam app, install folder, data folder. The converter itself stays
# game-agnostic; this table is the only per-game knowledge the companion needs to find an install.
GAMES = {"cloverpit": dict(appid=3314790, name="CloverPit", folder="CloverPit", data="CloverPit_Data",),
         "lethal": dict(appid=1966720, name="Lethal Company", folder="Lethal Company", data="Lethal Company_Data")}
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
        checkpoint()
        for gid in sorted(GAMES):
            checkpoint()
            m = steam.read_manifest(lib, GAMES[gid]["appid"])
            if not m or not m["installed"]:
                continue
            p = os.path.join(lib, "steamapps", "common", m["installdir"] or GAMES[gid]["folder"])
            if is_install(p):
                out.append((p, "steam"))
    return out


def find_installs(manual=(), steam_root=None):
    """-> [{root, source, game, backend, unity, supported}] every distinct install, manual roots (--unity-root) first."""
    found, seen = [], set()

    def add(root, source):
        if not root:
            return
        root = os.path.normpath(root.strip().strip('"'))
        k = os.path.normcase(os.path.realpath(root))
        if k in seen or not is_install(root):
            return
        seen.add(k)
        data = find_data_dir(root)
        info = describe(data)
        found.append({"root": root, "source": source, "game": _game_of(root, data), "backend": info["backend"],
                      "unity": info["unity"], "supported": info["supported"], "hint": info.get("message", "")})

    for r in manual or ():
        checkpoint()
        add(r, "manual")
    for root, source in _steam_installs(steam_root):
        checkpoint()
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
                   backend=f.get("backend", "unknown"), unity=f.get("unity", ""), supported=bool(f.get("supported", True)),
                   reason=(f.get("hint") or unsupported_message()) if not f.get("supported", True) else "%s install" % f["source"])
        if not f.get("supported", True):
            ent["hint"] = f.get("hint") or unsupported_message()
    return {MOD: ent}


def build_index(own):
    """-> {"unity": {appid, name, game_root, maps: {}, games: [ids]}} for an allowed, convertible install.

    IL2CPP-only installs are deliberately absent: the world must not ask for a pack that cannot be built (the GAME-FOLDERS row
    still shows the localized notice)."""
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    inst = [f for f in e.get("installs", []) if f.get("supported", True)]
    if not inst:
        return {}
    games = sorted({f["game"] for f in inst if f.get("game")})
    root = inst[0]["root"]
    roots = {}                                              # game id -> ITS install root (models= requests build from the install of the game they name)
    for f in inst:
        checkpoint()
        if f.get("game") and f["game"] not in roots:
            roots[f["game"]] = f["root"]
    return {MOD: {"appid": e["appid"], "name": e["name"], "game_root": root, "maps": {}, "games": games, "roots": roots}}


def game_entry(own):
    """GAME-FOLDERS row (games.py) for the GUI table: found / root / source + backend / unity / localized unsupported hint."""
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [],
         "setting": "unity_root", "hint": "", "backend": e.get("backend", "unknown"), "unity": e.get("unity", ""),
         "supported": bool(e.get("supported", True)),
         "unity_games": sorted({f["game"] for f in e.get("installs", []) if f.get("game") and f.get("supported", True)}),   # which of GAMES are installed (gamereg)
         "unity_roots": {f["game"]: f["root"] for f in e.get("installs", []) if f.get("game") and f.get("supported", True)}}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "steam": "steam-manifest"}.get(e.get("source"), "install-folder")
        if not g["supported"]:
            g["hint"] = e.get("hint") or unsupported_message()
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
        spec = parse_spec(mod)
        rev = profile_revision(load_profile(spec[0])) if spec else REV
        return "v-" + hashlib.sha1(("unitygame|" + rev).encode()).hexdigest()[:12]

    def build(self, cache_dir, mod, game_root, log=print):
        # Scene selection and hashing are conversion work too. Register before
        # either can scan the install, including main aliases and cache hits.
        import buildsched
        from buildcheckpoint import scope
        scheduler = buildsched.SCHED
        kind, _ = scheduler.label()
        work = scheduler.begin(mod, game=buildsched.game_id(mod), kind=kind)
        try:
            scheduler.attach_inproc(work)
            with scope(lambda: scheduler.checkpoint(work)):
                return self._build(cache_dir, mod, game_root, log, pause=lambda: scheduler.checkpoint(work))
        finally:
            scheduler.finish(work)

    def _build(self, cache_dir, mod, game_root, log=print, pause=None):
        t0 = time.monotonic()

        def fail(msg):
            log(("unity build %s error after %d s: %s" % (mod, int(time.monotonic() - t0), str(msg)))[:500])
            return RuntimeError(msg)

        spec = parse_spec(mod)
        if spec is None:
            raise fail("bad unity pack spec (unity.<game>.<scene>, e.g. unity.cloverpit.main)")
        game, scene = spec
        if game not in GAMES:
            raise fail("unknown unity game '%s'" % game)
        data = find_data_dir(game_root)
        if data is None:
            raise fail("no Unity *_Data folder in this install")
        have = _game_of(game_root, data)
        if have is not None and have != game:             # e.g. unity.lethal.* with the CloverPit folder: never convert the wrong install
            raise fail("unity.%s was asked for, but the install given is %s (%s)" % (game, have, os.path.basename(os.path.normpath(game_root))))
        prof = load_profile(game)
        if not prof:          # beta.9 staging: profile JSON not bundled -> a pack without lever / grid / HUD; never serve that silently
            raise fail("unity profile %s.json missing in %s (broken install)" % (game, PROFILE_DIR))
        try:
            import TypeTreeGeneratorAPI                    # noqa: F401  (DATA / TEXT / FONT need the game's MonoBehaviour type trees)
        except ImportError as e:
            raise fail("TypeTreeGeneratorAPI missing (broken install): the pack would have no game data: %r" % (e,))
        job = None
        try:
            import buildprog                              # status.json "build" row (stage + pct), the same tracker as the subprocess converters
            job = buildprog.TRACKER.job("models", mod, mod)
        except ImportError:
            job = None
        progress = BuildProgress(mod, log=log, feed=(job.feed if job is not None else None), checkpoint=pause)
        if job is not None:
            job.__enter__()
        err = [None]
        try:
            try:
                try:
                    r = build_cached(data, cache_dir, scene, log=log, game=game, extra_textures=tuple(prof.get("extra_textures", ())), profile=prof,
                                     part_limit_mb=self.part_limit_mb, stale_ok=True, progress=progress,
                                     tex_fmt="dxt" if spec_fmt(mod) == 2 else "rgba32")
                except UnsupportedGameError as e:          # models.run_job / GUI show this localized line
                    raise RuntimeError(str(e))
                rep = r.get("report") or {}
                if rep.get("data_no_typetree_generator"):        # the game's DLLs did not load: never serve / cache a pack without DATA / TEXT / FONT
                    for p in [r["path"]] + [x.get("path") for x in r.get("parts", []) if x.get("path")]:
                        checkpoint()
                        try:
                            os.remove(p)
                        except OSError:
                            pass
                    raise RuntimeError(("the game's Managed/*.dll type trees could not be loaded (TypeTreeGeneratorAPI) - pack not built" + (": " + _TTG_LAST_ERROR[0] if _TTG_LAST_ERROR[0] else " (no scene objects / no generator error recorded)"))[:400])
                if not progress.finished:
                    progress.finish(True, detail="cached" if r["cached"] else "")
                return dict(path=r["path"], size=r["size"], key=r["key"], cached=r["cached"], parts=r.get("parts", []),
                            seconds=round(time.monotonic() - t0, 3))
            except BaseException as e:
                err[0] = e
                if not progress.finished:
                    progress.finish(False, error=e)
                raise
        finally:
            if job is not None:
                job.__exit__(type(err[0]) if err[0] else None, err[0], None)


def write_tsv(path, columns, rows):
    """write rows (dicts) as a tab separated table; values are flattened (lists / dicts -> JSON) and tabs / newlines are escaped."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\t".join(columns) + "\n")
        for r in rows:
            checkpoint()
            cells = []
            for c in columns:
                checkpoint()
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
        checkpoint()
        rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect="(volume)", active="", parameter="profile",
                         value=vol.get("profile") or "none", note="global=%s weight=%s priority=%s" % (vol.get("is_global"), vol.get("weight"), vol.get("priority"))))
        if not vol["effects"]:
            rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect="(none)", active="", parameter="", value="",
                             note="profile: " + (vol.get("profile") or "none")))
        for e in vol["effects"]:
            checkpoint()
            rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect=e["effect"], active=e["active"], parameter="",
                             value="", note="enabled=%s" % e["enabled"]))
            for k, v in e["overrides"].items():
                checkpoint()
                rows.append(dict(component=vol["component"], game_object=vol["game_object"], effect=e["effect"], active=e["active"], parameter=k,
                                 value=json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else v, note="override"))
    for l in pp.get("layers", []):
        checkpoint()
        rows.append(dict(component=l["component"], game_object=l["game_object"], effect="PostProcessLayer", active="",
                         parameter="settings", value=json.dumps({k: v for k, v in l.items() if k not in ("component", "game_object")}, sort_keys=True), note=""))
    for c in pp.get("camera_effects", []):
        checkpoint()
        rows.append(dict(component=c["component"], game_object=c["game_object"], effect=c["component"], active="",
                         parameter="settings", value=json.dumps(c["fields"], sort_keys=True), note="camera effect"))
    for n in pp.get("notes", []):
        checkpoint()
        rows.append(dict(component="", game_object="", effect="", active="", parameter="", value="", note=n))
    return rows


PP_COLUMNS = ("component", "game_object", "effect", "active", "parameter", "value", "note")


def _il2cpp_args(parser):
    """CLI opt-in for IL2CPP (the detection stays on by default; the profile key `il2cpp` is the persistent equivalent)."""
    parser.add_argument("--allow-il2cpp", action="store_true", help="allow the export on an IL2CPP install (default: detected and refused)")
    parser.add_argument("--dummy-assemblies", default="", help="folder of Cpp2IL dll_empty assemblies (default: <install>/dummy or <data>/dummy)")


def main(argv=None):
    if os.environ.get("GSVR_LANG"):                        # companion / shell language for the CLI notice
        try:
            import i18n
            i18n.set_lang(i18n.resolve(os.environ["GSVR_LANG"]))
        except Exception:                                  # noqa: BLE001 - CLI must still work standalone
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inventory"); a.add_argument("data"); a.add_argument("--game", default="")
    a.add_argument("--list-scenes", action="store_true", help="print the auto scene ranking (with reasons) instead of the inventory JSON")
    _il2cpp_args(a)
    gr = sub.add_parser("graph", help="read-only asset graph: sources, scenes, entry prefabs, addressables (JSON)")
    gr.add_argument("data")
    ca = sub.add_parser("catalog", help="Addressables catalog reader: address -> bundle -> object map (JSON)")
    ca.add_argument("data")
    de = sub.add_parser("detect", help="early detection only: backend, Unity version, supported / localized notice (JSON)")
    de.add_argument("data")
    sub.add_parser("describe", help="alias of detect").add_argument("data")
    ls = sub.add_parser("list-scenes"); ls.add_argument("data")
    e = sub.add_parser("export"); e.add_argument("data"); e.add_argument("--out", required=True); e.add_argument("--scene", default="auto")
    e.add_argument("--list-scenes", action="store_true", help="print the auto scene ranking (with reasons) and exit")
    e.add_argument("--tex-cap", type=int, default=0, help="force a texture edge cap (0 = original size; only the part limit makes the converter downscale)")
    e.add_argument("--part-limit-mb", type=float, default=95.0, help="max bytes of the main pack and of every extra pack (default 95, below VRChat's 100 MB cap)")
    e.add_argument("--audio-budget-mb", type=float, default=0.0, help="deprecated / ignored: every referenced clip is exported (no dropping)")
    e.add_argument("--include-inactive", action="store_true")
    e.add_argument("--lm-cap", type=int, default=1024, help="max lightmap edge (box downscale)"); e.add_argument("--lm-encoding", default="auto", choices=("auto", "rgbm", "dldr", "hdr8"))
    e.add_argument("--game", default="", help="per-game profile companion/unitygame_profiles/<game>.json"); e.add_argument("--no-text", action="store_true"); e.add_argument("--screen-ui-text", action="store_true", help="also export texts of screen-space canvases (HUD)")
    e.add_argument("--font-atlas-cap", type=int, default=0, help="force a TMP font atlas edge cap (0 = original size / follow --tex-cap, negative = no font atlases)")
    e.add_argument("--no-data", action="store_true", help="skip the optional DATA section (serialized ScriptableObject / MonoBehaviour fields)")
    e.add_argument("--dungeon-doors", action="store_true", help="also export DunGen tile prefab doorways / TileSet / DungeonFlow data as the optional DUNG section")
    e.add_argument("--no-anim-reduce", action="store_true", help="keep every AnimationClip key (default: drop keys linear interpolation reproduces within tolerance)")
    e.add_argument("--anim-hermite", action="store_true", help="reduce AnimationClip keys with cubic hermite reconstruction instead of linear")
    e.add_argument("--anim-half", action="store_true", help="store ANIM key values as IEEE half (compact keys; needs a loader with the half flag)")
    e.add_argument("--no-bundles", action="store_true", help="do not read plain AssetBundles under StreamingAssets as prefab sources")
    e.add_argument("--no-prefabs", action="store_true", help="do not export prefab roots (PREF/PNOD) from asset files / bundles")
    e.add_argument("--allow-missing-bundles", action="store_true", help="bundle scene: load the dependency bundles that exist instead of failing on missing CABs")
    e.add_argument("--terrain-height-cap", type=int, default=TERR_DEFAULT_HEIGHT_CAP, help="max Terrain heightmap edge written to TERR (0 = source)")
    e.add_argument("--terrain-tris", type=int, default=TERR_DEFAULT_TRIS, help="max triangles of each generated terrain mesh (LOD by cap, 0 = source grid)")
    e.add_argument("--no-terrain", action="store_true", help="skip the optional TERR section and terrain meshes")
    _il2cpp_args(e)
    c = sub.add_parser("export-common", help="export several scenes of one game with a shared <game>_common.gup (assets used by 2+ scenes)")
    c.add_argument("data"); c.add_argument("--scenes", required=True, help="comma separated scene files (level3,level4,level7)")
    c.add_argument("--out-dir", required=True); c.add_argument("--game", default="", help="name in <game>_common.gup / <game>_<scene>.gup")
    c.add_argument("--tex-cap", type=int, default=0); c.add_argument("--part-limit-mb", type=float, default=95.0)
    c.add_argument("--include-inactive", action="store_true"); c.add_argument("--no-text", action="store_true")
    c.add_argument("--screen-ui-text", action="store_true"); c.add_argument("--font-atlas-cap", type=int, default=0)
    c.add_argument("--lm-cap", type=int, default=1024); c.add_argument("--lm-encoding", default="auto", choices=("auto", "rgbm", "dldr", "hdr8"))
    c.add_argument("--no-data", action="store_true")
    c.add_argument("--dungeon-doors", action="store_true", help="also export the optional DUNG tile doorway section")
    c.add_argument("--terrain-height-cap", type=int, default=TERR_DEFAULT_HEIGHT_CAP)
    c.add_argument("--terrain-tris", type=int, default=TERR_DEFAULT_TRIS)
    c.add_argument("--no-terrain", action="store_true")
    _il2cpp_args(c)
    d = sub.add_parser("dataobjects"); d.add_argument("data"); d.add_argument("--out-dir", required=True); d.add_argument("--scene", default="auto")
    d.add_argument("--game", default="", help="name in the JSON metadata / profile id"); d.add_argument("--all-classes", action="store_true",
                                                                                                    help="also export engine / package MonoBehaviours (huge editor tables; default: game assemblies only)")
    _il2cpp_args(d)
    i = sub.add_parser("inspect"); i.add_argument("pack")
    au = sub.add_parser("audit"); au.add_argument("data"); au.add_argument("--scene", default="auto"); au.add_argument("--game", default="")
    au.add_argument("--out", default="texaudit.tsv", help="texture audit TSV (one row per MeshRenderer / material / texture property)")
    au.add_argument("--pp-out", default="", help="optional post-processing TSV")
    au.add_argument("--pack", default="", help="optional exported .gup: writes/verifies the in_pack column (does the pack carry that texture?)")
    au.add_argument("--objects", default="", help="optional data-object export (.json): names the runtime screen script in data_gap")
    au.add_argument("--include-inactive", action="store_true")
    _il2cpp_args(au)
    a = ap.parse_args(argv)
    if a.cmd in ("detect", "describe"):
        print(json.dumps(describe(a.data), indent=1, sort_keys=True))
        return 0
    # IL2CPP: a clear localized message and exit code 2, before any scene / asset / cache work (never a mid-convert traceback).
    if a.cmd in ("inventory", "export", "dataobjects", "audit", "export-common"):
        prof = load_profile(a.game) if getattr(a, "game", "") else None
        allow, dummy = il2cpp_options(prof, a.allow_il2cpp, a.dummy_assemblies)
        info = describe(a.data)
        if not info.get("supported", True) and not (allow and info.get("backend") == BACKEND_IL2CPP):
            if a.cmd == "inventory":                       # still useful: machine readable early facts on stdout
                print(json.dumps(inventory(a.data), indent=1, sort_keys=True))
            print(info.get("message") or unsupported_message(info), file=sys.stderr)
            return 2
    if a.cmd == "inventory":
        inv = inventory(a.data, allow_il2cpp=allow, material_families=not a.list_scenes)
        print(format_scene_ranking(inv) if a.list_scenes else json.dumps(inv, indent=1, sort_keys=True))
    elif a.cmd == "list-scenes":
        print(format_scene_ranking(inventory(a.data)))
    elif a.cmd == "graph":
        print(json.dumps(asset_graph(a.data), indent=1, sort_keys=True))
    elif a.cmd == "catalog":
        print(json.dumps(addressables_data(a.data), indent=1, sort_keys=True))
    elif a.cmd == "dataobjects":
        prof = load_profile(a.game) if a.game else None
        merged = collect_data_objects(a.data, a.scene, include_assemblies=() if a.all_classes else None, profile=prof,
                                      allow_il2cpp=allow, dummy_assemblies=dummy)
        meta = dict(game=a.game, scene=merged["scene"], scene_name="", unity="")
        try:
            inv = inventory(a.data, allow_il2cpp=allow)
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
                                 objects=a.objects or None, allow_il2cpp=allow, dummy_assemblies=dummy)
        if a.out:
            write_tsv(a.out, AUDIT_COLUMNS, rows)
        pp = audit_postprocess(a.data, a.scene, allow_il2cpp=allow, dummy_assemblies=dummy)
        if a.pp_out:
            write_tsv(a.pp_out, PP_COLUMNS, pp_rows(pp))
        print(json.dumps(dict(audit=summ, postprocess=pp), indent=1, sort_keys=True, default=str))
    elif a.cmd == "export-common":
        scenes = [s.strip() for s in a.scenes.split(",") if s.strip()]
        res = export_common(a.data, scenes, out_dir=a.out_dir, game=a.game or "game", tex_cap=a.tex_cap,
                            include_inactive=a.include_inactive, lm_cap=a.lm_cap, lm_encoding=a.lm_encoding,
                            text=not a.no_text, screen_ui_text=a.screen_ui_text, font_atlas_cap=a.font_atlas_cap,
                            part_limit_mb=a.part_limit_mb, profile=load_profile(a.game) if a.game else None, data=not a.no_data,
                            allow_il2cpp=allow, dummy_assemblies=dummy, dungeon_doors=a.dungeon_doors,
                            terrain=not a.no_terrain, terrain_tris=a.terrain_tris, terrain_height_cap=a.terrain_height_cap)
        print(json.dumps(dict(report=res["report"], files=res["paths"]), indent=1, sort_keys=True))
    elif a.cmd == "export":
        if a.list_scenes:
            print(format_scene_ranking(inventory(a.data)))
            return 0
        data, parts, rep = export_bundle(a.data, a.scene, tex_cap=a.tex_cap, include_inactive=a.include_inactive,
                                         lm_cap=a.lm_cap, lm_encoding=a.lm_encoding, text=not a.no_text, screen_ui_text=a.screen_ui_text,
                                         font_atlas_cap=a.font_atlas_cap, part_limit_mb=a.part_limit_mb,
                                         profile=load_profile(a.game) if a.game else None, data=not a.no_data,
                                         anim_reduce=not a.no_anim_reduce, anim_hermite=a.anim_hermite, anim_half=a.anim_half,
                                         allow_il2cpp=allow, dummy_assemblies=dummy, bundles=not a.no_bundles,
                                         prefabs=not a.no_prefabs, allow_missing_bundles=a.allow_missing_bundles,
                                         dungeon_doors=a.dungeon_doors,
                                         terrain=not a.no_terrain, terrain_tris=a.terrain_tris, terrain_height_cap=a.terrain_height_cap)
        validate_pack(data)
        with open(a.out, "wb") as fh:
            fh.write(data)
        for p in parts:
            checkpoint()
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