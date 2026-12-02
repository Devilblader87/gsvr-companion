"""comp-throttle: companion throttling while a world reports "in a match / driving" (play=1 heartbeat).

(1) logwatch parses `play=1` / `play=0`; no flag = old behaviour (nothing paused).
(2) State.set_play / playing: heartbeat valid PLAY_TTL_S, play=0 ends it at once, expiry without heartbeat ends it.
(3) pause reasons of the CoD / NFS pre-build and pause_background turn "play" / True; a live request still reports "live".
(4) a warm=1 models request waits while playing and runs after play=0; a live request is never held back.
(5) converter subprocesses: low priority + capped thread pools (runtime.low_priority_kwargs).
Run: cd companion && python3 -m unittest test_throttle        (no game files, no network, fake builders)
"""
import os, shutil, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import codwaw, logwatch, nfsu2, runtime   # noqa: E402
import companion                           # noqa: E402
if not hasattr(companion, "State"):        # `python3 -m unittest companion.test_throttle` from the repo root: 'companion' is the folder
    import importlib.util                  # package there, not companion.py (see docs/releases/0.9.66-cod4.md) - load the module like from companion/
    _spec = importlib.util.spec_from_file_location("companion", os.path.join(HERE, "companion.py"))
    companion = importlib.util.module_from_spec(_spec)
    sys.modules["companion"] = companion
    _spec.loader.exec_module(companion)
from test_preempt import FakeConv          # noqa: E402


class Parse(unittest.TestCase):
    def test_play_lines(self):
        self.assertEqual(logwatch.parse_line("2026.12.01 10:00:00 Debug - [GSVR-REQ] play=1 game=nfsu2"), ("cmd", {"play": "1", "game": "nfsu2"}))
        self.assertEqual(logwatch.parse_line("2026.12.01 10:00:00 Debug - [GSVR-REQ] play=0"), ("cmd", {"play": "0"}))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsvrthr")
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.tmp, steam_root=None, mods=None, no_war3=True,
                                  war3_root=None, war3_maps=None, cache_dir=os.path.join(self.tmp, "c"), world_allow=set(),
                                  world_list=None, relay_url="", vrchat_log_dir=None, wait_max=0, http_log=None)
        self.orig_log, companion.log = companion.log, lambda *_a: None
        self.st = companion.State(a)
        self.st.world_ok = True

    def tearDown(self):
        companion.log = self.orig_log
        shutil.rmtree(self.tmp, ignore_errors=True)


