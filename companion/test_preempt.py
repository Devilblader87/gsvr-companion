"""comp-preempt: a live models= request never waits behind a running pre-build item or a warm request.

(1) buildprog: cancel_scope token kills the converter subprocess (also before it starts), removes <out>.tmp, raises Cancelled; no token = unchanged.
(2) codprebuild: Prebuilder.preempt aborts the running item (not the same one, not one past PREEMPT_KEEP_PCT), the item is requeued (not failed),
    wait_same of a warm request ends when its token is cancelled, pause_reason-visible state is consistent.
(3) companion.State: `models=<mod> req=<id> warm=1` goes to the lowest-priority warm slot; a live request cancels the running warm build, the
    live job runs next, the aborted warm build writes nothing into the models slot; old requests (no warm=) behave as before.
Run: cd companion && python3 -m unittest test_preempt        (no game files, no network, fake builders)
"""
import os, shutil, subprocess, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import buildprog, codprebuild as CP, codwaw, companion, logwatch, models, worlds   # noqa: E402

SLEEP = [sys.executable, "-c", "import time; time.sleep(30)"]


class Run(unittest.TestCase):
    def test_cancel_kills_and_removes_tmp(self):
        d = tempfile.mkdtemp()
        tmp = os.path.join(d, "x.tmp")
        open(tmp, "wb").write(b"half")
        tok = buildprog.CancelToken()
        threading.Timer(0.5, tok.cancel).start()
        t0 = time.monotonic()
        with buildprog.cancel_scope(tok):
            with self.assertRaises(buildprog.Cancelled):
                buildprog.run(SLEEP + [tmp], 60)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertFalse(os.path.exists(tmp))
        shutil.rmtree(d)

    def test_cancelled_before_start_never_spawns(self):
        tok = buildprog.CancelToken()
        tok.cancel()
        with buildprog.cancel_scope(tok):
            with self.assertRaises(buildprog.Cancelled):
                buildprog.run(["/nonexistent/never-started"], 5)      # would be OSError if it were started

    def test_no_token_unchanged(self):
        r = buildprog.run([sys.executable, "-c", "print('ok')"], 30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"))
        with self.assertRaises(subprocess.TimeoutExpired):
            buildprog.run(SLEEP, 0.5)

    def test_token_with_timeout_still_times_out(self):
        with buildprog.cancel_scope(buildprog.CancelToken()):
            with self.assertRaises(subprocess.TimeoutExpired):
                buildprog.run(SLEEP, 0.6)

    def test_scope_is_per_thread_and_restored(self):
        tok = buildprog.CancelToken()
        tok.cancel()
        res = []
        with buildprog.cancel_scope(tok):
            th = threading.Thread(target=lambda: res.append(buildprog.run([sys.executable, "-c", "pass"], 30).returncode))
            th.start()
            th.join()
        self.assertEqual(res, [0])                                    # another thread is not affected
        self.assertEqual(buildprog.run([sys.executable, "-c", "pass"], 30).returncode, 0)    # scope left

    def test_pct_from_job_feed(self):
        tok = buildprog.CancelToken()
        j = buildprog.Job(buildprog.TRACKER, "models", "codwaw", "x")
        j.feed("@plan a=50 b=50")
        j.feed("@progress a 10 10")
        tok.job = j
        self.assertAlmostEqual(tok.pct(), 50.0)
        self.assertIsNone(buildprog.CancelToken().pct())


class FakeWB:
    version = "v-aaaaaaaaaaaa"

    def __init__(self):
        self.calls, self.pinned = [], frozenset()
        self.started, self.release = threading.Event(), threading.Event()
        self.pct = None

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        tok = buildprog._tls.token
        if self.pct is not None:
            j = buildprog.Job(buildprog.TRACKER, "models", "codwaw", mod)
            j.plan, j.stages, j.order = {"s": 100}, {"s": (int(self.pct), 100)}, ["s"]
            tok.job = j
        self.started.set()
        while not self.release.is_set():                 # a converter: aborted through the token like buildprog.run does
            if tok.is_set():
                raise buildprog.Cancelled()
            time.sleep(0.02)
        return {"size": 1 << 20, "cached": False, "seconds": 1.0, "path": "/x", "key": mod}


class FakeMC:
    version = "v-bbbbbbbbbbbb"

    def build(self, *a, **k):
        return {"size": 1, "cached": False, "seconds": 0.1, "path": "/y", "key": "m"}


def pre(wb, pause=lambda: None):
    ent = {"game_root": "/g", "lang": "German", "maps": {m: {"path": "/g/%s.ff" % m, "size": 1, "dir": "main"} for m in codwaw.MAPS}}
    return CP.Prebuilder(tempfile.gettempdir(), lambda: (ent, wb, FakeMC()), pause, log=lambda *_a: None)


class Preempt(unittest.TestCase):
    def run_step(self, p):
        out = []
        th = threading.Thread(target=lambda: out.append(p.step()))
        th.start()
        return th, out

    def test_other_item_is_aborted_and_requeued(self):
        wb = FakeWB()
        p = pre(wb)
        th, out = self.run_step(p)
        self.assertTrue(wb.started.wait(5))
        self.assertEqual(p.preempt("models", "codwaw.snd_german"), "aborted")
        th.join(5)
        self.assertEqual(out, ["preempted"])
        self.assertEqual((p.failed, p.current, p.token, p.preempted), ({}, None, None, 1))
        wb.release.set()
        self.assertEqual(p.step(), "built")                           # the same item is built again (first of the plan), not marked failed
        self.assertEqual(wb.calls, ["codwaw", "codwaw"])

    def test_same_item_waits_instead_of_aborting(self):
        wb = FakeWB()
        p = pre(wb)
        th, out = self.run_step(p)
        self.assertTrue(wb.started.wait(5))
        self.assertEqual(p.preempt("models", "codwaw"), "same")
        self.assertTrue(p.current is not None and not p.token.is_set())
        wb.release.set()
        th.join(5)
        self.assertEqual(out, ["built"])

    def test_nearly_done_item_finishes(self):
        wb = FakeWB()
        wb.pct = 85
        p = pre(wb)
        th, out = self.run_step(p)
        self.assertTrue(wb.started.wait(5))
        self.assertEqual(p.preempt("models", "codwaw.snd_german"), "keep")
        wb.release.set()
        th.join(5)
        self.assertEqual(out, ["built"])

    def test_early_item_below_threshold_is_aborted(self):
        wb = FakeWB()
        wb.pct = 30
        p = pre(wb)
        th, out = self.run_step(p)
        self.assertTrue(wb.started.wait(5))
        self.assertEqual(p.preempt("models", "codwaw.snd_german"), "aborted")
        th.join(5)
        self.assertEqual(out, ["preempted"])

    def test_idle(self):
        self.assertEqual(pre(FakeWB()).preempt("models", "codwaw.snd_german"), "idle")

    def test_wait_same_ends_for_cancelled_warm_token(self):
        wb = FakeWB()
        p = pre(wb)
        th, _out = self.run_step(p)
        self.assertTrue(wb.started.wait(5))
        tok = buildprog.CancelToken()
        threading.Timer(0.4, tok.cancel).start()
        t0 = time.monotonic()
        self.assertTrue(p.wait_same("models", "codwaw", cancel=tok))
        self.assertLess(time.monotonic() - t0, 3)
        wb.release.set()
        th.join(5)

    def test_run_loop_survives_preempted(self):
        wb = FakeWB()
        p = pre(wb)
        stop = threading.Event()
        th = threading.Thread(target=p.run, args=(stop,), daemon=True)
        th.start()
        self.assertTrue(wb.started.wait(5))
        p.preempt("models", "codwaw.snd_german")
        time.sleep(0.3)
        stop.set()
        wb.release.set()
        th.join(5)
        self.assertFalse(th.is_alive())


class Req(unittest.TestCase):
    def test_warm_key_is_parsed_from_the_log_line(self):
        r = logwatch.parse_line("2026.11.30 10:00:00 Debug - [GSVR-REQ] models=codwaw.snd_german req=p123 warm=1")
        self.assertEqual(r, ("cmd", {"models": "codwaw.snd_german", "req": "p123", "warm": "1"}))
        r = logwatch.parse_line("2026.11.30 10:00:00 Debug - [GSVR-REQ] models=codwaw.snd_german req=p123")
        self.assertNotIn("warm", r[1])


class FakeConv:
    """models builder for the worker: blocks until released; honours the thread's cancel token like buildprog.run"""
    version = "v-cccccccccccc"

    def __init__(self):
        self.calls, self.events = [], {}

    def mod_version(self, mod):
        return self.version

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        ev = self.events.setdefault(mod, [threading.Event(), threading.Event()])    # [started, release]
        ev[0].set()
        tok = getattr(buildprog._tls, "token", None)
        while not ev[1].is_set():
            if tok is not None and tok.is_set():
                raise buildprog.Cancelled()
            time.sleep(0.02)
        return {"size": 5, "cached": False, "seconds": 0.1, "path": "/p/" + mod, "key": "k-" + mod}


class Live(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsvrpre")
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.tmp, steam_root=None, mods=None, no_war3=True,
                                  war3_root=None, war3_maps=None, cache_dir=os.path.join(self.tmp, "c"), world_allow=set(),
                                  world_list=None, relay_url="", vrchat_log_dir=None, wait_max=0, http_log=None)
        self.orig_log, companion.log = companion.log, lambda *_a: None
        self.st = companion.State(a)
        self.conv = FakeConv()
        self.st.mconv = self.conv
        self.st.cwmodels = self.conv
        self.st.index = {codwaw.MOD: {"game_root": "/g", "maps": {}}}
        self.st.ownership = {}
        self.stop = threading.Event()
        self.th = threading.Thread(target=self.st.models_worker, args=(self.stop,), daemon=True)
        self.th.start()

    def tearDown(self):
        self.stop.set()
        for ev in self.conv.events.values():
            ev[1].set()
        self.th.join(5)
        companion.log = self.orig_log
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_for(self, cond, what, t=5.0):
        end = time.monotonic() + t
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timeout: " + what)

    def started(self, mod):
        return mod in self.conv.events and self.conv.events[mod][0].is_set()

    def release(self, mod):
        self.conv.events.setdefault(mod, [threading.Event(), threading.Event()])[1].set()

    def test_live_request_aborts_a_running_warm_build(self):
        self.st.handle("cmd", {"models": "codwaw.svt", "req": "w1", "warm": "1"})
        self.wait_for(lambda: self.started("codwaw.svt"), "warm build started")
        self.assertEqual(self.st.models["state"], "building")
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "L1"})
        self.assertEqual((self.st.models["req"], self.st.models["state"]), ("L1", "queued"))     # at once: the world sees ITS req (not the warm one)
        self.wait_for(lambda: self.started("codwaw.snd_german"), "live build started while the warm one was running")
        self.release("codwaw.snd_german")
        self.wait_for(lambda: self.st.models["state"] == "ready" and self.st.models["req"] == "L1", "live ready with ITS req")
        self.assertEqual(self.st.models["mod"], "codwaw.snd_german")
        self.assertIsNone(self.st.models_warm_cancel)

    def test_live_request_for_the_same_pack_lets_the_warm_build_finish(self):
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "w1", "warm": "1"})
        self.wait_for(lambda: self.started("codwaw.snd_german"), "warm started")
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "L1"})       # the player's team switched to exactly this nation
        time.sleep(0.3)
        self.assertEqual(self.conv.calls, ["codwaw.snd_german"])                    # not aborted, not restarted
        self.release("codwaw.snd_german")
        self.wait_for(lambda: self.st.models["state"] == "ready" and self.st.models["req"] == "L1", "live answered (cache hit run) with ITS req")
        self.assertEqual(self.conv.calls, ["codwaw.snd_german", "codwaw.snd_german"])

    def test_warm_waits_behind_a_live_job_and_does_not_overwrite_its_slot(self):
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "L1"})
        self.wait_for(lambda: self.started("codwaw.snd_german"), "live started")
        self.st.handle("cmd", {"models": "codwaw.svt", "req": "w1", "warm": "1"})
        self.assertEqual((self.st.models["req"], self.st.models["state"]), ("L1", "building"))
        time.sleep(0.3)
        self.assertFalse(self.started("codwaw.svt"))                  # one at a time: the warm build starts after the live one
        self.release("codwaw.snd_german")
        self.wait_for(lambda: self.started("codwaw.svt"), "warm started after the live one")
        self.release("codwaw.svt")
        self.wait_for(lambda: self.st.models["state"] == "ready" and self.st.models["req"] == "w1", "warm ready")

    def test_live_wins_when_both_are_pending(self):
        with self.st.lock:                                             # both queued before the worker looks
            self.st.models_warm_job = ("codwaw.svt", "w1")
            self.st.models_job = ("codwaw.snd_german", "L1")
        self.release("codwaw.snd_german")
        self.st.models_wake.set()
        self.wait_for(lambda: self.conv.calls[:1] == ["codwaw.snd_german"], "live first")
        self.release("codwaw.svt")
        self.wait_for(lambda: self.conv.calls == ["codwaw.snd_german", "codwaw.svt"], "warm second")

    def test_request_without_warm_is_the_old_flow(self):
        self.st.handle("cmd", {"models": "codwaw.svt", "req": "a1"})
        self.assertEqual(self.st.models["state"], "queued")
        self.release("codwaw.svt")
        self.wait_for(lambda: self.st.models["state"] == "ready" and self.st.models["req"] == "a1", "ready")

    def test_live_request_aborts_the_prebuild_item_and_it_is_requeued(self):
        wb = FakeWB()
        self.st.codpre = pre(wb)
        th = threading.Thread(target=self.st.codpre.step)
        th.start()
        self.assertTrue(wb.started.wait(5))
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "L1"})
        th.join(5)
        self.assertEqual((self.st.codpre.preempted, self.st.codpre.failed, self.st.codpre.current), (1, {}, None))
        self.release("codwaw.snd_german")
        self.wait_for(lambda: self.st.models["state"] == "ready", "live ready")

    def test_pause_reason_is_live_for_a_warm_request(self):
        self.assertIsNone(self.st.codwaw_pause_reason())
        with self.st.lock:
            self.st.models_warm_job = ("codwaw.svt", "w1")
        self.assertEqual(self.st.codwaw_pause_reason(), "live")


if __name__ == "__main__":
    unittest.main()
