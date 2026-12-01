"""unitygame (generic Unity game -> GUP1 pack converter): pure helpers + an end-to-end export of a tiny synthetic Unity-like scene that THIS FILE
generates (a fake UnityPy object model: no game data, no UnityPy needed) + the companion route of models=unity.<game>.<scene> (in-process companion,
same fixture). The real-install test runs only with CLOVERPIT_DATA=<.../CloverPit_Data>.

  cd companion && python3 -I -m unittest discover -p "test_unitygame.py"
"""
import hashlib
import io
import json
import math
import os
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug  # noqa: E402


# ───────────────────────── synthetic Unity-like object model (what export_scene reads) ─────────────────────────
class V3:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class Q4:
    def __init__(self, x, y, z, w):
        self.x, self.y, self.z, self.w = x, y, z, w


class Col:
    def __init__(self, r, g, b, a):
        self.r, self.g, self.b, self.a = r, g, b, a


class Pt:
    """PPtr: file_id 0 = same file, 1 = external 'sharedassets0.assets' (resolved by deref against the fake env)."""
    def __init__(self, env, path_id, file_id=0):
        self.env, self.path_id, self.file_id = env, path_id, file_id

    def deref(self):
        return self.env.by_file[("sharedassets0.assets" if self.file_id else self.env.name, self.path_id)]

    def read(self):
        return self.deref().read()


class Obj:
    def __init__(self, env, file, path_id, tname, data):
        self.type = types.SimpleNamespace(name=tname)
        self.path_id, self._d = path_id, data
        self.assets_file = types.SimpleNamespace(name=file, unity_version="2022.3.0f1", externals=[types.SimpleNamespace(path="sharedassets0.assets")])

    def read(self, **kw):
        return types.SimpleNamespace(**self._d)

    def read_typetree(self, nodes=None):
        return self._d["tree"]

    def peek_name(self):
        return self._d.get("m_Name", "")


class Env:
    def __init__(self, name):
        self.name, self.objects, self.by_file, self.assets = name, [], {}, []

    def add(self, file, pid, tname, **d):
        o = Obj(self, file, pid, tname, d)
        self.objects.append(o)
        self.by_file[(file, pid)] = o
        return o


class V2:
    def __init__(self, x, y):
        self.x, self.y = x, y


class V4:
    def __init__(self, x, y, z, w):
        self.x, self.y, self.z, self.w = x, y, z, w


