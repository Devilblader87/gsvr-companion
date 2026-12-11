"""UNIVERSAL CHECKER for the game registry (gamereg.py) + the pre-convert scheduler (preconvert.py) + the truthful progress model.

For EVERY game in gamereg.games() a fake install + cache fixture is built (no game data, no network) and asserted:
  * the Worlds, Games (queue) and Status tabs all list the game (a new registry game without a fixture FAILS this test);
  * progress numbers equal the real on-disk cache counts and real sizes;
  * no remaining time is shown while nothing is converting (idle / paused / waiting / done);
  * no game-specific label leaks into another game's row;
  * after the scheduler drains, every request a world can make is a cache hit (nothing is left for an on-demand build);
  * the player's order decides the scheduler's next job; pause, a live request and < 10 GB free disk stop it.
Run: cd companion && python3 -I -m unittest test_gamereg
"""
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import firstrun  # noqa: E402
import gamereg  # noqa: E402
import gameprogress as gp  # noqa: E402
import gui  # noqa: E402
import i18n  # noqa: E402
import nfsu2  # noqa: E402
import preconvert as pc  # noqa: E402
import plugins  # noqa: E402
from test_unity_scene_catalogue import SettingsLoader, settings_fixture  # noqa: E402

H16 = "0123456789abcdef"
VER = "v-0123456789ab"


class Conv:
    MAP_ORDER = tuple("z%d" % i for i in range(62))
    PACKS = {n: {"kind": "zone"} for n in MAP_ORDER}


class RoConv:
    MAP_ORDER = tuple("m%d" % i for i in range(110))
    PACKS = {n: {"kind": "map"} for n in MAP_ORDER}


# realistic install sizes (BSPs per mod folder, DM maps, Unity levels, NFSU2 catalogue)
BSP_COUNTS = {"valve": 94, "gearbox": 28, "bshift": 19, "svencoop": 120, "ricochet": 6, "dmc": 12, "tfc": 14, "cstrike": 31, "czero": 27}
EXTRA_DOWNLOAD_BSPS = {"cstrike": 3}          # cstrike_downloads/maps: also requestable
UT_DM = 48
UNITY_LEVELS = {"cloverpit": 3, "lethal": 12}
TILES = 128
INSTALLS = list(BSP_COUNTS) + ["war3", "plugdemo", "nfsu2", "ut2004"]


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x")


