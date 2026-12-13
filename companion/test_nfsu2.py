"""Need for Speed Underground 2 in the companion (companion/nfsu2.py + the vendored converter tools/nfsu2_pack.py).

Run: python3 -I companion/test_nfsu2.py
  unit: vendored converter == tools/nfsu2_SOURCE.txt (+ bundled by the frozen build, --run-converter whitelist), install detection (manual root,
        registry key, default folder, case-insensitive files), ownership / index / GAME-FOLDERS row, pack specs (untrusted request text),
        converter command lines, GSN1 validation, cache (hit without a converter run, prune), city tile prebuild plan/steps
        (GSC1 nearest-origin order, one tile per step, failure streak, own tile-size prune budget, no churn over two prebuild passes)
  real converter on a SYNTHETIC install: tools/nfsu2_pack.py builds a car pack from a generated GLOBALB physics record + GEOMETRY.BIN
  live: a companion on 127.0.0.1 with a fake install + fake converter: ownership nfsu2 true, models=nfsu2.car.350z -> /pack/models.bin
        byte-identical, a bad spec is refused before any converter run, cache hit on the second request, status.json tile prebuild key.
No game files (synthetic data only), no network beyond 127.0.0.1.
"""
import array, hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, types, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")
sys.path.insert(0, HERE)
import buildprog, games, nfsprebuild, nfsu2, runtime    # noqa: E402
sys.path.insert(0, os.path.join(HERE, "packaging"))
import toolfiles                                   # noqa: E402
NOLOG = lambda *_: None                            # noqa: E731


def tiny_pack(kind=1):
    """a synthetic GSN1 pack written by the vendored converter's encoder."""
    sys.path.insert(0, TOOLS)
    import nfsu2_pack as N
    g = N.Geo()
    g.begin(N.ROLE_BODY)
    a, b, c = g.vert((0, 0, 0)), g.vert((1, 0, 0)), g.vert((0, 1, 0))
    g.tri(a, b, c)
    g.end()
    pk = {"kind": kind, "geo": g, "name": "synthetic"}
    if kind == 1:
        pk["phys"] = [0.0] * N.PHYS_COUNT
    if kind == 3:
        pk["path"] = array.array("f", [0.0] * 16)
        pk["trak"] = [0.0] * 16
    return N.encode(pk, "nfsu2.car.test")


def ch(cid, payload):
    return struct.pack("<II", cid, len(payload)) + payload


def gsc1(tiles):
    """minimal valid GSC1 index for tile_prebuild_order: tiles = [(id, minx, minz, maxx, maxz)] (TILE record layout of nfsu2_city.encode)."""
    name = b"A\ngsc1-test"
    city = struct.pack("<16f", 0.0, 0.0, 0.0, 500.0, 80.0, 8.0, 2.4, 450.0, float(len(tiles)), 0.0, 0.0, 0.0, 0.0, 3.0, 0.0, 0.0)
    rec = b"".join(struct.pack("<ii4f2f2i", tid, 0, x0, z0, x1, z1, 0.0, 0.0, 0, 0) for tid, x0, z0, x1, z1 in tiles)
    secs = [(b"NAME", name, len(name)), (b"CITY", city, 16), (b"TILE", rec, len(tiles))]
    n = len(secs)
    off = 32 + 16 * n
    head = struct.pack("<4s7i", b"GSC1", 1, 10, n, 32, 0, 0, 0)
    body, dr = bytearray(), bytearray()
    for tag, data, cnt in secs:
        dr += struct.pack("<4s3i", tag, off + len(body), len(data), cnt)
        body += data + b"\0" * ((-len(data)) % 4)
    return head + bytes(dr) + bytes(body)


def bhash(s):
    h = 0xFFFFFFFF
    for c in s.encode("latin1"):
        h = (h * 33 + c) & 0xFFFFFFFF
    return h


def geo_object(name, verts, tris, mat="CARSKIN"):
    """one 0x80134010 object (car stride 36 B: pos, normal, colour, uv) with one submesh using material `mat`."""
    hdr = bytearray(0x0C + 0x98 + 32)
    struct.pack_into("<II", hdr, 0x0C, 0x16, bhash(name))
    struct.pack_into("<16f", hdr, 0x0C + 0x34, *[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
    hdr[0x0C + 0x98:0x0C + 0x98 + len(name)] = name.encode()
    vb = b"".join(struct.pack("<3f3fI2f", x, y, z, 0, 0, 1, 0xFF808080, 0, 0) for x, y, z in verts)
    ib = struct.pack("<%dH" % (len(tris) * 3), *[i for t in tris for i in t])
    sub = struct.pack("<15I", 0, 0, 0, len(tris) * 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)     # +0x1C tex slot 0, +0x20 material 0
    mesh = ch(0x80134100, ch(0x134B01, vb) + ch(0x134B02, sub) + ch(0x134B03, ib))
    return ch(0x80134010, ch(0x134011, bytes(hdr)) + ch(0x134012, struct.pack("<II", 0, 0)) + ch(0x134013, struct.pack("<II", bhash(mat), 0)) + mesh)


def synth_install(root, car="TEST"):
    """GLOBAL/GLOBALB.BUN with one 2192-B physics record + CARS/<car>/GEOMETRY.BIN (body + front wheel), SPEED2.EXE placeholder (never run)."""
    os.makedirs(os.path.join(root, "GLOBAL"))
    os.makedirs(os.path.join(root, "CARS", car))
    rec = bytearray(2192)
    rec[0:len(car)] = car.encode()
    rec[0xC0:0xC4] = b"MAKE"
    struct.pack_into("<f", rec, 0x220, 1.45)
    struct.pack_into("<3f", rec, 0x224, 4.3, 1.8, 1.3)
    for i, (x, y) in enumerate(((1.3, 0.75), (1.3, -0.75), (-1.3, -0.75), (-1.3, 0.75))):
        struct.pack_into("<3f2f", rec, 0x120 + i * 0x30, x, y, 0.17, 0.33, 0.22)
    struct.pack_into("<3f", rec, 0x300, 800, 7000, 7500)
    struct.pack_into("<9f", rec, 0x310, *[0.2 + 0.02 * i for i in range(9)])
    struct.pack_into("<f", rec, 0x2C8, 3.54)
    struct.pack_into("<I", rec, 0x2D8, 6)
    struct.pack_into("<f", rec, 0x2E0, -3.79)
    struct.pack_into("<6f", rec, 0x2E8, 3.79, 2.32, 1.62, 1.27, 1.05, 0.92)
    with open(os.path.join(root, "GLOBAL", "GLOBALB.BUN"), "wb") as fh:
        fh.write(ch(0x34600, b"\0" * 8 + bytes(rec)))
    body = geo_object(car + "_KIT00_BODY_A", [(2, 0.8, 0.3), (-2, 0.8, 0.3), (0, -0.8, 1.2)], [(0, 1, 2)])
    wheel = geo_object(car + "_KIT00_FRONT_WHEEL_A", [(0.3, 0.1, 0), (-0.3, 0.1, 0), (0, 0.1, 0.3)], [(0, 1, 2)], mat="RUBBER")
    with open(os.path.join(root, "CARS", car, "GEOMETRY.BIN"), "wb") as fh:
        fh.write(ch(0x80134000, body + wheel))
    with open(os.path.join(root, "SPEED2.EXE"), "wb") as fh:
        fh.write(b"MZ placeholder - never executed")
    return root


class Vendored(unittest.TestCase):
    def test_source_hashes(self):
        """every file of tools/nfsu2_SOURCE.txt is the synced copy (edit them in nfsu2-decomp + tools/sync_nfsu2_converter.sh)"""
        lines = open(os.path.join(TOOLS, nfsu2.SOURCE_FILE)).read().splitlines()
        self.assertTrue(lines[0].startswith("source ") and len(lines[0]) == 7 + 40, lines[0])
        ext = {}
        for ln in open(os.path.join(TOOLS, "nfsu2_SOURCE_fullcity.txt")).read().splitlines():
            if ln and not ln.startswith("#"):
                eh, _, en = ln.partition("  ")
                ext[en] = eh
        names = []
        for ln in lines[1:]:
            h, _, n = ln.partition("  ")
            names.append(n)
            with open(os.path.join(TOOLS, n), "rb") as fh:
                got = hashlib.sha256(fh.read()).hexdigest()
            self.assertIn(got, (h, ext.get(n)), n)           # the synced copy, or the recorded whole-city edit (nfsu2_SOURCE_fullcity.txt; SOURCE.txt itself stays untouched = no re-key)
        self.assertIn(nfsu2.CONVERTER, names)
        tf = toolfiles.tool_files(TOOLS)
        self.assertTrue(set(names) <= set(tf), sorted(set(names) - set(tf)))
        self.assertEqual(toolfiles.missing_imports(TOOLS, tf), [])
        self.assertIn(nfsu2.CONVERTER, runtime.CONVERTERS)
        for n in names:                                  # stdlib only: the frozen companion has no Pillow
            with open(os.path.join(TOOLS, n), encoding="utf-8") as fh:
                self.assertNotIn("from PIL", fh.read(), n)

    def test_converter_runs(self):
        r = subprocess.run(runtime.script_argv(sys.executable, os.path.join(TOOLS, nfsu2.CONVERTER), "--version", frozen=False),
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.strip(), r"^nfsu2pack-\d+-r\d+$")

    def test_vb_filler_keeps_first_0x11_vertex_byte(self):
        """a4023 / a4083: the 0x134B01 body starts with 4 + 16 k bytes of 0x11 filler; the first vertex byte may also
        be 0x11 (TRN_*_CHOP_*). The old strip11 ate 53 bytes (whole vertices) and the stride fallback decoded garbage
        coordinates for the rest, which later exploded the 8 m grid in synthetic_ground / zfix. Synthetic leaf here."""
        sys.path.insert(0, TOOLS)
        import ug2geom
        x0 = struct.unpack("<f", b"\x11\x17\x98\xc4")[0]                  # first x byte = 0x11 (would be stripped)
        v = [struct.pack("<3f3fI2f", x0 + i, 309.0 + i, 10.5 + i, 0.0, 1.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) for i in range(3)]
        p = {"vb": b"\x11" * 52 + b"".join(v), "idx": (0, 1, 2)}
        ug2geom._decode_verts(p)
        self.assertEqual((p["skip"], p["stride"], len(p["verts"])), (52, 36, 3))
        self.assertAlmostEqual(p["verts"][0][0], x0, places=4)
        self.assertTrue(all(abs(c) < 1e6 for vert in p["verts"] for c in vert[:3]))
        # the normal case: 4 filler bytes, first data byte not 0x11
        w = [struct.pack("<3fI2f", 1.0 + i, 2.0, 3.0, 0, 0.0, 0.0) for i in range(3)]
        q = {"vb": b"\x11" * 4 + b"".join(w), "idx": (0, 1, 2)}
        ug2geom._decode_verts(q)
        self.assertEqual((q["skip"], q["stride"], len(q["verts"])), (4, 24, 3))
        self.assertAlmostEqual(q["verts"][0][0], 1.0, places=6)


class GridBounds(unittest.TestCase):
    def test_corrupt_triangle_is_not_rasterised(self):
        """synthetic_ground / GroundGrid: a 1e31 m vertex box goes to the small `big` list instead of filling the 8 m
        grid (a4023 / a4083: >600 s in that loop). Synthetic data only."""
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        self.assertEqual(N._box_cells((0, 1), (0, 1), 8), (0, 0, 0, 0))
        self.assertIsNone(N._box_cells((0, 1e31), (0, 1), 8))
        self.assertIsNone(N._box_cells((float("nan"), 1), (0, 1), 8))
        part = {"name": "TRN_ROAD_TEST", "verts": [(0.0, 0.0, 0.0), (1e31, 0.0, 0.0), (0.0, 0.0, 1e31)],
                "idx": (0, 1, 2), "subs": [(3, 0, 0, 0)], "subflags": [0x40]}
        t0 = time.monotonic()
        out, missing = N.synthetic_ground([part], [(0.0, 0.0, 0.0), (20.0, 0.0, 0.0)], False, [])
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertGreater(missing, 0)
        g = N.GroundGrid([(0, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 1.0), (0.0, 0.0, 1.0)]),
                          (0, [(0.0, 0.0, 0.0), (1e31, 0.0, 0.0), (0.0, 0.0, 1e31)])])
        self.assertEqual(len(g.big), 1)
        self.assertTrue(any(q[1][0] == 1e31 for _f, q in g.near(0.5, 0.5)))


