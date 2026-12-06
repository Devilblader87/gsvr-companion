"""UT2004 skeletal meshes -> baked pose snapshots for Udon (no BoneWeight[] there): UE Viewer psk (mesh + skeleton + weights) and psa (animation) files are read, one
animation frame is skinned on the CPU and the result is a plain static mesh (pack mesh dict, Unity metres). Stdlib only. psk / psa from umodel are Y-mirrored (MIRROR_MESH):
positions are skinned in the mirrored space and un-mirrored at the end, so the result is in UE axes like the own StaticMesh reader.
Root bone convention (UE2 stores the root orientation conjugated) is detected per mesh by comparing a rest-like animation frame with the rest pose (`detect_convention`)."""
import math, struct


def _chunks(b):
    o = 0; c = {}
    while o + 32 <= len(b):
        name = b[o:o + 20].split(b"\0")[0].decode("latin1")
        _t, sz, cnt = struct.unpack_from("<iii", b, o + 20)
        c[name] = (o + 32, sz, cnt)
        o += 32 + sz * cnt
    return c


def _bone_name(raw):
    return raw.split(b"\0")[0].decode("latin1")


def read_psk(path):
    """-> dict(points, wedges [(point, u, v, mat)], faces [(w0, w1, w2, mat, smooth)] (stored order), bones [(name, parent, pos, quat xyzw)], weights [(w, point, bone)])"""
    with open(path, "rb") as fh:
        b = fh.read()
    c = _chunks(b)
    for k in ("PNTS0000", "VTXW0000", "FACE0000", "REFSKELT", "RAWWEIGHTS"):
        if k not in c:
            raise ValueError("not a skeletal psk (%s missing): %s" % (k, path))
    o, _s, n = c["PNTS0000"]
    points = [struct.unpack_from("<3f", b, o + 12 * k) for k in range(n)]
    o, s, n = c["VTXW0000"]
    wedges = []
    for k in range(n):
        pi = struct.unpack_from("<H", b, o + s * k)[0]
        u, v = struct.unpack_from("<2f", b, o + s * k + 4)
        wedges.append((pi, u, v, b[o + s * k + 12]))
    o, s, n = c["FACE0000"]
    faces = []
    for k in range(n):
        if s == 12:
            w0, w1, w2, m, _a, sg = struct.unpack_from("<3HBBI", b, o + 12 * k)
        else:
            w0, w1, w2, m, _a, sg = struct.unpack_from("<3IBBI", b, o + s * k)
        faces.append((w0, w1, w2, m, sg))
    o, s, n = c["REFSKELT"]
    bones = []
    for k in range(n):
        r = o + s * k
        name = _bone_name(b[r:r + 64])
        _fl, _nc, parent = struct.unpack_from("<iii", b, r + 64)
        q = struct.unpack_from("<4f", b, r + 76)
        p = struct.unpack_from("<3f", b, r + 92)
        bones.append((name, parent, p, q))
    o, s, n = c["RAWWEIGHTS"]
    weights = [struct.unpack_from("<fii", b, o + s * k) for k in range(n)]
    nm = c["MATT0000"][2] if "MATT0000" in c else max((f[3] for f in faces), default=-1) + 1
    return dict(points=points, wedges=wedges, faces=faces, bones=bones, weights=weights, nmats=nm)


def read_psa(path):
    """-> dict(bones [names], seqs {name: dict(frames, rate, first)}, keys [(pos, quat)] flat: frame-major, bone-minor over all sequences)"""
    with open(path, "rb") as fh:
        b = fh.read()
    c = _chunks(b)
    if "BONENAMES" not in c or "ANIMINFO" not in c or "ANIMKEYS" not in c:
        raise ValueError("not a psa: " + path)
    o, s, n = c["BONENAMES"]
    bones = [_bone_name(b[o + s * k:o + s * k + 64]) for k in range(n)]
    o, s, n = c["ANIMINFO"]
    seqs = {}
    for k in range(n):
        r = o + s * k
        name = _bone_name(b[r:r + 64])
        _nb, _ri, _kc, _kq, _kr, track, rate, _sb, first, nraw = struct.unpack_from("<iiiiiffiii", b, r + 128)
        seqs[name] = dict(frames=nraw, rate=rate, first=first)
    o, s, n = c["ANIMKEYS"]
    keys = []
    for k in range(n):
        v = struct.unpack_from("<7f", b, o + s * k)
        keys.append((v[0:3], v[3:7]))
    return dict(bones=bones, seqs=seqs, keys=keys)


