"""vat_adapters - game adapters that turn game animation data into the NEUTRAL rig of vat_baker.py.

  ut2004_rig(skel, psk, psa, clips, ...)   UE Viewer psk / psa read by ut2004_skel.py (skeletal-pose-baker module): same conventions as its CPU bake
                                            (UE2 bone quaternion conjugation CONV, Y-mirrored umodel export, UE -> Unity axes), so frame k of a VAT clip
                                            equals skeletal-pose-baker's bake(psk, psa, seq, k) up to texture quantisation (tested in test_vat_adapters).
  unity_rig(mesh, skin, clips, ...)         Unity games via unitygame.py: baked mesh dict (v, n, uv, subs, bi, bw), SKIN record (bones: name, parent, pos, quat) and
                                            decode_animation_clip() dicts (tracks = path + channel + [(time, value)]). Humanoid muscle clips have no transform
                                            tracks (the decoder counts them as skipped) and cannot be baked here.
Everything stdlib; `skel` is the imported ut2004_skel module (passed in so the live converter and this module share one copy).
"""
import math

import vat_baker as vb


# ------------------------------------------------------------------ UT2004
def _vertex_points(skel, psk):
    """output vertex -> psk point index. Trick: to_mesh() copies the position of the point a vertex was split from, so feeding 'point k = (k, 0, 0)' returns k"""
    marker = [(float(k), 0.0, 0.0) for k in range(len(psk["points"]))]
    m, _slots = skel.to_mesh(psk, marker, lambda v: v, 1.0)
    return [int(round(p[0])) for p in m["v"]]


def ut2004_rig(skel, psk, psa, clips, conv=(False, True), uu=0.02, scale=1.0, loop=None, step=1):
    """clips = {out_name: psa_sequence_name}; loop = {out_name: bool} (default: idle / run / walk loop, everything else one shot).
    -> neutral rig (basis maps the mirrored psk space to Unity metres: UE (x, -y, z) -> (y, z, x) * uu * scale)"""
    cr, co = conv[0], conv[1]
    k = uu * scale
    rest = skel.bake(psk, None, None, 0, conv)
    mesh, slots = skel.to_mesh(psk, rest, lambda v: (v[1] * uu, v[2] * uu, v[0] * uu), scale)
    vpt = _vertex_points(skel, psk)
    byp = [[] for _ in psk["points"]]
    for w, pt, bn in psk["weights"]:
        if 0 <= pt < len(byp) and 0 <= bn < len(psk["bones"]):
            byp[pt].append((bn, w))
    weights = [byp[p] for p in vpt]

    def conj(i, q):
        x, y, z, w = q
        return (-x, -y, -z, w) if (cr if i == 0 else co) else (x, y, z, w)

    skeleton = [dict(name=b[0], parent=b[1] if b[1] < i else -1, pos=tuple(b[2]), rot=conj(i, b[3])) for i, b in enumerate(psk["bones"])]
    idx = {n: i for i, n in enumerate(psa["bones"])}
    nb = len(psa["bones"])
    out = {}
    for name, seq in clips.items():
        s = psa["seqs"][seq]
        frames = []
        for f in range(s["frames"]):
            fr = []
            for i, (bname, _par, _pos, _q) in enumerate(psk["bones"]):
                j = idx.get(bname)
                if j is None:
                    fr.append(None); continue
                p, q = psa["keys"][(s["first"] + f) * nb + j]
                if q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3] < 0.25:      # all-zero track: bone keeps its rest transform
                    fr.append(None); continue
                fr.append((tuple(p), conj(i, q)))
            frames.append(fr)
        lp = (loop or {}).get(name, any(t in name.lower() for t in ("idle", "run", "walk")))
        out[name] = dict(fps=float(s["rate"]), loop=bool(lp), frames=frames)
    basis = ((0.0, -k, 0.0), (0.0, 0.0, k), (k, 0.0, 0.0))
    return dict(mesh=mesh, skeleton=skeleton, weights=weights, clips=out, basis=basis, slots=slots)


# ------------------------------------------------------------------ Unity (unitygame.py)
ANIM_CH_POS, ANIM_CH_ROT, ANIM_CH_EULER, ANIM_CH_SCALE = 0, 1, 2, 3        # = unitygame.ANIM_CH_* (pass `channels=(pos, rot, euler)` if they ever change)


def _qmul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def _euler_q(e):
    """Unity euler (degrees, ZXY order) -> quaternion xyzw"""
    x, y, z = (math.radians(a) / 2 for a in e)
    qx, qy, qz = (math.sin(x), 0, 0, math.cos(x)), (0, math.sin(y), 0, math.cos(y)), (0, 0, math.sin(z), math.cos(z))
    return _qmul(_qmul(qy, qx), qz)


