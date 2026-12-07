"""unitygame (generic Unity game -> GUP1 pack converter): pure helpers + an end-to-end export of a tiny synthetic Unity-like scene that THIS FILE
generates (a fake UnityPy object model: no game data, no UnityPy needed) + the companion route of models=unity.<game>.<scene> (in-process companion,
same fixture). The real-install test runs only with CLOVERPIT_DATA=<.../CloverPit_Data>.

  cd companion && python3 -I -m unittest discover -p "test_unitygame.py"
"""
import hashlib
import base64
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

try:                                                           # bdd825751: CompanionBuilder.build() refuses without TypeTreeGeneratorAPI; the fixture stubs the generator itself
    import TypeTreeGeneratorAPI  # noqa: F401
except ImportError:
    sys.modules["TypeTreeGeneratorAPI"] = types.ModuleType("TypeTreeGeneratorAPI")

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


class OffsetPtr:
    """UnityPy's OffsetPtr: unitygame._optr only unwraps objects whose type is literally named OffsetPtr."""
    def __init__(self, data):
        self.data = data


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
    env.add(f, 230, "CapsuleCollider", m_GameObject=Pt(env, 2), m_Enabled=True, m_IsTrigger=True, m_Center=V3(0, 1, 0), m_Radius=0.35, m_Height=1.8, m_Direction=1)
    env.add(f, 231, "SphereCollider", m_GameObject=Pt(env, 3), m_Enabled=True, m_IsTrigger=False, m_Center=V3(0, 0.25, 0), m_Radius=0.75)
    env.add(f, 232, "Rigidbody", m_GameObject=Pt(env, 3), m_Enabled=True, m_Mass=2.5, m_Drag=0.1, m_AngularDrag=0.15, m_UseGravity=True,
            m_IsKinematic=False, m_DetectCollisions=True, m_Constraints=112, m_CollisionDetectionMode=1, m_Interpolation=2,
            m_MaxAngularVelocity=7.0, m_MaxDepenetrationVelocity=1.0, m_SleepThreshold=0.005)
    env.add(f, 233, "HingeJoint", m_GameObject=Pt(env, 2), m_Enabled=True, m_ConnectedBody=Pt(env, 232), m_EnablePreprocessing=True,
            m_EnableCollision=False, m_AutoConfigureConnectedAnchor=True, m_Anchor=V3(0, 0.5, 0), m_ConnectedAnchor=V3(0, -0.5, 0),
            m_Axis=V3(0, 1, 0), m_SecondaryAxis=V3(1, 0, 0), m_BreakForce=100.0, m_BreakTorque=20.0, m_MassScale=1.0, m_ConnectedMassScale=0.5,
            m_Limits=types.SimpleNamespace(m_Min=-45.0, m_Max=45.0), m_Spring=types.SimpleNamespace(m_Spring=10.0, m_Damper=1.0, m_TargetPosition=5.0),
            m_Motor=types.SimpleNamespace(m_TargetVelocity=30.0))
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


def build_prefab_env(scene="sharedassets1.assets"):
    """prefab asset file (not a level): DungeonRoom (Floor mesh + Torch box collider + inactive Hidden mesh) and Props (Barrel mesh sharing
    Floor's mesh); a renderer-less NoVisual root must be skipped. All prefab meshes share one Mesh / Material / Texture asset."""
    env = Env(scene)
    f = scene

    def go(pid, name, active=True):
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=active)

    def tf(pid, g, father, p, q=(0, 0, 0, 1), s=(1, 1, 1)):
        env.add(f, pid, "Transform", m_GameObject=Pt(env, g), m_Father=Pt(env, father), m_LocalPosition=V3(*p), m_LocalRotation=Q4(*q), m_LocalScale=V3(*s))

    env.add(f, 401, "Shader", m_Name="Standard", m_ParsedForm=None)
    tex = types.SimpleNamespace(m_Texture=Pt(env, 501), m_Scale=types.SimpleNamespace(x=1.0, y=1.0), m_Offset=types.SimpleNamespace(x=0.0, y=0.0))
    env.add(f, 502, "Texture2D", m_Name="PrefabTex")
    env.add(f, 301, "Material", m_Name="PrefabMat", m_Shader=Pt(env, 401), m_CustomRenderQueue=-1, m_ShaderKeywords="",
            m_SavedProperties=types.SimpleNamespace(m_Floats=[("_Cutoff", 0.5)], m_Colors=[("_Color", Col(1, 1, 1, 1))], m_TexEnvs=[("_MainTex", tex)]))
    env.add(f, 601, "Mesh", m_Name="PrefabQuad")
    go(900, "DungeonRoom"); tf(1900, 900, 0, (1, 2, 3))
    go(901, "Floor"); tf(1901, 901, 1900, (0, 0, 0), (0, 0.7071068, 0, 0.7071068), (2, 2, 2))
    env.add(f, 911, "MeshFilter", m_GameObject=Pt(env, 901), m_Mesh=Pt(env, 601))
    env.add(f, 912, "MeshRenderer", m_GameObject=Pt(env, 901), m_Enabled=True, m_Materials=[Pt(env, 301)])
    env.add(f, 913, "MeshCollider", m_GameObject=Pt(env, 901), m_Enabled=True)
    go(902, "Torch"); tf(1902, 902, 1900, (0.5, 1, 0))
    env.add(f, 921, "BoxCollider", m_GameObject=Pt(env, 902), m_Enabled=True, m_IsTrigger=False, m_Center=V3(0, 0.5, 0), m_Size=V3(0.25, 1, 0.25))
    go(903, "Hidden", active=False); tf(1903, 903, 1900, (0, 2, 0))
    env.add(f, 931, "MeshFilter", m_GameObject=Pt(env, 903), m_Mesh=Pt(env, 601))
    env.add(f, 932, "MeshRenderer", m_GameObject=Pt(env, 903), m_Enabled=True, m_Materials=[Pt(env, 301)])
    go(920, "Props"); tf(1920, 920, 0, (5, 0, 0))
    go(921, "Barrel"); tf(1921, 921, 1920, (0, 0.5, 0), s=(0.5, 1, 0.5))
    env.add(f, 941, "MeshFilter", m_GameObject=Pt(env, 921), m_Mesh=Pt(env, 601))
    env.add(f, 942, "MeshRenderer", m_GameObject=Pt(env, 921), m_Enabled=True, m_Materials=[Pt(env, 301)])
    go(930, "NoVisual"); tf(1930, 930, 0, (9, 9, 9))
    go(940, "TriggerZone"); tf(1940, 940, 0, (-2, 0, 0))
    env.add(f, 951, "BoxCollider", m_GameObject=Pt(env, 940), m_Enabled=True, m_IsTrigger=False, m_Center=V3(0, 3, 0), m_Size=V3(8, 6, 8))
    return env


def build_bundle_env(scene="streamingbundle"):
    """one prefab root from a plain StreamingAssets AssetBundle: BundleProp > Body (mesh + renderer + box collider)."""
    env = Env(scene)
    f = scene

    def go(pid, name):
        env.add(f, pid, "GameObject", m_Name=name, m_IsActive=True)

    def tf(pid, g, father, p):
        env.add(f, pid, "Transform", m_GameObject=Pt(env, g), m_Father=Pt(env, father), m_LocalPosition=V3(*p), m_LocalRotation=Q4(0, 0, 0, 1),
                m_LocalScale=V3(1, 1, 1))

    env.add(f, 401, "Shader", m_Name="Standard", m_ParsedForm=None)
    env.add(f, 501, "Texture2D", m_Name="BundleTex")
    tex = types.SimpleNamespace(m_Texture=Pt(env, 501), m_Scale=types.SimpleNamespace(x=1.0, y=1.0), m_Offset=types.SimpleNamespace(x=0.0, y=0.0))
    env.add(f, 301, "Material", m_Name="BundleMat", m_Shader=Pt(env, 401), m_CustomRenderQueue=-1, m_ShaderKeywords="",
            m_SavedProperties=types.SimpleNamespace(m_Floats=[], m_Colors=[("_Color", Col(1, 1, 1, 1))], m_TexEnvs=[("_MainTex", tex)]))
    env.add(f, 601, "Mesh", m_Name="BundleMesh")
    go(900, "BundleProp"); tf(1900, 900, 0, (3, 0, 0))
    go(901, "Body"); tf(1901, 901, 1900, (0, 0.5, 0))
    env.add(f, 911, "MeshFilter", m_GameObject=Pt(env, 901), m_Mesh=Pt(env, 601))
    env.add(f, 912, "MeshRenderer", m_GameObject=Pt(env, 901), m_Enabled=True, m_Materials=[Pt(env, 301)])
    env.add(f, 913, "BoxCollider", m_GameObject=Pt(env, 901), m_Enabled=True, m_IsTrigger=False, m_Center=V3(0, 0, 0), m_Size=V3(1, 1, 1))
    return env


def build_empty_world(scene="level0"):
    """Subnautica-like serialized scene: one pre-start GameObject, no renderers; the content only arrives through bundles."""
    env = Env(scene)
    f = scene
    env.add(f, 1, "GameObject", m_Name="PreStartScreen", m_IsActive=True)
    env.add(f, 101, "Transform", m_GameObject=Pt(env, 1), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 0, 0), m_LocalRotation=Q4(0, 0, 0, 1),
            m_LocalScale=V3(1, 1, 1))
    return env


# ───────────────────────── synthetic Addressables catalogs (JSON + binary + content state) ─────────────────────────
def _cat_ascii(s):
    b = str(s).encode("ascii")
    return bytes([0]) + struct.pack("<i", len(b)) + b


def build_catalog_json(path, addresses, bundle_internal, asset_internal="Assets/Foo.prefab"):
    """write a minimal Addressables 1.x JSON catalog: every address -> asset location -> one bundle location."""
    addresses = list(addresses)
    internal_ids = [asset_internal, bundle_internal]
    providers = ["UnityEngine.ResourceManagement.ResourceProviders.BundledAssetProvider",
                 "UnityEngine.ResourceManagement.ResourceProviders.AssetBundleProvider"]
    keys = addresses + [bundle_internal]
    key_blob, key_offsets = struct.pack("<i", len(keys)), []
    for k in keys:
        key_offsets.append(len(key_blob))
        key_blob += _cat_ascii(k)
    buckets = [i for i in range(len(keys))]
    entry_count = len(addresses) + 1
    bucket_blob = struct.pack("<i", len(keys))
    for i, off in enumerate(key_offsets):
        ents = list(range(len(addresses))) if i < len(addresses) else [len(addresses)]
        bucket_blob += struct.pack("<ii", off, len(ents)) + struct.pack("<%di" % len(ents), *ents)
    entry_blob = struct.pack("<i", entry_count)
    for i in range(len(addresses)):
        entry_blob += struct.pack("<7i", 0, 0, len(addresses), 0, -1, i, 0)
    entry_blob += struct.pack("<7i", 1, 1, -1, 0, -1, len(addresses), 1)
    doc = dict(m_LocatorId="TestCatalog", m_BuildResultHash="0123456789abcdef0123456789abcdef",
               m_ProviderIds=providers, m_InternalIds=internal_ids,
               m_KeyDataString=base64.b64encode(key_blob).decode(),
               m_BucketDataString=base64.b64encode(bucket_blob).decode(),
               m_EntryDataString=base64.b64encode(entry_blob).decode(),
               m_ExtraDataString="", m_InternalIdPrefixes=[],
               m_resourceTypes=[dict(m_AssemblyName="UnityEngine.CoreModule", m_ClassName="UnityEngine.GameObject"),
                                dict(m_AssemblyName="Unity.ResourceManager", m_ClassName="UnityEngine.ResourceManagement.ResourceProviders.IAssetBundleResource")])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return doc


class _BinCatalog:
    """minimal writer for the Addressables BinaryStorageBuffer catalog (versions 1-3 read by unitygame)."""

    def __init__(self):
        self.buf = bytearray(32)                                 # header, rewritten at the end

    def add(self, data):
        at = len(self.buf)
        self.buf += data
        return at

    def string(self, s):
        b = str(s).encode("ascii")
        start = self.add(struct.pack("<i", len(b)) + b)
        return start + 4                                     # encoded offset points at the bytes (length is at offset-4)

    def string_object(self, s, sep=0):
        so = self.string(s)
        return self.add(struct.pack("<I", so) + bytes([sep]))

    def type(self, assembly, cls):
        return self.add(struct.pack("<II", self.string(assembly), self.string(cls)))

    def obj_string(self, s):
        return self.add(struct.pack("<II", self.type("mscorlib", "System.String"), self.string_object(s)))

    def offsets(self, values):
        self.buf += struct.pack("<i", len(values) * 4)
        return self.add(struct.pack("<%dI" % len(values), *values))

    def location(self, primary, internal, provider, rtype, deps=()):
        to = self.type("Unity.ResourceManager", rtype)
        deps_off = self.offsets(list(deps)) if deps else 0xFFFFFFFF
        return self.add(struct.pack("<IIIIiII", self.string(primary), self.string(internal), self.string(provider),
                                    deps_off, 0, 0xFFFFFFFF, to)), to

    def build(self, locator, build_hash, keys):
        """keys: [(key_object_offset, [location_offset...])] -> bytes."""
        id_off, build_off = self.string(locator), self.string(build_hash)
        pairs = []
        for key_obj, locs in keys:
            pairs += [key_obj, self.offsets(locs)]
        keys_off = self.offsets(pairs)
        struct.pack_into("<iiIIIIII", self.buf, 0, 0x0DE38942, 2, keys_off, id_off, 0, 0, 0, build_off)
        return bytes(self.buf)


def build_catalog_bin(path, addresses, bundle_internal, asset_internal="Assets/Foo.prefab"):
    """write a minimal binary catalog: every address -> asset location -> one bundle location."""
    w = _BinCatalog()
    bundle_loc, bundle_type = w.location(bundle_internal, bundle_internal,
                                         "UnityEngine.ResourceManagement.ResourceProviders.AssetBundleProvider",
                                         "UnityEngine.ResourceManagement.ResourceProviders.IAssetBundleResource")
    asset_loc, asset_type = w.location(addresses[0], asset_internal,
                                       "UnityEngine.ResourceManagement.ResourceProviders.BundledAssetProvider",
                                       "UnityEngine.GameObject", deps=[bundle_loc])
    keys = [(w.obj_string(a), [asset_loc]) for a in addresses]
    keys.append((w.obj_string(bundle_internal), [bundle_loc]))
    with open(path, "wb") as fh:
        fh.write(w.build("TestCatalog", "abcdef0123456789abcdef0123456789", keys))
    return asset_type, bundle_type


def build_content_state_json(path, bundle_ids):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(dict(playerVersion="1", editorVersion="2022.3", cachedBundles=[dict(bundleFileId=b) for b in bundle_ids]), fh)


def build_content_state_bin(path, bundle_ids):
    data = b"\x00\x01" + struct.pack("<iiii", 1, -1, 1, 0)
    for i, b in enumerate(bundle_ids):
        raw = str(b).encode("utf-8")
        data += b"\x06" + struct.pack("<i", i + 1) + bytes([len(raw)]) + raw
    with open(path, "wb") as fh:
        fh.write(data)


class FakeUnityPy:
    def __init__(self, world, data_dir):
        self.world, self.data_dir = world, data_dir
        self.loaded = []
        self.extra_envs = {}

    def load(self, path):
        self.loaded.append(path)
        n = os.path.basename(path)
        if n == "level0":
            return self.world
        if n in self.extra_envs:
            return self.extra_envs[n]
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


def fake_font_atlas(o, tree, gen, cap, pb, rep, *_extra):
    """what _font_atlas does with a real TMP_FontAsset: one FONT record + its atlas texture. Only the UGUI text asks for a font (m_fontAsset is set)."""
    if not tree.get("font_ptr"):
        return -1
    return pb.add_font(("font", 900), lambda: dict(tex=pb.add_texture(("font", 900), lambda: dict(w=2, h=2, mips=1, flags=0, data=bytes(16), name=pb.name("Atlas"))),
                                                   w=2, h=2, point=32, padding=5, name=pb.name("FontA"), flags=1))


def build_terrain_world(scene="level0"):
    """One Unity Terrain: 9 x 9 heightmap (asymmetric ramp), one hole at the centre, two TerrainLayers (diffuse + normal, tiling),
    one 8 x 8 splat control texture, two tree instances and two detail instances (counts only)."""
    env = Env(scene)
    env.assets = [types.SimpleNamespace(externals=[types.SimpleNamespace(path="sharedassets0.assets")])]
    f = scene
    env.add(f, 1, "GameObject", m_Name="MoonTerrain", m_IsActive=True)
    env.add(f, 101, "Transform", m_GameObject=Pt(env, 1), m_Father=Pt(env, 0), m_LocalPosition=V3(10, 20, 30),
            m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
    heights = [(x * 1000 + z * 100) for z in range(9) for x in range(9)]
    holes = [0] * 81
    holes[4 * 9 + 4] = 1
    env.add(f, 500, "TerrainData", m_Name="MoonTerrainData",
            m_Size=V3(8, 100, 8),
            m_Heightmap=types.SimpleNamespace(m_Resolution=9, m_Heights=heights, m_Holes=holes, m_Scale=V3(8, 100, 8)),
            m_SplatDatabase=types.SimpleNamespace(
                m_TerrainLayers=[Pt(env, 501), Pt(env, 502)], m_AlphaTextures=[Pt(env, 510)],
                m_AlphamapResolution=8, m_BaseMapResolution=8),
            m_DetailDatabase=types.SimpleNamespace(
                m_TreeInstances=[types.SimpleNamespace(), types.SimpleNamespace()],
                m_DetailPrototypes=[types.SimpleNamespace()],
                m_Patches=[types.SimpleNamespace(coverage=[0, 1, 0, 2]), types.SimpleNamespace(coverage=[])]))
    env.add(f, 600, "Terrain", m_GameObject=Pt(env, 1), m_Enabled=1, m_TerrainData=Pt(env, 500), m_SplatMapDistance=1000.0,
            m_DrawInstanced=True, m_CastShadows=2, m_MaterialTemplate=Pt(env, 0))
    env.add(f, 501, "TerrainLayer", m_Name="Grass", m_DiffuseTexture=Pt(env, 511), m_NormalMapTexture=Pt(env, 512),
            m_MaskMapTexture=Pt(env, 0), m_TileSize=V2(7.0, 7.0), m_TileOffset=V2(0.25, 0.5), m_Metallic=0.1, m_Smoothness=0.2,
            m_NormalScale=1.5)
    env.add(f, 502, "TerrainLayer", m_Name="Rock", m_DiffuseTexture=Pt(env, 513), m_NormalMapTexture=Pt(env, 0),
            m_MaskMapTexture=Pt(env, 0), m_TileSize=V2(13.0, 13.0), m_TileOffset=V2(0.0, 0.0), m_Metallic=0.0, m_Smoothness=0.0,
            m_NormalScale=1.0)
    for pid, name in ((510, "SplatAlpha"), (511, "GrassDiffuse"), (512, "GrassNormal"), (513, "RockDiffuse")):
        env.add(f, pid, "Texture2D", m_Name=name)
    env.add(f, 901, "Material", m_Name="SkyMat")
    env.add(f, 902, "RenderSettings", m_AmbientMode=3, m_AmbientIntensity=1.0, m_AmbientSkyColor=Col(0.5, 0.5, 0.5, 1),
            m_AmbientEquatorColor=Col(0.5, 0.5, 0.5, 1), m_AmbientGroundColor=Col(0.5, 0.5, 0.5, 1), m_Fog=False, m_SkyboxMaterial=Pt(env, 901))
    return env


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
        ug._text_generator = lambda d, v, log=None, dummy_assemblies="": object()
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


class PrefabFixture(Fixture):
    """the normal synthetic scene + a sharedassets1.assets prefab asset file."""
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "sharedassets1.assets"), "wb") as f:
            f.write(b"x")
        self.fake.extra_envs["sharedassets1.assets"] = build_prefab_env()


class CommonFixture(Fixture):
    """two synthetic scenes of one game. Both place the same built-in cube with the same WallTex texture; texture bytes are
    derived from the asset name so only WallTex (not every texture) is content-identical across the two scenes."""
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "level1"), "wb") as f:
            f.write(b"y")
        self.fake.extra_envs["level1"] = build_world("level1", extras=False)

        def named_texture(tex_obj, cap, flags_default=0, with_mips=True):
            seed = hashlib.sha256((getattr(tex_obj, "m_Name", "") or "").encode()).digest()
            return dict(w=64, h=64, mips=1, flags=1 | flags_default, data=(seed * 512)[:64 * 64 * 4])
        ug._decode_texture = named_texture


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