def make_install(root):
    """a fake install tree on disk (BSP files, UT2004 Maps/DM-*.ut2, Unity levelN files) -> (index built by the REAL index builders, unity levels,
    expected requestable counts counted straight from the files on disk)"""
    import steam
    import ut2004
    import unitygame
    for mod, n in BSP_COUNTS.items():
        for i in range(n):
            touch(os.path.join(root, "hl", mod, "maps", "%s_map%03d.bsp" % (mod, i)))
        os.makedirs(os.path.join(root, "hl", mod), exist_ok=True)
    for mod, n in EXTRA_DOWNLOAD_BSPS.items():
        for i in range(n):
            touch(os.path.join(root, "hl", mod + "_downloads", "maps", "dl_%s_%d.bsp" % (mod, i)))
    for i in range(UT_DM):
        touch(os.path.join(root, "ut", "Maps", "DM-Map%02d.ut2" % i))
    touch(os.path.join(root, "ut", "Maps", "CTF-Skip.ut2"))                 # not a DM map: not requestable by the DM world
    for g, n in UNITY_LEVELS.items():
        if g == "lethal":
            settings_fixture(os.path.join(root, g + "_Data"), "data.unity3d",
                             ["Assets/Scenes/Scene%d.unity" % i for i in range(n)])
            continue
        settings_fixture(os.path.join(root, g + "_Data"), "globalgamemanagers", [])
        for i in range(n):
            touch(os.path.join(root, g + "_Data", "level%d" % i))
    index = steam.build_index(steam.ownership_manual(os.path.join(root, "hl")))
    index.update(ut2004.build_index({"ut2004": {"allowed": True, "game_root": os.path.join(root, "ut")}}))
    index["war3"] = {"game_root": "/x", "maps": {"w3map%02d" % i: {} for i in range(30)}}
    index["plugdemo"] = {"game_root": "/x", "maps": {"mp_map%02d" % i: {} for i in range(25)}}
    index["nfsu2"] = {"game_root": "/x", "cars": ["car%02d" % i for i in range(29, 57)] + list(nfsu2.GARAGE_CARS), "rooms": list(nfsu2.ROOMS),
                      "tracks": ["a%04d" % (4000 + i) for i in range(105)]}
    index["nfsu2"]["car_classes"] = {c: {"vehicle_class": "player", "tuning": True} for c in index["nfsu2"]["cars"]}   # fresh capability index: every car buildable
    index["unity"] = {"game_root": os.path.join(root, "cloverpit_Data"), "maps": {}, "games": sorted(UNITY_LEVELS),
                      "roots": {g: os.path.join(root, g + "_Data") for g in UNITY_LEVELS}}
    with patch.object(unitygame, "_unitypy", return_value=SettingsLoader()):
        for data in index["unity"]["roots"].values():
            unitygame.cached_build_scene_paths(data, root, refresh=True)
        levels = pc.unity_scene_catalogue(index["unity"], root)
    # expected counts straight from the files (not from the index)
    def count(pattern_dirs, ext):
        names = set()
        for d in pattern_dirs:
            for _r, _ds, fs in os.walk(d):
                names.update(f for f in fs if f.lower().endswith(ext))
        return len(names)
    hl_mods = ("valve", "gearbox", "bshift", "svencoop", "ricochet", "dmc", "tfc")
    cs_mods = ("cstrike", "czero")
    ph = lambda m: [os.path.join(root, "hl", m + x) for x in ("", "_downloads")]       # noqa: E731
    expect = {"hl": sum(count(ph(m), ".bsp") for m in hl_mods), "cs": sum(count(ph(m), ".bsp") for m in cs_mods),
              "war3": 30, "plugdemo": 25,
              "ut2004": len([f for f in os.listdir(os.path.join(root, "ut", "Maps")) if f.lower().startswith("dm-") and f.lower().endswith(".ut2")]),
              "nfsu2": 57 + 8 + 105 + TILES, "unity.cloverpit": UNITY_LEVELS["cloverpit"], "unity.lethal": UNITY_LEVELS["lethal"],
              "ro": 110, "rose": 62}
    return index, levels, expect


def pack_name(job):
    """the cache file the real builders write for a pre-convert job (names / extensions / keys exactly as production)"""
    if job.kind == "map":
        if job.mod == "war3":
            return "war3-%s@v1-%s-%s.bin" % (job.name, H16, VER)
        if job.mod == "plugdemo":
            return "plugdemo-%s-%s-%s.bin" % (job.name, H16, VER)
        return "%s-%s-%s-s-aaaaaaaaaaaa.bin" % (job.mod, job.name, H16)
    if job.mod == "ut2004":
        return "ut2004-%s-%s-%s.gup" % (job.name, H16, VER)
    if job.mod == "unity":
        return "unity2-%s-%s-%s.gup" % (job.game.split(".", 1)[1], job.name, H16)
    kind, ident = job.name.split(" ", 1)
    return "nfsu2-%s-%s-%s-%s.gsn" % (kind, ident, H16, VER)


