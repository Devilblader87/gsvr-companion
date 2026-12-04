"""NFSU2 garage pre-build (companion/nfsprebuild.py, nfsu2-preload): plan / order, one at a time, pause rules, wait_same, preempt, failure retry,
pinned garage packs vs PackBuilder.prune (+ KEEP), State.nfsu2_pause_reason, the request routing in companion.py, the car list vs the world's car lot.

Run: cd companion && python3 -m unittest test_nfsprebuild
No game files, no network, fake builders only."""
import os, re, shutil, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import buildprog, nfsprebuild as NP, nfsu2          # noqa: E402

V = "v-aaaaaaaaaaaa"


def entry(cars=None):
    return {"game_root": "/g", "cars": list(nfsu2.GARAGE_CARS if cars is None else cars) + ["spoiler", "wheels"], "rooms": [], "tracks": [], "sounds": []}


class FakePB:
    version = V

    def __init__(self, fail=()):
        self.calls, self.fail, self.pinned = [], set(fail), frozenset()
        self.gate = None
        self.cancel_during = None               # mod: cancel via the thread's scope token inside the build

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        if self.gate is not None:
            self.gate.wait(5)
        if mod in self.fail:
            raise RuntimeError("boom")
        return {"size": 5 << 20, "cached": False, "seconds": 1.0, "path": "/x", "key": mod}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def mk(cache="/c", pb=None, pause=lambda: None, enabled=True, e=None, clock=None):
    pb = pb or FakePB()
    ent = entry() if e is None else e
    return NP.Prebuilder(cache, lambda: (ent, pb), pause, log=lambda *_a: None, enabled=enabled, clock=clock or time.monotonic), pb


class Plan(unittest.TestCase):
    def test_29_cars_and_order(self):
        it = NP.plan(entry())
        self.assertEqual(len(nfsu2.GARAGE_CARS), 29)
        self.assertEqual(len(it), 58)
        self.assertEqual(it[:4], [("car", "350z"), ("tune", "350z"), ("car", "3000gt"), ("tune", "3000gt")])     # 350z first, then lot order
        self.assertEqual(len(set(it)), 58)
        for i in range(0, 58, 2):
            self.assertEqual((it[i][0], it[i + 1][0], it[i][1]), ("car", "tune", it[i + 1][1]))                  # car pack, then its tune pack
        self.assertNotIn(("car", "spoiler"), it)                                                                 # CARS/SPOILER, CARS/WHEELS are not cars

    def test_only_installed_cars(self):
        it = NP.plan(entry(("350z", "rx7")))
        self.assertEqual(it, [("car", "350z"), ("tune", "350z"), ("car", "rx7"), ("tune", "rx7")])
        self.assertEqual(NP.plan(None), [])

    def test_specs_are_valid_requests(self):
        for k, i in NP.plan(entry()):
            self.assertEqual(nfsu2.parse_spec(NP.mod_of((k, i))), (k, i))

    def test_car_list_matches_the_world_lot(self):
        src = os.environ.get("GSVR_WORLD_TREE", REPO) + "/unity/Assets/GoldSrcVR/Editor/GsvrNfsCarLot.cs"      # the companion branch has no world tree: GSVR_WORLD_TREE=<world worktree>
        if not os.path.isfile(src):
            self.skipTest("world source not in this tree")
        with open(src, encoding="utf-8") as fh:
            ids = re.findall(r'\{\s*"([a-z0-9_]+)",\s*"[^"]*",\s*"[^"]*"\s*\}', fh.read())
        self.assertEqual(tuple(ids), nfsu2.GARAGE_CARS)


