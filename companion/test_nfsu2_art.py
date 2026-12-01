"""NFSU2 garage art + music routes of the companion (tools/nfsu2_art.py, companion/nfsu2.py kinds art / music; nfsu2-garagefx, docs/nfsu2_garagefx.md).

Run: python3 -I companion/test_nfsu2_art.py
  unit (synthetic data only): GSNA pack encode / decode / validate (mip chain, crc, truncation, header mutations), box filter mips, opaque alpha,
        spec parsing of the new kinds (untrusted text), cache-key inputs (one source file each), validate_pack dispatch (GSNA / GSNM / index JSON),
        music id list, converter whitelist + frozen bundle list, builder argv for the new kinds, music cache budget (own, smaller prune).
  live (only when an NFSU2 install is found: $NFSU2_ROOT ): the key art builds (1024 x 1024, opaque,
        a real picture: not flat), the pack validates, the PNG dump is a valid PNG.
"""
import os, struct, sys, tempfile, unittest, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
import nfsu2, runtime                              # noqa: E402
import nfsu2_art as A                              # noqa: E402
sys.path.insert(0, os.path.join(HERE, "packaging"))
import toolfiles                                   # noqa: E402

ROOT = os.environ.get("NFSU2_ROOT") or ""
LIVE = os.path.isfile(os.path.join(ROOT, "GLOBAL", "GlobalB.lzc"))


def img(w, h):
    return bytes((x * 31 + y * 7 + c * 50) & 255 for y in range(h) for x in range(w) for c in range(4))