class Fix:
    """one fake install + cache folder for all registry games"""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(self.cache)
        self.index, self.levels, self.expect = make_install(os.path.join(self.tmp.name, "install"))
        self.ro_fresh, self.rose_fresh = set(), set()
        self.tiles = 0
        self.garage_done = self.tracks_done = False

    def plan(self, models=()):
        return pc.plan(self.index, models_mods=models, unity_levels=self.levels)

    def write(self, name, size=1000, sub=""):
        d = os.path.join(self.cache, sub) if sub else self.cache
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "wb") as fh:
            fh.write(b"x" * size)

    def externals(self):
        """the games' own managers finish: garage cars + tracks + city tiles, RO maps, ROSE zones"""
        for j in self.plan():
            if j.external:
                self.write(pack_name(j))
        for t in self.index["nfsu2"]["tracks"]:
            self.write("nfsu2-track-%s-%s-%s.gsn" % (t, H16, VER))
        for i in range(TILES):
            self.write("nfsu2-tile-a%d-%s-%s.gsn" % (i, H16, VER))
        self.tiles = TILES
        self.ro_fresh, self.rose_fresh = set(RoConv.MAP_ORDER), set(Conv.PACKS)
        for n in self.ro_fresh:
            self.write("ro__%s.pack" % n, 500, "ro")
        for n in self.rose_fresh:
            self.write("rose__%s.rpg1" % n, 700, "rose")

    def status(self, build=(), paused=(), holds=None, running=True):
        sizes = gp.scan_cache(self.cache)
        ro = {"install_ok": True, "packs": {n: {"state": "fresh" if n in self.ro_fresh else "stale", "seconds": 30.0} for n in RoConv.MAP_ORDER},
              "current": None, "running": []}
        rose = {"install_ok": True, "packs": {n: {"state": "fresh" if n in self.rose_fresh else "missing"} for n in Conv.PACKS},
                "current": None, "running": []}
        out = gp.build(index=self.index, cache_sizes=sizes, hl_versions={"": "s-aaaaaaaaaaaa"}, history={"map|valve|c0a0": 10.0, "models|nfsu2|room x": 5.0},
                       build_rows=list(build), ro_state=ro, ro_conv=RoConv, rose_state=rose, rose_conv=Conv, nfsu2_state={"current": None},
                       tile_state={"total": TILES, "current": None}, unity_games=["cloverpit", "lethal"], unity_scenes={}, unity_levels=self.levels,
                       unity_names={"cloverpit": "CloverPit", "lethal": "Lethal Company"}, paused=paused, holds=holds)
        games = [{"id": g, "name": g, "found": True, "root": "/games/" + g} for g in INSTALLS]
        games.append({"id": "unity", "name": "Unity", "found": True, "root": "/games/cloverpit", "unity_games": ["cloverpit", "lethal"],
                      "unity_roots": {"cloverpit": "/games/cloverpit", "lethal": "/games/lethal"}})
        st = {"companion": "test", "state": "idle", "port": 1, "world": "wrld_x", "world_ok": True, "build": list(build), "games": games,
              "game_progress": out, "rose_build": {"install_ok": True, "install": "/r", "packs": rose["packs"]},
              "ro_build": {"install_ok": True, "install": "/ro", "packs": ro["packs"]}}
        return st

    def files(self):
        return sorted(gp.scan_cache(self.cache))


