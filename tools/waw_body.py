#!/usr/bin/env python3
"""World at War MP soldier body animations -> the CXAN chunk of the CoD NATION pack (PACK_REV 11, docs/nation_pack.md; tools/codwaw_pack.py). Python 3 stdlib only.

BYOG: everything comes from the player's own common_mp.ff (pb_* full-body and pt_* torso xanims) and the CDUM soldier xmodels; the
output goes into the companion's pack, never into a repo.

Model (docs/xanim.md "MP body animations"):
  * one CANONICAL skeleton for every soldier: the union of the bones of all CDUM rigs (body part + head part, keyed by (part, name)),
    local binds from the first soldier that has the bone. Clips are baked ONCE on it (the soldiers' bodies differ < 1.3 cm in their
    bind positions), so all four soldiers share one bone texture.
  * each soldier skins its existing kind-9 CDUM mesh (posed at frame 0 of DUMMY_ANIM): bind = that soldier's own frame-0 pose of the
    bone (exactly the pose the mesh vertices are in), W = the canonical pose of the clip frame. v' = sum w (Wq (Bq^-1 (v - Bt)) + Wt).
  * head-part bones that also exist in the body (j_spine4, j_neck, j_head) take the body bone's pose (the game drives bones by name);
    face bones (eyelids, lips ...) are folded into the head's j_head (rigid face: their anims are a few mm).
  * only bones some vertex uses (+ the attach / pivot tags) are stored ("compact" bones).
  * full-body clips (layer 0): model-space pose per compact bone. Long loops (pb_stand_alert is 24.7 s) are cut to LOOP_CAP_S with a
    LOOP_XFADE_S cross-fade baked into the start so the cut loop is seamless. Death clips keep the root motion (delta part) so the
    body falls where the anim moves it.
  * torso clips (layer 1, pt_*: upper body only): every torso bone (j_spinelower subtree) relative to the torso root (torso_stabilizer)
    of the clip's own pose; the world re-roots them on the base clip's torso root (shader GoldSrcVR/CodBody), so a reload / flinch /
    fire plays over any leg clip.

Frames: Unity axes (WaW (x fwd, y left, z up, inches) -> Unity (-y, z, x) * 0.0254, quaternions (y, -z, -x, w)), model space of the
CDUM mesh (feet at y 0, facing +Z).
"""
import math
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import waw_xanim  # noqa: E402
import waw_pose  # noqa: E402
import waw_xmodel as X  # noqa: E402

BODY_FPS = 15.0
LOOP_CAP_S = 4.0
LOOP_XFADE_S = 0.4
CXAN_VERSION = 1
TEX_HALF = 1            # tex is stored as float16 (RGBAHalf texture in the world): 1 mm at 2 m, half the size
INCH = 0.0254