def add_extras(env, f):
    """PACK_REV 2 content: a lightmapped quad (custom mesh with UV1, scene LightmapSettings with one lightmap) and four texts: a UGUI-TMP on a world canvas
    (rect 2 x 1, pivot (0, .5), centre/middle -> anchor at local (1, 0)), a 3D TMP, a TMP on a screen-space overlay canvas (skipped), a legacy UI.Text."""
    go = lambda pid, name: env.add(f, pid, "GameObject", m_Name=name, m_IsActive=True)                  # noqa: E731
    go(6, "bakedquad")
    env.add(f, 106, "Transform", m_GameObject=Pt(env, 6), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 0, 2), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    env.add(f, 601, "Mesh", m_Name="BakedQuad")
    env.add(f, 209, "MeshFilter", m_GameObject=Pt(env, 6), m_Mesh=Pt(env, 601))
    env.add(f, 210, "MeshRenderer", m_GameObject=Pt(env, 6), m_Enabled=True, m_Materials=[Pt(env, 301)], m_StaticBatchInfo=types.SimpleNamespace(subMeshCount=0),
            m_LightmapIndex=0, m_LightmapTilingOffset=V4(0.5, 0.5, 0.25, 0.75))
    env.add(f, 502, "Texture2D", m_Name="Lightmap-0_comp_light")
    env.add(f, 503, "LightmapSettings", m_Lightmaps=[types.SimpleNamespace(m_Lightmap=Pt(env, 502), m_DirLightmap=Pt(env, 0), m_ShadowMask=Pt(env, 0))])
    env.add(f, 701, "MonoScript", m_ClassName="TextMeshProUGUI", m_Namespace="TMPro", m_AssemblyName="Unity.TextMeshPro")
    env.add(f, 702, "MonoScript", m_ClassName="TextMeshPro", m_Namespace="TMPro", m_AssemblyName="Unity.TextMeshPro")
    env.add(f, 703, "MonoScript", m_ClassName="Text", m_Namespace="UnityEngine.UI", m_AssemblyName="UnityEngine.UI")
    env.add(f, 704, "MonoScript", m_ClassName="SomethingElse", m_Namespace="", m_AssemblyName="Assembly-CSharp")

    def rect(pid, g, father, p, s, sd, pv=(0.5, 0.5), amin=(0.5, 0.5), amax=(0.5, 0.5)):
        env.add(f, pid, "RectTransform", m_GameObject=Pt(env, g), m_Father=Pt(env, father), m_LocalPosition=V3(*p), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(*s),
                m_SizeDelta=V2(*sd), m_Pivot=V2(*pv), m_AnchorMin=V2(*amin), m_AnchorMax=V2(*amax))

    def mono(pid, g, script, **tree):
        env.add(f, pid, "MonoBehaviour", m_GameObject=Pt(env, g), m_Enabled=True, m_Script=Pt(env, script), m_Name="", tree=tree)
    go(10, "Canvas"); rect(110, 10, 0, (0, 3, 0), (0.5, 0.5, 0.5), (4, 2))
    env.add(f, 220, "Canvas", m_GameObject=Pt(env, 10), m_RenderMode=2)
    go(11, "label"); rect(111, 11, 110, (1, 0, 0), (1, 1, 1), (2, 1), pv=(0, 0.5))
    mono(710, 11, 701, m_text="Hello\nworld", m_fontSize=0.5, m_fontColor=dict(r=1.0, g=0.5, b=0.0, a=1.0), m_HorizontalAlignment=2, m_VerticalAlignment=512,
         m_TextWrappingMode=1, m_enableAutoSizing=0, m_fontStyle=1, m_fontAsset=dict(m_FileID=0, m_PathID=900))
    go(12, "sign")
    env.add(f, 112, "Transform", m_GameObject=Pt(env, 12), m_Father=Pt(env, 0), m_LocalPosition=V3(5, 1, 0), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    mono(712, 12, 702, m_text="3D", m_fontSize=4.0, m_fontColor=dict(r=0.0, g=1.0, b=0.0, a=1.0), m_HorizontalAlignment=1, m_VerticalAlignment=256, m_TextWrappingMode=0,
         m_enableAutoSizing=0, m_fontStyle=0)
    go(13, "HudCanvas"); rect(113, 13, 0, (0, 0, 0), (1, 1, 1), (0, 0))
    env.add(f, 221, "Canvas", m_GameObject=Pt(env, 13), m_RenderMode=0)
    go(14, "hudtext"); rect(114, 14, 113, (0, 0, 0), (1, 1, 1), (100, 20))
    mono(714, 14, 701, m_text="FPS", m_fontSize=20.0, m_fontColor=dict(r=1.0, g=1.0, b=1.0, a=1.0), m_HorizontalAlignment=1, m_VerticalAlignment=256)
    go(15, "legacy"); rect(115, 15, 110, (0, -1, 0), (1, 1, 1), (3, 1))
    mono(715, 15, 703, m_Text="Old", m_Color=dict(r=0.0, g=0.0, b=1.0, a=1.0), m_FontData=dict(m_FontSize=2, m_Alignment=8, m_FontStyle=0))
    go(16, "logic")
    env.add(f, 116, "Transform", m_GameObject=Pt(env, 16), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 0, 0), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    mono(716, 16, 704)


def build_world(scene="level0", extras=True):
    """root (pos 10,0,0, scale 2) > child (pos 0,1,0, rot 90 deg about y) with a cube MeshFilter + MeshRenderer; a second renderer sharing the SAME mesh and
    material (instancing); one INACTIVE object; a box collider; a light. Two materials: lit Standard + a cut-out one. A texture on the first."""
    env = Env(scene)
    env.assets = [types.SimpleNamespace(externals=[types.SimpleNamespace(path="Library/unity default resources")])]
    f = scene
    h = math.sqrt(0.5)

    def go(pid, name, active=True):
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=active)

    def tf(pid, g, father, p, q, s):
        env.add(f, pid, "Transform", m_GameObject=Pt(env, g), m_Father=Pt(env, father), m_LocalPosition=V3(*p), m_LocalRotation=Q4(*q), m_LocalScale=V3(*s))

    go(1, "root"); tf(101, 1, 0, (10, 0, 0), (0, 0, 0, 1), (2, 2, 2))
    go(2, "child"); tf(102, 2, 101, (0, 1, 0), (0, h, 0, h), (1, 1, 1))
    go(3, "other"); tf(103, 3, 0, (0, 0, 5), (0, 0, 0, 1), (1, 1, 1))
    go(4, "hidden", active=False); tf(104, 4, 0, (7, 7, 7), (0, 0, 0, 1), (1, 1, 1))
    go(5, "sun"); tf(105, 5, 0, (0, 9, 0), (0, 0, 0, 1), (1, 1, 1))
    cube = Pt(env, 10202, 1)                                    # Unity built-in cube (file 1 = unity default resources in the real thing)
    env.by_file[("sharedassets0.assets", 10202)] = Obj(env, "sharedassets0.assets", 10202, "Mesh", dict(m_Name="Cube"))
    for g, mf, mr in ((2, 201, 202), (3, 203, 204), (4, 205, 206)):
        env.add(f, mf, "MeshFilter", m_GameObject=Pt(env, g), m_Mesh=cube)
        env.add(f, mr, "MeshRenderer", m_GameObject=Pt(env, g), m_Enabled=True, m_Materials=[Pt(env, 301 if g != 3 else 302)], m_StaticBatchInfo=types.SimpleNamespace(subMeshCount=0))
    env.add(f, 207, "BoxCollider", m_GameObject=Pt(env, 3), m_Enabled=True, m_IsTrigger=False, m_Center=V3(0, 0.5, 0), m_Size=V3(1, 2, 1))
    env.add(f, 208, "Light", m_GameObject=Pt(env, 5), m_Enabled=True, m_Type=1, m_Color=Col(1, 0.5, 0.25, 1), m_Intensity=2.0, m_Range=10.0, m_SpotAngle=30.0,
            m_Shadows=types.SimpleNamespace(m_Type=2))
    shader = lambda n: Pt(env, n)                               # noqa: E731
    env.add(f, 401, "Shader", m_Name="Standard", m_ParsedForm=None)
    env.add(f, 402, "Shader", m_Name="Legacy Shaders/Transparent/Cutout/Diffuse", m_ParsedForm=None)
    tex = types.SimpleNamespace(m_Texture=Pt(env, 501), m_Scale=types.SimpleNamespace(x=2.0, y=3.0), m_Offset=types.SimpleNamespace(x=0.5, y=0.25))
    sp = lambda tx: types.SimpleNamespace(m_Floats=[("_Cutoff", 0.4)], m_Colors=[("_Color", Col(0.5, 0.5, 0.5, 1.0)), ("_EmissionColor", Col(0, 0, 0, 1))],  # noqa: E731
                                         m_TexEnvs=tx)
    env.add(f, 301, "Material", m_Name="Wall", m_Shader=shader(401), m_SavedProperties=sp([("_MainTex", tex)]), m_CustomRenderQueue=-1, m_ShaderKeywords="")
    env.add(f, 302, "Material", m_Name="Leaf", m_Shader=shader(402), m_SavedProperties=sp([]), m_CustomRenderQueue=-1, m_ShaderKeywords="")
    env.add(f, 501, "Texture2D", m_Name="WallTex")
    if extras:
        add_extras(env, f)
    return env


class FakeUnityPy:
    def __init__(self, world, data_dir):
        self.world, self.data_dir = world, data_dir
        self.loaded = []

    def load(self, path):
        self.loaded.append(path)
        n = os.path.basename(path)
        if n == "level0":
            return self.world
        e = Env(n)
        if n == "sharedassets0.assets":
            e.add(n, 1, "AudioClip", m_Name="beep", m_Length=0.5)
            e.add(n, 2, "AudioClip", m_Name="longloop", m_Length=60.0)
        return e


