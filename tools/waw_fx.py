#!/usr/bin/env python3
"""CoD: World at War effects (FxEffectDef) -> the CFX1 section of the CoD NATION pack (PACK_REV 11, docs/nation_pack.md; tools/codwaw_pack.py). Stdlib only.

BYOG: reads the player's own zones (zone/<lang>/localized_code_post_gfx_mp.ff: the MP impact table + impacts / explosions;
common_mp.ff: muzzle flashes, grenade / molotov / satchel / gas effects; localized_common_mp.ff: blood, tank flashes, artillery)
and main/*.iwd images. Nothing of the game is in this repo; docs/codwaw_fx.md has the format and the semantics.

The FX model is the IW 3.0 / T4 one (t4_schema FxEffectDef / FxElemDef, walked by waw_zone):
  * an effect = looping elems, then one-shot elems, then emission elems (emission = spawned by other particles: not converted).
  * an elem spawns count particles (one-shot: base + 0..amplitude; looping: every intervalMsec, count each, for the effect's
    msecLoopingLife) after spawnDelayMsec, each lives lifeSpanMsec (base + r * amplitude). Ranges are base + r * amplitude, r in [0, 1].
  * spawn position: spawnOrigin (effect frame x forward, y left, z up) + optional sphere / cylinder offset (flags 0x10 / 0x20).
  * motion: velSamples (velIntervalCount + 1) of the local (effect frame) and world velocity, units / ms, with totalDelta = the
    running integral over the SAMPLE INDEX (sum of segment means), so displacement(s) = totalDelta(s * N) * lifeMs / N
    (checked: impacts/small_concrete_1). Gravity: gravity * 800 units / s^2 down (sv_gravity), flag 0x4000000.
  * look: visSamples (visStateIntervalCount + 1), each base + amplitude: colour BGRA bytes (base -> amplitude colour by r),
    size[2] (half extents, units; size[1] = size[0] unless NONUNIFORM_SCALE 0x10000000), rotationTotal (integrated like
    totalDelta, radians), scale. Atlas: behavior (0 fixed, 1 random, 2 indexed start | 4 play over life | 8 loop N times),
    start index, fps, loop count, 2^colBits x 2^rowBits grid, entryCount.
  * elem types: 0 billboard, 1 oriented sprite, 2 tail, 5 cloud (drawn as billboards) -> particles; 10 decal (marks), 11 runner
    (a nested effect per particle), 7 omni light (a short point light), 9 sound (alias name; listed, the world's own impact /
    explosion sounds play instead), 3 line, 4 trail, 6 model, 8 spot light: not converted (counted + logged).

CFX1 layout (int32 / float32 little endian; offsets = bytes from the start of the payload):
  int32 hdr[32]  0 version 1, 1 effects E, 2 elems L, 3 visuals V, 4 materials M, 5 curve rows CR, 6 curve width CW, 7 atlas w,
                 8 atlas h, 9 atlas levels, 10 impact rows IR, 11 surfaces NS, 12 weapons W, 13 string bytes SB, 14 off effect,
                 15 off elemI, 16 off elemF, 17 off vis, 18 off mat, 19 off impact, 20 off weapon, 21 off typeRow, 22 off curves,
                 23 off atlas, 24 off strings, 25 atlas bytes, 26 curve bytes, 27 skipped elems, 28..31 0
  effect[E*8]    nameOff, nameLen (strings), elemFirst, elemCount, loopMs (msecLoopingLife), flags (1 has looping elems), 0, 0
  elemI[L*16]    0 type, 1 flags, 2 looping (1) / one-shot (0), 3 countBase, 4 countAmp, 5 intervalMs, 6 delayBase, 7 delayAmp,
                 8 lifeBase, 9 lifeAmp (ms), 10 curve row (-1 = none: not a particle elem), 11 visFirst, 12 visCount,
                 13 atlas: behavior | index << 8 | fps << 16 | loopCount << 24 (bytes), 14 grid: colBits | rowBits << 8 |
                 entryCount << 16, 15 sortOrder | lightingFrac << 8 | draw << 16 (draw: 1 particle, 2 decal, 3 runner, 4 light,
                 5 sound, 0 skipped)
  elemF[L*28]    0-2 spawnOrigin base xyz, 3-5 amplitude xyz (m, effect frame x forward y left z up), 6-7 offset radius base /
                 amp, 8-9 offset height base / amp (m), 10-12 spawnAngles base xyz, 13-15 amp (rad), 16-17 initialRotation base /
                 amp (rad), 18-19 gravity base / amp (m/s^2 down, = gravity * 800 in/s^2), 20-21 size[0] at life 0 base / amp (m),
                 22-25 colour at life 0 (rgba 0..1), 26 spawnRange (m, base + amp: no spawn beyond, 0 = always), 27 0
  vis[V*4]       kind (0 material row, 1 effect index, 2 sound string, -1 none), id (material row / effect / string offset),
                 aux (string length), 0
  mat[M*8] float atlas rect x, y, w, h (0..1 of the atlas, y from the TOP: file row order), blend (0 additive, 1 alpha blend),
                 material grid columns, rows (textureAtlasColumnCount / RowCount), 0
  impact[IR*(NS+4)] effect index or -1: the zone's FxImpactTable, per row NS = 31 surfaces (SURF_TYPE_*) then 4 flesh
                 (0 = body, 1 = body fatal, 2 = head, 3 = head fatal; inferred from the table: exit rows only fill 1 / 3)
  weapon[W*8]    nameOff, nameLen (WeaponDef szInternalName), impactType, viewFlash, worldFlash, projExplosion, 0, 0 (effect / -1)
  typeRow[32]    impact row of impactType 0..15 (entry), then the exit row of impactType 0..15 (-1 = none); TYPE_ROWS below
  curves         RGBAHalf CW x CR texels, row-major; per particle elem 7 rows (curve row r .. r + 6), CW samples over life 0..1:
                 r+0 local displacement base xyz (m per ms of life: * lifeMs), rotationTotal base (rad per ms of life)
                 r+1 the amplitudes (value = base + rand * amp)      r+2 world displacement base (Unity axes), size[0] base (m)
                 r+3 world amp, size[0] amp                          r+4 colour (rgba 0..1)   r+5 second colour (lerp by rand)
                 r+6 size[1] base, size[1] amp, scale base, scale amp
  atlas          DXT5 levels, level 0 first (waw_fxatlas), atlas w x h
  strings        UTF-8 (effect names, weapon names, sound aliases), padded to 4
"""
import math
import struct
from array import array

