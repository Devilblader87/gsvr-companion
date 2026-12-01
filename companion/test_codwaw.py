"""Call of Duty: World at War in the companion (companion/codwaw.py + the vendored converters tools/codwaw_pack.py, tools/waw_mappack.py).

Run: python3 -I companion/test_codwaw.py
  unit: vendored converter == tools/codwaw_SOURCE.txt, install detection (manual root, Steam library + appmanifest_10090,
        any zone/<language>), ownership / index / GAME-FOLDERS row, converter command lines, weapon pack validation (a synthetic
        CoD pack from the converter's own encoder; GSX1 without the CoD chunks is refused), --run-converter whitelist
  live: a companion on 127.0.0.1 with a FAKE install + fake converters: ownership codwaw true, index mp_dome, models=codwaw ->
        /pack/models.bin, map=codwaw/mp_dome -> /pack/current.bin, both byte-identical, cache hit on the second request.
No game files (synthetic data only), no network beyond 127.0.0.1.
"""
import hashlib, json, os, shutil, socket, struct, subprocess, sys, tempfile, time, unittest, urllib.request
from array import array

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")
sys.path.insert(0, HERE)
import codwaw, games, runtime                     # noqa: E402
sys.path.insert(0, os.path.join(HERE, "packaging"))
import toolfiles                                  # noqa: E402


def tiny_weapon_pack(with_chunks=True):
    """A synthetic CoD weapon pack written by the vendored converter's encoder (tools/codwaw_pack.encode)."""
    sys.path.insert(0, TOOLS)
    import codwaw_pack as C
    aw, ah, atlas, _ = C.pack_atlas({"a": (8, 8, bytes(range(256)))})
    tri = {"kind": 0, "wid": 1, "idx": [0, 1, 2], "uv": [0.0, 0.0, 1.0, 0.0, 0.0, 1.0],
           "poses": [([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 1.0] * 3)]}
    w = {"id": 1, "meshP": 0, "meshW": -1, "meshV": -1, "sounds": [-1] * 10, "ev0": 0, "nev": 0, "name": "thompson_mp",
         "flags": 3, "animClass": -1, "muzzleP": (0.0, 0.0, 0.5), "muzzleV": (0.0, 0.0, 0.5), "reload_s": 1.0, "draw_s": 0.5,
         "grip": (0.0, 0.0, 0.0, 1.0)}
    csk = {"texW": C.TEX_W, "vbone": array("i", [0, 0, 0]), "vweight": array("f", [1, 0, 0, 0] * 3),
           "tex": array("f", [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0]),
           "rigs": [{"weapon": 0, "arms": 0, "boneFirst": 0, "boneCount": 1, "clipFirst": 0, "clipCount": 1,
                     "armsName": "viewmodel_x_arms", "tags": [0, 0, -1, 0], "slots": [0] + [-1] * (C.NUM_SLOTS - 1)}],
           "bones": [{"parent": -1, "name": "tag_view", "flags": 1, "q": (0.0, 0.0, 0.0, 1.0), "t": (0.0, 0.0, 0.0)}],
           "clips": [{"rig": 0, "frames": 1, "texelFirst": 0, "noteFirst": 0, "noteCount": 0, "name": "viewmodel_x_idle",
                      "flags": 0, "fps": 30.0, "seconds": 0.0, "srcFps": 30.0}],
           "notes": [], "skins": [{"mesh": 0, "rig": 0, "vertFirst": 0, "vertCount": 3}]}
    wdf = {"cols": [{"name": "damage", "enum": []}], "rows": ["thompson_mp"], "val": array("f", [40.0])}
    sal = {"aliases": [], "variants": []}
    pk = {"flags": 1, "atlas": {"w": aw, "h": ah, "mips": C.MIPS, "data": atlas}, "weapons": [w], "meshes": [tri],
          "sounds": [], "events": [],
          "chunks": [("CSK1", csk), ("WDF1", wdf), ("SAL1", sal)] if with_chunks else [("WDJ1", {"json": "{}"})]}
    return C.encode(pk)


