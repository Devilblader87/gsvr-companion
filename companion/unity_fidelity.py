"""Visual-fidelity audit for the generic Unity converter (companion/unitygame.py).

Two subcommands (run with the UnityPy interpreter, e.g. ~/tools/unitypy-venv/bin/python3 -I):

  unity_fidelity.py inventory --data <X_Data> --scene level2 --camera-node "CameraController/Slot"
                              --fov 60 --aspect 1.777778 --near 0.3 --far 100 --out <json>
      Everything the game's scene SHOWS, in one JSON: every renderer (mesh / skinned / sprite / line / particle) with its
      materials (all texture / colour / float properties), every text, light and camera, the scene environment and the
      post-processing stack.  The camera pose is the world matrix of the Transform at --camera-node (GameObject names
      joined by "/", root first); Unity looks along local +Z, +Y is up and the FOV is vertical.  Each item carries an
      in_view flag (any world-bounds corner inside the frustum, or the camera inside the bounds) and the projected
      screen rect in normalized viewport coordinates (0..1, y up).  Only names and numbers are written, never pixels.

  unity_fidelity.py diff --inventory <json> --pack <main .gup> [--parts <extra .gup> ...]
                         --profile companion/unitygame_profiles/cloverpit.json [--runtime <json>]
                         --out-json <f> --out-md <f> [--in-view-only]
      Compares every inventory item with what the exported GUP1 pack carries (NODE name + world position,
      NMAT/MAT/TEXI material slots, TEXT path, LGHT type + position, ENV, PROF).  Status per item is

        OK               carried and equal
        missing          not carried by the pack
        wrong            carried but a property differs ({property, original, ours})
        runtime          the world code supplies it (--runtime prefix list)
        skipped_by_rule  the converter intentionally drops it (inactive, below a secondary camera, profile rules)

The JSON is deterministic (records sorted by path, then path id).  The module reuses unitygame's pure helpers
(mat_* / classify / albedo_candidates / emission_candidates / pick_color_prop / text_fields / audit_postprocess /
read_pack / validate_part / _part_slices) and never changes export behaviour.
"""
import argparse
import collections
import json
import math
import os
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug  # noqa: E402

STATUSES = ("OK", "missing", "wrong", "runtime", "skipped_by_rule")


# ───────────────────────── pure camera / bounds math (stdlib, unit tested) ─────────────────────────
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _mat_axis(m, j):
    """column j of a 4x4 rotation / TRS matrix (the local x / y / z axis in world space)."""
    return (m[0][j], m[1][j], m[2][j])


def make_camera(pos=(0.0, 0.0, 0.0), quat=(0.0, 0.0, 0.0, 1.0), fov=60.0, aspect=16.0 / 9.0, near=0.3, far=100.0,
                orthographic=False, size=5.0):
    """camera pose -> dict with world basis vectors. Unity: looks along local +Z, +Y up, vertical FOV."""
    m = ug.quat_to_mat(quat)
    return dict(pos=tuple(float(v) for v in pos), right=_mat_axis(m, 0), up=_mat_axis(m, 1), forward=_mat_axis(m, 2),
                fov=float(fov), aspect=float(aspect), near=float(near), far=float(far), orthographic=bool(orthographic),
                size=float(size))


def world_point(pos, quat, scale, p):
    """local point -> world point through a Unity TRS (same matrices as the exporter)."""
    return ug.mat_apply(ug.mat_trs(pos, quat, scale), p)


def aabb_corners(center, size):
    """centre + full size -> the 8 corners of the box."""
    cx, cy, cz = center
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    return [(cx + sx * hx, cy + sy * hy, cz + sz * hz) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]