class TestHdrpFamily(unittest.TestCase):
    """HDRP/Lit (and LayeredLit layer 0 / Unlit / Decal) mapping into the single HDRP Lit world family."""

    FLOATS = {"_Metallic": 0.2, "_Smoothness": 0.7, "_NormalScale": 0.8, "_AlphaCutoff": 0.3}
    COLS = {"_BaseColor": (0.5, 0.25, 0.1, 1.0), "_EmissiveColor": (2.0, 0.0, 0.0, 1.0)}
    TEXS = ["_BaseColorMap", "_NormalMap", "_MaskMap", "_EmissiveColorMap"]

    def test_lit_property_mapping(self):
        i = ug.hdrp_material_info("HDRP/Lit", self.FLOATS, self.COLS, self.TEXS, (), 2000)
        self.assertEqual(i["family"], "hdrp_lit")
        self.assertEqual((i["base_color"], i["base_map"]), ("_BaseColor", "_BaseColorMap"))
        self.assertEqual((i["normal_map"], i["mask_map"], i["normal_scale"]), ("_NormalMap", "_MaskMap", 0.8))
        self.assertEqual((i["metallic"], i["smoothness"]), (0.2, 0.7))
        self.assertEqual((i["emissive_color"], i["emissive_map"]), ("_EmissiveColor", "_EmissiveColorMap"))
        self.assertEqual((i["surface"], i["alpha_cutoff"], i["double_sided"]), ("opaque", 0.3, False))

    def test_surface_types(self):
        self.assertEqual(ug.hdrp_surface({}, (), 2000), "opaque")
        self.assertEqual(ug.hdrp_surface({}, ("_ALPHATEST_ON",), 2450), "cutout")
        self.assertEqual(ug.hdrp_surface({"_AlphaTestEnabled": 1}, (), 2450), "cutout")
        self.assertEqual(ug.hdrp_surface({"_AlphaCutoffEnable": 1}, (), 2450), "cutout")
        self.assertEqual(ug.hdrp_surface({"_SurfaceType": 1}, (), 3000), "transparent")
        self.assertEqual(ug.hdrp_surface({}, ("_SURFACE_TYPE_TRANSPARENT",), 3000), "transparent")
        self.assertEqual(ug.hdrp_material_info("HDRP/Lit", {"_SurfaceType": 1}, {}, (), (), 3000)["surface"], "transparent")

    def test_double_sided(self):
        self.assertTrue(ug.hdrp_material_info("HDRP/Lit", {"_DoubleSidedEnable": 1}, {}, (), (), 2000)["double_sided"])
        self.assertTrue(ug.hdrp_material_info("HDRP/Lit", {"_CullMode": 0}, {}, (), (), 2000)["double_sided"])
        self.assertFalse(ug.hdrp_material_info("HDRP/Lit", {"_CullMode": 2}, {}, (), (), 2000)["double_sided"])

    def test_layeredlit_uses_layer0_and_unlit_properties(self):
        i = ug.hdrp_material_info("HDRP/LayeredLit", self.FLOATS, self.COLS, self.TEXS, (), 2000)
        self.assertEqual((i["family"], i["base_map"]), ("hdrp_lit", "_BaseColorMap"))
        u = ug.hdrp_material_info("HDRP/Unlit", {"_UnlitColor": 1},
                                  {"_UnlitColor": (0.1, 0.2, 0.3, 1.0)}, ["_UnlitColorMap"], (), 2000)
        self.assertEqual((u["family"], u["unlit"], u["base_color"], u["base_map"]),
                         ("hdrp_unlit", True, "_UnlitColor", "_UnlitColorMap"))

    def test_decal_is_flagged_but_not_drawn(self):
        i = ug.hdrp_material_info("HDRP/Decal", {}, {}, [], (), 2000)
        self.assertTrue(i["decal"])
        cls, fl = ug.classify("HDRP/Decal")
        self.assertEqual(cls, ug.CLASS_SKIP)
        self.assertTrue(fl & ug.F_DECAL)

    def test_classify_selects_family_and_variant_flags(self):
        self.assertEqual(ug.classify("HDRP/Lit"), (ug.CLASS_HDRPLIT, 0))
        self.assertEqual(ug.classify("HDRP/Lit", {"_AlphaTestEnabled": 1}), (ug.CLASS_HDRPLIT, ug.F_CLIP))
        self.assertEqual(ug.classify("HDRP/Lit", {"_SurfaceType": 1}), (ug.CLASS_HDRPLIT, ug.F_BLEND))
        cls, fl = ug.classify("HDRP/Unlit", {"_DoubleSidedEnable": 1})
        self.assertEqual((cls, fl), (ug.CLASS_HDRPLIT, ug.F_UNLIT | ug.F_DOUBLE))
        # a non-HDRP shader keeps the generic classifier
        self.assertEqual(ug.classify("Standard")[0], ug.CLASS_LIT)

    def test_mats_record_carries_the_five_extras(self):
        pb = ug.PackBuilder()
        for i in range(5):
            pb.add_texture(("t", i), lambda: dict(w=1, h=1, mips=1, flags=0, name=pb.name("t%d" % i), data=b"\0\0\0\xff"))
        pb.add_material(("m",), lambda: ug.make_material(cls=ug.CLASS_HDRPLIT, flags=ug.F_CLIP, normal_tex=3, mask_tex=4,
                                                         normal_scale=0.8, metallic=0.2, smoothness=0.7))
        s = ug.validate_pack(ug.write_pack(pb._sections({})))
        w = struct.unpack_from("<24i", s["MATS"][0], 0)
        self.assertEqual((w[2], w[3], w[19], w[20]), (ug.CLASS_HDRPLIT, ug.F_CLIP, 3, 4))
        self.assertAlmostEqual(struct.unpack("<f", struct.pack("<i", w[21]))[0], 0.8, places=5)
        self.assertAlmostEqual(struct.unpack("<f", struct.pack("<i", w[22]))[0], 0.2, places=5)
        self.assertAlmostEqual(struct.unpack("<f", struct.pack("<i", w[23]))[0], 0.7, places=5)

    def test_non_hdrp_mats_extras_stay_zero(self):
        pb = ug.PackBuilder()
        pb.add_material(("m",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        s = ug.validate_pack(ug.write_pack(pb._sections({})))
        w = struct.unpack_from("<24i", s["MATS"][0], 0)
        self.assertEqual(w[19:24], (0, 0, 0, 0, 0))


class TestAssemblyDiscovery(unittest.TestCase):
    """Game assemblies come from ScriptingAssemblies.json + Managed/*.dll, with Unity / .NET / Mono assemblies excluded by rule."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        os.makedirs(os.path.join(self.dir, "Managed"))

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, name, body=b"x"):
        with open(os.path.join(self.dir, "Managed", name), "wb") as fh:
            fh.write(body)

    def test_union_of_manifest_and_managed_minus_engine(self):
        with open(os.path.join(self.dir, "ScriptingAssemblies.json"), "w") as fh:
            json.dump({"names": ["UnityEngine.dll", "UnityEngine.CoreModule.dll", "System.dll", "Mono.Security.dll", "mscorlib.dll",
                                 "netstandard.dll", "Unity.TextMeshPro.dll", "ADVR.dll", "Assembly-CSharp.dll", "Custom.Plugin.dll"]}, fh)
        for n in ("ADVR.dll", "Mono.Posix.dll", "ManagedOnly.dll", "Newtonsoft.Json.dll", "UnityEngine.dll"):
            self.touch(n)
        self.assertEqual(ug.game_assemblies(self.dir), ("ADVR", "Assembly-CSharp", "Custom.Plugin", "ManagedOnly", "Newtonsoft.Json"))
        self.assertTrue(ug.is_engine_assembly("UnityEngine.UI"))
        self.assertTrue(ug.is_engine_assembly("System.Core.dll"))
        self.assertTrue(ug.is_engine_assembly("Mono.Data.Sqlite.dll"))
        self.assertFalse(ug.is_engine_assembly("ADVR.dll"))

    def test_manifest_is_authoritative_when_present(self):
        with open(os.path.join(self.dir, "ScriptingAssemblies.json"), "w") as fh:
            json.dump({"names": ["ADVR.dll", "UnityEngine.dll"]}, fh)
        self.touch("NotInManifest.dll")                          # Managed-only dlls are still game assemblies (the union)
        self.assertEqual(ug.game_assemblies(self.dir), ("ADVR", "NotInManifest"))

    def test_fallback_without_manifest_or_managed(self):
        os.rmdir(os.path.join(self.dir, "Managed"))
        self.assertEqual(ug.game_assemblies(self.dir), ug.FALLBACK_GAME_ASSEMBLIES)

    def test_profile_can_pin_the_list(self):
        self.touch("ADVR.dll")
        self.assertEqual(ug.game_assemblies(self.dir, {"game_assemblies": ["ADVR.dll"]}), ("ADVR",))
        self.assertEqual(ug.game_assemblies(self.dir, {"game_assemblies": []}), ())

    def test_unity_2021_assembly_dll_suffix_matches_allow_list(self):
        """Unity 2021 / 5.4 MonoScripts store 'Assembly-CSharp.dll'; the stem allow-list must still read them."""
        env = Env("level0")
        env.add("level0", 1, "GameObject", m_Name="logic", m_IsActive=True)
        env.add("level0", 101, "Transform", m_GameObject=Pt(env, 1), m_Father=Pt(env, 0), m_LocalPosition=V3(0, 0, 0),
                m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
        env.add("level0", 701, "MonoScript", m_ClassName="GameData", m_Namespace="Game", m_AssemblyName="Assembly-CSharp.dll")
        env.add("level0", 702, "MonoBehaviour", m_GameObject=Pt(env, 1), m_Enabled=True, m_Script=Pt(env, 701), m_Name="", tree=dict(lives=9))
        saved = ug._mono_typetree
        ug._mono_typetree = lambda o, g, asm, ns, cls: o._d["tree"]
        try:
            rep = {}
            recs = ug.data_objects_from_objects(env.objects, "level0", gen=object(), include_assemblies=("Assembly-CSharp",), rep=rep)
        finally:
            ug._mono_typetree = saved
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["script"], "Assembly-CSharp.dll:Game.GameData")
        self.assertNotIn("data_skipped_engine", rep)
        self.assertEqual(ug._assembly_stem("Assembly-CSharp.dll"), "Assembly-CSharp")


class TestTypeTreeAssemblyErrors(unittest.TestCase):
    """A dll that does not load (missing dependency) is skipped + logged; a class the native generator cannot build is logged once."""

    class FakeGen:
        def __init__(self, fail_dll="", fail_node=False):
            self.fail_dll, self.fail_node, self.loaded = fail_dll, fail_node, []

        def load_dll(self, b):
            n = b.decode()
            if n == self.fail_dll:
                raise RuntimeError("The given key 'Missing.Runtime.dll' was not present in the dictionary.")
            self.loaded.append(n)

        def get_nodes_up(self, asm, full):
            if self.fail_node:
                raise AssertionError("failed to dump nodes raw")
            return asm, full

    def test_bad_dll_is_skipped_and_logged(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("Good.dll", "Bad.dll"):
                with open(os.path.join(d, n), "wb") as fh:
                    fh.write(n.encode())
            logs = []
            g = self.FakeGen(fail_dll="Bad.dll")
            failed = ug._load_dll_folder(g, d, logs.append)
            self.assertEqual(g.loaded, ["Good.dll"])
            self.assertIn("Bad.dll", failed)
            self.assertEqual(len(logs), 1)
            self.assertIn("Bad.dll", logs[0])
            self.assertIn("skipped", logs[0])

    def test_unbuildable_class_is_logged_once_and_skipped(self):
        logs = []
        g = ug._TypeTreeGen(self.FakeGen(fail_node=True), logs.append)
        for _ in range(3):
            with self.assertRaises(AssertionError):
                g.get_nodes_up("ADVR", "GameHandler")
        self.assertEqual(len(logs), 1)
        self.assertIn("ADVR:GameHandler", logs[0])

    def test_repeated_managed_references_registry_is_dropped(self):
        class N:
            def __init__(self, typ, children=()):
                self.m_Type, self.m_Children = typ, list(children)
        early = N("ManagedReferencesRegistry", [N("int")])
        name = N("string")
        late = N("ManagedReferencesRegistry", [N("long")])
        root = N("DataProbe", [name, early, N("float"), late])
        out = ug._TypeTreeGen._drop_repeated_managed_refs(root)
        self.assertIs(out, root)
        self.assertEqual([c.m_Type for c in out.m_Children], ["string", "float", "ManagedReferencesRegistry"])
        self.assertIs(out.m_Children[-1], late)                  # only the last registry survives, with its own children

    def test_string_array_layout_is_repaired_but_scalar_string_is_not(self):
        class N:
            def __init__(self, typ, name="", children=()):
                self.m_Type, self.m_Name, self.m_Children = typ, name, list(children)
        char_string = lambda: N("string", "value", [N("Array", "Array", [N("int", "size"), N("char", "data")])])
        string_array = lambda: N("string", "tags", [N("Array", "Array", [N("int", "size"),
                                                                       N("string", "data", [N("Array", "Array", [N("int", "size"), N("char", "data")])])])])
        root = N("DataProbe", "DataProbe", [char_string(), string_array()])
        self.assertIs(ug._TypeTreeGen._repair_string_arrays(root), root)
        self.assertEqual([c.m_Type for c in root.m_Children], ["string", "vector"])
        self.assertTrue(root._repaired_string_arrays)
        self.assertFalse(getattr(root.m_Children[0], "_repaired_string_arrays", False))
        # a plain string node (Array data child = char) must keep its scalar layout, or UnityPy would read it as a vector
        self.assertEqual(root.m_Children[0].m_Children[0].m_Children[1].m_Type, "char")

    def test_typetree_falls_back_to_the_alternate_assembly_layout(self):
        class G:
            def __init__(self):
                self.notes = []

            def get_nodes_up(self, asm, full):
                return "primary"

            def alt_nodes_up(self, asm, full):
                return "alternate"

            def note_read_fallback(self, asm, full, how):
                self.notes.append((full, how))

        class O:
            def read_typetree(self, nodes):
                if nodes == "primary":
                    raise EOFError("read_x out of bounds")
                return {"from": nodes}

        g = G()
        self.assertEqual(ug._mono_typetree(O(), g, "Game", "", "Broken"), {"from": "alternate"})
        self.assertEqual(g.notes, [("Broken", "alternate")])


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



class TestCloverPitCompat(unittest.TestCase):
    """live CloverPit world reader (PackRev 3): header must stay 3 and no mesh part may appear for CloverPit."""
    INSTALL = os.environ.get("CLOVERPIT_DATA", "/Volumes/Daten/cloverpit_scratch/install/CloverPit_Data")

    def test_header_is_3(self):
        data = ug.write_pack([("AAAA", b"abc", 3)])
        self.assertEqual(struct.unpack("<i", data[4:8])[0], 3)

    def test_cloverpit_export_has_no_mesh_part(self):
        if not os.path.isdir(self.INSTALL):
            self.skipTest("CloverPit install not present")
        try:
            import UnityPy  # noqa: F401
        except Exception:
            self.skipTest("UnityPy missing")
        import tempfile, glob
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "cp.gup")
            ug.main(["export", self.INSTALL, "--game", "cloverpit", "--out", out])
            files = glob.glob(os.path.join(d, "cp*.gup"))
            self.assertFalse([f for f in files if ".mesh-" in f], "CloverPit must not need mesh parts")
            for f in files:
                with open(f, "rb") as fh:
                    self.assertIn(struct.unpack("<i", fh.read(8)[4:8])[0], (3, 4))      # 4 = DXT textures (needs numpy), 3 = RGBA32 only


class TestPackFormat(unittest.TestCase):
    def test_roundtrip_and_header_mutants(self):
        b = ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)])
        s = ug.read_pack(b)
        self.assertEqual(s["AAAA"], (b"abc", 3))
        self.assertEqual(ug.write_pack([("AAAA", b"abc", 3), ("BBBB", b"", 0)]), b)         # deterministic
        for bad in (b[:10], b"GSN1" + b[4:], b[:4] + struct.pack("<i", 99) + b[8:], b[:4] + struct.pack("<i", 0) + b[8:], b[:12] + struct.pack("<i", 0) + b[16:],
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
        # ugp1-8 texaudit/DATA; ugp1-9 splittable packs; prefab assets PACK_REV 4; ANIM/PART/assemblies/physics/shader-re -> ugp1-11;
        # ugp1-12 active-renderer scene pick + StreamingAssets bundles; ugp1-13 merged integration (profile/IL2CPP/anim reduce);
        # ugp1-14 addressables catalogs; ugp1-15 Addressables bundle scenes (CAB closure, active-scene export);
        # ugp1-16 integration: optional TERR section + generated terrain meshes; PACK_REV stays 3
        self.assertEqual(ug.REV, "ugp1-19")
        self.assertEqual(ug.PACK_WRITE_REV, 3)                               # header stays 3: new sections are optional, old readers skip them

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

    def _il2cpp_install(self, folder="CloverPit", data_name="CloverPit_Data"):
        """synthetic IL2CPP layout: GameAssembly next to the data folder, global-metadata.dat under il2cpp_data/Metadata,
        a version banner in globalgamemanagers and NO Managed/Assembly-CSharp.dll. No game data is read / shipped."""
        parent = tempfile.mkdtemp()
        root = os.path.join(parent, folder)
        data = os.path.join(root, data_name)
        os.makedirs(os.path.join(data, "il2cpp_data", "Metadata"))
        with open(os.path.join(root, "GameAssembly.dll"), "wb") as f:
            f.write(b"MZ fake il2cpp player")
        with open(os.path.join(data, "il2cpp_data", "Metadata", "global-metadata.dat"), "wb") as f:
            f.write(b"metadata")
        with open(os.path.join(data, "globalgamemanagers"), "wb") as f:
            f.write(b"\0" * 20 + b"2022.3.62f1\0" + b"rest")
        return parent, root, data

    def test_il2cpp_detection_early(self):
        parent, root, data = self._il2cpp_install()
        self.addCleanup(lambda: __import__("shutil").rmtree(parent, ignore_errors=True))
        self.assertTrue(ug.is_data_dir(data))
        self.assertEqual(ug.find_data_dir(root), data)
        d = ug.describe(data)
        self.assertEqual((d["backend"], d["supported"], d["il2cpp"]), ("il2cpp", False, True))
        self.assertEqual((d["unity"], d["unity_version"], d["version"]), ("2022.3.62f1",) * 3)
        self.assertTrue(d["game_assembly"] and d["global_metadata"])
        self.assertFalse(d["managed"])
        self.assertIn("IL2CPP", d["message"])
        self.assertEqual(ug.detect_backend(data), "il2cpp")
        inv = ug.inventory(data)                              # no UnityPy, no scene read, no exception
        self.assertEqual((inv["backend"], inv["supported"], inv["scenes"], inv["assets"]), ("il2cpp", False, [], []))
        self.assertEqual(inv["unity"], "2022.3.62f1")

    def test_il2cpp_export_opt_in_flag_and_profile(self):
        """The generic export runs on an IL2CPP install only with --allow-il2cpp or the profile "il2cpp" key; built-in types
        export through the normal path (the fixture's fake UnityPy stands in for UnityPy's Unity-version typetrees)."""
        parent, root, data = self._il2cpp_install()
        self.addCleanup(lambda: __import__("shutil").rmtree(parent, ignore_errors=True))
        for n in ("level0", "sharedassets0.assets"):
            with open(os.path.join(data, n), "wb") as f:
                f.write(n.encode())
        # Cpp2IL dll_empty output is discovered next to the install / data folder, never required for built-in-only export
        os.makedirs(os.path.join(root, "dummy"))
        with open(os.path.join(root, "dummy", "Assembly-CSharp.dll"), "wb") as f:
            f.write(b"dummy")
        d = ug.describe(data)
        self.assertEqual((d["backend"], d["supported"], d["dummy_dlls"]), ("il2cpp", False, 1))
        self.assertTrue(d["dummy_assemblies"].endswith("dummy"))
        with self.assertRaises(ug.UnsupportedGameError):
            ug.export_scene(data, "level0")
        pack, rep = ug.export_scene(data, "level0", allow_il2cpp=True)
        s = ug.validate_pack(pack)
        self.assertIn("MESH", s)
        self.assertEqual((rep["backend"], rep["il2cpp"], rep["il2cpp_export"]), ("il2cpp", True, True))
        self.assertGreater(s["MESH"][1], 0)
        pack2, rep2 = ug.export_scene(data, "level0", profile={"il2cpp": True})
        s2 = dict(ug.validate_pack(pack2))
        self.assertIn("PROF", s2)                              # the profile is carried, the type/asset counts are unchanged
        s2.pop("PROF")
        self.assertEqual(ug.pack_counts(s2), ug.pack_counts(s))
        self.assertTrue(rep2["il2cpp_export"])
        inv = ug.inventory(data)
        self.assertEqual(inv["scenes"], [])                      # detection stays the default behaviour
        inv = ug.inventory(data, allow_il2cpp=True)
        self.assertTrue(inv["export_allowed"])
        self.assertEqual([x["file"] for x in inv["scenes"]], ["level0"])   # the explicit opt-in reads scene counts

    def test_il2cpp_without_dummy_skips_monobehaviours_counted(self):
        """Cpp2IL failed / not run: built-ins still export, MonoBehaviours are skipped with a counted log, never silently."""
        parent, root, data = self._il2cpp_install()
        self.addCleanup(lambda: __import__("shutil").rmtree(parent, ignore_errors=True))
        for n in ("level0", "sharedassets0.assets"):
            with open(os.path.join(data, n), "wb") as f:
                f.write(n.encode())
        saved = ug._text_generator
        ug._text_generator = lambda d, v, log=None, dummy_assemblies="": None
        self.addCleanup(lambda: setattr(ug, "_text_generator", saved))
        logs = []
        pack, rep = ug.export_scene(data, "level0", allow_il2cpp=True, log=logs.append)
        s = ug.validate_pack(pack)
        self.assertIn("MESH", s)
        self.assertNotIn("DATA", s)
        self.assertTrue(rep["data_no_typetree_generator"])
        self.assertGreater(rep["data_il2cpp_skipped"], 0)
        self.assertTrue(any("MonoBehaviours skipped" in x for x in logs))

    def test_il2cpp_options(self):
        self.assertEqual(ug.il2cpp_options(), (False, ""))
        self.assertEqual(ug.il2cpp_options(None, True, "/nope"), (True, "/nope"))
        self.assertEqual(ug.il2cpp_options({"il2cpp": True}), (True, ""))
        self.assertEqual(ug.il2cpp_options({"il2cpp": {"export": True, "dummy_assemblies": "/tmp/d"}}), (True, "/tmp/d"))
        self.assertEqual(ug.il2cpp_options({"il2cpp_dummy_assemblies": "/tmp/d"}), (False, "/tmp/d"))
        self.assertEqual(ug.il2cpp_options({"il2cpp": False}, True), (True, ""))

    def test_il2cpp_refused_before_conversion_and_localized(self):
        parent, root, data = self._il2cpp_install()
        self.addCleanup(lambda: __import__("shutil").rmtree(parent, ignore_errors=True))
        with self.assertRaises(ug.UnsupportedGameError):
            ug.check_supported(data)
        with self.assertRaises(ug.UnityGameError):            # export never reaches UnityPy / a partial pack
            ug.export_scene(data, "auto")
        out = os.path.join(parent, "x.gup")
        import contextlib, i18n
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = ug.main(["export", data, "--out", out])
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(out))
        self.assertIn("IL2CPP", err.getvalue())
        try:
            for code in ("en", "de", "ja", "ko", "zh"):
                i18n.set_lang(code)
                msg = i18n.tr("unity.il2cpp")
                self.assertIn("IL2CPP", msg)
                self.assertTrue(msg.strip())
            i18n.set_lang("en")
            self.assertEqual(i18n.tr("unity.il2cpp"), "IL2CPP game: not supported yet")
            i18n.set_lang("de")
            self.assertIn("nicht unterstützt", i18n.tr("unity.il2cpp"))
        finally:
            i18n.set_lang("en")
        b = ug.CompanionBuilder()
        with self.assertRaises(RuntimeError) as cm:
            b.build(os.path.join(parent, "cache"), "unity.cloverpit.main", root, log=lambda *a: None)
        self.assertIn("IL2CPP", str(cm.exception))


class TestExport(Fixture):
    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    def test_renderer_skip_report(self):
        data, rep = self.export()
        rr = rep["renderers"]
        self.assertEqual((rr["raw"]["mesh"], rr["raw"]["skinned"], rr["raw"]["sprites"], rr["raw"]["lines"], rr["raw"]["total"]),
                         (4, 0, 0, 0, 4))
        nodes = json.loads(ug.read_pack(data)["INDX"][0])["counts"]["nodes"]
        self.assertEqual(rr["exported"]["total"], nodes)
        self.assertEqual((rr["exported"]["mesh"], rr["exported"]["total"]), (3, 3))
        self.assertEqual(rr["skipped"]["inactive"], 1)
        self.assertEqual(rr["skipped"]["total"], 1)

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
        self.assertEqual(idx["counts"]["capsules"], 1)
        self.assertEqual(idx["counts"]["spheres"], 1)
        self.assertEqual(idx["counts"]["rigidbodies"], 1)
        self.assertEqual(idx["counts"]["joints"], 1)
        self.assertEqual((rep["colliders_capsule"], rep["colliders_sphere"], rep["rigidbodies"], rep["joints"]), (1, 1, 1, 1))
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

    def test_physics_sections(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        names = s["STRS"][0].decode().split("\n")
        cap = struct.unpack("<16f", s["CAPS"][0])
        self.assertEqual(tuple(round(x, 3) for x in cap[10:13]), (0.0, 1.0, 0.0))
        self.assertAlmostEqual(cap[13], 0.35, 5)
        self.assertAlmostEqual(cap[14], 1.8, 5)
        self.assertEqual(int(cap[15]), 5)                       # direction 1 + trigger 4
        sph = struct.unpack("<16f", s["SPHR"][0])
        self.assertAlmostEqual(sph[13], 0.75, 5)
        self.assertEqual(int(sph[14]), 0)
        rb = struct.unpack("<24i", s["RBOD"][0])
        rf = struct.unpack("<24f", s["RBOD"][0])
        self.assertEqual(names[rb[0]], "other")
        self.assertEqual((rb[1], rb[2], rb[3], rb[4]), (5, 112, 1, 2))   # gravity + detect collisions, FreezeRotation | FreezeAll? 112
        self.assertAlmostEqual(rf[5], 2.5, 5)
        self.assertAlmostEqual(rf[6], 0.1, 5)
        self.assertAlmostEqual(rf[7], 0.15, 5)
        jw = struct.unpack("<%di" % ug.JOIN_W, s["JOIN"][0])
        jf = struct.unpack("<%df" % ug.JOIN_W, s["JOIN"][0])
        self.assertEqual((jw[0], jw[2], jw[3]), (names.index("child"), 1, 5))
        self.assertEqual(names[jw[1]], "root/child")
        self.assertEqual(names[jw[4]], "other")
        self.assertAlmostEqual(jf[27], 100.0, 4)
        self.assertAlmostEqual(jf[28], 20.0, 4)
        self.assertAlmostEqual(jf[31], -45.0, 4)
        self.assertAlmostEqual(jf[32], 45.0, 4)
        # every new section is optional: a pack without physics sections still validates
        for tag in ("CAPS", "SPHR", "RBOD", "JOIN"):
            self.assertNotIn(tag, ug.read_pack(ug.write_pack([("AAAA", b"x", 1)])))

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
        for tag, word, val in (("CAPS", 13, -1.0), ("SPHR", 13, -1.0), ("RBOD", 0, 9999), ("JOIN", 2, 9)):
            soff = struct.unpack_from("<i", data, 32 + 16 * list(s).index(tag) + 4)[0]
            bad = bytearray(data)
            if tag in ("RBOD", "JOIN"):
                struct.pack_into("<i", bad, soff + word * 4, val)
            else:
                struct.pack_into("<f", bad, soff + word * 4, val)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_pack(bytes(bad))


class TestTerrainExport(Fixture):
    world_builder = staticmethod(build_terrain_world)

    def _export(self, **kw):
        opts = dict(terrain_tris=32, terrain_height_cap=5)
        opts.update(kw)
        return ug.export_scene(self.dir, "level0", **opts)

    def test_terr_section_and_mesh(self):
        data, rep = self._export()
        s = ug.validate_pack(data)
        self.assertIn("TERR", s)
        names = s["STRS"][0].decode("utf-8").split("\n")
        p = ug.parse_terrain_section(s["TERR"][0], len(names))
        self.assertEqual((p["version"], p["count"], p["trees"], p["details"], p["layers"], p["splats"]), (1, 1, 2, 2, 2, 1))
        t = p["terrains"][0]
        self.assertEqual((t["res"], t["packed_res"], t["stride"]), (9, 5, 2))
        self.assertEqual(tuple(t["size"]), (8.0, 100.0, 8.0))
        self.assertEqual(len(t["heights"]), 25)                         # 5 x 5 resampled uint16, both edges included
        self.assertEqual(t["heights"][:5], [0, 2000, 4000, 6000, 8000])
        self.assertTrue(t["flags"] & ug.TERR_F_DOWNSAMPLED)
        self.assertTrue(t["flags"] & ug.TERR_F_HOLES)
        self.assertTrue(t["flags"] & ug.TERR_F_SPLAT)
        self.assertEqual((t["tree_count"], t["detail_count"]), (2, 2))
        self.assertEqual((t["first_tree"], t["first_detail"]), (0, 0))
        self.assertEqual(len(t["holes"]), (9 * 9 + 7) // 8)

        texi = struct.unpack("<%di" % (s["TEXI"][1] * ug.TEXI_W), s["TEXI"][0])
        texby = {names[texi[i * ug.TEXI_W + 6]]: i for i in range(s["TEXI"][1])}
        self.assertEqual(p["splats_list"][0]["tex"], texby["SplatAlpha"])
        self.assertEqual(p["splats_list"][0]["res"], 8)
        alpha_flags = texi[texby["SplatAlpha"] * ug.TEXI_W + 5]
        self.assertTrue(alpha_flags & ug.TEXI_LINEAR and alpha_flags & 2)     # control map: linear + clamp
        self.assertEqual([l["diffuse"] for l in p["layers_list"]], [texby["GrassDiffuse"], texby["RockDiffuse"]])
        self.assertEqual([l["normal"] for l in p["layers_list"]], [texby["GrassNormal"], -1])
        self.assertAlmostEqual(p["layers_list"][0]["tile"][0], 7.0)
        self.assertAlmostEqual(p["layers_list"][0]["offset"][1], 0.5)

        nw = struct.unpack("<%di" % (s["NODE"][1] * ug.NODE_W), s["NODE"][0])
        mw = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
        node = nw[t["node"] * ug.NODE_W:(t["node"] + 1) * ug.NODE_W]
        mesh = mw[node[0] * ug.MESH_W:(node[0] + 1) * ug.MESH_W]
        self.assertEqual(node[3] & 1, 1)                               # collision mesh wanted
        tris = mesh[3] // 3
        self.assertGreater(tris, 0)
        self.assertLess(tris, 2 * 4 * 4)                               # the centre hole cut the triangles around it
        self.assertEqual(tris, rep["terrain"]["triangles"])
        self.assertEqual(rep["terrain"]["count"], 1)
        self.assertEqual(rep["terrain"]["heightmap_bytes"], 25 * 2)
        self.assertEqual(rep["terrain"]["section_bytes"], len(s["TERR"][0]))
        idx = json.loads(s["INDX"][0])
        self.assertEqual(idx["counts"]["terrains"], 1)
        self.assertEqual(idx["counts"]["terrain_triangles"], tris)
        self.assertEqual(idx["counts"]["terrain_layers"], 2)

    def test_grid_mesh_winding_normals_uv(self):
        gm = ug.terrain_grid_mesh([0, 0, 0, 0], 2, (10.0, 5.0, 20.0), 2, None, (2.0, 4.0), (1.0, 3.0))
        m = gm["mesh"]
        self.assertEqual((gm["triangles"], gm["vertices"], m["subs"][0]), (2, 4, [0, 2, 1, 1, 2, 3]))
        a, b, c = (m["v"][i] for i in m["subs"][0][:3])
        cr = ((b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]))       # (b-a) x (c-a), y term
        self.assertGreater(cr, 0.0)
        self.assertAlmostEqual(m["v"][1][0], 10.0)
        self.assertAlmostEqual(m["v"][2][2], 20.0)
        self.assertAlmostEqual(m["uv"][1][0], 10.0 / 2.0 + 1.0)
        self.assertAlmostEqual(m["uv"][2][1], 20.0 / 4.0 + 3.0)
        self.assertAlmostEqual(m["n"][0][1], 1.0)

    def test_height_cap_samples_both_edges(self):
        self.assertEqual(ug.terrain_sample_indices(1025, 5), [0, 256, 512, 768, 1024])
        self.assertEqual(ug.terrain_mesh_resolution(1025, 8), 3)

    def test_heightmap_spacing_without_size(self):
        td = types.SimpleNamespace(m_Heightmap=types.SimpleNamespace(
            m_Resolution=5, m_Heights=[0] * 25, m_Scale=V3(0.5, 2.0, 0.25)))
        h = ug.terrain_heightmap(td)
        self.assertEqual(h["size"], (2.0, 2.0, 1.0))                    # spacing x (res - 1), y multiplier, spacing z (res - 1)

    def test_terrain_off_and_height_cap_source(self):
        data, rep = self._export(terrain=False)
        s = ug.validate_pack(data)
        self.assertNotIn("TERR", s)
        self.assertEqual(rep["terrain"]["count"], 0)
        data, rep = self._export(terrain_height_cap=0)
        s = ug.validate_pack(data)
        t = ug.parse_terrain_section(s["TERR"][0], s["STRS"][1])["terrains"][0]
        self.assertEqual((t["res"], t["packed_res"], len(t["heights"])), (9, 9, 81))


class TestPrefabExport(PrefabFixture):
    def export(self, **kw):
        return ug.export_scene(self.dir, "level0", **kw)

    @staticmethod
    def records(s):
        names = s["STRS"][0].decode("utf-8").split("\n")
        npf, npn, nps = s["PREF"][1], s["PNOD"][1], s["PNMT"][1]
        pf = struct.unpack("<%di" % (npf * ug.PREF_W), s["PREF"][0])
        pn = struct.unpack("<%di" % (npn * ug.PNOD_W), s["PNOD"][0])
        pnf = struct.unpack("<%df" % (npn * ug.PNOD_W), s["PNOD"][0])
        pm = struct.unpack("<%di" % nps, s["PNMT"][0])
        return names, pf, pn, pnf, pm, npf, npn

    def test_prefab_hierarchy(self):
        data, rep = self.export()
        s = ug.validate_pack(data)
        names, pf, pn, pnf, pm, npf, npn = self.records(s)
        self.assertEqual((rep["prefabs"], rep["prefab_nodes"], rep["prefab_roots_skipped"]), (3, 7, 1))
        self.assertEqual((rep["prefab_meshes"], rep["prefab_meshes_unique"], rep["prefab_materials"], rep["prefab_colliders"]), (3, 1, 1, 3))
        self.assertEqual(npf, 3)
        self.assertEqual(npn, 7)
        roots = [tuple(pf[i * ug.PREF_W:(i + 1) * ug.PREF_W]) for i in range(npf)]
        self.assertEqual([(names[r[0]], r[1], r[2], r[3]) for r in roots], [("DungeonRoom", 0, 4, 900), ("Props", 4, 2, 920), ("TriggerZone", 6, 1, 940)])
        nodes = [tuple(pn[i * ug.PNOD_W:(i + 1) * ug.PNOD_W]) for i in range(npn)]
        self.assertEqual([n[5] for n in nodes], [-1, 0, 0, 0, -1, 4, -1])                 # parent indices (prefab-local hierarchy)
        self.assertEqual([names[n[4]] for n in nodes], ["DungeonRoom", "Floor", "Torch", "Hidden", "Props", "Barrel", "TriggerZone"])
        self.assertEqual(nodes[1][3] & ug.PREF_COLLIDER, ug.PREF_COLLIDER)            # Floor: MeshCollider
        self.assertEqual(nodes[2][3] & ug.PREF_BOX, ug.PREF_BOX)                      # Torch: BoxCollider
        self.assertEqual(nodes[3][3] & ug.PREF_INACTIVE, ug.PREF_INACTIVE)            # Hidden was inactive in the asset
        self.assertEqual(len({nodes[i][0] for i in (1, 3, 5)}), 1)                    # one shared prefab mesh
        self.assertEqual(len({pm[nodes[i][1]] for i in (1, 3, 5)}), 1)                # one shared material slot
        c = 2 * ug.PNOD_W
        self.assertEqual(tuple(round(x, 4) for x in pnf[c + 16:c + 19]), (0.0, 0.5, 0.0))
        self.assertEqual(tuple(round(x, 4) for x in pnf[c + 19:c + 22]), (0.25, 1.0, 0.25))
        r = 0 * ug.PNOD_W
        self.assertEqual(tuple(round(x, 4) for x in pnf[r + 6:r + 9]), (1.0, 2.0, 3.0))   # root local position
        self.assertEqual(tuple(round(x, 4) for x in pnf[1 * ug.PNOD_W + 13:1 * ug.PNOD_W + 16]), (2.0, 2.0, 2.0))

    def test_prefab_validation_rejects_mutants(self):
        data, _ = self.export()
        s = ug.read_pack(data)
        dir_off = {tag: struct.unpack_from("<i", data, 32 + 16 * i + 4)[0] for i, tag in enumerate(s)}
        bad = bytearray(data)
        struct.pack_into("<i", bad, dir_off["PREF"], 9999)                                     # root name index
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        bad = bytearray(data)
        struct.pack_into("<i", bad, dir_off["PNOD"] + (4 * ug.PNOD_W + 5) * 4, 4)              # Props root parent = itself
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        bad = bytearray(data)
        struct.pack_into("<i", bad, dir_off["PNMT"], 9999)                                     # material slot
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))

    def test_prefab_vertex_colour_slots_use_pnmat(self):
        pb = ug.PackBuilder()
        m = pb.add_mesh(("vc",), lambda: dict(v=[(0.0, 0.0, 0.0)], n=[(0.0, 0.0, 1.0)], uv=None,
                                            col=[(255, 255, 255, 255)], subs=[[0, 0, 0]]))
        m0 = pb.add_material(("m0",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        m1 = pb.add_material(("m1",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        pb.add_node(m, [m0], "Scene", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab_node(m, [m1], "A", -1, (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab_node(m, [m0], "B", 0, (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab("P", "sharedassets0.assets", 7, 0, 2)
        s = ug.validate_pack(pb.build({}))
        mats = struct.unpack("<%di" % (s["MATS"][1] * 24), s["MATS"][0])
        self.assertEqual(mats[m1 * 24 + 3] & ug.F_VCOL, ug.F_VCOL)                  # prefab slot, not NMAT[0]

    def test_prefab_vertex_colour_uses_pnmt_slots(self):
        # a prefab node's material slots live in PNMT, not NMAT: the vertex-colour pass used to index NMAT and crash
        pb = ug.PackBuilder()
        mesh = pb.add_mesh(("m",), lambda: dict(v=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], n=None, uv=None,
                                                 col=[(255, 0, 0, 255)] * 3, subs=[[0, 1, 2]]))
        mat = pb.add_material(("mat",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        pb.add_prefab_node(mesh, [mat], "Root", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
        pb.add_prefab("Root", "sharedassets0.assets", 7, 0, 1)
        data = pb.build({})
        s = ug.validate_pack(data)
        flags = struct.unpack_from("<i", s["MATS"][0], 3 * 4)[0]
        self.assertTrue(flags & ug.F_VCOL, "an untextured prefab material on a vertex-coloured mesh must get F_VCOL")

    def test_prefab_mesh_geometry_is_split(self):
        n = 1200
        def big():
            return dict(v=[(float(i), 0.0, 0.0) for i in range(n)], n=[(0.0, 0.0, 1.0)] * n, uv=[(0.0, 0.0)] * n, col=None,
                        subs=[list(range(n))])
        pb = ug.PackBuilder()
        m0 = pb.add_mesh(("big", 0), big)
        m1 = pb.add_mesh(("big", 1), big)
        mat = pb.add_material(("mat",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        pb.add_prefab_node(m0, [mat], "A", -1, (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab_node(m1, [mat], "B", 0, (1, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab("BigPrefab", "sharedassets0.assets", 7, 0, 2)
        main, parts = pb.build_bundle({}, part_limit=64 * 1024)
        s = ug.validate_pack(main)
        self.assertTrue(any(p["kind"] == "meshes" for p in parts))
        for p in parts:
            ug.validate_part(p["bytes"], s)
        meshes = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
        self.assertEqual(meshes[ug.MESH_W + 6] & ug.MESH_EXTERNAL, ug.MESH_EXTERNAL)
        self.assertEqual(meshes[ug.MESH_W], -1)                                               # stub: streams live in the mesh part
        self.assertEqual(meshes[ug.MESH_W + 7], 1)                                            # part ordinal + 1
        mp = [p for p in parts if p["kind"] == "meshes"][0]
        ps = ug.read_part_pack(mp["bytes"])
        self.assertEqual(struct.unpack("<8i", ps["MSLC"][0][:32])[0], 1)

    def test_prefab_vertex_colour_material_uses_pnmat_slots(self):
        """PNOD material slots live in PNMT, not NMAT: a vertex-coloured prefab mesh must not index the scene table."""
        pb = ug.PackBuilder()
        mesh = dict(v=[(0.0, 0.0, 0.0)] * 3, n=[(0.0, 0.0, 1.0)] * 3, uv=[(0.0, 0.0)] * 3,
                    col=[(255, 255, 255, 255)] * 3, subs=[[0, 1, 2]])
        mi = pb.add_mesh(("coloured",), lambda: mesh)
        mat = pb.add_material(("plain",), lambda: ug.make_material(tex=-1, cls=ug.CLASS_LIT))
        pb.add_prefab_node(mi, [mat], "Coloured", -1, (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.add_prefab("ColouredPrefab", "sharedassets0.assets", 7, 0, 1)
        data = pb.build({})                                   # must not index NMAT with the PNMT slot
        self.assertEqual(pb.vertex_colour_mats, 1)
        self.assertIn("PREF", ug.read_pack(data))
        self.assertIn("PNMT", ug.read_pack(data))

    def test_audit_uses_scene_materials_only(self):
        data, _ = self.export()
        path = os.path.join(self.dir, "prefab.gup")
        with open(path, "wb") as f:
            f.write(data)
        rows, summ = ug.audit_scene(self.dir, "level0", pack=path)
        self.assertGreater(summ["exported_renderers"], 0)
        self.assertTrue(any(r["in_pack"] == "yes" for r in rows))


class TestScenePick(unittest.TestCase):
    """auto scene selection: active renderers beat raw (inactive) prefab instances; old inventories still work."""

    def inv(self, *scenes):
        return dict(scenes=list(scenes))

    def scene(self, file, index, mesh, skinned=0, active=None, active_skinned=0, gameobjects=0, **kw):
        d = dict(file=file, index=index, meshrenderers=mesh, skinned=skinned, renderers=mesh + skinned, gameobjects=gameobjects,
                 active_renderers=(mesh + skinned if active is None else active), active_meshrenderers=(mesh if active is None else active),
                 active_skinned=active_skinned)
        d.update(kw)
        return d

    def test_racket_play_wins_over_raw_wavecontent(self):
        inv = self.inv(self.scene("level0", 0, 3567, 18, active=161, active_skinned=7, gameobjects=9717),
                       self.scene("level1", 1, 4422, 0, active=6, gameobjects=5007),
                       self.scene("level2", 2, 2746, 0, active=0, gameobjects=3879))
        self.assertEqual(ug.pick_scene(inv), "level0")

    def test_rank_scenes_playable_bonus_beats_raw_geometry(self):
        """Camera / CharacterController / player tag are small playable-scene bonuses, not a way for a menu to win."""
        inv = self.inv(self.scene("level0", 0, 100, active=80, active_cameras=1, active_character_controllers=1, player_tagged=1),
                       self.scene("level1", 1, 200, active=140),
                       self.scene("level2", 2, 5000, active=0, active_canvases=1, active_canvas_renderers=50))
        ranked = ug.rank_scenes(inv)
        self.assertEqual(ranked[0]["file"], "level0")
        self.assertEqual([s["file"] for s in ranked], ["level0", "level1", "level2"])
        self.assertEqual(ranked[0]["score_parts"]["score"], 80 + 10 + 20 + 40)
        self.assertEqual(ranked[1]["score_parts"]["score"], 140)
        self.assertTrue(ranked[2]["score_parts"]["ui_only"])
        self.assertLess(ranked[2]["score"], 0)
        self.assertEqual([s["rank"] for s in ranked], [1, 2, 3])
        self.assertEqual(ug.pick_scene(inv), "level0")

    def test_prefab_instances_count_in_the_rank(self):
        inv = self.inv(self.scene("level0", 0, 10, active=10, prefab_instances=8),
                       self.scene("level1", 1, 20, active=16))
        self.assertEqual(ug.rank_scenes(inv)[0]["file"], "level0")
        ranked = ug.rank_scenes(inv, graph=dict(scenes=[dict(file="level1", prefab_instances=20)]))
        self.assertEqual(ranked[0]["file"], "level1")

    def test_rank_report_is_compact_and_json_safe(self):
        ranked = ug.rank_scenes(self.inv(self.scene("level0", 0, 10, active=10, active_cameras=1)))
        rep = ug.scene_rank_report(ranked)
        self.assertEqual(rep[0]["file"], "level0")
        self.assertEqual((rep[0]["rank"], rep[0]["score"], rep[0]["active_renderers"], rep[0]["cameras"]), (1, 20, 10, 1))
        json.dumps(rep)

    def test_old_inventory_without_active_fields_uses_meshrenderers(self):
        inv = self.inv(dict(file="level0", index=0, meshrenderers=401, gameobjects=10),
                       dict(file="level1", index=1, meshrenderers=402, gameobjects=20))
        self.assertEqual(ug.pick_scene(inv), "level1")

    def test_no_live_scene_falls_back_to_serialized_renderers(self):
        inv = self.inv(self.scene("level0", 0, 10, active=0), self.scene("level1", 1, 3, active=0))
        self.assertEqual(ug.pick_scene(inv), "level0")

    def test_scene_without_any_renderer_is_still_returned(self):
        inv = self.inv(self.scene("level0", 0, 0, active=0), self.scene("level1", 1, 0, active=0))
        self.assertEqual(ug.pick_scene(inv), "level0")

    def test_no_scenes_still_errors(self):
        with self.assertRaises(ug.UnityGameError):
            ug.pick_scene(self.inv())


class FakeBundleAsset:
    """one serialized file inside a fake bundle: its CAB name and external table."""
    def __init__(self, name, externals=()):
        self.name = name
        self.externals = [types.SimpleNamespace(path=p) for p in externals]


class FakeBundleEnv(Env):
    """UnityPy-like environment for one fake bundle: PreloadData / AssetBundle objects + dependency load_file()."""
    def __init__(self, name):
        super().__init__(name)
        self.files, self.cabs = {}, {}
        self.load_calls = []

    def asset(self, cab, externals=()):
        self.assets.append(FakeBundleAsset(cab, externals))
        return self

    def preload(self, pid, deps):
        self.add(self.name, pid, "PreloadData", m_Dependencies=list(deps))
        return self

    def scene_asset(self, asset_path, pid=2):
        self.add(self.name, pid, "AssetBundle", m_Container=[(asset_path, None)])
        return self

    def load_file(self, path, is_dependency=False, **_kw):
        self.load_calls.append((os.path.basename(path), bool(is_dependency)))
        f = types.SimpleNamespace(name=os.path.basename(path), is_dependency=is_dependency)
        self.files[os.path.basename(path)] = f
        return f


class BundleSceneFixture(Fixture):
    """loose level0 plus three Addressables bundles: a scene with a CAB closure (scene -> dep1 + dep2 -> dep1 cycle)."""
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.dir, "StreamingAssets", "aa")
        os.makedirs(self.root, exist_ok=True)
        self.scene_rel = "StreamingAssets/aa/scene.bundle"
        self.dep1_rel = "StreamingAssets/aa/dep1.bundle"
        self.dep2_rel = "StreamingAssets/aa/dep2.bundle"
        self.envs = {
            "scene.bundle": FakeBundleEnv("scene.bundle").asset("CAB-scene", ["archive:/CAB-dep1/CAB-dep1", "Library/unity default resources"])
                                                   .preload(1, ["cab-dep1", "cab-dep2"]).scene_asset("Assets/Scenes/Bundle Village.unity"),
            "dep1.bundle": FakeBundleEnv("dep1.bundle").asset("CAB-dep1").preload(1, ["cab-dep2"]),
            "dep2.bundle": FakeBundleEnv("dep2.bundle").asset("CAB-dep2").preload(1, ["cab-dep1"]),   # cycle back to dep1
        }
        for rel in (self.scene_rel, self.dep1_rel, self.dep2_rel):
            with open(os.path.join(self.dir, rel), "wb") as fh:
                fh.write(b"UnityFS\x00" + bytes(32))
            self.fake.extra_envs[os.path.basename(rel)] = self.envs[os.path.basename(rel)]
        # the bundle scene has more active MeshRenderers than the loose level0 shell, so auto-pick must choose it
        env = self.envs["scene.bundle"]
        for i in range(1, 7):
            env.add("scene.bundle", 1000 + i, "GameObject", m_Name="B%d" % i, m_IsActive=True)
            env.add("scene.bundle", 2000 + i, "Transform", m_GameObject=Pt(env, 1000 + i), m_Father=Pt(env, 0),
                    m_LocalPosition=V3(i, 0, 0), m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))
            env.add("scene.bundle", 3000 + i, "MeshRenderer", m_GameObject=Pt(env, 1000 + i), m_Enabled=True, m_Materials=[])


class TestBundleScenes(BundleSceneFixture):
    """Addressables / AssetBundle scene input: CAB index, recursive closure, cycles, missing CAB, inventory / auto pick."""

    def test_bundle_index_cab_map_and_scene_assets(self):
        idx = ug.bundle_index(self.dir)
        self.assertEqual(idx["cab_to_bundle"]["cab-scene"], self.scene_rel)
        self.assertEqual(idx["cab_to_bundle"]["cab-dep1"], self.dep1_rel)
        self.assertIn("cab-dep2", idx["cab_to_bundle"])
        self.assertEqual(idx["dependencies"][self.scene_rel], {"cab-dep1", "cab-dep2"})
        self.assertEqual(idx["externals"][self.scene_rel], {"cab-dep1"})
        self.assertEqual([s["asset"] for s in ug.bundle_scene_entries(idx)], ["Assets/Scenes/Bundle Village.unity"])
        self.assertEqual(idx["scenes"][0]["name"], "Bundle Village")
        # the index is cached: a second call does not re-open the bundle headers
        first = dict(idx["cab_to_bundle"])
        self.assertIs(ug.bundle_index(self.dir), idx)
        self.assertEqual(ug.bundle_index(self.dir)["cab_to_bundle"], first)

    def test_closure_follows_cab_names_and_terminates_on_cycles(self):
        closure, deps = ug.bundle_scene_closure(self.dir, self.scene_rel)
        self.assertEqual(closure, sorted([self.scene_rel, self.dep1_rel, self.dep2_rel]))
        self.assertEqual(deps, 2)                                    # dep1 + dep2; the scene bundle itself is not a dependency
        self.assertEqual(ug.bundle_scene_closure(self.dir, self.scene_rel)[0], closure)   # cached

    def test_prepare_loads_dependencies_with_is_dependency(self):
        env, info = ug.prepare_bundle_scene(self.dir, "Assets/Scenes/Bundle Village.unity")
        self.assertEqual((info["bundle"], info["name"]), (self.scene_rel, "Bundle Village"))
        self.assertEqual((info["dependencies"], info["closure_bundles"]), (2, 3))
        self.assertEqual(sorted(env.load_calls), sorted([("dep1.bundle", True), ("dep2.bundle", True)]))
        # dependency objects do not become export objects: the fake scene objects are untouched
        self.assertEqual(len([o for o in env.objects if o.type.name == "MeshRenderer"]), 6)

    def test_missing_cab_is_a_clear_error(self):
        broken = FakeBundleEnv("broken.bundle").asset("CAB-broken").preload(1, ["cab-does-not-exist"]).scene_asset("Assets/Scenes/Broken.unity")
        rel = "StreamingAssets/aa/broken.bundle"
        with open(os.path.join(self.dir, rel), "wb") as fh:
            fh.write(b"UnityFS\x00" + bytes(32))
        self.fake.extra_envs["broken.bundle"] = broken
        ug.bundle_index(self.dir, refresh=True)
        with self.assertRaises(ug.UnityGameError) as cm:
            ug.bundle_scene_closure(self.dir, rel)
        self.assertIn("dependency CAB not found", str(cm.exception))
        self.assertIn("cab-does-not-exist", str(cm.exception))
        partial, _ = ug.bundle_scene_closure(self.dir, rel, strict=False)   # inventory keeps listing the broken scene
        self.assertEqual(partial, [rel])
        _env, info = ug.prepare_bundle_scene(self.dir, {"bundle": rel}, allow_missing=True)   # explicit opt-in for a partial install
        self.assertEqual((info["missing_cabs"], info["missing_sample"]), (1, ["cab-does-not-exist"]))
        inv = ug.inventory(self.dir)
        broken = next(s for s in inv["scenes"] if s["file"] == rel)
        self.assertEqual((broken["bundle_scene"], broken["missing_cabs"]), (True, 1))
        self.assertNotEqual(ug.pick_scene(inv), rel)              # an incomplete bundle must not win the auto pick

    def test_inventory_lists_bundle_scene_and_pick_scene_chooses_it(self):
        inv = ug.inventory(self.dir)
        bundle = next(s for s in inv["scenes"] if s.get("bundle_scene"))
        self.assertEqual(bundle["file"], self.scene_rel)
        self.assertEqual((bundle["name"], bundle["dependencies"], bundle["closure_bundles"]), ("Bundle Village", 2, 3))
        self.assertGreater(bundle["active_renderers"], 0)
        self.assertEqual(ug.pick_scene(inv), self.scene_rel)
        text = ug.format_scene_ranking(inv)
        self.assertIn("Bundle Village", text)
        self.assertIn("bundle scene, 2 dependency bundles", text)

    def test_bundle_scene_is_not_a_prefab_source(self):
        data, rep = ug.export_scene(self.dir, self.scene_rel, prefabs=False)
        self.assertEqual(rep["bundle_scene"]["bundle"], self.scene_rel)
        self.assertEqual(rep["bundle_scene"]["dependencies"], 2)
        s = ug.validate_pack(data)
        self.assertEqual(json.loads(s["INDX"][0])["scene_name"], "Bundle Village")
        self.assertNotIn("PREF", s)                                    # the selected scene bundle is the active scene, not PREF records
        self.assertIsNotNone(rep.get("peak_rss_mb"))


class TestStreamingBundles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def touch(self, rel, head=b"UnityFS\x00"):
        p = os.path.join(self.dir, "StreamingAssets", rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(head)
        return p

    def test_discovers_classic_and_addressable_bundles_but_not_sidecars(self):
        self.touch("AssetBundles/logos")
        self.touch("AssetBundles/waterdisplacement")
        self.touch("aa/catalog.json", b'{"m_LocatorId":"x"}')
        self.touch("aa/settings.json", b'{"m_Editor":"x"}')
        self.touch("aa/AddressablesLink/link.xml", b"<linker/>")
        self.touch("aa/StandaloneWindows64/aerogel.prefab_abc.bundle")
        self.touch("aa/StandaloneWindows64/main.unity_abc.bundle")
        self.touch("aa/StandaloneWindows64/contenthash-no-extension", b"opaque bundle bytes")
        self.touch("aa/StandaloneWindows64/data.json", b"{}")
        self.touch("notes.txt", b"not a bundle")
        self.assertEqual(ug.streaming_bundles(self.dir), [
            "StreamingAssets/AssetBundles/logos",
            "StreamingAssets/AssetBundles/waterdisplacement",
            "StreamingAssets/aa/StandaloneWindows64/aerogel.prefab_abc.bundle",
            "StreamingAssets/aa/StandaloneWindows64/contenthash-no-extension",
            "StreamingAssets/aa/StandaloneWindows64/main.unity_abc.bundle",
        ])
        self.assertTrue(ug.is_asset_bundle(os.path.join(self.dir, "StreamingAssets", "AssetBundles", "logos")))
        self.assertFalse(ug.is_asset_bundle(os.path.join(self.dir, "StreamingAssets", "notes.txt")))

    def test_no_streaming_assets_is_empty(self):
        self.assertEqual(ug.streaming_bundles(self.dir), [])


class TestAddressablesCatalogs(unittest.TestCase):
    """catalog.json / catalog.bin / content_state -> address -> bundle, and bundles as export sources."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.dir, "StreamingAssets", "aa", "StandaloneWindows64"))
        os.makedirs(os.path.join(self.dir, "StreamingAssets", "custom"))
        self.bundle = "StreamingAssets/aa/StandaloneWindows64/area.bundle"
        with open(os.path.join(self.dir, self.bundle), "wb") as fh:
            fh.write(b"UnityFS\x00" + bytes(32))

    def test_json_catalog_maps_address_to_bundle(self):
        cat = os.path.join(self.dir, "StreamingAssets", "aa", "catalog.json")
        build_catalog_json(cat, ["World/Room", "World/Door"], "StreamingAssets/aa/StandaloneWindows64/area.bundle")
        parsed = ug.read_addressables_catalog(cat)
        self.assertEqual((parsed["format"], parsed["locator_id"]), ("json", "TestCatalog"))
        self.assertEqual(parsed["key_count"], 3)
        asset = parsed["keys"]["World/Room"][0]
        self.assertEqual((asset["provider"], asset["resource_type"], asset["internal_id"]),
                         ("UnityEngine.ResourceManagement.ResourceProviders.BundledAssetProvider", "UnityEngine.GameObject", "Assets/Foo.prefab"))
        self.assertEqual(asset["dependencies"][0]["internal_id"], "StreamingAssets/aa/StandaloneWindows64/area.bundle")
        a = ug.addressables_data(self.dir)
        self.assertEqual(a["catalogs"][0]["resolved_bundles"], 1)
        self.assertEqual(a["bundles"], [self.bundle])
        rec = {r["address"]: r for r in a["addresses"]}
        self.assertEqual(rec["World/Door"]["bundles"], [self.bundle])
        self.assertEqual(rec["World/Door"]["resource_type"], "UnityEngine.GameObject")

    def test_binary_catalog_maps_address_to_bundle(self):
        cat = os.path.join(self.dir, "StreamingAssets", "aa", "catalog.bin")
        build_catalog_bin(cat, ["World/Room", "World/Door"], "StreamingAssets/aa/StandaloneWindows64/area.bundle")
        parsed = ug.read_addressables_catalog(cat)
        self.assertEqual((parsed["format"], parsed["locator_id"], parsed["build_result_hash"]),
                         ("binary", "TestCatalog", "abcdef0123456789abcdef0123456789"))
        asset = parsed["keys"]["World/Room"][0]
        self.assertEqual(asset["dependencies"][0]["provider"],
                         "UnityEngine.ResourceManagement.ResourceProviders.AssetBundleProvider")
        a = ug.addressables_data(self.dir)
        self.assertEqual((a["catalogs"][0]["format"], a["catalogs"][0]["resolved_bundles"]), ("binary", 1))
        rec = {r["address"]: r for r in a["addresses"]}
        self.assertEqual(rec["World/Room"]["bundles"], [self.bundle])

    def test_content_state_json_and_binary_add_bundle_sources(self):
        state_json = os.path.join(self.dir, "StreamingAssets", "aa", "content_state.json")
        state_bin = os.path.join(self.dir, "StreamingAssets", "aa", "addressables_content_state.bin")
        build_content_state_json(state_json, [self.bundle])
        build_content_state_bin(state_bin, [self.bundle])
        a = ug.addressables_data(self.dir)
        self.assertEqual({s["format"] for s in a["content_state"]}, {"json", "binary"})
        self.assertEqual(a["bundles"], [self.bundle])
        self.assertEqual(len(a["bundle_refs"]), 1)

    def test_catalog_is_an_export_input(self):
        cat = os.path.join(self.dir, "StreamingAssets", "aa", "catalog.json")
        build_catalog_json(cat, ["World/Room"], self.bundle)
        files = dict(ug.input_files(self.dir, "level0"))
        self.assertEqual(files.get("StreamingAssets/aa/catalog.json"), os.path.getsize(cat))
        first = ug.cache_key(self.dir, "level0", {})
        with open(cat, "a", encoding="utf-8") as fh:
            fh.write(" ")
        self.assertNotEqual(first, ug.cache_key(self.dir, "level0", {}))

    def test_catalog_referenced_opaque_bundle_is_a_streaming_source(self):
        rel = "StreamingAssets/custom/opaque"
        with open(os.path.join(self.dir, rel), "wb") as fh:
            fh.write(b"not a UnityFS header")
        cat = os.path.join(self.dir, "StreamingAssets", "aa", "catalog.json")
        build_catalog_json(cat, ["World/Room"], rel)
        self.assertIn(rel, ug.streaming_bundles(self.dir))
        self.assertNotIn(rel, ug._bundle_files_on_disk(self.dir))

    def test_catalog_and_content_state_bin_are_not_treated_as_bundles(self):
        cat = os.path.join(self.dir, "StreamingAssets", "aa", "catalog.bin")
        build_catalog_bin(cat, ["World/Room"], self.bundle)
        state = os.path.join(self.dir, "StreamingAssets", "aa", "addressables_content_state.bin")
        build_content_state_bin(state, [self.bundle])
        self.assertEqual(ug.streaming_bundles(self.dir), [self.bundle])


class CatalogBundleFixture(Fixture):
    """Subnautica-like empty scene + a bundle that only the catalog names (opaque file in a custom folder)."""

    world_builder = staticmethod(build_empty_world)

    def setUp(self):
        super().setUp()
        self.bundle = os.path.join(self.dir, "StreamingAssets", "custom", "opaque")
        os.makedirs(os.path.dirname(self.bundle), exist_ok=True)
        with open(self.bundle, "wb") as fh:
            fh.write(b"opaque bundle bytes")
        self.fake.extra_envs["opaque"] = build_bundle_env("opaque")
        os.makedirs(os.path.join(self.dir, "StreamingAssets", "aa"), exist_ok=True)
        build_catalog_json(os.path.join(self.dir, "StreamingAssets", "aa", "catalog.json"), ["BundleProp"],
                           "StreamingAssets/custom/opaque")

    def test_catalog_bundle_feeds_scene_export(self):
        data, rep = ug.export_scene(self.dir, "auto")
        self.assertEqual(rep["catalog_files"], 1)
        self.assertEqual(rep["catalog_bundles"], 1)
        self.assertEqual((rep["bundle_files"], rep["bundles_loaded"]), (1, 1))
        self.assertGreater(rep["bundle_prefabs"], 0)
        c = json.loads(ug.validate_pack(data)["INDX"][0])["counts"]
        self.assertGreater(c["prefabs"], 0)

    def test_asset_graph_marks_catalog_and_bundle_rows(self):
        g = ug.asset_graph(self.dir)
        kinds = {s["kind"] for s in g["sources"]}
        self.assertTrue({"catalog", "bundle", "scene"}.issubset(kinds))
        bundle_row = next(s for s in g["sources"] if s["kind"] == "bundle")
        self.assertIn("BundleProp", bundle_row["addresses"])
        self.assertGreater(bundle_row["objects"], 0)
        self.assertIn("MeshRenderer", bundle_row["objects_by_type"])
        rec = {r["address"]: r for r in g["addressables"]["addresses"]}
        self.assertEqual(rec["BundleProp"]["bundles"], ["StreamingAssets/custom/opaque"])
        self.assertEqual(g["addressables"]["catalogs"][0]["address_count"], 2)


class BundleFixture(PrefabFixture):
    """the prefab fixture plus one plain StreamingAssets AssetBundle with its own prefab root."""

    def setUp(self):
        super().setUp()
        self.bundle = os.path.join(self.dir, "StreamingAssets", "AssetBundles", "streamingbundle")
        os.makedirs(os.path.dirname(self.bundle))
        with open(self.bundle, "wb") as fh:
            fh.write(b"UnityFS\x00" + bytes(32))
        self.fake.extra_envs["streamingbundle"] = build_bundle_env()

    def test_bundle_prefab_is_exported(self):
        data, rep = ug.export_scene(self.dir, "level0")
        s = ug.validate_pack(data)
        c = json.loads(s["INDX"][0])["counts"]
        self.assertEqual((rep["bundle_files"], rep["bundles_loaded"], rep["bundle_errors"], rep["bundle_prefabs"]), (1, 1, 0, 1))
        self.assertEqual(rep["bundle_prefab_nodes"], 2)
        self.assertEqual((rep["prefabs"], rep["prefab_nodes"]), (4, 9))          # 3 asset prefabs + the bundle prefab
        self.assertEqual(c["prefabs"], 4)
        names = s["STRS"][0].decode("utf-8").split("\n")
        pf = struct.unpack("<%di" % (c["prefabs"] * ug.PREF_W), s["PREF"][0])
        roots = {names[pf[i * ug.PREF_W]] for i in range(c["prefabs"])}
        self.assertIn("BundleProp", roots)

    def test_no_bundles_option_skips_streaming_assets(self):
        _data, rep = ug.export_scene(self.dir, "level0", bundles=False)
        self.assertEqual(rep["prefabs"], 3)
        self.assertEqual(rep["bundle_files"], 0)

    def test_cache_key_includes_bundle_content(self):
        rel = "StreamingAssets/AssetBundles/streamingbundle"
        self.assertIn((rel, os.path.getsize(self.bundle)), ug.input_files(self.dir, "level0"))
        k1 = ug.cache_key(self.dir, "level0", {})
        with open(self.bundle, "ab") as fh:
            fh.write(b"changed")
        self.assertNotEqual(k1, ug.cache_key(self.dir, "level0", {}))


class BundleOnlyFixture(Fixture):
    """Subnautica-like: serialized scene has no renderer, all content is in a plain bundle; auto export must still work."""

    world_builder = staticmethod(build_empty_world)

    def setUp(self):
        super().setUp()
        self.bundle = os.path.join(self.dir, "StreamingAssets", "AssetBundles", "streamingbundle")
        os.makedirs(os.path.dirname(self.bundle))
        with open(self.bundle, "wb") as fh:
            fh.write(b"UnityFS\x00" + bytes(32))
        self.fake.extra_envs["streamingbundle"] = build_bundle_env()

    def test_auto_export_falls_back_to_bundle_content(self):
        self.assertEqual(ug.inventory(self.dir)["scenes"][0]["active_renderers"], 0)
        self.assertEqual(ug.pick_scene(ug.inventory(self.dir)), "level0")
        data, rep = ug.export_scene(self.dir, "auto")
        c = json.loads(ug.validate_pack(data)["INDX"][0])["counts"]
        self.assertEqual(rep["scene"], "level0")
        self.assertEqual((rep["bundle_prefabs"], c["prefabs"], c["prefab_nodes"]), (1, 1, 2))
        self.assertGreater(c["meshes"], 0)


class TestAssetGraph(PrefabFixture):
    """asset_graph: source rows, scene records and entry prefabs (no UnityPy, no game data)."""

    def test_graph_sources_scenes_and_entry_prefabs(self):
        g = ug.asset_graph(self.dir)
        kinds = {s["kind"] for s in g["sources"]}
        self.assertIn("scene", kinds)
        self.assertIn("prefab", kinds)
        scene = next(s for s in g["sources"] if s["kind"] == "scene")
        self.assertEqual((scene["file"], scene["objects"]), ("level0", len(self.fake.world.objects)))
        self.assertGreater(scene["renderers_active"], 0)
        pref = next(s for s in g["sources"] if s["kind"] == "prefab" and s["file"] == "sharedassets1.assets")
        self.assertGreater(pref["refs"], 0)
        self.assertEqual(g["scenes"][0]["file"], "level0")
        names = {p["name"] for p in g["entry_prefabs"]}
        self.assertTrue({"DungeonRoom", "Props", "TriggerZone"}.issubset(names))
        self.assertNotIn("NoVisual", names)                       # a renderer-less / collider-less root is not an entry
        self.assertEqual(ug.pick_scene(g), "level0")

    def test_bundle_and_streaming_sources(self):
        self.fake.extra_envs["streamingbundle"] = build_bundle_env()
        bundle = os.path.join(self.dir, "StreamingAssets", "AssetBundles", "streamingbundle")
        os.makedirs(os.path.dirname(bundle), exist_ok=True)
        with open(bundle, "wb") as fh:
            fh.write(b"UnityFS\x00" + bytes(32))
        os.makedirs(os.path.join(self.dir, "StreamingAssets", "data"))
        with open(os.path.join(self.dir, "StreamingAssets", "data", "catalog.json"), "w") as fh:
            fh.write("{}")
        g = ug.asset_graph(self.dir)
        kinds = {s["kind"] for s in g["sources"]}
        self.assertIn("bundle", kinds)
        self.assertIn("streaming", kinds)
        self.assertIn("BundleProp", {p["name"] for p in g["entry_prefabs"]})

    def test_inventory_and_export_report_carry_the_ranked_list(self):
        inv = ug.inventory(self.dir)
        self.assertEqual(inv["scene_rank"][0]["file"], "level0")
        _data, rep = ug.export_scene(self.dir, "auto")
        self.assertEqual(rep["scene_rank"][0]["file"], "level0")
        self.assertEqual(rep["scene_rank"][0]["rank"], 1)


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

    def test_game_assembly_from_scripting_json_exports_data_and_resolves_clips(self):
        """an asmdef game (ADVR.dll) keeps its MonoBehaviour fields -> DATA -> only the referenced clips (not all three)."""
        os.makedirs(os.path.join(self.dir, "Managed"))
        with open(os.path.join(self.dir, "Managed", "ADVR.dll"), "wb") as fh:
            fh.write(b"ADVR")
        with open(os.path.join(self.dir, "ScriptingAssemblies.json"), "w") as fh:
            json.dump({"names": ["ADVR.dll", "UnityEngine.dll", "System.dll"]}, fh)
        self.fake.world.by_file[("level0", 705)]._d["m_AssemblyName"] = "ADVR"      # DataProbe (references beep + longloop)
        data, rep = self.export()
        s = ug.validate_pack(data)
        self.assertIn("DATA", s)
        self.assertEqual(rep["dataobjects"]["objects"], 1)          # GameData is Assembly-CSharp -> not a game assembly here
        self.assertEqual(rep["dataobjects"]["data_assemblies"], ["ADVR"])
        self.assertEqual((rep["audio_count"], rep["audio_referenced"], rep["audio_total"]), (2, 2, 3))
        self.assertEqual(self.names_of(s), ["beep", "longloop"])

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

    def test_mesh_geometry_splits_and_rebuilds(self):
        pb = ug.PackBuilder()
        originals = []
        for i in range(12):
            m = ug.primitive_mesh("Cube")
            m["v"] = [(x + i * 3.0, y, z) for (x, y, z) in m["v"]]
            pb.meshes.append(m)
            originals.append(m)
        main, parts = pb.build_bundle({}, part_limit=4000)
        s = ug.validate_pack(main)
        self.assertTrue(any(p["kind"] == "meshes" for p in parts))
        self.assertTrue(all(p["size"] <= 4000 for p in parts))
        self.assertEqual(len(ug._manifest_entries(s)), len(parts))
        mw = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
        self.assertLess(s["VPOS"][1], sum(len(m["v"]) for m in originals))
        ext = [bool(mw[i * ug.MESH_W + 6] & ug.MESH_EXTERNAL) for i in range(len(originals))]
        self.assertTrue(any(ext))
        self.assertTrue(all(mw[i * ug.MESH_W] == -1 and mw[i * ug.MESH_W + 2] == -1 and mw[i * ug.MESH_W + 7] >= 1
                            for i in range(len(originals)) if ext[i]))
        got = [None] * len(originals)
        vpos = s["VPOS"][0]
        idxw = s["IDX "][0]
        for i, m in enumerate(originals):
            if ext[i]:
                continue
            fv, _vc, fi = mw[i * ug.MESH_W], mw[i * ug.MESH_W + 1], mw[i * ug.MESH_W + 2]
            vc, ic = len(m["v"]), sum(len(t) for t in m["subs"])
            pos = struct.unpack_from("<%df" % (vc * 3), vpos, fv * 12)
            idx = struct.unpack_from("<%di" % ic, idxw, fi * 4)
            got[i] = (pos, idx)
        for p in parts:
            if p["kind"] != "meshes":
                continue
            ps = ug.validate_part(p["bytes"], s)
            recs = struct.unpack("<%di" % (ps["MSLC"][1] * ug.MSLC_W), ps["MSLC"][0])
            for k in range(ps["MSLC"][1]):
                g = recs[k * ug.MSLC_W]
                vc, ic = len(originals[g]["v"]), sum(len(t) for t in originals[g]["subs"])
                pos = struct.unpack_from("<%df" % (vc * 3), ps["MVPS"][0], recs[k * ug.MSLC_W + 1])
                idx = struct.unpack_from("<%di" % ic, ps["MIDX"][0], recs[k * ug.MSLC_W + 6])
                got[g] = (pos, idx)
        for i, m in enumerate(originals):
            self.assertIsNotNone(got[i])
            pos, idx = got[i]
            self.assertEqual(pos, tuple(float(x) for v in m["v"] for x in v))
            self.assertEqual(idx, tuple(x for t in m["subs"] for x in t))

    def test_one_mesh_bigger_than_the_limit_errors(self):
        pb = ug.PackBuilder()
        big = dict(v=[(float(i), 0.0, 0.0) for i in range(600)], n=[], uv=[], col=None, subs=[[0, 1, 2]])
        pb.meshes.append(big)
        with self.assertRaises(ug.UnityGameError):
            pb.build_bundle({}, part_limit=4000)

    def test_mesh_part_mutants(self):
        pb = ug.PackBuilder()
        for i in range(8):
            pb.meshes.append(ug.primitive_mesh("Cube"))
        main, parts = pb.build_bundle({}, part_limit=4000)
        s = ug.read_pack(main)
        p = next(x for x in parts if x["kind"] == "meshes")
        b = p["bytes"]
        ps = ug.read_part_pack(b)
        e = 32 + 16 * list(ps).index("MSLC")
        so = struct.unpack_from("<i", b, e + 4)[0]
        for word, val in ((0, 9999), (7, 1)):
            bad = bytearray(b)
            struct.pack_into("<i", bad, so + word * 4, val)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_part(bytes(bad), s)
        for word, val in ((1, -1), (6, -1)):
            bad = bytearray(b)
            struct.pack_into("<i", bad, so + word * 4, val)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_part(bytes(bad), s)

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


class TestCommonPack(CommonFixture):
    """two scenes sharing a texture + mesh -> one copy in <game>_common.gup, scene packs keep CREF references."""

    def export(self, **kw):
        return ug.export_common(self.dir, ["level0", "level1"], game="tiny", **kw)

    def test_shared_texture_and_mesh_are_referenced(self):
        base0, _ = ug.export_scene(self.dir, "level0")
        base1, _ = ug.export_scene(self.dir, "level1")
        res = self.export()
        self.assertIsNotNone(res["common"])
        self.assertEqual(ug.validate_common_pack(res["common"]), ug.read_common_pack(res["common"]))
        man = ug.common_manifest(res["common"])
        self.assertEqual(len([m for m in man if m["type"] == "texture"]), 1)          # WallTex, one copy
        self.assertEqual(len([m for m in man if m["type"] == "mesh"]), 1)             # the shared built-in cube, one copy
        cs = ug.read_common_pack(res["common"])
        cnames = cs["STRS"][0].decode("utf-8").split("\n")
        cti = struct.unpack("<%di" % (cs["TEXI"][1] * ug.TEXI_W), cs["TEXI"][0])
        self.assertEqual([cnames[cti[i * ug.TEXI_W + 6]] for i in range(cs["TEXI"][1])], ["WallTex"])
        self.assertEqual([m["hash"] for m in man if m["type"] == "texture"], [man[0]["hash"]])

        for sc in res["scenes"]:
            s = ug.validate_pack(sc["main"])                                           # old base sections stay valid
            self.assertIn("CREF", s)
            snames = s["STRS"][0].decode("utf-8").split("\n")
            ti = struct.unpack("<%di" % (s["TEXI"][1] * ug.TEXI_W), s["TEXI"][0])
            wall = next(i for i in range(s["TEXI"][1]) if snames[ti[i * ug.TEXI_W + 6]] == "WallTex")
            self.assertTrue(ti[wall * ug.TEXI_W + 5] & ug.TEXI_COMMON)
            self.assertEqual(ti[wall * ug.TEXI_W + 3], 0)                               # no local TEXD payload
            mi = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
            cube = next(i for i in range(s["MESH"][1]) if mi[i * ug.MESH_W + 6] & ug.MESH_COMMON)
            self.assertEqual((mi[cube * ug.MESH_W], mi[cube * ug.MESH_W + 2], mi[cube * ug.MESH_W + 7]), (-1, -1, 0))
            self.assertIn(sc["common_refs"], (4, 5))                                    # 1 texture + 1 mesh + 2 / 3 clips
            self.assertEqual(s["CREF"][1], sc["common_refs"])

        before = len(base0) + len(base1)
        after = sum(len(sc["main"]) for sc in res["scenes"]) + len(res["common"])
        self.assertEqual(res["report"]["before_bytes"], before)
        self.assertEqual(res["report"]["after_bytes"], after)
        self.assertLess(after, before)
        self.assertEqual(res["report"]["saved_bytes"], before - after)

    def test_common_validation_rejects_mutants(self):
        res = self.export()
        s = ug.read_pack(res["scenes"][0]["main"])
        off = struct.unpack_from("<i", res["scenes"][0]["main"], 32 + 16 * list(s).index("CREF") + 4)[0]
        for word, val in ((0, 9), (1, 999)):
            bad = bytearray(res["scenes"][0]["main"])
            struct.pack_into("<i", bad, off + word * 4, val)
            with self.assertRaises(ug.UnityGameError):
                ug.validate_pack(bytes(bad))
        cs = ug.read_common_pack(res["common"])
        coff = struct.unpack_from("<i", res["common"], 32 + 16 * list(cs).index("CMNI") + 4)[0]
        bad = bytearray(res["common"])
        struct.pack_into("<i", bad, coff + 1 * 4, 999)                                   # CMNI mesh index out of range
        with self.assertRaises(ug.UnityGameError):
            ug.validate_common_pack(bytes(bad))

    def test_deterministic(self):
        a = self.export()
        b = self.export()
        self.assertEqual(hashlib.sha1(a["common"]).hexdigest(), hashlib.sha1(b["common"]).hexdigest())
        for x, y in zip(a["scenes"], b["scenes"]):
            self.assertEqual(hashlib.sha1(x["main"]).hexdigest(), hashlib.sha1(y["main"]).hexdigest())

    def test_writes_game_named_files(self):
        out = os.path.join(self.dir, "out")
        res = self.export(out_dir=out)
        self.assertEqual(sorted(os.listdir(out)), ["tiny_common.gup", "tiny_level0.gup", "tiny_level1.gup"])
        with open(os.path.join(out, "tiny_common.gup"), "rb") as fh:
            self.assertEqual(fh.read(), res["common"])
        for name in ("tiny_level0.gup", "tiny_level1.gup"):
            with open(os.path.join(out, name), "rb") as fh:
                ug.validate_pack(fh.read())

    def test_shared_assets_are_removed_from_split_parts(self):
        """a texture / mesh / clip already moved to a kind-21 part is shared too: the common pack holds it once and the part is
        rebuilt without it (or dropped when it becomes empty), with MANI / mesh ordinals still valid."""
        shared_tex = bytes((i * 3) & 255 for i in range(64 * 64 * 4))
        shared_audio = struct.pack("<5000f", *([0.25] * 5000))
        nv = 801
        big = dict(v=[(float(i) * 0.01, 0.0, 0.0) for i in range(nv)], n=[(0.0, 0.0, 1.0)] * nv, uv=[(0.0, 0.0)] * nv,
                   col=None, subs=[list(range(nv))])

        def make(unique):
            pb = ug.PackBuilder()
            pb.add_mesh(("big",), lambda: {k: (list(v) if isinstance(v, list) else v) for k, v in big.items()})
            pb.add_texture(("uniq",), lambda: dict(w=64, h=64, mips=1, flags=0, data=unique, name=pb.name("Unique")))
            pb.add_texture(("shared",), lambda: dict(w=64, h=64, mips=1, flags=0, data=shared_tex, name=pb.name("Shared")))
            pb.audio.append(dict(rate=22050, pcm=shared_audio, name=pb.name("SharedClip")))
            pb.audio.append(dict(rate=22050, pcm=unique[:4000], name=pb.name("UniqueClip")))
            mat = pb.add_material(("m",), lambda: ug.make_material(tex=1))
            pb.add_node(0, [mat], "Node", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
            main, parts = pb.build_bundle({}, part_limit=31000)
            self.assertTrue(any(p["kind"] == "textures" for p in parts))
            self.assertTrue(any(p["kind"] == "meshes" for p in parts))
            return dict(main=main, parts=parts)
        packs = [make(bytes([1, 2]) * 8192), make(bytes([3, 4]) * 8192)]
        parsed = [ug.read_pack(p["main"]) for p in packs]
        assets = [ug._scene_assets(s, p["parts"]) for s, p in zip(parsed, packs)]
        shared = ug._shared_common_assets(assets)
        self.assertTrue(shared["texture"] and shared["mesh"] and shared["audio"])
        common, info = ug._build_common_pack(ug._collect_common_assets(assets, shared), "tiny")
        ug.validate_common_pack(common)
        self.assertEqual(info["textures"], 1)                                       # only the shared 64x64 texture
        self.assertEqual(info["meshes"], 1)
        self.assertEqual(info["audio"], 1)
        for s, p, a in zip(parsed, packs, assets):
            main, parts = ug._rewrite_scene_for_common(s, p["parts"], a, shared)
            s2 = ug.validate_pack(main)
            for part in parts:
                ug.validate_part(part["bytes"], s2)
            self.assertIn("CREF", s2)
            self.assertTrue(s2["CREF"][1] >= 3)
            # no remaining external record points at a dropped / renumbered part
            mw = struct.unpack("<%di" % (s2["MESH"][1] * ug.MESH_W), s2["MESH"][0])
            ordinals = {mw[i * ug.MESH_W + 7] for i in range(s2["MESH"][1]) if mw[i * ug.MESH_W + 6] & ug.MESH_EXTERNAL}
            self.assertTrue(all(1 <= o <= sum(1 for q in parts if q["kind"] == "meshes") for o in ordinals))
class TestTexdOffsetLimit(unittest.TestCase):
    """TEXI word 3 / TSLC slices are signed i32: force a >2 GiB layout with a mock writer (no 2 GiB allocation) and prove a normal
    texture pack is still written byte-for-byte in the old, un-split layout."""

    class MockWriter:
        """counting TEXD writer; nothing is stored, so the offset can start past 2^31."""
        def __init__(self, start=0):
            self.pos = start
            self.writes = []

        def tell(self):
            return self.pos

        def write(self, data):
            self.writes.append(len(data))
            self.pos += len(data)

    def texture(self, data, name=0):
        return dict(w=1, h=1, mips=1, flags=0, name=name, data=data)

    def test_offset_past_2gib_is_refused(self):
        w = self.MockWriter(ug.MAX_I32 - 8)
        with self.assertRaisesRegex(ug.UnityGameError, "TEXD.*signed int32"):
            ug._texture_sections([self.texture(b"\0" * 16)], None, writer=w)
        self.assertEqual(w.writes, [])                                   # refused before a wrapped negative offset is written

    def test_external_textures_carry_no_inline_offset(self):
        w = self.MockWriter(ug.MAX_I32)
        texi, _ = ug._texture_sections([self.texture(b"\0" * 16)], set(), writer=w)
        words = struct.unpack("<8i", texi)
        self.assertEqual(words[3], 0)                                    # external TEXI: offset is unused
        self.assertEqual(words[5] & ug.TEXI_EXTERNAL, ug.TEXI_EXTERNAL)
        self.assertEqual(w.pos, ug.MAX_I32)                              # no inline bytes written

    def test_build_bundle_splits_before_an_overflowing_texd(self):
        # shrink the i32 ceiling so a small synthetic texture set crosses it: build_bundle must skip the unsplit probe / blob
        old = ug.MAX_I32
        ug.MAX_I32 = 8192
        try:
            pb = ug.PackBuilder()
            for i in range(6):
                data = bytes([i + 1]) * 2000
                pb.add_texture(("t", i), lambda i=i, data=data: dict(w=500, h=1, mips=1, flags=0, name=pb.name("T%d" % i), data=data))
            main, parts = pb.build_bundle({}, part_limit=8192)
            self.assertTrue(any(p["kind"] == "textures" for p in parts))
            s = ug.validate_pack(main)
            self.assertIn("MANI", s)
            for p in parts:
                ug.validate_part(p["bytes"], s)
        finally:
            ug.MAX_I32 = old

    def test_normal_texture_pack_roundtrip_byte_identical(self):
        pb = ug.PackBuilder()
        pb.add_texture(("t", 0), lambda: dict(w=2, h=2, mips=1, flags=0, data=bytes(range(16)), name=pb.name("T")))
        b = pb.build({})
        s = ug.read_pack(b)
        self.assertNotIn("MANI", s)                                      # no split for a normal pack
        self.assertEqual(struct.unpack("<8i", s["TEXI"][0])[3], 0)        # first (only) texture still at TEXD offset 0
        self.assertEqual(ug.write_pack([(tag, data, count) for tag, (data, count) in s.items()]), b)   # exact old bytes
        self.assertEqual(pb.build({}), b)                                # deterministic, too


class TestAnimOwnersBursts(unittest.TestCase):
    """ANOW (Animator / Animation owners + scene node links) and PBRS (particle bursts): separate optional sections, exact layout, validators."""
    def namer(self):
        names = []
        def n(x):
            if x not in names:
                names.append(x)
            return names.index(x)
        return n, names

    def test_anow_roundtrip_and_mutants(self):
        n, names = self.namer()
        owners = [dict(kind=0, source=0, prefab=-1, path="Room/Fan/Mesh_Fan", controller=2, clip=-1, flags=7, speed=1.5, pos=(1, 2, 3), quat=(0, 0, 0, 1), scale=(1, 1, 1)),
                  dict(kind=1, source=1, prefab=0, path="MeshHolder/Rig", controller=-1, clip=1, flags=3)]
        links = [(0, 4, ""), (0, 5, "Base/Fan")]
        b, cnt = ug.anow_section(owners, links, n)
        self.assertEqual(cnt, 2)
        self.assertEqual(len(b), ug.ANOW_HDR * 4 + 2 * ug.ANOW_OWNER_W * 4 + 2 * ug.ANOW_LINK_W * 4)
        w = struct.unpack_from("<7i", b, 16)
        self.assertEqual((w[0], w[1], w[2], names[w[3]], w[4], w[5], w[6]), (0, 0, -1, "Room/Fan/Mesh_Fan", 2, -1, 7))
        self.assertEqual(struct.unpack_from("<f", b, 16 + 28)[0], 1.5)
        s = {"ANOW": (b, cnt)}
        ug._validate_anow(s, len(names), 6, 3, 2, 1)                   # ok
        for kw in (dict(nstr=1), dict(nnode=5), dict(nctrl=2), dict(nclip=1), dict(npref=0)):
            a = dict(nstr=len(names), nnode=6, nctrl=3, nclip=2, npref=1)
            a.update(kw)
            with self.assertRaises(ug.UnityGameError):
                ug._validate_anow(s, a["nstr"], a["nnode"], a["nctrl"], a["nclip"], a["npref"])
        for bad in (b[:-4], b + b"\0\0\0\0", struct.pack("<i", 2) + b[4:]):
            with self.assertRaises(ug.UnityGameError):
                ug._validate_anow({"ANOW": (bad, cnt)}, len(names), 6, 3, 2, 1)
        nan = bytearray(b)
        struct.pack_into("<f", nan, 16 + 32, float("nan"))
        with self.assertRaises(ug.UnityGameError):
            ug._validate_anow({"ANOW": (bytes(nan), cnt)}, len(names), 6, 3, 2, 1)

    def test_pbrs_roundtrip_and_mutants(self):
        b, cnt = ug.pbrs_section([(0, 0.0, 5, 10, 1, 0.0, 1.0), (2, 0.5, 3, 3, 0, 0.25, 0.5)])
        self.assertEqual((cnt, len(b)), (2, 16 + 64))
        ug._validate_pbrs({"PBRS": (b, cnt)}, 3)
        with self.assertRaises(ug.UnityGameError):
            ug._validate_pbrs({"PBRS": (b, cnt)}, 2)                   # particle index out of range
        bad = bytearray(b)
        struct.pack_into("<f", bad, 16 + 8, 99.0)                      # min > max
        with self.assertRaises(ug.UnityGameError):
            ug._validate_pbrs({"PBRS": (bytes(bad), cnt)}, 3)
        with self.assertRaises(ug.UnityGameError):
            ug._validate_pbrs({"PBRS": (b[:-1], cnt)}, 3)

    def test_old_section_layout_unchanged(self):
        # ANIM / PART keep their exact size (older readers validate size equality), the new data lives in separate sections
        b, _ = ug.anim_section(dict(clips=[], controllers=[]), lambda x: 0)
        self.assertEqual(len(b), ug.ANIM_HDR * 4)
        self.assertEqual(ug.PACK_WRITE_REV, 3)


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
        self.assertEqual(struct.unpack("<i", data[4:8])[0], ug.PACK_WRITE_REV)                    # PACK_REV 3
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
        ug._text_generator = lambda d, v, log=None, dummy_assemblies="": None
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
        old = ug.PACK_WRITE_REV
        ug.PACK_WRITE_REV = 1
        try:
            data, _ = self.export()
        finally:
            ug.PACK_WRITE_REV = old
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

    def test_cross_file_refs_are_resolved_next_to_the_ref(self):
        merged = ug.collect_data_objects(self.dir, "level0")
        doc = json.loads(ug.data_json(merged))
        probe = doc["classes"]["Game.DataProbe"]["objects"][0]
        # m_FileID 1 is sharedassets0.assets in the fixture; the target clip is not a DATA object, so the file name is the resolution
        self.assertEqual(probe["fields"]["clip"]["$target_file"], "sharedassets0.assets")
        self.assertEqual(probe["fields"]["clip"]["$ref"], 1)
        self.assertNotIn("$target_file", probe["fields"]["target"])       # same-file ref: no external file needed
        self.assertGreater(merged["report"]["data_refs_resolved"], 0)
        self.assertEqual(merged["report"]["data_refs_unresolved"], 0)
        d = self._records()
        self.assertEqual(d["fields"]["clip.$target_file"][0][3], "sharedassets0.assets")   # also in binary DATA
        self.assertEqual(d["fields"]["clip"][0][3], (1, 1))                                 # ref itself unchanged

    def test_resolve_data_refs_reports_target_class_and_name(self):
        r1 = dict(cls="L", file="level3", path_id=10, name="Moon", tree={"spawn": {"$ref": 500, "$file": 2}})
        r2 = dict(cls="Item", file="sharedassets1.assets", path_id=500, name="Shovel", tree={})
        stats = ug.resolve_data_refs([r1, r2], {"level3": ["globalgamemanagers.assets", "sharedassets1.assets"]})
        self.assertEqual(r1["tree"]["spawn"]["$target_file"], "sharedassets1.assets")
        self.assertEqual(r1["tree"]["spawn"]["$target_class"], "Item")
        self.assertEqual(r1["tree"]["spawn"]["$target_name"], "Shovel")
        self.assertEqual((stats["data_refs"], stats["data_refs_external"], stats["data_refs_target_exported"]), (1, 1, 1))
        self.assertEqual(ug.ref_target_file("level3", 3, {"level3": ["a.assets", "b.assets"]}), "")   # outside externals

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

    def setUp(self):
        super().setUp()
        from unittest.mock import patch
        # 3e866b83d: a missing numpy is a fatal icon-render error; these tests check the route / pack wiring (icons have TestPrefabIconFit)
        p = patch.object(ug, "render_prefab_icons", return_value={})
        p.start()
        self.addCleanup(p.stop)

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

    def test_il2cpp_ownership_index_entry(self):
        parent = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(parent, ignore_errors=True))
        root = os.path.join(parent, "CloverPit")
        data = os.path.join(root, "CloverPit_Data")
        os.makedirs(os.path.join(data, "il2cpp_data", "Metadata"))
        for p, b in ((os.path.join(root, "GameAssembly.dll"), b"MZ"), (os.path.join(data, "il2cpp_data", "Metadata", "global-metadata.dat"), b"m"),
                     (os.path.join(data, "globalgamemanagers"), b"\0" * 20 + b"2021.3.45f1")):
            with open(p, "wb") as fh:
                fh.write(b)
        own = ug.ownership([root], steam_root=os.path.join(parent, "nosteam"))
        e = own[ug.MOD]
        self.assertTrue(e["allowed"])                         # the game IS found / owned, just not convertible
        self.assertEqual((e["backend"], e["supported"], e["unity"]), ("il2cpp", False, "2021.3.45f1"))
        self.assertIn("IL2CPP", e["hint"])
        self.assertEqual(ug.build_index(own), {})             # the world must not request a pack
        g = ug.game_entry(own)
        self.assertTrue(g["found"])
        self.assertFalse(g["supported"])
        self.assertIn("IL2CPP", g["hint"])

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
        self.assertRegex(m["key"], r"^unity-cloverpit-level0-")      # the cache-name scheme carries the game id and the pack version prefix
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
        ug._text_generator = lambda d, v, log=None, dummy_assemblies="": object()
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


class TestSceneRanking(unittest.TestCase):
    """Synthetic scene lists: the auto ranking (active renderers, build index 0/1 tie-break, low-priority names) and --list-scenes text."""

    @staticmethod
    def scene(file, index, name, active=None, raw=None, **extra):
        s = dict(file=file, index=index, name=name)
        if active is not None:
            s["active_renderers"] = active
        if raw is not None:
            s["raw_renderers"] = raw
        s.update(extra)
        return s

    def test_active_renderers_beat_raw_count(self):
        inv = dict(scenes=[self.scene("level1", 1, "WaveContent", 6, 4422),
                           self.scene("level0", 0, "Play", 154, 3567),
                           self.scene("level2", 2, "Arenas", 0, 2746)])
        self.assertEqual(ug.pick_scene(inv), "level0")
        ranked = ug.rank_scenes(inv)
        self.assertEqual([r["file"] for r in ranked], ["level0", "level1", "level2"])
        self.assertIn("active renderers 154 of 3567", ranked[0]["reasons"])

    def test_menu_init_loading_and_samplescene_are_low(self):
        inv = dict(scenes=[self.scene("level0", 0, "MainMenu", 900, 1000),
                           self.scene("level1", 1, "InitScene", 800, 900),
                           self.scene("level2", 2, "StartupLoadingScene", 700, 800),
                           self.scene("level3", 3, "SampleSceneRelay", 600, 700),
                           self.scene("level9", 9, "Level3Vow", 100, 500)])
        self.assertEqual(ug.pick_scene(inv), "level9")
        ranked = ug.rank_scenes(inv)
        self.assertEqual(ranked[0]["file"], "level9")
        self.assertTrue(all(r["low_priority"] for r in ranked[1:]))
        self.assertIn("matches 'menu' -> low priority", ranked[1]["reasons"][0])

    def test_low_priority_scene_still_used_when_alone(self):
        inv = dict(scenes=[self.scene("level0", 0, "SampleScene", 5, 7)])
        self.assertEqual(ug.pick_scene(inv), "level0")
        self.assertEqual(ug.rank_scenes(inv)[0]["active_renderers"], 5)

    def test_empty_scene_never_beats_low_priority_content(self):
        inv = dict(scenes=[self.scene("level0", 0, "Bootstrap", 0, 0),
                           self.scene("level1", 1, "SampleScene", 500, 600)])
        self.assertEqual(ug.pick_scene(inv), "level1")

    def test_build_index_zero_one_is_tie_break(self):
        inv = dict(scenes=[self.scene("level5", 5, "Same", 100, 100),
                           self.scene("level0", 0, "Same", 100, 100)])
        self.assertEqual(ug.pick_scene(inv), "level0")
        inv["scenes"] = [self.scene("level5", 5, "Same", 100, 100),
                         self.scene("level1", 1, "Same", 100, 100)]
        self.assertEqual(ug.pick_scene(inv), "level1")

    def test_raw_count_fallback_when_no_active_renderers(self):
        inv = dict(scenes=[self.scene("level0", 0, "A", 0, 10), self.scene("level1", 1, "B", 0, 200)])
        self.assertEqual(ug.pick_scene(inv), "level1")
        old_inv = dict(scenes=[dict(file="level0", index=0, name="Old", meshrenderers=5),
                               dict(file="level1", index=1, name="Older", meshrenderers=50)])
        self.assertEqual(ug.pick_scene(old_inv), "level1")     # an inventory without active counts falls back to raw

    def test_pick_scene_falls_back_without_any_renderer(self):
        # a bundle-only game (Subnautica / Cult of the Lamb) has a loose shell scene with 0 renderers: the export must still
        # run on the bundle / prefab content instead of aborting on "no scene with mesh renderers".
        self.assertEqual(ug.pick_scene(dict(scenes=[self.scene("level0", 0, "Empty", 0, 0)])), "level0")

    def test_active_count_uses_hierarchy_and_ignores_renderer_enabled(self):
        env = Env("level0")
        add = lambda pid, t, **d: env.add("level0", pid, t, **d)  # noqa: E731
        add(1, "GameObject", m_Name="root", m_IsActive=True)
        add(101, "Transform", m_GameObject=Pt(env, 1), m_Father=Pt(env, 0))
        add(2, "GameObject", m_Name="on", m_IsActive=True)
        add(102, "Transform", m_GameObject=Pt(env, 2), m_Father=Pt(env, 101))
        add(201, "MeshRenderer", m_GameObject=Pt(env, 2), m_Enabled=False)
        add(3, "GameObject", m_Name="off", m_IsActive=False)
        add(103, "Transform", m_GameObject=Pt(env, 3), m_Father=Pt(env, 101))
        add(202, "MeshRenderer", m_GameObject=Pt(env, 3), m_Enabled=True)
        add(4, "GameObject", m_Name="child_of_off", m_IsActive=True)
        add(104, "Transform", m_GameObject=Pt(env, 4), m_Father=Pt(env, 103))
        add(203, "MeshRenderer", m_GameObject=Pt(env, 4), m_Enabled=True)
        add(5, "GameObject", m_Name="spr", m_IsActive=True)
        add(105, "Transform", m_GameObject=Pt(env, 5), m_Father=Pt(env, 101))
        add(204, "SpriteRenderer", m_GameObject=Pt(env, 5), m_Enabled=True)
        add(6, "GameObject", m_Name="line", m_IsActive=True)
        add(106, "Transform", m_GameObject=Pt(env, 6), m_Father=Pt(env, 101))
        add(205, "LineRenderer", m_GameObject=Pt(env, 6), m_Enabled=True)
        raw, active = ug._scene_renderer_counts(env)
        self.assertEqual(raw, dict(mesh=3, skinned=0, sprites=1, lines=1))
        self.assertEqual(active, dict(mesh=1, skinned=0, sprites=1, lines=1))

    def test_list_scenes_text_has_rank_and_reasons(self):
        txt = ug.format_scene_ranking(dict(scenes=[self.scene("level2", 2, "MainMenu", 500, 600),
                                                   self.scene("level7", 7, "CompanyBuilding", 247, 549)]))
        lines = txt.splitlines()
        self.assertIn("rank", lines[0])
        self.assertIn("level7", lines[1])
        self.assertIn("CompanyBuilding", lines[1])
        self.assertIn("active renderers 247 of 549", lines[1])
        self.assertIn("level2", lines[2])
        self.assertIn("low priority", lines[2])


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
        self.assertGreater(rep["prefabs"], 200)                        # prefab asset roots (sharedassets2 / resources), not placed in level2
        self.assertGreater(rep["prefab_nodes"], 5000)
        self.assertGreater(c.get("prefabs", 0), 200)
        self.assertIn("PREF", s)
        # PROF = the CloverPit profile + the auto-detected player camera (scale 1.6 / 6.0, spawn at the camera, lever / grid keys)
        p = json.loads(s["PROF"][0])
        self.assertAlmostEqual(p["scale"], 1.6 / 6.0, 5)
        self.assertEqual(p["camera"]["name"], "Camera Game")
        sp = p["spawn"]
        self.assertEqual(sp["node"], "CameraController/Slot")
        self.assertEqual(sp["yaw"], 0.0)
        self.assertAlmostEqual(sp["pos"][0], -1.25, 5)
        self.assertAlmostEqual(sp["pos"][1], 0.0, 5)
        self.assertAlmostEqual(sp["pos"][2], 2.45034, 4)
        self.assertEqual(p["lever"]["node"], "Cube.004")
        self.assertEqual(p["grid"]["cols"], 5)
        self.assertEqual(rep["extra_textures_missing"], [])
        self.assertGreater(rep["skinned_exported"], 0)                  # static bake of the scene pose
        self.assertGreater(rep["skinned_skipped_secondary_camera"], 0)  # reel symbols / UI models render into a RenderTexture
        self.assertGreater(rep.get("texts_hidden_profile", 0), 0)
        self.assertGreaterEqual(c.get("texts", 0), 10)                  # world-space TMP texts (HUD overlay texts are skipped; the profile keeps 12 slot texts)
        # split packs: every referenced clip is present, every file <= 95 MB, MANI lists the AUDIO / texture / mesh packs
        self.assertGreaterEqual(rep["audio_count"], 300)
        self.assertEqual(rep["audio_failed"], [])
        self.assertTrue(rep["parts"])
        self.assertTrue(all(p["kind"] in ("audio", "textures", "meshes") for p in rep["parts"]))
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
        self.assertGreaterEqual(c["lights"], 1)                         # the profile's skip_lights leaves the room light; disabled / skipped lights are not exported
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
        self.assertGreater(summ["exported_renderers"], 500)             # scene renderers (nodes also include sprites / lines / skinned bakes)
        self.assertLessEqual(summ["exported_renderers"], c["nodes"])
        self.assertGreater(summ["exported_textured"], 500)
        self.assertEqual(summ["exported_untextured"], 27)
        self.assertEqual(summ["textures_gained"], 0)
        self.assertGreaterEqual(summ["renderers_with_vertex_colour"], 1)
        untextured = {r["path"]: r for r in rows if r["renderer_textured"] == "no" and r["node_exported"] == "yes"}
        self.assertEqual(len(untextured), 27)
        self.assertIn("vertex colour", untextured["Room/SLOT TABLE/SlotMachine/MeshHolder/EFFECTS/JackpotGlowHolder/Scaler/Bouncer/GlowMesh"]["look_source"])
        self.assertIn("invisible", untextured["Camera Game/Canvas/Main Menu/Shifter/Scaler/Button (0)/Cube"]["look_source"])
        self.assertEqual(rep.get("materials_vertex_colour", 0) >= 1, True)
        again, _ = ug.export_scene(d, "auto", profile=prof)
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

class TestRealAdventureInstall(unittest.TestCase):
    """Ancient Dungeon VR, generic path (no --game profile): the hub scene plus its prefab assets. Read-only, skipped without ADVR_DATA."""
    @unittest.skipUnless(os.environ.get("ADVR_DATA"), "ADVR_DATA not set (BYOG: no game data in the repo)")
    def test_advr_homebase_and_prefabs(self):
        d = os.environ["ADVR_DATA"]
        inv = ug.inventory(d)
        self.assertEqual(ug.pick_scene(inv), "level1")
        data, rep = ug.export_scene(d, "auto")
        s = ug.validate_pack(data)
        c = json.loads(s["INDX"][0])["counts"]
        self.assertEqual(json.loads(s["INDX"][0])["scene_name"], "HomeBase")
        self.assertGreater(rep["prefabs"], 400)                        # 465 prefab roots in sharedassets0 / resources
        self.assertGreater(rep["prefab_nodes"], 5000)
        self.assertGreater(rep["prefab_meshes_unique"], 500)
        self.assertGreater(c.get("prefabs", 0), 400)
        self.assertEqual(rep["prefab_errors"], 0)
        for p in rep["parts"]:
            self.assertLessEqual(p["size"], 95 * 1024 * 1024)
        self.assertLessEqual(len(data), 95 * 1024 * 1024)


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


# ───────────────────────── ANIM / PART (animation clips + controllers, particles) ─────────────────────────
def _pack_u32(v):
    return struct.unpack("<I", struct.pack("<f", float(v)))[0]


def streamed_fixture(frames, curve_count):
    data = []
    for t, keys in frames:
        data += [_pack_u32(t), len(keys)]
        for idx, coeff in keys:
            data.append(idx & 0xFFFFFFFF)
            data += [_pack_u32(x) for x in coeff]
    return types.SimpleNamespace(data=data, curveCount=curve_count)


def muscle_clip(name, path_hash, sample_rate=30.0, stop=3.0, loop=False, frames=None, const=None):
    frames = frames or [(0.0, [(0, (0, 0, 0, 0)), (1, (0, 0, 0, 0)), (2, (0, 0, 0, 0))]),
                        (1.0, [(0, (0, 0, 0, 1)), (1, (0, 0, 0, 2)), (2, (0, 0, 0, 3))]),
                        (2.0, [(0, (0, 0, 0, 4)), (1, (0, 0, 0, 5)), (2, (0, 0, 0, 6))]),
                        (3.0, [(0, (0, 0, 0, 7)), (1, (0, 0, 0, 8)), (2, (0, 0, 0, 9))])]
    clip = types.SimpleNamespace(
        m_StreamedClip=streamed_fixture(frames, 3),
        m_DenseClip=types.SimpleNamespace(m_FrameCount=0, m_CurveCount=0, m_SampleRate=sample_rate, m_BeginTime=0.0, m_SampleArray=[]),
        m_ConstantClip=types.SimpleNamespace(data=list(const or [])))
    bind = types.SimpleNamespace(path=path_hash, attribute=1, typeID=4, classID=None)
    return types.SimpleNamespace(m_Name=name, m_SampleRate=sample_rate, m_Legacy=False, m_WrapMode=2 if loop else 0,
                                 m_MuscleClip=types.SimpleNamespace(m_Clip=OffsetPtr(clip), m_StartTime=0.0, m_StopTime=stop, m_LoopTime=loop),
                                 m_ClipBindingConstant=types.SimpleNamespace(genericBindings=[bind]))


def controller_fixture(clip_ptr, tos=(("Idle", 1), ("Run", 2), ("go", 3))):
    def crc(s):
        return ug.anim_path_hash(s)
    cond = types.SimpleNamespace(m_EventID=crc(tos[2][0]), m_ConditionMode=4, m_EventThreshold=1.0)
    trans = types.SimpleNamespace(m_DestinationState=1, m_HasExitTime=True, m_HasFixedDuration=True, m_Mute=False, m_Solo=False,
                                  m_TransitionDuration=0.2, m_ExitTime=1.0, m_ConditionConstantArray=[OffsetPtr(cond)])
    idle = types.SimpleNamespace(m_NameID=crc(tos[0][0]), m_Loop=True, m_Speed=1.0, m_TransitionConstantArray=[OffsetPtr(trans)],
                                 m_BlendTreeConstantArray=[])
    run = types.SimpleNamespace(m_NameID=crc(tos[1][0]), m_Loop=False, m_Speed=1.0, m_TransitionConstantArray=[],
                                m_BlendTreeConstantArray=[OffsetPtr(types.SimpleNamespace(
                                    m_NodeArray=[OffsetPtr(types.SimpleNamespace(m_ClipID=0))]))])
    sm = types.SimpleNamespace(m_DefaultState=0, m_StateConstantArray=[OffsetPtr(idle), OffsetPtr(run)], m_AnyStateTransitionConstantArray=[])
    vals = types.SimpleNamespace(m_ValueArray=[types.SimpleNamespace(m_ID=crc("go"), m_Type=4, m_Index=0)])
    defaults = types.SimpleNamespace(m_BoolValues=[False], m_IntValues=[], m_FloatValues=[])
    cc = types.SimpleNamespace(m_LayerArray=[OffsetPtr(types.SimpleNamespace(m_StateMachineIndex=0))],
                               m_StateMachineArray=[OffsetPtr(sm)], m_Values=OffsetPtr(vals), m_DefaultValues=OffsetPtr(defaults))
    return types.SimpleNamespace(m_Name="WalkController", m_TOS=[(crc(nm), nm) for nm, _ in tos], m_AnimationClips=[clip_ptr], m_Controller=cc)


def particle_tree():
    c = lambda v: {"minMaxState": 0, "scalar": v, "minScalar": v}
    return {
        "InitialModule": {"enabled": True, "startLifetime": c(1.0), "startSpeed": c(2.0), "startSize": c(0.5),
                          "startRotation": c(0.0), "gravityModifier": c(0.0), "maxNumParticles": 16,
                          "startColor": {"minColor": {"r": 1, "g": 1, "b": 1, "a": 1}, "maxColor": {"r": 1, "g": 1, "b": 1, "a": 1}}},
        "EmissionModule": {"enabled": True, "rateOverTime": c(10.0), "rateOverDistance": c(0.0), "m_BurstCount": 0, "m_Bursts": []},
        "ShapeModule": {"enabled": True, "type": 4, "angle": 25.0, "radiusThickness": 1.0, "radius": {"value": 1.0},
                        "arc": {"value": 360.0}, "m_Scale": {"x": 1, "y": 1, "z": 1}, "alignToDirection": False},
        "ColorModule": {"enabled": True, "gradient": {"maxGradient": {
            "m_NumColorKeys": 2, "m_NumAlphaKeys": 2, "ctime0": 0, "ctime1": 65535, "atime0": 0, "atime1": 65535,
            "key0": {"r": 1, "g": 1, "b": 1, "a": 1}, "key1": {"r": 1, "g": 0, "b": 0, "a": 0}}}},
        "SizeModule": {"enabled": True, "curve": {"maxCurve": {"m_Curve": [{"time": 0.0, "value": 1.0}, {"time": 1.0, "value": 0.0}]}},
                       "separateAxes": False},
        "UVModule": {"enabled": True, "mode": 0, "tilesX": 2, "tilesY": 2, "animationType": 0, "fps": 30.0, "cycles": 1.0,
                     "rowMode": 0, "rowIndex": 0, "frameOverTime": c(1.0), "startFrame": c(0.0), "sprites": []},
        "VelocityModule": {"enabled": True},
    }


def build_anim_world():
    env = build_world()
    f = "level0"
    path_hash = ug.anim_path_hash("root/child")
    clip = env.add(f, 911, "AnimationClip", m_Name="walk", m_SampleRate=30.0, m_Legacy=False, m_WrapMode=2,
                   m_MuscleClip=muscle_clip("walk", path_hash).m_MuscleClip, m_ClipBindingConstant=muscle_clip("walk", path_hash).m_ClipBindingConstant)
    env.add(f, 910, "AnimatorController", m_Name="WalkController", m_TOS=controller_fixture(Pt(env, 911)).m_TOS,
            m_AnimationClips=[Pt(env, 911)], m_Controller=controller_fixture(Pt(env, 911)).m_Controller)
    env.add(f, 900, "Animator", m_GameObject=Pt(env, 2), m_Enabled=True, m_Controller=Pt(env, 910))
    env.add(f, 920, "ParticleSystem", m_GameObject=Pt(env, 5), m_Enabled=True, lengthInSec=1.0, simulationSpeed=1.0, looping=True,
            prewarm=False, playOnAwake=True, moveWithTransform=0, tree=particle_tree())
    env.add(f, 921, "ParticleSystemRenderer", m_GameObject=Pt(env, 5), m_Enabled=True, m_Materials=[Pt(env, 301)], tree={"m_RenderMode": 0})
    return env


class AnimParticleFixture(Fixture):
    world_builder = staticmethod(build_anim_world)


class TestAnimationParticles(unittest.TestCase):
    def test_streamed_clip_frames(self):
        frames = streamed_fixture([(0.0, [(0, (0, 0, 0, 1))]), (1.0, [(0, (0, 0, 1, 2))]), (2.0, [(0, (0, 0, 2, 3))])], 1)
        out = ug.streamed_clip_frames(frames)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0][0], 0.0)
        self.assertEqual(out[1][1][0][1][3], 2.0)

    def test_decode_mecanim_and_legacy_clip(self):
        rep = {}
        d = muscle_clip("walk", ug.anim_path_hash("root/child"), stop=3.0)
        clip = ug.decode_animation_clip(d, {ug.anim_path_hash("root/child"): "root/child"}, rep)
        self.assertEqual(clip["name"], "walk")
        self.assertEqual(len(clip["tracks"]), 1)
        self.assertEqual(clip["tracks"][0]["path"], "root/child")
        self.assertEqual(clip["tracks"][0]["channel"], ug.ANIM_CH_POS)
        self.assertGreaterEqual(len(clip["tracks"][0]["keys"]), 2)
        self.assertGreaterEqual(rep["anim_tracks"], 1)
        legacy = types.SimpleNamespace(m_Name="old", m_SampleRate=24.0, m_Legacy=True, m_WrapMode=2, m_MuscleClip=None,
                                       m_PositionCurves=[types.SimpleNamespace(path="root/child", curve=types.SimpleNamespace(
                                           m_Curve=[types.SimpleNamespace(time=0.0, value=types.SimpleNamespace(x=1, y=2, z=3))]))],
                                       m_RotationCurves=[], m_EulerCurves=[], m_ScaleCurves=[])
        lc = ug.decode_animation_clip(legacy, {}, {})
        self.assertEqual(lc["flags"] & ug.ANIM_F_LEGACY, ug.ANIM_F_LEGACY)
        self.assertEqual(lc["tracks"][0]["keys"][0][1], (1.0, 2.0, 3.0))

    def test_controller_records(self):
        ctrl = controller_fixture(Pt(None, 911))
        recs = ug.animator_controller_records(ctrl, {ug._ptr_key(ctrl.m_AnimationClips[0]): 0}, {})
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["name"], "WalkController")
        self.assertEqual(recs[0]["default_state"], 0)
        self.assertEqual([s["name"] for s in recs[0]["states"]], ["Idle", "Run"])
        self.assertEqual(recs[0]["states"][1]["motion"], 0)
        self.assertEqual(recs[0]["transitions"][0]["to_state"], 1)
        self.assertEqual(recs[0]["transitions"][0]["conditions"][0]["param"], "go")

    def test_controller_invalid_targets_are_counted_not_exported(self):
        ctrl = controller_fixture(Pt(None, 911))
        sm = ctrl.m_Controller.m_StateMachineArray[0].data
        trans = sm.m_StateConstantArray[0].data.m_TransitionConstantArray[0].data
        cond = trans.m_ConditionConstantArray[0].data
        trans.m_DestinationState = 99
        rep = {}
        recs = ug.animator_controller_records(ctrl, {ug._ptr_key(ctrl.m_AnimationClips[0]): 0}, rep)
        self.assertEqual(recs[0]["transitions"], [])
        self.assertEqual(rep["anim_invalid_transition_dest"], 1)
        trans.m_DestinationState = 1
        cond.m_ConditionMode = 7                                                   # Unity NotEqual: no ANIM slot
        rep = {}
        recs = ug.animator_controller_records(ctrl, {ug._ptr_key(ctrl.m_AnimationClips[0]): 0}, rep)
        self.assertEqual(recs[0]["transitions"], [])                               # whole transition dropped, never unconditional
        self.assertEqual(rep["anim_invalid_condition_mode"], 1)

    def test_section_roundtrip_and_mutants(self):
        pb = ug.PackBuilder()
        pb.meshes.append(ug.primitive_mesh("Cube"))
        mat = pb.add_material(("m",), lambda: ug.make_material(cls=ug.CLASS_TRANSPARENT))
        pb.add_node(0, [mat], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.anim = dict(clips=[dict(name="c", sample_rate=30.0, start=0.0, stop=1.0, flags=0,
                                   tracks=[dict(path="n", channel=0, keys=[(0.0, (0, 1, 2)), (1.0, (1, 2, 3))])])],
                       controllers=[])
        pb.particles = [dict(name="fx", flags=0, duration=1.0, simulation_speed=1.0, life_state=0, life_scalar=1.0, life_min=1.0,
                             speed_state=0, speed_scalar=2.0, speed_min=2.0, size_state=0, size_scalar=1.0, size_min=1.0,
                             rot_state=0, rot_scalar=0.0, rot_min=0.0, gravity_state=0, gravity_scalar=0.0, gravity_min=0.0,
                             max_particles=8, start_color_min=(1, 1, 1, 1), start_color_max=(1, 1, 1, 1), emission_enabled=1,
                             rate_state=0, rate_scalar=10.0, rate_min=10.0, dist_state=0, dist_scalar=0.0, dist_min=0.0,
                             burst_count=0, shape_enabled=1, shape_type=4, shape_angle=25.0, shape_radius=1.0, shape_thickness=1.0,
                             shape_arc=360.0, shape_scale=(1, 1, 1), align=0, render_mode=0, material=mat, uv_enabled=1, uv_mode=0,
                             uv_tiles_x=2, uv_tiles_y=2, uv_animation=0, uv_fps=30.0, uv_cycles=1.0, uv_row_mode=0, uv_row_index=0,
                             uv_frame_state=0, uv_frame_scalar=1.0, uv_frame_min=0.0, uv_start_state=0, uv_start_scalar=0.0,
                             uv_start_min=0.0, colors=[(0.0, (1, 1, 1, 1)), (1.0, (1, 1, 1, 0))], sizes=[(0.0, 1.0), (1.0, 0.0)],
                             pos=(0, 0, 0), quat=(0, 0, 0, 1), scale=(1, 1, 1))]
        data = pb.build({})
        s = ug.validate_pack(data)
        self.assertIn("ANIM", s)
        self.assertIn("PART", s)
        self.assertEqual(s["ANIM"][1], 2)
        self.assertEqual(s["PART"][1], 1)
        # header version
        secs = [(tag, data2, count) for tag, (data2, count) in ug.read_pack(data).items()]
        bad = [(t, bytearray(d2), c) for t, d2, c in secs]
        for t, d2, _c in bad:
            if t == "ANIM":
                d2[0] = 2
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(ug.write_pack([(t, bytes(d2), c) for t, d2, c in bad]))
        # clip first track out of range
        bad = [(t, bytearray(d2), c) for t, d2, c in secs]
        for t, d2, _c in bad:
            if t == "ANIM":
                struct.pack_into("<i", d2, 80 + 20, 99)
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(ug.write_pack([(t, bytes(d2), c) for t, d2, c in bad]))
        # particle material out of range
        bad = [(t, bytearray(d2), c) for t, d2, c in secs]
        for t, d2, _c in bad:
            if t == "PART":
                struct.pack_into("<i", d2, 32 + 47 * 4, 99)
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(ug.write_pack([(t, bytes(d2), c) for t, d2, c in bad]))

    def test_condition_mode_7_is_valid(self):
        # Unity 2020.3 serializes AnimatorConditionMode Equals=6 / NotEqual=7; VTOL's glove controller uses 7
        pb = ug.PackBuilder()
        pb.meshes.append(ug.primitive_mesh("Cube"))
        mat = pb.add_material(("m",), lambda: ug.make_material(cls=ug.CLASS_LIT))
        pb.add_node(0, [mat], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.anim = dict(clips=[], controllers=[dict(name="c", layer=0, default_state=0,
                                                   states=[dict(name="s", motion=-1, flags=0, speed=1.0)],
                                                   transitions=[dict(from_state=-1, to_state=0, flags=0, duration=0.1, exit_time=0.9,
                                                                     conditions=[dict(param="p", mode=7, threshold=1.0)])],
                                                   params=[dict(name="p", type=3, default=0.0)])])
        s = ug.validate_pack(pb.build({}))
        self.assertIn("ANIM", s)

    def test_export_has_anim_and_part(self):
        f = AnimParticleFixture()
        f.setUp()
        try:
            data, rep = ug.export_scene(f.dir, "level0")
            s = ug.validate_pack(data)
            self.assertIn("ANIM", s)
            self.assertIn("PART", s)
            self.assertGreaterEqual(rep["animation"]["clips"], 1)
            self.assertGreaterEqual(rep["animation"]["tracks"], 1)
            self.assertGreaterEqual(rep["animation"]["transitions"], 1)
            self.assertEqual(rep["particles_exported"], 1)
            self.assertEqual(rep.get("particle_skipped_VelocityModule"), 1)
            self.assertGreaterEqual(s["PART"][1], 1)
        finally:
            f.doCleanups()


# ───────────────────────── SKIN (SkinnedMeshRenderer skin data) ─────────────────────────
class TestSkinSection(Fixture):
    """Synthetic 3-bone rig + 4-vertex quad: 4-influence weights, bind poses, bone hierarchy, SKIN write/parse round-trip and old-reader skip."""

    def add_skin_rig(self, bone_order=(141, 142, 143), hip_pos=(1, 0, 0)):
        env, f = self.fake.world, "level0"

        def go(gid, name):
            env.add(f, gid, "GameObject", m_Name=name, m_IsActive=True)

        def tf(tid, gid, father, pos):
            env.add(f, tid, "Transform", m_GameObject=Pt(env, gid), m_Father=Pt(env, father), m_LocalPosition=V3(*pos),
                    m_LocalRotation=Q4(0, 0, 0, 1), m_LocalScale=V3(1, 1, 1))

        # a 3-bone hierarchy: hip (root) -> knee -> foot, each with a local translation
        go(41, "hip"); tf(141, 41, 0, hip_pos)
        go(42, "knee"); tf(142, 42, 141, (2, 0, 0))
        go(43, "foot"); tf(143, 43, 142, (0, 1, 0))
        # one 4x4 bind pose per bone (row-major), deliberately different so the round-trip is meaningful. Unity stores m_BindPose in
        # m_Bones order, so the array follows bone_order (the same mesh data with a reordered renderer bone list).
        bp_of = {
            141: [[1, 0, 0, 1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            142: [[1, 0, 0, 2], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            143: [[1, 0, 0, 3], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        }
        bps = [bp_of[t] for t in bone_order]
        env.add(f, 700, "Mesh", m_Name="SkinQuad", m_BindPose=bps, m_Shapes=None)
        go(71, "skinned"); tf(171, 71, 0, (0, 0, 0))
        env.add(f, 271, "SkinnedMeshRenderer", m_GameObject=Pt(env, 71), m_Enabled=True, m_Mesh=Pt(env, 700),
                m_Materials=[Pt(env, 301)], m_Bones=[Pt(env, t) for t in bone_order], m_RootBone=Pt(env, 141))
        bi = [(0, 0, 0, 0), (0, 1, 0, 0), (1, 2, 0, 0), (0, 1, 2, 0)]
        bw = [(1.0, 0.0, 0.0, 0.0), (0.6, 0.4, 0.0, 0.0), (0.5, 0.5, 0.0, 0.0), (0.25, 0.25, 0.5, 0.0)]
        base = ug._mesh_from_unity

        def skin_mesh(o):
            m = base(o)
            if getattr(o, "m_Name", "") == "SkinQuad":
                m = dict(m, bi=bi, bw=bw)
            return m
        ug._mesh_from_unity = skin_mesh
        return bi, bw

    def test_skin_export_roundtrip(self):
        self.add_skin_rig()
        data, rep = ug.export_scene(self.dir, "level0")
        s = ug.validate_pack(data)
        self.assertIn("SKIN", s)
        p = ug.parse_skin_section(s["SKIN"][0], s["STRS"][1])
        names = s["STRS"][0].decode().split("\n")
        self.assertEqual(s["SKIN"][1], 1)
        self.assertEqual(p["count"], 1)
        self.assertEqual((p["bone_count"], p["vertex_count"], p["bindpose_count"]), (3, 4, 3))
        sk = p["skins"][0]
        self.assertEqual(names[sk["name"]], "skinned")
        self.assertEqual(names[sk["bones"][0]["name"]], "hip")
        self.assertEqual(names[sk["bones"][1]["name"]], "knee")
        self.assertEqual(names[sk["bones"][2]["name"]], "foot")
        self.assertEqual([b["parent"] for b in sk["bones"]], [-1, 0, 1])       # valid and acyclic (sorted fixture: parent lower)
        self.assertEqual(sk["root"], 0)
        self.assertEqual(tuple(round(x, 5) for x in sk["bones"][1]["pos"]), (2, 0, 0))
        self.assertEqual(tuple(round(x, 5) for x in sk["bones"][2]["pos"]), (0, 1, 0))
        self.assertEqual(len(sk["bindposes"]), len(sk["bones"]))                 # one 4x4 per bone
        self.assertEqual(sk["bindposes"][1][:4], (1.0, 0.0, 0.0, 2.0))
        self.assertEqual(sk["bindposes"][2][12:], (0.0, 0.0, 0.0, 1.0))
        self.assertEqual(len(sk["weights"]), 4)
        for idx, wts in sk["weights"]:
            self.assertEqual(len(idx), 4)
            self.assertEqual(len(wts), 4)
            self.assertTrue(all(0 <= i < 3 for i in idx))
            self.assertAlmostEqual(sum(wts), 1.0, 6)
            for k in range(4):
                if wts[k] == 0.0:
                    self.assertEqual(idx[k], 0)                                  # unused influence = index 0 / weight 0
        self.assertEqual(tuple(round(x, 6) for x in sk["weights"][1][1]), (0.6, 0.4, 0.0, 0.0))
        self.assertEqual(sk["weights"][3][0], (2, 0, 1, 0))                     # strongest influence first, then stable order
        self.assertEqual(tuple(round(x, 6) for x in sk["weights"][3][1]), (0.5, 0.25, 0.25, 0.0))
        mv = struct.unpack("<%di" % (s["MESH"][1] * ug.MESH_W), s["MESH"][0])
        self.assertEqual(mv[sk["mesh"] * ug.MESH_W + 1], 4)                      # weights align with the baked mesh's vertices
        c = json.loads(s["INDX"][0])["counts"]
        self.assertEqual((c["skins"], c["skin_bones"], c["skin_vertices"]), (1, 3, 4))
        self.assertEqual((rep["skins_exported"], rep["skin_bones"], rep["skin_vertices"]), (1, 3, 4))
        # write -> parse -> re-encode is byte-identical (same names / records)
        rows = [dict(mesh=sk["mesh"], name=names[sk["name"]], root=sk["root"],
                     bones=[dict(name=names[b["name"]], parent=b["parent"], pos=b["pos"], quat=b["quat"], scale=b["scale"]) for b in sk["bones"]],
                     weights=sk["weights"], bindposes=sk["bindposes"])]
        ix = {n: i for i, n in enumerate(names)}
        b2, c2 = ug.skin_section(rows, lambda n: ix.setdefault(n, len(ix)))
        self.assertEqual(ug.parse_skin_section(b2, len(ix)), dict(p, skins=[dict(sk, name=ix["skinned"],
                     bones=[dict(b, name=ix[names[b["name"]]]) for b in sk["bones"]], weights=sk["weights"])]))

    def test_variable_weights_truncate_and_renormalise(self):
        # 6 influences (variable-weight blob): the 4 strongest survive and are renormalised to sum 1
        idx, wts = ug.normalize_skin_weights((0, 1, 2, 3, 0, 1), (0.1, 0.2, 0.4, 0.15, 0.1, 0.05), 4)
        self.assertEqual(idx, (2, 1, 3, 0))
        self.assertAlmostEqual(sum(wts), 1.0, 12)
        self.assertEqual(tuple(round(x, 6) for x in wts), (round(0.4 / 0.85, 6), round(0.2 / 0.85, 6),
                                                           round(0.15 / 0.85, 6), round(0.1 / 0.85, 6)))
        # fixed 4-influence layout: out-of-range / zero / non-finite influences are dropped, unused slots become 0 / 0
        idx, wts = ug.normalize_skin_weights((0, 9, 1, 2), (0.5, 0.2, 0.0, 0.3), 3)
        self.assertEqual(idx, (0, 2, 0, 0))
        self.assertEqual(tuple(round(x, 6) for x in wts), (0.625, 0.375, 0.0, 0.0))
        self.assertIsNone(ug.normalize_skin_weights((0, 1), (0.0, 0.0), 2))
        self.assertIsNone(ug.normalize_skin_weights((9,), (1.0,), 2))

    def test_unsorted_bones_parent_after_child(self):
        # Unity does not guarantee parent-first m_Bones order: knee (0) before its father hip (1). This used to fail as "SKIN bone 0 parent".
        self.add_skin_rig(bone_order=(142, 141, 143))
        data, rep = ug.export_scene(self.dir, "level0")
        s = ug.validate_pack(data)                                              # must not raise
        names = s["STRS"][0].decode().split("\n")
        p = ug.parse_skin_section(s["SKIN"][0], s["STRS"][1])
        sk = p["skins"][0]
        self.assertEqual([names[b["name"]] for b in sk["bones"]], ["knee", "hip", "foot"])
        self.assertEqual([b["parent"] for b in sk["bones"]], [1, -1, 0])        # parents are indices, not bone slots
        self.assertEqual(sk["root"], 1)
        self.assertEqual(len(sk["bindposes"]), len(sk["bones"]))                 # bind poses stay aligned with m_Bones order
        self.assertEqual(sk["bindposes"][0][:4], (1.0, 0.0, 0.0, 2.0))         # knee's bind pose
        self.assertEqual(sk["bindposes"][1][:4], (1.0, 0.0, 0.0, 1.0))         # hip's bind pose (a lower index is not required)
        for idx, wts in sk["weights"]:
            self.assertTrue(all(0 <= i < len(sk["bones"]) for i in idx))
            self.assertAlmostEqual(sum(wts), 1.0, 6)
        # explicit acyclicity check over the parsed graph (parents may point forward, but must terminate at a root)
        for k in range(len(sk["bones"])):
            seen, node = {k}, sk["bones"][k]["parent"]
            while node != -1:
                self.assertNotIn(node, seen)
                seen.add(node)
                node = sk["bones"][node]["parent"]
        self.assertEqual((rep["skins_exported"], rep["skins_skipped_bad_transform"]), (1, 0))

    def test_non_finite_bone_transform_drops_skin_only(self):
        # a non-finite bone TRS in the scene must not abort the pack: the SKIN record is dropped and counted
        self.add_skin_rig(hip_pos=(float("nan"), 0.0, 0.0))
        data, rep = ug.export_scene(self.dir, "level0")                        # used to raise "SKIN bone 0 values"
        s = ug.validate_pack(data)
        self.assertNotIn("SKIN", s)
        self.assertEqual(rep["skins_exported"], 0)
        self.assertEqual(rep["skins_skipped_bad_transform"], 1)

    def test_generic_reader_skips_unknown_section(self):
        self.add_skin_rig()
        data, _ = ug.export_scene(self.dir, "level0")
        s = ug.read_pack(data)
        self.assertIn("SKIN", s)
        known = {t: v for t, v in s.items() if t != "SKIN"}
        self.assertEqual(known["MESH"], s["MESH"])                              # the reader leaves every known section untouched
        # an old reader that only knows the pre-SKIN tags: the same pack with SKIN renamed to an unknown tag still validates
        entry = ug.HEADER + ug.DIR_ENTRY * list(s).index("SKIN")
        old = bytearray(data)
        struct.pack_into("<4s", old, entry, b"ZZZZ")
        s2 = ug.read_pack(bytes(old))
        self.assertNotIn("SKIN", s2)
        self.assertIn("ZZZZ", s2)
        ug.validate_pack(bytes(old))

    def test_validate_rejects_skin_mutants(self):
        self.add_skin_rig()
        data, _ = ug.export_scene(self.dir, "level0")
        s = ug.read_pack(data)
        sk = ug.parse_skin_section(s["SKIN"][0], s["STRS"][1])
        base = struct.unpack_from("<i", data, ug.HEADER + ug.DIR_ENTRY * list(s).index("SKIN") + 4)[0]
        bad = bytearray(data)
        struct.pack_into("<f", bad, base + sk["offsets"]["weights"] + 16, 0.5)      # first weight no longer sums to 1
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        bad = bytearray(data)
        struct.pack_into("<i", bad, base + sk["offsets"]["skins"] + 8 * 4, 2)      # bind-pose count != bone count
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        bad = bytearray(data)
        struct.pack_into("<i", bad, base + sk["offsets"]["bones"] + 2 * ug.SKIN_BONE_W * 4 + 4, 2)  # bone 2 parent = itself
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))
        bad = bytearray(data)
        struct.pack_into("<i", bad, base + sk["offsets"]["bones"] + 1 * ug.SKIN_BONE_W * 4 + 4, 2)  # knee -> foot -> knee cycle
        with self.assertRaises(ug.UnityGameError):
            ug.validate_pack(bytes(bad))

    def test_unweighted_vertex_is_zero_record(self):
        # a mesh where one vertex has no usable influence: written as 0 / 0 x4 and the pack still validates
        _bi, bw = self.add_skin_rig()
        bw[0] = (0.0, 0.0, 0.0, 0.0)
        data, _ = ug.export_scene(self.dir, "level0")
        s = ug.validate_pack(data)
        sk = ug.parse_skin_section(s["SKIN"][0], s["STRS"][1])["skins"][0]
        self.assertEqual(sk["weights"][0], ((0, 0, 0, 0), (0.0, 0.0, 0.0, 0.0)))
        self.assertAlmostEqual(sum(sk["weights"][1][1]), 1.0, 6)

    def test_no_skin_pack_is_byte_identical(self):
        # frozen SHA-1 of the synthetic scene before SKIN existed (the feature must add nothing when no renderer is skinned)
        data, _ = ug.export_scene(self.dir, "level0")
        self.assertNotIn("SKIN", ug.read_pack(data))
        self.assertEqual(hashlib.sha1(data).hexdigest(), "f5d13040a683faa4602f0c269b348c4e5b4f3b1a")   # + resolved cross-file ref rows; INDX rev ugp1-13 -> ugp1-16 (only the rev string changed: all other sections identical, bisected 2026-12-06)


# ───────────────────────── ANIM keyframe reduction / quaternion continuity / half keys ─────────────────────────
def _linear_key_at(keys, t, channel):
    """what a linear player samples from a reduced key list (used to verify the tolerance claims)."""
    for i in range(len(keys) - 1):
        if keys[i][0] <= t <= keys[i + 1][0]:
            a, b = keys[i], keys[i + 1]
            dt = b[0] - a[0]
            u = 0.0 if dt <= 0.0 else (t - a[0]) / dt
            return ug._lerp_values(channel, a[1], b[1], u)
    return keys[-1][1]


def _hermite_key_at(keys, t, channel):
    tang = ug._track_tangents(keys)
    for i in range(len(keys) - 1):
        if keys[i][0] <= t <= keys[i + 1][0]:
            a, b = keys[i], keys[i + 1]
            dt = b[0] - a[0]
            u = 0.0 if dt <= 0.0 else (t - a[0]) / dt
            return ug._hermite_values(channel, a[1], b[1], tang[i], tang[i + 1], dt, u)
    return keys[-1][1]


def _synthetic_anim_clip():
    """201-key pos / rot / scale clip built in code (no game data): straight position ramp, a full turn, a slow scale ramp."""
    pos = [(i / 200.0, (i * 0.001, i * 0.002, 0.0)) for i in range(201)]
    rot = []
    for i in range(201):
        a = 2.0 * math.pi * i / 200.0
        rot.append((i / 200.0, (0.0, 0.0, math.sin(a / 2.0), math.cos(a / 2.0))))
    scale = [(i / 200.0, (1.0 + 0.0002 * i,) * 3) for i in range(201)]
    return dict(name="synthetic", sample_rate=30.0, start=0.0, stop=1.0, flags=0,
                tracks=[dict(path="root/child", channel=ug.ANIM_CH_POS, keys=pos),
                        dict(path="root/child", channel=ug.ANIM_CH_ROT, keys=rot),
                        dict(path="root/child", channel=ug.ANIM_CH_SCALE, keys=scale)])


def build_anim_reduce_world():
    """a legacy AnimationClip with 201 straight keys (the exporter must reduce it and report the ratio)."""
    env = build_world()
    f = "level0"
    curve = types.SimpleNamespace(
        m_Curve=[types.SimpleNamespace(time=i / 200.0, value=V3(i * 0.01, i * 0.02, 0.0)) for i in range(201)])
    env.add(f, 930, "AnimationClip", m_Name="longwalk", m_SampleRate=30.0, m_Legacy=True, m_WrapMode=0, m_MuscleClip=None,
            m_PositionCurves=[types.SimpleNamespace(path="root/child", curve=curve)],
            m_RotationCurves=[], m_EulerCurves=[], m_ScaleCurves=[])
    env.add(f, 931, "Animation", m_GameObject=Pt(env, 2), m_Animations=[Pt(env, 930)])
    return env


class AnimReduceFixture(Fixture):
    world_builder = staticmethod(build_anim_reduce_world)


class TestAnimKeyReduction(unittest.TestCase):
    def test_reduction_ratio_report(self):
        clip = _synthetic_anim_clip()
        rep = {}
        out = ug.reduce_animation_clips([clip], rep)
        before, after = rep["anim_keys_before"], rep["anim_keys_after"]
        ratio = rep["anim_key_reduction"]
        print("ANIM key reduction: %d -> %d keys (%.2f%% removed)" % (before, after, 100.0 * ratio))
        self.assertEqual([len(t["keys"]) for t in out[0]["tracks"]], [2, 15, 2])
        self.assertLess(after, before)
        self.assertGreater(ratio, 0.9)
        self.assertAlmostEqual(ratio, (before - after) / float(before))

    def test_linear_reduction_keeps_error_within_tolerances(self):
        pos = [(i / 200.0, (math.sin(i * 0.13) * 0.1, math.cos(i * 0.07) * 0.1, 0.0)) for i in range(201)]
        rot = []
        for i in range(201):
            a = 0.4 * math.sin(i * 0.11)
            rot.append((i / 200.0, (0.0, 0.0, math.sin(a / 2.0), math.cos(a / 2.0))))
        scale = [(i / 200.0, (1.0 + 0.0004 * math.sin(i * 0.17), 2.0 + 0.0008 * math.cos(i * 0.09), 1.0)) for i in range(201)]
        rp = ug.reduce_track_keys(pos, ug.ANIM_CH_POS)
        rr = ug.reduce_track_keys(rot, ug.ANIM_CH_ROT)
        rs = ug.reduce_track_keys(scale, ug.ANIM_CH_SCALE)
        self.assertLess(len(rp), len(pos))
        self.assertLess(len(rs), len(scale))
        for t, v in pos:
            self.assertLessEqual(math.sqrt(sum((a - b) ** 2 for a, b in zip(_linear_key_at(rp, t, ug.ANIM_CH_POS), v))),
                                 ug.ANIM_REDUCE_POS_TOL + 1e-12)
        for t, v in rot:
            self.assertLessEqual(ug.quat_angle_deg(_linear_key_at(rr, t, ug.ANIM_CH_ROT), v), ug.ANIM_REDUCE_ROT_TOL + 1e-9)
        for t, v in scale:
            err = ug._curve_error(ug.ANIM_CH_SCALE, _linear_key_at(rs, t, ug.ANIM_CH_SCALE), v)
            self.assertLessEqual(err, ug.ANIM_REDUCE_SCALE_TOL + 1e-12)

    def test_hermite_reduces_more_and_stays_within_tolerance(self):
        keys = []
        for i in range(201):
            t = i / 200.0
            keys.append((t, (0.2 * math.sin(2.0 * math.pi * t), 0.0, 0.0)))
        lin = ug.reduce_track_keys(keys, ug.ANIM_CH_POS)
        her = ug.reduce_track_keys(keys, ug.ANIM_CH_POS, mode="hermite")
        self.assertLess(len(her), len(lin))
        for t, v in keys:
            got = _hermite_key_at(her, t, ug.ANIM_CH_POS)
            self.assertLessEqual(ug._curve_error(ug.ANIM_CH_POS, got, v), ug.ANIM_REDUCE_POS_TOL + 1e-12)

    def test_quaternion_continuity_fixes_opposite_hemispheres(self):
        q = math.sqrt(0.5)
        keys = [(0.0, (0.0, 0.0, 0.0, 1.0)), (1.0, (0.0, 0.0, -q, -q)), (2.0, (0.0, 0.0, 0.0, 1.0))]
        fixed = ug.quat_continuity(keys)
        for (ta, a), (tb, b) in zip(fixed, fixed[1:]):
            self.assertGreaterEqual(sum(x * y for x, y in zip(a, b)), 0.0)
        self.assertAlmostEqual(ug.quat_angle_deg(fixed[0][1], fixed[1][1]), 90.0, places=4)
        self.assertAlmostEqual(ug.quat_angle_deg(fixed[1][1], fixed[2][1]), 90.0, places=4)
        # a legacy rotation track is fixed while decoding
        legacy = types.SimpleNamespace(m_Name="turn", m_SampleRate=30.0, m_Legacy=True, m_WrapMode=0, m_MuscleClip=None,
                                       m_PositionCurves=[], m_EulerCurves=[], m_ScaleCurves=[],
                                       m_RotationCurves=[types.SimpleNamespace(path="root/child", curve=types.SimpleNamespace(
                                           m_Curve=[types.SimpleNamespace(time=t, value=Q4(*v)) for t, v in keys]))])
        clip = ug.decode_animation_clip(legacy, {}, {})
        out = clip["tracks"][0]["keys"]
        for (ta, a), (tb, b) in zip(out, out[1:]):
            self.assertGreaterEqual(sum(x * y for x, y in zip(a, b)), 0.0)

    def test_half_precision_flag_roundtrip_and_size(self):
        keys = [(i / 200.0, (i * 0.001, math.sin(i * 0.1), 0.25)) for i in range(201)]
        pb = ug.PackBuilder()
        pb.meshes.append(ug.primitive_mesh("Cube"))
        mat = pb.add_material(("m",), lambda: ug.make_material(cls=ug.CLASS_TRANSPARENT))
        pb.add_node(0, [mat], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        pb.anim = dict(clips=[dict(name="c", sample_rate=30.0, start=0.0, stop=1.0, flags=0,
                                   tracks=[dict(path="n", channel=ug.ANIM_CH_POS, keys=keys)])],
                       controllers=[], half=False)
        full = pb.build({})
        pb.anim["half"] = True
        half = pb.build({})
        self.assertLess(len(half), len(full))
        sf, sh = ug.validate_pack(full), ug.validate_pack(half)
        hf = struct.unpack_from("<20i", sf["ANIM"][0], 0)
        hh = struct.unpack_from("<20i", sh["ANIM"][0], 0)
        self.assertEqual(hf[1] & ug.ANIM_HF_HALF, 0)
        self.assertTrue(hh[1] & ug.ANIM_HF_HALF)
        counts, offs, half_keys = ug._anim_info(sh["ANIM"][0], sh["STRS"][1])
        self.assertTrue(half_keys)
        self.assertEqual(offs[3] - offs[2], counts[2] * ug.ANIM_KEY_HALF_W * 4)
        for i in (0, 1, 100, 200):
            t, a, b, c, d = struct.unpack_from("<f4e", sh["ANIM"][0], offs[2] + i * ug.ANIM_KEY_HALF_W * 4)
            self.assertAlmostEqual(t, keys[i][0], places=6)
            self.assertAlmostEqual(a, keys[i][1][0], delta=0.0005)
            self.assertAlmostEqual(b, keys[i][1][1], delta=0.0005)
            self.assertAlmostEqual(c, keys[i][1][2], delta=0.0005)

    def test_export_reduces_and_reports_ratio(self):
        f = AnimReduceFixture()
        f.setUp()
        try:
            data, rep = ug.export_scene(f.dir, "level0")
            s = ug.validate_pack(data)
            hdr = struct.unpack_from("<20i", s["ANIM"][0], 0)
            self.assertTrue(hdr[1] & ug.ANIM_HF_REDUCED)
            self.assertEqual(rep["animation"]["keys"], 2)                     # a straight 201-key ramp keeps its endpoints
            self.assertEqual(rep["animation"]["keys_before"], 201)
            self.assertGreater(rep["animation"]["key_reduction"], 0.9)
            datah, reph = ug.export_scene(f.dir, "level0", anim_half=True)
            sh = ug.validate_pack(datah)
            hdrh = struct.unpack_from("<20i", sh["ANIM"][0], 0)
            self.assertTrue(hdrh[1] & ug.ANIM_HF_HALF)
            self.assertLess(len(sh["ANIM"][0]), len(s["ANIM"][0]))
            self.assertEqual(reph["animation"]["keys"], 2)
        finally:
            f.doCleanups()


# ───────────────────────── DUNG (DunGen tile doorways) ─────────────────────────
class TestDungeonDoors(unittest.TestCase):
    """Optional DUNG pack section + the pure doorway-matching layout helper: synthetic records only (no game data)."""

    @staticmethod
    def namer():
        names = []

        def n(x):
            if x not in names:
                names.append(x)
            return names.index(x)
        return n, names

    @staticmethod
    def dungeon():
        n = [0]

        def door(name, pos, socket="Normal", **kw):
            n[0] += 1
            d = dict(name=name, pos=pos, quat=(0.0, 0.0, 0.0, 1.0), socket=socket, path_id=n[0])
            d.update(kw)
            return d
        return dict(
            tiles=[dict(name="A", file="sharedassets0.assets", path_id=101, bounds=((0.0, 0.0, 0.0), (3.0, 2.0, 3.0)),
                        allow_rotation=True, entrance=True,
                        doorways=[door("North", (0.0, 0.0, 3.0), has_connector_prefabs=True, connector_count=2),
                                  door("West", (-3.0, 0.0, 0.0), socket="Wide", has_connector_scene_objects=True)]),
                   dict(name="B", file="sharedassets0.assets", path_id=102, bounds=((1.0, 0.0, 0.0), (3.0, 2.0, 4.0)),
                        doorways=[door("South", (0.0, 0.0, -4.0)), door("East", (3.0, 0.0, 0.0), socket="Wide"),
                                  door("North", (0.0, 0.0, 4.0))]),
                   dict(name="C", file="sharedassets0.assets", path_id=103, bounds=((0.0, 0.0, 0.0), (2.0, 2.0, 2.0)),
                        doorways=[door("South", (0.0, 0.0, -2.0)), door("North", (0.0, 0.0, 2.0))]),
                   dict(name="D", file="sharedassets0.assets", path_id=104, bounds=((0.0, 0.0, 0.0), (2.0, 2.0, 2.0)),
                        doorways=[door("Only", (0.0, 0.0, 2.0))]),
                   dict(name="BigOnly", file="sharedassets0.assets", path_id=105, bounds=((0.0, 0.0, 0.0), (2.0, 2.0, 2.0)),
                        doorways=[door("Huge", (0.0, 0.0, 2.0), socket="Huge")])],
            sockets=[dict(name="Normal", size=(1.0, 2.0)), dict(name="Wide", size=(2.0, 2.5)), dict(name="Huge", size=(4.0, 4.0))],
            tilesets=[dict(name="Hallways", file="sharedassets0.assets", path_id=201,
                           tile_refs=[dict(tile="A", main=1.0, branch=0.5), dict(tile="B", main=2.0, branch=2.0)])],
            flows=[dict(name="Level1Flow", file="sharedassets0.assets", path_id=301, tilesets=["Hallways"])])

    def section(self):
        n, names = self.namer()
        b, cnt = ug.dungeon_section(self.dungeon(), n)
        return b, cnt, n, names

    def test_section_roundtrip(self):
        b, cnt, _n, names = self.section()
        self.assertEqual(cnt, 5)
        hdr = struct.unpack_from("<10i", b, 0)
        self.assertEqual(hdr[:2], (1, 0))
        self.assertEqual(hdr[2:9], (5, 9, 3, 1, 2, 1, 1))
        self.assertEqual(len(b), (ug.DUNG_HDR + 5 * ug.DUNG_TILE_W + 9 * ug.DUNG_DOOR_W + 3 * ug.DUNG_SOCK_W
                                  + 1 * ug.DUNG_TSET_W + 2 * ug.DUNG_TREF_W + 1 * ug.DUNG_FLOW_W + 1 * ug.DUNG_FREF_W) * 4)
        d = ug.decode_dungeon_section(b, names)
        self.assertEqual((d["counts"]["tiles"], d["counts"]["doorways"], d["counts"]["sockets"]), (5, 9, 3))
        self.assertEqual(d["tiles"][0]["name"], "A")
        self.assertEqual(d["tiles"][0]["doorways"], [0, 1])
        self.assertEqual(d["doorways"][0]["socket_name"], "Normal")
        self.assertEqual(d["doorways"][0]["pos"], (0.0, 0.0, 3.0))
        self.assertEqual(d["doorways"][0]["flags"] & ug.DUNG_DOOR_CONNECTOR_WEIGHTS, ug.DUNG_DOOR_CONNECTOR_WEIGHTS)
        self.assertEqual(d["doorways"][1]["socket_size"], (2.0, 2.5))
        self.assertEqual(d["tiles"][0]["bounds"]["centre"], (0.0, 0.0, 0.0))
        self.assertEqual(d["tiles"][0]["flags"] & ug.DUNG_TILE_ALLOW_ROTATION, ug.DUNG_TILE_ALLOW_ROTATION)
        self.assertEqual(d["tiles"][0]["flags"] & ug.DUNG_TILE_ENTRANCE, ug.DUNG_TILE_ENTRANCE)
        self.assertEqual([r["tile"] for r in d["tile_refs"]], [0, 1])
        self.assertEqual(d["tilesets"][0]["name"], "Hallways")
        self.assertEqual(d["flows"][0]["tilesets"], [0])
        s = {"DUNG": (b, cnt), "STRS": ("\n".join(names).encode(), len(names))}
        ug._validate_dungeon(s, len(names))

    def test_section_defaults_and_empty(self):
        n, names = self.namer()
        b, cnt = ug.dungeon_section(dict(tiles=[dict(name="Only", file="f.assets", path_id=1,
                                                     bounds=((1, 2, 3), (4, 5, 6)), doorways=[])]), n)
        d = ug.decode_dungeon_section(b, names)
        self.assertEqual((cnt, len(d["doorways"]), d["tiles"][0]["doorway_count"]), (1, 0, 0))
        self.assertEqual(d["tiles"][0]["center"], (1.0, 2.0, 3.0))
        b0, c0 = ug.dungeon_section({}, n)
        self.assertEqual((b0, c0), (struct.pack("<10i", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0), 0))
        ug._validate_dungeon({"DUNG": (b0, 0), "STRS": ("\n".join(names).encode(), len(names))}, len(names))

    def test_validator_rejects_mutants(self):
        b, cnt, _n, names = self.section()
        nt, nd, nsk, nts, ntr = struct.unpack_from("<5i", b, 8)
        tile0 = ug.DUNG_HDR * 4
        door0 = tile0 + nt * ug.DUNG_TILE_W * 4
        sock0 = door0 + nd * ug.DUNG_DOOR_W * 4
        tset0 = sock0 + nsk * ug.DUNG_SOCK_W * 4
        tref0 = tset0 + nts * ug.DUNG_TSET_W * 4
        st = {"DUNG": (b, cnt), "STRS": ("\n".join(names).encode(), len(names))}

        def bad(off, fmt, val):
            x = bytearray(b)
            struct.pack_into(fmt, x, off, val)
            with self.assertRaises(ug.UnityGameError):
                ug._validate_dungeon({"DUNG": (bytes(x), cnt), "STRS": st["STRS"]}, len(names))

        bad(0, "<i", 2)                                                    # version
        bad(8, "<i", cnt + 1)                                              # tile count != section count
        bad(tile0, "<i", 9999)                                             # tile name string index
        bad(door0, "<i", 9999)                                             # doorway tile index
        bad(door0 + 2 * 4, "<i", 9999)                                     # doorway socket index
        bad(door0 + 3 * 4, "<i", 1 << 20)                                  # doorway flag mask
        bad(tile0 + 4 * 4, "<f", float("nan"))                             # tile bounds
        bad(tref0, "<i", 9999)                                             # tile-ref tileset index
        bad(tref0 + 8, "<f", float("nan"))                                 # tile-ref weight
        with self.assertRaises(ug.UnityGameError):
            ug._validate_dungeon({"DUNG": (b[:-4], cnt), "STRS": st["STRS"]}, len(names))
        with self.assertRaises(ug.UnityGameError):
            ug._validate_dungeon({"DUNG": (b + b"\0\0\0\0", cnt), "STRS": st["STRS"]}, len(names))

    def test_layout_chain_matches_doorways(self):
        b, cnt, _n, names = self.section()
        d = ug.decode_dungeon_section(b, names)
        r = ug.dungeon_layout_chain(d, ["A", "B", "C", "D"])
        self.assertTrue(r["ok"], r["reason"])
        self.assertEqual([p["name"] for p in r["placements"]], ["A", "B", "C", "D"])
        a, bpl, c, dpl = r["placements"]
        # B's entry doorway has to sit exactly on A's exit doorway and face the other way
        am = ug.mat_mul(ug.mat_trs(a["pos"], a["quat"], (1, 1, 1)),
                        ug.mat_trs(*ug._dung_doorway_for(d["tiles"][0], d["doorways"][a["exit"]]), (1, 1, 1)))
        bm = ug.mat_mul(ug.mat_trs(bpl["pos"], bpl["quat"], (1, 1, 1)),
                        ug.mat_trs(*ug._dung_doorway_for(d["tiles"][1], d["doorways"][bpl["entry"]]), (1, 1, 1)))
        self.assertAlmostEqual(ug.mat_apply(am, (0, 0, 0))[2], ug.mat_apply(bm, (0, 0, 0))[2], places=5)
        fa, fb = ug.mat_apply_dir(am, (0, 0, 1)), ug.mat_apply_dir(bm, (0, 0, 1))
        self.assertAlmostEqual(sum(x * y for x, y in zip(fa, fb)), -1.0, places=5)
        self.assertEqual(len({(i, p["entry"]) for i, p in enumerate(r["placements"]) if p["entry"] >= 0}
                             | {(i, p["exit"]) for i, p in enumerate(r["placements"]) if p["exit"] >= 0}), 6)
        # sockets are honoured: BigOnly has no compatible socket anywhere
        bad = ug.dungeon_layout_chain(d, ["A", "BigOnly"])
        self.assertFalse(bad["ok"])
        self.assertIn("socket-compatible", bad["reason"])

    def test_layout_chain_backtracks(self):
        # Tile B has two Normal doorways at opposite ends: the first greedy pair must not burn the only exit C needs.
        n, names = self.namer()
        def door(pos, socket="Normal"):
            return dict(name="d", pos=pos, quat=(0, 0, 0, 1), socket=socket)
        dd = dict(tiles=[
            dict(name="A", doorways=[door((0, 0, 1))]),
            dict(name="B", doorways=[door((-1, 0, -1)), door((1, 0, -1))]),
            dict(name="C", doorways=[door((0, 0, -1))])],
            sockets=[dict(name="Normal", size=(1, 2))])
        b, cnt = ug.dungeon_section(dd, n)
        dec = ug.decode_dungeon_section(b, names)
        r = ug.dungeon_layout_chain(dec, ["A", "B", "C"])
        self.assertTrue(r["ok"], r["reason"])
        self.assertEqual(len(r["placements"]), 3)
        # 8-tile chain of the same synthetic tiles resolves too (fixed chain length from the Labs layout)
        b8, cnt8 = ug.dungeon_section(dict(tiles=(dd["tiles"] * 3)[:8], sockets=dd["sockets"]), n)
        d8 = ug.decode_dungeon_section(b8, names)
        r8 = ug.dungeon_layout_chain(d8, [1] * 8)
        self.assertTrue(r8["ok"], r8["reason"])
        self.assertEqual(len(r8["placements"]), 8)
        self.assertTrue(all(math.isfinite(x) for p in r8["placements"] for x in p["pos"] + p["quat"]))

    def test_pack_builder_section_and_rev(self):
        pb = ug.PackBuilder()
        n, names = self.namer()
        pb.dungeon = self.dungeon()
        data = pb.build({"scene": "level0"})
        s = ug.validate_pack(data)
        self.assertIn("DUNG", s)
        self.assertEqual(s["DUNG"][1], 5)
        self.assertEqual(ug.PACK_WRITE_REV, 3)
        self.assertEqual(ug.struct.unpack_from("<i", data, 4)[0], 3)
        # a pack without dungeon data is byte-identical to before (unknown section stays optional)
        pb2 = ug.PackBuilder()
        self.assertNotIn("DUNG", ug.validate_pack(pb2.build({})))

    def test_flow_refs_are_tileset_indices(self):
        n, names = self.namer()
        dd = dict(tiles=[dict(name="T", file="f.assets", path_id=1, doorways=[])],
                  tilesets=[dict(name="S0", file="f.assets", path_id=10, tile_refs=[]),
                            dict(name="S1", file="f.assets", path_id=11, tile_refs=[])],
                  flows=[dict(name="F0", file="f.assets", path_id=20, tilesets=["S0", "S1"]),
                         dict(name="F1", file="f.assets", path_id=21, tilesets=["S1"])])
        b, cnt = ug.dungeon_section(dd, n)
        dec = ug.decode_dungeon_section(b, names)
        self.assertEqual(dec["flows"][0]["tilesets"], [0, 1])
        self.assertEqual(dec["flows"][1]["tilesets"], [1])


class TestRendererVisibilityExport(Fixture):
    def test_unaffected_pack_byte_identical(self):
        from unittest.mock import patch
        actual, _ = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        with patch.object(ug, 'lod_excluded_renderers', return_value=set()), patch.object(ug, 'renderer_visibility_reason', return_value=''):
            baseline, _ = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        self.assertEqual(actual, baseline)

    def test_lod0_and_visibility_accounting(self):
        env = self.fake.world
        env.add('level0', 800, 'LODGroup', m_Enabled=True,
                m_LODs=[types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 202))]),
                        types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 204))])])
        data, rep = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        self.assertEqual(ug.read_pack(data)['NODE'][1], 2)
        self.assertEqual(rep['renderers']['skipped']['lod'], 1)
        env.by_file[('level0', 202)]._d['m_CastShadows'] = 3
        data, rep = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        self.assertEqual(ug.read_pack(data)['NODE'][1], 1)
        self.assertEqual(rep['skipped_shadows_only'], 1)
        env.by_file[('level0', 202)]._d['m_CastShadows'] = 1
        env.by_file[('level0', 202)]._d['m_ForceRenderingOff'] = True
        data, rep = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        self.assertEqual(ug.read_pack(data)['NODE'][1], 1)
        self.assertEqual(rep['skipped_force_rendering_off'], 1)