import waw_zone
import waw_tex
import waw_iwd
import waw_fxatlas as FA

VERSION = 1
INCH = 0.0254
GRAVITY_IN = 800.0              # sv_gravity (in / s^2): FX gravity is a fraction of it
CW = 16                         # curve samples over the life
CROWS = 7
NS = 31                         # SURF_TYPE_* count (waw_mappack.SURF_TYPES)
LOOP_INF_MS = 10000             # looping elems of an endless effect: emitted this long
MAX_LOOP_SPAWNS = 48            # per looping elem (spawn interval stretched beyond)
MAX_RUNNER_DEPTH = 4
ZONES = ("localized_code_post_gfx_mp.ff", "common_mp.ff", "localized_common_mp.ff")
# effects the world asks for by name besides the impact table and the weapons' own effects
EXTRA_ROOTS = (
    "impacts/flesh_hit_splat_mp", "impacts/flesh_hit_noblood", "impacts/flesh_hit_knife_mp", "impacts/flesh_hit_knife_noblood",
    "weapon/bullet/fx_flesh_gib_fatal_01_mp", "system_elements/fx_blood_drops_decal_emit",
    "weapon/muzzleflashes/fx_tank_t34_fire_flash", "weapon/muzzleflashes/fx_tank_tiger_fire_flash",
    "weapon/artillery/fx_artillery_strike_dirt_mp", "explosions/grenade_flash", "explosions/fx_grenade_flash",
    "weapon/molotov/fx_molotov_burn_trail", "env/fire/fx_fire_player_sm_mp", "env/fire/fx_fire_player_md_mp",
    "env/fire/fx_fire_player_torso_mp", "maps/mp_maps/fx_mp_exp_bomb", "explosions/default_explosion_mp",
    "vehicle/vexplosion/fx_vexplode_rus_t34_mp", "vehicle/vexplosion/fx_vexplode_ger_panzer4_mp", "explosions/large_vehicle_explosion",
    "weapon/bouncing_betty/fx_betty_impact_gen", "weapon/grenade/fx_gas_grenade_22sec_mp", "weapon/grenade/fx_smoke_grenade_11sec_mp",
    "weapon/grenade/fx_american_smoke_grenade_mp", "weapon/tank/fx_tank_shell_trail",
)
# FxImpactTable rows per weapon impactType (t4_schema IMPACT_TYPE_*: 1 bullet_small, 2 bullet_large, 3 bullet_ap, 4 shotgun,
# 5 grenade_bounce, 6 grenade_explode, 7 rifle_grenade, 8 rocket_explode, 9 projectile_dud, 10 mortar_shell, 11 tank_shell).
# The MP table has 16 rows (localized_code_post_gfx_mp.ff); the mapping is read from their content (no engine code): 0 / 1
# small bullets + exit, 2 underwater bullets, 3 / 4 large + exit, 5 / 6 the plain small set + exit (shotgun), 7 / 8 the 20 mm
# set + exit (the PTRS-41 = bullet_ap), 9 + 15 footstep dust (bounce / dud), 10 grenadeexp_*, 11 default_explosion_mp +
# fx_exp_rocket_metal (rocket / rifle grenade), 12 large bullets with flesh_hit, 13 artillery, 14 tank shell.
TYPE_ROWS = (-1, 0, 3, 7, 5, 9, 10, 11, 11, 12, 13, 14, -1, -1, -1, -1)
EXIT_ROWS = (-1, 1, 4, 8, 6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1)
SPRITE_TYPES = (0, 1, 2, 5)
T_DECAL, T_SOUND, T_RUNNER, T_LIGHT = 10, 9, 11, 7
TYPE_NAMES = {0: "billboard", 1: "oriented", 2: "tail", 3: "line", 4: "trail", 5: "cloud", 6: "model", 7: "omni light",
              8: "spot light", 9: "sound", 10: "decal", 11: "runner"}
F_SPAWN_OFFSET = 0x30
F_NONUNIFORM = 0x10000000
DRAW_SKIP, DRAW_PARTICLE, DRAW_DECAL, DRAW_RUNNER, DRAW_LIGHT, DRAW_SOUND = 0, 1, 2, 3, 4, 5


def _items(x):
    if isinstance(x, waw_zone.Blob):
        return x.values()
    return x if isinstance(x, list) else []


def _name(x):
    """FxEffectDef / Material reference -> name (',' = a reference to an asset of another zone) or None"""
    if isinstance(x, dict):
        if "info" in x and isinstance(x["info"], dict):
            n = x["info"].get("name")
        else:
            n = x.get("name")
        return n.lstrip(",") if isinstance(n, str) else None
    return x.lstrip(",") if isinstance(x, str) else None


