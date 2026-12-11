"""UT2004 level reader for the GSVR converter: BSP model, actors, terrain, fluid surface, ReachSpec graph. Stdlib only; read only.
Everything is returned in UE units / UE axes; ut2004_pack.py converts to Unity. Layouts: see docs/ut2004_converter.md."""
import math, struct
from ut2004_pkg import R, Pkg, vec3, rot3, read_texture, TEXF_G16, TEXF_RGBA8, TEXF_P8

PF_INVIS, PF_NOTSOLID, PF_SEMISOLID, PF_TWOSIDED, PF_PORTAL = 0x1, 0x8, 0x20, 0x100, 0x4000000
PF_MASKED, PF_TRANSLUCENT, PF_MODULATED, PF_ALPHA = 0x2, 0x4, 0x40, 0x20000000


def largest_model(p):
    best = None
    for i, e in enumerate(p.exports, 1):
        if p.clsname(e) == "Model" and (best is None or e["size"] > p.exports[best - 1]["size"]):
            best = i
    return best


def parse_model(p, mi):
    """Model export (the level's BSP) -> dict(points, vectors, nodes, surfs, verts). Layout (UT2004 v127):
    props, Bounds box 25 + sphere 16, Vectors[n x 12], Points[n x 12], Nodes[plane 16, zoneMask u64, flags u8, 7 cidx (vertPool, surf, back, front,
    plane, collBound, renderBound), sphere 16, zone[2] u8, numVerts u8, leaf[2] i32, 3 x i32], Surfs[mat cidx, polyFlags u32, 6 cidx (pBase, vNormal, vU, vV,
    lightmap, brushPoly), plane 16, lmScale f32 + 16], Verts[pVertex cidx, side cidx]."""
    e = p.exports[mi - 1]
    b = p.b[e["off"]:e["off"] + e["size"]]
    r = R(b, 42)
    nv = r.cidx(); vectors = [struct.unpack_from("<3f", b, r.o + 12 * i) for i in range(nv)]; r.o += nv * 12
    npt = r.cidx(); points = [struct.unpack_from("<3f", b, r.o + 12 * i) for i in range(npt)]; r.o += npt * 12
    nn = r.cidx(); nodes = []
    for _ in range(nn):
        pl = struct.unpack_from("<4f", b, r.o); r.o += 16
        r.u64(); fl = r.u8()
        vp, sf, bk, fr, pn, cb, rb = [r.cidx() for _ in range(7)]
        r.o += 16
        z0 = r.u8(); z1 = r.u8(); nvt = r.u8(); r.o += 8 + 12
        nodes.append(dict(plane=pl, fl=fl, vp=vp, sf=sf, nv=nvt, zone=(z0, z1)))
    ns = r.cidx(); surfs = []
    for _ in range(ns):
        m = r.cidx(); pf = r.u32(); pb, vn, vu, vv, ilm, ibp = [r.cidx() for _ in range(6)]; r.o += 20
        surfs.append(dict(mat=m, pf=pf, pb=pb, vn=vn, vu=vu, vv=vv))
    nvs = r.cidx(); verts = []
    for _ in range(nvs):
        verts.append(r.cidx()); r.cidx()
    return dict(points=points, vectors=vectors, nodes=nodes, surfs=surfs, verts=verts)


def bsp_faces(model):
    """-> [dict(mat objref, pf, pts [UE xyz], uv [texels], plane)] one per drawn node polygon (invisible / portal polygons dropped)."""
    pts, V, verts, surfs = model["points"], model["vectors"], model["verts"], model["surfs"]
    out = []
    for n in model["nodes"]:
        if n["nv"] < 3 or n["sf"] < 0 or n["sf"] >= len(surfs):
            continue
        s = surfs[n["sf"]]
        if s["pf"] & (PF_INVIS | PF_PORTAL):
            continue
        try:
            vs = [pts[verts[n["vp"] + i]] for i in range(n["nv"])]
            base = pts[s["pb"]]; U = V[s["vu"]]; W = V[s["vv"]]
        except IndexError:
            continue
        uv = [(sum((v[k] - base[k]) * U[k] for k in range(3)), sum((v[k] - base[k]) * W[k] for k in range(3))) for v in vs]
        out.append(dict(mat=s["mat"], pf=s["pf"], pts=vs, uv=uv, plane=n["plane"]))
    return out