# (clip name in the pack, xanim, layer 0 body / 1 torso). The order is the role id (GsvrCodBody.R* constants): append only.
CLIPS = (
    # rifle / smg / mg (the MP default "alert" set)
    ("stand_idle", "pb_stand_alert", 0),
    ("stand_ads", "pb_stand_ads", 0),
    ("walk_f", "pb_stand_shoot_walk_forward", 0),
    ("walk_b", "pb_stand_shoot_walk_back", 0),
    ("walk_l", "pb_stand_shoot_walk_left", 0),
    ("walk_r", "pb_stand_shoot_walk_right", 0),
    ("run_f", "pb_combatrun_forward_loop", 0),
    ("run_b", "pb_combatrun_back_loop", 0),
    ("run_l", "pb_combatrun_left_loop", 0),
    ("run_r", "pb_combatrun_right_loop", 0),
    ("sprint", "pb_sprint", 0),
    ("crouch_idle", "pb_crouch_alert", 0),
    ("crouch_f", "pb_crouch_run_forward", 0),
    ("crouch_b", "pb_crouch_run_back", 0),
    ("crouch_l", "pb_crouch_run_left", 0),
    ("crouch_r", "pb_crouch_run_right", 0),
    ("prone_idle", "pb_prone_aim", 0),
    ("prone_f", "pb_prone_crawl", 0),
    ("prone_b", "pb_prone_crawl_back", 0),
    ("prone_l", "pb_prone_crawl_left", 0),
    ("prone_r", "pb_prone_crawl_right", 0),
    ("jump", "pb_standjump_takeoff", 0),
    ("land", "pb_standjump_land", 0),
    # deaths
    ("death_front", "pb_stand_death_lowerback", 0),
    ("death_back", "pb_stand_death_frontspin", 0),
    ("death_head", "pb_stand_death_head_collapse", 0),
    ("death_neck", "pb_stand_death_neckdeath", 0),
    ("death_legs", "pb_stand_death_legs", 0),
    ("death_explosive", "pb_stand_death_headchest_topple", 0),
    ("death_run_f", "pb_death_run_forward_crumple", 0),
    ("death_run_b", "pb_death_run_back", 0),
    ("death_run_l", "pb_death_run_left", 0),
    ("death_run_r", "pb_death_run_right", 0),
    ("death_crouch", "pb_crouch_death_clutchchest", 0),
    ("death_crouch_head", "pb_crouch_death_headshot_front", 0),
    ("death_prone", "pb_prone_death_quickdeath", 0),
    # pistol set
    ("p_stand_idle", "pb_stand_alert_pistol", 0),
    ("p_walk_f", "pb_combatwalk_forward_loop_pistol", 0),
    ("p_walk_b", "pb_combatwalk_back_loop_pistol", 0),
    ("p_walk_l", "pb_combatwalk_left_loop_pistol", 0),
    ("p_walk_r", "pb_combatwalk_right_loop_pistol", 0),
    ("p_run_f", "pb_pistol_run_fast", 0),
    ("p_run_b", "pb_combatrun_back_loop_pistol", 0),
    ("p_run_l", "pb_combatrun_left_loop_pistol", 0),
    ("p_run_r", "pb_combatrun_right_loop_pistol", 0),
    ("p_sprint", "pb_sprint_pistol", 0),
    ("p_crouch_idle", "pb_crouch_alert_pistol", 0),
    ("p_crouch_f", "pb_crouch_run_forward_pistol", 0),
    ("p_prone_idle", "pb_prone_aim_pistol", 0),
    ("p_prone_f", "pb_prone_crawl_pistol", 0),
    # launcher (bazooka / panzerschreck) + grenade in hand
    ("l_stand_idle", "pb_stand_alert_rpg", 0),
    ("l_run_f", "pb_combatrun_forward_rpg", 0),
    ("l_crouch_idle", "pb_crouch_alert_rpg", 0),
    ("g_stand_idle", "pb_hold_idle", 0),
    ("g_run_f", "pb_hold_run", 0),
    # torso layer: reload / fire / flinch (hit feedback) / throw / melee
    ("t_reload_rifle", "pt_reload_stand_rifle", 1),
    ("t_reload_auto", "pt_reload_stand_auto", 1),
    ("t_reload_pistol", "pt_reload_stand_pistol", 1),
    ("t_reload_crouch", "pt_reload_crouch_rifle", 1),
    ("t_reload_prone", "pt_reload_prone_rifle", 1),
    ("t_fire_rifle", "pt_rifle_fire", 1),
    ("t_fire_auto", "pt_stand_shoot_auto", 1),
    ("t_fire_pistol", "pt_stand_shoot_pistol", 1),
    ("t_flinch_f", "pt_flinch_forward", 1),
    ("t_flinch_b", "pt_flinch_back", 1),
    ("t_flinch_l", "pt_flinch_left", 1),
    ("t_flinch_r", "pt_flinch_right", 1),
    ("t_throw", "pt_stand_grenade_throw", 1),
    ("t_throw_crouch", "pt_crouch_grenade_throw", 1),
    ("t_melee", "pt_melee_right2right_1", 1),
)
DEATH_PREFIX = "death"
ATTACH = ("tag_weapon_right", "tag_weapon_left", "tag_eye", "torso_stabilizer", "j_spinelower")
TORSO_ROOT, TORSO_TOP = "torso_stabilizer", "j_spinelower"
SHARED_HEAD = ("j_spine4", "j_neck", "j_head")        # head-part bones driven by the body bone of the same name


