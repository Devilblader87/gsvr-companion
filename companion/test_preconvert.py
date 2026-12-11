"""Pre-convert contract (preconvert.py + gamereg.py): every registered game with an install either has background jobs from
plan() or is explicitly flagged as covered by its own manager / unconvertible in the registry. The queue keeps the player's
order, runs up to min(worker limit, 4) background builds in one fair shared pool, stops for a live world request, a pause,
a hold or a full disk, and resumes exactly where it was.

Synthetic registry + index for every game - no game data, no network, no converter.

Run: cd companion && python3 -I test_preconvert.py
"""
import os
import re
import sys
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gamereg  # noqa: E402
import models  # noqa: E402
import nfsu2  # noqa: E402
import plugins  # noqa: E402
import preconvert as pc  # noqa: E402

GARAGE = list(nfsu2.GARAGE_CARS[:2])
OTHER_CAR = "car%02d" % 77


def synthetic_index():
    """one whole install catalogue per game family (map / car / room / scene names are made up)"""
    idx = {}
    for mod, n in (("valve", 4), ("cstrike", 3), ("czero", 2), ("gearbox", 2), ("bshift", 2), ("svencoop", 3),
                   ("ricochet", 1), ("dmc", 2), ("tfc", 1), ("dod", 1)):
        idx[mod] = {"game_root": "/games/" + mod, "maps": {"%s_map%d" % (mod, i): {} for i in range(n)}}
    idx["war3"] = {"game_root": "/games/war3", "maps": {"(2)one": {}, "(4)two": {}}}
    idx["ut2004"] = {"game_root": "/games/ut2004", "maps": {"dm-gael": {}, "dm-deck17": {}}}
    idx["nfsu2"] = {"game_root": "/games/nfsu2", "cars": GARAGE + [OTHER_CAR], "rooms": list(nfsu2.ROOMS[:2]),
                    "tracks": ["a4011", "a4012"]}
    idx["nfsu2"]["car_classes"] = {c: {"vehicle_class": "player", "tuning": True} for c in idx["nfsu2"]["cars"]}   # fresh capability index
    idx["unity"] = {"game_root": "/games/cloverpit", "maps": {}, "games": ["cloverpit", "lethal"],
                    "roots": {"cloverpit": "/games/cloverpit", "lethal": "/games/lethal"}}
    idx["plugdemo"] = {"game_root": "/games/plugdemo", "maps": {"mp_one": {}, "mp_two": {}}}
    idx["plugauto"] = {"game_root": "/games/plugauto", "maps": {"auto_one": {}, "auto_two": {}}}
    return idx


LEVELS = {"cloverpit": ["level0", "level1"], "lethal": ["main", "level2"]}


