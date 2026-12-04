"""comp-scheduler: the central build scheduler (buildsched.py) - priority order, preemption without loss (pause / resume of the real converter
process), idle detection, throttling, the 0.01 s cache hit that never stops a background job, boost, status + decision log lines.

Run: cd companion && python3 -m unittest test_buildsched      (no game files, no network; real child processes are plain python)"""
import os, subprocess, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import buildprog, buildsched as B    # noqa: E402


class FakePauser:
    def __init__(self):
        self.events = []

    def pause(self, proc):
        self.events.append(("pause", proc))
        return True

    def resume(self, proc):
        self.events.append(("resume", proc))
        return True


class FakeEnv(B.Env):
    def __init__(self):
        self.play, self.is_idle, self.now_game, self.own, self.ranks = False, False, "ro", {"ro", "nfsu2", "gamex", "rose"}, {}
        self.worker_limit = None                    # comp-parallel: a test may pin the worker rule
        B.Env.__init__(self, playing=lambda: self.play, idle=lambda: self.is_idle and not self.play, game_now=lambda: self.now_game,
                       owned=lambda g: g in self.own, rank=lambda g: self.ranks.get(g, 9), workers=self.workers)

    def workers(self):
        return self.worker_limit if self.worker_limit is not None else (2 if self.is_idle and not self.play else 1)


def make(env=None):
    lines = []
    s = B.Scheduler(log=lines.append, pauser=FakePauser())
    env = env or FakeEnv()
    s.configure(env)
    return s, env, lines


def start(s, wid, kind, game, out, attach=True, **kw):
    """thread: begin -> (attach a fake process) -> record the start; returns (thread, release event)"""
    rel = threading.Event()

    def go():
        w = s.begin(wid, game=game, kind=kind, **kw)
        if w is None:
            out.append((wid, "cancelled"))
            return
        out.append((wid, "start"))
        if attach:
            s.attach(w, wid)
        rel.wait(10)
        s.finish(w)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, rel


def _rd(p):
    with open(p) as f:
        return f.read()


