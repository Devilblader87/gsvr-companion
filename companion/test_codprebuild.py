"""CoD background pre-build (companion/codprebuild.py, 0.9.66-cod8): plan / order, one at a time, the pause rules (other game's
world, live request), wait_same, pinned packs vs WeaponBuilder.prune_loadouts, stale-version prune, failure retry, status + GUI text,
the GUI setting -> --no-codwaw-prebuild, and the 5 default class loadouts re-derived from the world source (when it is in this tree).

Run: cd companion && python3 -m unittest test_codprebuild
No game files, no network, fake builders only."""
import os, re, shutil, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import codprebuild as CP, codwaw          # noqa: E402

WV, MV = "v-aaaaaaaaaaaa", "v-bbbbbbbbbbbb"


def entry(maps=None):
    maps = codwaw.MAPS + codwaw.ZOMBIE_MAPS if maps is None else maps
    return {"game_root": "/g", "lang": "German",
            "maps": {m: {"path": "/g/zone/German/%s.ff" % m, "size": 1, "dir": "main"} for m in maps}}


class FakeWB:
    version = WV

    def __init__(self, fail=()):
        self.calls, self.fail, self.pinned = [], set(fail), frozenset()
        self.gate = None                       # threading.Event: block a build until set (wait_same test)

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        if self.gate is not None:
            self.gate.wait(5)
        if mod in self.fail:
            raise RuntimeError("boom")
        return {"size": 70 << 20, "cached": False, "seconds": 1.0, "path": "/x", "key": mod}


class FakeMC:
    version = MV

    def __init__(self):
        self.calls = []

    def build(self, cache_dir, mod, name, path, game_root, mod_dir, log=print, extra=()):
        self.calls.append((mod, name, path, mod_dir))
        return {"size": 90 << 20, "cached": False, "seconds": 1.0, "path": "/y", "key": name}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def mk(cache, wb=None, mc=None, pause=lambda: None, enabled=True, e=None, clock=None):
    wb, mc = wb or FakeWB(), mc or FakeMC()
    ent = entry() if e is None else e
    pb = CP.Prebuilder(cache, lambda: (ent, wb, mc), pause, log=lambda *_a: None, enabled=enabled, clock=clock or time.monotonic)
    return pb, wb, mc


