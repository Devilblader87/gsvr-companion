"""UT2004 material resolver (synthetic package only; no game data).

Exercises the real `tools/ut2004_assets.resolve_material` over a tiny UE2 package built by this test:
Shader Diffuse / Opacity / TwoSided / SelfIllumination, Combiner picks, FinalBlend blend modes and
TexModifier tiling + the animated flag.  The last test pins the current env-map gap named in the ledger.

usage: python3 -I companion/test_ut2004_shaders.py
"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import test_ut2004 as fixtures                                    # noqa: E402  (synthetic PkgWriter / prop helpers)
import ut2004_assets as ua                                        # noqa: E402
import ut2004_pkg as pk                                           # noqa: E402


def build(path):
    w = fixtures.PkgWriter()
    imp = lambda cn, n: w.imp("Engine", cn, n)                    # noqa: E731
    c_tex, c_shader = imp("Class", "Texture"), imp("Class", "Shader")
    c_panner, c_scaler = imp("Class", "TexPanner"), imp("Class", "TexScaler")
    c_env, c_final, c_comb = imp("Class", "TexEnvMap"), imp("Class", "FinalBlend"), imp("Class", "Combiner")
    tex = w.exp(c_tex, "Base", fixtures.texture_export(w, pk.TEXF_DXT1, 4, [(4, 4, fixtures.dxt1_block())], masked=True))
    panner = w.exp(c_panner, "Pan", fixtures.prop(w, "Material", "obj", tex) + fixtures.end(w))
    scaler = w.exp(c_scaler, "Scale", fixtures.prop(w, "Material", "obj", tex) +
                   fixtures.prop(w, "UScale", "float", 2.0) + fixtures.prop(w, "VScale", "float", 4.0) + fixtures.end(w))
    env = w.exp(c_env, "Env", fixtures.prop(w, "Material", "obj", tex) + fixtures.end(w))
    shader = w.exp(c_shader, "Sh", fixtures.prop(w, "Diffuse", "obj", panner) + fixtures.prop(w, "SelfIllumination", "obj", tex) +
                   fixtures.prop(w, "TwoSided", "bool", True) + fixtures.prop(w, "OutputBlending", "byte", ua.OB_MASKED) + fixtures.end(w))
    final = w.exp(c_final, "FB", fixtures.prop(w, "Material", "obj", shader) +
                  fixtures.prop(w, "FrameBufferBlending", "byte", ua.FB_TRANSLUCENT) + fixtures.prop(w, "AlphaRef", "byte", 128) + fixtures.end(w))
    comb = w.exp(c_comb, "Comb", fixtures.prop(w, "Material1", "obj", tex) + fixtures.prop(w, "Material2", "obj", env) +
                 fixtures.prop(w, "CombineOperation", "byte", 1) + fixtures.end(w))
    with open(path, "wb") as fh:
        fh.write(w.build())
    return dict(tex=tex, panner=panner, scaler=scaler, env=env, shader=shader, final=final, comb=comb)


class Materials(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "Shaders.utx")
        cls.ids = build(cls.path)
        cls.pkg = pk.Pkg(cls.path)
        cls.inst = SimpleNamespace(resolve=lambda pkg, idx: (pkg, idx) if idx > 0 else None)

    @classmethod
    def tearDownClass(cls):
        cls.pkg.close()
        cls.tmp.cleanup()

    def resolve(self, name):
        return ua.resolve_material(self.inst, self.pkg, self.ids[name])

    def test_texture_masked_and_plain(self):
        m = self.resolve("tex")
        self.assertEqual(m.kind, ua.KIND_CUTOUT)
        self.assertFalse(m.animated)
        self.assertEqual(m.tex[1], self.ids["tex"])
        self.assertEqual(m.tex[0].full(m.tex[1]), "Base")

    def test_shader_flags_self_illumination_and_panner(self):
        m = self.resolve("shader")
        self.assertTrue(m.two_sided)
        self.assertTrue(m.animated)                                # Diffuse -> TexPanner
        self.assertEqual(m.kind, ua.KIND_CUTOUT)                   # OutputBlending = masked
        self.assertEqual(m.emissive[1], self.ids["tex"])
        self.assertEqual(m.tex[1], self.ids["tex"])

    def test_tex_scaler_tiling_is_not_animated(self):
        m = self.resolve("scaler")
        self.assertEqual(m.tile, (2.0, 4.0))
        self.assertFalse(m.animated)
        self.assertEqual(m.kind, ua.KIND_CUTOUT)                   # base texture is masked

    def test_final_blend_overrides_blend_mode(self):
        m = self.resolve("final")
        self.assertEqual(m.kind, ua.KIND_ADDITIVE)
        self.assertAlmostEqual(m.cutoff, 128.0 / 255.0, places=6)
        self.assertTrue(m.two_sided)                               # inherited from the Shader
        self.assertTrue(m.animated)

    def test_combiner_operation_picks_material(self):
        m = self.resolve("comb")
        self.assertEqual(m.notes, ["combiner"])
        self.assertEqual(m.tex[1], self.ids["tex"])                # op 1 -> Material2 (the TexEnvMap -> Base)
        self.assertFalse(m.animated)

    def test_env_map_is_not_converted(self):
        # Ledger gap: TexEnvMap is walked for its base texture but no environment mapping is produced.
        m = self.resolve("env")
        self.assertEqual(m.tex[1], self.ids["tex"])
        self.assertFalse(m.animated)
        self.assertEqual(m.notes, [])
        self.assertFalse(hasattr(m, "env"))
        self.assertEqual(m.tile, (1.0, 1.0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
