"""vat_baker - skeletal animation -> Vertex Animation Textures (VAT) for GSVR worlds (Udon cannot set BoneWeight[] at runtime).

Generic, stdlib only (runs inside the frozen companion). Input = the converter's NEUTRAL rig (plain dicts, see `validate_rig`); output = a `bake` dict
(meta + textures + mesh) and `write_bake` (PNG / raw half + meta json). The GPU side is shader/GsvrUnityVatLit.shader (spec in MODULE.md).

Neutral rig
  mesh      dict(v [(x,y,z)] final-space bind vertices, n [(x,y,z)] normals, uv [(u,v)], subs [[tri idx...] per material slot])  (= the pack mesh dict)
  skeleton  [dict(name, parent (-1 root, parent index < child index), pos (x,y,z), rot (qx,qy,qz,qw))]   local bind transform in RIG space
  weights   per mesh vertex [(bone, weight)...] (any count, baker keeps the 4 strongest and renormalises)
  clips     {name: dict(fps, loop, frames=[[ (pos, rot) | None per bone ] per frame])}   local transforms in RIG space; None = bone keeps its bind local
  basis     3x3 rows, RIG space -> mesh space (axis swizzle / mirror / scale); default identity. Rigid bone matrices are conjugated: B M B^-1.
Formats
  "half"    tex0 RGBAHalf (pos xyz, absolute mesh units)  tex1 RGBA32 (octahedral normal in r,g)                    12 B / vertex / frame
  "packed"  tex0 RGBA32 (pos hi bytes xyz, oct u)  tex1 RGBA32 (pos lo bytes xyz, oct v); pos 16 bit inside the bake bounds   8 B / vertex / frame
  "bone"    tex0 RGBAHalf bone matrices (3 texels / bone / frame, rows of the 3x4), mesh gains uv2 = bone ids, uv3 = weights   0.2-1 B / vertex / frame
Layout (vertex formats): vertex i, global frame g -> texel x = i % W, y = g * rows + i // W; W = min(V, max_width); rows = ceil(V / W). Row 0 of the data = v 0.
"""
import json
import math
import os
import struct
import zlib

VERSION = 1
FORMATS = ("half", "packed", "bone")
IDENT3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


# ---------------------------------------------------------------- small rigid-transform maths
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