def world_aabb(pos, quat, scale, center, extent):
    """local AABB (Unity m_LocalAABB centre + extent) -> (world centre, world size, 8 world corners)."""
    corners = [world_point(pos, quat, scale, (center[0] + sx * extent[0], center[1] + sy * extent[1], center[2] + sz * extent[2]))
               for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    mn = [min(c[i] for c in corners) for i in range(3)]
    mx = [max(c[i] for c in corners) for i in range(3)]
    return tuple((mn[i] + mx[i]) * 0.5 for i in range(3)), tuple(mx[i] - mn[i] for i in range(3)), corners


def point_in_bounds(p, center, size):
    return all(abs(p[i] - center[i]) <= size[i] * 0.5 + 1e-9 for i in range(3))


def project_point(p, cam):
    """world point -> dict(ndc_x, ndc_y, depth, sx, sy) or None when it is behind a perspective camera."""
    d = _sub(p, cam["pos"])
    x, y, z = _dot(d, cam["right"]), _dot(d, cam["up"]), _dot(d, cam["forward"])
    if cam["orthographic"]:
        nx = x / (cam["size"] * cam["aspect"])
        ny = y / cam["size"]
    else:
        if z <= 1e-9:
            return None
        t = math.tan(math.radians(cam["fov"]) * 0.5)
        nx = x / (z * t * cam["aspect"])
        ny = y / (z * t)
    return dict(ndc_x=nx, ndc_y=ny, depth=z, sx=(nx + 1.0) * 0.5, sy=(ny + 1.0) * 0.5)


def point_in_frustum(p, cam):
    pr = project_point(p, cam)
    if pr is None:
        return False
    return -1.0 <= pr["ndc_x"] <= 1.0 and -1.0 <= pr["ndc_y"] <= 1.0 and cam["near"] <= pr["depth"] <= cam["far"]


def bounds_in_view(corners, cam, center=None, size=None):
    """True when any corner projects inside the frustum, or the camera sits inside the bounds."""
    if center is not None and size is not None and point_in_bounds(cam["pos"], center, size):
        return True
    return any(point_in_frustum(c, cam) for c in corners)


def bounds_screen_rect(corners, cam):
    """projected bounds -> [minx, miny, maxx, maxy] normalized 0..1 (y up, clamped to the screen) or None."""
    pts = []
    for c in corners:
        pr = project_point(c, cam)
        if pr is not None:
            pts.append((min(1.0, max(0.0, pr["sx"])), min(1.0, max(0.0, pr["sy"]))))
    if not pts:
        return None
    return [round(min(p[0] for p in pts), 6), round(min(p[1] for p in pts), 6),
            round(max(p[0] for p in pts), 6), round(max(p[1] for p in pts), 6)]


def point_screen_rect(p, cam):
    pr = project_point(p, cam)
    if pr is None:
        return None
    sx, sy = min(1.0, max(0.0, pr["sx"])), min(1.0, max(0.0, pr["sy"]))
    return [round(sx, 6), round(sy, 6), round(sx, 6), round(sy, 6)]


# ───────────────────────── UnityPy scene reading (inventory) ─────────────────────────
def _unitypy():
    return ug._unitypy()


def _deref(assetsfile, ptr):
    """serialized PPtr dict -> ObjectReader or None (external files already loaded through the directory environment)."""
    if not isinstance(ptr, dict) or not int(ptr.get("m_PathID", 0) or 0):
        return None
    try:
        from UnityPy.classes import PPtr
        p = PPtr(m_FileID=int(ptr.get("m_FileID", 0) or 0), m_PathID=int(ptr["m_PathID"]), assetsfile=assetsfile)
        return p.deref()
    except Exception:                                          # noqa: BLE001 - unresolvable built-in / missing asset
        return None


def _tree(obj):
    try:
        return obj.read_typetree(check_read=False)
    except TypeError:
        try:
            return obj.read_typetree()
        except Exception:                                      # noqa: BLE001
            return {}
    except Exception:                                          # noqa: BLE001
        return {}


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _vec3(d, default=(0.0, 0.0, 0.0)):
    if not isinstance(d, dict):
        return default
    return (_f(d.get("x"), default[0]), _f(d.get("y"), default[1]), _f(d.get("z"), default[2]))


def _quat(d):
    if not isinstance(d, dict):
        return (0.0, 0.0, 0.0, 1.0)
    return (_f(d.get("x")), _f(d.get("y")), _f(d.get("z")), _f(d.get("w"), 1.0))


def _color4(d, default=(1.0, 1.0, 1.0, 1.0)):
    if not isinstance(d, dict):
        return tuple(default)
    return (_f(d.get("r"), default[0]), _f(d.get("g"), default[1]), _f(d.get("b"), default[2]), _f(d.get("a"), default[3]))


def _r(v, n=6):
    return round(float(v), n)


def _vec_r(v, n=6):
    return [_r(x, n) for x in v]


FILTER_NAMES = {0: "Point", 1: "Bilinear", 2: "Trilinear"}
WRAP_NAMES = {0: "Repeat", 1: "Clamp", 2: "Mirror", 3: "MirrorOnce"}


def _texture_settings(tree):
    ts = tree.get("m_TextureSettings") or {}
    fm = ts.get("m_FilterMode")
    fm = -1 if fm is None else int(fm)
    wu = int(ts.get("m_WrapU", 0) or 0)
    wv = int(ts.get("m_WrapV", 0) or 0)
    return dict(filter=fm, filter_name=FILTER_NAMES.get(fm, "?"),
                wrap_u=wu, wrap_u_name=WRAP_NAMES.get(wu, "?"),
                wrap_v=wv, wrap_v_name=WRAP_NAMES.get(wv, "?"))


def _texture_info(assetsfile, ptr):
    """texture PPtr -> dict(name, type, width, height, filter, wrap, mips, depth) or the None marker."""
    if not isinstance(ptr, dict) or not int(ptr.get("m_PathID", 0) or 0):
        return dict(name=None, type="None", width=0, height=0, filter=-1, filter_name="?", wrap_u=-1, wrap_u_name="?",
                    wrap_v=-1, wrap_v_name="?", mips=0, depth=0)
    obj = _deref(assetsfile, ptr)
    if obj is None:
        return dict(name=None, type="Unresolved", width=0, height=0, filter=-1, filter_name="?", wrap_u=-1, wrap_u_name="?",
                    wrap_v=-1, wrap_v_name="?", mips=0, depth=0)
    tree = _tree(obj)
    tn = obj.type.name
    ts = _texture_settings(tree)
    return dict(name=str(tree.get("m_Name", "") or ""), type=tn, width=int(tree.get("m_Width", 0) or 0),
                height=int(tree.get("m_Height", 0) or 0), filter=ts["filter"], filter_name=ts["filter_name"],
                wrap_u=ts["wrap_u"], wrap_u_name=ts["wrap_u_name"], wrap_v=ts["wrap_v"], wrap_v_name=ts["wrap_v_name"],
                mips=int(tree.get("m_MipCount", 0) or 0), depth=int(tree.get("m_DepthStencilFormat", 0) or 0))


def _shader_info(assetsfile, ptr):
    obj = _deref(assetsfile, ptr)
    if obj is None:
        return dict(name="", textures=[], colors=[])
    tree = _tree(obj)
    pf = tree.get("m_ParsedForm") or {}
    name = str(pf.get("m_Name") or tree.get("m_Name") or "")
    textures, colors = [], []
    try:
        for p in (pf.get("m_PropInfo") or {}).get("m_Props", []) or []:
            nm = str(p.get("m_Name", "") or "")
            desc = str(p.get("m_Description", "") or "")
            try:
                typ = int(p.get("m_Type", -1))
            except (TypeError, ValueError):
                typ = -1
            if typ == 4:
                dim = int((p.get("m_DefTexture") or {}).get("m_TexDim", 2) or 2)
                if dim == 2:
                    textures.append(dict(name=nm, description=desc))
            elif typ == 0:
                colors.append(dict(name=nm, description=desc))
    except Exception:                                          # noqa: BLE001
        pass
    return dict(name=name, textures=textures, colors=colors)


def _material_info(assetsfile, ptr):
    """material PPtr -> inventory record (all slots / properties) or None for an empty material slot."""
    if not isinstance(ptr, dict) or not int(ptr.get("m_PathID", 0) or 0):
        return None
    obj = _deref(assetsfile, ptr)
    if obj is None:
        return dict(name=None, shader="", shader_textures=[], shader_colors=[], render_queue=-1, keywords=[], textures=[],
                    colors={}, floats={}, unresolved=True)
    tree = _tree(obj)
    own = obj.assets_file
    sh = _shader_info(own, tree.get("m_Shader") or {})
    sp = tree.get("m_SavedProperties") or {}
    textures = []
    for entry in sp.get("m_TexEnvs", []) or []:
        try:
            prop, env = entry
        except (TypeError, ValueError):
            continue
        info = _texture_info(own, (env or {}).get("m_Texture") or {})
        scale = _vec3((env or {}).get("m_Scale"), (1.0, 1.0, 0.0))
        offset = _vec3((env or {}).get("m_Offset"), (0.0, 0.0, 0.0))
        textures.append(dict(property=str(prop), texture=info["name"], type=info["type"], width=info["width"], height=info["height"],
                             filter=info["filter"], filter_name=info["filter_name"], wrap_u=info["wrap_u"], wrap_u_name=info["wrap_u_name"],
                             wrap_v=info["wrap_v"], wrap_v_name=info["wrap_v_name"], mips=info["mips"],
                             scale=[_r(scale[0]), _r(scale[1])], offset=[_r(offset[0]), _r(offset[1])]))
    colors = {}
    for entry in sp.get("m_Colors", []) or []:
        try:
            prop, col = entry
        except (TypeError, ValueError):
            continue
        colors[str(prop)] = list(_color4(col))
    floats = {}
    for entry in sp.get("m_Floats", []) or []:
        try:
            prop, val = entry
        except (TypeError, ValueError):
            continue
        floats[str(prop)] = _f(val)
    keywords = list(tree.get("m_ValidKeywords") or []) + str(tree.get("m_ShaderKeywords", "") or "").split()
    return dict(name=str(tree.get("m_Name", "") or ""), shader=sh["name"], shader_textures=sh["textures"], shader_colors=sh["colors"],
                render_queue=int(tree.get("m_CustomRenderQueue", -1) if tree.get("m_CustomRenderQueue") is not None else -1),
                keywords=keywords, textures=textures, colors=colors, floats=floats, unresolved=False)


class SceneIndex:
    """transform / GameObject / component index of one scene file plus the exporter's world / active / path helpers."""

    def __init__(self, env, scene):
        self.env = env
        self.scene = scene
        self.tr, self.goi, self.objects = {}, {}, []
        for o in sorted(env.objects, key=lambda x: int(x.path_id)):
            fname = str(getattr(o.assets_file, "name", "") or "")
            if os.path.basename(fname) != scene:
                continue
            self.objects.append(o)
            t = o.type.name
            if t in ("Transform", "RectTransform"):
                d = _tree(o)
                rec = dict(go=int((d.get("m_GameObject") or {}).get("m_PathID", 0) or 0),
                           father=int((d.get("m_Father") or {}).get("m_PathID", 0) or 0),
                           p=_vec3(d.get("m_LocalPosition")), q=_quat(d.get("m_LocalRotation")), s=_vec3(d.get("m_LocalScale"), (1.0, 1.0, 1.0)),
                           rect=(t == "RectTransform"))
                if t == "RectTransform":
                    def v2(k, dflt):
                        v = d.get(k)
                        return (_f(v.get("x"), dflt[0]), _f(v.get("y"), dflt[1])) if isinstance(v, dict) else dflt
                    rec.update(sd=v2("m_SizeDelta", (0.0, 0.0)), pv=v2("m_Pivot", (0.5, 0.5)),
                               amin=v2("m_AnchorMin", (0.5, 0.5)), amax=v2("m_AnchorMax", (0.5, 0.5)))
                    if isinstance(d.get("m_AnchoredPosition"), dict):
                        rec["ap"] = v2("m_AnchoredPosition", (0.0, 0.0))
                self.tr[o.path_id] = rec
                self.goi.setdefault(rec["go"], {})["Transform"] = o.path_id
            elif t == "GameObject":
                d = _tree(o)
                self.goi.setdefault(o.path_id, {}).update(name=str(d.get("m_Name", "") or ""), active=bool(d.get("m_IsActive")))
            elif t in ("MeshFilter", "MeshRenderer", "SkinnedMeshRenderer", "SpriteRenderer", "LineRenderer", "ParticleSystemRenderer",
                       "BoxCollider", "MeshCollider", "Light", "Canvas", "Camera", "TextMesh"):
                d = _tree(o)
                gid = int((d.get("m_GameObject") or {}).get("m_PathID", 0) or 0)
                if gid:
                    self.goi.setdefault(gid, {}).setdefault(t, []).append(o)
        self.world_cache = {}
        self.path_cache = {}

    def path(self, gid):
        if gid in self.path_cache:
            return self.path_cache[gid]
        parts, seen, cur = [], set(), gid
        while cur and cur not in seen:
            seen.add(cur)
            g = self.goi.get(cur)
            if not g:
                break
            parts.append(g.get("name", ""))
            tid = g.get("Transform")
            f = self.tr[tid]["father"] if tid in self.tr else 0
            cur = self.tr[f]["go"] if f in self.tr else 0
        self.path_cache[gid] = "/".join(reversed(parts))
        return self.path_cache[gid]

    def world(self, tid):
        if tid in self.world_cache:
            return self.world_cache[tid]
        chain, cur = [], tid
        while cur and cur in self.tr and cur not in self.world_cache:
            chain.append(cur)
            cur = self.tr[cur]["father"]
        m = self.world_cache.get(cur) if cur in self.world_cache else ug.mat_identity()
        for t in reversed(chain):
            x = self.tr[t]
            m = ug.mat_mul(m, ug.mat_trs(ug.rect_local_pos(self.tr, t), x["q"], x["s"]))
            self.world_cache[t] = m
        return self.world_cache[tid]

    def active(self, gid):
        seen = set()
        while gid and gid not in seen:
            seen.add(gid)
            g = self.goi.get(gid)
            if not g or not g.get("active", True):
                return False
            t = g.get("Transform")
            if t is None:
                return True
            f = self.tr[t]["father"]
            gid = self.tr[f]["go"] if f in self.tr else 0
        return True

    def transform_of(self, gid):
        return self.goi.get(gid, {}).get("Transform")

    def pose(self, gid):
        tid = self.transform_of(gid)
        if tid is None:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0)
        return ug.mat_decompose(self.world(tid))

    def under_secondary_camera(self, gid):
        """True when the GameObject itself or an ancestor carries a Camera with a target texture or an orthographic one."""
        seen, cur = set(), gid
        while cur and cur not in seen:
            seen.add(cur)
            for c in self.goi.get(cur, {}).get("Camera", []):
                d = _tree(c)
                if int((d.get("m_TargetTexture") or {}).get("m_PathID", 0) or 0) or bool(d.get("orthographic")):
                    return True
            t = self.goi.get(cur, {}).get("Transform")
            f = self.tr[t]["father"] if t in self.tr else 0
            cur = self.tr[f]["go"] if f in self.tr else 0
        return False

    def top_canvas_mode(self, gid):
        """topmost Canvas render mode above gid (0 overlay, 1 camera, 2 world) or None."""
        top, seen, cur = None, set(), gid
        while cur and cur not in seen:
            seen.add(cur)
            g = self.goi.get(cur, {})
            if g.get("Canvas"):
                top = g["Canvas"][0]
            t = g.get("Transform")
            f = self.tr[t]["father"] if t in self.tr else 0
            cur = self.tr[f]["go"] if f in self.tr else 0
        if top is None:
            return None
        mode = _tree(top).get("m_RenderMode")
        return 2 if mode is None else int(mode)

    def rect_size(self, tid, depth=0):
        x = self.tr.get(tid)
        if x is None or "sd" not in x:
            return (0.0, 0.0)
        pw, ph = self.rect_size(x["father"], depth + 1) if depth < 64 else (0.0, 0.0)
        return (x["sd"][0] + (x["amax"][0] - x["amin"][0]) * pw, x["sd"][1] + (x["amax"][1] - x["amin"][1]) * ph)