class Plan(unittest.TestCase):
    def test_order_and_count(self):
        it = CP.plan(entry())
        self.assertEqual(it[0], ("models", "codwaw"))                              # default weapon pack (+ CUIM) first
        self.assertEqual([n for _k, n in it[1:6]], ["codwaw." + c for c in CP.DEFAULT_CLASSES])
        self.assertEqual([n for _k, n in it[6:10]], ["codwaw.snd_" + n for n in CP.NATIONS])
        self.assertEqual(it[10], ("map", "mp_dome"))
        self.assertEqual([n for k, n in it if k == "map"][:23], list(codwaw.MAPS))
        self.assertEqual(it[-6:], [("models", "codwaw.zm_asylum"), ("models", "codwaw.zmw_asylum"), ("map", "nazi_zombie_asylum"),
                                   ("models", "codwaw.zm_sumpf"), ("models", "codwaw.zmw_sumpf"), ("map", "nazi_zombie_sumpf")])   # cod10: Shi No Numa; cod11: zmw_<map> next to zm_
        self.assertEqual(len(it), 1 + 5 + 4 + 23 + 6)
        self.assertNotIn(("map", "nazi_zombie_prototype"), it)                     # Nacht der Untoten: on demand only (zone not in every install)
        self.assertEqual(len(it), len(set(it)))

    def test_only_installed_maps(self):
        it = CP.plan(entry(("mp_dome", "mp_castle")))
        self.assertEqual([n for k, n in it if k == "map"], ["mp_dome", "mp_castle"])
        self.assertNotIn(("models", "codwaw.zm_asylum"), it)
        self.assertEqual(CP.plan(None)[:1], [("models", "codwaw")])

    def test_loadout_codes_valid(self):
        for c in CP.DEFAULT_CLASSES:
            self.assertEqual(codwaw.loadout_codes(c), c.split("."))
        self.assertEqual(CP.zombie_code("nazi_zombie_asylum"), "zm_asylum")
        self.assertEqual(CP.zombie_weapons_code("nazi_zombie_asylum"), "zmw_asylum")
        self.assertEqual(codwaw.loadout_codes("zmw_prototype"), ["zmw_prototype"])          # cod11: LOADOUT_CODE {1,16}
        with self.assertRaises(RuntimeError):
            codwaw.loadout_codes("a" * 17)
        self.assertEqual(CP.pinned_specs(CP.plan(entry())),
                         frozenset(CP.DEFAULT_CLASSES) | {"snd_" + n for n in CP.NATIONS} | {"zm_asylum", "zm_sumpf", "zmw_asylum", "zmw_sumpf"})

    def test_zmw_matches_the_world(self):
        """cod11: the world's GsvrCodZombies.ZmwMod asks for codwaw.zmw_<map> (zm_ code with the zmw_ prefix)"""
        z = os.path.join(os.environ.get("GSVR_WORLD_REPO") or REPO, "unity", "Assets", "GoldSrcVR", "Scripts", "GsvrCodZombies.cs")
        if not os.path.isfile(z) or "ZmwMod" not in open(z, encoding="utf-8").read():
            self.skipTest("world source with ZmwMod not in this tree")
        self.assertIn('GsvrCodClass.StarterMod + ".zmw_" + c.Substring(3)', open(z, encoding="utf-8").read())

    def test_default_classes_match_the_world(self):
        """GsvrCodCac.DefaultText -> WeaponFile -> GsvrCodClass.CatalogText code, in LoadoutModOf order (primary, secondary, lethal,
        tactical; gear-only codes are not in the world's catalogue)"""
        scripts = os.path.join(os.environ.get("GSVR_WORLD_REPO") or REPO, "unity", "Assets", "GoldSrcVR", "Scripts")
        cac, cls = os.path.join(scripts, "GsvrCodCac.cs"), os.path.join(scripts, "GsvrCodClass.cs")
        if not (os.path.isfile(cac) and os.path.isfile(cls)):
            self.skipTest("world source not in this tree")

        def const(path, name):
            s = open(path, encoding="utf-8").read()
            m = re.search(r'const string ' + name + r' = ""((?:\s*\+ "[^"]*")+);', s)
            return "".join(re.findall(r'"([^"]*)"', m.group(1)))
        rows = {int(r.split(",")[0]): r.split(",") for r in const(cac, "WeaponText").split(";") if r}
        cat = [r.split(",") for r in const(cls, "CatalogText").split(";") if r]

        def wf(i, k):
            r = rows.get(i)
            if not r:
                return ""
            att = r[5].split(" ")
            a = "none" if k == 0 else (att[k - 1] if k - 1 < len(att) else "")
            return r[1] + "_mp" if k == 0 or a in ("", "none", "bipod") else r[1] + "_" + a + "_mp"

        def code(w):
            return next((c[0] for c in cat if c[1] + "_mp" == w), None)
        got = []
        for d in [x for x in const(cac, "DefaultText").split(";") if x]:
            f = [int(v) for v in d.split(",")[1:]]
            picks, out = [code(wf(f[2], f[3])), code(wf(f[4], f[5])), code(wf(f[0], 0)), code(wf(f[10], 0))], []
            for p in picks:
                if p and p not in out:
                    out.append(p)
            got.append(".".join(out))
        self.assertEqual(tuple(got), CP.DEFAULT_CLASSES)