class ArtPack(unittest.TestCase):
    def test_roundtrip_and_mips(self):
        for w, h, n in ((8, 4, 4), (16, 16, 5), (1, 1, 1), (2, 1, 2), (64, 32, 7)):
            px = img(w, h)
            b = A.encode_pack(px, w, h)
            self.assertEqual(len(b), 32 + sum(max(1, w >> i) * max(1, h >> i) * 4 for i in range(n)))
            rw, rh, mips, l0 = A.decode_pack(b)
            self.assertEqual((rw, rh, mips, l0), (w, h, n, px))

    def test_limited_mips(self):
        b = A.encode_pack(img(16, 16), 16, 16, mips=2)
        self.assertEqual(A.decode_pack(b)[2], 2)
        self.assertEqual(len(b), 32 + 16 * 16 * 4 + 8 * 8 * 4)

    def test_box_filter(self):
        px = bytes([0, 0, 0, 255, 100, 100, 100, 255, 200, 200, 200, 255, 100, 100, 100, 255])   # 2 x 2
        out, w, h = A.mip_down(px, 2, 2)
        self.assertEqual((w, h), (1, 1))
        self.assertEqual(out, bytes([100, 100, 100, 255]))                                          # (0 + 100 + 200 + 100 + 2) >> 2

    def test_mutations_refused(self):
        b = A.encode_pack(img(8, 4), 8, 4)
        for cut in (0, 5, 31, 32, 100, len(b) - 1):
            with self.assertRaises(A.ArtError):
                A.decode_pack(b[:cut])
        for pos in (0, 4, 8, 12, 16, 20, 24, 28):
            m = bytearray(b)
            m[pos] ^= 0x40
            with self.assertRaises(A.ArtError):
                A.decode_pack(bytes(m))
        with self.assertRaises(A.ArtError):
            A.decode_pack(b + b"\0\0\0\0")
        m = bytearray(b)
        m[40] ^= 1                                                                                  # pixel data: only the crc notices
        with self.assertRaises(A.ArtError):
            A.decode_pack(bytes(m))
        self.assertEqual(A.decode_pack(bytes(m), check_crc=False)[0], 8)

    def test_bad_sizes(self):
        with self.assertRaises(A.ArtError):
            A.encode_pack(b"\0" * 12, 2, 2)
        with self.assertRaises(A.ArtError):
            A.encode_pack(b"", 0, 0)
        with self.assertRaises(A.ArtError):
            A.encode_pack(b"\0" * (4096 * 1 * 4), 4096, 1)

    def test_opaque(self):
        px = bytes([1, 2, 3, 0, 4, 5, 6, 77])
        self.assertEqual(A.force_opaque(px), bytes([1, 2, 3, 255, 4, 5, 6, 255]))

    def test_png(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "a.png")
            A.write_png(p, img(8, 4), 8, 4)
            b = open(p, "rb").read()
            self.assertEqual(b[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", b[16:24]), (8, 4))

    def test_find_source_untrusted(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(A.ArtError):
                A.find_source(td, "../../etc/passwd")
            with self.assertRaises(A.ArtError):
                A.find_source(td, "title")                    # no GLOBAL/GlobalB.lzc
            os.makedirs(os.path.join(td, "Global"))
            open(os.path.join(td, "Global", "globalb.LZC"), "wb").write(b"x")
            self.assertTrue(A.find_source(td, "title")[0].lower().endswith("globalb.lzc"))     # case-insensitive
            self.assertEqual(A.arts_in(td), ["title"])


class Routes(unittest.TestCase):
    def test_specs(self):
        for good in ("nfsu2.art.title", "nfsu2.music.index", "nfsu2.music.t00", "nfsu2.music.t42", "nfsu2.music.t07"):
            self.assertEqual(nfsu2.parse_spec(good), tuple(good.split(".")[1:]))
        for bad in ("nfsu2.art.poster", "nfsu2.art.", "nfsu2.music.t7", "nfsu2.music.track1", "nfsu2.music.t007", "nfsu2.music.T01x", "nfsu2.music.x",
                    "nfsu2.art.title;rm", "nfsu2.music.t00/../x", "nfsu2.music.", "nfsu2.audio.title", "nfsu2.art.../x", ""):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)

    def test_input_files_one_source(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "GLOBAL"))
            os.makedirs(os.path.join(td, "SDATA"))
            open(os.path.join(td, "GLOBAL", "GlobalB.lzc"), "wb").write(b"abc")
            open(os.path.join(td, "SDATA", "sdat.viv"), "wb").write(b"abcdef")
            a = nfsu2.input_files(td, "art", "title")
            m = nfsu2.input_files(td, "music", "t05")
            self.assertEqual([x[0] for x in a], ["GLOBAL/GlobalB.lzc"])
            self.assertEqual([x[0] for x in m], ["SDATA/sdat.viv"])
            self.assertEqual(a[0][1], 3)
            self.assertEqual(m[0][1], 6)
            self.assertEqual(nfsu2.input_files(td, "music", "index"), m)
        with tempfile.TemporaryDirectory() as td:
            for k, i in (("art", "title"), ("music", "index")):
                with self.assertRaises(RuntimeError):
                    nfsu2.input_files(td, k, i)

    def test_validate_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "a.gsn")
            open(p, "wb").write(A.encode_pack(img(8, 4), 8, 4))
            self.assertEqual(nfsu2.validate_pack(p), os.path.getsize(p))
            q = os.path.join(td, "bad.gsn")
            b = bytearray(open(p, "rb").read())
            b[40] ^= 1
            open(q, "wb").write(bytes(b))
            with self.assertRaises(RuntimeError):
                nfsu2.validate_pack(q)
            # music: the converter module may not be there yet in an old tree -> only checked when it exists
            if os.path.isfile(os.path.join(TOOLS, "nfsu2_music.py")):
                import nfsu2_music as M
                idx = os.path.join(td, "index.gsn")
                open(idx, "wb").write(b'{"gsnm":1,"tracks":[{"i":0,"sec":1.5,"rate":32000,"ch":2,"frames":48000,"name":""}]}')
                self.assertGreater(nfsu2.validate_pack(idx), 0)
                junk = os.path.join(td, "junk.gsn")
                open(junk, "wb").write(b'{"gsnm":1,"tracks":')
                with self.assertRaises(RuntimeError):
                    nfsu2.validate_pack(junk)
                enc = getattr(M, "encode_music_pack", None)
                if enc is not None:
                    import array
                    pk = os.path.join(td, "t.gsm")
                    open(pk, "wb").write(enc(array.array("h", [0, 1] * 100), 32000, 2))
                    self.assertGreater(nfsu2.validate_pack(pk), 0)
                    b = bytearray(open(pk, "rb").read())
                    b[20] ^= 0x40
                    open(pk, "wb").write(bytes(b))
                    with self.assertRaises(RuntimeError):
                        nfsu2.validate_pack(pk)

    def test_whitelists(self):
        self.assertIn("nfsu2_art.py", runtime.CONVERTERS)
        self.assertIn("nfsu2_music.py", runtime.CONVERTERS)
        self.assertIn("nfsu2_art.py", toolfiles.ENTRIES)
        self.assertIn("nfsu2_music.py", toolfiles.ENTRIES)
        files = toolfiles.tool_files(TOOLS)
        self.assertIn("nfsu2_art.py", files)
        self.assertEqual(toolfiles.missing_imports(TOOLS, files), [])        # everything the new converters import is bundled too (tpk, jdlz, dxt, huff, ...)

    def test_art_converter_imports_are_bundled(self):
        files = toolfiles.tool_files(TOOLS)
        for need in ("tpk.py", "jdlz.py", "dxt.py", "huff.py", "bchunk.py"):
            self.assertIn(need, files)

    def test_builder_argv_and_budgets(self):
        self.assertEqual(nfsu2.MUSIC_KEEP, 8)
        self.assertLess(nfsu2.MUSIC_KEEP, nfsu2.KEEP)
        with tempfile.TemporaryDirectory() as td:
            b = nfsu2.PackBuilder(frozen=False, python=sys.executable)
            # prune: 12 music packs + 3 normal ones -> the music budget (8) applies to the .gsm files only
            for i in range(12):
                p = os.path.join(td, "nfsu2-music-t%02d-x.gsm" % i)
                open(p, "wb").write(b"x")
                os.utime(p, (1000 + i, 1000 + i))
            for i in range(3):
                p = os.path.join(td, "nfsu2-art-title-%d.gsn" % i)
                open(p, "wb").write(b"x")
            keep = os.path.join(td, "nfsu2-music-t11-x.gsm")
            b.prune(td, keep, log=lambda *_: None)
            left = sorted(f for f in os.listdir(td) if f.endswith(".gsm"))
            self.assertEqual(len(left), 8)
            self.assertIn("nfsu2-music-t11-x.gsm", left)
            self.assertNotIn("nfsu2-music-t00-x.gsm", left)
            self.assertEqual(len([f for f in os.listdir(td) if f.endswith(".gsn")]), 3)


@unittest.skipUnless(LIVE, "no NFSU2 install (set NFSU2_ROOT)")
class Live(unittest.TestCase):
    def test_title_art(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "title.gsna")
            size, w, h = A.build("title", ROOT, out)
            self.assertEqual((w, h), (1024, 1024))
            self.assertEqual(os.path.getsize(out), size)
            self.assertEqual(nfsu2.validate_pack(out), size)
            rw, rh, mips, px = A.decode_pack(open(out, "rb").read())
            self.assertEqual((rw, rh, mips), (1024, 1024, 11))
            self.assertTrue(all(a == 255 for a in px[3::4]), "opaque")
            grey = sum(px[0::4]) / (1024 * 1024)
            self.assertTrue(20 < grey < 230, "a real picture (mean red %.0f)" % grey)
            distinct = len(set(px[i:i + 4] for i in range(0, len(px), 4096 * 4 + 4)))
            self.assertGreater(distinct, 200, "not a flat colour")
            png = os.path.join(td, "t.png")
            A.write_png(png, px, rw, rh)
            self.assertGreater(os.path.getsize(png), 100000)
            self.assertEqual(A.arts_in(ROOT), ["title"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