class TestPrefabRendererVisibility(PrefabFixture):
    def test_lower_lod_and_shadow_meshes_keep_hierarchy(self):
        env = self.fake.extra_envs['sharedassets1.assets']
        env.add('sharedassets1.assets', 980, 'LODGroup', m_Enabled=True,
                m_LODs=[types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 912))]),
                        types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 932))])])
        env.by_file[('sharedassets1.assets', 942)]._d['m_CastShadows'] = 3
        data, _ = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        sec = ug.validate_pack(data)
        names = sec['STRS'][0].decode().split('\n')
        rows = list(struct.iter_unpack('<%di' % ug.PNOD_W, sec['PNOD'][0]))
        meshes = {names[r[4]]: r[0] for r in rows}
        self.assertGreaterEqual(meshes['Floor'], 0)
        self.assertEqual(meshes['Hidden'], -1)
        self.assertEqual(meshes['Barrel'], -1)


class TestSkinnedRendererVisibility(Fixture):
    add_skinned = TestSkinnedExport.add_skinned

    def test_shadow_only_skinned_not_baked(self):
        self.add_skinned(70, 'shadow')
        self.fake.world.by_file[('level0', 370)]._d['m_CastShadows'] = 3
        data, rep = ug.export_scene(self.dir, 'level0', profile={'renderers': dict.fromkeys(ug.RENDERER_OPT_INS, True)})
        self.assertEqual(rep['skinned_exported'], 0)
        self.assertEqual(rep['skipped_shadows_only'], 1)
        self.assertNotIn('shadow', ug.read_pack(data)['STRS'][0].decode().split('\n'))


