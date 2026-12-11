#!/usr/bin/env python3
"""UT2004 map -> GSVR pack (GUP1, pack format v2 = DXT textures) converter, M1 of the UT2004 port. BYOG: reads the player's OWN install, ships nothing.

  python ut2004_pack.py build <map name> --game-root <UT2004 install> --out <file.gup> [--cache DIR] [--umodel PATH]
                              [--map-file PATH] [--fmt 2] [--tex-cap 1024] [--part-limit-mb 95] [--shading unlit|lit]
  python ut2004_pack.py inspect <file.gup>

Reuse: companion/unitygame.py (PackBuilder / write_pack / validate_pack / pack header, MATS / TEXI / NODE / LGHT sections, part splitting, size guard),
the DXT texture format of pack v2 (companion/unitytex.py level sizes), buildprog "@plan / @progress" lines. New: package + level readers (ut2004_pkg.py,
ut2004_level.py), texture / material resolver + psk reader (ut2004_assets.py), the gameplay section UTGP (JSON, below) and this assembler.
Geometry: BSP faces merged per material, static meshes instanced (one MESH per mesh, one NODE per actor), terrain split per dominant layer, flat fluid grid,
collision = solid BSP + BlockingVolume hulls + invisible solid BSP as collider-only nodes (class SKIP material), lights basic.
UTGP (extra section, utf-8 JSON, count 1; old loaders skip unknown tags): {"v":1,"game":"ut2004","map":..,"scale":m per uu,"playerstarts":[{name,pos,yaw}],
 "weaponbases":[{name,pos,yaw,weapon}],"pickups":[{name,cls,pos,yaw}],"movers":[{name,node,pos,rot,keys:[{pos,rot}],move_time,stay_open,state}],"jumpspots",
 "teleporters","volumes":[{cls,pos,box,props}],"triggers","nav":{"nodes":[{id,name,cls,pos}],"edges":[[from,to,dist,radius,height,flags,forced]]},"zones"}.
Positions are Unity metres (UE x,y,z -> Unity y,z,x, x 0.02 m per uu); yaw / rotations are degrees (Unity yaw about +Y).
"""
import argparse, hashlib, json, math, os, struct, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.join(os.path.dirname(HERE), "companion")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import unitygame as ug                                   # noqa: E402  (PackBuilder, make_material, validate_pack, write_pack ... : reused, not copied)
from ut2004_pkg import Install, Pkg, read_texture, vec3, rot3   # noqa: E402
import ut2004_level as lv                                # noqa: E402
import ut2004_assets as ua                               # noqa: E402
import ut2004_light as lt                                # noqa: E402
import ut2004_sm                                         # noqa: E402

VERSION = "ut2004pack-12"
LIGHT_EDGE_M = 1.0                                         # static meshes: faces with longer edges are split before the vertex-light bake
UU = 0.02                                                # metres per Unreal unit (pawn 44 uu radius ~ 0.88 m x 2 = 1.76 m; +-5 %)
MAX_MESH_VERTS = 60000
NODE_COLLIDER, NODE_STATIC = 1, 2


def conv_rev():
    return int(VERSION.rsplit("-", 1)[1])


def progress(stage, done, total):
    print("@progress %s %d %d" % (stage, done, total), flush=True)


# ------------------------------------------------------------------ math
def U(v, s=UU):
    """UE position -> Unity position (y, z, x) * s"""
    return (v[1] * s, v[2] * s, v[0] * s)


def rot_matrix(r):
    """UE rotator (pitch, yaw, roll int32, 65536 = 360 deg) -> 3x3 (rows), world = M * local. Axes as in the engine's rotation matrix: X forward (CP CY, CP SY, SP)."""
    p, y, ro = [x * 2.0 * math.pi / 65536.0 for x in r]
    cp, sp, cy, sy, cr, sr = math.cos(p), math.sin(p), math.cos(y), math.sin(y), math.cos(ro), math.sin(ro)
    X = (cp * cy, cp * sy, sp)
    Y = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    Z = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return [[X[0], Y[0], Z[0]], [X[1], Y[1], Z[1]], [X[2], Y[2], Z[2]]]