class Steps(unittest.TestCase):
    def test_one_item_per_step_in_order(self):
        pb, fake = mk()
        res = [pb.step() for _ in range(58)]
        self.assertEqual(res, ["built"] * 58)
        self.assertEqual(fake.calls[:3], ["nfsu2.car.350z", "nfsu2.tune.350z", "nfsu2.car.3000gt"])
        self.assertEqual(len(set(fake.calls)), 58)
        self.assertEqual(pb.step(), "all-ready")
        p = pb.public()
        self.assertEqual((p["ready"], p["total"], p["failed"], p["current"], p["state"], p["done"]), (58, 58, 0, None, "ready", True))
        self.assertEqual(p["bytes"], 58 * (5 << 20))
        self.assertEqual(fake.pinned, NP.pinned_specs(NP.plan(entry())))
        self.assertEqual(len(fake.calls), 58)                                   # all-ready: nothing is built or re-validated again

    def test_off_and_no_install(self):
        pb, fake = mk(enabled=False)
        self.assertEqual(pb.step(), "off")
        self.assertEqual(pb.public()["state"], "off")
        self.assertEqual(fake.calls, [])
        self.assertEqual(NP.Prebuilder("/c", lambda: None, lambda: None, log=lambda *_a: None).step(), "no-install")
        self.assertEqual(NP.Prebuilder("/c", lambda: (entry(), None), lambda: None, log=lambda *_a: None).step(), "no-install")

    def test_pause_rules(self):
        why = {"v": "world"}
        pb, fake = mk(pause=lambda: why["v"])
        self.assertEqual(pb.step(), "paused")
        self.assertEqual((pb.public()["paused"], pb.public()["state"]), ("world", "paused"))
        why["v"] = "live"
        self.assertEqual(pb.step(), "paused")
        self.assertEqual(fake.calls, [])
        why["v"] = None
        self.assertEqual(pb.step(), "built")
        self.assertIsNone(pb.public()["paused"])

    def test_failure_is_retried_later_and_others_continue(self):
        clk = Clock()
        pb, fake = mk(pb=FakePB(fail={"nfsu2.car.350z"}), clock=clk)
        self.assertEqual(pb.step(), "failed")
        self.assertEqual(pb.step(), "built")                                    # the next item, not the failed one again
        self.assertEqual(fake.calls, ["nfsu2.car.350z", "nfsu2.tune.350z"])
        for _ in range(56):
            pb.step()
        self.assertEqual(pb.step(), "all-ready")                                # only the failed one left: waits for the retry
        self.assertEqual((pb.public()["failed"], pb.public()["done"]), (1, False))
        clk.t += NP.FAIL_RETRY_S
        fake.fail.clear()
        self.assertEqual(pb.step(), "built")
        self.assertTrue(pb.public()["done"])

    def test_install_shrinks_plan(self):
        ent = entry()
        pb = NP.Prebuilder("/c", lambda: (ent, FakePB()), lambda: None, log=lambda *_a: None)
        for _ in range(4):
            pb.step()
        ent["cars"] = ["350z"]
        self.assertEqual(pb.step(), "all-ready")
        self.assertEqual((pb.public()["ready"], pb.public()["total"]), (2, 2))

    def test_run_loop_stops(self):
        pb, fake = mk(e=entry(("350z", "rx7")))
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
        self.assertEqual(len(fake.calls), 4)


class Preempt(unittest.TestCase):
    def running(self, pb, fake):
        fake.gate = threading.Event()
        t = threading.Thread(target=pb.step)
        t.start()
        for _ in range(300):
            if pb.public()["current"]:
                break
            time.sleep(0.01)
        return t

    def test_wait_same(self):
        pb, fake = mk()
        t = self.running(pb, fake)
        self.assertEqual(pb.public()["current"], "nfsu2.car.350z")
        self.assertFalse(pb.wait_same("nfsu2.tune.350z", timeout=0.1))          # another pack: no wait
        threading.Timer(0.2, fake.gate.set).start()
        t0 = time.monotonic()
        self.assertTrue(pb.wait_same("NFSU2.car.350z", timeout=5))              # the same pack: waits until it is done
        self.assertGreater(time.monotonic() - t0, 0.1)
        t.join(5)
        self.assertIsNone(pb.public()["current"])

    def test_wait_same_ends_on_cancel(self):
        pb, fake = mk()
        t = self.running(pb, fake)
        tok = buildprog.CancelToken()
        threading.Timer(0.2, tok.cancel).start()
        t0 = time.monotonic()
        pb.wait_same("nfsu2.car.350z", timeout=5, cancel=tok)                   # a live request meanwhile ends a warm request's wait
        self.assertLess(time.monotonic() - t0, 2.0)
        fake.gate.set()
        t.join(5)

    def test_preempt_decisions(self):
        pb, fake = mk()
        self.assertEqual(pb.preempt("nfsu2.car.rx7"), "idle")
        t = self.running(pb, fake)
        self.assertEqual(pb.preempt("nfsu2.car.350z"), "same")
        tok = pb.token
        tok.job = types.SimpleNamespace(_pct_stages=lambda: 90.0)
        self.assertEqual(pb.preempt("nfsu2.car.rx7"), "keep")                   # nearly done: finishes first
        self.assertFalse(tok.is_set())
        tok.job = types.SimpleNamespace(_pct_stages=lambda: 10.0)
        self.assertEqual(pb.preempt("nfsu2.car.rx7"), "aborted")
        self.assertTrue(tok.is_set())
        self.assertEqual(pb.preempted, 1)
        fake.gate.set()
        t.join(5)

    def test_cancelled_item_stays_in_the_plan(self):
        class CancelPB(FakePB):
            def build(self, cache_dir, mod, game_root, log=print):
                self.calls.append(mod)
                raise buildprog.Cancelled()
        pb, fake = mk(pb=CancelPB())
        self.assertEqual(pb.step(), "preempted")
        self.assertEqual(pb.public()["failed"], 0)                              # not a failure
        self.assertEqual(pb.public()["ready"], 0)
        fake.__class__ = FakePB
        self.assertEqual(pb.step(), "built")
        self.assertEqual(fake.calls, ["nfsu2.car.350z", "nfsu2.car.350z"])      # the same item again


