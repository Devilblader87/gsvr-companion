"""OWN-CONTENT (owncontent.py): custom maps / mod folders from synthetic installs. No game data, no network.

Run: python3 -I companion/test_owncontent.py
"""
import copy, http.client, json, os, struct, sys, tempfile, threading, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import companion, owncontent, steam, ut2004                # noqa: E402


# ---------------------------------------------------------------------------------- synthetic files
def ent_text(ents):
    return "".join("{\n" + "".join('"%s" "%s"\n' % kv for kv in e.items()) + "}\n" for e in ents)


def bsp(ents, textures=(), version=30, swap=False, break_lump=False):
    """minimal GoldSrc BSP: entity lump + miptex lump; textures = [(name, embedded bool)]"""
    et = ent_text(ents).encode("latin-1") + b"\0"
    n = len(textures)
    tex = struct.pack("<i", n)
    offs, blobs, o = [], b"", 4 + 4 * n
    for name, embedded in textures:
        offs.append(o)
        b = name.encode().ljust(16, b"\0") + struct.pack("<2I4I", 16, 16, 40 if embedded else 0, 0, 0, 0)
        blobs += b
        o += len(b)
    tex += struct.pack("<%di" % n, *offs) + blobs
    planes = b"\0" * 20
    head_len = 4 + 15 * 8
    lumps = [b""] * 15
    lumps[0], lumps[1], lumps[2] = et, planes, tex
    if swap:
        lumps[0], lumps[1] = lumps[1], lumps[0]
    out, body, pos = struct.pack("<i", version), b"", head_len
    for i, l in enumerate(lumps):
        ln = len(l) + (1 << 20 if break_lump and i == 2 else 0)
        out += struct.pack("<ii", pos, ln)
        body += l
        pos += len(l)
    return out + body


def wad(names):
    d = b"".join(struct.pack("<iiibbh", 12, 0, 0, 0x43, 0, 0) + n.encode().ljust(16, b"\0") for n in names)
    return b"WAD3" + struct.pack("<ii", len(names), 12) + d


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def cidx(v):
    neg = v < 0
    v = abs(v)
    b = (0x80 if neg else 0) | (v & 0x3f)
    v >>= 6
    if v:
        b |= 0x40
    out = bytearray([b])
    while v:
        c = v & 0x7f
        v >>= 7
        out.append(c | (0x80 if v else 0))
    return bytes(out)


def ut_pkg(imports=("Engine",), player_starts=1, guid=b"\x11" * 16):
    """minimal UE2 package: top-level package imports, the class PlayerStart imported from Engine, n PlayerStart exports"""
    names = ["None", "Package", "Class", "Core", "PlayerStart", "PlayerStart0"] + list(imports)
    nt = b"".join(cidx(len(n) + 1) + n.encode() + b"\0" + struct.pack("<I", 0) for n in names)
    imp = b""
    for p in imports:                                    # import k: Core.Package <p> (top level)
        imp += cidx(3) + cidx(1) + struct.pack("<i", 0) + cidx(names.index(p))
    eng = -(list(imports).index("Engine") + 1) if "Engine" in imports else 0
    imp += cidx(3) + cidx(2) + struct.pack("<i", eng) + cidx(4)          # Core.Class Engine.PlayerStart
    ps = -(len(imports) + 1)
    exp = b"".join(cidx(ps) + cidx(0) + struct.pack("<i", 0) + cidx(5) + struct.pack("<I", 0) + cidx(0) for _ in range(player_starts))
    head_len = 64
    no, io, eo = head_len, head_len + len(nt), head_len + len(nt) + len(imp)
    head = struct.pack("<IHHI6I", owncontent.UT_TAG, 128, 29, 0, len(names), no, player_starts, eo, len(imports) + 1, io) + guid
    return head.ljust(head_len, b"\0") + nt + imp + exp


