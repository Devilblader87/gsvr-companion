#!/usr/bin/env python3
"""WaW MP map -> GSV3 map pack (the GoldSrc VR map pack format, read by GsvrPackLoader.cs unchanged).

The pack is a regular GSV3 file (layout: half-life tools/pack.py header + docs/goldsrc_base_layer.md; our
summary + the CoD additions: docs/map_pack.md). One world model, one mesh, one RGBA32 diffuse atlas with 4 mips,
one RGBA32 lightmap, the entity text, and these sections:

  MODL  1 record (the world; no brush entities yet), PLAN/HNOD empty (no GoldSrc hull: every headnode = -1 empty)
  ENTS / EKVS  keyvalue table over the entity text (all map ents, worldspawn first, + info_player_deathmatch aliases)
  CLIP  collision mesh: world clipMap brushes (solid | playerclip; not the brush entities' brushes) + collision triangles + static model collision LODs
        + the map props' collision LODs (v6, map_props: destructible vehicles, explodable barrels, unnamed script_models),
        welded, internal brush faces removed. Unity metres. The loader appends it to the map collider and chunks it.
  SKY6  6 RGBA faces rendered from the map's skybox xmodel (GoldSrc face order rt bk lf ft up dn)
  CSRF  (CoD extension, older loaders skip it) uint8 per CLIP triangle = WaW SURF_TYPE_* index (footsteps/impacts)
  CCLS  (CoD extension, v13, older loaders skip it = every CLIP triangle stops everything, as before) uint8 per CLIP triangle: what stops
        at it in the game (waw_map.collision_class of the brush / terrain material / xmodel contents): 1 = players, 2 = bullets (MASK_SHOT
        0x280e833), 4 = grenades / rockets (MASK_MISSILE 0x280e893). 1 alone = movement-only player clip (clip / clip_player / clip_nosight
        brushes: zombie windows, MP window frames): the world puts those on a player-only collider that its bullet traces do not see
  CODI  (CoD extension) JSON: source map, converter version, stats, spawn class counts
  CMAP  (CoD extension, v3) compass minimap: int32 4 (version, w, h, 0), float32 8 (north-west x, y, south-east x, y in game
        units = setMiniMap's corners from _compass.gsc setupMiniMap, northyaw, 0, 0, 0), then w x h RGBA (top row first) of
        the map script's compass material image (compass_map_<map>; w = h = 0 when the image is not in the player's iwds)
  DNAV  (CoD extension, v3) the map's AI pathnodes (GameWorldMp.path, what _dogs.gsc's getallnodes() / setgoalnode use):
        int32 4 (version, nodes N, links L, 0); N x (float x, y, z Unity metres, int flags, int first link, int link count,
        float fAngle, int type); L x int32 node index (pathlink_s.nodeNum)
  SMIN  (CoD extension, v2) static model instancing: one prototype per (xmodel, LOD) in model space behind the world
        range of the arrays + one 3x4 matrix + lightmap coordinate per placement; GsvrPackLoader expands it into the
        world model on load (header 8 ints: 1, prototypes, placements, expanded V / I, stored world V / I, 0; then
        prototypes 4 ints (first vertex, count, first index, count; indices relative), placements int + 14 floats)
  CDET  (CoD extension, gfx) detail atlas: the colour atlas' cells at half resolution, R/G = normal map X/Y, B = specular,
        A = gloss (tools/waw_gfx.py has the layout); --no-gfx leaves CDET / CGFX out
  CLGR  (CoD extension, v10) the map's light grid (GfxLightGrid) for the dynamic models: tile table + 8 x 8 column pages +
        ambient / sun visibility entries in one RGBA32 texture (tools/waw_lightgrid.py has the layout); --no-light-grid leaves it out
  CGFX  (CoD extension, gfx) sun direction / colour, spec scale, the map script's fog and the vision file's film tweak
        (float table, tools/waw_gfx.py CGFX_FIELDS). The lightmap alpha holds the sun visibility (primary lightmap).

Map script (v2): maps/mp/<map>.gsc (patch_mp.ff's copy wins) + createart/<map>_art.gsc -> worldspawn keys codwaw_allies /
codwaw_axis / codwaw_attackers / codwaw_defenders / *_soldiertype, codwaw_fog, codwaw_vision; createSpawnpoint() points
as entities; spawncollision() boxes in CLIP. Brush entities ("model" "*N": CTF flag / S&D bomb site triggers) get
gsvr_mins / gsvr_maxs (clipMap cmodel bounds). Fit: static model LODs step down above --smodel-budget placed triangles;
identical images share one atlas cell; the largest images are halved until the pack fits --max-pack.

Render geometry: the world surfaces (lit range, no sky / tool / decal surfaces) + every static model instance + the map props
(v6: persistent script_models that are not gametype objects) baked into the world mesh (LOD chosen by --smodel-max-tris). S = 0: no render triangle collides; collision is CLIP.
Textures: layer-0 colour map (nameHash colorMap) of each material, <= --max-tex px, alpha kept for alpha-test (t) and
blend (b) techsets (cut out at 0.5 by the shader), opaque for replace (r) techsets, decided by the image's alpha for
techsets without a layer-0 token (mc_treecanopy palm / pine leaves, wc_unlit cards: cut-outs, v5), and cut out whenever
the material's lit-technique state bits alpha-test (v6; cut-out colour fill, alpha-weighted mips that keep the alpha
coverage). Two-sided materials (state bits cullFace none) carry each triangle twice (v6). Layered materials
(b1 / b2 blend layers): each triangle takes the dominant layer's colour map (vertex colour G = layer 1 weight, B = layer
2, x the layer image's mean alpha for b layers; v5), the base unless the layer clearly dominates the whole triangle (v9).
Water techsets (wc_water*: their colour map is the engine placeholder case64blue) get a synthetic murky water colour.
Lightmap: baked from the map's own lightmap sets (secondary A/B average + primary sun mask x sun colour x N.L, rasterised
in lightmap space), --lm-size px per set, the sets stacked vertically (S x S*N; maps with 2 sets: courtyard, drum, makin,
makin_day, outskirts, seelow, suburban, subway; v5).

Stdlib only; run with pypy3 (about 1 min) or CPython. BYOG: the output goes to scratch, never into the repo.

Usage: waw_mappack.py <mp_x.ff> <out.bin> [--iwd <main dir>] [--max-tex 256] [--lm-size 1024] [--sky 256]
       [--smodel-max-tris 6500] [--json stats.json]
"""
import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import waw_gfx  # noqa: E402
import waw_iwd  # noqa: E402
import waw_lightgrid  # noqa: E402
import waw_map as wm  # noqa: E402
import waw_zombies  # noqa: E402

VERSION = 13     # 2: gsvr_mins / gsvr_maxs on trigger brushes, gsvr_<team> map script keys on worldspawn (gametype objectives)
#                  3: CMAP (the map's compass minimap: setupMiniMap bounds + compass_map_<map> image) and DNAV (the map's own AI
#                     pathnode graph from GameWorldMp.path: dog navigation for the killstreak dogs); codwaw_compassmaxrange /
#                     codwaw_minimap worldspawn keys from the map script (docs/map_pack.md "Killstreak data")
#                  4: CLIP = world brushes only: the brush entities' (triggers, script_brushmodels) local-space brushes around the
#                     map origin were invisible walls (mp_dome 9 / 33 TDM spawns reachable -> 33 / 33; tools/waw_reach.py)
#                  5: map look (live 5 "maps look broken"): every lightmap set (surfaces of set 1 were dropped: 14-38 % of
#                     the world triangles of 8 maps, mp_makin_day had no ground), lightmap S x S*sets; water surfaces
#                     (also the lightmap-less ones) with a water colour instead of case64blue; mc_treecanopy / unlit cards
#                     cut out by their alpha (were opaque quads = black blobs); layered materials per triangle from the
#                     dominant blend layer (mp_roundhouse's ash terrain had global_black_c as layer 0)
#                  6: live 5 owner test (fixes6): the material's own render state (waw_map.material_state: the lit technique's
#                     GfxStateBits): cullFace none = two-sided (each triangle twice, the reversed copy on its own vertices:
#                     foliage cards, tree canopies, fences, water), state-bit alpha test = cut-out; an image shared by an
#                     opaque and a cut-out material keeps its alpha; cut-out texels take the kept texels' mean colour (no
#                     black fringes: pine_large_gobo), alpha-weighted mips + per-cell alpha coverage kept in every mip
#                  7: static model vertices marked (noise): rect height < 0 on every baked / two-sided / SMIN prototype
#                     vertex + CGFX flags bit1 (waw_gfx.vertex_rects); the shader uses abs(h), no uv1 derivative test
#                  8: map props (branch codwaw-walls2, called v6 there; owner "invisible walls" on mp_hangar after v4 / v5): the
#                     map's own persistent script_models
#                     (destructible cars / trucks, explodable barrels, unnamed set dressing) are drawn like static models
#                     and collide with their collision LOD. They were left out, but the map's clip brushes around them
#                     collide: mp_hangar's 6 trucks + 4 scout cars were invisible walls (tools/waw_reach.py --invisible)
#                  9: floorfix (u6b client shots: dark rubble triangles on mp_hangar's concrete floor; also mp_dome's arch,
#                     mp_makin_day's sand / grass, mp_roundhouse's floors): a blend layer wins a triangle only when it dominates every vertex (weights >= LAYER_MIN, mean >=
#                     LAYER_DOMINANT); v5's mean > 0.5 turned every painted blend seam into hard triangles of the upper layer.
#                     Decal / near-black layers never win; a near-black base (global_black_c) keeps the v5 rule
#                 10: zombie maps (nazi_zombie_*, tools/waw_zombies.py; branch codwaw-zombies called it v5): CZOM rules + layout,
#                     CZBM movable pieces, CZRG zombie rig, CZNV zombie nav, CZAN zombie body + clips (CXAN pipeline), CZAU
#                     zombie sounds; DNAV also from GameWorldSp (SP pathnodes)
#                 11: merge of the zombie v10 + the light grid v10 (codwaw-u9); was CLGR (branch codwaw-light, also called v10): the map's light grid for the dynamic models (soldiers, weapons, corpses: dark
#                     in a dark room, bright in the sun, like WaW; tools/waw_lightgrid.py); worlds without CLGR support skip it
#                     + static models without a floor texel take the grid's light at their origin (GridTexels: the outer ring of
#                     the fallback block) instead of the constant fallback
#                 12 (walls3, merged in codwaw-u13 with PACK_REV 16): ',name' material stubs
#                     resolved from the zones loaded before the map (barrels, rubble, lanterns drawn); undrawable models lose their
#                     collision; shadow-card (_gobo) surfaces leave the model collision
#                 13 (codwaw-bulletclip, PACK_REV 19; gfxwave's planned "13" must renumber to 14): CCLS = per CLIP triangle what stops at
#                     it (players / bullets / grenades). Owner VR: "I cannot shoot through open windows, the zombies at the windows only get
#                     hit when I push the gun through the wall" - the windows' clip / clip_player brushes (movement only in WaW: MASK_SHOT
#                     has no playerclip) were in the one CLIP collider the bullets trace against. Internal brush faces only cancel within
#                     one class
CMAP_VERSION = 1
DNAV_VERSION = 1
CMAP_MAX_PX = 256        # the compass image (512 px DXT in iw_02 / iw_2x.iwd) is drawn on a wrist / HUD minimap: 256 px is plenty
NODE_SPAWN, NODE_EXIT, NODE_NOTEWORTHY, NODE_TRAVERSE = 1, 2, 4, 8     # DNAV node flags (script_noteworthy spawn / exit / any, targetname traverse)
INCH = 0.0254
GUTTER = 8
MIPS = 4
HEADER = 64
MAX_PACK = 100 * 1024 * 1024
SMODEL_BUDGET = 700000           # placed static model triangles per map (the LOD choice steps down above it)
VERSION_NOTE = "2: SMIN instancing, LOD budget, atlas fit + sharing, map script (teams, spawns, collision, fog), brush model bounds"
COLORMAP = 0xA0AB1041          # MaterialTextureDef.nameHash of "colorMap" (layer 0); colorMap1/2 = 0xB60D185x
LAYER_COLORMAPS = (COLORMAP, 0xB60D1850, 0xB60D1853)    # colour map of blend layer 0 / 1 / 2
LAYER_WEIGHT_CH = (None, 1, 0)  # vertex colour byte (stored B, G, R, A) holding the blend weight of layer 1 / 2: at the seams
#                                 with plain surfaces of the layer-1 image G is 255, at those with the base image G is ~0
#                                 (mp_hangar floorfix check; tests: Materials.test_layer_pick)
LAYER_MIN = 0.75                # v9: an upper blend layer wins a triangle only when every vertex weight >= LAYER_MIN
LAYER_DOMINANT = 0.85           #     and their mean >= LAYER_DOMINANT (the game blends per pixel; the pack has one image per triangle)
DARK_LUMA = 0.08                # mean luminance below which an image counts as near-black (global_black_c) for the layer pick
NO_LIGHTMAP = 31                # GfxSurface.lightmapIndex of surfaces without a lightmap
WATER_IMG = "$gsvr_water"       # synthetic colour map of the water techsets (theirs is the placeholder case64blue)
WATER_RGB = (44, 63, 62)        # murky green-blue (the game draws water from normal maps + reflection; this is its average look)
AUTO_ALPHA = 0.05               # techsets without a layer-0 token: cut-out when this share of the colour map has alpha < 128
SKIP_TECHSETS = ("wc_sky", "wc_shadowcaster", "wc_default", "wc_unlit_distfalloff", "shadowcaster", "default")
SKIP_MATERIAL_PARTS = ("hdrportal", "$default", "shadowcaster", "caulk", "clip", "portal_nodraw", "nodraw", "_gobo")
#                       _gobo (v6): the trees' sun-shadow cards (mtl_pine_large_gobo: an all-black silhouette image) - drawn, they
#                       were the black jagged blotches in the pines (live 5)
SURF_TYPES = ("default", "bark", "brick", "carpet", "cloth", "concrete", "dirt", "flesh", "foliage", "glass", "grass",
              "gravel", "ice", "metal", "mud", "paper", "plaster", "rock", "sand", "snow", "water", "wood", "asphalt",
              "ceramic", "plastic", "rubber", "cushion", "fruit", "paintedmetal", "player", "tallgrass")


def to_unity(p):
    return (p[0] * INCH, p[2] * INCH, p[1] * INCH)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    ln = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / ln, a[1] / ln, a[2] / ln)


# ───────────────────────── materials / textures ─────────────────────────

def is_water(mi):
    ts = (mi.get("techset") or "").lstrip(",").lower()
    return "water" in ts.split("_") or ts.startswith("wc_water") or ts.startswith("mc_water")