# ---- tiny rigid transform maths (rotation matrix rows, translation)
def qmat(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def mmul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def mvec(m, v):
    return tuple(m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2] for i in range(3))


def compose(parent, local):
    """(R, t) = parent o local"""
    R, t = parent; r, p = local
    tt = mvec(R, p)
    return (mmul(R, r), (tt[0] + t[0], tt[1] + t[1], tt[2] + t[2]))


def invert(g):
    R, t = g
    Rt = tuple(tuple(R[j][i] for j in range(3)) for i in range(3))
    v = mvec(Rt, t)
    return (Rt, (-v[0], -v[1], -v[2]))


IDENT = (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), (0.0, 0.0, 0.0))


def _local(pos, q, conj):
    x, y, z, w = q
    if conj:
        x, y, z = -x, -y, -z
    return (qmat((x, y, z, w)), tuple(pos))


def globals_of(parents, locals_):
    out = []
    for i, l in enumerate(locals_):
        p = parents[i]
        out.append(compose(out[p], l) if 0 <= p < i else l)
    return out


def rest_globals(psk, conj_root, conj_other=False):
    par = [b[1] for b in psk["bones"]]
    loc = [_local(b[2], b[3], conj_root if i == 0 else conj_other) for i, b in enumerate(psk["bones"])]
    return globals_of(par, loc)


def frame_locals(psk, psa, seq, frame, conj_root, conj_other=False):
    """local transforms of every psk bone at (sequence, frame); bones without an animation track keep their rest local"""
    s = psa["seqs"][seq]
    frame = max(0, min(int(frame), s["frames"] - 1))
    nb = len(psa["bones"])
    idx = {n: i for i, n in enumerate(psa["bones"])}
    out = []
    for i, (name, parent, pos, q) in enumerate(psk["bones"]):
        j = idx.get(name)
        if j is None:
            out.append(_local(pos, q, conj_root if i == 0 else conj_other)); continue
        p, qq = psa["keys"][(s["first"] + frame) * nb + j]
        if qq[0] * qq[0] + qq[1] * qq[1] + qq[2] * qq[2] + qq[3] * qq[3] < 0.25:      # empty track (all zero): the bone keeps its rest transform
            out.append(_local(pos, q, conj_root if i == 0 else conj_other)); continue
        out.append(_local(p, qq, conj_root if i == 0 else conj_other))
    return out


def skin(psk, bind, pose):
    """psk points skinned from the bind pose to `pose` (lists of global (R, t)) -> [xyz] (same, mirrored, space as the psk)"""
    npnt = len(psk["points"])
    inf = [[] for _ in range(npnt)]
    for w, pt, bn in psk["weights"]:
        if 0 <= pt < npnt and 0 <= bn < len(bind):
            inf[pt].append((w, bn))
    mats = [compose(pose[i], invert(bind[i])) for i in range(len(bind))]
    out = []
    for k, p in enumerate(psk["points"]):
        if not inf[k]:
            out.append(tuple(p)); continue
        tw = sum(w for w, _ in inf[k]) or 1.0
        acc = [0.0, 0.0, 0.0]
        for w, bn in inf[k]:
            R, t = mats[bn]
            v = mvec(R, p)
            f = w / tw
            acc[0] += f * (v[0] + t[0]); acc[1] += f * (v[1] + t[1]); acc[2] += f * (v[2] + t[2])
        out.append(tuple(acc))
    return out