def fake_decode_texture(tex_obj, cap, flags_default=0, with_mips=True):
    return dict(w=4, h=2, mips=1, flags=1 | flags_default, data=bytes(range(32)))


def fake_decode_audio(clip, rate_cap):
    return dict(rate=22050, pcm=struct.pack("<4f", 0.0, 0.25, -0.5, 1.0))


def fake_mesh_from_unity(mesh_obj):
    """a unit quad with UV0 and a lightmap UV1 (half size)."""
    return dict(v=[(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], n=[(0, 0, -1)] * 4, uv=[(0, 0), (1, 0), (1, 1), (0, 1)], col=None, subs=[[0, 1, 2, 0, 2, 3]],
                uv1=[(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)])


def fake_decode_lightmap(tex_obj, cap, encoding="auto"):
    return dict(w=2, h=2, mips=1, flags=2 | ug.TEXI_LIGHTMAP, data=bytes(range(16)), range=2.5, encoding="rgbm")


def fake_font_atlas(o, tree, gen, cap, pb, rep):
    """what _font_atlas does with a real TMP_FontAsset: one FONT record + its atlas texture. Only the UGUI text asks for a font (m_fontAsset is set)."""
    if not tree.get("font_ptr"):
        return -1
    return pb.add_font(("font", 900), lambda: dict(tex=pb.add_texture(("font", 900), lambda: dict(w=2, h=2, mips=1, flags=0, data=bytes(16), name=pb.name("Atlas"))),
                                                   w=2, h=2, point=32, padding=5, name=pb.name("FontA"), flags=1))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for n in ("level0", "sharedassets0.assets", "globalgamemanagers", "sharedassets0.assets.resS"):
            with open(os.path.join(self.dir, n), "wb") as f:
                f.write(n.encode())
        self.fake = FakeUnityPy(build_world(), self.dir)
        self.saved = (ug._unitypy, ug._decode_texture, ug._decode_audio, ug.scene_names, ug._mesh_from_unity, ug._decode_lightmap, ug._text_generator, ug._mono_typetree,
                      ug._font_atlas)
        ug._unitypy = lambda: self.fake
        ug._mesh_from_unity = fake_mesh_from_unity
        ug._decode_lightmap = fake_decode_lightmap
        ug._text_generator = lambda d, v: object()
        ug._mono_typetree = lambda o, g, asm, ns, cls: o._d["tree"]
        ug._font_atlas = fake_font_atlas
        ug._decode_texture = fake_decode_texture
        ug._decode_audio = fake_decode_audio
        ug.scene_names = lambda d: ["TinyScene"]
        self.addCleanup(self._restore)

    def _restore(self):
        (ug._unitypy, ug._decode_texture, ug._decode_audio, ug.scene_names, ug._mesh_from_unity, ug._decode_lightmap, ug._text_generator, ug._mono_typetree,
         ug._font_atlas) = self.saved
        self.tmp.cleanup()


class TestMath(unittest.TestCase):
    def test_trs_decompose_roundtrip(self):
        h = math.sqrt(0.5)
        m = ug.mat_trs((1, 2, 3), (0, h, 0, h), (2, 3, 4))
        p, q, s = ug.mat_decompose(m)
        self.assertEqual(tuple(round(x, 5) for x in p), (1, 2, 3))
        self.assertEqual(tuple(round(x, 5) for x in s), (2, 3, 4))
        self.assertAlmostEqual(abs(q[1]), h, 5)
        self.assertGreaterEqual(q[3], 0)

    def test_mirrored_scale_negative_x(self):
        m = ug.mat_trs((0, 0, 0), (0, 0, 0, 1), (-1, 1, 1))
        _, q, s = ug.mat_decompose(m)
        self.assertLess(s[0], 0)
        self.assertAlmostEqual(q[3], 1.0, 5)

    def test_hierarchy_multiply(self):
        a = ug.mat_trs((10, 0, 0), (0, 0, 0, 1), (2, 2, 2))
        b = ug.mat_trs((0, 1, 0), (0, 0, 0, 1), (1, 1, 1))
        self.assertEqual(ug.mat_apply(ug.mat_mul(a, b), (0, 0, 0)), (10, 2, 0))


class TestClassify(unittest.TestCase):
    def test_table(self):
        c = ug.classify
        self.assertEqual(c("Standard")[0], ug.CLASS_LIT)
        self.assertEqual(c("Standard", {"_Mode": 1})[0], ug.CLASS_CUTOUT)
        self.assertEqual(c("Standard", {"_Mode": 3})[0], ug.CLASS_TRANSPARENT)
        self.assertEqual(c("Standard", {}, (), -1, True)[0], ug.CLASS_EMISSIVE)
        self.assertEqual(c("Universal Render Pipeline/Lit", {"_Surface": 1})[0], ug.CLASS_TRANSPARENT)
        self.assertEqual(c("Universal Render Pipeline/Lit", {"_AlphaClip": 1})[0], ug.CLASS_CUTOUT)
        self.assertEqual(c("Unlit/Color")[0], ug.CLASS_UNLIT)
        self.assertEqual(c("ProBuilder/UnlitVertexColor")[0], ug.CLASS_UNLIT)
        self.assertEqual(c("TextMeshPro/Distance Field")[0], ug.CLASS_SKIP)
        self.assertEqual(c("Legacy Shaders/Transparent/Cutout/Diffuse")[0], ug.CLASS_CUTOUT)
        self.assertEqual(c("Particles/Standard Unlit")[0], ug.CLASS_TRANSPARENT)
        self.assertEqual(c("Custom/Whatever", {}, (), 3000)[0], ug.CLASS_TRANSPARENT)
        self.assertEqual(c("Custom/Whatever")[0], ug.CLASS_LIT)
        cls, fl = c("PSXEffects/PS1Shader", {"_Cull": 0})
        self.assertEqual(cls, ug.CLASS_LIT)
        self.assertEqual(fl, ug.F_POINT | ug.F_DOUBLE)
        self.assertTrue(c("Mobile/Particles/Additive")[1] & ug.F_ADDITIVE)

    def test_deterministic(self):
        self.assertEqual(ug.classify("Standard", {"_Mode": 1, "_Cull": 0}), ug.classify("Standard", {"_Cull": 0, "_Mode": 1}))


class TestPrimitives(unittest.TestCase):
    def test_all_valid_and_wound_outward(self):
        for k in ("Cube", "Quad", "Plane", "Sphere", "Capsule", "Cylinder"):
            m = ug.primitive_mesh(k)
            nv = len(m["v"])
            self.assertEqual(len(m["n"]), nv)
            self.assertEqual(len(m["uv"]), nv)
            tris = m["subs"][0]
            self.assertEqual(len(tris) % 3, 0)
            self.assertTrue(all(0 <= t < nv for t in tris), k)
            for i in range(0, len(tris), 3):                    # winding agrees with the normals (cross(e1, e2) . n >= 0)
                a, b, c = tris[i:i + 3]
                e1 = [m["v"][b][j] - m["v"][a][j] for j in range(3)]
                e2 = [m["v"][c][j] - m["v"][a][j] for j in range(3)]
                cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
                nn = [m["n"][a][j] + m["n"][b][j] + m["n"][c][j] for j in range(3)]
                self.assertGreaterEqual(sum(cr[j] * nn[j] for j in range(3)), -1e-9, k)
        self.assertEqual(len(ug.primitive_mesh("Cube")["v"]), 24)
        self.assertIsNone(ug.primitive_mesh("Nope"))


class TestPackFormat(unittest.TestCase):
    def test_roundtrip_and_header_mutants(self):
        b = ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)])
        s = ug.read_pack(b)
        self.assertEqual(s["AAAA"], (b"abc", 3))
        self.assertEqual(ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)]), b)         # deterministic
        for bad in (b[:10], b"GSN1" + b[4:], b[:4] + struct.pack("<i", 3) + b[8:], b[:4] + struct.pack("<i", 0) + b[8:], b[:12] + struct.pack("<i", 0) + b[16:],
                    b[:16] + struct.pack("<i", 40) + b[20:], b[:36] + struct.pack("<i", 4) + b[40:], b[:36] + struct.pack("<i", 9999) + b[40:]):
            with self.assertRaises(ug.UnityGameError):
                ug.read_pack(bad)

    def test_pack_cap(self):
        old = ug.MAX_PACK
        ug.MAX_PACK = 100
        try:
            with self.assertRaises(ug.UnityGameError):
                ug.write_pack([("AAAA", b"x" * 200, 200)])
        finally:
            ug.MAX_PACK = old

    def test_tex_bytes(self):
        self.assertEqual(ug.tex_bytes(4, 2, 1), 32)
        self.assertEqual(ug.tex_bytes(4, 4, 3), (16 + 4 + 1) * 4)

    def test_spec(self):
        self.assertEqual(ug.parse_spec("unity.cloverpit.main"), ("cloverpit", "main"))
        self.assertEqual(ug.parse_spec("unity.lethal_company.level2"), ("lethal_company", "level2"))
        for bad in ("unity.x", "unity..main", "unity.a.main/../x", "nfsu2.car.x", "unity.Aa.main", "", None):
            self.assertIsNone(ug.parse_spec(bad))