def _mesh_info(assetsfile, ptr):
    obj = _deref(assetsfile, ptr)
    if obj is None:
        return dict(name=None, vertex_count=0, center=(0.0, 0.0, 0.0), extent=(0.0, 0.0, 0.0), tree={})
    tree = _tree(obj)
    aabb = tree.get("m_LocalAABB") or {}
    vc = (tree.get("m_VertexData") or {}).get("m_VertexCount") or 0
    return dict(name=str(tree.get("m_Name", "") or ""), vertex_count=int(vc or 0), center=_vec3(aabb.get("m_Center")),
                extent=_vec3(aabb.get("m_Extent")), tree=tree)


def _text_bounds(idx, tid, w, hgt):
    """world bounds (center, size, corners) of a text's rect (RectTransform size + pivot, in the node's local XY plane); None = no rect."""
    if tid is None or (w <= 0 and hgt <= 0):
        return None
    pvx, pvy = idx.tr[tid].get("pv", (0.5, 0.5))
    m = idx.world(tid)
    corners = [ug.mat_apply(m, ((a - pvx) * w, (b - pvy) * hgt, 0.0)) for a in (0.0, 1.0) for b in (0.0, 1.0)]
    lo = [min(c[k] for c in corners) for k in range(3)]
    hi = [max(c[k] for c in corners) for k in range(3)]
    return (tuple((lo[k] + hi[k]) / 2 for k in range(3)), tuple(hi[k] - lo[k] for k in range(3)), corners)


def _base_record(idx, gid, kind, cam, bounds=None):
    pos, quat, scale = idx.pose(gid)
    tid = idx.transform_of(gid)
    if bounds is not None:
        center, size, corners = bounds
        inview = bounds_in_view(corners, cam, center, size)
        rect = bounds_screen_rect(corners, cam)
    else:
        center, size, corners = pos, (0.0, 0.0, 0.0), [pos]
        inview = point_in_frustum(pos, cam)
        rect = point_screen_rect(pos, cam)
    path = idx.path(gid)
    if path and path == cam.get("node_path"):
        inview, rect = True, [0.0, 0.0, 1.0, 1.0]
    return dict(kind=kind, path=path, gameobject=gid, active_in_hierarchy=idx.active(gid),
                world_pos=_vec_r(pos), world_quat=_vec_r(quat), world_scale=_vec_r(scale),
                in_view=bool(inview), screen_rect=rect,
                under_secondary_camera=idx.under_secondary_camera(gid))


def _materials(assetsfile, tree):
    out = []
    for mp in tree.get("m_Materials", []) or []:
        rec = _material_info(assetsfile, mp)
        if rec is not None:
            out.append(rec)
    return out


def _node_mesh(assetsfile, gid, idx):
    flt = idx.goi.get(gid, {}).get("MeshFilter")
    if not flt:
        return _mesh_info(assetsfile, None)
    return _mesh_info(assetsfile, _tree(flt[0]).get("m_Mesh") or {})


