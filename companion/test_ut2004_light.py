"""UT2004 lighting bake (synthetic actors / faces only; no game data).

Covers the real `tools/ut2004_light.py` paths that the converter uses besides the occlusion test in
test_ut2004.py: Light actor collection (brightness / radius / hue / saturation / non-incidence / sun),
zone ambient, the Lighter response, and the BSP lightmap atlas plan + bake.

usage: python3 -I companion/test_ut2004_light.py
"""
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import ut2004_light as lt                                         # noqa: E402


def light(cls="Light", loc=(0, 0, 0), rot=(0, 0, 0), **props):
    d = {"LightBrightness": 64.0, "LightRadius": 64.0, "LightHue": 0.0, "LightSaturation": 255.0}
    d.update(props)
    return {"cls": cls, "loc": loc, "rot": rot, "d": d}


class Lights(unittest.TestCase):
    def test_hsv_primaries(self):
        self.assertEqual(tuple(round(v, 6) for v in lt.hsv_rgb(0.0, 1.0, 1.0)), (1.0, 0.0, 0.0))
        self.assertEqual(tuple(round(v, 6) for v in lt.hsv_rgb(120.0, 1.0, 1.0)), (0.0, 1.0, 0.0))
        self.assertEqual(tuple(round(v, 6) for v in lt.hsv_rgb(240.0, 1.0, 1.0)), (0.0, 0.0, 1.0))
        self.assertEqual(tuple(round(v, 6) for v in lt.hsv_rgb(0.0, 0.0, 1.0)), (1.0, 1.0, 1.0))

    def test_point_light_collection(self):
        pts, sun = lt.collect_lights([
            light(loc=(100, 200, 300), LightBrightness=255.0, LightRadius=100.0),
            light(loc=(1, 2, 3), LightBrightness=0.0),                       # off -> skipped
            light(cls="FogVolume"),                                          # not a light
            light(loc=(5, 6, 7), LightBrightness=128.0, LightEffect=lt.LE_NONINCIDENCE),
        ])
        self.assertIsNone(sun)
        self.assertEqual(len(pts), 2)
        p = pts[0]
        self.assertEqual(p["pos"], (100, 200, 300))
        self.assertAlmostEqual(p["rad"], (100.0 + 1.0) * lt.RANGE_UU)        # radius -> uu, +1 uu
        self.assertAlmostEqual(p["k"], 255.0 / 255.0 * lt.K_POINT)
        self.assertFalse(p["nonin"])
        self.assertTrue(pts[1]["nonin"])

    def test_sunlight_and_sun_effect(self):
        sun_actor = light(cls="Sunlight", rot=(0, 0, 0), LightBrightness=255.0)
        pts, sun = lt.collect_lights([sun_actor])
        self.assertEqual(pts, [])
        self.assertEqual(sun["rgb"], (1.0, 1.0, 1.0))                        # default saturation 255 -> white
        self.assertAlmostEqual(sun["k"], 255.0 / 255.0 * lt.K_SUN)
        self.assertAlmostEqual(sun["to"][0], -1.0, places=6)                 # rot 0 looks along +x -> light from -x
        _, red = lt.collect_lights([light(cls="Sunlight", LightSaturation=0.0)])
        self.assertEqual(red["rgb"], (1.0, 0.0, 0.0))
        _, sun2 = lt.collect_lights([light(LightEffective=0, LightEffect=lt.LE_SUNLIGHT)])
        self.assertIsNotNone(sun2)

    def test_zone_ambient(self):
        floor = (lt.AMBIENT_MIN,) * 3
        self.assertEqual(lt.zone_ambient([]), floor)
        self.assertEqual(lt.zone_ambient([{"cls": "SkyZoneInfo", "d": {"AmbientBrightness": 255.0}}]), floor)
        rgb = lt.zone_ambient([{"cls": "ZoneInfo", "d": {"AmbientBrightness": 255.0, "AmbientHue": 0.0, "AmbientSaturation": 0.0}}])
        self.assertAlmostEqual(rgb[0], 1.0, places=6)
        self.assertAlmostEqual(rgb[1], 0.0, places=6)
        dim = lt.zone_ambient([{"cls": "ZoneInfo", "d": {"AmbientBrightness": 10.0}}])
        self.assertAlmostEqual(dim[0], lt.AMBIENT_MIN, places=6)             # never pitch black
        self.assertAlmostEqual(dim[1], 0.0, places=6)


