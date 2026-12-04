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

try:
    import importlib.util as _ilu
    HAS_PIL = _ilu.find_spec("PIL") is not None
    HAS_NUMPY = _ilu.find_spec("numpy") is not None
except Exception:                                              # noqa: BLE001
    HAS_PIL = HAS_NUMPY = False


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

    def read_typetree(self, nodes=None, **kw):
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
    # DATA: one scene MonoBehaviour with nested structs / arrays / references and one ScriptableObject asset (m_GameObject = 0)
    env.add(f, 705, "MonoScript", m_ClassName="DataProbe", m_Namespace="Game", m_AssemblyName="Assembly-CSharp")
    env.add(f, 706, "MonoScript", m_ClassName="GameData", m_Namespace="Game", m_AssemblyName="Assembly-CSharp")
    go(17, "probe")
    env.add(f, 117, "Transform", m_GameObject=Pt(env, 17), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 2, 0), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    mono(717, 17, 705, count=3, weight=1.5, label="hi", target=dict(m_FileID=0, m_PathID=2),
         clip=dict(m_FileID=1, m_PathID=1), music=dict(m_FileID=1, m_PathID=2),       # AudioClip refs in sharedassets0.assets
         items=[dict(id=0, name="a"), dict(id=1, name="b")], meta=dict(scale=2.0, flag=True), blob=b"\x01\x02", none=None)
    env.add(f, 718, "MonoBehaviour", m_GameObject=Pt(env, 0), m_Enabled=True, m_Script=Pt(env, 706), m_Name="GameData", tree=dict(lives=9, name="asset"))


def build_slworld(scene="level0"):
    """SpriteRenderer / LineRenderer fixture: one quad sprite (2x1 px / 2 ppu, pivot centre, flipX, material _Color 0.5), one open
    TransformZ line (width 2 x 0.1), one looped line, plus every skip reason (inactive GO, disabled, sliced, secondary camera,
    inactive_at_start, profile handled_by_world)."""
    env = Env(scene)
    env.assets = [types.SimpleNamespace(externals=[types.SimpleNamespace(path="Library/unity default resources")])]
    f = scene

    def go(pid, name, father=0, active=True):
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=active)
        env.add(f, pid + 1000, "Transform", m_GameObject=Pt(env, pid), m_Father=Pt(env, father + 1000 if father else 0),
                m_LocalPosition=V3(0, 0, 0), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))

    def tf(g, pos):
        env.by_file[(f, g + 1000)]._d["m_LocalPosition"] = V3(*pos)

    def shader(pid, name):
        env.add(f, pid, "Shader", m_Name=name, m_ParsedForm=None)

    def material(pid, name, shn, cols):
        env.add(f, pid, "Material", m_Name=name, m_Shader=Pt(env, shn), m_CustomRenderQueue=-1, m_ShaderKeywords="",
                m_SavedProperties=types.SimpleNamespace(m_Floats=[], m_Colors=cols, m_TexEnvs=[]))

    def sprite(pid, gid, rect, ppu, pivot, uvrect, flipx=False, flipy=False, draw=0, enabled=True):
        env.add(f, pid, "Sprite", m_Name="Spr", m_Rect=types.SimpleNamespace(x=0, y=0, width=rect[0], height=rect[1]), m_PixelsToUnits=ppu,
                m_Pivot=V2(*pivot), m_RD=types.SimpleNamespace(texture=Pt(env, 902), textureRect=types.SimpleNamespace(x=uvrect[0], y=uvrect[1], width=uvrect[2], height=uvrect[3])))
        env.add(f, pid + 1, "SpriteRenderer", m_GameObject=Pt(env, gid), m_Enabled=enabled, m_Sprite=Pt(env, pid), m_Color=Col(1.0, 0.5, 0.25, 1.0),
                m_Materials=[Pt(env, 401)], m_DrawMode=draw, m_FlipX=flipx, m_FlipY=flipy)

    def line(pid, gid, points, width, loop=False, worldspace=False, align=1, enabled=True):
        grad = types.SimpleNamespace(key0=Col(1.0, 0.5, 0.0, 1.0))
        env.add(f, pid, "LineRenderer", m_GameObject=Pt(env, gid), m_Enabled=enabled, m_Positions=[V3(*p) for p in points],
                m_UseWorldSpace=worldspace, m_Loop=loop, m_Materials=[Pt(env, 402)],
                m_Parameters=types.SimpleNamespace(widthMultiplier=width, widthCurve=types.SimpleNamespace(m_Curve=[types.SimpleNamespace(value=1.0)]),
                                                   alignment=align, colorGradient=grad))

    add_camera(env, f)                                          # the auto camera / player eye at (4, 2, 3)
    shader(400, "Sprites/Default")
    shader(403, "Unlit/Color")
    material(401, "SpriteMat", 400, [("_Color", Col(0.5, 0.5, 0.5, 1.0))])
    material(402, "LineMat", 403, [("_Color", Col(1.0, 1.0, 1.0, 1.0))])
    env.add(f, 902, "Texture2D", m_Name="Atlas")                # fake_decode_texture: 4 x 2
    env.add(f, 2090, "Material", m_Name="SkyMat")
    env.add(f, 2091, "RenderSettings", m_AmbientMode=3, m_AmbientIntensity=1.0, m_AmbientSkyColor=Col(0.5, 0.5, 0.5, 1),
            m_AmbientEquatorColor=Col(0.5, 0.5, 0.5, 1), m_AmbientGroundColor=Col(0.5, 0.5, 0.5, 1), m_Fog=False, m_SkyboxMaterial=Pt(env, 2090))

    go(1, "sprite"); tf(1, (1, 2, 3))
    sprite(310, 1, (2, 1), 2.0, (0.5, 0.5), (0, 0, 2, 1), flipx=True)
    go(2, "frame")
    line(302, 2, [(0, 0, 0), (1, 0, 0), (1, 1, 0)], 0.2)
    go(3, "loopframe"); tf(3, (2, 0, 0))
    line(303, 3, [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], 0.1, loop=True)
    go(4, "off_sprite"); sprite(320, 4, (1, 1), 1.0, (0.5, 0.5), (0, 0, 1, 1), enabled=False)
    go(6, "Room"); go(7, "Frame", father=6); line(305, 7, [(0, 0, 0), (1, 0, 0)], 1.0)          # profile handled_by_world
    go(8, "Off", father=6); sprite(330, 8, (1, 1), 1.0, (0.5, 0.5), (0, 0, 1, 1))                # profile inactive_at_start
    go(10, "sliced"); sprite(340, 10, (2, 2), 1.0, (0.5, 0.5), (0, 0, 2, 2), draw=1)
    go(11, "gone", active=False); sprite(350, 11, (1, 1), 1.0, (0.5, 0.5), (0, 0, 1, 1))
    go(12, "CamHolder")
    env.add(f, 212, "Camera", m_GameObject=Pt(env, 12), m_Enabled=True, orthographic=True,
            m_TargetTexture=types.SimpleNamespace(path_id=5), m_Depth=0.0, field_of_view=60.0)
    go(13, "cam_sprite", father=12); sprite(360, 13, (1, 1), 1.0, (0.5, 0.5), (0, 0, 1, 1))
    return env


SL_PROFILE = {"handled_by_world": ["Room/Frame"], "inactive_at_start": ["Room/Off"]}


def add_camera(env, f, pos=(4, 2, 3), yaw=90.0):
    """the player camera build_profile auto-detects: enabled, perspective, no target texture."""
    go = lambda pid, name: env.add(f, pid, "GameObject", m_Name=name, m_IsActive=True)                  # noqa: E731
    h = math.radians(yaw) * 0.5
    go(60, "PlayerCamera")
    env.add(f, 160, "Transform", m_GameObject=Pt(env, 60), m_Father=Pt(env, 0), m_LocalPosition=V3(*pos),
            m_LocalRotation=Q4(0, math.sin(h), 0, math.cos(h)), m_LocalScale=V3(1, 1, 1))
    env.add(f, 260, "Camera", m_GameObject=Pt(env, 60), m_Enabled=True, orthographic=False, m_TargetTexture=types.SimpleNamespace(path_id=0),
            m_Depth=1.0, field_of_view=60.0)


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
    env.add(f, 2090, "Material", m_Name="SkyMat")
    env.add(f, 2091, "RenderSettings", m_AmbientMode=1, m_AmbientIntensity=0.75,
            m_AmbientSkyColor=Col(0.5, 0.6, 0.7, 1), m_AmbientEquatorColor=Col(0.2, 0.25, 0.3, 1), m_AmbientGroundColor=Col(0.1, 0.08, 0.06, 1),
            m_Fog=True, m_FogMode=2, m_FogColor=Col(0.25, 0.5, 0.75, 1), m_FogDensity=0.02, m_LinearFogStart=3.0, m_LinearFogEnd=40.0,
            m_ReflectionIntensity=0.5, m_ReflectionBounces=2, m_UseRadianceAmbientProbe=False, m_SkyboxMaterial=Pt(env, 2090))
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
            e.add(n, 3, "Texture2D", m_Name="Icon")
            e.add(n, 3, "AudioClip", m_Name="unused", m_Length=0.25)     # not referenced by a data object
        elif n == "globalgamemanagers":
            e.add(n, 1, "PlayerSettings", tree=dict(m_ActiveColorSpace=1))
        return e


def fake_decode_texture(tex_obj, cap, flags_default=0, with_mips=True):
    return dict(w=4, h=2, mips=1, flags=1 | flags_default, data=bytes(range(32)))


def fake_decode_audio(clip, rate_cap, data_dir=""):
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
    world_builder = staticmethod(build_world)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for n in ("level0", "sharedassets0.assets", "globalgamemanagers", "sharedassets0.assets.resS"):
            with open(os.path.join(self.dir, n), "wb") as f:
                f.write(n.encode())
        self.fake = FakeUnityPy(self.world_builder(), self.dir)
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


class SpriteLineFixture(Fixture):
    world_builder = staticmethod(build_slworld)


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
        self.assertEqual(fl, ug.F_POINT | ug.F_DOUBLE | ug.F_GAMMA)      # retro shaders light in gamma space
        self.assertTrue(c("Mobile/Particles/Additive")[1] & ug.F_ADDITIVE)
        # gamma colour-space game: every lit class lights in gamma space; linear / unknown and unlit never do
        self.assertTrue(ug.classify("Standard", color_space=0)[1] & ug.F_GAMMA)
        self.assertFalse(ug.classify("Standard", color_space=1)[1] & ug.F_GAMMA)
        self.assertFalse(ug.classify("Standard")[1] & ug.F_GAMMA)
        self.assertFalse(ug.classify("Unlit/Color", color_space=0)[1] & ug.F_GAMMA)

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


class TestGlyphFonts(unittest.TestCase):
    @staticmethod
    def font(name, chars, atlas_index=0, fallbacks=()):
        glyphs, ctab = [], []
        for i, u in enumerate(chars):
            glyphs.append(dict(m_Index=i, m_Metrics=dict(m_HorizontalBearingX=0.5, m_HorizontalBearingY=8.0, m_HorizontalAdvance=7.0),
                               m_GlyphRect=dict(m_X=i * 10, m_Y=i * 20, m_Width=9, m_Height=8), m_AtlasIndex=atlas_index))
            ctab.append(dict(m_Unicode=u, m_GlyphIndex=i))
        return dict(m_Name=name, m_GlyphTable=glyphs, m_CharacterTable=ctab, m_FallbackFontAssetTable=list(fallbacks))

    def test_fallback_chain_is_depth_first_and_cycle_safe(self):
        trees = dict(primary=self.font("primary", [0x41]), a=self.font("a", [0x42]), b=self.font("b", [0x43]), c=self.font("c", [0x44]))
        fb = dict(primary=["a", "b"], a=["c"], b=[], c=["primary"])
        got = ug._tmp_font_chain("primary", trees["primary"], lambda k, _ft: [(x, trees[x]) for x in fb.get(k, ())])
        self.assertEqual([k for k, _ in got], ["a", "c", "b"])            # TMP order: each font's own fallbacks before the next sibling

    def test_first_fallback_with_a_glyph_wins_and_atlas_index_is_global(self):
        primary = self.font("P", [0x41])
        a = self.font("A", [0x41, 0x20AC, 0x42])
        b = self.font("B", [0x20AC, 0x43], atlas_index=1)
        fonts = [(primary, [dict(tex="P_atlas", atlas=[64, 64])]),
                 (a, [dict(tex="A_atlas", atlas=[32, 32])]),
                 (b, [dict(tex="B_atlas0", atlas=[16, 16]), dict(tex="B_atlas1", atlas=[8, 8])])]
        g, atlases = ug._tmp_glyph_table(fonts)
        self.assertEqual(len(g["65"]), 7)                                  # primary entry unchanged (old worlds read 7 values)
        self.assertEqual((g["66"][7], g["8364"][7]), (1, 1))              # both from A; A is global atlas 1 (its own m_AtlasIndex is 0)
        self.assertEqual(len(g["67"]), 8)
        self.assertEqual(g["67"][7], 3)                                    # B's second atlas: offset 2 + m_AtlasIndex 1
        self.assertEqual([x["tex"] for x in atlases], ["P_atlas", "A_atlas", "B_atlas0", "B_atlas1"])
        self.assertEqual(g["8364"][:7], [10, 20, 9, 8, 0.5, 8.0, 7.0])     # euro's rect came from A (its second character)
        self.assertEqual(g["66"][:7], [20, 40, 9, 8, 0.5, 8.0, 7.0])       # A's third character, not B's duplicate euro