class TestInstall(Fixture):
    def test_detect(self):
        parent = tempfile.mkdtemp()
        data = os.path.join(parent, "Tiny_Data")
        os.makedirs(os.path.join(data, "Managed"))
        for n in ("globalgamemanagers", os.path.join("Managed", "Assembly-CSharp.dll")):
            with open(os.path.join(data, n), "wb") as f:
                f.write(b"x")
        self.assertTrue(ug.is_data_dir(data))
        self.assertEqual(ug.find_data_dir(parent), data)
        self.assertEqual(ug.find_data_dir(data), data)
        self.assertIsNone(ug.find_data_dir(os.path.join(parent, "nope")))
        d = ug.describe(data)
        self.assertEqual(d["backend"], "mono")
        os.makedirs(os.path.join(data, "il2cpp_data"))
        self.assertEqual(ug.describe(data)["backend"], "il2cpp")


class TestExport(Fixture):
    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def test_scene_export(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        idx = json.loads(s["INDX"][0])
        self.assertEqual(idx["counts"]["nodes"], 3)             # child + other + bakedquad; "hidden" inactive, "root" has no renderer
        self.assertEqual(rep["skipped_inactive"], 1)
        self.assertEqual(idx["counts"]["meshes"], 2)            # child + other share the one built-in cube; the baked quad has its own mesh
        self.assertEqual(idx["counts"]["materials"], 2)
        self.assertEqual(idx["counts"]["textures"], 3)          # wall texture + lightmap + font atlas
        self.assertEqual(idx["counts"]["boxes"], 1)
        self.assertEqual(idx["counts"]["lights"], 1)
        self.assertEqual(idx["scene_name"], "TinyScene")
        self.assertEqual(idx["counts"]["audio"], 1)             # "longloop" (60 s) is over the clip cap
        nodes = struct.unpack("<%df" % (3 * ug.NODE_W), s["NODE"][0])
        iw = struct.unpack("<%di" % (3 * ug.NODE_W), s["NODE"][0])
        names = s["STRS"][0].decode().split("\n")
        by = {names[iw[i * ug.NODE_W + 4]]: i for i in range(2)}
        c = by["child"] * ug.NODE_W
        self.assertEqual(tuple(round(x, 4) for x in nodes[c + 6:c + 9]), (10.0, 2.0, 0.0))     # root (10,0,0) x2 scale: child at (0,1,0) -> (10, 2, 0)
        self.assertEqual(tuple(round(x, 4) for x in nodes[c + 13:c + 16]), (2.0, 2.0, 2.0))
        self.assertAlmostEqual(abs(nodes[c + 10]), math.sqrt(0.5), 4)                           # quaternion y of the 90 degree turn
        mats = struct.unpack("<%di" % (2 * ug.MAT_W), s["MATS"][0])
        fm = struct.unpack("<%df" % (2 * ug.MAT_W), s["MATS"][0])
        self.assertEqual({mats[2], mats[ug.MAT_W + 2]}, {ug.CLASS_LIT, ug.CLASS_CUTOUT})
        wall = 0 if mats[2] == ug.CLASS_LIT else 1
        self.assertEqual(mats[wall * ug.MAT_W], 0)                                              # texture index 0
        self.assertEqual(tuple(round(x, 3) for x in fm[wall * ug.MAT_W + 12:wall * ug.MAT_W + 16]), (2.0, 3.0, 0.5, 0.25))
        self.assertAlmostEqual(fm[wall * ug.MAT_W + 11], 0.4, 5)
        light = struct.unpack("<16f", s["LGHT"][0])
        self.assertEqual(light[0], 1.0)
        self.assertAlmostEqual(light[1:4][1], 0.5, 5)

    def test_tiny_pack_for_udon_rules(self):
        """GUP_TINY_OUT=<file>: writes the synthetic pack for tools/usharp_offline/unityrules.cs (cross-language check of the loader's validation)."""
        data, _ = self.export()
        out = os.environ.get("GUP_TINY_OUT")
        if out:
            with open(out, "wb") as f:
                f.write(data)

    def test_include_inactive(self):
        data, _ = self.export(include_inactive=True)
        self.assertEqual(json.loads(ug.read_pack(data)["INDX"][0])["counts"]["nodes"], 4)

    def test_deterministic_and_cache(self):
        a, _ = self.export()
        b, _ = self.export()
        self.assertEqual(hashlib.sha1(a).hexdigest(), hashlib.sha1(b).hexdigest())
        cache = os.path.join(self.dir, "cache")
        r1 = ug.build_cached(self.dir, cache, "level0")
        r2 = ug.build_cached(self.dir, cache, "level0")
        self.assertFalse(r1["cached"])
        self.assertTrue(r2["cached"])
        self.assertEqual(r1["key"], r2["key"])
        k1 = ug.cache_key(self.dir, "level0", {})
        with open(os.path.join(self.dir, "sharedassets0.assets"), "ab") as f:
            f.write(b"x")
        self.assertNotEqual(k1, ug.cache_key(self.dir, "level0", {}))                              # input content changes the key
        self.assertNotEqual(ug.cache_key(self.dir, "level0", {}), ug.cache_key(self.dir, "level0", {"tex_cap": 64}))
        old = ug.REV
        ug.REV = "other"
        try:
            self.assertNotEqual(ug.cache_key(self.dir, "level0", {}), ug.cache_key(self.dir, "level0", {}) + "x")
            self.assertNotEqual(ug.cache_key(self.dir, "level0", {}), hashlib.sha1(b"").hexdigest()[:16])
        finally:
            ug.REV = old

    def _digest(self):
        out = {}
        for f in os.listdir(self.dir):
            if os.path.isfile(os.path.join(self.dir, f)):
                with open(os.path.join(self.dir, f), "rb") as fh:
                    out[f] = hashlib.sha1(fh.read()).hexdigest()
        return out

    def test_input_untouched(self):
        before = self._digest()
        self.export()
        after = self._digest()
        self.assertEqual(before, after)

    def test_validate_rejects_mutants(self):
        data, _ = self.export()
        s = ug.read_pack(data)
        off = struct.unpack_from("<i", data, 32 + 16 * list(s).index("IDX ") + 4)[0]
        bad = bytearray(data)
        struct.pack_into("<i", bad, off, 9999)                  # an index beyond the mesh's vertex count
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        noff = struct.unpack_from("<i", data, 32 + 16 * list(s).index("NODE") + 4)[0]
        bad = bytearray(data)
        struct.pack_into("<i", bad, noff, 77)                   # node mesh index out of range
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))