class LighterResponse(unittest.TestCase):
    def setUp(self):
        self.amb = (0.1, 0.1, 0.1)
        self.L = dict(pos=(1000.0, 0.0, 0.0), rad=(100.0 + 1.0) * lt.RANGE_UU,
                      rgb=(1.0, 0.0, 0.0), k=64.0 / 255.0 * lt.K_POINT, nonin=False)
        self.lg = lt.Lighter([self.L], None, self.amb)

    def expected(self, w, origin=(4.0, 0.0, 0.0)):
        d = math.hypot(1000.0 - origin[0], 0.0 - origin[1], 0.0 - origin[2])
        att = 1.0 - d / self.L["rad"]
        return min(1.0, self.amb[0] + self.L["k"] * att * w)

    def test_n_dot_l_falloff(self):
        p = (0.0, 0.0, 0.0)
        got = self.lg.at(p, (1.0, 0.0, 0.0), self.lg.lights, shadows=False)
        self.assertAlmostEqual(got[0], self.expected(1.0), places=5)
        self.assertAlmostEqual(got[1], self.amb[1], places=6)
        # a face pointing away gets no light; an omni query gets the half weight
        self.assertAlmostEqual(self.lg.at(p, (-1.0, 0.0, 0.0), self.lg.lights, shadows=False)[0], self.amb[0], places=6)
        self.assertAlmostEqual(self.lg.at(p, None, self.lg.lights, shadows=False)[0], self.expected(0.6, (0.0, 0.0, 0.0)), places=5)

    def test_out_of_range_and_nonincidence(self):
        far = lt.Lighter([dict(self.L, pos=(100000.0, 0.0, 0.0))], None, self.amb)
        self.assertEqual(far.at((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), far.lights, shadows=False), list(self.amb))
        side = lt.Lighter([dict(self.L, nonin=True)], None, self.amb)
        # non-incidence: a grazing normal still gets light, a strongly back-facing one does not
        self.assertGreater(side.at((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), side.lights, shadows=False)[0], self.amb[0])
        self.assertAlmostEqual(side.at((0.0, 0.0, 0.0), (-1.0, 0.0, 0.0), side.lights, shadows=False)[0], self.amb[0], places=6)

    def test_sun_response_and_shadow(self):
        sun = dict(to=(0.0, 0.0, 1.0), rgb=(1.0, 1.0, 1.0), k=0.5)
        lg = lt.Lighter([], sun, (0.0, 0.0, 0.0))
        self.assertAlmostEqual(lg.at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), [], shadows=False)[0], 0.5, places=6)
        occ = lt.Occluder([((-100.0, -100.0, 500.0), (100.0, -100.0, 500.0), (0.0, 100.0, 500.0))])
        shadow = lt.Lighter([], sun, (0.0, 0.0, 0.0), occ)
        self.assertAlmostEqual(shadow.at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), [])[0], 0.0, places=6)

    def test_sun_shadow_close_to_the_surface(self):
        # Regression: a parametric 0.002 bias skipped this ceiling on the 40,000 uu sun ray.
        sun = dict(to=(0.0, 0.0, 1.0), rgb=(1.0, 1.0, 1.0), k=0.5)
        occ = lt.Occluder([((-100.0, -100.0, 50.0), (100.0, -100.0, 50.0), (0.0, 100.0, 50.0))])
        self.assertAlmostEqual(lt.Lighter([], sun, (0.0, 0.0, 0.0), occ).at((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), [])[0], 0.0, places=6)

    def test_sun_and_point_shadow_bias(self):
        p, n = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
        sun = dict(to=n, rgb=(1.0, 1.0, 1.0), k=0.5)
        # The default normal offset starts rays at z=4. Point-light endpoint
        # margins must remain 0.002 * 1000 = 2 uu, including the far endpoint.
        point = dict(pos=(0.0, 0.0, 1004.0), rad=2000.0,
                     rgb=(1.0, 1.0, 1.0), k=0.5, nonin=False)
        for z, sun_blocked, point_blocked in (
                (0.0, False, False), (4.5, False, False),
                (5.5, True, False), (7.0, True, True),
                (50.0, True, True), (1002.5, True, False),
                (1005.0, True, False)):
            occ = lt.Occluder([((-100.0, -100.0, z), (100.0, -100.0, z), (0.0, 100.0, z))])
            for kind, lights, sunlight, blocked, unshadowed in (
                    ("sun", [], sun, sun_blocked, 0.6),
                    ("point", [point], None, point_blocked, 0.35)):
                with self.subTest(z=z, kind=kind):
                    lighter = lt.Lighter(lights, sunlight, self.amb, occ)
                    expected = 0.1 if blocked else unshadowed
                    for value in lighter.at(p, n, lights):
                        self.assertAlmostEqual(value, expected)
                    for value in lighter.at(p, n, lights, shadows=False):
                        self.assertAlmostEqual(value, unshadowed)

    def test_distance_bias_independent_of_segment_length(self):
        for length in (100.0, 40000.0, 80000.0):
            for z, blocked in ((0.5, False), (1.5, True), (50.0, True),
                               (length - 1.5, True), (length - 0.5, False),
                               (length + 1.5, False)):
                with self.subTest(length=length, z=z):
                    occ = lt.Occluder([((-10.0, -10.0, z), (10.0, -10.0, z), (0.0, 10.0, z))])
                    self.assertEqual(occ.blocked((0, 0, 0), (0, 0, length), epsilon_uu=1.0), blocked)
        occ = lt.Occluder([((-10, -10, 0.5), (10, -10, 0.5), (0, 10, 0.5))])
        for length in (0.0, 1.0, 2.0):
            self.assertFalse(occ.blocked((0, 0, 0), (0, 0, length), epsilon_uu=1.0))