def material_color(mi):
    """(image name, alpha mode 'opaque' | 'test' | 'blend' | 'auto') of the layer-0 colour map, or (None, None).
    'auto' (no layer-0 token in the techset, e.g. mc_treecanopy, wc_unlit): load_textures decides by the image's alpha.
    Water techsets -> (WATER_IMG, 'opaque')."""
    if mi is None:
        return None, None
    cols = [t for t in mi["textures"] if t["semantic"] == 2 and t["image"]]
    if not cols:
        return None, None
    if is_water(mi):
        return WATER_IMG, "opaque"
    c0 = next((t for t in cols if t["nameHash"] == COLORMAP), cols[0])
    ts = (mi["techset"] or "").lstrip(",")
    mode = "auto"
    for part in ts.split("_"):
        if len(part) >= 2 and part[0] in "rtb" and part[1] == "0":
            mode = {"r": "opaque", "t": "test", "b": "blend"}[part[0]]
            break
    if "foliage" in ts or "_t0" in ts or "canopy" in ts:
        mode = "test"
    if mode in ("opaque", "auto") and mi.get("alpha_test"):
        mode = "test"                    # v6: the lit technique's state bits alpha-test it (GT_0 / LT_128 / GE_128)
    return c0["image"], mode


def two_sided(mi):
    """True when the game draws the material without back-face culling (lit technique cullFace = none: foliage cards, tree
    canopies, fences, water); the pack then carries each of its triangles twice, the second one reversed (v6)."""
    return mi is not None and mi.get("cull") == wm.CULL_NONE


MODE_RANK = {"opaque": 0, "auto": 1, "test": 2, "blend": 2}


def add_mode(names, img, mode):
    """names[img] = the strongest alpha mode of all materials sharing the image (a cut-out user keeps its alpha; v6: the
    first user used to win, so a leaf image first seen on an opaque surface lost its alpha everywhere)."""
    old = names.get(img)
    if old is None or MODE_RANK.get(mode, 0) > MODE_RANK.get(old, 0):
        names[img] = mode


def material_layers(mi):
    """[(layer, image, mode)] of a layered material's blend layers 1 / 2 (techset tokens b1 / r1 / t1 + the colorMap1 / 2
    image); [] for a one-layer material. mode 'blend' = the layer is blended by its alpha in the game."""
    if mi is None or is_water(mi):
        return []
    ts = (mi["techset"] or "").lstrip(",")
    cols = {t["nameHash"]: t["image"] for t in mi["textures"] if t["semantic"] == 2 and t["image"]}
    out = []
    for part in ts.split("_"):
        if len(part) >= 2 and part[0] in "rtb" and part[1] in "12":
            k = int(part[1])
            img = cols.get(LAYER_COLORMAPS[k])
            if img and all(k != x[0] for x in out):
                out.append((k, img, {"r": "opaque", "t": "test", "b": "blend"}[part[0]]))
    return out


def pick_layer(base, layers, cols, alpha, dark=()):
    """Colour image of one triangle of a layered material. The game blends the layers per pixel by the vertex weights (vertex
    colour channel of the layer / 255, x the image's mean alpha for blended layers); the pack has one image per triangle, so a
    hard triangle edge is all it can show. v9 (floorfix): an upper layer wins only where it clearly dominates the WHOLE triangle
    (every vertex weight >= LAYER_MIN and the mean >= LAYER_DOMINANT), so the blend seams keep the base (v5 took the layer at a
    mean weight > 0.5: mp_hangar's concrete floor got hard triangles of dark rubble along every painted seam). Dark / decal
    images (dark = their names: near-black like global_black_c, decal_*) never win; a dark BASE (mp_roundhouse's ash terrain
    over global_black_c) loses to any layer at a mean weight > 0.5 (the v5 rule).
    cols = the triangle's vertex colours (4 bytes each), alpha {image: mean alpha 0..1}."""
    img = base
    for k, li, mode in sorted(layers):
        if li in dark:
            continue
        ch = LAYER_WEIGHT_CH[k]
        m = alpha.get(li) if mode == "blend" and alpha.get(li) is not None else 1.0
        ws = [c[ch] * m / 255.0 for c in cols]
        mean = sum(ws) / len(ws)
        if base in dark:
            win = mean > 0.5
        else:
            win = min(ws) >= LAYER_MIN and mean >= LAYER_DOMINANT
        if win:
            img = li
    return img


def drawable(mi):
    if mi is None or not mi.get("name"):
        return False
    n = mi["name"].lower()
    ts = (mi["techset"] or "").lstrip(",").lower()
    if ts in SKIP_TECHSETS or any(p in n for p in SKIP_MATERIAL_PARTS):
        return False
    return material_color(mi)[0] is not None