# ---------------------------------------------------------------- actors
VEC_PROPS = {"Location", "DrawScale3D", "PrePivot", "BasePos", "ColLocation", "NeededJump", "OldLocation", "AmbientGlow3"}
ROT_PROPS = {"Rotation", "BaseRot", "OldRot"}
JUNK_PROPS = {"Region", "PathList", "Level", "Base", "PhysicsVolume", "Touching", "Attached", "StaticMeshInstance", "UpstreamPaths", "Event", "Tag", "bSelected",
              "SoundVolume", "KParams", "AmbientSound", "Skins"}


def _vals(p, d):
    out = {}
    for k, v in d.items():
        if k in VEC_PROPS and isinstance(v, bytes) and len(v) == 12:
            out[k] = list(vec3(v))
        elif k in ROT_PROPS and isinstance(v, bytes) and len(v) == 12:
            out[k] = list(rot3(v))
        elif isinstance(v, tuple) and v[0] == "obj":
            out[k] = p.full(v[1]) if v[1] else ""
        elif isinstance(v, dict) and k in ("KeyPos", "KeyRot"):
            out[k] = {str(i): (list(vec3(x)) if k == "KeyPos" else list(rot3(x))) for i, x in v.items() if isinstance(x, bytes) and len(x) == 12}
        elif isinstance(v, (bool, int, str)) or (isinstance(v, float) and math.isfinite(v)):
            out[k] = v
    return out


def read_actors(p, classes=None):
    """every placed actor with a Location -> dict(i export index, cls, name, loc, rot, props). classes = optional set filter."""
    out = []
    for i, e in enumerate(p.exports, 1):
        c = p.clsname(e)
        if e["size"] <= 0 or p.b[e["off"]] == 0:
            continue
        if classes is not None and c not in classes:
            continue
        if classes is None and c in ("Model", "Polys", "Texture", "StaticMesh", "Level", "Shader", "ReachSpec", "StaticMeshInstance", "KMeshProps", "Package", "Palette", "Sound"):
            continue
        d = p.obj_props(i, True)
        loc = d.get("Location")
        if not isinstance(loc, bytes) or len(loc) != 12:
            continue
        out.append(dict(i=i, cls=c, name=e["name"], loc=vec3(loc), rot=rot3(d.get("Rotation")), d=d))
    return out


def read_reachspecs(p):
    """ReachSpec objects -> [(start name, end name, distance, radius, height, flags, forced)] (names are actor export names)"""
    out = []
    for i, e in enumerate(p.exports, 1):
        if p.clsname(e) != "ReachSpec" or e["size"] <= 0:
            continue
        d = p.obj_props(i, False)
        s, t = d.get("Start"), d.get("End")
        if not (isinstance(s, tuple) and isinstance(t, tuple)) or not s[1] or not t[1]:
            continue
        out.append((p.full(s[1]), p.full(t[1]), int(d.get("Distance", 0)), int(d.get("CollisionRadius", 0)), int(d.get("CollisionHeight", 0)),
                    int(d.get("reachFlags", 0)), bool(d.get("bForced", False))))
    return out


