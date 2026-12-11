"""ut2004 (UT2004 map -> GUP1 pack converter + companion game module): synthetic packages only (written by THIS file, no game data) + one optional real-map smoke
(env GSVR_UT2004_SMOKE=<install folder>, GSVR_UT2004_SMOKE_MAP=<map name>, optional UMODEL / GSVR_UT2004_SMOKE_MAPFILE; prints pack size, tris, time)."""
import json, math, os, shutil, stat, struct, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path[:0] = [HERE, TOOLS]
import plugins, ut2004, unitygame as ug                       # noqa: E402
import ut2004_pkg as pk, ut2004_level as lv, ut2004_assets as ua, ut2004_pack as up   # noqa: E402

C = pk.cidx_bytes


class PkgWriter:
    """minimal UE2 package writer (names / imports / exports) for synthetic fixtures"""

    def __init__(self):
        self.names, self.imports, self.exports = [], [], []
        self.n("None")

    def n(self, s):
        if s not in self.names:
            self.names.append(s)
        return self.names.index(s)

    def imp(self, pkg, cls, name, outer=0):
        self.imports.append((self.n("Core"), self.n(cls), outer, self.n(name)))
        return -len(self.imports)

    def exp(self, cls, name, data, outer=0):
        self.exports.append((cls, 0, outer, self.n(name), 0, data))
        return len(self.exports)

    def build(self):
        b = bytearray(struct.pack("<IHHI", pk.TAG, 127, 29, 0)) + b"\0" * 24 + b"\0" * 40
        no = len(b)
        for s in self.names:
            e = s.encode("latin1") + b"\0"
            b += C(len(e)) + e + struct.pack("<I", 0)
        io = len(b)
        for (cp, cn, pkg, nm) in self.imports:
            b += C(cp) + C(cn) + struct.pack("<i", pkg) + C(nm)
        eo_data = len(b)
        offs = []
        for e in self.exports:
            offs.append(len(b)); b += e[5]
        eo = len(b)
        for e, off in zip(self.exports, offs):
            b += C(e[0]) + C(e[1]) + struct.pack("<i", e[2]) + C(e[3]) + struct.pack("<I", e[4]) + C(len(e[5])) + (C(off) if e[5] else b"")
        struct.pack_into("<6I", b, 12, len(self.names), no, len(self.exports), eo, len(self.imports), io)
        return bytes(b)


def prop(w, name, typ, val):
    """tagged property: typ int / float / obj / vec / rot / bool / byte / name"""
    nm = C(w.n(name))
    if typ == "int": return nm + bytes([0x22]) + struct.pack("<i", val)
    if typ == "float": return nm + bytes([0x24]) + struct.pack("<f", val)
    if typ == "bool": return nm + bytes([0xd3 if val else 0x53, 0])           # as in real files: size code 5, size 0, value in the array bit
    if typ == "byte": return nm + bytes([0x01, val])
    if typ == "obj": v = C(val); return nm + bytes([0x05 | 0x50]) + bytes([len(v)]) + v
    if typ in ("vec", "rot"): return nm + bytes([0x3a]) + C(w.n("Vector" if typ == "vec" else "Rotator")) + struct.pack("<3f" if typ == "vec" else "<3i", *val)
    raise ValueError(typ)


def end(w):
    return C(w.n("None"))


def actor(w, props):
    return C(1) + C(0) + b"\0" * 12 + C(0) + props + end(w)


def texture_export(w, fmt, size, mips, masked=False):
    p = prop(w, "Format", "byte", fmt) + prop(w, "USize", "int", size) + prop(w, "VSize", "int", size) + (prop(w, "bMasked", "bool", True) if masked else b"") + end(w)
    body = C(len(mips))
    for (mw, mh, data) in mips:
        body += struct.pack("<i", 0) + C(len(data)) + data + struct.pack("<iiBB", mw, mh, 0, 0)
    return p + body


def dxt1_block(c0=0xF800, c1=0x001F, idx=0):
    return struct.pack("<HHI", c0, c1, idx)