class TestPackFormat(unittest.TestCase):
    def test_roundtrip_and_header_mutants(self):
        b = ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)])
        s = ug.read_pack(b)
        self.assertEqual(s["AAAA"], (b"abc", 3))
        self.assertEqual(ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)]), b)         # deterministic
        for bad in (b[:10], b"GSN1" + b[4:], b[:4] + struct.pack("<i", 4) + b[8:], b[:4] + struct.pack("<i", 0) + b[8:], b[:12] + struct.pack("<i", 0) + b[16:],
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

    def test_converter_revision(self):
        # unity-texaudit / DATA bumped it to ugp1-8; splittable packs (MANI + part records) bump it to ugp1-9
        self.assertEqual(ug.REV, "ugp1-9")
        self.assertEqual(ug.PACK_REV, 3)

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
        self.assertEqual(idx["counts"]["audio"], 2)             # no clip cap any more: the 60 s "longloop" is included too
        self.assertEqual(rep["audio_count"], 2)                 # both clips referenced by the DATA probe (the unreferenced "unused" is not)
        self.assertEqual((rep["audio_total"], rep["audio_referenced"], rep["audio_unreferenced"]), (3, 2, 1))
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


class TestSpriteLineMesh(unittest.TestCase):
    """pure geometry of the SpriteRenderer quad and the LineRenderer strip."""

    def test_sprite_quad_size_pivot(self):
        m = ug.sprite_mesh((2, 1), 2.0, (0.5, 0.5), (0, 0, 2, 1), (4, 2))
        self.assertEqual([tuple(round(c, 4) for c in p) for p in m["v"]], [(-0.5, -0.25, 0.0), (0.5, -0.25, 0.0), (0.5, 0.25, 0.0), (-0.5, 0.25, 0.0)])
        self.assertEqual(m["subs"], [[0, 1, 2, 0, 2, 3]])
        self.assertEqual({n for n in m["n"]}, {(0.0, 0.0, -1.0)})
        p = ug.sprite_mesh((2, 1), 2.0, (0.0, 0.0), (0, 0, 2, 1), (4, 2))
        self.assertEqual([tuple(round(c, 4) for c in q[:2]) for q in p["v"]], [(0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5)])
        p = ug.sprite_mesh((2, 1), 2.0, (1.0, 1.0), (0, 0, 2, 1), (4, 2))
        self.assertEqual([tuple(round(c, 4) for c in q[:2]) for q in p["v"]], [(-1.0, -0.5), (0.0, -0.5), (0.0, 0.0), (-1.0, 0.0)])

    def test_sprite_uv_flip(self):
        m = ug.sprite_mesh((1, 1), 1.0, (0.5, 0.5), (2, 1, 4, 2), (8, 8))
        self.assertEqual([tuple(round(c, 4) for c in uv) for uv in m["uv"]], [(0.25, 0.125), (0.75, 0.125), (0.75, 0.375), (0.25, 0.375)])
        fx = ug.sprite_mesh((1, 1), 1.0, (0.5, 0.5), (2, 1, 4, 2), (8, 8), flip_x=True)
        self.assertEqual([tuple(round(c, 4) for c in uv) for uv in fx["uv"]], [(0.75, 0.125), (0.25, 0.125), (0.25, 0.375), (0.75, 0.375)])
        fy = ug.sprite_mesh((1, 1), 1.0, (0.5, 0.5), (2, 1, 4, 2), (8, 8), flip_y=True)
        self.assertEqual([tuple(round(c, 4) for c in uv) for uv in fy["uv"]], [(0.25, 0.375), (0.75, 0.375), (0.75, 0.125), (0.25, 0.125)])

    def test_line_open_and_loop_vertex_counts(self):
        pts = [(0, 0, 0), (1, 0, 0), (1, 1, 0)]
        open_m = ug.line_mesh(pts, 0.2, loop=False, alignment=1)
        self.assertEqual(len(open_m["v"]), 6)                    # 2 vertices per point
        self.assertEqual(len(open_m["subs"][0]), 12)             # 2 triangles per segment x 2 segments
        loop_m = ug.line_mesh(pts, 0.2, loop=True, alignment=1)
        self.assertEqual(len(loop_m["v"]), 6)
        self.assertEqual(len(loop_m["subs"][0]), 18)             # 3 segments (closing third)
        self.assertIsNone(ug.line_mesh(pts[:1], 0.2))
        self.assertIsNone(ug.line_mesh(pts[:2], 0.2, loop=True))

    def test_line_width_and_mitre_clamp(self):
        m = ug.line_mesh([(0, 0, 0), (1, 0, 0)], 0.2, alignment=1)
        self.assertAlmostEqual(abs(m["v"][0][1] - m["v"][1][1]), 0.2, 6)          # full width across the strip
        # a nearly reversing corner: the averaged normal would be huge, the mitre length is clamped to 2 x width
        a = math.radians(160.0)
        sharp = [(0, 0, 0), (1, 0, 0), (1 + 0.5 * math.cos(a), 0.5 * math.sin(a), 0)]
        sm = ug.line_mesh(sharp, 0.1, alignment=1)
        centre = (1.0, 0.0, 0.0)
        off = math.dist(sm["v"][2], centre)                      # vertex + at the join
        self.assertLessEqual(off, 2 * 0.1 + 1e-9)
        self.assertGreater(off, 0.1)                             # a sharp join actually mitres (more than half width)

    def test_line_transformz_vs_view(self):
        pts = [(0, 0, 0), (1, 0, 0)]
        z = ug.line_mesh(pts, 0.2, alignment=1)
        self.assertEqual([round(v[2], 6) for v in z["v"]], [0.0, 0.0, 0.0, 0.0])  # local XY plane
        self.assertEqual([round(v[1], 6) for v in z["v"][:2]], [0.1, -0.1])
        # View towards an eye above the line: the offset also leaves the XY plane
        v = ug.line_mesh(pts, 0.2, alignment=0, eye=(0.5, 5.0, 10.0))
        self.assertTrue(any(abs(q[2]) > 0.01 for q in v["v"]))
        self.assertAlmostEqual(math.dist(v["v"][0], v["v"][1]), 0.2, 6)              # full width across the strip
        # View without an eye falls back to the local XY plane
        f = ug.line_mesh(pts, 0.2, alignment=0, eye=None)
        self.assertEqual([round(q[2], 6) for q in f["v"]], [0.0, 0.0, 0.0, 0.0])

    def test_mat_inverse(self):
        m = ug.mat_trs((1, 2, 3), (0, math.sin(math.pi / 4), 0, math.cos(math.pi / 4)), (2, 3, 4))
        p = (0.25, -0.5, 1.5)
        q = ug.mat_apply(ug.mat_inverse(m), ug.mat_apply(m, p))
        self.assertEqual(tuple(round(c, 5) for c in q), p)


class TestSpriteLineExport(SpriteLineFixture):
    def test_sprite_and_line_export(self):
        data, rep = ug.export_scene(self.dir, "level0", profile=SL_PROFILE)
        s = ug.validate_pack(data)
        idx = json.loads(s["INDX"][0])
        self.assertEqual(idx["counts"]["nodes"], 3)              # sprite + open line + looped line
        self.assertEqual((rep["sprites_exported"], rep["lines_exported"]), (1, 2))
        self.assertEqual(rep["sprites_skipped"], {"disabled": 1, "sliced": 1, "inactive_at_start": 1, "inactive": 1, "secondary_camera": 1})
        self.assertEqual(rep["lines_skipped"], {"handled_by_world": 1})
        self.assertEqual(rep["sprites_sliced_ignored"], 1)
        nodes = struct.unpack("<%di" % (3 * ug.NODE_W), s["NODE"][0])
        nodesf = struct.unpack("<%df" % (3 * ug.NODE_W), s["NODE"][0])
        names = s["STRS"][0].decode().split("\n")
        by = {names[nodes[i * ug.NODE_W + 4]]: i for i in range(3)}
        self.assertEqual(set(by), {"sprite", "frame", "loopframe"})
        nmat = struct.unpack("<%di" % (len(s["NMAT"][0]) // 4), s["NMAT"][0])
        matsi = struct.unpack("<%di" % (len(s["MATS"][0]) // 4), s["MATS"][0])
        matsf = struct.unpack("<%df" % (len(s["MATS"][0]) // 4), s["MATS"][0])
        # sprite: quad in the node's local XY plane (2x1 px / 2 ppu = 1 x 0.5, centred), flipX mirrors the UVs
        bi = by["sprite"] * ug.NODE_W
        mi = nodes[bi]
        self.assertEqual(tuple(round(x, 5) for x in nodesf[bi + 6:bi + 9]), (1.0, 2.0, 3.0))
        mesh = struct.unpack_from("<8i", s["MESH"][0], mi * 4 * ug.MESH_W)
        vc, fv = mesh[1], mesh[0]
        self.assertEqual(vc, 4)
        vpos = struct.unpack_from("<%df" % (vc * 3), s["VPOS"][0], fv * 12)
        self.assertEqual([tuple(round(vpos[k * 3 + j], 5) for j in range(3)) for k in range(4)],
                         [(-0.5, -0.25, 0.0), (0.5, -0.25, 0.0), (0.5, 0.25, 0.0), (-0.5, 0.25, 0.0)])
        vuv = struct.unpack_from("<%df" % (vc * 2), s["VUV0"][0], fv * 8)
        self.assertEqual([tuple(round(vuv[k * 2 + j], 5) for j in range(2)) for k in range(4)],
                         [(0.5, 0.0), (0.0, 0.0), (0.0, 0.5), (0.5, 0.5)])   # rect (0,0,2,1) / 4x2 atlas, flipX
        smi = nmat[nodes[bi + 1]] * ug.MAT_W
        self.assertEqual(matsi[smi + 2], ug.CLASS_TRANSPARENT)
        self.assertTrue(matsi[smi + 3] & ug.F_DOUBLE)
        self.assertEqual(tuple(round(x, 4) for x in matsf[smi + 4:smi + 8]), (0.5, 0.25, 0.125, 1.0))
        # open line: 3 points -> 6 vertices, width 0.2, TransformZ (+/-y at the first point)
        bi = by["frame"] * ug.NODE_W
        mi = nodes[bi]
        mesh = struct.unpack_from("<8i", s["MESH"][0], mi * 4 * ug.MESH_W)
        vc, fv = mesh[1], mesh[0]
        self.assertEqual(vc, 6)
        vpos = struct.unpack_from("<%df" % (vc * 3), s["VPOS"][0], fv * 12)
        self.assertEqual((round(vpos[0], 5), round(vpos[1], 5)), (0.0, 0.1))
        self.assertEqual((round(vpos[3], 5), round(vpos[4], 5)), (0.0, -0.1))
        lmi = nmat[nodes[bi + 1]] * ug.MAT_W
        self.assertEqual(matsi[lmi + 2], ug.CLASS_UNLIT)
        self.assertTrue(matsi[lmi + 3] & ug.F_DOUBLE)
        self.assertEqual(tuple(round(x, 4) for x in matsf[lmi + 4:lmi + 8]), (1.0, 0.5, 0.0, 1.0))   # gradient key0 x material _Color
        # looped line: 4 points -> 8 vertices
        bi = by["loopframe"] * ug.NODE_W
        mesh = struct.unpack_from("<8i", s["MESH"][0], nodes[bi] * 4 * ug.MESH_W)
        self.assertEqual(mesh[1], 8)
        self.assertEqual(tuple(round(x, 5) for x in nodesf[bi + 6:bi + 9]), (2.0, 0.0, 0.0))

    def test_world_space_line_uses_identity_node(self):
        world = build_slworld()
        lr = world.by_file[("level0", 302)]._d
        lr["m_UseWorldSpace"] = True
        lr["m_Positions"] = [V3(5, 6, 7), V3(6, 6, 7)]
        self.fake.world = world
        data, rep = ug.export_scene(self.dir, "level0", profile=SL_PROFILE)
        s = ug.validate_pack(data)
        nodes = struct.unpack("<%di" % (3 * ug.NODE_W), s["NODE"][0])
        nodesf = struct.unpack("<%df" % (3 * ug.NODE_W), s["NODE"][0])
        names = s["STRS"][0].decode().split("\n")
        by = {names[nodes[i * ug.NODE_W + 4]]: i for i in range(3)}
        bi = by["frame"] * ug.NODE_W
        self.assertEqual(tuple(round(x, 5) for x in nodesf[bi + 6:bi + 9]), (0.0, 0.0, 0.0))
        mesh = struct.unpack_from("<8i", s["MESH"][0], nodes[bi] * 4 * ug.MESH_W)
        vpos = struct.unpack_from("<%df" % (mesh[1] * 3), s["VPOS"][0], mesh[0] * 12)
        self.assertEqual((round(vpos[0], 5), round(vpos[1], 5), round(vpos[2], 5)), (5.0, 6.1, 7.0))


class TestAudioPolicy(Fixture):
    """audio: every clip a data object references is exported (no length / budget / duplicate-name dropping)."""

    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def names_of(self, s):
        names = s["STRS"][0].decode().split("\n")
        aud = struct.unpack("<%di" % (s["AUDI"][1] * ug.AUDI_W), s["AUDI"][0])
        return [names[aud[i * ug.AUDI_W + 4]] for i in range(s["AUDI"][1])]

    def test_referenced_clips_are_all_kept(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        self.assertEqual(self.names_of(s), ["beep", "longloop"])            # 0.5 s and 60 s: no cap
        self.assertEqual((rep["audio_count"], rep["audio_referenced"], rep["audio_total"]), (2, 2, 3))
        self.assertEqual(rep["audio_failed"], [])

    def test_export_bundle_splits_and_lists_parts(self):
        ug._decode_audio = lambda clip, rate_cap, data_dir="": dict(rate=22050, pcm=b"\0" * 8192)
        main, parts, rep = ug.export_bundle(self.dir, "level0", part_limit_mb=0.018)
        self.assertTrue(parts)
        self.assertIn("MANI", ug.validate_pack(main))
        self.assertEqual([p["kind"] for p in parts], ["audio"])
        self.assertEqual(rep["parts"], [{k: p[k] for k in ("name", "kind", "size", "sha", "count")} for p in parts])
        for p in parts:
            self.assertLessEqual(p["size"], int(0.018 * 1024 * 1024))
            ug.validate_part(p["bytes"], ug.read_pack(main))

    def test_without_data_objects_every_clip_is_kept(self):
        data, rep = self.export(data=False)
        s = ug.validate_pack(data)
        self.assertEqual(sorted(self.names_of(s)), ["beep", "longloop", "unused"])
        self.assertEqual((rep["audio_count"], rep["audio_referenced"]), (3, 0))

    def test_pcm_from_wav_fallback(self):
        for ch, sw in ((1, 2), (2, 2), (1, 1)):
            b = io.BytesIO()
            with wave.open(b, "wb") as w:
                w.setnchannels(ch)
                w.setsampwidth(sw)
                w.setframerate(22050)
                w.writeframes((b"\x00\x10" if sw == 2 else b"\x80") * 8 * ch)
            r = ug._pcm_from_wav(b.getvalue(), 22050)
            self.assertIsNotNone(r)
            self.assertEqual(r["rate"], 22050)
            self.assertEqual(len(r["pcm"]), 8 * 4)
            self.assertEqual(len(set(struct.unpack("<8f", r["pcm"]))), 1)

    def test_reference_resolution_is_pure(self):
        recs = [dict(file="a.assets", tree=dict(x=dict(**{"$ref": 5, "$file": 1}), nested=[dict(**{"$ref": 7, "$file": 0})]))]
        self.assertEqual(ug.referenced_clip_keys(recs, {("b.assets", 5), ("a.assets", 7)}, {"a.assets": ["b.assets"]}),
                         {("b.assets", 5), ("a.assets", 7)})
        self.assertEqual(ug.referenced_clip_keys(recs, {("c.assets", 5)}, {"a.assets": ["b.assets"]}), set())


class TestSplitting(unittest.TestCase):
    """MANI + extra packs: deterministic split, every file <= the limit, slices cover every record, sha matches."""

    def builder(self, ntex=6, naud=8, tex_side=16, aud_frames=250):
        pb = ug.PackBuilder()
        pb.meshes.append(ug.primitive_mesh("Cube"))
        for i in range(ntex):
            w = h = tex_side
            data = bytes([(i * 7 + k) & 255 for k in range(w * h * 4)])
            pb.add_texture(("t", i), lambda i=i, w=w, h=h, data=data: dict(w=w, h=h, mips=1, flags=0, data=data, name=pb.name("T%d" % i)))
        for i in range(naud):
            pb.audio.append(dict(rate=22050, pcm=struct.pack("<%df" % aud_frames, *([0.0] * aud_frames)), name=pb.name("A%d" % i)))
        return pb

    def check_bundle(self, pb, limit):
        main, parts = pb.build_bundle({}, part_limit=limit)
        self.assertLessEqual(len(main), limit)
        s = ug.validate_pack(main)
        entries = ug._manifest_entries(s)
        self.assertEqual(len(entries), len(parts))
        tex_seen, aud_seen = set(), set()
        for e, p in zip(entries, parts):
            self.assertLessEqual(p["size"], limit)
            self.assertEqual((e["name"], e["kind"], e["size"], e["sha"], e["count"]),
                             (p["name"], p["kind"], p["size"], p["sha"], p["count"]))
            self.assertEqual(hashlib.sha1(p["bytes"]).hexdigest(), p["sha"])
            ps = ug.validate_part(p["bytes"], s)
            if p["kind"] == "textures":
                tex_seen |= {g for g, _o, _l in ug._part_slices(ps, "TSLC")}
            else:
                aud_seen |= {g for g, _o, _l in ug._part_slices(ps, "ASLC")}
        self.assertEqual(tex_seen | {i for i in range(len(pb.texs)) if not (struct.unpack_from("<i", s["TEXI"][0], i * 32 + 20)[0] & ug.TEXI_EXTERNAL)}, set(range(len(pb.texs))))
        self.assertEqual(aud_seen | {i for i in range(len(pb.audio)) if not (struct.unpack_from("<i", s["AUDI"][0], i * 32 + 20)[0] & ug.AUDI_EXTERNAL)}, set(range(len(pb.audio))))
        return main, parts, s

    def test_split_manifest_and_parts(self):
        pb = self.builder(tex_side=32)
        main, parts, s = self.check_bundle(pb, 12000)
        self.assertTrue(parts)
        self.assertIn("MANI", s)
        self.assertTrue(any(p["kind"] == "textures" for p in parts))
        self.assertTrue(any(p["kind"] == "audio" for p in parts))
        self.assertEqual(s["MANI"][1], len(parts))

    def test_small_pack_has_no_manifest(self):
        pb = self.builder(ntex=2, naud=1, tex_side=4, aud_frames=10)
        main, parts = pb.build_bundle({}, part_limit=ug.MAX_PART)
        self.assertEqual(parts, [])
        self.assertNotIn("MANI", ug.validate_pack(main))

    def test_part_mutants(self):
        pb = self.builder(ntex=2, naud=2, tex_side=4, aud_frames=2000)
        main, parts = pb.build_bundle({}, part_limit=12000)
        self.assertTrue(parts)
        s = ug.read_pack(main)
        p = next(x for x in parts if x["kind"] == "audio")
        b = p["bytes"]
        ps = ug.read_part_pack(b)
        off = struct.unpack_from("<i", b, 32 + 16 * list(ps).index("PINF") + 4)[0]
        for word, val in ((0, 2), (1, 9), (2, 99)):
            bad = bytearray(b)
            struct.pack_into("<i", bad, off + word * 4, val)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_part(bytes(bad), s)
        sl = struct.unpack_from("<i", b, 32 + 16 * list(ps).index("ASLC") + 4)[0]
        bad = bytearray(b)
        struct.pack_into("<i", bad, sl, 9999)
        with self.assertRaises(ug.UnityGameError):
            ug.validate_part(bytes(bad), s)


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
        self.assertEqual(struct.unpack("<i", data[4:8])[0], 3)                                # PACK_REV 3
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
        for t in ("LMAP", "VUV1", "TEXT", "FONT", "ENV "):
            self.assertNotIn(t, s)
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["nodes"], 2)


class TestEnvironment(Fixture):
    """ENV: the scene RenderSettings (ambient, fog, reflection) + the game's PlayerSettings colour space, applied by GsvrUnityPack."""

    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def env(self, s):
        self.assertIn("ENV ", s)
        self.assertEqual(s["ENV "][1], 1)
        self.assertEqual(len(s["ENV "][0]), ug.ENV_W * 4)
        return struct.unpack("<5i", s["ENV "][0][:20]), struct.unpack("<%df" % ug.ENV_W, s["ENV "][0])

    def test_env_record(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        iw, fw = self.env(s)
        self.assertEqual(iw[:5], (ug.AMBIENT_TRILIGHT, 1, iw[2], 1, ug.FOG_EXP))    # trilight, linear game, fog on, exponential
        names = s["STRS"][0].decode().split("\n")
        self.assertEqual(names[iw[2]], "SkyMat")
        self.assertEqual(tuple(round(x, 3) for x in fw[5:9]), (0.25, 0.5, 0.75, 1.0))
        self.assertAlmostEqual(fw[9], 0.02, 6)
        self.assertAlmostEqual(fw[10], 3.0, 6)
        self.assertAlmostEqual(fw[11], 40.0, 6)
        self.assertAlmostEqual(fw[12], 0.75, 6)
        self.assertEqual(tuple(round(x, 3) for x in fw[13:17]), (0.5, 0.6, 0.7, 1.0))
        self.assertEqual(tuple(round(x, 3) for x in fw[17:21]), (0.2, 0.25, 0.3, 1.0))
        self.assertEqual(tuple(round(x, 3) for x in fw[21:25]), (0.1, 0.08, 0.06, 1.0))
        self.assertAlmostEqual(fw[25], 0.5, 6)
        self.assertEqual(struct.unpack("<6i", s["ENV "][0][104:128]), (2, 0, 0, 0, 0, 0))     # bounces, radiance probe, reserved
        self.assertEqual(rep["environment"]["ambient_mode"], ug.AMBIENT_TRILIGHT)
        self.assertEqual(rep["environment"]["color_space"], 1)
        self.assertEqual(rep["lights"], dict(exported=1, shadows=1))
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["nodes"], 3)

    def test_env_is_optional(self):
        w = self.fake.world
        w.objects = [o for o in w.objects if o.type.name != "RenderSettings"]
        w.by_file = {k: v for k, v in w.by_file.items() if v.type.name != "RenderSettings"}
        data, rep = self.export()
        s = ug.validate_pack(data)
        self.assertNotIn("ENV ", s)                                                 # an old scene / no RenderSettings: still a valid pack
        self.assertNotIn("environment", rep)

    def test_env_mutants(self):
        data, _ = self.export()
        s = ug.read_pack(data)

        def poke(word, value, fmt="<i"):
            off = struct.unpack_from("<i", data, 32 + 16 * list(s).index("ENV ") + 4)[0]
            bad = bytearray(data)
            struct.pack_into(fmt, bad, off + 4 * word, value)
            with self.assertRaises(ug.UnityGameError, msg="ENV word %d" % word):
                ug.validate_pack(bytes(bad))
        poke(0, 2)                                                                # unknown ambient mode
        poke(1, 2)                                                                # unknown colour space
        poke(2, 99)                                                               # skybox name index
        poke(3, 2)                                                                # fog flag
        poke(4, 0)                                                                # fog mode
        poke(12, float("nan"), "<f")                                              # ambient intensity
        poke(11, 1.0, "<f")                                                       # fog end before start
        poke(25, -1.0, "<f")                                                      # reflection intensity
        bad = bytearray(data)
        struct.pack_into("<i", bad, 32 + 16 * list(s).index("ENV ") + 8, 124)      # ENV size != 1 x 128
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))

    def test_env_record_pure(self):
        self.assertIsNone(ug.env_record(None))
        rs = types.SimpleNamespace(m_AmbientMode=3, m_AmbientIntensity=2.0, m_AmbientSkyColor=Col(0.5, 0.5, 0.5, 1), m_Fog=False,
                                   m_FogMode=1, m_FogColor=Col(0, 0, 0, 1), m_FogDensity=0.01, m_LinearFogStart=0.0, m_LinearFogEnd=0.0,
                                   m_ReflectionIntensity=1.0)
        r = ug.env_record(rs, 0, -1)
        self.assertEqual(len(r), ug.ENV_W)
        self.assertEqual(r[:5], (ug.AMBIENT_FLAT, 0, -1, 0, 1))
        self.assertEqual(r[13:17], (0.5, 0.5, 0.5, 1.0))
        self.assertIsNone(ug.env_record(types.SimpleNamespace(m_AmbientMode=None)))
        self.assertIsNone(ug.env_record(types.SimpleNamespace(m_AmbientMode=3, m_Fog=False)))     # no serialized ambient colour -> no ENV, not black


class TestProfile(Fixture):
    """PROF: the per-game profile + auto-detected player camera, text filtering and extra_textures (CloverPit loader contract)."""

    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def test_profile_auto_camera_and_overlay(self):
        add_camera(self.fake.world, "level0")
        prof = {"eye_height_m": 2.0, "floor_y": 0.0, "lever": {"node": "other", "pivot_pos": [1, 2, 3]},
                "extra_textures": ["Icon"]}
        data, rep = self.export(profile=prof)
        s = ug.validate_pack(data)
        self.assertIn("PROF", s)
        self.assertEqual(s["PROF"][1], 1)
        p = json.loads(s["PROF"][0])
        # camera at y 2 -> eye 2, target 2 -> scale 1; spawn = camera x/z, yaw 90
        self.assertEqual(p["scale"], 1.0)
        self.assertEqual(p["camera"]["name"], "PlayerCamera")
        self.assertEqual(p["camera"]["eye_height"], 2.0)
        self.assertEqual(p["spawn"]["pos"], [4, 0.0, 3])
        self.assertAlmostEqual(p["spawn"]["yaw"], 90.0, 3)
        self.assertEqual(p["lever"], {"node": "other", "pivot_pos": [1, 2, 3]})       # game keys pass through untouched
        self.assertNotIn("extra_textures", p)                                           # consumed by the converter, not shipped in PROF
        self.assertEqual(rep["auto_camera"]["name"], "PlayerCamera")
        self.assertEqual(rep["extra_textures_missing"], [])
        names = s["STRS"][0].decode().split("\n")
        self.assertIn("Icon", names)                                                    # extra texture reachable through FindTexture
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["textures"], 4)

    def test_profile_scale_and_spawn_win(self):
        add_camera(self.fake.world, "level0")
        prof = {"scale": 0.25, "spawn": {"pos": [1, 2, 3], "yaw": -45}, "eye_height_m": 2.0}
        data, _ = self.export(profile=prof)
        p = json.loads(ug.validate_pack(data)["PROF"][0])
        self.assertEqual(p["scale"], 0.25)                                             # profile keys win over auto keys
        self.assertEqual(p["spawn"], {"pos": [1, 2, 3], "yaw": -45})
        self.assertIn("camera", p)                                                      # auto camera stays for game scripts

    def test_profile_without_camera(self):
        prof = {"lever": {"node": "other"}}
        data, rep = self.export(profile=prof)
        p = json.loads(ug.validate_pack(data)["PROF"][0])
        self.assertEqual(p, prof)                                                       # no camera -> only the profile keys
        self.assertNotIn("auto_camera", rep)

    def test_profile_optional(self):
        data, rep = self.export()
        self.assertNotIn("PROF", ug.validate_pack(data))                                # no profile + no camera: no PROF section
        self.assertNotIn("auto_camera", rep)
        add_camera(self.fake.world, "level0")
        data, rep = self.export()
        self.assertIn("PROF", ug.validate_pack(data))                                   # camera alone: auto scale / spawn
        p = json.loads(ug.validate_pack(data)["PROF"][0])
        self.assertEqual((p["scale"], p["spawn"]["pos"]), (0.8, [4, 0.0, 3]))

    def add_psx(self, enabled=True, post=1):
        """a PSXEffects component (script class, serialized fields) on the auto player camera (game object id 60)."""
        env = self.fake.world
        env.add("level0", 720, "MonoScript", m_ClassName="PSXEffects", m_Namespace="", m_AssemblyName="Assembly-CSharp")
        env.add("level0", 721, "MonoBehaviour", m_GameObject=Pt(env, 60), m_Enabled=enabled, m_Script=Pt(env, 720), m_Name="",
                tree=dict(colorDepth=5, dithering=1, ditherIntensity=4, ditherThreshold=1, maxDarkness=20, postProcessing=post))

    def test_psx_auto_detect(self):
        add_camera(self.fake.world, "level0")
        self.add_psx()
        data, rep = self.export()
        p = json.loads(ug.validate_pack(data)["PROF"][0])
        self.assertEqual(p["psx"], {"color_depth": 5, "dithering": 1, "dither_intensity": 4, "dither_threshold": 1,
                                    "max_darkness": 20, "vertex_inaccuracy": 0, "world_snapping": 0, "_src": "PSXEffects component on PlayerCamera"})
        self.assertEqual(rep["psx"], p["psx"])

    def test_psx_profile_keys_merge(self):
        add_camera(self.fake.world, "level0")
        self.add_psx()
        data, _ = self.export(profile={"psx": {"ambient_scale": 0.01, "dithering": 0}})
        p = json.loads(ug.validate_pack(data)["PROF"][0])["psx"]
        self.assertEqual((p["ambient_scale"], p["dithering"], p["color_depth"]), (0.01, 0, 5))   # profile key wins, component keys stay

    def test_psx_off(self):
        add_camera(self.fake.world, "level0")
        self.add_psx(enabled=False)                                                     # disabled component: no effect
        p = json.loads(ug.validate_pack(self.export()[0])["PROF"][0])
        self.assertNotIn("psx", p)

    def test_psx_postprocessing_off(self):
        add_camera(self.fake.world, "level0")
        self.add_psx(post=0)                                                            # postProcessing 0: no effect
        p = json.loads(ug.validate_pack(self.export()[0])["PROF"][0])
        self.assertNotIn("psx", p)

    def test_psx_profile_wins(self):
        add_camera(self.fake.world, "level0")
        self.add_psx()
        p = json.loads(ug.validate_pack(self.export(profile={"psx": {"color_depth": 8}})[0])["PROF"][0])
        self.assertEqual(p["psx"]["color_depth"], 8)                                    # a profile file key wins over the component (merged per key)
        self.assertEqual(p["psx"]["dithering"], 1)

    def test_text_filters(self):
        self.assertEqual(ug.text_hidden({}, "Canvas/label", "Hello"), "")
        self.assertEqual(ug.text_hidden({}, "Canvas/label", "Aaaa"), "placeholder")
        self.assertEqual(ug.text_hidden({}, "Canvas/label", "asdasd"), "placeholder")
        self.assertEqual(ug.text_hidden({}, "Canvas/label", "Name of player here"), "placeholder")
        self.assertEqual(ug.text_hidden({"texts": {"keep_prefixes": ["Canvas"]}}, "sign", "3D"), "profile")
        self.assertEqual(ug.text_hidden({"texts": {"keep_prefixes": ["Canvas"]}}, "Canvas/legacy", "Old"), "")
        self.assertEqual(ug.text_hidden({"texts": {"hide_regex": ["legacy"]}}, "Canvas/legacy", "Old"), "profile")
        self.assertEqual(ug.text_hidden({"texts": {"auto_placeholder": False}}, "x", "Aaaa"), "")

    def test_profile_text_filter_in_export(self):
        data, rep = self.export(profile={"texts": {"keep_prefixes": ["Canvas"]}})
        s = ug.validate_pack(data)
        self.assertEqual(json.loads(s["INDX"][0])["counts"]["texts"], 2)                 # Canvas/label + Canvas/legacy survive
        self.assertEqual(rep["texts_hidden_profile"], 1)                                # sign; the screen-space HUD text is skipped earlier
        self.assertEqual(rep["texts"], 2)

    def test_load_profile(self):
        p = ug.load_profile("cloverpit")
        self.assertEqual(p["eye_height_m"], 1.6)
        self.assertEqual(p["lever"]["node"], "Cube.004")
        self.assertTrue(p["extra_textures"])
        self.assertEqual((p["glyph_sprites"]["8364"], p["glyph_sprites"]["36"]), ("TMPSprite_CoinSymbolOrange64", "TMPSprite_CoinSymbolWhite64"))
        self.assertIn("CoinSymbolWhite64", p["tmp_sprites"]["names"])
        self.assertEqual(ug.load_profile("nope"), {})
        self.assertEqual(ug.PROFILE_DIR, os.path.join(os.path.dirname(os.path.abspath(ug.__file__)), "unitygame_profiles"))

class TestDataObjects(Fixture):
    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def _records(self):
        s = ug.validate_pack(self.export()[0])
        b = s["DATA"][0]
        names = s["STRS"][0].decode().split("\n")
        ver, _fl, nc, no, nf, ni, nfl, ns, nr = struct.unpack_from("<9i", b, 0)
        co = ug.DATA_HDR * 4
        oo = co + nc * ug.DATA_CLASS_W * 4
        fo = oo + no * ug.DATA_OBJ_W * 4
        io = fo + nf * ug.DATA_FIELD_W * 4
        flp = io + ni * 8
        so = flp + nfl * 4
        ro = so + ns * 4
        cw = [struct.unpack_from("<%di" % ug.DATA_CLASS_W, b, co + i * ug.DATA_CLASS_W * 4) for i in range(nc)]
        ow = [struct.unpack_from("<%di" % ug.DATA_OBJ_W, b, oo + i * ug.DATA_OBJ_W * 4) for i in range(no)]
        fw = [struct.unpack_from("<%di" % ug.DATA_FIELD_W, b, fo + i * ug.DATA_FIELD_W * 4) for i in range(nf)]
        ints = struct.unpack_from("<%dq" % ni, b, io) if ni else ()
        floats = struct.unpack_from("<%df" % nfl, b, flp) if nfl else ()
        strs = [names[struct.unpack_from("<i", b, so + i * 4)[0]] for i in range(ns)]
        refs = [struct.unpack_from("<qi", b, ro + i * 12) for i in range(nr)]
        fields = {}
        for r in fw:
            vi = r[4]
            val = ints[vi] if r[3] in (ug.DATA_INT, ug.DATA_BOOL, ug.DATA_ARRAY) else floats[vi] if r[3] == ug.DATA_FLOAT else strs[vi] if r[3] in (ug.DATA_STRING, ug.DATA_BYTES) else refs[vi] if r[3] == ug.DATA_REF else None
            fields.setdefault(names[r[2]], []).append((r[0], r[1], r[3], val))
        return dict(b=b, names=names, nc=nc, no=no, nf=nf, ni=ni, nfl=nfl, ns=ns, nr=nr, cw=cw, ow=ow, fw=fw, fields=fields, ints=ints, floats=floats, strs=strs, refs=refs)

    def test_data_counts_and_records(self):
        d = self._records()
        self.assertEqual((d["nc"], d["no"]), (3, 3))               # Game.DataProbe + Game.GameData (scriptable) + the empty SomethingElse
        self.assertEqual(struct.unpack("<i", d["b"][:4])[0], 1)
        cls = {d["names"][r[0]]: r for r in d["cw"]}
        self.assertIn("Game.DataProbe", cls)
        self.assertIn("Game.GameData", cls)
        self.assertEqual(cls["Game.GameData"][2], ug.DATA_SCRIPTABLE)
        self.assertEqual(cls["Game.DataProbe"][2], ug.DATA_MONO)
        self.assertEqual(d["fields"]["count"][0][3], 3)
        self.assertAlmostEqual(d["fields"]["weight"][0][3], 1.5, 5)
        self.assertEqual(d["fields"]["label"][0][3], "hi")
        self.assertEqual(d["fields"]["items"][0][3], 2)             # array length row
        self.assertEqual(d["fields"]["items[1].name"][0][3], "b")
        self.assertAlmostEqual(d["fields"]["meta.scale"][0][3], 2.0, 5)
        self.assertEqual(d["fields"]["meta.flag"][0][3], 1)         # bool
        self.assertEqual(d["fields"]["target"][0][3], (2, 0))       # reference (path id 2, file 0)
        self.assertEqual(d["fields"]["blob"][0][3], "AQI=")         # bytes -> base64
        self.assertIn(("none", ug.DATA_NULL), [(n, r[2]) for n, rs in d["fields"].items() for r in rs])
        self.assertEqual(d["fields"]["lives"][0][3], 9)            # ScriptableObject asset field
        self.assertEqual(d["fields"]["name"][0][3], "asset")
        self.assertTrue(ug.validate_pack(self.export()[0]))

    def test_json_is_nested_with_refs(self):
        merged = ug.collect_data_objects(self.dir, "level0")
        doc = json.loads(ug.data_json(merged))
        self.assertEqual(doc["rev"], "gup1-data-1")
        self.assertEqual(doc["counts"]["classes"], 3)
        probe = doc["classes"]["Game.DataProbe"]["objects"][0]
        self.assertEqual(probe["path"], "probe")
        self.assertEqual(probe["fields"]["items"], [{"id": 0, "name": "a"}, {"id": 1, "name": "b"}])
        self.assertEqual(probe["fields"]["target"], {"$ref": 2, "$file": 0})
        self.assertEqual(probe["fields"]["blob"], {"$bytes": "AQI="})
        self.assertEqual(probe["fields"]["meta"], {"scale": 2.0, "flag": True})
        self.assertEqual(doc["classes"]["Game.GameData"]["kind"], "scriptable")

    def test_validate_rejects_data_mutants(self):
        data = self.export()[0]
        s = ug.read_pack(data)
        idx = list(s).index("DATA")
        off = struct.unpack_from("<i", data, 32 + 16 * idx + 4)[0]

        def poke(word, value, fmt="<i"):
            bad = bytearray(data)
            struct.pack_into(fmt, bad, off + 4 * word, value)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_pack(bytes(bad))
        poke(0, 2)                                                  # version
        poke(2, 999)                                                # class count -> size mismatch
        poke(ug.DATA_HDR, 999)                                      # class name string index
        poke(ug.DATA_HDR + 2, 9)                                    # class kind
        # field type / value index: first field record
        _, _fl, nc, no, nf, ni, nfl, ns, nr = struct.unpack_from("<9i", data, off + 0)
        fo = ug.DATA_HDR * 4 + nc * ug.DATA_CLASS_W * 4 + no * ug.DATA_OBJ_W * 4
        poke(fo // 4 + 3, 99)                                       # field type
        poke(fo // 4 + 4, -1)                                       # int value index -1
        spo = fo + nf * ug.DATA_FIELD_W * 4 + ni * 8 + nfl * 4
        poke(spo // 4, 9999)                                        # string pool index
        refo = spo + ns * 4
        poke(refo // 4 + 2, -1)                                     # reference file id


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

    def test_pack_builder_parts(self):
        parent, root = self._install()
        ug._decode_audio = lambda clip, rate_cap, data_dir="": dict(rate=22050, pcm=b"\0" * 30000)
        b = ug.CompanionBuilder(part_limit_mb=0.05)
        cache = os.path.join(parent, "cache")
        r = b.build(cache, "unity.cloverpit.main", root, log=lambda *a: None)
        self.assertTrue(r["parts"])
        self.assertTrue(all(p["size"] <= 0.05 * 1024 * 1024 for p in r["parts"]))
        for p in r["parts"]:
            with open(p["path"], "rb") as fh:
                ug.validate_part(fh.read(), ug.read_pack(open(r["path"], "rb").read()))
        r2 = b.build(cache, "unity.cloverpit.main", root, log=lambda *a: None)
        self.assertTrue(r2["cached"])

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
        ug._decode_audio = lambda clip, rate_cap, data_dir="": dict(rate=22050, pcm=b"\0" * 30000)   # force an AUDIO part
        st.umodels = ug.CompanionBuilder(part_limit_mb=0.05)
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
        self.assertTrue(m["parts"])
        self.assertNotIn("path", m["parts"][0])
        code, part = get("/pack/models.1.bin")
        self.assertEqual(code, 200)
        self.assertEqual(len(part), m["parts"][0]["size"])
        self.assertEqual(hashlib.sha1(part).hexdigest(), m["parts"][0]["sha"])
        ug.validate_part(part, ug.read_pack(body))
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


class TestI2Loc(unittest.TestCase):
    """LOCT: the generic I2 LanguageSourceAsset reader (synthetic asset bytes, no game data) + profile term selection."""

    @staticmethod
    def _s(x):
        b = x.encode("utf-8")
        return struct.pack("<i", len(b)) + b + b"\0" * ((4 - len(b) % 4) % 4)

    def _asset(self):
        a = struct.pack("<3i", 0, 0, 0) * 1 + b"\0" * 4 + struct.pack("<3i", 0, 0, 0) + self._s("I2Languages")   # header: pptr, enabled, pptr, name
        a += b"\1\0\0\0" * 3
        terms = [("ATM_DEBT", ["note", "Debt:", "Schulden:"]), ("OTHER", ["n", "x", "y"])]
        a += struct.pack("<i", len(terms))
        for t, tx in terms:
            a += self._s(t) + struct.pack("<ii", 0, len(tx)) + b"".join(self._s(x) for x in tx) + struct.pack("<i", 3) + b"\0\0\0\0" + struct.pack("<i", 0)
        a += b"\0" * 4 + struct.pack("<i", 0) + self._s("")
        langs = [("Infos", ""), ("English", "en"), ("German", "de")]
        a += struct.pack("<i", len(langs)) + b"".join(self._s(n) + self._s(c) + b"\0\0\0\0" for n, c in langs)
        return a

    def test_source_roundtrip(self):
        terms, langs = ug._i2_source(self._asset())
        self.assertEqual(terms["ATM_DEBT"], ["note", "Debt:", "Schulden:"])
        self.assertEqual([c for _, c in langs], ["", "en", "de"])

class TestTextureRules(unittest.TestCase):
    """the generic albedo / emission resolution, texture import flags, mips and the audit's row model (no Unity data)."""

    @staticmethod
    def shader(name, textures=(), colors=()):
        props = []
        for nm, desc in textures:
            props.append(types.SimpleNamespace(m_Name=nm, m_Description=desc, m_Type=4, m_DefTexture=types.SimpleNamespace(m_TexDim=2)))
        for nm, desc in colors:
            props.append(types.SimpleNamespace(m_Name=nm, m_Description=desc, m_Type=0, m_DefTexture=None))
        return types.SimpleNamespace(m_Name=name, m_ParsedForm=types.SimpleNamespace(m_Name=name, m_PropInfo=types.SimpleNamespace(m_Props=props)))

    @staticmethod
    def env(uid=None):
        return types.SimpleNamespace(m_Texture=types.SimpleNamespace())

    def texenv(self, *names):
        return [(nm, types.SimpleNamespace(m_Texture=types.SimpleNamespace(path_id=100 + i))) for i, nm in enumerate(names)]

    def test_known_names_and_shader_metadata(self):
        sh = self.shader("Custom/Albedo", [("_WeirdAlbedoSlot", "Albedo"), ("_NormalMap", "Normal Map")])
        props = self.texenv("_NormalMap", "_WeirdAlbedoSlot")
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(sh, props), props), "_WeirdAlbedoSlot")
        # a normal map is never the albedo, even if the shader has nothing better
        self.assertEqual(ug.albedo_candidates(self.shader("X", [("_NormalMap", "Normal Map")]), [("_NormalMap", None)])[-1], "_NormalMap")
        # URP naming + custom "_MainTexture"
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(self.shader("URP/Lit"), self.texenv("_BaseMap")), self.texenv("_BaseMap")), "_BaseMap")
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(self.shader("X"), self.texenv("_MainTexture")), self.texenv("_MainTexture")), "_MainTexture")

    def test_profile_override_wins(self):
        sh = self.shader("PSXEffects/PS1Shader", [("_MainTex", "Texture"), ("_DetailAlbedoMap", "Detail Texture")])
        props = self.texenv("_DetailAlbedoMap", "_MainTex")
        prof = {"textures": {"albedo": {"PSXEffects/PS1Shader": "_DetailAlbedoMap"}}}
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(sh, props, prof, "m"), props), "_DetailAlbedoMap")
        prof2 = {"textures": {"albedo_by_material": {"m": ["_DetailAlbedoMap"]}}}
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(sh, props, prof2, "m"), props), "_DetailAlbedoMap")
        self.assertEqual(ug.pick_texture_prop(ug.albedo_candidates(sh, props, prof2, "other"), props), "_MainTex")

    def test_emission_colour_is_the_shaders_own(self):
        sh = self.shader("PS1", [("_EmissionMap", "Emission Map")], [("_Color", "Color"), ("_Emission", "Emission")])
        cols = {"_Color": (0.5, 0.5, 0.5, 1), "_Emission": (0.7, 0.1, 0.1, 1), "_EmissionColor": (0, 0, 0, 1)}
        self.assertEqual(ug.pick_color_prop(sh, cols, "emission"), "_Emission")     # not _Color, not the stale _EmissionColor
        # no emission-named colour at all -> nothing (never a random colour)
        self.assertEqual(ug.pick_color_prop(sh, {"_Color": (1, 1, 1, 1)}, "emission"), "")
        self.assertEqual(ug.pick_color_prop(sh, {"_BaseColor": (0.2, 0.3, 0.4, 1)}, "albedo"), "_BaseColor")

    def test_vertex_colour_detection(self):
        self.assertTrue(ug.shader_uses_vertex_color("ProBuilder/UnlitVertexColor"))
        self.assertTrue(ug.shader_uses_vertex_color("Custom/Thing", ["_VERTEX_COLOR"]))
        self.assertTrue(ug.shader_uses_vertex_color("Standard", (), {"_VCol": 1.0}))
        self.assertTrue(ug.shader_uses_vertex_color("Custom/Thing", (), {}, [("_VertexColor", None)]))
        self.assertFalse(ug.shader_uses_vertex_color("Legacy Shaders/VertexLit"))
        self.assertFalse(ug.shader_uses_vertex_color("Standard"))
        self.assertFalse(ug.shader_uses_vertex_color("Standard", (), {"_VCol": 0.0}))

    def test_texture_import_flags(self):
        self.assertEqual(ug.texi_flags(True, 0, 1, 1, 0), 1 | 2 | 4 | ug.TEXI_LINEAR)
        self.assertEqual(ug.texi_flags(False, 2, 2, 2, 1), ug.TEXI_TRILINEAR | ug.TEXI_MIRROR)
        self.assertEqual(ug.texi_flags(False, 1, 0, 0, 1), 0)
        self.assertEqual(ug.texi_flags(False, 0, 0, 0, 1, ug.TEXI_LIGHTMAP), 4 | ug.TEXI_LIGHTMAP)

    def test_mip_levels(self):
        self.assertEqual(ug.mip_levels(512, 512, None), 10)
        self.assertEqual(ug.mip_levels(512, 512, 0), 10)
        self.assertEqual(ug.mip_levels(512, 512, 1), 1)
        self.assertEqual(ug.mip_levels(64, 64, 3), 3)
        self.assertEqual(ug.mip_levels(96, 64, 99), 7)
        self.assertEqual(ug.mip_levels(1, 1, 8), 1)

    def test_texture_stats(self):
        st = ug.texture_stats([dict(w=4, h=4, mips=3, flags=4 | 2 | ug.TEXI_LINEAR, srgb=False, src_w=8, src_h=8, capped=True),
                               dict(w=2, h=2, mips=1, flags=0, srgb=True, src_w=2, src_h=2)])
        self.assertEqual(st["count"], 2)
        self.assertEqual((st["point"], st["bilinear"], st["clamp"], st["repeat"], st["linear"], st["srgb"], st["with_mips"], st["downscaled"]),
                         (1, 1, 1, 1, 1, 1, 1, 1))

    def test_pp_overrides(self):
        tree = dict(active=1, enabled=dict(overrideState=1, value=1), intensity=dict(overrideState=1, value=0.0),
                    threshold=dict(overrideState=0, value=1.0), color=dict(overrideState=1, value=dict(r=1.0, g=0.5, b=0.25, a=1.0)), m_Name="")
        self.assertEqual(ug.pp_overrides(tree), {"intensity": 0.0, "color": dict(r=1.0, g=0.5, b=0.25, a=1.0)})

    def test_write_tsv_escapes(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.tsv")
        ug.write_tsv(p, ("a", "b"), [dict(a="x\ty\nz", b=["1", "2"])])
        with open(p, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(lines[0], "a\tb")
        self.assertEqual(lines[1], 'x y z\t["1", "2"]')
        os.unlink(p)
        os.rmdir(d)


@unittest.skipUnless(HAS_PIL, "Pillow not installed")
class TestDecodeTexture(unittest.TestCase):
    """the real _decode_texture keeps size, mips, filter / wrap / sRGB and reports forced caps."""

    def fake(self, w=8, h=4, filter_mode=0, wrap=0, mips=4, color_space=0):
        from PIL import Image
        img = Image.new("RGBA", (w, h))
        for x in range(w):
            for y in range(h):
                img.putpixel((x, y), (x * 8, y * 8, 7, 255 if x else 128))
        return types.SimpleNamespace(image=img, m_TextureSettings=types.SimpleNamespace(m_FilterMode=filter_mode, m_WrapU=wrap, m_WrapV=wrap),
                                     m_MipCount=mips, m_ColorSpace=color_space)

    def test_original_size_and_settings(self):
        r = ug._decode_texture(self.fake(), 0)
        self.assertEqual((r["w"], r["h"], r["mips"]), (8, 4, 4))
        self.assertFalse(r["capped"])
        self.assertEqual(r["flags"] & (ug.TEXI_LINEAR | 4), ug.TEXI_LINEAR | 4)
        self.assertEqual(len(r["data"]), (8 * 4 + 4 * 2 + 2 * 1 + 1 * 1) * 4)

    def test_forced_cap_is_reported(self):
        r = ug._decode_texture(self.fake(), 4)
        self.assertTrue(r["capped"])
        self.assertEqual((r["w"], r["h"], r["src_w"], r["src_h"]), (4, 2, 8, 4))
        self.assertEqual(r["mips"], 3)

    def test_no_mips_and_trilinear(self):
        r = ug._decode_texture(self.fake(mips=1, filter_mode=2, wrap=2, color_space=1), 0)
        self.assertEqual(r["mips"], 1)
        self.assertEqual(r["flags"] & (4 | ug.TEXI_TRILINEAR | ug.TEXI_MIRROR), ug.TEXI_TRILINEAR | ug.TEXI_MIRROR)
        self.assertTrue(r["srgb"])


def build_texworld(scene="texscene"):
    """one renderer per texture rule: custom albedo property, render-texture screen with fallback, render-texture screen with only an
    emissive colour, a profile override (two candidate properties), an untextured vertex-coloured mesh and a textured vertex-coloured mesh."""
    env = Env(scene)
    env.assets = [types.SimpleNamespace(externals=[])]
    f = scene
    for pid, name in ((1, "root"), (10, "alb"), (11, "rt"), (12, "emis"), (13, "prof"), (14, "vcol"), (15, "texvcol")):
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=True)
    for pid, g in ((101, 1), (110, 10), (111, 11), (112, 12), (113, 13), (114, 14), (115, 15)):
        env.add(f, pid, "Transform", m_GameObject=Pt(env, g), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 0, 0),
                m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    env.by_file[(scene, 3000)] = Obj(env, scene, 3000, "Mesh", dict(m_Name="Quad"))
    env.by_file[(scene, 3001)] = Obj(env, scene, 3001, "Mesh", dict(m_Name="ColQuad"))
    for g, mf, mr, mat in ((10, 210, 310, 401), (11, 211, 311, 402), (12, 212, 312, 403), (13, 213, 313, 404),
                           (14, 214, 314, 405), (15, 215, 315, 404)):
        env.add(f, mf, "MeshFilter", m_GameObject=Pt(env, g), m_Mesh=Pt(env, 3001 if g >= 14 else 3000))
        env.add(f, mr, "MeshRenderer", m_GameObject=Pt(env, g), m_Enabled=True, m_Materials=[Pt(env, mat)],
                m_StaticBatchInfo=types.SimpleNamespace(subMeshCount=0))

    def shader(pid, name, textures=(), colors=()):
        env.add(f, pid, "Shader", m_Name=name, m_ParsedForm=TestTextureRules.shader(name, textures, colors).m_ParsedForm)
    shader(501, "Custom/Albedo", [("_WeirdAlbedoSlot", "Albedo"), ("_NormalMap", "Normal Map")])
    shader(502, "Custom/Screen", [("_MainTex", "Texture"), ("_FallbackTex", "Fallback Texture")])
    shader(503, "Standard", [("_MainTex", "Albedo")], [("_Color", "Color"), ("_EmissionColor", "Emission")])
    shader(504, "Custom/TwoTextures", [("_MainTex", "Main Texture"), ("_AlbedoMap", "Albedo")])
    shader(505, "Custom/Plain", [("_MainTex", "Main Texture")], [("_Color", "Color")])

    def tex(pid, name):
        env.add(f, pid, "Texture2D", m_Name=name, m_Width=8, m_Height=8)
    for pid, name in ((601, "WeirdTex"), (602, "MainTex"), (603, "FallbackTex"), (604, "EmissiveTex"), (605, "AlbedoMapTex")):
        tex(pid, name)
    env.add(f, 900, "RenderTexture", m_Name="ScreenRT", m_Width=640, m_Height=480)

    def te(nm, ptr, scale=(1, 1), off=(0, 0)):
        return (nm, types.SimpleNamespace(m_Texture=ptr, m_Scale=types.SimpleNamespace(x=scale[0], y=scale[1]),
                                          m_Offset=types.SimpleNamespace(x=off[0], y=off[1])))

    def mat(pid, name, sh, texs, cols=None, floats=None):
        env.add(f, pid, "Material", m_Name=name, m_Shader=Pt(env, sh), m_CustomRenderQueue=-1, m_ShaderKeywords="",
                m_SavedProperties=types.SimpleNamespace(m_Floats=list((floats or {}).items()),
                                                        m_Colors=[(k, Col(*v)) for k, v in (cols or {"_Color": (1, 1, 1, 1)}).items()],
                                                        m_TexEnvs=texs))
    mat(401, "MatCustom", 501, [te("_NormalMap", Pt(env, 0)), te("_WeirdAlbedoSlot", Pt(env, 601))])
    mat(402, "MatScreen", 502, [te("_MainTex", Pt(env, 900)), te("_FallbackTex", Pt(env, 603))])
    mat(403, "MatEmisScreen", 503, [te("_MainTex", Pt(env, 900))], {"_Color": (1, 1, 1, 1), "_EmissionColor": (0.8, 0.1, 0.1, 1)})
    mat(404, "MatTwo", 504, [te("_MainTex", Pt(env, 602)), te("_AlbedoMap", Pt(env, 605))])
    mat(405, "MatPlain", 505, [], {"_Color": (0.6, 0.2, 0.1, 1.0)})
    return env


class FakeSceneUnityPy(FakeUnityPy):
    """like FakeUnityPy: the scene file it was built for returns the world, every other file an empty env."""

    def load(self, path):
        self.loaded.append(path)
        n = os.path.basename(path)
        if n == getattr(self.world, "name", ""):
            return self.world
        return Env(n)


class TestTextureExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for n in ("texscene", "sharedassets0.assets", "globalgamemanagers"):
            with open(os.path.join(self.dir, n), "wb") as fh:
                fh.write(n.encode())
        self.world = build_texworld()
        self.fake = FakeSceneUnityPy(self.world, self.dir)
        self.saved = (ug._unitypy, ug._decode_texture, ug._decode_audio, ug.scene_names, ug._mesh_from_unity, ug._decode_lightmap,
                      ug._text_generator, ug._mono_typetree, ug._font_atlas, ug._mesh_colour_meta)
        ug._unitypy = lambda: self.fake

        def mesh_cols(obj):
            m = fake_mesh_from_unity(obj)
            if getattr(obj, "m_Name", "") == "ColQuad":
                m["col"] = [(255, 0, 0, 255), (0, 255, 0, 128), (0, 0, 255, 255), (255, 255, 255, 255)]
            return m
        ug._mesh_from_unity = mesh_cols
        ug._mesh_colour_meta = lambda ptr: (dict(count=4, rgb_lo=[0.0, 0.0, 0.0], rgb_hi=[1.0, 1.0, 1.0], alpha_lo=0.5, alpha_hi=1.0)
                                            if getattr(ptr.read(), "m_Name", "") == "ColQuad" else None)
        ug._decode_texture = fake_decode_texture
        ug._decode_audio = lambda clip, rate_cap, data_dir="": None
        ug._decode_lightmap = fake_decode_lightmap
        ug.scene_names = lambda d: ["TexScene"]
        ug._text_generator = lambda d, v: object()
        ug._mono_typetree = lambda o, g, asm, ns, cls: o._d.get("tree", {})
        ug._font_atlas = fake_font_atlas
        self.addCleanup(self._restore)

    def _restore(self):
        (ug._unitypy, ug._decode_texture, ug._decode_audio, ug.scene_names, ug._mesh_from_unity, ug._decode_lightmap, ug._text_generator,
         ug._mono_typetree, ug._font_atlas, ug._mesh_colour_meta) = self.saved
        self.tmp.cleanup()

    def materials(self, data):
        s = ug.validate_pack(data)
        strs = s["STRS"][0].decode().split("\n")
        out = {}
        for i in range(s["MATS"][1]):
            w = struct.unpack_from("<24i", s["MATS"][0], i * 96)
            ti = s["TEXI"][0]
            name = strs[w[17]]
            tex = ""
            if w[0] >= 0:
                tw = struct.unpack_from("<8i", ti, w[0] * 32)
                tex = strs[tw[6]]
            out[name] = dict(tex=tex, cls=w[2], flags=w[3], color=tuple(round(x, 3) for x in struct.unpack_from("<4f", s["MATS"][0], i * 96 + 16)))
        return out

    def test_custom_albedo_property_is_found(self):
        data, rep = ug.export_scene(self.dir, "texscene")
        self.assertEqual(self.materials(data)["MatCustom"]["tex"], "WeirdTex")

    def test_render_texture_screen_uses_its_fallback_texture(self):
        data, rep = ug.export_scene(self.dir, "texscene")
        self.assertEqual(self.materials(data)["MatScreen"]["tex"], "FallbackTex")
        self.assertEqual(rep.get("screen_fallback_texture"), 1)

    def test_render_texture_screen_uses_its_emissive_colour(self):
        data, rep = ug.export_scene(self.dir, "texscene")
        m = self.materials(data)["MatEmisScreen"]
        self.assertEqual(m["tex"], "")
        self.assertEqual(m["color"], (0.8, 0.1, 0.1, 1.0))
        self.assertEqual(m["cls"], ug.CLASS_EMISSIVE)
        self.assertEqual(rep.get("screen_emissive_fallback"), 1)

    def test_profile_override(self):
        prof = {"textures": {"albedo": {"Custom/TwoTextures": "_AlbedoMap"}}}
        data, rep = ug.export_scene(self.dir, "texscene", profile=prof)
        self.assertEqual(self.materials(data)["MatTwo"]["tex"], "AlbedoMapTex")
        data2, _ = ug.export_scene(self.dir, "texscene")
        self.assertEqual(self.materials(data2)["MatTwo"]["tex"], "MainTex")

    def test_untextured_vertex_coloured_mesh_applies_vertex_colour(self):
        data, rep = ug.export_scene(self.dir, "texscene")
        m = self.materials(data)["MatPlain"]
        self.assertTrue(m["flags"] & ug.F_VCOL, "untextured mesh with vertex colours must set F_VCOL")
        self.assertEqual(m["color"], (0.6, 0.2, 0.1, 1.0))          # the material colour is still carried
        self.assertGreaterEqual(rep.get("materials_vertex_colour", 0), 1)
        s = ug.validate_pack(data)
        self.assertIn("VCOL", s)
        mesh = struct.unpack("<%di" % (8 * s["MESH"][1]), s["MESH"][0])
        self.assertTrue(any(mesh[i * 8 + 6] & 4 for i in range(s["MESH"][1])), "a mesh with colours sets MESH flag bit2")

    def test_textured_mesh_does_not_get_vertex_colour(self):
        data, _ = ug.export_scene(self.dir, "texscene")
        self.assertFalse(self.materials(data)["MatCustom"]["flags"] & ug.F_VCOL, "a textured material keeps its texture rule")

    def test_audit_look_source(self):
        rows, summ = ug.audit_scene(self.dir, "texscene")
        row = next(r for r in rows if r["material"] == "MatPlain")
        self.assertIn("vertex colour", row["look_source"])
        self.assertIn("vertex colours 4 verts", row["look_detail"])
        self.assertEqual(row["data_gap"], "")
        self.assertGreaterEqual(summ["renderers_with_vertex_colour"], 2)

    def test_audit_runtime_screen_data_gap(self):
        objs = {"classes": {
            "SlotScript": {"objects": [{"path": "Room/SlotMachine", "fields": {"screenTex": 1}}]},
            "CableScript": {"objects": [{"path": "Room/Screen/Cable Mask", "fields": {"texture": 1}}]},
        }}
        rows, summ = ug.audit_scene(self.dir, "texscene", objects=objs)
        self.assertEqual(summ["data_gaps"], [])                       # no screen renderer in this fixture
        self.assertEqual(ug.runtime_gap("Room/SlotMachine/TopScreen/Quad", ug.object_export_index(objs)), "SlotScript (runtime screenTex)")
        self.assertEqual(ug.runtime_gap("Room/Screen/Cable Mask", ug.object_export_index(objs)), "")

    def test_audit(self):
        rows, summ = ug.audit_scene(self.dir, "texscene")
        row = next(r for r in rows if r["material"] == "MatScreen" and r["texture_property"] == "_FallbackTex")
        self.assertEqual((row["texture_role"], row["carried"], row["renderer_textured"]), ("main", "yes (main)", "yes"))
        self.assertGreaterEqual(summ["exported_textured"], 3)
        self.assertGreaterEqual(summ["textures_gained"], 1)          # MatScreen: RenderTexture -> fallback texture
        self.assertIn("_MainTex", summ["texture_properties"])
        rt = next(r for r in rows if r["material"] == "MatScreen" and r["texture_property"] == "_MainTex")
        self.assertEqual((rt["texture_type"], rt["carried"]), ("RenderTexture", "no"))


@unittest.skipUnless(HAS_PIL and HAS_NUMPY, "Pillow / numpy not installed")
class TestPrefabIconFit(unittest.TestCase):
    """render_prefab_icons: a dict item with fit=true takes the centre / extent from the prefab's own mesh bounds (a renderer child is
    enough; the root has none here), plain string items keep the spec-wide centre / extent exactly."""

    def setUp(self):
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.env = Env("iconassets")
        f = "iconassets"
        with open(os.path.join(self.dir, f), "wb") as fh:
            fh.write(b"fake")
        self.env.add(f, 1, "GameObject", m_Name="CharmPrefab", m_IsActive=True)
        self.env.add(f, 101, "Transform", m_GameObject=Pt(self.env, 1), m_Father=Pt(self.env, 0), m_LocalPosition=V3(0, 0, 0),
                     m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
        self.env.add(f, 2, "GameObject", m_Name="MeshChild", m_IsActive=True,
                     m_Component=[types.SimpleNamespace(component=Pt(self.env, 201)), types.SimpleNamespace(component=Pt(self.env, 202))])
        self.env.add(f, 102, "Transform", m_GameObject=Pt(self.env, 2), m_Father=Pt(self.env, 101), m_LocalPosition=V3(0, 0, 0),
                     m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
        self.env.add(f, 601, "Mesh", m_Name="Quad")
        self.env.add(f, 201, "MeshFilter", m_GameObject=Pt(self.env, 2), m_Mesh=Pt(self.env, 601))
        self.env.add(f, 202, "MeshRenderer", m_GameObject=Pt(self.env, 2), m_Enabled=True, m_Materials=[Pt(self.env, 301)])
        self.env.add(f, 301, "Material", m_Name="Red", m_SavedProperties=types.SimpleNamespace(
            m_Floats=[], m_Colors=[], m_TexEnvs=[("_MainTex", types.SimpleNamespace(m_Texture=Pt(self.env, 501)))]))
        self.env.add(f, 501, "Texture2D", m_Name="RedTex", image=Image.new("RGBA", (2, 2), (255, 0, 0, 255)))
        self.fake = FakeSceneUnityPy(self.env, self.dir)
        self.saved = (ug._unitypy, ug._mesh_from_unity)
        ug._unitypy = lambda: self.fake
        # a quad at x 2..4, y 1..3 in prefab space: completely outside the spec-wide centre (0, 0) / extent 2
        ug._mesh_from_unity = lambda o: dict(v=[(2, 1, 0), (4, 1, 0), (4, 3, 0), (2, 3, 0)], n=[(0, 0, -1)] * 4,
                                             uv=[(0, 0), (1, 0), (1, 1), (0, 1)], col=None, subs=[[0, 1, 2, 0, 2, 3]])
        self.addCleanup(self._restore)

    def _restore(self):
        ug._unitypy, ug._mesh_from_unity = self.saved
        self.tmp.cleanup()

    def _icons(self, items):
        return ug.render_prefab_icons(self.dir, dict(file="iconassets", size=16, center=(0, 0), extent=2, items=items), log=lambda *a: None)

    def test_fit_uses_mesh_bounds_and_pad(self):
        plain = self._icons({"Plain": "CharmPrefab"})["Plain"]
        self.assertIsNone(plain.getbbox(), "a string item must keep the spec-wide centre / extent")
        fit = self._icons({"Fit": {"prefab": "CharmPrefab", "fit": True, "pad": 0.0}})["Fit"]
        self.assertEqual(fit.getbbox(), (0, 0, 16, 16), "fit centres on the child mesh and fills the icon")
        self.assertEqual(fit.getpixel((8, 8)), (255, 0, 0, 255))
        padded = self._icons({"Fit": {"prefab": "CharmPrefab", "fit": True, "pad": 0.1}})["Fit"]
        self.assertEqual(padded.getpixel((8, 8)), (255, 0, 0, 255))
        self.assertEqual(padded.getpixel((0, 0))[3], 0, "pad widens the square, leaving a transparent border")
        self.assertEqual(fit.getpixel((0, 0)), (255, 0, 0, 255))


class TestRealInstall(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CLOVERPIT_DATA"), "CLOVERPIT_DATA not set (BYOG: no game data in the repo)")
    def test_cloverpit_main_room(self):
        d = os.environ["CLOVERPIT_DATA"]
        inv = ug.inventory(d)
        self.assertEqual(len(inv["scenes"]), 3)
        self.assertEqual(ug.pick_scene(inv), "level2")
        prof = ug.load_profile("cloverpit")
        data, rep = ug.export_scene(d, "auto", profile=prof)
        s = ug.validate_pack(data)
        c = json.loads(s["INDX"][0])["counts"]
        self.assertGreater(c["nodes"], 400)
        self.assertGreater(c["meshes"], 50)
        self.assertGreater(c["textures"], 50)
        self.assertLess(len(data), ug.MAX_PACK)
        self.assertGreater(c.get("texts", 0), 0)                        # only the slot machine texts survive the profile keep_prefixes (HUD / dummy texts are dropped)
        # PROF = the CloverPit profile + the auto-detected player camera (scale 1.6 / 6.0, spawn at the camera, lever / grid keys)
        p = json.loads(s["PROF"][0])
        self.assertAlmostEqual(p["scale"], 1.6 / 6.0, 5)
        self.assertEqual(p["camera"]["name"], "Camera Game")
        self.assertEqual(p["spawn"], {"pos": [0.0, 0.0, 0.0], "yaw": 0.0})
        self.assertEqual(p["lever"]["node"], "Cube.004")
        self.assertEqual(p["grid"]["cols"], 5)
        self.assertEqual(rep["extra_textures_missing"], [])
        self.assertGreater(rep["skinned_exported"], 0)                  # static bake of the scene pose
        self.assertGreater(rep["skinned_skipped_secondary_camera"], 0)  # reel symbols / UI models render into a RenderTexture
        self.assertGreater(rep.get("texts_hidden_profile", 0), 0)
        self.assertGreater(c.get("texts", 0), 20)                       # world-space TMP texts (HUD overlay texts are skipped)
        # split packs: every referenced clip is present, every file <= 95 MB, MANI lists the AUDIO packs
        self.assertGreaterEqual(rep["audio_count"], 300)
        self.assertEqual(rep["audio_failed"], [])
        self.assertTrue(rep["parts"])
        self.assertEqual([p["kind"] for p in rep["parts"]], ["audio"] * len(rep["parts"]))
        for p in rep["parts"]:
            self.assertLessEqual(p["size"], 95 * 1024 * 1024)
            self.assertEqual(len(p["sha"]), 40)
        self.assertLessEqual(len(data), 95 * 1024 * 1024)
        # ENV = the scene's own RenderSettings (level2): flat ambient, linear player, linear fog 15..30, full reflections
        iw = struct.unpack("<5i", s["ENV "][0][:20])
        fw = struct.unpack("<%df" % ug.ENV_W, s["ENV "][0])
        names = s["STRS"][0].decode().split("\n")
        self.assertEqual(iw[:5], (ug.AMBIENT_FLAT, 1, iw[2], 1, ug.FOG_LINEAR))
        self.assertEqual(names[iw[2]], "Default-Skybox")
        self.assertAlmostEqual(fw[12], 1.0, 5)
        self.assertAlmostEqual(fw[13], 0.5647059, 4)                    # m_AmbientSkyColor (flat "Ambient Color")
        self.assertAlmostEqual(fw[9], 0.01, 5)
        self.assertAlmostEqual(fw[10], 15.0, 4)
        self.assertAlmostEqual(fw[11], 30.0, 4)
        self.assertAlmostEqual(fw[25], 1.0, 5)
        self.assertEqual(c["lights"], 6)                                # the disabled alarm siren light is not exported
        again, _ = ug.export_scene(d, "auto", profile=prof)

        # DATA: the game's serialized data objects travel in the pack; 5 values cross-checked against the slot rules
        self.assertGreater(c.get("data_classes", 0), 100)
        self.assertGreater(c.get("data_objects", 0), 1000)
        self.assertGreater(c.get("data_fields", 0), 20000)
        dm = ug.decode_data_section(s["DATA"][0], names)
        dcls = {x["name"]: x for x in dm["classes"]}
        master = dcls["Panik.Master"]["objects"][0]["fields"]
        self.assertEqual(master["SCORE_PATTERNS_INSIDE_JACKPOT"], 1)         # rules_slot: jackpot x10 (not x20)
        slot = dcls["SlotMachineScript"]["objects"][0]["fields"]
        self.assertEqual(slot["columnsRectTr"], 5)                            # rules_slot: 5 columns
        self.assertEqual(slot["scoreSquares"], 15)                            # rules_slot: 15 cells
        self.assertEqual(slot["replacementSquaresRectTr"], 15)
        kinds = {o["fields"].get("kind") for o in dcls["SymbolScript"]["objects"]}
        self.assertTrue(set(range(7)).issubset(kinds))                        # rules_slot: lemon..seven = 7 playable symbols
        # texture fidelity: original size, source mip chains (point filtered pixel art keeps them), Point filter, sRGB
        st = rep["textures_stats"]
        self.assertEqual(rep["textures_capped"], [])
        self.assertGreaterEqual(st["max_src"][0], 1024)
        self.assertGreater(st["with_mips"], 90)
        self.assertGreater(st["point"], 90)
        self.assertGreaterEqual(st["srgb"], 90)
        matb = s["MATS"][0]
        lamp = next(struct.unpack_from("<24i", matb, i * 96) for i in range(s["MATS"][1]) if names[struct.unpack_from("<24i", matb, i * 96)[17]] == "MatLamp")
        self.assertGreater(lamp[1], -1)                                  # _Emission (0.66) now selected over the stale _EmissionColor (0)
        # audit: 541 of the 568 exported renderers already carried their _MainTex; the 27 without are solid-colour / runtime screens
        rows, summ = ug.audit_scene(d, "auto", profile=ug.load_profile("cloverpit"))
        self.assertEqual(summ["exported_renderers"], c["nodes"] - rep["skinned_exported"])
        self.assertGreater(summ["exported_textured"], 500)
        self.assertEqual(summ["exported_untextured"], 27)
        self.assertEqual(summ["textures_gained"], 0)
        self.assertGreaterEqual(summ["renderers_with_vertex_colour"], 1)
        untextured = {r["path"]: r for r in rows if r["renderer_textured"] == "no" and r["node_exported"] == "yes"}
        self.assertEqual(len(untextured), 27)
        self.assertIn("vertex colour", untextured["Room/SLOT TABLE/SlotMachine/MeshHolder/EFFECTS/JackpotGlowHolder/Scaler/Bouncer/GlowMesh"]["look_source"])
        self.assertIn("invisible", untextured["Camera Game/Canvas/Main Menu/Shifter/Scaler/Button (0)/Cube"]["look_source"])
        self.assertEqual(rep.get("materials_vertex_colour", 0) >= 1, True)
        again, _ = ug.export_scene(d, "auto")
        self.assertEqual(hashlib.sha1(data).hexdigest(), hashlib.sha1(again).hexdigest())
        print("\nCloverPit level2: %s, %d bytes, report %s" % (c, len(data), json.dumps(rep, sort_keys=True)))



class FrozenBundle(unittest.TestCase):
    def test_spec_and_requirements_bundle_unitypy(self):
        """beta.9 shipped without UnityPy ('UnityPy is required' in the frozen CloverPit build): spec collects it, requirements pin it, --unity-smoke exists"""
        here = os.path.dirname(os.path.abspath(__file__))
        spec = open(os.path.join(here, "packaging", "gsvr.spec"), encoding="utf-8").read()
        req = open(os.path.join(here, "packaging", "requirements-build.txt"), encoding="utf-8").read()
        main = open(os.path.join(here, "gsvr_main.py"), encoding="utf-8").read()
        bat = open(os.path.join(here, "packaging", "build_windows.bat"), encoding="utf-8").read()
        for pkg in ("UnityPy", "texture2ddecoder", "etcpak", "astc_encoder", "brotli", "lz4", "archspec"):
            self.assertIn('"%s"' % pkg, spec)
        for pin in ("UnityPy==1.25.4", "texture2ddecoder==1.0.6", "etcpak==0.9.15", "astc_encoder_py==0.1.12", "brotli==1.2.0", "lz4==4.4.5", "archspec==0.2.6"):
            self.assertIn(pin, req)
        self.assertIn("collect_all", spec)
        self.assertIn("--unity-smoke", main)
        self.assertIn("--unity-smoke", bat)

    def test_spec_bundles_profiles_and_typetree_generator(self):
        """beta.9 staging: no unitygame_profiles/*.json and no TypeTreeGeneratorAPI in the frozen build -> CloverPit pack without PROF / DATA / TEXT
        (live client: machine unrecognisable, nothing to press). Spec bundles both, requirements pin TTG, the smoke checks both, build() refuses."""
        here = os.path.dirname(os.path.abspath(__file__))
        spec = open(os.path.join(here, "packaging", "gsvr.spec"), encoding="utf-8").read()
        req = open(os.path.join(here, "packaging", "requirements-build.txt"), encoding="utf-8").read()
        main = open(os.path.join(here, "gsvr_main.py"), encoding="utf-8").read()
        self.assertIn('"TypeTreeGeneratorAPI"', spec)
        self.assertIn("UNITY_PROFILES", spec)
        self.assertIn('"unitygame_profiles")', spec)
        self.assertIn("TypeTreeGeneratorAPI==0.0.10", req)
        self.assertIn('UNITY_HIDDEN += ["numpy"]', spec)
        self.assertIn("numpy==", req)
        self.assertIn('load_profile("cloverpit")', main)
        self.assertTrue(ug.load_profile("cloverpit").get("lever"))

    def test_build_refuses_without_profile(self):
        old = ug.PROFILE_DIR
        try:
            ug.PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "no_such_dir")
            with tempfile.TemporaryDirectory() as td:
                root = os.path.join(td, "CloverPit"); os.makedirs(os.path.join(root, "CloverPit_Data"))
                open(os.path.join(root, "CloverPit_Data", "globalgamemanagers"), "wb").close()
                with self.assertRaises(RuntimeError) as cm:
                    ug.CompanionBuilder().build(td, "unity.cloverpit.main", root, log=lambda *a: None)
                self.assertIn("profile", str(cm.exception))
        finally:
            ug.PROFILE_DIR = old

class TestAmbientProbe(unittest.TestCase):
    def test_zero_probe(self):
        rs = types.SimpleNamespace(m_AmbientProbe={"sh[%2d]" % i: 0.0 for i in range(27)}, m_UseRadianceAmbientProbe=0)
        self.assertTrue(ug.ambient_probe_zero(rs))

    def test_nonzero_or_missing_probe(self):
        sh = {"sh[%2d]" % i: 0.0 for i in range(27)}
        sh["sh[ 0]"] = 0.5
        self.assertFalse(ug.ambient_probe_zero(types.SimpleNamespace(m_AmbientProbe=sh, m_UseRadianceAmbientProbe=0)))
        self.assertFalse(ug.ambient_probe_zero(types.SimpleNamespace(m_UseRadianceAmbientProbe=0)))
        self.assertFalse(ug.ambient_probe_zero(types.SimpleNamespace(m_AmbientProbe={"sh[%2d]" % i: 0.0 for i in range(27)}, m_UseRadianceAmbientProbe=1)))

    def test_ps1shader_vertex_colour(self):
        self.assertTrue(ug.shader_uses_vertex_color("PSXEffects/PS1Shader"))


class TestRectLocalPos(unittest.TestCase):
    def test_non_rect_parent_uses_anchored_position(self):
        tr = {1: dict(father=0, p=(0, 0, 0)), 2: dict(father=1, rect=True, p=(0.0, 0.0, 0.25), sd=(1.5, 0.4), pv=(0.5, 0.5), amin=(0, 0), amax=(0, 0), ap=(0.387, 2.784))}
        self.assertEqual(ug.rect_local_pos(tr, 2), (0.387, 2.784, 0.25))

    def test_rect_parent_anchor_and_pivot(self):
        tr = {1: dict(father=0, rect=True, p=(0, 0, 0), sd=(2.0, 1.0), pv=(0.5, 0.5), amin=(0, 0), amax=(0, 0), ap=(0.0, 0.0)),
              2: dict(father=1, rect=True, p=(9.0, 9.0, 0.0), sd=(0.0, 0.0), pv=(0.0, 1.0), amin=(0.0, 1.0), amax=(0.0, 1.0), ap=(0.1, -0.1))}
        x, y, z = ug.rect_local_pos(tr, 2)              # top-left anchor of a 2 x 1 parent centred on its pivot: (-1, 0.5) + ap
        self.assertAlmostEqual(x, -0.9); self.assertAlmostEqual(y, 0.4); self.assertEqual(z, 0.0)

    def test_stretch_parent_size(self):
        tr = {1: dict(father=0, rect=True, p=(0, 0, 0), sd=(1.4, 1.1), pv=(0.5, 0.5), amin=(0, 0), amax=(0, 0), ap=(0, 0)),
              2: dict(father=1, rect=True, p=(0, 0, 0), sd=(0.0, 0.025), pv=(0.5, 0.5), amin=(0, 0), amax=(1, 1), ap=(0.0, 0.0125))}
        self.assertEqual(ug.rect_size_of(tr, 2), (1.4, 1.125))
        x, y, _ = ug.rect_local_pos(tr, 2)
        self.assertAlmostEqual(x, 0.0); self.assertAlmostEqual(y, 0.0125)

    def test_plain_transform_unchanged(self):
        tr = {1: dict(father=0, p=(1.0, 2.0, 3.0))}
        self.assertEqual(ug.rect_local_pos(tr, 1), (1.0, 2.0, 3.0))
class TestSkinnedBake(unittest.TestCase):
    """SkinnedMeshRenderer -> static world-space bake (bake_skinned_mesh / mat4_rows): bind pose order, one / two bones, rigid fallback."""

    def test_bind_pose_row_major(self):
        bp = types.SimpleNamespace(**{"e%d%d" % (i, j): float(i * 4 + j) for i in range(4) for j in range(4)})
        self.assertEqual(ug.mat4_rows(bp), [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11], [12, 13, 14, 15]])
        flat = [1, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 4, 0, 0, 0, 1]
        self.assertEqual(ug.mat4_rows(flat), [[1, 0, 0, 2], [0, 1, 0, 3], [0, 0, 1, 4], [0, 0, 0, 1]])
        self.assertEqual(ug.mat4_rows([flat[0:4], flat[4:8], flat[8:12], flat[12:16]]), ug.mat4_rows(flat))

    def _mesh(self, bi, bw):
        return dict(v=[(1, 0, 0), (0, 1, 0)], n=[(0, 0, 1), (0, 0, 1)], uv=[(0, 0), (1, 1)], col=None, subs=[[0, 1, 0]], bi=bi, bw=bw)

    def test_one_bone_translation_bindpose(self):
        bind = [[1, 0, 0, 2], [0, 1, 0, 3], [0, 0, 1, 4], [0, 0, 0, 1]]
        out = ug.bake_skinned_mesh(self._mesh([(0, 0, 0, 0)] * 2, [(1, 0, 0, 0)] * 2), [ug.mat_identity()], [bind], ug.mat_identity())
        self.assertEqual(tuple(round(x, 6) for x in out["v"][0]), (3, 3, 4))          # v + bind translation
        self.assertEqual(tuple(round(x, 6) for x in out["v"][1]), (2, 4, 4))
        self.assertEqual(tuple(round(x, 6) for x in out["n"][0]), (0, 0, 1))
        self.assertNotIn("bi", out)
        self.assertNotIn("bw", out)

    def test_two_bones_half_half(self):
        bone0, bone1 = ug.mat_trs((2, 0, 0), (0, 0, 0, 1), (1, 1, 1)), ug.mat_trs((6, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        out = ug.bake_skinned_mesh(self._mesh([(0, 1, 0, 0)] * 2, [(0.5, 0.5, 0, 0)] * 2), [bone0, bone1],
                                   [ug.mat_identity(), ug.mat_identity()], ug.mat_identity())
        self.assertEqual(tuple(round(x, 6) for x in out["v"][0]), (5, 0, 0))          # 0.5 * (2 + 1) + 0.5 * (6 + 1)
        self.assertEqual(tuple(round(x, 6) for x in out["v"][1]), (4, 1, 0))

    def test_normals_weighted_and_renormalised(self):
        rot90 = [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]]           # about X: (0, 0, 1) -> (0, -1, 0)
        mesh = dict(v=[(0, 0, 0)], n=[(0, 0, 1)], uv=None, col=None, subs=[[0, 0, 0]], bi=[(0, 1, 0, 0)], bw=[(0.5, 0.5, 0, 0)])
        out = ug.bake_skinned_mesh(mesh, [ug.mat_identity(), rot90], [ug.mat_identity(), ug.mat_identity()], ug.mat_identity())
        self.assertEqual(tuple(round(x, 6) for x in out["n"][0]), (0, round(-math.sqrt(0.5), 6), round(math.sqrt(0.5), 6)))

    def test_no_bone_rigid_fallback(self):
        rigid = ug.mat_trs((5, 6, 7), (0, 0, 0, 1), (1, 1, 1))
        for bi, bw, bones in ((None, None, [rigid]), ([(0, 0, 0, 0)] * 2, [(1, 0, 0, 0)] * 2, [])):
            out = ug.bake_skinned_mesh(self._mesh(bi, bw), bones, [ug.mat_identity()], rigid)
            self.assertEqual(tuple(round(x, 6) for x in out["v"][0]), (6, 6, 7))      # World(renderer) * v, no bone data
            self.assertEqual(tuple(round(x, 6) for x in out["v"][1]), (5, 7, 7))


class TestSkinnedExport(Fixture):
    """export_scene_once exports SkinnedMeshRenderer nodes baked world-space with an identity node transform; secondary cameras skip."""

    def add_skinned(self, pid, name, parent=0, camera=False):
        env, f = self.fake.world, "level0"
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=True)
        env.add(f, pid + 100, "Transform", m_GameObject=Pt(env, pid), m_Father=Pt(env, parent), m_LocalPosition=V3(0, 0, 0),
                m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
        env.add(f, pid + 200, "Mesh", m_Name=name + "Mesh",
                m_BindPose=[[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]], m_Shapes=None)
        env.add(f, pid + 300, "SkinnedMeshRenderer", m_GameObject=Pt(env, pid), m_Enabled=True, m_Mesh=Pt(env, pid + 200),
                m_Materials=[Pt(env, 301)], m_Bones=[Pt(env, 131)])
        if camera:
            env.add(f, pid + 400, "Camera", m_GameObject=Pt(env, pid), m_Enabled=True, orthographic=True, m_TargetTexture=types.SimpleNamespace(path_id=0))

    def test_baked_node_identity_and_secondary_camera(self):
        env, f = self.fake.world, "level0"
        env.add(f, 31, "GameObject", m_Name="bone", m_IsActive=True)
        env.add(f, 131, "Transform", m_GameObject=Pt(env, 31), m_Father=Pt(env, 0), m_LocalPosition=V3(2, 0, 0),
                m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
        ug._mesh_from_unity = lambda o: dict(v=[(1, 0, 0)], n=[(0, 0, 1)], uv=[(0, 0)], col=None, subs=[[0, 0, 0]],
                                             bi=[(0, 0, 0, 0)], bw=[(1, 0, 0, 0)])
        self.add_skinned(70, "skinned")
        data, rep = ug.export_scene(self.dir, "level0")
        s = ug.validate_pack(data)
        self.assertEqual(rep["skinned_exported"], 1)
        self.assertEqual(rep["skipped_skinned"], 0)
        names = s["STRS"][0].decode().split("\n")
        nw = struct.unpack("<%di" % (s["NODE"][1] * ug.NODE_W), s["NODE"][0])
        nf = struct.unpack("<%df" % (s["NODE"][1] * ug.NODE_W), s["NODE"][0])
        n = next(i for i in range(s["NODE"][1]) if names[nw[i * ug.NODE_W + 4]] == "skinned")
        self.assertEqual(tuple(round(x, 5) for x in nf[n * ug.NODE_W + 6:n * ug.NODE_W + 9]), (0, 0, 0))
        self.assertEqual(tuple(round(x, 5) for x in nf[n * ug.NODE_W + 13:n * ug.NODE_W + 16]), (1, 1, 1))
        mesh = nw[n * ug.NODE_W]
        mv = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
        fv = mv[mesh * ug.MESH_W]
        self.assertEqual(tuple(round(x, 5) for x in struct.unpack("<3f", s["VPOS"][0][fv * 12:fv * 12 + 12])), (3, 0, 0))
        # a skinned model below an orthographic (RenderTexture) camera is not part of the 3D scene
        self.add_skinned(80, "reel", camera=True)
        data2, rep2 = ug.export_scene(self.dir, "level0")
        self.assertEqual(rep2["skinned_exported"], 1)
        self.assertEqual(rep2["skinned_skipped_secondary_camera"], 1)
        self.assertEqual(rep2["skipped_skinned"], 1)
        self.assertNotIn("reel", ug.validate_pack(data2)["STRS"][0].decode().split("\n"))


if __name__ == "__main__":
    unittest.main()
