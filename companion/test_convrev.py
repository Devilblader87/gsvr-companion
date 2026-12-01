"""comp-conv (0.9.67-beta.6): the converter update guarantee for CoD WaW + NFSU2 on the FROZEN build (a frozen beta.5 had no *_SOURCE.txt: constant
cache keys, old packs served for ever) - key changes, converter revision, minrev= request guard, hub "stale", status "conv".

Run: cd companion && python3 -m unittest test_convrev      (no game files, no network, fake builders only)"""
import os, shutil, sys, tempfile, threading, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, HERE)
import codprebuild, codwaw, hubstatus, nfsprebuild, nfsu2          # noqa: E402

CV, WV = "v-aaaaaaaaaaaa-z820e0bef", "v-bbbbbbbbbbbb"      # current map (with the z-fighting tail) / weapon version
OLD_M, OLD_W = "v-111111111111-z820e0bef", "v-222222222222"


def touch(d, fn):
    with open(os.path.join(d, fn), "wb") as fh:
        fh.write(b"x")


class Keys(unittest.TestCase):
    def test_fallback_key_changes_with_every_converter_file(self):
        """no *_SOURCE.txt (frozen beta.5): any change of any converter file = a new cache key, for CoD and NFS"""
        for mod, files, fn in ((codwaw, (codwaw.WEAPON_CONVERTER, "t4_schema.py", "waw_grip.py"), codwaw.source_version),
                               (nfsu2, (nfsu2.CONVERTER, "nfsu2_race.py"), nfsu2.source_version)):
            d = tempfile.mkdtemp(prefix="convkey")
            try:
                for f in files:
                    shutil.copy(os.path.join(TOOLS, f), d)
                v1 = fn(d)
                self.assertNotIn("unknown", v1)
                with open(os.path.join(d, files[-1]), "ab") as fh:
                    fh.write(b"\n# update\n")
                self.assertNotEqual(v1, fn(d), mod.__name__)
            finally:
                shutil.rmtree(d, ignore_errors=True)

    def test_frozen_spec_bundles_both_source_files(self):
        spec = open(os.path.join(HERE, "packaging", "gsvr.spec")).read()
        self.assertIn("codwaw_SOURCE.txt", spec)
        self.assertIn("nfsu2_SOURCE.txt", spec)
        for f in (codwaw.SOURCE_FILE, nfsu2.SOURCE_FILE):
            self.assertTrue(os.path.isfile(os.path.join(TOOLS, f)), f)


