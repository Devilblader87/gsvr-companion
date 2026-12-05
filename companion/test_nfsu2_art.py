"""NFSU2 garage art + music routes of the companion (tools/nfsu2_art.py, companion/nfsu2.py kinds art / music; nfsu2-garagefx, docs/nfsu2_garagefx.md).

Run: python3 -I companion/test_nfsu2_art.py
  unit (synthetic data only): GSNA pack encode / decode / validate (mip chain, crc, truncation, header mutations), box filter mips, opaque alpha,
        spec parsing of the new kinds (untrusted text), cache-key inputs (one source file each), validate_pack dispatch (GSNA / GSNM / index JSON),
        music id list, converter whitelist + frozen bundle list, builder argv for the new kinds, music cache budget (own, smaller prune).
  live (only when an NFSU2 install is found: $NFSU2_ROOT or /Volumes/Daten/nfsu2_scratch/install): the key art builds (1024 x 1024, opaque,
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

ROOT = os.environ.get("NFSU2_ROOT") or "/Volumes/Daten/nfsu2_scratch/install"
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
            self.assertEqual(A.arts_in(td), ["title", "ui", "ui2"])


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
        self.assertLess(nfsu2.KIND_BUDGET_GB["music"], nfsu2.KIND_BUDGET_GB["track"])
        mb = 1024 * 1024
        with tempfile.TemporaryDirectory() as td:
            b = nfsu2.PackBuilder(frozen=False, python=sys.executable)
            v = b.version
            # prune: 12 music packs (1 MB each) + 3 art packs -> a 8 MB music budget applies to the .gsm files only
            for i in range(12):
                p = os.path.join(td, "nfsu2-music-t%02d-0123456789abcdef-%s.gsm" % (i, v))
                with open(p, "wb") as fh:
                    fh.write(b"x" * mb)
                os.utime(p, (1000 + i, 1000 + i))
            for i in range(3):
                p = os.path.join(td, "nfsu2-art-title-%d.gsn" % i)
                open(p, "wb").write(b"x")
            keep = os.path.join(td, "nfsu2-music-t11-0123456789abcdef-%s.gsm" % v)
            old = nfsu2.KIND_BUDGET_GB
            try:
                nfsu2.KIND_BUDGET_GB = dict(old, music=8 * mb / 1024 ** 3)
                b.prune(td, keep, log=lambda *_: None)
            finally:
                nfsu2.KIND_BUDGET_GB = old
            left = sorted(f for f in os.listdir(td) if f.endswith(".gsm"))
            self.assertEqual(len(left), 9)                       # 8 MB budget + the just-built keep_path (never evicted, not counted)
            self.assertIn(os.path.basename(keep), left)
            self.assertNotIn("nfsu2-music-t00-0123456789abcdef-%s.gsm" % v, left)
            self.assertEqual(len([f for f in os.listdir(td) if f.endswith(".gsn")]), 3)   # art is always pinned


class UiAtlasPure(unittest.TestCase):
    def test_compose_and_layout_pin(self):
        cell = bytes([1, 2, 3, 4]) * 16
        out = A.compose_atlas([(cell, 4, 4, 8, 8)], 16, 16)
        self.assertEqual(out[(8 * 16 + 8) * 4:(8 * 16 + 8) * 4 + 4], bytes([1, 2, 3, 4]))
        self.assertEqual(out[0:4], bytes(4))
        with self.assertRaises(A.ArtError):
            A.compose_atlas([(cell, 4, 4, 14, 0)], 16, 16)
        with self.assertRaises(A.ArtError):
            A.compose_atlas([(cell, 4, 4, 0, 0), (cell, 4, 4, 2, 2)], 16, 16)
        pack = A.encode_pack(out, 16, 16, mips=1)
        self.assertEqual(A.decode_pack(pack)[2], 1)

    def test_world_layout_matches(self):
        # the builder's _Rect values (GsvrNfsGarageLayout.Ui*) are the atlas cells above
        import re
        src = open(os.path.join(os.path.dirname(__file__), "..", "unity", "Assets", "GoldSrcVR", "Editor", "GsvrNfsGarageLayout.cs")).read()
        self.assertIn("UiAtlasW = %d, UiAtlasH = %d" % (A.UI_ATLAS_W, A.UI_ATLAS_H), src)
        cells = dict((n, (x, y)) for n, x, y in A.UI_ATLAS)
        for name, cname in (("UI_CHYRONSHORT_MID", "UiMid"), ("UI_PC_GENERIC_BUTTON_GL", "UiGlow")):
            m = re.search(cname + r"X = (\d+), " + cname + r"Y = (\d+)", src)
            self.assertIsNotNone(m, cname)
            self.assertEqual((int(m.group(1)), int(m.group(2))), cells[name])


UI2_SIZES = [(16, 16)] * 5 + [(32, 32)] * 2 + [(16, 16)] * 3 + [(32, 32)] * 2 + [(8, 8)] + [(16, 16)] * 4 + [(256, 32)] + [(16, 16)] + [(32, 32)] * 4 + [(8, 8)] + [(16, 16)] * 4 + \
    [(256, 64)] + [(128, 64)] * 4 + [(32, 32), (16, 16), (32, 32), (32, 32)]


def _fix_sizes():
    """the 34 cells' sizes in UI2_CELLS order (measured from the install: docs/feng.md frame kit)"""
    z = {"U2_Menu_Text_Corner": 32, "U2_Menu_Text_Corner_White": 32, "U2_Menu_Text_Corner_layer1": 32, "U2_Menu_Text_Corner_White_layer1": 32, "U2_Menu_Arrow": 32, "U2_Menu_Arrow_White": 32,
         "U2_Menu_Arrow_layer1": 32, "U2_Menu_Arrow_highlight": 32, "U2_OL_LockIcon": 32, "U2_mini_icon_backing": 32, "U2_mini_icon_highlight": 32, "U2_Scroller_Corner": 8, "U2_Highlight_box": 8}
    out = []
    for n in A.UI2_CELLS:
        if n == "U2_temp_sliderBG": out.append((256, 32))
        elif n == "U2_Menu_logo": out.append((256, 64))
        elif n in ("U2_CarSelect_icon_backing", "U2_Icon_Highlight", "U2_Icon_Highlight_Car_Select"): out.append((128, 64))
        else: out.append((z.get(n, 16), z.get(n, 16)))
    return out