def inventory_scene(data_dir, scene="level2", camera_node="CameraController/Slot", fov=60.0, aspect=16.0 / 9.0,
                    near=0.3, far=100.0, log=print):
    """-> inventory document (dict). Read-only on data_dir; no texture data is decoded."""
    UnityPy = _unitypy()
    env = UnityPy.load(data_dir)
    idx = SceneIndex(env, scene)
    if not idx.objects:
        raise ug.UnityGameError("scene %s not found in %s" % (scene, data_dir))
    assetsfile = idx.objects[0].assets_file
    cam_gid = None
    for gid in sorted(idx.goi):
        if idx.path(gid) == camera_node:
            cam_gid = gid
            break
    if cam_gid is None:
        raise ug.UnityGameError("camera node %r not found in scene %s" % (camera_node, scene))
    cam_pos, cam_quat, _cs = idx.pose(cam_gid)
    cam = make_camera(cam_pos, cam_quat, fov, aspect, near, far)
    cam["node_path"] = camera_node

    renderers = []
    for gid in sorted(idx.goi):
        g = idx.goi[gid]
        if "Transform" not in g or "name" not in g:
            continue
        path = idx.path(gid)
        if not path:
            continue
        for r in g.get("MeshRenderer", []):
            d = _tree(r)
            mesh = _node_mesh(assetsfile, gid, idx)
            bounds = world_aabb(*idx.pose(gid), mesh["center"], mesh["extent"])
            rec = _base_record(idx, gid, "MeshRenderer", cam, bounds)
            rec.update(component_path_id=int(r.path_id), enabled=bool(d.get("m_Enabled")), mesh=mesh["name"],
                       vertex_count=mesh["vertex_count"], bounds_center=_vec_r(mesh["center"]), bounds_extent=_vec_r(mesh["extent"]),
                       material_slots=len(d.get("m_Materials", []) or []), materials=_materials(assetsfile, d))
            renderers.append(rec)
        for r in g.get("SkinnedMeshRenderer", []):
            d = _tree(r)
            mesh = _mesh_info(assetsfile, d.get("m_Mesh") or {})
            bb = d.get("m_AABB") or {}
            center, extent = _vec3(bb.get("m_Center")), _vec3(bb.get("m_Extent"))
            bounds = world_aabb(*idx.pose(gid), center, extent)
            root_ptr = d.get("m_RootBone") or {}
            root_tid = int(root_ptr.get("m_PathID", 0) or 0) if int(root_ptr.get("m_FileID", 0) or 0) == 0 else 0
            root_path = None
            if root_tid in idx.tr:
                root_path = idx.path(idx.tr[root_tid]["go"])
            rec = _base_record(idx, gid, "SkinnedMeshRenderer", cam, bounds)
            rec.update(component_path_id=int(r.path_id), enabled=bool(d.get("m_Enabled")), mesh=mesh["name"],
                       vertex_count=mesh["vertex_count"], root_bone=root_path, bone_count=len(d.get("m_Bones", []) or []),
                       material_slots=len(d.get("m_Materials", []) or []), materials=_materials(assetsfile, d))
            renderers.append(rec)
        for r in g.get("SpriteRenderer", []):
            d = _tree(r)
            sp_ptr = d.get("m_Sprite") or {}
            sp_obj = _deref(assetsfile, sp_ptr)
            sp = _tree(sp_obj) if sp_obj is not None else {}
            rect = sp.get("m_Rect") or {}
            rw, rh = _f(rect.get("width")), _f(rect.get("height"))
            ppu = _f(sp.get("m_PixelsToUnits"), 100.0) or 100.0
            pivot = _vec3(sp.get("m_Pivot"), (0.5, 0.5, 0.0))
            tex = _texture_info(sp_obj.assets_file if sp_obj is not None else assetsfile, ((sp.get("m_RD") or {}).get("texture") or {}))
            # sprite bounds in local units around the pivot (the renderer's transform places them)
            lw, lh = rw / ppu, rh / ppu
            center = ((0.5 - pivot[0]) * lw, (0.5 - pivot[1]) * lh, 0.0)
            bounds = world_aabb(*idx.pose(gid), center, (lw * 0.5, lh * 0.5, 0.0))
            rec = _base_record(idx, gid, "SpriteRenderer", cam, bounds)
            rec.update(component_path_id=int(r.path_id), enabled=bool(d.get("m_Enabled")), sprite=sp.get("m_Name"),
                       texture=tex["name"], rect=[_r(rect.get("x", 0)), _r(rect.get("y", 0)), _r(rw), _r(rh)], pixels_per_unit=_r(ppu),
                       pivot=[_r(pivot[0]), _r(pivot[1])], color=list(_color4(d.get("m_Color"))), flip_x=bool(d.get("m_FlipX")),
                       flip_y=bool(d.get("m_FlipY")), sorting_order=int(d.get("m_SortingOrder", 0) or 0),
                       sorting_layer=int(d.get("m_SortingLayer", 0) or 0), draw_mode=int(d.get("m_DrawMode", 0) or 0),
                       size=[_r(_f((d.get("m_Size") or {}).get("x"), 1.0)), _r(_f((d.get("m_Size") or {}).get("y"), 1.0))],
                       material_slots=len(d.get("m_Materials", []) or []), materials=_materials(assetsfile, d))
            renderers.append(rec)
        for r in g.get("LineRenderer", []):
            d = _tree(r)
            pars = d.get("m_Parameters") or {}
            use_world = bool(d.get("m_UseWorldSpace"))
            pos, quat, scale = idx.pose(gid)
            wm = ug.mat_trs(pos, quat, scale)
            local_pos = [_vec3(p) for p in d.get("m_Positions", []) or []]
            world_pos = [tuple(float(v) for v in p) if use_world else ug.mat_apply(wm, p) for p in local_pos]
            width_mult = _f(pars.get("widthMultiplier"), 1.0) if pars.get("widthMultiplier") is not None else 1.0
            curve = ((pars.get("widthCurve") or {}).get("m_Curve") or [])
            first_key = dict(curve[0]) if curve else None
            grad = pars.get("colorGradient") or {}
            ncol = int(grad.get("m_NumColorKeys", 2) or 2)
            first_col = _color4(grad.get("key0")) if grad.get("key0") is not None else None
            last_col = _color4(grad.get("key%d" % max(0, ncol - 1))) if grad.get("key%d" % max(0, ncol - 1)) is not None else None
            if world_pos:
                mn = [min(p[i] for p in world_pos) - width_mult * 0.5 for i in range(3)]
                mx = [max(p[i] for p in world_pos) + width_mult * 0.5 for i in range(3)]
                center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
                size = tuple(mx[i] - mn[i] for i in range(3))
                corners = aabb_corners(center, size)
                bounds = (center, size, corners)
            else:
                bounds = None
            line_mats = _materials(assetsfile, d)
            rec = _base_record(idx, gid, "LineRenderer", cam, bounds)
            rec.update(component_path_id=int(r.path_id), enabled=bool(d.get("m_Enabled")), position_count=len(local_pos),
                       use_world_space=use_world, positions=[_vec_r(p) for p in (world_pos if use_world else local_pos)],
                       loop=bool(d.get("m_Loop")), width_multiplier=_r(width_mult), width_curve_first=first_key,
                       color_first=list(first_col) if first_col else None, color_last=list(last_col) if last_col else None,
                       alignment=int(pars.get("alignment", 0) or 0), texture_mode=int(pars.get("textureMode", 0) or 0),
                       material=line_mats[0]["name"] if line_mats else None, material_slots=len(line_mats), materials=line_mats)
            renderers.append(rec)
        for r in g.get("ParticleSystemRenderer", []):
            d = _tree(r)
            mesh = _mesh_info(assetsfile, d.get("m_Mesh") or {}) if int((d.get("m_Mesh") or {}).get("m_PathID", 0) or 0) else _mesh_info(assetsfile, None)
            rec = _base_record(idx, gid, "ParticleSystemRenderer", cam, None)
            rec.update(component_path_id=int(r.path_id), enabled=bool(d.get("m_Enabled")), mesh=mesh["name"],
                       vertex_count=mesh["vertex_count"], render_mode=int(d.get("m_RenderMode", 0) or 0),
                       material_slots=len(d.get("m_Materials", []) or []), materials=_materials(assetsfile, d))
            renderers.append(rec)

    texts = []
    unity_version = str(assetsfile.unity_version)
    gen = ug._text_generator(data_dir, unity_version)
    for o in idx.objects:
        t = o.type.name
        if t == "MonoBehaviour":
            try:
                d = o.read(check_read=False)
                sc = d.m_Script.read()
                kind = ug.TEXT_KINDS.get((sc.m_Namespace, sc.m_ClassName))
            except Exception:                                  # noqa: BLE001
                kind = None
            if not kind:
                continue
            gid = int(getattr(d.m_GameObject, "path_id", 0) or 0)
            if gen is None:
                continue
            try:
                tt = ug._mono_typetree(o, gen, sc.m_AssemblyName, sc.m_Namespace, sc.m_ClassName)
                tf = ug.text_fields(kind, tt)
            except Exception as e:                             # noqa: BLE001
                log("fidelity: text %s unreadable: %s" % (o.path_id, str(e)[:80]))
                continue
            path = idx.path(gid)
            tid = idx.transform_of(gid)
            w, hgt = idx.rect_size(tid) if tid is not None else (0.0, 0.0)
            font_name = None
            font_ptr = tf.get("font_ptr") or (tt.get("m_Font") if kind == "ugui" else None)
            if font_ptr:
                fo = _deref(o.assets_file, font_ptr)
                if fo is not None:
                    font_name = str(_tree(fo).get("m_Name", "") or "")
            rec = _base_record(idx, gid, sc.m_ClassName, cam, _text_bounds(idx, tid, w, hgt))
            mode = idx.top_canvas_mode(gid)
            rec.update(component_path_id=int(o.path_id), enabled=bool(d.m_Enabled), text=tf["text"], font=font_name,
                       font_size=_r(tf["size"]), color=list(tf["color"]), alignment=int(tf["h"] + 4 * tf["v"]),
                       align_h=int(tf["h"]), align_v=int(tf["v"]), rect=[_r(w), _r(hgt)],
                       top_canvas_mode=2 if mode is None else mode)
            texts.append(rec)
        elif t == "TextMesh":
            d = _tree(o)
            gid = int((d.get("m_GameObject") or {}).get("m_PathID", 0) or 0)
            fo = _deref(o.assets_file, d.get("m_Font") or {})
            font_name = str(_tree(fo).get("m_Name", "") or "") if fo is not None else None
            align = int(d.get("m_Alignment", 0) or 0)
            rec = _base_record(idx, gid, "TextMesh", cam, None)
            rec.update(component_path_id=int(o.path_id), enabled=bool(d.get("m_Enabled", 1)),
                       text=str(d.get("m_Text", "") or ""), font=font_name, font_size=_r(_f(d.get("m_FontSize"), 0.0)),
                       color=list(_color4(d.get("m_Color"))), alignment=align, align_h=align % 3, align_v=0,
                       rect=[0.0, 0.0], top_canvas_mode=2)
            texts.append(rec)

    lights = []
    for gid in sorted(idx.goi):
        for l in idx.goi[gid].get("Light", []):
            d = _tree(l)
            rec = _base_record(idx, gid, "Light", cam, None)
            shadows = d.get("m_Shadows") or {}
            rec.update(component_path_id=int(l.path_id), enabled=bool(d.get("m_Enabled")),
                       light_type=int(d.get("m_Type", 2) or 0), color=list(_color4(d.get("m_Color"))),
                       intensity=_r(_f(d.get("m_Intensity"), 1.0)), range=_r(_f(d.get("m_Range"), 10.0)),
                       spot_angle=_r(_f(d.get("m_SpotAngle"), 30.0)), inner_spot_angle=_r(_f(d.get("m_InnerSpotAngle"), 0.0)),
                       shadows_type=int(shadows.get("m_Type", 0) or 0), shadows_strength=_r(_f(shadows.get("m_Strength"), 1.0)),
                       culling_mask=int((d.get("m_CullingMask") or {}).get("m_Bits", -1) or 0),
                       lightmapping=int(d.get("m_Lightmapping", 0) or 0))
            lights.append(rec)

    cameras = []
    rts = {}
    for gid in sorted(idx.goi):
        for c in idx.goi[gid].get("Camera", []):
            d = _tree(c)
            tt = d.get("m_TargetTexture") or {}
            tinfo = _texture_info(c.assets_file, tt)
            if int(tt.get("m_PathID", 0) or 0):
                rts[(int(tt.get("m_FileID", 0) or 0), int(tt.get("m_PathID", 0) or 0))] = tinfo
            rec = _base_record(idx, gid, "Camera", cam, None)
            rec.update(component_path_id=int(c.path_id), enabled=bool(d.get("m_Enabled")), fov=_r(_f(d.get("field of view"), 60.0)),
                       orthographic=bool(d.get("orthographic")), orthographic_size=_r(_f(d.get("orthographic size"), 5.0)),
                       near=_r(_f(d.get("near clip plane"), 0.3)), far=_r(_f(d.get("far clip plane"), 1000.0)),
                       depth=_r(_f(d.get("m_Depth"), 0.0)), clear_flags=int(d.get("m_ClearFlags", 0) or 0),
                       background_color=list(_color4(d.get("m_BackGroundColor"), (0.0, 0.0, 0.0, 0.0))),
                       culling_mask=int((d.get("m_CullingMask") or {}).get("m_Bits", -1) or 0),
                       target_texture=tinfo["name"], target_texture_type=tinfo["type"],
                       target_texture_width=tinfo["width"], target_texture_height=tinfo["height"],
                       target_texture_filter=tinfo["filter"], target_texture_filter_name=tinfo["filter_name"])
            cameras.append(rec)
    # every RenderTexture of the scene file plus the ones a camera points at
    for o in env.objects:
        if o.type.name == "RenderTexture" and (os.path.basename(str(o.assets_file.name)) == scene
                                               or (o.assets_file.name, o.path_id) in rts):
            d = _tree(o)
            ts = _texture_settings(d)
            rts[(o.assets_file.name, o.path_id)] = dict(name=str(d.get("m_Name", "") or ""), type="RenderTexture",
                                                       width=int(d.get("m_Width", 0) or 0), height=int(d.get("m_Height", 0) or 0),
                                                       filter=ts["filter"], filter_name=ts["filter_name"],
                                                       wrap_u=ts["wrap_u"], wrap_v=ts["wrap_v"],
                                                       mips=int(d.get("m_MipCount", 0) or 0), depth=int(d.get("m_DepthStencilFormat", 0) or 0))
    rt_list = [dict(name=r.get("name"), w=r.get("width", 0), h=r.get("height", 0), filter=r.get("filter"),
                    filter_name=r.get("filter_name"), wrap_u=r.get("wrap_u"), wrap_v=r.get("wrap_v"),
                    mips=r.get("mips", 0), depth=r.get("depth", 0)) for r in rts.values()]
    seen_rt, render_textures = set(), []
    for r in sorted(rt_list, key=lambda r: (r.get("name") or "", r.get("w") or 0, r.get("h") or 0)):
        key = (r.get("name"), r.get("w"), r.get("h"), r.get("depth"))
        if key not in seen_rt:
            seen_rt.add(key)
            render_textures.append(r)

    rs = None
    for o in idx.objects:
        if o.type.name == "RenderSettings":
            rs = _tree(o)
            break
    color_space = ug.player_color_space(data_dir)
    sky_name = None
    if rs is not None:
        sky = _deref(assetsfile, rs.get("m_SkyboxMaterial") or {})
        if sky is not None:
            sky_name = str(_tree(sky).get("m_Name", "") or "")
    environment = dict(
        player_color_space=int(color_space),
        render_settings=None if rs is None else dict(
            ambient_mode=int(rs.get("m_AmbientMode", 0) or 0),
            ambient_sky_color=list(_color4(rs.get("m_AmbientSkyColor"), (0.0, 0.0, 0.0, 1.0))),
            ambient_equator_color=list(_color4(rs.get("m_AmbientEquatorColor"), (0.0, 0.0, 0.0, 1.0))),
            ambient_ground_color=list(_color4(rs.get("m_AmbientGroundColor"), (0.0, 0.0, 0.0, 1.0))),
            ambient_intensity=_r(_f(rs.get("m_AmbientIntensity"), 1.0)),
            fog=bool(rs.get("m_Fog", False)), fog_mode=int(rs.get("m_FogMode", 1) or 1),
            fog_color=list(_color4(rs.get("m_FogColor"), (0.0, 0.0, 0.0, 1.0))),
            fog_start=_r(_f(rs.get("m_LinearFogStart"), 0.0)), fog_end=_r(_f(rs.get("m_LinearFogEnd"), 300.0)),
            fog_density=_r(_f(rs.get("m_FogDensity"), 0.01))),
        skybox_material=sky_name)
    try:
        postprocess = ug.audit_postprocess(data_dir, scene, log=lambda *a, **k: None)
    except Exception as e:                                     # noqa: BLE001 - post-processing is informational
        postprocess = dict(error=str(e)[:200])
    environment["postprocess"] = postprocess

    for group in (renderers, texts, lights, cameras):
        group.sort(key=lambda rec: (rec.get("path", ""), int(rec.get("gameobject", 0) or 0), int(rec.get("component_path_id", 0) or 0)))
    records = renderers + texts + lights + cameras
    summary = {}
    for rec in records:
        k = rec["kind"]
        e = summary.setdefault(k, dict(total=0, in_view=0))
        e["total"] += 1
        e["in_view"] += 1 if rec.get("in_view") else 0
    summary["Environment"] = dict(total=1, in_view=1)
    doc = dict(rev="unity-fidelity-1", data_dir=os.path.basename(os.path.normpath(data_dir)), scene=scene,
               camera=dict(node=camera_node, path=camera_node, pos=list(_vec_r(cam_pos)), quat=list(_vec_r(cam_quat)),
                           fov=float(fov), aspect=float(aspect), near=float(near), far=float(far)),
               player_color_space=int(color_space), renderers=renderers, texts=texts, lights=lights, cameras=cameras,
               render_textures=render_textures, environment=environment, summary=summary)
    return doc