class Queue(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="codpre_")

    def tearDown(self):
        shutil.rmtree(self.cache, ignore_errors=True)

    def test_one_item_per_step_in_order(self):
        pb, wb, mc = mk(self.cache)
        n = len(CP.plan(entry()))
        res = [pb.step() for _ in range(n)]
        self.assertEqual(res, ["built"] * n)
        self.assertEqual(wb.calls[:2], ["codwaw", "codwaw.svt.colt.frag"])
        self.assertEqual(mc.calls[0], ("codwaw", "mp_dome", "/g/zone/German/mp_dome.ff", os.path.join("/g", "main")))
        self.assertEqual(len(wb.calls) + len(mc.calls), n)                       # every item exactly once
        self.assertEqual(pb.step(), "all-ready")
        p = pb.public()
        self.assertTrue(p["done"] and p["enabled"])
        self.assertEqual((p["ready"], p["total"], p["failed"], p["current"]), (n, n, 0, None))
        self.assertEqual(p["bytes"], 14 * (70 << 20) + 25 * (90 << 20))      # cod10: + zm_sumpf, + nazi_zombie_sumpf; cod11: + zmw_asylum, zmw_sumpf
        self.assertEqual(wb.pinned, CP.pinned_specs(CP.plan(entry())))

    def test_off_and_no_install(self):
        pb, wb, mc = mk(self.cache, enabled=False)
        self.assertEqual(pb.step(), "off")
        self.assertEqual(wb.calls + mc.calls, [])
        pb2 = CP.Prebuilder(self.cache, lambda: None, lambda: None, log=lambda *_a: None)
        self.assertEqual(pb2.step(), "no-install")
        pb3 = CP.Prebuilder(self.cache, lambda: (entry(), None, FakeMC()), lambda: None, log=lambda *_a: None)
        self.assertEqual(pb3.step(), "no-install")                                # converters not created yet

    def test_pause_rules(self):
        why = {"v": "world"}
        pb, wb, mc = mk(self.cache, pause=lambda: why["v"])
        self.assertEqual(pb.step(), "paused")
        self.assertEqual(pb.public()["paused"], "world")
        why["v"] = "live"
        self.assertEqual(pb.step(), "paused")
        self.assertEqual(pb.public()["paused"], "live")
        self.assertEqual(wb.calls + mc.calls, [])                                 # nothing started while paused
        why["v"] = None
        self.assertEqual(pb.step(), "built")
        self.assertIsNone(pb.public()["paused"])
        self.assertEqual(wb.calls, ["codwaw"])

    def test_failure_is_retried_later_and_others_continue(self):
        clk = Clock()
        pb, wb, mc = mk(self.cache, wb=FakeWB(fail={"codwaw"}), clock=clk)
        self.assertEqual(pb.step(), "failed")
        self.assertEqual(pb.step(), "built")                                     # the next item, not the failed one again
        self.assertEqual(wb.calls, ["codwaw", "codwaw.svt.colt.frag"])
        self.assertEqual(pb.public()["failed"], 1)
        n = len(CP.plan(entry()))
        for _ in range(n - 2):
            pb.step()
        self.assertEqual(pb.step(), "all-ready")                                  # only the failed one left: waits for the retry
        self.assertFalse(pb.public()["done"])
        clk.t += CP.FAIL_RETRY_S
        wb.fail.clear()
        self.assertEqual(pb.step(), "built")
        self.assertTrue(pb.public()["done"])
        self.assertEqual(pb.public()["failed"], 0)

    def test_wait_same(self):
        wb = FakeWB()
        wb.gate = threading.Event()
        pb, _wb, _mc = mk(self.cache, wb=wb)
        t = threading.Thread(target=pb.step)
        t.start()
        for _ in range(200):
            if pb.public()["current"] == "codwaw":
                break
            time.sleep(0.01)
        self.assertEqual(pb.public()["current"], "codwaw")
        self.assertFalse(pb.wait_same("models", "codwaw.snd_russian", timeout=0.1))    # another pack: no wait
        self.assertFalse(pb.wait_same("map", "codwaw", timeout=0.1))
        threading.Timer(0.2, wb.gate.set).start()
        t0 = time.monotonic()
        self.assertTrue(pb.wait_same("models", "CODWAW", timeout=5))                    # the same pack: waits until it is done
        self.assertGreater(time.monotonic() - t0, 0.1)
        t.join(5)
        self.assertIsNone(pb.public()["current"])

    def test_run_loop_stops(self):
        pb, wb, mc = mk(self.cache, e=entry(("mp_dome",)))
        stop = threading.Event()
        th = threading.Thread(target=pb.run, args=(stop,))
        th.start()
        for _ in range(300):
            if pb.public()["done"]:
                break
            time.sleep(0.01)
        stop.set()
        th.join(5)
        self.assertFalse(th.is_alive())
        self.assertTrue(pb.public()["done"])
        self.assertEqual(len(wb.calls) + len(mc.calls), 1 + 5 + 4 + 1)