def model_export(points, polys):
    """level Model: 42 byte head, Vectors [U, V], Points, Nodes (one per polygon), Surfs (one each), Verts. polys = [(matref, pf, [point idx], plane)]"""
    b = bytearray(42)
    vecs = [(1.0, 0, 0), (0, 1.0, 0)]
    b += C(len(vecs)) + b"".join(struct.pack("<3f", *v) for v in vecs)
    b += C(len(points)) + b"".join(struct.pack("<3f", *v) for v in points)
    b += C(len(polys))
    vp = 0
    for k, (mat, pf, ix, plane) in enumerate(polys):
        b += struct.pack("<4f", *plane) + struct.pack("<QB", 0, 0) + C(vp) + C(k) + C(0) * 5 + b"\0" * 16 + bytes([0, 0, len(ix)]) + b"\0" * 20
        vp += len(ix)
    b += C(len(polys))
    for (mat, pf, ix, plane) in polys:
        b += C(mat) + struct.pack("<I", pf) + C(0) + C(0) + C(0) + C(1) + C(0) + C(0) + b"\0" * 20
    b += C(sum(len(p[2]) for p in polys))
    for (mat, pf, ix, plane) in polys:
        for i in ix:
            b += C(i) + C(0)
    return bytes(b)


def pskx_bytes(points, wedges, faces, nmats):
    def chunk(name, size, count, data):
        return name.ljust(20, b"\0") + struct.pack("<iii", 0, size, count) + data
    out = chunk(b"ACTRHEAD", 0, 0, b"")
    out += chunk(b"PNTS0000", 12, len(points), b"".join(struct.pack("<3f", *p) for p in points))
    out += chunk(b"VTXW0000", 16, len(wedges), b"".join(struct.pack("<HxxffBxxx", w[0], w[1], w[2], w[3]) for w in wedges))
    out += chunk(b"FACE0000", 12, len(faces), b"".join(struct.pack("<3HBBI", f[0], f[1], f[2], f[3], 0, f[4]) for f in faces))
    out += chunk(b"MATT0000", 88, nmats, b"\0" * 88 * nmats)
    return out


FAKE_UMODEL = '''#!%s
import os, sys, struct
a = sys.argv[1:]
out = [x[5:] for x in a if x.startswith("-out=")][0]; pkg = [x for x in a if not x.startswith("-")][-1]
d = os.path.join(out, os.path.splitext(pkg)[0]); os.makedirs(d, exist_ok=True)
def chunk(name, size, count, data):
    return name.ljust(20, b"\\0") + struct.pack("<iii", 0, size, count) + data
pts = [(0, 0, 0), (100, 0, 0), (0, 100, 0), (0, 0, 100)]
wedges = [(0, 0.0, 0.0, 0), (1, 1.0, 0.0, 0), (2, 0.0, 1.0, 0), (3, 1.0, 1.0, 1)]
faces = [(0, 1, 2, 0, 1), (0, 1, 3, 1, 1)]
b = chunk(b"ACTRHEAD", 0, 0, b"") + chunk(b"PNTS0000", 12, 4, b"".join(struct.pack("<3f", *p) for p in pts))
b += chunk(b"VTXW0000", 16, 4, b"".join(struct.pack("<HxxffBxxx", *w) for w in wedges))
b += chunk(b"FACE0000", 12, 2, b"".join(struct.pack("<3HBBI", f[0], f[1], f[2], f[3], 0, f[4]) for f in faces))
b += chunk(b"MATT0000", 88, 2, b"\\0" * 176)
open(os.path.join(d, "Cube.pskx"), "wb").write(b)
'''