class Contract(unittest.TestCase):
    def setUp(self):
        self.hooks = patch.object(plugins, "_hooks", {})
        self.hooks.start()
        self.addCleanup(self.hooks.stop)
        plugins.PluginAPI("demo").add_registry_game(
            gamereg.Game("plugdemo", "Demo game", mods=("plugdemo",), installs=("plugdemo",), world="demo",
                         labels={"map": gamereg.ITEM_MAP}, default_label=gamereg.ITEM_MAP, cache_prefixes=("plugdemo-",)),
            world=("demo", "", "Demo world", ("plugdemo",), True),
            progress=("plugdemo", "Demo game", "plugdemo", ".bin",
                      re.compile(r"^plugdemo-([a-z0-9_]+)-[0-9a-f]{16}-.*\.bin$", re.I), None),
            preconvert_mods=("plugdemo",), before="nfsu2")
        # a second plug-in game WITHOUT the registry.preconvert hook: the registry fallback still creates its background jobs
        plugins.PluginAPI("demo").add_registry_game(
            gamereg.Game("plugauto", "Auto game", mods=("plugauto",), installs=("plugauto",), world="auto",
                         labels={"map": gamereg.ITEM_MAP}, default_label=gamereg.ITEM_MAP, cache_prefixes=("plugauto-",)))
        self.index = synthetic_index()

    def jobs(self, models_mods=()):
        return pc.plan(self.index, models_mods=set(models_mods), unity_levels=LEVELS)

    # ---- every installed game has background work or an explicit registry flag
    def test_universal_every_installed_game_has_background_work_or_a_flag(self):
        jobs = self.jobs(models.PREWARM_MODS)
        for g in gamereg.games():
            plan_jobs = [j for j in jobs if j.game == g.id and not j.external]
            if g.preconvert == gamereg.PRECONVERT_MANAGER:
                self.assertIn(g.id, ("rose", "ro"), g.id)          # its own manager prebuilds on detection
                self.assertFalse(plan_jobs, "%s must not be duplicated by plan()" % g.id)
            elif g.preconvert == gamereg.PRECONVERT_UNCONVERTIBLE:
                self.assertTrue(g.preconvert_reason, g.id)
                self.assertFalse(plan_jobs, g.id)
            else:
                self.assertTrue(plan_jobs, "%s has an install but no background job" % g.id)
                self.assertFalse(g.on_demand, "%s must not be on request" % g.id)

    def test_plan_covers_every_part(self):
        jobs = self.jobs(models.PREWARM_MODS)
        by = {}
        for j in jobs:
            by.setdefault(j.game, []).append(j)
        self.assertEqual(len(by["hl"]), 16 + 6)                    # 16 maps + one models pack for each PREWARM_MODS mod of the family
        self.assertEqual(len(by["cs"]), 5 + 1)                     # cstrike 3 + czero 2 + cstrike models
        self.assertEqual(len(by["war3"]), 2)
        self.assertEqual(len(by["ut2004"]), 2)                     # one pack per map, each one answers models=ut2004.<map> (map + models)
        self.assertEqual([j.spec for j in by["ut2004"]], ["ut2004.dm-deck17", "ut2004.dm-gael"])
        self.assertEqual(len(by["nfsu2"]), 8)                      # 2 rooms + car/tune of 3 cars (2 garage = external)
        self.assertEqual(len([j for j in by["nfsu2"] if j.external]), 4)
        self.assertEqual(len(by["unity.cloverpit"]), 2)            # every scene, not only main
        self.assertEqual(len(by["unity.lethal"]), 2)
        self.assertTrue(all(j.spec.endswith("@v2") for j in by["unity.lethal"]))
        self.assertEqual(len(by["plugdemo"]), 2)                   # plug-in registry hook
        self.assertEqual(len(by["plugauto"]), 2)                   # plug-in game without the hook: registry fallback
        self.assertNotIn("rose", by)
        self.assertNotIn("ro", by)

    # ---- background pool size
    def test_background_pool_is_min_worker_limit_four_one_while_playing_two_on_small_ram(self):
        # N = min(scheduler worker limit, 4); the rule answers 5 here (cpu 8 -> 6, free 8 GB -> 5)
        self.assertEqual(pc.background_workers(free_ram_gb=8.0, cpu=8, total_ram_gb=32.0), 4)
        self.assertEqual(pc.background_workers(free_ram_gb=64.0, cpu=16, total_ram_gb=32.0), 4)   # capped at 4
        self.assertEqual(pc.background_workers(worker_limit=6, total_ram_gb=32.0), 4)
        self.assertEqual(pc.background_workers(worker_limit=3, total_ram_gb=32.0), 3)
        self.assertEqual(pc.background_workers(worker_limit=6, total_ram_gb=8.0), 2)              # < 16 GB RAM
        self.assertEqual(pc.background_workers(worker_limit=1, total_ram_gb=8.0), 1)
        self.assertEqual(pc.background_workers(worker_limit=6, total_ram_gb=32.0, playing=True), 1)  # play= heartbeat
        self.assertEqual(pc.background_workers(worker_limit=6, total_ram_gb=32.0, vr_world=True), 1)  # a VR world runs
        self.assertEqual(pc.background_workers(free_ram_gb=1.0, cpu=8, total_ram_gb=32.0), 1)     # low free memory
        self.assertEqual(pc.background_workers(free_ram_gb=8.0, cpu=8, load_pct=95, total_ram_gb=32.0), 1)  # busy CPU
        self.assertEqual(pc.background_workers(free_ram_gb=8.0, cpu=2, total_ram_gb=32.0), 1)     # not enough cores
        import hostinfo
        with patch.object(hostinfo.HOST, "public", return_value={"ram_free_mb": -1}):
            self.assertEqual(pc.background_workers(cpu=8, total_ram_gb=32.0), 1)                  # unknown reading: conservative
        self.assertEqual(pc.background_workers(worker_limit=6, max_workers=0, total_ram_gb=32.0), 1)

    # ---- order, fair slots, live priority, holds, resume
    def test_slots_are_fair_lower_game_never_starves_behind_hl(self):
        jobs = self.jobs()
        files = []
        sched = pc.Scheduler()
        sched.set_order(["hl", "ut2004"])
        pair = sched.next_many(jobs, files, limit=2)
        self.assertEqual([j.game for j in pair], ["hl", "ut2004"])       # one pack of each game, player's order first
        # the next call continues the sweep with games that have not had a slot yet
        more = sched.next_many(jobs, files, limit=2, exclude={j.key for j in pair})
        self.assertEqual(len({j.game for j in more}), 2)                 # still one pack per game
        self.assertFalse({j.game for j in more} & {"hl", "ut2004"})      # the sweep reaches the other games first
        # even with the whole HL family queued first, UT2004 gets its first pack in the very first round
        sched2 = pc.Scheduler()
        sched2.set_order(["hl"] + [g for g in gamereg.ids() if g != "hl"])
        first = sched2.next_many(jobs, files, limit=1)
        self.assertEqual(first[0].game, "hl")
        second = sched2.next_many(jobs, files, limit=1, exclude={first[0].key})
        self.assertNotEqual(second[0].game, "hl")                        # a free slot goes to the next game, not HL's queue
        self.assertEqual(second[0].game, "cs")                           # the next game in the player's order with work
        # a whole sweep reaches every game with work before a second pack of any game
        sweep = pc.Scheduler()
        sweep.set_order([g for g in gamereg.ids() if not g.startswith("unity")])
        n_games = len({j.game for j in jobs if not j.external})
        picked = sweep.next_many(jobs, files, limit=n_games)
        games = [j.game for j in picked]
        self.assertEqual(len(games), len(set(games)))                   # one pack per game in the first round

    def test_exclude_never_starts_one_job_twice(self):
        jobs = self.jobs()
        sched = pc.Scheduler()
        first = sched.next(jobs, [])
        more = sched.next_many(jobs, [], exclude={first.key}, limit=2)
        self.assertNotIn(first.key, {j.key for j in more})
        self.assertEqual(len(more), 2)
        self.assertEqual(len({j.key for j in more}), 2)

    def test_live_request_pause_disk_and_cool_down_stop_the_pool(self):
        jobs = self.jobs()
        sched = pc.Scheduler()
        self.assertEqual(sched.next_many(jobs, [], live_busy=True, limit=2), [])
        self.assertEqual(sched.last_reason, "live")                           # a world request always goes first
        first = sched.next(jobs, [])
        paused = {j.game for j in jobs if j.game != first.game}
        picked = sched.next_many(jobs, [], paused=paused, limit=2)
        self.assertTrue(picked)
        self.assertEqual({j.game for j in picked}, {first.game})            # the paused games' slots stay empty
        every = {j.game for j in jobs if not j.external}
        self.assertEqual(sched.next_many(jobs, [], paused=every, limit=2), [])
        self.assertEqual(sched.last_reason, "paused")
        low = pc.Scheduler(free_bytes=lambda: 9 << 30)
        self.assertEqual(low.next_many(jobs, [], limit=2), [])
        self.assertEqual(low.last_reason, "disk")
        # a failed job waits its cool-down; the queue moves on; after RETRY_S it is tried again (resume)
        t = [0.0]
        clocked = pc.Scheduler(clock=lambda: t[0])
        job = clocked.next(jobs, [])
        clocked.failed_job(job)
        nxt = clocked.next(jobs, [])
        self.assertNotEqual(nxt.key, job.key)
        t[0] = pc.RETRY_S + 1
        again = {j.key for j in clocked.next_many(jobs, [], limit=len([j for j in jobs if not j.external]))}
        self.assertIn(job.key, again)                                         # retried, not lost (a whole sweep is eligible again)
        # a restart resumes from the same cache: nothing cached is planned twice
        sched.done_job(first)
        self.assertNotEqual(sched.next(jobs, []).key, first.key)

    def test_hold_reasons_match_the_progress_words(self):
        self.assertEqual(pc.hold_reason(9 << 30), "disk")
        self.assertEqual(pc.hold_reason(11 << 30), "")