def u_pos(p):
    return (-p[1] * INCH, p[2] * INCH, p[0] * INCH)


def u_quat(q):
    x, y, z, w = X.qnorm(q)
    if w < 0:
        x, y, z, w = -x, -y, -z, -w
    return (y, -z, -x, w)


def _nlerp(a, b, t):
    if a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3] < 0:
        b = (-b[0], -b[1], -b[2], -b[3])
    return X.qnorm(tuple(a[k] + (b[k] - a[k]) * t for k in range(4)))


def _inv(p):
    q, t = p
    iq = X.qconj(X.qnorm(q))
    r = X.qrot(iq, t)
    return iq, (-r[0], -r[1], -r[2])


# ───────────────────────────── canonical skeleton ─────────────────────────────
def soldier_rig(body, head):
    """the CDUM rig (body + head attached at the head's root bone), as codwaw_pack.Builder.dummies builds it"""
    return waw_pose.build_rig([(body, None), (head, head["bones"][0]["name"])])


def part_of(rig, bi):
    return 0 if bi < rig["models"][1][1] else 1


def canonical(rigs):
    """union skeleton of the soldier rigs -> {bones: [{key, name, part, parent, local_q, local_t, model_t, attached, shared}], index}"""
    bones, index = [], {}
    for rig in rigs:
        for bi, b in enumerate(rig["bones"]):
            key = (part_of(rig, bi), b["name"])
            if key in index:
                continue
            p = b["parent"]
            pk = (part_of(rig, p), rig["bones"][p]["name"]) if p >= 0 else None
            if pk is not None and pk not in index:
                raise ValueError(f"canonical: parent {pk} of {key} not placed")
            index[key] = len(bones)
            bones.append({"key": key, "name": b["name"], "part": key[0], "parent": index[pk] if pk else -1,
                          "local_q": b["local_q"], "local_t": b["local_t"], "model_t": b.get("model_t", (0.0, 0.0, 0.0)),
                          "attached": key[0] == 1 and p >= 0 and part_of(rig, p) == 0,
                          "shared": key[0] == 1 and b["name"] in SHARED_HEAD})
    return {"bones": bones, "index": index}


def pose_canon(canon, local, root=None):
    """model-space (q, t) per canonical bone under the anim locals {name: (q, t)} (rotation replaces, translation adds to model_t);
    head bones shared with the body copy the body bone, the attached head root sits on its body parent with identity.
    root = optional (q, t) applied on top (root motion)."""
    out = []
    body = canon["index"]
    for b in canon["bones"]:
        if b["shared"]:
            out.append(out[body[(0, b["name"])]])
            continue
        if b["attached"]:
            out.append(out[b["parent"]])
            continue
        lt = local.get(b["name"]) if local else None
        if lt:
            mt = b["model_t"]
            lq, ltr = lt[0], (mt[0] + lt[1][0], mt[1] + lt[1][1], mt[2] + lt[1][2])
        else:
            lq, ltr = b["local_q"], b["local_t"]
        if b["parent"] < 0:
            w = (X.qnorm(lq), ltr)
            out.append(X.compose(root, w) if root else w)
        else:
            out.append(X.compose(out[b["parent"]], (lq, ltr)))
    return out


def fold_target(canon, ci):
    """canonical bone a vertex weight on bone ci goes to: head-part face bones -> the head's j_head, else itself"""
    b = canon["bones"][ci]
    if b["part"] == 1 and not b["shared"] and b["name"] not in ATTACH and not b["attached"]:
        return canon["index"].get((1, "j_head"), ci)
    return ci


def torso_set(canon):
    """canonical bones in the j_spinelower subtree (incl., through the attached head)"""
    top = canon["index"].get((0, TORSO_TOP))
    out = set()
    for i, b in enumerate(canon["bones"]):
        p = i
        while p >= 0:
            if p == top:
                out.add(i)
                break
            p = canon["bones"][p]["parent"]
    return out