class Universal(unittest.TestCase):
    def setUp(self):
        hooks = patch.object(plugins, "_hooks", {})
        hooks.start()
        self.addCleanup(hooks.stop)
        plugins.PluginAPI("demo").add_registry_game(
            gamereg.Game("plugdemo", "Demo game", mods=("plugdemo",), installs=("plugdemo",), world="demo",
                         labels={"map": gamereg.ITEM_MAP, "models": gamereg.ITEM_WEAPONS},
                         default_label=gamereg.ITEM_MAP, cache_prefixes=("plugdemo-",)),
            world=("demo", "", "Demo world", ("plugdemo",), True),
            progress=("plugdemo", "Demo game", "plugdemo", ".bin",
                      re.compile(r"^plugdemo-([a-z0-9_]+)-[0-9a-f]{16}-.*\.bin$", re.I), None),
            preconvert_mods=("plugdemo",), before="nfsu2")
        i18n.set_lang("en")
        self.fx = Fix()
        self.addCleanup(self.fx.tmp.cleanup)

    def views(self, st, memory=None):
        return {v["id"]: v for v in gamereg.view(st, None, memory or {}, True)}

    # ---- every registry game with an install has background work, or the registry says why not
    def test_every_installed_game_has_background_work_or_is_flagged(self):
        jobs = self.fx.plan(("valve",))
        by_game = {j.game for j in jobs if not j.external}
        for g in gamereg.games():
            self.assertIn(g.preconvert, (gamereg.PRECONVERT_PLAN, gamereg.PRECONVERT_MANAGER,
                                         gamereg.PRECONVERT_UNCONVERTIBLE), g.id)
            if g.preconvert == gamereg.PRECONVERT_MANAGER:
                self.assertIn(g.id, ("rose", "ro"), g.id)              # rosebuild.py prebuilds every pack on detection
                self.assertNotIn(g.id, by_game, "%s is duplicated by plan()" % g.id)
                self.assertFalse(g.on_demand, g.id)
            elif g.preconvert == gamereg.PRECONVERT_UNCONVERTIBLE:
                self.assertTrue(g.preconvert_reason, g.id)
                self.assertNotIn(g.id, by_game, g.id)
            else:
                self.assertIn(g.id, by_game, "%s has an install but no background job" % g.id)
                self.assertFalse(g.on_demand, "%s stays on request" % g.id)

    # ---- every registry game has a fixture, appears in all three tabs
    def test_every_game_in_every_tab(self):
        st = self.fx.status()
        views = self.views(st)
        wrows = {r["key"]: r for r in firstrun.world_rows([], st, True)}
        qrows = {r["id"]: r for r in gui.queue_rows(st, gui.queue_order(st), None, {}, True)}
        status_text = "\n".join("%s %s" % r for r in gui.status_rows(st, (), {}, None, True))
        for g in gamereg.games():
            self.assertIn(g.id, self.fx.expect, "registry game %s has no fixture expectation in test_gamereg.py" % g.id)
            self.assertIn(g.id, views, g.id)
            self.assertTrue(views[g.id]["found"], g.id)
            self.assertIn(gamereg.world_key(g), wrows, "world of %s missing in the Worlds tab" % g.id)
            self.assertIn(g.id, qrows, "%s missing in the Games queue" % g.id)
            self.assertIn(g.name, status_text, "%s missing in the Status tab" % g.id)
        # every world the app knows has a row; a world id is never listed twice
        self.assertEqual([r["key"] for r in firstrun.world_rows([], st, True)], [w[0] for w in gamereg.worlds_of()])
        for need in ("nfsu2", "labs", "ut2004", "cloverpit"):
            self.assertIn(need, wrows)

    def test_not_found_games_are_still_listed(self):
        st = {"companion": "t", "state": "idle", "port": 1, "games": [], "build": []}
        self.assertEqual(len(gui.queue_rows(st, gui.queue_order(st), None, {}, True)), len(gamereg.games()))
        self.assertTrue(all(not v["found"] and v["state"] == "notfound" for v in gamereg.view(st)))

    # ---- numbers = the disk
    def test_progress_equals_disk_counts(self):
        st = self.fx.status()
        for gid, v in self.views(st).items():
            self.assertEqual(v["total"], self.fx.expect[gid], gid)
            self.assertEqual(v["ready"], 0, gid)
        # write exactly 2 HL maps, 1 CS map, 1 UT2004 map, 1 nfs room and 2 Lethal scenes -> the counts follow the files
        jobs = self.fx.plan()
        pick = ([j for j in jobs if j.game == "hl" and j.kind == "map"][:2] + [j for j in jobs if j.game == "cs" and j.kind == "map"][:1]
                + [j for j in jobs if j.game == "ut2004"][:1] + [j for j in jobs if j.name == "room crib01"]
                + [j for j in jobs if j.game == "unity.lethal"][:2])
        for j in pick:
            self.fx.write(pack_name(j), 2048)
        v = self.views(self.fx.status())
        self.assertEqual(v["hl"]["ready"], 2)
        self.assertEqual(v["cs"]["ready"], 1)
        self.assertEqual(v["ut2004"]["ready"], 1)
        self.assertEqual(v["nfsu2"]["ready"], 1)                    # the room (garage packs are not there yet)
        self.assertEqual(v["unity.lethal"]["ready"], 2)
        self.assertEqual(v["unity.cloverpit"]["ready"], 0)
        self.assertEqual(v["hl"]["bytes"], 2 * 2048)                # real size on disk
        self.assertEqual(v["ut2004"]["bytes"], 2048)
        self.assertEqual(v["ro"]["ready"], 0)
        self.fx.ro_fresh = {"m1", "m2"}
        self.fx.write("ro__m1.pack", 500, "ro")
        self.fx.write("ro__m2.pack", 500, "ro")
        v = self.views(self.fx.status())
        self.assertEqual((v["ro"]["ready"], v["ro"]["bytes"]), (2, 1000))      # the packs of <cache>/ro count with their real size

    # ---- no remaining time unless something converts
    def test_eta_only_while_converting(self):
        st = self.fx.status()
        for gid, v in self.views(st).items():
            self.assertEqual(v["eta_s"], -1, gid)
            self.assertNotEqual(v["state"], "building", gid)
            self.assertNotIn("left", " ".join(gui.game_lines(v)[i][1] for i in range(len(gui.game_lines(v)))).lower(), gid)
        for row in st["game_progress"]["games"].values():
            self.assertEqual(row["eta_s"], -1, row["id"])           # the status.json row itself carries no stale ETA
        paused = self.fx.status(paused=("hl", "ro", "nfsu2"))
        for row in paused["game_progress"]["games"].values():
            self.assertEqual(row["eta_s"], -1)
        self.assertEqual(self.views(paused)["hl"]["state"], "paused")
        waiting = self.fx.status(holds={"ro": "world", "nfsu2": "play"})
        self.assertEqual(self.views(waiting)["ro"]["state"], "waiting_world")
        self.assertEqual(self.views(waiting)["ro"]["hold"], "world")              # the row carries the reason ...
        self.assertNotEqual(gui.game_state_text(self.views(waiting)["ro"]), i18n.tr("gr.state.waiting_world"))  # ... and the GUI says it
        self.assertEqual(self.views(waiting)["nfsu2"]["hold"], "play")
        disk = self.fx.status(holds={"ro": "disk"})
        self.assertEqual(self.views(disk)["ro"]["state"], "disk_low")
        job = {"kind": "map", "mod": "valve", "name": "c0a0", "pct": 40, "eta_s": 20}
        busy = self.views(self.fx.status(build=[job]))["hl"]
        self.assertEqual((busy["state"], busy["eta_s"]), ("building", 20))
        self.assertIn("left", gui.game_state_text(busy))
        self.fx.externals()
        for pk in self.fx.plan():
            self.fx.write(pack_name(pk))
        done = self.views(self.fx.status())
        for gid, v in done.items():
            self.assertEqual((v["state"], v["eta_s"]), ("ready", -1), gid)

    # ---- no label of another game
    def test_no_label_leaks(self):
        weapons = ("Weapon models", "Waffenmodelle", "weapon models")
        for g in gamereg.games():
            job = {"kind": "models", "mod": g.mods[0] + (".x" if g.unity else ""), "name": "thing", "pct": 10, "eta_s": -1}
            st = self.fx.status(build=[job])
            views = self.views(st)
            for gid, v in views.items():
                text = "\n".join("%s: %s" % kv for kv in gui.game_lines(v))
                if gid == g.id:
                    self.assertTrue(v["building"], g.id)
                    self.assertIn("thing", text)
                else:
                    self.assertFalse(v["building"], "%s job leaked into %s" % (g.id, gid))
                    self.assertNotIn("thing", text)
                if gid not in ("plugdemo",):
                    self.assertFalse(any(w in text for w in weapons), "%s shows a weapons label" % gid)
        # nfsu2 names its parts by prefix, never "map"
        nfs = gamereg.get("nfsu2")
        self.assertEqual(gamereg.label_key(nfs, {"kind": "models", "name": "car 350z"}), "gr.item.car")
        self.assertEqual(gamereg.label_key(nfs, {"kind": "models", "name": "track a4011"}), "gr.item.track")
        self.assertEqual(gamereg.label_key(gamereg.get("unity.lethal"), {"kind": "models", "name": "main"}), "gr.item.scene")
        # last request: stored per game, never shown under another game
        mem = {}
        st = self.fx.status()
        st.update(map="cstrike/de_dust2", state="ready", size=10, models={"mod": "unity.cloverpit.main", "state": "ready", "size": 5})
        gamereg.note_requests(mem, st, 1.0)
        self.assertEqual(set(mem) - {"_requests"}, {"cs", "unity.cloverpit"})
        self.assertEqual(mem["cs"]["label"], "gr.item.map")
        self.assertEqual(mem["unity.cloverpit"]["label"], "gr.item.scene")

    def test_strings_in_all_languages_without_banned_words(self):
        from i18n_catalog_gamereg import CATALOG_GAMEREG
        banned = ("free", "kostenlos", "無料", "公式", "非公式")
        for key, vals in CATALOG_GAMEREG.items():
            self.assertEqual(len(vals), 3, key)
            for v in vals:
                self.assertTrue(v, key)
                self.assertFalse(any(b in v.lower() for b in banned), (key, v))
        for lang in ("en", "de", "ja"):
            i18n.set_lang(lang)
            for g in gamereg.games():
                for k in list(g.labels.values()) + list(g.name_labels.values()) + [g.default_label]:
                    self.assertNotEqual(i18n.tr(k), k, (lang, k))
            for st in ("notfound", "stopped", "paused", "building", "waiting_world", "waiting", "ready", "on_demand", "idle", "disk_low"):
                self.assertNotEqual(i18n.tr("gr.state." + st), "gr.state." + st)
        i18n.set_lang("en")

    # ---- the scheduler drains everything; every world request is then a cache hit
    def test_scheduler_drains_and_every_request_is_a_hit(self):
        jobs = self.fx.plan(("valve",))
        sch = pc.Scheduler()
        ran = []
        for _ in range(1000):
            files = self.fx.files()
            job = sch.next(jobs, files)
            if job is None:
                break
            ran.append(job)
            if job.kind == "models":
                sch.done_job(job)
            else:
                self.fx.write(pack_name(job))
        else:
            self.fail("scheduler never drained")
        self.assertEqual(sch.last_reason, "")
        files = self.fx.files()
        for j in jobs:
            if j.external or j.kind == "models":
                continue
            self.assertTrue(pc.job_cached(j, files), "request %s would still build on demand" % j.request())
        self.assertEqual(len({j.key for j in ran}), len(ran))       # no job twice
        self.fx.externals()
        st = self.fx.status()
        for gid, v in self.views(st).items():
            self.assertEqual((v["ready"], v["total"]), (self.fx.expect[gid], self.fx.expect[gid]), gid)
            self.assertEqual(v["state"], "ready", gid)
        # a restart resumes: the same plan against the same cache has nothing left (skips what is cached)
        self.assertIsNone(pc.Scheduler().next(self.fx.plan(), self.fx.files()))   # (a model prewarm is a cheap cache hit inside models.prewarm)

    def test_order_decides_next_job_and_new_games_go_last(self):
        jobs = self.fx.plan()
        files = self.fx.files()
        present = sorted({j.game for j in jobs if not j.external})
        sch = pc.Scheduler()
        for gid in present:
            sch.set_order([gid] + [g for g in gamereg.ids() if g != gid])
            self.assertEqual(sch.next(jobs, files).game, gid, gid)          # top game first, whatever the registry order is
        sch.set_order(["ut2004", "hl"])
        sch.append_new(["war3", "hl"])
        self.assertEqual(sch.order, ["ut2004", "hl", "war3"])
        self.assertEqual(sch.next(jobs, files).game, "ut2004")
        moved = gui.move_game(["hl", "cs", "war3"], "war3", -2)
        self.assertEqual(moved, ["war3", "hl", "cs"])
        self.assertEqual(gui.move_game(moved, "war3", -5), moved)           # clamped
        self.assertEqual(gui.queue_order(None, ["ut2004", "hl"])[:3], ["ut2004", "hl", "rose"])

    def test_pause_live_request_and_low_disk_stop_the_queue(self):
        jobs = self.fx.plan()
        files = self.fx.files()
        sch = pc.Scheduler()
        self.assertIsNone(sch.next(jobs, files, live_busy=True))
        self.assertEqual(sch.last_reason, "live")                           # a world request always goes first
        first = sch.next(jobs, files)
        paused = sch.next(jobs, files, paused={first.game})
        self.assertNotEqual(paused.game, first.game)
        every = {j.game for j in jobs if not j.external}
        self.assertIsNone(sch.next(jobs, files, paused=every))
        self.assertEqual(sch.last_reason, "paused")
        low = pc.Scheduler(free_bytes=lambda: 9 << 30)
        self.assertIsNone(low.next(jobs, files))
        self.assertEqual(low.last_reason, "disk")
        self.assertEqual(pc.hold_reason(9 << 30), "disk")
        self.assertEqual(pc.hold_reason(11 << 30), "")
        t = [0.0]
        f = pc.Scheduler(clock=lambda: t[0])
        j = f.next(jobs, files)
        f.failed_job(j)
        self.assertNotEqual(f.next(jobs, files).key, j.key)                 # a failed job waits out its cool-down, the queue moves on
        t[0] = pc.RETRY_S + 1
        self.assertEqual(f.next(jobs, files).key, j.key)

    def test_worlds_say_how_much_is_prepared(self):
        st = self.fx.status()
        rows = {r["key"]: r for r in firstrun.world_rows([], st, True)}
        n = self.fx.expect["ut2004"]
        self.assertIn("0/%d" % n, rows["ut2004"]["hint"])
        self.assertNotIn("automatisch gebaut", rows["ut2004"]["hint"])
        for j in [j for j in self.fx.plan() if j.game == "ut2004"]:
            self.fx.write(pack_name(j))
        rows = {r["key"]: r for r in firstrun.world_rows([], self.fx.status(), True)}
        self.assertIn(str(n), rows["ut2004"]["hint"])
        self.assertNotIn("/", rows["ut2004"]["hint"].split("(")[-1].split(")")[0] if "(" in rows["ut2004"]["hint"] else "")
        for lang in ("en", "de", "ja"):
            i18n.set_lang(lang)
            self.assertNotEqual(i18n.tr("wh.prepared", ready=1, total=2), "wh.prepared")
            self.assertNotEqual(i18n.tr("wh.all_prepared", total=2), "wh.all_prepared")
        i18n.set_lang("en")

    def test_unity_every_scene_and_own_install_folder(self):
        jobs = [j for j in self.fx.plan() if j.game.startswith("unity.")]
        self.assertEqual(len([j for j in jobs if j.game == "unity.lethal"]), UNITY_LEVELS["lethal"])      # ALL scenes, not only main
        self.assertEqual(len([j for j in jobs if j.game == "unity.cloverpit"]), UNITY_LEVELS["cloverpit"])
        self.assertTrue(all(j.spec.endswith("@v2") for j in jobs if j.game == "unity.lethal"))            # Lethal's world asks for the v2 format
        v = self.views(self.fx.status())
        self.assertEqual(v["unity.lethal"]["root"], "/games/lethal")                                      # not the CloverPit folder
        self.assertEqual(v["unity.cloverpit"]["root"], "/games/cloverpit")

    def test_last_request_survives_a_restart(self):
        mem = {}
        st = self.fx.status()
        st.update(map="cstrike/de_dust2", state="ready", size=10)
        gamereg.note_requests(mem, st, 5.0)
        self.assertTrue(gamereg.save_memory(self.fx.cache, mem))
        back = gamereg.load_memory(self.fx.cache)
        self.assertEqual(back["cs"]["name"], "de_dust2")
        self.assertEqual(back["cs"]["label"], "gr.item.map")
        self.assertEqual(gamereg.load_memory(os.path.join(self.fx.cache, "nope")), {})

    def test_expected_size_uses_real_sizes(self):
        jobs = self.fx.plan()
        for j in [j for j in jobs if j.game == "ut2004"][:1]:
            self.fx.write(pack_name(j), 3000)
        cached, total = pc.expected_bytes("ut2004", jobs, self.fx.files(), gp.scan_cache(self.fx.cache))
        self.assertEqual(cached, 3000)
        self.assertEqual(total, 3000 * self.fx.expect["ut2004"])            # 1 cached pack -> real average * every requestable map


if __name__ == "__main__":
    unittest.main()