def unity_matrix(m):
    """UE basis matrix -> Unity basis (C M C^T with C = (x,y,z) -> (y,z,x), a proper rotation)"""
    c = [[0, 1, 0], [0, 0, 1], [1, 0, 0]]
    mm = [[sum(c[i][k] * m[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return [[sum(mm[i][k] * c[j][k] for k in range(3)) for j in range(3)] for i in range(3)]


def quat(m):
    t = m[0][0] + m[1][1] + m[2][2]
    if t > 0:
        s = math.sqrt(t + 1.0) * 2; q = ((m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, 0.25 * s)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2; q = (0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s)
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2; q = ((m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s)
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2; q = ((m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s, (m[1][0] - m[0][1]) / s)
    n = math.sqrt(sum(x * x for x in q)) or 1.0
    return tuple(x / n for x in q)


def euler_unity(r):
    """UE rotator -> Unity euler degrees (x pitch, y yaw, z roll) of the converted rotation, via the Unity matrix (ZXY order)"""
    m = unity_matrix(rot_matrix(r))
    x = math.asin(max(-1.0, min(1.0, -m[1][2])))
    if abs(m[1][2]) < 0.9999:
        y = math.atan2(m[0][2], m[2][2]); z = math.atan2(m[1][0], m[1][1])
    else:
        y = math.atan2(-m[2][0], m[0][0]); z = 0.0
    return [round(math.degrees(a), 3) for a in (x, y, z)]


def cross_sub(a, b, c):
    u = (b[0] - a[0], b[1] - a[1], b[2] - a[2]); v = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def norm(v):
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-12 else (0.0, 1.0, 0.0)


def newell(pts):
    n = [0.0, 0.0, 0.0]
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        n[0] += (a[1] - b[1]) * (a[2] + b[2]); n[1] += (a[2] - b[2]) * (a[0] + b[0]); n[2] += (a[0] - b[0]) * (a[1] + b[1])
    return tuple(n)


# ------------------------------------------------------------------ stage caches
class Cache:
    """per stage content cache (<dir>/<stage>-<key>.*): keys hash the input file stats + converter VERSION, so an update or a changed install rebuilds"""

    def __init__(self, root, log=print):
        self.root = root; self.log = log
        self.hits = {}
        if root:
            os.makedirs(root, exist_ok=True)

    def path(self, stage, key, ext):
        return os.path.join(self.root, "%s-%s.%s" % (stage, key, ext)) if self.root else None

    def get(self, stage, key, ext="bin"):
        p = self.path(stage, key, ext)
        if p and os.path.isfile(p):
            self.hits[stage] = self.hits.get(stage, 0) + 1
            with open(p, "rb") as fh:
                return fh.read()
        return None

    def put(self, stage, key, data, ext="bin"):
        p = self.path(stage, key, ext)
        if p:
            tmp = p + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, p)


def tex_cache_key(P, i, cap):
    return ua.sha12(VERSION, ua.file_key(P.path), P.full(i), cap)


def load_texture(inst, P, i, cap, cache):
    """-> pack texture dict or None (cached per (package file stats, object, cap))"""
    key = tex_cache_key(P, i, cap)
    raw = cache.get("tex", key)
    if raw is not None:
        n = struct.unpack_from("<I", raw, 0)[0]
        head = json.loads(raw[4:4 + n].decode("utf-8"))
        return None if head.get("none") else dict(head, data=raw[4 + n:])
    t = ua.convert_texture(read_texture(inst, P, i), cap)
    head = dict(none=True) if t is None else {k: v for k, v in t.items() if k != "data"}
    hb = json.dumps(head).encode("utf-8")
    cache.put("tex", key, struct.pack("<I", len(hb)) + hb + (b"" if t is None else t["data"]))
    return t


# ------------------------------------------------------------------ converter
class Converter:
    def __init__(self, inst, mappkg, cache, umodel=None, search_dir=None, tex_cap=1024, shading="unlit", v2=True, log=print, lighting=True):
        self.lighting, self.lighter, self.sm_cache, self.sm_dense = lighting, None, {}, {}
        self.inst, self.p, self.cache, self.umodel = inst, mappkg, cache, umodel
        self.search_dir = search_dir or os.path.dirname(mappkg.path)
        self.tex_cap, self.shading, self.v2, self.log = tex_cap, shading, v2, log
        self.pb = ug.PackBuilder()
        self.mats = {}                       # Mat.key -> pack material index
        self.matobj = {}
        self.stat = dict(tex_missing=0, mesh_missing=0, mat_unresolved=0, mesh_flipped=0, bsp_flipped=0)
        self.mesh_cache = {}                 # mesh object path -> parsed psk + material refs
        self.notes = []
        self.rules = None
        self.game_root = inst.root

    # ---- materials / textures
    def pack_texture(self, tex):
        P, i = tex
        key = (P.path, i)

        def build():
            t = load_texture(self.inst, P, i, self.tex_cap, self.cache)
            if t is None:
                self.stat["tex_missing"] += 1
                return None
            return dict(w=t["w"], h=t["h"], mips=t["mips"], flags=t["flags"], fmt=t["fmt"], name=self.pb.name(t["name"]), data=t["data"])
        return self.pb.add_texture(key, build)

    def material(self, P, ref, default_key="missing", mode="plain"):
        """object reference (relative to package P) -> pack material index. 0 reference or unresolvable -> a flat grey material."""
        m = ua.resolve_material(self.inst, P, ref) if ref else None
        if m is None:
            self.stat["mat_unresolved"] += 1
            self.stat.setdefault("unresolved_where", []).append(default_key + ":" + str(ref))
            m = ua.Mat("ut2004:" + default_key)
        mk = m.key + "|" + mode
        if mk in self.mats:
            return self.mats[mk]
        tex = self.pack_texture(m.tex) if m.tex else -1
        opaque_cls = ug.CLASS_LIT if mode == "bsp" else ug.CLASS_UNLIT if (mode == "vcol" or self.shading == "unlit") else ug.CLASS_LIT
        cls = {ua.KIND_OPAQUE: opaque_cls, ua.KIND_CUTOUT: ug.CLASS_CUTOUT, ua.KIND_ALPHA: ug.CLASS_TRANSPARENT,
               ua.KIND_ADDITIVE: ug.CLASS_TRANSPARENT, ua.KIND_SKIP: ug.CLASS_SKIP}[m.kind]
        fl = (ug.F_ADDITIVE if m.kind == ua.KIND_ADDITIVE else 0) | (ug.F_DOUBLE if m.two_sided or m.kind in (ua.KIND_CUTOUT, ua.KIND_ALPHA, ua.KIND_ADDITIVE) else 0)
        if mode == "fx":                                    # emitter sprites (STY_Additive): always additive + double sided, whatever the skin's shader chain resolved to
            cls, fl = ug.CLASS_TRANSPARENT, ug.F_ADDITIVE | ug.F_DOUBLE
        if mode == "vcol" and m.kind in (ua.KIND_OPAQUE, ua.KIND_CUTOUT):
            fl |= ug.F_VCOL
        col = m.color if tex >= 0 else (m.color[0] * 0.5, m.color[1] * 0.5, m.color[2] * 0.5, m.color[3]) if m.key.endswith(":missing") else m.color
        mat = ug.make_material(tex=tex, cls=cls, flags=fl, color=col, cutoff=m.cutoff, st=(1.0 / m.tile[0], 1.0 / m.tile[1], 0.0, 0.0),
                               shader=self.pb.name("ut2004:" + m.kind + (":animated" if m.animated else "")), name=self.pb.name(m.key))
        mat["detail_tex"], mat["detail_scale"] = self.detail_of(m)
        self.mats[mk] = self.pb.add_material(mk, lambda: mat)
        self.matobj[m.key] = m
        return self.mats[mk]

    def detail_of(self, m):
        """UE2 Texture.Detail (+ DetailScale, default 8): second texture multiplied in near the camera -> (pack texture index or -1, UV scale). Opaque / cutout only."""
        if not m.tex or m.kind not in (ua.KIND_OPAQUE, ua.KIND_CUTOUT):
            return -1, 8.0
        P, i = m.tex
        d = P.obj_props(i, False)
        dr = d.get("Detail")
        if not (isinstance(dr, tuple) and dr[1]):
            return -1, 8.0
        rp = self.inst.resolve(P, dr[1])
        if rp is None or rp[0].clsname(rp[0].exports[rp[1] - 1]) != "Texture":
            return -1, 8.0
        ti = self.pack_texture(rp)
        sc = d.get("DetailScale", 8.0)
        return ti, float(sc) if isinstance(sc, (int, float)) and sc > 0 else 8.0

    def tex_size(self, P, ref):
        m = ua.resolve_material(self.inst, P, ref) if ref else None
        if m is None or m.tex is None:
            return (256, 256)
        P2, i = m.tex
        d = P2.obj_props(i, False)
        return (d.get("USize", 256) or 256, d.get("VSize", 256) or 256)

    # ---- BSP
    def make_lighter(self, acts, faces):
        """lights / sun / ambient from the level's actors + BSP triangle occluders"""
        lights, sun = lt.collect_lights(acts)
        tris = []
        for f in faces:
            if f["pf"] & (lv.PF_MASKED | lv.PF_TRANSLUCENT | lv.PF_MODULATED | lv.PF_ALPHA | lv.PF_NOTSOLID | 0x80):      # 0x80 = PF_FakeBackdrop (sky portal surfaces)
                continue
            P = f["pts"]
            for k in range(1, len(P) - 1):
                tris.append((P[0], P[k], P[k + 1]))
        self.lighter = lt.Lighter(lights, sun, lt.zone_ambient(acts), lt.Occluder(tris))
        self.stat["light_point"] = len(lights); self.stat["light_sun"] = 1 if sun else 0

    def add_bsp(self, acts=()):
        p = self.p
        mi = lv.largest_model(p)
        model = lv.parse_model(p, mi)
        faces = lv.bsp_faces(model)
        lm_idx, lm_uv = -1, None
        if self.lighting:
            self.make_lighter(acts, faces)
            area = 0.0
            for f in faces:
                P = f["pts"]
                for k in range(1, len(P) - 1):
                    c = lt._cross(lt._sub(P[k], P[0]), lt._sub(P[k + 1], P[0])); area += 0.5 * math.sqrt(lt._dot(c, c))
            texel = max(24.0, min(128.0, math.sqrt(area / 220000.0)))
            res = lt.bake_atlas(faces, self.lighter, texel, lambda i, n: progress("light", i, n))
            if res is not None:
                aw, ah, img, lm_uv, info = res
                self.stat["lightmap"] = info
                ti = self.pb.add_texture(("lm", "bsp"), lambda: dict(w=aw, h=ah, mips=1, flags=2 | ug.TEXI_LIGHTMAP, data=img, name=self.pb.name("ut2004:lightmap")))
                lm_idx = self.pb.add_lightmap("bsp", lambda: dict(tex=ti, dir=-1, mask=-1, range=1.0))
                for f, uv1 in zip(faces, lm_uv):
                    f["uv1"] = uv1
        groups = {}
        for f in faces:
            groups.setdefault(f["mat"], []).append(f)
        n_tri = 0
        for mref, fl in sorted(groups.items()):
            w, h = self.tex_size(p, mref)
            matidx = self.material(p, mref, "bsp", "bsp" if lm_idx >= 0 else "plain")
            mo = self.matobj.get(ua.resolve_material(self.inst, p, mref).key) if mref and ua.resolve_material(self.inst, p, mref) else None
            solid = not (mo is not None and mo.kind in (ua.KIND_ALPHA, ua.KIND_ADDITIVE, ua.KIND_SKIP))
            lit_ok = lm_idx >= 0 and not (mo is not None and mo.kind in (ua.KIND_ALPHA, ua.KIND_ADDITIVE, ua.KIND_SKIP))
            chunks = [dict(v=[], n=[], uv=[], uv1=[], idx=[])]
            for f in fl:
                pts = [U(v) for v in f["pts"]]
                u1 = f.get("uv1") or [(0.0, 0.0)] * len(pts)
                nrm = norm(newell(pts)); pn = (f["plane"][1], f["plane"][2], f["plane"][0])
                if nrm[0] * pn[0] + nrm[1] * pn[1] + nrm[2] * pn[2] < 0:
                    pts.reverse(); u1 = list(reversed(u1)); uvs = [(u / w, v / h) for (u, v) in reversed(f["uv"])]; nrm = (-nrm[0], -nrm[1], -nrm[2]); self.stat["bsp_flipped"] += 1
                else:
                    uvs = [(u / w, v / h) for (u, v) in f["uv"]]
                c = chunks[-1]
                if len(c["v"]) + len(pts) > MAX_MESH_VERTS:
                    chunks.append(dict(v=[], n=[], uv=[], uv1=[], idx=[])); c = chunks[-1]
                b0 = len(c["v"]); c["v"] += pts; c["uv"] += uvs; c["uv1"] += u1; c["n"] += [pn] * len(pts)
                for k in range(1, len(pts) - 1):
                    c["idx"] += [b0, b0 + k, b0 + k + 1]
                n_tri += len(pts) - 2
            for ci, c in enumerate(chunks):
                if not c["idx"]:
                    continue
                key = "bsp:%s:%d:%d" % (mref, matidx, ci)
                mid = self.pb.add_mesh(key, lambda c=c: dict(v=c["v"], n=c["n"], uv=c["uv"], col=None, subs=[c["idx"]], uv1=c["uv1"] if lit_ok else None))
                self.pb.add_node(mid, [matidx], "bsp_%d_%d" % (matidx, ci), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0),
                                 NODE_STATIC | (NODE_COLLIDER if solid else 0), lm=(lm_idx, (1.0, 1.0, 0.0, 0.0)) if lit_ok else None)
        # collider only: invisible but solid polygons (collision brushes)
        col = self.bsp_collision_faces(model)
        self.stat["bsp_tris"] = n_tri
        return n_tri

    def bsp_collision_faces(self, model):
        pts, verts, surfs = model["points"], model["verts"], model["surfs"]
        v, idx = [], []
        for n in model["nodes"]:
            if n["nv"] < 3 or n["sf"] < 0 or n["sf"] >= len(surfs):
                continue
            s = surfs[n["sf"]]
            if not (s["pf"] & lv.PF_INVIS) or s["pf"] & (lv.PF_NOTSOLID | lv.PF_PORTAL):
                continue
            try:
                poly = [U(pts[verts[n["vp"] + i]]) for i in range(n["nv"])]
            except IndexError:
                continue
            b0 = len(v); v += poly
            for k in range(1, len(poly) - 1):
                idx += [b0, b0 + k, b0 + k + 1]
        if idx:
            skip = self.skip_material()
            mid = self.pb.add_mesh("bsp:collision", lambda: dict(v=v, n=[(0.0, 1.0, 0.0)] * len(v), uv=[(0.0, 0.0)] * len(v), col=None, subs=[idx]))
            self.pb.add_node(mid, [skip], "bsp_collision", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), NODE_STATIC | NODE_COLLIDER)
        return len(idx) // 3

    def skip_material(self):
        if "ut2004:skip" not in self.mats:
            m = ug.make_material(cls=ug.CLASS_SKIP, shader=self.pb.name("ut2004:skip"), name=self.pb.name("ut2004:skip"))
            self.mats["ut2004:skip"] = self.pb.add_material("ut2004:skip", lambda: m)
        return self.mats["ut2004:skip"]

    # ---- static meshes
    def mesh_export_dir(self):
        return os.path.join(self.cache.root or ".", "meshes")

    def ensure_package_meshes(self, P):
        """umodel exports every StaticMesh of package P once into <cache>/meshes/<key>/ (key = package file stats + umodel path)"""
        key = ua.sha12(VERSION, ua.file_key(P.path), self.umodel)
        d = os.path.join(self.mesh_export_dir(), key)
        marker = os.path.join(d, ".done")
        if not os.path.isfile(marker):
            if not self.umodel:
                raise RuntimeError("UE Viewer (umodel) not found: set --umodel / UMODEL (needed for static meshes)")
            os.makedirs(d, exist_ok=True)
            ua.export_meshes(self.umodel, os.path.dirname(P.path), P.path, d, self.log)
            open(marker, "w").close()
        return d

    def load_mesh(self, P, i):
        """(Pkg, export) of a StaticMesh -> dict(psk, mats [(Pkg, ref)] per slot) or None"""
        key = (P.path, i)
        if key in self.mesh_cache:
            return self.mesh_cache[key]
        full = P.full(i)                                     # Group.Name
        group, _, name = full.rpartition(".")
        res = None
        own = None
        try:
            own = ut2004_sm.read_static_mesh(P, i)
        except ut2004_sm.StaticMeshError:
            own = None
        f = None
        if own is None:                                      # fallback: UE Viewer export (mirrored in Y: see ut2004_sm.py / docs)
            d = self.ensure_package_meshes(P)
            f = ua.mesh_file(d, P.name, group, name) or ua.mesh_file(d, P.name, "", name)
        if own is not None or f:
            psk = ua.read_psk(f) if own is None else None
            props = P.obj_props(i, False)
            refs = []
            for k, v in sorted(((props.get("Materials") and self.struct_mats(P, props["Materials"])) or {}).items()):
                refs.append((k, v))
            res = dict(psk=psk, own=own, mats=dict(refs), name=P.name + "." + full)
        else:
            self.stat["mesh_missing"] += 1
        self.mesh_cache[key] = res
        return res

    @staticmethod
    def struct_mats(P, raw):
        """StaticMesh.Materials: array of structs {EnableCollision, Material} -> {slot: material object ref}"""
        out = {}
        if isinstance(raw, dict):                               # static array style with indices
            for k, v in raw.items():
                s = P.sprops(v) if isinstance(v, (bytes, bytearray)) else {}
                m = s.get("Material")
                out[k] = m[1] if isinstance(m, tuple) else 0
            return out
        for k, s in enumerate(P.struct_array(raw)):
            m = s.get("Material")
            out[k] = m[1] if isinstance(m, tuple) else 0
        return out

    def pack_static_mesh(self, mesh):
        """-> (mesh index, [slot ids per sub]) : vertices in Unity metres, one sub per used material slot (smoothed normals per smoothing group)"""
        if mesh.get("own") is not None:
            return self.pack_own_mesh(mesh["own"]), [k for k, sc in enumerate(mesh["own"]["sections"]) if sc["nfaces"] > 0]
        psk = mesh["psk"]
        pts = [U(p) for p in psk["points"]]
        slots = sorted({f[3] for f in psk["faces"]})
        sub_of = {s: k for k, s in enumerate(slots)}
        facen = []
        by_point = {}
        for fi, (a, b, c, m, sg) in enumerate(psk["faces"]):
            pa, pb_, pc = (psk["wedges"][w][0] for w in (a, b, c))
            nrm = cross_sub(pts[pa], pts[pb_], pts[pc])
            facen.append(nrm)
            for pidx in (pa, pb_, pc):
                by_point.setdefault(pidx, []).append(fi)
        vmap, v, n, uv = {}, [], [], []
        subs = [[] for _ in slots]
        for fi, (a, b, c, m, sg) in enumerate(psk["faces"]):
            tri = []
            for w in (a, b, c):
                key = (w, sg)
                if key not in vmap:
                    pidx, u_, v_, _ = psk["wedges"][w]
                    acc = [0.0, 0.0, 0.0]
                    for fj in by_point.get(pidx, ()):
                        if fj == fi or (psk["faces"][fj][4] & sg) or sg == 0 and fj == fi:
                            fn = facen[fj]
                            acc[0] += fn[0]; acc[1] += fn[1]; acc[2] += fn[2]
                    vmap[key] = len(v); v.append(pts[pidx]); uv.append((u_, v_)); n.append(norm(acc))
                tri.append(vmap[key])
            subs[sub_of[m]] += tri
        return dict(v=v, n=n, uv=uv, col=None, subs=subs), slots

    @staticmethod
    def pack_own_mesh(m):
        """own StaticMesh reader result -> pack mesh dict (UE vertex normals, UV stream 0, one sub per section; order (a, c, b): outward under Unity's front-face rule, 61:266 of the shipped meshes are stored the other way round)"""
        v = [U(p) for p in m["pos"]]
        n = [norm((q[1], q[2], q[0])) for q in m["nrm"]]
        uv = m["uv"][0] if m["uv"] else [(0.0, 0.0)] * len(v)
        subs = []
        for s in m["sections"]:
            if s["nfaces"] <= 0:
                continue
            t = []
            for f in range(s["nfaces"]):
                k = s["first"] + 3 * f
                a, b, c = m["idx"][k:k + 3]
                t += [a, c, b]
            subs.append(t)
        return dict(v=v, n=n, uv=[tuple(x) for x in uv], col=None, subs=subs)

    def add_static_actors(self, all_actors):
        """one NODE per actor that carries a StaticMesh (StaticMeshActor, chargers, weapon bases, movers ...); the MESH is shared (instanced)"""
        p = self.p
        count = 0; skipped = 0
        acts = [a for a in all_actors if isinstance(a["d"].get("StaticMesh"), tuple) and a["d"]["StaticMesh"][1]]
        total = len(acts)
        for k, a in enumerate(acts):
            if k % 40 == 0:
                progress("statics", k, total)
            d = a["d"]
            sm = d.get("StaticMesh")
            if not isinstance(sm, tuple) or not sm[1]:
                continue
            if d.get("bHidden") is True and a["cls"] != "Mover":
                skipped += 1
                continue
            rp = self.inst.resolve(p, sm[1])
            if rp is None:
                self.stat["mesh_missing"] += 1
                continue
            P, i = rp
            mesh = self.load_mesh(P, i)
            if mesh is None:
                continue
            _, slots = self.slots_of(mesh)
            skins = d.get("Skins") if isinstance(d.get("Skins"), dict) else {}
            mats = []
            for s in slots:
                if s in skins and isinstance(skins[s], tuple) and skins[s][1]:
                    mats.append(self.material(p, skins[s][1], "static", "vcol"))
                elif mesh["mats"].get(s):
                    mats.append(self.material(P, mesh["mats"][s], "static", "vcol"))
                else:
                    mats.append(self.material(p, 0, "static", "vcol"))
            ds = float(d.get("DrawScale", 1.0)) if isinstance(d.get("DrawScale", 1.0), (int, float)) else 1.0
            d3 = vec3(d.get("DrawScale3D"), (1.0, 1.0, 1.0))
            sc = (ds * d3[1], ds * d3[2], ds * d3[0])           # UE (x,y,z) -> Unity local axes (y,z,x)
            R = rot_matrix(a["rot"])
            pre = vec3(d.get("PrePivot"))
            loc = [a["loc"][i2] - sum(R[i2][j] * pre[j] * (ds * d3[j]) for j in range(3)) for i2 in range(3)]
            q = quat(unity_matrix(R))
            mid = self.static_mesh_id(P, i, mesh, R, (ds * d3[0], ds * d3[1], ds * d3[2]), loc)
            flags = 0 if a["cls"] == "Mover" else NODE_STATIC
            if d.get("bBlockActors", True) is not False and d.get("bCollideActors", True) is not False and d.get("CollisionHeight", 1) != 0:
                flags |= NODE_COLLIDER
            self.pb.add_node(mid, mats, a["name"], U(loc), q, sc, flags)
            count += 1
        progress("statics", total, total)
        self.stat["static_nodes"] = count
        self.stat["static_hidden_skipped"] = skipped
        return count

    def static_mesh_id(self, P, i, mesh, R, scale, loc):
        """shared mesh, or (lighting on) a copy with this instance's baked vertex colours (deduped by the colour bytes)"""
        key = (P.path, i)
        if key not in self.sm_cache:
            self.sm_cache[key] = self.pack_static_mesh(mesh)[0]
        base = self.sm_cache[key]
        if not self.lighting or self.lighter is None:
            return self.pb.add_mesh(("sm",) + key, lambda: base)
        if key not in self.sm_dense:
            self.sm_dense[key] = lt.subdivide(base, LIGHT_EDGE_M)
        base = self.sm_dense[key]
        lg = self.lighter
        n = len(base["v"])
        if n == 0:                                           # a static mesh without vertices (an empty export): nothing to light, no centre to average (was ZeroDivisionError)
            return self.pb.add_mesh(("sm",) + key, lambda: self.sm_cache[key])
        wp = []
        for v in base["v"]:
            lp = (v[2] / UU * scale[0], v[0] / UU * scale[1], v[1] / UU * scale[2])           # Unity local metres -> UE local (x, y, z) x scale
            wp.append(tuple(loc[r] + R[r][0] * lp[0] + R[r][1] * lp[1] + R[r][2] * lp[2] for r in range(3)))
        cx = sum(q[0] for q in wp) / n; cy = sum(q[1] for q in wp) / n; cz = sum(q[2] for q in wp) / n
        rad = max(math.sqrt((q[0] - cx) ** 2 + (q[1] - cy) ** 2 + (q[2] - cz) ** 2) for q in wp)
        cand = lg.near((cx, cy, cz), rad)
        col = []
        cache = {}
        for q, nv in zip(wp, base["n"]):
            ln = (nv[2] / (scale[0] or 1.0), nv[0] / (scale[1] or 1.0), nv[1] / (scale[2] or 1.0))        # Unity normal -> UE local, / scale
            wn = lt._norm(tuple(R[r][0] * ln[0] + R[r][1] * ln[1] + R[r][2] * ln[2] for r in range(3)))
            k = (int(q[0] // 24), int(q[1] // 24), int(q[2] // 24), int(wn[0] * 3), int(wn[1] * 3), int(wn[2] * 3))
            c = cache.get(k)
            if c is None:
                c = cache[k] = lg.at(q, wn, cand)
            col.append((int(c[0] * 63 + 0.5) * 4, int(c[1] * 63 + 0.5) * 4, int(c[2] * 63 + 0.5) * 4, 255))
        h = hashlib.md5(b"".join(bytes(c) for c in col)).hexdigest()
        return self.pb.add_mesh(("sm",) + key + (h,), lambda: dict(base, col=col))

    def slots_of(self, mesh):
        if mesh.get("own") is not None:
            return None, [k for k, sc in enumerate(mesh["own"]["sections"]) if sc["nfaces"] > 0]
        psk = mesh["psk"]
        slots = sorted({f[3] for f in psk["faces"]})
        return None, slots

    # ---- terrain + fluid
    def add_terrain(self):
        t = lv.read_terrain(self.inst, self.p)
        if t is None:
            return 0
        w, h = t["w"], t["h"]
        grid = lv.terrain_grid(t)
        sx, sy, sz = t["scale"]
        layers = t["layers"]
        pos = [U(grid(i, j)) for j in range(h) for i in range(w)]

        def weight(L, i, j):
            a = L["alpha"]
            if not a:
                return 255
            aw, ah, data = a
            return data[min(ah - 1, j * ah // h) * aw + min(aw - 1, i * aw // w)]
        by_layer = {}
        for j in range(h - 1):
            for i in range(w - 1):
                best, bw = 0, -1
                for li, L in enumerate(layers):
                    ww = sum(weight(L, i + di, j + dj) for di in (0, 1) for dj in (0, 1))
                    if ww > bw:
                        best, bw = li, ww
                by_layer.setdefault(best, []).append((i, j))
        tris = 0
        normals = {}
        for li, quads in sorted(by_layer.items()):
            L = layers[li] if layers else None
            matidx = self.material(L["tex"][0], L["tex"][1], "terrain", "vcol") if L else self.material(self.p, 0, "terrain", "vcol")
            vm, vv, vn, vuv, vcol, idx = {}, [], [], [], [], []

            def vert(i, j):
                k = j * w + i
                if k not in vm:
                    vm[k] = len(vv); vv.append(pos[k])
                    x, y, z = grid(i, j)
                    if L is None:
                        uvv = (x / (sx * 4), y / (sy * 4))
                    else:
                        us, vs = sx * L["uscale"], sy * L["vscale"]
                        uvv = (x / us, y / vs) if L["axis"] == 0 else ((x / us, z / vs) if L["axis"] == 1 else (y / us, z / vs))
                    vuv.append(uvv)
                    # normal from central differences in UE units, then converted
                    hl, hr = grid(max(i - 1, 0), j)[2], grid(min(i + 1, w - 1), j)[2]
                    hd, hu = grid(i, max(j - 1, 0))[2], grid(i, min(j + 1, h - 1))[2]
                    nx, ny = (hl - hr) / (2 * sx), (hd - hu) / (2 * sy)
                    vn.append(norm((ny, 1.0, nx)))
                    if self.lighting and self.lighter is not None:
                        ue = (x, y, z); un = lt._norm((nx, ny, 1.0))
                        c = self.lighter.at(ue, un, self.lighter.near(ue, 0.0), True, 16.0)
                        vcol.append((int(c[0] * 63 + 0.5) * 4, int(c[1] * 63 + 0.5) * 4, int(c[2] * 63 + 0.5) * 4, 255))
                    else:
                        vcol.append((255, 255, 255, 255))
                return vm[k]
            for (i, j) in quads:
                a, b, c, d2 = vert(i, j), vert(i + 1, j), vert(i, j + 1), vert(i + 1, j + 1)
                # Unity: x = UE y (j), z = UE x (i); front face is clockwise seen from above (+y): checked in ClientSim (first order was seen from below only)
                idx += [a, b, c, b, d2, c]
                tris += 2
            if vv:
                mid = self.pb.add_mesh("terrain:%d" % li, lambda vv=vv, vn=vn, vuv=vuv, idx=idx, vcol=vcol: dict(v=vv, n=vn, uv=vuv, col=vcol if self.lighting else None, subs=[idx]))
                self.pb.add_node(mid, [matidx], "terrain_layer%d" % li, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), NODE_STATIC | NODE_COLLIDER)
        self.stat["terrain_tris"] = tris
        self.stat["terrain_layers"] = len(by_layer)
        return tris

    def add_fluid(self):
        f = lv.read_fluid(self.p)
        if f is None:
            return 0
        nx, ny, sp, s3, L = f["nx"], f["ny"], f["spacing"], f["scale3"], f["loc"]
        v = [U((L[0] + (i - nx / 2) * sp * s3[0], L[1] + (j - ny / 2) * sp * s3[1], L[2])) for j in range(ny) for i in range(nx)]
        idx = []
        for j in range(ny - 1):
            for i in range(nx - 1):
                a = j * nx + i
                idx += [a, a + 1, a + nx, a + 1, a + nx + 1, a + nx]
        sk = f["skin"]
        matidx = self.material(sk[0], sk[1], "fluid") if sk else self.material(self.p, 0, "fluid")
        rm = ua.resolve_material(self.inst, sk[0], sk[1]) if sk else None
        if rm is None or rm.tex is None:                    # env-mapped water shaders have no plain diffuse texture: translucent blue-green water instead of a white sheet
            wm = ug.make_material(tex=-1, cls=ug.CLASS_TRANSPARENT, flags=ug.F_DOUBLE, color=(0.12, 0.32, 0.38, 0.62), shader=self.pb.name("ut2004:water"), name=self.pb.name("ut2004:water"))
            matidx = self.pb.add_material("ut2004:water", lambda: wm)
        mid = self.pb.add_mesh("fluid", lambda: dict(v=v, n=[(0.0, 1.0, 0.0)] * len(v), uv=[((k % nx) / 8.0, (k // nx) / 8.0) for k in range(nx * ny)], col=None, subs=[idx]))
        self.pb.add_node(mid, [matidx], "fluid_surface", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), NODE_STATIC)
        self.stat["fluid_tris"] = len(idx) // 3
        return len(idx) // 3

    # ---- collision volumes
    def add_blockers(self, acts):
        v, idx = [], []
        for a in acts:
            if a["cls"] != "BlockingVolume":
                continue
            br = a["d"].get("Brush")
            if not isinstance(br, tuple) or br[1] <= 0 or self.p.clsname(self.p.exports[br[1] - 1]) != "Model":
                continue
            try:
                model = lv.parse_model(self.p, br[1])
            except (IndexError, struct.error):
                continue
            R = rot_matrix(a["rot"]); ds = a["d"].get("DrawScale", 1.0) if isinstance(a["d"].get("DrawScale", 1.0), (int, float)) else 1.0
            d3 = vec3(a["d"].get("DrawScale3D"), (1.0, 1.0, 1.0))
            for n in model["nodes"]:
                if n["nv"] < 3 or n["sf"] < 0:
                    continue
                try:
                    poly = [model["points"][model["verts"][n["vp"] + i]] for i in range(n["nv"])]
                except IndexError:
                    continue
                wp = []
                for q in poly:
                    s = (q[0] * ds * d3[0], q[1] * ds * d3[1], q[2] * ds * d3[2])
                    wp.append(U(tuple(a["loc"][r] + sum(R[r][c] * s[c] for c in range(3)) for r in range(3))))
                pn = (n["plane"][1], n["plane"][2], n["plane"][0])
                nrm = norm(newell(wp))
                if nrm[0] * pn[0] + nrm[1] * pn[1] + nrm[2] * pn[2] < 0:
                    wp.reverse()
                b0 = len(v); v += wp
                for k in range(1, len(wp) - 1):
                    idx += [b0, b0 + k, b0 + k + 1]
        if idx:
            mid = self.pb.add_mesh("blockers", lambda: dict(v=v, n=[(0.0, 1.0, 0.0)] * len(v), uv=[(0.0, 0.0)] * len(v), col=None, subs=[idx]))
            self.pb.add_node(mid, [self.skip_material()], "blocking_volumes", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), NODE_STATIC | NODE_COLLIDER)
        self.stat["blocker_tris"] = len(idx) // 3
        return len(idx) // 3

    # ---- lights
    def add_lights(self, acts):
        n = 0
        for a in acts:
            if not (a["cls"] == "Light" or a["cls"].endswith("Light") or a["cls"] == "Sunlight"):
                continue
            d = a["d"]
            br = float(d.get("LightBrightness", 64.0)) if isinstance(d.get("LightBrightness", 64.0), (int, float)) else 64.0
            if br <= 0:
                continue
            hue = d.get("LightHue", 0) / 255.0 * 360.0; sat = 1.0 - d.get("LightSaturation", 255) / 255.0
            rgb = hsv(hue, sat, 1.0)
            sun = a["cls"] == "Sunlight" or d.get("LightEffect") == 19
            rad = float(d.get("LightRadius", 64.0)) if isinstance(d.get("LightRadius", 64.0), (int, float)) else 64.0
            q = quat(unity_matrix(rot_matrix(a["rot"])))
            p3 = U(a["loc"])
            rng = max(1.0, rad * 25.0 * UU)
            self.pb.lights.append((1.0 if sun else 2.0, *rgb, br / 128.0, rng, 0.0, *p3, *q, 0.0, 0.0))
            n += 1
        self.stat["lights_added"] = n
        return n

    # ---- gameplay section (UTGP)
    def gameplay(self, acts, reach, mapname):
        p = self.p
        g = dict(v=1, game="ut2004", map=mapname, scale=UU, playerstarts=[], weaponbases=[], pickups=[], movers=[], jumpspots=[], teleporters=[], volumes=[],
                 triggers=[], zones=[], nav=dict(nodes=[], edges=[]))
        navcls = {"PathNode", "InventorySpot", "JumpSpot", "LiftCenter", "LiftExit", "AIMarker"}
        want = {}
        for a in reach:
            want[a[0]] = want[a[1]] = None
        ids = {}

        def yaw(a):
            return round(a["rot"][1] * 360.0 / 65536.0, 3)

        def nav(a):
            if a["name"] not in ids:
                ids[a["name"]] = len(g["nav"]["nodes"])
                g["nav"]["nodes"].append(dict(id=ids[a["name"]], name=a["name"], cls=a["cls"], pos=[round(x, 3) for x in U(a["loc"])]))
        for a in acts:
            c, d = a["cls"], a["d"]
            pos = [round(x, 3) for x in U(a["loc"])]
            rec = dict(name=a["name"], pos=pos, yaw=yaw(a))
            if "PlayerStart" in c:
                rec["team"] = d.get("TeamNumber", 255); g["playerstarts"].append(rec)
            elif c.endswith("WeaponBase"):
                wt = d.get("WeaponType")
                rec["weapon"] = p.full(wt[1]) if isinstance(wt, tuple) and wt[1] else ""
                g["weaponbases"].append(rec)
            elif c.endswith(("Pickup", "Pack", "Charger")):
                rec["cls"] = c; g["pickups"].append(rec)
            elif c == "Mover" or c.endswith("Mover"):
                g["movers"].append(self.mover_record(a, rec))
            elif "Teleporter" in c:
                rec["cls"] = c; rec["props"] = lv._vals(p, {k: v for k, v in d.items() if k in ("URL", "TargetVelocity", "bEnabled", "bChangesYaw", "bChangesVelocity", "Tag")})
                g["teleporters"].append(rec)
            elif c.endswith("Volume") and c != "BlockingVolume":
                vr = dict(cls=c, name=a["name"], pos=pos)
                br = d.get("Brush")
                if isinstance(br, tuple) and br[1] > 0:
                    try:
                        m = lv.parse_model(p, br[1]); pts = [U((a["loc"][0] + q[0], a["loc"][1] + q[1], a["loc"][2] + q[2])) for q in m["points"]]
                        if pts:
                            vr["box"] = [round(min(q[k] for q in pts), 3) for k in range(3)] + [round(max(q[k] for q in pts), 3) for k in range(3)]
                    except (IndexError, struct.error):
                        pass
                vr["props"] = {k: v for k, v in lv._vals(p, d).items() if k in ("bWaterVolume", "bPainCausing", "DamagePerSec", "FluidFriction", "GroundFriction", "Gravity", "KillZ", "bNoInventory")}
                g["volumes"].append(vr)
            elif c == "JumpSpot":
                rec["needed_jump"] = [round(x * UU, 3) for x in (vec3(d.get("NeededJump"))[1], vec3(d.get("NeededJump"))[2], vec3(d.get("NeededJump"))[0])]
                g["jumpspots"].append(rec)
            elif c.startswith("Trigger") or c.endswith("Trigger"):
                rec["radius"] = round(float(d.get("CollisionRadius", 0)) * UU, 3); g["triggers"].append(rec)
            elif c in ("ZoneInfo", "SkyZoneInfo", "LevelInfo") or c.endswith("ZoneInfo"):
                z = {k: v for k, v in lv._vals(p, d).items() if k in ("AmbientBrightness", "AmbientHue", "AmbientSaturation", "bDistanceFog", "DistanceFogColor", "DistanceFogStart", "DistanceFogEnd", "KillZ", "DefaultGravity")}
                if isinstance(d.get("DistanceFogColor"), bytes) and len(d["DistanceFogColor"]) == 4:
                    z["DistanceFogColor"] = [d["DistanceFogColor"][2], d["DistanceFogColor"][1], d["DistanceFogColor"][0]]
                g["zones"].append(dict(cls=c, name=a["name"], **z))
            if c in navcls or a["name"] in want or "PlayerStart" in c or c.endswith("WeaponBase") or c == "Mover":
                if c in navcls or a["name"] in want:
                    nav(a)
        for (s, t, dist, rad, hgt, fl, forced) in reach:
            if s in ids and t in ids:
                g["nav"]["edges"].append([ids[s], ids[t], int(dist * UU * 100) / 100.0, round(rad * UU, 3), round(hgt * UU, 3), fl, int(forced)])
        return g

    def mover_record(self, a, rec):
        d = a["d"]; keys = int(d.get("NumKeys", 2)) if isinstance(d.get("NumKeys", 2), int) else 2
        kp, kr = d.get("KeyPos") or {}, d.get("KeyRot") or {}
        rec = dict(rec)
        rec["rot"] = euler_unity(a["rot"])
        base = vec3(d.get("BasePos"), a["loc"])
        rec["keys"] = []
        for k in range(max(2, keys)):
            pp = vec3(kp.get(k)) if isinstance(kp.get(k), bytes) else (0.0, 0.0, 0.0)
            rr = rot3(kr.get(k)) if isinstance(kr.get(k), bytes) else (0, 0, 0)
            rec["keys"].append(dict(pos=[round(x, 3) for x in U(pp)], rot=euler_unity(rr)))
        for k, nm in (("MoveTime", "move_time"), ("StayOpenTime", "stay_open"), ("DelayTime", "delay")):
            v = d.get(k)
            if isinstance(v, float):
                rec[nm] = round(v, 3)
        rec["state"] = d.get("InitialState", "")
        rec["node"] = a["name"]
        rec["base"] = [round(x, 3) for x in U(base)]
        return rec

    def env_record(self, g):
        """ENV: white flat ambient (lit / cutout materials then show texture x vertex colour; the lightmap path ignores ambient) + the level's distance fog (most common zone fog)"""
        fogs = {}
        for z in g["zones"]:
            if z.get("cls") == "SkyZoneInfo" or not z.get("bDistanceFog") or "DistanceFogColor" not in z:
                continue
            k = (tuple(z["DistanceFogColor"]), float(z.get("DistanceFogStart", 0.0)), float(z.get("DistanceFogEnd", 8000.0)))
            fogs[k] = fogs.get(k, 0) + 1
        fog = max(fogs.items(), key=lambda kv: kv[1])[0] if fogs else None
        if fog:
            c, st, en = fog
            fr = [c[0] / 255.0, c[1] / 255.0, c[2] / 255.0, 1.0]
            st = max(0.0, st) * UU; en = max(st + 1.0, en * UU)
        else:
            fr, st, en = [0.0, 0.0, 0.0, 1.0], 0.0, 100.0
        self.stat["fog"] = [round(st, 1), round(en, 1)] if fog else None
        return (3, 0, -1, 1 if fog else 0, 1, *fr, 0.01, st, en, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0, 0, 0, 0, 0, 0)

    # ---- all
    def run(self, mapname):
        p = self.p
        t0 = time.time()
        acts = lv.read_actors(p)
        reach = lv.read_reachspecs(p)
        progress("bsp", 0, 1)
        self.add_bsp(acts); progress("bsp", 1, 1)
        self.add_terrain(); self.add_fluid()
        self.add_static_actors(acts)
        self.add_blockers(acts); self.add_lights(acts)
        g = self.gameplay(acts, reach, mapname)
        if self.rules:
            g["rules"] = self.rules
        if self.rules and self.rules.get("visual"):
            try:
                import ut2004_models
                g["models"] = ut2004_models.ModelLib(self, self.game_root, self.umodel, self.log).run(self.rules["visual"])
            except (RuntimeError, OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as ex:
                self.log("ut2004 models skipped: %s" % ex)
        import ut2004_ui
        g["ui"] = ut2004_ui.Exporter(self.inst, self.pb).run()
        self.pb.env = self.env_record(g)
        self.pb.extra.append(("UTGP", json.dumps(g, separators=(",", ":"), sort_keys=True).encode("utf-8"), 1))
        self.gp = g
        self.stat["seconds_convert"] = round(time.time() - t0, 2)
        return g


def hsv(h, s, v):
    h = (h % 360) / 60.0; i = int(h); f = h - i
    p_, q_, t_ = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    return [(v, t_, p_), (q_, v, p_), (p_, v, t_), (p_, q_, v), (t_, p_, v), (v, p_, q_)][i % 6]


def map_file(game_root, name, explicit=None):
    if explicit:
        return explicit
    base = name if name.lower().endswith(".ut2") else name + ".ut2"
    for d in ("Maps", "maps", ""):
        for f in (base, base.upper(), base.lower()):
            c = os.path.join(game_root, d, f) if d else os.path.join(game_root, f)
            if os.path.isfile(c):
                return c
        try:
            for f in os.listdir(os.path.join(game_root, d) if d else game_root):
                if f.lower() == base.lower():
                    return os.path.join(game_root, d, f) if d else os.path.join(game_root, f)
        except OSError:
            pass
    raise FileNotFoundError("map %s not found under %s/Maps" % (name, game_root))


def build(mapname, game_root, out, cache_dir=None, umodel=None, map_path=None, fmt=2, tex_cap=1024, part_limit_mb=95.0, shading="unlit", log=print, lighting=True, rules=None):
    """convert one map -> out (GUP1). -> report dict"""
    t0 = time.time()
    mp = map_file(game_root, mapname, map_path)
    inst = Install(game_root)
    mpkg = inst.add(Pkg(mp))
    cache = Cache(cache_dir, log)
    umodel = umodel or ua.find_umodel()
    cv = Converter(inst, mpkg, cache, umodel, os.path.dirname(mp), tex_cap=tex_cap if fmt >= 2 else min(tex_cap, 512), shading=shading, v2=fmt >= 2, log=log, lighting=lighting)
    rp = rules or os.environ.get("UT2004_RULES")                  # optional gameplay rules (tools/ut2004_uc.py --dm-rules, extracted from the user's own UnrealScript export) -> UTGP "rules"
    if rp and os.path.isfile(rp):
        with open(rp, encoding="utf-8") as fh:
            cv.rules = json.load(fh)
    cv.run(os.path.splitext(os.path.basename(mp))[0].lower())
    pb = cv.pb
    dxt = sum(1 for t in pb.texs if t.get("fmt") in (1, 2))
    ug._PACKVER.v = ug.PACK_REV_DXT if dxt else ug.PACK_WRITE_REV
    progress("pack", 0, 1)
    data, parts = pb.build_bundle(dict(game="ut2004", scene=os.path.splitext(os.path.basename(mp))[0].lower(), unity="ut2004:" + VERSION), int(part_limit_mb * 1024 * 1024))
    ug.validate_pack(data)
    tmp = out + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, out)
    manifest = []
    for part in parts:                                   # extra packs (kind 21): <out>.<name>.part + <out>.parts.json (the companion moves them next to the cached pack)
        fn = "%s.%s.part" % (os.path.basename(out), part["name"])
        with open(os.path.join(os.path.dirname(os.path.abspath(out)), fn), "wb") as fh:
            fh.write(part["bytes"])
        manifest.append(dict(name=part["name"], kind=part["kind"], size=part["size"], sha=part["sha"], count=part["count"], file=fn))
    if manifest:
        with open(out + ".parts.json", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
    progress("pack", 1, 1)
    inst.close()
    tris = sum(len(s) for m in pb.meshes for s in m["subs"]) // 3
    rep = dict(map=os.path.basename(mp), bytes=len(data), parts=len(parts), nodes=len(pb.nodes), meshes=len(pb.meshes), materials=len(pb.mats), textures=len(pb.texs),
               dxt1=sum(1 for t in pb.texs if t.get("fmt") == 1), dxt5=sum(1 for t in pb.texs if t.get("fmt") == 2), rgba32=sum(1 for t in pb.texs if not t.get("fmt")),
               unique_tris=tris, lights=len(pb.lights), seconds=round(time.time() - t0, 2), cache_hits=dict(cache.hits), **cv.stat)
    g = cv.gp
    rep["gameplay"] = dict(playerstarts=len(g["playerstarts"]), weaponbases=len(g["weaponbases"]), pickups=len(g["pickups"]), movers=len(g["movers"]), jumpspots=len(g["jumpspots"]),
                           volumes=len(g["volumes"]), nav_nodes=len(g["nav"]["nodes"]), nav_edges=len(g["nav"]["edges"]))
    return rep


def inspect(path):
    with open(path, "rb") as fh:
        s = ug.validate_pack(fh.read())
    out = {k: v[1] for k, v in s.items() if isinstance(v, tuple)}
    if "UTGP" in s:
        g = json.loads(bytes(s["UTGP"][0]).decode("utf-8"))
        out["utgp"] = {k: len(v) if isinstance(v, list) else v for k, v in g.items() if k not in ("nav",)}
        out["utgp"]["nav"] = {k: len(v) for k, v in g["nav"].items()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ut2004_pack.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("map"); b.add_argument("--game-root", required=True); b.add_argument("--out", required=True)
    b.add_argument("--cache"); b.add_argument("--umodel"); b.add_argument("--map-file"); b.add_argument("--fmt", type=int, default=2); b.add_argument("--tex-cap", type=int, default=1024)
    b.add_argument("--part-limit-mb", type=float, default=95.0); b.add_argument("--shading", choices=("unlit", "lit"), default="unlit")
    b.add_argument("--no-light", action="store_true"); b.add_argument("--rules", help="rules JSON (companion ut2004_ucc / tools/ut2004_uc.py --dm-rules); default env UT2004_RULES")
    i = sub.add_parser("inspect"); i.add_argument("pack")
    a = ap.parse_args(argv)
    if a.cmd == "inspect":
        print(json.dumps(inspect(a.pack), indent=1, sort_keys=True)); return 0
    cache = a.cache or os.path.join(os.path.dirname(os.path.abspath(a.out)), "ut2004-cache")
    try:
        rep = build(a.map, a.game_root, a.out, cache, a.umodel, a.map_file, a.fmt, a.tex_cap, a.part_limit_mb, a.shading, lighting=not a.no_light, rules=a.rules)
    except (RuntimeError, FileNotFoundError, ug.UnityGameError) as e:
        print("ut2004_pack: %s" % e, file=sys.stderr); return 1
    print(json.dumps(rep, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