class Rev(unittest.TestCase):
    def test_real_revisions(self):
        self.assertGreaterEqual(codwaw.conv_rev(TOOLS), 19)
        self.assertGreaterEqual(nfsu2.conv_rev(TOOLS), 5)
        self.assertEqual(codwaw.conv_rev(tempfile.mkdtemp(prefix="norev")), 0)
        self.assertEqual(nfsu2.conv_rev(tempfile.mkdtemp(prefix="norev")), 0)

    def test_parsed_from_the_converter_source(self):
        d = tempfile.mkdtemp(prefix="rev")
        try:
            with open(os.path.join(d, codwaw.WEAPON_CONVERTER), "w") as fh:
                fh.write('VERSION = "cwp-1.0"\nPACK_REV = 42               # 42: notes\n')
            with open(os.path.join(d, nfsu2.CONVERTER), "w") as fh:
                fh.write('VERSION = "nfsu2pack-9"\nPACK_REV = 1\n')
            self.assertEqual((codwaw.conv_rev(d), nfsu2.conv_rev(d)), (42, 9))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class MinRev(unittest.TestCase):
    def state(self, revs):
        import companion
        st = types.SimpleNamespace(conv_revs=revs, seq=0, models={"state": "idle", "req": None, "error": None},
                                   slots={"current": {"state": "idle"}, "next": {"state": "idle"}})
        st.changed = threading.Condition()
        return companion, st

    def reject(self, st, key, cmd, slot=None):
        import companion
        orig = companion.log
        companion.log = lambda *_a: None
        try:
            return companion.State.minrev_reject(st, key, cmd, slot)
        finally:
            companion.log = orig

    def test_old_converter_is_rejected_not_served(self):
        _c, st = self.state({"codwaw": 19, "nfsu2": 5})
        self.assertTrue(self.reject(st, "models", {"models": "nfsu2.car.350z", "req": "r1", "minrev": "6"}))
        self.assertEqual((st.models["state"], st.models["req"]), ("error", "r1"))
        self.assertIn("update the GSVR companion", st.models["error"])
        self.assertEqual(st.seq, 1)
        self.assertTrue(self.reject(st, "map", {"map": "codwaw/mp_dome", "req": "m1", "minrev": "20"}, "current"))
        self.assertEqual((st.slots["current"]["state"], st.slots["current"]["req"]), ("error", "m1"))
        self.assertTrue(self.reject(st, "models", {"models": "codwaw.svt.colt.frag", "minrev": "99"}))

    def test_current_or_newer_converter_and_old_worlds_pass(self):
        _c, st = self.state({"codwaw": 19, "nfsu2": 5})
        for cmd in ({"models": "nfsu2.car.350z", "minrev": "5"}, {"models": "nfsu2.car.350z", "minrev": "1"}, {"models": "nfsu2.car.350z"},
                    {"models": "nfsu2.car.350z", "minrev": "x"}, {"models": "nfsu2.car.350z", "minrev": "0"}, {"models": "nfsu2.car.350z", "minrev": "-3"},
                    {"models": "valve", "minrev": "99"}, {"models": "codwaw", "minrev": "19"}):
            self.assertFalse(self.reject(st, "models", cmd), cmd)
        self.assertFalse(self.reject(st, "map", {"map": "cstrike/de_dust2", "minrev": "99"}, "current"))     # another game: not ours to judge
        self.assertEqual(st.models["state"], "idle")

    def test_unknown_converter_revision_is_rejected_only_when_known_lower(self):
        _c, st = self.state({"codwaw": 0, "nfsu2": 0})              # converter file unreadable: rev 0 < 3 = reject (never serve blindly)
        self.assertTrue(self.reject(st, "models", {"models": "nfsu2.car.350z", "minrev": "3"}))

    def test_wired_into_the_request_handler_and_status(self):
        src = open(os.path.join(HERE, "companion.py"), encoding="utf-8").read()
        self.assertIn('if "models" in cmd and not self.minrev_reject("models", cmd):', src)
        self.assertIn("if k in cmd and not self.minrev_reject(k, cmd, slot):", src)
        self.assertIn('d["conv"] = dict(self.conv_revs)', src)