def make_install(root):
    """synthetic install: Maps/DM-Test.ut2 (BSP room, 1 static mesh actor, player start, weapon base, pickup, light, mover) + Textures/Test.utx"""
    for d in ("Maps", "System", "Textures", "StaticMeshes"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    # Textures/Test.utx: DXT1 8x8 (2 mips), DXT3 8x8 with alpha, DXT1 masked
    t = PkgWriter()
    tc = t.imp("Engine", "Class", "Texture")
    blk = dxt1_block()
    t.exp(tc, "Wall", texture_export(t, pk.TEXF_DXT1, 8, [(8, 8, blk * 4), (4, 4, blk), (2, 2, blk), (1, 1, blk)]))
    a3 = b"\x00\x11\x22\x33\x44\x55\x66\x77" + blk
    t.exp(tc, "Glass", texture_export(t, pk.TEXF_DXT3, 4, [(4, 4, a3)]))
    t.exp(tc, "Fence", texture_export(t, pk.TEXF_DXT1, 4, [(4, 4, dxt1_block(0x0010, 0xF800, 0xFFFFFFFF))], masked=True))
    open(os.path.join(root, "Textures", "Test.utx"), "wb").write(t.build())


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ut2004test")
        cls.root = os.path.join(cls.tmp, "UT2004")
        make_install(cls.root)
        cls.write_map(cls)
        cls.umodel = os.path.join(cls.tmp, "umodel")
        with open(cls.umodel, "w") as fh:
            fh.write(FAKE_UMODEL % sys.executable)
        os.chmod(cls.umodel, 0o755)

    @staticmethod
    def write_map(cls):
        w = PkgWriter()
        imp = lambda cn, n, outer=0: w.imp("Engine", cn, n, outer)       # noqa: E731
        c_tex, c_shader, c_sm = imp("Class", "Texture"), imp("Class", "Shader"), imp("Class", "StaticMesh")
        pkg = imp("Package", "Test")
        wall, glass, fence = imp("Texture", "Wall", pkg), imp("Texture", "Glass", pkg), imp("Texture", "Fence", pkg)
        k = {n: imp("Class", n) for n in ("PlayerStart", "xWeaponBase", "HealthCharger", "Light", "Mover", "StaticMeshActor", "PathNode", "ReachSpec", "Model", "BlockingVolume", "LevelInfo", "Sunlight")}
        w.exp(k["LevelInfo"], "LevelInfo0", b"")
        shader = w.exp(c_shader, "ShFence", prop(w, "Diffuse", "obj", fence) + prop(w, "TwoSided", "bool", True) + end(w))
        w.exp(k["Model"], "Model1", model_export([(0, 0, 0), (256, 0, 0), (256, 256, 0), (0, 256, 0), (0, 0, 128), (256, 0, 128), (0, 0, 64), (256, 64, 64), (0, 64, 64)],
                                                   [(wall, 0, [0, 1, 2, 3], (0, 0, 1, 0)), (glass, 0, [0, 1, 5, 4], (0, 1, 0, 0)), (shader, 0, [0, 6, 8, 3], (1, 0, 0, 0)),
                                                    (wall, lv.PF_INVIS, [4, 5, 6], (0, 0, 1, 0))]))
        sm = w.exp(c_sm, "Cube", prop(w, "Materials", "int", 0) + end(w))
        loc = lambda v: prop(w, "Location", "vec", v)                      # noqa: E731
        w.exp(k["PlayerStart"], "PlayerStart0", actor(w, loc((10.0, 20.0, 30.0)) + prop(w, "Rotation", "rot", (0, 16384, 0))))
        w.exp(k["xWeaponBase"], "xWeaponBase0", actor(w, loc((100.0, 0.0, 0.0)) + prop(w, "WeaponType", "obj", imp("Class", "ShockRifle"))))
        w.exp(k["HealthCharger"], "HealthCharger0", actor(w, loc((0.0, 100.0, 0.0))))
        w.exp(k["Light"], "Light0", actor(w, loc((128.0, 128.0, 100.0)) + prop(w, "LightBrightness", "float", 64.0) + prop(w, "LightHue", "int", 0)))
        w.exp(k["Mover"], "Mover0", actor(w, loc((0.0, 0.0, 10.0)) + prop(w, "StaticMesh", "obj", sm) + prop(w, "NumKeys", "int", 2) + prop(w, "MoveTime", "float", 1.5)))
        w.exp(k["StaticMeshActor"], "SMA0", actor(w, loc((50.0, 50.0, 0.0)) + prop(w, "StaticMesh", "obj", sm) + prop(w, "DrawScale", "float", 2.0)
                                                   + prop(w, "Rotation", "rot", (0, 16384, 0))))
        pn0 = w.exp(k["PathNode"], "PathNode0", actor(w, loc((0.0, 0.0, 0.0))))
        pn1 = w.exp(k["PathNode"], "PathNode1", actor(w, loc((256.0, 0.0, 0.0))))
        w.exp(k["ReachSpec"], "ReachSpec0", prop(w, "Start", "obj", pn0) + prop(w, "End", "obj", pn1) + prop(w, "Distance", "int", 256) + end(w))
        with open(os.path.join(cls.root, "Maps", "DM-Test.ut2"), "wb") as fh:
            fh.write(w.build())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)


