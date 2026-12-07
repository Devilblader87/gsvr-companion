"""Golden bytes for the synthetic GUP1 packs (no game data).

Step 1 of the pack-sdk routing: these SHA-256 values were captured from the
hand-rolled ``unitygame.write_pack`` before the writer was routed through the
vendored gsvr-frameworks pack-sdk (see ``companion/vendor/pack_sdk``).  They are
the Bestandsschutz baseline: every pack that old companion requests produce must
stay byte-identical.  A mismatch is a bug in the routing, never a reason to
refresh a hash; document the byte difference instead.

The four packs cover the existing synthetic exporters:
  unity-level0   TestExport's scene (meshes, materials, textures, lightmap, texts, physics, audio, DATA)
  unity-skin     gen_skin_testpack.py (SKIN section)
  unity-anim     gen_anim_testpack.py (ANIM / ANOW / PART / PBRS / SKIN)
  ut2004-dm-test test_ut2004.py's synthetic map (DXT textures, UTGP extra section, split-capable main pack)

  cd companion && python3 -I -m unittest discover -p "test_pack_golden.py"
"""
import contextlib
import hashlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import unitygame as ug  # noqa: E402
import test_unitygame as tu  # noqa: E402
import gen_anim_testpack as gan  # noqa: E402
import gen_skin_testpack as gsk  # noqa: E402

# name -> (sha256 of the whole .gup / .bin pack, byte size)
GOLDEN = {
    "unity-level0": ("1453882f6ac46c9a34271fc01009f84b3414ed7aaf681e7d35f4909175dc60a4", 5372),
    "unity-skin": ("2de07c1c39fdc3601f395fc51d2faa5194bf63efbec0134cbd6b4f8baff8b5ed", 6324),
    "unity-anim": ("48b33588baa0e4693a191a1d6811a2dead499dbe49e32517fdf3fec71add62f0", 8052),
    "ut2004-dm-test": ("ca835820ad99ad739071c96d0a244a22d6aa57ae365d1859b978f4e768b17c53", 4231876),
}


class GoldenPacks(unittest.TestCase):
    def setUp(self):
        # exports temporarily override the per-thread header revision; do not leak that into later test modules.
        sentinel = object()
        self._packver = getattr(ug._PACKVER, "v", sentinel)

        def restore():
            if self._packver is sentinel:
                try:
                    del ug._PACKVER.v
                except AttributeError:
                    pass
            else:
                ug._PACKVER.v = self._packver
        self.addCleanup(restore)

    def assert_golden(self, name, data):
        sha, size = GOLDEN[name]
        self.assertEqual(len(data), size, "%s size (old writer bytes must stay identical)" % name)
        self.assertEqual(hashlib.sha256(data).hexdigest(), sha,
                         "%s sha256 changed: the pack-sdk routing must be byte-identical (do not refresh the golden)" % name)

    def test_writer_is_the_vendored_pack_sdk(self):
        """the envelope must come from companion/vendor/pack_sdk (not from a second hand-rolled writer)."""
        import json
        from unittest import mock

        self.assertTrue(os.path.isfile(os.path.join(HERE, "vendor", "pack_sdk", "__init__.py")))
        with mock.patch.object(ug._pack_sdk, "write", wraps=ug._pack_sdk.write) as write:
            ug.write_pack([("AAAA", b"abc", 3)])
        self.assertEqual(write.call_count, 1)
        pinned = os.path.join(HERE, "vendor", "pack_sdk", "PINNED.json")
        with open(pinned, "r", encoding="utf-8") as fh:
            rows = json.load(fh)["sha256"]
        for name, sha in rows.items():
            with open(os.path.join(HERE, "vendor", "pack_sdk", name), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), sha, "vendored pack_sdk/%s differs from the pinned sha" % name)

    def test_unity_scene_pack(self):
        case = tu.TestExport("test_scene_export")
        case.setUp()
        try:
            data, _ = ug.export_scene(case.dir, "level0")
        finally:
            case.doCleanups()
        self.assert_golden("unity-level0", data)

    def test_unity_skin_pack(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "skin.bin")
            with contextlib.redirect_stdout(io.StringIO()):
                gsk.main(out)
            with open(out, "rb") as fh:
                self.assert_golden("unity-skin", fh.read())

    def test_unity_anim_pack(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "anim.bin")
            with contextlib.redirect_stdout(io.StringIO()):
                gan.main(out)
            with open(out, "rb") as fh:
                self.assert_golden("unity-anim", fh.read())

    def test_ut2004_map_pack(self):
        import test_ut2004 as tu4
        import ut2004_pack as up

        class Fixture(tu4.Base):
            pass

        Fixture.setUpClass()
        try:
            out = os.path.join(Fixture.tmp, "golden.gup")
            with contextlib.redirect_stdout(io.StringIO()):
                up.build("dm-test", Fixture.root, out, os.path.join(Fixture.tmp, "cache"), Fixture.umodel)
            with open(out, "rb") as fh:
                self.assert_golden("ut2004-dm-test", fh.read())
        finally:
            Fixture.tearDownClass()


if __name__ == "__main__":
    unittest.main()
