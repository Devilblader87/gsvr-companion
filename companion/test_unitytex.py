"""Pack format v2 (DXT textures) + cache replacement of v1 packs. Run: python3 -I -m unittest test_unitytex (needs numpy)."""
import math
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug  # noqa: E402
import unitytex as ut  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


def source_fixture(cache):
    from pathlib import Path
    source = Path(cache) / 'source'
    source.mkdir(exist_ok=True)
    asset = source / 'level7'
    if not asset.exists():
        asset.write_bytes(b'synthetic Unity source')
    return str(source)


def _img(w, h, alpha=False):
    y, x = np.mgrid[0:h, 0:w]
    a = np.where((x // 8 + y // 8) % 2 == 0, 255, 60) if alpha else np.full((h, w), 255)
    return np.stack([x * 255 // w, y * 255 // h, (x + y) * 255 // (w + h), a], axis=-1).astype(np.uint8)


@unittest.skipIf(np is None, "numpy missing")
class DxtCodec(unittest.TestCase):
    def test_sizes_match_unity_block_math(self):
        self.assertEqual(ut.tex_bytes(64, 64, 1, 1), 16 * 16 * 8)
        self.assertEqual(ut.tex_bytes(64, 64, 1, 2), 16 * 16 * 16)
        self.assertEqual(ut.tex_bytes(8, 8, 4, 1), 4 * 8 + 8 + 8 + 8)         # 8x8 (4 blocks), 4x4, 2x2 and 1x1 are one block each
        self.assertEqual(ug.tex_bytes(8, 8, 4), 8 * 8 * 4 + 16 * 4 + 4 * 4 + 4)  # v1 default stays RGBA32

    def test_roundtrip_quality(self):
        for fmt, alpha in ((1, False), (2, True)):
            im = _img(128, 64, alpha)
            d = ut.encode_level(im.tobytes(), 128, 64, fmt)
            self.assertEqual(len(d), ut.level_bytes(128, 64, fmt))
            dec = np.frombuffer(ut.decode_level(d, 128, 64, fmt), np.uint8).reshape(64, 128, 4).astype(float)
            mse = ((dec[..., :3] - im[..., :3]) ** 2).mean()
            self.assertGreater(10 * math.log10(255 ** 2 / max(mse, 1e-9)), 30)
            if alpha:
                self.assertLess(np.abs(dec[..., 3] - im[..., 3]).max(), 12)

    def test_chain_and_tiny_mips(self):
        data = bytes(4 * (16 * 16 + 8 * 8 + 4 * 4 + 2 * 2 + 1))
        self.assertEqual(len(ut.encode_chain(data, 16, 16, 5, 2)), ut.tex_bytes(16, 16, 5, 2))

    def test_policy(self):
        self.assertEqual(ut.choose_format(512, 512, False, False), 1)
        self.assertEqual(ut.choose_format(512, 512, True, False), 2)
        self.assertEqual(ut.choose_format(128, 128, True, True), 0)      # pixel art stays exact
        self.assertEqual(ut.choose_format(1024, 1024, False, True), 1)
        self.assertEqual(ut.choose_format(10, 10, False, False), 0)
        self.assertEqual(ut.choose_format(302, 302, False, False), 0)    # not a multiple of 4
        self.assertEqual(ut.choose_format(256, 256, False, False, lightmap=True), 0)

    def test_pack_v2_validates_and_old_v1_still_does(self):
        pb = ug.PackBuilder()
        r = ug.compress_texture(dict(w=64, h=64, mips=3, flags=0, data=np.zeros(4 * (64 * 64 + 32 * 32 + 16 * 16), np.uint8).tobytes(), name=pb.name("t")))
        self.assertEqual(r["fmt"], 1)
        r1 = dict(w=8, h=8, mips=1, flags=0, data=bytes(8 * 8 * 4), name=pb.name("small"))
        ug.compress_texture(r1)
        self.assertEqual(r1["fmt"], 0)
        for r_ in (r, r1):
            pb.texs.append(r_)
        mesh = dict(v=[(0.0, 0.0, 0.0)] * 3, n=[(0.0, 0.0, 1.0)] * 3, uv=[(0.0, 0.0)] * 3, col=None, subs=[[0, 1, 2]])
        mi = pb.add_mesh(("m",), lambda: mesh)
        mat = pb.add_material(("mat",), lambda: ug.make_material(tex=0, cls=ug.CLASS_LIT))
        pb.add_node(mi, [mat], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        ug._PACKVER.v = ug.PACK_REV_DXT
        try:
            main, parts = pb.build_bundle({})
        finally:
            ug._PACKVER.v = ug.PACK_WRITE_REV
        self.assertEqual(struct.unpack_from("<i", main, 4)[0], 4)                 # header version 4 = DXT inside
        s = ug.validate_pack(main)
        ti = struct.unpack("<%di" % (2 * ug.TEXI_W), s["TEXI"][0])
        self.assertEqual((ti[4], ti[ug.TEXI_W + 4]), (1, 0))
        # a pack without any DXT texture keeps the old header version 3 and fmt 0
        pb2 = ug.PackBuilder()
        pb2.texs.append(dict(w=8, h=8, mips=1, flags=0, data=bytes(256), name=pb2.name("x")))
        m2 = pb2.add_mesh(("m",), lambda: mesh)
        mt2 = pb2.add_material(("mat",), lambda: ug.make_material(tex=0, cls=ug.CLASS_LIT))
        pb2.add_node(m2, [mt2], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
        main2, _ = pb2.build_bundle({})
        self.assertEqual(struct.unpack_from("<i", main2, 4)[0], 3)
        ug.validate_pack(main2)


class CacheReplace(unittest.TestCase):
    def _touch(self, d, name, n=10):
        with open(os.path.join(d, name), "wb") as fh:
            fh.write(b"x" * n)

    def test_cleanup_removes_only_other_keys_of_the_same_scene(self):
        with tempfile.TemporaryDirectory() as d:
            old, new = "a" * 16, "b" * 16
            for n in ("unity-level7-%s.gup" % old, "unity-level7-%s.tex-0.gup" % old, "unity-level7-%s.audio-0.gup" % old,
                      "unity-level7-%s.gup" % new, "unity-level7-%s.tex-0.gup" % new, "unity-level2-%s.gup" % old, "other.txt"):
                self._touch(d, n)
            freed = ug.cleanup_stale(d, "level7", new, log=lambda *a: None, grace_s=0)
            self.assertEqual(freed, 30)
            self.assertEqual(sorted(os.listdir(d)), sorted(["unity-level7-%s.gup" % new, "unity-level7-%s.tex-0.gup" % new,
                                                            "unity-level2-%s.gup" % old, "other.txt"]))

    def test_stale_pack_is_served_until_the_new_one_exists(self):
        with tempfile.TemporaryDirectory() as d:
            pb = ug.PackBuilder()
            mesh = dict(v=[(0.0, 0.0, 0.0)] * 3, n=[(0.0, 0.0, 1.0)] * 3, uv=[(0.0, 0.0)] * 3, col=None, subs=[[0, 1, 2]])
            mi = pb.add_mesh(("m",), lambda: mesh)
            mt = pb.add_material(("mat",), lambda: ug.make_material(cls=ug.CLASS_LIT))
            pb.add_node(mi, [mt], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
            main, parts = pb.build_bundle({})
            self.assertEqual(parts, [])
            old = "c" * 16
            with open(os.path.join(d, "unity2-any-level7-%s.gup" % old), "wb") as fh:
                fh.write(main)
            calls = []
            real = ug.export_bundle
            ug.export_bundle = lambda *a, **k: calls.append(1) or (main, [], {})
            try:
                ug.cache_key = lambda *a, **k: "d" * 16
                r = ug.build_cached(source_fixture(d), d, "level7", log=lambda *a: None, stale_ok=True)
                self.assertTrue(r.get("stale"))
                self.assertEqual(r["key"], "unity2-any-level7-" + old)                       # the older pack is served right away
                import time
                for _ in range(100):                                  # the background build writes the new pack ...
                    if os.path.exists(os.path.join(d, "unity2-any-level7-%s.gup" % ("d" * 16))):
                        break
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(os.path.join(d, "unity2-any-level7-%s.gup" % old)))     # ... but the old one stays (grace: a world may still download its parts)
                ug.cleanup_stale(d, "level7", "d" * 16, lambda *a: None, "unity2-any", now=time.time() + 2 * ug.STALE_GRACE_S)
                self.assertFalse(os.path.exists(os.path.join(d, "unity2-any-level7-%s.gup" % old)))
                self.assertTrue(os.path.exists(os.path.join(d, "unity2-any-level7-%s.gup" % ("d" * 16))))
                r2 = ug.build_cached(source_fixture(d), d, "level7", log=lambda *a: None, stale_ok=True)
                self.assertFalse(r2.get("stale"))
                self.assertEqual(r2["key"], "unity2-any-level7-" + "d" * 16)
            finally:
                ug.export_bundle = real


def _mini_pack():
    pb = ug.PackBuilder()
    mesh = dict(v=[(0.0, 0.0, 0.0)] * 3, n=[(0.0, 0.0, 1.0)] * 3, uv=[(0.0, 0.0)] * 3, col=None, subs=[[0, 1, 2]])
    mi = pb.add_mesh(("m",), lambda: mesh)
    mt = pb.add_material(("mat",), lambda: ug.make_material(cls=ug.CLASS_LIT))
    pb.add_node(mi, [mt], "n", (0, 0, 0), (0, 0, 0, 1), (1, 1, 1))
    return pb.build_bundle({})[0]


class V1V2Coexist(unittest.TestCase):
    """a world without fmt=2 (already live, v1 loader) must keep getting a v1 pack; v2 packs live next to it."""

    def test_spec_and_prefix(self):
        self.assertEqual(ug.parse_spec("unity.cloverpit.main@v2"), ("cloverpit", "main"))
        self.assertEqual(ug.parse_spec("unity.cloverpit.main"), ("cloverpit", "main"))
        self.assertEqual((ug.spec_fmt("unity.lethal.level7"), ug.spec_fmt("unity.lethal.level7@v2")), (1, 2))
        self.assertEqual((ug.cache_prefix(False), ug.cache_prefix(True)), ("unity", "unity2"))

    def _run(self, d, tex_fmt, stale_ok=True):
        return ug.build_cached(source_fixture(d), d, "level7", log=lambda *a: None, stale_ok=stale_ok, tex_fmt=tex_fmt)

    def test_v1_request_never_gets_v2_and_v2_build_keeps_v1(self):
        import time
        main = _mini_pack()
        real_export, real_key = ug.export_bundle, ug.cache_key
        ug.export_bundle = lambda *a, **k: (main, [], {})
        ug.cache_key = lambda d, sc, opts: ("1" if opts.get("tex_fmt") == "rgba32" else "2") * 16
        try:
            with tempfile.TemporaryDirectory() as d:
                v2f = os.path.join(d, "unity2-any-level7-" + "2" * 16 + ".gup")
                with open(v2f, "wb") as fh:
                    fh.write(main)
                # only a v2 pack exists: a v1 request must NOT be served it, it builds its own v1 pack
                r1 = self._run(d, "rgba32")
                self.assertFalse(r1.get("stale"))
                self.assertTrue(os.path.basename(r1["path"]).startswith("unity-any-level7-"), r1["path"])
                self.assertTrue(os.path.exists(v2f))                                   # both coexist
                # now a v2 build next to the v1 pack: v1 stays (used just now)
                os.remove(v2f)
                r2 = self._run(d, "dxt", stale_ok=False)
                self.assertTrue(os.path.basename(r2["path"]).startswith("unity2-any-level7-"))
                self.assertTrue(os.path.exists(r1["path"]))
        finally:
            ug.export_bundle, ug.cache_key = real_export, real_key

    def test_v2_request_is_served_the_v1_pack_while_it_builds(self):
        import time
        main = _mini_pack()
        real_export, real_key = ug.export_bundle, ug.cache_key
        ug.export_bundle = lambda *a, **k: (main, [], {})
        ug.cache_key = lambda d, sc, opts: "3" * 16
        try:
            with tempfile.TemporaryDirectory() as d:
                v1f = os.path.join(d, "unity-any-level7-" + "9" * 16 + ".gup")
                with open(v1f, "wb") as fh:
                    fh.write(main)
                r = self._run(d, "dxt")
                self.assertTrue(r.get("stale"))
                self.assertTrue(r["key"].startswith("unity-any-level7-"))                  # a v2 loader reads v1 packs, so no blank screen
                for _ in range(100):
                    if os.path.exists(os.path.join(d, "unity2-any-level7-" + "3" * 16 + ".gup")):
                        break
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(os.path.join(d, "unity2-any-level7-" + "3" * 16 + ".gup")))
                self.assertTrue(os.path.exists(v1f))                                   # v1 is NOT deleted by the v2 build (a v1 world may still ask)
        finally:
            ug.export_bundle, ug.cache_key = real_export, real_key

    def test_unused_v1_deleted_after_14_days_only(self):
        with tempfile.TemporaryDirectory() as d:
            fresh, old, v2 = "unity-level2-%s.gup" % ("a" * 16), "unity-level3-%s.gup" % ("b" * 16), "unity2-level3-%s.gup" % ("c" * 16)
            for n in (fresh, old, v2):
                with open(os.path.join(d, n), "wb") as fh:
                    fh.write(b"x" * 10)
            t = 1_000_000_000
            os.utime(os.path.join(d, old), (t, t))
            os.utime(os.path.join(d, v2), (t, t))
            os.utime(os.path.join(d, fresh), (t + 13 * 86400, t + 13 * 86400))
            freed = ug.cleanup_unused_v1(d, log=lambda *a: None, now=t + 15 * 86400)
            self.assertEqual(freed, 10)
            self.assertEqual(sorted(os.listdir(d)), sorted([fresh, v2]))               # v1 used 2 days ago stays; v2 is never touched here


class CompanionFmtRoute(unittest.TestCase):
    def _handle(self, cmd):
        import threading
        import companion

        class _StubState(companion.State):
            """State with only the fields handle() touches for models= (no __init__): the real State methods (models queue) stay usable."""

            def __init__(self, **fields):
                self.__dict__.update(fields)

        st = _StubState(lock=threading.Lock(), world_ok=True, models_warm_cancel=None, models_warm_mod=None, models_job=None,
                        models_warm_job=None, models={"state": "idle", "req": None}, seq=0, models_wake=threading.Event(),
                        models_queue=[], nfspre=None, boost_same=lambda m: None, index={}, world=None,
                        minrev_reject=lambda *a, **k: False)
        orig = companion.log
        companion.log = lambda *_a: None
        try:
            companion.State.handle(st, "cmd", cmd)
        finally:
            companion.log = orig
        return st

    def test_old_world_keeps_v1_new_world_gets_v2(self):
        self.assertEqual(self._handle({"models": "unity.cloverpit.main", "req": "u1"}).models_job[0], "unity.cloverpit.main")
        self.assertEqual(self._handle({"models": "unity.cloverpit.main", "req": "u1", "fmt": "1"}).models_job[0], "unity.cloverpit.main")
        self.assertEqual(self._handle({"models": "unity.cloverpit.main", "req": "u1", "fmt": "2"}).models_job[0], "unity.cloverpit.main@v2")
        self.assertEqual(self._handle({"models": "unity.lethal.level7", "req": "u1", "fmt": "junk"}).models_job[0], "unity.lethal.level7")
        self.assertEqual(self._handle({"models": "unity.lethal.level7", "req": "w", "fmt": "2", "warm": "1"}).models_job[0], "unity.lethal.level7@v2")
        self.assertEqual(self._handle({"models": "nfsu2.car.rx7", "req": "1", "fmt": "2"}).models_job[0], "nfsu2.car.rx7")      # other games untouched


if __name__ == "__main__":
    unittest.main()