class Atlas(unittest.TestCase):
    def face(self, pts, plane=(0.0, 0.0, 1.0, 0.0)):
        return {"pts": pts, "plane": plane}

    def test_plan_rect_sizes_and_texel_floor(self):
        f = self.face([(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 100.0, 0.0), (0.0, 100.0, 0.0)])
        plans, (aw, ah) = lt.plan_rects([f], 50.0)
        self.assertEqual((aw, ah), (1024, 1024))
        self.assertEqual((plans[0]["w"], plans[0]["h"]), (4, 4))              # 100 / 50 + 2 border texels
        self.assertAlmostEqual(plans[0]["tx"], 50.0)
        # a face too large for max_rect raises the texel size until it fits
        big = self.face([(0.0, 0.0, 0.0), (10000.0, 0.0, 0.0), (10000.0, 10000.0, 0.0), (0.0, 10000.0, 0.0)])
        plans2, _ = lt.plan_rects([big], 1.0, max_rect=96)
        self.assertLessEqual(max(plans2[0]["w"], plans2[0]["h"]), 96)
        self.assertGreater(plans2[0]["tx"], 1.0)

    def test_bake_atlas_writes_rgba_and_uv1(self):
        f = self.face([(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 100.0, 0.0), (0.0, 100.0, 0.0)])
        w, h, img, uv1, stats = lt.bake_atlas([f], lt.Lighter([], None, (0.5, 0.5, 0.5)), 50.0)
        self.assertEqual((w, h), (1024, 1024))
        self.assertEqual(len(img), w * h * 4)
        self.assertEqual(len(uv1), 1)
        self.assertEqual(len(uv1[0]), 4)
        self.assertEqual(stats["faces"], 1)
        self.assertEqual(stats["atlas"], [w, h])
        xs = [u for u, _v in uv1[0]]
        ys = [v for _u, v in uv1[0]]
        self.assertTrue(all(0.0 <= x <= 1.0 for x in xs) and all(0.0 <= y <= 1.0 for y in ys))
        # the ambient-only bake is a flat 0.5 grey with an opaque alpha in the covered rect
        self.assertEqual(img[3], 255)
        self.assertEqual(img[0], 128)


if __name__ == "__main__":
    unittest.main(verbosity=2)