# ───────────────────────────── clip sampling ─────────────────────────────
def _blend_locals(a, b, t):
    out = {}
    for n in set(a) | set(b):
        if n in a and n in b:
            (qa, ta), (qb, tb) = a[n], b[n]
            out[n] = (_nlerp(qa, qb, t), tuple(ta[k] + (tb[k] - ta[k]) * t for k in range(3)))
        else:
            out[n] = a.get(n) or b.get(n)
    return out


def delta_at(anim, f):
    """root motion (q, t) of the delta part at source frame f, None without one"""
    d = anim.get("delta")
    if not d:
        return None
    q = waw_xanim.sample_quat(d["quat"], f) if "quat" in d else (0.0, 0.0, 0.0, 1.0)
    t = waw_xanim.sample_trans(d["trans"], f) if "trans" in d else (0.0, 0.0, 0.0)
    return q, t


def clip_frames(anim, fps=BODY_FPS, cap=LOOP_CAP_S, xfade=LOOP_XFADE_S, root_motion=False):
    """[(locals, root or None)] sampled at fps; loops longer than cap are cut to cap with a baked cross-fade (seamless)."""
    sr = anim["framerate"] or 30.0
    nf = anim["numframes"]
    dur = anim["duration"] if anim["framerate"] else 0.0
    if nf <= 0 or dur <= 0:
        return [(waw_xanim.sample(anim, 0), None)], 0.0, False
    loop = anim["loop"]
    length = dur
    cut = loop and dur > cap + xfade
    if cut:
        length = cap
    n = max(2, int(round(length * fps)) + 1)
    out = []
    for i in range(n):
        t = min(length, i / fps)
        loc = waw_xanim.sample(anim, min(nf, t * sr))
        if cut and t < xfade:
            loc = _blend_locals(waw_xanim.sample(anim, min(nf, (length + t) * sr)), loc, t / xfade)
        root = delta_at(anim, min(nf, t * sr)) if root_motion else None
        out.append((loc, root))
    return out, length, loop