class Play(Base):
    def test_no_flag_is_old_behaviour(self):
        self.assertFalse(self.st.playing())
        self.assertIsNone(self.st.codwaw_pause_reason())
        self.assertIsNone(self.st.nfsu2_pause_reason())
        self.assertFalse(self.st.pause_background(None))

    def test_heartbeat_ttl_and_off(self):
        t = 1000.0
        self.st.set_play("1", now=t)
        self.assertTrue(self.st.playing(t + 1))
        self.assertTrue(self.st.playing(t + self.st.PLAY_TTL_S - 1))
        self.assertFalse(self.st.playing(t + self.st.PLAY_TTL_S + 1))       # no heartbeat: ended on its own
        self.st.set_play("1", now=t)
        self.st.set_play("1", now=t + 30)                                    # heartbeat extends
        self.assertTrue(self.st.playing(t + 60))
        self.st.set_play("0", now=t + 31)
        self.assertFalse(self.st.playing(t + 32))

    def test_handle_gates_and_does_not_log_heartbeats(self):
        logged = []
        companion.log = lambda *a: logged.append(" ".join(map(str, a)))
        self.st.handle("cmd", {"play": "1", "game": "nfsu2"})
        self.st.handle("cmd", {"play": "1"})
        self.assertTrue(self.st.playing())
        self.assertEqual(len([m for m in logged if m.startswith("play:")]), 1)
        self.assertFalse(any(m.startswith("request:") for m in logged))
        self.st.handle("cmd", {"play": "0"})
        self.assertFalse(self.st.playing())
        self.st.world_ok = False                                             # not an allowed world: ignored
        self.st.handle("cmd", {"play": "1"})
        self.assertFalse(self.st.playing())

    def test_pause_reasons(self):
        self.st.set_play("1")
        self.assertEqual(self.st.codwaw_pause_reason(), "play")
        self.assertEqual(self.st.nfsu2_pause_reason(), "play")
        self.assertTrue(self.st.pause_background(None))
        self.st.models_job = ("nfsu2.car.350z", "r1")                        # a live request goes first and is reported as live
        self.assertEqual(self.st.codwaw_pause_reason(), "live")
        self.assertEqual(self.st.nfsu2_pause_reason(), "live")
        self.st.set_play("0")
        self.st.models_job = None
        self.assertIsNone(self.st.codwaw_pause_reason())

    def test_track_pause_reason(self):
        """nfsu2-tracks: only in the NFSU2 world (unregistered), not while driving, not while a models request is pending"""
        st = self.st
        self.assertEqual(st.nfsu2_track_pause_reason(), "world")             # no world joined
        st.world = "wrld_00000000-0000-0000-0000-000000000000"               # not a worlds.WORLDS row = the NFSU2 world
        self.assertIsNone(st.nfsu2_track_pause_reason())
        st.set_play("1")
        self.assertEqual(st.nfsu2_track_pause_reason(), "play")
        st.set_play("0")
        st.models_job = ("nfsu2.track.c4301", "r1")
        self.assertEqual(st.nfsu2_track_pause_reason(), "live")
        st.models_job = None
        st.nfspre = types.SimpleNamespace(current=("car", "350z"))           # a garage pre-build item runs: one converter at a time
        self.assertEqual(st.nfsu2_track_pause_reason(), "live")
        st.nfspre = types.SimpleNamespace(current=None, public=lambda: {"state": "idle"})   # garage still has work between two items
        self.assertEqual(st.nfsu2_track_pause_reason(), "live")
        st.nfspre = types.SimpleNamespace(current=None, public=lambda: {"state": "ready"})  # garage done: the tracks may build
        self.assertIsNone(st.nfsu2_track_pause_reason())
        st.nfspre = None
        st.world = "wrld_3a03fa73-b6c8-4116-8785-40fbe353b9b2"               # ROSE world = another game's world
        self.assertEqual(st.nfsu2_track_pause_reason(), "world")


class Warm(Base):
    def setUp(self):
        super().setUp()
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
        super().tearDown()

    def wait_for(self, cond, what, t=5.0):
        end = time.monotonic() + t
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timeout: " + what)

    def test_warm_waits_while_playing_live_does_not(self):
        self.st.handle("cmd", {"play": "1"})
        self.st.handle("cmd", {"models": "codwaw.snd_german", "req": "w1", "warm": "1"})
        time.sleep(0.6)
        self.assertEqual(self.conv.calls, [])                                # warm build held back while playing
        self.st.handle("cmd", {"models": "codwaw.snd_english", "req": "l1"})
        self.wait_for(lambda: "codwaw.snd_english" in self.conv.calls, "live request runs while playing")
        self.conv.events["codwaw.snd_english"][1].set()
        self.assertNotIn("codwaw.snd_german", self.conv.calls)
        self.st.handle("cmd", {"play": "0"})
        self.wait_for(lambda: "codwaw.snd_german" in self.conv.calls, "warm runs after play=0")


class Env(unittest.TestCase):
    def test_low_priority_and_threads(self):
        kw = runtime.low_priority_kwargs()
        self.assertTrue(kw.get("creationflags") or callable(kw.get("preexec_fn")))
        for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            self.assertEqual(kw["env"][k], str(runtime.BUILD_THREADS))
        self.assertIn("PATH", kw["env"])


if __name__ == "__main__":
    unittest.main()