class Ui2Pack(unittest.TestCase):
    def test_cell_tables_match_the_world(self):
        """GsvrNfsGarageLayout.Ui2X/Y/W/H == the art tool's shelf packer on the measured cell sizes (no install needed)"""
        import re
        src = open(os.path.join(REPO, "unity", "Assets", "GoldSrcVR", "Editor", "GsvrNfsGarageLayout.cs")).read()
        sizes = _fix_sizes()
        self.assertEqual(len(sizes), 34)
        pos = A.pack_cells(sizes)
        for nm, vals in (("Ui2X", [p[0] for p in pos]), ("Ui2Y", [p[1] for p in pos]), ("Ui2W", [s[0] for s in sizes]), ("Ui2H", [s[1] for s in sizes])):
            m = re.search(nm + r" = \{ ([0-9, ]+) \};", src)
            self.assertIsNotNone(m, nm)
            self.assertEqual([int(v) for v in m.group(1).split(",")], vals, nm)
        for (x, y), (w, h) in zip(pos, sizes):
            self.assertTrue(x + w <= 512 and y + h <= 512 and not (x < 256 and y < 256))     # inside, outside the font block
        names = A.UI2_CELLS
        for cname, nm in (("Ui2Box", "U2_Menu_Box"), ("Ui2Round", "U2_Menu_RoundedCorner"), ("Ui2CornerWhite", "U2_Menu_Corner_white"), ("Ui2Logo", "U2_Menu_logo"), ("Ui2IconHi", "U2_Icon_Highlight"), ("Ui2Lock", "U2_OL_LockIcon")):
            self.assertEqual(int(re.search(cname + r" = (\d+)", src).group(1)), names.index(nm), cname)

    def test_packer_rejects_overflow(self):
        with self.assertRaises(A.ArtError):
            A.pack_cells([(256, 256)] * 3)

    def _synthetic(self):
        atlas = bytes(512 * 512 * 4)
        g = struct.pack("<HHHBBbbHHBB", 65, 10, 20, 10, 20, 1, 6, 12, 0, 1, 0) + struct.pack("<HHHBBbbHHBB", 86, 30, 20, 10, 20, 0, 6, 11, 1, 0, 0)
        k = struct.pack("<HbB", 86, -3, 0)
        cells = b"".join(struct.pack("<4H", 256 + i * 2, 0, 1, 1) for i in range(34))
        tb = "a\nb".encode()
        js = b'{"v":1}'
        body = atlas + g + k + cells + tb + js
        return A.UI2_MAGIC + struct.pack("<10I", 1, 512, 512, 2, 1, 34, 26, len(tb), len(js), zlib.crc32(body) & 0xFFFFFFFF) + body

    def test_decode_and_mutations(self):
        b = self._synthetic()
        d = A.decode_ui2(b)
        self.assertEqual((d["glyphs"][65], d["kern"], d["titles"], d["line"]), ((10, 20, 10, 20, 1, 6, 12, 0, 1), [(86, -3)], ["a", "b"], 26))
        for bad in (b[:-1], b[:4] + struct.pack("<I", 2) + b[8:], b"GSNA" + b[4:], b[:200] + b"\x01" + b[201:]):
            with self.assertRaises(A.ArtError):
                A.decode_ui2(bad)
        bk = bytearray(b)
        struct.pack_into("<H", bk, A.UI2_HEADER + 512 * 512 * 4 + 12, 5)          # glyph 0's kerning index points beyond the table
        struct.pack_into("<I", bk, 40, zlib.crc32(bytes(bk[A.UI2_HEADER:])) & 0xFFFFFFFF)
        with self.assertRaises(A.ArtError):
            A.decode_ui2(bytes(bk))
        p = os.path.join(tempfile.mkdtemp(), "u.gsnu")
        open(p, "wb").write(b)
        self.assertEqual(nfsu2.validate_pack(p), len(b))                           # the companion dispatches GSNU to the art validator
        self.assertEqual(nfsu2.parse_spec("nfsu2.art.ui2"), ("art", "ui2"))