def tiny_gsv3():
    v, i, aw, ah, lw, lh = 3, 3, 8, 8, 1, 1
    body = (v * 11 + i) * 4 + aw * ah * 4 + lw * lh * 4
    dir_off = 64 + body
    head = struct.pack("<4s15i", b"GSV3", 64, v, i, 0, aw, ah, 1, lw, lh, 0, 0, 0, 0, 0, dir_off)
    return head + bytes(body) + struct.pack("<i", 1) + struct.pack("<4s3i", b"MODL", dir_off + 20, 0, 0)


def fake_install(root, lang="German", maps=("mp_dome",)):
    os.makedirs(os.path.join(root, "main"))
    os.makedirs(os.path.join(root, "zone", lang))
    for p in [os.path.join(root, "main", "iw_00.iwd"), os.path.join(root, "zone", lang, "common_mp.ff"),
              os.path.join(root, "zone", lang, "localized_mp_dome.ff")] + [os.path.join(root, "zone", lang, m + ".ff") for m in maps]:
        with open(p, "wb") as fh:
            fh.write(b"fake " + os.path.basename(p).encode())
    return root


class Vendored(unittest.TestCase):
    def test_source_hashes(self):
        """every file of tools/codwaw_SOURCE.txt is the synced copy (edit them in the codwaw repo + tools/sync_codwaw_converter.sh)"""
        lines = open(os.path.join(TOOLS, codwaw.SOURCE_FILE)).read().splitlines()
        self.assertTrue(lines[0].startswith("source ") and len(lines[0]) == 7 + 40, lines[0])
        names = []
        for ln in lines[1:]:
            h, _, n = ln.partition("  ")
            names.append(n)
            with open(os.path.join(TOOLS, n), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), h, n)
        self.assertIn(codwaw.WEAPON_CONVERTER, names)
        self.assertIn(codwaw.MAP_CONVERTER, names)
        # the frozen build bundles them (packaging/toolfiles.py follows the imports), --run-converter may start both
        tf = toolfiles.tool_files(TOOLS)
        self.assertTrue(set(names) <= set(tf), sorted(set(names) - set(tf)))
        self.assertEqual(toolfiles.missing_imports(TOOLS, tf), [])
        self.assertIn(codwaw.WEAPON_CONVERTER, runtime.CONVERTERS)
        self.assertIn(codwaw.MAP_CONVERTER, runtime.CONVERTERS)
        # GPL attribution of the OpenAssetTools-derived schema stays in the copy
        self.assertIn("GNU General Public License v3.0", open(os.path.join(TOOLS, "t4_schema.py")).read(2000))

    def test_source_version_without_source_file(self):
        """the frozen 0.9.67-beta.5 had no codwaw_SOURCE.txt: the key was a constant, a converter update hit the old packs (no CGRP). Now the
        converter files are hashed: a changed converter = a new key, the same files = the same key."""
        d = tempfile.mkdtemp(prefix="srcver")
        try:
            for f in (codwaw.WEAPON_CONVERTER, "waw_grip.py", "t4_schema.py"):
                shutil.copy(os.path.join(TOOLS, f), d)
            v1 = codwaw.source_version(d)
            self.assertNotEqual(v1, "c-unknown")
            self.assertEqual(v1, codwaw.source_version(d))
            with open(os.path.join(d, "waw_grip.py"), "ab") as fh:
                fh.write(b"\n# converter update\n")
            self.assertNotEqual(v1, codwaw.source_version(d))
            self.assertEqual(codwaw.source_version(tempfile.mkdtemp(prefix="srcver0")), "c-unknown")
            # the real tools dir: with the file the key is its hash
            self.assertEqual(codwaw.source_version(TOOLS)[:2], "c-")
        finally:
            shutil.rmtree(d, ignore_errors=True)
        # the frozen spec bundles the key file
        spec = open(os.path.join(os.path.dirname(TOOLS), "companion", "packaging", "gsvr.spec")).read()
        self.assertIn("codwaw_SOURCE.txt", spec)

    def test_converter_runs(self):
        r = subprocess.run(runtime.script_argv(sys.executable, os.path.join(TOOLS, codwaw.WEAPON_CONVERTER), "--version", frozen=False),
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.strip(), r"^cwp-\d+\.\d+-r\d+$")