def wait_for(cond, t=5.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class Order(unittest.TestCase):
    def test_priority_order_p2_before_p3_before_p4(self):
        s, env, _ = make()
        env.is_idle = False                                    # cap 1, playing-ish: only P1-P3 may run
        started = []
        blocker, rel0 = start(s, "live.a", B.LIVE, "ro", started, attach=False)
        self.assertTrue(wait_for(lambda: ("live.a", "start") in started))
        rels = {}
        for wid, kind, game in (("bg.other", B.BG, "nfsu2"), ("bg.cur", B.BG, "ro"), ("hint.x", B.HINT, "ro")):
            _t, rels[wid] = start(s, wid, kind, game, started)
            time.sleep(0.05)
        time.sleep(0.4)
        self.assertEqual([x for x in started if x[0] != "live.a"], [])           # the slot is taken
        rel0.set()
        self.assertTrue(wait_for(lambda: ("hint.x", "start") in started))        # P2 first
        rels["hint.x"].set()
        self.assertTrue(wait_for(lambda: ("bg.cur", "start") in started, 8))     # then P3 of the current game
        rels["bg.cur"].set()
        time.sleep(0.6)
        self.assertNotIn(("bg.other", "start"), started)                         # P4: never while not idle
        env.is_idle = True
        s.poke()
        self.assertTrue(wait_for(lambda: ("bg.other", "start") in started))
        rels["bg.other"].set()

    def test_p4_idle_only_owned_and_most_played_first(self):
        s, env, _ = make()
        env.is_idle, env.now_game = True, None
        env.ranks = {"rose": 2, "gamex": 1, "nfsu2": 3}
        env.own = {"rose", "gamex", "nfsu2"}
        started = []
        hold = [start(s, "live.%d" % i, B.LIVE, "x", started, attach=False) for i in range(2)]      # both idle slots busy
        self.assertTrue(wait_for(lambda: len(started) == 2))
        rels = {}
        for g in ("rose", "nfsu2", "gamex", "sven"):
            _t, rels[g] = start(s, "bg." + g, B.BG, g, started)
            time.sleep(0.03)
        env.own.discard("sven")                                                   # a game the player does not own
        hold[0][1].set()                                                          # one slot free: the most played game takes it
        self.assertTrue(wait_for(lambda: ("bg.gamex", "start") in started))
        hold[1][1].set()
        self.assertTrue(wait_for(lambda: ("bg.rose", "start") in started))
        order = [w for w, _ in started if w.startswith("bg.")]
        self.assertEqual(order[:2], ["bg.gamex", "bg.rose"])                      # last / most played first
        for r in rels.values():
            r.set()
        time.sleep(0.5)
        self.assertNotIn(("bg.sven", "start"), started)

    def test_cap_is_one_while_playing_two_when_idle(self):
        s, env, _ = make()
        started = []
        env.is_idle = False
        _t1, r1 = start(s, "a", B.HINT, "ro", started)
        _t2, r2 = start(s, "b", B.HINT, "ro", started)
        time.sleep(0.5)
        self.assertEqual(len(started), 1)
        env.is_idle = True
        s.poke()
        self.assertTrue(wait_for(lambda: len(started) == 2))
        r1.set(), r2.set()


class Preempt(unittest.TestCase):
    def test_p1_pauses_p3_and_resumes_it_without_loss(self):
        s, env, lines = make()
        started = []
        _t, r3 = start(s, "ro.prt_fild05", B.BG, "ro", started, pct_fn=lambda: 34.4)
        self.assertTrue(wait_for(lambda: started))
        w1 = s.begin("nfsu2.track.a4122", game="nfsu2", kind=B.LIVE)
        self.assertEqual(s.pauser.events, [])                                      # begin alone preempts nothing (no converter yet)
        s.attach(w1, "p1proc")
        self.assertEqual(s.pauser.events, [("pause", "ro.prt_fild05")])
        self.assertIn("sched: P1 nfsu2.track.a4122 (live) preempts P3 ro.prt_fild05 (paused 34%)", lines)
        st = s.status()
        self.assertEqual([r["id"] for r in st["paused"]], ["ro.prt_fild05"])
        s.finish(w1)
        self.assertEqual(s.pauser.events[-1], ("resume", "ro.prt_fild05"))
        self.assertTrue(any("resumed (was paused 34%)" in l for l in lines))
        self.assertEqual(s.status()["paused"], [])
        r3.set()

    def test_cache_hit_never_stops_a_background_job(self):
        """a P1 request answered from the cache (0.01 s, no converter process) is begin + finish without attach: nothing is paused"""
        s, env, lines = make()
        started = []
        _t, r3 = start(s, "ro.bg", B.BG, "ro", started)
        self.assertTrue(wait_for(lambda: started))
        for _ in range(20):
            w = s.begin("cstrike.de_dust2", game="hl", kind=B.LIVE)
            time.sleep(0.01)
            s.finish(w)
        with s.scope(B.LIVE):                                                       # and a labelled thread that only reads the cache
            time.sleep(0.01)
        self.assertEqual(s.pauser.events, [])
        self.assertFalse([l for l in lines if "preempts" in l])
        r3.set()

    def test_p2_hint_preempts_p3_when_the_slot_is_full(self):
        s, env, lines = make()
        started = []
        _t, r3 = start(s, "bg", B.BG, "ro", started)
        self.assertTrue(wait_for(lambda: started))
        _t2, r2 = start(s, "hint", B.HINT, "ro", started)
        self.assertTrue(wait_for(lambda: ("hint", "start") in started))
        self.assertEqual(s.pauser.events, [("pause", "bg")])
        r2.set()
        self.assertTrue(wait_for(lambda: s.pauser.events[-1] == ("resume", "bg")))
        r3.set()

    def test_same_priority_never_preempts(self):
        s, env, _ = make()
        started = []
        _t, ra = start(s, "a", B.BG, "ro", started)
        self.assertTrue(wait_for(lambda: started))
        _t2, rb = start(s, "b", B.BG, "ro", started)
        time.sleep(0.5)
        self.assertEqual(s.pauser.events, [])
        self.assertEqual(len(started), 1)
        ra.set(), rb.set()

    def test_play_heartbeat_pauses_background_and_resumes_after(self):
        s, env, lines = make()
        started = []
        _t, r = start(s, "ro.bg", B.BG, "ro", started)
        self.assertTrue(wait_for(lambda: started))
        env.play = True
        s.poke()
        self.assertEqual(s.pauser.events, [("pause", "ro.bg")])
        env.play = False
        time.sleep(B.P3_GAP_S * 0 + 0.1)
        s.poke()
        self.assertEqual(s.pauser.events[-1], ("resume", "ro.bg"))
        r.set()

    def test_boost_turns_a_background_job_into_the_live_one(self):
        s, env, lines = make()
        env.now_game = "nfsu2"
        started = []
        _t, r = start(s, "nfsu2.track.a4122", B.BG, "nfsu2", started)
        self.assertTrue(wait_for(lambda: started))
        self.assertEqual(s.boost("nfsu2.track.a4122"), 1)
        self.assertEqual(s.status()["running"][0]["prio"], 1)
        r.set()

    def test_throttle_gap_between_p3_jobs_while_busy(self):
        old = B.P3_GAP_S
        B.P3_GAP_S = 0.6
        try:
            s, env, _ = make()
            started = []
            _t, r1 = start(s, "a", B.BG, "ro", started)
            self.assertTrue(wait_for(lambda: started))
            _t, r2 = start(s, "b", B.BG, "ro", started)
            t0 = time.time()
            r1.set()
            self.assertTrue(wait_for(lambda: ("b", "start") in started))
            self.assertGreaterEqual(time.time() - t0, 0.5)
            r2.set()
        finally:
            B.P3_GAP_S = old

    def test_cancel_while_waiting(self):
        s, env, _ = make()
        started = []
        _t, r = start(s, "a", B.HINT, "ro", started)
        self.assertTrue(wait_for(lambda: started))
        flag = threading.Event()
        _t2, r2 = start(s, "b", B.BG, "ro", started, cancel_check=flag.is_set)
        time.sleep(0.3)
        flag.set()
        self.assertTrue(wait_for(lambda: ("b", "cancelled") in started))
        self.assertEqual(s.status()["waiting"], [])
        r.set()


class Workers(unittest.TestCase):
    """comp-parallel: the worker-count rule (cpu_count - 2, free RAM / 1.5, max 6; 1 while VRChat runs) with a fake clock / process table."""

    def test_worker_count_formula(self):
        W = B.worker_count
        self.assertEqual(W(10, 100.0, False), 6)              # capped at 6
        self.assertEqual(W(10, 6.0, False), 4)                # 6 / 1.5
        self.assertEqual(W(4, 100.0, False), 2)               # cpu - 2
        self.assertEqual(W(2, 100.0, False), 1)               # never below 1
        self.assertEqual(W(10, 2.9, False), 1)                # low memory
        self.assertEqual(W(10, 100.0, True), 1)               # VRChat runs
        self.assertEqual(W(None, 100.0, False), 1)            # unknown cpu
        self.assertEqual(W(10, None, False), 1)               # unknown RAM
        self.assertEqual(W(10, float("nan"), False), 1)

    def test_worker_rule_rechecks_every_30_s(self):
        class FakeProcessTable:
            def __init__(self):
                self.vrchat = False

            def running(self):
                return self.vrchat

        clock, table, cpu, free = [0.0], FakeProcessTable(), [10], [100.0]
        rule = B.WorkerRule(clock=lambda: clock[0], cpu=lambda: cpu[0], free=lambda: free[0], vrchat=table.running)
        self.assertEqual(rule(), 6)
        free[0] = 6.0
        clock[0] = B.WORKER_TTL_S - 0.1
        self.assertEqual(rule(), 6)                           # cached, not re-read on every dispatch
        clock[0] = B.WORKER_TTL_S
        self.assertEqual(rule(), 4)
        table.vrchat = True
        clock[0] = 2 * B.WORKER_TTL_S
        self.assertEqual(rule(), 1)                           # VRChat running: current behaviour
        table.vrchat = False
        cpu[0], free[0] = 4, 100.0
        clock[0] = 3 * B.WORKER_TTL_S
        self.assertEqual(rule(), 2)                           # a new limit is picked up after 30 s

    def test_limit_falls_running_jobs_finish_and_no_new_one_starts(self):
        s, env, _ = make()
        env.is_idle, env.worker_limit = True, 3
        started, rels = [], {}
        for i in range(3):
            _t, rels[i] = start(s, "bg.%d" % i, B.HINT, "ro", started)
        self.assertTrue(wait_for(lambda: len(started) == 3))
        env.worker_limit = 1                                  # VRChat started / RAM got low: the limit falls
        s.poke()
        time.sleep(0.3)
        self.assertEqual(s.pauser.events, [])                  # no running job is paused by the smaller limit
        self.assertEqual(len([w for w in s.works if w.state == B.RUNNING]), 3)
        _t, rel4 = start(s, "bg.new", B.HINT, "ro", started)
        time.sleep(0.4)
        self.assertNotIn(("bg.new", "start"), started)         # never start a new job above the limit
        for i in range(2):
            rels[i].set()
            time.sleep(0.25)
            self.assertNotIn(("bg.new", "start"), started)     # still above / at the limit
        rels[2].set()
        self.assertTrue(wait_for(lambda: ("bg.new", "start") in started))   # one slot free again
        rel4.set()

    def test_limit_rise_admits_more(self):
        s, env, _ = make()
        env.is_idle, env.worker_limit = True, 1
        started, rels = [], {}
        for i in range(3):
            _t, rels[i] = start(s, "bg.%d" % i, B.HINT, "ro", started)
        self.assertTrue(wait_for(lambda: len(started) == 1))
        time.sleep(0.3)
        self.assertEqual(len(started), 1)
        env.worker_limit = 3
        s.poke()
        self.assertTrue(wait_for(lambda: len(started) == 3))
        for r in rels.values():
            r.set()


class Idle(unittest.TestCase):
    def test_idle_rule(self):
        T = B.idle_state
        self.assertTrue(T(False, False, False))        # VRChat not running
        self.assertTrue(T(False, True, True))          # running but in the hub
        self.assertFalse(T(False, True, False))        # running in a game world
        self.assertFalse(T(True, False, False))        # play=1 always busy
        self.assertFalse(T(True, True, True))

    def test_probe_caches_and_errs_on_the_busy_side(self):
        n = []
        clock = [0.0]
        pr = B.ProcessProbe(ttl=10, clock=lambda: clock[0], runner=lambda: n.append(1) or False)
        self.assertFalse(pr.running())
        self.assertFalse(pr.running())
        self.assertEqual(len(n), 1)
        clock[0] = 11
        pr.running()
        self.assertEqual(len(n), 2)

        def boom():
            raise OSError("no pgrep")
        pr2 = B.ProcessProbe(runner=boom)
        self.assertTrue(pr2.running())                 # unknown = assume VRChat runs (conservative)

    def test_status_mode(self):
        s, env, _ = make()
        self.assertEqual(s.status()["mode"], "busy")
        env.is_idle = True
        self.assertEqual(s.status()["mode"], "idle")
        self.assertEqual(s.status()["cap"], 2)
        env.play = True
        self.assertEqual(s.status()["mode"], "playing")

    def test_disabled_is_a_pass_through(self):
        s = B.Scheduler()
        self.assertIsNone(s.begin("x"))
        self.assertEqual(s.status(), {"enabled": False})

    def test_game_id(self):
        self.assertEqual(B.game_id("nfsu2.track.a4122"), "nfsu2")
        self.assertEqual(B.game_id("valve"), "hl")
        self.assertEqual(B.game_id("cstrike"), "cs")
        self.assertEqual(B.game_id("gamex-zm"), "gamex")


class RealProcess(unittest.TestCase):
    """the real thing: a converter process of buildprog.run is STOPPED by a P1 run and continues where it was (no restart, no lost work)"""

    @unittest.skipIf(os.name != "posix", "SIGSTOP test")
    def test_background_converter_survives_a_live_build(self):
        d = tempfile.mkdtemp(prefix="sched")
        prog = os.path.join(d, "count.txt")
        script = ("import sys,time\nf=open(%r,'a',buffering=1)\nf.write('start\\n')\n"
                  "for i in range(30):\n    time.sleep(0.1)\n    f.write('%%d\\n' %% i)\nprint('done')\n") % prog
        s, env, lines = make()
        old = B.SCHED
        B.SCHED = s
        try:
            res = {}

            def bg():
                with s.scope(B.BG, "ro"):
                    res["bg"] = buildprog.run([sys.executable, "-c", script], 60)
            tb = threading.Thread(target=bg)
            tb.start()
            self.assertTrue(wait_for(lambda: os.path.exists(prog) and len(_rd(prog).split()) >= 4))
            t0 = time.time()
            with s.scope(B.LIVE):
                live = buildprog.run([sys.executable, "-c", "import time; time.sleep(1.5); print('live')"], 30)
            self.assertEqual(live.stdout.strip(), "live")
            tb.join(30)
            self.assertEqual(res["bg"].returncode, 0)
            self.assertEqual(res["bg"].stdout.strip(), "done")
            rows = _rd(prog).split()
            self.assertEqual(rows.count("start"), 1)                                  # never restarted
            self.assertEqual(rows[1:], [str(i) for i in range(30)])                   # nothing lost, nothing twice
            self.assertTrue([l for l in lines if "preempts" in l and "(paused" in l])
            self.assertTrue([l for l in lines if "resumed" in l])
            self.assertGreaterEqual(time.time() - t0, 1.5)
        finally:
            B.SCHED = old

    @unittest.skipIf(os.name != "posix", "SIGSTOP test")
    def test_paused_time_does_not_count_against_the_timeout(self):
        s, env, lines = make()
        s.pauser = B.ProcPauser()
        old = B.SCHED
        B.SCHED = s
        try:
            out = {}

            def bg():
                with s.scope(B.BG, "ro"):
                    out["r"] = buildprog.run([sys.executable, "-c", "import time; time.sleep(2.0); print('ok')"], 3.0)
            tb = threading.Thread(target=bg)
            tb.start()
            time.sleep(0.5)
            with s.scope(B.LIVE):
                buildprog.run([sys.executable, "-c", "import time; time.sleep(2.5)"], 30)       # the bg child is stopped for 2.5 s
            tb.join(30)
            self.assertEqual(out["r"].stdout.strip(), "ok")                                     # 2.0 s of work in a 3.0 s timeout + 2.5 s paused
        finally:
            B.SCHED = old


if __name__ == "__main__":
    unittest.main()