class Prune(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="codpre_prune_")

    def tearDown(self):
        shutil.rmtree(self.cache, ignore_errors=True)

    def touch(self, fn, age):
        p = os.path.join(self.cache, fn)
        with open(p, "wb") as fh:
            fh.write(b"x" * 10)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def test_pinned_packs_survive_prune_loadouts(self):
        wb = codwaw.WeaponBuilder(converter=os.path.join(HERE, "nothing.py"))
        pre = "codwaw-weapons-german-0123456789abcdef-l-"
        names = []
        for i, spec in enumerate(CP.DEFAULT_CLASSES):                        # the 5 pre-built class packs, OLDEST
            names.append(self.touch(pre + spec + "-" + wb.version + ".gsm", 1000 - i))
        custom = [self.touch(pre + "tom.m1g%d-%s.gsm" % (i, wb.version), 500 - i) for i in range(8)]   # 8 newer custom loadouts
        nat = [self.touch(pre + "snd_%s-%s.gsm" % (n, wb.version), 900) for n in CP.NATIONS]
        zm = self.touch(pre + "zm_asylum-" + wb.version + ".gsm", 950)
        wb.pinned = CP.pinned_specs(CP.plan(entry()))
        wb.prune_loadouts(self.cache, custom[-1], log=lambda *_a: None)
        for p in names + nat + [zm]:
            self.assertTrue(os.path.exists(p), p)                             # pinned: never dropped
        left = [p for p in custom if os.path.exists(p)]
        self.assertEqual(left, custom[-codwaw.LOADOUT_KEEP:])                  # the custom ones keep their own LOADOUT_KEEP newest
        wb.pinned = frozenset()                                               # pre-build off: the old rules again
        wb.prune_loadouts(self.cache, custom[-1], log=lambda *_a: None)
        self.assertFalse(all(os.path.exists(p) for p in names))

    def test_pack_spec(self):
        self.assertEqual(codwaw.pack_spec("codwaw-weapons-german-0123456789abcdef-l-sprs.colt.frag.smk-v-0123456789ab.gsm"), "sprs.colt.frag.smk")
        self.assertEqual(codwaw.pack_spec("codwaw-weapons-german-0123456789abcdef-v-0123456789ab.gsm"), "")

    def test_prune_stale(self):
        keep = [self.touch("codwaw-mp_dome-0123456789abcdef-%s.bin" % MV, 0),
                self.touch("codwaw-weapons-german-0123456789abcdef-l-snd_russian-%s.gsm" % WV, 0),
                self.touch("codwaw-weapons-german-0123456789abcdef-%s.gsm" % WV, 0),
                self.touch("valve-crossfire-0123456789abcdef-v-cccccccccccc.bin", 0),
                self.touch("codwaw-mp_dome-0123456789abcdef-%s.tmp" % MV, 0)]
        old = [self.touch("codwaw-mp_dome-0123456789abcdef-v-dddddddddddd.bin", 0),
               self.touch("codwaw-weapons-german-0123456789abcdef-l-snd_russian-v-eeeeeeeeeeee.gsm", 0)]
        n, freed = CP.prune_stale(self.cache, MV, WV, log=lambda *_a: None)
        self.assertEqual((n, freed), (2, 20))
        self.assertTrue(all(os.path.exists(p) for p in keep))
        self.assertFalse(any(os.path.exists(p) for p in old))
        self.assertEqual(CP.prune_stale(self.cache, None, None, log=lambda *_a: None), (0, 0))   # no converter: nothing

    def test_step_prunes_once_per_version(self):
        old = self.touch("codwaw-mp_dome-0123456789abcdef-v-dddddddddddd.bin", 0)
        pb, wb, mc = mk(self.cache)
        pb.step()
        self.assertFalse(os.path.exists(old))
        again = self.touch("codwaw-mp_castle-0123456789abcdef-v-dddddddddddd.bin", 0)
        pb.step()
        self.assertTrue(os.path.exists(again))                                 # same versions: not scanned again


