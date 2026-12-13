#!/usr/bin/env python3
"""NFSU2 -> GSN1 pack for the GSVR NFS world (VRChat), built from the player's OWN NFSU2 install. Python 3 stdlib only (the frozen companion has no
Pillow / pypy; pypy3 is faster). BYOG: nothing from the game is in any repo; the pack goes where --out says (the companion cache).
Vendored into the goldsrc repo as tools/nfsu2_pack.py with its readers (tools/nfsu2_sync.sh + tools/nfsu2_SOURCE.txt).

  nfsu2_pack.py build car 350z   --game-root <install> --out pack.gsn [--paint 200,20,30]
  nfsu2_pack.py build room crib01 --game-root <install> --out pack.gsn [--max-px 256]
  nfsu2_pack.py build track c4301 --game-root <install> --out pack.gsn [--max-px 256] [--margin 80]
  nfsu2_pack.py build tune 350z  --game-root <install> --out pack.gsn      garage options of the car: rims, spoilers, neon (kind 4, docs/tuning.md)
  nfsu2_pack.py build city a      --game-root <install> --out city.gsc      open city index (GSC1: road graph, streaming tiles, traffic routes; docs/city.md)
  nfsu2_pack.py build tile a17    --game-root <install> --out tile.gsn      streaming tile 17 of the city plan (GSN1 kind 3, one shared city frame)
  nfsu2_pack.py build tile a17 ... --record-recipe tile.grc                  T2: record the analysis decisions into a GRC1 recipe (track / tile)
  nfsu2_pack.py build events all  --game-root <install> --out events.json    event catalogue (JSON: kind, name, laps, route, grid, barriers, outline)
  nfsu2_pack.py check pack.gsn [--json]      validate + summary (exit 1 on error)
  nfsu2_pack.py --version
  nfsu2_pack.py index --game-root <install>   # geometry IDs + original-data car capabilities
Progress: '@plan' / '@progress <stage> <done> <total>' lines (same protocol as the companion's buildprog).

── GSN1 layout ── little endian, every section 4-byte aligned
 header 32 B: char[4] "GSN1", i32 version (1), i32 kind (1 car, 2 room, 3 track), i32 N sections, i32 dirOffset (32), i32 flags 0, i32 0, i32 0
 directory at dirOffset: N x {char[4] tag, i32 byteOffset, i32 byteSize, i32 count}; unknown tags are skipped by the loader.
 NAME  utf-8 "<spec>\n<display name>"                                   count = bytes
 MESH  M x 12 x 4 B: i0 firstVertex i1 vertexCount i2 firstIndex i3 indexCount i4 role i5 flags f6..f8 origin (Unity, metres) i9 tag i10 i11 = 0
       roles: 0 car body (opaque, vertex colour, paint where rect.x < 0), 1 car glass (vertex RGBA blended), 2 car wheel (hub-local, tag = wheel 0 FL 1 FR 2 RL 3 RR),
              3 world opaque (atlas + prelight vertex colour, alpha test), 4 turntable (room DISC01, same material as 3), 5 collision (no render: ground + walls)
       indices are relative to firstVertex (block copy into the mesh), vertices are mesh-local (origin added by the loader for roles 2/4).
 VPOS  V x f32 3 (Unity: x right, y up, z forward; NFS (x fwd, y left, z up) -> (-y, z, x), a reflection: triangle winding is reversed)
 VUV0  V x f32 2 (texture tiles; the shader takes frac())      VREC V x f32 4 atlas rect (x, y, w, h) of the vertex's texture, 0 = untextured, x = -1 = car paint
 VCOL  V x u8 4 RGBA (prelight / material colour; car glass alpha)   VNRM V x f32 3 (car only)     IDX  I x i32
 ATLS  i32 w, h, mips, then RGBA32 mip levels (row 0 = v 0 = the first image row; NFS uv are D3D style so no flip)   count = mips
 ATLB  nfsu2pack-10, tracks: same header, DXT5 (BC3) mip levels instead of RGBA32 (block row 0 = v 0, 16 B per 4 x 4 block; 1 B / texel = 4x the texels in the same bytes);
       a pack carries ATLB or ATLS, the loader prefers ATLB. Event tracks keep the game's own texture sizes (<= 1024), 8 px wrap gutter, 6 mips.
 VFLG  V x u8 4 (optional, nfsu2pack-2): [0] class. World: 0 opaque, 1 cut-out, 2 alpha = reflection mask (worldreflect.efx: rgb = 2 tex vcol + reflection x tex.a x vcol.a),
       3 additive (TextureInfo AlphaBlendType 2: neon, flares, lit windows), 4 alpha blend (AlphaBlendType 1), 5 sky. Car: 0 solid, 1 paint, 2 headlight, 3 brake light,
       4 chrome / metal, 5 glass, 6 tyre, 7 decal, 8 window glass. [1] reserved, [2] reserved, [3] reserved. World atlas alpha: class 1 = 0 / 255, class 2 = 128 + mask / 2 (an old loader's cut-off
       at 0.5 keeps it), classes 3 / 4 = raw alpha, else 255.
 XMSH  extra MESH records (same 12-field layout, same vertex / index arrays; old loaders skip the tag): roles 6 world additive, 7 world alpha blend, 8 sky
       (vertices relative to the dome centre = record origin, NFS SKYDOME with the night textures SKY_NIGHT_A / _CAP; the world draws it camera-centred)
 HUDA  car only (optional): HUD atlas from GLOBAL InGameRace / InGameCommon / HUD_CustomTextures_00: i32 w, h, then RGBA32 (1 mip)
 HUDR  car only: HUD rects, n x {char[24] name, f32 x, y, w, h (normalised, row 0 = v 0)}      count = n
 MAPT  track only (optional): minimap TRACKMAP<event>.BIN: i32 w, h, then RGBA32 (1 mip, opaque), then f32 8: u = m0 x + m1 z + m2, v = m3 x + m4 z + m5 (Unity
       track-local x / z -> normalised map uv, v 0 = image row 0; fitted: the lap path onto the map's bright route pixels), m6 = fit score (0..1), m7 = 0
 XMS2  (nfsu2pack-3, docs/look2.md) more extra MESH records (nfsu2pack-2 loaders skip the tag): 9 far ring opaque (the game's LOD Z models of the
       buildings 80-700 m from the lap path), 10 far ring additive, 11 direction-aid marker MARKER_DIRECTION_AID (model local, NFS axes converted)
 RSPN  track only (nfsu2pack-3): respawn grid, n x f32 5 {s along PATH (every RSPN_STEP m from 0), x, y, z (Unity, recentred, on flat road clear of
       medians / walls), yaw (Unity)}                                                                                     count = n
 PNTL  car only (nfsu2pack-3): the game's body paint table, n x 32 B {char[24] name, u8 r, g, b, type (0 gloss 1 metal 2 pearl 3 other), u8 r2, g2,
       b2 (2nd colour), u8 flags (bit 0 has 2nd colour, bit 1 = the car's default paint (preset ride), bits 4-5 upgrade level)}   count = n
 GRID / RACE / RSPD  track only (lane nfs-race, nfsu2pack-3 additive: older loaders skip them): start grid, event / race header, AI speed per PATH node
       (layout + sources in tools/nfsu2_race.py)
 CATL / XMS3 / PNTM  car only (nfsu2pack-5 carlook, docs/carlook.md; older loaders skip the tags, older shaders ignore the new VREC / VFLG values):
       CATL = the car's own textures (same layout as ATLS: i32 w, h, mips, RGBA32 levels; skin overlay, badging, tyre, light lenses, chrome ...);
       VREC on car vertices = the CATL rect (non-paint: x >= 0 as before; PAINT vertices: x = -1 - rect x, so x < 0 still means paint; (-1, 0, 0, 0)
       = paint without texture); car VFLG [1] bit 0 = alpha cut-out texture, [2] / [3] = envmap min / range x 100 of the submesh's light material
       (GLOBALB 0x135200; 0 / 0 = class default), class 7 = decal; XMS3 = extra MESH records, role 12 car decals (badges, alpha blended, same
       vertex / index arrays); PNTM = per PNTL paint 12 f32 (cartex.paint_params: grazing rgb, facing rgb, env min, env range, env power, flake,
       spec power, 0) from the paint's light material.
 vinyls (nfsu2pack-13, docs/carlook.md "vinyls"): `build car ... --vinyl TRIBAL_000 --vinyl-colour 220,30,30 --vinyl-colour ...`
       bakes one selected vinyl style (1..4 layer pieces, up to 4 VINYL_COLOUR slots) into the CATL skin overlay. Remap vinyls
       use the art palette's red / green / blue ramps as colour indices; fixed-art vinyls (flags, logos, ART FACTORY, unique)
       keep their art colours. DOORLINE details / panel lines stay on top and DOORLINE_MASK 128 clips the vinyl. No new pack
       section and no shader change (the overlay is the skin the body already samples).
 XMS4  track only (nfsu2-tracks, additive: older loaders skip it): extra MESH records, role 13 = the track hologram PREVIEW: the event's own
       ROAD surfaces (submesh flag 0x40 / ROAD material) inside the route corridor, cut at the event's barrier walls, plus start-grid / start /
       finish / checkpoint markers from the race data; deterministic cell decimation to <= PREVIEW_TRIS triangles, same vertex / index arrays,
       same track-local frame as role 3, textured from the same ATLS / ATLB (VREC / VUV0; markers sample a generated white texel)
 carfix  (nfsu2pack-6, docs/carlook.md "carfix"): role 2 wheels / rims sit on the correct side (the native wheel faces -Y; LEFT wheels turn 180 deg about Z,
       carparts.wheel_flip), centred on the tyre middle (record origin = the mount = tyre centre since nfsu2pack-8 carfix3; -7: wheel_centre inward), and are
       STORED INSIDE OUT (winding + normals reversed): the world loader reverses every role-2 mesh (nfsu2-vrfix). Car VFLG
       class 8 = window glass (WINDSHIELD / WINDOWMASK; older glass shaders draw it like class 5). Layout unchanged.
 carfix2 (nfsu2pack-7, docs/carlook.md "carfix2"): the car carries its licence plate (CARS/PLATES LICENSE_PLATE_STYLE01_A + the game's LICENSE_PLATE texture,
       a role 0 body part on the rear bumper, HEURISTIC mount; the EXHAUST parts, modelled at the car origin, are mounted behind the bumper too) and SHDW = the game's blob shadow texture (<CAR>_SHADOWIG, else _SHADOWFE) for a quad on
       the ground under the car: i32 w, h, f32 hx, hz, cx, cz (half sizes of the quad in m, Unity car space: x side, z forward; centre offset; the blob
       fills the body box), then w x h bytes alpha (u across the car's width, v along its length). Absent on cars without the texture; older
       loaders skip the tag.
 TUNE  tune pack only (kind 4, nfsu2pack-4, docs/tuning.md): garage options of one car, n x 48 B {char[24] name, u8 cat (1 rim, 2 spoiler, 3 neon), u8 level
       (0 stock, 1..3 upgrade level), u8 flags (bit 0 = the stock option, bit 1 = pulsing neon), u8 inch (rim size), i32 meshA, i32 meshB (indices into MESH,
       -1 = none; rim: A = left hand wheel, B = right hand wheel, both hub-local like the car pack's role 2; spoiler: A), u8 r, g, b, 0 (neon colour / 0),
       f32 0, 0}. Meshes use role 0 (spoiler) / 2 (rim), tag = cat << 16 | option << 1 | side; a loader without kind 4 never asks for this pack.
       cat 4 body kit (spec nfsu2.tunek / tunep only): meshA = body, meshB = decals, i32 at +40 = glass mesh or -1. Spec nfsu2.tunep.<car> only: the kit bodies carry
       NO hood / headlights / tail lights / widebody set, and the cats 5 hood, 6 headlight (left + right in one mesh), 7 tail light, 8 widebody (BODY + doors +
       panels + sills), 9 BASE (exactly one record: the stock body without those parts) follow, each with a STOCK record first (flag 1, the KIT00 part set), i32 +40 =
       glass mesh or -1, meshB -1, u8 at +27 = the shop category (tools/career.category_of: hood 11 / 34 (group 5, two-piece hood) / 75 carbon, 15, 14, 22). level = part
       byte >> 5 (0..4). Carbon hoods share the mesh of the plain hood of the same name (the carbon texture is not in the car atlas).
 TMNT  tune pack only: f32 x 8: [0..2] spoiler mount (Unity, car-model local, the origin of the car pack's body), [3] the car's stock tyre radius (m),
       [4..7] 0 (HEURISTIC mount: rear edge of the body, top of the trunk lid there; the game's per-car attach points are not decoded yet)
 PHYS  car only, f32 x PHYS_COUNT (indices P_* below; values from GLOBALB.BUN chunk 0x34600, docs/formats.md)
 MPHY  v2 (nfsu2pack-17): --mphy-v2 / mphy=2 adds the 269-float version with Drift curves; v1 output below is unchanged.
 MPHY  car only, ADDITIVE + NEGOTIATED (nfsu2pack-16, nfsu2-mode-physics; only with `build car <id> --mphy`, which the companion passes when the request line carries mphy=1; older loaders skip the tag): f32 x nfsu2_physics.MPHY_COUNT = the race-type handling adjustments of
       the player's own SPEED2.EXE (Drift / Street X / Drag tables, bank thresholds, shift reward, wheel-force caps) + the car's drive selector; see nfsu2_physics.py.
       Absent when the install's SPEED2.EXE is not the supported build: the world then keeps its shared handling.
 PATH  track only, nodes x f32 4: x, y, z (Unity, recentred), cumulative distance (m)       count = nodes
 TRAK  track only, f32 16: [0..2] start xyz [3] start yaw (rad, Unity: 0 = +z, + = right) [4] lap length [5] start line distance along PATH
       [6..8] recentre offset (NFS world x, y, z) [9] node count [10] quads used [11] objects used [12..15] 0
"""
import array, hashlib, json, math, os, struct, sys, time, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ug2geom, tpk, dxt, globalb_dump, carparts, trackdata, scenery, paints, nfsu2_race, tuning, cartex, vinyls, nfsu2_physics, shared_atlas    # noqa: E402

VERSION = "nfsu2pack-18"       # (nfsu2.tunek.<car> = tune pack with body kits is a NEW spec, nfsu2.tune.<car> and every other pack unchanged byte for byte: no version bump) 18: original traffic bodies/tyres, capability index and exit-3 skips; player bytes unchanged. 17: negotiated MPHY v2 Drift curves (--mphy-v2); v1 and plain packs unchanged. 16: car packs carry the additive MPHY section (per-race-type handling adjustments extracted from the player's own SPEED2.EXE, nfsu2-mode-physics; no change to any existing section); 15: room: the rims (PLATFORMBASE) of the unused DISC02 / DISC03 are not emitted (stray collidable pedestals beside the turntable); 14: PAN additive cards + XO_VISTA beams not emitted (nfs-city-track-dup); 13: panorama glow cards dropped (PAN_GLOW_EDGE), MIRROR dark (nfsu2-int10-vis); vinyls baked into the skin overlay; GSN1 header rev unchanged
PACK_REV = 1
MAX_PACK = 100 * 1024 * 1024
KIND_CAR, KIND_ROOM, KIND_TRACK, KIND_TUNE = 1, 2, 3, 4
ROLE_BODY, ROLE_GLASS, ROLE_WHEEL, ROLE_WORLD, ROLE_TURNTABLE, ROLE_COLLIDE = 0, 1, 2, 3, 4, 5
ROLE_ADD, ROLE_BLEND, ROLE_SKY = 6, 7, 8          # XMSH only (an old loader rejects roles > 5 in MESH)
ROLE_FAR, ROLE_FAR_ADD, ROLE_MARKER = 9, 10, 11  # XMS2 only (nfsu2pack-3; nfsu2pack-2 loaders reject roles > 8 in XMSH)
ROLE_DECAL = 12                                  # XMS3 only (nfsu2pack-5 carlook; nfsu2pack-3/-4 loaders reject roles > 11 in XMS2)
ROLE_PREVIEW = 13                                # XMS4 only (nfsu2-tracks: the track hologram; older loaders skip the tag)
PREVIEW_TRIS = 20000                             # hard triangle limit of the hologram preview (road + markers)
PREVIEW_ROAD_FLAG = 0x40                         # submesh shader flag 0x40 = worldreflect = road / drive surface (docs/formats.md trackfx)
PREVIEW_ROAD_CORRIDOR = 28.0                     # road triangles farther than this from the route spline stay out of the preview
PREVIEW_ROAD_HEIGHT = 6.0                        # ... and more than this above / below the route point (keeps overpasses out)
PREVIEW_CHECKPOINT_M = 750.0                     # one checkpoint gate per ~750 m of race length (route / event data)
PREVIEW_MAX_CHECKPOINTS = 24
PREVIEW_MARKER_TEX = 0xFFFFFF01                  # generated 8 x 8 white atlas texel for the vertex-coloured markers
PREVIEW_ROAD_MAT = ug2geom.bhash('ROAD')          # material 0 is ROAD in the track streams (docs/formats.md)
CL_OPAQUE, CL_CUTOUT, CL_MASK, CL_ADD, CL_BLEND, CL_SKY = 0, 1, 2, 3, 4, 5
CAR_SOLID, CAR_PAINT, CAR_HEAD, CAR_BRAKE, CAR_METAL, CAR_GLASS, CAR_TYRE, CAR_DECAL = 0, 1, 2, 3, 4, 5, 6, 7
CAR_WINDOW = 8                                   # nfsu2pack-6 carfix: WINDSHIELD / WINDOWMASK glass (old glass shaders draw it like class 5)
CAR_ATLAS_PX, CAR_SKIN_PX, CAR_MIPS = 256, 512, 5
PAINT_PARAMS = 12
CAR_CLASS = {'HEADLIGHT': CAR_HEAD, 'HEADLIGHTGLASS': CAR_HEAD, 'HEADLIGHTREFLECTOR': CAR_HEAD, 'BRAKELIGHT': CAR_BRAKE, 'BRAKELIGHTGLASS': CAR_BRAKE,
             'CHROME': CAR_METAL, 'MAGCHROME': CAR_METAL, 'ALUMINUM': CAR_METAL, 'MAGSILVER': CAR_METAL, 'EXHAUST_TIP': CAR_METAL, 'MIRROR': CAR_SOLID,
             'USER_RIMS': CAR_METAL, 'MAGGUNMETAL': CAR_METAL, 'RUBBER': CAR_TYRE, 'WINDSHIELD': CAR_WINDOW, 'WINDOWMASK': CAR_WINDOW}
SKY_NIGHT = {'SKY_SUNRISE_A': 'SKY_NIGHT_A', 'SKY_SUNRISE_A_CAP': 'SKY_NIGHT_A_CAP', 'SKY_SUNSET_A': 'SKY_NIGHT_A', 'SKY_SUNSET_A_CAP': 'SKY_NIGHT_A_CAP'}
# HUD pieces (GLOBAL InGameRace.bun / InGameCommon.bun / HUD_CustomTextures_00.bin): tach dial art, needles, N2O arc, boost gauge, minimap frame
HUD_TEX = ('TACH_NOS', 'TACH_NOS_ALPHA', 'TACH_NOS_BACKING', '3RDPERSON_RPMDIAL_CUSTO', '3RDPERSON_TURBODIAL_CUS', '3RDPERSON_TURBOLINES_CU',
           '3RDPERSON_TURBOFILL_CUS', '3RDPERSON_7500LINES_CUS', '3RDPERSON_8500LINES_CUS', '3RDPERSON_9500LINES_CUS', '3RDPERSON_10500LINES_CU',
           '3RDPERSON_REDLINE_7000', '3RDPERSON_REDLINE_7500', '3RDPERSON_REDLINE_8000', 'NOS_MASK', 'MINIMAP_BORDER', 'MINIMAP_MASK',
           'MINIMAP_ICON_CAR', 'MINIMAP_NORTH_INDICATOR', '3RDPERSON_BOXLAPS', '3RDPERSON_BOXTIME', 'SS_NOS_GLOW')
ROOMS = ("crib01", "carlot01", "showroom", "paintshop01", "partsshop01", "perfshop01", "audioshop01", "megaloshop01")
# PHYS indices (GsvrNfsWorld / GsvrNfsPack read them by these numbers)
P_VER, P_MASS, P_LEN, P_WID, P_HGT, P_IXX, P_IYY, P_IZZ, P_IDLE, P_RED, P_LIM = range(11)
P_TQ = 11            # 9 torque points (Nm)
P_TQRPM = 20         # 9 rpm values (evenly spaced idle..redline: HYPOTHESIS, docs/formats.md)
P_NGEAR, P_FINAL, P_REV, P_RATIO = 29, 30, 31, 32    # 6 forward ratios (0 padded)
P_WHEEL = 38         # 4 x (x, y, z, radius), car-local Unity, order FL FR RL RR, y = hub height above the ground plane
P_WWIDTH = 54        # 4 tyre widths
P_EBRAKE = 58        # 9 engine-braking torque points (Nm)
P_AERO, P_FREQF, P_FREQR, P_DRIVE, P_CGH = 67, 68, 69, 70, 71
PHYS_COUNT = 72
SKIP_TEX = ()                         # nfsu2pack-2: GLOW / FLARE sprites go to the additive mesh (TextureInfo AlphaBlendType 2) instead of being dropped

# ───────────────────────── recipe recorder (T2) ─────────────────────────
# Optional, off by default.  `--record-recipe <file>` sets REC for one build and logs the analysis
# decisions of docs/conversion_recipes.md (instance selection, texture modes, atlas rectangles,
# node_z winning quad indices) into a GRC1 recipe.  No replay here (T3/T4); a normal build never
# imports recipe.py and sees no behaviour change beyond the `REC is not None` checks.
REC = None
NO_QUAD = (1 << 32) - 1               # node_z had no quad at all (empty ground / every candidate outside)