# ───────────────────────────── chunk ─────────────────────────────
def build(zone_walker, soldiers, log=print, clips=None, root_motion=None, speeds=False, bone_prefix=None):
    """soldiers: [{dummy, mesh, rig, world0 (the soldier's frame-0 pose = its mesh pose), vertCount}] (codwaw_pack.Builder.dummies)
    -> CXAN chunk dict (or None when no soldier / no clip).
    clips: the (name, xanim, layer) table (default CLIPS, the MP soldier set; the Nazi Zombies pack passes waw_zombies.BODY_CLIPS);
    root_motion(name) -> bool: which clips keep the delta part (default: the death clips); speeds: clipF[3] = the clip's root speed
    in m/s (True: the decoded delta part's horizontal travel / duration, or a callable xanim name -> m/s; 0 in the MP CXAN, so the nation
    packs stay byte-identical); bone_prefix(name) -> str: the clip's bone names get that prefix (the Nazi Zombies pack's hellhounds: their
    skeleton is renamed zd_* so it sits beside the zombies' in one canonical skeleton, waw_zombies.DOG_PREFIX; None = no renaming)."""
    if not soldiers:
        return None
    clips_tab = CLIPS if clips is None else tuple(clips)
    rm = root_motion or (lambda n: n.startswith(DEATH_PREFIX))
    canon = canonical([s["rig"] for s in soldiers])
    cb = canon["bones"]
    # vertex weights -> canonical (folded) bones
    sk_rows, used = [], set()
    for s in soldiers:
        rig = s["rig"]
        rows = []
        for model, off in rig["models"]:
            for sf in model["lods"][0]["surfs"]:
                for wl in sf["weights"]:
                    acc = {}
                    for bi, w in wl:
                        if w <= 0:
                            continue
                        ci = fold_target(canon, canon["index"][(part_of(rig, off + bi), rig["bones"][off + bi]["name"])])
                        acc[ci] = acc.get(ci, 0.0) + w
                    rows.append(sorted(acc.items(), key=lambda x: -x[1])[:4])
                    used.update(acc)
        if len(rows) != s["vertCount"]:
            raise ValueError(f"CXAN: soldier {s['dummy']} has {len(rows)} weighted verts, mesh {s['vertCount']}")
        sk_rows.append(rows)
    for nm in ATTACH:
        if (0, nm) in canon["index"]:
            used.add(canon["index"][(0, nm)])
        elif (1, nm) in canon["index"]:
            used.add(canon["index"][(1, nm)])
    compact = sorted(used)
    if len(compact) > 255:
        raise ValueError("CXAN: more than 255 skin bones")
    cidx = {c: i for i, c in enumerate(compact)}
    torso = torso_set(canon)

    def compact_parent(ci):
        p = cb[ci]["parent"]
        while p >= 0 and p not in cidx:
            p = cb[p]["parent"]
        return cidx[p] if p >= 0 else -1

    bones = [{"name": cb[c]["name"], "parent": compact_parent(c), "flags": (1 if c in torso else 0) | (2 if cb[c]["part"] == 1 else 0)}
             for c in compact]
    # per soldier bind = its own frame-0 pose of every compact bone (identity where the soldier has no such bone)
    bind = array("f")
    for s in soldiers:
        rig = s["rig"]
        mine = {}
        for bi, b in enumerate(rig["bones"]):
            mine.setdefault((part_of(rig, bi), b["name"]), bi)
        for c in compact:
            bi = mine.get(cb[c]["key"])
            if bi is None:
                bind.extend((0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0))
                continue
            q, t = s["world0"][bi]
            bind.extend(u_quat(q) + u_pos(t) + (1.0 if c in torso else 0.0,))
    vbone, vweight = array("i"), array("f")
    sold = []
    for s, rows in zip(soldiers, sk_rows):
        vf = len(vbone)
        for wl in rows:
            tot = sum(w for _, w in wl) or 1.0
            bs = [cidx[c] for c, _ in wl] + [0] * (4 - len(wl))
            ws = [w / tot for _, w in wl] + [0.0] * (4 - len(wl))
            vbone.append(bs[0] | bs[1] << 8 | bs[2] << 16 | bs[3] << 24)
            vweight.extend(ws)
        sold.append({"dummy": s["dummy"], "mesh": s["mesh"], "vertFirst": vf, "vertCount": len(vbone) - vf})
    # clips
    ref_locals = waw_xanim.sample(waw_xanim.decode(zone_walker, clips_tab[0][1]), 0) if ("XAnimParts", clips_tab[0][1]) in zone_walker.by_name else {}
    root_ci = canon["index"].get((0, TORSO_ROOT))
    tex = array("f")
    clips = []
    missing = []
    for role, (cname, an, layer) in enumerate(clips_tab):
        if ("XAnimParts", an) not in zone_walker.by_name:
            missing.append(an)
            clips.append({"name": cname, "xanim": an, "role": role, "layer": layer, "frames": 0, "texelFirst": len(tex) // 4,
                          "flags": 0, "fps": BODY_FPS, "seconds": 0.0, "srcFps": 0.0})
            continue
        a = waw_xanim.decode(zone_walker, an)
        frames, length, loop = clip_frames(a, root_motion=rm(cname))
        pre = bone_prefix(cname) if bone_prefix else ""
        if pre:
            frames = [({pre + k: v for k, v in loc.items()}, root) for loc, root in frames]
        t0 = len(tex) // 4
        for loc, root in frames:
            if layer == 1:
                full = dict(ref_locals)
                full.update(loc)
                world = pose_canon(canon, full)
                ir = _inv(world[root_ci]) if root_ci is not None else ((0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0))
                for c in compact:
                    q, t = X.compose(ir, world[c]) if c in torso else world[c]
                    tex.extend(u_quat(q))
                    tex.extend(_vec4(t, layer))
            else:
                world = pose_canon(canon, loc, root)
                for c in compact:
                    q, t = world[c]
                    tex.extend(u_quat(q))
                    tex.extend(_vec4(t, layer))
        clips.append({"name": cname, "xanim": an, "role": role, "layer": layer, "frames": len(frames), "texelFirst": t0,
                      "flags": (1 if loop else 0) | (2 if length < a["duration"] - 1e-3 else 0), "fps": BODY_FPS,
                      "seconds": length, "srcFps": a["framerate"], "speed": (speeds(an) if callable(speeds) else root_speed(a)) if speeds else 0.0})
    if missing:
        log(f"CXAN: xanims not in the zone (clip left empty): {', '.join(missing)}")
    if (len(tex) // 4) % 2:
        tex.extend((0.0, 0.0, 0.0, 0.0))
    att = []
    for nm in ATTACH:
        c = canon["index"].get((0, nm), canon["index"].get((1, nm)))
        att.append(cidx[c] if c is not None and c in cidx else -1)
    out = {"texW": 1024, "soldiers": sold, "bones": bones, "bind": bind, "clips": clips, "vbone": vbone, "vweight": vweight,
           "tex": tex, "attach": att}
    nb = len(compact)
    log(f"CXAN: {len(sold)} soldiers, canonical {len(cb)} bones -> {nb} skin bones, {len([c for c in clips if c['frames']])} clips, "
        f"{sum(c['frames'] for c in clips)} frames @ {BODY_FPS:g} fps, {len(tex) * 4 / 1e6:.2f} MB bone texture")
    return out


def root_speed(anim):
    """horizontal root travel of the delta part / the clip duration, m/s (0 without a delta part or duration)"""
    d = anim.get("delta")
    nf, dur = anim.get("numframes") or 0, anim.get("duration") or 0.0
    if not d or "trans" not in d or dur <= 0 or nf <= 0:
        return 0.0
    a = waw_xanim.sample_trans(d["trans"], 0)
    b = waw_xanim.sample_trans(d["trans"], nf)
    return math.hypot(b[0] - a[0], b[1] - a[1]) * INCH / dur


def _vec4(t, layer):
    p = u_pos(t)
    return (p[0], p[1], p[2], 0.0)


# ───────────────────────────── binary ─────────────────────────────
def _b(a):
    if sys.byteorder != "little":
        a = array(a.typecode, a)
        a.byteswap()
    return a.tobytes()


def enc_cxan(o, name):
    """int32 hdr[16] version 1, soldiers S, bones B, clips C, weight verts V, texels T, texW, attach[5] (tag_weapon_right,
    tag_weapon_left, tag_eye, torso root, pitch pivot: compact bone or -1), 0 x 4;
    int32 sold[S*4] CDUM row, GSM1 mesh (kind 9), vertFirst, vertCount;  int32 bone[B*4] parent, nameOff, nameLen, flags;
    float bind[S*B*8];  int32 clip[C*8] role, layer, frames, texelFirst, flags, nameOff, nameLen, xanimLen (name = clip + xanim);
    float clipF[C*4] fps, seconds, srcFps, 0;  int32 vbone[V];  float vweight[V*4];  half tex[T*4] (hdr[12] = TEX_HALF = 1, T even:
    the texel count is padded to an even number so the payload stays 4-aligned)"""
    S, B, C = len(o["soldiers"]), len(o["bones"]), len(o["clips"])
    hdr = array("i", [CXAN_VERSION, S, B, C, len(o["vbone"]), len(o["tex"]) // 4, o["texW"]] + list(o["attach"]) + [TEX_HALF, 0, 0, 0])
    sold = array("i")
    for s in o["soldiers"]:
        sold.extend([s["dummy"], s["mesh"], s["vertFirst"], s["vertCount"]])
    bone = array("i")
    for b in o["bones"]:
        no, nl = name(b["name"])
        bone.extend([b["parent"], no, nl, b["flags"]])
    clip, clipF = array("i"), array("f")
    for c in o["clips"]:
        no, nl = name(c["name"])
        _xo, xl = name(c["xanim"])
        clip.extend([c["role"], c["layer"], c["frames"], c["texelFirst"], c["flags"], no, nl, xl])
        clipF.extend([c["fps"], c["seconds"], c["srcFps"], c.get("speed", 0.0)])
    if len(o["bind"]) != S * B * 8 or len(o["vweight"]) != 4 * len(o["vbone"]) or len(o["tex"]) % 4:
        raise ValueError("CXAN table sizes")
    tex = struct.pack(f"<{len(o['tex'])}e", *o["tex"])
    tex += b"\0" * (-len(tex) % 4)
    return b"".join(_b(a) for a in (hdr, sold, bone, array("f", o["bind"]), clip, clipF, array("i", o["vbone"]),
                                     array("f", o["vweight"]))) + tex


def _arr(code, data, off, n):
    a = array(code)
    a.frombytes(bytes(data[off:off + 4 * n]))
    if len(a) != n:
        raise ValueError("CXAN short")
    if sys.byteorder != "little":
        a.byteswap()
    return a, off + 4 * n


def dec_cxan(p, s):
    h, off = _arr("i", p, 0, 16)
    ver, S, B, C, V, T, tw = h[:7]
    if ver != CXAN_VERSION or S < 0 or not 0 <= B <= 255 or C < 0 or V < 0 or T < 0 or tw <= 0 or h[12] != TEX_HALF:
        raise ValueError("CXAN header")
    sold, off = _arr("i", p, off, S * 4)
    bone, off = _arr("i", p, off, B * 4)
    bind, off = _arr("f", p, off, S * B * 8)
    clip, off = _arr("i", p, off, C * 8)
    clipF, off = _arr("f", p, off, C * 4)
    vbone, off = _arr("i", p, off, V)
    vweight, off = _arr("f", p, off, V * 4)
    if off + T * 8 > len(p):
        raise ValueError("CXAN short")
    tex = array("f", struct.unpack_from(f"<{T * 4}e", bytes(p[off:off + T * 8]))) if T else array("f")
    off += T * 8
    if off != len(p):
        raise ValueError(f"CXAN size {len(p)} != {off}")
    o = {"texW": tw, "attach": list(h[7:12]), "soldiers": [], "bones": [], "bind": bind, "clips": [], "vbone": vbone,
         "vweight": vweight, "tex": tex}
    for i in range(S):
        r = sold[i * 4:i * 4 + 4]
        if r[2] < 0 or r[2] + r[3] > V:
            raise ValueError("CXAN soldier range")
        o["soldiers"].append({"dummy": r[0], "mesh": r[1], "vertFirst": r[2], "vertCount": r[3]})
    for i in range(B):
        r = bone[i * 4:i * 4 + 4]
        if not -1 <= r[0] < B:
            raise ValueError("CXAN bone parent")
        o["bones"].append({"parent": r[0], "name": s(r[1], r[2]), "flags": r[3]})
    for i in range(C):
        r, f = clip[i * 8:i * 8 + 8], clipF[i * 4:i * 4 + 4]
        if r[2] < 0 or r[3] < 0 or r[3] + r[2] * 2 * B > T or r[1] not in (0, 1):
            raise ValueError(f"CXAN clip {i} range")
        o["clips"].append({"role": r[0], "layer": r[1], "frames": r[2], "texelFirst": r[3], "flags": r[4], "name": s(r[5], r[6]),
                           "xanim": s(r[5] + r[6], r[7]), "fps": f[0], "seconds": f[1], "srcFps": f[2], "speed": f[3]})
    for a in o["attach"]:
        if not -1 <= a < B:
            raise ValueError("CXAN attach bone")
    return o


# ───────────────────────────── CPU reference (= GoldSrcVR/CodBody shader, GsvrCodBody.cs) ─────────────────────────────
def _texq(o, i):
    t = o["tex"]
    return (t[4 * i], t[4 * i + 1], t[4 * i + 2], t[4 * i + 3])


def _texp(o, i):
    t = o["tex"]
    return (t[4 * i], t[4 * i + 1], t[4 * i + 2])


def frame_at(c, t):
    """clip time (s) -> fractional frame: wrapped for a loop, held at the last frame otherwise"""
    n = c["frames"]
    if n <= 1:
        return 0.0
    f = max(0.0, t * c["fps"])
    if c["flags"] & 1:
        return f % (n - 1)
    return min(f, n - 1.0)


def clip_pose(o, c, t, b):
    """(q, t) of compact bone b in clip c at time t (Unity, model space; torso clips: torso-root space for torso bones)"""
    nb = len(o["bones"])
    f = frame_at(c, t)
    f0 = int(math.floor(f))
    f1 = min(f0 + 1, c["frames"] - 1)
    u = f - f0
    a = c["texelFirst"] + f0 * 2 * nb + 2 * b
    z = c["texelFirst"] + f1 * 2 * nb + 2 * b
    q = _nlerp(_texq(o, a), _texq(o, z), u)
    pa, pz = _texp(o, a + 1), _texp(o, z + 1)
    return q, tuple(pa[k] + (pz[k] - pa[k]) * u for k in range(3))


def skin_point(o, soldier, pose, bones4, w4, v):
    """v' = sum w (Wq (Bq^-1 (v - Bt)) + Wt); pose = [(q, t)] per compact bone (Unity)"""
    nb = len(o["bones"])
    acc = [0.0, 0.0, 0.0]
    for b, w in zip(bones4, w4):
        if w <= 0:
            continue
        g = (soldier * nb + b) * 8
        bq = tuple(o["bind"][g:g + 4])
        bt = tuple(o["bind"][g + 4:g + 7])
        l = X.qrot(X.qconj(bq), (v[0] - bt[0], v[1] - bt[1], v[2] - bt[2]))
        q, t = pose[b]
        r = X.qrot(q, l)
        for k in range(3):
            acc[k] += w * (r[k] + t[k])
    return tuple(acc)


TORSO_IN_S, TORSO_OUT_S = 0.12, 0.2


def blend_pose(a, b, w):
    """nlerp / lerp from pose a to pose b by w"""
    return _nlerp(a[0], b[0], w), tuple(a[1][k] + (b[1][k] - a[1][k]) * w for k in range(3))


def torso_weight(c, t):
    """weight of a torso clip t seconds after its start: ramps in over TORSO_IN_S, out over the last TORSO_OUT_S (loops stay at 1)"""
    if c is None or c["frames"] <= 0 or t < 0:
        return 0.0
    if c["flags"] & 1:
        return min(1.0, t / TORSO_IN_S)
    return max(0.0, min(1.0, t / TORSO_IN_S, (c["seconds"] - t) / TORSO_OUT_S))


def _qaxis_x(a):
    return (math.sin(a * 0.5), 0.0, 0.0, math.cos(a * 0.5))


def draw_pose(o, st):
    """pose [(q, t)] per compact bone for a draw state (= the GoldSrcVR/CodBody vertex shader and GsvrCodBody.BonePose):
    st = {a: clip, ta: s, b: clip or None, tb: s, wa: 0..1 (weight of a over the fading-out b), t: torso clip or None, tt: s,
    pitch: rad (upper body about the pitch pivot, + = aim down: Unity rotation about +X)}"""
    nb = len(o["bones"])
    root, piv = o["attach"][3], o["attach"][4]

    def base(b):
        p = clip_pose(o, st["a"], st["ta"], b)
        if st.get("b") is not None and st.get("wa", 1.0) < 1.0:
            p = blend_pose(clip_pose(o, st["b"], st["tb"], b), p, st["wa"])
        return p

    wt = torso_weight(st.get("t"), st.get("tt", 0.0))
    rp = base(root) if root >= 0 else None
    pv = base(piv)[1] if piv >= 0 else (0.0, 0.0, 0.0)
    pitch = st.get("pitch", 0.0)
    rq = _qaxis_x(pitch)
    out = []
    for b in range(nb):
        p = base(b)
        if o["bones"][b]["flags"] & 1:
            if wt > 0 and rp is not None:
                p = blend_pose(p, X.compose(rp, clip_pose(o, st["t"], st["tt"], b)), wt)
            if pitch:
                d = X.qrot(rq, (p[1][0] - pv[0], p[1][1] - pv[1], p[1][2] - pv[2]))
                p = (X.qnorm(X.qmul(rq, p[0])), (pv[0] + d[0], pv[1] + d[1], pv[2] + d[2]))
        out.append(p)
    return out


def clip_by_name(o, name):
    for c in o["clips"]:
        if c["name"] == name:
            return c
    return None