# ───────────────────────── pack reading / diff ─────────────────────────
def _tex_name(pack, index):
    if index is None or index < 0 or index >= len(pack["texi"]):
        return None
    return pack["names"][pack["texi"][index]["name"]]


def read_gup(main_bytes, part_bytes=()):
    """main .gup (+ extra packs) -> dict naming every record the diff needs. Validates the parts against the main pack."""
    sec = ug.read_pack(main_bytes)
    names = sec["STRS"][0].decode("utf-8").split("\n") if "STRS" in sec else []
    pack = dict(sec=sec, names=names, nodes=[], mats=[], texi=[], texts=[], lights=[], env=None, prof=None, part_textures=set(),
                nmat=[], physics=dict(capsules=0, spheres=0, rigidbodies=0, joints=0))
    if "NODE" in sec:
        w = struct.unpack("<%di" % (sec["NODE"][1] * ug.NODE_W), sec["NODE"][0])
        for i in range(sec["NODE"][1]):
            r = w[i * ug.NODE_W:(i + 1) * ug.NODE_W]
            f = struct.unpack_from("<%df" % ug.NODE_W, sec["NODE"][0], i * ug.NODE_W * 4)
            pack["nodes"].append(dict(mesh=r[0], first_slot=r[1], slots=r[2], flags=r[3], name=names[r[4]] if 0 <= r[4] < len(names) else "",
                                      lm=r[5], pos=(f[6], f[7], f[8]), quat=(f[9], f[10], f[11], f[12]),
                                      scale=(f[13], f[14], f[15]), used=False))
    if "NMAT" in sec:
        pack["nmat"] = list(struct.unpack("<%di" % sec["NMAT"][1], sec["NMAT"][0]))
    if "MATS" in sec:
        w = struct.unpack("<%di" % (sec["MATS"][1] * ug.MAT_W), sec["MATS"][0])
        f = struct.unpack("<%df" % (sec["MATS"][1] * ug.MAT_W), sec["MATS"][0])
        for i in range(sec["MATS"][1]):
            r = w[i * ug.MAT_W:(i + 1) * ug.MAT_W]
            fl = f[i * ug.MAT_W:(i + 1) * ug.MAT_W]
            pack["mats"].append(dict(tex=r[0], emtex=r[1], cls=r[2], flags=r[3], color=tuple(fl[4:8]), emis=tuple(fl[8:11]),
                                     cutoff=fl[11], shader=names[r[16]] if 0 <= r[16] < len(names) else "",
                                     name=names[r[17]] if 0 <= r[17] < len(names) else "", queue=r[18]))
    if "TEXI" in sec:
        w = struct.unpack("<%di" % (sec["TEXI"][1] * ug.TEXI_W), sec["TEXI"][0])
        for i in range(sec["TEXI"][1]):
            r = w[i * ug.TEXI_W:(i + 1) * ug.TEXI_W]
            pack["texi"].append(dict(w=r[0], h=r[1], mips=r[2], off=r[3], fmt=r[4], flags=r[5],
                                     name=r[6] if 0 <= r[6] < len(names) else -1))
    if "TEXT" in sec:
        wi = struct.unpack("<%di" % (sec["TEXT"][1] * ug.TEXT_W), sec["TEXT"][0])
        wf = struct.unpack("<%df" % (sec["TEXT"][1] * ug.TEXT_W), sec["TEXT"][0])
        for i in range(sec["TEXT"][1]):
            r = wi[i * ug.TEXT_W:(i + 1) * ug.TEXT_W]
            f = wf[i * ug.TEXT_W:(i + 1) * ug.TEXT_W]
            pack["texts"].append(dict(path=names[r[0]] if 0 <= r[0] < len(names) else "", text=names[r[1]] if 0 <= r[1] < len(names) else "",
                                      size=f[2], color=tuple(f[3:7]), align=r[7], flags=r[8], pos=tuple(f[9:12]),
                                      quat=tuple(f[12:16]), scale=tuple(f[16:19]), rect=tuple(f[19:21]), used=False))
    if "LGHT" in sec:
        f = struct.unpack("<%df" % (sec["LGHT"][1] * ug.LGHT_W), sec["LGHT"][0])
        for i in range(sec["LGHT"][1]):
            r = f[i * ug.LGHT_W:(i + 1) * ug.LGHT_W]
            pack["lights"].append(dict(type=int(r[0]), color=tuple(r[1:4]), intensity=r[4], range=r[5], spot=r[6],
                                       pos=(r[7], r[8], r[9]), quat=tuple(r[10:14]), shadows=int(r[14]), used=False))
    if "ENV " in sec:
        b = sec["ENV "][0]
        allw = struct.unpack("<%di" % ug.ENV_W, b)
        f = struct.unpack("<%df" % ug.ENV_W, b)
        pack["env"] = dict(ambient_mode=allw[0], color_space=allw[1], skybox=names[allw[2]] if 0 <= allw[2] < len(names) else None,
                           fog=bool(allw[3]), fog_mode=allw[4], fog_color=tuple(f[5:9]), fog_density=f[9], fog_start=f[10],
                           fog_end=f[11], ambient_intensity=f[12], ambient_sky=tuple(f[13:17]),
                           ambient_equator=tuple(f[17:21]), ambient_ground=tuple(f[21:25]),
                           reflection_intensity=f[25], reflection_bounces=allw[26], radiance_ambient=allw[27])
    if "PROF" in sec:
        try:
            pack["prof"] = json.loads(sec["PROF"][0].decode("utf-8"))
        except Exception:                                      # noqa: BLE001
            pack["prof"] = None
    for tag, key in (("CAPS", "capsules"), ("SPHR", "spheres"), ("RBOD", "rigidbodies"), ("JOIN", "joints")):
        if tag in sec:
            pack["physics"][key] = sec[tag][1]
    for b in part_bytes or ():
        ps = ug.validate_part(b, sec)
        pkind = struct.unpack_from("<4i", ps["PINF"][0], 0)[1] if "PINF" in ps else 0
        if pkind == ug.PART_TEXTURES:
            for g, _off, _ln in ug._part_slices(ps, "TSLC"):
                pack["part_textures"].add(g)
    return pack