def source_version():
    """Same 'n-<12 hex>' as companion/nfsu2.py source_version(): sha1 of the converter manifest."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, 'nfsu2_SOURCE.txt'), 'rb') as fh:
            return 'n-' + hashlib.sha1(fh.read()).hexdigest()[:12]
    except OSError:
        return 'n-unknown'


def _resolve_rel(root, rel):
    """Case-insensitive install-relative path -> actual relative path, or None."""
    cur = root
    for part in rel.split('/'):
        try:
            hit = next((e for e in os.listdir(cur) if e.lower() == part.lower()), None)
        except OSError:
            return None
        if hit is None: return None
        cur = os.path.join(cur, hit)
    return os.path.relpath(cur, root).replace(os.sep, '/')


def _recipe_input_paths(root, kind, ident):
    """The install files whose bytes decide this pack (hashes only; the recipe never holds content)."""
    reg = ident[0].upper()
    rels = ['TRACKS/STREAML4R%s.BUN' % reg, 'TRACKS/L4R%s.BUN' % reg, 'TRACKS/LOC4DYNTEX.BIN',
            'GLOBAL/GLOBALB.BUN', 'GLOBAL/InGameCommon.bun']
    if kind == 'tile':
        d = _resolve_rel(root, 'TRACKS/ROUTESL4R%s' % reg)
        if d:
            for fn in sorted(os.listdir(os.path.join(root, *d.split('/')))):
                low = fn.lower()
                if low.startswith('paths') and low.endswith('.bin'):
                    rels.append('TRACKS/ROUTESL4R%s/%s' % (reg, fn))
    else:
        ev = ident[1:]
        rels += ['TRACKS/ROUTESL4R%s/Paths%s.bin' % (reg, ev),
                 'TRACKS/ROUTESL4R%s/TrackPosMarkersAll.bin' % reg,
                 'TRACKS/TRACKMAP%s.BIN' % ev]
    out = []
    for rel in rels:
        got = _resolve_rel(root, rel)
        if got and os.path.isfile(os.path.join(root, *got.split('/'))): out.append(got)
    return sorted(set(out))


def _region_code(reg):
    """Region letter -> small integer index (A=1); recipe arrays are integers only."""
    reg = str(reg).upper()
    return ord(reg[0]) - ord('A') + 1 if len(reg) == 1 and 'A' <= reg <= 'Z' else 0


def _key_order(key):
    try: return (0, int(key))
    except (TypeError, ValueError): return (1, str(key))


def _use_recorder(rec):
    """Set REC here and in the imported copy of this module (the converter runs as __main__)."""
    global REC
    REC = rec
    mod = sys.modules.get('nfsu2_pack')
    if rec is not None and mod is not None and mod is not sys.modules[__name__]:
        mod.REC = rec


class Recorder:
    """Collects the per-pack analysis decisions and writes one GRC1 recipe entry.

    Legal by construction: integer table indices, enum decisions, our atlas rectangles, hashes.  The
    instance list is a global index into the player's own section/instance table (section order +
    instance order from scenery.sections), tier 0 road / 1 prop / 2 far.
    """

    def __init__(self, kind=None, ident=None, root=None, files=None, conv=None):
        self.kind, self.ident, self.root, self.files = kind, ident, root, files
        self.conv = conv or source_version()
        self.region = None; self.tile_id = None; self.plan_hash = None; self.edges = []
        self.track_id = None
        self.z = []                                   # node_z winning quad indices, call order
        self._inst_index = {}; self.inst_ids = []; self.inst_tiers = []
        self.texture_src = {}; self.texture_modes = {}; self.skipped = set()
        self.atlas_px = {}; self.atlas_dims = None; self.shrink = None
        self.params = None; self._collision_regions = None

    # -- hooks -----------------------------------------------------------------
    def node_z(self, quad_index):
        self.z.append(int(quad_index))

    def begin_instances(self, secs):
        """Reset the staging list and index the player's deterministic section/instance table."""
        self._inst_index = {}; self.inst_ids = []; self.inst_tiers = []
        n = 0
        for sec in secs:
            for it in sec['insts']:
                self._inst_index.setdefault((sec['id'], it['idx']), n)
                n += 1

    def instance(self, sid, idx, tier):
        self.inst_ids.append(self._inst_index.get((sid, idx), 0))
        self.inst_tiers.append(int(tier))

    def begin_textures(self):
        self.texture_src = {}; self.texture_modes = {}; self.skipped = set()

    def texture_source(self, key, w, h, fmt, alpha):
        self.texture_src[key] = (int(w), int(h), fmt, alpha)

    def texture_skip(self, key):
        self.skipped.add(key)

    def atlas(self, W, H, rects_px):
        """pack_atlas hook: exact pixel rectangles of OUR output atlas."""
        self.atlas_dims = (int(W), int(H))
        self.atlas_px = {k: tuple(int(v) for v in rect) for k, rect in rects_px.items()}

    def atlas_shrink(self, scheme_index):
        self.shrink = int(scheme_index)

    def texture_decisions(self, keys, W, H, mask, gutter):
        """Final per-texture mode. copy = every atlas block of the texture came from a source DXT block."""
        Wb = W // 4
        for k in keys:
            rect = self.atlas_px.get(k)
            if rect is None:
                self.texture_modes[k] = ('skip', None, None); continue
            px, py, w, h = rect
            full = False
            if mask is not None and w >= 4 and h >= 4:
                bx0 = max(0, (px - gutter) // 4); bx1 = min(Wb, (px + w + gutter) // 4)
                by0 = max(0, (py - gutter) // 4); by1 = min(H // 4, (py + h + gutter) // 4)
                full = bx1 > bx0 and by1 > by0 and all(
                    mask[by * Wb + bx] for by in range(by0, by1) for bx in range(bx0, bx1))
            self.texture_modes[k] = ('copy' if full else 'resize', int(w), int(h))

    def tile_plan(self, plan, ti):
        """nfsu2_city hook: edge indices in the local road graph's deterministic order + region plan hash."""
        g = plan['graph']; t = plan['tiles'][ti]
        order = {e: i for i, e in enumerate(g.edges())}
        self.region = str(plan['region']).lower(); self.tile_id = int(t['id'])
        self.edges = [order[(min(a, b), max(a, b))] for a, b in t['edges']]
        payload = json.dumps({'nodes': g.nodes, 'edges': g.edges()}, sort_keys=True, separators=(',', ':'))
        self.plan_hash = hashlib.sha256(payload.encode('utf-8')).hexdigest()

    def track_ident(self, reg, ev):
        self.region = str(reg).lower(); self.track_id = str(ev)

    def collision_regions(self, regions):
        self._collision_regions = list(regions)

    def params_hook(self, detail, max_px, far):
        self.params = {'detail': int(detail), 'max_px': int(max_px), 'far': int(round(far))}

    # -- recipe ----------------------------------------------------------------
    def entry(self):
        import recipe
        e = {'kind': self.kind}
        if self.kind == 'tile':
            e['edges'] = list(self.edges)
            if self.z: e['zq'] = list(self.z)
        elif self.z:
            e['zlog'] = recipe.pack_ints(self.z)
        if self.inst_ids:
            e['inst'] = {'ids': recipe.pack_ints(self.inst_ids), 'tier': list(self.inst_tiers)}
        if self.kind == 'track' and self._collision_regions:
            e['collision_regions'] = [_region_code(r) for r in self._collision_regions]
        tex = {}
        for k in sorted(set(self.texture_modes) | self.skipped, key=_key_order):
            mode, w, h = self.texture_modes.get(k, ('skip', None, None))
            item = {'mode': mode}
            if mode != 'skip':
                item['w'] = w; item['h'] = h
                alpha = self.texture_src.get(k, (None, None, None, None))[3]
                if alpha is not None: item['alpha'] = int(alpha)
            tex[str(int(k))] = item
        if tex: e['tex'] = tex
        if self.atlas_dims is not None:
            W, H = self.atlas_dims
            atlas = {'w': W, 'h': H,
                     'rects': {str(int(k)): [x, y, w, h] for k, (x, y, w, h) in self.atlas_px.items()}}
            if self.shrink is not None: atlas['shrink'] = self.shrink
            e['atlas'] = atlas
        if self.params: e['params'] = dict(self.params)
        return e

    def build_recipe(self):
        import recipe
        files = self.files
        if files is None:
            paths = _recipe_input_paths(self.root, self.kind, self.ident) if self.root and self.kind and self.ident else []
            files = recipe.hash_files(self.root, paths) if paths else {}
        obj = {'format': recipe.FORMAT, 'game': 'nfsu2', 'conv': self.conv, 'pack_rev': PACK_REV,
               'gamekey': recipe.gamekey(files), 'files': files, 'region': {}, 'tracks': {}}
        entry = self.entry()
        if self.kind == 'tile':
            region = self.region or (self.ident[0].lower() if self.ident else 'a')
            tid = self.tile_id if self.tile_id is not None else (int(self.ident[1:]) if self.ident else 0)
            rentry = {'tiles': {str(tid): entry}}
            if self.plan_hash: rentry['plan'] = self.plan_hash
            obj['region'][str(region)] = rentry
        else:
            tid = self.track_id or (self.ident[1:] if self.ident else '0')
            obj['tracks'][str(tid)] = entry
        recipe.validate(obj)
        recipe.lint(obj)
        return obj

    def write(self, path):
        """Write the GRC1 recipe (linted) and return its byte size."""
        import recipe
        obj = self.build_recipe()
        blob = recipe.dumps(obj, lint_recipe=True)
        path = os.fspath(path)
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        with open(path, 'wb') as fh: fh.write(blob)
        return len(blob)


def progress(stage, done, total):
    print("@progress %s %d %d" % (stage, done, total), flush=True)


def conv(x, y, z):
    """NFS (x fwd, y left, z up) -> Unity (x right, y up, z fwd)."""
    return (-y, z, x)


# ───────────────────────── geometry accumulator ─────────────────────────
class Geo:
    def __init__(self):
        self.pos = array.array('f'); self.uv = array.array('f'); self.rect = array.array('f'); self.col = bytearray(); self.nrm = array.array('f')
        self.idx = array.array('i'); self.meshes = []; self.has_nrm = False; self.flg = bytearray()
        self._open = None

    def begin(self, role, origin=(0.0, 0.0, 0.0), tag=0, flags=0):
        self._open = [len(self.pos) // 3, 0, len(self.idx), 0, role, flags, origin, tag]

    def vert(self, p, uv=(0.0, 0.0), rect=(0.0, 0.0, 0.0, 0.0), rgba=(255, 255, 255, 255), n=(0.0, 1.0, 0.0), flg=0):
        self.pos.extend(p); self.uv.extend(uv); self.rect.extend(rect); self.col.extend(bytes(rgba)); self.nrm.extend(n); self.flg.extend((flg, 0, 0, 0) if isinstance(flg, int) else bytes(flg))
        return len(self.pos) // 3 - 1 - self._open[0]

    def tri(self, a, b, c):
        self.idx.extend((a, b, c))

    def end(self):
        m = self._open; self._open = None
        m[1] = len(self.pos) // 3 - m[0]; m[3] = len(self.idx) - m[2]
        if m[3] > 0:
            self.meshes.append(m)
        else:          # drop the empty mesh's vertices
            del self.pos[m[0] * 3:]; del self.uv[m[0] * 2:]; del self.rect[m[0] * 4:]; del self.col[m[0] * 4:]; del self.nrm[m[0] * 3:]; del self.flg[m[0] * 4:]

    def nverts(self):
        return len(self.pos) // 3


# ───────────────────────── texture atlas ─────────────────────────
def _avg_bytes(a, b, ceil=True):
    """bytewise (a + b + 1) >> 1 (ceil) or (a + b) >> 1 of two equally long byte strings on big ints (SWAR: no per-byte Python loop)."""
    n = len(a)
    if n == 0: return b''
    x = int.from_bytes(a, 'little'); y = int.from_bytes(b, 'little'); lo = int.from_bytes(b'\x01' * n, 'little')
    # (x | y) - (((x ^ y) >> 1) & 0x7f..) = ceil average per byte without carries between bytes
    h = ((x ^ y) >> 1) & (lo * 0x7f)
    return ((x | y) - h if ceil else (x & y) + h).to_bytes(n, 'little')


def downscale(rgba, w, h):
    """2x2 box filter (w, h >= 2 each, else 1-D); whole-image slice / big-int arithmetic (nfsu2pack-10: 100x faster than the per-pixel loop)."""
    nw, nh = max(1, w // 2), max(1, h // 2)
    rgba = bytes(rgba)
    if h > 1:                                                       # vertical: rows 2y and 2y + 1
        st = w * 4; rows = []
        for y in range(nh): rows.append(_avg_bytes(rgba[2 * y * st:(2 * y + 1) * st], rgba[(2 * y + 1) * st:(2 * y + 2) * st], False))
        rgba = b''.join(rows)
    if w > 1:                                                       # horizontal: pixels 2x and 2x + 1 (w is even, so the flat index parity = the x parity)
        out = bytearray(nw * nh * 4)
        for c in range(4): out[c::4] = _avg_bytes(rgba[c::8], rgba[4 + c::8])
        return out, nw, nh
    return bytearray(rgba), nw, nh


class AtlasFull(RuntimeError):
    pass


def pack_atlas(texs, max_px=256, gutter=4, mips=4, min_w=256, big=None, max_w=4096, max_h=None):
    """texs: {key: (w, h, rgba)} -> (W, H, mip bytes list, {key: (x, y, w, h) normalised}). Shelf packing, wrapped gutter (tiling textures).
    big: {key: max px} overrides max_px (sky textures keep 512)."""
    items = []
    for k, (w, h, rgba) in texs.items():
        lim = (big or {}).get(k, max_px)
        while w > lim or h > lim:
            rgba, w, h = downscale(rgba, w, h)
        items.append((k, w, h, rgba))
    items.sort(key=lambda t: (-t[2], -t[1], str(t[0])))
    W = min_w
    while True:
        x = y = shelf = 0; place = {}
        ok = True
        for k, w, h, _ in items:
            cw, chh = w + 2 * gutter, h + 2 * gutter
            if cw > W: ok = False; break
            if x + cw > W: y += shelf; x = 0; shelf = 0
            place[k] = (x + gutter, y + gutter); x += cw; shelf = max(shelf, chh)
        used = y + shelf
        if ok and used <= W: break
        W *= 2
        if W > max_w: raise AtlasFull("atlas does not fit %d" % max_w)
    H = W
    while H // 2 >= used and H > 8: H //= 2
    if max_h is not None:
        H = min(H, max(256, (used + 255) // 256 * 256))           # track atlases: rows in steps of 256 (mips stay whole down to level 3)
        if H > max_h: raise AtlasFull("atlas %dx%d over %d rows" % (W, H, max_h))
    base = bytearray(W * H * 4)
    rects = {}
    for k, w, h, rgba in items:
        px, py = place[k]
        for yy in range(-gutter, h + gutter):
            sy = yy % h; row = (py + yy) * W
            src = bytes(rgba[sy * w * 4:(sy + 1) * w * 4])
            if gutter < w: seg = src[(w - gutter) * 4:] + src + src[:gutter * 4]
            else: seg = b''.join(src[(xx % w) * 4:(xx % w) * 4 + 4] for xx in range(-gutter, w + gutter))
            o = (row + px - gutter) * 4
            base[o:o + len(seg)] = seg
        rects[k] = (px / W, py / H, w / W, h / H)
    levels = [bytes(base)]; cur, cw, chh = base, W, H
    for _ in range(1, mips):
        cur, cw, chh = downscale(cur, cw, chh); levels.append(bytes(cur))
    if REC is not None:                     # T2: exact pixel rectangles (the normalised rects lose 1 px at the edges)
        REC.atlas(W, H, {k: (place[k][0], place[k][1], w, h) for k, w, h, _rgba in items})
    return W, H, levels, rects


def tex_class(t):
    """world material class of a texture from its TextureInfo flags (docs/formats.md): AlphaBlendType 2 additive, 1 blend; AlphaUsageType 1 (or DXT1
    1-bit alpha) cut-out, 2 = alpha is the reflection / gloss mask (worldreflect.efx); else opaque. Packs read before the flags existed: old rule."""
    nm = t.get('name', '').upper()
    if nm.startswith('SKY_'): return CL_SKY
    ab, au = t.get('alpha_blend'), t.get('alpha_usage')
    if ab is None: return CL_CUTOUT if t['fmt'] == 0x22 else CL_OPAQUE
    if ab == 2: return CL_ADD
    if ab == 1: return CL_BLEND
    if au == 1 or (t['fmt'] == 0x22 and au != 2): return CL_CUTOUT
    if au == 2: return CL_MASK
    return CL_OPAQUE


TEX_CACHE_DIR = None      # set by build(): decoded textures are shared between tracks (all routes of a city use the same TPKs)
_TEX_CACHE_MAGIC = b'NTX1'


def _cache_read(path, nbytes):
    """cached payload -> bytes, or None when missing / truncated / checksum mismatch (a bad cache entry is rebuilt, never used)."""
    try:
        with open(path, 'rb') as fh: data = fh.read()
    except OSError:
        return None
    if len(data) != 20 + nbytes or data[:4] != _TEX_CACHE_MAGIC: return None
    w, h, ln, crc = struct.unpack_from('<4I', data, 4)
    if ln != nbytes or zlib.crc32(data[20:]) != crc: return None
    return data[20:]


def _cache_write(path, payload, w, h):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = '%s.%d.tmp' % (path, os.getpid())
        with open(tmp, 'wb') as fh: fh.write(_TEX_CACHE_MAGIC + struct.pack('<4I', w, h, len(payload), zlib.crc32(payload)) + payload)
        os.replace(tmp, path)
    except OSError:
        pass


def _tex_decode(t):
    """tpk.to_rgba with an on-disk cache keyed by the packed pixel data (format / size / pixels / palette)."""
    if TEX_CACHE_DIR is None or 'pix' not in t: return tpk.to_rgba(t)
    h = hashlib.sha1()
    h.update(b'%d|%d|%d|' % (t['fmt'], t['w'], t['h'])); h.update(t['pix'])
    if t.get('pal'): h.update(b'|p|'); h.update(t['pal'])
    key = h.hexdigest(); path = os.path.join(TEX_CACHE_DIR, key[:2], key + '.rgba')
    nbytes = t['w'] * t['h'] * 4
    data = _cache_read(path, nbytes)
    if data is not None: return data
    data = bytes(tpk.to_rgba(t))
    _cache_write(path, data, t['w'], t['h'])
    return data


def tex_rgba(t, force_opaque, cls=None):
    """tpk texture -> RGBA with the atlas alpha convention of its class (header: VFLG). force_opaque / cls None = the old rule (DXT1 keeps its
    1-bit alpha, everything else opaque)."""
    rgba = bytearray(_tex_decode(t))
    if cls is None:
        if force_opaque or t['fmt'] != 0x22:
            rgba[3::4] = b'\xff' * (len(rgba) // 4)
        return rgba
    if cls == CL_CUTOUT:
        rgba[3::4] = bytes(255 if a >= 128 else 0 for a in rgba[3::4])
    elif cls == CL_MASK:
        rgba[3::4] = bytes(128 + (a >> 1) for a in rgba[3::4])
    elif cls in (CL_OPAQUE, CL_SKY) and not (cls == CL_SKY and t['fmt'] != 0x22):
        rgba[3::4] = b'\xff' * (len(rgba) // 4)
    return rgba


_DXT5_OPAQUE = b'\xff\xff\0\0\0\0\0\0'


def atlas_passthrough_blocks(srcs, rects, W, H, gutter, classes, big, max_px):
    """Blocks of the DXT5 atlas that can be copied through instead of decoded + re-encoded. srcs: {key: tpk texture dict} with fmt
    0x26 (DXT5) or 0x22 (DXT1). A DXT5 block is copied unchanged; a DXT1 4-colour block is repacked as a BC3 block with alpha 255
    (it decodes to exactly the same RGBA). A source texture is eligible when it was not downscaled, its atlas placement is 4-pixel
    (block) aligned and the atlas alpha convention does not change its alpha (CL_ADD / CL_BLEND) or only forces fully opaque alpha
    (CL_OPAQUE / CL_SKY, such blocks must already decode to alpha 255). CL_CUTOUT is eligible for DXT1 only (the 128 threshold is a
    no-op on DXT1's 0 / 255 alpha). The padded gutter repeats the texture, so every 4 x 4 block there is a whole source block as well.
    -> (block bytes, 1 B/block mask) or (None, None)."""
    Wb = W // 4; n = Wb * (H // 4)
    big = big or {}
    blocks = mask = None
    for k, t in srcs.items():
        r = rects.get(k)
        fmt = t.get('fmt')
        if r is None or fmt not in (0x22, 0x26): continue
        w, h = t['w'], t['h']
        if w > big.get(k, max_px) or h > big.get(k, max_px) or w % 4 or h % 4: continue
        cls = classes.get(k)
        if cls in (CL_ADD, CL_BLEND):
            opaque = False
        elif cls in (CL_OPAQUE, CL_SKY):
            opaque = True
        elif cls == CL_CUTOUT and fmt == 0x22:
            opaque = False                       # DXT1 alpha is 0 / 255: the 128 threshold is a no-op
        else:                                    # CUTOUT / MASK on DXT5 rewrite alpha; unknown class = old opaque rule
            continue
        px = int(round(r[0] * W)); py = int(round(r[1] * H))
        if px % 4 or py % 4: continue            # a previous odd-sized texture broke block alignment
        nbx, nby = w // 4, h // 4
        pix = t.get('pix')
        bs = 8 if fmt == 0x22 else 16
        if not pix or len(pix) < nbx * nby * bs: continue
        bx0 = max(0, (px - gutter) // 4); bx1 = min(Wb, (px + w + gutter) // 4)
        by0 = max(0, (py - gutter) // 4); by1 = min(H // 4, (py + h + gutter) // 4)
        for by in range(by0, by1):
            sby = ((by * 4 - py) // 4) % nby
            base = sby * nbx * bs
            for bx in range(bx0, bx1):
                blk = pix[base + (((bx * 4 - px) // 4) % nbx) * bs:][:bs]
                if len(blk) != bs: continue
                if fmt == 0x22:
                    if (blk[0] | blk[1] << 8) <= (blk[2] | blk[3] << 8): continue   # 3-colour DXT1: BC3 always uses 4 colours
                    blk = _DXT5_OPAQUE + blk                                          # BC3 layout: alpha first, then the DXT1 colour block
                elif opaque:
                    if blk[0] != 255 or blk[1] != 255: continue      # alpha would have to be re-encoded
                    blk = _DXT5_OPAQUE + blk[8:]                     # normalise the all-opaque alpha indices
                if blocks is None:
                    blocks = bytearray(n * 16); mask = bytearray(n)
                i = by * Wb + bx
                blocks[i * 16:i * 16 + 16] = blk; mask[i] = 1
    return blocks, mask


# ───────────────────────── car ─────────────────────────
def find_dir(root, *names):
    """case-insensitive path below root (installs copied from Windows keep their case, the Mac file system may not)."""
    cur = root
    for n in names:
        try:
            hit = next((e for e in os.listdir(cur) if e.lower() == n.lower()), None)
        except OSError:
            hit = None
        if hit is None: raise FileNotFoundError(os.path.join(cur, n))
        cur = os.path.join(cur, hit)
    return cur


def car_ids(root):
    """cars of the install = GLOBALB physics records whose CARS/<NAME>/GEOMETRY.BIN exists (lower-case ids)."""
    buf = open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
    out = []
    for r in globalb_dump.records(buf):
        n = r[:0x20].split(b'\0')[0].decode('latin1')
        try:
            find_dir(root, 'CARS', n, 'GEOMETRY.BIN'); out.append(n.lower())
        except FileNotFoundError:
            pass
    return out


def phys_values(rec):
    d = globalb_dump.parse(rec)
    f = lambda o, n=1: struct.unpack_from('<%df' % n, rec, o)
    P = [0.0] * PHYS_COUNT
    P[P_VER] = 1; P[P_MASS] = d['mass_kg']
    P[P_LEN], P[P_WID], P[P_HGT] = f(0x224, 3)
    P[P_IXX], P[P_IYY], P[P_IZZ] = f(0x230)[0] * 1000, f(0x244)[0] * 1000, f(0x258)[0] * 1000
    P[P_IDLE], P[P_RED], P[P_LIM] = d['idle_rpm'], d['redline_rpm'], d['limiter_rpm']
    for i, v in enumerate(d['torque_nm_9pt']): P[P_TQ + i] = v
    for i in range(9): P[P_TQRPM + i] = d['idle_rpm'] + (d['redline_rpm'] - d['idle_rpm']) * i / 8.0
    g = d['gearbox_stock']; P[P_NGEAR] = min(6, g['gears']); P[P_FINAL] = g['final_drive']; P[P_REV] = abs(g['reverse'])
    for i, r in enumerate(g['ratios'][:6]): P[P_RATIO + i] = r
    mounts = carparts.wheel_mounts(rec)
    order = sorted(mounts, key=lambda m: (not m['front'], not m['left']))     # FL FR RL RR
    for i, m in enumerate(order):
        x, y, _z = m['pos']; u = conv(x, y, m['radius'])
        P[P_WHEEL + i * 4:P_WHEEL + i * 4 + 4] = [u[0], u[1], u[2], m['radius']]; P[P_WWIDTH + i] = m['width']
    for i, v in enumerate(f(0x3E0, 9)): P[P_EBRAKE + i] = v * 1000
    P[P_AERO] = f(0x270)[0]; P[P_FREQF] = f(0x1E0 + 12)[0]; P[P_FREQR] = f(0x200 + 12)[0]
    P[P_DRIVE] = -1.0; P[P_CGH] = -1.0          # drivetrain layout + CG height: not located in the record yet (world uses placeholders)
    return P, order


def car_texture_keys(items, tx):
    """texture keys (cartex) of the body / wheel / brake submeshes that are drawn textured (glass stays untextured)."""
    keys = set()
    for p, role in items:
        for si, (cnt, texi, mati, start) in enumerate(p['subs']):
            name = carparts.mat_of(p, si)
            _rgb, _a, kind = carparts.mat_style(name, (0, 0, 0))
            if kind == 'glass': continue
            if kind == 'skip' and name != 'DECAL': continue
            slot = p['slots'][texi] if texi < len(p['slots']) else None
            k = tx.key_for(slot, name) if slot is not None else None
            if k is not None: keys.add(k)
    return keys


PLATE_BAND = (0.58, 0.131)       # rear plate: top edge at this share of the rear bumper height, plate height (m)


def plate_recess(body):
    """carfix3: the car's own plate recess = a flat, rear-facing PAINT patch, centred on y 0, plate sized (w 0.26..0.44 m, h 0.11..0.24 m,
    >= 40 % filled) and set >= 1.5 cm forward of the rear-most paint surface over its height band (350Z: x -2.08, 34 x 17 cm, 5 cm deep in the
    bumper). The skin leaves it bare, so with the plate elsewhere it read as a flat light panel (int8 render). -> (x, z_centre) NFS or None."""
    tris = []
    for p, _r in body:
        V = p['verts']; ix = p['idx']
        for si, (cnt, texi, mati, start) in enumerate(p['subs']):
            if carparts.mat_style(carparts.mat_of(p, si), (0, 0, 0))[2] != 'paint': continue
            for t in range(start, start + cnt - 2, 3):
                a, b, c = V[ix[t]], V[ix[t + 1]], V[ix[t + 2]]
                e1 = [b[i] - a[i] for i in range(3)]; e2 = [c[i] - a[i] for i in range(3)]
                n = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
                ar = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
                if ar < 1e-9: continue
                cx = (a[0] + b[0] + c[0]) / 3; cy = (a[1] + b[1] + c[1]) / 3
                if cx < 0 and abs(n[0]) / ar > 0.93: tris.append((cx, cy, ar / 2, (a, b, c)))
    if not tris: return None
    best = None
    for x0 in sorted({round(t[0], 2) for t in tris}):
        ts = [t for t in tris if abs(t[0] - x0) <= 0.011 and abs(t[1]) < 0.3]
        if not ts: continue
        vs = [v for t in ts for v in t[3]]
        y0, y1 = min(v[1] for v in vs), max(v[1] for v in vs); z0, z1 = min(v[2] for v in vs), max(v[2] for v in vs)
        w, h = y1 - y0, z1 - z0; area = sum(t[2] for t in ts)
        if not (0.26 <= w <= 0.44 and 0.11 <= h <= 0.24 and abs(y0 + y1) < 0.05 and area >= 0.4 * w * h): continue
        behind = [t[0] for t in tris if z0 <= sum(v[2] for v in t[3]) / 3 <= z1 and abs(t[1]) < 0.6]
        if min(behind) > x0 - 0.015: continue
        if best is None or area > best[0]: best = (area, x0, 0.5 * (z0 + z1))
    return (best[1], best[2]) if best else None


def plate_part(root, body, car):
    """CARS/PLATES LICENSE_PLATE_STYLE01_A (24 verts, 30 x 13 cm, normal -x = rearward, origin at the top edge centre) placed on the rear surface:
    HEURISTIC (the game's plate attach point is not decoded): centred, top edge at PLATE_BAND of the rear bumper's height, rear-most surface of
    the bumper / trunk near y 0 there. -> (part, 'body') or None."""
    try:
        pp = next(p for p in ug2geom.parse(open(find_dir(root, 'CARS', 'PLATES', 'GEOMETRY.BIN'), 'rb').read()) if p['name'].startswith('LICENSE_PLATE_STYLE01_A'))
    except (OSError, FileNotFoundError, StopIteration):
        return None
    rc = plate_recess(body)
    if rc is not None:        # carfix3: into the car's own plate recess (plate 13 cm high, origin on its top edge)
        return carparts.xform_part(pp, (rc[0] + 0.0113 - 0.006, 0.0, rc[1] + 0.0715), False), 'body'
    rear = [p for p, _r in body if 'REAR_BUMPER' in p['name']] or [p for p, _r in body]
    vs = [v for p in rear for v in p['verts'] if abs(v[1]) < 0.6]
    if not vs: return None
    zlo = min(v[2] for v in vs); zhi = max(v[2] for v in vs)
    ztop = max(zlo + PLATE_BAND[1] + 0.04, zlo + PLATE_BAND[0] * (zhi - zlo))
    band = [v for p in rear for v in p['verts'] if abs(v[1]) < 0.15 and ztop - PLATE_BAND[1] - 0.02 <= v[2] <= ztop + 0.02]
    if not band: band = [v for v in vs if abs(v[1]) < 0.3]
    if not band: return None
    xr = min(v[0] for v in band)
    return carparts.xform_part(pp, (xr + 0.0113 - 0.006, 0.0, ztop), False), 'body'


EXHAUST_Y = -0.35         # exhaust tip: centre offset to the right (native -y)


def mount_exhaust(body):
    """The EXHAUST parts are modelled at the car origin (identity matrix; the game mounts them at an attach point that is not decoded): until
    nfsu2pack-6 they sat hidden under the floor. HEURISTIC mount: tip end just behind the rear bumper's lower edge, tip centre ~8 cm over the
    bumper's lowest point, EXHAUST_Y right of the centre line; the pipe runs forward under the floor. -> new body list."""
    rear = [p for p, _r in body if 'REAR_BUMPER' in p['name']]
    ex = [i for i, (p, _r) in enumerate(body) if 'EXHAUST' in p['name'] and p['verts']]
    if not rear or not ex: return body
    rv = [v for p in rear for v in p['verts'] if abs(v[1]) < 0.7]
    if not rv: return body
    zlo = min(v[2] for v in rv)
    near = [v for v in rv if v[2] < zlo + 0.2 and abs(v[1] - EXHAUST_Y) < 0.3] or [v for v in rv if v[2] < zlo + 0.2]
    xr = min(v[0] for v in near)
    out = list(body)
    for i in ex:
        p, r = body[i]; V = p['verts']
        yc = 0.5 * (min(v[1] for v in V) + max(v[1] for v in V)); zc = 0.5 * (min(v[2] for v in V) + max(v[2] for v in V))
        out[i] = (carparts.xform_part(p, (xr - 0.01 - min(v[0] for v in V), EXHAUST_Y - yc, zlo + 0.08 - zc), False), r)
    return out


def shadow_tex(tx, car, body):
    """the game's blob shadow texture of the car -> dict(w, h, hx, hz, cx, cz, a) or None (SHDW section). Stored transposed (u across the width)."""
    t = tx.named(car + '_SHADOWIG') or tx.named(car + '_SHADOWFE')
    if t is None: return None
    try: a = tpk.to_rgba(t)[3::4]
    except Exception: return None          # noqa: BLE001 - an undecodable texture: no shadow
    w0, h0 = t['w'], t['h']
    if w0 < 8 or h0 < 8 or len(a) != w0 * h0 or w0 > 512 or h0 > 512: return None
    xs = [i % w0 for i, v in enumerate(a) if v > 24]; ys = [i // w0 for i, v in enumerate(a) if v > 24]
    vs = [v for p, r in body if r == 'body' for v in p['verts']]
    if not xs or not vs: return None
    fl = (max(xs) - min(xs) + 1) / w0; fw = (max(ys) - min(ys) + 1) / h0        # blob share of the texture (u = length, v = width)
    x0 = min(v[0] for v in vs); x1 = max(v[0] for v in vs); y0 = min(v[1] for v in vs); y1 = max(v[1] for v in vs)
    out = bytearray(w0 * h0)
    for y in range(h0):
        for x in range(w0): out[x * h0 + y] = a[y * w0 + x]        # transpose: new row = old column
    return {'w': h0, 'h': w0, 'a': bytes(out), 'hx': 0.5 * (y1 - y0) / fw * 1.04, 'hz': 0.5 * (x1 - x0) / fl * 1.04,
            'cx': -0.5 * (y0 + y1), 'cz': 0.5 * (x0 + x1)}


def ride_lift(body_parts_, mounts):
    """carfix4 (nfsu2pack-9): how far (m) the BODY rides above the ground plane of the pack frame (y 0 = tyre contact). Pure game data, no estimate:
    GLOBALB PHYS wheel record +0x120 + i*0x30: z (+8) = hub height in the body's own frame, radius (+0x10); the tyre bottom is at z - radius, so the body
    origin lies d = mean(radius - z) over the 4 wheels above the contact plane (350Z 0.16 m). body_parts_ is unused (kept for the callers' signature).
    A few cars' records are not self-consistent (Navigator rear tyre top 2 cm over the arch ceiling): reported by the check, not corrected."""
    if not mounts: return 0.0
    return max(0.0, sum(m['radius'] - m['pos'][2] for m in mounts) / len(mounts))


def car_surface(car, body, wheel_items, tx, lmats):
    keys = car_texture_keys(body + [(q, r) for q, r in wheel_items if q is not None], tx)
    texs, cut = {}, set()
    for k in sorted(keys, key=str):
        try: texs[k] = tx.rgba(k)
        except Exception:          # noqa: BLE001 - an undecodable texture is drawn untextured
            continue
        if tx.cutout(k): cut.add(k)
    catl, rects = None, {}
    if texs:
        W, H, levels, rects = pack_atlas(texs, CAR_ATLAS_PX, mips=CAR_MIPS, big={cartex.SKIN: CAR_SKIN_PX}, max_w=2048, max_h=2048)
        catl = (W, H, levels)
    tc = {'tex': tx, 'rects': rects, 'cut': cut, 'mats': lmats}
    return catl, tc, texs


def build_car(root, cid, paint=(200, 20, 30), vinyl=None, mphy=False):
    car = cid.upper()
    items, _m = carparts.build(root, car, paint)
    rec = carparts.phys_record(root, car)
    P, order = phys_values(rec)
    mphy_vals = None      # nfsu2pack-16: per-race-type handling from the player's own SPEED2.EXE, ONLY when the request negotiates it (--mphy; default off = the pack of every older request is byte-identical)
    if mphy:
        try:
            with open(find_dir(root, 'SPEED2.EXE'), 'rb') as fh: mphy_vals = nfsu2_physics.mphy_values(fh.read(), struct.unpack_from('<f', rec, 0x2D0)[0], version=2 if mphy == 2 else 1)
        except (OSError, FileNotFoundError, struct.error): mphy_vals = None
    lift = ride_lift([p for p, r in items if r == 'body'], order)       # carfix4: body (not wheels / brakes) rides this high above the tyre ground plane
    for i, m in enumerate(order): P[P_WHEEL + i * 4 + 1] = m['radius'] - lift       # y slot = hub height in the BODY frame (the world lifts cockpit / cut box by radius - y)
    g = Geo()
    body = [(p, r) for p, r in items if r in ('body', 'brake')]
    shd = None
    ow = carparts.own_wheels(ug2geom.parse(open(find_dir(root, 'CARS', car, 'GEOMETRY.BIN'), 'rb').read()), car)
    try: gb = open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
    except (OSError, FileNotFoundError): gb = b''
    # carlook (nfsu2pack-5, docs/carlook.md): the car's own textures in a car atlas (CATL), per-vertex rects in VREC (paint: x = -1 - rect x),
    # light-material envmap levels in VFLG [2] / [3], badges as decal mesh (XMS3 role 12), paint material params (PNTM)
    tx = cartex.CarTextures.load(root, car, find_dir, gb)
    vin = None
    if vinyl:
        # nfsu2pack-13 vinyls: one selected style (1..4 layer pieces) baked into the CATL skin overlay (docs/carlook.md)
        pack, parts, cols, part = vinyls.prepare(root, car, find_dir, gb, vinyl['id'], vinyl.get('group'), vinyl.get('colours'))
        tx.vinyl = (pack, parts, cols)
        vin = {'id': part['name'], 'stem': part['stem'], 'group': part['group'], 'layers': [p['stem'] for p in parts],
               'colours': [list(c) for c in cols], 'remap': part['remap']}
    lmats = cartex.materials(gb) if gb else {}
    wheel_items = [(ow['front_wheel'], 'wheel')] + ([(ow['rear_wheel'], 'wheel')] if ow['rear_wheel'] is not ow['front_wheel'] else [])
    shd = shadow_tex(tx, car, body)
    pl_item = plate_part(root, body, car)
    body = mount_exhaust(body)
    if pl_item is not None: body.append(pl_item)
    catl, tc, texs = car_surface(car, body, wheel_items, tx, lmats)
    # opaque + glass of the body
    for want_glass in (False, True):
        g.begin(ROLE_GLASS if want_glass else ROLE_BODY)
        for p, role in body:
            emit_car_part(g, p, role, paint, want_glass, (0.0, 0.0, lift if role == 'body' else 0.0), tc)
        g.end()
    # wheels: hub-local (rebuild the part at the origin; carparts.build placed it at the mount)
    # carfix: centred on the tyre middle (wheel_centre: the steer / spin pivot) = the mount (carfix3); the left side turns (wheel_flip)
    wc = carparts.wheel_centre(ow['front_wheel'])
    for i, m in enumerate(order):
        wp = ow['front_wheel'] if m['front'] else ow['rear_wheel']
        if wp is None: continue
        fl = carparts.wheel_flip(m)
        q = carparts.xform_part(carparts.shift_part(wp, -wc), (0.0, 0.0, 0.0), fl)
        x, y, _z = m['pos']; o = conv(x, y, m['radius'])         # carfix3: the mount IS the tyre centre (outer sidewall ~ fender lip)
        g.begin(ROLE_WHEEL, o, i)
        emit_car_part(g, q, 'wheel', paint, False, (0.0, 0.0, 0.0), tc, inside_out=True)
        g.end()
    # badges / logos (DECAL submeshes, DXT3 alpha): alpha-blended over the body (old loaders never see XMS3)
    g.begin(ROLE_DECAL)
    for p, role in body:
        emit_car_part(g, p, role, paint, False, (0.0, 0.0, lift if role == 'body' else 0.0), tc, decal=True)
    g.end()
    name = "%s %s" % (globalb_dump.parse(rec)['make'].title(), car)
    hud = hud_atlas(root)
    pl = None; pm = None
    try:
        db = paints.PartDB(gb); plist = paints.body_paints(gb, db)
        if plist:
            dflt, preset = paints.default_paint(gb, car, plist, db); pl = (plist, dflt)
            pm = [cartex.paint_params(lmats.get(p['material'])) for p in plist]
    except (OSError, FileNotFoundError, KeyError, struct.error, IndexError):
        pl = None; pm = None
    dec = sum(m[3] for m in g.meshes if m[4] == ROLE_DECAL) // 3
    return {'kind': KIND_CAR, 'geo': g, 'phys': P, 'mphy': mphy_vals, 'name': name, 'hud': hud, 'paints': pl, 'pntm': pm, 'catl': catl, 'shdw': shd,
            'stats': {'tris': len(g.idx) // 3, 'wheels': len(order), 'hud': len(hud[3]) if hud else 0, 'paints': len(pl[0]) if pl else 0,
                      'car_textures': len(texs), 'car_atlas': ('%dx%d' % catl[:2]) if catl else None, 'decal_tris': dec,
                      'skin': cartex.SKIN in texs, 'plate': pl_item is not None, 'shadow': ('%dx%d' % (shd['w'], shd['h'])) if shd else None,
                      'vinyl': vin,
                      'default_paint': ('%s %s (%s)' % (pl[0][pl[1]]['name'], pl[0][pl[1]]['rgb'], preset or 'first gloss')) if pl else None}}


def emit_car_part(g, p, role, paint, want_glass, off, tc=None, decal=False, inside_out=False):
    """tc None = the pre-carlook output (untextured, VFLG [1..3] 0: tune packs); decal = only the DECAL submeshes (badges) with their texture.
    inside_out: role 2 wheel / rim meshes are STORED with reversed winding + negated normals - the GSN1 convention the world's loader expects
    (GsvrNfsPack.FinishMesh flips every role-2 mesh back since nfsu2-vrfix; nfsu2pack-6 carfix keeps it so world 7 shows the fixed wheels as is)."""
    V = p['verts']; remap = {}
    for si, (cnt, texi, mati, start) in enumerate(p['subs']):
        name = carparts.mat_of(p, si)
        if name == 'CHROME' and 'MIRROR' in str(p.get('name', '')).upper(): name = 'MIRROR'     # nfsu2-int10-vis: the side-mirror GLASS is the chrome submesh of *_SIDE_MIRROR (350Z: 6 tris) = a blown-out white block; MIRROR = dark env glass
        rgb, alpha, kind = carparts.mat_style(name, paint)
        if decal:
            if name != 'DECAL' or tc is None: continue
        elif kind == 'skip': continue
        if role in ('wheel', 'brake') and name in ('PLAINNOTHING', 'WHEELBLUR'): continue
        if (kind == 'glass') != want_glass: continue
        rect = (0.0, 0.0, 0.0, 0.0); fl = CAR_PAINT if kind == 'paint' else CAR_CLASS.get(name, CAR_GLASS if kind == 'glass' else CAR_SOLID)
        flg = fl
        if tc is not None:
            slot = p['slots'][texi] if texi < len(p['slots']) else None
            k = tc['tex'].key_for(slot, name) if (slot is not None and kind != 'glass') else None
            r = tc['rects'].get(k) if k is not None else None
            if decal and r is None: continue
            if r is not None: rect = r
            emin, erng = cartex.env_bytes(tc['mats'].get(name))
            if decal: fl = CAR_DECAL
            flg = (fl, 1 if (k in tc['cut']) else 0, emin, erng)
        if kind == 'paint': rect = (-1.0 - rect[0], rect[1], rect[2], rect[3]) if rect[2] > 0 else (-1.0, 0.0, 0.0, 0.0)
        # vertex colour stays the MAT colour (old shaders draw it; the carlook shader takes the texture where the rect is set)
        col = (255, 255, 255, 255) if (kind == 'paint' or decal) else (rgb[0], rgb[1], rgb[2], int(alpha * 255))
        ix = p['idx']; remap.clear()
        for t in range(start, start + cnt - 2, 3):
            a, b, c = ix[t], ix[t + 1], ix[t + 2]
            if a == b or b == c or a == c: continue
            out = []
            for k2 in (a, b, c):
                if k2 not in remap:
                    v = V[k2]
                    nv = conv(v[3], v[4], v[5])
                    if inside_out: nv = (-nv[0], -nv[1], -nv[2])
                    remap[k2] = g.vert(conv(v[0] + off[0], v[1] + off[1], v[2] + off[2]), (v[7], v[8]), rect, col, nv, flg)
                out.append(remap[k2])
            if inside_out: g.tri(out[0], out[1], out[2])           # stored inside out (the loader reverses role 2)
            else: g.tri(out[0], out[2], out[1])                    # reflection -> reverse winding


# ───────────────────────── tune pack (garage options of one car, docs/tuning.md) ─────────────────────────
TUNE_REC = '<24s4B2i4Bff'          # 48 B
TC_RIM, TC_SPOILER, TC_NEON, TC_BODYKIT = 1, 2, 3, 4
TC_HOOD, TC_HEAD, TC_TAIL, TC_WIDE, TC_BASE = 5, 6, 7, 8, 9        # nfsu2.tunep.<car> only (swappable stock parts + the base body without them)
TC_PARTS = ((TC_HOOD, tuning.S_HOOD), (TC_HEAD, tuning.S_HEAD), (TC_TAIL, tuning.S_TAIL), (TC_WIDE, tuning.S_BODY))
TUNE_MAX_OPTIONS = 512


def tune_tag(cat, opt, side=0):
    return (cat << 16) | (opt << 1) | side


def spoiler_mount(parts, car):
    """Heuristic spoiler mount in NFS car space (x fwd): x = rear edge of the body + 0.55, z = top of the trunk lid / body there (|y| < 0.5).
    -> (x, y, z). The game's own per-car attach points are not decoded yet (docs/tuning.md open item)."""
    body = [p for p in carparts.body_parts(parts, car) if any(k in p['name'] for k in ('_BODY_A', '_TRUNK_A', '_REAR_BUMPER_A'))]
    if not body: return (-1.9, 0.0, 0.9)
    rear = min(p['bmin'][0] for p in body)
    x = rear + 0.55; top = None
    for p in body:
        if '_REAR_BUMPER' in p['name']: continue
        for v in p['verts']:
            if abs(v[1]) < 0.5 and rear + 0.25 <= v[0] <= rear + 0.85 and (top is None or v[2] > top): top = v[2]
    return (x, 0.0, top if top is not None else 0.9)


def build_tune(root, cid, paint=(200, 20, 30), kits=False, swap=False):
    car = cid.upper()
    gb = open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
    # Reject inapplicable requests before touching shared tuning libraries.
    tuning.catalog(gb, car)
    db = paints.PartDB(gb)
    parts = ug2geom.parse(open(find_dir(root, 'CARS', car, 'GEOMETRY.BIN'), 'rb').read())
    spl = ug2geom.parse(open(find_dir(root, 'CARS', 'SPOILER', 'GEOMETRY.BIN'), 'rb').read())
    spl_by = {p['name']: p for p in spl}
    wdir = find_dir(root, 'CARS', 'WHEELS')
    libs = {}; libparts = {}
    for f in sorted(os.listdir(wdir)):
        if f.upper().startswith('GEOMETRY_') and f.upper().endswith('.BIN'):
            ps = ug2geom.parse(open(os.path.join(wdir, f), 'rb').read())
            libs[f[9:-4].upper()] = {p['hash'] for p in ps}; libparts[f[9:-4].upper()] = {p['name']: p for p in ps}
    cat = tuning.catalog(gb, car, {p['hash'] for p in parts}, {p['hash'] for p in spl}, libs, db=db)
    ow = carparts.own_wheels(parts, car)
    wp = ow['front_wheel']
    radius = max(abs(wp['bmax'][0]), abs(wp['bmin'][0])) if wp else 0.33
    wc = carparts.wheel_centre(wp)          # carfix: rims sit in the car pack's centred wheel frame (centre on the mount)
    mount = spoiler_mount(parts, car)
    g = Geo(); recs = []; kit_glass = {}
    # rims: per style the size whose outer radius is closest to the car's stock wheel; 2 meshes (left / right hand, hub-local)
    for oi, r in enumerate(cat['rims']):
        lib = libparts[r['brand']]; best = None
        for inch, asp, stem in r['sizes']:
            p = lib.get(stem + '_A')
            if p is None: continue
            rad = max(abs(p['bmax'][0]), abs(p['bmin'][0]))
            if best is None or abs(rad - radius) < best[0]: best = (abs(rad - radius), inch, p)
        if best is None: continue
        _d, inch, p = best
        ia = []
        for side in (0, 1):
            q = carparts.xform_part(carparts.shift_part(p, -wc), (0.0, 0.0, 0.0), side == 0)          # side 0 = left (tags 0 / 2) turns: carparts.wheel_flip
            g.begin(ROLE_WHEEL, (0.0, 0.0, 0.0), tune_tag(TC_RIM, oi, side)); emit_car_part(g, q, 'wheel', paint, False, (0.0, 0.0, 0.0), inside_out=True); g.end()
            ia.append(len(g.meshes) - 1 if g.meshes and g.meshes[-1][7] == tune_tag(TC_RIM, oi, side) else -1)
        if ia[0] >= 0 and ia[1] >= 0: recs.append((r['name'], TC_RIM, r['level'], 0, inch, ia[0], ia[1], (0, 0, 0)))
    # spoilers: library parts are in a car-like frame (x fwd, y lateral, z up, base at z 0)
    for s in cat['spoilers']:
        if s['style'] == 0: recs.append(('STOCK', TC_SPOILER, 0, 1, 0, -1, -1, (0, 0, 0))); continue
        p = spl_by.get(s['geo'] + '_A')
        if p is None: continue
        g.begin(ROLE_BODY, (0.0, 0.0, 0.0), tune_tag(TC_SPOILER, s['style'], 0)); emit_car_part(g, p, 'body', paint, False, (0.0, 0.0, 0.0)); g.end()
        if g.meshes and g.meshes[-1][7] == tune_tag(TC_SPOILER, s['style'], 0):
            recs.append((s['name'], TC_SPOILER, s['level'], 0, 0, len(g.meshes) - 1, -1, (0, 0, 0)))
    for i, n in enumerate(cat['neon']):
        recs.append((n['name'], TC_NEON, n['level'], (1 if i == 0 else 0) | (2 if n['pulse'] else 0), 0, -1, -1, tuple(n['rgb'])))
    if kits:        # nfsu2pack-19: only the spec nfsu2.tunek.<car> carries body kits; nfsu2.tune.<car> stays the old pack byte for byte
        # Full opaque-body replacements preserve the stock car until the tune pack arrives.
        # Mesh B replaces badges/plate decals, reserved +40 references glass. No guessed kit count.
        items, mounts = carparts.build(root, car, paint)
        stock = [(p, r) for p, r in items if r in ('body', 'brake')]
        lift = ride_lift([], mounts)
        stock_plate = plate_part(root, stock, car)
        stock = mount_exhaust(stock)
        if stock_plate is not None: stock.append(stock_plate)
        tx = cartex.CarTextures.load(root, car, find_dir, gb)
        wheels = [(ow['front_wheel'], 'wheel')]
        if ow['rear_wheel'] is not ow['front_wheel']: wheels.append((ow['rear_wheel'], 'wheel'))
        _atlas, tc, _textures = car_surface(car, stock, [(p, r) for p, r in wheels if p is not None], tx, cartex.materials(gb))
        if swap:
            swh = tuning.swap_hashes(car); swap_set = {h for hs in swh.values() for h in hs}
        recs.append(('STOCK', TC_BODYKIT, 0, 1, 0, -1, -1, (0, 0, 0)))
        for oi, kit in enumerate(cat['bodykits']):
            replacement = tuning.kit_parts(parts, car, kit)
            if replacement is None or all('_KIT00_' in p['name'] for p in replacement): continue
            body = [(p, r) for p, r in items if r in ('body', 'brake') and
                    not (r == 'body' and p['hash'] in {ug2geom.bhash(car + '_KIT00_' + suffix + '_A') for _, suffix in tuning.KIT_SLOTS})]
            body += [(p, 'body') for p in replacement]
            plate = plate_part(root, body, car)
            body = mount_exhaust(body)
            if plate is not None: body.append(plate)
            if swap: body = [(p, r) for p, r in body if p.get('hash') not in swap_set]          # tunep: hood / lights / widebody set come from their own records
            indices = []
            for side in (0, 1, 2):
                tag = (TC_BODYKIT << 16) | (oi << 2) | side
                # Both records live in MESH (role 0). They are assigned explicitly by Tune,
                # never auto-rendered; keeping them here preserves TUNE mesh indices.
                g.begin(ROLE_BODY, (0, 0, 0), tag)
                for p, role in body:
                    emit_car_part(g, p, role, paint, side == 2, (0, 0, lift if role == 'body' else 0), tc, decal=side == 1)
                g.end()
                indices.append(len(g.meshes) - 1 if g.meshes and g.meshes[-1][7] == tag else -1)
            if indices[0] >= 0:
                kit_glass[len(recs)] = indices[2]
                recs.append((kit['name'], TC_BODYKIT, kit['level'], 0, 0, indices[0], indices[1], (0, 0, 0)))
        if swap:
            # nfsu2pack tunep: base body without the swappable parts + one record per option of hood / headlights / tail lights / widebody.
            def emit_set(plist, tag, want_glass):
                g.begin(ROLE_BODY, (0, 0, 0), tag)
                for p in plist: emit_car_part(g, p, 'body', paint, want_glass, (0, 0, lift), tc)
                g.end()
                return len(g.meshes) - 1 if g.meshes and g.meshes[-1][7] == tag else -1
            tid = tuning.car_type_ids(db, [r[:0x20].split(b'\0')[0].decode('latin1') for r in globalb_dump.records(gb)])[car]
            geoh = {p['hash'] for p in parts}; byhash = {p['hash']: p for p in parts}
            opts = tuning.part_options(db, car, tid, geoh)
            base = [(p, r) for p, r in stock if p.get('hash') not in swap_set]
            btag = (TC_BASE << 16)
            g.begin(ROLE_BODY, (0, 0, 0), btag)
            for p, role in base: emit_car_part(g, p, role, paint, False, (0, 0, lift if role == 'body' else 0), tc)
            g.end()
            bi = len(g.meshes) - 1 if g.meshes and g.meshes[-1][7] == btag else -1
            if bi >= 0:
                g.begin(ROLE_BODY, (0, 0, 0), btag | 2)
                for p, role in base: emit_car_part(g, p, role, paint, True, (0, 0, lift if role == 'body' else 0), tc)
                g.end()
                kit_glass[len(recs)] = len(g.meshes) - 1 if g.meshes and g.meshes[-1][7] == btag | 2 else -1
                recs.append(('BASE', TC_BASE, 0, 0, 0, bi, -1, (0, 0, 0)))
            for tcat, slot in TC_PARTS:
                shop0 = tuning.SWAP_CATEGORY[slot][0]
                stock_set = [p for p, r in items if r == 'body' and p['hash'] in swh[slot]]
                def add(name, level, flag, shop, plist, oi, cache):
                    key = tuple(id(p) for p in plist)
                    if key not in cache:
                        tag = (tcat << 16) | (oi << 2)
                        a = emit_set(plist, tag, False)
                        cache[key] = (a, emit_set(plist, tag | 2, True) if a >= 0 else -1)
                    a, gl = cache[key]
                    if a < 0 and not flag: return          # a STOCK record may stay empty (the car has no such stock part)
                    kit_glass[len(recs)] = gl
                    recs.append((name, tcat, level, flag, shop, a, -1, (0, 0, 0)))
                cache = {}
                if not opts[slot] and not stock_set: continue          # the car has no such slot
                add('STOCK', 0, 1, shop0, stock_set, 0, cache)
                for oi, o in enumerate(opts[slot], 1):
                    add(o['name'], o['level'], 0, o['shop'], [byhash[h] for h in o['hashes']], oi, cache)
    recs = recs[:TUNE_MAX_OPTIONS]
    tb = b''.join(struct.pack(TUNE_REC, n.encode('latin1')[:23], c, lv, fl, inch, ma, mb, rgb[0], rgb[1], rgb[2], 0, 0.0, 0.0)
                  for n, c, lv, fl, inch, ma, mb, rgb in recs)
    # Category 4 uses the previously reserved +40 word as an i32 glass mesh.
    tb = bytearray(tb)
    for i, record in enumerate(recs):
        if kits and record[1] >= TC_BODYKIT: struct.pack_into('<i', tb, i*48+40, kit_glass.get(i, -1))
    tb = bytes(tb)
    # carfix4: the spoiler mount was measured on the raw body; the car pack's body rides lift higher over the tyre ground plane
    try:
        rec_t = carparts.phys_record(root, car)
        lift_t = ride_lift(carparts.body_parts(parts, car), sorted(carparts.wheel_mounts(rec_t), key=lambda m: (not m['front'], not m['left'])))
    except (KeyError, OSError, struct.error): lift_t = 0.0
    mu = conv(mount[0], mount[1], mount[2] + lift_t)
    tm = [mu[0], mu[1], mu[2], radius, 0.0, 0.0, 0.0, 0.0]
    name = "%s tuning" % car.title()
    cnt = {k: sum(1 for r in recs if r[1] == k) for k in (TC_RIM, TC_SPOILER, TC_NEON, TC_BODYKIT)}
    if swap: cnt.update({k: sum(1 for r in recs if r[1] == k) for k in (TC_HOOD, TC_HEAD, TC_TAIL, TC_WIDE, TC_BASE)})
    return {'kind': KIND_TUNE, 'geo': g, 'name': name, 'tune': (tb, len(recs)), 'tmnt': tm,
            'stats': {'tris': len(g.idx) // 3, 'rims': cnt[TC_RIM], 'spoilers': cnt[TC_SPOILER], 'neon': cnt[TC_NEON], 'meshes': len(g.meshes),
                      'bodykits': cnt[TC_BODYKIT], **({'hoods': cnt[TC_HOOD], 'headlights': cnt[TC_HEAD], 'taillights': cnt[TC_TAIL], 'widebody': cnt[TC_WIDE], 'base': cnt[TC_BASE]} if swap else {}), 'bodykits_catalog': len(cat['bodykits']), 'tyre_radius': round(radius, 3), 'spoiler_mount': [round(v, 3) for v in mount]}}


# ───────────────────────── textured world geometry (rooms, tracks) ─────────────────────────
ROLE_OF_CLASS = {CL_ADD: ROLE_ADD, CL_BLEND: ROLE_BLEND, CL_SKY: ROLE_SKY}


PAN_GLOW_EDGE = 600.0     # nfsu2-int10-vis: panorama / vista additive cards with a triangle edge over this (m) are dropped (see emit_world_parts)


def emit_world_parts(g, parts, texrect, skip_keys, role, origin=(0.0, 0.0, 0.0), recentre=(0.0, 0.0, 0.0), classes=None, keymap=None, role_of=None, tag=0):
    """parts in NFS world space; texrect {key: rect}; one mesh for all parts (role). classes {key: CL_*} (nfsu2pack-2): only the submeshes whose
    class maps to `role` (ROLE_OF_CLASS, others = the opaque role) are emitted, with the class in VFLG. keymap {key: key} swaps textures (sky)."""
    g.begin(role, origin, tag)
    for p in parts:
        V = p['verts']; remap = {}
        # nfsu2-int10-vis: the game draws its PAN_* panorama cards (skyline, hills, ocean) and the XO_VISTA_SPOTLIGHT beams camera-centred, far behind
        # everything; here they are static world geometry, so their additive glow cards (2 km sprites 600 - 1400 m up) hung over the road as streaky
        # light blobs (a4002 / a4101 sky). Additive triangles of those parts with an edge > PAN_GLOW_EDGE are not emitted (the small flares stay).
        big_glow = role in (ROLE_ADD, ROLE_FAR_ADD) and str(p.get('name', '')).upper().startswith(('PAN_', 'XO_VISTA'))
        pan_add = role == ROLE_ADD and str(p.get('name', '')).upper().startswith('PAN_')      # nfs-city-track-dup (ClientSim layer toggle, a4012 in pool slot 1): additive PAN_* skyline / hill cards are static world geometry here (camera-centred in the game) and hung over the city as a streaky light band; with them off the sky is clean (blend cards + far ring keep the skyline)
        vista_beam = str(p.get('name', '')).upper().startswith('XO_VISTA')      # the spotlight beams (up to 870 m tall) likewise
        for cnt, texi, _mati, start in p['subs']:            # submesh +0x1C texture-slot index, +0x20 material index (docs/formats.md)
            key = p['slots'][texi] if texi < len(p['slots']) else None
            if keymap: key = keymap.get(key, key)
            if key in skip_keys: continue
            cls = classes.get(key, CL_OPAQUE) if classes is not None else 0
            if classes is not None:
                want = role_of(cls) if role_of else ROLE_OF_CLASS.get(cls, role if role in (ROLE_WORLD, ROLE_TURNTABLE) else -1)
                if want != role: continue
            rect = texrect.get(key, (0.0, 0.0, 0.0, 0.0))
            ix = p['idx']; remap.clear()
            if start >= len(ix): continue
            cnt = min(cnt, len(ix) - start)                  # a few L4RA submeshes run past their index buffer
            for t in range(start, start + cnt - 2, 3):
                a, b, c = ix[t], ix[t + 1], ix[t + 2]
                if a == b or b == c or a == c or max(a, b, c) >= len(V): continue         # (a few L4RA index buffers point past their vertices)
                if pan_add: continue
                if big_glow and (vista_beam or glow_cut(V[a], V[b], V[c])): continue
                out = []
                for k in (a, b, c):
                    if k not in remap:
                        v = V[k]; col = v[6]
                        rgba = ((col >> 16) & 255, (col >> 8) & 255, col & 255, (col >> 24) & 255 if classes is not None else 255)
                        remap[k] = g.vert(conv(v[0] - recentre[0], v[1] - recentre[1], v[2] - recentre[2]), (v[7], v[8]), rect, rgba, flg=cls)
                    out.append(remap[k])
                g.tri(out[0], out[2], out[1])
    g.end()


def glow_cut(a, b, c):
    """True when a triangle of game-space vertices (x, y, z, ...) has an edge longer than PAN_GLOW_EDGE"""
    for p, q in ((a, b), (b, c), (c, a)):
        if (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2 > PAN_GLOW_EDGE ** 2: return True
    return False


class RouteIndex:
    """spatial lookup of the route polyline for the preview (nfsu2pack-12): nearest route point within a few grid cells (a per-triangle scan
    over every route segment was ~30 M segment tests on a 10 km sprint). Deterministic: ties keep the earliest segment."""
    def __init__(self, pts, closed=True, cell=25.0):
        self.cell = cell
        n = len(pts)
        self.segs = [(pts[i][0], pts[i][1], pts[i][2], pts[(i + 1) % n][0], pts[(i + 1) % n][1], pts[(i + 1) % n][2])
                     for i in range(n if closed else n - 1)]
        self.grid = {}
        for k, (ax, ay, _az, bx, by, _bz) in enumerate(self.segs):
            for ix in range(int(math.floor(min(ax, bx) / cell)), int(math.floor(max(ax, bx) / cell)) + 1):
                for iy in range(int(math.floor(min(ay, by) / cell)), int(math.floor(max(ay, by) / cell)) + 1):
                    self.grid.setdefault((ix, iy), []).append(k)

    def nearest(self, x, y, reach):
        """-> (distance, nearest x, nearest y, route z there) or None when no route segment lies within `reach` metres."""
        c = self.cell; r = int(math.ceil(reach / c)) + 1
        cx, cy = int(math.floor(x / c)), int(math.floor(y / c))
        best = None; seen = set()
        for ix in range(cx - r, cx + r + 1):
            for iy in range(cy - r, cy + r + 1):
                for k in self.grid.get((ix, iy), ()):
                    if k in seen: continue
                    seen.add(k)
                    ax, ay, az, bx, by, bz = self.segs[k]; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy or 1e-9
                    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)); px, py = ax + dx * t, ay + dy * t
                    d = math.hypot(px - x, py - y)
                    if d <= reach and (best is None or d < best[0]): best = (d, px, py, az + (bz - az) * t)
        return best


def _seg_grid(segs, cell=40.0):
    g = {}
    for a, b in segs:
        for ix in range(int(math.floor(min(a[0], b[0]) / cell)), int(math.floor(max(a[0], b[0]) / cell)) + 1):
            for iy in range(int(math.floor(min(a[1], b[1]) / cell)), int(math.floor(max(a[1], b[1]) / cell)) + 1):
                g.setdefault((ix, iy), []).append((a, b))
    return g


def _crosses_wall(cx, cy, px, py, grid, cell=40.0):
    """the straight line from a road triangle centre to the route crosses one of the event's barrier walls (side-street branches end there)."""
    seen = set()
    for ix in range(int(math.floor(min(cx, px) / cell)) - 1, int(math.floor(max(cx, px) / cell)) + 2):
        for iy in range(int(math.floor(min(cy, py) / cell)) - 1, int(math.floor(max(cy, py) / cell)) + 2):
            for a, b in grid.get((ix, iy), ()):
                if (a, b) in seen: continue
                seen.add((a, b))
                if seg_cross((cx, cy), (px, py), a, b): return True
    return False


def _preview_road_parts(parts, texrect, skip_keys, classes):
    """ROAD-surface triangles of the event (submesh shader flag 0x40 = worldreflect; a stream without the flag word falls back to the ROAD
    material 0 / bStringHash('ROAD')). No vertex snapping: the triangles are used as stored, so the hologram shows the real road."""
    tris = []
    for p in parts:
        if p.get('tier', 0) != 0 or p.get('name', '').upper().startswith(('PAN', 'SKY')): continue
        V = p['verts']; ix = p['idx']; flags = p.get('subflags')
        for si, (cnt, texi, mati, start) in enumerate(p['subs']):
            if flags is not None and si < len(flags):
                if not (flags[si] & PREVIEW_ROAD_FLAG): continue
            else:
                mats = p.get('mats') or ()
                mat = mats[mati] if 0 <= mati < len(mats) else (0 if mati == 0 else None)
                if mati != 0 and mat != PREVIEW_ROAD_MAT: continue
            key = p['slots'][texi] if texi < len(p['slots']) else None
            if key in skip_keys: continue
            rect = texrect.get(key, (0.0, 0.0, 0.0, 0.0))
            cls = classes.get(key, CL_OPAQUE) if classes is not None else CL_OPAQUE
            if start >= len(ix): continue
            cnt = min(cnt, len(ix) - start)
            for t in range(start, start + cnt - 2, 3):
                a, b, c = ix[t], ix[t + 1], ix[t + 2]
                if a == b or b == c or a == c or max(a, b, c) >= len(V): continue
                tris.append(((V[a], V[b], V[c]), rect, cls))
    return tris


def _preview_corridor(tris, pts, closed, corridor, barrier_segs):
    """keep the road triangles within `corridor` metres of the route spline, except the ones cut off by an event barrier wall. The corridor
    is symmetric (both carriageways / travel directions) and no face is culled (branches are cut, not the opposite lane)."""
    if not pts: return tris
    ri = RouteIndex(pts, closed)
    bg = _seg_grid(barrier_segs) if barrier_segs else None
    out = []
    for tri, rect, cls in tris:
        cx = (tri[0][0] + tri[1][0] + tri[2][0]) / 3.0; cy = (tri[0][1] + tri[1][1] + tri[2][1]) / 3.0
        cz = (tri[0][2] + tri[1][2] + tri[2][2]) / 3.0
        hit = ri.nearest(cx, cy, corridor)
        if hit is None or abs(cz - hit[3]) > PREVIEW_ROAD_HEIGHT: continue
        if bg is not None and _crosses_wall(cx, cy, hit[1], hit[2], bg): continue
        out.append((tri, rect, cls))
    return out


def _preview_decimate(tris, target):
    """deterministic simplification: one triangle (the largest) per spatial cell, cells split by atlas rect; the cell starts at
    sqrt(road area / target) and grows x1.25 until <= target. -> (triangles, cell size m). No vertex is moved, so the kept surface is exactly
    the game's road."""
    if target <= 0: return [], 0.0
    if len(tris) <= target: return tris, 0.0
    lo = [1e18, 1e18]; hi = [-1e18, -1e18]; area_sum = 0.0
    for tri, _r, _c in tris:
        a, b, c = tri
        ux, uy = b[0] - a[0], b[1] - a[1]; vx, vy = c[0] - a[0], c[1] - a[1]
        area_sum += abs(ux * vy - uy * vx) * 0.5
        for v in tri:
            for k in (0, 1):
                if v[k] < lo[k]: lo[k] = v[k]
                if v[k] > hi[k]: hi[k] = v[k]
    ext = max(hi[0] - lo[0], hi[1] - lo[1], 1.0)
    cell = max(1.0, math.sqrt(area_sum / target)) if area_sum > 0 else max(1.0, ext / 600.0)
    while True:
        best = {}
        for tri, rect, cls in tris:
            cx = (tri[0][0] + tri[1][0] + tri[2][0]) / 3.0; cy = (tri[0][1] + tri[1][1] + tri[2][1]) / 3.0
            cz = (tri[0][2] + tri[1][2] + tri[2][2]) / 3.0
            key = (int(math.floor(cx / cell)), int(math.floor(cy / cell)), int(math.floor(cz / cell)), rect)
            a, b, c = tri
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]; vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            area = (uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2
            cur = best.get(key)
            if cur is None or area > cur[0]: best[key] = (area, (tri, rect, cls))
        if len(best) <= target or cell > ext * 2.0: break
        cell *= 1.25
    return [best[k][1] for k in sorted(best)], cell


def _pv_quad(tris, pts, rgba, rect):
    """two triangles, both windings (marker panels are visible from either side)."""
    a, b, c, d = pts
    tris += [((a, b, c), rgba, rect), ((a, c, d), rgba, rect), ((a, c, b), rgba, rect), ((a, d, c), rgba, rect)]


def _pv_gate(tris, p, heading, half_w, height, rgba, rect, beam_rgba=None, depth=0.45):
    """a start / finish / checkpoint gate: two vertical posts + a horizontal top beam, in NFS world xy (heading = atan2(dx, dy) of point_at)."""
    dx, dy = math.sin(heading), math.cos(heading); lx, ly = -dy, dx
    def P(lat, along, z): return (p[0] + lx * lat + dx * along, p[1] + ly * lat + dy * along, p[2] + z)
    for side in (-1.0, 1.0):
        lat = side * half_w
        _pv_quad(tris, [P(lat, -depth, 0.05), P(lat, depth, 0.05), P(lat, depth, height), P(lat, -depth, height)], rgba, rect)
    _pv_quad(tris, [P(-half_w, -depth, height), P(half_w, -depth, height), P(half_w, depth, height), P(-half_w, depth, height)],
             beam_rgba or rgba, rect)


def _pv_strip(tris, p, heading, half_w, depth, rgba, rect):
    dx, dy = math.sin(heading), math.cos(heading); lx, ly = -dy, dx
    def P(lat, along, z): return (p[0] + lx * lat + dx * along, p[1] + ly * lat + dy * along, p[2] + z)
    _pv_quad(tris, [P(-half_w, -depth, 0.06), P(half_w, -depth, 0.06), P(half_w, depth, 0.06), P(-half_w, depth, 0.06)], rgba, rect)


def _pv_pad(tris, x, y, z, theta, rgba, rect):
    dx, dy = math.cos(theta), math.sin(theta); lx, ly = -dy, dx
    def P(lat, along): return (x + lx * lat + dx * along, y + ly * lat + dy * along, z + 0.05)
    _pv_quad(tris, [P(-0.85, -1.35), P(0.85, -1.35), P(0.85, 1.35), P(-0.85, 1.35)], rgba, rect)


def _preview_markers(pts, closed, line_s, finish_s, grid, rect):
    """start grid pads (TrackPosMarkers / synth grid), start + finish gates and checkpoint gates every ~PREVIEW_CHECKPOINT_M of race length.
    All positions come from the event data: the route spline, the marker table and the catalog finish distance. -> [(tri, rgba, rect)]."""
    if not pts or line_s is None or rect is None: return []
    cum = [0.0]
    for i in range(1, len(pts)): cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1] + (math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) if closed else 0.0)
    if total <= 1.0: return []
    end_s = total if finish_s is None else finish_s
    if closed: end_s = line_s + total
    both = bool(closed)                 # a lap starts and finishes on the same line: one combined gate
    GREEN, WHITE, CYAN = (60, 255, 120, 255), (255, 255, 255, 255), (70, 170, 255, 255)
    tris = []
    p0, h0 = point_at(pts, cum, total, line_s, closed)
    if both:
        _pv_gate(tris, p0, h0, 6.0, 5.0, GREEN, rect, beam_rgba=WHITE)
        _pv_strip(tris, p0, h0, 6.0, 0.7, WHITE, rect)
    else:
        _pv_gate(tris, p0, h0, 6.0, 5.0, GREEN, rect)
        _pv_strip(tris, p0, h0, 6.0, 0.7, GREEN, rect)
        pe, he = point_at(pts, cum, total, end_s, closed)
        _pv_gate(tris, pe, he, 6.0, 5.0, WHITE, rect)
        _pv_strip(tris, pe, he, 6.0, 0.7, WHITE, rect)
    if grid:
        for x, y, z, th in grid.get('slots', ())[:8]:
            # markers carry the road height; a synthetic grid (SH drifts) has z = 0 -> use the route height at the nearest node
            zz = z
            near = min(pts, key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2)
            if abs(zz - near[2]) > 3.0: zz = near[2]
            _pv_pad(tris, x, y, zz, th, (40, 210, 110, 210), rect)
    length = max(0.0, end_s - line_s)
    if length > 40.0:
        n = min(PREVIEW_MAX_CHECKPOINTS, max(1, int(round(length / PREVIEW_CHECKPOINT_M))))
        for k in range(1, n + 1):
            s = line_s + length * k / (n + 1.0)
            if closed: s %= total
            pc, hc = point_at(pts, cum, total, s, closed)
            _pv_gate(tris, pc, hc, 5.0, 3.8, CYAN, rect)
    return tris


def emit_preview(g, parts, texrect, skip_keys, classes, recentre, target=PREVIEW_TRIS, route=None, closed=True, line_s=None,
                 finish_s=None, grid=None, barrier_segs=None, marker_rect=None):
    """lane nfsu2-tracks (rewritten nfsu2pack-12): the track hologram (role 13) is the event's REAL road, not a decimated piece of scenery.
    `route` = ordered NFS world nodes (x, y, z), `line_s` / `finish_s` = start line / finish distance along it, `grid` = TrackPosMarkers entry
    (NFS world), `barrier_segs` = the event's barrier walls (2D), `marker_rect` = atlas rect of the generated white marker texel. Road triangles:
    submesh flag 0x40 (or ROAD material when the stream has no flag word), within PREVIEW_ROAD_CORRIDOR of the route, not cut off by a barrier.
    Then one largest-area triangle per spatial cell (deterministic) until <= target triangles including the markers. -> (triangles, cell m)."""
    road = _preview_road_parts(parts, texrect, skip_keys, classes)
    if route is not None:
        road = _preview_corridor(road, route, closed, PREVIEW_ROAD_CORRIDOR, barrier_segs)
    marks = _preview_markers(route, closed, line_s, finish_s, grid, marker_rect) if route is not None else []
    if len(marks) > target: marks = marks[:target]
    road, cell = _preview_decimate(road, max(0, target - len(marks)))
    if not road and not marks: return 0, 0.0
    g.begin(ROLE_PREVIEW)
    for tri, rgba, rect in marks:
        ids = [g.vert(conv(v[0] - recentre[0], v[1] - recentre[1], v[2] - recentre[2]), (0.5, 0.5), rect, rgba, flg=CL_OPAQUE) for v in tri]
        g.tri(ids[0], ids[1], ids[2])
    for tri, rect, cls in road:
        ids = []
        for v in tri:
            col = v[6]
            ids.append(g.vert(conv(v[0] - recentre[0], v[1] - recentre[1], v[2] - recentre[2]), (v[7], v[8]), rect,
                              ((col >> 16) & 255, (col >> 8) & 255, col & 255, (col >> 24) & 255), flg=cls))
        g.tri(ids[0], ids[2], ids[1])
    g.end()
    return len(marks) + len(road), cell



def texture_set(packs, keys, max_px, stage, classes=None):
    """-> ({key: (w, h, rgba)}, skip_keys) for the slot keys used; SHD_ shadow blobs are skipped. classes: dict filled with {key: CL_*}
    (atlas alpha by class, header VFLG); None = the old opaque / DXT1 rule."""
    by = {}
    for t in packs:
        if 'pix' in t and t['key'] in keys and t['key'] not in by: by[t['key']] = t
    out, skip = {}, set()
    if REC is not None: REC.begin_textures()
    for n, (k, t) in enumerate(sorted(by.items())):
        nm = t['name'].upper()
        if nm.startswith('SHD_') or any(w in nm for w in SKIP_TEX):
            skip.add(k)
            if REC is not None: REC.texture_skip(k)
            continue
        cls = tex_class(t) if classes is not None else None
        try:
            out[k] = (t['w'], t['h'], tex_rgba(t, False, cls))
            if classes is not None: classes[k] = cls
            if REC is not None: REC.texture_source(k, t['w'], t['h'], t.get('fmt'), cls)
        except Exception:          # noqa: BLE001 - one undecodable texture must not stop the pack (drawn untextured)
            pass
        progress(stage, n + 1, len(by))
    return out, skip


def room_only_disc01_rim(p, parts):
    """nfs-lobby-polish: the room BIN holds three turntable discs (DISC01..03, 120 deg apart) and ONE PLATFORMBASE part with a rim (dark ring, 0.2 m high)
    round each of them. Only DISC01 is emitted (the car stands there), so the rims of DISC02 / DISC03 stayed behind as stray collidable curved strips
    left and right of the turntable. Triangles of PLATFORMBASE nearer to another disc than to DISC01 are dropped (every other part is returned as is)."""
    if p['name'] != 'PLATFORMBASE': return p
    cen = {}
    for q in parts:
        if q['name'].startswith('DISC') and q['verts']:
            xs = [v[0] for v in q['verts']]; ys = [v[1] for v in q['verts']]
            cen[q['name']] = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
    if 'DISC01' not in cen or len(cen) < 2: return p
    V, ix = p['verts'], p['idx']
    keep = [True] * len(ix)
    for t in range(0, len(ix) - 2, 3):
        tri = [V[k] for k in ix[t:t + 3] if k < len(V)]
        if len(tri) < 3: continue
        cx = sum(v[0] for v in tri) / 3.0; cy = sum(v[1] for v in tri) / 3.0
        near = min(cen, key=lambda n: (cx - cen[n][0]) ** 2 + (cy - cen[n][1]) ** 2)
        if near != 'DISC01': keep[t] = keep[t + 1] = keep[t + 2] = False
    if all(keep): return p
    newix = []; pos = {}
    for t in range(len(ix)):
        pos[t] = len(newix)
        if keep[t]: newix.append(ix[t])
    pos[len(ix)] = len(newix)
    subs = []
    for cnt, texi, mat, start in p['subs']:
        end = min(start + cnt, len(ix)); st = pos.get(start, len(newix))
        subs.append((pos[end] - st, texi, mat, st))
    q = dict(p); q['idx'] = newix; q['subs'] = subs
    return q


def build_room(root, rid, max_px=256):
    fn = next((f for f in os.listdir(find_dir(root, 'FRONTEND', 'PLATFORMS')) if f.lower() == rid + '.bin'), None)
    if fn is None: raise FileNotFoundError(rid)
    b = open(os.path.join(find_dir(root, 'FRONTEND', 'PLATFORMS'), fn), 'rb').read()
    parts = [trackdata.world_part(p) for p in ug2geom.parse(b) if p['verts'] and p['idx']]
    packs = [t for t in tpk.read_raw_packs(b) if t['name'] not in ('XPOS', 'XNEG', 'YPOS', 'YNEG', 'ZPOS', 'ZNEG')]
    keys = set(s for p in parts for s in p['slots'])
    cls = {}
    texs, skip = texture_set(packs, keys, max_px, 'textures', cls)
    W, H, levels, rects = pack_atlas(texs, max_px)
    g = Geo()
    disc = [p for p in parts if p['name'] == 'DISC01']
    rest = [p for p in parts if not p['name'].startswith('DISC')]
    rest = [room_only_disc01_rim(p, parts) for p in rest]
    emit_world_parts(g, rest, rects, skip, ROLE_WORLD, classes=cls)
    emit_world_parts(g, disc, rects, skip, ROLE_TURNTABLE, classes=cls)
    emit_world_parts(g, rest + disc, rects, skip, ROLE_ADD, classes=cls)
    emit_world_parts(g, rest + disc, rects, skip, ROLE_BLEND, classes=cls)
    return {'kind': KIND_ROOM, 'geo': g, 'atlas': (W, H, levels), 'name': os.path.splitext(fn)[0],
            'stats': {'tris': len(g.idx) // 3, 'textures': len(texs), 'atlas': '%dx%d' % (W, H)}}


# ───────────────────────── track ─────────────────────────
def _pin4(p, x, y):
    """Even-odd test of a 4-point polygon whose xy are flattened in p (x0, y0, x1, y1, ...). Same arithmetic as point_in_quad."""
    x0, y0, x1, y1, x2, y2, x3, y3 = p
    inside = False
    if (y0 > y) != (y3 > y) and x < (x3 - x0) * (y - y0) / ((y3 - y0) or 1e-9) + x0: inside = not inside
    if (y1 > y) != (y0 > y) and x < (x0 - x1) * (y - y1) / ((y0 - y1) or 1e-9) + x1: inside = not inside
    if (y2 > y) != (y1 > y) and x < (x1 - x2) * (y - y2) / ((y1 - y2) or 1e-9) + x2: inside = not inside
    if (y3 > y) != (y2 > y) and x < (x2 - x3) * (y - y3) / ((y2 - y3) or 1e-9) + x3: inside = not inside
    return inside


def point_in_quad(q, x, y):
    """q: 4 (x, y, z) points (may repeat: triangle). Even-odd test."""
    if len(q) == 4:
        return _pin4((q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1], q[3][0], q[3][1]), x, y)
    inside = False; n = len(q)
    for i in range(n):
        x1, y1 = q[i][0], q[i][1]; x2, y2 = q[i - 1][0], q[i - 1][1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-9) + x1: inside = not inside
    return inside


def _prepare_quad(q):
    """(xy flat for _pin4, bbox, [(a, b, c, det)] triangles, mean z) precomputed once per collision quad (same arithmetic as point_in_quad / quad_z)."""
    xy = (q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1], q[3][0], q[3][1]) if len(q) == 4 else None
    xs = [p[0] for p in q]; ys = [p[1] for p in q]
    tris = []
    for i in range(1, len(q) - 1):
        a, b, c = q[0], q[i], q[i + 1]
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        tris.append((a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2], det))
    return xy, (min(xs), max(xs), min(ys), max(ys)), tris, sum(p[2] for p in q) / len(q)


def _prep_z(prep, x, y):
    """quad_z on a _prepare_quad result."""
    _xy, _bb, tris, mean = prep
    for ax, ay, az, bx, by, bz, cx, cy, cz, det in tris:
        if abs(det) < 1e-9: continue
        l1 = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / det
        l2 = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / det
        l3 = 1 - l1 - l2
        if l1 >= -1e-6 and l2 >= -1e-6 and l3 >= -1e-6: return l1 * az + l2 * bz + l3 * cz
    return mean


def is_infinite(q):
    zs = [p[2] for p in q]
    return max(zs) - min(zs) >= 200.0


def is_wall(q):
    """infinite walls (z +-127) and quads steeper than ~55 deg. nfsu2pack-2 called every quad with > 1 m height range a wall: long ramps
    (L4RA 4011 s 1465-1495: 4.4 m over 40 m) lost their ground (respawn / path height had nothing to stand on)."""
    zs = [p[2] for p in q]
    if is_infinite(q): return True           # the -127..+127 infinite-wall marker (was max|z| >= 126: every quad on a hill above z 126 was a 'wall')
    if max(zs) - min(zs) <= 1.0: return False
    nx = ny = nz = 0.0
    for i in range(1, len(q) - 1):
        a, b, c = q[0], q[i], q[i + 1]
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]; vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        if cz < 0: cx, cy, cz = -cx, -cy, -cz
        nx += cx; ny += cy; nz += cz
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    return L < 1e-9 or nz / L < 0.57


def route_z_profile(nodes, closed, ground, seed=None):
    """node heights from a 1 m walk (node_z chain) so a synthetic drag-strip floor reached between two sparse Paths nodes
    raises / lowers the following nodes too (the old per-node nearest-centre fallback kept the drag route metres above the road).
    ground: [(flag, quad)] or a GroundGrid."""
    n = len(nodes); out = []
    prev = seed
    for i in range(n if closed else n - 1):
        ax, ay = nodes[i]; bx, by = nodes[(i + 1) % n]; L = math.hypot(bx - ax, by - ay); k = max(1, int(round(L)))
        z = node_z(ground, ax, ay, prev); out.append(z); prev = z
        for j in range(1, k):
            t = j / k; prev = node_z(ground, ax + (bx - ax) * t, ay + (by - ay) * t, prev)
    if not closed: out.append(node_z(ground, nodes[-1][0], nodes[-1][1], prev))
    return out


def densify_path(pts3, closed, ground, seed=None, step=3.0):
    """Resample the PATH nodes every `step` m and take each height from the ground walk (node_z).  Sparse Paths nodes (a
    drag / sprint can have 5-40 nodes over 2-10 km) interpolate linearly and end up up to ~1 m above / below the collision,
    which makes the car's py + 0.5 down 3 m probe miss even though the collision triangle is there.
    ground: [(flag, quad)] or a GroundGrid."""
    n = len(pts3); out = []; prev = seed
    for i in range(n if closed else n - 1):
        ax, ay, _az = pts3[i]; bx, by, _bz = pts3[(i + 1) % n]
        L = math.hypot(bx - ax, by - ay); k = max(1, int(round(L / step)))
        for j in range(k):
            t = j / k; x, y = ax + (bx - ax) * t, ay + (by - ay) * t
            z = node_z(ground, x, y, prev); prev = z; out.append((x, y, z))
    if not closed:
        x, y = pts3[-1][0], pts3[-1][1]; z = node_z(ground, x, y, prev); out.append((x, y, z))
    return out


CELLS_MAX = 4096              # bbox cells one quad / triangle may fill; more = a garbage / degenerate box, indexed separately


def _box_cells(xs, ys, cell):
    """(gx0, gx1, gy0, gy1) or None for a non-finite / absurd box (a broken vertex once asked for 1e35 cells)."""
    if not all(math.isfinite(v) for v in list(xs) + list(ys)):
        return None
    if max(abs(min(xs)), abs(max(xs)), abs(min(ys)), abs(max(ys))) > 1.0e7:
        return None
    gx0, gx1 = int(min(xs) // cell), int(max(xs) // cell)
    gy0, gy1 = int(min(ys) // cell), int(max(ys) // cell)
    if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > CELLS_MAX:
        return None
    return gx0, gx1, gy0, gy1


def _ground_cells(quads, cell=8.0):
    """quad point lookup grid (same 8 m cells as Ground.height) for the missing-floor scan. Boxes that cannot be a
    road quad (NaN, > 1000 km, > CELLS_MAX cells: a corrupt 0x134B01 vertex) go to the `big` list instead of
    filling billions of dict entries -> (grid, big)."""
    g, big = {}, []
    for f, q in quads:
        r = _box_cells([p[0] for p in q], [p[1] for p in q], cell)
        if r is None:
            big.append((f, q)); continue
        gx0, gx1, gy0, gy1 = r
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1): g.setdefault((gx, gy), []).append((f, q))
    return g, big


def _tri_nz(A, B, C):
    """z component of the unit normal of triangle ABC (1 = flat, 0 = vertical)"""
    ux, uy, uz = B[0] - A[0], B[1] - A[1], B[2] - A[2]; vx, vy, vz = C[0] - A[0], C[1] - A[1], C[2] - A[2]
    cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    n = math.sqrt(cx * cx + cy * cy + cz * cz) or 1e-9
    return abs(cz) / n


def _tri_z(A, B, C, x, y):
    """height of the plane of triangle ABC at (x, y) (flat fallback for a degenerate xy projection)"""
    d = (B[1] - C[1]) * (A[0] - C[0]) + (C[0] - B[0]) * (A[1] - C[1])
    if abs(d) < 1e-9: return (A[2] + B[2] + C[2]) / 3
    l1 = ((B[1] - C[1]) * (x - C[0]) + (C[0] - B[0]) * (y - C[1])) / d
    l2 = ((C[1] - A[1]) * (x - C[0]) + (A[0] - C[0]) * (y - C[1])) / d
    return l1 * A[2] + l2 * B[2] + (1 - l1 - l2) * C[2]


def synthetic_ground(keep, pts3, closed, ground_q, dz=3.0, sloped=False):
    """Fill route samples with no 0x34134 ground quad from the rendered road surface (nfsu2-dragfloor).

    The drag strips are built from TRN_RDP_DRAG* / TRN_RDP_RUNWAY / TEMP_ROAD solids whose surface exists only as rendered
    geometry (STREAML4R* 0x80134000/0x80134100); their 0x34134 collision quads are empty (or only the narrow rails of a
    train track).  For every 1 m route sample outside the collision quads, take the horizontal rendered triangles that cover
    that (x, y) and lie within dz of the route height (the surrounding collision / path height), and return them as synthetic
    ground quads.  Ground/road-ish parts only (shader flag 0x40 or ROAD / RUNWAY / TRACK / TEMP / DRAG / FOUNDATION /
    PARKINGLOT / GRASS in the object name), which keeps terrain shells, building roofs and moving props out.
    sloped (negotiated wc=1, nfsu2-city-fullload): ramps and bridges of the open city are rendered road chops that climb more than 1.2 m per triangle; with
    sloped=True a triangle is accepted when its normal is within ~40 deg of up and its height is read from its plane at the sample (default off = legacy).
    -> ([(0x11000000, [3 vertices])], number of samples that were missing)."""
    if not keep: return [], 0
    cells, big = _ground_cells(ground_q)
    def has_ground(x, y):
        return any(point_in_quad(q, x, y) for _f, q in list(cells.get((int(x // 8), int(y // 8)), ())) + big)
    # 1 m samples along the route (xy linear; z is only the reference for the vertical window)
    samples = []
    n = len(pts3)
    for i in range(n if closed else n - 1):
        ax, ay, az = pts3[i]; bx, by, bz = pts3[(i + 1) % n]
        L = math.hypot(bx - ax, by - ay); k = max(1, int(round(L)))
        if sloped and L > 150.0: continue          # a sector route jumps between road pieces: no samples over the jump
        for j in range(k):
            t = j / k; samples.append((ax + (bx - ax) * t, ay + (by - ay) * t, az + (bz - az) * t))
    missing = [p for p in samples if not has_ground(p[0], p[1])]
    if not missing: return [], 0
    # horizontal rendered ground triangles near the missing samples
    tris = {}; grid = {}; bigt = []
    for w in keep:
        nm = w.get('name', '').upper()
        if not (nm.startswith(('TRN', 'TEMP', 'ZPM')) or any(k in nm for k in ('ROAD', 'RUNWAY', 'TRACK', 'DRAG'))): continue
        V = w['verts']; idx = w['idx']
        for si, (cnt, _mat, _slot, start) in enumerate(w['subs']):
            flag = w['subflags'][si] if si < len(w['subflags']) else 0
            if not (flag & 0x40 or any(k in nm for k in ('ROAD', 'RUNWAY', 'TRACK', 'TEMP', 'DRAG', 'TUNNEL', 'UNDERPASS', 'FOUNDATION', 'PARKINGLOT', 'GRASS') + (('TERRAIN',) if sloped else ()))): continue
            cnt = min(cnt, len(idx) - start)
            for t in range(start, start + cnt - 2, 3):
                a, b, c = idx[t], idx[t + 1], idx[t + 2]
                if max(a, b, c) >= len(V): continue
                A, B, C = V[a], V[b], V[c]
                zs = (A[2], B[2], C[2])
                if max(zs) - min(zs) > 1.2:
                    if not sloped or _tri_nz(A, B, C) < 0.75: continue
                key = (round(A[0], 2), round(A[1], 2), round(A[2], 2), round(B[0], 2), round(B[1], 2), round(B[2], 2),
                       round(C[0], 2), round(C[1], 2), round(C[2], 2))
                if key in tris: continue
                tri = (A, B, C); tris[key] = tri
                r = _box_cells((A[0], B[0], C[0]), (A[1], B[1], C[1]), 8)
                if r is None:
                    bigt.append(tri); continue        # a corrupt box is still tested per sample, never rasterised
                gx0, gx1, gy0, gy1 = r
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1): grid.setdefault((gx, gy), []).append(tri)
    out = {}; hits = 0
    for x, y, zref in missing:
        found = False
        if sloped:
            # wc=1: the route height of a sample with no collision at all is only an interpolation (4-7 m off on the open-city hill roads): take the
            # rendered road / terrain triangle nearest to it (<= 12 m), one per sample, so stacked decks never both become ground
            best = None
            for A, B, C in list(grid.get((int(x // 8), int(y // 8)), ())) + bigt:
                if not point_in_quad([A, B, C], x, y): continue
                d = abs(_tri_z(A, B, C, x, y) - zref)
                if d <= 12.0 and (best is None or d < best[0]): best = (d, (A, B, C))
            if best is not None:
                found = True; out.setdefault(best[1], (0x13000000, list(best[1])))
            hits += found
            continue
        for A, B, C in list(grid.get((int(x // 8), int(y // 8)), ())) + bigt:
            z = (A[2] + B[2] + C[2]) / 3
            if abs(z - zref) > dz or not point_in_quad([A, B, C], x, y): continue
            found = True
            key = (A, B, C)
            # 0x13 top byte marks synthetic ground: node_z prefers it where the stream had no 0x34134 quad
            if key not in out: out[key] = (0x13000000, [A, B, C])
        hits += found
    return list(out.values()), len(missing)


def route_gap_m(pts3, closed, ground_q, rect=None, step=1.0):
    """metres of the route (1 m samples, jumps > 150 m skipped, only samples inside rect when given) with no drivable quad under them (nfsu2-city-fullload report)"""
    cells, big = _ground_cells(ground_q); n = len(pts3); gap = 0.0
    for i in range(n if closed else n - 1):
        ax, ay, _az = pts3[i]; bx, by, _bz = pts3[(i + 1) % n]; L = math.hypot(bx - ax, by - ay)
        if L > 150.0: continue
        k = max(1, int(round(L / step)))
        for j in range(k):
            t = (j + 0.5) / k; x = ax + (bx - ax) * t; y = ay + (by - ay) * t
            if rect is not None and not (rect[0] <= x < rect[2] and rect[1] <= y < rect[3]): continue
            if not any(point_in_quad(q, x, y) for _f, q in list(cells.get((int(x // 8), int(y // 8)), ())) + big): gap += L / k
    return round(gap, 1)


class GroundGrid:
    """spatial hash of ground quads for node_z (nfs-track-zindex): build it once per track and the 1 m / 3 m route walks only test the quads
    whose bbox covers the query cell instead of every collision quad of the stream.  Cells are filled in list order and a quad is filed in every
    bbox cell, so the candidate list is the linear scan's matching subset in the same order: node_z returns the same z (a point outside every
    quad still falls back to the full list for the nearest-centre pick)."""
    def __init__(self, quads, cell=32.0):
        self.cell = cell; self.quads = quads; self.g = {}
        self.big = []                                  # quads with a corrupt box: tested at every query, never rasterised
        self.pos = None                                # id(quad) -> linear index, built only for the recorder
        for f, q in quads:
            r = _box_cells([p[0] for p in q], [p[1] for p in q], cell)
            if r is None:
                self.big.append((f, q)); continue
            gx0, gx1, gy0, gy1 = r
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    self.g.setdefault((gx, gy), []).append((f, q))

    def near(self, x, y):
        cell = self.g.get((int(x // self.cell), int(y // self.cell)), ())
        return list(cell) + self.big if self.big else cell

    def index_of(self, q, default):
        """Linear-list index of a quad (only the recipe recorder asks; never used by a normal build)."""
        if self.pos is None:
            self.pos = {id(item): i for i, (_f, item) in enumerate(self.quads)}
        return self.pos.get(id(q), default)


def node_z(ground, x, y, prev):
    """height of the drivable surface under (x, y): the quad containing it whose z is closest to prev (None: highest).
    Synthetic ground (flag top byte 0x13, synthetic_ground) wins over a real quad at the same point: it is the rendered road
    that the stream's 0x34134 set left out, and the route must follow it rather than a nearby roof / bridge quad.
    `ground` is [(flag, quad)] or a GroundGrid (same result, only the quads of (x, y)'s cell are scanned)."""
    idx = ground if isinstance(ground, GroundGrid) else None
    best = None; syn = None; best_i = syn_i = None
    entries = idx.near(x, y) if idx is not None else ground
    for j, (f, q) in enumerate(entries):
        xs = [p[0] for p in q]; ys = [p[1] for p in q]
        if not (min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys)) or not point_in_quad(q, x, y): continue
        z = sum(p[2] for p in q) / 4
        if (f >> 24) == 0x13:
            if syn is None or (abs(z - prev) < abs(syn - prev) if prev is not None else z > syn):
                syn = z
                if REC is not None: syn_i = idx.index_of(q, j) if idx is not None else j
        elif best is None or (abs(z - prev) < abs(best - prev) if prev is not None else z > best):
            best = z
            if REC is not None: best_i = idx.index_of(q, j) if idx is not None else j
    if best is None: best, best_i = syn, syn_i          # synthetic ground only fills points with no real 0x34134 quad
    if best is None:     # outside every quad: nearest centre (full list: the pick is global, not cell-local)
        d = None
        for j, (f, q) in enumerate(idx.quads if idx is not None else ground):
            cx = sum(p[0] for p in q) / 4; cy = sum(p[1] for p in q) / 4; dd = (cx - x) ** 2 + (cy - y) ** 2
            if d is None or dd < d: d = dd; best = sum(p[2] for p in q) / 4; best_i = j
    if REC is not None: REC.node_z(NO_QUAD if best_i is None else best_i)
    return best if best is not None else 0.0


def project_on_path(pts, cum, x, y, closed=True):
    """closest point of the closed polyline (pts xy, cum distances; open: no closing piece) to (x, y) -> distance along it."""
    best = None; n = len(pts)
    for i in range(n if closed else n - 1):
        ax, ay = pts[i]; bx, by = pts[(i + 1) % n]; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy or 1e-9
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)); px, py = ax + dx * t, ay + dy * t
        d = (px - x) ** 2 + (py - y) ** 2
        if best is None or d < best[0]: best = (d, cum[i] + t * math.sqrt(L2))
    return best[1]


def point_at(pts3, cum, total, s, closed=True):
    """point + heading at distance s along the lap (closed: s wraps, the last node joins the first) or the open route (s clamped to [0, cum[-1]])"""
    n = len(pts3)
    if closed: s %= total
    else:
        s = min(max(s, 0.0), cum[-1]); total = cum[-1]
        if n > 1 and s >= cum[-1]:
            p, q = pts3[-2], pts3[-1]
            return pts3[-1], math.atan2(q[0] - p[0], q[1] - p[1])
    for i in range(n):
        a = cum[i]; b = cum[i + 1] if i + 1 < n else total
        if a <= s <= b:
            t = (s - a) / ((b - a) or 1e-9); p, q = pts3[i], pts3[(i + 1) % n]
            return tuple(p[k] + (q[k] - p[k]) * t for k in range(3)), math.atan2(q[0] - p[0], q[1] - p[1])
    return pts3[0], 0.0


def select_collision_regions(root, reg, nodes, closed, X0, X1, Y0, Y1, dist, margin):
    """Choose the STREAML4R?.BUN stream whose 0x34134 ground covers the event route (nfsu2-dragfloor).

    An event's Paths folder letter is its route / race family, not always the map stream that carries its road: the airport
    drag b4221 is stored in ROUTESL4RB but 100 % of its runway collision is in STREAML4RG (B has only the rendered runway and
    ~20 % incidental quads).  Take the stream with the most route samples on collision ground; the event's own stream is
    checked first and returned immediately when it already covers >= 98 % (no cross-stream read for ordinary tracks).
    -> [(region letter, base ground quads)] with one entry (or [] when no stream has ground)."""
    tdir = find_dir(root, 'TRACKS')
    files = sorted(f for f in os.listdir(tdir) if f.startswith('STREAML4R') and f.endswith('.BUN') and len(f) == len('STREAML4RB.BUN'))
    samples = []
    n = len(nodes)
    for i in range(n if closed else n - 1):
        ax, ay = nodes[i]; bx, by = nodes[(i + 1) % n]; L = math.hypot(bx - ax, by - ay); k = max(1, int(L // 5))
        for j in range(k): t = j / k; samples.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    if not samples: return []
    ev_fn = 'STREAML4R%s.BUN' % reg
    cands = []
    for fn in [ev_fn] + [f for f in files if f != ev_fn]:
        r = fn[len('STREAML4R')]
        try: b = open(os.path.join(tdir, fn), 'rb').read()
        except OSError: continue
        qs = [q for q in trackdata.collision_quads(b) if any(X0 - 20 < p[0] < X1 + 20 and Y0 - 20 < p[1] < Y1 + 20 for p in q[1])]
        qs = [q for q in qs if dist(sum(p[0] for p in q[1]) / 4, sum(p[1] for p in q[1]) / 4) <= margin + 40.0]
        # ground + the always-solid walls (low flag byte 0); walls of another event's barrier group are dropped
        base = [(f, q) for f, q in qs if not is_wall(q) or (f & 0xFF) == 0]
        if not base: continue
        cells, big = _ground_cells(base)
        hit = {i for i, (x, y) in enumerate(samples)
               if any(point_in_quad(q, x, y) for _f, q in list(cells.get((int(x // 8), int(y // 8)), ())) + big)}
        cands.append((r, base, hit))
        if r == reg and len(hit) >= 0.98 * len(samples):
            if REC is not None: REC.collision_regions([r])
            return [(r, base)]      # own stream is complete: no cross-read
    if not cands: return []
    # One stream only.  Merging the second-best stream is unsafe: the city has vertically stacked roads (A/D town decks
    # over the B industrial / train yard), so quads from the overlapping stream sit 10-20 m above the driven surface and
    # pull the route (b4211) off the drag strip.  Rendered geometry in the event stream is complete, so any remaining
    # route samples are filled by synthetic_ground below.
    r, base, _hit = max(cands, key=lambda c: len(c[2]))
    if REC is not None: REC.collision_regions([r])
    return [(r, base)]


def split_event_walls(quads, ev_ids):
    """collision quads -> (base quads, the event's own barrier walls, number of other events' barrier walls dropped). A barrier wall = a wall
    quad with a non-zero low flag byte (= its barrier group id, trackdata.barrier_groups); ground quads keep their id (L4RC stadium ground
    carries ids 6..11 too) and stay."""
    base, ev, dropped = [], [], 0
    for f, q in quads:
        i = f & 0xFF
        if i and is_wall(q):
            if i in ev_ids: ev.append((f, q))
            else: dropped += 1
        else: base.append((f, q))
    return base, ev, dropped


WALLCLIP_REV = 2       # content revision of the deck-clipped walls + sloped synthetic ground (companion cache key suffix -wc<REV>; companion/nfsu2.py WALLCLIP_REV must equal it)
WALLCLIP = False       # set per build by build(wallclip=...)
DECK_GAP = 3.0         # nfsu2-city-fullload: ground heights within 8 m of an infinite wall that differ by more than this belong to different decks
DECK_CHAIN_HOPS = 8    # a wall that sees two decks follows the deck of the nearest wall (along its connected wall chain) that sees only one


def _wall_xy(q):
    xy = []
    for p in q:
        if not any(abs(p[0] - a) + abs(p[1] - b) < 1e-3 for a, b in xy): xy.append((p[0], p[1]))
    return xy


def _near_ground(gcell, mx, my):
    near = []
    for gx in range(int((mx - 8.0) // 8), int((mx + 8.0) // 8) + 1):
        for gy in range(int((my - 8.0) // 8), int((my + 8.0) // 8) + 1): near += gcell.get((gx, gy), ())
    return [p for p in near if (p[0] - mx) ** 2 + (p[1] - my) ** 2 < 64.0]


def _deck_clusters(near, a, b):
    """near = [(x, y, z)] -> [[zmin, zmax, zmean, n, dmin]] sorted by z; clusters split where the sorted heights jump by more than DECK_GAP;
    dmin = xy distance of the nearest member to the wall segment a-b."""
    if not near: return []
    pts = sorted(near, key=lambda p: p[2]); groups = [[pts[0]]]
    for p in pts[1:]:
        if p[2] - groups[-1][-1][2] > DECK_GAP: groups.append([p])
        else: groups[-1].append(p)
    dx, dy = b[0] - a[0], b[1] - a[1]; L2 = dx * dx + dy * dy or 1e-9
    out = []
    for g in groups:
        d = 1e18
        for x, y, _z in g:
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / L2)); d = min(d, math.hypot(a[0] + dx * t - x, a[1] + dy * t - y))
        zs = [p[2] for p in g]; out.append([min(zs), max(zs), sum(zs) / len(zs), len(g), d])
    return out


def deck_wall_ranges(walls, gcell):
    """walls = [(a, b)] xy endpoints of the always-solid infinite walls; gcell = 8 m grid of the drivable quad centres.
    -> [(z0, z1) or None] extrusion range per wall. Same range as the legacy rule (min - 1 .. max + 3 of the ground within 8 m) where only one deck is
    near; where two decks lie within 8 m (bridge over a street, ramp over a road) the wall is clipped to ITS deck: the deck that the connected
    chain of walls follows (nearest wall with one deck), else the deck nearest to the wall. The top never reaches the next deck above."""
    n = len(walls); cl = []
    for a, b in walls: cl.append(_deck_clusters(_near_ground(gcell, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2), a, b))
    ends = {}
    for i, (a, b) in enumerate(walls):
        for p in (a, b): ends.setdefault((round(p[0] * 20), round(p[1] * 20)), []).append(i)
    adj = [[] for _ in range(n)]
    for lst in ends.values():
        for i in lst:
            for j in lst:
                if i != j: adj[i].append(j)
    out = [None] * n
    for i in range(n):
        c = cl[i]
        if not c: continue
        pick = 0
        if len(c) > 1:
            ref = None; seen = {i}; frontier = [i]
            for _hop in range(DECK_CHAIN_HOPS):
                nxt = []
                for u in frontier:
                    for v in sorted(adj[u]):
                        if v in seen: continue
                        seen.add(v); nxt.append(v)
                one = [cl[v][0][2] for v in nxt if len(cl[v]) == 1]
                if one: ref = one[0] if len(one) == 1 else sum(one) / len(one); break
                frontier = nxt
                if not frontier: break
            if ref is not None: pick = min(range(len(c)), key=lambda k: (abs(c[k][2] - ref), c[k][2]))
            else: pick = min(range(len(c)), key=lambda k: (round(c[k][4], 1), c[k][2]))
        z0, z1 = c[pick][0] - 1.0, c[pick][1] + 3.0
        if pick + 1 < len(c): z1 = max(min(z1, c[pick + 1][0] - 0.3), c[pick][1] + 0.5)
        out[i] = (z0, z1)
    return out


def collision_tris(quads, ground_for_walls, deck_clip=False):
    """-> (ground tris, wall tris) in NFS space. Ground quads -> 2 tris (degenerate skipped); infinite walls (z +-127) are extruded over the height
    range of the drivable quads within 8 m (min - 1 .. max + 3 m); walls are emitted double sided.
    deck_clip (nfsu2-city-fullload, negotiated wc=1): the extrusion is clipped to the wall's own deck (deck_wall_ranges) so a wall of the lower deck
    does not cut through the road above it; default off = byte-identical to the legacy packs."""
    ground, walls = [], []
    gcell = {}                                                # 8 m grid of the drivable quad centres: an infinite wall only looks at its 8 m
    for x, y, z in ground_for_walls:                          # neighbourhood instead of scanning every ground point (same points, same zs)
        gcell.setdefault((int(x // 8), int(y // 8)), []).append((x, y, z))
    dr = {}
    if deck_clip:
        inf = [(i, _wall_xy(q)) for i, (f, q) in enumerate(quads) if is_wall(q) and is_infinite(q)]
        inf = [(i, xy) for i, xy in inf if len(xy) >= 2]
        for (i, _xy), r in zip(inf, deck_wall_ranges([(xy[0], xy[1]) for _i, xy in inf], gcell)): dr[i] = r
    for qi, (f, q) in enumerate(quads):
        pts = []
        for p in q:
            if not pts or (abs(p[0] - pts[-1][0]) + abs(p[1] - pts[-1][1]) + abs(p[2] - pts[-1][2])) > 1e-4: pts.append(p)
        if len(pts) > 2 and pts[0] == pts[-1]: pts.pop()
        if not is_wall(q):
            for i in range(1, len(pts) - 1): ground.append((pts[0], pts[i], pts[i + 1]))
            continue
        if is_infinite(q):
            xy = []
            for p in q:
                if not any(abs(p[0] - a) + abs(p[1] - b) < 1e-3 for a, b in xy): xy.append((p[0], p[1]))
            if len(xy) < 2: continue
            mx, my = (xy[0][0] + xy[1][0]) / 2, (xy[0][1] + xy[1][1]) / 2
            near = []
            for gx in range(int((mx - 8.0) // 8), int((mx + 8.0) // 8) + 1):
                for gy in range(int((my - 8.0) // 8), int((my + 8.0) // 8) + 1): near += gcell.get((gx, gy), ())
            zs = [z for gx, gy, z in near if (gx - mx) ** 2 + (gy - my) ** 2 < 64.0]
            if not zs: continue
            z0, z1 = min(zs) - 1.0, max(zs) + 3.0
            if deck_clip and dr.get(qi): z0, z1 = dr[qi]
            a, b = xy[0], xy[1]
            A, B, C, D = (a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)
        else:
            if len(pts) < 3: continue
            A, B, C = pts[0], pts[1], pts[2]; D = pts[3] if len(pts) > 3 else None
            walls.append((A, B, C)); walls.append((A, C, B))
            if D: walls.append((A, C, D)); walls.append((A, D, C))
            continue
        walls += [(A, B, C), (A, C, D), (A, C, B), (A, D, C)]
    return ground, walls


# ── nfsu2pack-3 track scenery tiers (docs/look2.md) ──
FAR_R = 700.0          # far ring radius around the lap path (m): big buildings with the game's far-view LOD Z models
NEAR_PROP_A = 20.0     # small props (lights, trees, signs): LOD A within this distance of the path, LOD B up to PROP_R (tall ones: PROP_TALL_R)
PROP_R = 40.0
PROP_TALL_R = 60.0
FAR_MIN_H = 18.0       # far ring: instances at least this tall (skyline), trees excluded
STRUCT_PREFIX = ('TRN', 'XB', 'XW', 'ZPM', 'TEMP', 'PAN', 'UC', 'OSH', 'MEMARCH', 'MODERN', 'THE', 'CUSTOM', 'OBJECT', 'ON')
RSPN_STEP = 5.0        # respawn points along the lap (m)
PACK_BUDGET = 56 * 1024 * 1024                   # track pack target (bytes): the atlas size follows from what the geometry leaves (MAX_PACK is 100 MB)
TRACK_MAX_PX = 1024                              # nfsu2pack-10: event tracks keep the game's own texture size (largest in the install: 1024 x 128 / 512 x 512)
TRACK_GUTTER, TRACK_MIPS, TRACK_MAX_W = 8, 6, 4096   # DXT5 atlas: wrap gutter (a multiple of 4 = whole blocks), mip levels, max side
# lane nfsu2-tracks: long events (city sprints up to 10 km) - detail levels tried in order until the geometry estimate fits GEO_TARGET:
# (corridor margin m, far ring m, (LOD-A props m, props m, tall props m, smallest prop m)). The pack may then grow to PACK_MAX_LONG (atlas >= 2048 x 1024).
DETAIL = [(80.0, FAR_R, (20.0, 40.0, 60.0, 0.8)), (60.0, 450.0, (15.0, 30.0, 45.0, 1.2)), (45.0, 300.0, (10.0, 22.0, 35.0, 2.0)),
          (35.0, 200.0, (6.0, 15.0, 25.0, 3.0)), (28.0, 120.0, (0.0, 10.0, 18.0, 4.0))]
GEO_TARGET = 22 * 1024 * 1024
PACK_MAX_LONG = 60 * 1024 * 1024
ATLAS_SHRINK = [(1, 1, 1, 1), (1, 1, 2, 2), (1, 2, 2, 4), (1, 2, 4, 4), (1, 4, 4, 8), (2, 2, 4, 8), (2, 4, 4, 8), (2, 4, 8, 8), (2, 4, 8, 16), (4, 4, 8, 16), (4, 8, 16, 16)]
MARKER_MODEL = 'MARKER_DIRECTION_AID'     # GLOBAL/InGameCommon.bun: the blue 3D direction arrow (ARROW_MARKERA + SFX_NEONBARA neon edge)


def path_pairs(nodes, closed=True):
    """consecutive node pairs of the lap (closed: incl. last -> first) or of the open route"""
    return [(nodes[i], nodes[(i + 1) % len(nodes)]) for i in range(len(nodes) if closed else len(nodes) - 1)]


class PathDist:
    """distance (m, xy) from a point to the lap polyline (closed) or the open route. A 100 m segment grid keeps every other distance call to a
    few nearby segments; the rings expand only as far as the best distance found so the result is the exact nearest distance."""
    def __init__(self, nodes, reach, closed=True, cell=100.0):
        self.segs = path_pairs(nodes, closed)
        self.reach = reach; self.cell = cell; self.grid = {}
        for k, ((ax, ay), (bx, by)) in enumerate(self.segs):
            for gx in range(int(min(ax, bx) // cell), int(max(ax, bx) // cell) + 1):
                for gy in range(int(min(ay, by) // cell), int(max(ay, by) // cell) + 1): self.grid.setdefault((gx, gy), []).append(k)

    def __call__(self, x, y):
        cell = self.cell; cx, cy = int(x // cell), int(y // cell)
        best = 1e18; r = 0
        while True:
            if r == 0: cells = ((cx, cy),)
            else:
                cells = [(gx, cy - r) for gx in range(cx - r, cx + r + 1)] + [(gx, cy + r) for gx in range(cx - r, cx + r + 1)] \
                        + [(cx - r, gy) for gy in range(cy - r + 1, cy + r)] + [(cx + r, gy) for gy in range(cy - r + 1, cy + r)]
            for key in cells:
                for k in self.grid.get(key, ()):
                    (ax, ay), (bx, by) = self.segs[k]
                    dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy or 1e-9
                    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)); px, py = ax + dx * t - x, ay + dy * t - y
                    d = px * px + py * py
                    if d < best: best = d
            if best < 1e18 and (r * cell) ** 2 > best: break
            r += 1
            if r > 100000: break
        return math.sqrt(best)


def select_instances(secs, byh, shown, dist, X0, X1, Y0, Y1, margin, far, props=None, dcache=None):
    """scenery instances -> (near [(part world, name, inst, tier)], far [(part world, name)], barriers [(inst, model)], stats).
    tier: 0 road / terrain / structure, 1 prop. Hidden instances (flag 0x200) only when one of the event's groups shows them; the BW (reverse)
    start banner stays hidden (the lap runs forward)."""
    near, farl, bar = [], [], []
    pa, pr, pt, tiny = props if props else (NEAR_PROP_A, PROP_R, PROP_TALL_R, 0.8)
    st = {'hidden': 0, 'shown': 0, 'near': 0, 'far': 0, 'tiny': 0}
    if REC is not None: REC.begin_instances(secs)      # the last DETAIL level wins (earlier calls are estimates only)
    for sec in secs:
        for it in sec['insts']:
            bb = it['bb']
            if bb[3] < X0 - far or bb[0] > X1 + far or bb[4] < Y0 - far or bb[1] > Y1 + far: continue
            key = (sec['id'], it['idx'])
            on = key in shown
            if it['flags'] & scenery.HIDDEN and not on: st['hidden'] += 1; continue
            name, hA, hB, hZ, _r = sec['infos'][it['info']]
            nu = name.upper()
            if nu.startswith('SKYDOME') or (on and '_BW_' in nu): continue
            if on: st['shown'] += 1
            dx, dy, dz = bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]
            cx, cy = (bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2
            d = dcache.get(key) if dcache is not None else None
            if d is None:
                d = max(0.0, dist(cx, cy) - math.hypot(dx, dy) / 2)
                if dcache is not None: dcache[key] = d
            struct_ = on or nu.startswith(STRUCT_PREFIX) or (max(dx, dy) > 12.0 and not nu.startswith('XT_'))
            if d <= margin and (bb[3] >= X0 and bb[0] <= X1 and bb[4] >= Y0 and bb[1] <= Y1):
                if struct_: p = byh.get(hA) or byh.get(hB)
                else:
                    if max(dx, dy, dz) < tiny: st['tiny'] += 1; continue
                    if d <= pa: p = byh.get(hA) or byh.get(hB)
                    elif d <= pr or (dz >= 8.0 and d <= pt): p = byh.get(hB) or byh.get(hA)
                    else: continue
                if p is None: continue
                w = scenery.place(p, it); w['name'] = p['name']
                tier = 0 if struct_ else 1
                near.append((w, nu, it, tier)); st['near'] += 1
                if REC is not None: REC.instance(sec['id'], it['idx'], tier)
                if on and 'BARRIER' in nu: bar.append((it, p))
            elif d <= far and dz >= FAR_MIN_H and nu.startswith(('XB', 'TRN', 'PAN', 'UC')):
                p = byh.get(hZ) or (byh.get(hB) if not nu.startswith('TRN') else None) or (byh.get(hA) if nu.startswith('XB') else None)
                if p is None: continue
                w = scenery.place(p, it); w['name'] = p['name']
                farl.append((w, nu)); st['far'] += 1
                if REC is not None: REC.instance(sec['id'], it['idx'], 2)
    return near, farl, bar, st


def barrier_walls(bar, ground_q_pts):
    """race barrier instances -> double-sided collision walls (NFS world space) along the model's long axis, ground - 1 m .. top of the model."""
    out = []
    for it, p in bar:
        (x0, y0, z0), (x1, y1, z1) = p['bmin'], p['bmax']
        if x1 - x0 < y1 - y0:  # long axis = local y
            a, b = scenery.local_to_world(it, (x0 + x1) / 2, y0, 0.0), scenery.local_to_world(it, (x0 + x1) / 2, y1, 0.0)
        else:
            a, b = scenery.local_to_world(it, x0, (y0 + y1) / 2, 0.0), scenery.local_to_world(it, x1, (y0 + y1) / 2, 0.0)
        zb = it['pos'][2]
        A, B, C, D = (a[0], a[1], zb - 1.0), (b[0], b[1], zb - 1.0), (b[0], b[1], zb + z1), (a[0], a[1], zb + z1)
        out.append(((a[0], a[1]), (b[0], b[1]), (A, B, C, D)))
    return out


def seg_cross(p, q, r, s):
    """2D segments pq and rs intersect."""
    def o(a, b, c): return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = o(r, s, p), o(r, s, q), o(p, q, r), o(p, q, s)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


class Ground:
    """drivable ground quads + wall segments of the collision, 8 m grid. height(x, y, ref) = z of the ground quad containing (x, y) closest to ref."""
    def __init__(self, quads, extra_walls=()):
        self.g = {}; self.w = {}; self.gq = []; self.walls = []; self.gp = []
        for f, q in quads:
            xs = [p[0] for p in q]; ys = [p[1] for p in q]
            if is_wall(q):
                xy = []
                for p in q:
                    if not any(abs(p[0] - a) + abs(p[1] - b) < 1e-3 for a, b in xy): xy.append((p[0], p[1]))
                if len(xy) < 2: continue
                zs = [p[2] for p in q]
                if is_infinite(q):
                    self._addw(xy[0], xy[1], None)
                else:
                    self._addw(xy[0], xy[1], q)      # steep quad: sliced at the probe heights (an arch / sign above the road does not block)
                continue
            k = len(self.gq); self.gq.append((f, q)); self.gp.append(_prepare_quad(q))
            for gx in range(int(min(xs) // 8), int(max(xs) // 8) + 1):
                for gy in range(int(min(ys) // 8), int(max(ys) // 8) + 1): self.g.setdefault((gx, gy), []).append(k)
        for a, b, _quad in extra_walls: self._addw(a, b, None)

    def _addw(self, a, b, q):
        k = len(self.walls); self.walls.append((a, b, q))
        xs = [a[0], b[0]] + ([p[0] for p in q] if q else []); ys = [a[1], b[1]] + ([p[1] for p in q] if q else [])
        for gx in range(int(min(xs) // 8), int(max(xs) // 8) + 1):
            for gy in range(int(min(ys) // 8), int(max(ys) // 8) + 1): self.w.setdefault((gx, gy), []).append(k)

    def height(self, x, y, ref, tol=2.5):
        best = None
        for k in self.g.get((int(x // 8), int(y // 8)), ()):
            prep = self.gp[k]; xy, bb, _t, _m = prep
            if x < bb[0] or x > bb[1] or y < bb[2] or y > bb[3]: continue
            if not (_pin4(xy, x, y) if xy is not None else point_in_quad(self.gq[k][1], x, y)): continue
            z = _prep_z(prep, x, y)
            if abs(z - ref) <= tol and (best is None or abs(z - ref) < abs(best - ref)): best = z
        return best

    def wall_hit(self, poly, zc):
        """a wall segment crosses the closed 2D polygon (or lies inside it) at height zc .. zc + 1.2."""
        cells = set()
        xs = [p[0] for p in poly]; ys = [p[1] for p in poly]
        for gx in range(int(min(xs) // 8), int(max(xs) // 8) + 1):
            for gy in range(int(min(ys) // 8), int(max(ys) // 8) + 1): cells.update(self.w.get((gx, gy), ()))
        pq = [(p[0], p[1], 0) for p in poly]
        for k in cells:
            a, b, q = self.walls[k]
            segs = [(a, b)] if q is None else [sg for sg in (quad_slice(q, zc + h) for h in (0.3, 0.9)) if sg]
            for a, b in segs:
                for i in range(len(poly)):
                    if seg_cross(a, b, poly[i], poly[(i + 1) % len(poly)]): return True
                if point_in_quad(pq, a[0], a[1]): return True
        return False


def quad_slice(q, h):
    """horizontal cross-section of a (steep) quad at height h: the 2D segment between the edge crossings, None when h misses it."""
    pts = []
    n = len(q)
    for i in range(n):
        a, b = q[i], q[(i + 1) % n]
        if (a[2] - h) * (b[2] - h) <= 0 and a[2] != b[2]:
            t = (h - a[2]) / (b[2] - a[2]); pts.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    if len(pts) < 2: return None
    return pts[0], pts[-1]


def quad_z(q, x, y):
    """height of the quad's plane at (x, y): barycentric on the triangle (q0, qi, qi+1) containing the point, else the mean."""
    for i in range(1, len(q) - 1):
        a, b, c = q[0], q[i], q[i + 1]
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-9: continue
        l1 = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
        l2 = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
        l3 = 1 - l1 - l2
        if l1 >= -1e-6 and l2 >= -1e-6 and l3 >= -1e-6: return l1 * a[2] + l2 * b[2] + l3 * c[2]
    return sum(p[2] for p in q) / len(q)


CAR_HALF_L, CAR_HALF_W = 2.4, 1.1          # respawn footprint (a little larger than a 350Z: 4.3 x 1.8 m)


def respawn_points(pts3, cum, total, ground, step=RSPN_STEP, svals=None, zref=None, closed=True):
    """every `step` m along the lap: a spot whose car footprint (heading = the path) lies on flat drivable ground (all 15 probes within 0.2 m of the
    centre, no curb / median step), crosses no wall and is not raised above the road (medians and sidewalks are curbs above it: among the valid
    lateral offsets in the road layer the lowest surface wins, then the one closest to the AI path). -> list of (s, x, y, z, heading) NFS space, and
    the number of samples that needed a fallback (no valid spot within 12 m: the previous point)."""
    out = []; fails = 0
    if zref is None: zref = pts3[0][2]
    svals = list(svals) if svals is not None else [i * step for i in range(int(math.ceil(total / step - 1e-6)))]
    offs = [0.0] + [k * 0.5 * sg for k in range(1, 25) for sg in (1, -1)]
    for s in svals:
        (x, y, z0), _h = point_at(pts3, cum, total, s, closed)
        (xa, ya, _), _ = point_at(pts3, cum, total, s - 1.0, closed)
        (xb, yb, _), _ = point_at(pts3, cum, total, s + 1.0, closed)
        fx, fy = xb - xa, yb - ya; L = math.hypot(fx, fy) or 1.0; fx, fy = fx / L, fy / L
        nx, ny = -fy, fx
        layer = ground.height(x, y, zref, 3.0)
        ref = layer if layer is not None else zref
        cands = []
        for o in offs:
            cx, cy = x + nx * o, y + ny * o
            zc = ground.height(cx, cy, ref, 1.5)
            if zc is None: continue
            ok = True; probe = {}
            for lf in (-CAR_HALF_L, -CAR_HALF_L / 2, 0.0, CAR_HALF_L / 2, CAR_HALF_L):
                for ll in (-CAR_HALF_W, 0.0, CAR_HALF_W):
                    zz = ground.height(cx + fx * lf + nx * ll, cy + fy * lf + ny * ll, zc, 0.8)
                    if zz is None: ok = False; break
                    probe[(lf, ll)] = zz
                if not ok: break
            if not ok: continue
            # flat enough: grade <= 25 %, cross slope <= 12 %, every probe within 8 cm of that plane (a curb / median edge is a step)
            gf = (probe[(CAR_HALF_L, 0.0)] - probe[(-CAR_HALF_L, 0.0)]) / (2 * CAR_HALF_L)
            gl = (probe[(0.0, CAR_HALF_W)] - probe[(0.0, -CAR_HALF_W)]) / (2 * CAR_HALF_W)
            if abs(gf) > 0.25 or abs(gl) > 0.12: continue
            if any(abs(zz - zc - gf * lf - gl * ll) > 0.08 for (lf, ll), zz in probe.items()): continue
            poly = [(cx + fx * a + nx * b, cy + fy * a + ny * b) for a, b in ((-CAR_HALF_L - 0.3, -CAR_HALF_W - 0.3), (CAR_HALF_L + 0.3, -CAR_HALF_W - 0.3),
                                                                             (CAR_HALF_L + 0.3, CAR_HALF_W + 0.3), (-CAR_HALF_L - 0.3, CAR_HALF_W + 0.3))]
            if ground.wall_hit(poly, zc): continue
            cands.append((o, cx, cy, zc))
        if cands:
            zmin = min(c[3] for c in cands)
            low = [c for c in cands if c[3] <= zmin + 0.12]
            o, cx, cy, zc = min(low, key=lambda c: abs(c[0]))
            out.append((s, cx, cy, zc, math.atan2(fx, fy))); zref = zc
        else:
            fails += 1
            if out: out.append((s,) + out[-1][1:])
            else: out.append((s, x, y, ref, math.atan2(fx, fy)))
    return out, fails


def marker_model(root):
    """GLOBAL/InGameCommon.bun MARKER_DIRECTION_AID (model local, NFS axes) + its raw TPKs, or (None, [])."""
    try:
        b = open(find_dir(root, 'GLOBAL', 'InGameCommon.bun'), 'rb').read()
    except (OSError, FileNotFoundError):
        return None, []
    p = next((q for q in ug2geom.parse(b) if q['name'] == MARKER_MODEL and q['verts'] and q['idx']), None)
    try: packs = tpk.read_raw_packs(b)
    except Exception: packs = []        # noqa: BLE001
    return p, packs


def event_route(root, reg, ev):
    """lane nfsu2-tracks: the event's route over its Paths segment network (nfsu2_race.route_graph; catalog length + start marker) -> route dict
    (pts NFS xy, closed, line, finish, join, ratio, line_moved). Without catalog / markers the old chain (trackdata.path_order) as a closed lap."""
    pb = open(find_dir(root, 'TRACKS', 'ROUTESL4R' + reg, 'Paths%s.bin' % ev), 'rb').read()
    segs = trackdata.path_segments_buf(pb)
    info = mk = None
    try: info = nfsu2_race.read_catalog(open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()).get(int(ev))
    except (OSError, FileNotFoundError, ValueError, struct.error): pass
    try: mk = nfsu2_race.read_markers(open(find_dir(root, 'TRACKS', 'ROUTESL4R' + reg, 'TrackPosMarkersAll.bin'), 'rb').read()).get(int(ev))
    except (OSError, FileNotFoundError, ValueError, struct.error): pass
    r = None
    if info is not None or mk is not None:
        r = nfsu2_race.route_graph(segs, info['length'] if info else 0, mk, nfsu2_race.closed_kind(info))
    if r is None or len(r['pts']) < 4:
        pts = trackdata.path_order(segs)
        if mk: pts, _rev = nfsu2_race.orient_route(pts, mk)
        r = {'pts': pts, 'closed': True, 'line': None, 'finish': None, 'join': 6.0, 'ratio': 0.0, 'line_moved': False}
    r['markers'] = mk                          # nfsu2pack-12: the event's own start grid / line (preview markers)
    r['info'] = info                           # catalog entry (length / kind)
    return r


def pad_route_nodes(nodes, count=4):
    """A GSN1 PATH section needs at least `count` points, but a city tile can be one road edge cut apart at a
    cell border (a152 / a175 are 2-node spurs).  Insert midpoint points on the longest consecutive segment until
    the closed polyline has `count` nodes; the added nodes stay on the road and the closing segment is untouched."""
    out = list(nodes)
    while len(out) < count and len(out) > 1:
        i = max(range(len(out) - 1), key=lambda k: math.hypot(out[k + 1][0] - out[k][0], out[k + 1][1] - out[k][1]))
        a, b = out[i], out[i + 1]
        out.insert(i + 1, ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0))
    return out


def check_path_nodes(spec, nodes, route):
    """Validate the lap nodes of build_track -> warning text (or None), RuntimeError when the route is unusable.
    An event needs a real lap (>= 4 nodes). A city tile may be one road edge cut apart at a cell border: a152 / a175 are
    2-node spurs with no race route at all. The road piece is real, so the tile is kept and the spur is padded to a closed
    there-and-back lap (pad_route_nodes); only an empty / single-node tile route is an error."""
    kind = 'tile' if route is not None else 'event'
    if not nodes: raise RuntimeError("%s %s: no path nodes" % (kind, spec))
    if len(nodes) >= 4: return None
    if route is None: raise RuntimeError("event %s: no path nodes" % spec)
    if len(nodes) < 2: raise RuntimeError("tile %s: no path nodes" % spec)
    return "tile %s: only %d path nodes (short road spur); building the tile anyway" % (spec, len(nodes))


# ── shared city atlas (tools/shared_atlas.py; docs/nfsu2_city_atlas.md) ──
CITY_ATLAS_REV = 1                 # part of the negotiated cache keys ("-ca1"): bump when the layout or the render changes
CITY_ATLAS_GUTTER, CITY_ATLAS_MIPS, CITY_ATLAS_MAX_SIDE = 8, 8, 8192
CITY_ATLAS_MAX_BYTES = 88 * 1024 * 1024          # DXT5 + mips of the atlas pack (MAX_PACK is 100 MB)
# max texture px per use category (0 road / terrain, 1 structures, 2 props, 3 far ring only); the first scheme that fits the atlas wins (all 4 are
# native size for the typical facade: the city's textures are 256 px and smaller, a few strips 512 / 1024). Sky 512 and the marker 128 never shrink.
CITY_ATLAS_CAPS = [(512, 512, 256, 128), (512, 512, 128, 64), (512, 256, 128, 64), (256, 256, 128, 64), (256, 128, 64, 32)]
CITY_SKY_PX, CITY_MARKER_PX = 512, 128


def texture_packs(root, buf, mpacks):
    """textures of a track / tile build in lookup order (first definition of a key wins): stream TPKs, LOC4DYNTEX, the marker's, GLOBALB, GlobalTexturesNA."""
    packs = tpk.read_raw_packs(buf)
    try: packs += tpk.read_pack_cached(find_dir(root, 'TRACKS', 'LOC4DYNTEX.BIN'), version=VERSION)   # T6: decoded container cached per install
    except (OSError, FileNotFoundError, ValueError): pass
    packs += mpacks
    try: packs += tpk.read_raw_packs(open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read())
    except (OSError, FileNotFoundError): pass
    # nfsu2-globaltex: GLOBAL/GlobalTexturesNA.bin holds the shared billboard / ad textures (ADS_*), referenced by every region's stream
    # models but not in the stream TPKs.  Fallback source after the track / region packs (first definition of a key still wins).
    try: packs += tpk.read_raw_packs(open(find_dir(root, 'GLOBAL', 'GlobalTexturesNA.bin'), 'rb').read())
    except (OSError, FileNotFoundError): pass
    return packs


class CityAtlas:
    """The shared texture atlas of one city region: the layout (plan) + what the geometry packs need to use it (cls, skip, keymap) + the source
    textures for rendering it. Built by city_atlas_plan() from sizes and flags only - no pixel is decoded here."""
    pass


def city_atlas_plan(root, reg, buf=None, parts=None, secs=None, byh=None, packs=None, marker=None, sky=None):
    """-> CityAtlas for region `reg` (letter): every texture any streaming-tile model of the region can use, in ONE layout. Deterministic:
    the same install gives the same layout in the atlas pack and in every tile pack (both call this). Raises AtlasFull when no scheme fits."""
    import shared_atlas
    reg = reg.upper()
    if buf is None: buf = open(find_dir(root, 'TRACKS', 'STREAML4R%s.BUN' % reg), 'rb').read()
    if parts is None: parts = ug2geom.parse(buf)
    if byh is None:
        byh = {}
        for p in parts:
            if p['verts'] and p['idx']: byh.setdefault(p['hash'], p)
    if secs is None: secs = scenery.sections(buf)
    if marker is None: marker, mpacks = marker_model(root)
    else: mpacks = []
    if packs is None: packs = texture_packs(root, buf, mpacks)
    cat = {}
    def mark(p, c):
        if p is None: return
        for k in p['slots']: cat[k] = min(cat.get(k, 9), c)
    for sec in secs:                                  # the use category of every texture, from every instance of the region (select_instances' rules without the distances)
        for it in sec['insts']:
            if it['flags'] & scenery.HIDDEN: continue
            name, hA, hB, hZ, _r = sec['infos'][it['info']]
            nu = name.upper()
            if nu.startswith('SKYDOME'): continue
            bb = it['bb']; dx, dy, dz = bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]
            struct_ = nu.startswith(STRUCT_PREFIX) or (max(dx, dy) > 12.0 and not nu.startswith('XT_'))
            c0 = 0 if nu.startswith(('TRN', 'TEMP', 'ZPM')) else (1 if struct_ else 2)
            mark(byh.get(hA) or byh.get(hB), c0); mark(byh.get(hB), c0)
            if dz >= FAR_MIN_H and nu.startswith(('XB', 'TRN', 'PAN', 'UC')):
                mark(byh.get(hZ) or (byh.get(hB) if not nu.startswith('TRN') else None) or (byh.get(hA) if nu.startswith('XB') else None), 3)
    fixed = {}                                         # sky / marker textures: fixed size, never shrunk
    if marker is not None:
        for k in marker['slots']: fixed[k] = CITY_MARKER_PX
    if sky is None: sky = next((trackdata.world_part(p) for p in parts if p.get('name') == 'SKYDOME' and p['verts'] and p['idx']), None)
    keymap = {}
    if sky is not None:
        byname = {}
        for t in packs:
            if 'pix' in t: byname.setdefault(t['name'].upper(), t['key'])
        names = {t['key']: t['name'].upper() for t in packs if 'pix' in t}
        for k in sky['slots']:
            n = SKY_NIGHT.get(names.get(k, ''), None)
            if n and n in byname: keymap[k] = byname[n]
        for k in sky['slots']: fixed[keymap.get(k, k)] = max(fixed.get(keymap.get(k, k), 0), CITY_SKY_PX)
    want = set(cat) | set(fixed)
    by = {}
    for t in packs:                                    # first pack wins, exactly like texture_set
        if 'pix' in t and t['key'] in want and t['key'] not in by: by[t['key']] = t
    ca = CityAtlas(); ca.cls = {}; ca.skip = set(); ca.keymap = keymap; ca.tex = {}
    for k, t in sorted(by.items()):
        nm = t['name'].upper()
        if nm.startswith('SHD_') or any(w in nm for w in SKIP_TEX): ca.skip.add(k); continue
        ca.cls[k] = tex_class(t); ca.tex[k] = t
    plan = None
    for si, caps in enumerate(CITY_ATLAS_CAPS):
        sizes = {}
        for k, t in ca.tex.items():
            lim = fixed[k] if k in fixed else caps[cat.get(k, 0)]
            sizes[k] = shared_atlas.fit_size(t['w'], t['h'], lim)
        try:
            plan = shared_atlas.plan_atlas(sizes, CITY_ATLAS_GUTTER, CITY_ATLAS_MAX_SIDE, CITY_ATLAS_MAX_SIDE)
        except shared_atlas.AtlasFull:
            continue
        if plan.W * plan.H * 4 // 3 + 4096 > CITY_ATLAS_MAX_BYTES: plan = None; continue      # DXT5 1 B / texel + the mip chain
        ca.scheme = si; break
    if plan is None: raise AtlasFull("city textures do not fit a %d atlas of %d MB" % (CITY_ATLAS_MAX_SIDE, CITY_ATLAS_MAX_BYTES >> 20))
    ca.plan = plan; ca.rects = plan.rects
    return ca


def build_city_atlas(root, reg, out_stats=None):
    """the atlas pack of region `reg` (nfsu2.catlas.<r>): a GSN1 pack without geometry (kind 2) that carries the DXT5 atlas (ATLB, up to 8192 px) and its
    layout id (CAID). Level 0 passes the source DXT1 / DXT5 blocks through where the texture keeps its size."""
    ca = city_atlas_plan(root, reg)
    plan = ca.plan
    progress('textures', 0, 1)
    texs = {}
    for n, (k, t) in enumerate(sorted(ca.tex.items())):
        try: texs[k] = (t['w'], t['h'], tex_rgba(t, False, ca.cls[k]))
        except Exception: pass                         # noqa: BLE001 - one undecodable texture is filled grey, never a failed pack
        if n % 64 == 0: progress('textures', n + 1, len(ca.tex))
    progress('atlas', 0, 1)
    W, H, levels = shared_atlas.render_atlas(plan, texs, CITY_ATLAS_MIPS, downscale)
    del texs
    big = {k: max(plan.sizes[k]) for k in plan.sizes}   # passthrough only where the texture was not shrunk
    srcs = {k: t for k, t in ca.tex.items() if t.get('fmt') in (0x22, 0x26)}
    pblocks, pmask = atlas_passthrough_blocks(srcs, plan.rects, W, H, CITY_ATLAS_GUTTER, ca.cls, big, 1 << 30) if srcs else (None, None)
    bcache = {}
    for i in range(len(levels)):                      # one level at a time: the RGBA levels (250 MB for level 0) are dropped as soon as they are encoded
        levels[i] = dxt.encode_dxt5(levels[i], max(1, W >> i), max(1, H >> i), bcache, pblocks if i == 0 else None, pmask if i == 0 else None)
    n_pass = int(sum(pmask)) if pmask else 0
    del pblocks, pmask, bcache
    progress('atlas', 1, 1)
    g = Geo()
    pk = {'kind': KIND_ROOM, 'geo': g, 'atlas': (W, H, levels), 'atlas_dxt5': True, 'caid': shared_atlas.caid_section(plan), 'name': 'city atlas ' + reg.lower(),
          'stats': {'tris': 0, 'textures': len(plan.rects), 'atlas': '%dx%d' % (W, H), 'atlas_scheme': ca.scheme, 'atlas_caps': list(CITY_ATLAS_CAPS[ca.scheme]),
                    'skipped_textures': len(ca.skip), 'passthrough_blocks': n_pass, 'layout': plan.ident.hex()}}
    return pk


def build_track(root, spec, max_px=256, margin=80.0, far=FAR_R, route=None, origin=None, catlas=False, sector=None, wallclip=None):
    """route (nfsu2_city tiles): a closed xy walk over the road pieces of a streaming tile replaces the event lap (spec = region letter + any 4 digits,
    no start line / minimap); origin = (x, y, z) NFS world point that becomes Unity (0, 0, 0) so all tiles of the city share one frame.
    sector (nfsu2.sector.<r><n>, nfsu2-city-fullload): {'rect': (x0, y0, x1, y1) NFS world, 'dist': callable, 'chunk': metres} = a NON-overlapping part of the whole city: only the
    instances / collision quads whose centre lies in the rect, no respawns / sky / marker, world roles cut into chunk cells (one mesh per cell, tag = cell id,
    origin = cell centre in Unity metres); needs catlas and route = the road walks of the rect (one walk per connected piece, concatenated).
    catlas (tiles only, negotiated catlas=1): no atlas of its own - the rectangles come from the region's shared city atlas (city_atlas_plan) and the pack carries CAID."""
    reg, ev = spec[0].upper(), spec[1:]
    closed = True; rinfo = None
    wc = WALLCLIP if wallclip is None else bool(wallclip)      # nfsu2_city imports this file as a second module when it runs as __main__: the flag travels as a parameter
    if REC is not None and route is None: REC.track_ident(reg, ev)
    if route is None: max_px = max(max_px, TRACK_MAX_PX)      # nfsu2pack-10: event tracks take the game's full texture size (city tiles keep their small limit)
    if route is not None: nodes = list(route)
    else:
        rinfo = event_route(root, reg, ev)
        nodes, closed = rinfo['pts'], rinfo['closed']
    warning = check_path_nodes(spec, nodes, route)
    if warning:
        nodes = pad_route_nodes(nodes)
        print(warning, file=sys.stderr, flush=True)
    buf = open(find_dir(root, 'TRACKS', 'STREAML4R%s.BUN' % reg), 'rb').read()
    progress('parse', 0, 1)
    parts = ug2geom.parse(buf); progress('parse', 1, 1)
    byh = {}
    for p in parts:
        if p['verts'] and p['idx']: byh.setdefault(p['hash'], p)
    secs = scenery.sections(buf)
    try:
        l4r = open(find_dir(root, 'TRACKS', 'L4R%s.BUN' % reg), 'rb').read()
        grp, _n = scenery.groups(l4r); bnames = trackdata.barrier_groups(l4r)
    except (OSError, FileNotFoundError): grp = {}; bnames = []
    shown = scenery.event_shown(grp, ev)
    cn = nodes                                         # nfs-sprint-grid: corridor polyline = the route, plus the start grid / line of an OPEN event (sprint / drag grids sit 40-118 m before the first path node: no ground / walls there before)
    if not closed and rinfo is not None and rinfo.get('markers'):
        mkg = rinfo['markers']; sl = mkg['slots']
        cn = [(sum(q[0] for q in sl[4:8]) / 4.0, sum(q[1] for q in sl[4:8]) / 4.0), (sum(q[0] for q in sl[0:4]) / 4.0, sum(q[1] for q in sl[0:4]) / 4.0), (mkg['line'][0], mkg['line'][1])] + list(nodes)
    xs = [a for a, b in cn]; ys = [b for a, b in cn]
    X0, X1, Y0, Y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    if sector is not None:
        rx0, ry0, rx1, ry1 = sector['rect']; X0, X1, Y0, Y1 = min(X0, rx0 - margin), max(X1, rx1 + margin), min(Y0, ry0 - margin), max(Y1, ry1 + margin)
    quads = [q for q in trackdata.collision_quads(buf) if any(X0 - 20 < p[0] < X1 + 20 and Y0 - 20 < p[1] < Y1 + 20 for p in q[1])]
    dist = PathDist(cn, far, closed) if sector is None else sector['dist']
    if route is None:                                  # events: only the corridor (a long diagonal sprint's bbox holds 50k quads of the city)
        quads = [q for q in quads if dist(sum(p[0] for p in q[1]) / 4, sum(p[1] for p in q[1]) / 4) <= margin + 40.0]
    # collision WALLS with a non-zero low flag byte = the barrier group with that id (L4R?.BUN 0x3412f, trackdata.barrier_groups; L4RA 125 groups,
    # L4RC 11). The game switches on the running event's groups (BARRIERS_<ev> + PLAYER_BARRIERS_<ev>): those walls stay solid, every other
    # event's walls are dropped (they stand across side streets and intersections of other routes; free roam / city tiles: all dropped).
    # A pack without the table (older install layout): the nfsu2pack-3 fallback = drop all and wall the shown barrier instances (barrier_walls).
    ev_ids = trackdata.event_barrier_ids(bnames, ev) if (bnames and route is None) else set()
    base_ev, ev_walls, n_ev_walls = split_event_walls(quads, ev_ids)
    # nfsu2-dragfloor: the route may cross the map streams of other regions (Airport Drag b4221 is ROUTESL4RB but its
    # runway collision is STREAML4RG; Industrial Drag b4211 needs B + A/D).  Pick the streams that cover the route; keep
    # the event's own barrier walls from its own stream in every case.
    if route is None:
        sel = select_collision_regions(root, reg, nodes, closed, X0, X1, Y0, Y1, dist, margin)
        if not sel: sel = [(reg, base_ev)]
        quads = []
        for r, base in sel:
            quads += base if r == reg else [(f, q) for f, q in base if not is_wall(q) or (f & 0xFF) == 0]
        collision_regions = [r for r, _b in sel]
    else:
        quads = list(base_ev); collision_regions = [reg]
    if REC is not None: REC.collision_regions(collision_regions)
    def _wseg(q):
        xy = []
        for p in q:
            if not any(abs(p[0] - a) + abs(p[1] - b) < 1e-3 for a, b in xy): xy.append((p[0], p[1]))
        return xy
    ev_on_path = [(f, q) for f, q in ev_walls if any(seg_cross(a, b, na, nb)
                                                     for xy in [_wseg(q)] for j, a in enumerate(xy) for b in xy[j + 1:] for na, nb in path_pairs(nodes, closed))]
    quads += [fq for fq in ev_walls if fq not in ev_on_path]
    # the event's barrier walls as 2D cutting segments for the preview (side-street branches end at these walls; nfsu2pack-12). Walls that cross
    # the driven route itself (start / finish gates) are not cutting segments: they would cut the road the preview must show.
    barrier_segs = []
    for _f, q in ev_walls:
        if (_f, q) in ev_on_path: continue
        xy = _wseg(q)
        if len(xy) < 2: continue
        a, b = max(((xy[i], xy[j]) for i in range(len(xy)) for j in range(i + 1, len(xy))),
                   key=lambda s: (s[0][0] - s[1][0]) ** 2 + (s[0][1] - s[1][1]) ** 2)
        if math.hypot(a[0] - b[0], a[1] - b[1]) >= 1.0: barrier_segs.append((a, b))
    ground_q = [(f, q) for f, q in quads if not is_wall(q)]
    gidx = GroundGrid(ground_q)                        # nfs-track-zindex: one spatial index per track for every node_z walk below
    gpts = [(sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4, sum(p[2] for p in q) / 4) for f, q in ground_q]
    lvl = 0; dcache = {}
    for lvl, (mg, fr, props) in enumerate(DETAIL if route is None else DETAIL[:1]):
        mg = min(mg, margin); fr = min(fr, far)
        near, farl, bar, ist = select_instances(secs, byh, shown, dist, X0, X1, Y0, Y1, mg, fr, props, dcache)
        est = sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w, _nu, _it, _t in near) + sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w, _nu in farl)
        if est + len(quads) * 200 <= GEO_TARGET: break
    if REC is not None: REC.params_hook(lvl, max_px, far)
    if sector is not None:                              # non-overlap: an instance belongs to the sector that holds its centre
        rx0, ry0, rx1, ry1 = sector['rect']
        near = [t for t in near if rx0 <= (t[2]['bb'][0] + t[2]['bb'][3]) / 2 < rx1 and ry0 <= (t[2]['bb'][1] + t[2]['bb'][4]) / 2 < ry1]
        farl = [t for t in farl if rx0 <= sum(v[0] for v in t[0]['verts']) / len(t[0]['verts']) < rx1 and ry0 <= sum(v[1] for v in t[0]['verts']) / len(t[0]['verts']) < ry1]
    sel = []
    for w, nu, it, tier in near:
        px = [v[0] for v in w['verts']]; py = [v[1] for v in w['verts']]; pz = [v[2] for v in w['verts']]
        w['zr'] = (min(pz), max(pz)); w['xy'] = (min(px), max(px), min(py), max(py)); w['tier'] = tier; sel.append(w)
    sfn = (ev + '_STARTFINGRAPHIC', 'ZPM_' + ev + '_FW_STARTFINGRAPHIC')       # L4RC '4301_...', city events 'ZPM_<ev>_FW_...' (forward)
    sf = next((w for w in sel if w['name'].upper() in sfn), None)
    prev = sf['zr'][0] if sf else None
    pts3 = []
    for x, y in nodes:
        z = node_z(gidx, x, y, prev); prev = z; pts3.append((x, y, z))
    cum = [0.0]
    for i in range(1, len(pts3)): cum.append(cum[-1] + math.hypot(pts3[i][0] - pts3[i - 1][0], pts3[i][1] - pts3[i - 1][1]))
    total = cum[-1] + (math.hypot(pts3[0][0] - pts3[-1][0], pts3[0][1] - pts3[-1][1]) if closed else 0.0)
    if rinfo is not None and rinfo.get('line') is not None and (sf is None or rinfo.get('line_moved') or not closed):
        s_line = rinfo['line']                         # tracks: the TrackPosMarkers start line on the recovered route
    else:
        s_line = project_on_path(nodes, cum, (sf['xy'][0] + sf['xy'][1]) / 2, (sf['xy'][2] + sf['xy'][3]) / 2, closed) if sf else 0.0
    # roof slabs: flat objects over the path whose underside is > 3 m above every drivable quad under them (the open TRN_VL_TERRAIN02 layer)
    keep = []
    dropped = []
    for w in sel:
        x0, x1, y0, y1 = w['xy']; z0, z1 = w['zr']
        if z1 - z0 < 3.0:
            under = [gz for gx, gy, gz in gpts if x0 <= gx <= x1 and y0 <= gy <= y1]
            if under and z0 > max(under) + 3.0 and any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in nodes) and 'POWERLINE' not in w['name'].upper():
                dropped.append(w['name']); continue
        keep.append(w)
    # nfsu2-dragfloor: the drag strips' road surface is rendered geometry (TRN_RDP_DRAG* / RUNWAY / TEMP_ROAD) without
    # 0x34134 collision quads, so the car falls through.  Fill those route samples from the rendered ground triangles.
    gap_before = route_gap_m(pts3, closed, ground_q, sector['rect'] if sector is not None else None) if wc else None
    synth, synth_missing = synthetic_ground(keep, pts3, closed, ground_q, sloped=wc)
    if synth:
        quads += synth
        ground_q = [(f, q) for f, q in quads if not is_wall(q)]
        gidx = GroundGrid(ground_q)                    # the synthetic floor joins the index for the dense PATH walks
        gpts = [(sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4, sum(p[2] for p in q) / 4) for f, q in ground_q]
    gap_after = route_gap_m(pts3, closed, ground_q, sector['rect'] if sector is not None else None) if wc else None
    if route is None:
        # dense PATH: sparse Paths nodes (drag / sprint) put the linear height up to ~1 m off the collision between nodes
        zs = route_z_profile(nodes, closed, gidx, sf['zr'][0] if sf else None)
        pts3 = densify_path([(x, y, zs[i]) for i, (x, y) in enumerate(nodes)], closed, gidx, zs[0])
        cum = [0.0]
        for i in range(1, len(pts3)): cum.append(cum[-1] + math.hypot(pts3[i][0] - pts3[i - 1][0], pts3[i][1] - pts3[i - 1][1]))
        total = cum[-1] + (math.hypot(pts3[0][0] - pts3[-1][0], pts3[0][1] - pts3[-1][1]) if closed else 0.0)
    # recentre on the start line
    (sx, sy, sz), _h = point_at(pts3, cum, total, s_line, closed)
    O = tuple(origin) if origin is not None else (sx, sy, sz)
    # textures: stream TPKs + LOC4DYNTEX (compressed) + InGameCommon / GLOBALB raw TPKs
    marker, mpacks = marker_model(root)
    packs = texture_packs(root, buf, mpacks)
    if catlas:                                              # shared city atlas: the layout comes from sizes + flags of the whole region, no pixel decoded
        if route is None: raise ValueError('catlas needs a city tile (route)')
        if REC is not None: raise ValueError('--record-recipe does not support catlas tiles')
        sky = next((trackdata.world_part(p) for p in parts if p.get('name') == 'SKYDOME' and p['verts'] and p['idx']), None)
        ca = city_atlas_plan(root, reg, buf, parts, secs, byh, packs, marker, sky)
        rects, cls, skip, keymap = ca.rects, ca.cls, ca.skip, ca.keymap
        W, H, levels, shrink = ca.plan.W, ca.plan.H, None, CITY_ATLAS_CAPS[ca.scheme]
        lim = {}; texs = {}; n_texs = len(rects)
        geo_bytes = sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w in keep) + sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w, _nu in farl) \
            + len(quads) * (4 * 44 + 2 * 12) + (len(sky['verts']) * 44 if sky else 0) + 300000
    else:
        # per texture size limit + shrink category: 0 road / terrain (max_px), 1 structures (max_px), 2 props (max_px / 2), 3 far ring only (max_px / 4),
        # sky 512 and the marker 128 never shrink. The atlas (RGBA32 + 3 mips) gets what the geometry leaves of PACK_BUDGET; categories shrink
        # in the order far -> props -> structures -> road until it fits.
        lim = {}; cat = {}
        def want(k, px, c):
            if lim.get(k, 0) < px: lim[k] = px
            cat[k] = min(cat.get(k, 9), c)
        for w in keep:
            nm = w['name'].upper()
            c = 0 if nm.startswith(('TRN', 'TEMP', 'ZPM')) else (1 if w['tier'] == 0 else 2)
            for k in w['slots']: want(k, max_px if c < 2 else max(16, max_px // 2), c)
        for w, _nu in farl:
            for k in w['slots']: want(k, max(16, max_px // 4), 3)
        if marker is not None:
            for k in marker['slots']: want(k, 128, -1)
        sky = next((trackdata.world_part(p) for p in parts if p.get('name') == 'SKYDOME' and p['verts'] and p['idx']), None)
        keymap = {}
        if sky is not None:
            byname = {}
            for t in packs:
                if 'pix' in t: byname.setdefault(t['name'].upper(), t['key'])
            names = {t['key']: t['name'].upper() for t in packs if 'pix' in t}
            for k in sky['slots']:
                n = SKY_NIGHT.get(names.get(k, ''), None)
                if n and n in byname: keymap[k] = byname[n]
            for k in sky['slots']: want(keymap.get(k, k), 512, -1)
        cls = {}
        texs, skip = texture_set(packs, set(lim), max_px, 'textures', cls)
        srcs = {}
        seen = set()
        for t in packs:                                          # DXT1 / DXT5 sources that may go through the atlas unchanged (no decode/re-encode)
            k = t.get('key')
            if 'pix' in t and k in texs and k not in seen:       # first pack wins, exactly like texture_set's by{}
                seen.add(k)
                if t.get('fmt') in (0x22, 0x26): srcs[k] = t
        n_texs = len(texs)
        if route is None:                                        # nfsu2pack-12: one generated white texel for the vertex-coloured preview markers
            texs[PREVIEW_MARKER_TEX] = (8, 8, bytes((255, 255, 255, 255)) * 64)
            cls[PREVIEW_MARKER_TEX] = CL_OPAQUE
        if os.environ.get('NFSU2_ATLAS_DEBUG'):
            import collections as _c
            dd = _c.Counter((cat.get(k), min(lim[k], max(t[0], t[1]))) for k, t in texs.items())
            print('atlas debug', sorted(dd.items()), file=sys.stderr)
        progress('atlas', 0, 1)
        geo_bytes = sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w in keep) + sum(len(w['verts']) * 44 + len(w['idx']) * 4 for w, _nu in farl) \
            + len(quads) * (4 * 44 + 2 * 12) + (len(sky['verts']) * 44 if sky else 0) + 300000
        max_h = 4096
        if os.environ.get("NFSU2_GEO_DEBUG"): print("geo", round(geo_bytes / 1048576, 1), "MB near", len(keep), "far", len(farl), "quads", len(quads), file=sys.stderr)
        abytes = lambda W_, H_: W_ * H_ * 4 // 3                   # DXT5 = 1 B / texel, + the mip chain
        budget = PACK_BUDGET if geo_bytes + abytes(TRACK_MAX_W, 1024) <= PACK_BUDGET else min(PACK_MAX_LONG, geo_bytes + abytes(TRACK_MAX_W, 1024))
        while max_h > 256 and geo_bytes + abytes(TRACK_MAX_W, max_h) > budget: max_h -= 256
        shrink = None; shrink_i = None
        for shrink_i, sch in enumerate(ATLAS_SHRINK):
            big = {k: (v if cat.get(k, 0) < 0 else max(8, v // sch[cat.get(k, 0)])) for k, v in lim.items()}
            try:
                W, H, levels, rects = pack_atlas(texs, max_px, big=big, max_w=TRACK_MAX_W, max_h=max_h, gutter=TRACK_GUTTER, mips=TRACK_MIPS); shrink = sch; break
            except AtlasFull:
                continue
        if shrink is None: raise AtlasFull("track textures do not fit a %d x %d atlas" % (TRACK_MAX_W, max_h))
        progress('atlas', 1, 2)
        if REC is not None: REC.atlas_shrink(shrink_i)
        pblocks, pmask = atlas_passthrough_blocks(srcs, rects, W, H, TRACK_GUTTER, cls, big, max_px) if srcs else (None, None)
        if REC is not None: REC.texture_decisions(texs.keys(), W, H, pmask, TRACK_GUTTER)
        bcache = {}      # one block cache across the mip levels: a downscaled level repeats blocks of the level above
        # level 0 may pass source DXT1 / DXT5 blocks through; the mips are still built from the same RGBA levels as before.
        levels = [dxt.encode_dxt5(lv, max(1, W >> i), max(1, H >> i), bcache, pblocks if i == 0 else None, pmask if i == 0 else None)
                  for i, lv in enumerate(levels)]     # nfsu2pack-10: DXT5 atlas (section ATLB)
        progress('atlas', 2, 2)
    g = Geo()
    if sector is None:
        emit_world_parts(g, keep, rects, skip, ROLE_WORLD, recentre=O, classes=cls)
        emit_world_parts(g, keep, rects, skip, ROLE_ADD, recentre=O, classes=cls)
        emit_world_parts(g, keep, rects, skip, ROLE_BLEND, recentre=O, classes=cls)
    else:
        cells = {}; ch = float(sector.get('chunk', 125.0)); rx0, ry0 = sector['rect'][0], sector['rect'][1]
        ncol = int(math.ceil((sector['rect'][2] - rx0) / ch)) + 1
        for w in keep:
            cells.setdefault((int((((w['xy'][2] + w['xy'][3]) / 2 - ry0) // ch)) * ncol + int((((w['xy'][0] + w['xy'][1]) / 2 - rx0) // ch))), []).append(w)
        for cid in sorted(cells):                            # only the opaque world role is chunked (the bulk of the triangles); additive / blend / far stay ONE mesh per sector
            cx = rx0 + (cid % ncol + 0.5) * ch; cy = ry0 + (cid // ncol + 0.5) * ch
            emit_world_parts(g, cells[cid], rects, skip, ROLE_WORLD, origin=conv(cx - O[0], cy - O[1], 0.0), recentre=O, classes=cls, tag=cid)
        emit_world_parts(g, keep, rects, skip, ROLE_ADD, recentre=O, classes=cls)
        emit_world_parts(g, keep, rects, skip, ROLE_BLEND, recentre=O, classes=cls)
    if sky is not None and sector is None:
        m = sky['matrix']; sc = (m[12], m[13], m[14])
        emit_world_parts(g, [sky], rects, skip, ROLE_SKY, recentre=sc, classes={k: CL_SKY for k in cls}, keymap=keymap)
    fparts = [w for w, _nu in farl]
    far_role = lambda c: ROLE_FAR_ADD if c == CL_ADD else (-1 if c in (CL_BLEND, CL_SKY) else ROLE_FAR)
    emit_world_parts(g, fparts, rects, skip, ROLE_FAR, recentre=O, classes=cls, role_of=far_role)
    emit_world_parts(g, fparts, rects, skip, ROLE_FAR_ADD, recentre=O, classes=cls, role_of=far_role)
    if marker is not None and sector is None:
        emit_world_parts(g, [marker], rects, skip, ROLE_MARKER, classes=cls, role_of=lambda c: ROLE_MARKER)
    preview_grid = None
    if rinfo is not None:
        preview_grid = nfsu2_race.synth_markers(nodes, closed, s_line, 0.0) if rinfo.get('line_moved') else rinfo.get('markers')
    prev_tris, prev_cell = emit_preview(g, keep, rects, skip, cls, O, route=pts3, closed=closed, line_s=s_line,
                                        finish_s=(None if closed else (rinfo['finish'] if rinfo else None)),
                                        grid=preview_grid, barrier_segs=barrier_segs,
                                        marker_rect=rects.get(PREVIEW_MARKER_TEX)) if route is None else (0, 0.0)
    walls = barrier_walls(bar, gpts) if not bnames else []        # the real barrier collision (above) replaces the instance walls
    on_path = [wl for wl in walls if any(seg_cross(wl[0], wl[1], na, nb) for na, nb in path_pairs(nodes, closed))]
    walls = [wl for wl in walls if wl not in on_path]
    equads = quads
    if sector is not None:                              # non-overlap: a collision quad belongs to the sector that holds its centre (ground index + walls above saw the full box)
        rx0, ry0, rx1, ry1 = sector['rect']
        equads = [(f, q) for f, q in quads if rx0 <= sum(p[0] for p in q) / len(q) < rx1 and ry0 <= sum(p[1] for p in q) / len(q) < ry1]
    gt, wt = collision_tris(equads, gpts, deck_clip=wc)
    for _a, _b, (A, B, C, D) in walls: wt += [(A, B, C), (A, C, D), (A, C, B), (A, D, C)]
    g.begin(ROLE_COLLIDE)
    vid = {}
    def cv(p):
        k = (round(p[0], 3), round(p[1], 3), round(p[2], 3))
        if k not in vid: vid[k] = g.vert(conv(p[0] - O[0], p[1] - O[1], p[2] - O[2]))
        return vid[k]
    nw = len(gt)
    for i, tri_ in enumerate(gt + wt):
        P = [conv(p[0] - O[0], p[1] - O[1], p[2] - O[2]) for p in tri_]
        # ground: face up in Unity (cross(b-a, c-a).y > 0 with Unity's clockwise front face -> normal = cross(c-a, b-a)) ; walls keep both orders
        a, b, c = P
        ny = (c[2] - a[2]) * (b[0] - a[0]) - (c[0] - a[0]) * (b[2] - a[2])
        ia = cv(tri_[0]); ib = cv(tri_[1]); ic = cv(tri_[2])         # shared vertices (nfsu2pack-3: 3x smaller collision section)
        if ia == ib or ib == ic or ia == ic: continue
        if i >= nw or ny >= 0: g.tri(ia, ib, ic)
        else: g.tri(ia, ic, ib)
    g.end()
    path = array.array('f')
    for (x, y, z), c in zip(pts3, cum):
        u = conv(x - O[0], y - O[1], z - O[2]); path.extend((u[0], u[1], u[2], c))
    progress('respawn', 0, 1)
    gr = Ground(quads, walls)
    rsp, rfail = respawn_points(pts3, cum, total, gr, closed=closed) if sector is None else ([], 0)      # a sector's route jumps between road pieces: no respawn points
    rspn = array.array('f')
    for s, x, y, z, hd in rsp:
        u = conv(x - O[0], y - O[1], z - O[2]); du = conv(math.sin(hd), math.cos(hd), 0.0)
        rspn.extend((s, u[0], u[1], u[2], math.atan2(du[0], du[2])))
    progress('respawn', 1, 1)
    (bx, by, bz), hdg = point_at(pts3, cum, total, s_line - 8.0, closed)
    st = conv(bx - O[0], by - O[1], bz - O[2])
    # heading in Unity: direction (dx_u, dz_u) = conv(dx, dy, 0) = (-dy, 0, dx) -> yaw = atan2(dx_u, dz_u)
    (p1, _), (p2, _) = point_at(pts3, cum, total, s_line - 9.0, closed), point_at(pts3, cum, total, s_line - 7.0, closed)
    du = conv(p2[0] - p1[0], p2[1] - p1[1], 0.0); yaw = math.atan2(du[0], du[2])
    # the start pose: 8 m before the line, moved like a respawn point off a median / island onto flat road
    sp, sfail = respawn_points(pts3, cum, total, gr, svals=[(s_line - 8.0) % total if closed else max(0.0, s_line - 8.0)], zref=bz, closed=closed) if sector is None else ([], 1)
    if not sfail: st = conv(sp[0][1] - O[0], sp[0][2] - O[1], sp[0][3] - O[2])
    trak = [st[0], st[1], st[2], yaw, total, s_line, O[0], O[1], O[2], float(len(pts3)), float(len(quads)), float(len(keep)), 0, 0, 0, 0]
    rc = None
    try:
        if route is not None: raise ValueError('city tile: no race header')
        def _rf(k):
            if k == 'globalb': return open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
            return open(find_dir(root, 'TRACKS', 'ROUTESL4R' + reg, 'TrackPosMarkersAll.bin'), 'rb').read()
        rc = nfsu2_race.race_sections(_rf, ev, [(x, y) for x, y, _z in pts3], closed, total, s_line, conv, O, lambda x, y, z: gr.height(x, y, z),
                                      finish=(rinfo['finish'] if rinfo and not closed else None), drop_grid=bool(rinfo and rinfo.get('line_moved')))
    except (OSError, FileNotFoundError, ValueError, IndexError, struct.error):
        rc = None
    mapt = None
    try:
        mapt = track_map(open(find_dir(root, 'TRACKS', 'TRACKMAP%s.BIN' % ev), 'rb').read(), pts3, O)
    except (OSError, FileNotFoundError, ValueError, IndexError):
        pass
    roles = lambda r: sum(m[3] for m in g.meshes if m[4] == r) // 3
    dname = 'L4R%s event %s' % (reg, ev)
    if rc and rc.get('info') and rc['info'].get('name'): dname = rc['info']['name']      # the event's display name (NAME line 2, shown on the track board)
    return {'kind': KIND_TRACK, 'geo': g, **({'caid': shared_atlas.caid_section(ca.plan)} if catlas else {'atlas': (W, H, levels), 'atlas_dxt5': True}), 'path': path, 'trak': trak, 'name': dname, 'mapt': mapt,
            'rspn': rspn, 'grid': rc['grid'] if rc else None, 'race': rc['race'] if rc else None, 'rspd': rc['rspd'] if rc else None,
            'stats': {'tris': len(g.idx) // 3, 'render_tris': roles(ROLE_WORLD), 'collide_tris': len(gt) + len(wt),
                      'ground_tris': len(gt), 'wall_tris': len(wt), 'synthetic_ground_tris': len(synth), 'synthetic_ground_missing': synth_missing,
                      'textures': n_texs, 'missing_textures': len(set(lim) - set(texs) - skip),
                      'atlas': ('shared %dx%d' if catlas else '%dx%d') % (W, H), 'atlas_shrink': list(shrink), 'geo_estimate_mb': round(geo_bytes / 1048576, 1), 'objects': len(keep),
                      'instances': ist, 'event_walls_dropped': n_ev_walls, 'event_walls': len(ev_walls) - len(ev_on_path), 'event_walls_on_path': len(ev_on_path),
                      'event_barrier_groups': sorted(bnames[i] for i in ev_ids), 'collision_regions': collision_regions, 'barrier_walls': len(walls), 'barrier_walls_on_path': len(on_path),
                      'dropped_roof': dropped, 'nodes': len(pts3), 'lap_m': round(total, 1), 'start_line_m': round(s_line, 1), 'closed': closed,
                      'route_join': rinfo.get('join') if rinfo else None, 'route_ratio': round(rinfo['ratio'], 3) if rinfo else None,
                      'route_line_moved': bool(rinfo and rinfo.get('line_moved')), 'detail_level': lvl,
                      'preview_tris': prev_tris, 'preview_cell_m': round(prev_cell, 2),
                      'start_found': sf is not None, 'sky': sky is not None, 'add_tris': roles(ROLE_ADD), 'blend_tris': roles(ROLE_BLEND),
                      'far_tris': roles(ROLE_FAR) + roles(ROLE_FAR_ADD), 'marker_tris': roles(ROLE_MARKER),
                      'route_gap_m_before': gap_before, 'route_gap_m_after': gap_after, 'respawn_points': len(rsp), 'sector_chunks': len({m[7] for m in g.meshes if m[4] == ROLE_WORLD}) if sector is not None else 0, 'race_kind': nfsu2_race.KIND_NAMES[int(rc['race'][1])] if rc else None, 'race_grid': bool(rc and rc['grid']), 'respawn_fallbacks': rfail, 'map_fit': round(mapt[3][6], 3) if mapt else None}}


_DILATE_MASKS = {}


def _dilate2(mask, W, H):
    """two 4-neighbour dilation rounds on a 0/1 byte mask, exactly like the per-pixel loop (border pixels keep their value). Packed into an int
    (numpy-free bitboard): the whole image is four shifts / masks per round. Returns the packed byte string, read with (b[i >> 3] >> (i & 7)) & 1."""
    n = W * H
    key = (W, H)
    m = _DILATE_MASKS.get(key)
    if m is None:
        inside = 0
        for y in range(1, H - 1):
            for x in range(1, W - 1): inside |= 1 << (y * W + x)
        m = (inside, ((1 << n) - 1) ^ inside)
        _DILATE_MASKS[key] = m
    inside, outside = m
    bb = bytearray((n + 7) // 8)
    for i, v in enumerate(mask):
        if v: bb[i >> 3] |= 1 << (i & 7)
    bits = int.from_bytes(bb, 'little')
    for _ in range(2):
        bits = (bits & outside) | ((bits | (bits << 1) | (bits >> 1) | (bits << W) | (bits >> W)) & inside)
    return bits.to_bytes((n + 7) // 8, 'little')


def track_map(b, pts3, O, size=256):
    """TRACKMAP<ev>.BIN (one raw TPK texture, alpha unused) -> (w, h, rgba, [m0..m7]) with the affine Unity track-local (x, z) -> map uv. The map
    placement is not in the file: fit = 8 axis orientations x bright-pixel thresholds, bbox of the bright pixels onto the bbox of the lap path,
    then a local search on scale / offset maximising the share of path samples that land on bright pixels (route highlight)."""
    t = next(x for x in tpk.read_raw_packs(b) if 'pix' in x)
    rgba = bytearray(tpk.to_rgba(t)); W, H = t['w'], t['h']
    rgba[3::4] = b'\xff' * (W * H)
    lum = [(rgba[i] * 3 + rgba[i + 1] * 6 + rgba[i + 2]) // 10 for i in range(0, len(rgba), 4)]
    # path samples every ~4 m in Unity track-local x / z
    P = []
    n = len(pts3)
    for i in range(n):
        a = pts3[i]; c = pts3[(i + 1) % n]; L = math.hypot(c[0] - a[0], c[1] - a[1]); k = max(1, int(L / 4))
        for j in range(k):
            x = a[0] + (c[0] - a[0]) * j / k; y = a[1] + (c[1] - a[1]) * j / k
            P.append((-(y - O[1]), x - O[0]))
    xs = [p[0] for p in P]; zs = [p[1] for p in P]
    best = None
    for thr in (200, 150, 100, 70):
        mask = bytearray(1 if v >= thr else 0 for v in lum)
        cnt = sum(mask)
        if cnt < 30 or cnt > W * H // 4: continue
        # dilate by 2 px for scoring (bitboard)
        dil = _dilate2(mask, W, H)
        pix = [(i % W, i // W) for i in range(W * H) if mask[i]]
        px0, px1 = min(p[0] for p in pix), max(p[0] for p in pix); py0, py1 = min(p[1] for p in pix), max(p[1] for p in pix)
        nP = len(P)

        def score(m):
            hit = 0
            for x, z in P:
                u = m[0] * x + m[1] * z + m[2]; v = m[3] * x + m[4] * z + m[5]
                if 0 <= u < W and 0 <= v < H:
                    i = int(v) * W + int(u)
                    if (dil[i >> 3] >> (i & 7)) & 1: hit += 1
            return hit / nP
        for swap in (False, True):
            for sx in (1, -1):
                for sz in (1, -1):
                    A = zs if swap else xs; B = xs if swap else zs        # A -> pixel u, B -> pixel v
                    ra = (max(A) - min(A)) or 1.0; rb = (max(B) - min(B)) or 1.0
                    s = ((px1 - px0) / ra + (py1 - py0) / rb) / 2
                    ca, cb = (max(A) + min(A)) / 2, (max(B) + min(B)) / 2
                    cu, cv = (px0 + px1) / 2, (py0 + py1) / 2
                    def mk(s, du, dv):
                        a = s * sx; c = s * sz
                        if swap: return [0.0, a, cu + du - a * ca, c, 0.0, cv + dv - c * cb]
                        return [a, 0.0, cu + du - a * ca, 0.0, c, cv + dv - c * cb]
                    cur = (score(mk(s, 0, 0)), s, 0.0, 0.0)
                    for step in (8.0, 4.0, 2.0, 1.0, 0.5):
                        improved = True
                        while improved:
                            improved = False
                            for ds, du, dv in ((1.03, 0, 0), (1 / 1.03, 0, 0), (1, step, 0), (1, -step, 0), (1, 0, step), (1, 0, -step)):
                                c2 = (score(mk(cur[1] * ds, cur[2] + du, cur[3] + dv)), cur[1] * ds, cur[2] + du, cur[3] + dv)
                                if c2[0] > cur[0] + 1e-9: cur = c2; improved = True
                    if best is None or cur[0] > best[0]: best = (cur[0], mk(cur[1], cur[2], cur[3]))
    if best is None: raise ValueError("no map fit")
    m = best[1]
    # downscale to `size` and normalise the mapping
    img, w, h = bytes(rgba), W, H
    while w > size: img, w, h = downscale(img, w, h)
    mm = [m[0] / W, m[1] / W, m[2] / W, m[3] / H, m[4] / H, m[5] / H, best[0], 0.0]
    return (w, h, bytes(img), mm)


def hud_atlas(root):
    """HUD textures (HUD_TEX) from GLOBAL InGameRace / InGameCommon (raw TPKs) and HUD_CustomTextures_00 (compressed) -> (W, H, rgba, {name: rect}) or None."""
    found = {}
    for f, comp in (('InGameRace.bun', False), ('InGameCommon.bun', False), ('HUD_CustomTextures_00.bin', True)):
        try: b = open(find_dir(root, 'GLOBAL', f), 'rb').read()
        except (OSError, FileNotFoundError): continue
        try: L = tpk.read_pack(b) if comp else tpk.read_raw_packs(b)
        except Exception: continue      # noqa: BLE001
        for t in L:
            if 'pix' in t and t['name'] in HUD_TEX and t['name'] not in found:
                try: found[t['name']] = (t['w'], t['h'], bytes(tpk.to_rgba(t)))
                except Exception: pass   # noqa: BLE001
    if not found: return None
    W, H, levels, rects = pack_atlas(found, 256, gutter=2, mips=1, min_w=256)
    return W, H, levels[0], rects


# ───────────────────────── GSN1 writer / reader ─────────────────────────
def encode(pk, spec):
    g = pk['geo']
    sec = []
    name = (spec + "\n" + pk.get('name', '')).encode('utf-8')
    sec.append((b'NAME', name, len(name)))
    mb = bytearray(); xb = bytearray(); x2 = bytearray(); x3 = bytearray(); x4 = bytearray()
    for fv, vc, fi, ic, role, flags, org, tag in g.meshes:
        rec = struct.pack('<6i3fi2i', fv, vc, fi, ic, role, flags, org[0], org[1], org[2], tag, 0, 0)
        if role <= ROLE_COLLIDE: mb += rec
        elif role <= ROLE_SKY: xb += rec
        elif role <= ROLE_MARKER: x2 += rec
        elif role == ROLE_PREVIEW: x4 += rec
        else: x3 += rec
    sec.append((b'MESH', bytes(mb), len(mb) // 48))
    if xb: sec.append((b'XMSH', bytes(xb), len(xb) // 48))
    if x2: sec.append((b'XMS2', bytes(x2), len(x2) // 48))
    if x3: sec.append((b'XMS3', bytes(x3), len(x3) // 48))
    if x4: sec.append((b'XMS4', bytes(x4), len(x4) // 48))
    V = g.nverts()
    sec.append((b'VPOS', g.pos.tobytes(), V)); sec.append((b'VUV0', g.uv.tobytes(), V)); sec.append((b'VREC', g.rect.tobytes(), V))
    sec.append((b'VCOL', bytes(g.col), V))
    sec.append((b'VFLG', bytes(g.flg), V))
    if pk['kind'] in (KIND_CAR, KIND_TUNE): sec.append((b'VNRM', g.nrm.tobytes(), V))
    sec.append((b'IDX ', g.idx.tobytes(), len(g.idx)))
    if 'atlas' in pk:
        W, H, levels = pk['atlas']
        sec.append((b'ATLB' if pk.get('atlas_dxt5') else b'ATLS', struct.pack('<3i', W, H, len(levels)) + b''.join(levels), len(levels)))
    if pk.get('caid'): sec.append((b'CAID', pk['caid'], 1))                     # shared city atlas: layout id of the atlas this pack belongs to / contains (tools/shared_atlas.py)
    if pk.get('catl'):
        W, H, levels = pk['catl']
        sec.append((b'CATL', struct.pack('<3i', W, H, len(levels)) + b''.join(levels), len(levels)))
    if pk.get('shdw'):
        d = pk['shdw']
        sec.append((b'SHDW', struct.pack('<2i4f', d['w'], d['h'], d['hx'], d['hz'], d['cx'], d['cz']) + d['a'], 1))
    if pk.get('pgrb'): sec.append((b'PGRB', array.array('f', pk['pgrb']).tobytes(), 36))
    if 'phys' in pk: sec.append((b'PHYS', array.array('f', pk['phys']).tobytes(), len(pk['phys'])))
    if pk.get('mphy'): sec.append((b'MPHY', array.array('f', pk['mphy']).tobytes(), len(pk['mphy'])))
    if 'path' in pk: sec.append((b'PATH', pk['path'].tobytes(), len(pk['path']) // 4))
    if 'trak' in pk: sec.append((b'TRAK', array.array('f', pk['trak']).tobytes(), 16))
    if pk.get('rspn'): sec.append((b'RSPN', pk['rspn'].tobytes(), len(pk['rspn']) // 5))
    if pk.get('grid'): sec.append((b'GRID', array.array('f', pk['grid']).tobytes(), len(pk['grid']) // 4))
    if pk.get('race'): sec.append((b'RACE', array.array('f', pk['race']).tobytes(), 16))
    if pk.get('rspd'): sec.append((b'RSPD', array.array('f', pk['rspd']).tobytes(), len(pk['rspd'])))
    if pk.get('paints'):
        pl, dflt = pk['paints']
        pb = b''.join(struct.pack('<24s8B', p['name'].encode('latin1')[:23], p['rgb'][0], p['rgb'][1], p['rgb'][2], p['type'],
                                  *(p['rgb2'] or (0, 0, 0)), (1 if p['rgb2'] else 0) | (2 if i == dflt else 0) | (p['level'] << 4)) for i, p in enumerate(pl))
        sec.append((b'PNTL', pb, len(pl)))
        if pk.get('pntm') and len(pk['pntm']) == len(pl):
            sec.append((b'PNTM', b''.join(array.array('f', m).tobytes() for m in pk['pntm']), len(pl)))
    if pk.get('tune'): sec.append((b'TUNE', pk['tune'][0], pk['tune'][1]))
    if pk.get('tmnt'): sec.append((b'TMNT', array.array('f', pk['tmnt']).tobytes(), 8))
    if pk.get('mapt'):
        w, h, img, mm = pk['mapt']
        sec.append((b'MAPT', struct.pack('<2i', w, h) + img + array.array('f', mm).tobytes(), 1))
    if pk.get('hud'):
        W, H, img, rects = pk['hud']
        rb = b''.join(struct.pack('<24s4f', n.encode('latin1')[:23], *r) for n, r in sorted(rects.items()))
        sec.append((b'HUDA', struct.pack('<2i', W, H) + img, 1)); sec.append((b'HUDR', rb, len(rects)))
    n = len(sec); off = 32 + 16 * n
    out = bytearray(struct.pack('<4s7i', b'GSN1', PACK_REV, pk['kind'], n, 32, 0, 0, 0))
    body = bytearray(); dirb = bytearray()
    for tag, data, cnt in sec:
        pad = (-len(data)) % 4
        dirb += struct.pack('<4s3i', tag, off + len(body), len(data), cnt)
        body += data + b'\0' * pad
    return bytes(out + dirb + body)


def decode(b):
    """-> {tag: (offset, size, count)} + header; raises on any inconsistency (also used by the companion's validator)."""
    if len(b) < 32 or b[:4] != b'GSN1': raise ValueError("not a GSN1 pack")
    if len(b) > MAX_PACK: raise ValueError("pack too large for VRChat")
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    if ver != PACK_REV or kind not in (1, 2, 3, 4) or not 1 <= n <= 64 or doff != 32 or doff + 16 * n > len(b): raise ValueError("bad GSN1 header")
    secs = {}
    for i in range(n):
        tag, o, s, c = struct.unpack_from('<4s3i', b, doff + 16 * i)
        if o % 4 or o < doff + 16 * n or s < 0 or o + s > len(b): raise ValueError("bad section %r" % tag)
        secs[tag.decode('latin1')] = (o, s, c)
    for t in ('NAME', 'MESH', 'VPOS', 'VUV0', 'VREC', 'VCOL', 'IDX '):
        if t not in secs: raise ValueError("section %s missing" % t)
    V = secs['VPOS'][2]; I = secs['IDX '][2]; M = secs['MESH'][2]; X = secs.get('XMSH', (0, 0, 0))[2]; X2 = secs.get('XMS2', (0, 0, 0))[2]; X3 = secs.get('XMS3', (0, 0, 0))[2]
    X4 = secs.get('XMS4', (0, 0, 0))[2]
    exp = {'VPOS': V * 12, 'VUV0': V * 8, 'VREC': V * 16, 'VCOL': V * 4, 'IDX ': I * 4, 'MESH': M * 48}
    if 'VNRM' in secs: exp['VNRM'] = V * 12
    if 'VFLG' in secs: exp['VFLG'] = V * 4
    if 'XMSH' in secs: exp['XMSH'] = X * 48
    if 'XMS2' in secs: exp['XMS2'] = X2 * 48
    if 'XMS3' in secs: exp['XMS3'] = X3 * 48
    if 'XMS4' in secs: exp['XMS4'] = X4 * 48
    for t, sz in exp.items():
        if secs[t][1] != sz or (t not in ('IDX ', 'MESH', 'XMSH', 'XMS2', 'XMS3', 'XMS4') and secs[t][2] != V): raise ValueError("section %s size" % t)
    recs = [(secs['MESH'][0] + 48 * i, range(6)) for i in range(M)] + [(secs['XMSH'][0] + 48 * i, range(6, 9)) for i in range(X)] \
        + [(secs['XMS2'][0] + 48 * i, range(9, 12)) for i in range(X2)] + [(secs['XMS3'][0] + 48 * i, range(12, 13)) for i in range(X3)] \
        + [(secs['XMS4'][0] + 48 * i, range(13, 14)) for i in range(X4)]
    for i, (ro, roles) in enumerate(recs):
        fv, vc, fi, ic, role = struct.unpack_from('<5i', b, ro)
        if fv < 0 or vc < 0 or fv + vc > V or fi < 0 or ic < 0 or fi + ic > I or ic % 3 or role not in roles: raise ValueError("mesh %d out of range" % i)
        idx = struct.unpack_from('<%di' % ic, b, secs['IDX '][0] + 4 * fi)
        if idx and (min(idx) < 0 or max(idx) >= vc): raise ValueError("mesh %d index out of range" % i)
    for t in ('ATLS', 'CATL', 'ATLB'):
        if t in secs:
            o, s, c = secs[t]; W, H, mips = struct.unpack_from('<3i', b, o)
            if t == 'ATLB':          # DXT5: whole 4 x 4 blocks per level (a level below 4 px still holds one block)
                lim = 8192 if 'CAID' in secs else 4096         # the shared city atlas (CAID) may be 8192 px; every other pack keeps the 4096 limit
                if not (8 <= W <= lim and 8 <= H <= lim and W % 4 == 0 and H % 4 == 0 and 1 <= mips <= 8) or \
                        12 + sum(max(1, (W >> l) // 4) * max(1, (H >> l) // 4) * 16 for l in range(mips)) != s: raise ValueError("atlas size")
            elif not (8 <= W <= 4096 and 8 <= H <= 4096 and 1 <= mips <= 8) or 12 + sum((W >> l) * (H >> l) * 4 for l in range(mips)) != s: raise ValueError("atlas size")
    if 'CAID' in secs and (secs['CAID'][1] != 16 or secs['CAID'][2] != 1): raise ValueError("CAID size")
    if 'SHDW' in secs:
        o, sz, _c = secs['SHDW']
        if kind != KIND_CAR or sz < 24: raise ValueError("SHDW size")
        w, h, hx, hz, cx, cz = struct.unpack_from('<2i4f', b, o)
        if not (8 <= w <= 512 and 8 <= h <= 512) or sz != 24 + w * h or not (0.2 <= hx <= 6 and 0.2 <= hz <= 10) or abs(cx) > 3 or abs(cz) > 3: raise ValueError("SHDW size")
    if kind == KIND_CAR and secs.get('PHYS', (0, 0, 0))[2] != PHYS_COUNT: raise ValueError("car without PHYS")
    if 'MPHY' in secs:
        o, sz, c = secs['MPHY']; mv = struct.unpack_from('<%df' % min(c, 16), b, o) if c >= 1 else ()
        if kind != KIND_CAR or (c, mv[0] if mv else 0) not in ((nfsu2_physics.MPHY_COUNT, 1), (nfsu2_physics.MPHY_V2_COUNT, 2)) or sz != c * 4 or any(x != x for x in struct.unpack_from('<%df' % c, b, o)): raise ValueError("MPHY size")
    for t, extra in (('MAPT', 32), ('HUDA', 0)):
        if t in secs:
            o, sz, _c = secs[t]; w, h = struct.unpack_from('<2i', b, o)
            if not (8 <= w <= 2048 and 8 <= h <= 2048) or sz != 8 + w * h * 4 + extra: raise ValueError("%s size" % t)
    if 'HUDR' in secs and secs['HUDR'][1] != secs['HUDR'][2] * 40: raise ValueError("HUDR size")
    if 'PNTL' in secs and (secs['PNTL'][1] != secs['PNTL'][2] * 32 or secs['PNTL'][2] < 1): raise ValueError("PNTL size")
    if 'PNTM' in secs and (secs['PNTM'][1] != secs['PNTM'][2] * PAINT_PARAMS * 4 or secs['PNTM'][2] != secs.get('PNTL', (0, 0, -1))[2]): raise ValueError("PNTM size")
    if 'PGRB' in secs:
        o, sz, count = secs['PGRB']
        if kind != KIND_CAR or sz != 144 or count != 36: raise ValueError('PGRB size')
        values = struct.unpack_from('<36f', b, o)
        for level in range(4):
            v = values[level*9:level*9+9]
            if not (1 <= v[0] <= 6) or int(v[0]) != v[0]: raise ValueError('PGRB gear count')
            if not all(0.1 <= x <= 20 for x in v[1:3+int(v[0])]): raise ValueError('PGRB ratio')
            if any(x != 0 for x in v[3+int(v[0]):]): raise ValueError('PGRB padding')
    if 'TUNE' in secs:
        o, sz, c = secs['TUNE']
        if sz != c * 48 or not 1 <= c <= TUNE_MAX_OPTIONS: raise ValueError("TUNE size")
        for i in range(c):
            cat, = struct.unpack_from('<B', b, o + 48 * i + 24); ma, mb = struct.unpack_from('<2i', b, o + 48 * i + 28)
            if cat not in (TC_RIM, TC_SPOILER, TC_NEON, TC_BODYKIT, TC_HOOD, TC_HEAD, TC_TAIL, TC_WIDE, TC_BASE) or not -1 <= ma < M or not -1 <= mb < M or (cat == TC_RIM and (ma < 0 or mb < 0)): raise ValueError("TUNE option %d" % i)
            if cat >= TC_BODYKIT:
                mc = struct.unpack_from('<i', b, o + i*48 + 40)[0]
                if not -1 <= mc < M: raise ValueError('bodykit glass reference')
                if ma < 0 and not b[o + i * 48 + 26] & 1: raise ValueError("bodykit without body")
                if TC_HOOD <= cat <= TC_WIDE and b[o + i * 48 + 27] < 1: raise ValueError("part option without shop category")
    if 'TMNT' in secs and (secs['TMNT'][1] != 32 or secs['TMNT'][2] != 8): raise ValueError("TMNT size")
    if kind == KIND_TUNE and ('TUNE' not in secs or 'TMNT' not in secs): raise ValueError("tune pack without TUNE / TMNT")
    if 'RSPN' in secs and (secs['RSPN'][1] != secs['RSPN'][2] * 20 or secs['RSPN'][2] < 1): raise ValueError("RSPN size")
    if 'GRID' in secs and (secs['GRID'][1] != secs['GRID'][2] * 16 or secs['GRID'][2] != nfsu2_race.GRID_N): raise ValueError("GRID size")
    if 'RACE' in secs and (secs['RACE'][1] != 64 or secs['RACE'][2] != 16): raise ValueError("RACE size")
    if 'RSPD' in secs and (secs['RSPD'][1] != secs['RSPD'][2] * 4 or secs['RSPD'][2] != secs.get('PATH', (0, 0, -1))[2]): raise ValueError("RSPD size")
    if kind == KIND_TRACK:
        if 'PATH' not in secs or 'TRAK' not in secs or secs['PATH'][2] < 4 or secs['PATH'][1] != secs['PATH'][2] * 16: raise ValueError("track without PATH/TRAK")
    return {'kind': kind, 'sections': secs, 'vertices': V, 'indices': I, 'meshes': M, 'size': len(b)}


def add_mphy(b, vals):
    """nfsu2pack-16: a plain car pack + the MPHY section (inserted after PHYS in the directory, data appended) - cheap serve-time derivation of the negotiated pack,
    so the pre-built plain pack is never rebuilt. vals None / pack already has MPHY = the pack unchanged."""
    d = decode(b)
    if not vals or 'MPHY' in d['sections'] or d['kind'] != KIND_CAR: return b
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    ents = [list(struct.unpack_from('<4s3i', b, doff + 16 * i)) for i in range(n)]
    data = array.array('f', vals).tobytes()
    at = next((i + 1 for i, e in enumerate(ents) if e[0] == b'PHYS'), n)
    old_end = max(e[1] + e[2] + (-e[2]) % 4 for e in ents)
    for e in ents: e[1] += 16
    ents.insert(at, [b'MPHY', old_end + 16, len(data), len(vals)])
    head = bytearray(b[:32]); struct.pack_into('<i', head, 12, n + 1)
    out = bytes(head) + b''.join(struct.pack('<4s3i', *e) for e in ents) + b[doff + 16 * n:old_end] + data + b'\0' * ((-len(data)) % 4)
    decode(out)
    return out


def secs_count(b, tag):
    return decode(b)['sections'][tag][2]


def summary(b):
    d = decode(b); s = d['sections']; out = dict(d); out['sections'] = {k: v[1] for k, v in s.items()}
    o, sz, _ = s['NAME']; out['name'] = b[o:o + sz].decode('utf-8')
    out['mesh_roles'] = [struct.unpack_from('<5i', b, s['MESH'][0] + 48 * i)[4] for i in range(d['meshes'])]
    if 'XMSH' in s: out['extra_roles'] = [struct.unpack_from('<5i', b, s['XMSH'][0] + 48 * i)[4] for i in range(s['XMSH'][2])]
    if 'XMS2' in s: out['extra2_roles'] = [struct.unpack_from('<5i', b, s['XMS2'][0] + 48 * i)[4] for i in range(s['XMS2'][2])]
    if 'XMS4' in s: out['preview_tris'] = sum(struct.unpack_from('<5i', b, s['XMS4'][0] + 48 * i)[3] for i in range(s['XMS4'][2])) // 3
    if 'PNTL' in s: out['paints'] = secs_count(b, 'PNTL')
    if 'TUNE' in s: out['tune_options'] = secs_count(b, 'TUNE')
    if 'RSPN' in s: out['respawn_points'] = secs_count(b, 'RSPN')
    if 'PHYS' in s: out['phys'] = list(struct.unpack_from('<%df' % PHYS_COUNT, b, s['PHYS'][0]))
    if 'TRAK' in s: out['trak'] = list(struct.unpack_from('<16f', b, s['TRAK'][0]))
    return out


EVENTS_VERSION = 1
LINE_POINTS = 64                                 # route outline points per event in the catalogue (hologram route line before the pack is loaded)


def event_ids(root):
    """-> [(region letter, event id int)] of every TRACKS/ROUTESL4R<r>/Paths<4 digits>.bin of the install (sorted by event id).
    Event id 0 is the catalogue's placeholder slot (the chunk starts at 4000; PathsFreeRoam.bin is not a 4-digit file), so a
    Paths0000.bin some installs carry is filtered here instead of becoming a fake 'event 0' in the catalogue."""
    out = []
    tdir = find_dir(root, 'TRACKS')
    for d in sorted(os.listdir(tdir)):
        if not (d.upper().startswith('ROUTESL4R') and len(d) == 10 and os.path.isdir(os.path.join(tdir, d))): continue
        for f in os.listdir(os.path.join(tdir, d)):
            if f.lower().startswith('paths') and f.lower().endswith('.bin') and f[5:9].isdigit() and len(f) == 13:
                ev = int(f[5:9])
                if ev == 0: continue                            # placeholder / free-roam route slot, never a race event
                out.append((d[9].upper(), ev))
    return sorted(out, key=lambda t: t[1])


def build_events(root):
    """lane nfsu2-tracks: the event catalogue of the install (JSON, spec nfsu2.events.all): every race event with a route = GLOBALB 0x34201 entry
    (kind, display name, catalog length, laps assumption) + the recovered route (nfsu2_race.route_graph: closed / open, route length, ratio to the
    catalog), the start grid, the event's barrier groups and a LINE_POINTS outline in the track pack's frame (Unity x / z metres, origin = the start
    line, like the pack's PATH) for the hologram before the pack is loaded. Catalogue events without route data (XBL outruns, tune / dyno slots)
    are listed with ok 0 and a reason. Never raises for one bad event (it is listed with ok 0)."""
    cat = {}
    try: cat = nfsu2_race.read_catalog(open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read())
    except (OSError, FileNotFoundError, ValueError, struct.error): pass
    groups = {}
    evs = []; seen = set()
    for reg, ev in event_ids(root):
        seen.add(ev); info = cat.get(ev); e = {'id': '%s%d' % (reg.lower(), ev), 'ev': ev, 'region': reg}
        k = info['kind'] if info else nfsu2_race.KIND_OTHER
        e.update(kind=nfsu2_race.KIND_NAMES[k], kc=k, name=(info or {}).get('name', '') or ('event %d' % ev), laps=(info or {}).get('laps', 1),
                 length=(info or {}).get('length', 0))
        try:
            r = event_route(root, reg, str(ev))
            pts = r['pts']; closed = r['closed']
            cum = [0.0]
            for i in range(1, len(pts)): cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
            total = cum[-1] + (math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) if closed else 0.0)
            sl = r['line'] if r.get('line') is not None else 0.0
            p3 = [(x, y, 0.0) for x, y in pts]
            (ox, oy, _oz), _h = point_at(p3, cum, total, sl, closed)
            span = cum[-1] if not closed else total
            line = []
            for i in range(LINE_POINTS):
                q, _h = point_at(p3, cum, total, span * i / (LINE_POINTS - 1 if not closed else LINE_POINTS), closed)
                u = conv(q[0] - ox, q[1] - oy, 0.0); line += [round(u[0], 1), round(u[2], 1)]
            if reg not in groups:
                try: groups[reg] = trackdata.barrier_groups(open(find_dir(root, 'TRACKS', 'L4R%s.BUN' % reg), 'rb').read())
                except (OSError, FileNotFoundError): groups[reg] = []
            bn = groups[reg]
            mk = None
            try: mk = nfsu2_race.read_markers(open(find_dir(root, 'TRACKS', 'ROUTESL4R' + reg, 'TrackPosMarkersAll.bin'), 'rb').read()).get(ev)
            except (OSError, FileNotFoundError, ValueError, struct.error): pass
            ratio = r.get('ratio', 0.0)
            ok = 1 if info and e['length'] and 0.85 <= ratio <= 1.15 and len(pts) >= 4 else 0
            if not closed: e['laps'] = 1
            e.update(closed=1 if closed else 0, route=round(total if closed else r.get('finish', cum[-1]) - sl, 1), ratio=round(ratio, 3),
                     join=r.get('join'), grid=1 if (mk or r.get('line_moved')) else 0, line_moved=1 if r.get('line_moved') else 0,
                     barriers=sorted(bn[i] for i in trackdata.event_barrier_ids(bn, str(ev))), line=line, ok=ok,
                     reason='' if ok else ('not in the event catalog' if not info else 'route %.0f %% of the catalog length' % (ratio * 100)))
        except Exception as ex:          # noqa: BLE001 - one broken event never kills the catalogue
            e.update(closed=0, route=0, ratio=0, grid=0, barriers=[], line=[], ok=0, reason='route: %s' % ex)
        evs.append(e)
    for ev, info in sorted(cat.items()):
        if ev in seen or not info.get('name'): continue
        evs.append({'id': '', 'ev': ev, 'region': '', 'kind': nfsu2_race.KIND_NAMES[info['kind']], 'kc': info['kind'], 'name': info['name'], 'laps': info['laps'],
                    'length': info['length'], 'closed': 0, 'route': 0, 'ratio': 0, 'grid': 0, 'barriers': [], 'line': [], 'ok': 0,
                    'reason': 'no route data in the install (online-only / tuning slot)'})
    return {'v': EVENTS_VERSION, 'converter': VERSION, 'events': evs}


SPEC_KINDS = {'car': KIND_CAR, 'room': KIND_ROOM, 'track': KIND_TRACK, 'tune': KIND_TUNE, 'tunek': KIND_TUNE, 'tunep': KIND_TUNE, 'city': 10, 'tile': 3, 'events': 11, 'catlas': 2, 'sector': 3}     # city / tile: open city (nfsu2_city.py): GSC1 index / streaming tile (GSN1 kind 3)


def valid_id(kind, ident):
    import re
    if kind in ('car', 'tune', 'tunek', 'tunep'): return re.match(r'^[a-z0-9_]{1,16}$', ident) is not None
    if kind == 'room': return ident in ROOMS
    if kind == 'track': return re.match(r'^[abcdfghr][0-9]{4}$', ident) is not None
    if kind == 'city': return re.match(r'^[abcdfghr]$', ident) is not None
    if kind in ('tile', 'sector'): return re.match(r'^[abcdfghr][0-9]{1,4}$', ident) is not None        # region letter + tile / sector index of the city plan
    if kind == 'events': return ident == 'all'
    if kind == 'catlas': return re.match(r'^[abcdfghr]$', ident) is not None      # the shared city atlas of a region (nfsu2.catlas.<r>)
    return False


def _init_caches():
    """NFSU2_TEXCACHE: directory of the cross-track texture / blob cache, default ~/.cache/nfsu2_pack, 0 / off disables it. Same decoded bytes,
    only the repeated decode is skipped; every entry is content-addressed and checksummed."""
    global TEX_CACHE_DIR
    env = os.environ.get('NFSU2_TEXCACHE')
    if env is not None and env.strip().lower() in ('', '0', 'off', 'none', 'no'): base = None
    elif env: base = os.path.expanduser(env)
    else: base = os.path.join(os.path.expanduser('~'), '.cache', 'nfsu2_pack')
    TEX_CACHE_DIR = os.path.join(base, 'textures') if base else None
    tpk.BLOB_CACHE_DIR = os.path.join(base, 'blobs') if base else None


def build(kind, ident, root, out, max_px=256, paint=(200, 20, 30), margin=80.0, vinyl=None, record=None, mphy=False, catlas=False, wallclip=False):
    global REC, WALLCLIP
    WALLCLIP = (bool(wallclip) and kind in ('tile', 'track')) or kind == 'sector'       # negotiated wc=1: deck-clipped infinite walls (collision_tris deck_clip); default off = legacy bytes
    if kind not in SPEC_KINDS or not valid_id(kind, ident): raise ValueError("bad pack spec %s.%s" % (kind, ident))
    if record and kind not in ('track', 'tile'): raise ValueError("--record-recipe supports track and tile packs only")
    if catlas and kind != 'tile': raise ValueError("--catlas applies to city tile packs only")
    if record and __name__ == '__main__':
        # nfsu2_city imports "nfsu2_pack"; as a script this file is __main__, so alias it to keep one
        # module (and one REC) between the tile planner and the track builder.
        sys.modules.setdefault('nfsu2_pack', sys.modules[__name__])
    _rec = Recorder(kind=kind, ident=ident, root=root) if record else None
    _use_recorder(None)                # the tile planner's graph_z calls node_z too: never record those
    _init_caches()
    print("@plan parse=1 textures=4 atlas=2 write=1", flush=True)
    t0 = time.time()
    if kind == 'events':                              # event catalogue (JSON, lane nfsu2-tracks)
        data = json.dumps(build_events(root), separators=(',', ':')).encode('utf-8')
        with open(out + '.part', 'wb') as fh: fh.write(data)
        os.replace(out + '.part', out)
        progress('write', 1, 1)
        d = json.loads(data)
        st = {'bytes': len(data), 'seconds': round(time.time() - t0, 2), 'name': 'events', 'events': len(d['events']), 'ok': sum(e['ok'] for e in d['events'])}
        print(json.dumps(st)); return st
    if kind == 'catlas':                              # the shared city atlas pack (docs/nfsu2_city_atlas.md)
        pk = build_city_atlas(root, ident[0])
        data = encode(pk, 'nfsu2.catlas.%s' % ident); decode(data)
        with open(out + '.part', 'wb') as fh: fh.write(data)
        os.replace(out + '.part', out)
        progress('write', 1, 1)
        st = dict(pk['stats']); st.update(bytes=len(data), seconds=round(time.time() - t0, 2), name=pk['name'])
        print(json.dumps(st)); return st
    if kind == 'sector':                              # nfsu2-city-fullload: one non-overlapping part of the whole city (always shared atlas + deck-clipped walls)
        import nfsu2_city
        plan = nfsu2_city.build_plan(root, ident[0], progress=progress)
        si = int(ident[1:])
        st = nfsu2_city.build_sector(root, plan, si, out, min(max_px, 128)); st.update(seconds=round(time.time() - t0, 2), name='city %s sector %d' % (ident[0], si))
        progress('write', 1, 1); print(json.dumps(st)); return st
    if kind in ('city', 'tile'):                      # open city (docs/city.md): the planner lives in nfsu2_city.py
        import nfsu2_city
        plan = nfsu2_city.build_plan(root, ident[0], progress=progress)
        if kind == 'city':
            data = nfsu2_city.encode(plan); nfsu2_city.decode(data)
            with open(out + '.part', 'wb') as fh: fh.write(data)
            os.replace(out + '.part', out)
            st = nfsu2_city.summary(data); st.update(bytes=len(data), seconds=round(time.time() - t0, 2), name='city ' + ident)
        else:
            ti = int(ident[1:])
            if ti >= len(plan['tiles']): raise ValueError("tile %d: the city plan has %d tiles" % (ti, len(plan['tiles'])))
            _use_recorder(_rec)                    # record the tile build only, not build_plan's graph_z
            st = nfsu2_city.build_tile(root, plan, ti, out, min(max_px, 128), catlas=catlas, wallclip=WALLCLIP); st.update(seconds=round(time.time() - t0, 2), name='city %s tile %d' % (ident[0], ti))
        if record: st['recipe_bytes'] = REC.write(record)
        progress('write', 1, 1); print(json.dumps(st)); return st
    if vinyl and kind != 'car': raise ValueError("--vinyl applies to car packs only")
    _use_recorder(_rec)
    if kind == 'car': pk = build_car(root, ident, paint, vinyl, mphy)
    elif kind in ('tune', 'tunek', 'tunep'): pk = build_tune(root, ident, paint, kits=kind != 'tune', swap=kind == 'tunep')
    elif kind == 'room': pk = build_room(root, ident, max_px)
    else: pk = build_track(root, ident, max_px, margin)
    data = encode(pk, 'nfsu2.%s.%s' % (kind, ident))
    decode(data)
    tmp = out + '.part'
    with open(tmp, 'wb') as fh: fh.write(data)
    os.replace(tmp, out)
    progress('write', 1, 1)
    st = dict(pk['stats']); st.update(bytes=len(data), seconds=round(time.time() - t0, 2), name=pk['name'])
    if record: st['recipe_bytes'] = REC.write(record)
    print(json.dumps(st))
    return st


def main(argv):
    if argv[:1] == ['index']:
        import argparse
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('--game-root', required=True)
        a = ap.parse_args(argv)
        classes = carparts.classify(a.game_root)
        print(json.dumps({'cars': list(classes), 'car_classes': classes}, sort_keys=True)); return 0
    if argv[:1] == ['--version']:
        print("%s-r%d" % (VERSION, PACK_REV)); return 0
    if argv[:1] == ['mphy-add'] and len(argv) >= 3:       # mphy-add <plain.gsn> <car> --game-root <install> --out <file>: serve-time MPHY for a pre-built plain car pack
        import argparse
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('plain'); ap.add_argument('ident')
        ap.add_argument('--game-root', required=True); ap.add_argument('--out', required=True)
        ap.add_argument('--mphy-v2', action='store_true', help='include version 2 Drift assist curves (mphy=2)')
        a = ap.parse_args(argv)
        vals = None
        try:
            rec = carparts.phys_record(a.game_root, a.ident.upper())
            with open(find_dir(a.game_root, 'SPEED2.EXE'), 'rb') as fh: vals = nfsu2_physics.mphy_values(fh.read(), struct.unpack_from('<f', rec, 0x2D0)[0], version=2 if a.mphy_v2 else 1)
        except (OSError, FileNotFoundError, struct.error, KeyError, ValueError): vals = None
        out = add_mphy(open(a.plain, 'rb').read(), vals)
        tmp = a.out + '.part'
        with open(tmp, 'wb') as fh: fh.write(out)
        os.replace(tmp, a.out); print(json.dumps({'mphy': bool(vals), 'bytes': len(out)})); return 0
    if argv[:1] == ['check']:
        b = open(argv[1], 'rb').read()
        if b[:4] == b'GSC1':
            import nfsu2_city
            try: print(json.dumps(nfsu2_city.summary(b))); return 0
            except ValueError as e: print("INVALID:", e); return 1
        try: s = summary(b)
        except ValueError as e: print("INVALID:", e); return 1
        print(json.dumps(s if '--json' in argv else {k: s[k] for k in ('kind', 'name', 'vertices', 'indices', 'meshes', 'size')})); return 0
    if argv[:1] == ['build'] and len(argv) >= 3:
        import argparse
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('kind'); ap.add_argument('ident')
        ap.add_argument('--game-root', required=True); ap.add_argument('--out', required=True)
        ap.add_argument('--max-px', type=int, default=256); ap.add_argument('--paint', default='200,20,30'); ap.add_argument('--margin', type=float, default=80.0)
        ap.add_argument('--vinyl', help='car pack only: vinyl id / art stem / part hash (e.g. TRIBAL_000, FLAGS_USA, 0x342b915d)')
        ap.add_argument('--vinyl-group', type=int, default=None, help='part group to disambiguate a repeated vinyl name (USA is in 110 and 111)')
        ap.add_argument('--vinyl-colour', action='append', default=[], metavar='R,G,B', help='VINYL_COLOUR0_0 .. _3 slot (repeat up to 4x; missing slots repeat the last)')
        ap.add_argument('--record-recipe', default=None, metavar='FILE', help='T2: record the analysis decisions of this track/tile build into a GRC1 recipe')
        ap.add_argument('--mphy-v2', action='store_true', help='include version 2 Drift assist curves (requires mphy=2 negotiation)')
        ap.add_argument('--catlas', action='store_true', help='city tile only: no atlas of its own, UV rectangles into the shared city atlas (nfsu2.catlas.<r>; negotiated catlas=1)')
        ap.add_argument('--wallclip', action='store_true', help='track / city tile only: clip the always-solid infinite walls to their own deck (negotiated wc=1; default off = legacy bytes)')
        ap.add_argument('--mphy', action='store_true', help='car pack only: add the additive MPHY section (race-type handling from the install\'s SPEED2.EXE; negotiated by the world, default off)')
        a = ap.parse_args(argv)
        vin = None
        if a.vinyl:
            try: vin = {'id': a.vinyl, 'group': a.vinyl_group, 'colours': vinyls.parse_colours(a.vinyl_colour)}
            except ValueError as e: ap.error(str(e))
        build(a.kind, a.ident.lower(), a.game_root, a.out, a.max_px, tuple(int(x) for x in a.paint.split(',')), a.margin, vin, a.record_recipe, 2 if a.mphy_v2 else a.mphy, a.catlas, a.wallclip)
        return 0
    print(__doc__); return 2


def cli(argv):
    # Also used by the frozen runpy entry point: never rely on PyInstaller's dialog.
    try:
        return main(argv)
    except carparts.NotApplicable as ex:
        print('not applicable: ' + str(ex), file=sys.stderr, flush=True)
        return 3
    except Exception:
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(cli(sys.argv[1:]))