def iwi_level(b, cap):
    """Decode the largest stored mip of an iwi whose longer side is <= cap -> (w, h, rgba bytearray)."""
    hd = waw_iwd.iwi_header(b)
    fmt, w, h = hd["format"], hd["width"], hd["height"]
    if hd["flags"] & 0x04 or hd["depth"] > 1:
        raise ValueError("cube/volume image")
    sizes = []
    mw, mh = w, h
    while True:
        sizes.append((mw, mh))
        if mw == 1 and mh == 1:
            break
        mw, mh = max(1, mw // 2), max(1, mh // 2)
    end = len(b)
    for lw, lh in sizes:                      # mips are stored smallest first: walk down from the end of the file
        n = waw_iwd.mip_bytes(fmt, lw, lh)
        start = end - n
        if start < 28:
            raise ValueError("mip chain shorter than expected")
        if max(lw, lh) <= cap:
            return lw, lh, decode_pixels(b[start:end], lw, lh, fmt)
        end = start
    raise ValueError("no mip <= cap")


def decode_pixels(data, w, h, fmt):
    if fmt in (0x0B, 0x0C, 0x0D):
        if w < 4 or h < 4:
            full = waw_iwd.decode_dxt(data, max(4, w), max(4, h), fmt)
            bw = max(4, w)
            out = bytearray(w * h * 4)
            for y in range(h):
                out[4 * w * y:4 * w * (y + 1)] = full[4 * bw * y:4 * bw * y + 4 * w]
            return out
        return waw_iwd.decode_dxt(data, w, h, fmt)
    out = bytearray(w * h * 4)
    if fmt == 1:
        out[0::4], out[1::4], out[2::4], out[3::4] = data[2::4], data[1::4], data[0::4], data[3::4]
    elif fmt == 2:
        out[0::4], out[1::4], out[2::4] = data[2::3], data[1::3], data[0::3]
        out[3::4] = b"\xff" * (w * h)
    elif fmt == 3:
        out[0::4] = out[1::4] = out[2::4] = data[0::2]
        out[3::4] = data[1::2]
    elif fmt == 4:
        out[0::4] = out[1::4] = out[2::4] = b"\xff" * (w * h)
        out[3::4] = data
    else:
        raise ValueError(f"iwi format {fmt} not supported")
    return out


def resize_nearest(w, h, px, nw, nh):
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        sy = y * h // nh
        for x in range(nw):
            sx = x * w // nw
            k = 4 * (sy * w + sx)
            out[4 * (y * nw + x):4 * (y * nw + x) + 4] = px[k:k + 4]
    return out


def load_textures(md, names, cap, log):
    """{image name: (w, h, rgba)}; w, h multiples of 8 (resampled when needed). Missing images -> grey checker."""
    out = {}
    missing = []
    for name, mode in sorted(names.items()):
        if name == WATER_IMG:
            out[name] = (8, 8, water_pixels())
            continue
        try:
            b = md.read_image(name)
            if b is None:
                raise ValueError("not in the iwds")
            w, h, px = iwi_level(b, cap)
        except Exception as e:                # noqa: BLE001 - a missing / odd image must not stop the pack
            missing.append((name, str(e)))
            w = h = 8
            px = bytearray(b"\x80\x80\x80\xff\x60\x60\x60\xff" * 32)
        nw, nh = max(8, (w + 7) // 8 * 8), max(8, (h + 7) // 8 * 8)
        if (nw, nh) != (w, h):
            px = resize_nearest(w, h, px, nw, nh)
            w, h = nw, nh
        if mode == "auto":
            mode = names[name] = "test" if sum(1 for a in px[3::4] if a < 128) > AUTO_ALPHA * w * h else "opaque"
        if mode == "opaque":
            px[3::4] = b"\xff" * (w * h)
        else:
            px[3::4] = bytes(255 if a >= 128 else 0 for a in px[3::4])
            fill_clear(px)
        out[name] = (w, h, px)
    if missing:
        log(f"  textures missing/undecodable: {len(missing)}: " + ", ".join(n for n, _ in missing[:8]))
    return out, missing


def fill_clear(px):
    """Cut-out images: the colour of the cut-away texels (often black: pine_large_gobo, ivy) becomes the mean colour of the
    kept ones, so bilinear filtering and the mips do not draw dark fringes / blotches around leaves (v6)."""
    n = 0
    sr = sg = sb = 0
    for k in range(0, len(px), 4):
        if px[k + 3]:
            sr += px[k]
            sg += px[k + 1]
            sb += px[k + 2]
            n += 1
    if n == 0 or n * 4 == len(px):
        return
    fill = bytes((sr // n, sg // n, sb // n))
    for k in range(0, len(px), 4):
        if not px[k + 3]:
            px[k:k + 3] = fill


def water_pixels():
    """8 x 8 RGBA of WATER_RGB with a faint fixed ripple (the CDET normal map of the water material adds the waves)."""
    px = bytearray()
    for y in range(8):
        for x in range(8):
            d = ((x * 5 + y * 3) % 7) - 3
            px.extend((WATER_RGB[0] + d, WATER_RGB[1] + d, WATER_RGB[2] + d, 255))
    return px


def near_black(md, name, cache):
    """True for a near-black opaque placeholder like global_black_c (mean alpha >= 0.5, alpha-weighted mean luminance <
    DARK_LUMA); cut-out images (chainlink, glass) are judged by their kept texels only."""
    key = ("black", name)
    if key not in cache:
        dark = False
        try:
            w, h, px = iwi_level(md.read_image(name), 32)
            a = px[3::4]
            sa = sum(a)
            if sa >= 0.5 * 255 * w * h:
                lum = sum((0.299 * px[k] + 0.587 * px[k + 1] + 0.114 * px[k + 2]) * px[k + 3] for k in range(0, len(px), 4))
                dark = lum / (255.0 * sa) < DARK_LUMA
        except Exception:                   # noqa: BLE001
            dark = name.lstrip(",").lower().startswith("global_black")
        cache[key] = dark
    return cache[key]


def dark_layers(md, base, layers, cache):
    """Images of a layered material that never win a whole triangle (pick_layer's dark): blend layers that are decals
    (decal_*: stains, grime drips, scorch marks the game multiplies in at a fraction) or near-black, and a near-black base
    (which then loses to any layer at a mean weight > 0.5)."""
    out = {li for _, li, _ in layers if li.lstrip(",").lower().startswith("decal_") or near_black(md, li, cache)}
    if near_black(md, base, cache):
        out.add(base)
    return out


def image_alpha(md, name, cache):
    """Mean alpha (0..1) of an image at <= 32 px, None when it cannot be read (not in the player's iwds)."""
    if name not in cache:
        try:
            w, h, px = iwi_level(md.read_image(name), 32)
            cache[name] = sum(px[3::4]) / (255.0 * w * h)
        except Exception:                   # noqa: BLE001
            cache[name] = None
    return cache[name]


def pack_atlas(texs):
    """Shelf packing with an 8 px wrapped gutter. -> (AW, AH, {name: (x, y, w, h)}) (x, y = texture corner)."""
    items = sorted(texs.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))
    area = sum((w + 2 * GUTTER) * (h + 2 * GUTTER) for _, (w, h, _) in items)
    best = None
    for AW in (1024, 2048, 4096, 8192):
        if AW * AW * 2 < area:
            continue
        pos = {}
        x = y = shelf = 0
        ok = True
        for name, (w, h, _) in items:
            cw, ch = w + 2 * GUTTER, h + 2 * GUTTER
            if cw > AW:
                ok = False
                break
            if x + cw > AW:
                x, y, shelf = 0, y + shelf, 0
            pos[name] = (x + GUTTER, y + GUTTER, w, h)
            x += cw
            shelf = max(shelf, ch)
        if not ok:
            continue
        AH = (y + shelf + 7) // 8 * 8
        if AH > 8192:
            continue
        cand = (AW * AH, max(AW, AH), AW, AH, pos)
        if best is None or cand[:2] < best[:2]:
            best = cand
    if best is None:
        raise RuntimeError("textures do not fit an 8192 atlas; lower --max-tex")
    return best[2], best[3], best[4]


def build_atlas(texs, AW, AH, pos, cut=()):
    """Atlas level 0 + MIPS - 1 box-filtered mips. Colour is averaged weighted by alpha (cut-away texels do not darken the
    kept ones); the cells in `cut` (alpha-tested images) keep their level-0 alpha coverage at 0.5 in every mip (alpha scaled
    per cell, the 'mip alpha scaling' of alpha-to-coverage foliage: distant trees stay as dense as near ones; v6)."""
    lvl0 = bytearray(AW * AH * 4)
    for name, (x0, y0, w, h) in pos.items():
        _, _, px = texs[name]
        row = 4 * w
        for yy in range(-GUTTER, h + GUTTER):
            sy = yy % h
            src = px[row * sy:row * (sy + 1)]
            # wrapped row: [last GUTTER px] + row + [first GUTTER px]
            line = src[row - 4 * GUTTER:] + src + src[:4 * GUTTER]
            o = 4 * ((y0 + yy) * AW + x0 - GUTTER)
            lvl0[o:o + len(line)] = line
    levels = [lvl0]
    w, h = AW, AH
    for _ in range(1, MIPS):
        src = levels[-1]
        nw, nh = w // 2, h // 2
        dst = bytearray(nw * nh * 4)
        for y in range(nh):
            r0 = 4 * w * (2 * y)
            r1 = r0 + 4 * w
            o = 4 * nw * y
            for x in range(nw):
                a = r0 + 8 * x
                b = r1 + 8 * x
                a0, a1, a2, a3 = src[a + 3], src[a + 7], src[b + 3], src[b + 7]
                sa = a0 + a1 + a2 + a3
                if 0 < sa < 1020:
                    for c in range(3):
                        dst[o + c] = (src[a + c] * a0 + src[a + 4 + c] * a1 + src[b + c] * a2 + src[b + 4 + c] * a3 + sa // 2) // sa
                else:
                    for c in range(3):
                        dst[o + c] = (src[a + c] + src[a + 4 + c] + src[b + c] + src[b + 4 + c] + 2) >> 2
                dst[o + 3] = (sa + 2) >> 2
                o += 4
        levels.append(dst)
        w, h = nw, nh
    for name in cut:
        if name in pos:
            keep_coverage(levels, AW, pos[name], texs[name])
    return levels


def keep_coverage(levels, AW, rect, tex):
    """Scales the alpha of one cell in mips 1.. so that the share of texels >= 128 equals the level-0 image's share."""
    x0, y0, w, h = rect
    px = tex[2]
    n0 = w * h
    cov = sum(1 for a in px[3::4] if a >= 128) / float(n0)
    if cov <= 0.0 or cov >= 1.0:
        return
    for m in range(1, len(levels)):
        lw = AW >> m
        lv = levels[m]
        cx0, cy0, cx1, cy1 = x0 >> m, y0 >> m, max((x0 >> m) + 1, (x0 + w) >> m), max((y0 >> m) + 1, (y0 + h) >> m)
        al = sorted((lv[4 * (y * lw + x) + 3] for y in range(cy0, cy1) for x in range(cx0, cx1)), reverse=True)
        k = max(1, min(len(al), int(round(cov * len(al)))))
        t = al[k - 1]
        if t <= 0:
            continue
        sc = 127.5 / t if t < 128 else 1.0          # only lift (box filtering thins the coverage; it never grows it)
        if sc <= 1.0:
            continue
        g = GUTTER >> m
        for y in range(max(0, cy0 - g), min(len(lv) // (4 * lw), cy1 + g)):
            r = 4 * y * lw
            for x in range(max(0, cx0 - g), min(lw, cx1 + g)):
                q = r + 4 * x + 3
                lv[q] = min(255, int(lv[q] * sc + 0.5))


# ───────────────────────── lightmap ─────────────────────────

def lightmap_sets(md):
    return len(wm.items(md.g["lightmaps"]))


def lightmap_planes(md, lmset=0):
    """(primary L8 bytes, pw, ph, secondary BGRA bytes, sw, sh) of lightmap set `lmset`."""
    x = wm.items(md.g["lightmaps"])[lmset]
    out = []
    for k in ("primary", "secondary"):
        im = wm.deref(x[k])
        ld = wm.deref(im["texture"]["loadDef"])
        blob = ld["data"]
        out.append((bytes(md.u[blob.pos:blob.pos + blob.count]), im["width"], im["height"], ld["format"]))
    return out


def raster_lightmap_normals(tris, S):
    """Rasterise (uv0, uv1, uv2, n0, n1, n2) triangles in lightmap space -> per-texel normal (3 floats) + coverage."""
    nrm = array.array("f", bytes(4 * 3 * S * S))
    cov = bytearray(S * S)
    for (ua, ub, uc, na, nb, nc) in tris:
        x0, y0 = ua[0] * S - 0.5, ua[1] * S - 0.5
        x1, y1 = ub[0] * S - 0.5, ub[1] * S - 0.5
        x2, y2 = uc[0] * S - 0.5, uc[1] * S - 0.5
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        minx, maxx = max(0, int(math.floor(min(x0, x1, x2)))), min(S - 1, int(math.ceil(max(x0, x1, x2))))
        miny, maxy = max(0, int(math.floor(min(y0, y1, y2)))), min(S - 1, int(math.ceil(max(y0, y1, y2))))
        if abs(den) < 1e-9:
            # degenerate in lightmap space: mark the covered texels with the average normal
            n = _norm((na[0] + nb[0] + nc[0], na[1] + nb[1] + nc[1], na[2] + nb[2] + nc[2]))
            for py in range(miny, maxy + 1):
                for px in range(minx, maxx + 1):
                    k = py * S + px
                    if not cov[k]:
                        cov[k] = 1
                        nrm[3 * k], nrm[3 * k + 1], nrm[3 * k + 2] = n
            continue
        inv = 1.0 / den
        for py in range(miny, maxy + 1):
            for px in range(minx, maxx + 1):
                w0 = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) * inv
                w1 = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) * inv
                w2 = 1.0 - w0 - w1
                if w0 < -0.02 or w1 < -0.02 or w2 < -0.02:
                    continue
                k = py * S + px
                n = (w0 * na[0] + w1 * nb[0] + w2 * nc[0], w0 * na[1] + w1 * nb[1] + w2 * nc[1],
                     w0 * na[2] + w1 * nb[2] + w2 * nc[2])
                n = _norm(n)
                cov[k] = 2
                nrm[3 * k], nrm[3 * k + 1], nrm[3 * k + 2] = n
    return nrm, cov


def bake_lightmap(md, surfaces, S, sec_gain=1.6, sun_gain=0.7, lmset=0):
    """S x S RGBA lightmap (128 = 1.0 after the shader's x2): secondary (A + B) / 2 x sec_gain + primary sun mask x
    sun colour x max(0, N.L) x sun_gain, N rasterised in lightmap space from the vertex normals. Alpha = the primary
    sun mask (sun visibility 0..255; GoldSrcVR/CodWorld re-lights the sun term with the normal map, waw_gfx)."""
    (pri, pw, ph, _), (sec, sw, sh, _) = lightmap_planes(md, lmset)
    half = sh // 2
    sun = md.g["sunLight"]
    scol = sun["color"]
    sdir = _norm(sun["dir"])
    tris = []
    V = md.verts
    for s in surfaces:
        if s["lightmap"] != lmset:
            continue
        for a, b, c in md.surface_tris(s):
            tris.append((V[a][2], V[b][2], V[c][2], V[a][4], V[b][4], V[c][4]))
    nrm, cov = raster_lightmap_normals(tris, S)
    out = bytearray(S * S * 4)
    for y in range(S):
        sy_a = y * half // S
        sy_b = half + sy_a
        py = y * ph // S
        for x in range(S):
            sx = x * sw // S
            ka = 4 * (sy_a * sw + sx)
            kb = 4 * (sy_b * sw + sx)
            # average the primary (higher res) over the texel footprint
            px0 = x * pw // S
            fx, fy = max(1, pw // S), max(1, ph // S)
            ps = 0
            for yy in range(py, py + fy):
                o = yy * pw + px0
                ps += sum(pri[o:o + fx])
            pv = ps / (255.0 * fx * fy)
            k = y * S + x
            ndl = 1.0
            if cov[k]:
                ndl = max(0.0, nrm[3 * k] * sdir[0] + nrm[3 * k + 1] * sdir[1] + nrm[3 * k + 2] * sdir[2])
            o = 4 * k
            for c, (bi) in enumerate((2, 1, 0)):          # BGRA -> RGB
                v = (sec[ka + bi] + sec[kb + bi]) * 0.5 / 255.0 * sec_gain + pv * scol[c] * ndl * sun_gain
                out[o + c] = min(255, int(v * 128.0 + 0.5))
            out[o + 3] = min(255, int(pv * 255.0 + 0.5))        # sun visibility (CodWorld's normal-mapped sun term)
    return out, cov


# ───────────────────────── static models ─────────────────────────

def xmodel_lod_geom(md, xm, lod):
    """[(material info, verts[(xyz, uv, n)], tris)] of one LOD of a loaded XModel."""
    li = xm["lodInfo"][lod]
    surfs = wm.items(xm["surfs"])
    mats = wm.items(xm["materialHandles"])
    out = []
    for si in range(li["surfIndex"], li["surfIndex"] + li["numsurfs"]):
        if si >= len(surfs):
            break
        s = surfs[si]
        vr, tr = wm.deref(s["verts0"]), wm.deref(s["triIndices"])
        if not isinstance(vr, wm.wz.Blob) or not isinstance(tr, wm.wz.Blob) or vr.pos is None or tr.pos is None:
            continue
        vs = []
        for r in struct.iter_unpack("<3ffI3I", md.u[vr.pos:vr.pos + 32 * vr.count]):
            vs.append(((r[0], r[1], r[2]), (wm.half(r[5] >> 16), wm.half(r[5] & 0xFFFF)), wm.unpack_unit_vec(r[6])))
        ts = list(struct.iter_unpack("<3H", md.u[tr.pos:tr.pos + 6 * tr.count]))
        mi = md.material_info(wm.deref(mats[si])) if si < len(mats) else None
        out.append((mi, vs, ts))
    return out


def lod_tris(md, xm, lod):
    li = xm["lodInfo"][lod]
    surfs = wm.items(xm["surfs"])
    return sum(surfs[i]["triCount"] for i in range(li["surfIndex"], li["surfIndex"] + li["numsurfs"]) if i < len(surfs))


def pick_lod(md, xm, max_tris):
    for lod in range(max(1, xm["numLods"])):
        if lod_tris(md, xm, lod) <= max_tris:
            return lod
    return max(0, xm["numLods"] - 1)


class FloorFinder:
    """Highest up-facing world render triangle below a point -> its interpolated lightmap coordinate."""
    CELL = 128.0

    def __init__(self, md, surfaces, nsets=1):
        self.md = md
        self.grid = {}
        self.nsets = nsets
        V = md.verts
        for s in surfaces:
            if not 0 <= s["lightmap"] < nsets:
                continue                         # water / unlit surfaces: no lightmap of their own
            for t in md.surface_tris(s):
                A, B, C = V[t[0]][0], V[t[1]][0], V[t[2]][0]
                n = _cross(_sub(B, A), _sub(C, A))
                ln = math.sqrt(_dot(n, n))
                if ln < 1e-9 or abs(n[2]) / ln < 0.5:
                    continue
                x0, x1 = min(A[0], B[0], C[0]), max(A[0], B[0], C[0])
                y0, y1 = min(A[1], B[1], C[1]), max(A[1], B[1], C[1])
                for gx in range(int(math.floor(x0 / self.CELL)), int(math.floor(x1 / self.CELL)) + 1):
                    for gy in range(int(math.floor(y0 / self.CELL)), int(math.floor(y1 / self.CELL)) + 1):
                        self.grid.setdefault((gx, gy), []).append((t, s["lightmap"]))

    def lmap_below(self, p, up=24.0):
        V = self.md.verts
        best = None
        for t, k in self.grid.get((int(math.floor(p[0] / self.CELL)), int(math.floor(p[1] / self.CELL))), ()):
            A, B, C = V[t[0]][0], V[t[1]][0], V[t[2]][0]
            den = (B[1] - C[1]) * (A[0] - C[0]) + (C[0] - B[0]) * (A[1] - C[1])
            if abs(den) < 1e-9:
                continue
            w0 = ((B[1] - C[1]) * (p[0] - C[0]) + (C[0] - B[0]) * (p[1] - C[1])) / den
            w1 = ((C[1] - A[1]) * (p[0] - C[0]) + (A[0] - C[0]) * (p[1] - C[1])) / den
            w2 = 1.0 - w0 - w1
            if w0 < -1e-4 or w1 < -1e-4 or w2 < -1e-4:
                continue
            z = w0 * A[2] + w1 * B[2] + w2 * C[2]
            if z > p[2] + up or (best is not None and z <= best[0]):
                continue
            la, lb, lc = V[t[0]][2], V[t[1]][2], V[t[2]][2]
            best = (z, lm_stack((w0 * la[0] + w1 * lb[0] + w2 * lc[0], w0 * la[1] + w1 * lb[1] + w2 * lc[1]), k, self.nsets))
        return best[1] if best else None


def lm_stack(uv, k, nsets):
    """Lightmap coordinate of set k in the stacked S x S*nsets lightmap (set k = rows k*S .. (k+1)*S - 1)."""
    return uv if nsets <= 1 else (uv[0], (uv[1] + k) / nsets)


def place(o, ax, sc, p):
    return tuple(o[k] + sc * (p[0] * ax[0][k] + p[1] * ax[1][k] + p[2] * ax[2][k]) for k in range(3))


def rot(ax, n):
    return _norm(tuple(n[0] * ax[0][k] + n[1] * ax[1][k] + n[2] * ax[2][k] for k in range(3)))


# ───────────────────────── collision ─────────────────────────

def inv3(m):
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-12:
        return None
    k = 1.0 / det
    return [[(e * i - f * h) * k, (c * h - b * i) * k, (b * f - c * e) * k],
            [(f * g - d * i) * k, (a * i - c * g) * k, (c * d - a * f) * k],
            [(d * h - e * g) * k, (b * g - a * h) * k, (a * e - b * d) * k]]


def surf_type_of_material(mi):
    """SURF_TYPES index of a model material. Material.surfaceTypeBits is 1 << (type - 1) (0 = default): the same material in the
    clipMap has surface flags type << 20 one higher than the bit (berlin_trim_metal bits 0x1000 / flags 13 << 20 metal, wood 0x100000 /
    21, glass 0x100 / 9, concrete 0x10 / 5 on nazi_zombie_asylum). Before conv19 the bit index itself was taken: every static-model /
    prop CLIP triangle was one type too low (metal -> ice, wood -> water, glass -> foliage): wrong footsteps / impacts, and glass models
    (window panes) were never glass, so shot_class kept them bullet-solid."""
    bits = mi.get("surfaceTypeBits", 0) if mi else 0
    for k in range(32):
        if bits >> k & 1:
            return k + 1 if k + 1 < len(SURF_TYPES) else 0
    return 0


def unresolved_model(md, xm):
    """True when no surface of the xmodel's LOD 0 has a decodable material: every material is a ',name' stub that waw_map could not
    resolve from the zones the game loads first (MapData.extern_material). Such a model is never drawn, so its collision must not
    be in CLIP either (walls3: an undrawn model's collision LOD is an invisible wall). Tool-material models (clip / caulk collision
    helpers) do not count: those are invisible in the game as well."""
    try:
        geo = xmodel_lod_geom(md, xm, 0)
    except Exception:                                          # noqa: BLE001 - an odd model keeps its collision
        return False
    return bool(geo) and all(mi is None or ((mi.get("name") or ",").startswith(",") and mi.get("techset") is None) for mi, _, _ in geo)


NO_COLLISION_PARTS = ("_gobo", "shadowcaster")    # walls3: xmodel surfaces that are never solid: the trees' sun-shadow cards
#                                                    (mtl_pine_large_gobo: 4 x 11 m cards around foliage_cod5_tree_pine_01_large, part of its
#                                                    collision LOD) and shadow-caster shells - invisible walls up to 7 m around every pine


def collides(mi):
    """False for a model surface that cannot be a wall: a shadow card / shadow caster material (NO_COLLISION_PARTS)."""
    n = ((mi or {}).get("name") or "").lower()
    ts = ((mi or {}).get("techset") or "").lower()
    return not any(p in n or p in ts for p in NO_COLLISION_PARTS)


SURF_GLASS = 9      # SURF_TYPES index of "glass"


def shot_class(bc, st):
    """CCLS of a collision triangle of surface type st: glass lets bullets through. WaW's BULLET_PEN_TABLE (info/bullet_penetration_mp,
    GsvrCodPerks.PenText) gives glass 72 in for every penetrateType: a bullet loses about 1 / 72 of its damage per inch of pane and flies
    on (0x4e20b0). The world has no per-surface penetration for bullets into the map, so glass is not bullet-solid at all (the ~2 % damage
    loss is dropped); players and grenades still stop at it."""
    return bc & ~wm.CLS_SHOT if st == SURF_GLASS else bc


SEE_THROUGH_PARTS = ("chainlink", "chain_link", "fence", "grate", "wire", "mesh", "grill", "netting")


def see_through(mi):
    """True for a see-through grate material (conv19): alpha-tested and named like a chain-link / fence / barbed wire / grate / netting
    (wc/chainlink_fence, wc/trans_barbedfence_3b, wc/trans_barbedwire_1, wc/mtl_sumpf_netting_tile, wc/berlin_decal_trim_metal_grate)."""
    n = ((mi or {}).get("name") or "").lower()
    return bool((mi or {}).get("alpha_test")) and any(p in n for p in SEE_THROUGH_PARTS)


def see_through_cmaterials(md):
    """clipMap material indices whose drawn material (same name, 'wc/' prefix) is see_through. Where such a grate has collision of its own
    (mp_airfield / mp_drum / mp_subway / Shi No Numa: chainlink_fence + trans_barbedfence_3b patches, contents solid, surface metal, flags
    noimpact | nomarks 0x30) WaW's bullet penetration (0x4e20b0: thickness at least 1 in vs the table depth, metal 12 / 20 / 20 in, cloth
    netting 72 in) lets every penetrating bullet through a zero-thickness fence at ~1 / 12 damage loss. The world has no per-surface
    penetration into the map (like glass, shot_class): these triangles keep players + grenades, not bullets."""
    mats = getattr(md, "materials", None) or {}
    names = set()
    for n, mi in mats.items():
        if see_through(mi):
            names.add((n or "").split("/", 1)[-1].lower())
    return set(i for i, cm in enumerate(getattr(md, "cmaterials", None) or ()) if (cm[0] or "").lower() in names)


def collision(md, log, extra=(), boxes=(), tags=None, cls=None):
    """-> (verts in game units, tris [(a, b, c, surftype)], stats). Wound like the render mesh (outward normals).
    extra = [(xmodel, origin, axis)] and boxes = [((x, y, z) size, origin, axis)] from the map script's spawncollision.
    tags (a list, tools/waw_reach.py --invisible): gets one source string per triangle ("brush:<material>", "terrain:<material>",
    "smodel:<xmodel>", "extra:<xmodel>", "box:<size>").
    cls (a list, v13 CCLS): gets one waw_map.collision_class byte per triangle (CLS_PLAYER | CLS_SHOT | CLS_MISSILE): what stops at it in
    the game. Two touching brush faces only cancel out (internal face) when both are of the same class: a playerclip brush against a wall
    must not take the wall's face with it (bullets would enter the wall through the hole and leave through its back faces). Glass faces
    (surface type glass) are not bullet-solid (shot_class), nor are see-through grates with collision of their own (conv19,
    see_through_cmaterials / see_through)."""
    stats = {}
    seemat = see_through_cmaterials(md)
    nsee = 0
    polys = []           # (points, outward normal, surftype, source, class)
    nb = 0
    nsub = 0
    nmove = 0
    for b in md.brushes:
        if b.get("submodel"):
            nsub += 1                   # brush entity (trigger / script_brushmodel) in local space: never world collision
            continue
        if not wm.blocks_player(b):
            continue
        nb += 1
        bc = wm.collision_class(b["contents"])
        if not bc & wm.CLS_SHOT:
            nmove += 1
        for pi, poly in wm.brush_polys(b["planes"]):
            mn = b["mats"][pi] if pi < len(b["mats"]) else None
            st = (md.cmaterials[mn][1] >> 20) & 0x1F if mn is not None and 0 <= mn < len(md.cmaterials) else 0
            fc = shot_class(bc, st)
            if mn in seemat and fc & wm.CLS_SHOT:
                fc &= ~wm.CLS_SHOT
                nsee += 1
            polys.append((poly, b["planes"][pi][0], st, "brush:" + (md.cmaterials[mn][0] if mn is not None and 0 <= mn < len(md.cmaterials) else "?"),
                          fc))
    stats["brushes_player_solid"] = nb
    stats["brushes_movement_only"] = nmove     # v13: player clip the bullets fly through (CCLS without CLS_SHOT)
    stats["brush_faces_glass"] = sum(1 for p in polys if p[2] == SURF_GLASS)
    stats["brushes_submodel_skipped"] = nsub
    stats["brush_faces"] = len(polys)
    # internal faces: two brush faces with the same (rounded) outline and opposite normals touch -> drop both
    q = 1.0 / 8.0
    keyed = {}
    for i, (poly, n, st, src, bc) in enumerate(polys):
        key = (bc,) + tuple(sorted((round(p[0] / q), round(p[1] / q), round(p[2] / q)) for p in poly))
        keyed.setdefault(key, []).append(i)
    drop = set()
    for key, ids in keyed.items():
        if len(ids) < 2:
            continue
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                i, j = ids[x], ids[y]
                if i in drop or j in drop:
                    continue
                if _dot(polys[i][1], polys[j][1]) < -0.999:
                    drop.add(i)
                    drop.add(j)
                elif _dot(polys[i][1], polys[j][1]) > 0.999:
                    drop.add(j)                 # duplicate face of an overlapping brush
    stats["brush_faces_internal_dropped"] = len(drop)
    tris = []
    verts = []
    vmap = {}

    def vid(p):
        key = (round(p[0] * 16), round(p[1] * 16), round(p[2] * 16))
        i = vmap.get(key)
        if i is None:
            i = vmap[key] = len(verts)
            verts.append((key[0] / 16.0, key[1] / 16.0, key[2] / 16.0))
        return i

    def add_tri(A, B, C, n_out, st, tag=None, bc=wm.CLS_PLAYER | wm.CLS_SHOT | wm.CLS_MISSILE):
        a, b, c = vid(A), vid(B), vid(C)
        if a == b or b == c or a == c:
            return
        g = _cross(_sub(verts[b], verts[a]), _sub(verts[c], verts[a]))
        if _dot(g, g) < 1e-8:
            return
        if n_out is not None and _dot(g, n_out) < 0:
            b, c = c, b
        tris.append((a, b, c, st))
        if tags is not None:
            tags.append(tag)
        if cls is not None:
            cls.append(shot_class(bc, st))

    for i, (poly, n, st, src, bc) in enumerate(polys):
        if i in drop:
            continue
        for k in range(1, len(poly) - 1):
            add_tri(poly[0], poly[k], poly[k + 1], n, st, src, bc)
    stats["brush_tris"] = len(tris)
    # collision triangles (terrain / patches): surface type through the aabb trees (leaf -> partition -> material)
    part_mat = {}
    for t in wm.items(md.c["aabbTrees"]):
        if t["childCount"] == 0:
            u = t["u"]
            pidx = u.get("partitionIndex") if isinstance(u, dict) else None
            if pidx is not None:
                part_mat.setdefault(pidx, t["materialIndex"])
    tri_mat = {}
    for pi, (tc, _bc, ft) in enumerate(md.partitions):
        m = part_mat.get(pi)
        for k in range(ft, ft + tc):
            tri_mat.setdefault(k, m)
    n0 = len(tris)
    skipped_nonsolid = 0
    V = md.cverts
    # winding of the game's collision triangles: terrain is mostly floor, so the orientation whose up-facing
    # (|n.z| > 0.7) triangles point up in the majority is the outward one
    up = down = 0
    for a, b, c in md.ctris:
        g = _norm(_cross(_sub(V[b], V[a]), _sub(V[c], V[a])))
        if g[2] > 0.7:
            up += 1
        elif g[2] < -0.7:
            down += 1
    ccw_out = up >= down
    stats["collision_tris_winding"] = {"bxc_up": up, "bxc_down": down, "outward": "(b-a)x(c-a)" if ccw_out else
                                       "(c-a)x(b-a)"}
    for k, (a, b, c) in enumerate(md.ctris):
        m = tri_mat.get(k)
        st = 0
        tc = None
        if m is not None and 0 <= m < len(md.cmaterials):
            if not md.cmaterials[m][2] & wm.PLAYER_SOLID:
                skipped_nonsolid += 1
                continue
            st = (md.cmaterials[m][1] >> 20) & 0x1F
            tc = md.cmaterials[m][2]
        A, B, C = V[a], V[b], V[c]
        n = _cross(_sub(B, A), _sub(C, A)) if ccw_out else _cross(_sub(C, A), _sub(B, A))
        tcls = wm.collision_class(tc)
        if m in seemat and tcls & wm.CLS_SHOT:
            tcls &= ~wm.CLS_SHOT
            nsee += 1
        add_tri(A, B, C, n, st, "terrain:" + (md.cmaterials[m][0] if m is not None and 0 <= m < len(md.cmaterials) else "?"),
                tcls)
    stats["collision_tris"] = len(tris) - n0
    stats["see_through_faces"] = nsee       # conv19: brush faces + collision triangles of see-through grates (not bullet-solid)
    stats["collision_tris_nonsolid_skipped"] = skipped_nonsolid
    stats["collision_tris_with_material"] = sum(1 for k in range(len(md.ctris)) if tri_mat.get(k) is not None)
    # static models: their collision LOD (XModel.collLod), placed by inverse(invScaledAxis)
    n0 = len(tris)
    nsm = 0
    undrawn = {}
    for x in wm.items(md.c["staticModelList"]):
        xm = wm.deref(x["xmodel"])
        if not isinstance(xm, dict) or not (xm["contents"] & wm.PLAYER_SOLID) or xm["collLod"] < 0:
            continue
        if id(xm) not in undrawn:
            undrawn[id(xm)] = unresolved_model(md, xm)
        if undrawn[id(xm)]:
            stats["static_models_undrawn_skipped"] = stats.get("static_models_undrawn_skipped", 0) + 1
            continue
        m = inv3(x["invScaledAxis"])
        if m is None:
            continue
        nsm += 1
        o = x["origin"]
        mc = wm.collision_class(xm["contents"])
        for mi, vs, ts in xmodel_lod_geom(md, xm, min(xm["collLod"], xm["numLods"] - 1)):
            if not collides(mi):
                stats["model_surfaces_no_collision"] = stats.get("model_surfaces_no_collision", 0) + 1
                continue
            st = surf_type_of_material(mi)
            P = [place(o, m, 1.0, p) for p, _, _ in vs]
            N = [rot(m, nn) for _, _, nn in vs]
            for a, b, c in ts:
                nn = (N[a][0] + N[b][0] + N[c][0], N[a][1] + N[b][1] + N[c][1], N[a][2] + N[b][2] + N[c][2])
                add_tri(P[a], P[b], P[c], nn, st, "smodel:" + str(wm.kstr(xm["name"])), mc & ~wm.CLS_SHOT if see_through(mi) else mc)
    stats["static_models_with_collision"] = nsm
    stats["static_model_tris"] = len(tris) - n0
    # map script spawncollision(): the named collision xmodel (its collision LOD, else LOD 0), or a box from the name
    n0 = len(tris)
    for xm, o, ax in extra:
        if not str(xm.get("name") or "").startswith("collision_") and unresolved_model(md, xm):
            stats["props_undrawn_skipped"] = stats.get("props_undrawn_skipped", 0) + 1
            continue
        lod = xm["collLod"] if 0 <= xm.get("collLod", -1) < xm["numLods"] else 0
        # map props: their xmodel contents; spawncollision's collision_* models stay solid (the script entity, not the xmodel, decides)
        xc = wm.collision_class(None if str(xm.get("name") or "").startswith("collision_") else xm.get("contents"))
        for mi, vs, ts in xmodel_lod_geom(md, xm, lod):
            if not collides(mi):
                stats["model_surfaces_no_collision"] = stats.get("model_surfaces_no_collision", 0) + 1
                continue
            P = [place(o, ax, 1.0, p) for p, _, _ in vs]
            N = [rot(ax, nn) for _, _, nn in vs]
            for a, b, c in ts:
                nn = (N[a][0] + N[b][0] + N[c][0], N[a][1] + N[b][1] + N[c][1], N[a][2] + N[b][2] + N[c][2])
                add_tri(P[a], P[b], P[c], nn, surf_type_of_material(mi), "extra:" + str(wm.kstr(xm["name"])), xc & ~wm.CLS_SHOT if see_through(mi) else xc)
    for (sx, sy, sz), o, ax in boxes:
        hx, hy = sx / 2.0, sy / 2.0
        hz = sz / 2.0
        c = [place(o, ax, 1.0, (x, y, z)) for x in (-hx, hx) for y in (-hy, hy) for z in (-hz, hz)]
        ctr = tuple(o)
        for q in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            A, B, C, D = (c[k] for k in q)
            mid = tuple((A[k] + C[k]) / 2.0 for k in range(3))
            n = _sub(mid, ctr)
            add_tri(A, B, C, n, 0, "box:%dx%dx%d" % (sx, sy, sz))
            add_tri(A, C, D, n, 0, "box:%dx%dx%d" % (sx, sy, sz))
    stats["script_collision"] = {"models": len(extra), "boxes": len(boxes), "tris": len(tris) - n0}
    stats["total_tris"] = len(tris)
    stats["verts"] = len(verts)
    return verts, tris, stats


# ───────────────────────── sky ─────────────────────────

SKY_FACES = (  # GoldSrc order rt bk lf ft up dn: (forward, up) in game axes (rt = +X, ft = +Y as the loader maps them)
    ((1, 0, 0), (0, 0, 1)), ((0, -1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 0, 1)), ((0, 1, 0), (0, 0, 1)),
    ((0, 0, 1), (0, -1, 0)), ((0, 0, -1), (0, 1, 0)))


def sky_faces(md, side, log):
    """Render the skybox xmodel (all LOD0 surfaces, centred on its origin) into 6 faces -> [rgba top row first]."""
    import waw_raster as wr
    name = md.g["skyBoxModel"]
    xm = None
    for tn, obj, _ in md.assets:
        if tn == "XModel" and isinstance(obj, dict) and obj.get("name") == name:
            xm = obj
            break
    if xm is None:
        log(f"  sky: skybox model {name!r} not found")
        return None
    geo = xmodel_lod_geom(md, xm, 0)
    tex = {}
    layers = []
    for mi, vs, ts in geo:
        img, _mode = material_color(mi)
        if img is None:
            continue
        if img not in tex:
            try:
                tex[img] = iwi_level(md.read_image(img), 1024)
            except Exception as e:      # noqa: BLE001
                log(f"  sky: {img}: {e}")
                continue
        tris = [((vs[a][0], vs[b][0], vs[c][0]), (vs[a][1], vs[b][1], vs[c][1])) for a, b, c in ts]
        dist = sum(math.sqrt(_dot(p, p)) for p, _, _ in vs) / max(1, len(vs))
        opaque = min(tex[img][2][3::4]) >= 250
        layers.append((not opaque, -dist, img, tris))
    # opaque backdrop first, then the blended shells far to near (the game draws them as layered shells)
    layers.sort(key=lambda x: (x[0], x[1]))
    faces = []
    for fwd, up in SKY_FACES:
        faces.append(wr.render_sky_face([(img, tris) for _, _, img, tris in layers], tex, fwd, up, side))
    return faces


def sky_section(faces, side):
    row = side * 4
    flipped = [b"".join(bytes(f[(side - 1 - y) * row:(side - y) * row]) for y in range(side)) for f in faces]
    return struct.pack("<2i", side, 0) + b"".join(flipped)


# ───────────────────────── entities ─────────────────────────

def _num(x):
    """Compact number text (1 decimal, no trailing .0)."""
    t = "%.1f" % x
    return t[:-2] if t.endswith(".0") else t


TEAM_KEYS = ("allies", "axis", "attackers", "defenders")


def entity_text(md, script=None, bounds=()):
    """GoldSrc-style entity text (worldspawn first) + [(classname, [(koff, klen, voff, vlen)])].
    With the map script: worldspawn gets codwaw_<game key> (allies, axis, attackers, defenders, *_soldiertype),
    codwaw_fog ("exp|vol start halfway r g b [halfheight base]", inches), codwaw_vision, codwaw_ambient; the
    createSpawnpoint() points follow as entities ("gsvr_script" "createSpawnpoint"). Every brush entity ("model" "*N")
    gets "gsvr_mins" / "gsvr_maxs" = the clipMap cmodel bounds (game units, as stored, 1 decimal). Gametype objectives
    (docs/map_pack.md, converter 2): worldspawn also gets gsvr_allies / gsvr_axis / gsvr_attackers / gsvr_defenders (the map
    script's teams: the parsed script, else md.map_teams); bounds default to md.cmodel_bounds."""
    src = [dict(e) for e in md.ents]
    script = script or {"game": {}, "spawns": [], "fog": None, "vision": None, "ambient": None}
    bounds = bounds or getattr(md, "cmodel_bounds", None) or []
    teams = {k: v for k, v in script["game"].items() if k in TEAM_KEYS} or dict(getattr(md, "map_teams", None) or {})
    for e in src:
        if e.get("classname") == "worldspawn":
            for k, v in sorted(script["game"].items()):
                e["codwaw_" + k] = v
            for k in TEAM_KEYS:
                if k in teams:
                    e["gsvr_" + k] = teams[k]
            f = script.get("fog")
            if f:
                v = [f["start"], f["halfway"]] + list(f["rgb"]) + ([f["halfheight"], f["base"]] if f["kind"] == "vol" else [])
                e["codwaw_fog"] = f["kind"] + " " + " ".join(f"{x:g}" for x in v)
            if script.get("vision"):
                e["codwaw_vision"] = script["vision"]
            if script.get("ambient"):
                e["codwaw_ambient"] = script["ambient"]
            if script.get("compassmaxrange"):
                e["codwaw_compassmaxrange"] = f"{script['compassmaxrange']:g}"
            if script.get("minimap"):
                e["codwaw_minimap"] = script["minimap"]
        m = e.get("model", "")
        if m.startswith("*") and m[1:].isdigit() and int(m[1:]) < len(bounds):
            mn, mx = bounds[int(m[1:])]
            e["gsvr_mins"] = " ".join(_num(x) for x in mn)
            e["gsvr_maxs"] = " ".join(_num(x) for x in mx)
    for cls, o, yaw in script["spawns"]:
        src.append({"classname": cls, "origin": " ".join(f"{x:g}" for x in o), "angles": f"0 {yaw:g} 0",
                    "gsvr_script": "createSpawnpoint"})
    ents = [e for e in src if e.get("classname") == "worldspawn"] + \
           [e for e in src if e.get("classname") != "worldspawn"]
    extra = []
    for e in src:
        if e.get("classname") == "mp_dm_spawn" and e.get("origin"):
            a = {"classname": "info_player_deathmatch", "origin": e["origin"], "gsvr_alias": "mp_dm_spawn"}
            if e.get("angles"):
                a["angles"] = e["angles"]
            extra.append(a)
    parts = []
    table = []
    pos = 0
    for e in ents + extra:
        kvs = []
        chunk = "{\n"
        for k, v in e.items():
            k = k.replace('"', "'")
            v = str(v).replace('"', "'")
            ko = pos + len(chunk.encode("latin-1", "replace")) + 1
            vo = ko + len(k.encode("latin-1", "replace")) + 3
            kvs.append((ko, len(k.encode("latin-1", "replace")), vo, len(v.encode("latin-1", "replace"))))
            chunk += f'"{k}" "{v}"\n'
        chunk += "}\n"
        enc = chunk.encode("latin-1", "replace")
        parts.append(enc)
        pos += len(enc)
        table.append((e.get("classname", ""), kvs))
    return b"".join(parts), table


# ───────────────────────── map script (maps/mp/<map>.gsc, createart/<map>_art.gsc) ─────────────────────────

def rawfiles(md):
    """{name: text} of the rawfiles (gsc / csc / cfg) in the map's own fastfile."""
    out = {}
    for tn, obj, _ in md.assets:
        if tn != "RawFile" or not isinstance(obj, dict):
            continue
        b = obj.get("buffer")
        name = obj.get("name")
        name = name if isinstance(name, str) else wm.kstr(name)
        if isinstance(b, wm.wz.Blob) and b.pos is not None and name:
            out[name] = bytes(md.u[b.pos:b.pos + max(0, obj["len"])]).decode("latin-1")
    return out


def strip_gsc(t):
    t = re.sub(r"/\*.*?\*/", " ", t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)


NUM = r"(-?[0-9]*\.?[0-9]+(?:e-?[0-9]+)?)"
VEC = r"\(\s*" + NUM + r"\s*,\s*" + NUM + r"\s*,\s*" + NUM + r"\s*\)"


def patch_rawfiles(ff, log=print):
    """{name: text} of zone/<lang>/patch_mp.ff next to the map (the game's patch overrides 13 map scripts, e.g. extra
    spawncollision on mp_makin); {} when it is not there."""
    p = os.path.join(os.path.dirname(os.path.abspath(ff)), "patch_mp.ff")
    if not os.path.isfile(p):
        return {}
    try:
        import waw_ff
        _, u = waw_ff.load_zone(p, wm.CACHE)
        w = wm.wz.Walker(u)
        out = {}

        def on(t, obj, at):
            if t == "RawFile" and isinstance(obj, dict):
                b = obj.get("buffer")
                n = obj.get("name")
                n = n if isinstance(n, str) else wm.kstr(n)
                if isinstance(b, wm.wz.Blob) and b.pos is not None and n:
                    out[n] = bytes(u[b.pos:b.pos + max(0, obj["len"])]).decode("latin-1")
        w.walk(on_asset=on)
        return out
    except Exception as e:                                     # noqa: BLE001 - the map script of the map's own zone is used then
        log(f"  patch_mp.ff unreadable ({e}); using the map's own script")
        return {}


def map_script(md, name, log=print):
    raw = rawfiles(md)
    patch = patch_rawfiles(md.ff, log)
    key = f"maps/mp/{name}.gsc"
    s = map_script_from(dict(raw, **{key: patch[key]}) if key in patch else raw, name)
    s["patched"] = key in patch
    return s


def map_script_from(raw, name):
    """What the map's own script sets: team nations (game["allies"] ...), extra spawn points (createSpawnpoint), script
    collision (spawncollision), fog (setExpFog / setVolFog in createart), vision set, ambient. raw = {rawfile: text}."""
    gsc = strip_gsc(raw.get(f"maps/mp/{name}.gsc", ""))
    art = strip_gsc(raw.get(f"maps/mp/createart/{name}_art.gsc", ""))
    amb = strip_gsc(raw.get(f"maps/mp/{name}_amb.gsc", ""))
    out = {"script": f"maps/mp/{name}.gsc" if gsc else None, "game": {}, "spawns": [], "collision": [], "fog": None,
           "vision": None, "ambient": None, "unified_spawning": "level_use_unified_spawning(true)" in gsc.replace(" ", "")}
    for k, v in re.findall(r'game\s*\[\s*"([a-z_]+)"\s*\]\s*=\s*"([^"]*)"', gsc):
        out["game"].setdefault(k, v)
    for cls, x, y, z, yaw in re.findall(r'createSpawnpoint\s*\(\s*"([a-z_]+)"\s*,\s*' + VEC + r"\s*,\s*" + NUM + r"\s*\)", gsc):
        out["spawns"].append((cls, (float(x), float(y), float(z)), float(yaw)))
    for mdl, x, y, z, p, yw, r in re.findall(r'spawncollision\s*\(\s*"([^"]+)"\s*,\s*"[^"]*"\s*,\s*' + VEC + r"\s*,\s*" + VEC + r"\s*\)", gsc):
        out["collision"].append((mdl, (float(x), float(y), float(z)), (float(p), float(yw), float(r))))
    for txt in (art, gsc):                      # createart wins; the map gsc only when it has its own (uncommented) fog
        m = re.search(r"setVolFog\s*\(([^)]*)\)", txt)
        if m and out["fog"] is None:
            v = [float(s) for s in re.findall(NUM, m.group(1))]
            if len(v) >= 7:                    # start, halfway, halfheight, baseheight, r, g, b, (time)
                out["fog"] = {"kind": "vol", "start": v[0], "halfway": v[1], "halfheight": v[2], "base": v[3], "rgb": v[4:7]}
        m = re.search(r"setExpFog\s*\(([^)]*)\)", txt)
        if m and out["fog"] is None:
            v = [float(s) for s in re.findall(NUM, m.group(1))]
            if len(v) >= 5:                    # start, halfway, r, g, b, (time)
                out["fog"] = {"kind": "exp", "start": v[0], "halfway": v[1], "rgb": v[2:5]}
    m = re.search(r'setdvar\s*\(\s*"compassmaxrange"\s*,\s*"?(' + NUM + r')"?\s*\)', gsc, re.I)
    out["compassmaxrange"] = float(m.group(1)) if m else None
    m = re.search(r'setupMiniMap\s*\(\s*"([^"]+)"', gsc)
    out["minimap"] = m.group(1) if m else None
    m = re.search(r'VisionSetNaked\s*\(\s*"([^"]+)"', art + gsc)
    out["vision"] = m.group(1) if m else None
    m = re.search(r'ambientPlay\s*\(\s*"([^"]+)"', amb + gsc)
    out["ambient"] = m.group(1) if m else None
    return out


# ───────────────────────── killstreak data: compass minimap (CMAP) + AI pathnodes (DNAV) ─────────────────────────

def minimap_bounds(corners, northyaw=0.0, aspect=0.0):
    """_compass.gsc setupMiniMap: the two minimap_corner origins (x, y) -> (north-west, south-east) corners for setMiniMap.
    north = (cos northyaw, sin northyaw), west = (-north.y, north.x); scr_requiredMapAspectRatio (aspect) is never set by
    the game (getdvarfloat of an unset dvar = 0: no stretching), kept for completeness."""
    (ax, ay), (bx, by) = corners
    ny = math.radians(northyaw)
    north = (math.cos(ny), math.sin(ny))
    west = (-north[1], north[0])
    d = (bx - ax, by - ay)
    dot = lambda u, v: u[0] * v[0] + u[1] * v[1]           # noqa: E731
    c0, c1 = (ax, ay), (bx, by)
    if dot(d, west) > 0:
        if dot(d, north) > 0:
            nw, se = c1, c0
        else:
            k = dot(d, north)
            nw, se = (c1[0] - north[0] * k, c1[1] - north[1] * k), (c0[0] + north[0] * k, c0[1] + north[1] * k)
    else:
        if dot(d, north) > 0:
            k = dot(d, north)
            nw, se = (c0[0] + north[0] * k, c0[1] + north[1] * k), (c1[0] - north[0] * k, c1[1] - north[1] * k)
        else:
            nw, se = c0, c1
    if aspect > 0:
        dd = (nw[0] - se[0], nw[1] - se[1])
        northp, westp = dot(dd, north), dot(dd, west)
        ratio = westp / northp
        if ratio < aspect:
            inc = aspect / ratio
            add = (west[0] * westp * (inc - 1) * 0.5, west[1] * westp * (inc - 1) * 0.5)
        else:
            inc = ratio / aspect
            add = (north[0] * northp * (inc - 1) * 0.5, north[1] * northp * (inc - 1) * 0.5)
        nw, se = (nw[0] + add[0], nw[1] + add[1]), (se[0] - add[0], se[1] - add[1])
    return nw, se


def cmap_section(md, script, name, log=print):
    """CMAP bytes or None (no / not two minimap_corner entities: setupMiniMap prints an error and sets no minimap)."""
    corners = [wm.vec(e["origin"]) for e in md.ents if e.get("targetname") == "minimap_corner" and e.get("origin")]
    if len(corners) != 2:
        log(f"minimap: {len(corners)} minimap_corner entities - no CMAP")
        return None, {"corners": len(corners)}
    ws = next((e for e in md.ents if e.get("classname") == "worldspawn"), {})
    try:
        northyaw = float(ws.get("northyaw", 0) or 0)
    except ValueError:
        northyaw = 0.0
    nw, se = minimap_bounds([(c[0], c[1]) for c in corners], northyaw)
    mat = (script or {}).get("minimap") or f"compass_map_{name}"
    w = h = 0
    px = b""
    try:
        b = md.read_image(mat) if md.iwd_dir else None
        if b is not None:
            try:
                w, h, px = iwi_level(b, CMAP_MAX_PX)
            except ValueError:                 # UI images carry no mip chain: decode the full image, box filter it down
                _, w, h, px = waw_iwd.decode_iwi(b)
                while max(w, h) > CMAP_MAX_PX and w % 2 == 0 and h % 2 == 0:
                    px = half_rgba(w, h, px)
                    w, h = w // 2, h // 2
            px = bytes(px)
    except Exception as e:                     # noqa: BLE001 - no image = bounds only (the world draws its own map)
        log(f"minimap image {mat}: {e}")
        w = h = 0
        px = b""
    data = struct.pack("<4i8f", CMAP_VERSION, w, h, 0, nw[0], nw[1], se[0], se[1], northyaw, 0.0, 0.0, 0.0) + px
    return data + b"\0" * (-len(data) % 4), {"material": mat, "image": [w, h], "northwest": nw, "southeast": se,
                                                 "northyaw": northyaw, "bytes": len(data)}


def half_rgba(w, h, px):
    out = bytearray((w // 2) * (h // 2) * 4)
    for y in range(h // 2):
        for x in range(w // 2):
            o = 4 * (2 * y * w + 2 * x)
            for c in range(4):
                out[4 * (y * (w // 2) + x) + c] = (px[o + c] + px[o + 4 + c] + px[o + 4 * w + c] + px[o + 4 * w + 4 + c] + 2) // 4
    return out


def game_world_mp(md):
    # SP maps (the zombie maps) carry the same pathnode graph in GameWorldSp
    for tn, obj, _ in md.assets:
        if tn in ("GameWorldMp", "GameWorldSp") and isinstance(obj, dict):
            return obj
    return None


def path_nodes(md):
    """The map's AI pathnodes: [(origin game units, flags, type, fAngle, [linked node indices])]."""
    gw = game_world_mp(md)
    if gw is None:
        return []
    ss = getattr(md.w, "script_strings", []) or []
    name = lambda i: (ss[i] or "") if isinstance(i, int) and 0 < i < len(ss) else ""   # noqa: E731
    out = []
    for n in wm.items(gw["path"]["nodes"]):
        k = n["constant"]
        fl = 0
        nw = name(k["script_noteworthy"])
        if nw:
            fl |= NODE_NOTEWORTHY
        if nw == "spawn":
            fl |= NODE_SPAWN
        if nw == "exit":
            fl |= NODE_EXIT
        if name(k["targetname"]) == "traverse":
            fl |= NODE_TRAVERSE
        links = [r[1] for r in md.arr(k["Links"], "fHbbb3x")] if k["totalLinkCount"] else []
        out.append((tuple(k["vOrigin"]), fl, k["type"], float(k["fAngle"]), links[:k["totalLinkCount"]]))
    return out


def dnav_section(md, log=print):
    nodes = path_nodes(md)
    if not nodes:
        log("pathnodes: none - no DNAV (the game: level.no_pathnodes -> no dogs)")
        return None, {"nodes": 0}
    links = []
    rec = b""
    for o, fl, ty, ang, ls in nodes:
        u = to_unity(o)
        ok = [x for x in ls if 0 <= x < len(nodes)]
        rec += struct.pack("<3f3ifi", u[0], u[1], u[2], fl, len(links), len(ok), ang, ty)
        links += ok
    data = struct.pack("<4i", DNAV_VERSION, len(nodes), len(links), 0) + rec + struct.pack(f"<{len(links)}i", *links)
    st = {"nodes": len(nodes), "links": len(links), "spawn": sum(1 for n in nodes if n[1] & NODE_SPAWN),
          "exit": sum(1 for n in nodes if n[1] & NODE_EXIT), "bytes": len(data)}
    log(f"pathnodes {st['nodes']} ({st['links']} links, {st['spawn']} spawn, {st['exit']} exit) -> DNAV {len(data)} B")
    return data, st


def angles_axis(p, y, r):
    """CoD AnglesToAxis(pitch, yaw, roll) -> [forward, left, up] = the axis[3][3] place() expects (rows = the model's
    x, y, z axes in world space; left = -AngleVectors right)."""
    cp, sp = math.cos(math.radians(p)), math.sin(math.radians(p))
    cy, sy = math.cos(math.radians(y)), math.sin(math.radians(y))
    cr, sr = math.cos(math.radians(r)), math.sin(math.radians(r))
    fwd = (cp * cy, cp * sy, -sp)
    left = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, sr * cp)
    up = (cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp)
    return [list(fwd), list(left), list(up)]


def xmodels_by_name(md):
    out = {}
    for tn, obj, _ in md.assets:
        if tn == "XModel" and isinstance(obj, dict):
            out.setdefault(wm.kstr(obj["name"]) if not isinstance(obj["name"], str) else obj["name"], obj)
    return out


def script_collision(md, script):
    """spawncollision(model, ..., origin, angles) -> [(xmodel, origin, axis)] for collision(); models that are not in the
    fastfile -> a box from the name (see the comment below)."""
    byname = xmodels_by_name(md)
    out, boxes = [], []
    for mdl, o, ang in script["collision"]:
        ax = angles_axis(*ang)
        xm = byname.get(mdl)
        if isinstance(xm, dict) and xm.get("numLods", 0) > 0:
            out.append((xm, o, ax))
            continue
        m = re.search(r"(\d+)x(\d+)x(\d+)", mdl)
        if m:
            a, b, c = (float(v) for v in m.groups())
            # interpretation (the collision xmodels live in common_mp, not in the map's fastfile): geo = x * y * z,
            # wall = length (x) * height (z) * thickness (y); the model origin is the box centre
            boxes.append(((a, c, b) if "_wall_" in mdl else (a, b, c), o, ax))
    return out, boxes


# script_models that are not gametype objects: the gametype scripts delete / move those (HQ radios + war_hq_obj prefabs "pfN_auto1",
# S&D / sab bombs, CTF flags, sab / bombzone supply crates), exploder models swap in when their exploder fires
PROP_SKIP_TARGETNAMES = ("exploder", "hq_hardpoint", "sd_bomb", "sab_bomb")
PROP_MODES = ("tdm", "dm")              # a script_gameobjectname list must name one of these (mp_nachtfeuer's wreck: "tdm twar ctf hq dom dm")


def map_props(md):
    """The map's persistent script_models -> static-model-like dicts {model, xm, origin, axis, scale, prop: targetname} for the
    render (choose_lods / instancing) and prop_collision(). Kept: destructible vehicles (targetname "destructible" + destructibledef:
    _destructible.gsc swaps damaged parts, the car stays), explodable barrels, unnamed props; only xmodels the map zone has (the
    destructible windows of mp_suburban are not in it). Skipped: gametype objects (script_gameobjectname without tdm / dm,
    targetnames of PROP_SKIP_TARGETNAMES, ctf_flag_*, prefab names pfN_auto*)."""
    byname = xmodels_by_name(md)
    out = []
    for e in md.ents:
        if e.get("classname") != "script_model" or "origin" not in e:
            continue
        tn = e.get("targetname") or ""
        if tn in PROP_SKIP_TARGETNAMES or tn.startswith("ctf_flag") or re.match(r"pf\d+_auto\d+$", tn):
            continue
        go = (e.get("script_gameobjectname") or "").split()
        if go and not any(m in go for m in PROP_MODES):
            continue
        xm = byname.get(e.get("model"))
        if not isinstance(xm, dict) or xm.get("numLods", 0) <= 0:
            continue
        try:
            o = tuple(float(v) for v in e["origin"].split())
            ang = tuple(float(v) for v in e.get("angles", "0 0 0").split())
            sc = float(e.get("modelscale", "1") or 1)
        except ValueError:
            continue
        if len(o) != 3 or len(ang) != 3 or sc <= 0:
            continue
        out.append({"model": e["model"], "xm": xm, "origin": o, "axis": angles_axis(*ang), "scale": sc, "prop": tn or "-"})
    return out


def prop_collision(props):
    """[(xmodel, origin, scaled axis)] for collision(extra=...): the props whose xmodel collides with players (solid | playerclip
    contents and a collision LOD, like the static models)."""
    out = []
    for p in props:
        xm = p["xm"]
        if xm.get("contents", 0) & wm.PLAYER_SOLID and xm.get("collLod", -1) >= 0:
            sc = p["scale"]
            out.append((xm, p["origin"], [[v * sc for v in row] for row in p["axis"]]))
    return out


def collision_inputs(md, script):
    """(extra models, boxes, prop count) for collision(): the map script's spawncollision + the map props (one place for build() and
    tools/waw_reach.py)."""
    sc_models, sc_boxes = script_collision(md, script)
    props = prop_collision(map_props(md))
    return sc_models + props, sc_boxes, len(props)


def cmodel_bounds(md):
    try:
        return [(tuple(c["mins"]), tuple(c["maxs"])) for c in wm.items(md.c["cmodels"])]
    except Exception:                                          # noqa: BLE001 - an odd cmodel list only loses the bounds
        return []


# ───────────────────────── static model instancing (SMIN) ─────────────────────────
# One prototype per (xmodel, LOD) with its triangles in model space, one record per placement (3x4 matrix in Unity
# space + the lightmap coordinate below it). The loader expands them into the world mesh (docs/map_pack.md, SMIN).

SMIN_VERSION = 1


def unity_matrix(o, ax, sc):
    """Model-space Unity metres -> world Unity metres: world = M[:, :3] . local + M[:, 3] (3 x 4, row major)."""
    O = to_unity(o)
    cols = []
    for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):                 # unity unit vectors -> game -> placed -> unity
        g = (e[0], e[2], e[1])
        w = place((0.0, 0.0, 0.0), ax, sc, g)
        cols.append((w[0], w[2], w[1]))
    return [[cols[0][r], cols[1][r], cols[2][r], O[r]] for r in range(3)]


def det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def choose_lods(md, smodels, max_tris, budget, log):
    """LOD per xmodel: the finest LOD <= max_tris, then (while the instanced total is above `budget` triangles) the model
    with the most placed triangles steps one LOD coarser. -> ({model name: lod}, total tris, steps)."""
    cnt, xms = {}, {}
    for sm in smodels:
        xm = sm["xm"]
        if isinstance(xm, dict):
            cnt[sm["model"]] = cnt.get(sm["model"], 0) + 1
            xms[sm["model"]] = xm
    lods = {n: pick_lod(md, xm, max_tris) for n, xm in xms.items()}
    tris = {n: [lod_tris(md, xm, k) for k in range(max(1, xm["numLods"]))] for n, xm in xms.items()}
    total = sum(cnt[n] * tris[n][lods[n]] for n in lods)
    steps = 0
    while budget and total > budget:
        cand = [(cnt[n] * tris[n][lods[n]], n) for n in lods if lods[n] + 1 < len(tris[n])
                and tris[n][lods[n] + 1] > 0 and tris[n][lods[n] + 1] < tris[n][lods[n]]]
        if not cand:
            break
        _, n = max(cand)
        total -= cnt[n] * (tris[n][lods[n]] - tris[n][lods[n] + 1])
        lods[n] += 1
        steps += 1
    return lods, total, steps


# ───────────────────────── texture fit ─────────────────────────

def atlas_bytes(AW, AH):
    return sum((AW >> m) * (AH >> m) * 4 for m in range(MIPS))


def halve(w, h, px):
    """2 x 2 box filter -> (w/2, h/2) (sides stay multiples of 8, >= 8)."""
    nw, nh = max(8, w // 2), max(8, h // 2)
    if (nw, nh) == (w, h):
        return w, h, px
    if nw * 2 != w or nh * 2 != h:
        return nw, nh, resize_nearest(w, h, px, nw, nh)
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        r0 = 4 * w * 2 * y
        r1 = r0 + 4 * w
        o = 4 * nw * y
        for x in range(nw):
            a, b = r0 + 8 * x, r1 + 8 * x
            for c in range(4):
                out[o + c] = (px[a + c] + px[a + 4 + c] + px[b + c] + px[b + 4 + c] + 2) >> 2
            o += 4
    return nw, nh, out


def fit_textures(texs, modes, budget, log):
    """Shares identical images (one atlas cell) and halves the largest images until the atlas fits `budget` bytes.
    -> (unique texs, {name: canonical name}, halved names, (AW, AH, pos))."""
    canon, by_hash, uniq = {}, {}, {}
    for n in sorted(texs):
        w, h, px = texs[n]
        k = (w, h, hashlib.sha1(bytes(px)).hexdigest())
        if k in by_hash:
            canon[n] = by_hash[k]
        else:
            by_hash[k] = canon[n] = n
            uniq[n] = texs[n]
    halved = []
    while True:
        AW, AH, pos = pack_atlas(uniq)
        if atlas_bytes(AW, AH) <= budget:
            break
        big = sorted(((w * h, n) for n, (w, h, _) in uniq.items() if w > 8 or h > 8), reverse=True)
        if not big:
            break
        top = big[0][0]
        batch = [n for a, n in big if a == top][:max(1, len(big) // 10)]
        for n in batch:
            w, h, px = uniq[n]
            nw, nh, npx = halve(w, h, px)
            if modes.get(n, "opaque") != "opaque":
                npx[3::4] = bytes(255 if a >= 128 else 0 for a in npx[3::4])
            uniq[n] = (nw, nh, npx)
            halved.append(n)
    if halved:
        log(f"  atlas fit: {len(halved)} halvings ({len(set(halved))} images) for {budget / 1e6:.1f} MB")
    return uniq, canon, halved, (AW, AH, pos)


# ───────────────────────── build ─────────────────────────

def no_lightmap_drawn(mi):
    """Surfaces without a lightmap that are drawn anyway (fallback light): water and plain unlit cards (tree lines)."""
    if mi is None:
        return False
    ts = (mi["techset"] or "").lstrip(",").lower()
    return is_water(mi) or (ts.startswith("wc_unlit") and "add" not in ts and "falloff" not in ts)


def world_surfaces(md):
    out = []
    lo, hi = md.lit
    nsets = lightmap_sets(md)
    skipped = {"sky": 0, "no_lightmap": 0, "not_drawable": 0, "decal": 0, "brushmodel": 0}
    for s in md.surfaces:
        i = s["index"]
        if i in md.sky_surfs:
            skipped["sky"] += 1
            continue
        if i >= md.static_surface_count:
            skipped["brushmodel"] += 1
            continue
        if md.decal[0] <= i < md.decal[1]:
            skipped["decal"] += 1
            continue
        if not lo <= i < hi:
            skipped["not_drawable"] += 1
            continue
        if not 0 <= s["lightmap"] < nsets and not no_lightmap_drawn(md.materials.get(s["mat"])):
            skipped["no_lightmap"] += 1
            continue
        if not drawable(md.materials.get(s["mat"])):
            skipped["not_drawable"] += 1
            continue
        out.append(s)
    return out, skipped


def build(ff, out_path, iwd=wm.IWD_DIR, max_tex=256, lm_size=1024, sky_side=256, smodel_max_tris=6500,
          sec_gain=1.6, sun_gain=0.7, log=print, smodel_budget=SMODEL_BUDGET, max_pack=MAX_PACK, instancing=True, gfx=True, light_grid=True):
    t0 = time.time()
    md = wm.MapData(ff, iwd_dir=iwd if iwd and os.path.isdir(iwd) else None, log=log)
    log(f"map decoded ({time.time() - t0:.1f} s)")
    name = os.path.splitext(os.path.basename(ff))[0]
    stats = {"map": name, "converter": VERSION}
    script = map_script(md, name, log)
    stats["script"] = {"file": script["script"], "patch_mp": script.get("patched", False), "game": script["game"], "extra_spawns": len(script["spawns"]),
                       "script_collision": len(script["collision"]), "fog": script["fog"], "vision": script["vision"],
                       "ambient": script["ambient"], "unified_spawning": script["unified_spawning"]}
    surfs, skipped = world_surfaces(md)
    stats["world_surfaces"] = len(surfs)
    stats["world_surfaces_skipped"] = skipped

    # static models: LOD per xmodel within the triangle budget, prototypes per (model, LOD)
    props = map_props(md)
    smodels = md.smodels + props
    stats["props"] = {}
    for p in props:
        stats["props"][p["model"]] = stats["props"].get(p["model"], 0) + 1
    lods, sm_budget_tris, lod_steps = choose_lods(md, smodels, smodel_max_tris, smodel_budget, log)
    protos, proto_of = [], {}
    inst = []
    smodel_skipped = 0
    for sm in smodels:
        xm = sm["xm"]
        if not isinstance(xm, dict):
            smodel_skipped += 1
            continue
        lod = lods[sm["model"]]
        key = (sm["model"], lod)
        if key not in proto_of:
            geo = [(mi, vs, ts) for mi, vs, ts in xmodel_lod_geom(md, xm, lod) if drawable(mi)]
            proto_of[key] = len(protos)
            protos.append({"key": key, "geo": geo})
        inst.append((sm, proto_of[key]))

    # layered materials: the colour image per triangle (dominant blend layer)
    nsets = lightmap_sets(md)
    alpha_cache = {}
    tri_img = {}                                 # surface index -> [image per triangle] (layered materials only)
    layer_stats = {"layered_tris": 0, "tris_on_layer": 0}
    names = {}
    mat_of = {}                                  # colour image -> first material using it (its normal / specular maps)
    for s in surfs:
        mi = md.materials[s["mat"]]
        img, mode = material_color(mi)
        layers = [x for x in material_layers(mi) if image_alpha(md, x[1], alpha_cache) is not None]   # readable layers only
        if layers:
            dark = dark_layers(md, img, layers, alpha_cache)
            per = [pick_layer(img, layers, [md.verts[v][3] for v in t], alpha_cache, dark) for t in md.surface_tris(s)]
            tri_img[s["index"]] = per
            layer_stats["layered_tris"] += len(per)
            layer_stats["tris_on_layer"] += sum(1 for x in per if x != img)
            for li in set(per) - {img}:
                add_mode(names, li, "opaque")   # a dominant upper layer is drawn as the ground itself
        add_mode(names, img, mode)
        mat_of.setdefault(img, mi)
    for p in protos:
        for mi, _, _ in p["geo"]:
            img, mode = material_color(mi)
            add_mode(names, img, mode)
            mat_of.setdefault(img, mi)
    # zombie maps (nazi_zombie_*): rules, layout, movable pieces + the zombie rig (tools/waw_zombies.py); their images go into the atlas
    zp = waw_zombies.plan(md, ff, name, log) if waw_zombies.is_zombie(md) else None
    if zp:
        for img, (mode, mi) in zp["images"].items():
            names.setdefault(img, mode)
            mat_of.setdefault(img, mi)
    texs, missing = load_textures(md, names, max_tex, log)
    stats["layers"] = layer_stats
    stats["water_surfaces"] = sum(1 for s in surfs if is_water(md.materials[s["mat"]]))
    stats["lightmap_sets"] = nsets
    img_ids = {n: k for k, n in enumerate(sorted(texs))}
    img_list = sorted(texs)

    # render mesh (game units -> Unity on write): world surfaces, then the prototypes (model space) or baked instances
    pos, uv0, uv1, rimg, idx = array.array("f"), array.array("f"), array.array("f"), array.array("i"), array.array("i")
    flips = 0
    vmap = {}

    # lightmap: S x S per set, sets stacked (S x S*nsets); the fallback block (models without a floor, water and unlit
    # surfaces) in the bottom-right corner of the last set
    S = lm_size
    LH = S * nsets
    fb = 4
    fallback_uv = ((S - fb / 2) / S, (LH - fb / 2) / LH)

    def wvert(vi, img, lk, back=False):
        k = (vi, img, lk, back)          # the back side of a two-sided surface gets its own vertices (own normals on load)
        j = vmap.get(k)
        if j is None:
            j = vmap[k] = len(pos) // 3
            p, uv, lmuv, _col, _n = md.verts[vi]
            pos.extend(to_unity(p))
            uv0.extend(uv)
            uv1.extend(lm_stack(lmuv, lk, nsets) if 0 <= lk < nsets else fallback_uv)
            rimg.append(img_ids[img])
        return j

    two_sided_tris = 0
    for s in surfs:
        mi = md.materials[s["mat"]]
        img, _ = material_color(mi)
        both = two_sided(mi)
        per = tri_img.get(s["index"])
        lk = s["lightmap"]
        for ti, (a, b, c) in enumerate(md.surface_tris(s)):
            ti_img = per[ti] if per else img
            A, B, C = md.verts[a][0], md.verts[b][0], md.verts[c][0]
            g = _cross(_sub(to_unity(B), to_unity(A)), _sub(to_unity(C), to_unity(A)))
            nn = to_unity(md.verts[a][4])
            if _dot(g, nn) < 0:          # Unity front face: (b - a) x (c - a) along the normal
                b, c = c, b
                flips += 1
            idx.extend((wvert(a, ti_img, lk), wvert(b, ti_img, lk), wvert(c, ti_img, lk)))
            if both:
                idx.extend((wvert(a, ti_img, lk, True), wvert(c, ti_img, lk, True), wvert(b, ti_img, lk, True)))
                two_sided_tris += 1
    world_tris = len(idx) // 3
    stats["world_tris"] = world_tris
    stats["world_tris_flipped_to_unity_winding"] = flips
    stats["world_tris_two_sided"] = two_sided_tris
    log(f"world mesh {len(pos) // 3} verts {world_tris} tris ({time.time() - t0:.1f} s)")

    lm = bytearray()
    for k in range(nsets):
        part, cov = bake_lightmap(md, surfs, S, sec_gain, sun_gain, k)
        lm += part
    used = any(cov[y * S + x] for y in range(S - fb, S) for x in range(S - fb, S))       # cov of the last set
    if used:
        log("  WARNING lightmap fallback corner is used by the map's own lightmap")
    for y in range(LH - fb, LH):
        for x in range(S - fb, S):
            lm[4 * (y * S + x):4 * (y * S + x) + 4] = bytes((110, 110, 115, 255))
    stats["lightmap"] = [S, LH, nsets]
    log(f"lightmap baked ({time.time() - t0:.1f} s)")

    # light grid (v10): the CLGR section for the dynamic models + the light of static models without a floor texel
    lgrid, clgr, stats["light_grid"] = light_grid_section(md, log) if light_grid else (None, None, {"off": True})
    gtex = GridTexels(lgrid, lm, S, LH, fb, md.g["sunLight"], sun_gain) if lgrid is not None and not used else None

    # static models
    ff_ = FloorFinder(md, surfs, nsets)
    no_floor = 0
    lod_hist = {}
    records = []                                   # (proto, 3x4 matrix, lm u, v) per instanced placement
    baked = 0
    sm_tris = 0
    sm_tris_baked = 0
    WV = WI = 0

    def emit_geo(geo, P, N, lmuv):
        start_i = len(idx)
        for mi, vs, ts in geo:
            img, _ = material_color(mi)
            Pv = [P(p) for p, _, _ in vs]
            Nv = [N(n) for _, _, n in vs]
            ii = img_ids[img]
            tris = []
            for a, b, c in ts:
                g = _cross(_sub(Pv[b], Pv[a]), _sub(Pv[c], Pv[a]))
                nn = (Nv[a][0] + Nv[b][0] + Nv[c][0], Nv[a][1] + Nv[b][1] + Nv[c][1], Nv[a][2] + Nv[b][2] + Nv[c][2])
                if _dot(g, nn) < 0:
                    b, c = c, b
                tris.append((a, b, c))
            for side in ((0, 1) if two_sided(mi) else (0,)):     # side 1: the reversed copy on its own vertices
                base = len(pos) // 3
                for k, (p, uv, n) in enumerate(vs):
                    pos.extend(Pv[k])
                    uv0.extend(uv)
                    uv1.extend(lmuv)
                    rimg.append(~ii)             # static model vertex, both sides + SMIN prototypes (waw_gfx.vertex_rects: rect h < 0 with gfx)
                for a, b, c in tris:
                    idx.extend((a + base, b + base, c + base) if side == 0 else (a + base, c + base, b + base))
        return (len(idx) - start_i) // 3

    # baked placements first (inside the world range): mirrored / degenerate transforms, or instancing off
    placed = []
    for sm, pi in inst:
        o, ax, sc = sm["origin"], sm["axis"], sm["scale"]
        lmuv = ff_.lmap_below(o)
        if lmuv is None and gtex is not None:
            lmuv = gtex.uv_at(o)                   # v10: no floor below -> the map's light grid at the model (WaW lights it from there)
        if lmuv is None:
            lmuv = fallback_uv
            no_floor += 1
        lod_hist[sm["model"]] = protos[pi]["key"][1]
        M = unity_matrix(o, ax, sc)
        if instancing and det3(M) > 1e-9:
            placed.append((pi, M, lmuv))
            continue
        t = emit_geo(protos[pi]["geo"], lambda p, o=o, ax=ax, sc=sc: to_unity(place(o, ax, sc, p)),
                     lambda n, ax=ax: to_unity(rot(ax, n)), lmuv)
        baked += 1
        sm_tris += t
        sm_tris_baked += t
    WV, WI = len(pos) // 3, len(idx)
    # prototypes (model space, Unity metres; indices relative to the prototype's first vertex)
    ptab = []
    used_protos = sorted(set(pi for pi, _, _ in placed))
    remap = {}
    for pi in used_protos:
        fv, fi = len(pos) // 3, len(idx)
        emit_geo(protos[pi]["geo"], lambda p: to_unity(p), lambda n: to_unity(n), (0.0, 0.0))
        vc, ic = len(pos) // 3 - fv, len(idx) - fi
        if vc == 0 or ic == 0:                   # nothing drawable in this LOD (tool / shadow materials only)
            del pos[3 * fv:], uv0[2 * fv:], uv1[2 * fv:], rimg[fv:], idx[fi:]
            continue
        for k in range(fi, fi + ic):
            idx[k] -= fv
        remap[pi] = len(ptab)
        ptab.append((fv, vc, fi, ic))
    empty = sum(1 for pi, _, _ in placed if pi not in remap)
    placed = [x for x in placed if x[0] in remap]
    smin_v = smin_i = 0
    for pi, M, lmuv in placed:
        smin_v += ptab[remap[pi]][1]
        smin_i += ptab[remap[pi]][3]
    sm_tris += smin_i // 3
    V_stored, I_stored = len(pos) // 3, len(idx)
    V_exp, I_exp = WV + smin_v, WI + smin_i
    stats["static_models"] = {"instances": len(inst), "skipped": smodel_skipped, "tris": sm_tris,
                              "no_floor_light": no_floor, "grid_light": gtex.used if gtex else 0, "lod_used": lod_hist, "lod_budget": smodel_budget,
                              "lod_steps": lod_steps, "baked": baked, "baked_tris": sm_tris_baked,
                              "instanced": len(placed), "prototypes": len(ptab), "nothing_drawable": empty,
                              "prototype_tris": sum(p[3] for p in ptab) // 3, "instanced_tris": smin_i // 3}
    log(f"static models {len(inst)} placements: {len(placed)} instanced from {len(ptab)} prototypes "
        f"({smin_i // 3} tris expanded, {sum(p[3] for p in ptab) // 3} stored), {baked} baked ({time.time() - t0:.1f} s)")

    # collision (+ the map script's spawncollision models + the map props)
    sc_models, sc_boxes, n_prop_coll = collision_inputs(md, script)
    ccls = []
    cverts, ctris, cstats = collision(md, log, extra=sc_models, boxes=sc_boxes, cls=ccls)
    cstats["props_colliding"] = n_prop_coll
    cstats["tris_movement_only"] = sum(1 for c in ccls if not c & wm.CLS_SHOT)       # v13 CCLS: player clip the bullets fly through
    stats["collision"] = cstats
    log(f"collision {cstats['total_tris']} tris {cstats['verts']} verts ({time.time() - t0:.1f} s)")

    # sky
    faces = sky_faces(md, sky_side, log) if sky_side else None
    stats["sky"] = {"model": md.g["skyBoxModel"], "side": sky_side if faces else 0}

    # entities (+ script spawns, team nations, fog, brush model bounds)
    etext, etable = entity_text(md, script, cmodel_bounds(md))
    classes = {}
    for cn, _ in etable:
        classes[cn] = classes.get(cn, 0) + 1
    stats["entities"] = {"count": len(etable), "bytes": len(etext),
                         "spawns": {k: v for k, v in classes.items() if "spawn" in k or k.startswith("info_player")},
                         "objectives": objective_counts(etext)}

    # killstreak data: the compass minimap + the AI pathnodes (dogs)
    cmap, stats["minimap"] = cmap_section(md, script, name, log)
    dnav, stats["pathnodes"] = dnav_section(md, log)

    # atlas: fit into what is left of the pack budget
    E = len(etext)
    fixed = HEADER + V_stored * 44 + I_stored * 4 + S * LH * 4 + E + 4 + 16 * 12 + len(ctris) * 14 + len(cverts) * 12 + \
        (6 * sky_side * sky_side * 4 + 8 if faces else 0) + len(etable) * 16 + 16 * sum(len(kv) for _, kv in etable) + \
        32 + 16 * len(ptab) + 60 * len(placed) + 8192 + len(cmap or b"") + len(dnav or b"") + len(clgr or b"") + 32 + (zp["est_bytes"] if zp else 0)
    # gfx: the detail atlas (CDET, half resolution, 3 mips) costs about a fifth of the colour atlas: fit both
    budget = max_pack - fixed - (4096 if gfx else 0)
    uniq, canon, halved, (AW, AH, apos) = fit_textures(texs, names, int(budget * 0.8) if gfx else budget, log)
    levels = build_atlas(uniq, AW, AH, apos, cut=[n for n in uniq if names.get(n, "opaque") != "opaque"])
    gfx_secs = []
    if gfx:
        cells, n_nrm, n_spec = waw_gfx.detail_cells(md, mat_of, {n: (w, h) for n, (w, h, _) in uniq.items()}, iwi_level,
                                                    resize_nearest, log)
        dlev = waw_gfx.build_detail_atlas(cells, AW, AH, apos)
        vname, vis = waw_gfx.map_vision(ff, name, log)
        gsc = rawfiles(md).get(f"maps/mp/{name}.gsc", "")
        sun = md.g["sunLight"]
        gp = waw_gfx.gfx_params(sun["dir"], sun["color"], sun_gain, script["fog"], vis, waw_gfx.spec_scale(gsc))
        gfx_secs = [(b"CDET", waw_gfx.cdet_section(dlev, AW, AH, n_nrm, n_spec), 1), (b"CGFX", waw_gfx.cgfx_section(gp, model_flag=True), 1)]
        stats["gfx"] = {"detail_atlas": [AW // 2, AH // 2, waw_gfx.CDET_MIPS], "detail_bytes": sum(len(x) for x in dlev),
                        "normal_maps": n_nrm, "specular_maps": n_spec, "vision": vname,
                        "film": {k: round(gp[i], 4) for i, k in enumerate(waw_gfx.CGFX_FIELDS) if k.startswith("film")},
                        "fog": {k: round(gp[i], 4) for i, k in enumerate(waw_gfx.CGFX_FIELDS) if k.startswith("fog")},
                        "spec_scale": gp[6], "sun": [round(x, 4) for x in gp[0:6]]}
        log(f"gfx: detail atlas {AW // 2}x{AH // 2} ({stats['gfx']['detail_bytes'] / 1e6:.1f} MB), {n_nrm} normal / "
            f"{n_spec} specular maps, vision {vname}, fog {script['fog'] and script['fog']['kind']} ({time.time() - t0:.1f} s)")
    stats["textures"] = {"count": len(texs), "unique": len(uniq), "shared": len(texs) - len(uniq),
                         "halved": len(set(halved)), "missing": [n for n, _ in missing], "atlas": [AW, AH, MIPS],
                         "atlas_bytes": sum(len(x) for x in levels), "max_tex": max_tex,
                         "alpha_test": sum(1 for m in names.values() if m != "opaque")}
    log(f"atlas {AW}x{AH} from {len(uniq)} images ({len(texs) - len(uniq)} shared, {len(set(halved))} halved) "
        f"({time.time() - t0:.1f} s)")
    rects = []
    for n in img_list:
        x, y, w, h = apos[canon[n]]
        rects.append((x / AW, y / AH, w / AW, h / AH))
    rect = waw_gfx.vertex_rects(rects, rimg, gfx)
    zsecs = []
    if zp:
        zsecs, stats["zombies"] = waw_zombies.sections(zp, lambda img: rects[img_ids[img]] if img in img_ids else None,
                                                     ff_.lmap_below, fallback_uv)
        log(f"zombie sections: " + ", ".join(f"{t.decode()} {len(d) / 1e6:.2f} MB" for t, d, _ in zsecs))

    # ── write ──
    core = [pos.tobytes(), uv0.tobytes(), uv1.tobytes(), rect.tobytes(), idx.tobytes()] + [bytes(x) for x in levels] + \
           [bytes(lm), etext + b"\0" * (-E % 4)]
    dir_off = HEADER + sum(len(x) for x in core)
    secs = []
    # MODL: world record (24 x 4 bytes) = the stored world range; SMIN expands it on load
    mins = [min(pos[k:3 * WV:3]) / INCH for k in range(3)]
    maxs = [max(pos[k:3 * WV:3]) / INCH for k in range(3)]
    for pi, M, _ in placed:                        # bounds of the expanded mesh: the prototype box corners placed
        fv, vc, _, _ = ptab[remap[pi]]
        pb = proto_box(pos, fv, vc)
        for cx in (pb[0], pb[3]):
            for cy in (pb[1], pb[4]):
                for cz in (pb[2], pb[5]):
                    w = [M[r][0] * cx + M[r][1] * cy + M[r][2] * cz + M[r][3] for r in range(3)]
                    for k in range(3):
                        mins[k] = min(mins[k], w[k] / INCH)
                        maxs[k] = max(maxs[k], w[k] / INCH)
    gmins = (mins[0], mins[2], mins[1])
    gmaxs = (maxs[0], maxs[2], maxs[1])
    modl = struct.pack("<14i9fi", 0, 0, 0, WV, 0, 0, WI, 0, 0, 1, -1, -1, -1, -1, 0.0, 0.0, 0.0, *gmins, *gmaxs, 0)
    secs.append((b"MODL", modl, 1))
    secs.append((b"PLAN", b"", 0))
    secs.append((b"HNOD", b"", 0))
    ents = b"".join(struct.pack("<4i", sum(len(t[1]) for t in etable[:k]), len(kv), 0 if k == 0 else -1, 0)
                    for k, (_, kv) in enumerate(etable))
    secs.append((b"ENTS", ents, len(etable)))
    ekvs = b"".join(struct.pack("<4i", *x) for _, kv in etable for x in kv)
    secs.append((b"EKVS", ekvs, sum(len(kv) for _, kv in etable)))
    cp = array.array("f")
    for p in cverts:
        cp.extend(to_unity(p))
    ci = array.array("i")
    for a, b, c, _st in ctris:
        ci.extend((a, c, b))          # outward in game axes -> (a, c, b) is outward after the mirroring y/z swap
    secs.append((b"CLIP", cp.tobytes() + ci.tobytes(), len(ctris)))
    cs = bytes(t[3] for t in ctris)
    secs.append((b"CSRF", cs + b"\0" * (-len(cs) % 4), len(ctris)))
    cc = bytes(ccls)
    secs.append((b"CCLS", cc + b"\0" * (-len(cc) % 4), len(ctris)))
    if faces:
        secs.append((b"SKY6", sky_section(faces, sky_side), 6))
    if cmap:
        secs.append((b"CMAP", cmap, 1))
    if dnav:
        secs.append((b"DNAV", dnav, stats["pathnodes"]["nodes"]))
    if clgr:
        secs.append((b"CLGR", clgr, stats["light_grid"]["entries"]))
    if placed:
        smin = struct.pack("<8i", SMIN_VERSION, len(ptab), len(placed), V_exp, I_exp, WV, WI, 0)
        smin += b"".join(struct.pack("<4i", *p) for p in ptab)
        smin += b"".join(struct.pack("<i14f", remap[pi], *(M[0] + M[1] + M[2]), lmuv[0], lmuv[1]) for pi, M, lmuv in placed)
        secs.append((b"SMIN", smin, len(placed)))
    secs += gfx_secs
    secs += zsecs
    stats["counts"] = {"V": V_exp, "I": I_exp, "tris": I_exp // 3, "world_tris": world_tris, "static_model_tris": sm_tris,
                       "clip_tris": len(ctris), "clip_verts": len(cverts), "V_stored": V_stored, "I_stored": I_stored}
    info = json.dumps({k: v for k, v in stats.items() if k != "static_models"} |
                      {"static_models": {k: v for k, v in stats["static_models"].items() if k != "lod_used"}},
                      sort_keys=True).encode()
    secs.append((b"CODI", info + b" " * (-len(info) % 4), 1))
    off = dir_off + 4 + 16 * len(secs)
    dirb = struct.pack("<i", len(secs))
    for tag, data, cnt in secs:
        assert len(data) % 4 == 0, tag
        dirb += struct.pack("<4s3i", tag, off, len(data), cnt)
        off += len(data)
    header = struct.pack("<4s15i", b"GSV3", HEADER, V_stored, I_stored, 0, AW, AH, MIPS, S, LH, E, 1, len(uniq), WV, WI,
                         dir_off)
    assert len(header) == HEADER
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(header)
        for x in core:
            f.write(x)
        f.write(dirb)
        for _, data, _ in secs:
            f.write(data)
    os.replace(tmp, out_path)
    size = os.path.getsize(out_path)
    stats["size"] = size
    stats["texture_memory_mb"] = texture_memory(AW, AH, S, sky_side if faces else 0, gfx, LH)
    stats["size_parts"] = {"vertices": V_stored * 44, "indices": I_stored * 4, "atlas": sum(len(x) for x in levels),
                           "lightmap": len(lm), "entities": E, **{t.decode(): len(d) for t, d, _ in secs}}
    stats["runtime_ram_estimate"] = runtime_ram(stats)
    stats["seconds"] = round(time.time() - t0, 1)
    if size > max_pack:
        log(f"WARNING pack {size} B > VRChat limit {max_pack}")
    log(f"wrote {out_path}: {size / 1e6:.1f} MB ({stats['seconds']} s)")
    return stats


def light_grid_section(md, log=print):
    """(LightGrid or None, CLGR bytes or None, stats). None without a usable light grid: the world keeps its constant model
    lighting. The ambient gain is calibrated against the map's own secondary lightmap (waw_lightgrid.calibrate), clamped to
    GAIN_RANGE, and stored on the grid (grid.gain) for GridTexels."""
    try:
        grid = waw_lightgrid.LightGrid(md)
        if grid.decoded_entries != len(grid.entries):
            log(f"  light grid: {grid.decoded_entries} decoded / {len(grid.entries)} entries - left out")
            return None, None, {"error": "row decode mismatch"}
        gain, n = waw_lightgrid.calibrate(md, grid) if lightmap_sets(md) else (waw_lightgrid.AMBIENT_GAIN, 0)
        if n < 100:
            gain = waw_lightgrid.AMBIENT_GAIN
        lo, hi = waw_lightgrid.GAIN_RANGE
        grid.gain = min(hi, max(lo, gain))
        data, st = waw_lightgrid.clgr_section(grid, grid.gain)
        st["calibration"] = [round(gain, 4), n]
    except (KeyError, IndexError, ValueError, TypeError, struct.error) as e:
        log(f"  light grid: {e!r} - left out")
        return None, None, {"error": repr(e)}
    if data:
        log(f"light grid: {st['entries']} cells in {st['pages']} pages, z step {st['z_step']:.0f}, gain {st['gain']} "
            f"({len(data) / 1e3:.0f} kB)")
    return grid, data, st


class GridTexels:
    """v10: static models without a floor texel (FloorFinder found nothing below: roofs, floating set dressing) were lit by the
    constant fallback block; now they take the map's light grid at their origin, baked like the lightmap (ambient + sun visibility x
    sun colour x up.sun x sun_gain, alpha = sun visibility) into the 12 outer texels of the fallback block (the 4 middle ones stay the
    fallback: fallback_uv samples between them). Lights are binned (rgb / 12, visibility / 64); more than 12 bins share the nearest."""
    RING = [(x, y) for y in range(4) for x in range(4) if not (1 <= x <= 2 and 1 <= y <= 2)]

    def __init__(self, grid, lm, S, LH, fb, sun, sun_gain):
        self.grid, self.lm, self.S, self.LH, self.fb = grid, lm, S, LH, fb
        sd = _norm(sun["dir"])
        self.sun = [c * sun_gain * max(0.0, sd[2]) for c in sun["color"]]
        self.slots = {}
        self.vals = []
        self.used = 0

    def light_at(self, o):
        """(rgb bytes, alpha byte) of the grid at game position o (nearest stored column within 3 cells), or None."""
        g = self.grid
        cx, cy, cz = g.cell_of((o[0], o[1], o[2] + 16.0))
        for r in range(4):
            best = None
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    col = g.columns.get((cx + dx, cy + dy))
                    if col is not None and (best is None or dx * dx + dy * dy < best[0]):
                        best = (dx * dx + dy * dy, col)
            if best:
                z0, zn, first = best[1]
                amb, vis = g.entry_light(first + min(max(cz - z0, 0), zn - 1), getattr(g, "gain", waw_lightgrid.AMBIENT_GAIN))
                rgb = tuple(min(255, int((amb[k] + vis * self.sun[k]) * 128.0 + 0.5)) for k in range(3))
                return rgb, min(255, int(vis * 255.0 + 0.5))
        return None

    def uv_at(self, o):
        v = self.light_at(o)
        if v is None:
            return None
        rgb, a = v
        key = (rgb[0] // 12, rgb[1] // 12, rgb[2] // 12, a // 64)
        k = self.slots.get(key)
        if k is None:
            if len(self.vals) < len(self.RING):
                k = self.slots[key] = len(self.vals)
                self.vals.append(rgb + (a,))
                x, y = self.RING[k]
                o4 = 4 * ((self.LH - self.fb + y) * self.S + self.S - self.fb + x)
                self.lm[o4:o4 + 4] = bytes(rgb + (a,))
            else:
                k = min(range(len(self.vals)), key=lambda i: sum((self.vals[i][c] - (rgb + (a,))[c]) ** 2 for c in range(4)))
        self.used += 1
        x, y = self.RING[k]
        return ((self.S - self.fb + x + 0.5) / self.S, (self.LH - self.fb + y + 0.5) / self.LH)


def proto_box(pos, fv, vc):
    xs, ys, zs = pos[3 * fv:3 * (fv + vc):3], pos[3 * fv + 1:3 * (fv + vc):3], pos[3 * fv + 2:3 * (fv + vc):3]
    if not vc:
        return (0.0,) * 6
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


OBJECTIVES = ("ctf_flag_allies", "ctf_flag_axis", "ctf_flag_pickup_trig", "ctf_flag_zone_trig", "bombzone",
              "sd_bomb_pickup_trig", "sd_bomb", "bombtrigger")


def objective_counts(etext):
    t = etext.decode("latin-1")
    out = {}
    for n in OBJECTIVES:
        c = t.count(f'"targetname" "{n}"')
        if c:
            out[n] = c
    return out


def texture_memory(AW, AH, S, sky_side, gfx, LH=None):
    """GPU texture memory of the map in Unity (RGBA32, uncompressed: Udon cannot compress at runtime), MB."""
    atlas = atlas_bytes(AW, AH)
    det = waw_gfx.detail_bytes(AW, AH) if gfx else 0
    lm = S * (LH or S) * 4
    sky = 6 * sky_side * sky_side * 4
    return {"atlas": round(atlas / 1e6, 1), "detail": round(det / 1e6, 1), "lightmap": round(lm / 1e6, 1),
            "sky": round(sky / 1e6, 1), "total": round((atlas + det + lm + sky) / 1e6, 1)}


def runtime_ram(st):
    """Rough Unity-side bytes while/after loading (pack byte[] + decoded arrays + mesh + textures + colliders)."""
    c = st["counts"]
    V, I = c["V"], c["I"]
    atlas = st["size_parts"]["atlas"] + st["size_parts"].get("CDET", 0)
    lm = st["size_parts"]["lightmap"]
    arrays = V * (12 + 8 + 8 + 16) + I * 4                     # Vector3/2/2/4 + int[] copies of the pack data
    mesh = V * (12 + 8 + 8 + 16) + I * 4                       # Unity mesh CPU copy (GPU similar)
    col = c["clip_verts"] * 12 + c["clip_tris"] * 12
    col_cooked = c["clip_tris"] * 3 * 12 * 2                   # PhysX cooked meshes, rough
    peak = st["size"] + arrays + mesh + atlas + lm + col + col_cooked
    steady = mesh + atlas + lm + col_cooked
    return {"peak_load_mb": round(peak / 1e6, 1), "steady_mb": round(steady / 1e6, 1),
            "note": "peak = pack byte[] + decoded arrays + mesh + textures + colliders; steady = after the pack byte[] "
                    "and decode arrays are released"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ff")
    ap.add_argument("out")
    ap.add_argument("--iwd", default=wm.IWD_DIR)
    ap.add_argument("--max-tex", type=int, default=256)
    ap.add_argument("--lm-size", type=int, default=1024)
    ap.add_argument("--sky", type=int, default=256)
    ap.add_argument("--smodel-max-tris", type=int, default=6500)
    ap.add_argument("--sec-gain", type=float, default=1.6)
    ap.add_argument("--sun-gain", type=float, default=0.7)
    ap.add_argument("--smodel-budget", type=int, default=SMODEL_BUDGET)
    ap.add_argument("--max-pack", type=int, default=MAX_PACK)
    ap.add_argument("--no-instancing", action="store_true")
    ap.add_argument("--no-gfx", action="store_true", help="no CDET / CGFX sections (colour atlas + lightmap only)")
    ap.add_argument("--no-light-grid", action="store_true", help="no CLGR section (constant dynamic model lighting)")
    ap.add_argument("--json")
    a = ap.parse_args()
    st = build(a.ff, a.out, a.iwd, a.max_tex, a.lm_size, a.sky, a.smodel_max_tris, a.sec_gain, a.sun_gain,
               smodel_budget=a.smodel_budget, max_pack=a.max_pack, instancing=not a.no_instancing, gfx=not a.no_gfx,
               light_grid=not a.no_light_grid)
    js = a.json or os.path.splitext(a.out)[0] + ".json"
    with open(js, "w") as f:
        json.dump(st, f, indent=1, sort_keys=True)
    print(json.dumps({k: st.get(k) for k in ("size", "counts", "textures", "collision", "runtime_ram_estimate", "sky", "gfx",
                                            "texture_memory_mb")},
                     indent=1))


if __name__ == "__main__":
    main()