class Installs(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="codwawtest")
        self.saved = (codwaw.reg_read, codwaw.STEAM_ROOTS)
        codwaw.reg_read = lambda *a: None
        codwaw.STEAM_ROOTS = []

    def tearDown(self):
        codwaw.reg_read, codwaw.STEAM_ROOTS = self.saved
        shutil.rmtree(self.d, ignore_errors=True)

    def test_none(self):
        o = codwaw.ownership()[codwaw.MOD]
        self.assertFalse(o["allowed"])
        self.assertEqual(codwaw.build_index({codwaw.MOD: o}), {})
        g = codwaw.game_entry({codwaw.MOD: o})
        self.assertFalse(g["found"])
        self.assertTrue(g["hint"])

    def test_manual_any_language(self):
        root = fake_install(os.path.join(self.d, "WaW"), lang="German")
        os.makedirs(os.path.join(root, "zone", "French"))
        open(os.path.join(root, "zone", "French", "common_mp.ff"), "wb").close()
        self.assertEqual(codwaw.languages(root), ["German", "French"])          # LANG_ORDER: english, german, french ...
        own = codwaw.ownership([root])
        o = own[codwaw.MOD]
        self.assertTrue(o["allowed"])
        self.assertEqual((o["lang"], o["game_root"], o["source"]), ("German", os.path.normpath(root), "manual-override"))
        self.assertEqual(codwaw.ownership([root], "french")[codwaw.MOD]["lang"], "French")
        idx = codwaw.build_index(own)[codwaw.MOD]
        self.assertEqual(list(idx["maps"]), ["mp_dome"])
        self.assertEqual(idx["maps"]["mp_dome"]["title"], "Dome")
        self.assertEqual(idx["maps"]["mp_dome"]["dir"], "main")
        self.assertTrue(idx["maps"]["mp_dome"]["path"].endswith(os.path.join("zone", "German", "mp_dome.ff")))
        g = codwaw.game_entry(own)
        self.assertEqual((g["id"], g["found"], g["source"]), ("codwaw", True, "manual"))
        # the GUI table gets the row next to the HL mods (companion.rescan appends it to games_section)
        self.assertTrue(all(isinstance(x, dict) and "id" in x for x in games.games_section(own) + [g]))

    def test_more_maps_in_index(self):
        root = fake_install(os.path.join(self.d, "WaW"), lang="German", maps=("mp_dome", "mp_castle", "mp_makin_day", "mp_upheaval"))
        idx = codwaw.build_index(codwaw.ownership([root]))[codwaw.MOD]
        self.assertEqual(list(idx["maps"]), ["mp_dome", "mp_castle", "mp_makin_day"])     # MAPS order; mp_upheaval is not in MAPS
        self.assertEqual(idx["maps"]["mp_makin_day"]["title"], "Makin Day")
        self.assertEqual(codwaw.MAPS[0], "mp_dome")
        self.assertEqual(len(set(codwaw.MAPS)), len(codwaw.MAPS))

    def test_zombie_maps_in_index(self):
        root = fake_install(os.path.join(self.d, "WaW"), lang="German", maps=("mp_dome", "nazi_zombie_asylum", "nazi_zombie_sumpf"))
        idx = codwaw.build_index(codwaw.ownership([root]))[codwaw.MOD]
        self.assertEqual(list(idx["maps"]), ["mp_dome", "nazi_zombie_asylum", "nazi_zombie_sumpf"])      # after MAPS, Nazi Zombies
        self.assertEqual(idx["maps"]["nazi_zombie_asylum"]["title"], "Verr\u00fcckt")
        self.assertEqual(idx["maps"]["nazi_zombie_sumpf"]["title"], "Shi No Numa")
        self.assertEqual(codwaw.map_title("nazi_zombie_prototype"), "Nacht der Untoten")       # codwaw-zmaps
        self.assertFalse(set(codwaw.ZOMBIE_MAPS) & set(codwaw.MAPS))       # the TDM board list stays MP only

    def test_not_an_install(self):
        root = os.path.join(self.d, "half")
        os.makedirs(os.path.join(root, "main"))
        open(os.path.join(root, "main", "iw_00.iwd"), "wb").close()               # no zone/<lang>/common_mp.ff
        self.assertFalse(codwaw.ownership([root])[codwaw.MOD]["allowed"])

    def test_steam_library(self):
        steam = os.path.join(self.d, "Steam")
        lib = os.path.join(self.d, "Lib2")
        os.makedirs(os.path.join(steam, "steamapps"))
        os.makedirs(os.path.join(lib, "steamapps", "common"))
        fake_install(os.path.join(lib, "steamapps", "common", "CoD WaW custom"), lang="english")
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), "w") as fh:
            fh.write('"libraryfolders"\n{\n "0" { "path" "%s" }\n "1" { "path" "%s" }\n}\n'
                     % (steam.replace("\\", "\\\\"), lib.replace("\\", "\\\\")))
        with open(os.path.join(lib, "steamapps", "appmanifest_10090.acf"), "w") as fh:
            fh.write('"AppState"\n{\n "appid" "10090"\n "StateFlags" "4"\n "installdir" "CoD WaW custom"\n}\n')
        codwaw.STEAM_ROOTS = [steam]
        f = codwaw.find_installs()
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["source"], f[0]["languages"]), ("steam", ["english"]))
        o = codwaw.ownership()[codwaw.MOD]
        self.assertTrue(o["allowed"] and o["source"] == "steam")