def _close(a, b, tol):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return a == b


def _vec_close(a, b, tol):
    return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))


def _color_close(a, b, tol=0.02):
    return _vec_close(a or (0, 0, 0, 1), b or (0, 0, 0, 1), tol)


def _shader_stub(rec):
    """inventory material -> a shader-like object good enough for ug.albedo_candidates / emission_candidates / pick_color_prop."""
    props = []
    for t in rec.get("shader_textures", []) or []:
        props.append(types.SimpleNamespace(m_Name=t.get("name", ""), m_Description=t.get("description", ""), m_Type=4,
                                           m_DefTexture=types.SimpleNamespace(m_TexDim=2)))
    for c in rec.get("shader_colors", []) or []:
        props.append(types.SimpleNamespace(m_Name=c.get("name", ""), m_Description=c.get("description", ""), m_Type=0))
    return types.SimpleNamespace(m_ParsedForm=types.SimpleNamespace(m_Name=rec.get("shader", ""), m_PropInfo=types.SimpleNamespace(m_Props=props)))


def material_expectation(rec, profile=None, color_space=-1):
    """inventory material -> what the converter should carry (albedo / emission texture, colours, class, flags)."""
    texs = {t["property"]: t for t in rec.get("textures", []) or []}
    props = [(t["property"], "") for t in rec.get("textures", []) or []]
    stub = _shader_stub(rec)
    shader = rec.get("shader", "")
    name = rec.get("name", "")
    alb_prop = ug.pick_texture_prop(ug.albedo_candidates(stub, props, profile, name), props,
                                    lambda n: texs[n].get("type") == "Texture2D")
    alb = texs.get(alb_prop) if alb_prop else None
    emis_prop = ug.pick_texture_prop(ug.emission_candidates(stub, props, profile, name), props,
                                     lambda n: texs[n].get("type") == "Texture2D")
    emis_tex = texs.get(emis_prop) if emis_prop else None
    cols = {k: tuple(v) for k, v in (rec.get("colors") or {}).items()}
    floats = {k: float(v) for k, v in (rec.get("floats") or {}).items()}
    keywords = list(rec.get("keywords") or [])
    emis_col_nm = ug.pick_color_prop(stub, cols, "emission")
    emis_col = tuple(cols.get(emis_col_nm, (0.0, 0.0, 0.0, 1.0))[:3])
    emis_ok = emis_tex is not None and emis_tex.get("type") == "Texture2D"
    has_em = max(emis_col) > 0.01 or ("_EMISSION" in keywords and emis_ok)
    col_nm = ug.pick_color_prop(stub, cols, "albedo")
    color = tuple(cols.get(col_nm, (1.0, 1.0, 1.0, 1.0)))
    cls, flags = ug.classify(shader, floats, keywords, int(rec.get("render_queue", -1)), has_em, color_space)
    return dict(albedo_prop=alb_prop, albedo=alb["texture"] if alb else None, albedo_type=alb["type"] if alb else "None",
                albedo_filter=alb["filter"] if alb else -1, emission_prop=emis_prop,
                emission=emis_tex["texture"] if (has_em and emis_tex) else None, has_emission=has_em,
                color=color, color_prop=col_nm, emission_color=emis_col, emission_color_prop=emis_col_nm,
                cls=cls, cls_name=ug.CLASS_NAMES[cls] if 0 <= cls < len(ug.CLASS_NAMES) else str(cls),
                flags=flags, point=bool(flags & ug.F_POINT), gamma=bool(flags & ug.F_GAMMA))


def _under(path, prefixes):
    return any(path == x or path.startswith(x.rstrip("/") + "/") for x in (prefixes or ()))


def _node_for(pack, name, pos, mat_names=None, tol=1e-3):
    """pack NODE with the same name and world position (spec rule). Overlapping duplicates (two drawers at the same
    transform) are disambiguated by their material names so a swap is not reported as a texture mismatch."""
    cands = [n for n in pack["nodes"] if not n["used"] and n["name"] == name
             and all(abs(n["pos"][i] - pos[i]) <= tol for i in range(3))]
    if not cands:
        return None
    best = cands[0]
    if mat_names:
        def score(n):
            got = sorted(pack["mats"][i]["name"] for i in pack["nmat"][n["first_slot"]:n["first_slot"] + n["slots"]]
                         if 0 <= i < len(pack["mats"]))
            return sum((collections.Counter(got) & collections.Counter([m for m in mat_names if m])).values())
        best = max(cands, key=score)
    best["used"] = True
    return best


def _mat_diff(inv_rec, pack_mat, pack, profile, color_space, details):
    exp = material_expectation(inv_rec, profile, color_space)
    got_alb = _tex_name(pack, pack_mat["tex"])
    got_em = _tex_name(pack, pack_mat["emtex"])
    if (exp["albedo"] or None) != (got_alb or None):
        details.append(dict(property="albedo_texture", original=exp["albedo"], ours=got_alb))
    if (exp["emission"] or None) != (got_em or None):
        details.append(dict(property="emission_texture", original=exp["emission"], ours=got_em))
    if not _color_close(exp["color"], pack_mat["color"]):
        details.append(dict(property="color", original=list(exp["color"]), ours=list(pack_mat["color"])))
    if not _color_close(exp["emission_color"] + (1.0,), tuple(pack_mat["emis"]) + (1.0,), 0.02):
        details.append(dict(property="emission_color", original=list(exp["emission_color"]), ours=list(pack_mat["emis"])))
    got_cls = ug.CLASS_NAMES[pack_mat["cls"]] if 0 <= pack_mat["cls"] < len(ug.CLASS_NAMES) else str(pack_mat["cls"])
    if exp["cls_name"] != got_cls:
        details.append(dict(property="class", original=exp["cls_name"], ours=got_cls))
    if bool(exp["flags"] & ug.F_POINT) != bool(pack_mat["flags"] & ug.F_POINT):
        details.append(dict(property="point_filter", original=bool(exp["flags"] & ug.F_POINT), ours=bool(pack_mat["flags"] & ug.F_POINT)))
    if bool(exp["flags"] & ug.F_GAMMA) != bool(pack_mat["flags"] & ug.F_GAMMA):
        details.append(dict(property="gamma", original=bool(exp["flags"] & ug.F_GAMMA), ours=bool(pack_mat["flags"] & ug.F_GAMMA)))
    if pack_mat["tex"] >= 0 and (pack["texi"][pack_mat["tex"]]["flags"] & ug.TEXI_EXTERNAL) and pack_mat["tex"] not in pack["part_textures"]:
        details.append(dict(property="albedo_texture_data", original="external", ours="missing"))  # declared external but no part carries it
    if pack_mat["emtex"] >= 0 and (pack["texi"][pack_mat["emtex"]]["flags"] & ug.TEXI_EXTERNAL) and pack_mat["emtex"] not in pack["part_textures"]:
        details.append(dict(property="emission_texture_data", original="external", ours="missing"))
    return exp