def detect_convention(psk, psa, seq=None):
    """-> (conj_root, conj_other) whose skinned first frame of `seq` is closest to the rest points (bind pose == animation frame for a rest-like pose; the wrong
    conjugation tears the mesh apart). Falls back to (True, False)."""
    best = None
    seqs = [seq] if seq in psa["seqs"] else list(psa["seqs"])[:3]
    for cr in (True, False):
        for co in (False, True):
            try:
                bind = rest_globals(psk, cr, co)
            except IndexError:
                continue
            err = 0.0
            for sq in seqs:
                loc = frame_locals(psk, psa, sq, 0, cr, co)
                loc[0] = _local(psk["bones"][0][2], psk["bones"][0][3], cr)         # the root of an animation carries the view placement: compare the child bones only
                pose = globals_of([b[1] for b in psk["bones"]], loc)
                pts = skin(psk, bind, pose)
                err += sum(math.dist(a, b) for a, b in zip(pts, psk["points"])) / max(1, len(pts))
            if best is None or err < best[0]:
                best = (err, cr, co)
    return (best[1], best[2], best[0]) if best else (True, False, 0.0)


def bake(psk, psa, seq, frame, conv):
    """one animation frame -> points in UE axes (un-mirrored). conv = (conj_root, conj_other[, err])"""
    cr, co = conv[0], conv[1]
    bind = rest_globals(psk, cr, co)
    if psa is None or seq is None or seq not in psa["seqs"]:
        pts = list(psk["points"])
    else:
        pose = globals_of([b[1] for b in psk["bones"]], frame_locals(psk, psa, seq, frame, cr, co))
        pts = skin(psk, bind, pose)
    return [(p[0], -p[1], p[2]) for p in pts]


def to_mesh(psk, pts, U, scale=1.0, flip=True):
    """baked points (UE axes, UE units) -> pack mesh dict(v, n, uv, col, subs) + the used material slots. Faces keep the engine's winding (a, c, b under Unity); per point normals
    of the faces sharing a smoothing group."""
    P = [U((p[0] * scale, p[1] * scale, p[2] * scale)) for p in pts]
    wedges = psk["wedges"]
    faces = []
    for w0, w1, w2, m, sg in psk["faces"]:
        faces.append((w1, w0, w2, m, sg))                       # restore the engine's winding (the exporter swaps wedge 0 and 1)
    facen = []
    by_pt = {}
    for fi, (a, b, c, m, sg) in enumerate(faces):
        pa, pb, pc = (wedges[w][0] for w in (a, b, c))
        u = [P[pb][i] - P[pa][i] for i in range(3)]
        v = [P[pc][i] - P[pa][i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        facen.append(n)
        for q in (pa, pb, pc):
            by_pt.setdefault(q, []).append(fi)
    slots = sorted({f[3] for f in faces})
    sub_of = {s: k for k, s in enumerate(slots)}
    vmap, V, N, UV = {}, [], [], []
    subs = [[] for _ in slots]
    for fi, (a, b, c, m, sg) in enumerate(faces):
        tri = []
        for w in (a, b, c):
            key = (w, sg)
            if key not in vmap:
                pt, u_, v_, _m = wedges[w]
                acc = [0.0, 0.0, 0.0]
                for fj in by_pt.get(pt, ()):
                    if fj == fi or (faces[fj][4] & sg):
                        fn = facen[fj]
                        acc[0] += fn[0]; acc[1] += fn[1]; acc[2] += fn[2]
                ln = math.sqrt(acc[0] ** 2 + acc[1] ** 2 + acc[2] ** 2) or 1.0
                vmap[key] = len(V); V.append(P[pt]); UV.append((u_, v_)); N.append((acc[0] / ln, acc[1] / ln, acc[2] / ln))
            tri.append(vmap[key])
        subs[sub_of[m]] += [tri[0], tri[2], tri[1]] if flip else tri
    return dict(v=V, n=N, uv=UV, col=None, subs=subs), slots