def _rng(r):
    return float(r["base"]), float(r["amplitude"])


def _irng(r):
    return int(r["base"]), int(r["amplitude"])


def _sb(c):
    return c & 255


def bgra(c):
    """FxElemVisualState colour (4 signed chars, B G R A) -> (r, g, b, a) 0..1"""
    b, g, r, a = (_sb(v) / 255.0 for v in c)
    return r, g, b, a


def u_vec(v):
    """WaW world axes (x, y, z up), inches -> Unity (x, z, y) metres (the map pack's axes, waw_mappack.to_unity)"""
    return (v[0] * INCH, v[2] * INCH, v[1] * INCH)


def resample(vals, n=CW):
    """piecewise linear samples (len k >= 1, at 0, 1/(k-1) .. 1) -> n samples at i/(n-1)"""
    k = len(vals)
    if k == 0:
        return [0.0] * n
    if k == 1:
        return [vals[0]] * n
    out = []
    for i in range(n):
        s = i / (n - 1) * (k - 1)
        j = min(int(s), k - 2)
        f = s - j
        out.append(vals[j] + (vals[j + 1] - vals[j]) * f)
    return out


def elem_curves(e):
    """FxElemDef -> 7 rows x CW samples of 4 floats (see the header), or None without samples"""
    vel = _items(e.get("velSamples"))
    vis = _items(e.get("visSamples"))
    if not vel or not vis:
        return None
    nv = max(1, len(vel) - 1)
    ns = max(1, len(vis) - 1)
    nonuni = bool(e["flags"] & F_NONUNIFORM)

    def vcol(frame, part, key, k, scale):
        return resample([s[frame][part][key][k] * scale / nv for s in vel])

    rows = []
    # local displacement (effect frame, m per ms of life) + rotationTotal (rad per ms of life, same integral scheme)
    for key in ("base", "amplitude"):
        dl = [vcol("local", "totalDelta", key, k, INCH) for k in range(3)]
        rt = resample([s[key]["rotationTotal"] / ns for s in vis])
        rows.append([(dl[0][i], dl[1][i], dl[2][i], rt[i]) for i in range(CW)])
    # world displacement (Unity axes) + size[0]
    for key in ("base", "amplitude"):
        w = [resample([s["world"]["totalDelta"][key][k] / nv for s in vel]) for k in range(3)]
        sz = resample([s[key]["size"][0] * INCH for s in vis])
        rows.append([(w[0][i] * INCH, w[2][i] * INCH, w[1][i] * INCH, sz[i]) for i in range(CW)])
    for key in ("base", "amplitude"):
        cs = [bgra(s[key]["color"]) for s in vis]
        ch = [resample([c[k] for c in cs]) for k in range(4)]
        rows.append([(ch[0][i], ch[1][i], ch[2][i], ch[3][i]) for i in range(CW)])
    sidx = 1 if nonuni else 0
    s1b = resample([s["base"]["size"][sidx] * INCH for s in vis])
    s1a = resample([s["amplitude"]["size"][sidx] * INCH for s in vis])
    scb = resample([s["base"]["scale"] for s in vis])
    sca = resample([s["amplitude"]["scale"] for s in vis])
    rows.append([(s1b[i], s1a[i], scb[i], sca[i]) for i in range(CW)])
    return rows


def material_info(m):
    """Material -> (colour map image name, blend 0 add / 1 alpha / None unsupported, why)"""
    ts = m.get("techniqueSet")
    ts = (ts.get("name") if isinstance(ts, dict) else "") or ""
    ts = ts.lstrip(",")
    img = None
    for t in m.get("textureTable") or []:
        if isinstance(t, dict) and t.get("semantic") == 2:
            im = (t.get("u") or {}).get("image")
            if isinstance(im, dict) and isinstance(im.get("name"), str):
                img = im["name"].lstrip(",")
                break
    if ts.startswith("distortion"):
        return img, None, "distortion"
    if img is None:
        return None, None, "no colour map"
    parts = ts.split("_")
    blend = 0 if ("add" in parts or "screen" in parts) else 1
    return img, blend, None


_CENSOR = {}


def censored(iwi, img):
    """True for the install's blank placeholder image (German retail: the blood materials' colour map is remove_fx_c, 8 x 8 fully
    transparent): every pixel alpha 0. Only small images are checked (the placeholder is tiny)."""
    k = img.lower()
    if k in _CENSOR:
        return _CENSOR[k]
    out = False
    try:
        b = waw_tex.read_iwi(iwi, k)
        hd = waw_iwd.iwi_header(b)
        if hd["width"] * hd["height"] <= 32 * 32:
            _, _w, _h, px = waw_iwd.decode_iwi(b)
            out = all(px[i] == 0 for i in range(3, len(px), 4))
    except Exception:          # noqa: BLE001
        out = False
    _CENSOR[k] = out
    return out


def material_grid(m):
    info = m.get("info") or {}
    return int(info.get("textureAtlasColumnCount") or 1), int(info.get("textureAtlasRowCount") or 1)