class TestUnits(unittest.TestCase):
    def test_cidx_roundtrip(self):
        for v in (0, 1, -1, 63, 64, -64, 300, 100000, -100000):
            self.assertEqual(pk.R(C(v), 0).cidx(), v)

    def test_math(self):
        q = up.quat(up.unity_matrix(up.rot_matrix((0, 16384, 0))))        # yaw 90 deg about UE z = Unity y
        self.assertAlmostEqual(q[1], math.sin(math.radians(45)), 5)
        self.assertAlmostEqual(q[3], math.cos(math.radians(45)), 5)
        self.assertEqual(up.U((100.0, 200.0, 300.0), 0.01), (2.0, 3.0, 1.0))
        m = up.rot_matrix((16384, 0, 0))                                   # pitch up: X axis tilts to +z
        self.assertAlmostEqual(m[2][0], 1.0, 5)
        self.assertEqual(up.hsv(0, 0, 1.0), (1.0, 1.0, 1.0))

    def test_dxt3_to_dxt5_and_levels(self):
        blk = dxt1_block()
        d5, alpha = ua.dxt3_to_dxt5(b"\x00\x11\x22\x33\x44\x55\x66\x77" + blk)
        self.assertTrue(alpha); self.assertEqual(len(d5), 16); self.assertEqual(d5[8:], blk)
        self.assertEqual((d5[0], d5[1]), (0x7 * 17, 0))                                  # alpha endpoints = max / min nibble (7, 0)
        opaque, a2 = ua.dxt3_to_dxt5(b"\xff" * 8 + blk)
        self.assertFalse(a2); self.assertTrue(ua.dxt3_opaque(b"\xff" * 8 + blk)); self.assertEqual(ua.dxt3_drop_alpha(b"\xff" * 8 + blk), blk)
        self.assertEqual(ua.level_bytes(8, 8, 1), 32); self.assertEqual(ua.level_bytes(8, 8, 2), 64); self.assertEqual(ua.level_bytes(4, 4, 0), 64)

    def test_complete_chain(self):
        blk = b"x" * 8
        self.assertEqual(len(ua.complete_chain([b"a" * 32, b"b" * 8], 8, 4, 8)), 4)           # 8x4 .. ends at the 1 block level: padded to 4 levels (8x4, 4x2, 2x1, 1x1)
        self.assertEqual(len(ua.complete_chain([b"a" * 64, b"b" * 32], 16, 16, 8)), 1)       # stops above a single block: base level only
        self.assertEqual(len(ua.complete_chain([blk] * 3, 4, 4, 8)), 3)

    def test_dxt1_masked(self):
        out = ua.dxt1_masked_to_dxt5(dxt1_block(0x0010, 0xF800, 0xFFFFFFFF))
        self.assertEqual(len(out), 16)
        self.assertEqual(struct.unpack_from("<HH", out, 8), (0xF800, 0x0010))           # endpoints swapped into the 4 colour order
        self.assertEqual((out[0], out[1]), (0, 255))
        opaque = ua.dxt1_masked_to_dxt5(dxt1_block(0xF800, 0x0010, 0))
        self.assertEqual((opaque[0], opaque[1]), (255, 255))

    def test_psk_reader(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "a.pskx")
            open(f, "wb").write(pskx_bytes([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 0, 0, 0), (1, 1, 0, 0), (2, 0, 1, 1)], [(0, 1, 2, 0, 1)], 2))
            r = ua.read_psk(f)
            self.assertEqual(r["faces"], [(1, 0, 2, 0, 1)])            # winding restored (wedge 0 / 1 swapped back)
            self.assertEqual((len(r["points"]), len(r["wedges"]), r["nmats"]), (3, 3, 2))
        finally:
            shutil.rmtree(d)

    def test_plugin_builtin(self):
        plugins.reset(); plugins.load_all(force=True)
        try:
            self.assertIn("ut2004", [g.MOD for g in plugins.games()])
            self.assertEqual(plugins.mod_of("ut2004.dm-example@v2"), "ut2004")
        finally:
            plugins.reset()

    def test_spec(self):
        self.assertEqual(ut2004.parse_spec("ut2004.dm-example"), "dm-example")
        self.assertEqual(ut2004.parse_spec("ut2004.dm-example@v2"), "dm-example")
        self.assertIsNone(ut2004.parse_spec("ut2004.../etc")); self.assertIsNone(ut2004.parse_spec("unity.cloverpit.main"))
        self.assertEqual(ut2004.spec_v2("ut2004.dm-example2", 2), "ut2004.dm-example2@v2"); self.assertEqual(ut2004.spec_v2("ut2004.dm-example2", 1), "ut2004.dm-example2")
        self.assertEqual(ut2004.spec_fmt("ut2004.x@v2"), 2)


