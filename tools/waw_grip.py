#!/usr/bin/env python3
"""Weapon-in-hand GRIP FRAME of a CoD: World at War weapon, derived from the original view model (codwaw-gripfit, GSVR shooter module
"weapon grip fit", docs/gripfit.md). Stdlib only, pure functions + a table CLI; nothing from the game is written into git.

Why: the VR world held every gun by its j_gun origin plus one fixed offset, so pistols sat with the SLIDE in the palm and long guns
were off by 15-38 cm (owner report 2026-11-30, table in docs/gripfit.md). The view model's idle pose already holds the gun the way the game's animators meant it: the
right hand's finger joints (j_mid_ri_1/2, j_ring_ri_1/2, j_pinky_ri_1/2) wrap the pistol grip, the left hand's fingers wrap the fore end,
tag_flash sits at the muzzle and its x axis is the barrel. This module turns that into a grip frame in the P mesh frame (GSM1 kind-0
held mesh: origin j_gun, Unity axes, metres, barrel ~ +Z):

  grip   the point the closed fist holds = the centroid of the six right-hand finger joints, when it lies within GRIP_SURFACE_MAX of
         the gun's surface (a fist hovering further than GRIP_SNAP is pulled toward its nearest surface point). Poses tried: idle frame 0,
         the raise / first raise end frames; when no pose's hand holds the gun, a per-class template (CLASS_GRIP) that must lie on it.
  fwd    the barrel = tag_flash's x axis (WaW forward) in the P frame; +Z when the model has no tag_flash ("jgun")
  up     j_gun's up (WaW z -> Unity +Y) made orthogonal to fwd
  rot    the rotation whose +Z = fwd and +Y = up (Unity Quaternion.LookRotation(fwd, up)), expressed in the P frame
  fore   the support-hand point (same rule with the left-hand fingers), only when it lies FORE_MIN..FORE_MAX ahead of the grip along the
         barrel (rifles / SMGs / MGs; a pistol's left hand cups the right hand -> none)

The world (GsvrGripFit) places the held gun so that this frame coincides with the canonical VR grip frame on the controller (+ the
player's one-time hand calibration + an optional per-weapon fine tune): heldRot = canon * tune * inverse(rot), heldPos = gripWorld -
heldRot * grip. Aim = the grip frame's forward, so shots leave along the visual barrel.

Pack chunk "CGRP" (GSX1, PACK_REV 17; older loaders skip unknown chunks):
  int32 hdr[4]   version 1, rows N, words per row 20, 0
  row[N * 20]    int32 weapon id, int32 flags, float grip xyz, float rot xyzw, float fore xyz, float muzzle xyz (tag_flash, P frame),
                 float fwd xyz, float surf (fist -> gun surface, m), 0
  flags: bit0 grip valid (no row at all = the world keeps its default hold), bit1 grip from a pose's right hand on the gun (else the
         class template), bit2 fwd from tag_flash, bit3 fore-grip valid, bit4 sanity ok (every rule of sanity() passed)

usage: waw_grip.py table [--weapons a,b,..] [--json out.json] [--obj-dir DIR --obj a,b]   every MP weapon of the scratch / install zone
"""
import json
import math
import os
import struct
import sys

VERSION = 1
ROW_WORDS = 20
GRIP_SURFACE_MAX = 0.06     # m: the fist (finger centroid) must be this close to the gun's surface = the hand holds the handle
GRIP_SNAP = 0.015           # m: a fist further from the surface is pulled toward its nearest surface point until this far (the
                            #    handle axis of a thin stock lies ~1.5 cm under the surface; mg42 / dp28 / type100 hands hover 3-5 cm)
ITEM_SURFACE_MAX = 0.08     # m: grenades / equipment (the fingers wrap a round body)
FORE_SURFACE_MAX = 0.06     # m: the support hand on the fore end
FORE_MIN, FORE_MAX = 0.12, 0.8      # m ahead of the grip along the barrel (GsvrCodWeapon.ForegripMinM / MaxM)
RIGHT_FINGERS = tuple(f"j_{f}_ri_{k}" for f in ("mid", "ring", "pinky") for k in (1, 2))
LEFT_FINGERS = tuple(f"j_{f}_le_{k}" for f in ("mid", "ring", "pinky") for k in (1, 2))
# the world's previous hold (GsvrCodWeapon before codwaw-gripfit): P origin at hand + C * (0, -0.02, -0.06); the canonical fist centre
# is hand + C * CANON_PALM, so the old fist sat at P = CANON_PALM - OLD_OFFSET (same rotation C in both)
CANON_PALM = (0.0, 0.0, 0.04)
OLD_OFFSET = (0.0, -0.02, -0.06)
LEGACY_FIST = tuple(CANON_PALM[k] - OLD_OFFSET[k] for k in range(3))
# sanity limits
SANE_FWD_DEG = 6.0          # fwd vs the P frame's +Z (j_gun barrel axis)
SANE_MUZZLE_AHEAD = 0.05    # m: tag_flash at least this far ahead of the grip
SANE_MUZZLE_SIDE = 0.15     # m: tag_flash at most this far off the grip's forward line (barrel above the hand, not beside it)