def gsv3(verts, idx):
    """header + vertex / index arrays as owncontent.deep_check reads them (not a loadable pack)"""
    head = b"GSV3" + struct.pack("<3i", 64, len(verts) // 11, len(idx))
    return head.ljust(64, b"\0") + struct.pack("<%df" % len(verts), *verts) + struct.pack("<%di" % len(idx), *idx)


SP = {"classname": "info_player_start", "origin": "0 0 0"}
DM = {"classname": "info_player_deathmatch", "origin": "0 0 0"}
WORLD = {"classname": "worldspawn", "wad": "\\half-life\\valve\\halflife.wad;\\x\\mymap.wad", "skyname": "mysky"}


def install(td):
    """a GoldSrc root with valve + cstrike + gearbox and four mod folders"""
    r = os.path.join(td, "Half-Life")
    write(os.path.join(r, "hl.exe"))
    write(os.path.join(r, "valve", "liblist.gam"), 'game "Half-Life"\ngamedll "dlls\\hl.dll"\n')
    write(os.path.join(r, "valve", "dlls", "hl.dll"), b"HLDLL" * 100)
    write(os.path.join(r, "valve", "cl_dlls", "client.dll"), b"CLIENT" * 50)
    write(os.path.join(r, "valve", "halflife.wad"), wad(["stock1"]))
    for n in ("c1a0", "c2a4e1", "t0a0b1", "crossfire"):
        write(os.path.join(r, "valve", "maps", n + ".bsp"), bsp([WORLD, SP]))
    write(os.path.join(r, "valve", "maps", "my_dm.bsp"), bsp([{"classname": "worldspawn"}, DM, SP]))
    write(os.path.join(r, "valve_addon", "maps", "addon_map.bsp"), bsp([{"classname": "worldspawn"}, DM]))
    write(os.path.join(r, "cstrike", "dlls", "mp.dll"), b"CSDLL" * 100)
    write(os.path.join(r, "cstrike", "maps", "de_dust2.bsp"), bsp([WORLD, SP, DM]))
    write(os.path.join(r, "cstrike_downloads", "maps", "de_custom.bsp"), bsp([{"classname": "worldspawn"}, SP, DM]))
    write(os.path.join(r, "cstrike_downloads", "maps", "de_dust2.bsp"), bsp([WORLD, SP, DM]))      # stock name in a custom folder
    write(os.path.join(r, "cstrike", "maps", "aim_oneteam.bsp"), bsp([{"classname": "worldspawn"}, SP]))
    write(os.path.join(r, "gearbox", "maps", "base_extra.bsp"), bsp([{"classname": "worldspawn"}, SP]))
    write(os.path.join(r, "gearbox_addon", "maps", "of_extra.bsp"), bsp([{"classname": "worldspawn"}, SP]))
    # mods
    write(os.path.join(r, "mappack", "liblist.gam"), 'game "My Map Pack"\ntype "singleplayer_only"\n// no dll\n')
    write(os.path.join(r, "mappack", "maps", "pack1.bsp"), bsp([{"classname": "worldspawn"}, SP]))
    write(os.path.join(r, "mappack", "maps", "broken.bsp"), b"\x1e\0\0\0junk")
    write(os.path.join(r, "mappack", "maps", "nospawn.bsp"), bsp([{"classname": "worldspawn"}]))
    write(os.path.join(r, "copydll", "liblist.gam"), 'game "Copy Mod"\ngamedll "dlls\\hl.dll"\ngamedll_linux "dlls/hl.so"\n')
    write(os.path.join(r, "copydll", "dlls", "hl.dll"), b"HLDLL" * 100)
    write(os.path.join(r, "copydll", "cl_dlls", "client.dll"), b"OTHERCLIENT")
    write(os.path.join(r, "copydll", "maps", "copy1.bsp"), bsp([{"classname": "worldspawn"}, DM]))
    write(os.path.join(r, "owndll", "liblist.gam"), 'game "Own Rules"\ngamedll "dlls\\own.dll"\n')
    write(os.path.join(r, "owndll", "dlls", "own.dll"), b"DIFFERENT")
    write(os.path.join(r, "owndll", "maps", "own1.bsp"), bsp([{"classname": "worldspawn"}, SP]))
    write(os.path.join(r, "nodllfile", "liblist.gam"), 'game "Half Installed"\ngamedll "dlls\\gone.dll"\n')
    write(os.path.join(r, "csmod", "liblist.gam"), 'game "CS Pack"\nfallback_dir "cstrike"\n')
    write(os.path.join(r, "csmod", "maps", "cs_pack.bsp"), bsp([{"classname": "worldspawn"}, SP, DM]))
    return r


def own_idx(root, mods=("valve", "cstrike", "gearbox")):
    own = steam.ownership_manual(root, set(mods))
    return own, steam.build_index(own)


class Stock(unittest.TestCase):
    def test_table(self):
        sk = owncontent.stock_kind
        self.assertEqual(sk("valve", "c1a0", "valve"), "stock")
        self.assertEqual(sk("valve", "c2a4e1", "valve"), "stock")
        self.assertEqual(sk("valve", "hldemo2", "valve"), "stock")
        self.assertEqual(sk("valve", "crossfire", "valve_downloads"), "stock")       # stock wherever it lies
        self.assertEqual(sk("valve", "my_dm", "valve"), "custom")
        self.assertEqual(sk("cstrike", "de_dust2", "cstrike_downloads"), "stock")
        self.assertEqual(sk("cstrike", "de_custom", "cstrike"), "custom")
        self.assertEqual(sk("gearbox", "anything", "gearbox"), "stock")              # no full list: base folder = stock
        self.assertEqual(sk("gearbox", "anything", "gearbox_addon"), "custom")
        self.assertEqual(sk("cstrike", "de_extra", "cstrike", frozenset(["de_extra"])), "stock")


class Mods(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = install(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_liblist(self):
        ll = owncontent.parse_liblist('// c\ngame "A B"\nGameDLL "dlls\\x.dll"\ntype multiplayer_only\nbad line here "q\n')
        self.assertEqual(ll["game"], "A B")
        self.assertEqual(ll["gamedll"], "dlls\\x.dll")
        self.assertEqual(ll["type"], "multiplayer_only")

    def test_classify(self):
        c = lambda f, allowed=frozenset(("valve", "cstrike")): owncontent.classify_mod(self.root, f, allowed)   # noqa: E731
        m = c("mappack")
        self.assertTrue(m["supported"])
        self.assertEqual((m["rules"], m["title"], m["mode"]), ("hl", "My Map Pack", "sp"))
        m = c("copydll")
        self.assertTrue(m["supported"])
        self.assertEqual(m["rules"], "hl")
        self.assertIn("copy of the installed Half-Life", m["reason"])
        self.assertIn("own client DLL", m["note"])
        m = c("owndll")
        self.assertFalse(m["supported"])
        self.assertIn("own game DLL (dlls/own.dll)", m["reason"])
        m = c("nodllfile")
        self.assertFalse(m["supported"])
        self.assertIn("not in the folder", m["reason"])
        m = c("csmod")
        self.assertEqual((m["supported"], m["rules"]), (True, "cs"))
        m = c("csmod", frozenset(("valve",)))                # Counter-Strike not owned / allowed
        self.assertFalse(m["supported"])
        self.assertIn("needs Counter-Strike", m["reason"])

    def test_changed_dll_is_own(self):
        write(os.path.join(self.root, "copydll", "dlls", "hl.dll"), b"HLDLL" * 99 + b"PATCH")      # same size, other bytes
        self.assertFalse(owncontent.classify_mod(self.root, "copydll")["supported"])


class BspReport(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = install(self.td.name)
        self.m = os.path.join(self.root, "valve_addon", "maps")

    def tearDown(self):
        self.td.cleanup()

    def rep(self, data, mod="valve", rules="hl", name="t.bsp"):
        return owncontent.bsp_report(write(os.path.join(self.m, name), data), self.root, mod, rules)

    def test_ok_and_modes(self):
        r = self.rep(bsp([{"classname": "worldspawn"}, SP, DM, {"classname": "info_player_coop"}]))
        self.assertEqual((r["ok"], r["modes"], r["missing_n"]), (True, ["sp", "dm", "coop"], 0))

    def test_missing_files_are_named(self):
        ents = [WORLD, DM, {"classname": "ambient_generic", "message": "ambience/custom.wav"},
                {"classname": "cycler", "model": "models/custom.mdl"}, {"classname": "env_sprite", "model": "sprites/custom.spr"}]
        r = self.rep(bsp(ents, [("stock1", False), ("lost1", False), ("inside", True)]))
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(r["missing"]), sorted(["wad mymap.wad", "texture lost1", "sky mysky", "sound/ambience/custom.wav",
                                                        "models/custom.mdl", "sprites/custom.spr"]))
        # the player adds the files (any letter case, any content folder): the report is clean
        write(os.path.join(self.root, "valve_addon", "MyMap.WAD"), wad(["LOST1"]))
        for s in ("bk", "dn", "ft", "lf", "rt", "up"):
            write(os.path.join(self.root, "valve_downloads", "gfx", "env", "mysky%s.tga" % s))
        write(os.path.join(self.root, "valve", "Sound", "Ambience", "custom.WAV"))
        write(os.path.join(self.root, "valve_addon", "models", "custom.mdl"))
        write(os.path.join(self.root, "valve_addon", "sprites", "custom.spr"))
        r = self.rep(bsp(ents, [("stock1", False), ("lost1", False), ("inside", True)]))
        self.assertEqual((r["ok"], r["missing"]), (True, []))

    def test_missing_list_is_bounded_but_counted(self):
        ents = [{"classname": "worldspawn"}, DM] + [{"classname": "ambient_generic", "message": "a/s%d.wav" % i} for i in range(40)]
        r = self.rep(bsp(ents))
        self.assertEqual((len(r["missing"]), r["missing_n"]), (owncontent.MAX_MISSING, 40))

    def test_refused(self):
        self.assertIn("BSP version 29", self.rep(bsp([SP], version=29))["why"])
        self.assertIn("too small", self.rep(b"\x1e\0\0\0junk")["why"])
        self.assertIn("outside the file", self.rep(bsp([SP], break_lump=True))["why"])
        self.assertEqual(self.rep(bsp([{"classname": "worldspawn"}]))["why"], "no player spawn point")
        self.assertEqual(self.rep(bsp([]))["why"], "the map has no entities")
        self.assertEqual(self.rep(bsp([{"classname": "worldspawn"}, SP]), "cstrike", "cs")["why"], "no spawn points for both teams")
        self.assertTrue(self.rep(bsp([{"classname": "worldspawn"}, SP, DM]), "cstrike", "cs")["ok"])
        self.assertTrue(self.rep(bsp([{"classname": "info_player_teamspawn"}]), "tfc", "any")["ok"])
        self.assertFalse(owncontent.bsp_report(os.path.join(self.m, "nofile.bsp"), self.root, "valve")["ok"])
        for r in (self.rep(b""), self.rep(os.urandom(4096))):
            self.assertFalse(r["ok"])
            self.assertTrue(r["why"])

    def test_blue_shift_lump_order(self):
        r = self.rep(bsp([{"classname": "worldspawn"}, SP], swap=True))
        self.assertEqual((r["ok"], r["modes"]), (True, ["sp"]))

    def test_fuzz_never_raises(self):
        base = bytearray(bsp([WORLD, SP, DM], [("a", False), ("b", True)]))
        import random
        rnd = random.Random(7)
        for i in range(300):
            b = bytearray(base)
            for _ in range(rnd.randint(1, 6)):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            r = self.rep(bytes(b[:rnd.randint(0, len(b))] if i % 3 == 0 else b))
            self.assertIn("ok", r)


class Scan(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = install(self.td.name)
        self.cache = os.path.join(self.td.name, "cache")
        os.makedirs(self.cache)

    def tearDown(self):
        self.td.cleanup()

    def scanner(self):
        own, idx = own_idx(self.root)
        before = copy.deepcopy(idx)
        sc = owncontent.Scanner(self.cache, lambda *a: None, pause=0)
        sc.set_content(owncontent.scan(own, idx), background=False)
        self.assertEqual(idx, before)                        # the scan never changes the index
        return sc, own, idx

    def groups(self, sc):
        j = sc.custom_json()
        json.dumps(j)
        return {g["game"]: g for g in j["groups"]}

    def test_groups(self):
        sc, _own, _idx = self.scanner()
        g = self.groups(sc)
        self.assertEqual(sc.custom_json()["pending"], 0)
        self.assertEqual([r["name"] for r in g["valve"]["maps"]], ["addon_map", "my_dm"])
        self.assertEqual([r["spec"] for r in g["cstrike"]["maps"]], ["cstrike/aim_oneteam", "cstrike/de_custom"])   # de_dust2 stays stock in _downloads
        self.assertEqual([r["name"] for r in g["gearbox"]["maps"]], ["of_extra"])
        self.assertEqual((g["valve"]["kind"], g["valve"]["rules"], g["cstrike"]["rules"]), ("maps", "hl", "cs"))
        rows = {r["name"]: r for r in g["cstrike"]["maps"]}
        self.assertTrue(rows["de_custom"]["ok"])
        self.assertEqual((rows["aim_oneteam"]["ok"], rows["aim_oneteam"]["why"]), (False, "no spawn points for both teams"))
        self.assertEqual((g["mappack"]["kind"], g["mappack"]["supported"], g["mappack"]["rules"], g["mappack"]["mode"]), ("mod", True, "hl", "sp"))
        rows = {r["name"]: r for r in g["mappack"]["maps"]}
        self.assertEqual((rows["pack1"]["ok"], rows["pack1"]["spec"], rows["pack1"]["modes"]), (True, "mappack/pack1", ["sp"]))
        self.assertFalse(rows["broken"]["ok"])
        self.assertEqual(rows["nospawn"]["why"], "no player spawn point")
        self.assertEqual((g["owndll"]["supported"], g["owndll"]["maps"]), (False, []))
        self.assertIn("own game DLL", g["owndll"]["reason"])
        self.assertFalse(g["nodllfile"]["supported"])
        self.assertEqual(g["csmod"]["rules"], "cs")
        self.assertEqual(sorted(sc.custom_index()), ["copydll", "csmod", "mappack"])     # only supported mods can be requested

    def test_filtered_ownership(self):                       # --mods valve: Counter-Strike content is not listed, the CS mod is not offered
        own, idx = own_idx(self.root, ("valve",))
        sc = owncontent.Scanner(None, lambda *a: None, pause=0)
        sc.set_content(owncontent.scan(own, idx), background=False)
        g = self.groups(sc)
        self.assertNotIn("cstrike", g)
        self.assertFalse(g["csmod"]["supported"])
        self.assertNotIn("csmod", sc.custom_index())

    def test_report_cache(self):
        sc, own, idx = self.scanner()
        self.assertTrue(os.path.isfile(os.path.join(self.cache, owncontent.CACHE_FILE)))
        real, calls = owncontent.bsp_report, []
        owncontent.bsp_report = lambda *a, **k: calls.append(a[0]) or real(*a, **k)
        try:
            sc2 = owncontent.Scanner(self.cache, lambda *a: None, pause=0)
            sc2.set_content(owncontent.scan(own, idx), background=False)
            self.assertEqual(calls, [])                      # every report came from the cache file
            self.assertEqual(sc2.custom_json()["groups"], sc.custom_json()["groups"])
            p = os.path.join(self.root, "mappack", "maps", "nospawn.bsp")
            write(p, bsp([{"classname": "worldspawn"}, SP, {"classname": "light"}]))          # the player fixes the map
            own, idx = own_idx(self.root)
            sc2.set_content(owncontent.scan(own, idx), background=False)
            self.assertEqual(calls, [p])
            self.assertTrue(sc2.row("mappack/nospawn")[1]["ok"])
        finally:
            owncontent.bsp_report = real

    def test_background_thread(self):
        own, idx = own_idx(self.root)
        sc = owncontent.Scanner(None, lambda *a: None, pause=0)
        sc.set_content(owncontent.scan(own, idx))
        self.assertTrue(sc.wait(20))
        self.assertTrue(sc.row("valve/my_dm")[1]["ok"])

    def test_gate_and_pack_check(self):
        sc, _own, _idx = self.scanner()
        sc.gate("mappack", "pack1")
        with self.assertRaisesRegex(RuntimeError, "cannot be offered: no player spawn point"):
            sc.gate("mappack", "nospawn")
        sc.gate("valve", "my_dm")
        sc.gate("valve", "c1a0")                             # not a custom row: never judged
        good = write(os.path.join(self.td.name, "good.bin"), gsv3([0.5] * 33, [0, 1, 2]))
        nan = write(os.path.join(self.td.name, "nan.bin"), gsv3([0.5] * 32 + [float("nan")], [0, 1, 2]))
        inf = write(os.path.join(self.td.name, "inf.bin"), gsv3([float("inf")] + [0.5] * 32, [0, 1, 2]))
        oor = write(os.path.join(self.td.name, "oor.bin"), gsv3([0.5] * 33, [0, 1, 3]))
        other = write(os.path.join(self.td.name, "other.bin"), b"GUP1" + b"\0" * 100)
        self.assertEqual(owncontent.deep_check(good), "")
        self.assertEqual(owncontent.deep_check(other), "")
        self.assertIn("non-finite", owncontent.deep_check(nan))
        self.assertIn("non-finite", owncontent.deep_check(inf))
        self.assertIn("indices", owncontent.deep_check(oor))
        self.assertEqual(sc.note_pack("mappack/pack1", good, enforce=True), "")
        self.assertEqual(sc.row("mappack/pack1")[1]["pack"], "ok")
        with self.assertRaisesRegex(RuntimeError, "failed the pack check"):
            sc.note_pack("mappack/pack1", oor, enforce=True)
        self.assertTrue(sc.row("mappack/pack1")[1]["pack"].startswith("bad: "))
        self.assertTrue(sc.note_pack("valve/my_dm", nan))    # a known game's map: recorded, never refused
        self.assertEqual(sc.note_pack("valve/c1a0", nan), "")       # not a custom row


class Ut(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        r = self.root = os.path.join(self.td.name, "UT2004")
        for d, f in (("Textures", "StockTex.utx"), ("StaticMeshes", "StockMesh.usx"), ("System", "Engine.u"), ("System", "Core.u"), ("Sounds", "Snd.uax")):
            write(os.path.join(r, d, f))
        write(os.path.join(r, "Maps", "DM-Stock.ut2"), ut_pkg(("Engine", "StockTex"), guid=b"\x22" * 16))
        write(os.path.join(r, "Maps", "DM-StockByGuid.ut2"), ut_pkg(("Engine",), guid=bytes(range(16))))
        write(os.path.join(r, "Maps", "DM-Mine.ut2"), ut_pkg(("Engine", "StockTex", "StockMesh")))
        write(os.path.join(r, "Maps", "DM-NeedsPack.ut2"), ut_pkg(("Engine", "MyTexPack", "Snd")))
        write(os.path.join(r, "Maps", "DM-NoStart.ut2"), ut_pkg(("Engine",), player_starts=0))
        write(os.path.join(r, "Maps", "DM-Junk.ut2"), b"not a package")
        write(os.path.join(r, "Maps", "CTF-Mine.ut2"), ut_pkg(("Engine",)))
        write(os.path.join(r, "Maps", "DM-Bad Name!.ut2"), ut_pkg(("Engine",)))
        by_md5 = ut_pkg(("Engine", "StockTex"), guid=b"\x33" * 16)
        write(os.path.join(r, "Maps", "DM-StockByMd5.ut2"), by_md5)
        write(os.path.join(r, "Maps", "CTF-StockByMd5.ut2"), by_md5 + b"\0")
        import hashlib
        a, b, c, d = struct.unpack("<4I", bytes(range(16)))
        # the real file is a binary package holding id strings; the reader only looks for file names and 32-digit hex tokens
        self.md5 = "DM-Stock.ut2 0123456789abcdef0123456789abcdef\n\x21%08X%08X%08X%08X\0\x21ffffffffffffffffffffffffffffffff\0\x21%s\0\x21%s\0" % (
            a, b, c, d, hashlib.md5(by_md5).hexdigest().upper(), hashlib.md5(by_md5 + b"\0").hexdigest())

    def tearDown(self):
        self.td.cleanup()

    def scan(self):
        own = {"ut2004": {"allowed": True, "game_root": self.root}}
        sc = owncontent.Scanner(None, lambda *a: None, pause=0)
        sc.set_content(owncontent.scan(own, ut2004.build_index(own)), background=False)
        return {g["game"]: g for g in sc.custom_json()["groups"]}

    def test_package_reader(self):
        p = owncontent.ut_package(os.path.join(self.root, "Maps", "DM-Mine.ut2"))
        self.assertEqual((p["ver"], p["imports"], p["classes"]), (128, ["engine", "stocktex", "stockmesh"], {"PlayerStart": 1}))
        with self.assertRaises(ValueError):
            owncontent.ut_package(os.path.join(self.root, "Maps", "DM-Junk.ut2"))
        data = ut_pkg(("Engine", "A", "B"))
        import random
        rnd = random.Random(3)
        for i in range(300):                                 # damaged packages: a reason, never a crash
            b = bytearray(data)
            for _ in range(rnd.randint(1, 5)):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            path = write(os.path.join(self.td.name, "f.ut2"), bytes(b[:rnd.randint(0, len(b))] if i % 3 == 0 else b))
            try:
                owncontent.ut_package(path)
            except ValueError:
                pass

    def test_stock_names_need_no_packages_md5(self):
        for n in ("DM-Antalus", "CTF-FaceClassic", "ONS-Torlan", "Entry"):          # the game's own maps: by name, whatever the file holds
            write(os.path.join(self.root, "Maps", n + ".ut2"), ut_pkg(("Engine",), guid=os.urandom(16)))
        g = self.scan()["ut2004"]
        names = [r["name"] for r in g["maps"]]
        self.assertEqual(len(names), 10)                     # without the id list the three test "stock" files count as custom too
        for n in ("dm-antalus", "ctf-faceclassic", "ons-torlan", "entry"):
            self.assertNotIn(n, names)
        self.assertIn("dm-mine", names)
        self.assertEqual(len(owncontent.UT_STOCK), 131)

    def test_custom_group(self):
        write(os.path.join(self.root, "System", "Packages.md5"), self.md5)
        g = self.scan()["ut2004"]
        rows = {r["name"]: r for r in g["maps"]}
        self.assertNotIn("dm-stock", rows)
        self.assertNotIn("dm-stockbyguid", rows)
        self.assertNotIn("dm-stockbymd5", rows)              # hidden by the background check: its MD5 is on the install's list
        self.assertNotIn("ctf-stockbymd5", rows)
        self.assertEqual(len(rows), 6)
        self.assertEqual((rows["dm-mine"]["ok"], rows["dm-mine"]["spec"], rows["dm-mine"]["missing"]), (True, "ut2004.dm-mine", []))
        self.assertEqual((rows["dm-needspack"]["ok"], rows["dm-needspack"]["missing"]), (True, ["package mytexpack"]))
        self.assertEqual((rows["dm-nostart"]["ok"], rows["dm-nostart"]["why"]), (False, "no player start in the map"))
        self.assertFalse(rows["dm-junk"]["ok"])
        self.assertEqual((rows["ctf-mine"]["ok"], rows["ctf-mine"]["why"]), (False, "game type not supported yet (Capture the Flag)"))
        self.assertIn("cannot be requested", rows["dm-bad name!"]["why"])
        self.assertEqual(g["rules"], "ut2004-dm")
        self.assertTrue(all("stock" not in r for r in g["maps"]))

    def test_stock_list_that_does_not_match_the_install_lists_nothing(self):
        """fail safe (seen on a real install: only 1 of 131 maps matched by package id): when more than half of an install's
        maps would be 'custom', the stock list is not trusted and no map is listed"""
        for i in range(24):
            write(os.path.join(self.root, "Maps", "DM-Retail%02d.ut2" % i), ut_pkg(("Engine",), guid=bytes([i + 40]) * 16))
        write(os.path.join(self.root, "System", "Packages.md5"), self.md5)
        g = self.scan()["ut2004"]
        self.assertEqual(g["maps"], [])
        self.assertIn("only 4 of this install's 34 maps are known stock maps", g["note"])
        # the same install with a list that knows its maps: the custom ones are listed again
        ids = "".join("\x21%08X%08X%08X%08X\0" % struct.unpack("<4I", bytes([i + 40]) * 16) for i in range(24))
        write(os.path.join(self.root, "System", "Packages.md5"), self.md5 + ids)
        g = self.scan()["ut2004"]
        self.assertEqual(len(g["maps"]), 6)
        self.assertEqual(g["note"], "")


class Companion(unittest.TestCase):
    """the wiring in companion.py: index.json untouched, custom mod maps resolve, /custom.json answers"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = install(self.td.name)
        own, idx = own_idx(self.root)
        st = companion.State.__new__(companion.State)
        st.lock, st.index, st.ownership, st.index_rev = threading.RLock(), idx, own, 3
        st.last_miss_rescan = 1e18                           # no rescan on a miss in this test
        st.args = types.SimpleNamespace(cache_dir=None, http_log=None)
        self.before = json.dumps(st.index_json(), separators=(",", ":"))
        st.own_content = owncontent.Scanner(None, lambda *a: None, pause=0)
        st.own_content.set_content(owncontent.scan(own, idx), background=False)
        self.st = st

    def tearDown(self):
        self.td.cleanup()

    def test_index_json_byte_identical(self):
        self.assertEqual(json.dumps(self.st.index_json(), separators=(",", ":")), self.before)
        self.assertNotIn("mappack", self.st.index)

    def test_resolve(self):
        mod, name, e, m = self.st.resolve("mappack/pack1")
        self.assertEqual((mod, name, e["game_root"], m["dir"]), ("mappack", "pack1", self.root, "mappack"))
        self.assertTrue(m["path"].endswith(os.path.join("mappack", "maps", "pack1.bsp")))
        self.assertEqual(self.st.resolve("valve/c1a0")[3]["dir"], "valve")           # known games: as before
        self.assertEqual(self.st.resolve("cstrike/de_custom")[3]["dir"], "cstrike_downloads")
        with self.assertRaisesRegex(RuntimeError, "not supported yet: own game DLL"):
            self.st.resolve("owndll/own1")
        with self.assertRaisesRegex(RuntimeError, "map 'mappack/nope' not found"):
            self.st.resolve("mappack/nope")
        with self.assertRaisesRegex(RuntimeError, "not allowed"):
            self.st.resolve("nosuchmod/x")

    def test_state_without_scanner(self):                    # older test doubles / prebuilt mode: nothing breaks
        del self.st.own_content
        self.assertEqual(json.dumps(self.st.index_json(), separators=(",", ":")), self.before)
        with self.assertRaisesRegex(RuntimeError, "not allowed"):
            self.st.resolve("mappack/pack1")
        self.st.scan_own_content({}, {})

    def test_worker_gate_and_pack_check(self):
        """the real request worker with a stand-in converter: a custom mod folder's map goes through the offer gate and the
        deep pack check; a known game's custom map is built and served exactly as before (the check is only recorded)"""
        st = self.st
        st.changed, st.seq = threading.Condition(st.lock), 0
        st.jobs, st.wake, st.neighbors = {"current": None, "next": None}, threading.Event(), []
        st.args.no_war3, st.args.cache_dir = True, os.path.join(self.td.name, "cache")
        os.makedirs(st.args.cache_dir)
        st.cs_sharer = st.sharer = st.w3conv = None
        st.gp_failures = types.SimpleNamespace(forget=lambda *a: None, remember=lambda *a: None)

        class Conv:
            def __init__(self, data):
                self.data, self.calls = data, []

            def build(self, cache_dir, mod, name, bsp_path, game_root, mod_dir, log=print, extra=()):
                self.calls.append((mod, name, os.path.basename(mod_dir), os.path.basename(bsp_path)))
                p = write(os.path.join(cache_dir, "%s-%s.bin" % (mod, name)), self.data)
                return dict(path=p, size=len(self.data), key="k", cached=False, seconds=0.0)

        def run(spec, conv):
            import time
            st.slots = {s: {"state": "idle", "map": None, "req": None, "size": 0, "key": None, "error": None, "path": None} for s in ("current", "next")}
            stop = threading.Event()
            st.jobs["current"] = (spec, "r1", None, None)
            st.wake.set()
            t = threading.Thread(target=st.worker, args=(conv, stop), daemon=True)
            t.start()
            t0 = time.time()
            while st.slots["current"]["state"] not in ("ready", "error") and time.time() - t0 < 10:
                time.sleep(0.01)
            stop.set()
            st.wake.set()
            t.join(5)
            return dict(st.slots["current"])
        good, bad = gsv3([0.5] * 33, [0, 1, 2]), gsv3([0.5] * 33, [0, 1, 9])
        c = Conv(good)
        s = run("mappack/pack1", c)
        self.assertEqual((s["state"], s["map"], c.calls), ("ready", "mappack/pack1", [("mappack", "pack1", "mappack", "pack1.bsp")]))
        self.assertEqual(st.own_content.row("mappack/pack1")[1]["pack"], "ok")
        c = Conv(good)
        s = run("mappack/nospawn", c)
        self.assertEqual((s["state"], c.calls), ("error", []))                 # refused before any build
        self.assertIn("cannot be offered: no player spawn point", s["error"])
        c = Conv(bad)
        s = run("mappack/pack1", c)
        self.assertEqual((s["state"], s["path"]), ("error", None))             # a bad pack of a custom mod is never served
        self.assertIn("failed the pack check", s["error"])
        c = Conv(good)
        s = run("owndll/own1", c)
        self.assertEqual((s["state"], c.calls), ("error", []))
        self.assertIn("not supported yet: own game DLL", s["error"])
        c = Conv(bad)                                                           # Bestandsschutz: known game = old behaviour
        s = run("valve/my_dm", c)
        self.assertEqual((s["state"], s["map"], c.calls), ("ready", "valve/my_dm", [("valve", "my_dm", "valve", "my_dm.bsp")]))
        self.assertTrue(st.own_content.row("valve/my_dm")[1]["pack"].startswith("bad: "))
        c = Conv(bad)
        s = run("valve/c1a0", c)
        self.assertEqual(s["state"], "ready")

    def test_http(self):
        self.st.world_ok = True
        self.st.note_world_contact = lambda *a: None
        srv = companion.Server(("127.0.0.1", 0), companion.make_handler(self.st))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def get(path):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", path, headers={"Host": "127.0.0.1:%d" % port})
            r = c.getresponse()
            out = r.status, r.read()
            c.close()
            return out
        try:
            code, body = get("/custom.json")
            j = json.loads(body)
            self.assertEqual((code, j["v"], j["pending"]), (200, 1, 0))
            self.assertIn("mappack", [g["game"] for g in j["groups"]])
            self.assertNotIn(self.root.encode(), body)                      # no install path leaves the companion
            self.assertNotIn(b"path", body)
            code, body = get("/index.json")
            self.assertEqual((code, body.decode()), (200, self.before))
            self.st.world_ok = False
            self.assertEqual(get("/custom.json")[0], 403)                   # --world-allow applies
            self.st.world_ok = True
            del self.st.own_content
            self.assertEqual(json.loads(get("/custom.json")[1])["groups"], [])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