class FxBuilder:
    """walkers (first definition of a name wins) + the iwi index -> CFX1 object (enc_cfx1)."""

    def __init__(self, walkers, iwi, log=None, atlas_w=2048, atlas_max_h=1024, frame_px=128, tex_max=512, blood_images=False):
        self.walkers = [w for w in walkers if w is not None]
        self.blood_images = blood_images
        self.reason = {}            # material name -> why it draws nothing
        self.iwi = iwi
        self.log = log or (lambda *a: None)
        self.atlas = FA.Atlas(atlas_w, atlas_max_h)
        self.frame_px = frame_px
        self.tex_max = tex_max
        self.defs, self.mats = {}, {}
        for w in self.walkers:
            for (tn, n), o in w.by_name.items():
                if tn == "FxEffectDef" and isinstance(n, str) and not n.startswith(",") and isinstance(o.get("elemDefs"), list):
                    self.defs.setdefault(n, o)
                elif tn == "Material" and isinstance(n, str) and not n.startswith(",") and isinstance(o, dict):
                    self.mats.setdefault(n, o)
        self.effects, self.eidx = [], {}
        self.elems, self.vis, self.matrows, self.midx = [], [], [], {}
        self.curves = []
        self.strings = bytearray()
        self.stats = {"types": {}, "skipped": {}, "missingEffects": [], "missingImages": [], "unsupportedMaterials": {}}

    def string(self, s):
        b = (s or "").encode("utf-8", "replace")
        off = len(self.strings)
        self.strings.extend(b)
        return off, len(b)

    def count(self, key, what):
        d = self.stats[key]
        d[what] = d.get(what, 0) + 1

    def material(self, m):
        """Material -> material row or None (unsupported / no image)"""
        n = _name(m)
        if n is None:
            return None
        if n in self.midx:
            return self.midx[n]
        mm = self.mats.get(n, m if isinstance(m, dict) and m.get("textureTable") else None)
        row = None
        if isinstance(mm, dict):
            img, blend, why = material_info(mm)
            if not why and img and img.lower() in self.iwi and censored(self.iwi, img):
                alt = n.split("/")[-1]
                alt = alt[4:] if alt.startswith("gfx_") else alt
                if self.blood_images and alt.lower() in self.iwi and not censored(self.iwi, alt):
                    img = alt                       # opt-in: the iwd's own image of that name (see censored())
                    self.count("unsupportedMaterials", "censored, image restored from the iwd")
                else:
                    why = "removed by the install (transparent placeholder image)"
            if why:
                self.count("unsupportedMaterials", why)
                self.reason[n] = why
            elif img.lower() not in self.iwi:
                self.stats["missingImages"].append(img)
            else:
                cols, rws = material_grid(mm)
                cap = min(self.tex_max, self.frame_px * max(cols, rws))
                cell = self.atlas.add(img.lower(), waw_tex.read_iwi(self.iwi, img.lower()), cap)
                if cell is not None:
                    row = len(self.matrows)
                    self.matrows.append({"cell": cell, "blend": blend, "cols": cols, "rows": rws, "name": n, "image": img})
        self.midx[n] = row
        return row

    def effect(self, name, depth=0):
        """effect name -> effect index (converted once) or -1"""
        if not name:
            return -1
        name = name.lstrip(",")
        if name in self.eidx:
            return self.eidx[name]
        d = self.defs.get(name)
        if d is None or depth > MAX_RUNNER_DEPTH:
            if d is None:
                self.stats["missingEffects"].append(name)
            self.eidx[name] = -1
            return -1
        ei = len(self.effects)
        self.eidx[name] = ei
        rec = {"name": name, "loopMs": int(d.get("msecLoopingLife") or 0), "flags": 1 if d.get("elemDefCountLooping") else 0,
               "first": 0, "count": 0}
        self.effects.append(rec)
        nloop, nshot = int(d.get("elemDefCountLooping") or 0), int(d.get("elemDefCountOneShot") or 0)
        nemit = int(d.get("elemDefCountEmission") or 0)
        elems = d["elemDefs"]
        if nemit:
            self.stats["skipped"]["emission"] = self.stats["skipped"].get("emission", 0) + nemit
        recs = []
        for k, e in enumerate(elems[:nloop + nshot]):
            recs.append(self.elem(e, k < nloop, depth))
        rec["first"] = len(self.elems)
        rec["count"] = len(recs)
        self.elems.extend(recs)
        return ei

    def elem(self, e, looping, depth):
        t = int(e["elemType"])
        self.count("types", TYPE_NAMES.get(t, str(t)))
        flags = int(e["flags"]) & 0xFFFFFFFF
        sp = e["spawn"]
        if looping:
            cb, ca, iv = int(sp["looping"]["count"]), 0, int(sp["looping"]["intervalMsec"])
        else:
            cb, ca = _irng(sp["oneShot"]["count"])
            iv = 0
        db, da = _irng(e["spawnDelayMsec"])
        lb, la = _irng(e["lifeSpanMsec"])
        at = e["atlas"]
        atlas = (_sb(at["behavior"]) | _sb(at["index"]) << 8 | _sb(at["fps"]) << 16 | _sb(at["loopCount"]) << 24)
        grid = _sb(at["colIndexBits"]) | _sb(at["rowIndexBits"]) << 8 | (int(at["entryCount"]) & 0xFFFF) << 16
        vcount = int(e.get("visualCount") or 0)
        v = e.get("visuals") or {}
        draw, crow, vis = DRAW_SKIP, -1, []
        if t in SPRITE_TYPES or t == T_DECAL or t == T_RUNNER or t == T_SOUND:
            if t == T_DECAL:
                arr = _items(v.get("markArray")) if vcount else []
                for mk in arr:
                    ms = mk.get("materials") if isinstance(mk, dict) else None
                    row = self.material(ms[0]) if ms else None
                    if row is not None:
                        vis.append((0, row, 0))
            else:
                arr = _items(v.get("array")) if vcount > 1 else ([v.get("instance")] if vcount == 1 else [])
                for a in arr:
                    if not isinstance(a, dict):
                        continue
                    if t == T_RUNNER:
                        ed = a.get("effectDef") or {}
                        nm = _name(ed.get("handle")) or _name(ed.get("name"))
                        ci = self.effect(nm, depth + 1) if nm else -1
                        if ci >= 0:
                            vis.append((1, ci, 0))
                    elif t == T_SOUND:
                        sn = a.get("soundName")
                        if isinstance(sn, str):
                            o, ln = self.string(sn)
                            vis.append((2, o, ln))
                    else:
                        row = self.material(a.get("material"))
                        if row is not None:
                            vis.append((0, row, 0))
            if vis:
                draw = {T_DECAL: DRAW_DECAL, T_RUNNER: DRAW_RUNNER, T_SOUND: DRAW_SOUND}.get(t, DRAW_PARTICLE)
        elif t == T_LIGHT:
            draw = DRAW_LIGHT
        if draw == DRAW_SKIP:
            why = ""
            if t in SPRITE_TYPES + (T_DECAL,):
                rs = set()
                for a in (_items(v.get("array")) if vcount > 1 else [v.get("instance")]) if t != T_DECAL else []:
                    if isinstance(a, dict):
                        rs.add(self.reason.get(_name(a.get("material")) or "", "no image"))
                if t == T_DECAL:
                    for mk in _items(v.get("markArray")):
                        ms = mk.get("materials") if isinstance(mk, dict) else None
                        rs.add(self.reason.get(_name(ms[0]) if ms else "", "no image"))
                why = " (" + ", ".join(sorted(x.split(" (")[0] for x in rs)) + ")" if rs else " (no image)"
            elif t == T_RUNNER:
                why = " (effect missing)"
            self.count("skipped", TYPE_NAMES.get(t, str(t)) + why)
        if draw == DRAW_PARTICLE:
            cv = elem_curves(e)
            if cv is None:
                draw = DRAW_SKIP
                self.count("skipped", "no samples")
            else:
                crow = len(self.curves) * CROWS
                self.curves.append(cv)
        vis_first = len(self.vis)
        self.vis.extend(vis)
        vs = _items(e.get("visSamples"))
        s0 = vs[0] if vs else None
        size0 = (s0["base"]["size"][0] * INCH, s0["amplitude"]["size"][0] * INCH) if s0 else (0.0, 0.0)
        col0 = bgra(s0["base"]["color"]) if s0 else (1.0, 1.0, 1.0, 1.0)
        so = e["spawnOrigin"]
        sr = _rng(e["spawnRange"])
        rng = (sr[0] + sr[1]) * INCH if sr[1] > 0 or sr[0] > 0 else 0.0
        fl = [so[0]["base"] * INCH, so[1]["base"] * INCH, so[2]["base"] * INCH,
              so[0]["amplitude"] * INCH, so[1]["amplitude"] * INCH, so[2]["amplitude"] * INCH,
              e["spawnOffsetRadius"]["base"] * INCH, e["spawnOffsetRadius"]["amplitude"] * INCH,
              e["spawnOffsetHeight"]["base"] * INCH, e["spawnOffsetHeight"]["amplitude"] * INCH]
        sa = e["spawnAngles"]
        fl += [sa[0]["base"], sa[1]["base"], sa[2]["base"], sa[0]["amplitude"], sa[1]["amplitude"], sa[2]["amplitude"]]
        ir = _rng(e["initialRotation"])
        gr = _rng(e["gravity"])
        fl += [ir[0], ir[1], gr[0] * GRAVITY_IN * INCH, gr[1] * GRAVITY_IN * INCH, size0[0], size0[1]]
        fl += list(col0) + [rng, 0.0]
        so_ = _sb(e.get("sortOrder") or 0)
        lf = _sb(e.get("lightingFrac") or 0)
        ints = [t, flags if flags < 0x80000000 else flags - (1 << 32), 1 if looping else 0, cb, ca, iv, db, da, lb, la, crow,
                vis_first, len(vis), atlas if atlas < 0x80000000 else atlas - (1 << 32), grid, so_ | lf << 8 | draw << 16]
        return {"i": ints, "f": fl}

    def build(self, impact_table=None, weapons=(), extra=EXTRA_ROOTS):
        """impact_table: the FxImpactTable dict; weapons: WeaponDef dicts -> CFX1 object"""
        imp_rows = []
        if isinstance(impact_table, dict):
            for row in _items(impact_table.get("table")):
                nf = [self.effect(_name(x)) if _name(x) else -1 for x in _items(row.get("nonflesh"))]
                fl = [self.effect(_name(x)) if _name(x) else -1 for x in _items(row.get("flesh"))]
                nf = (nf + [-1] * NS)[:NS]
                fl = (fl + [-1] * 4)[:4]
                imp_rows.append(nf + fl)
        wrows, seen = [], set()
        for wd in weapons:
            nm = wd.get("szInternalName")
            if not isinstance(nm, str) or nm in seen:
                continue
            seen.add(nm)
            o, ln = self.string(nm)
            wrows.append([o, ln, int(wd.get("impactType") or 0), self.effect(_name(wd.get("viewFlashEffect"))),
                          self.effect(_name(wd.get("worldFlashEffect"))), self.effect(_name(wd.get("projExplosionEffect"))), 0, 0])
        for n in extra:
            self.effect(n)
        for ef in self.effects:
            ef["nameOff"], ef["nameLen"] = self.string(ef["name"])
        enc = self.atlas.encode()
        if enc is None:
            aw = ah = 0
            levels, rects = [], []
        else:
            aw, ah, levels, rects = enc
        mats = []
        for m in self.matrows:
            x, y, w, h = rects[m["cell"]]
            mats.append([x / aw, y / ah, w / aw, h / ah, float(m["blend"]), float(m["cols"]), float(m["rows"]), 0.0])
        self.stats["missingEffects"] = sorted(set(self.stats["missingEffects"]))
        self.stats["missingImages"] = sorted(set(self.stats["missingImages"]))
        self.stats.update({"effects": len(self.effects), "elems": len(self.elems), "particleElems": len(self.curves),
                           "materials": len(self.matrows), "atlas": [aw, ah], "atlasHalved": self.atlas.halved,
                           "atlasCopied": self.atlas.copied, "weapons": len(wrows), "impactRows": len(imp_rows)})
        return {"effects": self.effects, "elems": self.elems, "vis": self.vis, "mats": mats, "impact": imp_rows,
                "weapons": wrows, "typeRow": list(TYPE_ROWS) + list(EXIT_ROWS), "curves": self.curves,
                "atlas": {"w": aw, "h": ah, "levels": levels}, "strings": bytes(self.strings),
                "skipped": sum(self.stats["skipped"].values())}