def _lerp_key(keys, t, n):
    if t <= keys[0][0]:
        return tuple(keys[0][1][:n])
    if t >= keys[-1][0]:
        return tuple(keys[-1][1][:n])
    lo, hi = 0, len(keys) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if keys[mid][0] <= t: lo = mid
        else: hi = mid
    t0, v0 = keys[lo]; t1, v1 = keys[hi]
    f = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
    return tuple(v0[i] + (v1[i] - v0[i]) * f for i in range(n))


def _nlerp_key(keys, t):
    q = _lerp_key(keys, t, 4)
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    # shortest path between neighbouring keys is not enforced by lerp; flip against the first key to keep hemisphere continuity
    return tuple(c / n for c in q)


def _fix_hemisphere(keys):
    out = [keys[0]]
    for t, v in keys[1:]:
        p = out[-1][1]
        if sum(a * b for a, b in zip(p, v)) < 0:
            v = tuple(-c for c in v)
        out.append((t, v))
    return out


def unity_rig(mesh, skin, clips, fps=30.0, channels=(0, 1, 2), loop=None, bone_paths=None):
    """mesh = baked Unity mesh dict (v, n, uv, subs, bi, bw: bone indices / weights per vertex), skin = unitygame SKIN record (bones: name, parent, pos, quat),
    clips = [decode_animation_clip() dict]; bone track path = bone_paths[i] or the '/'-joined parent chain of bone names (a track path matches by suffix, because the
    Animator root name is usually not part of the SKIN hierarchy). Every clip is resampled at `fps` (linear / nlerp). Bones without tracks keep their bind local."""
    pos_ch, rot_ch, eul_ch = channels
    bones = skin["bones"]
    names = []
    for i, b in enumerate(bones):
        parts, j, seen = [b["name"]], b["parent"], set()
        while j is not None and j >= 0 and j not in seen:
            seen.add(j); parts.append(bones[j]["name"]); j = bones[j]["parent"]
        names.append("/".join(reversed(parts)))
    paths = bone_paths or names
    skeleton = [dict(name=b["name"], parent=b["parent"] if b["parent"] < i else -1, pos=tuple(b["pos"]), rot=tuple(b["quat"])) for i, b in enumerate(bones)]
    nv = len(mesh["v"])
    weights = []
    for k in range(nv):
        weights.append([(int(bi), float(w)) for bi, w in zip(mesh["bi"][k], mesh["bw"][k]) if w > 0.0] if mesh.get("bi") else [])
    out = {}
    for c in clips:
        dur = max(float(c.get("stop", 0.0)) - float(c.get("start", 0.0)), 0.0)
        by = {}
        for tr in c["tracks"]:
            key = tr["path"]
            by.setdefault(key, {})[tr["channel"]] = tr["keys"]
            if tr["channel"] in (rot_ch,):
                by[key][tr["channel"]] = _fix_hemisphere(tr["keys"])
        tmax = max([k[0] for tr in c["tracks"] for k in tr["keys"]] + [dur])
        n = max(int(math.ceil(tmax * fps - 1e-6)), 1)
        lp0 = bool((loop or {}).get(c["name"], bool(c.get("flags", 0) & 2)))
        look = {}
        for i, p in enumerate(paths):
            for tp, ch in by.items():
                if tp == p or p.endswith("/" + tp) or tp.endswith("/" + p) or (tp == "" and i == 0):
                    look[i] = ch; break
        frames = []
        t0 = float(c.get("start", 0.0))
        for f in range(n + (0 if lp0 else 1)):
            t = t0 + f / fps
            fr = []
            for i, b in enumerate(bones):
                ch = look.get(i)
                if not ch or not (pos_ch in ch or rot_ch in ch or eul_ch in ch):
                    fr.append(None); continue
                p = _lerp_key(ch[pos_ch], t, 3) if pos_ch in ch else tuple(b["pos"])
                if rot_ch in ch: q = _nlerp_key(ch[rot_ch], t)
                elif eul_ch in ch: q = _euler_q(_lerp_key(ch[eul_ch], t, 3))
                else: q = tuple(b["quat"])
                fr.append((p, q))
            frames.append(fr)
        lp = (loop or {}).get(c["name"], bool(c.get("flags", 0) & 2))
        out[c["name"]] = dict(fps=fps, loop=bool(lp), frames=frames)
    m = {k: v for k, v in mesh.items() if k not in ("bi", "bw")}
    return dict(mesh=m, skeleton=skeleton, weights=weights, clips=out)