class Prune(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="nfspre_")
        self.pb = nfsu2.PackBuilder(converter=os.path.join(HERE, "nothing.py"), frozen=False)

    def tearDown(self):
        shutil.rmtree(self.cache, ignore_errors=True)

    def touch(self, kind, ident, age, version=None, h="0123456789abcdef"):
        fn = "nfsu2-%s-%s-%s-%s.gsn" % (kind, ident, h, version or self.pb.version)
        p = os.path.join(self.cache, fn)
        with open(p, "wb") as fh:
            fh.write(b"x" * 10)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def test_keep_covers_the_garage(self):
        self.assertGreaterEqual(nfsu2.KEEP + 58, 58 + 8 + 2 + 41 + 8)           # pinned (58) + rooms + tracks + engine sets + fixed sound sets
        self.assertGreaterEqual(nfsu2.KEEP, 60)

    def test_pinned_packs_survive_and_are_not_counted(self):
        pinned = [self.touch(k, c, 5000 + i) for i, c in enumerate(nfsu2.GARAGE_CARS) for k in ("car", "tune")]    # OLDEST of all
        others = [self.touch("sound", "engine%02d" % i, 100 + i) for i in range(nfsu2.KEEP + 5)]
        self.pb.pinned = NP.pinned_specs(NP.plan(entry()))
        newest = self.touch("track", "a4011", 0)
        self.pb.prune(self.cache, newest)
        left = set(os.listdir(self.cache))
        self.assertTrue(all(os.path.basename(p) in left for p in pinned))       # all 58 garage packs kept although they are the oldest
        self.assertEqual(len([f for f in left if "-sound-" in f]), nfsu2.KEEP - 1)    # the others: KEEP (incl. the newest track), oldest sound sets dropped
        self.assertEqual(len(left), 58 + nfsu2.KEEP)

    def test_without_pinned_it_is_the_old_rule(self):
        for i in range(nfsu2.KEEP + 3):
            self.touch("sound", "engine%02d" % (i % 41), 1000 - i, h="%016x" % i)
        self.pb.prune(self.cache, "")
        self.assertEqual(len(os.listdir(self.cache)), nfsu2.KEEP)

    def test_pinned_spec_of_an_old_converter_version_is_not_exempt(self):
        old = self.touch("car", "350z", 9000, version="v-bbbbbbbbbbbb")
        cur = self.touch("car", "350z", 8000)
        for i in range(nfsu2.KEEP):
            self.touch("sound", "engine%02d" % (i % 41), 100, h="%016x" % i)
        self.pb.pinned = frozenset([("car", "350z")])
        self.pb.prune(self.cache, "")
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(cur))

    def test_is_pinned_parsing(self):
        self.pb.pinned = frozenset([("tune", "350z")])
        v = self.pb.version
        self.assertTrue(self.pb.is_pinned("nfsu2-tune-350z-0123456789abcdef-%s.gsn" % v))
        self.assertFalse(self.pb.is_pinned("nfsu2-car-350z-0123456789abcdef-%s.gsn" % v))
        self.assertFalse(self.pb.is_pinned("nfsu2-tune-350z-0123456789abcdef-v-ffffffffffff.gsn"))
        self.assertFalse(self.pb.is_pinned("garbage.gsn"))


