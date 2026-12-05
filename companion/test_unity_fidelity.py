"""unity_fidelity (visual-fidelity audit): pure frustum / bounds math and pack diff against a PackBuilder pack.

Plain stdlib (no UnityPy, no game data):
  cd companion && python3 -I -m unittest test_unity_fidelity
"""
import json
import math
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unity_fidelity as uf  # noqa: E402
import unitygame as ug  # noqa: E402

IDENTITY = (0.0, 0.0, 0.0, 1.0)


def box(pos, size):
    """world box from a centre + full size (identity rotation, scale 1)."""
    return uf.world_aabb(pos, IDENTITY, (1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (size[0] * 0.5, size[1] * 0.5, size[2] * 0.5))


class TestFrustum(unittest.TestCase):
    def setUp(self):
        self.cam = uf.make_camera((0, 0, 0), IDENTITY, fov=60.0, aspect=16.0 / 9.0, near=0.3, far=100.0)

    def test_in_front(self):
        center, size, corners = box((0, 0, 5), (1, 1, 1))
        self.assertTrue(uf.bounds_in_view(corners, self.cam, center, size))
        rect = uf.bounds_screen_rect(corners, self.cam)
        self.assertIsNotNone(rect)
        self.assertLess(rect[0], 0.5)
        self.assertGreater(rect[2], 0.5)
        self.assertLess(rect[1], 0.5)
        self.assertGreater(rect[3], 0.5)

    def test_behind(self):
        center, size, corners = box((0, 0, -5), (1, 1, 1))
        self.assertFalse(uf.bounds_in_view(corners, self.cam, center, size))
        self.assertIsNone(uf.bounds_screen_rect(corners, self.cam))

    def test_beside(self):
        center, size, corners = box((20, 0, 5), (1, 1, 1))
        self.assertFalse(uf.bounds_in_view(corners, self.cam, center, size))
        rect = uf.bounds_screen_rect(corners, self.cam)      # in front, but clamped to the right screen edge
        self.assertIsNotNone(rect)
        self.assertGreaterEqual(rect[0], 1.0)

    def test_camera_inside(self):
        center, size, corners = box((0, 0, 0), (2, 2, 2))
        self.assertTrue(uf.bounds_in_view(corners, self.cam, center, size))

    def test_near_far(self):
        _c, s, near = box((0, 0, 0.1), (0.1, 0.1, 0.1))
        self.assertFalse(uf.bounds_in_view(near, self.cam, (0, 0, 0.1), s))
        _c, s, far = box((0, 0, 150), (1, 1, 1))
        self.assertFalse(uf.bounds_in_view(far, self.cam, (0, 0, 150), s))

    def test_camera_rotation(self):
        # yaw 90 deg: local +Z points along world +X
        h = math.sqrt(0.5)
        cam = uf.make_camera((0, 0, 0), (0, h, 0, h), fov=60.0, aspect=1.0, near=0.3, far=100.0)
        _c, s, front = box((5, 0, 0), (1, 1, 1))
        self.assertTrue(uf.bounds_in_view(front, cam, (5, 0, 0), s))
        _c, s, side = box((0, 0, 5), (1, 1, 1))
        self.assertFalse(uf.bounds_in_view(side, cam, (0, 0, 5), s))


def _mat(name, shader="Standard", tex=None, color=(1.0, 1.0, 1.0, 1.0), keywords=(), floats=None):
    return dict(name=name, shader=shader, shader_textures=[], shader_colors=[], render_queue=-1, keywords=list(keywords),
                textures=[dict(property="_MainTex", texture=tex, type="Texture2D" if tex else "None", width=4, height=4,
                               filter=2, filter_name="Trilinear", wrap_u=0, wrap_u_name="Repeat", wrap_v=0, wrap_v_name="Repeat",
                               mips=1, scale=[1.0, 1.0], offset=[0.0, 0.0])],
                colors={"_Color": list(color)}, floats=dict(floats or {}))


def _renderer(path, pos, mat, active=True, enabled=True):
    return dict(kind="MeshRenderer", path=path, gameobject=abs(hash(path)) % 100000, active_in_hierarchy=active, enabled=enabled,
                world_pos=list(pos), world_quat=[0, 0, 0, 1], world_scale=[1, 1, 1], in_view=True, screen_rect=[0.4, 0.4, 0.6, 0.6],
                under_secondary_camera=False, mesh="Cube", vertex_count=8, material_slots=1, materials=[mat])


def _light(path, pos, intensity=2.0, typ=1, color=(1.0, 1.0, 1.0, 1.0)):
    return dict(kind="Light", path=path, gameobject=abs(hash(path)) % 100000, active_in_hierarchy=True, enabled=True,
                world_pos=list(pos), world_quat=[0, 0, 0, 1], world_scale=[1, 1, 1], in_view=True, screen_rect=[0.5, 0.5, 0.5, 0.5],
                under_secondary_camera=False, light_type=typ, color=list(color), intensity=intensity, range=10.0, spot_angle=30.0,
                inner_spot_angle=0.0, shadows_type=0, shadows_strength=1.0, culling_mask=-1)


def _env_values():
    return dict(ambient_mode=3, ambient_sky_color=[0.5, 0.6, 0.7, 1.0], ambient_equator_color=[0.2, 0.25, 0.3, 1.0],
                ambient_ground_color=[0.1, 0.08, 0.06, 1.0], ambient_intensity=1.0, fog=True, fog_mode=1,
                fog_color=[0.0, 0.0, 0.0, 1.0], fog_start=15.0, fog_end=30.0, fog_density=0.01, skybox_material="SkyMat")


def build_tiny_pack():
    """one node OK, one node whose pack colour differs, one light whose pack intensity differs, plus ENV / PROF."""
    pb = ug.PackBuilder()
    pb.meshes.append(ug.primitive_mesh("Cube"))
    ti = pb.add_texture(("t", 0), lambda: dict(w=4, h=4, mips=1, flags=0, data=bytes(64), name=pb.name("TexOk")))
    ok = pb.add_material(("m", "ok"), lambda: ug.make_material(tex=ti, cls=ug.CLASS_LIT, color=(0.5, 0.5, 0.5, 1.0),
                                                               shader=pb.name("Standard"), name=pb.name("MatOk")))
    wrong = pb.add_material(("m", "wrong"), lambda: ug.make_material(tex=-1, cls=ug.CLASS_LIT, color=(0.0, 1.0, 0.0, 1.0),
                                                                     shader=pb.name("Standard"), name=pb.name("MatWrong")))
    pb.add_node(0, [ok], "ok", (1.0, 2.0, 3.0), IDENTITY, (1.0, 1.0, 1.0))
    pb.add_node(0, [wrong], "wrong", (7.0, 7.0, 7.0), IDENTITY, (1.0, 1.0, 1.0))
    pb.lights.append((1.0, 1.0, 1.0, 1.0, 2.0, 10.0, 30.0, 0.0, 10.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    pb.lights.append((1.0, 1.0, 1.0, 1.0, 9.0, 10.0, 30.0, 5.0, 10.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0))

    def col(r, g, b, a=1.0):
        return types.SimpleNamespace(r=r, g=g, b=b, a=a)

    rs = types.SimpleNamespace(m_AmbientMode=3, m_AmbientSkyColor=col(0.5, 0.6, 0.7), m_AmbientEquatorColor=col(0.2, 0.25, 0.3),
                               m_AmbientGroundColor=col(0.1, 0.08, 0.06), m_AmbientIntensity=1.0, m_Fog=True, m_FogMode=1,
                               m_FogColor=col(0, 0, 0), m_FogDensity=0.01, m_LinearFogStart=15.0, m_LinearFogEnd=30.0,
                               m_ReflectionIntensity=1.0, m_ReflectionBounces=1, m_UseRadianceAmbientProbe=False)
    pb.env = ug.env_record(rs, 1, pb.name("SkyMat"))
    pb.capsules.append((0.0,) * 13 + (0.5, 2.0, 1.0))
    pb.spheres.append((0.0,) * 13 + (0.75, 0.0, 0.0))
    pb.rigidbodies.append([0, 5, 0, 0, 0] + [0.0] * 19)
    pb.joints.append([0] * 5 + [0.0] * 35)
    pb.prof = json.dumps(dict(camera=dict(name="MainCam", pos=[0.0, 0.0, 0.0], fov=60.0), spawn=dict(pos=[0.0, 0.0, 0.0], yaw=0.0)),
                         sort_keys=True).encode("utf-8")
    return pb.build({}), pb


def tiny_inventory():
    cam = dict(kind="Camera", path="MainCam", gameobject=1, active_in_hierarchy=True, enabled=True, world_pos=[0, 0, 0],
               world_quat=[0, 0, 0, 1], world_scale=[1, 1, 1], in_view=True, screen_rect=[0, 0, 1, 1], under_secondary_camera=False,
               fov=60.0, orthographic=False, orthographic_size=5.0, near=0.3, far=100.0, depth=0.0, clear_flags=1,
               background_color=[0, 0, 0, 0], culling_mask=-1, target_texture=None, target_texture_type="None",
               target_texture_width=0, target_texture_height=0, target_texture_filter=-1, target_texture_filter_name="?")
    return dict(rev="unity-fidelity-1", scene="level0", player_color_space=1,
                camera=dict(node="MainCam", fov=60.0, aspect=16 / 9, near=0.3, far=100.0, pos=[0, 0, 0], quat=[0, 0, 0, 1]),
                renderers=[_renderer("Room/ok", (1, 2, 3), _mat("MatOk", tex="TexOk", color=(0.5, 0.5, 0.5, 1.0))),
                           _renderer("Room/missing", (5, 5, 5), _mat("MatMissing")),
                           _renderer("Room/wrong", (7, 7, 7), _mat("MatWrong", color=(1.0, 0.0, 0.0, 1.0)))],
                texts=[], lights=[_light("Sun/oklight", (0, 10, 0), intensity=2.0),
                                  _light("Sun/badlight", (5, 10, 0), intensity=2.0)],
                cameras=[cam],
                environment=dict(player_color_space=1, render_settings=_env_values(), skybox_material="SkyMat",
                                 postprocess=dict(volumes=[], layers=[], camera_effects=[], notes=[])),
                summary={})


class TestDiff(unittest.TestCase):
    def setUp(self):
        self.data, self.pb = build_tiny_pack()
        self.inv = tiny_inventory()
        self.pack = uf.read_gup(self.data)
        self.diff = uf.diff_inventory(self.inv, self.pack, profile={})

    def items(self, path):
        return [it for it in self.diff["items"] if it["path"] == path]

    def test_node_ok(self):
        it = self.items("Room/ok")[0]
        self.assertEqual(it["status"], "OK", it)

    def test_physics_counts(self):
        self.assertEqual(self.pack["physics"], dict(capsules=1, spheres=1, rigidbodies=1, joints=1))

    def test_node_missing(self):
        it = self.items("Room/missing")[0]
        self.assertEqual(it["status"], "missing")

    def test_node_wrong_colour(self):
        it = self.items("Room/wrong")[0]
        self.assertEqual(it["status"], "wrong")
        self.assertIn("color", [d["property"] for d in it["details"]])

    def test_light_wrong_intensity(self):
        it = self.items("Sun/badlight")[0]
        self.assertEqual(it["status"], "wrong")
        detail = [d for d in it["details"] if d["property"] == "intensity"]
        self.assertTrue(detail)
        self.assertAlmostEqual(detail[0]["original"], 2.0)
        self.assertAlmostEqual(detail[0]["ours"], 9.0)

    def test_light_ok(self):
        it = self.items("Sun/oklight")[0]
        self.assertEqual(it["status"], "OK", it)

    def test_environment_and_profile(self):
        statuses = {it["kind"]: it["status"] for it in self.diff["items"] if it["kind"] in ("Environment", "PROF")}
        self.assertEqual(statuses["Environment"], "OK")
        self.assertEqual(statuses["PROF"], "OK")

    def test_summary_and_markdown(self):
        self.assertEqual(self.diff["totals"]["missing"] >= 1, True)
        self.assertEqual(self.diff["totals"]["wrong"] >= 2, True)
        md = uf.render_markdown(self.diff)
        self.assertIn("| MeshRenderer |", md)
        self.assertIn("Room/wrong", md)
        self.assertIn("intensity", md)

    def test_json_roundtrip(self):
        text = json.dumps(self.diff, sort_keys=True)
        again = json.loads(text)
        self.assertEqual(again["totals"], self.diff["totals"])

    def test_skipped_rules_and_runtime(self):
        inv = tiny_inventory()
        inv["renderers"].append(_renderer("Room/off", (9, 9, 9), _mat("MatOff"), active=False))
        inv["renderers"].append(_renderer("Room/stage", (2, 2, 2), _mat("MatOk", tex="TexOk")))
        inv["renderers"][-1]["under_secondary_camera"] = True
        pack = uf.read_gup(self.data)
        d = uf.diff_inventory(inv, pack, profile={}, runtime=[dict(prefix="Room/runtime", note="world code")])
        status = {it["path"]: it["status"] for it in d["items"]}
        self.assertEqual(status["Room/off"], "skipped_by_rule")
        self.assertEqual(status["Room/stage"], "skipped_by_rule")

    def test_runtime_prefix(self):
        inv = tiny_inventory()
        inv["renderers"].append(_renderer("Room/runtime/screen", (3, 3, 3), _mat("MatOk", tex="TexOk")))
        pack = uf.read_gup(self.data)
        d = uf.diff_inventory(inv, pack, profile={}, runtime=[dict(prefix="Room/runtime", note="CpMachine screen")])
        it = [x for x in d["items"] if x["path"] == "Room/runtime/screen"][0]
        self.assertEqual(it["status"], "runtime")
        self.assertIn("CpMachine", it["reason"])

    def test_in_view_only(self):
        inv = tiny_inventory()
        inv["renderers"][1]["in_view"] = False
        pack = uf.read_gup(self.data)
        d = uf.diff_inventory(inv, pack, profile={}, in_view_only=True)
        self.assertFalse([x for x in d["items"] if x["path"] == "Room/missing"])

    def test_profile_text_filter(self):
        inv = tiny_inventory()
        inv["texts"].append(dict(kind="TextMeshPro", path="Room/other/label", gameobject=5, active_in_hierarchy=True, enabled=True,
                                 world_pos=[0, 0, 5], world_quat=[0, 0, 0, 1], world_scale=[1, 1, 1], in_view=True,
                                 screen_rect=[0.5, 0.5, 0.5, 0.5], under_secondary_camera=False, text="Aaaa", font="F", font_size=3.0,
                                 color=[1, 1, 1, 1], alignment=0, align_h=0, align_v=0, rect=[1, 1], top_canvas_mode=2))
        pack = uf.read_gup(self.data)
        d = uf.diff_inventory(inv, pack, profile={"texts": {"keep_prefixes": ["Room/keep"]}})
        it = [x for x in d["items"] if x["path"] == "Room/other/label"][0]
        self.assertEqual(it["status"], "skipped_by_rule")

    def test_part_pack_texture_coverage(self):
        # a pack whose only texture is external needs a part that lists it; without one the material is wrong
        pb = ug.PackBuilder()
        pb.meshes.append(ug.primitive_mesh("Cube"))
        for k in range(3):
            pb.add_texture(("t", k), lambda k=k: dict(w=80, h=80, mips=1, flags=0, data=bytes(25600), name=pb.name("Tex%d" % k)))
        mi = pb.add_material(("m",), lambda: ug.make_material(tex=1, cls=ug.CLASS_LIT, color=(0.5, 0.5, 0.5, 1.0),
                                                              shader=pb.name("Standard"), name=pb.name("MatOk")))
        pb.add_node(0, [mi], "ok", (1, 2, 3), IDENTITY, (1, 1, 1))
        main, parts = pb.build_bundle({}, part_limit=40000)
        self.assertTrue(parts)
        inv = tiny_inventory()
        inv["renderers"] = [inv["renderers"][0]]
        inv["renderers"][0]["materials"][0]["textures"][0]["texture"] = "Tex1"   # texture index 1 is external
        package = uf.read_gup(main, [p["bytes"] for p in parts])
        it = [x for x in uf.diff_inventory(inv, package, profile={})["items"] if x["path"] == "Room/ok"][0]
        self.assertEqual(it["status"], "OK")                  # part covers the external texture
        without = [x for x in uf.diff_inventory(inv, uf.read_gup(main), profile={})["items"] if x["path"] == "Room/ok"][0]
        self.assertEqual(without["status"], "wrong")
        self.assertIn("albedo_texture_data", [d["property"] for d in without["details"]])


if __name__ == "__main__":
    unittest.main()