class FrozenPostSteps(unittest.TestCase):
    def test_zfix_pass_is_runnable_frozen(self):
        """the z-fighting post-pass of every pack build goes through `gsvr-cli --run-converter tools/zfix_pack.py` in the frozen build: it must be on the allow list
        (beta.8 refused it after every nfsu2 build: 'only pack.py, ... can be run')"""
        import builder
        self.assertIn(builder.ZFIX_SCRIPT, runtime.CONVERTERS)
        for sc in (nfsu2.CONVERTER, nfsu2.CAREER_CONVERTER):
            self.assertIn(sc, runtime.CONVERTERS)

    def test_zfix_postpass_validates_gsn1_with_the_gsn1_checker(self):
        """beta.9: a treated NFS pack was checked with the GSV3 validator ('treated pack rejected (bad magic b'GSN1')'); the NFSU2 builder passes
        its own validator, and a pack the check rejects is rolled back to the untreated bytes"""
        import builder
        d = tempfile.mkdtemp(prefix="zfixpp")
        try:
            tools = os.path.join(d, "tools"); os.makedirs(tools)
            for fn, body in (("zfix.py", "#\n"), ("zfix_pack.py", "import sys\nopen(sys.argv[2],'ab').write(b'T')\nprint('treated')\n")):
                with open(os.path.join(tools, fn), "w") as fh:
                    fh.write(body)
            pk = os.path.join(d, "x.gsn")
            with open(pk, "wb") as fh:
                fh.write(b"GSN1" + b"\0" * 40)
            logs = []
            ok = builder.zfix_postpass(pk, tools, sys.executable, False, logs.append, 60, validate=lambda p: 1)
            self.assertTrue(ok, logs)
            self.assertEqual(open(pk, "rb").read()[-1:], b"T")
            self.assertFalse(os.path.exists(pk + ".prezfix"))
            with open(pk, "wb") as fh:
                fh.write(b"GSN1" + b"\0" * 40)
            def bad(p):
                raise RuntimeError("nope")
            self.assertFalse(builder.zfix_postpass(pk, tools, sys.executable, False, logs.append, 60, validate=bad))
            self.assertEqual(open(pk, "rb").read(), b"GSN1" + b"\0" * 40)      # rolled back
            self.assertFalse(os.path.exists(pk + ".prezfix"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Installs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="nfsu2test")
        self.saved = (nfsu2.reg_read, nfsu2.DEFAULT_ROOTS)
        nfsu2.reg_read = lambda *a: None
        nfsu2.DEFAULT_ROOTS = []

    def tearDown(self):
        nfsu2.reg_read, nfsu2.DEFAULT_ROOTS = self.saved
        shutil.rmtree(self.d, ignore_errors=True)

    def test_none(self):
        o = nfsu2.ownership()[nfsu2.MOD]
        self.assertFalse(o["allowed"])
        self.assertEqual(nfsu2.build_index({nfsu2.MOD: o}), {})
        g = nfsu2.game_entry({nfsu2.MOD: o})
        self.assertFalse(g["found"])
        self.assertTrue(g["hint"])

    def test_manual(self):
        root = synth_install(os.path.join(self.d, "NFSU2"))
        own = nfsu2.ownership([root])
        o = own[nfsu2.MOD]
        self.assertTrue(o["allowed"])
        self.assertEqual((o["game_root"], o["source"]), (os.path.normpath(root), "manual-override"))
        idx = nfsu2.build_index(own)[nfsu2.MOD]
        self.assertEqual((idx["cars"], idx["rooms"], idx["tracks"], idx["maps"]), (["test"], [], [], {}))
        g = nfsu2.game_entry(own)
        self.assertEqual((g["id"], g["found"], g["source"], g["setting"]), ("nfsu2", True, "manual", "nfsu2_root"))
        self.assertTrue(all(isinstance(x, dict) and "id" in x for x in games.games_section(own) + [g]))

    def test_case_insensitive_and_rooms_tracks(self):
        root = synth_install(os.path.join(self.d, "nfs"))
        os.rename(os.path.join(root, "SPEED2.EXE"), os.path.join(root, "speed2.exe"))
        os.makedirs(os.path.join(root, "FRONTEND", "PLATFORMS"))
        open(os.path.join(root, "FRONTEND", "PLATFORMS", "Crib01.BIN"), "wb").close()
        os.makedirs(os.path.join(root, "TRACKS", "ROUTESL4RC"))
        open(os.path.join(root, "TRACKS", "STREAML4RC.BUN"), "wb").close()
        open(os.path.join(root, "TRACKS", "ROUTESL4RC", "Paths4301.bin"), "wb").close()
        idx = nfsu2.build_index(nfsu2.ownership([root]))[nfsu2.MOD]
        self.assertEqual((idx["rooms"], idx["tracks"]), (["crib01"], ["c4301"]))

    def test_registry_and_default(self):
        reg = synth_install(os.path.join(self.d, "viaReg"))
        dflt = synth_install(os.path.join(self.d, "EA GAMES", "Need for Speed Underground 2"))
        nfsu2.reg_read = lambda hive, key, val: ('"%s"' % reg) if "WOW6432Node\\EA GAMES" in key and val == "Install Dir" else None
        nfsu2.DEFAULT_ROOTS = [dflt]
        f = nfsu2.find_installs()
        self.assertEqual([x["source"] for x in f], ["registry", "default"])
        self.assertEqual(nfsu2.ownership()[nfsu2.MOD]["source"], "registry")
        nfsu2.reg_read = lambda *a: None
        o = nfsu2.ownership()[nfsu2.MOD]
        self.assertEqual((o["source"], o["game_root"]), ("default", os.path.normpath(dflt)))
        self.assertEqual(nfsu2.game_entry({nfsu2.MOD: o})["source"], "install-folder")

    def test_not_an_install(self):
        root = os.path.join(self.d, "half")
        os.makedirs(os.path.join(root, "GLOBAL"))
        open(os.path.join(root, "GLOBAL", "GLOBALB.BUN"), "wb").close()              # no SPEED2.EXE, no CARS/
        self.assertFalse(nfsu2.ownership([root])[nfsu2.MOD]["allowed"])


class RoomRims(unittest.TestCase):
    """nfs-lobby-polish: the rims of the unused discs DISC02 / DISC03 are not in the room pack (stray collidable strips beside the turntable)"""

    def test_only_disc01_rim_kept(self):
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N

        def disc(name, cx, cy):
            return {"name": name, "verts": [(cx - 3, cy - 3, 0.1), (cx + 3, cy + 3, 0.1)], "idx": [0, 1, 0], "subs": [(3, 0, 0, 0)]}
        # one PLATFORMBASE part, 3 triangles per rim: near DISC01 (0, 5), DISC02 (5, -3), DISC03 (-5, -3); a ring triangle sits 3 m from its centre
        vs, ix = [], []
        for cx, cy in ((0, 5), (5, -3), (-5, -3)):
            b = len(vs)
            vs += [(cx + 3, cy, 0.2), (cx, cy + 3, 0.2), (cx - 3, cy, 0.2)]
            ix += [b, b + 1, b + 2]
        base = {"name": "PLATFORMBASE", "verts": vs, "idx": ix, "subs": [(9, 0, 0, 0)]}
        parts = [disc("DISC01", 0, 5), disc("DISC02", 5, -3), disc("DISC03", -5, -3), base]
        out = N.room_only_disc01_rim(base, parts)
        self.assertEqual(out["idx"], [0, 1, 2])
        self.assertEqual(out["subs"], [(3, 0, 0, 0)])
        wall = {"name": "BACKDROP", "verts": vs, "idx": ix, "subs": [(9, 0, 0, 0)]}
        self.assertIs(N.room_only_disc01_rim(wall, parts), wall)                       # other parts untouched
        self.assertIs(N.room_only_disc01_rim(base, [disc("DISC01", 0, 5), base]), base)  # a room with one disc keeps its base


class Packs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="nfsu2conv")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_specs(self):
        self.assertEqual(nfsu2.parse_spec("nfsu2.car.350z"), ("car", "350z"))
        self.assertEqual(nfsu2.parse_spec("NFSU2.Room.Crib01"), ("room", "crib01"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.track.c4301"), ("track", "c4301"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.tune.350z"), ("tune", "350z"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.tunek.350z"), ("tunek", "350z"))      # nfsu2pack-19: the tune pack with body kits is its own spec; nfsu2.tune.<car> is unchanged
        self.assertEqual(nfsu2.parse_spec("nfsu2.tunep.350z"), ("tunep", "350z"))      # tunek + hoods / lights / widebody: a third spec, tune / tunek unchanged
        for rx in (nfsu2.PACK_FILE, nfsu2.CACHE_FILE):
            self.assertTrue(rx.match("nfsu2-tunep-350z-0123456789abcdef-v-0123456789ab.gsn"))
        self.assertTrue(nfsu2.CACHE_FILE_LOOSE.match("nfsu2-tunep-350z-anything.gsn"))
        self.assertIn("tunep", nfsu2.KIND_BUDGET_GB)
        with self.assertRaises(RuntimeError):
            nfsu2.parse_spec("nfsu2.tunex.350z")
        with self.assertRaises(RuntimeError):
            nfsu2.parse_spec("nfsu2.tune." + "a" * 17)
        self.assertEqual(nfsu2.parse_spec("nfsu2.city.a"), ("city", "a"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.tile.a17"), ("tile", "a17"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.events.all"), ("events", "all"))        # nfsu2-tracks: the event catalogue
        self.assertEqual(nfsu2.parse_spec("nfsu2.career.all"), ("career", "all"))         # lane career: the career pack
        for bad in ("nfsu2.career.x", "nfsu2.career", "nfsu2.city.z", "nfsu2.city.ab", "nfsu2.tile.a", "nfsu2.tile.z1", "nfsu2.tile.a12345", "nfsu2.tile.1a", "nfsu2.events.a4011", "nfsu2.events.x"):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)
        for bad in ("nfsu2", "nfsu2.car", "nfsu2.car.../x", "nfsu2.car.a b", "nfsu2.room.evil", "nfsu2.track.z4301", "nfsu2.track.c43011",
                    "nfsu2.boat.x", "other.car.x", "nfsu2.car." + "a" * 17):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)

    def test_command_lines(self):
        b = nfsu2.PackBuilder(frozen=False, python="py")
        self.assertEqual(b.argv(kind="car", ident="350z", game_root="/g", out="/c/x.tmp"),
                         ["py", "-X", "utf8", "-I", os.path.join(TOOLS, "nfsu2_pack.py"), "build", "car", "350z", "--game-root", "/g", "--out", "/c/x.tmp"])
        bf = nfsu2.PackBuilder(frozen=True, python="gsvr-cli")
        self.assertEqual(bf.argv(kind="room", ident="crib01", game_root="/g", out="o")[:3], ["gsvr-cli", "--run-converter", os.path.join(TOOLS, "nfsu2_pack.py")])
        self.assertTrue(b.version.startswith("v-"))

    def test_validate(self):
        for kind, name in ((1, "car"), (3, "track")):
            p = os.path.join(self.d, name + ".gsn")
            with open(p, "wb") as fh:
                fh.write(tiny_pack(kind))
            self.assertEqual(nfsu2.validate_pack(p), os.path.getsize(p))
        bad = os.path.join(self.d, "bad.gsn")
        for data in (tiny_pack()[:-8], b"GSV3" + tiny_pack()[4:], b"GSN1"):
            with open(bad, "wb") as fh:
                fh.write(data)
            with self.assertRaises(RuntimeError):
                nfsu2.validate_pack(bad)
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        g = N.Geo()
        g.begin(0)
        g.tri(g.vert((0, 0, 0)), g.vert((1, 0, 0)), g.vert((0, 1, 0)))
        g.end()
        with open(bad, "wb") as fh:                      # a car without PHYS
            fh.write(N.encode({"kind": 1, "geo": g, "name": "x"}, "nfsu2.car.x"))
        with self.assertRaises(RuntimeError):
            nfsu2.validate_pack(bad)

    def test_tune_pack_validate_and_inputs(self):
        """kind 4 (tune pack): validate_pack wants TUNE + TMNT (not PHYS); the cache key covers the car geometry + the spoiler / wheel libraries"""
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        g = N.Geo()
        g.begin(N.ROLE_BODY, (0.0, 0.0, 0.0), N.tune_tag(N.TC_SPOILER, 1, 0))
        g.tri(g.vert((0, 0, 0)), g.vert((1, 0, 0)), g.vert((0, 1, 0)))
        g.end()
        rec = struct.pack(N.TUNE_REC, b"X", N.TC_SPOILER, 1, 0, 0, 0, -1, 0, 0, 0, 0, 0.0, 0.0)
        good = os.path.join(self.d, "tune.gsn")
        with open(good, "wb") as fh:
            fh.write(N.encode({"kind": N.KIND_TUNE, "geo": g, "name": "x", "tune": (rec, 1), "tmnt": [0.0] * 8}, "nfsu2.tune.x"))
        self.assertEqual(nfsu2.validate_pack(good), os.path.getsize(good))
        bad = os.path.join(self.d, "tune_bad.gsn")
        with open(bad, "wb") as fh:                      # a tune pack without TUNE / TMNT
            fh.write(N.encode({"kind": N.KIND_TUNE, "geo": g, "name": "x"}, "nfsu2.tune.x"))
        with self.assertRaises(RuntimeError):
            nfsu2.validate_pack(bad)
        root = synth_install(os.path.join(self.d, "NFSU2t"), car="350Z")
        os.makedirs(os.path.join(root, "CARS", "SPOILER")); os.makedirs(os.path.join(root, "CARS", "WHEELS"))
        for rel in (("SPOILER", "GEOMETRY.BIN"), ("WHEELS", "GEOMETRY_BBS.BIN"), ("WHEELS", "GEOMETRY_OZ.BIN"), ("WHEELS", "TEXTURES_BBS.BIN")):
            with open(os.path.join(root, "CARS", *rel), "wb") as fh:
                fh.write(b"x")
        files = [f for f, _s, _m in nfsu2.input_files(root, "tune", "350z")]
        self.assertEqual(files[0], "CARS/350Z/GEOMETRY.BIN")
        for want in ("GLOBAL/GLOBALB.BUN", "CARS/SPOILER/GEOMETRY.BIN", "CARS/WHEELS/GEOMETRY_BBS.BIN", "CARS/WHEELS/GEOMETRY_OZ.BIN"):
            self.assertIn(want, files)
        self.assertNotIn("CARS/WHEELS/TEXTURES_BBS.BIN", files)
        with self.assertRaises(RuntimeError):
            nfsu2.input_files(root, "tune", "nocar")
        self.assertEqual(sorted(f for f, _s, _m in nfsu2.input_files(root, "tunep", "350z")), sorted(f for f, _s, _m in nfsu2.input_files(root, "tunek", "350z")))
        with self.assertRaises(RuntimeError):
            nfsu2.input_files(root, "tunep", "nocar")

    def test_tunep_records_decode(self):
        """cats 5..9 (hood / headlight / taillight / widebody / base) are validated like cat 4: mesh refs, glass word at +40, shop category byte 27"""
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        self.assertEqual((N.TC_HOOD, N.TC_HEAD, N.TC_TAIL, N.TC_WIDE, N.TC_BASE), (5, 6, 7, 8, 9))
        g = N.Geo()
        for t in range(2):
            g.begin(N.ROLE_BODY, (0.0, 0.0, 0.0), t)
            g.tri(g.vert((0, 0, 0)), g.vert((1, 0, 0)), g.vert((0, 1, 0)))
            g.end()

        def pack(cat, fl, inch, ma, glass):
            rec = bytearray(struct.pack(N.TUNE_REC, b"X", cat, 1, fl, inch, ma, -1, 0, 0, 0, 0, 0.0, 0.0))
            struct.pack_into("<i", rec, 40, glass)
            return N.encode({"kind": N.KIND_TUNE, "geo": g, "name": "x", "tune": (bytes(rec), 1), "tmnt": [0.0] * 8}, "nfsu2.tunep.x")
        for cat in (5, 6, 7, 8, 9):
            N.decode(pack(cat, 0, 11, 0, 1))
            N.decode(pack(cat, 0, 11, 1, -1))
        N.decode(pack(N.TC_HOOD, 1, 11, -1, -1))                   # an empty STOCK record
        for bad in (pack(10, 0, 11, 0, -1), pack(5, 0, 11, 2, -1), pack(5, 0, 11, 0, 2), pack(7, 0, 11, 0, -2), pack(5, 0, 0, 0, -1), pack(5, 0, 11, -1, -1)):
            with self.assertRaises(ValueError):
                N.decode(bad)

    def test_validate_city_index(self):
        """GSC1 (nfsu2_city.encode of a synthetic 3 x 3 street grid) passes validate_pack; truncation / bad counts are rejected; input_files covers every Paths file"""
        sys.path.insert(0, TOOLS)
        import nfsu2_city as C
        g = C.Graph(8.0)
        for i in range(3):
            g.add_polyline([(100.0 * j, 100.0 * i) for j in range(3)]); g.add_polyline([(100.0 * i, 100.0 * j) for j in range(3)])
        tiles = C.plan_tiles(g, 400.0, 20.0)
        plan = {"region": "A", "graph": g, "tiles": tiles, "routes": [[0, 1, 2, 3]], "origin": (100.0, 100.0, 0.0), "z": {}, "sections": {}, "tile": 400.0, "margin": 20.0}
        data = C.encode(plan)
        p = os.path.join(self.d, "city.gsc")
        with open(p, "wb") as fh:
            fh.write(data)
        self.assertEqual(nfsu2.validate_pack(p), len(data))
        for bad in (data[:-8], data[:40], data[:4] + b"\x07\0\0\0" + data[8:]):
            with open(p, "wb") as fh:
                fh.write(bad)
            with self.assertRaises(RuntimeError):
                nfsu2.validate_pack(p)
        root = synth_install(os.path.join(self.d, "NFSU2"))
        os.makedirs(os.path.join(root, "TRACKS", "ROUTESL4RA"))
        for n in ("Paths4011.bin", "Paths4012.bin"):
            open(os.path.join(root, "TRACKS", "ROUTESL4RA", n), "wb").write(b"x")
        with self.assertRaises(RuntimeError):                       # no STREAML4RA.BUN -> clear error
            nfsu2.input_files(root, "city", "a")
        open(os.path.join(root, "TRACKS", "STREAML4RA.BUN"), "wb").write(b"y")
        rels = [r for r, _s, _m in nfsu2.input_files(root, "tile", "a3")]
        self.assertIn("TRACKS/ROUTESL4RA/Paths4011.bin", rels)
        self.assertIn("TRACKS/ROUTESL4RA/Paths4012.bin", rels)

    def test_events_catalogue(self):
        """nfsu2-tracks: the event catalogue spec - JSON validation (good / not JSON / no events / malformed entry), cache inputs (catalog + every route +
        start markers + barrier tables) and the index lists every event route of the install (TRACKS first)"""
        p = os.path.join(self.d, "events.gsn")
        good = json.dumps({"v": 1, "events": [{"id": "a4011", "kind": "circuit", "name": "x", "ok": 1}]}).encode()
        with open(p, "wb") as fh:
            fh.write(good)
        self.assertEqual(nfsu2.validate_pack(p), len(good))
        for bad in (b"{not json", json.dumps({"v": 1, "events": []}).encode(), json.dumps({"v": 1, "events": [{"id": "a"}]}).encode()):
            with open(p, "wb") as fh:
                fh.write(bad)
            with self.assertRaises(RuntimeError):
                nfsu2.validate_pack(p)
        root = synth_install(os.path.join(self.d, "NFSE"))
        os.makedirs(os.path.join(root, "TRACKS", "ROUTESL4RA")); os.makedirs(os.path.join(root, "TRACKS", "ROUTESL4RC"))
        for d, n in (("ROUTESL4RA", "Paths4101.bin"), ("ROUTESL4RA", "Paths4011.bin"), ("ROUTESL4RA", "TrackPosMarkersAll.bin"), ("ROUTESL4RA", "RoutesAll.bin"),
                     ("ROUTESL4RC", "Paths4301.bin"), ("ROUTESL4RA", "PathsFreeRoam.bin")):
            open(os.path.join(root, "TRACKS", d, n), "wb").write(b"x")
        for n in ("STREAML4RA.BUN", "STREAML4RC.BUN", "L4RA.BUN"):
            open(os.path.join(root, "TRACKS", n), "wb").write(b"y")
        rels = [r for r, _s, _m in nfsu2.input_files(root, "events", "all")]
        for want in ("GLOBAL/GLOBALB.BUN", "TRACKS/ROUTESL4RA/Paths4101.bin", "TRACKS/ROUTESL4RA/TrackPosMarkersAll.bin", "TRACKS/ROUTESL4RC/Paths4301.bin", "TRACKS/L4RA.BUN"):
            self.assertIn(want, rels)
        self.assertNotIn("TRACKS/ROUTESL4RA/RoutesAll.bin", rels)
        self.assertEqual(nfsu2.tracks_in(root), ["c4301", "a4011", "a4101"])

    def test_track_ids_events_catalogue(self):
        """nfsu2-tracks: the pre-build queue = the route ids of the cached event catalogue (nfsu2.events.all), in catalogue order; without
        a catalogue of this converter version the index / install route list is used"""
        entry = {"game_root": "/g", "tracks": ["c4301", "a4011", "a4101"]}
        self.assertEqual(nfsu2.track_ids(entry), ["c4301", "a4011", "a4101"])
        cache = os.path.join(self.d, "cache")
        os.makedirs(cache)
        cat = {"v": 1, "events": [{"id": "a4101", "ok": 1}, {"id": "c4301", "ok": 0}, {"id": "", "ok": 0},
                                  {"id": "a4011", "ok": 1, "kind": "circuit"}]}
        v = "v-0123456789ab"
        good = os.path.join(cache, "nfsu2-events-all-0123456789abcdef-%s.gsn" % v)
        with open(good, "w") as fh:
            fh.write(json.dumps(cat))
        self.assertEqual(nfsu2.track_ids(entry, cache, v), ["a4101", "c4301", "a4011"])
        self.assertEqual(nfsu2.track_ids(entry, cache, "v-ffffffffffff"), ["c4301", "a4011", "a4101"])      # other converter version: ignore it
        with open(good, "w") as fh:
            fh.write("{broken")                                                                       # a broken catalogue never breaks the queue
        self.assertEqual(nfsu2.track_ids(entry, cache, v), ["c4301", "a4011", "a4101"])

    def test_career_pack(self):
        """lane career: validation of the career pack JSON (good / not JSON / too short / malformed event), cache input = GLOBALB only, converter script routing."""
        p = os.path.join(self.d, "career.gsn")
        ev = [{"n": "E%d" % i, "k": 0, "c": 3, "s": 1, "p": 100, "r": [4000 + i]} for i in range(100)]
        good = {"career": 1, "v": 1, "ev": ev, "cats": [{}] * 50, "packs": [{}] * 30, "tg": [[0] * 4] * 6, "close": [-1] * 6, "shops": [{}] * 10}
        raw = json.dumps(good, separators=(",", ":")).encode()
        self.assertTrue(raw.startswith(b'{"career":1,'))
        open(p, "wb").write(raw)
        self.assertEqual(nfsu2.validate_pack(p), len(raw))
        for bad in (b'{"career":1,{', json.dumps(dict(good, ev=ev[:5])).replace('{"', '{"career":1,"x":0,"', 1).encode(),
                    json.dumps(dict(good, ev=[{"n": "x"}] * 100), separators=(",", ":")).encode()):
            open(p, "wb").write(bad)
            with self.assertRaises(RuntimeError, msg=bad[:40]):
                nfsu2.validate_pack(p)
        root = os.path.join(self.d, "inst")
        synth_install(root)
        self.assertEqual({r for r, _s, _m in nfsu2.input_files(root, "career", "all")}, {"GLOBAL/GLOBALB.BUN"})
        self.assertEqual(nfsu2.CAREER_CONVERTER, "nfsu2_career.py")
        self.assertIn(nfsu2.CAREER_CONVERTER, runtime.CONVERTERS)

    def test_real_converter_synthetic_install(self):
        """the vendored converter itself on generated files: a valid car pack with PHYS from the synthetic record"""
        root = synth_install(os.path.join(self.d, "NFSU2"))
        b = nfsu2.PackBuilder(frozen=False, python=sys.executable)
        r = b.build(os.path.join(self.d, "cache"), "nfsu2.car.test", root, log=NOLOG)
        self.assertFalse(r["cached"])
        self.assertEqual(nfsu2.validate_pack(r["path"]), r["size"])
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        s = N.summary(nfsu2.open(r["path"], "rb").read())
        self.assertEqual(s["kind"], 1)
        self.assertIn(N.ROLE_BODY, s["mesh_roles"])
        self.assertIn(N.ROLE_WHEEL, s["mesh_roles"])
        self.assertAlmostEqual(s["phys"][N.P_MASS], 1450.0, places=2)
        self.assertEqual(s["phys"][N.P_NGEAR], 6)
        self.assertTrue(b.build(os.path.join(self.d, "cache"), "nfsu2.car.test", root, log=NOLOG)["cached"])
        with self.assertRaises(RuntimeError):            # not in this install: refused before the converter
            b.build(os.path.join(self.d, "cache"), "nfsu2.car.rx7", root, log=NOLOG)

    def test_mphy_negotiation(self):
        """nfsu2pack-16: the MPHY section only for a request that negotiated it (mphy=1); every other request builds the old pack with the old cache key"""
        root = synth_install(os.path.join(self.d, "NFSU2"))
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack())
        conv = os.path.join(self.d, "fake.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                     % (os.path.join(self.d, "argv.log"), src))
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")
        old = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
        nfsu2.REQUEST.update({"mphy": True})
        try:
            new = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
            nfsu2.REQUEST.update({"mphy": 2})
            v2 = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
        finally:
            nfsu2.REQUEST.clear()
        self.assertNotEqual(old["key"], new["key"])
        self.assertTrue(new["key"].endswith("-m") and not old["key"].endswith("-m"))
        lines = open(os.path.join(self.d, "argv.log")).read().splitlines()
        self.assertEqual(len(lines), 1)  # plain build only; derivations read encrypted parents in memory
        self.assertTrue(v2["key"].endswith("-m2"))
        self.assertNotEqual(v2["key"], new["key"])
        self.assertNotIn("mphy-add", lines[0])
        for result in (old, new, v2):
            self.assertEqual(nfsu2.validate_pack(result["path"]), result["size"])
        for version, expected in ((1, new), (2, v2)):
            nfsu2.REQUEST.update({"mphy": version})
            try:
                hit = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
                self.assertTrue(hit["cached"])
                self.assertEqual(hit["path"], expected["path"])
            finally:
                nfsu2.REQUEST.clear()
        self.assertEqual(len(open(os.path.join(self.d, "argv.log")).read().splitlines()), 1)
        self.assertTrue(b.build(cache, "nfsu2.car.test", root, log=NOLOG)["cached"])        # the old request is still its own (cached) pack
        self.assertEqual(old["path"], b.build(cache, "nfsu2.car.test", root, log=NOLOG)["path"])

    def test_feng_spec(self):
        """beta.25: nfsu2.feng.all = the original menu pack (FGUI, tools/nfsu2_ui_pack.py); every other id is refused; its sources are bundled"""
        self.assertEqual(nfsu2.parse_spec("nfsu2.feng.all"), ("feng", "all"))
        with self.assertRaises(RuntimeError):
            nfsu2.parse_spec("nfsu2.feng.main")
        tf = toolfiles.tool_files(TOOLS)
        for rel in nfsu2.FENG_SOURCES:
            if rel.startswith("../"):
                self.assertTrue(os.path.isfile(os.path.join(TOOLS, rel)), rel)
                spec = open(os.path.join(os.path.dirname(os.path.abspath(nfsu2.__file__)), "packaging", "gsvr.spec"), encoding="utf-8").read()
                self.assertIn('"common", "ui", "feng_ui.py"), "common/ui")', spec)
            else:
                self.assertIn(rel, tf)
        root = synth_install(os.path.join(self.d, "NFSU2"))
        b = nfsu2.PackBuilder(converter=os.path.join(TOOLS, nfsu2.CONVERTER), frozen=False, python=sys.executable)
        with self.assertRaises(RuntimeError):                    # an install without the front-end files: a clean error, the world keeps its own menus
            b.build(os.path.join(self.d, "cache"), "nfsu2.feng.all", root, log=NOLOG)

    def test_vphy_vehicle_profile(self):
        """beta.25: vphy=1 = the plain car pack + a VPHY section (26 floats, evidenced brakes) under its own -vp1 cache key; the plain,
        mphy=1 and mphy=2 answers (path, key, bytes) are the same before and after a vphy=1 request; an unsupported SPEED2.EXE = no section"""
        sys.path.insert(0, TOOLS)
        import nfsu2_vphy
        root = synth_install(os.path.join(self.d, "NFSU2"))
        bun = os.path.join(root, "GLOBAL", "GLOBALB.BUN")
        raw = bytearray(open(bun, "rb").read())
        at = raw.index(b"TEST")
        rec = raw[at:at + 2192]                                   # make the synthetic record pass the native checks (wheel indices, tyres, gearboxes, brakes)
        for i in range(4):
            struct.pack_into("<I", rec, 0x138 + 0x30 * i, i)
            struct.pack_into("<2f", rec, 0x130 + 0x30 * i, 0.33, 0.22)
        for off in (0x1E0, 0x200, 0x650, 0x670):
            struct.pack_into("<5f", rec, off, 10, 1, 1, 1.5, 1.25)
        for off in (0x2C0, 0x460, 0x4A0, 0x4E0):
            struct.pack_into("<6f", rec, off, 0.8, 400, 3.54, 4, 0.5, 0.04)
            struct.pack_into("<I", rec, off + 0x18, 6)
            struct.pack_into("<9f", rec, off + 0x1C, 2, -3.79, 0, 3.79, 2.32, 1.62, 1.27, 1.05, 0.92)
        struct.pack_into("<3f", rec, 0x384, 0.5, 0.4, 0.25)
        struct.pack_into("<3f", rec, 0x6C0, 0.7, 0.6, 0.3)
        raw[at:at + 2192] = rec
        open(bun, "wb").write(raw)
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack())
        conv = os.path.join(self.d, "fake.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nshutil.copyfile(%r, sys.argv[-1])\n" % src)
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")

        def ask(flag):
            nfsu2.REQUEST.clear()
            if flag:
                nfsu2.REQUEST.update({"vphy": True} if flag == "v" else {"mphy": flag})
            try:
                r = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
            finally:
                nfsu2.REQUEST.clear()
            return r["key"], r["path"], open(r["path"], "rb").read()
        before = [ask(f) for f in (False, True, 2)]
        k3, p3, unsupported = ask("v")                              # placeholder SPEED2.EXE: not the evidenced build -> the plain bytes under the -vp1 key
        self.assertTrue(k3.endswith("-vp1") and "-m" not in k3[-6:-4])
        self.assertEqual(unsupported, before[0][2])
        os.remove(p3)
        exe = open(os.path.join(root, "SPEED2.EXE"), "rb").read()
        tool = nfsu2._load_tool("nfsu2_vphy.py", "nfsu2_vphy")      # the builder executes the same file; its constant is patched through the file-level default below
        self.assertEqual(tool.EXECUTABLE_SHA256, nfsu2_vphy.EXECUTABLE_SHA256)
        real = nfsu2._load_tool

        def patched(script, name):
            m = real(script, name)
            if name == "nfsu2_vphy":
                m.EXECUTABLE_SHA256 = hashlib.sha256(exe).hexdigest()
            return m
        nfsu2._load_tool = patched
        try:
            k3, p3, got = ask("v")
        finally:
            nfsu2._load_tool = real
        self.assertTrue(k3.endswith("-vp1") and "-m" not in k3[-6:-4])
        self.assertEqual(nfsu2.validate_pack(p3), len(got))
        prof = nfsu2_vphy.read_profile(got)
        self.assertEqual(len(prof), 26)
        self.assertEqual(prof[:3], [1.0, 2.0, 0.0])                 # version 1, flags 2 = brakes only
        self.assertGreater(prof[3], 0)
        self.assertEqual(prof[6:], [0.0] * 20)                      # no tyre / aero / damage group
        self.assertNotIn(b"MPHY", got[:32 + 16 * 64])
        plain = before[0][2]
        self.assertEqual(len(got), len(plain) + 16 + 104)
        n = struct.unpack_from("<i", plain, 12)[0]
        self.assertEqual(got[32 + 16 * (n + 1):len(plain) + 16], plain[32 + 16 * n:])     # every section byte of the plain pack is unchanged
        self.assertIsNone(nfsu2_vphy.read_profile(plain))
        nfsu2.REQUEST.update({"mphy": 2, "vphy": True})             # both tokens: their own key (the placeholder executable gives neither section here)
        try:
            both = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
        finally:
            nfsu2.REQUEST.clear()
        self.assertTrue(both["key"].endswith("-m2-vp1"))
        self.assertEqual(nfsu2.cache_file_parts(os.path.basename(p3)), ("car", "test", b.version))      # the prune sees a current-version car pack ...
        self.assertEqual(nfsu2.cache_file_parts(os.path.basename(both["path"])), ("car", "test", b.version))
        b.prune(cache, before[0][1], log=NOLOG)                     # ... so a prune started by ANOTHER build keeps it (it was dropped before the download)
        self.assertTrue(os.path.isfile(p3) and os.path.isfile(both["path"]))
        self.assertEqual(nfsu2.cache_file_parts("nfsu2-feng-all-0123456789abcdef-" + b.version + ".gsn"), ("feng", "all", b.version))
        self.assertIn("feng", nfsu2.ALWAYS_PINNED_KINDS)
        self.assertEqual([ask(f) for f in (False, True, 2)], before)   # old requests: same key, same file, same bytes after the vphy=1 build
        self.assertEqual([r for r, _s, _m in nfsu2.input_files(root, "car", "test")].count("SPEED2.EXE"), 0)
        self.assertEqual([r for r, _s, _m in nfsu2.input_files(root, "car", "test", True)].count("SPEED2.EXE"), 1)
        self.assertEqual([r for r, _s, _m in nfsu2.input_files(root, "tune", "test", True)].count("SPEED2.EXE"), 0)

    def test_cache_and_prune(self):
        root = synth_install(os.path.join(self.d, "NFSU2"))
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack())
        conv = os.path.join(self.d, "fake.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                     % (os.path.join(self.d, "argv.log"), src))
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")
        r0 = b.build(cache, "nfsu2.car.test", root, log=NOLOG)
        self.assertIn("nfsu2-car-test-", r0["key"])
        self.assertEqual(b.cache_path(cache, "nfsu2.car.test", root), r0["path"])     # nfsu2-tracks: the skip-cached stat check uses build()'s key
        self.assertTrue(b.build(cache, "nfsu2.car.test", root, log=NOLOG)["cached"])
        self.assertEqual(len(open(os.path.join(self.d, "argv.log")).read().splitlines()), 1)
        old_budget = nfsu2.KIND_BUDGET_GB
        try:
            for i in range(4):
                os.makedirs(os.path.join(root, "CARS", "C%d" % i))
                open(os.path.join(root, "CARS", "C%d" % i, "GEOMETRY.BIN"), "wb").close()
                r = b.build(cache, "nfsu2.car.c%d" % i, root, log=NOLOG)
                os.utime(r["path"], (1000 + i, 1000 + i))
            # The disk budget includes authenticated metadata/envelope overhead.
            largest = max(os.path.getsize(os.path.join(cache, name)) for name in os.listdir(cache) if name.endswith('.gsn'))
            nfsu2.KIND_BUDGET_GB = dict(old_budget, car=2.5 * largest / 1024 ** 3)
            b.prune(cache, "")
        finally:
            nfsu2.KIND_BUDGET_GB = old_budget
        left = [f for f in os.listdir(cache) if f.endswith(".gsn")]
        self.assertEqual(len(left), 2)                  # the size budget, not a pack count: the oldest go

    def test_tile_prebuild_order(self):
        """nfsu2.TilePrebuild plan: GSC1 TILE records -> nfsu2.tile.<region><id>, nearest the city origin first (lower id on a tie),
        capped by max_tiles; a non-GSC1 / TILE-less / truncated index is refused."""
        data = gsc1([(7, -10, -10, 0, 0), (3, 0, 0, 10, 10), (5, 100, 100, 110, 110)])
        self.assertEqual(nfsu2.tile_prebuild_order(data, "a"), ["nfsu2.tile.a3", "nfsu2.tile.a7", "nfsu2.tile.a5"])
        self.assertEqual(nfsu2.tile_prebuild_order(data, "r", 2), ["nfsu2.tile.r3", "nfsu2.tile.r7"])
        self.assertEqual(nfsu2.tile_prebuild_order(data, "a", 0), ["nfsu2.tile.a3", "nfsu2.tile.a7", "nfsu2.tile.a5"])
        for bad in (b"", b"NOPE" + data[4:], data[:4] + b"\x02\0\0\0" + data[8:],
                    struct.pack("<4s7i", b"GSC1", 1, 10, 1, 32, 0, 0, 0) + struct.pack("<4s3i", b"NAME", 48, 4, 4) + b"x\0\0\0",
                    data[:-3]):
            with self.assertRaises(RuntimeError, msg=bad[:24]):
                nfsu2.tile_prebuild_order(bad, "a")

    def test_tile_prebuild_steps(self):
        """TilePrebuild: off until start, one city-index plan (nfsu2.city.a) then one tile per step, cache hits count as done,
        a 4th different failure drops the queue, no NFSU2 index = idle; status is the public status.json object."""
        d = tempfile.mkdtemp(prefix="nfstilepre")
        try:
            city = os.path.join(d, "city.gsc")
            with open(city, "wb") as fh:
                fh.write(gsc1([(0, -10, -10, 0, 0), (1, 0, 0, 10, 10), (2, 100, 100, 110, 110),
                               (3, 200, 200, 210, 210), (4, 300, 300, 310, 310), (5, 400, 400, 410, 410)]))
            state = types.SimpleNamespace(lock=threading.Lock(), index={"nfsu2": {"game_root": d}}, args=types.SimpleNamespace(cache_dir=d))

            class FakeBuilder:
                def __init__(self, city_path=None, fail=False):
                    self.calls, self.city_path, self.fail = [], city_path, fail

                def build(self, cache_dir, spec, root, log=print):
                    self.calls.append(spec)
                    if spec.startswith("nfsu2.city."):
                        return {"path": self.city_path, "size": 1, "seconds": 0.0, "cached": False}
                    if self.fail:
                        raise RuntimeError("synthetic tile failure")
                    return {"path": self.city_path, "size": 7, "seconds": 0.0, "cached": True}

            p = nfsu2.TilePrebuild(max_tiles=2)
            self.assertFalse(p.active())
            self.assertFalse(p.step(state, FakeBuilder(city), log=NOLOG))          # not started
            p.start()
            self.assertTrue(p.active())
            b = FakeBuilder(city)
            self.assertTrue(p.step(state, b, log=NOLOG))                          # builds the index + plans
            self.assertEqual(b.calls, ["nfsu2.city.a"])
            self.assertEqual((p.total, p.done, len(p.queue)), (2, 0, 2))
            self.assertEqual(p.status()["planned"], True)
            self.assertTrue(p.step(state, b, log=NOLOG))
            self.assertTrue(p.step(state, b, log=NOLOG))
            self.assertEqual((p.done, len(p.queue), p.active()), (2, 0, False))
            self.assertEqual(b.calls[1:], ["nfsu2.tile.a0", "nfsu2.tile.a1"])
            self.assertEqual(p.status()["current"], "")

            pf = nfsu2.TilePrebuild(max_tiles=6)
            pf.start()
            bf = FakeBuilder(city, fail=True)
            pf.step(state, bf, log=NOLOG)                                          # plan
            for _ in range(pf.total + 2):
                pf.step(state, bf, log=NOLOG)
            # 2026-12-02: a failed tile is skipped cleanly (asked ONCE per plan, never retried) and the queue goes on; only 2 x TILE_MAX_STREAK DIFFERENT failures in a row drop it
            self.assertEqual((pf.failed, pf.queue, len(set(pf.bad))), (pf.total, [], pf.total))
            self.assertEqual(len(bf.calls), 1 + pf.total)                           # the city index + every tile once
            self.assertFalse(pf.active())

            pn = nfsu2.TilePrebuild()
            pn.start()
            self.assertFalse(pn.step(types.SimpleNamespace(lock=threading.Lock(), index={}, args=state.args), FakeBuilder(city), log=NOLOG))
            self.assertFalse(pn.active())
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_catlas_negotiation(self):
        """shared city atlas (docs/nfsu2_city_atlas.md): nfsu2.catlas.<r> is a new spec kind; a tile built with the negotiated token catlas=1 gets
        --catlas and its own -ca<REV> cache key; every request WITHOUT the token (the old worlds) keeps argv, key, file and bytes exactly as before."""
        self.assertEqual(nfsu2.parse_spec("nfsu2.catlas.a"), ("catlas", "a"))
        for bad in ("nfsu2.catlas.z", "nfsu2.catlas.ab", "nfsu2.catlas.", "nfsu2.catlas.a1"):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        self.assertEqual(nfsu2.CATLAS_REV, N.CITY_ATLAS_REV)                       # the key suffix and the converter's layout revision move together
        m = nfsu2.CACHE_FILE.match("nfsu2-catlas-a-0123456789abcdef-v-0123456789ab-ca1.gsn")
        self.assertEqual((m.group(1), m.group(2), m.group(3)), ("catlas", "a", "v-0123456789ab"))
        m = nfsu2.CACHE_FILE.match("nfsu2-tile-a17-0123456789abcdef-v-0123456789ab-ca1.gsn")
        self.assertEqual((m.group(1), m.group(2), m.group(3)), ("tile", "a17", "v-0123456789ab"))
        self.assertIsNotNone(nfsu2.CACHE_FILE.match("nfsu2-tile-a17-0123456789abcdef-v-0123456789ab.gsn"))
        self.assertIsNotNone(nfsu2.CACHE_FILE_LOOSE.match("nfsu2-catlas-a-0123456789abcdef-v-0123456789ab-ca1.gsn"))
        root = os.path.join(self.d, "NFSU2")
        os.makedirs(os.path.join(root, "TRACKS"))
        for f in ("STREAML4RA.BUN", "L4RA.BUN", "LOC4DYNTEX.BIN"):
            with open(os.path.join(root, "TRACKS", f), "wb") as fh:
                fh.write(b"x" * 16)
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack(3))
        log = os.path.join(self.d, "argv.log")
        conv = os.path.join(self.d, "fake.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[sys.argv.index('--out') + 1])\n" % (log, src))
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")

        def ask(spec, flags=None):
            nfsu2.REQUEST.clear()
            nfsu2.REQUEST.update(flags or {})
            try:
                r = b.build(cache, spec, root, log=NOLOG)
            finally:
                nfsu2.REQUEST.clear()
            return r["key"], r["path"], open(r["path"], "rb").read()
        k0, p0, d0 = ask("nfsu2.tile.a17")
        self.assertFalse(k0.endswith("-ca1"))
        k1, p1, d1 = ask("nfsu2.tile.a17", {"catlas": True})
        self.assertTrue(k1.endswith("-ca1") and k1 == k0 + "-ca1" and p1 != p0)
        ka, pa, _da = ask("nfsu2.catlas.a")
        self.assertTrue(ka.endswith("-ca1"))
        ka2, _p, _d = ask("nfsu2.catlas.a", {"catlas": True})                          # the token does nothing to the atlas pack itself
        self.assertEqual(ka2, ka)
        argvs = open(log).read().splitlines()
        self.assertEqual(len(argvs), 3)                                                # plain tile, catlas tile, atlas: three builds
        self.assertNotIn("--catlas", argvs[0]); self.assertIn("--catlas", argvs[1]); self.assertNotIn("--catlas", argvs[2])
        self.assertTrue(argvs[2].startswith("build catlas a ") or " build catlas a " in " " + argvs[2])
        self.assertEqual(ask("nfsu2.tile.a17"), (k0, p0, d0))                          # the old request: same key, same file, same bytes, no rebuild
        self.assertEqual(len(open(log).read().splitlines()), 3)

    def test_wallclip_and_sector_negotiation(self):
        """nfsu2-city-fullload: wc=1 (deck-clipped walls) is an additive token for city tiles (--wallclip, -wc<REV> key); nfsu2.sector.<r><n> is a new spec kind (always
        shared atlas + clipped walls). Every request WITHOUT the token keeps argv, key, file and bytes exactly as before (Bestandsschutz)."""
        self.assertEqual(nfsu2.parse_spec("nfsu2.sector.a7"), ("sector", "a7"))
        for bad in ("nfsu2.sector.z1", "nfsu2.sector.a", "nfsu2.sector.a123", "nfsu2.sector."):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        self.assertEqual(nfsu2.WALLCLIP_REV, N.WALLCLIP_REV)
        m = nfsu2.CACHE_FILE.match("nfsu2-sector-a7-0123456789abcdef-v-0123456789ab-ca1-wc1.gsn")
        self.assertEqual((m.group(1), m.group(2), m.group(3)), ("sector", "a7", "v-0123456789ab"))
        m = nfsu2.CACHE_FILE.match("nfsu2-tile-a17-0123456789abcdef-v-0123456789ab-ca1-wc1.gsn")
        self.assertEqual((m.group(1), m.group(2)), ("tile", "a17"))
        self.assertIsNotNone(nfsu2.CACHE_FILE.match("nfsu2-tile-a17-0123456789abcdef-v-0123456789ab.gsn"))
        root = os.path.join(self.d, "NFSU2")
        os.makedirs(os.path.join(root, "TRACKS"))
        for f in ("STREAML4RA.BUN", "L4RA.BUN", "LOC4DYNTEX.BIN"):
            with open(os.path.join(root, "TRACKS", f), "wb") as fh:
                fh.write(b"x" * 16)
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack(3))
        log = os.path.join(self.d, "argv2.log")
        conv = os.path.join(self.d, "fake2.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[sys.argv.index('--out') + 1])\n" % (log, src))
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache2")

        def ask(spec, flags=None):
            nfsu2.REQUEST.clear()
            nfsu2.REQUEST.update(flags or {})
            try:
                r = b.build(cache, spec, root, log=NOLOG)
            finally:
                nfsu2.REQUEST.clear()
            return r["key"], r["path"], open(r["path"], "rb").read()
        k0, p0, d0 = ask("nfsu2.tile.a17")
        k1, p1, _d1 = ask("nfsu2.tile.a17", {"wc": True})
        self.assertTrue(k1.endswith("-wc2") and k1 == k0 + "-wc2" and p1 != p0)
        k2, _p2, _d2 = ask("nfsu2.tile.a17", {"wc": True, "catlas": True})
        self.assertTrue(k2.endswith("-ca1-wc2"))
        ks, _ps, _ds = ask("nfsu2.sector.a7")
        self.assertTrue(ks.endswith("-ca1-wc2"))
        argvs = open(log).read().splitlines()
        self.assertEqual(len(argvs), 4)
        self.assertNotIn("--wallclip", argvs[0]); self.assertIn("--wallclip", argvs[1]); self.assertIn("--wallclip", argvs[2])
        self.assertTrue(" build sector a7 " in " " + argvs[3] and "--wallclip" not in argvs[3])      # the sector spec forces it inside the converter
        self.assertEqual(ask("nfsu2.tile.a17"), (k0, p0, d0))                          # the old request: same key, same file, same bytes, no rebuild
        self.assertEqual(len(open(log).read().splitlines()), 4)

    def test_tile_prebuild_catlas_variant(self):
        """TilePrebuild: plain tiles until a live request negotiated catlas=1; then the shared atlas is built ONCE first (alone), the tiles after it
        carry the REQUEST flag; a failed atlas leaves the tiles plain and is not retried."""
        d = tempfile.mkdtemp(prefix="nfscatlaspre")
        try:
            city = os.path.join(d, "city.gsc")
            with open(city, "wb") as fh:
                fh.write(gsc1([(0, -10, -10, 0, 0), (1, 0, 0, 10, 10), (2, 100, 100, 110, 110)]))
            state = types.SimpleNamespace(lock=threading.Lock(), index={"nfsu2": {"game_root": d}}, args=types.SimpleNamespace(cache_dir=d))

            class FakeBuilder:
                def __init__(self, fail_atlas=False):
                    self.calls, self.fail_atlas, self.pinned = [], fail_atlas, []

                def pin(self, specs):
                    self.pinned += list(specs)

                def build(self, cache_dir, spec, root, log=print):
                    self.calls.append((spec, bool(nfsu2.REQUEST.get("catlas", False))))
                    if spec.startswith("nfsu2.city."):
                        return {"path": city, "size": 1, "seconds": 0.0, "cached": False}
                    if spec.startswith("nfsu2.catlas.") and self.fail_atlas:
                        raise RuntimeError("synthetic atlas failure")
                    return {"path": city, "size": 7, "seconds": 0.0, "cached": True}

            p = nfsu2.TilePrebuild(max_tiles=2)
            p.start()
            b = FakeBuilder()
            p.step(state, b, log=NOLOG)                                                # plan
            p.step(state, b, log=NOLOG)                                                # plain tile (no live catlas request yet)
            p.catlas = True                                                            # companion.py: a live request carried catlas=1
            for _ in range(4):
                p.step(state, b, log=NOLOG)
            self.assertEqual([c for c in b.calls if not c[0].startswith("nfsu2.sector.")], [("nfsu2.city.a", False), ("nfsu2.tile.a0", False), ("nfsu2.catlas.a", False), ("nfsu2.tile.a1", True)])        # sectors may follow the tiles (nfsu2-city-fullload)
            self.assertIn(("catlas", "a"), b.pinned)
            self.assertEqual(nfsu2.REQUEST.d, {})                                      # the prebuild thread never leaks the flag
            p2 = nfsu2.TilePrebuild(max_tiles=2)
            p2.start(); p2.catlas = True
            b2 = FakeBuilder(fail_atlas=True)
            for _ in range(5):
                p2.step(state, b2, log=NOLOG)
            self.assertEqual([c for c in b2.calls if c[0].startswith("nfsu2.catlas.")], [("nfsu2.catlas.a", False)])          # tried once
            self.assertTrue(all(not f for s_, f in b2.calls if s_.startswith("nfsu2.tile.")))                                  # tiles stay plain
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_tile_prebuild_sectors_after_tiles(self):
        """nfsu2-city-fullload: once the nearest tiles are built and the world negotiated catlas=1, the 11 whole-city sector packs follow (once)."""
        d = tempfile.mkdtemp(prefix="nfssecpre")
        try:
            city = os.path.join(d, "city.gsc")
            with open(city, "wb") as fh:
                fh.write(gsc1([(0, -10, -10, 0, 0), (1, 0, 0, 10, 10)]))
            state = types.SimpleNamespace(lock=threading.Lock(), index={"nfsu2": {"game_root": d}}, args=types.SimpleNamespace(cache_dir=d))

            class FB:
                def __init__(self):
                    self.calls, self.pinned = [], []

                def pin(self, specs):
                    self.pinned += list(specs)

                def build(self, cache_dir, spec, root, log=print):
                    self.calls.append(spec)
                    return {"path": city, "size": 1 if spec.startswith("nfsu2.city.") else 7, "seconds": 0.0, "cached": True}
            p = nfsu2.TilePrebuild(max_tiles=2)
            p.start(); p.catlas = True
            b = FB()
            for _ in range(30):
                p.step(state, b, log=NOLOG)
            sec = [c for c in b.calls if c.startswith("nfsu2.sector.")]
            self.assertEqual(sec, ["nfsu2.sector.a%d" % i for i in range(11)])
            self.assertLess(max(i for i, c in enumerate(b.calls) if c.startswith("nfsu2.tile.")), min(i for i, c in enumerate(b.calls) if c.startswith("nfsu2.sector.")))   # after the tiles
            p2 = nfsu2.TilePrebuild(max_tiles=2); p2.start()                                       # no catlas negotiated: no sectors
            b2 = FB()
            for _ in range(10):
                p2.step(state, b2, log=NOLOG)
            self.assertFalse([c for c in b2.calls if c.startswith("nfsu2.sector.")])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_tile_prebuild_failed_memo(self):
        """a failed tile is remembered per converter version in the cache dir: no retry in this or a later session,
        one log line, the queue continues with the next tile, and a converter update retries it once."""
        d = tempfile.mkdtemp(prefix="nfstilememo")
        try:
            city = os.path.join(d, "city.gsc")
            with open(city, "wb") as fh:
                fh.write(gsc1([(0, -10, -10, 0, 0), (1, 0, 0, 10, 10)]))
            state = types.SimpleNamespace(lock=threading.Lock(), index={"nfsu2": {"game_root": d}}, args=types.SimpleNamespace(cache_dir=d))
            lines = []

            def log(*a):
                lines.append(" ".join(str(x) for x in a))

            class FakeBuilder:
                version = "v-one"

                def __init__(self):
                    self.calls = []

                def build(self, cache_dir, spec, root, log=print):
                    self.calls.append(spec)
                    if spec.startswith("nfsu2.city."):
                        return {"path": city, "size": 1, "seconds": 0.0, "cached": False}
                    if spec == "nfsu2.tile.a0":
                        raise RuntimeError("nfsu2 converter timeout after 600s")
                    return {"path": city, "size": 7, "seconds": 0.0, "cached": True}

            b = FakeBuilder()
            p = nfsu2.TilePrebuild(max_tiles=2)
            p.start()
            p.step(state, b, log=log)                               # plan
            p.step(state, b, log=log)                               # a0 fails -> memo + one line
            self.assertEqual((p.failed, p.done, p.queue), (1, 0, ["nfsu2.tile.a1"]))
            self.assertTrue(p.step(state, b, log=log))              # a1 still runs: the queue is never blocked
            self.assertEqual((p.done, len(p.queue), p.active()), (1, 0, False))
            self.assertEqual(sum("not retried" in x for x in lines), 1)
            memo = os.path.join(d, "nfsu2-prebuild-failed.json")
            self.assertTrue(os.path.isfile(memo))
            self.assertIn("nfsu2.tile.a0", open(memo).read())

            p2 = nfsu2.TilePrebuild(max_tiles=2)                    # same converter version, new session: a0 skipped
            p2.start()
            b2 = FakeBuilder()
            p2.step(state, b2, log=log)
            self.assertEqual(p2.queue, ["nfsu2.tile.a1"])
            self.assertEqual((p2.skipped, p2.total), (1, 2))
            self.assertNotIn("nfsu2.tile.a0", b2.calls)
            self.assertEqual(sum("not retried" in x for x in lines), 1)   # still one line (skipped at plan time)

            b3 = FakeBuilder()
            b3.version = "v-two"                                    # converter update: retried exactly once
            p3 = nfsu2.TilePrebuild(max_tiles=2)
            p3.start()
            p3.step(state, b3, log=log)
            self.assertEqual(p3.queue, ["nfsu2.tile.a0", "nfsu2.tile.a1"])
            self.assertEqual(p3.skipped, 0)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_prune_per_kind_size_budgets(self):
        """own size budget per kind: the tile prebuild never competes with cars or music, and the always-pinned event catalogue
        survives even an old converter version and a one-byte budget."""
        d = tempfile.mkdtemp(prefix="nfsprune")
        mb = 1024 * 1024
        try:
            b = nfsu2.PackBuilder(converter=os.path.join(HERE, "nothing.py"), frozen=False)
            v = b.version

            def touch(name, t, size=mb):
                p = os.path.join(d, name)
                with open(p, "wb") as fh:
                    fh.write(b"x" * size)
                os.utime(p, (t, t))
                return p
            names = {}
            for kind, ident, ext in (("tile", "a%d", ".gsn"), ("car", "c%d", ".gsn"), ("music", "t%d", ".gsm")):
                names[kind] = [touch("nfsu2-%s-%s-0123456789abcdef-%s%s" % (kind, ident % i, v, ext), 100 + i) for i in range(3)]
            events = touch("nfsu2-events-all-0123456789abcdef-v-ffffffffffff.gsn", 9000, 2 * mb)
            old = nfsu2.KIND_BUDGET_GB
            try:
                nfsu2.KIND_BUDGET_GB = dict(old, tile=1.5 * mb / 1024 ** 3, car=1.5 * mb / 1024 ** 3, music=1.5 * mb / 1024 ** 3, events=1e-9)
                b.prune(d, names["car"][2], log=NOLOG)       # the pack just built is protected even when the budget is full
            finally:
                nfsu2.KIND_BUDGET_GB = old
            left = set(os.listdir(d))
            self.assertNotIn(os.path.basename(names["tile"][0]), left)
            self.assertNotIn(os.path.basename(names["car"][0]), left)
            self.assertNotIn(os.path.basename(names["music"][0]), left)
            for kind in ("tile", "car", "music"):
                self.assertIn(os.path.basename(names[kind][2]), left)
            self.assertIn(os.path.basename(events), left)     # never dropped (career data of the world)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_batch_spec_and_box(self):
        self.assertEqual(nfsu2.parse_batch("nfsu2.car.supra,tune.supra,nfsu2.room.crib01,"), ["nfsu2.car.supra", "nfsu2.tune.supra", "nfsu2.room.crib01"])
        self.assertEqual(nfsu2.parse_batch("nfsu2.car.supra,"), ["nfsu2.car.supra"])                 # a trailing comma = a one-item box
        for bad in ("", ",", "nfsu2.car.a,nfsu2.car.a", "nfsu2.car.a,evil.b", "nfsu2.car.a,room.nope", "nfsu2.car.a,../x",
                    ",".join("car.c%d" % i for i in range(nfsu2.BATCH_PARTS + 1))):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_batch(bad)
        h = nfsu2.box_head("pool123456", [10, 20])
        self.assertEqual(h[:4], b"GSB1")
        ver, n, rl = struct.unpack_from("<iii", h, 4)
        self.assertEqual((ver, n, rl % 4, h[16:16 + 10]), (1, 2, 0, b"pool123456"))
        self.assertEqual(struct.unpack_from("<2i", h, 16 + rl), (10, 20))
        self.assertEqual(len(h), 16 + rl + 8)

    def test_build_batch_cache_and_limit(self):
        root = synth_install(os.path.join(self.d, "NFSU2"))
        for c in ("SUPRA", "C1"):
            os.makedirs(os.path.join(root, "CARS", c))
            open(os.path.join(root, "CARS", c, "GEOMETRY.BIN"), "wb").close()
        src = os.path.join(self.d, "p.gsn")
        with open(src, "wb") as fh:
            fh.write(tiny_pack())
        conv = os.path.join(self.d, "fake.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                     % (os.path.join(self.d, "argv.log"), src))
        b = nfsu2.PackBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")
        r = b.build_batch(cache, "nfsu2.car.test,car.supra,car.c1", root, log=NOLOG)
        self.assertEqual(len(r["parts"]), 3)
        self.assertEqual(r["size"], 3 * os.path.getsize(src))
        self.assertFalse(r["cached"])
        r2 = b.build_batch(cache, "nfsu2.car.supra,car.test", root, log=NOLOG)         # parts are the single-pack cache: no converter run, any order / subset
        self.assertTrue(r2["cached"])
        self.assertEqual(len(open(os.path.join(self.d, "argv.log")).read().splitlines()), 3)
        old = nfsu2.BATCH_MAX
        nfsu2.BATCH_MAX = r["size"] - 1
        try:
            r3 = b.build_batch(cache, "nfsu2.car.test,car.supra,car.c1", root, log=NOLOG)       # the box is full at 2 packs: fewer parts, never an error
            self.assertEqual((len(r3["parts"]), r3["specs"]), (2, ["nfsu2.car.test", "nfsu2.car.supra"]))
            nfsu2.BATCH_MAX = 1
            r4 = b.build_batch(cache, "nfsu2.car.test,car.supra", root, log=NOLOG)               # even then the first pack is always in
            self.assertEqual(len(r4["parts"]), 1)
        finally:
            nfsu2.BATCH_MAX = old


class FakeTrackPB:
    """nfsprebuild.TrackPrebuilder builder: records every build, optional gate (a slow converter) and per-track cached result."""
    version = "v-track"

    def __init__(self, cached=()):
        self.calls, self.gate = [], None
        self.cached = set(cached)

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        if self.gate is not None:
            self.gate.wait(5)
            tok = getattr(buildprog._tls, "token", None)
            if tok is not None and tok.is_set():            # what buildprog.run does with a cancelled CancelToken
                raise buildprog.Cancelled()
        return {"size": 4 << 20, "cached": mod.rsplit(".", 1)[-1] in self.cached, "seconds": 0.1, "path": "/x", "key": mod}


class TrackPrebuild(unittest.TestCase):
    """nfsu2-tracks: the synthetic track queue of nfsprebuild.TrackPrebuilder (no converter, no install)."""
    IDS = ["c4301", "a4011", "a4101"]

    def mk(self, cached=(), pause=lambda: None, enabled=True, cached_fn=None):
        entry = {"game_root": "/g", "tracks": list(self.IDS)}
        pb = FakeTrackPB(cached)
        if cached_fn is None:                              # a track in `cached` has a valid cached pack: no converter run
            cached_fn = lambda _pb, _e, ident: 4 << 20 if ident in cached else None
        t = nfsprebuild.TrackPrebuilder("/c", lambda: (entry, pb), pause, log=lambda *_a: None, enabled=enabled, cached=cached_fn)
        return t, pb

    def test_queue_order_and_progress(self):
        t, pb = self.mk()
        self.assertEqual([t.step() for _ in range(3)], ["built"] * 3)
        self.assertEqual(pb.calls, ["nfsu2.track.c4301", "nfsu2.track.a4011", "nfsu2.track.a4101"])
        self.assertEqual(t.step(), "all-ready")
        p = t.public()
        self.assertEqual((p["done"], p["total"], p["current"], p["state"], p["failed"]), (3, 3, None, "ready", 0))
        for k in ("done", "total", "current", "enabled", "state", "paused"):
            self.assertIn(k, p)
        self.assertEqual(len(pb.calls), 3)                 # all-ready: nothing is built again

    def test_pause_on_play_and_resume(self):
        why = {"v": "play"}
        t, pb = self.mk(pause=lambda: why["v"])
        self.assertEqual(t.step(), "paused")
        self.assertEqual(pb.calls, [])
        p = t.public()
        self.assertEqual((p["paused"], p["state"], p["done"], p["total"]), ("play", "paused", 0, 3))
        self.assertEqual(t.step(), "paused")               # play=1 heartbeat: stays paused, nothing starts
        self.assertEqual(pb.calls, [])
        why["v"] = None                                    # play=0: resume with the SAME first track, then the rest in order
        self.assertEqual(t.step(), "built")
        self.assertEqual(t.step(), "built")
        self.assertEqual(t.step(), "built")
        self.assertEqual(pb.calls, ["nfsu2.track.c4301", "nfsu2.track.a4011", "nfsu2.track.a4101"])
        self.assertIsNone(t.public()["paused"])

    def test_pause_after_progress_keeps_position(self):
        why = {"v": None}
        t, pb = self.mk(pause=lambda: why["v"])
        self.assertEqual(t.step(), "built")                # c4301 done
        why["v"] = "live"
        self.assertEqual(t.step(), "paused")               # a models request arrived: no new item
        why["v"] = None
        self.assertEqual([t.step() for _ in range(2)], ["built", "built"])
        self.assertEqual(pb.calls, ["nfsu2.track.c4301", "nfsu2.track.a4011", "nfsu2.track.a4101"])

    def test_skip_cached(self):
        t, pb = self.mk(cached=("a4011",))
        self.assertEqual([t.step() for _ in range(3)], ["built", "cached", "built"])
        self.assertEqual(pb.calls, ["nfsu2.track.c4301", "nfsu2.track.a4101"])       # a4011: no converter run
        p = t.public()
        self.assertEqual((p["done"], p["total"], p["state"]), (3, 3, "ready"))
        self.assertEqual(p["bytes"], 3 * (4 << 20))

    def test_two_prebuild_passes_no_churn(self):
        """nfsprebuild pins every track it targets: with a deliberately tiny track budget a pass keeps all its own packs and a
        second pass finds every one cached (no 'dropped old pack', no rebuild)."""
        d = tempfile.mkdtemp(prefix="nfstrackchurn")
        try:
            ids = ["c%04d" % (4300 + i) for i in range(6)]
            entry = {"game_root": "/g", "tracks": ids}
            drops = []

            class PinPB:
                version = "v-churn"

                def __init__(self):
                    self.pinned, self.calls = frozenset(), []
                    self.real = nfsu2.PackBuilder(converter=os.path.join(HERE, "nothing.py"), frozen=False)
                    self.real.version = self.version

                def pin(self, specs):
                    self.pinned = frozenset(self.pinned) | frozenset(specs)

                def build(self, cache_dir, mod, game_root, log=print):
                    kind, ident = nfsu2.parse_spec(mod)
                    self.calls.append(mod)
                    p = os.path.join(cache_dir, "nfsu2-%s-%s-0123456789abcdef-%s.gsn" % (kind, ident, self.version))
                    with open(p, "wb") as fh:
                        fh.write(b"x" * 1024)
                    self.real.pinned = self.pinned
                    self.real.prune(cache_dir, p, log=drops.append)
                    return {"size": 1024, "cached": False, "seconds": 0.1, "path": p, "key": mod}

            def cached(_pb, _entry, ident):
                p = os.path.join(d, "nfsu2-track-%s-0123456789abcdef-v-churn.gsn" % ident)
                return os.path.getsize(p) if os.path.isfile(p) else None

            old = nfsu2.KIND_BUDGET_GB
            try:
                nfsu2.KIND_BUDGET_GB = dict(old, track=1e-9)          # without the pins every build would evict the previous tracks
                pb = PinPB()
                t = nfsprebuild.TrackPrebuilder(d, lambda: (entry, pb), lambda: None, log=NOLOG, cached=cached)
                self.assertEqual([t.step() for _ in range(len(ids))], ["built"] * len(ids))
                left = set(os.listdir(d))
                self.assertEqual(len(left), len(ids))
                self.assertEqual(sum("dropped old pack" in x for x in drops), 0)
                pb2 = PinPB()
                t2 = nfsprebuild.TrackPrebuilder(d, lambda: (entry, pb2), lambda: None, log=NOLOG, cached=cached)
                self.assertEqual([t2.step() for _ in range(len(ids))], ["cached"] * len(ids))
                self.assertEqual(pb2.calls, [])                      # second pass: no converter run at all
                self.assertEqual(set(os.listdir(d)), left)
            finally:
                nfsu2.KIND_BUDGET_GB = old
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_skip_cached_with_the_real_cache_key(self):
        """the production skip: PackBuilder.cache_path (input fingerprint + converter version) hits a valid cached track pack, no converter run"""
        d = tempfile.mkdtemp(prefix="nfstrackc")
        try:
            root = synth_install(os.path.join(d, "NFSU2"))
            os.makedirs(os.path.join(root, "TRACKS", "ROUTESL4RC"))
            for rel in (("TRACKS", "STREAML4RC.BUN"), ("TRACKS", "ROUTESL4RC", "Paths4301.bin")):
                with open(os.path.join(root, *rel), "wb") as fh:
                    fh.write(b"x")
            pb = nfsu2.PackBuilder(converter=os.path.join(HERE, "nothing.py"), frozen=False)
            cache = os.path.join(d, "cache")
            os.makedirs(cache)
            with open(pb.cache_path(cache, "nfsu2.track.c4301", root), "wb") as fh:
                fh.write(tiny_pack(3))
            t = nfsprebuild.TrackPrebuilder(cache, lambda: ({"game_root": root, "tracks": ["c4301"]}, pb), lambda: None, log=NOLOG)
            self.assertEqual(t.step(), "cached")
            self.assertEqual((t.public()["done"], t.public()["total"]), (1, 1))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_stop_immediately_and_retry(self):
        t, pb = self.mk()
        pb.gate = threading.Event()
        th = threading.Thread(target=t.step)
        th.start()
        for _ in range(300):
            if t.public()["current"]:
                break
            time.sleep(0.01)
        self.assertEqual(t.public()["current"], "nfsu2.track.c4301")
        self.assertTrue(t.stop("play=1"))                  # play=1 / a models request: the converter is aborted
        pb.gate.set()
        th.join(5)
        self.assertEqual(t.public()["done"], 0)            # not counted: it stays first in the queue
        self.assertEqual(t.public()["stopped"], 1)
        pb.gate = None
        self.assertEqual(t.step(), "built")                # resume: the same track again
        self.assertEqual(pb.calls, ["nfsu2.track.c4301", "nfsu2.track.c4301"])

    def test_failed_track_is_remembered_per_converter_version(self):
        """a track whose converter fails is never retried with the same converter version (field log: a4023 / a4083 hung the queue every cycle);
        a converter update retries it exactly once; a success clears the entry"""
        import prebuildmemo
        d = tempfile.mkdtemp(prefix="trkmemo")
        try:
            logs = []
            entry = {"game_root": "/g", "tracks": list(self.IDS)}
            pb = FakeTrackPB()
            real = pb.build

            def build(cache_dir, mod, game_root, log=print):
                if mod.endswith("a4011") and not getattr(pb, "heal", False):
                    pb.calls.append(mod)
                    raise RuntimeError("converter timeout 600 s")
                return real(cache_dir, mod, game_root, log=log)
            pb.build = build
            t = nfsprebuild.TrackPrebuilder(d, lambda: (entry, pb), lambda: None, log=logs.append, cached=lambda _p, _e, i: None)
            self.assertEqual([t.step() for _ in range(2)], ["built", "failed"])      # c4301 ok, a4011 fails
            self.assertEqual(t.step(), "built")                                       # a4101: the queue goes on past the failed track
            self.assertEqual(t.step(), "all-ready")                                   # a4011 is NOT retried (memo), nothing is left to do
            self.assertEqual(pb.calls.count("nfsu2.track.a4011"), 1)
            self.assertEqual(sum("a4011 failed" in str(m) for m in logs), 1)          # one log line per spec
            self.assertEqual(t.public()["failed"], 1)
            # a new companion session with the SAME converter version: still skipped
            prebuildmemo._MEMOS.clear()
            t2 = nfsprebuild.TrackPrebuilder(d, lambda: (entry, pb), lambda: None, log=logs.append, cached=lambda _p, _e, i: None)
            self.assertEqual([t2.step() for _ in range(3)], ["built", "built", "all-ready"])
            self.assertEqual(pb.calls.count("nfsu2.track.a4011"), 1)
            # converter update (new version): retried once, then a success clears the memo entry
            pb.version = "v-track2"; pb.heal = True
            t3 = nfsprebuild.TrackPrebuilder(d, lambda: (entry, pb), lambda: None, log=logs.append, cached=lambda _p, _e, i: None)
            self.assertIn("built", [t3.step() for _ in range(4)])
            self.assertEqual(pb.calls.count("nfsu2.track.a4011"), 2)
            self.assertFalse(prebuildmemo.memo_for(d, "v-track2").failed("nfsu2.track.a4011"))
        finally:
            prebuildmemo._MEMOS.clear()
            shutil.rmtree(d, ignore_errors=True)

    def test_off_and_no_install(self):
        t, pb = self.mk(enabled=False)
        self.assertEqual(t.step(), "off")
        self.assertEqual(t.public()["state"], "off")
        t2 = nfsprebuild.TrackPrebuilder("/c", lambda: None, lambda: None, log=lambda *_a: None)
        self.assertEqual(t2.step(), "no-install")

    def test_companion_wiring(self):
        """the companion wires the queue: pause reason, stop on play=1 / a models request / leaving the world, status.json, the off switch."""
        with open(os.path.join(HERE, "companion.py"), encoding="utf-8") as fh:
            src = fh.read()
        for want in ('st.nfstracks = nfsprebuild.TrackPrebuilder(a.cache_dir, st.nfsu2_ctx, st.nfsu2_track_pause_reason',
                     'threading.Thread(target=st.nfstracks.run, args=(stop,)',
                     'tpub = self.nfstracks.public()', 'd["nfsu2_prebuild"]["tracks"] = tpub',
                     'd["nfsu2_track_prebuild"] = tpub', '"--no-nfsu2-tracks"',
                     'buildsched.SCHED.poke()'):                         # comp-scheduler: no tp.stop(...) any more - play=1 / requests / world changes pause the converter
            self.assertIn(want, src)
        self.assertNotIn("tp.stop(", src)
        with open(os.path.join(HERE, "companion.py"), encoding="utf-8") as fh:
            self.assertIn("def nfsu2_track_pause_reason(self):", fh.read())


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError:
        return 0, b""


def gui_status(port):
    rq = urllib.request.Request(f"http://127.0.0.1:{port}/gui/status.json", headers={"X-GSVR-Gui": "1"})
    try:
        with urllib.request.urlopen(rq, timeout=10) as r:
            return json.loads(r.read())
    except OSError:
        return None


def wait(port, pred, t):
    end = time.time() + t
    while time.time() < end:
        s = gui_status(port)
        if s is not None and pred(s):
            return s
        time.sleep(0.2)
    return None


class Live(unittest.TestCase):
    def test_route(self):
        work = tempfile.mkdtemp(prefix="nfsu2live")
        proc = None
        try:
            root = synth_install(os.path.join(work, "NFSU2"), car="350Z")
            pack = tiny_pack()
            src = os.path.join(work, "p.gsn")
            with open(src, "wb") as fh:
                fh.write(pack)
            fc = os.path.join(work, "fake_nfs.py")
            with open(fc, "w") as fh:     # argv: build car 350z --game-root R --out O
                fh.write("import shutil, sys\nassert sys.argv[1:6] == ['build', 'car', '350z', '--game-root', %r], sys.argv\n"
                         "print('@progress textures 1 1')\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                         % (os.path.normpath(root), os.path.join(work, "argv.log"), src))
            logdir, steam = os.path.join(work, "log"), os.path.join(work, "nosteam")
            os.makedirs(logdir)
            os.makedirs(steam)
            lg = os.path.join(logdir, "output_log_2026-11-29_10-00-00.txt")
            with open(lg, "w") as fh:
                fh.write("start\n")
            port = free_port()
            cmd = [sys.executable, "-I", os.path.join(HERE, "companion.py"), "--steam-root", steam, "--no-war3", "--no-rose-find",
                   "--nfsu2-root", root, "--nfsu2-converter", fc, "--no-prewarm", "--vrchat-log-dir", logdir,
                   "--cache-dir", os.path.join(work, "cache"), "--world-allow", "wrld_ok", "--port", str(port)]
            proc = subprocess.Popen(cmd, stdout=open(os.path.join(work, "companion.out"), "w"), stderr=subprocess.STDOUT)

            def log(line):
                with open(lg, "a") as fh:
                    fh.write(line + "\n")
            s = wait(port, lambda s: True, 30)
            self.assertIsNotNone(s, open(os.path.join(work, "companion.out")).read()[-2000:])
            self.assertTrue(s["ownership"].get("nfsu2"))
            self.assertIn("nfsu2_tile_prebuild", s)                  # status.json advertises the city tile prebuild (off with --no-prewarm here)
            self.assertFalse(s["nfsu2_tile_prebuild"]["enabled"])
            self.assertTrue(any(g["id"] == "nfsu2" and g["found"] for g in s["games"]))
            log("Joining wrld_ok")
            self.assertIsNotNone(wait(port, lambda s: s["world_ok"], 15))
            log("[GSVR-REQ] models=nfsu2.car.350z req=n1")
            s = wait(port, lambda s: s["models"]["req"] == "n1" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "ready", s["models"])
            self.assertEqual(http(port, "/pack/models.bin"), (200, pack))
            log("[GSVR-REQ] models=nfsu2.room.evil req=n2")          # refused before any converter run
            s = wait(port, lambda s: s["models"]["req"] == "n2" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "error", s["models"])
            os.remove(fc)                                          # second visit: cache hit, no converter run
            log("[GSVR-REQ] models=nfsu2.car.350z req=n3")
            s = wait(port, lambda s: s["models"]["req"] == "n3" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "ready", s["models"])
            self.assertEqual(len(open(os.path.join(work, "argv.log")).read().splitlines()), 1)
        finally:
            if proc:
                proc.terminate()
                proc.wait(10)
            shutil.rmtree(work, ignore_errors=True)

    def test_box_route(self):
        work = tempfile.mkdtemp(prefix="nfsu2box")
        proc = None
        try:
            root = synth_install(os.path.join(work, "NFSU2"), car="350Z")
            os.makedirs(os.path.join(root, "CARS", "SUPRA"))
            open(os.path.join(root, "CARS", "SUPRA", "GEOMETRY.BIN"), "wb").close()
            pack = tiny_pack()
            src = os.path.join(work, "p.gsn")
            with open(src, "wb") as fh:
                fh.write(pack)
            fc = os.path.join(work, "fake_nfs.py")
            with open(fc, "w") as fh:
                fh.write("import shutil, sys, time\ntime.sleep(1.5)\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                         % (os.path.join(work, "argv.log"), src))
            logdir, steam = os.path.join(work, "log"), os.path.join(work, "nosteam")
            os.makedirs(logdir)
            os.makedirs(steam)
            lg = os.path.join(logdir, "output_log_2026-11-29_10-00-00.txt")
            with open(lg, "w") as fh:
                fh.write("start\n")
            port = free_port()
            cmd = [sys.executable, "-I", os.path.join(HERE, "companion.py"), "--steam-root", steam, "--no-war3", "--no-rose-find",
                   "--nfsu2-root", root, "--nfsu2-converter", fc, "--no-prewarm", "--vrchat-log-dir", logdir,
                   "--cache-dir", os.path.join(work, "cache"), "--world-allow", "wrld_ok", "--port", str(port)]
            proc = subprocess.Popen(cmd, stdout=open(os.path.join(work, "companion.out"), "w"), stderr=subprocess.STDOUT)

            def log(line):
                with open(lg, "a") as fh:
                    fh.write(line + "\n")
            s = wait(port, lambda s: True, 30)
            self.assertIsNotNone(s, open(os.path.join(work, "companion.out")).read()[-2000:])
            st = json.loads(http(port, "/status.json")[1])
            self.assertGreaterEqual(st["batch"], 2)                      # capability advertised: a new world may send models=a,b,c
            log("Joining wrld_ok")
            self.assertIsNotNone(wait(port, lambda s: s["world_ok"], 15))
            # box: the pack is asked for WITHOUT a status poll - the companion holds the GET until the (slow) build is done
            log("[GSVR-REQ] models=nfsu2.car.350z,car.supra box=1 req=b1")
            time.sleep(1.2)                                              # the world's own delay before the first GET (the log tailer polls every 0.5 s)
            t0 = time.time()
            code, body = http(port, "/pack/models.bin")
            self.assertEqual(code, 200)
            self.assertGreater(time.time() - t0, 0.3, "the GET was not held while the build ran")
            self.assertEqual(body[:4], b"GSB1")
            ver, n, rl = struct.unpack_from("<iii", body, 4)
            self.assertEqual((ver, n), (1, 2))
            self.assertEqual(body[16:16 + rl].rstrip(b"\0"), b"b1")
            self.assertEqual(struct.unpack_from("<2i", body, 16 + rl), (len(pack), len(pack)))
            self.assertEqual(body[16 + rl + 8:], pack + pack)
            s = wait(port, lambda s: s["models"]["req"] == "b1" and s["models"]["state"] == "ready", 5)
            self.assertEqual(s["models"]["box"], 2)
            self.assertNotIn("_parts", s["models"])
            # a single request without box= still gets the raw pack (old worlds), and a status-flow download never waits
            log("[GSVR-REQ] models=nfsu2.car.350z req=b2")
            s = wait(port, lambda s: s["models"]["req"] == "b2" and s["models"]["state"] == "ready", 15)
            self.assertIsNotNone(s)
            t0 = time.time()
            self.assertEqual(http(port, "/pack/models.bin"), (200, pack))
            self.assertLess(time.time() - t0, 1.0)
            # a one-item box (box=1) is wrapped (the req inside guards the status-less download), a bad / oversize item is an error slot
            log("[GSVR-REQ] models=nfsu2.car.supra box=1 req=b3")
            s = wait(port, lambda s: s["models"]["req"] == "b3" and s["models"]["state"] == "ready", 15)
            self.assertEqual(s["models"]["box"], 1)
            code, body = http(port, "/pack/models.bin")
            self.assertEqual((code, body[:4]), (200, b"GSB1"))
            log("[GSVR-REQ] models=nfsu2.car.supra,evil.x req=b4")
            s = wait(port, lambda s: s["models"]["req"] == "b4" and s["models"]["state"] in ("ready", "error"), 15)
            self.assertEqual(s["models"]["state"], "error", s["models"])
            self.assertEqual(http(port, "/pack/models.bin")[0], 503)
        finally:
            if proc:
                proc.terminate()
                proc.wait(10)
            shutil.rmtree(work, ignore_errors=True)


REAL_INSTALL = os.environ.get("NFSU2_INSTALL", "/Volumes/Daten/nfsu2_scratch/install")


@unittest.skipUnless(os.path.isfile(os.path.join(REAL_INSTALL, "CARS", "240SX", "GEOMETRY.BIN")), "needs the owner's NFSU2 install (NFSU2_INSTALL)")
class TunepReal(unittest.TestCase):
    """nfsu2.tunep.<car> on the real install: tune / tunek unchanged (no hood..base records), tunep = tunek + the part categories"""

    def test_tunep_240sx(self):
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        d = tempfile.mkdtemp()
        try:
            out = {}
            for kind in ("tune", "tunek", "tunep"):
                path = os.path.join(d, kind + ".gsn")
                N.build(kind, "240sx", REAL_INSTALL, path)
                self.assertEqual(nfsu2.validate_pack(path), os.path.getsize(path))
                with open(path, "rb") as fh: b = fh.read()
                N.decode(b)
                nsec = struct.unpack_from("<i", b, 12)[0]
                secs = {struct.unpack_from("<4s3i", b, 32 + 16 * i)[0].decode("latin1"): struct.unpack_from("<4s3i", b, 32 + 16 * i)[1:] for i in range(nsec)}
                o, _sz, c = secs["TUNE"]
                recs = [(b[o + 48 * i:o + 48 * i + 24].split(b"\0")[0].decode("latin1"),) + struct.unpack_from("4B2i", b, o + 48 * i + 24) + struct.unpack_from("<i", b, o + 48 * i + 40) for i in range(c)]
                out[kind] = (b, recs)
            by = lambda kind, cat: [r for r in out[kind][1] if r[1] == cat]          # noqa: E731
            for cat in (5, 6, 7, 8, 9):
                self.assertEqual(by("tune", cat), []); self.assertEqual(by("tunek", cat), [])
            self.assertEqual(len(by("tunep", 9)), 1)
            self.assertEqual(by("tunep", 9)[0][0], "BASE")
            for cat, shop in ((5, {11, 34, 75}), (6, {15}), (7, {14}), (8, {22})):
                rows = by("tunep", cat)
                self.assertEqual(rows[0][0], "STOCK"); self.assertEqual(rows[0][3], 1)         # STOCK first, flag 1
                self.assertGreater(len(rows), 1)
                for r in rows:
                    self.assertIn(r[4], shop)
                    self.assertTrue(r[3] in (0, 1) and 0 <= r[2] <= 4)
            self.assertEqual({r[4] for r in by("tunep", 5)}, {11, 34, 75})                # plain, group 5 (two-piece) and carbon hoods
            # rims / spoilers / neon / kit names + levels are the tunek ones, in order
            for cat in (1, 2, 3, 4):
                self.assertEqual([(r[0], r[2]) for r in by("tunep", cat)], [(r[0], r[2]) for r in by("tunek", cat)])
            self.assertLess(len(out["tunep"][0]), 30 * 1024 * 1024)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=1)