# ---------------------------------------------------------------- terrain
def read_terrain(inst, p):
    """TerrainInfo -> dict(loc, scale, w, h, hm [u16], layers [dict(tex objpath, tex ref, alpha [0..255 per texel], uscale, vscale, axis)], deco count) or None.
    Height = (v - 32768) * scale.z / 256 around Location; grid centred on Location (probe, verified on the sector extents)."""
    for i, e in enumerate(p.exports, 1):
        if p.clsname(e) != "TerrainInfo" or p.b[e["off"]] == 0:
            continue
        d = p.obj_props(i, True)
        tm = d.get("TerrainMap")
        if not isinstance(tm, tuple) or "TerrainScale" not in d:
            continue
        rp = inst.resolve(p, tm[1])
        if rp is None:
            continue
        t = read_texture(inst, rp[0], rp[1])
        if t["fmt"] != TEXF_G16:
            continue
        w, h = t["w"], t["h"]
        hm = struct.unpack("<%dH" % (w * h), t["mips"][0][2][:w * h * 2])
        layers = []
        # Layers is one TerrainLayer struct in some maps (raw bytes, e.g. DM-1on1-Irondust) and an indexed property dict
        # {index: struct bytes} in others (DM-Antalus). Indexing the raw bytes raised IndexError on the first layer count.
        raw_layers = d.get("Layers") or {}
        if isinstance(raw_layers, (bytes, bytearray)):
            raw_layers = {0: raw_layers}
        for k in sorted(raw_layers):
            s = p.sprops(raw_layers[k])
            tr = s.get("Texture")
            if not isinstance(tr, tuple) or not tr[1]:
                continue
            alpha = None
            ar = s.get("AlphaMap")
            if isinstance(ar, tuple) and ar[1]:
                rpa = inst.resolve(p, ar[1])
                if rpa is not None:
                    ta = read_texture(inst, rpa[0], rpa[1])
                    if ta["fmt"] == TEXF_RGBA8 and ta["mips"]:
                        data = ta["mips"][0][2]
                        alpha = (ta["w"], ta["h"], bytes(data[3::4]))
                    elif ta["fmt"] == TEXF_P8 and ta["mips"] and ta["palette"]:
                        pal = ta["palette"]; alpha = (ta["w"], ta["h"], bytes(pal[b][3] for b in ta["mips"][0][2]))
            layers.append(dict(tex=(p, tr[1]), alpha=alpha, uscale=float(s.get("UScale", 1.0)) or 1.0, vscale=float(s.get("VScale", 1.0)) or 1.0,
                               axis=int(s.get("TextureMapAxis", 0))))
        return dict(loc=vec3(d.get("Location")), scale=vec3(d["TerrainScale"]), w=w, h=h, hm=hm, layers=layers,
                    qvis=d.get("QuadVisibilityBitmap"), name=e["name"])
    return None


def terrain_grid(t):
    """vertex (i, j) -> UE position"""
    L, (sx, sy, sz), w, h, hm = t["loc"], t["scale"], t["w"], t["h"], t["hm"]
    return lambda i, j: (L[0] + (i - w / 2) * sx, L[1] + (j - h / 2) * sy, L[2] + (hm[j * w + i] - 32768) * sz / 256)


def quad_visible(t, i, j):
    """QuadVisibilityBitmap: 1 bit per quad (w*h bits, LSB first) after the 1 cidx count; absent = visible."""
    q = t.get("qvis")
    if not isinstance(q, bytes) or len(q) < 3:
        return True
    r = R(q, 0); n = r.cidx()
    k = j * t["w"] + i
    # the array stores 32 bit words
    wi = r.o + (k >> 5) * 4
    if wi + 4 > len(q):
        return True
    word = struct.unpack_from("<I", q, wi)[0]
    return bool((word >> (k & 31)) & 1) or word == 0xFFFFFFFF or True     # visibility bits of the shipped maps are not reliable for holes (probe): never cut


def read_fluid(p):
    """FluidSurfaceInfo -> dict(loc, nx, ny, spacing, scale3, skin) or None (flat grid, spacing 48 uu = the engine default)"""
    for i, e in enumerate(p.exports, 1):
        if p.clsname(e) != "FluidSurfaceInfo" or p.b[e["off"]] == 0:
            continue
        d = p.obj_props(i, True)
        s3 = vec3(d.get("DrawScale3D"), (1.0, 1.0, 1.0))
        skin = None
        sk = d.get("Skins")
        if isinstance(sk, dict) and isinstance(sk.get(0), tuple) and sk[0][1]:
            skin = (p, sk[0][1])
        elif isinstance(sk, (bytes, bytearray)) and len(sk) > 1:          # dynamic array: cidx count, then cidx object references
            r = R(sk, 0)
            if r.cidx() > 0:
                ref = r.cidx()
                if ref:
                    skin = (p, ref)
        return dict(loc=vec3(d.get("Location")), nx=int(d.get("FluidXSize", 48)), ny=int(d.get("FluidYSize", 48)), spacing=float(d.get("FluidGridSpacing", 48.0)),
                    scale3=s3, skin=skin)
    return None