class TestLightmapsAndText(Fixture):
    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def nodes(self, s):
        names = s["STRS"][0].decode().split("\n")
        n = s["NODE"][1]
        iw = struct.unpack("<%di" % (n * ug.NODE_W), s["NODE"][0])
        fw = struct.unpack("<%df" % (n * ug.NODE_W), s["NODE"][0])
        return {names[iw[i * ug.NODE_W + 4]]: (iw[i * ug.NODE_W:(i + 1) * ug.NODE_W], fw[i * ug.NODE_W:(i + 1) * ug.NODE_W]) for i in range(n)}

    def test_lightmap_sections(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        self.assertEqual(struct.unpack("<i", data[4:8])[0], 2)                                # PACK_REV 2
        self.assertEqual(s["LMAP"][1], 1)
        lm = struct.unpack("<3if", s["LMAP"][0])
        self.assertEqual(lm[1:3], (-1, -1))
        self.assertAlmostEqual(lm[3], 2.5, 5)
        ti = struct.unpack("<%di" % (8 * s["TEXI"][1]), s["TEXI"][0])
        self.assertTrue(ti[lm[0] * 8 + 5] & ug.TEXI_LIGHTMAP)
        self.assertEqual(len(s["VUV1"][0]), s["VPOS"][1] * 8)
        mesh = struct.unpack("<%di" % (8 * s["MESH"][1]), s["MESH"][0])
        self.assertEqual(sum(1 for i in range(s["MESH"][1]) if mesh[i * 8 + 6] & 8), 1)       # only the baked quad's mesh carries UV1
        nd = self.nodes(s)
        iw, fw = nd["bakedquad"]
        self.assertEqual(iw[5], 1)
        self.assertEqual(tuple(round(x, 3) for x in fw[16:20]), (0.5, 0.5, 0.25, 0.75))
        self.assertEqual(nd["child"][0][5], 0)
        self.assertEqual(nd["child"][1][16:20], (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(rep["lightmaps"]["nodes"], 1)
        self.assertEqual(rep["lightmaps"]["exported"], 1)
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["lightmaps"], 1)

    def test_lightmap_needs_uv1(self):
        ug._mesh_from_unity = lambda o: dict(fake_mesh_from_unity(o), uv1=None)
        data, rep = self.export()
        s = ug.validate_pack(data)
        self.assertNotIn("LMAP", s)
        self.assertNotIn("VUV1", s)
        self.assertEqual(rep["lightmaps"]["no_uv1"], 1)
        self.assertEqual(rep["lightmaps"]["nodes"], 0)

    def texts(self, s):
        names = s["STRS"][0].decode().split("\n")
        n = s["TEXT"][1]
        iw = struct.unpack("<%di" % (n * ug.TEXT_W), s["TEXT"][0])
        fw = struct.unpack("<%df" % (n * ug.TEXT_W), s["TEXT"][0])
        return {names[iw[i * ug.TEXT_W]]: (iw[i * ug.TEXT_W:(i + 1) * ug.TEXT_W], fw[i * ug.TEXT_W:(i + 1) * ug.TEXT_W], names) for i in range(n)}

    def test_text_records(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        t = self.texts(s)
        self.assertEqual(sorted(t), ["Canvas/label", "Canvas/legacy", "sign"])                  # the HUD (overlay canvas) text and the unrelated MonoBehaviour are not texts
        self.assertEqual(rep["texts"], 3)
        self.assertEqual(rep["texts_skipped_screen_ui"], 1)
        iw, fw, names = t["Canvas/label"]
        self.assertEqual(names[iw[1]], "Hello" + ug.NEWLINE + "world")
        self.assertAlmostEqual(fw[2], 5.0, 5)                                                   # UGUI size 0.5 -> 3D TMP points x 10
        self.assertEqual(tuple(round(x, 3) for x in fw[3:7]), (1.0, 0.5, 0.0, 1.0))
        self.assertEqual(iw[7], 1 + 4 * 1)                                                      # centre / middle
        self.assertEqual(iw[8], 1 | 2 | 8 | 16)                                                 # UGUI, wrap, rich, bold
        self.assertEqual(tuple(round(x, 3) for x in fw[9:12]), (1.0, 3.0, 0.0))                 # rect (2 x 1, pivot 0 / .5, scaled canvas): anchor = local (1, 0) -> world (1, 3, 0)
        self.assertEqual(tuple(round(x, 3) for x in fw[16:19]), (0.5, 0.5, 0.5))
        self.assertEqual(tuple(round(x, 3) for x in fw[19:21]), (2.0, 1.0))
        self.assertEqual(iw[21], 0)
        self.assertEqual(names[iw[22]], "label")
        iw, fw, names = t["sign"]
        self.assertAlmostEqual(fw[2], 4.0, 5)                                                   # a 3D TMP keeps its size
        self.assertEqual((iw[7], iw[8], iw[21]), (0, 8, -1))                                     # left / top, rich only, no font
        self.assertEqual(tuple(round(x, 3) for x in fw[9:12]), (5.0, 1.0, 0.0))
        iw, fw, names = t["Canvas/legacy"]
        self.assertAlmostEqual(fw[2], 20.0, 5)
        self.assertEqual(iw[7], 2 + 4 * 2)                                                      # TextAnchor.LowerRight
        self.assertEqual(tuple(round(x, 3) for x in fw[9:12]), (0.75, 2.25, 0.0))
        self.assertEqual(s["FONT"][1], 1)
        font = struct.unpack("<8i", s["FONT"][0])
        self.assertEqual((font[1], font[2], font[3], font[4], font[6]), (2, 2, 32, 5, 1))

    def test_screen_ui_text_opt_in_and_off(self):
        data, rep = self.export(screen_ui_text=True)
        self.assertEqual(rep["texts"], 4)
        data, rep = self.export(text=False)
        self.assertNotIn("TEXT", ug.validate_pack(data))
        self.assertNotIn("FONT", ug.validate_pack(data))

    def test_no_generator_degrades(self):
        ug._text_generator = lambda d, v: None
        data, rep = self.export()
        self.assertNotIn("TEXT", ug.validate_pack(data))
        self.assertTrue(rep["texts_no_typetree_generator"])

    def test_deterministic(self):
        self.assertEqual(self.export()[0], self.export()[0])

    def test_validate_new_rules(self):
        data, _ = self.export()
        s = ug.read_pack(data)

        def poke(tag, word, value, fmt="<i"):
            idx = list(s).index(tag)
            off = struct.unpack_from("<i", data, 32 + 16 * idx + 4)[0]
            bad = bytearray(data)
            struct.pack_into(fmt, bad, off + 4 * word, value)
            with self.assertRaises(ug.UnityGameError, msg="%s word %d" % (tag, word)):
                ug.validate_pack(bytes(bad))
        poke("LMAP", 0, 99)                                     # lightmap texture index out of range
        poke("LMAP", 3, -1.0, "<f")                             # range must be positive
        poke("TEXT", 0, 9999)                                   # path string index
        poke("TEXT", 21, 7)                                     # font index
        poke("TEXT", 2, float("nan"), "<f")
        poke("TEXT", 7, 99)                                     # alignment
        poke("FONT", 1, 0)                                      # atlas width
        poke("FONT", 0, 99)                                     # atlas texture index
        names = s["STRS"][0].decode().split("\n")
        nd = self.nodes(s)
        ni = [i for i, n in enumerate(names) if n == "bakedquad"]
        self.assertTrue(ni)
        base = struct.unpack("<%di" % (s["NODE"][1] * ug.NODE_W), s["NODE"][0])
        k = [i for i in range(s["NODE"][1]) if base[i * ug.NODE_W + 5] == 1][0]
        poke("NODE", k * ug.NODE_W + 5, 5)                      # node lightmap index beyond LMAP

    def test_rev1_pack_still_valid(self):
        """a PACK_REV 1 pack (no optional sections, header rev 1) is accepted by read / validate (backward compatibility with already cached packs)."""
        self.fake.world = build_world(extras=False)
        old = ug.PACK_REV
        ug.PACK_REV = 1
        try:
            data, _ = self.export()
        finally:
            ug.PACK_REV = old
        self.assertEqual(struct.unpack("<i", data[4:8])[0], 1)
        s = ug.validate_pack(data)
        for t in ("LMAP", "VUV1", "TEXT", "FONT"):
            self.assertNotIn(t, s)
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["nodes"], 2)


class TestLightmapDecode(unittest.TestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")

    def test_rgbm_dldr_formulas(self):
        px = bytes([128, 64, 255, 255, 128, 64, 255, 128])                  # two pixels, alpha 255 and 128
        out = ug.lm_decode_8bit(px, "rgbm")
        lin = lambda c: ((c / 255 + 0.055) / 1.055) ** 2.4                    # noqa: E731
        self.assertAlmostEqual(out[0], 34.493242 * lin(128), 4)
        self.assertAlmostEqual(out[2], 34.493242 * 1.0, 3)
        self.assertAlmostEqual(out[3], 34.493242 * (128 / 255) ** 2.2 * lin(128), 4)
        d = ug.lm_decode_8bit(bytes([255, 255, 255, 255]), "dldr")
        self.assertAlmostEqual(d[0], 2 ** 2.2, 4)
        h = ug.lm_decode_8bit(bytes([255, 0, 51, 255]), "hdr8")
        self.assertEqual((round(h[0], 3), h[1], round(h[2], 3)), (1.0, 0.0, 0.2))
        self.assertEqual(ug.lm_detect_encoding(bytes([1, 2, 3, 255, 4, 5, 6, 254])), "dldr")
        self.assertEqual(ug.lm_detect_encoding(bytes([1, 2, 3, 255, 4, 5, 6, 40])), "rgbm")

    def test_raw_hdr_formats(self):
        w, h = 2, 2                                                         # rows bottom-up in the file: row 0 = bottom
        half = struct.pack("<16e", *[1.0, 2.0, 3.0, 1.0] * 2 + [0.5, 0.25, 0.125, 1.0] * 2)
        out = ug.lm_decode_raw_hdr(half, w, h, ug.LM_FMT_HALF)
        self.assertEqual(tuple(out[0:3]), (0.5, 0.25, 0.125))               # top-down: the file's LAST row comes first
        self.assertEqual(tuple(out[6:9]), (1.0, 2.0, 3.0))
        flt = struct.pack("<16f", *([4.0, 5.0, 6.0, 1.0] * 4))
        self.assertEqual(tuple(ug.lm_decode_raw_hdr(flt, w, h, ug.LM_FMT_FLOAT)[0:3]), (4.0, 5.0, 6.0))
        e5 = struct.pack("<4I", *[(25 << 27) | (3 << 18) | (2 << 9) | 1] * 4)
        word = struct.unpack("<I", e5[:4])[0]
        scale = 2.0 ** ((word >> 27) - 24)
        r = ug.lm_decode_raw_hdr(e5, w, h, ug.LM_FMT_E5)
        self.assertAlmostEqual(r[0], (word & 0x1FF) * scale, 6)
        self.assertAlmostEqual(r[2], ((word >> 18) & 0x1FF) * scale, 6)

    def test_encode_roundtrip_and_range(self):
        import array
        lin = array.array("f", [0.0, 0.5, 1.0, 4.0, 2.0, 0.1])             # two pixels: the second goes up to 4
        rng = ug.lm_range(lin)
        self.assertEqual(rng, 4.0)
        e = ug.lm_encode(lin, 2, 1, rng, 64)
        self.assertEqual((e["w"], e["h"], len(e["data"])), (2, 1, 8))
        px = e["data"]
        back = [ug._srgb_to_lin(px[i]) * rng for i in (0, 1, 2, 4, 5, 6)]
        for a, b in zip(back, lin):
            self.assertAlmostEqual(a, b, delta=max(0.03, b * 0.05))
        self.assertEqual((px[3], px[7]), (255, 255))
        self.assertEqual(ug.lm_range(array.array("f", [0.2] * 30)), 1.0)    # never below 1: dark scenes keep the full sRGB precision
        big = ug.lm_encode(array.array("f", [0.5] * 3 * 64), 8, 8, 1.0, 4)
        self.assertEqual((big["w"], big["h"]), (4, 4))                      # box downscale to the cap

    def test_encode_is_bottom_up(self):
        import array
        lin = array.array("f", [1.0, 1.0, 1.0] + [0.0, 0.0, 0.0])          # top pixel white, bottom pixel black (1 x 2, top-down)
        e = ug.lm_encode(lin, 1, 2, 1.0, 64)
        self.assertEqual((e["data"][0], e["data"][4]), (0, 255))           # row 0 of the stored data = BOTTOM


class TestTextHelpers(unittest.TestCase):
    def test_alignment_and_anchor(self):
        t = ug.text_fields("tmpui", dict(m_text="x", m_fontSize=1.0, m_HorizontalAlignment=4, m_VerticalAlignment=1024, m_fontColor=dict(r=1, g=0, b=0, a=1)))
        self.assertEqual((t["h"], t["v"], t["size"]), (2, 2, 10.0))
        t = ug.text_fields("tmp3d", dict(m_text="x", m_fontSize=3.0, m_enableAutoSizing=1, m_fontSizeMax=8.0, m_HorizontalAlignment=8, m_VerticalAlignment=4096))
        self.assertEqual((t["h"], t["v"], t["size"], t["auto"]), (3, 1, 8.0, True))
        old = ug.text_fields("tmp3d", dict(m_text="x", m_fontSize=2.0, m_textAlignment=514))      # TMP 1.x bit field: Center = 0x202
        self.assertEqual((old["h"], old["v"]), (1, 1))
        u = ug.text_fields("ugui", dict(m_Text="y", m_Color=dict(r=0, g=1, b=0, a=1), m_FontData=dict(m_FontSize=14, m_Alignment=4)))
        self.assertEqual((u["h"], u["v"], u["size"]), (1, 1, 140.0))
        self.assertEqual(ug.text_anchor_local(1, 1, 4, 2, (0.5, 0.5)), (0.0, 0.0, 0.0))
        self.assertEqual(ug.text_anchor_local(0, 0, 4, 2, (0.5, 0.5)), (-2.0, 1.0, 0.0))        # top-left of a centred rect
        self.assertEqual(ug.text_anchor_local(2, 2, 4, 2, (0.0, 0.0)), (4.0, 0.0, 0.0))         # bottom-right of a rect pivoted at its bottom-left


class TestCompanionRoute(Fixture):
    """the companion wiring of models=unity.<game>.<scene> (ownership / index / GAME-FOLDERS row / CompanionBuilder / the HTTP route),
    driven in-process with the synthetic fixture: no game data, no UnityPy, no subprocess (mirrors test_nfsu2's Live route)."""

    def _install(self):
        parent = tempfile.mkdtemp()
        root = os.path.join(parent, "CloverPit")
        data = os.path.join(root, "CloverPit_Data")
        os.makedirs(data)
        for n in ("level0", "sharedassets0.assets", "globalgamemanagers", "sharedassets0.assets.resS"):
            with open(os.path.join(data, n), "wb") as f:
                f.write(n.encode())
        return parent, root

    def test_ownership_index_entry(self):
        parent, root = self._install()
        nosteam = os.path.join(parent, "nosteam")
        own = ug.ownership([root], steam_root=nosteam)
        e = own[ug.MOD]
        self.assertTrue(e["allowed"])
        self.assertEqual((e["game_root"], e["source"]), (os.path.normpath(root), "manual-override"))
        idx = ug.build_index(own)[ug.MOD]
        self.assertEqual((idx["games"], idx["maps"]), (["cloverpit"], {}))
        g = ug.game_entry(own)
        self.assertEqual((g["id"], g["found"], g["source"], g["setting"]), ("unity", True, "manual", "unity_root"))
        o2 = ug.ownership([], steam_root=nosteam)[ug.MOD]                 # nothing found: denied, empty index, GUI hint
        self.assertFalse(o2["allowed"])
        self.assertEqual(ug.build_index({ug.MOD: o2}), {})
        self.assertFalse(ug.game_entry({ug.MOD: o2})["found"])
        self.assertTrue(ug.game_entry({ug.MOD: o2})["hint"])

    def test_pack_builder(self):
        parent, root = self._install()
        b = ug.CompanionBuilder()
        cache = os.path.join(parent, "cache")
        r = b.build(cache, "unity.cloverpit.main", root, log=lambda *a: None)
        self.assertFalse(r["cached"])
        with open(r["path"], "rb") as fh:
            ug.validate_pack(fh.read())
        self.assertTrue(b.build(cache, "unity.cloverpit.main", root, log=lambda *a: None)["cached"])
        for bad in ("unity.unknown.main", "unity.cloverpit.evil", "nfsu2.car.x"):
            with self.assertRaises(RuntimeError, msg=bad):
                b.build(cache, bad, root, log=lambda *a: None)

    def test_route(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("gsvr_companion", os.path.join(os.path.dirname(os.path.abspath(__file__)), "companion.py"))
        companion = importlib.util.module_from_spec(spec)      # by path: "import companion" would find this test's own package
        spec.loader.exec_module(companion)
        import models
        parent, root = self._install()
        args = types.SimpleNamespace(
            prebuilt_dir=None, prebuilt_mod=None, game_root=None, mods=None,
            steam_root=os.path.join(parent, "nosteam"), no_war3=True, war3_root=None, war3_maps=None,
            cache_dir=os.path.join(parent, "cache"), relay_url="", map_autodownload="on",
            rose_dir=os.path.join(parent, "rose"), world_allow=None, world_list=None, vrchat_log_dir=None,
            wait_max=0, wait_debug_delay=0, unity_root=[root], no_unity=False, http_log=None)
        st = companion.State(args)
        st.umodels = ug.CompanionBuilder()
        st.mconv = st.umodels
        stop = threading.Event()
        srv = companion.Server(("127.0.0.1", 0), companion.make_handler(st))
        st.port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        threading.Thread(target=st.models_worker, args=(stop,), daemon=True).start()
        self.addCleanup(lambda: (stop.set(), srv.shutdown(), srv.server_close()))

        def get(path):
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (st.port, path), timeout=10) as r:
                return r.status, r.read()

        def wait_model(req, t=30):
            end = time.time() + t
            while time.time() < end:
                m = st.status_json()["models"]
                if m["req"] == req and m["state"] in ("ready", "error"):
                    return m
                time.sleep(0.1)
            self.fail("models request %s not answered" % req)

        s = st.status_json()
        self.assertTrue(s["ownership"].get("unity"))
        self.assertTrue(any(g["id"] == "unity" and g["found"] for g in s["games"]))
        st.handle("cmd", {"models": "unity.cloverpit.main", "req": "n1"})
        m = wait_model("n1")
        self.assertEqual(m["state"], "ready", m)
        self.assertEqual(m["mod"], "unity.cloverpit.main")
        self.assertTrue(m["key"].startswith("unity-level0-"))
        code, body = get("/pack/models.bin")
        self.assertEqual(code, 200)
        with open(m_path(st), "rb") as fh:
            self.assertEqual(body, fh.read())
        ug.validate_pack(body)
        idx = json.loads(get("/index.json")[1])
        self.assertEqual(idx["mods"]["unity"]["maps"], [])
        st.handle("cmd", {"models": "unity.unknown.main", "req": "n2"})     # unknown game: refused before any build
        self.assertEqual(wait_model("n2")["state"], "error")
        st.handle("cmd", {"models": "unity.cloverpit.main", "req": "n3"})   # second visit: cache hit
        m = wait_model("n3")
        self.assertEqual(m["state"], "ready", m)


def m_path(st):
    with st.lock:
        return st.models["path"]


class TestRealInstall(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CLOVERPIT_DATA"), "CLOVERPIT_DATA not set (BYOG: no game data in the repo)")
    def test_cloverpit_main_room(self):
        d = os.environ["CLOVERPIT_DATA"]
        inv = ug.inventory(d)
        self.assertEqual(len(inv["scenes"]), 3)
        self.assertEqual(ug.pick_scene(inv), "level2")
        data, rep = ug.export_scene(d, "auto")
        s = ug.validate_pack(data)
        c = json.loads(s["INDX"][0])["counts"]
        self.assertGreater(c["nodes"], 400)
        self.assertGreater(c["meshes"], 50)
        self.assertGreater(c["textures"], 50)
        self.assertLess(len(data), ug.MAX_PACK)
        self.assertGreater(c.get("texts", 0), 20)                       # world-space TMP texts (HUD overlay texts are skipped)
        again, _ = ug.export_scene(d, "auto")
        self.assertEqual(hashlib.sha1(data).hexdigest(), hashlib.sha1(again).hexdigest())
        print("\nCloverPit level2: %s, %d bytes, report %s" % (c, len(data), json.dumps(rep, sort_keys=True)))


if __name__ == "__main__":
    unittest.main()