class Stale(unittest.TestCase):
    def test_cod_stale_items_old_converter_packs_per_item(self):
        d = tempfile.mkdtemp(prefix="stale")
        try:
            for fn in (f"codwaw-mp_dome-0123456789abcdef-{OLD_M}.bin",                      # old map pack
                       f"codwaw-mp_makin-0123456789abcdef-{CV}.bin",                        # current map pack
                       f"codwaw-weapons-english-0123456789abcdef-{OLD_W}.gsm",              # old starter weapon pack
                       f"codwaw-weapons-english-0123456789abcdef-l-svt.colt.frag-{OLD_W}.gsm",
                       f"codwaw-weapons-english-0123456789abcdef-l-tom.colt.frag-{WV}.gsm"):
                touch(d, fn)
            items = [("models", "codwaw"), ("models", "codwaw.svt.colt.frag"), ("models", "codwaw.tom.colt.frag"), ("map", "mp_dome"), ("map", "mp_makin")]
            self.assertEqual(codprebuild.stale_items(d, items, CV, WV),
                             {("models", "codwaw"), ("models", "codwaw.svt.colt.frag"), ("map", "mp_dome")})
            codprebuild.prune_stale(d, CV, WV, log=lambda *_a: None)                        # zfix-tailed old map packs are pruned, too
            self.assertEqual(sorted(os.listdir(d)), sorted([f"codwaw-mp_makin-0123456789abcdef-{CV}.bin", f"codwaw-weapons-english-0123456789abcdef-l-tom.colt.frag-{WV}.gsm"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_cod_prebuilder_reports_stale_until_rebuilt(self):
        d = tempfile.mkdtemp(prefix="stale")
        try:
            touch(d, f"codwaw-mp_dome-0123456789abcdef-{OLD_M}.bin")
            entry = {"game_root": "/g", "maps": {"mp_dome": {"path": "/g/mp_dome.ff", "dir": "main"}}}
            wb = types.SimpleNamespace(version=WV, pinned=None, build=lambda *a, **k: {"size": 10, "cached": False, "seconds": 1})
            mc = types.SimpleNamespace(version=CV, build=lambda *a, **k: {"size": 10, "cached": False, "seconds": 1})
            p = codprebuild.Prebuilder(d, lambda: (entry, wb, mc), lambda: None, log=lambda *_a: None)
            n = len(codprebuild.plan(entry))
            self.assertEqual(p.step(), "built")                                              # the first item (weapon pack) = new key, built
            pub = p.public()
            self.assertEqual(pub["stale"], 1)                                                # mp_dome still outdated
            g = hubstatus.cod(pub)
            self.assertEqual((g["stale"], g["ready"], g["total"], g["missing"]), (1, 1, n, n - 2))
            while p.step() == "built":
                pass
            pub = p.public()
            self.assertEqual((pub["stale"], pub["done"]), (0, True))
            self.assertEqual(hubstatus.cod(pub)["st"], "ready")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_nfs_stale_items_and_hub(self):
        d = tempfile.mkdtemp(prefix="stale")
        try:
            v = "v-aaaaaaaaaaaa-z820e0bef"
            touch(d, "nfsu2-car-350z-0123456789abcdef-v-111111111111-z820e0bef.gsn")         # old
            touch(d, f"nfsu2-tune-350z-0123456789abcdef-{v}.gsn")                              # current
            touch(d, f"nfsu2-car-rx7-0123456789abcdef-{v}-zfix.gsn")                           # current + the -zfix tail
            items = [("car", "350z"), ("tune", "350z"), ("car", "rx7")]
            self.assertEqual(nfsprebuild.stale_items(d, items, v), {("car", "350z")})
            entry = {"game_root": "/g", "cars": ["350z"], "rooms": [], "tracks": [], "sounds": []}
            pb = types.SimpleNamespace(version=v, pinned=None, build=lambda *a, **k: {"size": 10, "cached": False, "seconds": 1})
            p = nfsprebuild.Prebuilder(d, lambda: (entry, pb), lambda: None, log=lambda *_a: None)
            p.step()                                                                          # tune? plan order = car first: car rebuilt
            self.assertEqual(p.public()["stale"], 0)                                          # the stale car pack is rebuilt = no longer stale
            self.assertEqual(p.public()["ready"], 1)
            p2 = nfsprebuild.Prebuilder(d, lambda: (entry, types.SimpleNamespace(version=v, pinned=None, build=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))))
                                        , lambda: None, log=lambda *_a: None)
            p2.step()
            self.assertEqual(p2.public()["stale"], 1)                                         # a failing rebuild keeps it stale
            self.assertEqual(hubstatus.build(nfsu2=hubstatus.cod(p2.public()))["g"]["nfsu2"]["stale"], 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_hub_includes_nfsu2_and_status_wiring(self):
        self.assertIn("nfsu2", hubstatus.build(nfsu2=hubstatus.cod(None))["g"])
        self.assertNotIn("nfsu2", hubstatus.build()["g"])
        src = open(os.path.join(HERE, "companion.py"), encoding="utf-8").read()
        self.assertIn("nfsu2=hubstatus.cod(npub) if npub is not None else None", src)


if __name__ == "__main__":
    unittest.main()