@unittest.skipUnless(LIVE, "no NFSU2 install (set NFSU2_ROOT)")
class Live(unittest.TestCase):
    def test_ui2_pack(self):
        """the real ui2 pack: 34 cells + 211 glyphs + kerning from the install, the font atlas is the game's, the layouts of the 17 screens, < 100 MB (it is ~1.2 MB)"""
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "ui2.gsnu")
            size, w, h = A.build("ui2", ROOT, out)
            self.assertEqual((w, h), (512, 512))
            self.assertLess(size, 3 * 1024 * 1024)
            self.assertEqual(nfsu2.validate_pack(out), size)
            d = A.decode_ui2(open(out, "rb").read())
            self.assertEqual(len(d["cells"]), 34)
            self.assertEqual(d["line"], 26)
            self.assertGreaterEqual(len(d["glyphs"]), 200)
            self.assertGreater(len(d["kern"]), 50)
            self.assertEqual(len(d["json"]["screens"]), 17)
            self.assertEqual(d["titles"][:4], ["Quick Race Track Select", "Performance Shop", "The Garage", "Car Shop"])
            self.assertEqual(d["json"]["lime"], [202, 244, 138])
            a = d["atlas"]
            ink = lambda x, y, w_, h_: sum(1 for yy in range(y, y + h_) for xx in range(x, x + w_) if a[(yy * 512 + xx) * 4 + 3] > 128)
            self.assertGreater(ink(0, 0, 256, 256), 3000, "the font atlas has glyph pixels")
            for i, (x, y, cw, ch) in enumerate(d["cells"]):
                self.assertGreater(ink(x, y, cw, ch), 0, "cell %s has content" % A.UI2_CELLS[i])
            self.assertEqual((d["cells"][A.UI2_CELLS.index("U2_Menu_logo")][2:]), (256, 64))
            sizes = [(c[2], c[3]) for c in d["cells"]]
            self.assertEqual(sizes, _fix_sizes())                                  # the measured sizes the C# tables were generated from
            self.assertEqual([(c[0], c[1]) for c in d["cells"]], A.pack_cells(sizes))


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
            self.assertEqual(A.arts_in(ROOT), ["title", "ui", "ui2"])

    def test_ui_atlas(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "ui.gsna")
            size, w, h = A.build("ui", ROOT, out)
            self.assertEqual((w, h), (512, 512))
            self.assertEqual(nfsu2.validate_pack(out), size)
            rw, rh, mips, px = A.decode_pack(open(out, "rb").read())
            self.assertEqual(mips, 1)
            a = lambda x, y: px[(y * 512 + x) * 4 + 3]
            self.assertTrue(any(px[((y * 512 + x) * 4 + 3)] for y in range(256, 320) for x in range(0, 128)), "the TRACK tab icon cell has content")
            self.assertTrue(any(px[3::4]), "has alpha content")
            self.assertGreater(a(10, 10), 100, "chyron body is translucent-dark, not empty")      # UI_CHYRONSHORT_MID cell (0,0 64x64)
            self.assertEqual(a(400, 200), 0, "outside the cells is transparent")


if __name__ == "__main__":
    unittest.main(verbosity=1)