class Converters(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="codwawconv")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_command_lines(self):
        w = codwaw.WeaponBuilder(frozen=False, python="py")
        a = w.argv(game_root="/g", lang="German", out="/c/x.tmp")
        self.assertEqual(a, ["py", "-X", "utf8", "-I", os.path.join(TOOLS, "codwaw_pack.py"), "build", "--game-root", "/g",
                             "--lang", "German", "/c/x.tmp"])
        m = codwaw.MapConverter(frozen=False, python="py")
        a = m.argv(bsp="/g/zone/German/mp_dome.ff", out="/c/m.tmp", mod="codwaw", map="mp_dome", game_root="/g", mod_dir="/g/main")
        self.assertEqual(a, ["py", "-X", "utf8", "-I", os.path.join(TOOLS, "waw_mappack.py"), "/g/zone/German/mp_dome.ff", "/c/m.tmp",
                             "--iwd", "/g/main"])
        self.assertTrue(w.version.startswith("v-") and m.version.startswith("v-") and w.version != m.version)
        a = w.argv(game_root="/g", lang="German", out="/c/x.tmp", loadout="sprs.dp.colt")
        self.assertEqual(a[-3:], ["--loadout", "sprs.dp.colt", "/c/x.tmp"])
        wf = codwaw.WeaponBuilder(frozen=True, python="gsvr-cli")
        self.assertEqual(wf.argv(game_root="/g", lang="english", out="o")[:3], ["gsvr-cli", "--run-converter", os.path.join(TOOLS, "codwaw_pack.py")])

    def test_loadout_names(self):
        self.assertEqual(codwaw.split_mod("codwaw"), ("codwaw", ""))
        self.assertEqual(codwaw.split_mod("CODWAW.Sprs.dp"), ("codwaw", "sprs.dp"))
        self.assertEqual(codwaw.split_mod("cstrike"), ("cstrike", ""))
        self.assertEqual(codwaw.loadout_codes(""), [])
        self.assertEqual(codwaw.loadout_codes("sprs.dp.colt.frag.smk"), ["sprs", "dp", "colt", "frag", "smk"])
        for bad in ("sprs.", ".sprs", "sprs..dp", "sp rs", "sprs.dp.colt.frag.smk.k98.mos", "sprs.sprs", "a" * 17, "../x", "sprs;dp"):
            with self.assertRaises(RuntimeError, msg=bad):
                codwaw.loadout_codes(bad)

    def test_loadout_cache(self):
        """build(): one cache file per loadout (key has l-<codes>), a cache hit never runs the converter, the 6 newest loadout packs stay."""
        root = fake_install(os.path.join(self.d, "WaW"))
        pack = tiny_weapon_pack()
        conv = os.path.join(self.d, "fake_cw.py")
        with open(conv, "w") as fh:
            fh.write("import shutil, sys\nopen(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                     % (os.path.join(self.d, "argv.log"), os.path.join(self.d, "w.gsm")))
        with open(os.path.join(self.d, "w.gsm"), "wb") as fh:
            fh.write(pack)
        w = codwaw.WeaponBuilder(converter=conv, frozen=False, python=sys.executable)
        cache = os.path.join(self.d, "cache")
        r0 = w.build(cache, "codwaw", root, log=lambda *_: None)
        r1 = w.build(cache, "codwaw.sprs.dp", root, log=lambda *_: None)
        self.assertNotEqual(r0["key"], r1["key"])
        self.assertIn("-l-sprs.dp-", r1["key"])
        self.assertNotIn("-l-", r0["key"])
        calls = open(os.path.join(self.d, "argv.log")).read().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertNotIn("--loadout", calls[0])
        self.assertIn("--loadout sprs.dp ", calls[1])
        self.assertTrue(w.build(cache, "codwaw.sprs.dp", root, log=lambda *_: None)["cached"])
        self.assertEqual(len(open(os.path.join(self.d, "argv.log")).read().splitlines()), 2)
        with self.assertRaises(RuntimeError):
            w.build(cache, "codwaw.BAD!", root, log=lambda *_: None)
        for i, code in enumerate(("k98", "gar", "tom", "mp40", "colt", "frag", "smk")):
            r = w.build(cache, "codwaw." + code, root, log=lambda *_: None)
            os.utime(r["path"], (1000 + i, 1000 + i))
        left = sorted(f for f in os.listdir(cache) if "-l-" in f and f.endswith(".gsm"))
        self.assertEqual(len(left), codwaw.LOADOUT_KEEP)
        self.assertFalse(any("-l-k98-" in f for f in left))         # the oldest went
        self.assertTrue(any("-l-smk-" in f for f in left))
        self.assertTrue(os.path.isfile(r0["path"]))                 # the starter pack is never pruned
        ra = w.build(cache, "codwaw.snd_russian", root, log=lambda *_: None)      # the nation pack (GsvrCodAudio) rides the loadout route
        self.assertIn("-l-snd_russian-", ra["key"])
        last = open(os.path.join(self.d, "argv.log")).read().splitlines()[-1]
        self.assertIn("--loadout snd_russian --fx-blood-images ", last)           # cod6: original blood images on by default
        self.assertNotIn("--fx-blood-images", open(os.path.join(self.d, "argv.log")).read().splitlines()[-2])  # weapon packs: never
        os.utime(ra["path"], (10, 10))                               # older than every loadout pack ...
        for i, code in enumerate(("mos", "ppsh", "bar")):
            r = w.build(cache, "codwaw." + code, root, log=lambda *_: None)
            os.utime(r["path"], (2000 + i, 2000 + i))
        self.assertTrue(os.path.isfile(ra["path"]))                 # ... and still kept: nation packs count apart (AUDIO_KEEP)
        self.assertEqual(len([f for f in os.listdir(cache) if "-l-" in f and "-l-snd_" not in f and f.endswith(".gsm")]), codwaw.LOADOUT_KEEP)
        # cod7: the Nazi Zombies pack (codwaw docs/zombie_pack.md) rides the same route, with the original blood images, kept apart
        rz = w.build(cache, "codwaw.zm_asylum", root, log=lambda *_: None)
        self.assertIn("-l-zm_asylum-", rz["key"])
        self.assertIn("--loadout zm_asylum --fx-blood-images ", open(os.path.join(self.d, "argv.log")).read().splitlines()[-1])
        os.utime(rz["path"], (11, 11))
        for i, code in enumerate(("tok", "nam", "wal")):
            r = w.build(cache, "codwaw." + code, root, log=lambda *_: None)
            os.utime(r["path"], (3000 + i, 3000 + i))
        self.assertTrue(os.path.isfile(rz["path"]) and os.path.isfile(ra["path"]))      # loadouts never prune zombie / nation packs
        self.assertEqual(len([f for f in os.listdir(cache) if "-l-" in f and "-l-snd_" not in f and "-l-zm_" not in f and f.endswith(".gsm")]),
                         codwaw.LOADOUT_KEEP)
        for i, z in enumerate(("zm_sumpf", "zm_other")):
            r = w.build(cache, "codwaw." + z, root, log=lambda *_: None)
            os.utime(r["path"], (4000 + i, 4000 + i))
        self.assertFalse(os.path.isfile(rz["path"]))                # the oldest zombie pack goes beyond ZOMBIE_KEEP ...
        self.assertTrue(os.path.isfile(ra["path"]))                 # ... the nation pack stays
        self.assertEqual(len([f for f in os.listdir(cache) if "-l-zm_" in f and f.endswith(".gsm")]), codwaw.ZOMBIE_KEEP)
        # cod11: the zombie WEAPONS packs (zmw_<map>, codwaw-zwd) are a prune group of their own (ZOMBIE_KEEP), no blood-image args
        rw = w.build(cache, "codwaw.zmw_asylum", root, log=lambda *_: None)
        self.assertIn("-l-zmw_asylum-", rw["key"])
        self.assertNotIn("--fx-blood-images", open(os.path.join(self.d, "argv.log")).read().splitlines()[-1])
        os.utime(rw["path"], (12, 12))
        for i, code in enumerate(("svt", "kar", "m1g")):
            r = w.build(cache, "codwaw." + code, root, log=lambda *_: None)
            os.utime(r["path"], (5000 + i, 5000 + i))
        self.assertTrue(os.path.isfile(rw["path"]))                 # loadouts never prune a zombie weapons pack
        zm_left = len([f for f in os.listdir(cache) if "-l-zm_" in f and f.endswith(".gsm")])
        for i, z in enumerate(("zmw_sumpf", "zmw_prototype")):
            r = w.build(cache, "codwaw." + z, root, log=lambda *_: None)
            os.utime(r["path"], (6000 + i, 6000 + i))
        self.assertFalse(os.path.isfile(rw["path"]))                # the oldest zmw pack goes beyond ZOMBIE_KEEP ...
        self.assertEqual(len([f for f in os.listdir(cache) if "-l-zmw_" in f and f.endswith(".gsm")]), codwaw.ZOMBIE_KEEP)
        self.assertEqual(len([f for f in os.listdir(cache) if "-l-zm_" in f and f.endswith(".gsm")]), zm_left)     # ... the zm_ packs untouched

    def test_validate_weapons(self):
        good = os.path.join(self.d, "good.gsm")
        with open(good, "wb") as fh:
            fh.write(tiny_weapon_pack())
        self.assertEqual(codwaw.validate_weapons(good), os.path.getsize(good))
        bad = os.path.join(self.d, "bad.gsm")
        with open(bad, "wb") as fh:
            fh.write(tiny_weapon_pack(with_chunks=False))
        with self.assertRaises(RuntimeError):
            codwaw.validate_weapons(bad)
        trunc = os.path.join(self.d, "trunc.gsm")
        with open(trunc, "wb") as fh:
            fh.write(tiny_weapon_pack()[:-4])
        with self.assertRaises(RuntimeError):
            codwaw.validate_weapons(trunc)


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
    def test_routes(self):
        work = tempfile.mkdtemp(prefix="codwawlive")
        proc = None
        try:
            root = fake_install(os.path.join(work, "WaW"))
            wpack, mpack = tiny_weapon_pack(), tiny_gsv3()
            src = os.path.join(work, "src")
            os.makedirs(src)
            for n, data in (("w.gsm", wpack), ("m.bin", mpack)):
                with open(os.path.join(src, n), "wb") as fh:
                    fh.write(data)
            fw, fm = os.path.join(work, "fake_cw.py"), os.path.join(work, "fake_map.py")
            with open(fw, "w") as fh:     # argv: build --game-root R --lang L out
                fh.write("import shutil, sys\nassert sys.argv[1:4] == ['build', '--game-root', %r]\nprint('@progress weapons 1 1')\n"
                         "open(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\nshutil.copyfile(%r, sys.argv[-1])\n"
                         % (os.path.normpath(root), os.path.join(work, "argv.log"), os.path.join(src, "w.gsm")))
            with open(fm, "w") as fh:     # argv: <ff> <out> --iwd <main>
                fh.write("import shutil, sys\nassert sys.argv[1].endswith('mp_dome.ff') and sys.argv[3] == '--iwd'\n"
                         "shutil.copyfile(%r, sys.argv[2])\n" % os.path.join(src, "m.bin"))
            logdir, steam = os.path.join(work, "log"), os.path.join(work, "nosteam")
            os.makedirs(logdir)
            os.makedirs(steam)
            lg = os.path.join(logdir, "output_log_2026-11-27_10-00-00.txt")
            with open(lg, "w") as fh:
                fh.write("start\n")
            port = free_port()
            cmd = [sys.executable, "-I", os.path.join(HERE, "companion.py"), "--steam-root", steam, "--no-war3", "--no-rose-find",
                   "--codwaw-root", root, "--codwaw-converter", fw, "--codwaw-map-converter", fm, "--no-prewarm",
                   "--vrchat-log-dir", logdir, "--cache-dir", os.path.join(work, "cache"), "--world-allow", "wrld_ok",
                   "--port", str(port)]
            proc = subprocess.Popen(cmd, stdout=open(os.path.join(work, "companion.out"), "w"), stderr=subprocess.STDOUT)

            def log(line):
                with open(lg, "a") as fh:
                    fh.write(line + "\n")
            s = wait(port, lambda s: True, 30)
            self.assertIsNotNone(s, open(os.path.join(work, "companion.out")).read()[-2000:])
            self.assertTrue(s["ownership"].get("codwaw"))
            self.assertTrue(any(g["id"] == "codwaw" and g["found"] for g in s["games"]))
            log("Joining wrld_ok")
            self.assertIsNotNone(wait(port, lambda s: s["world_ok"], 15))
            code, body = http(port, "/index.json")
            idx = json.loads(body)
            self.assertEqual([m["name"] for m in idx["mods"]["codwaw"]["maps"]], ["mp_dome"])
            log("[GSVR-REQ] models=codwaw req=cw1")
            s = wait(port, lambda s: s["models"]["req"] == "cw1" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "ready", s["models"])
            self.assertEqual(http(port, "/pack/models.bin"), (200, wpack))
            log("[GSVR-REQ] models=codwaw.sprs.dp.colt req=cw3")          # a loadout pack: the converter gets --loadout
            s = wait(port, lambda s: s["models"]["req"] == "cw3" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "ready", s["models"])
            self.assertEqual(s["models"]["mod"], "codwaw.sprs.dp.colt")
            self.assertEqual(http(port, "/pack/models.bin"), (200, wpack))
            self.assertIn("--loadout sprs.dp.colt ", open(os.path.join(work, "argv.log")).read().splitlines()[-1])
            log("[GSVR-REQ] models=codwaw.not!a.loadout req=cw4")         # refused before any converter run
            s = wait(port, lambda s: s["models"]["req"] == "cw4" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "error", s["models"])
            log("[GSVR-REQ] map=codwaw/mp_dome req=cm1")
            s = wait(port, lambda s: s["req"] == "cm1" and s["state"] in ("ready", "error"), 30)
            self.assertEqual((s["state"], s["map"]), ("ready", "codwaw/mp_dome"), s.get("error"))
            self.assertEqual(http(port, "/pack/current.bin"), (200, mpack))
            os.remove(fw)                                           # second visit: cache hits, no converter run
            log("[GSVR-REQ] models=codwaw req=cw2")
            s = wait(port, lambda s: s["models"]["req"] == "cw2" and s["models"]["state"] in ("ready", "error"), 30)
            self.assertEqual(s["models"]["state"], "ready", s["models"])
            log("[GSVR-REQ] map=codwaw/mp_castle req=cm2")          # in MAPS but not in this install: never converted
            s = wait(port, lambda s: s["req"] == "cm2" and s["state"] in ("ready", "error"), 60)
            self.assertEqual(s["state"], "error")
        finally:
            if proc:
                proc.terminate()
                proc.wait(10)
            shutil.rmtree(work, ignore_errors=True)


class LateRescan(unittest.TestCase):
    def test_converters_created_after_a_later_rescan(self):
        """0.9.66-cod1 laptop log: the install was found by a rescan after startup -> the map was built by the GoldSrc converter"""
        import types
        import companion
        a = types.SimpleNamespace(prebuilt_dir=None, codwaw_converter=None, codwaw_map_converter=None, build_timeout=60, codwaw_lang="auto")
        st = types.SimpleNamespace(args=a, index={}, cwmodels=None, cwconv=None)
        companion.State.ensure_codwaw(st)
        self.assertIsNone(st.cwconv)                                   # not installed: nothing yet
        st.index = {codwaw.MOD: {"game_root": "/x/waw", "lang": "german", "maps": {}}}
        companion.State.ensure_codwaw(st)                              # the rescan found it
        self.assertIsInstance(st.cwmodels, codwaw.WeaponBuilder)
        self.assertIsInstance(st.cwconv, codwaw.MapConverter)
        first = st.cwconv
        companion.State.ensure_codwaw(st)
        self.assertIs(st.cwconv, first)


class ManifestlessAndPause(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)
        codwaw.STEAM_ROOTS = None

    def test_detected_without_appmanifest(self):
        """laptop log cod1: no appmanifest_10090 in the libraries -> still found by the folder scan of steamapps/common (startup too)"""
        lib = os.path.join(self.d, "SteamLibrary")
        os.makedirs(os.path.join(lib, "steamapps"))
        with open(os.path.join(lib, "steamapps", "appmanifest_10.acf"), "w") as fh:
            fh.write('"AppState" { "appid" "10" "StateFlags" "4" }')
        fake_install(os.path.join(lib, "steamapps", "common", "Call of Duty - World at War"), lang="German")
        codwaw.STEAM_ROOTS = [lib]
        orig = codwaw.reg_read
        codwaw.reg_read = lambda *a: None
        try:
            own = codwaw.ownership(None)[codwaw.MOD]
        finally:
            codwaw.reg_read = orig
        self.assertTrue(own["allowed"], own["reason"])
        self.assertEqual(own["lang"], "German")
        self.assertEqual(own["source"], "steam")
        self.assertEqual(codwaw.common_candidates(os.path.join(self.d, "nothing")), [])

    def test_models_request_retried_after_rescan(self):
        import types
        import models
        calls = []
        st = types.SimpleNamespace(lock=__import__("threading").RLock(), index={}, ownership={}, seq=0, models={}, args=types.SimpleNamespace(cache_dir="/c"))

        def rescan():
            calls.append(1)
            st.index = {codwaw.MOD: {"game_root": "/g", "lang": "german", "maps": {}}}
        st.rescan_for_codwaw = rescan

        class Conv:
            def build(self, cache, mod, root, log=print):
                return dict(path="/p", size=5, key="k", cached=False, seconds=0)
        models.run_job(st, Conv(), ("codwaw.sprs.dp", "r1"), lambda *_: None)
        self.assertEqual(calls, [1])
        self.assertEqual(st.models["state"], "ready", st.models)

    def test_pause_other_games(self):
        import types
        import companion, worlds
        st = types.SimpleNamespace(world=worlds.WORLDS["codwaw"][0], world_ok=True)
        st.world_key = lambda: companion.State.world_key(st)
        self.assertEqual(st.world_key(), "codwaw")
        pb = lambda g: companion.State.pause_background(st, g)       # noqa: E731
        self.assertTrue(pb("ro") and pb("rose") and pb("hl") and pb("cs"))
        self.assertFalse(pb("codwaw"))
        self.assertFalse(pb(None))
        st.world_ok = False
        self.assertFalse(pb("ro"))
        st.world_ok, st.world = True, "wrld_unknown"
        self.assertFalse(pb("ro"))
        st.world = None
        self.assertFalse(pb("ro"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