class GiveUpRule(unittest.TestCase):
    """a pack that fails twice with the same converter version is given up by the background (every game); live requests are not touched"""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="giveup-")
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        self.path = os.path.join(self.dir, pc.GIVEUP_FILE)
        self.ver = ["v1"]
        self.t = [0.0]
        self.jobs = [pc.Job("ut2004", "spec", "ut2004", "dm-x", "ut2004.dm-x"), pc.Job("valve", "map", "valve", "c1a0")]

    def sched(self):
        return pc.Scheduler(clock=lambda: self.t[0], giveup=pc.GiveUp(self.path), ver_fn=lambda j: self.ver[0])

    def keys(self, s):
        return {j.key for j in s.next_many(self.jobs, [], limit=4)}

    def test_two_failures_stop_the_background_retry(self):
        s = self.sched()
        j = self.jobs[0]
        self.assertFalse(s.failed_job(j, "ZeroDivisionError: division by zero"))      # 1st: cool-down only
        self.assertNotIn(j.key, self.keys(s))
        self.t[0] += pc.RETRY_S + 1
        self.assertIn(j.key, self.keys(s))                                             # tried once more after the cool-down
        self.assertTrue(s.failed_job(j, "ZeroDivisionError: division by zero"))      # 2nd: given up
        for _ in range(3):
            self.t[0] += pc.RETRY_S * 10
            self.assertNotIn(j.key, self.keys(s))                                      # no third background start, ever
        self.assertIn(self.jobs[1].key, self.keys(s))                                  # other packs are untouched
        s.next_many(self.jobs, [], limit=4)
        self.assertEqual(s.last_reason, "")
        only = pc.Scheduler(clock=lambda: self.t[0], giveup=s.giveup, ver_fn=lambda j: self.ver[0])
        self.assertEqual(only.next_many([j], [], limit=2), [])
        self.assertEqual(only.last_reason, "failed")

    def test_other_version_and_explicit_retry_release_it(self):
        s = self.sched()
        j = self.jobs[0]
        s.failed_job(j, "boom")
        s.failed_job(j, "boom")
        self.t[0] += pc.RETRY_S + 1
        self.assertNotIn(j.key, self.keys(s))
        self.ver[0] = "v2"                                                             # converter updated -> tried again
        self.assertIn(j.key, self.keys(s))
        self.assertFalse(s.failed_job(j, "boom"))                                      # the count starts over for the new version
        self.t[0] += pc.RETRY_S + 1
        self.assertIn(j.key, self.keys(s))
        s.failed_job(j, "boom")
        self.t[0] += pc.RETRY_S + 1
        self.assertNotIn(j.key, self.keys(s))
        self.assertEqual(s.retry_game("ut2004"), [j.key])                              # explicit retry (POST /game/retry)
        self.assertIn(j.key, self.keys(s))
        self.assertEqual(s.retry_game("ut2004"), [])

    def test_a_different_game_retry_does_not_release_this_one(self):
        s = self.sched()
        j = self.jobs[0]
        s.failed_job(j, "boom")
        s.failed_job(j, "boom")
        self.assertEqual(s.retry_game("valve"), [])
        self.t[0] += pc.RETRY_S + 1
        self.assertNotIn(j.key, self.keys(s))

    def test_memo_survives_a_restart(self):
        s = self.sched()
        j = self.jobs[0]
        s.failed_job(j, "line one\nline two")
        s.failed_job(j, "line one\nline two")
        again = self.sched()                                                           # a new process reads the file
        self.assertNotIn(j.key, self.keys(again))
        self.assertEqual(again.giveup.error(j.key), "line one")
        half = self.sched()
        self.ver[0] = "v9"
        self.assertIn(j.key, self.keys(half))                                          # new converter version after the restart: retried

    def test_one_failure_survives_a_restart_as_one(self):
        s = self.sched()
        s.failed_job(self.jobs[0], "boom")
        again = self.sched()
        self.assertTrue(again.failed_job(self.jobs[0], "boom"))                        # the second one (in another session) gives up

    def test_first_error_line_is_scrubbed(self):
        home = os.path.expanduser("~")
        line = pc.first_error_line("\n\nbad file %s/secret/x.ut2\nTraceback" % home)
        self.assertNotIn(home, line)
        self.assertTrue(line.startswith("bad file"))

    def test_live_request_path_ignores_the_memo(self):
        # a live world request builds through prewarm._build_map / models.run_job, which never consult the give-up memo (only Scheduler._todo does)
        import inspect, prewarm
        for fn in (prewarm._build_map, models.run_job, pc.job_cached):
            self.assertNotIn("giveup", inspect.getsource(fn).lower())
        s = self.sched()
        s.failed_job(self.jobs[0], "boom")
        s.failed_job(self.jobs[0], "boom")
        self.assertTrue(s.giveup.blocked(self.jobs[0].key, "v1"))                      # blocked for the background ...
        self.assertTrue(s.giveup.keys())                                               # ... and nothing in the memo API stops a direct build


if __name__ == "__main__":
    unittest.main()