class StatusAndGui(unittest.TestCase):
    def test_texts(self):
        import firstrun, i18n
        i18n.set_lang("en")
        st = {"ownership": {"codwaw": True}, "codwaw_prebuild": {"enabled": True, "ready": 12, "total": 35, "bytes": 3 << 29,
                                                                  "current": "mp_castle", "paused": None, "failed": 0, "done": False}}
        self.assertEqual(firstrun.codwaw_prebuild_text(st), "CoD: 12 of 35 ready (1.5 GB) — building mp_castle")
        st["codwaw_prebuild"].update(current=None, paused="world")
        self.assertIn("paused", firstrun.codwaw_prebuild_text(st))
        st["codwaw_prebuild"].update(done=True, ready=35)
        self.assertEqual(firstrun.codwaw_prebuild_text(st), "CoD: all 35 ready (1.5 GB)")
        st["codwaw_prebuild"]["enabled"] = False
        self.assertIn("off", firstrun.codwaw_prebuild_text(st))
        self.assertEqual(firstrun.codwaw_prebuild_text({"ownership": {"codwaw": False}, "codwaw_prebuild": {"enabled": True}}), "")
        self.assertEqual(firstrun.codwaw_prebuild_text({}), "")
        for lang in ("de", "ja"):
            i18n.set_lang(lang)
            st["codwaw_prebuild"].update(enabled=True, done=False, ready=3)
            t = firstrun.codwaw_prebuild_text(st)
            self.assertIn("3", t)
            self.assertIn("35", t)
            self.assertNotIn("{", t)
        i18n.set_lang("en")

    def test_strings_in_all_languages(self):
        import i18n_catalog
        for k in ("row.codwaw", "cod.pre_progress", "cod.pre_done", "cod.pre_building", "cod.pre_paused_world", "cod.pre_paused_live",
                  "cod.pre_failed", "cod.pre_off", "s.cod_prebuild"):
            v = i18n_catalog.CATALOG[k]
            self.assertEqual(len(v), 3, k)
            self.assertTrue(all(x.strip() for x in v), k)

    def test_setting_to_argv(self):
        import gui
        self.assertTrue(gui.DEFAULT_SETTINGS["codwaw_prebuild"])
        c = types.SimpleNamespace(settings=dict(gui.DEFAULT_SETTINGS), extra_args=[], official_worlds=lambda: [], WORLDS_URL="x",
                                  cache_dir=lambda: "")
        self.assertNotIn("--no-codwaw-prebuild", gui.Controller.argv(c))
        c.settings["codwaw_prebuild"] = False
        self.assertIn("--no-codwaw-prebuild", gui.Controller.argv(c))

    def test_companion_pause_reason(self):
        import companion, worlds
        st = types.SimpleNamespace(lock=threading.Lock(), jobs={"current": None, "next": None},
                                   slots={"current": {"state": "ready"}, "next": {"state": "idle"}}, models_job=None, models_warm_job=None,
                                   models={"state": "ready"}, world=None, world_ok=True)
        st.world_key = lambda: companion.State.world_key(st)
        st.pause_background = lambda g: companion.State.pause_background(st, g)
        pr = lambda: companion.State.codwaw_pause_reason(st)                   # noqa: E731
        self.assertIsNone(pr())
        st.world = worlds.WORLDS["ro"][0]
        self.assertEqual(pr(), "world")                                       # in another game's world
        st.world = worlds.WORLDS["codwaw"][0]
        self.assertIsNone(pr())                                               # in the CoD world itself: keeps building
        st.slots["current"]["state"] = "building"
        self.assertEqual(pr(), "live")
        st.slots["current"]["state"] = "ready"
        st.models_job = ("codwaw.snd_german", "r1")
        self.assertEqual(pr(), "live")
        st.models_job, st.jobs["next"] = None, ("codwaw/mp_castle", None, None, None)
        self.assertEqual(pr(), "live")
        st.jobs["next"], st.models["state"] = None, "building"
        self.assertEqual(pr(), "live")