def _half(vals):
    return struct.pack(f"<{len(vals)}e", *[max(-65000.0, min(65000.0, v)) for v in vals])


def enc_cfx1(o):
    """CFX1 object -> payload bytes (layout in the module header)"""
    E, L, V, M = len(o["effects"]), len(o["elems"]), len(o["vis"]), len(o["mats"])
    IR, W = len(o["impact"]), len(o["weapons"])
    CR = len(o["curves"]) * CROWS
    eff = array("i")
    for ef in o["effects"]:
        eff.extend([ef["nameOff"], ef["nameLen"], ef["first"], ef["count"], ef["loopMs"], ef["flags"], 0, 0])
    ei, efl = array("i"), array("f")
    for el in o["elems"]:
        ei.extend(el["i"])
        efl.extend(el["f"])
    vi = array("i")
    for k, a, b in o["vis"]:
        vi.extend([k, a, b, 0])
    mt = array("f")
    for m in o["mats"]:
        mt.extend(m)
    im = array("i")
    for r in o["impact"]:
        im.extend(r)
    wp = array("i")
    for r in o["weapons"]:
        wp.extend(r)
    tr = array("i", o["typeRow"])
    flat = []
    for cv in o["curves"]:
        for row in cv:
            for t in row:
                flat.extend(t)
    curves = _half(flat)
    atlas = b"".join(o["atlas"]["levels"])
    strings = bytes(o["strings"]) + b"\0" * (-len(o["strings"]) % 4)
    parts = [eff.tobytes(), ei.tobytes(), efl.tobytes(), vi.tobytes(), mt.tobytes(), im.tobytes(), wp.tobytes(), tr.tobytes(),
             curves + b"\0" * (-len(curves) % 4), atlas, strings]
    offs, p = [], 128
    for x in parts:
        offs.append(p)
        p += len(x)
    hdr = [VERSION, E, L, V, M, CR, CW, o["atlas"]["w"], o["atlas"]["h"], len(o["atlas"]["levels"]), IR, NS, W, len(o["strings"])]
    hdr += offs + [len(atlas), len(curves), int(o.get("skipped", 0)), 0, 0, 0, 0]
    assert len(hdr) == 32, len(hdr)
    return array("i", hdr).tobytes() + b"".join(parts)


