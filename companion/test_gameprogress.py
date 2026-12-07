"""gameprogress: per-game progress model against FAKE catalogues / cache file lists. No game data, no network, no Tk.

  cd companion && python3 -I -m unittest test_gameprogress
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gameprogress as gp  # noqa: E402


class CacheHelpers(unittest.TestCase):
    def test_hit_prefix_and_version(self):
        files = ["valve-c0a0-0123456789abcdef-v-aaaa11112222.bin", "nfsu2-car-350z-0123456789abcdef-v-1.gsn"]
        self.assertTrue(gp.cache_hit(files, "valve-c0a0-", "-v-aaaa11112222.bin"))
        self.assertFalse(gp.cache_hit(files, "valve-c0a0-", "-v-bbbb.bin"))
        self.assertTrue(gp.cache_hit(files, "nfsu2-car-350z-", ".gsn"))
        self.assertFalse(gp.cache_hit(files, "nfsu2-car-supra-", ".gsn"))
        self.assertEqual(gp.cache_count(files, "nfsu2-car-", ".gsn"), 1)

    def test_part_deduplicates(self):
        self.assertEqual(gp.part(["a", "a", None, "b"], lambda n: n == "a"), [1, 2])


class HalfLife(unittest.TestCase):
    def test_maps_per_mod_ready_against_cache(self):
        index = {
            "valve": {"maps": {"c0a0": {}, "c1a0": {}}},
            "cstrike": {"maps": {"de_dust2": {}}},
            "war3": {"maps": {"ignored": {}}},
        }
        files = ["valve-c0a0-abcdef0123456789-v-abc.bin"]
        row = gp.hl_progress(index, files, versions={"valve": "v-abc"})
        self.assertEqual(row["id"], "hl")
        self.assertEqual(row["parts"], {"valve": [1, 2], "cstrike": [0, 1]})
        self.assertEqual((row["ready"], row["total"]), (1, 3))
        self.assertEqual(row["eta_s"], -1)                 # no build history

    def test_stale_converter_pack_is_not_ready(self):
        index = {"valve": {"maps": {"c0a0": {}}}}
        files = ["valve-c0a0-abcdef0123456789-v-old.bin"]
        row = gp.hl_progress(index, files, versions={"valve": "v-new"})
        self.assertEqual(row["parts"]["valve"], [0, 1])

    def test_eta_from_map_history(self):
        index = {"valve": {"maps": {"a": {}, "b": {}, "c": {}}}}
        history = {"map|valve|a": 10.0, "map|valve|b": 20.0}
        row = gp.hl_progress(index, [], history=history)
        self.assertEqual(row["eta_s"], -1)                 # nothing builds right now: no remaining time
        self.assertEqual(row["state"], "waiting")          # pre-converted, not "on demand": 3 maps are queued
        row = gp.hl_progress(index, [], history=history, building=1)
        self.assertEqual(row["eta_s"], 45)                 # 3 maps * the 15 s average, only while one is building

    def test_remembered_failures_become_items(self):
        index = {"cstrike": {"maps": {"de_dust2": {}}}}
        failures = {"hl": [gp.failure_item("cstrike/de_dust2", "converter exit 2")]}
        row = gp.hl_progress(index, [], failures=failures)
        self.assertEqual(row["failed"], 1)
        self.assertEqual(row["failed_items"][0]["reason"], "converter exit 2")


class Nfsu2(unittest.TestCase):
    def test_cars_tracks_rooms_tiles(self):
        index = {"nfsu2": {"game_root": "/fake", "cars": ["350z", "supra"], "rooms": ["crib01"],
                           "tracks": ["c4301", "a4011"]}}
        files = ["nfsu2-car-350z-0123456789abcdef-v-111111111111.gsn",
                 "nfsu2-tune-350z-0123456789abcdef-v-111111111111.gsn",
                 "nfsu2-track-c4301-0123456789abcdef-v-111111111111.gsn",
                 "nfsu2-tile-a1-0123456789abcdef-v-111111111111.gsn",
                 "nfsu2-tile-a2-0123456789abcdef-v-111111111111.gsn"]
        row = gp.nfsu2_progress(index, files, tile_state={"total": 4, "done": 2, "failed": 1})
        self.assertEqual(row["parts"]["cars"], [1, 2])
        self.assertEqual(row["parts"]["tracks"], [1, 2])
        self.assertEqual(row["parts"]["rooms"], [0, 1])
        self.assertEqual(row["parts"]["tiles"], [2, 4])
        self.assertEqual(row["total"], 9)
        self.assertEqual(row["ready"], 4)
        self.assertEqual(row["failed"], 1)                 # the tile pre-build failure (no per item name)

    def test_eta_per_kind(self):
        index = {"nfsu2": {"game_root": "/fake", "cars": ["350z", "supra"], "rooms": [], "tracks": ["c4301"]}}
        history = {"models|nfsu2|car 350z": 10.0, "models|nfsu2|track c4301": 30.0}
        row = gp.nfsu2_progress(index, [], tile_state={"total": 0}, history=history, building=1)
        self.assertEqual(row["eta_s"], 50)                 # 2 cars * 10 + 1 track * 30

    def test_prebuild_failure_memory(self):
        index = {"nfsu2": {"game_root": "/fake", "cars": ["a"], "rooms": [], "tracks": []}}
        failures = {"nfsu2": [gp.failure_item("nfsu2.car.a", "PHYS record missing")]}
        row = gp.nfsu2_progress(index, [], failures=failures)
        self.assertEqual(row["failed"], 1)
        self.assertIn("PHYS", row["failed_items"][0]["reason"])


class RealCacheNames(unittest.TestCase):
    def test_directory_with_version_suffixes_and_all_rooms(self):
        version = "v-0123456789ab-zfix-abcdef123456"
        with tempfile.TemporaryDirectory() as cache:
            names = ["cstrike-de_dust2-0123456789abcdef-" + version + ".bin",
                     "models-cstrike-0123456789abcdef-v-111111111111.gsm",
                     "cstrike-de_dust-0123456789abcdef-" + version + ".bin.tmp",
                     "nfsu2-car-supra-0123456789abcdef-" + version + ".gsn",
                     "nfsu2-tune-supra-0123456789abcdef-" + version + ".gsn",
                     "nfsu2-car-supra_extra-0123456789abcdef-" + version + ".gsn",
                     "nfsu2-car-350z-0123456789abcdef-" + version + ".gsn.prezfix"]
            names += ["nfsu2-room-%s-0123456789abcdef-%s.gsn" % (r, version) for r in gp.nfsu2.ROOMS]
            names += ["nfsu2-tile-a1-0123456789abcdef-%s.gsn" % v for v in (version, "v-111111111111")]
            for name in names:
                with open(os.path.join(cache, name), "wb") as f:
                    f.write(b"fake pack")
            data = gp.build(cache_dir=cache, hl_versions={"": version}, index={
                "cstrike": {"maps": {"de_dust2": {}, "de_dust": {}}},
                "nfsu2": {"rooms": list(gp.nfsu2.ROOMS), "cars": ["supra", "350z"], "tracks": []}})
            hl, nfs = data["games"]["hl"], data["games"]["nfsu2"]
            self.assertEqual(hl["parts"], {"cstrike": [1, 2]})
            self.assertEqual(nfs["parts"]["rooms"], [8, 8])
            self.assertEqual(nfs["parts"]["cars"], [1, 2])
            self.assertEqual(nfs["parts"]["tiles"], [1, 1])
            self.assertTrue(gp.pack_hit(names, "cstrike-de_dust2-", ".bin", "v-0123456789ab"))


class RoseLike(unittest.TestCase):
    class Conv:
        PACKS = {"z1": {"kind": "zone"}, "z2": {"kind": "zone"}, "login": {"kind": "lobby"}, "avatar": {"kind": "avatar"}}
        MAP_ORDER = ("prontera", "izlude")

    def test_rose_counts_zones_only(self):
        state = {"packs": {"z1": {"state": "fresh", "seconds": 20}, "z2": {"state": "missing"},
                           "login": {"state": "fresh"}, "avatar": {"state": "fresh"}}}
        row = gp.rose_progress(self.Conv(), state, [], building=1)
        self.assertEqual(row["parts"], {"zones": [1, 2]})
        self.assertEqual(row["eta_s"], 20)                 # one zone left * 20 s

    def test_ro_counts_maps(self):
        state = {"packs": {"prontera": {"state": "fresh", "seconds": 5},
                           "izlude": {"state": "missing", "error": "data.grf not usable"},
                           "snd_common": {"state": "fresh"}}}
        row = gp.ro_progress(self.Conv(), state, [])
        self.assertEqual(row["parts"], {"maps": [1, 2]})
        self.assertEqual(row["failed"], 1)
        self.assertEqual(row["failed_items"][0]["name"], "izlude")

    def test_rose_none_without_catalogue(self):
        self.assertIsNone(gp.rose_progress(None, None, []))


class Unity(unittest.TestCase):
    def test_scenes_per_game(self):
        files = ["unity-cloverpit-level0-0123456789abcdef.gup"]
        rows = gp.unity_progress({"cloverpit": {}}, {"cloverpit": ["Menu", "Game"]}, files,
                                 requested={"cloverpit": ["level1"]}, names={"cloverpit": "Example Game"})
        self.assertIn("unity.cloverpit", rows)
        row = rows["unity.cloverpit"]
        self.assertEqual(row["name"], "Example Game")
        self.assertEqual(row["parts"], {"scenes": [1, 2]})
        self.assertEqual(row["eta_s"], -1)                # nothing builds: no remaining time (display names "Menu"/"Game" never match pack keys)


class BuildAll(unittest.TestCase):
    def test_merge_and_pause(self):
        data = gp.build(index={"valve": {"maps": {"a": {}}}}, cache_files=[], paused=("hl",),
                        plugin_entries={"demo": {"id": "demo", "name": "Demo", "parts": {"maps": [1, 3]},
                                                 "building": 1, "eta_s": 7}})
        self.assertEqual(data["rev"], gp.REV)
        self.assertTrue(data["games"]["hl"]["paused"])
        self.assertEqual(data["games"]["hl"]["priority"], "paused")
        plug = data["games"]["demo"]
        self.assertEqual((plug["ready"], plug["total"]), (1, 3))
        self.assertEqual(plug["building"], 1)
        self.assertEqual(plug["eta_s"], 7)
        self.assertFalse(plug["paused"])
        self.assertEqual(plug["source"], "plugin")

    def test_failure_book_roundtrip(self):
        d = tempfile.mkdtemp(prefix="gsvr_gp_")
        p = os.path.join(d, "failures.json")
        b = gp.FailureBook(p)
        b.remember("hl", "valve/c1a0", "broken bsp")
        b.remember("hl", "valve/c1a0", "broken bsp again")
        self.assertEqual(len(b.items("hl")), 1)
        self.assertEqual(b.items("hl")[0]["reason"], "broken bsp again")
        b2 = gp.FailureBook(p)
        self.assertEqual(b2.items("hl")[0]["name"], "valve/c1a0")
        b2.forget("hl", "valve/c1a0")
        self.assertEqual(gp.FailureBook(p).items("hl"), [])


class CompanionIntegration(unittest.TestCase):
    """State.game_progress(): the status.json wiring + the Pause toggle, fully faked (no game folder, no server)."""

    def make_state(self):
        import argparse
        import threading
        import companion
        s = companion.State.__new__(companion.State)
        s.args = argparse.Namespace(cache_dir=tempfile.mkdtemp(prefix="gsvr_gp_cache_"))
        s.index = {"valve": {"maps": {"c0a0": {}}}}
        s.lock = threading.Lock()
        s.gp_paused = set()
        s.gp_failures = gp.FailureBook(os.path.join(s.args.cache_dir, "f.json"))
        s._gp_cache = (0.0, None)
        s.nfspre = s.nfstracks = None
        s._unity_scan_at = 9e9
        s._unity_scan_running = False
        s.unity_scenes = {}
        s.models_wake = threading.Event()
        s.warm_wake = threading.Event()

        class Mgr:
            conv = None

            @staticmethod
            def state(cached=True):
                return {"install_ok": False, "packs": {}, "running": []}

        s.rosebuild, s.robuild = Mgr(), Mgr()
        s.tileprebuild = type("T", (), {"status": staticmethod(lambda: {"enabled": False, "total": 0})})()
        s.conv = type("C", (), {"version": "v-test"})()
        return s

    def test_status_rows_and_pause(self):
        s = self.make_state()
        data = s.game_progress()
        self.assertIn("hl", data["games"])
        self.assertEqual(data["games"]["hl"]["parts"]["valve"], [0, 1])
        r = s.set_game_paused("hl", True, log_fn=lambda m: None)
        self.assertTrue(r["ok"])
        self.assertTrue(s.game_paused("hl"))
        self.assertTrue(s.game_progress()["games"]["hl"]["paused"])
        s.set_game_paused("hl", False, log_fn=lambda m: None)
        self.assertFalse(s.game_paused("hl"))

    def test_bad_game_id_is_refused(self):
        s = self.make_state()
        self.assertFalse(s.set_game_paused("../x", True)["ok"])


if __name__ == "__main__":
    unittest.main()