class Companion(unittest.TestCase):
    def state(self):
        import companion
        st = types.SimpleNamespace(lock=threading.Lock(), jobs={"current": None, "next": None},
                                   slots={"current": {"state": "ready"}, "next": {"state": "idle"}}, models_job=None, models_warm_job=None,
                                   models={"state": "ready"}, world=None, world_ok=True)
        st.world_key = lambda: companion.State.world_key(st)
        st.pause_background = lambda g: companion.State.pause_background(st, g)
        return companion, st

    def test_pause_reason(self):
        import worlds
        companion, st = self.state()
        pr = lambda: companion.State.nfsu2_pause_reason(st)                     # noqa: E731
        self.assertIsNone(pr())                                                 # outside a GSVR world / in the (unregistered) NFS world
        st.world = worlds.WORLDS["hl"][0]
        self.assertEqual(pr(), "world")                                         # in another game's world: paused
        st.world_ok = False
        self.assertIsNone(pr())                                                 # world not allowed = ignored
        st.world_ok, st.world = True, None
        st.slots["current"]["state"] = "building"
        self.assertEqual(pr(), "live")
        st.slots["current"]["state"] = "ready"
        st.models_job = ("nfsu2.car.rx7", "r1")
        self.assertEqual(pr(), "live")
        st.models_job, st.models_warm_job = None, ("nfsu2.car.rx7", "r2")
        self.assertEqual(pr(), "live")                                          # a warm request of the world goes first, too
        st.models_warm_job, st.models["state"] = None, "building"
        self.assertEqual(pr(), "live")

    def test_ctx(self):
        companion, st = self.state()
        st.index, st.nfsmodels = {}, None
        self.assertIsNone(companion.State.nfsu2_ctx(st))
        st.index, st.nfsmodels = {nfsu2.MOD: {"cars": []}}, "pb"
        self.assertEqual(companion.State.nfsu2_ctx(st), ({"cars": []}, "pb"))

    def test_live_request_preempts_and_warm_does_not(self):
        import companion
        with open(os.path.join(HERE, "companion.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("if not warm:\n                self.boost_same(job[0])", src)                  # comp-scheduler: boost to live priority, never cancel
        self.assertNotIn("self.nfspre.preempt(", src)
        self.assertIn("self.nfspre.wait_same((mjob or wjob)[0], cancel=tok)", src)
        self.assertIn("st.nfspre = nfsprebuild.Prebuilder(a.cache_dir, st.nfsu2_ctx, st.nfsu2_pause_reason", src)
        self.assertIn('d["nfsu2_prebuild"] = self.nfspre.public()', src)
        self.assertIn('"--no-nfsu2-prebuild"', src)
        self.assertTrue(hasattr(companion.State, "nfsu2_pause_reason"))

    def test_handle_routes_to_boost(self):
        import companion
        calls = []
        st = types.SimpleNamespace(lock=threading.Lock(), world_ok=True, models_warm_cancel=None, models_warm_mod=None, models_job=None,
                                   models_warm_job=None, models={"state": "idle", "req": None}, seq=0, models_wake=threading.Event(),
                                   nfspre=None, boost_same=lambda m: calls.append(m), index={}, world=None, minrev_reject=lambda *a, **k: False)
        orig = companion.log
        companion.log = lambda *_a: None
        try:
            companion.State.handle(st, "cmd", {"models": "nfsu2.car.rx7", "req": "1"})
            companion.State.handle(st, "cmd", {"models": "nfsu2.car.rx8", "req": "2", "warm": "1"})
            companion.State.handle(st, "cmd", {"models": "other.svt", "req": "3"})
        finally:
            companion.log = orig
        self.assertEqual(calls, ["nfsu2.car.rx7", "other.svt"])                  # every live request (boost_same filters by game); never the warm one


if __name__ == "__main__":
    unittest.main()