def dec_cfx1(p):
    """payload -> CFX1 object (inverse of enc_cfx1; range checked, raises ValueError)"""
    if len(p) < 128:
        raise ValueError("CFX1 short")
    h = struct.unpack_from("<32i", p, 0)
    if h[0] != VERSION:
        raise ValueError(f"CFX1 version {h[0]}")
    E, L, V, M, CR, cw, aw, ah, lv, IR, ns, W, SB = h[1:14]
    offs = h[14:25]
    abytes, cbytes, skipped = h[25], h[26], h[27]
    sizes = [E * 32, L * 64, L * 112, V * 16, M * 32, IR * (ns + 4) * 4, W * 32, 128, cbytes + (-cbytes % 4), abytes,
             SB + (-SB % 4)]
    q = 128
    for o_, s_ in zip(offs, sizes):
        if o_ != q:
            raise ValueError("CFX1 offsets")
        q += s_
    if q != len(p) or cw != CW or CR % CROWS or cbytes != CR * cw * 8 or ns != NS:
        raise ValueError("CFX1 size")
    exp = sum(max(4, aw >> k) * max(4, ah >> k) for k in range(lv)) if aw else 0
    if abytes != exp:
        raise ValueError("CFX1 atlas size")

    def ia(o_, n):
        return list(struct.unpack_from(f"<{n}i", p, o_))

    def fa(o_, n):
        return list(struct.unpack_from(f"<{n}f", p, o_))

    strings = p[offs[10]:offs[10] + SB]
    eff = ia(offs[0], E * 8)
    effects = []
    for k in range(E):
        r = eff[k * 8:k * 8 + 8]
        if r[2] < 0 or r[2] + r[3] > L or r[0] < 0 or r[0] + r[1] > SB:
            raise ValueError("CFX1 effect range")
        effects.append({"name": strings[r[0]:r[0] + r[1]].decode("utf-8"), "nameOff": r[0], "nameLen": r[1], "first": r[2],
                        "count": r[3], "loopMs": r[4], "flags": r[5]})
    ei, ef = ia(offs[1], L * 16), fa(offs[2], L * 28)
    elems = []
    for k in range(L):
        i = ei[k * 16:k * 16 + 16]
        if i[11] < 0 or i[11] + i[12] > V or i[10] >= CR or i[10] < -1:
            raise ValueError("CFX1 elem range")
        elems.append({"i": i, "f": ef[k * 28:k * 28 + 28]})
    vv = ia(offs[3], V * 4)
    vis = [tuple(vv[k * 4:k * 4 + 3]) for k in range(V)]
    for kd, a, b in vis:
        if (kd == 0 and not 0 <= a < M) or (kd == 1 and not 0 <= a < E) or (kd == 2 and (a < 0 or a + b > SB)):
            raise ValueError("CFX1 visual range")
    mt = fa(offs[4], M * 8)
    mats = [mt[k * 8:k * 8 + 8] for k in range(M)]
    im = ia(offs[5], IR * (ns + 4))
    impact = [im[k * (ns + 4):(k + 1) * (ns + 4)] for k in range(IR)]
    if any(not -1 <= x < E for x in im):
        raise ValueError("CFX1 impact range")
    wp = ia(offs[6], W * 8)
    weapons = [wp[k * 8:k * 8 + 8] for k in range(W)]
    tr = ia(offs[7], 32)
    cv = struct.unpack_from(f"<{CR * cw * 4}e", p, offs[8])
    curves = []
    for k in range(CR // CROWS):
        rows = []
        for r in range(CROWS):
            b0 = ((k * CROWS + r) * cw) * 4
            rows.append([tuple(cv[b0 + i * 4:b0 + i * 4 + 4]) for i in range(cw)])
        curves.append(rows)
    levels, q = [], offs[9]
    for k in range(lv):
        n = max(4, aw >> k) * max(4, ah >> k)
        levels.append(p[q:q + n])
        q += n
    return {"effects": effects, "elems": elems, "vis": vis, "mats": mats, "impact": impact, "weapons": weapons, "typeRow": tr,
            "curves": curves, "atlas": {"w": aw, "h": ah, "levels": levels}, "strings": bytes(strings), "skipped": skipped,
            "_exact": bytes(p)}


def build_from_zones(zone_dir, main_dir, extra_walkers=(), log=None, iwi=None, walker=None, **kw):
    """the install's FX zones -> (CFX1 object, stats). walker(path) opens a zone (default waw_zone.zone)."""
    import os
    walker = walker or waw_zone.zone
    ws = []
    for z in ZONES:
        path = os.path.join(zone_dir, z)
        if os.path.exists(path):
            ws.append(walker(path))
    ws += [w for w in extra_walkers if w is not None]
    iwi = iwi if iwi is not None else waw_tex.iwi_index(main_dir)
    b = FxBuilder(ws, iwi, log=log, **kw)
    table = None
    for w in ws:
        for (tn, _n), o in w.by_name.items():
            if tn == "FxImpactTable" and isinstance(o, dict):
                table = o
                break
        if table is not None:
            break
    weapons = [o for w in ws for (tn, _n), o in w.by_name.items() if tn == "WeaponDef" and isinstance(o, dict)]
    obj = b.build(table, weapons)
    return obj, b.stats


# ---- reference evaluation (the same math as GsvrCodFx.shader / GsvrCodFx.cs; tests + previews) ----
def curve_at(cv, row, s):
    """the 4 floats of curve row `row` (0..6) at life fraction s (linear between the CW samples, like the bilinear fetch)"""
    s = min(1.0, max(0.0, s)) * (CW - 1)
    j = min(int(s), CW - 2)
    f = s - j
    a, b = cv[row][j], cv[row][j + 1]
    return tuple(a[k] + (b[k] - a[k]) * f for k in range(4))


def particle_at(cv, life_ms, age_ms, r, gravity):
    """position offset (local xyz m, world xyz m), rotation (rad, without the initial one), size (x, y m), colour rgba of one
    particle: r = dict of rands (vx vy vz rot col size0 size1 scale), gravity m/s^2 (down)"""
    s = age_ms / life_ms if life_ms > 0 else 1.0
    lb, la = curve_at(cv, 0, s), curve_at(cv, 1, s)
    wb, wa = curve_at(cv, 2, s), curve_at(cv, 3, s)
    cb, ca = curve_at(cv, 4, s), curve_at(cv, 5, s)
    g = curve_at(cv, 6, s)
    loc = tuple((lb[k] + r["v"][k] * la[k]) * life_ms for k in range(3))
    rot = (lb[3] + r["rot"] * la[3]) * life_ms
    t = age_ms / 1000.0
    wld = [(wb[k] + r["v"][k] * wa[k]) * life_ms for k in range(3)]
    wld[1] -= 0.5 * gravity * t * t
    sx = wb[3] + r["size0"] * wa[3]
    sy = g[0] + r["size1"] * g[1]
    col = tuple(cb[k] + (ca[k] - cb[k]) * r["col"] for k in range(4))
    return loc, tuple(wld), rot, (sx, sy), col


def summary(o):
    """short JSON-able summary of a CFX1 object"""
    by_draw = {}
    for el in o["elems"]:
        d = (el["i"][15] >> 16) & 255
        by_draw[d] = by_draw.get(d, 0) + 1
    names = {DRAW_SKIP: "skipped", DRAW_PARTICLE: "particle", DRAW_DECAL: "decal", DRAW_RUNNER: "runner", DRAW_LIGHT: "light",
             DRAW_SOUND: "sound"}
    return {"effects": len(o["effects"]), "elems": len(o["elems"]), "materials": len(o["mats"]),
            "draw": {names.get(k, str(k)): v for k, v in sorted(by_draw.items())},
            "atlas": [o["atlas"]["w"], o["atlas"]["h"], len(o["atlas"]["levels"])],
            "impactRows": len(o["impact"]), "weapons": len(o["weapons"]), "curveRows": len(o["curves"]) * CROWS}


if __name__ == "__main__":
    import argparse
    import json
    import os
    import sys
    import time
    ap = argparse.ArgumentParser(description="CoD WaW FX -> CFX1 (stats + optional payload file)")
    ap.add_argument("--zone-dir", required=True)
    ap.add_argument("--main", required=True)
    ap.add_argument("--out")
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    obj, st = build_from_zones(a.zone_dir, a.main, log=lambda *x: print(*x, file=sys.stderr))
    data = enc_cfx1(obj)
    st["bytes"] = len(data)
    st["seconds"] = round(time.time() - t0, 1)
    st["summary"] = summary(obj)
    print(json.dumps(st, indent=1))
    if a.out:
        with open(a.out, "wb") as f:
            f.write(data)
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"stats": st, "effects": [e["name"] for e in obj["effects"]]}, f, indent=1)