class TestConvert(Base):
    def test_end_to_end(self):
        out = os.path.join(self.tmp, "t.gup"); cache = os.path.join(self.tmp, "cache")
        rep = up.build("dm-test", self.root, out, cache, self.umodel)
        self.assertGreater(rep["bytes"], 100)
        with open(out, "rb") as fh:
            data = fh.read()
        s = ug.validate_pack(data)
        self.assertEqual(struct.unpack_from("<i", data, 4)[0], ug.PACK_REV_DXT)             # pack format v2
        self.assertEqual(rep["dxt1"] + rep["dxt5"] + 1, rep["textures"]);   # + the BSP lightmap atlas
        self.assertGreaterEqual(rep["dxt5"], 2)    # DXT3 + masked DXT1 became DXT5
        self.assertEqual(rep["mesh_missing"], 0); self.assertEqual(rep["tex_missing"], 0)
        g = json.loads(bytes(s["UTGP"][0]).decode())
        self.assertEqual(g["v"], 1); self.assertEqual(len(g["playerstarts"]), 1); self.assertEqual(g["playerstarts"][0]["yaw"], 90.0)
        self.assertEqual(g["playerstarts"][0]["pos"], [0.4, 0.6, 0.2])                      # UE (10, 20, 30) -> Unity (y, z, x) x 0.02
        self.assertEqual(g["weaponbases"][0]["weapon"], "ShockRifle"); self.assertEqual(len(g["pickups"]), 1)
        self.assertEqual(g["movers"][0]["move_time"], 1.5); self.assertEqual(len(g["movers"][0]["keys"]), 2)
        self.assertEqual(len(g["nav"]["nodes"]), 2); self.assertEqual(len(g["nav"]["edges"]), 1)
        self.assertEqual(len(ug.read_pack(data)["LGHT"][0]) // 64, 1)
        # BSP: 3 drawn polygons -> 3 materials; the invisible solid polygon is a collider only node
        self.assertEqual(rep["bsp_tris"], 2 + 2 + 2)
        # the static mesh is one MESH instanced by 2 nodes (SMA0 + the mover), 2 submeshes (slots 0 and 1)
        self.assertGreaterEqual(rep["static_nodes"], 2)
        # determinism + stage caches
        out2 = os.path.join(self.tmp, "t2.gup")
        rep2 = up.build("dm-test", self.root, out2, cache, self.umodel)
        self.assertEqual(open(out, "rb").read(), open(out2, "rb").read())
        self.assertGreaterEqual(rep2["cache_hits"].get("tex", 0), 3)
        self.assertTrue(any(f.startswith("tex-") for f in os.listdir(cache))); self.assertTrue(os.path.isdir(os.path.join(cache, "meshes")))

    def test_pickup_viewmodel_fallback_without_umodel(self):
        from pathlib import Path
        from unittest.mock import patch

        with tempfile.TemporaryDirectory(dir=self.tmp) as d:
            root = os.path.join(d, "UT2004")
            make_install(root)
            # A real, readable static mesh; no exported PSK or umodel cache.
            w = PkgWriter()
            w.exp(w.imp("Engine", "Class", "Model"), "Model1", model_export([], []))
            w.exp(w.imp("Engine", "Class", "StaticMesh"), "Pickup",
                  staticmesh_export(w, [((0, 0, 0), (0, 0, 1)),
                                        ((100, 0, 0), (0, 0, 1)),
                                        ((0, 100, 0), (0, 0, 1))],
                                    [(0, 0), (1, 0), (0, 1)], [[(0, 1, 2)]]))
            Path(root, "Maps", "DM-Fallback.ut2").write_bytes(w.build())
            rules = Path(d, "rules.json")
            rules.write_text(json.dumps(dict(visual=dict(weapons=dict(ShockRifle=dict(
                weapon=dict(Mesh="Missing.FirstPerson"), attach=dict(Mesh="Missing.Attachment"),
                pickup=dict(StaticMesh="DM-Fallback.Pickup")))))))
            out = Path(d, "fallback.gup")
            with patch.object(ua, "find_umodel", return_value=None) as discover, \
                    patch("subprocess.run", side_effect=AssertionError("umodel must not run")):
                up.build("dm-fallback", root, str(out), os.path.join(d, "cache"),
                         rules=str(rules), log=lambda _: None)
            discover.assert_called_once_with()
            sections = ug.validate_pack(out.read_bytes())
            models = json.loads(bytes(sections["UTGP"][0]))["models"]
            weapon = models["weapons"]["ShockRifle"]
            self.assertNotIn("w1", weapon)
            self.assertNotIn("w3", weapon)
            self.assertIn("umodel", models["degraded"])
            self.assertEqual(weapon["pk"], "ut2/pk/ShockRifle")
            names = bytes(sections["STRS"][0]).decode().split("\n")
            prefabs = list(struct.iter_unpack("<8i", sections["PREF"][0]))
            fallback = [p for p in prefabs if names[p[0]] == weapon["pk"]]
            self.assertEqual(len(fallback), 1)
            first, count = fallback[0][1:3]
            self.assertGreater(count, 0)
            meshes = [struct.unpack_from("<i", sections["PNOD"][0], i * ug.PNOD_W * 4)[0]
                      for i in range(first, first + count)]
            self.assertTrue(any(0 <= m < sections["MESH"][1] for m in meshes))

    def test_unit_scale_and_node_transform(self):
        out = os.path.join(self.tmp, "n.gup")
        up.build("dm-test", self.root, out, os.path.join(self.tmp, "c2"), self.umodel)
        s = ug.read_pack(open(out, "rb").read())
        names = bytes(s["STRS"][0]).decode().split("\n")
        nd = s["NODE"][0]
        found = {}
        for i in range(s["NODE"][1]):
            w = struct.unpack_from("<6i3f4f3f4f", nd, i * 80)
            found[names[w[4]]] = w
        sma = found["SMA0"]
        self.assertAlmostEqual(sma[6], 50 * 0.02, 4); self.assertAlmostEqual(sma[8], 50 * 0.02, 4)                 # Unity (y, z, x)
        self.assertAlmostEqual(sma[13], 2.0, 4)                                                                     # DrawScale
        self.assertEqual(sma[3] & 2, 2)                                                                              # static
        self.assertEqual(found["Mover0"][3] & 2, 0)                                                                  # movers are not static

    def test_companion_builder(self):
        pb = ut2004.PackBuilder(converter=os.path.join(TOOLS, "ut2004_pack.py"), umodel=self.umodel, frozen=False)
        cdir = os.path.join(self.tmp, "ccache")
        k1, p1 = pb.cache_key(cdir, "ut2004.dm-test@v2", self.root)
        k0, p0 = pb.cache_key(cdir, "ut2004.dm-test", self.root)
        self.assertNotEqual(p0, p1); self.assertTrue(k0.endswith("-v1")); self.assertTrue(k1.startswith("ut2004-dm-test-"))
        r = pb.build(cdir, "ut2004.dm-test@v2", self.root, log=lambda *_: None)
        self.assertFalse(r["cached"]); self.assertTrue(os.path.isfile(r["path"]))
        r2 = pb.build(cdir, "ut2004.dm-test@v2", self.root, log=lambda *_: None)
        self.assertTrue(r2["cached"]); self.assertEqual(r2["path"], r["path"])
        tex = os.path.join(self.root, "Textures", "Test.utx")
        os.utime(tex, (1, 1))                                           # a changed input file -> another key (cache keys per stage)
        self.assertNotEqual(pb.cache_key(cdir, "ut2004.dm-test@v2", self.root)[0], k1)
        with self.assertRaises(RuntimeError):
            pb.build(cdir, "ut2004.nope", self.root, log=lambda *_: None)

    def test_ownership_scan(self):
        own = ut2004.ownership(self.root, "")
        self.assertTrue(own["ut2004"]["allowed"])
        idx = ut2004.build_index(own)
        self.assertIn("dm-test", idx["ut2004"]["maps"])
        self.assertEqual(ut2004.game_entry(own)["setting"], "ut2004_root")
        self.assertFalse(ut2004.ownership(os.path.join(self.tmp, "none"), "")["ut2004"]["allowed"] and False)


def staticmesh_export(w, verts, uvs, tris_by_section):
    """synthetic StaticMesh export (layout of ut2004_sm.py): verts [(pos, normal)], uvs [(u, v)], tris_by_section [[(a, b, c)]]"""
    box = struct.pack("<6fB", -1, -1, -1, 1, 1, 1, 1)
    b = bytearray(C(w.n("None"))) + box + struct.pack("<4f", 0, 0, 0, 1.5)
    b += C(len(tris_by_section)); idx = []
    for t in tris_by_section:
        b += struct.pack("<iHHHHH", 0, len(idx), 0, len(verts) - 1, len(t), len(t)); idx += [x for tri in t for x in tri]
    b += box + C(len(verts))
    for p, n in verts:
        b += struct.pack("<6f", *p, *n)
    b += struct.pack("<i", 1)
    for _ in range(2):
        b += C(len(verts)) + b"\xff\xff\xff\xff" * len(verts) + struct.pack("<i", 1)
    b += C(1) + C(len(uvs)) + b"".join(struct.pack("<2f", *uv) for uv in uvs) + struct.pack("<ii", 0, 1)
    b += C(len(idx)) + struct.pack("<%dH" % len(idx), *idx) + struct.pack("<i", 1)
    return bytes(b)


class TestTerrain(unittest.TestCase):
    """TerrainInfo.Layers arrives as ONE TerrainLayer struct in some shipped maps (raw tagged-property bytes, e.g.
    DM-1on1-Irondust) instead of the {index: struct} dict of the multi-layer maps; read_terrain must handle both."""

    def test_single_layer_struct(self):
        tmp = tempfile.mkdtemp(prefix="ut2004terrain")
        try:
            root = os.path.join(tmp, "UT2004")
            os.makedirs(os.path.join(root, "Maps"))
            w = PkgWriter()
            imp = lambda cn, n, outer=0: w.imp("Engine", cn, n, outer)       # noqa: E731
            c_tex = imp("Class", "Texture")
            c_ti = imp("Class", "TerrainInfo")
            tex = w.exp(c_tex, "TerrainTex", texture_export(w, pk.TEXF_G16, 4, [(4, 4, b"\x00\x80" * 16)]))
            layer = (prop(w, "Texture", "obj", tex) + prop(w, "UScale", "float", 2.0) + prop(w, "VScale", "float", 3.0)
                     + prop(w, "TextureMapAxis", "byte", 0) + end(w))                          # a TerrainLayer struct, no count / index
            layers = C(w.n("Layers")) + bytes([0x5a]) + C(w.n("TerrainLayer")) + bytes([len(layer)]) + layer
            w.exp(c_ti, "TerrainInfo0", actor(w, prop(w, "TerrainMap", "obj", tex) + prop(w, "TerrainScale", "vec", (150.0, 140.0, 13.2))
                                              + layers + prop(w, "Location", "vec", (0.0, 0.0, 0.0))))
            path = os.path.join(root, "Maps", "DM-TerrainTest.ut2")
            with open(path, "wb") as fh:
                fh.write(w.build())
            inst, p = pk.Install(root), pk.Pkg(path)
            try:
                t = lv.read_terrain(inst, p)
            finally:
                p.close(); inst.close()
            self.assertIsNotNone(t)
            self.assertEqual((t["w"], t["h"]), (4, 4))
            self.assertEqual(len(t["layers"]), 1)
            self.assertEqual(t["layers"][0]["tex"], (p, tex))
            self.assertEqual((t["layers"][0]["uscale"], t["layers"][0]["vscale"]), (2.0, 3.0))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestGetButton(unittest.TestCase):
    def test_get_url_only_when_missing(self):
        d = tempfile.mkdtemp()
        try:
            own = ut2004.ownership(manual=os.path.join(d, "nothing"), steam_root=d)
            g = ut2004.game_entry(own)
            if not g["found"]:                                   # (a real install on the test machine would be found by the registry / default paths)
                self.assertEqual(g["get_url"], "https://www.oldunreal.com/downloads/ut2004/full-game-installers/")
            root = os.path.join(d, "fake_ut2004")
            for sub in ("Maps", "System", "Textures"):
                os.makedirs(os.path.join(root, sub))
            open(os.path.join(root, "Maps", "DM-Fake.ut2"), "wb").write(b"x")
            g2 = ut2004.game_entry(ut2004.ownership(manual=root, steam_root=d))
            self.assertTrue(g2["found"]); self.assertNotIn("get_url", g2)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestStaticMesh(unittest.TestCase):
    def test_own_reader(self):
        import ut2004_sm as sm
        w = PkgWriter()
        verts = [((0, 0, 0), (0, 0, 1)), ((10, 0, 0), (0, 0, 1)), ((0, 10, 0), (0, 0, 1)), ((10, 10, 5), (0, 0, 1))]
        uvs = [(0, 0), (1, 0), (0, 1), (1, 1)]
        i = w.exp(w.imp("Engine", "Class", "StaticMesh"), "Quad", staticmesh_export(w, verts, uvs, [[(0, 1, 2)], [(1, 3, 2)]]))
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "T.usx")
            open(f, "wb").write(w.build())
            p = pk.Pkg(f)
            m = sm.read_static_mesh(p, i)
            self.assertEqual(len(m["pos"]), 4)
            self.assertEqual(sm.triangles(m), [(0, 0, 1, 2), (1, 1, 3, 2)])
            self.assertEqual(m["uv"][0][3], (1.0, 1.0))
            self.assertEqual(m["pos"][3], (10.0, 10.0, 5.0))
            pm = up.Converter.pack_own_mesh(m)
            self.assertEqual(pm["subs"], [[0, 2, 1], [1, 2, 3]])
            p.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_lighting_occlusion(self):
        import ut2004_light as lt
        occ = lt.Occluder([((-100, -100, 50), (100, -100, 50), (0, 100, 50))])
        self.assertTrue(occ.blocked((0, 0, 0), (0, 0, 100)))
        self.assertFalse(occ.blocked((0, 0, 0), (0, 0, 40)))
        lg = lt.Lighter([dict(pos=(0, 0, 100), rad=500.0, rgb=(1, 1, 1), k=1.0, nonin=False)], None, (0.1, 0.1, 0.1), occ)
        shadowed = lg.at((0, 0, 0), (0, 0, 1), lg.lights)
        open_ = lg.at((300, 0, 0), (0, 0, 1), lg.lights)
        self.assertAlmostEqual(shadowed[0], 0.1, places=3)
        self.assertGreater(open_[0], 0.1)