class CustomClasses(unittest.TestCase):
    """codwaw-clsp: the world's '[GSVR-REQ] codclasses=' line -> the custom classes' packs first in the queue, pinned."""
    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="codpre_")

    def tearDown(self):
        shutil.rmtree(self.cache, ignore_errors=True)

    def test_class_specs_filter(self):
        self.assertEqual(CP.class_specs("ppsh.tok.frag,mg42.colt.frag"), ["ppsh.tok.frag", "mg42.colt.frag"])
        self.assertEqual(CP.class_specs("PPSH.tok.frag, ppsh.tok.frag,svt.colt.frag"), ["ppsh.tok.frag"])     # case, duplicate, default class
        self.assertEqual(CP.class_specs("snd_german,zm_asylum,a/b,a..b,x.x,a b"), [])
        self.assertEqual(CP.class_specs(",".join("w%d.colt" % i for i in range(30))), ["w%d.colt" % i for i in range(CP.MAX_CLASSES)])
        self.assertEqual(CP.class_specs(""), [])
        self.assertEqual(CP.class_specs(None), [])

    def test_plan_puts_custom_classes_first(self):
        it = CP.plan(entry(), ["ppsh.tok.frag", "svt.colt.frag"])
        self.assertEqual(it[0], ("models", "codwaw"))
        self.assertEqual(it[1], ("models", "codwaw.ppsh.tok.frag"))
        self.assertEqual([n for _k, n in it[2:7]], ["codwaw." + c for c in CP.DEFAULT_CLASSES])   # a default class is not doubled
        self.assertEqual(len(it), len(CP.plan(entry())) + 1)
        self.assertIn("ppsh.tok.frag", CP.pinned_specs(it))

    def test_want_classes_next_and_pinned(self):
        pb, wb, mc = mk(self.cache)
        self.assertEqual(pb.step(), "built")                                      # the default weapon pack
        self.assertEqual(pb.want_classes("ppsh.tok.frag,bogus code,mg42.colt.frag"), ["ppsh.tok.frag", "mg42.colt.frag"])
        pb.step(); pb.step()
        self.assertEqual(wb.calls[1:3], ["codwaw.ppsh.tok.frag", "codwaw.mg42.colt.frag"])
        self.assertIn("mg42.colt.frag", wb.pinned)
        self.assertEqual(pb.public()["total"], len(CP.plan(entry())) + 2)

    def test_companion_routes_the_line(self):
        import companion, logwatch
        kind, cmd = logwatch.parse_line("2026.11.29 20:49:01 Debug      -  [GSVR-REQ] codclasses=ppsh.tok.frag,mg42.colt.frag")
        self.assertEqual((kind, cmd), ("cmd", {"codclasses": "ppsh.tok.frag,mg42.colt.frag"}))
        got = []
        st = types.SimpleNamespace(world_ok=True, codpre=types.SimpleNamespace(want_classes=got.append))
        src = open(os.path.join(HERE, "companion.py"), encoding="utf-8").read()
        self.assertIn('if "codclasses" in cmd and self.codpre is not None:', src)
        self.assertIn('self.codpre.want_classes(cmd["codclasses"][:400])', src)


if __name__ == "__main__":
    unittest.main(verbosity=1)