def diff_inventory(inv, pack, profile=None, runtime=(), in_view_only=False):
    """inventory document + parsed pack -> {summary, totals, items}. Pure (unit tested with a PackBuilder pack)."""
    profile = profile or {}
    runtime = list(runtime or ())
    color_space = int(inv.get("player_color_space", (inv.get("environment") or {}).get("player_color_space", -1)))
    items = []
    cats = (("renderers", "renderer"), ("texts", "text"), ("lights", "light"), ("cameras", "camera"))

    def add(cat, kind, rec, status, details=None, reason=""):
        items.append(dict(category=cat, kind=kind, path=rec.get("path", ""), gameobject=rec.get("gameobject"),
                          status=status, details=details or [], reason=reason))

    for key, cat in cats:
        for rec in inv.get(key, []) or []:
            if in_view_only and not rec.get("in_view"):
                continue
            kind = rec.get("kind") or key
            path = rec.get("path", "")
            # ---- rules: what the converter intentionally drops ----
            if not rec.get("active_in_hierarchy", True):
                add(cat, kind, rec, "skipped_by_rule", reason="inactive in hierarchy")
                continue
            if rec.get("under_secondary_camera"):
                add(cat, kind, rec, "skipped_by_rule", reason="below a secondary camera (render texture / orthographic stage)")
                continue
            if _under(path, profile.get("inactive_at_start")):
                add(cat, kind, rec, "skipped_by_rule", reason="inactive at start (profile inactive_at_start)")
                continue
            if cat == "light" and _under(path, tuple(profile.get("skip_lights", ())) + tuple(profile.get("inactive_at_start", ()))):
                add(cat, kind, rec, "skipped_by_rule", reason="light skipped by profile (skip_lights / inactive_at_start)")
                continue
            if cat == "light" and not rec.get("enabled", True):
                add(cat, kind, rec, "skipped_by_rule", reason="light component disabled")
                continue
            if cat == "renderer" and not rec.get("enabled", True):
                add(cat, kind, rec, "skipped_by_rule", reason="renderer component disabled")
                continue
            if cat == "text" and not rec.get("enabled", True):
                add(cat, kind, rec, "skipped_by_rule", reason="text component disabled")
                continue
            if cat == "text" and rec.get("kind") in ("TextMeshProUGUI", "Text") and rec.get("top_canvas_mode") in (0, 1):
                add(cat, kind, rec, "skipped_by_rule", reason="screen-space UI text (top canvas %s)" % ("overlay" if rec.get("top_canvas_mode") == 0 else "camera"))
                continue
            if cat == "text":
                why = ug.text_hidden(profile, path, rec.get("text", ""))
                if why:
                    add(cat, kind, rec, "skipped_by_rule", reason="profile text filter (%s)" % why)
                    continue
            rt = next((r for r in runtime if path == r.get("prefix") or path.startswith(str(r.get("prefix", "")).rstrip("/") + "/")), None)
            if rt is not None:
                add(cat, kind, rec, "runtime", reason=str(rt.get("note", "")))
                continue
            # ---- match against the pack ----
            if cat == "renderer":
                # skinned renderers are baked into world space by the converter: their node sits at the origin with identity transform
                npos = (0.0, 0.0, 0.0) if rec.get("kind") == "SkinnedMeshRenderer" else rec.get("world_pos", (0, 0, 0))
                node = _node_for(pack, path.rsplit("/", 1)[-1], npos, [m.get("name") for m in (rec.get("materials") or [])])
                if node is None:
                    add(cat, kind, rec, "missing", reason="no NODE with this name and world position")
                    continue
                details = []
                got = [pack["mats"][i] for i in pack["nmat"][node["first_slot"]:node["first_slot"] + node["slots"]] if 0 <= i < len(pack["mats"])]
                exp_mats = rec.get("materials", []) or []
                if len(got) != len(exp_mats):
                    details.append(dict(property="material_slots", original=len(exp_mats), ours=len(got)))
                for j in range(min(len(got), len(exp_mats))):
                    _mat_diff(exp_mats[j], got[j], pack, profile, color_space, details)
                if details:
                    add(cat, kind, rec, "wrong", details=details)
                else:
                    add(cat, kind, rec, "OK", details=[], reason="node + material slots match")
            elif cat == "text":
                cand = [t for t in pack["texts"] if not t["used"] and t["path"] == path]
                if not cand:
                    add(cat, kind, rec, "missing", reason="no TEXT with this path")
                    continue
                t = cand[0]
                t["used"] = True
                details = []
                want_text = str(rec.get("text", "")).replace("\r\n", ug.NEWLINE).replace("\n", ug.NEWLINE).replace("\r", ug.NEWLINE)
                if t["text"] != want_text:
                    details.append(dict(property="text", original=rec.get("text", ""), ours=t["text"].replace(ug.NEWLINE, "\n")))
                if not _close(t["size"], rec.get("font_size", 0.0), 1e-3):
                    details.append(dict(property="font_size", original=rec.get("font_size"), ours=t["size"]))
                if not _color_close(t["color"], rec.get("color", (1, 1, 1, 1))):
                    details.append(dict(property="color", original=list(rec.get("color") or (1, 1, 1, 1)), ours=list(t["color"])))
                if int(t["align"]) != int(rec.get("alignment", 0)):
                    details.append(dict(property="alignment", original=rec.get("alignment"), ours=t["align"]))
                # TEXT stores the alignment anchor (inside the rect); it must lie within the rect's half diagonal (x world scale) of the node
                wp = rec.get("world_pos") or (0.0, 0.0, 0.0)
                rw, rh = (rec.get("rect") or (0.0, 0.0))[:2]
                sc = max(abs(v) for v in (rec.get("world_scale") or (1.0, 1.0, 1.0)))
                dist = math.sqrt(sum((float(t["pos"][k]) - float(wp[k])) ** 2 for k in range(3)))
                if dist > 0.5 * math.hypot(rw, rh) * sc + 1e-3:
                    details.append(dict(property="position", original=list(wp), ours=[round(float(v), 4) for v in t["pos"]]))
                if details:
                    add(cat, kind, rec, "wrong", details=details)
                else:
                    add(cat, kind, rec, "OK", reason="path + text fields match")
            elif cat == "light":
                typ = {0: 0, 1: 1, 2: 2}.get(int(rec.get("light_type", 2)), 2)
                cand = [l for l in pack["lights"] if not l["used"] and l["type"] == typ
                        and _vec_close(l["pos"], rec.get("world_pos", (0, 0, 0)), 1e-3)]
                if not cand:
                    add(cat, kind, rec, "missing", reason="no LGHT with this type and world position")
                    continue
                l = cand[0]
                l["used"] = True
                details = []
                if not _color_close(tuple(l["color"]) + (1.0,), tuple(rec.get("color") or (1, 1, 1, 1)), 0.02):
                    details.append(dict(property="color", original=list(rec.get("color") or (1, 1, 1, 1)), ours=list(l["color"])))
                if not _close(l["intensity"], rec.get("intensity", 1.0), 1e-3):
                    details.append(dict(property="intensity", original=rec.get("intensity"), ours=l["intensity"]))
                if not _close(l["range"], rec.get("range", 10.0), 1e-3):
                    details.append(dict(property="range", original=rec.get("range"), ours=l["range"]))
                if not _close(l["spot"], rec.get("spot_angle", 30.0), 1e-3):
                    details.append(dict(property="spot_angle", original=rec.get("spot_angle"), ours=l["spot"]))
                if int(l["shadows"]) != int(rec.get("shadows_type", 0)):
                    details.append(dict(property="shadows_type", original=rec.get("shadows_type"), ours=l["shadows"]))
                if details:
                    add(cat, kind, rec, "wrong", details=details)
                else:
                    add(cat, kind, rec, "OK", reason="type + position + light fields match")
            else:                                              # camera
                if not rec.get("enabled", True):
                    add(cat, kind, rec, "skipped_by_rule", reason="camera component disabled")
                    continue
                if rec.get("orthographic") or rec.get("target_texture"):
                    add(cat, kind, rec, "skipped_by_rule", reason="secondary camera (render texture / orthographic) - not the player view")
                    continue
                prof_cam = ((pack.get("prof") or {}).get("camera") or {})
                if prof_cam and prof_cam.get("name") == path.rsplit("/", 1)[-1]:
                    details = []
                    if not _vec_close(prof_cam.get("pos", (0, 0, 0)), rec.get("world_pos", (0, 0, 0)), 1e-2):
                        details.append(dict(property="camera_pos", original=list(rec.get("world_pos", ())), ours=prof_cam.get("pos")))
                    if not _close(prof_cam.get("fov", 0.0), rec.get("fov", 0.0), 1e-3):
                        details.append(dict(property="camera_fov", original=rec.get("fov"), ours=prof_cam.get("fov")))
                    add(cat, kind, rec, "wrong" if details else "OK", details=details,
                        reason="" if details else "PROF camera matches")
                else:
                    add(cat, kind, rec, "skipped_by_rule", reason="camera not carried (PROF only holds the player camera)")

    # environment: RenderSettings -> ENV
    env_inv = (inv.get("environment") or {}).get("render_settings")
    env_pack = pack.get("env")
    env_rec = dict(path="<environment>", gameobject=None)
    if env_inv is None:
        add("environment", "Environment", env_rec, "skipped_by_rule", reason="scene has no RenderSettings")
    elif env_pack is None:
        add("environment", "Environment", env_rec, "missing", reason="pack has no ENV section")
    else:
        details = []
        checks = (("ambient_mode", env_inv.get("ambient_mode"), env_pack.get("ambient_mode")),
                  ("color_space", inv.get("player_color_space"), env_pack.get("color_space")),
                  ("fog", bool(env_inv.get("fog")), bool(env_pack.get("fog"))),
                  ("fog_mode", env_inv.get("fog_mode"), env_pack.get("fog_mode")),
                  ("ambient_intensity", env_inv.get("ambient_intensity"), env_pack.get("ambient_intensity")),
                  ("fog_density", env_inv.get("fog_density"), env_pack.get("fog_density")),
                  ("fog_start", env_inv.get("fog_start"), env_pack.get("fog_start")),
                  ("fog_end", env_inv.get("fog_end"), env_pack.get("fog_end")))
        for prop, a, b in checks:
            if isinstance(a, float) or isinstance(b, float):
                if not _close(a, b, 1e-3):
                    details.append(dict(property=prop, original=a, ours=b))
            elif a != b:
                details.append(dict(property=prop, original=a, ours=b))
        for prop, pkey in (("ambient_sky_color", "ambient_sky"), ("ambient_equator_color", "ambient_equator"),
                           ("ambient_ground_color", "ambient_ground"), ("fog_color", "fog_color")):
            if not _color_close(tuple(env_inv.get(prop) or ()), tuple(env_pack.get(pkey) or ()), 0.02):
                details.append(dict(property=prop, original=env_inv.get(prop), ours=list(env_pack.get(pkey) or ())))
        sky_inv = (inv.get("environment") or {}).get("skybox_material")
        if (sky_inv or None) != (env_pack.get("skybox") or None):
            details.append(dict(property="skybox_material", original=sky_inv, ours=env_pack.get("skybox")))
        add("environment", "Environment", env_rec, "wrong" if details else "OK", details=details,
            reason="" if details else "ENV matches")

    # profile: PROF camera / spawn
    prof = pack.get("prof")
    prof_rec = dict(path="<profile>", gameobject=None)
    if not prof:
        add("profile", "PROF", prof_rec, "missing", reason="pack has no PROF section")
    else:
        details = []
        pc = prof.get("camera") or {}
        cams = inv.get("cameras") or []
        cam = next((c for c in cams if c.get("path", "").rsplit("/", 1)[-1] == pc.get("name")), None)
        if pc.get("name") and cam is None:
            details.append(dict(property="camera", original=pc.get("name"), ours=None))
        elif cam is not None:
            if not _vec_close(pc.get("pos", (0, 0, 0)), cam.get("world_pos", (0, 0, 0)), 1e-2):
                details.append(dict(property="camera_pos", original=list(cam.get("world_pos", ())), ours=pc.get("pos")))
            if not _close(pc.get("fov", 0.0), cam.get("fov", 0.0), 1e-3):
                details.append(dict(property="camera_fov", original=cam.get("fov"), ours=pc.get("fov")))
        spawn = prof.get("spawn") or {}
        node = spawn.get("node")
        if node:
            srec = next((r for r in (inv.get("renderers", []) + inv.get("texts", []) + inv.get("lights", [])) if r.get("path") == node), None)
            if srec is None and node == (inv.get("camera") or {}).get("path"):
                srec = dict(world_pos=(inv.get("camera") or {}).get("pos", (0.0, 0.0, 0.0)))
            if srec is not None:
                want = (srec["world_pos"][0], spawn.get("pos", [0, 0, 0])[1] if len(spawn.get("pos", [])) > 1 else 0.0, srec["world_pos"][2])
                if not _vec_close(spawn.get("pos", (0, 0, 0)), want, 1e-2):
                    details.append(dict(property="spawn_pos", original=list(want), ours=spawn.get("pos")))
        add("profile", "PROF", prof_rec, "wrong" if details else "OK", details=details,
            reason="" if details else "PROF camera / spawn match")

    summary = {}
    for it in items:
        s = summary.setdefault(it["kind"], {st: 0 for st in STATUSES})
        s[it["status"]] = s.get(it["status"], 0) + 1
    totals = {st: sum(s.get(st, 0) for s in summary.values()) for st in STATUSES}
    for s in summary.values():
        for st in STATUSES:
            s.setdefault(st, 0)
    return dict(summary=summary, totals=totals, items=items)