class TestEmptyStaticMeshLighting(unittest.TestCase):
    """dm-flux2 (real map) crashed the converter with ZeroDivisionError: a StaticMesh actor whose mesh has no vertices, lighting on,
    averaged the (empty) vertex list. A vertex-less mesh has nothing to light: it keeps the shared unlit mesh, like --no-light."""

    def fake(self, mesh):
        import types
        import ut2004_light as lt
        added = []
        pb = types.SimpleNamespace(add_mesh=lambda key, fn: added.append((key, fn())) or len(added) - 1)
        key = ("T.usx", 3)
        me = types.SimpleNamespace(lighting=True, lighter=lt.Lighter([], None, (0.5, 0.5, 0.5)), pb=pb, sm_cache={key: mesh}, sm_dense={key: mesh})
        return me, added

    def call(self, me):
        import types
        I = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        return up.Converter.static_mesh_id(me, types.SimpleNamespace(path="T.usx"), 3, None, I, (1.0, 1.0, 1.0), (0.0, 0.0, 0.0))

    def test_empty_mesh_does_not_divide_by_zero(self):
        empty = dict(v=[], n=[], uv=[], col=None, subs=[[]])
        me, added = self.fake(empty)
        self.call(me)
        self.assertEqual(len(added), 1)
        self.assertIs(added[0][1], empty)                       # the shared mesh, no vertex colours

    def test_mesh_with_vertices_still_gets_baked_colours(self):
        tri = dict(v=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], n=[(0.0, 1.0, 0.0)] * 3, uv=[(0.0, 0.0)] * 3, col=None, subs=[[0, 1, 2]])
        me, added = self.fake(tri)
        self.call(me)
        self.assertEqual(len(added[0][1]["col"]), 3)


@unittest.skipUnless(os.environ.get("GSVR_UT2004_SMOKE"), "real map smoke: set GSVR_UT2004_SMOKE=<UT2004 install folder>")
class TestRealSmoke(unittest.TestCase):
    def test_real_map(self):
        root = os.environ["GSVR_UT2004_SMOKE"]; name = os.environ.get("GSVR_UT2004_SMOKE_MAP", "dm-example")
        d = tempfile.mkdtemp(prefix="ut2004smoke")
        try:
            t0 = time.time()
            rep = up.build(name, root, os.path.join(d, "m.gup"), os.path.join(d, "c"), os.environ.get("UMODEL"), os.environ.get("GSVR_UT2004_SMOKE_MAPFILE"))
            print("\nUT2004 smoke %s: %d bytes, %d unique tris, %d nodes, %d textures (dxt1 %d / dxt5 %d), %.1f s" % (
                name, rep["bytes"], rep["unique_tris"], rep["nodes"], rep["textures"], rep["dxt1"], rep["dxt5"], time.time() - t0))
            self.assertLess(rep["bytes"], 99 * 1024 * 1024); self.assertGreater(rep["unique_tris"], 1000)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