F_GRIP, F_HANDLE, F_FLASH, F_FORE, F_SANE = 1, 2, 4, 8, 16


# ── vector / quaternion helpers (xyzw, Unity convention for LookRotation) ──
def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a):
    return math.sqrt(dot(a, a))


def norm(a):
    ln = length(a)
    return (a[0] / ln, a[1] / ln, a[2] / ln) if ln > 1e-12 else (0.0, 0.0, 1.0)


def mean(pts):
    n = len(pts)
    return (sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n, sum(p[2] for p in pts) / n)


def angle_deg(a, b):
    c = dot(norm(a), norm(b))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def look_rotation(fwd, up):
    """Unity Quaternion.LookRotation(fwd, up) as (x, y, z, w): +Z -> fwd, +Y -> up made orthogonal."""
    z = norm(fwd)
    x = cross(up, z)
    if length(x) < 1e-9:                     # up parallel to fwd: any perpendicular
        x = cross((1.0, 0.0, 0.0) if abs(z[0]) < 0.9 else (0.0, 1.0, 0.0), z)
    x = norm(x)
    y = cross(z, x)
    m00, m01, m02 = x[0], y[0], z[0]
    m10, m11, m12 = x[1], y[1], z[1]
    m20, m21, m22 = x[2], y[2], z[2]
    tr = m00 + m11 + m22
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        q = ((m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s, 0.25 * s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2
        q = (0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s)
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2
        q = ((m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s)
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2
        q = ((m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s)
    if q[3] < 0:
        q = (-q[0], -q[1], -q[2], -q[3])
    ln = math.sqrt(sum(c * c for c in q))
    return tuple(c / ln for c in q)


def qrot(q, v):
    x, y, z, w = q
    tx = 2 * (y * v[2] - z * v[1])
    ty = 2 * (z * v[0] - x * v[2])
    tz = 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + (y * tz - z * ty), v[1] + w * ty + (z * tx - x * tz), v[2] + w * tz + (x * ty - y * tx))


# ── the grip frame ──
def near(pts, c, r):
    r2 = r * r
    return [p for p in pts if (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2 <= r2]


def closest_on_tri(p, a, b, c):
    """Closest point to p on triangle abc (Ericson, Real-Time Collision Detection 5.1.5)."""
    ab, ac, ap = sub(b, a), sub(c, a), sub(p, a)
    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = sub(p, b)
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return add(a, mul(ab, d1 / (d1 - d3)))
    cp = sub(p, c)
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return add(a, mul(ac, d2 / (d2 - d6)))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        return add(b, mul(sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6))))
    den = 1.0 / (va + vb + vc)
    return add(a, add(mul(ab, vb * den), mul(ac, vc * den)))


def surface_closest(p, tris, cap=1.0):
    """(distance, closest point) from p to the nearest triangle; (cap, p) when there is none closer."""
    best, bq = cap * cap, p
    for a, b, c in tris:
        # cheap reject: the triangle lies further than cap on the x axis
        if min(a[0], b[0], c[0]) - p[0] > cap or p[0] - max(a[0], b[0], c[0]) > cap:
            continue
        q = closest_on_tri(p, a, b, c)
        d = (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2
        if d < best:
            best, bq = d, q
    return math.sqrt(best), bq


def surface_dist(p, tris, cap=1.0):
    """Distance from p to the nearest triangle (m), cap when there is none closer."""
    return surface_closest(p, tris, cap)[0]


def hand_point(bones, names):
    pts = [bones[n][0] for n in names if n in bones]
    return mean(pts) if len(pts) >= 3 else None


def grip_frame(bones, tris, item=False, fallback=None):
    """bones: name -> (pos, xdir, zdir) in the P frame (Unity axes, m; xdir = the bone's WaW forward, zdir = its WaW up);
    tris: the held mesh's triangles [(a, b, c)] in the P frame; item: a grenade / equipment (no barrel rules);
    fallback: a grip point (P frame) to use when the hand of this pose does not hold the gun (class template).
    -> dict (see the module doc) or None when neither the hand nor the fallback gives a grip."""
    flags = 0
    fist = hand_point(bones, RIGHT_FINGERS)
    dist, near_pt = surface_closest(fist, tris) if fist is not None else (1.0, None)
    if fist is not None and (dist <= GRIP_SURFACE_MAX or item and dist <= ITEM_SURFACE_MAX):
        grip, src = fist, "hand"
        flags |= F_GRIP | F_HANDLE
        if not item and dist > GRIP_SNAP:
            grip = add(near_pt, mul(sub(fist, near_pt), GRIP_SNAP / dist))
    elif fallback is not None:
        grip, src = tuple(fallback), "class"
        flags |= F_GRIP
        dist, near_pt = surface_closest(grip, tris)
        if not item and GRIP_SNAP < dist <= GRIP_SURFACE_MAX:
            grip = add(near_pt, mul(sub(grip, near_pt), GRIP_SNAP / dist))
    else:
        return None
    if "tag_flash" in bones:
        fwd = norm(bones["tag_flash"][1])
        muzzle = bones["tag_flash"][0]
        flags |= F_FLASH
    else:
        fwd = (0.0, 0.0, 1.0)
        muzzle = (0.0, 0.0, 0.0)
    jup = norm(bones["j_gun"][2]) if "j_gun" in bones else (0.0, 1.0, 0.0)
    up = norm(sub(jup, mul(fwd, dot(jup, fwd))))
    rot = look_rotation(fwd, up)
    fore = None
    fc = hand_point(bones, LEFT_FINGERS)
    if fc is not None and not item:
        along = dot(sub(fc, grip), fwd)
        if FORE_MIN <= along <= FORE_MAX and surface_dist(fc, tris) <= FORE_SURFACE_MAX:
            fore = fc
            flags |= F_FORE
    out = {"grip": grip, "fist": fist if fist is not None else grip, "rot": rot, "fwd": fwd, "up": up, "fore": fore, "muzzle": muzzle,
           "flags": flags, "surf": dist, "src": src, "item": item}
    if not sanity(out, tris):
        out["flags"] |= F_SANE
    return out


def sanity(g, tris):
    """The rules every derived grip must pass; [] = sane. Used by the converter (flag bit4) and the tests."""
    bad = []
    if not g["flags"] & F_GRIP:
        return ["no grip"]
    if tris:
        lo = [min(min(t[0][k], t[1][k], t[2][k]) for t in tris) for k in range(3)]
        hi = [max(max(t[0][k], t[1][k], t[2][k]) for t in tris) for k in range(3)]
        if any(g["grip"][k] < lo[k] - 0.02 or g["grip"][k] > hi[k] + 0.02 for k in range(3)):
            bad.append("grip outside the gun's box")
    lim = ITEM_SURFACE_MAX if g.get("item") else GRIP_SURFACE_MAX
    if g["surf"] > lim:
        bad.append(f"fist {g['surf'] * 100:.1f} cm from the gun surface")
    if not g.get("item") and surface_dist(g["grip"], tris) > GRIP_SNAP + 0.001:
        bad.append("grip not on the handle")
    if g.get("item"):
        return bad
    a = angle_deg(g["fwd"], (0.0, 0.0, 1.0))
    if a > SANE_FWD_DEG:
        bad.append(f"barrel {a:.1f} deg off the gun axis")
    if g["flags"] & F_FLASH:
        d = sub(g["muzzle"], g["grip"])
        ahead = dot(d, g["fwd"])
        side = length(sub(d, mul(g["fwd"], ahead)))
        if ahead < SANE_MUZZLE_AHEAD:
            bad.append(f"muzzle only {ahead * 100:.1f} cm ahead of the grip")
        if side > SANE_MUZZLE_SIDE:
            bad.append(f"muzzle {side * 100:.1f} cm off the grip line")
        if dot(d, g["up"]) < 0:
            bad.append("muzzle below the grip")
    if g["fore"] is not None:
        al = dot(sub(g["fore"], g["grip"]), g["fwd"])
        if not FORE_MIN <= al <= FORE_MAX:
            bad.append("fore-grip not ahead of the grip")
    return bad


def bones_from_rel(rig, rel, u_pos, u_dir, qrot_waw):
    """rel: per rig bone (q, t) relative to j_gun (WaW axes, inches) -> name -> (pos, xdir, zdir) in Unity axes / metres."""
    out = {}
    for bi, b in enumerate(rig["bones"]):
        q, t = rel[bi]
        out[b["name"]] = (u_pos(t), u_dir(qrot_waw(q, (1.0, 0.0, 0.0))), u_dir(qrot_waw(q, (0.0, 0.0, 1.0))))
    return out


def is_item(wfile):
    """Grenades / equipment (weaponType grenade): held in the fist, no barrel rules."""
    return (wfile or {}).get("weaponType") == "grenade"


def grip_class(wfile):
    """Template group of a weapon file for the class fallback (CLASS_GRIP)."""
    wf = wfile or {}
    if is_item(wf):
        return "item"
    return {"pistol": "pistol", "smg": "smg", "mg": "mg", "spread": "shotgun"}.get(wf.get("weaponClass"), "rifle")


# Class templates (P frame, m): the median grip of the weapons of that group whose idle hand holds the handle (waw_grip.py table on
# the German WaW 1.7 install, 2026-11-30). Only used when no pose of a weapon holds the gun (type99rifle: its idle / pullout clips
# park the right hand 33 cm under the stock), and only when the template point lies on that gun's surface (sanity).
CLASS_GRIP = {"pistol": (-0.005, -0.078, -0.040), "smg": (-0.006, -0.080, -0.170), "rifle": (-0.016, -0.072, -0.230),
              "mg": (-0.015, -0.063, -0.191), "shotgun": (-0.002, -0.044, -0.185)}


def derive(bone_sets, tris, wfile=None):
    """bone_sets: [(label, bones)] of the candidate poses, idle first (then raise / first raise end frames); tris: the held mesh
    (idle pose, P frame). The first pose whose right hand holds the gun gives the grip; else the class template (on the idle bones).
    -> grip dict + "pose" label, or None."""
    item = is_item(wfile)
    for label, bones in bone_sets:
        g = grip_frame(bones, tris, item)
        if g is not None:
            g["pose"] = label
            return g
    if not bone_sets:
        return None
    g = grip_frame(bone_sets[0][1], tris, item, CLASS_GRIP.get(grip_class(wfile)))
    if g is not None:
        g["pose"] = "class:" + grip_class(wfile)
        if g["surf"] > GRIP_SURFACE_MAX:         # the template misses this gun: no grip (the world keeps its default hold)
            return None
    return g


def legacy_error(g):
    """How far the old hold (P origin + OLD_OFFSET: LEGACY_FIST in the P frame) put the player's fist from the derived grip (m)."""
    return length(sub(LEGACY_FIST, g["grip"]))


# ── CGRP chunk ──
def enc_cgrp(rows):
    """rows: [grip dict + "wid"] (grip_frame output or dec_cgrp rows) -> payload bytes."""
    b = bytearray(struct.pack("<4i", VERSION, len(rows), ROW_WORDS, 0))
    for g in rows:
        fore = g["fore"] if g["fore"] is not None else (0.0, 0.0, 0.0)
        b += struct.pack("<2i", g["wid"], g["flags"])
        b += struct.pack("<18f", *g["grip"], *g["rot"], *fore, *g["muzzle"], *g["fwd"], g["surf"], 0.0)
    return bytes(b)


def dec_cgrp(p):
    ver, n, words, _ = struct.unpack_from("<4i", p, 0)
    if ver != VERSION or words != ROW_WORDS or n < 0 or 16 + n * words * 4 != len(p):
        raise ValueError("CGRP header")
    rows = []
    for i in range(n):
        o = 16 + i * words * 4
        wid, fl = struct.unpack_from("<2i", p, o)
        f = struct.unpack_from("<18f", p, o + 8)
        rows.append({"wid": wid, "flags": fl, "grip": f[0:3], "rot": f[3:7], "fore": f[7:10] if fl & F_FORE else None,
                     "muzzle": f[10:13], "fwd": f[13:16], "surf": f[16]})
    return rows


# ── table CLI (offline: every MP weapon of the zone) ──
def weapon_grips(builder, names, files, arms_index=0, keep_surfs=False):
    """[(weapon name, view model, grip dict or None, (kept surfaces or None, tris), error)] for the given weapon files (builder.zw open)."""
    import codwaw_pack as C
    import waw_export
    import waw_xmodel as X
    arms = builder.find_arms()
    am = arms[arms_index]
    out = []
    for wn in names:
        try:
            wd = builder.zw.by_name.get(("WeaponDef", wn))
            if wd is None:
                out.append((wn, "", None, (None, []), "no WeaponDef"))
                continue
            info = waw_export.weapon_info(builder.zw, wd)
            gun = X.model_from_zone(builder.zw, info["viewModel"])
            hid = set(waw_export.hidden_surfaces(gun, set(info["hideTags"])))
            gsurfs = [s for i, s in enumerate(gun["lods"][0]["surfs"]) if i not in hid]
            g, keep, tris = C.grip_of_view(builder.zw, am, gun, gsurfs, info["anims"], files.get(wn) if files else None)
            out.append((wn, info["viewModel"], g, (keep if keep_surfs else None, tris), ""))
        except Exception as ex:     # noqa: BLE001 - one broken weapon is a table row, not a crash
            out.append((wn, "", None, (None, []), f"{type(ex).__name__}: {ex}"[:160]))
    return out


def fmt(v):
    return "(" + ", ".join(f"{c * 100:+5.1f}" for c in v) + ")"


def write_obj(path, keep, g, u_pos):
    """The held mesh (P frame) as a Wavefront OBJ + the grip frame as a JSON side file (offline previews only, scratch dir)."""
    with open(path, "w") as fh:
        base = 1
        for _s, P, _N in keep:
            for p in P:
                u = u_pos(p)
                fh.write(f"v {u[0]:.5f} {u[1]:.5f} {u[2]:.5f}\n")
            for a, b, c in _s["tris"]:
                fh.write(f"f {base + a} {base + b} {base + c}\n")
            base += len(P)
    with open(os.path.splitext(path)[0] + ".grip.json", "w") as fh:
        json.dump(dict({k: g[k] for k in ("grip", "fist", "rot", "fwd", "up", "fore", "muzzle", "flags", "surf", "pose")},
                       legacy=LEGACY_FIST, canonPalm=CANON_PALM, oldOffset=OLD_OFFSET), fh)


def main(argv=None):
    import argparse
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import codwaw_pack as C
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["table"])
    ap.add_argument("--game-root", default=os.environ.get("CODWAW_GAME_ROOT", os.path.expanduser("~/MacBackup/GameInstalls/CoDWaW")))
    ap.add_argument("--zone-dir", default=os.environ.get("CODWAW_FF_DIR", "/Volumes/Daten/codwaw_scratch/ff"))
    ap.add_argument("--weapons", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--obj-dir", default="")
    ap.add_argument("--obj", default="")
    a = ap.parse_args(argv)
    names = [w for w in a.weapons.split(",") if w] or [wf for _c, wf, _k in C.CATALOG]
    b = C.Builder(a.game_root, zone_dir=a.zone_dir)
    b.zw = C.open_walker(os.path.join(a.zone_dir, "common_mp.ff"))
    files = C.load_weapon_files(os.path.join(a.game_root, "main"))
    objs = set(w for w in a.obj.split(",") if w)
    rows = weapon_grips(b, names, files, keep_surfs=bool(objs))
    print(f"{'weapon':32s} {'grip cm (P frame)':24s} {'source':14s} {'fwd':20s} {'fore cm':24s} {'old err':>7s} {'surf':>5s} sanity")
    js, nbad = [], 0
    for wn, vm, g, kp, err in rows:
        if g is None:
            itm = not err and is_item(files.get(wn))
            print(f"{wn:32s} -- {err or ('item: no hand on it in any pose, the world keeps its default hold' if itm else 'no grip (no pose holds the gun, class template misses)')}")
            nbad += 0 if itm else 1
            js.append({"weapon": wn, "error": err or "no grip"})
            continue
        bad = sanity(g, kp[1])
        nbad += 1 if bad else 0
        fore = fmt(g["fore"]) if g["fore"] is not None else "-"
        print(f"{wn:32s} {fmt(g['grip']):24s} {g['pose']:14s} ({g['fwd'][0]:+.2f},{g['fwd'][1]:+.2f},{g['fwd'][2]:+.2f}) {fore:24s} "
              f"{legacy_error(g) * 100:6.1f}c {g['surf'] * 100:4.1f}c {'ok' if not bad else '; '.join(bad)}")
        js.append({"weapon": wn, "viewModel": vm, "class": grip_class(files.get(wn)), "pose": g["pose"], "grip": g["grip"], "fwd": g["fwd"],
                   "up": g["up"], "rot": g["rot"], "fore": g["fore"], "muzzle": g["muzzle"], "flags": g["flags"], "surf": g["surf"],
                   "legacyErr": legacy_error(g), "sane": not bad, "why": bad})
        if kp[0] and wn in objs and a.obj_dir:
            os.makedirs(a.obj_dir, exist_ok=True)
            write_obj(os.path.join(a.obj_dir, wn + ".obj"), kp[0], g, C.u_pos)
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(js, fh, indent=1)
    print(f"{len(rows)} weapons, {nbad} without a sane grip")
    return 1 if nbad else 0


if __name__ == "__main__":
    sys.exit(main())
