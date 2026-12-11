"""companion-perf (2026-12-10): the stale world must not hold other games, tiles build in parallel, status tells what really converts."""
import os, sys, threading, time, types, unittest, tempfile, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import buildprog, buildsched, companion, gameprogress, nfsu2
from test_nfsu2 import gsc1


class StaleWorld(unittest.TestCase):
    def state(self, vr, world_ok=True, key="gtavc"):
        st = types.SimpleNamespace(vr_probe=types.SimpleNamespace(running=lambda: vr), world_ok=world_ok, world="wrld_x")
        st.world_key = lambda: key
        st.game_now = lambda: "gtavc"
        st.playing = lambda now=None: False
        return st

    def test_no_vrchat_no_current_world_for_the_scheduler(self):
        self.assertIsNone(companion.State.sched_game_now(self.state(False)))
        self.assertEqual(companion.State.sched_game_now(self.state(True)), "gtavc")

    def test_pause_background_ignores_a_world_left_behind(self):
        self.assertFalse(companion.State.pause_background(self.state(False), "hl"))
        self.assertTrue(companion.State.pause_background(self.state(True), "hl"))

    def test_probe_failure_keeps_the_old_behaviour(self):
        st = self.state(True)
        st.vr_probe = types.SimpleNamespace(running=lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(companion.State.sched_game_now(st), "gtavc")


class JobState(unittest.TestCase):
    def test_waiting_job_is_not_building(self):
        t = buildprog.Tracker()
        j = t.job("map", "cstrike", "de_storm")
        j.work = types.SimpleNamespace(state=buildsched.WAITING)
        self.assertEqual(t.public()[0]["state"], "waiting")
        j.work.state = buildsched.PAUSED
        self.assertEqual(t.public()[0]["state"], "paused")
        j.work.state = buildsched.RUNNING
        self.assertEqual(t.public()[0]["state"], "building")
        t.finish(j)

    def test_elapsed_excludes_wait_and_pause(self):
        t = buildprog.Tracker()
        j = t.job("models", "ut2004", "dm-x")
        j.t0 = 0.0
        j.work = types.SimpleNamespace(state=buildsched.RUNNING, t_start=100.0, paused_total=30.0, paused_at=None)
        self.assertAlmostEqual(j.elapsed(160.0), 30.0)                        # 160 - start 100 - paused 30
        j.work.paused_at = 150.0
        self.assertAlmostEqual(j.elapsed(160.0), 20.0)                        # a running pause does not count either
        t.finish(j)

    def test_progress_counts_only_converting(self):
        rows = [{"kind": "map", "mod": "cstrike", "name": "a", "state": "building"}, {"kind": "map", "mod": "cstrike", "name": "b", "state": "waiting"},
                {"kind": "map", "mod": "bshift", "name": "c", "state": "paused"}, {"kind": "map", "mod": "valve", "name": "d"}]
        g = gameprogress.build(index={"valve": {"maps": {"c0a0": {}, "d": {}}}, "cstrike": {"maps": {"a": {}, "b": {}}}}, cache_dir=None, cache_files=[], build_rows=rows)
        hl = g["games"]["hl"]
        self.assertEqual(hl["building"], 2)                                   # a + d; b waits, c is paused


class CacheListingIndex(unittest.TestCase):
    """pack_hit / map_hit answer from a per-listing prefix index; the answers must equal the old regex scan over the whole listing"""

    @staticmethod
    def old_pack_hit(files, prefix, extension, version=""):
        import re
        tail = re.escape(str(version)) + r"(?:-[a-z0-9-]+)?" if version else r"[vs]-[a-z0-9-]+"
        pat = re.compile(r"^" + re.escape(prefix) + r"[0-9a-f]{16}-" + tail + re.escape(extension) + r"$", re.I)
        return any(pat.fullmatch(str(f)) for f in files or ())

    def test_index_equals_scan(self):
        import random
        rnd = random.Random(7)
        files = []
        for _ in range(2000):
            files.append("%s-%s-%016x-%s%s" % (rnd.choice(["valve", "cstrike", "nfsu2-tile", "ut2004"]), rnd.choice(["c1a0", "de_dust2", "a1"]), rnd.getrandbits(64),
                                              rnd.choice(["s-b9d79ee2e19f-z958d00ce", "v-aabbccddeeff", "s-b9d79ee2e19f"]), rnd.choice([".bin", ".gup", ".tmp", ".BIN"])))
        files += ["valve-c1a0-XYZ-s-b9d.bin", "valve-c1a0-" + "0" * 15 + ".bin", "valve-c1a0-" + "A" * 16 + "-S-B9D79EE2E19F.bin"]
        for pre in ("valve-c1a0-", "cstrike-de_dust2-", "nfsu2-tile-a1-", "nothere-"):
            for ext in (".bin", ".gup"):
                for ver in ("", "b9d79ee2e19f", "s-b9d79ee2e19f"):
                    self.assertEqual(gameprogress.pack_hit(files, pre, ext, ver), self.old_pack_hit(files, pre, ext, ver), (pre, ext, ver))
        # a changed listing (same object, new length) is re-indexed
        files.append("valve-zz-%016x-s-b9d79ee2e19f.bin" % 5)
        self.assertTrue(gameprogress.pack_hit(files, "valve-zz-", ".bin"))

    def test_pass_over_many_jobs_is_fast(self):
        files = ["gtavc-tile-a%d-%016x-v-a3522383f43a.gsn" % (i, i * 7919) for i in range(8000)]
        t0 = time.monotonic()
        for i in range(800):
            gameprogress.map_hit("valve", "map%d" % i, files, "")
        self.assertLess(time.monotonic() - t0, 0.5)                       # the old scan took ~1 s per such pass


class Summary(unittest.TestCase):
    def test_external_builder_and_pool_by_game(self):
        s = buildsched.Scheduler()
        s.configure(buildsched.Env(idle=lambda: True, workers=lambda: 8))
        s.set_external("gtavc", running=6, queued=300, done=100, total=400)
        sm = s.summary()
        self.assertEqual((sm["running_n"], sm["waiting_n"]), (6, 300))
        self.assertEqual(sm["external"]["gtavc"]["done"], 100)
        st = s.status()
        self.assertEqual(st["running_n"], 6)
        s.set_external("gtavc", running=0)
        self.assertEqual(s.summary()["running_n"], 0)

    def test_external_report_expires(self):
        now = [0.0]
        s = buildsched.Scheduler(clock=lambda: now[0])
        s.configure(buildsched.Env(idle=lambda: True))
        s.set_external("gtavc", running=3)
        now[0] += s.EXTERNAL_TTL_S + 1
        self.assertEqual(s.summary()["running_n"], 0)


class TileParallel(unittest.TestCase):
    def test_tiles_build_in_parallel_up_to_the_pool_headroom(self):
        d = tempfile.mkdtemp(prefix="nfstilepar")
        try:
            city = os.path.join(d, "city.gsc")
            with open(city, "wb") as fh:
                fh.write(gsc1([(i, i * 100, i * 100, i * 100 + 10, i * 100 + 10) for i in range(10)]))
            state = types.SimpleNamespace(lock=threading.Lock(), index={"nfsu2": {"game_root": d}}, args=types.SimpleNamespace(cache_dir=d))
            gate = threading.Lock()
            cur = [0, 0]

            class B:
                def build(self, cache_dir, spec, root, log=print):
                    if spec.startswith("nfsu2.city."):
                        return {"path": city, "size": 1, "seconds": 0.0, "cached": False}
                    with gate:
                        cur[0] += 1
                        cur[1] = max(cur[1], cur[0])
                    time.sleep(0.15)
                    with gate:
                        cur[0] -= 1
                    return {"path": city, "size": 7, "seconds": 0.0, "cached": False}

            old = buildsched.SCHED.background_headroom
            buildsched.SCHED.background_headroom = lambda: 4
            try:
                p = nfsu2.TilePrebuild(max_tiles=10)
                p.start()
                b = B()
                p.step(state, b, log=lambda *a: None)                       # plan
                t0 = time.monotonic()
                while p.active():
                    p.step(state, b, log=lambda *a: None)
                el = time.monotonic() - t0
            finally:
                buildsched.SCHED.background_headroom = old
            self.assertEqual((p.done, p.failed, p.status()["running"]), (10, 0, 0))
            self.assertEqual(cur[1], 4)                                       # four at once (the headroom), never more
            self.assertLess(el, 10 * 0.15 * 0.6)                              # clearly faster than serial
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