# ---- reference spawner (GsvrCodFx.Play does the same; tests + the preview) ----
def atlas_frame(atlas, grid, r01):
    """start frame of a particle: behavior 0 fixed index, 1 random in entryCount, 2 indexed (= index here)"""
    beh, idx = atlas & 3, (atlas >> 8) & 255
    n = max(1, (grid >> 16) & 0xFFFF)
    if beh == 1:
        return int(r01 * n) % n
    return idx % n


def spawn_count(el, r01):
    """one-shot: base + 0..amp (inclusive); looping: emissions over the loop life x count (see loop_spawns)"""
    i = el["i"]
    return max(0, i[3] + int(r01 * (i[4] + 1)) if i[4] > 0 else i[3])


def loop_spawns(el, loop_ms):
    """looping elem -> (emissions, interval ms): every intervalMs for the effect's loop life (LOOP_INF_MS when endless), at most
    MAX_LOOP_SPAWNS (the interval is stretched)"""
    i = el["i"]
    life = loop_ms if loop_ms > 0 else LOOP_INF_MS
    iv = max(1, i[5])
    n = max(1, life // iv)
    if n > MAX_LOOP_SPAWNS:
        iv = life / MAX_LOOP_SPAWNS
        n = MAX_LOOP_SPAWNS
    return int(n), iv


def spawn(o, ei, rnd, t0=0.0, origin=(0.0, 0.0, 0.0), depth=0, out=None):
    """effect ei -> particles [{elem, t0 ms, life ms, origin (local m), r {...}, frame, rot0, grav}] (runners resolved)"""
    out = [] if out is None else out
    if ei < 0 or depth > MAX_RUNNER_DEPTH:
        return out
    ef = o["effects"][ei]
    for li in range(ef["first"], ef["first"] + ef["count"]):
        el = o["elems"][li]
        i, f = el["i"], el["f"]
        draw = (i[15] >> 16) & 255
        if draw not in (DRAW_PARTICLE, DRAW_RUNNER):
            continue
        if i[2]:
            n, iv = loop_spawns(el, ef["loopMs"])
            times = [k * iv for k in range(n) for _c in range(max(1, i[3]))]
        else:
            times = [0.0] * spawn_count(el, rnd())
        for tt in times:
            delay = tt + i[6] + rnd() * i[7]
            life = max(1.0, i[8] + rnd() * i[9])
            p = [origin[k] + f[k] + rnd() * f[3 + k] for k in range(3)]
            mode = i[1] & F_SPAWN_OFFSET
            if mode:
                rad = f[6] + rnd() * f[7]
                if mode == 0x10:            # sphere
                    zz = rnd() * 2 - 1
                    a = rnd() * 2 * math.pi
                    rr = math.sqrt(max(0.0, 1 - zz * zz))
                    d = (rr * math.cos(a), rr * math.sin(a), zz)
                    p = [p[k] + d[k] * rad for k in range(3)]
                else:                       # cylinder around the effect's forward axis, height along it
                    a = rnd() * 2 * math.pi
                    p = [p[0] + f[8] + rnd() * f[9], p[1] + math.cos(a) * rad, p[2] + math.sin(a) * rad]
            if draw == DRAW_RUNNER:
                vi = i[11] + int(rnd() * i[12]) % max(1, i[12])
                kd, cid, _x = o["vis"][vi]
                if kd == 1:
                    spawn(o, cid, rnd, t0 + delay, tuple(p), depth + 1, out)
                continue
            r = {"v": (rnd(), rnd(), rnd()), "rot": rnd(), "col": rnd(), "size0": rnd(), "size1": rnd(), "scale": rnd()}
            vi = i[11] + (int(rnd() * i[12]) % max(1, i[12]))
            out.append({"elem": li, "t0": t0 + delay, "life": life, "origin": tuple(p), "r": r,
                        "frame": atlas_frame(i[13], i[14], rnd()), "rot0": f[16] + rnd() * f[17], "grav": f[18] + rnd() * f[19],
                        "mat": o["vis"][vi][1], "type": i[0]})
    return out


def frame_at(atlas, grid, start, age_ms, life_ms):
    """atlas frame of a particle at age: | 4 play over life (start + life fraction x entries), else start + age x fps (wraps)"""
    n = max(1, (grid >> 16) & 0xFFFF)
    fps = (atlas >> 16) & 255
    if atlas & 4:
        return (start + int(min(0.9999, age_ms / life_ms) * n)) % n
    if fps <= 0:
        return start
    return (start + int(age_ms * fps / 1000.0)) % n