def _md_details(it):
    if it["details"]:
        return "; ".join("%s: %s -> %s" % (d["property"], d.get("original"), d.get("ours")) for d in it["details"])
    return it.get("reason", "")


def render_markdown(diff):
    lines = ["# Unity visual fidelity: inventory vs exported pack", ""]
    tot = diff.get("totals", {})
    lines += ["## Summary", "", "| kind | " + " | ".join(STATUSES) + " | total |",
              "|---|" + "---|" * (len(STATUSES) + 1)]
    for kind in sorted(diff.get("summary", {})):
        s = diff["summary"][kind]
        lines.append("| %s | %s | %d |" % (kind, " | ".join(str(s.get(st, 0)) for st in STATUSES), sum(s.get(st, 0) for st in STATUSES)))
    lines.append("| **total** | %s | %d |" % (" | ".join(str(tot.get(st, 0)) for st in STATUSES), sum(tot.values())))
    lines.append("")
    bykind = {}
    for it in diff.get("items", []):
        bykind.setdefault(it["kind"], []).append(it)
    for kind in sorted(bykind):
        lines += ["## %s" % kind, "", "| path | status | details |", "|---|---|---|"]
        for it in sorted(bykind[kind], key=lambda x: (x.get("path", ""), x.get("gameobject") or 0)):
            d = _md_details(it).replace("|", "\\|").replace("\n", " ")
            lines.append("| %s | %s | %s |" % (it.get("path", "").replace("|", "\\|"), it["status"], d))
        lines.append("")
    return "\n".join(lines) + "\n"


def _atomic_write(path, data):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(data)
    os.replace(tmp, path)


# ───────────────────────── CLI ─────────────────────────
def _profile(path):
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Visual-fidelity audit for the generic Unity converter (unitygame.py).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    inv = sub.add_parser("inventory", help="scene objects + camera frustum -> inventory JSON")
    inv.add_argument("--data", required=True, help="the game's *_Data folder (read-only)")
    inv.add_argument("--scene", default="level2", help="scene file name (level2)")
    inv.add_argument("--camera-node", default="CameraController/Slot", help="hierarchy path of the camera transform")
    inv.add_argument("--fov", type=float, default=60.0, help="vertical field of view in degrees")
    inv.add_argument("--aspect", type=float, default=16.0 / 9.0)
    inv.add_argument("--near", type=float, default=0.3)
    inv.add_argument("--far", type=float, default=100.0)
    inv.add_argument("--out", required=True)

    dif = sub.add_parser("diff", help="inventory vs exported pack -> JSON + Markdown")
    dif.add_argument("--inventory", required=True)
    dif.add_argument("--pack", required=True, help="main .gup")
    dif.add_argument("--parts", nargs="*", default=[], help="extra .gup packs (textures / audio)")
    dif.add_argument("--profile", default=None)
    dif.add_argument("--runtime", default=None, help="JSON list of {prefix, note} handled by the world code")
    dif.add_argument("--out-json", required=True)
    dif.add_argument("--out-md", required=True)
    dif.add_argument("--in-view-only", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "inventory":
        doc = inventory_scene(args.data, args.scene, args.camera_node, args.fov, args.aspect, args.near, args.far)
        _atomic_write(args.out, json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        print(json.dumps(doc["summary"], sort_keys=True))
        return 0
    with open(args.inventory, "r", encoding="utf-8") as fh:
        inventory = json.load(fh)
    with open(args.pack, "rb") as fh:
        main_bytes = fh.read()
    parts = []
    for p in args.parts or []:
        with open(p, "rb") as fh:
            parts.append(fh.read())
    runtime = []
    if args.runtime:
        with open(args.runtime, "r", encoding="utf-8") as fh:
            runtime = json.load(fh)
    pack = read_gup(main_bytes, parts)
    diff = diff_inventory(inventory, pack, _profile(args.profile), runtime, args.in_view_only)
    _atomic_write(args.out_json, json.dumps(diff, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    _atomic_write(args.out_md, render_markdown(diff))
    print(json.dumps(diff["totals"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