class TestVisibilityOptIn(Fixture):
    def test_legacy_profile_bytes_even_with_hidden_renderers(self):
        from unittest.mock import patch
        env = self.fake.world
        env.add('level0', 800, 'LODGroup', m_Enabled=True,
                m_LODs=[types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 202))]),
                        types.SimpleNamespace(renderers=[types.SimpleNamespace(renderer=Pt(env, 204))])])
        env.by_file[('level0', 202)]._d.update(m_CastShadows=3, m_ForceRenderingOff=True)
        for profile in (None, ug.load_profile('cloverpit')):
            with patch.object(ug, 'render_prefab_icons', return_value={}):
                actual, _ = ug.export_scene(self.dir, 'level0', profile=profile, log=lambda _: None)
            with patch.object(ug, 'render_prefab_icons', return_value={}), patch.object(ug, 'lod_excluded_renderers', return_value=set()), patch.object(ug, 'renderer_visibility_reason', return_value=''):
                baseline, _ = ug.export_scene(self.dir, 'level0', profile=profile, log=lambda _: None)
            self.assertEqual(actual, baseline)
            self.assertEqual(json.loads(ug.read_pack(actual)['INDX'][0])['rev'], 'ugp1-19')

    def test_revision_keys_and_pack_metadata_follow_each_opt_in(self):
        from unittest.mock import patch
        legacy = ug.cache_key(self.dir, 'level0', {})
        for hook in ug.RENDERER_OPT_INS:
            profile = {'renderers': {hook: True}}
            opts = {'profile': profile}
            key = ug.cache_key(self.dir, 'level0', opts)
            with patch.object(ug, 'RENDERER_REV', ug.REV):
                stale = ug.cache_key(self.dir, 'level0', opts)
            self.assertNotEqual(key, stale)
            data, _ = ug.export_scene(self.dir, 'level0', profile=profile)
            self.assertEqual(json.loads(ug.read_pack(data)['INDX'][0])['rev'], 'ugp1-20')
        self.assertEqual(legacy, ug.cache_key(self.dir, 'level0', {}))
        self.assertEqual(ug.profile_revision(ug.load_profile('cloverpit')), 'ugp1-19')
        self.assertEqual(ug.profile_revision(ug.load_profile('lethal')), 'ugp1-20')
        bridge = ug.CompanionBuilder()
        self.assertEqual(bridge.mod_version('unity.cloverpit.main'), bridge.version)
        self.assertNotEqual(bridge.mod_version('unity.lethal.main'), bridge.version)


if __name__ == "__main__":
    unittest.main()