def inv3(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-12:
        raise ValueError("basis is singular")
    k = 1.0 / det
    return (((e * i - f * h) * k, (c * h - b * i) * k, (b * f - c * e) * k),
            ((f * g - d * i) * k, (a * i - c * g) * k, (c * d - a * f) * k),
            ((d * h - e * g) * k, (b * g - a * h) * k, (a * e - b * d) * k))


def compose(parent, local):
    """(R, t) = parent o local"""
    R, t = parent
    r, p = local
    tt = mvec(R, p)
    return (mmul(R, r), (tt[0] + t[0], tt[1] + t[1], tt[2] + t[2]))


def invert(g):
    R, t = g
    Rt = tuple(tuple(R[j][i] for j in range(3)) for i in range(3))
    v = mvec(Rt, t)
    return (Rt, (-v[0], -v[1], -v[2]))


def local_of(pos, rot):
    return (qmat(rot), tuple(pos))


def globals_of(parents, locals_):
    out = []
    for i, l in enumerate(locals_):
        p = parents[i]
        out.append(compose(out[p], l) if p >= 0 else l)
    return out


def normalize(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-12 else (0.0, 1.0, 0.0)


# ---------------------------------------------------------------- rig validation + skinning
def validate_rig(rig):
    for k in ("mesh", "skeleton", "weights", "clips"):
        if k not in rig:
            raise ValueError("rig misses '%s'" % k)
    m = rig["mesh"]
    nv = len(m["v"])
    if nv < 1:
        raise ValueError("mesh without vertices")
    if len(m.get("n") or m["v"]) != nv or len(rig["weights"]) != nv:
        raise ValueError("mesh v / n / weights length mismatch")
    sk = rig["skeleton"]
    for i, b in enumerate(sk):
        if not -1 <= b["parent"] < i:
            raise ValueError("bone %d: parent must be -1 or an earlier bone" % i)
    for vi, inf in enumerate(rig["weights"]):
        for bn, w in inf:
            if not 0 <= bn < len(sk):
                raise ValueError("vertex %d: bone %d out of range" % (vi, bn))
    if not rig["clips"]:
        raise ValueError("no clips")
    for name, c in rig["clips"].items():
        if not c["frames"]:
            raise ValueError("clip %s has no frames" % name)
        for fr in c["frames"]:
            if len(fr) != len(sk):
                raise ValueError("clip %s: frame has %d bones, skeleton %d" % (name, len(fr), len(sk)))
    return True


def _influences(weights, limit=4):
    out = []
    for inf in weights:
        s = sorted(((w, b) for b, w in inf if w > 0.0), reverse=True)[:limit]
        tot = sum(w for w, _ in s)
        out.append([(b, w / tot) for w, b in s] if tot > 0 else [])
    return out


def _conj(basis, M):
    """B M B^-1 for a rigid (R, t)"""
    bi = inv3(basis)
    R, t = M
    return (mmul(mmul(basis, R), bi), mvec(basis, t))


def bind_inverse(rig, basis=None):
    sk = rig["skeleton"]
    par = [b["parent"] for b in sk]
    g = globals_of(par, [local_of(b["pos"], b["rot"]) for b in sk])
    return [invert(x) for x in g], g


def skin_matrices(rig, frame, basis, inv_bind=None):
    """per bone final-space skinning matrix (R, t) of one frame: B (G_frame G_bind^-1) B^-1"""
    sk = rig["skeleton"]
    par = [b["parent"] for b in sk]
    if inv_bind is None:
        inv_bind, _ = bind_inverse(rig)
    loc = [local_of(b["pos"], b["rot"]) if frame[i] is None else local_of(frame[i][0], frame[i][1]) for i, b in enumerate(sk)]
    g = globals_of(par, loc)
    return [_conj(basis, compose(g[i], inv_bind[i])) for i in range(len(sk))]


def skin_frame(rig, frame, basis=IDENT3, inf=None, inv_bind=None):
    """CPU ground truth: (positions, normals) of the mesh in `frame` (list of per-bone (pos, rot) or None)"""
    m = rig["mesh"]
    verts, norms = m["v"], m.get("n") or [(0.0, 1.0, 0.0)] * len(m["v"])
    inf = inf or _influences(rig["weights"])
    mats = skin_matrices(rig, frame, basis, inv_bind)
    P, N = [], []
    for k, p in enumerate(verts):
        if not inf[k]:
            P.append(tuple(p)); N.append(tuple(norms[k])); continue
        ap = [0.0, 0.0, 0.0]; an = [0.0, 0.0, 0.0]
        for b, w in inf[k]:
            R, t = mats[b]
            v = mvec(R, p); nn = mvec(R, norms[k])
            ap[0] += w * (v[0] + t[0]); ap[1] += w * (v[1] + t[1]); ap[2] += w * (v[2] + t[2])
            an[0] += w * nn[0]; an[1] += w * nn[1]; an[2] += w * nn[2]
        P.append(tuple(ap)); N.append(normalize(an))
    return P, N


# ---------------------------------------------------------------- encoders
def oct_encode(n):
    x, y, z = normalize(n)
    s = abs(x) + abs(y) + abs(z)
    x, y = x / s, y / s
    if z < 0:
        x, y = (1 - abs(y)) * (1 if x >= 0 else -1), (1 - abs(x)) * (1 if y >= 0 else -1)
    return x, y


def oct_decode(u, v):
    x, y = u, v
    z = 1 - abs(x) - abs(y)
    if z < 0:
        x, y = (1 - abs(v)) * (1 if u >= 0 else -1), (1 - abs(u)) * (1 if v >= 0 else -1)
    return normalize((x, y, z))


def _b8(f):
    return max(0, min(255, int(round((f * 0.5 + 0.5) * 255.0))))


def _half(f):
    return max(-65504.0, min(65504.0, f))


def _bake_stats(P):
    lo = [min(p[i] for p in P) for i in range(3)]
    hi = [max(p[i] for p in P) for i in range(3)]
    return lo, hi


def _plan_clips(rig, step):
    """Uniform frame selection at roughly `step`, retaining one-shot endpoints and duration."""
    out = []
    for name, c in rig["clips"].items():
        fr = c["frames"]
        loop = bool(c.get("loop", True))
        count = max(1, math.ceil(len(fr) / max(1, int(step))))
        if not loop and len(fr) > 1: count = max(2, count)
        span = len(fr) if loop else len(fr) - 1
        intervals = count if loop else max(1, count - 1)
        keep = [fr[round(i * span / intervals)] for i in range(count)]
        fps = float(c.get("fps", 30.0)) * intervals / max(1, span)
        out.append((name, fps, loop, keep))
    return out


def bake_rig(rig, fmt="packed", step=1, max_width=2048, max_bones=4, max_height=None, max_bytes=None):
    """neutral rig -> bake dict(meta, textures {name: dict(w, h, kind 'rgba32'|'rgbahalf', data bytes)}, mesh)"""
    if fmt not in FORMATS:
        raise ValueError("format must be one of %s" % (FORMATS,))
    validate_rig(rig)
    basis = tuple(tuple(r) for r in (rig.get("basis") or IDENT3))
    mesh = rig["mesh"]
    nv = len(mesh["v"])
    inf = _influences(rig["weights"], max_bones)
    inv_bind, _ = bind_inverse(rig)
    # Plan before skinning/allocating; keep every clip, decimate only within clips.
    step = max(1, int(step))
    rows = 1 if fmt == "bone" else -(-nv // int(max_width))
    width = 3 * len(rig["skeleton"]) if fmt == "bone" else -(-nv // rows)
    bpp = 12 if fmt == "half" else 8
    while True:
        plan = _plan_clips(rig, step)
        height = sum(len(p[3]) for p in plan) * rows
        if (max_height is None or height <= max_height) and (max_bytes is None or width * height * bpp <= max_bytes):
            break
        if step >= max(len(c["frames"]) for c in rig["clips"].values()):
            raise ValueError("VAT budget cannot fit all clips and their endpoints")
        step += 1
    total = sum(len(p[3]) for p in plan)
    clips, g = [], 0
    for name, fps, loop, frs in plan:
        clips.append(dict(name=name, start=g, frames=len(frs), fps=round(fps, 4), loop=1 if loop else 0))
        g += len(frs)
    meta = dict(version=VERSION, format=fmt, vertex_count=nv, total_frames=total, clips=clips, step=int(step), warnings=[])
    out_mesh = {k: v for k, v in mesh.items()}
    out_mesh["n"] = list(mesh.get("n") or [])
    if fmt == "bone":
        nb = len(rig["skeleton"])
        W, H = 3 * nb, total
        data = bytearray(W * H * 8)
        gi = 0
        for _n, _f, _l, frs in plan:
            for fr in frs:
                mats = skin_matrices(rig, fr, basis, inv_bind)
                for b, (R, t) in enumerate(mats):
                    for r in range(3):
                        struct.pack_into("<4e", data, ((gi * W) + 3 * b + r) * 8, _half(R[r][0]), _half(R[r][1]), _half(R[r][2]), _half(t[r]))
                gi += 1
        uv2, uv3 = [], []
        for lst in inf:
            ids = [float(b) for b, _w in lst] + [0.0] * (4 - len(lst))
            ws = [w for _b, w in lst] + [0.0] * (4 - len(lst))
            if not lst:
                ws[0] = 0.0
            uv2.append(tuple(ids)); uv3.append(tuple(ws))
        out_mesh["uv2"], out_mesh["uv3"] = uv2, uv3
        meta.update(width=W, height=H, rows_per_frame=1, bone_count=nb)
        textures = {"tex0": dict(w=W, h=H, kind="rgbahalf", data=bytes(data))}
        if W > 4096 or H > 4096:
            meta["warnings"].append("bone texture %dx%d exceeds 4096 (Quest limit)" % (W, H))
    else:
        rows = -(-nv // int(max_width))
        W = -(-nv // rows)                      # narrowest width for that many rows: no padded texel rows
        H = total * rows
        # pass 1: ground truth (needed for the bounds of the packed format)
        frames_pn = []
        lo, hi = [1e30] * 3, [-1e30] * 3
        for _n, _f, _l, frs in plan:
            for fr in frs:
                P, N = skin_frame(rig, fr, basis, inf, inv_bind)
                frames_pn.append((P, N))
                a, b = _bake_stats(P)
                for i in range(3):
                    lo[i] = min(lo[i], a[i]); hi[i] = max(hi[i], b[i])
        size = [max(hi[i] - lo[i], 1e-6) for i in range(3)]
        pad = [s * 1e-4 for s in size]
        lo = [lo[i] - pad[i] for i in range(3)]
        size = [size[i] + 2 * pad[i] for i in range(3)]
        n0 = W * H
        if fmt == "half":
            t0 = bytearray(n0 * 8); t1 = bytearray(n0 * 4)
        else:
            t0 = bytearray(n0 * 4); t1 = bytearray(n0 * 4)
        for gi, (P, N) in enumerate(frames_pn):
            for i in range(nv):
                texel = (gi * rows + i // W) * W + (i % W)
                u, v = oct_encode(N[i])
                if fmt == "half":
                    struct.pack_into("<4e", t0, texel * 8, _half(P[i][0]), _half(P[i][1]), _half(P[i][2]), 1.0)
                    t1[texel * 4] = _b8(u); t1[texel * 4 + 1] = _b8(v); t1[texel * 4 + 3] = 255
                else:
                    q = [max(0, min(65535, int(round((P[i][a] - lo[a]) / size[a] * 65535.0)))) for a in range(3)]
                    t0[texel * 4:texel * 4 + 4] = bytes((q[0] >> 8, q[1] >> 8, q[2] >> 8, _b8(u)))
                    t1[texel * 4:texel * 4 + 4] = bytes((q[0] & 255, q[1] & 255, q[2] & 255, _b8(v)))
        meta.update(width=W, height=H, rows_per_frame=rows, bounds_min=[round(x, 6) for x in lo], bounds_size=[round(x, 6) for x in size])
        textures = {"tex0": dict(w=W, h=H, kind="rgbahalf" if fmt == "half" else "rgba32", data=bytes(t0)),
                    "tex1": dict(w=W, h=H, kind="rgba32", data=bytes(t1))}
        if H > 4096 or W > 4096:
            meta["warnings"].append("texture %dx%d exceeds 4096 (Quest limit): use step>1, fewer clips, or bone format" % (W, H))
    meta["bytes"] = sum(len(t["data"]) for t in textures.values())
    meta["bytes_per_vertex_frame"] = round(meta["bytes"] / float(nv * total), 3)
    return dict(meta=meta, textures=textures, mesh=out_mesh)


# ---------------------------------------------------------------- reference sampler (mirrors the shader; used by tests and the adapters' self checks)
def _rd_half(data, off):
    return struct.unpack_from("<4e", data, off)


def _fetch_vertex(bake, vid, g):
    m, tx = bake["meta"], bake["textures"]
    W, rows = m["width"], m["rows_per_frame"]
    texel = (g * rows + vid // W) * W + (vid % W)
    t0, t1 = tx["tex0"]["data"], tx["tex1"]["data"]
    if m["format"] == "half":
        p = _rd_half(t0, texel * 8)[:3]
        u, v = t1[texel * 4] / 255.0 * 2 - 1, t1[texel * 4 + 1] / 255.0 * 2 - 1
    else:
        hi, lo = t0[texel * 4:texel * 4 + 4], t1[texel * 4:texel * 4 + 4]
        p = tuple(m["bounds_min"][a] + (hi[a] * 256 + lo[a]) / 65535.0 * m["bounds_size"][a] for a in range(3))
        u, v = hi[3] / 255.0 * 2 - 1, lo[3] / 255.0 * 2 - 1
    return p, oct_decode(u, v)


def clip_frame_pos(clip, t, speed=1.0):
    """(i0, i1, frac) for clip time t seconds (same as VatFramePos in GsvrVat.cginc)"""
    n = clip["frames"]
    f = max(0.0, t) * clip["fps"] * speed
    if clip["loop"]:
        f = math.fmod(f, n)
        i0 = int(math.floor(f)); i1 = (i0 + 1) % n
    else:
        f = min(f, n - 1)
        i0 = int(math.floor(f)); i1 = min(i0 + 1, n - 1)
    return i0, i1, f - math.floor(f)


def sample_vertex(bake, vid, clip_name, t, speed=1.0):
    """reference VAT lookup (vertex formats): (position, normal) of vertex `vid` in clip at time t, linear between frames"""
    c = next(c for c in bake["meta"]["clips"] if c["name"] == clip_name)
    i0, i1, fr = clip_frame_pos(c, t, speed)
    p0, n0 = _fetch_vertex(bake, vid, c["start"] + i0)
    p1, n1 = _fetch_vertex(bake, vid, c["start"] + i1)
    return (tuple(p0[a] + (p1[a] - p0[a]) * fr for a in range(3)),
            normalize(tuple(n0[a] + (n1[a] - n0[a]) * fr for a in range(3))))


def sample_vertex_bone(bake, vid, clip_name, t, speed=1.0):
    """reference bone-VAT lookup: skinning with the baked 3x4 matrices and the mesh uv2 / uv3 influences"""
    m = bake["meta"]
    c = next(c for c in m["clips"] if c["name"] == clip_name)
    i0, i1, fr = clip_frame_pos(c, t, speed)
    mesh = bake["mesh"]
    p, n = mesh["v"][vid], mesh["n"][vid]
    d = bake["textures"]["tex0"]["data"]
    W = m["width"]
    res = []
    for gi in (c["start"] + i0, c["start"] + i1):
        ap = [0.0] * 3; an = [0.0] * 3
        for bi, w in zip(mesh["uv2"][vid], mesh["uv3"][vid]):
            if w <= 0:
                continue
            rows = [_rd_half(d, (gi * W + 3 * int(bi) + r) * 8) for r in range(3)]
            for a in range(3):
                ap[a] += w * (rows[a][0] * p[0] + rows[a][1] * p[1] + rows[a][2] * p[2] + rows[a][3])
                an[a] += w * (rows[a][0] * n[0] + rows[a][1] * n[1] + rows[a][2] * n[2])
        res.append((ap, an))
    (a0, n0), (a1, n1) = res
    return (tuple(a0[a] + (a1[a] - a0[a]) * fr for a in range(3)), normalize(tuple(n0[a] + (n1[a] - n0[a]) * fr for a in range(3))))


# ---------------------------------------------------------------- writers
def png_rgba(w, h, data, flip=True):
    """RGBA8 PNG; data rows are 'v = 0 first' (Unity raw order), PNG rows are top first, so rows are flipped by default"""
    rows = [data[y * w * 4:(y + 1) * w * 4] for y in range(h)]
    if flip:
        rows.reverse()
    raw = b"".join(b"\0" + r for r in rows)
    def chunk(tag, body):
        c = struct.pack(">I", len(body)) + tag + body
        return c + struct.pack(">I", zlib.crc32(tag + body) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def write_bake(bake, outdir, name):
    """files: <name>.vat.json (meta + clip table + texture file names), <name>.tex0.png|.rgbahalf, <name>.tex1.png, <name>.mesh.json"""
    os.makedirs(outdir, exist_ok=True)
    files = {}
    for k, t in bake["textures"].items():
        if t["kind"] == "rgba32":
            fn = "%s.%s.png" % (name, k)
            with open(os.path.join(outdir, fn), "wb") as fh:
                fh.write(png_rgba(t["w"], t["h"], t["data"]))
        else:
            fn = "%s.%s.rgbahalf" % (name, k)
            with open(os.path.join(outdir, fn), "wb") as fh:
                fh.write(t["data"])
        files[k] = dict(file=fn, width=t["w"], height=t["h"], kind=t["kind"])
    meta = dict(bake["meta"]); meta["textures"] = files
    with open(os.path.join(outdir, name + ".vat.json"), "w") as fh:
        json.dump(meta, fh, indent=1)
    with open(os.path.join(outdir, name + ".mesh.json"), "w") as fh:
        json.dump(bake["mesh"], fh)
    with open(os.path.join(outdir, name + ".mesh.bin"), "wb") as fh:
        fh.write(mesh_bin(bake["mesh"]))
    return meta


def mesh_bin(m):
    """compact little-endian mesh for the Unity loader: 'VATM', nv, nsub, flags (1 = uv2/uv3), then v(3f) n(3f) uv(2f) [uv2(4f) uv3(4f)] per vertex, then per submesh count + u32 indices"""
    nv = len(m["v"])
    bone = "uv2" in m
    b = bytearray(b"VATM" + struct.pack("<iii", nv, len(m["subs"]), 1 if bone else 0))
    uv = m.get("uv") or [(0.0, 0.0)] * nv
    for i in range(nv):
        b += struct.pack("<8f", *m["v"][i], *m["n"][i], *uv[i])
        if bone:
            b += struct.pack("<8f", *m["uv2"][i], *m["uv3"][i])
    for sub in m["subs"]:
        b += struct.pack("<i", len(sub)) + struct.pack("<%dI" % len(sub), *sub)
    return bytes(b)


def budget(bake):
    """VRAM / size summary of one baked character (uncompressed, no mips)"""
    m = bake["meta"]
    return dict(format=m["format"], vertices=m["vertex_count"], frames=m["total_frames"], bytes=m["bytes"], mib=round(m["bytes"] / 1048576.0, 3),
                bytes_per_vertex_frame=m["bytes_per_vertex_frame"], warnings=m["warnings"])
