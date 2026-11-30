"""Need for Speed Underground 2 in the companion (companion/nfsu2.py + the vendored converter tools/nfsu2_pack.py).

Run: python3 -I companion/test_nfsu2.py
  unit: vendored converter == tools/nfsu2_SOURCE.txt (+ bundled by the frozen build, --run-converter whitelist), install detection (manual root,
        registry key, default folder, case-insensitive files), ownership / index / GAME-FOLDERS row, pack specs (untrusted request text),
        converter command lines, GSN1 validation, cache (hit without a converter run, prune)
  real converter on a SYNTHETIC install: tools/nfsu2_pack.py builds a car pack from a generated GLOBALB physics record + GEOMETRY.BIN
  live: a companion on 127.0.0.1 with a fake install + fake converter: ownership nfsu2 true, models=nfsu2.car.350z -> /pack/models.bin
        byte-identical, a bad spec is refused before any converter run, cache hit on the second request.
No game files (synthetic data only), no network beyond 127.0.0.1.
"""
import array, hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")
sys.path.insert(0, HERE)
import games, nfsu2, runtime                       # noqa: E402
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
        names = []
        for ln in lines[1:]:
            h, _, n = ln.partition("  ")
            names.append(n)
            with open(os.path.join(TOOLS, n), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), h, n)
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
        with self.assertRaises(RuntimeError):
            nfsu2.parse_spec("nfsu2.tune." + "a" * 17)
        self.assertEqual(nfsu2.parse_spec("nfsu2.city.a"), ("city", "a"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.tile.a17"), ("tile", "a17"))
        for bad in ("nfsu2.city.z", "nfsu2.city.ab", "nfsu2.tile.a", "nfsu2.tile.z1", "nfsu2.tile.a12345", "nfsu2.tile.1a"):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)
        for bad in ("nfsu2", "nfsu2.car", "nfsu2.car.../x", "nfsu2.car.a b", "nfsu2.room.evil", "nfsu2.track.z4301", "nfsu2.track.c43011",
                    "nfsu2.boat.x", "codwaw.car.x", "nfsu2.car." + "a" * 17):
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

    def test_real_converter_synthetic_install(self):
        """the vendored converter itself on generated files: a valid car pack with PHYS from the synthetic record"""
        root = synth_install(os.path.join(self.d, "NFSU2"))
        b = nfsu2.PackBuilder(frozen=False, python=sys.executable)
        r = b.build(os.path.join(self.d, "cache"), "nfsu2.car.test", root, log=NOLOG)
        self.assertFalse(r["cached"])
        self.assertEqual(nfsu2.validate_pack(r["path"]), r["size"])
        sys.path.insert(0, TOOLS)
        import nfsu2_pack as N
        s = N.summary(open(r["path"], "rb").read())
        self.assertEqual(s["kind"], 1)
        self.assertIn(N.ROLE_BODY, s["mesh_roles"])
        self.assertIn(N.ROLE_WHEEL, s["mesh_roles"])
        self.assertAlmostEqual(s["phys"][N.P_MASS], 1450.0, places=2)
        self.assertEqual(s["phys"][N.P_NGEAR], 6)
        self.assertTrue(b.build(os.path.join(self.d, "cache"), "nfsu2.car.test", root, log=NOLOG)["cached"])
        with self.assertRaises(RuntimeError):            # not in this install: refused before the converter
            b.build(os.path.join(self.d, "cache"), "nfsu2.car.rx7", root, log=NOLOG)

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
        self.assertTrue(b.build(cache, "nfsu2.car.test", root, log=NOLOG)["cached"])
        self.assertEqual(len(open(os.path.join(self.d, "argv.log")).read().splitlines()), 1)
        for i in range(nfsu2.KEEP + 2):                  # more packs than KEEP: the oldest go
            os.makedirs(os.path.join(root, "CARS", "C%d" % i))
            open(os.path.join(root, "CARS", "C%d" % i, "GEOMETRY.BIN"), "wb").close()
            r = b.build(cache, "nfsu2.car.c%d" % i, root, log=NOLOG)
            os.utime(r["path"], (1000 + i, 1000 + i))
        left = [f for f in os.listdir(cache) if f.endswith(".gsn")]
        self.assertEqual(len(left), nfsu2.KEEP)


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
            cmd = [sys.executable, "-I", os.path.join(HERE, "companion.py"), "--steam-root", steam, "--no-war3", "--no-rose-find", "--no-codwaw",
                   "--nfsu2-root", root, "--nfsu2-converter", fc, "--no-prewarm", "--vrchat-log-dir", logdir,
                   "--cache-dir", os.path.join(work, "cache"), "--world-allow", "wrld_ok", "--port", str(port)]
            proc = subprocess.Popen(cmd, stdout=open(os.path.join(work, "companion.out"), "w"), stderr=subprocess.STDOUT)

            def log(line):
                with open(lg, "a") as fh:
                    fh.write(line + "\n")
            s = wait(port, lambda s: True, 30)
            self.assertIsNotNone(s, open(os.path.join(work, "companion.out")).read()[-2000:])
            self.assertTrue(s["ownership"].get("nfsu2"))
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
