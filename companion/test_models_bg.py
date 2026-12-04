"""A paused / slow BACKGROUND build (NFSU2 tile pre-build, prewarm) must never block a live models= request.

Field log 2026-12-04 (dev build): a plug-in game's `request: {'models': '<game>.<loadout>'}` was logged every 10 s and answered only after 4 minutes,
because the single models worker thread sat inside an NFSU2 tile build that the scheduler had PAUSED ("not idle"). The background work now has its own
thread (State.models_bg_worker); the live job runs on models_worker(with_bg=False).
Run: cd companion && python3 -m unittest test_models_bg      (fake converters, no game files, no network)"""
import os, shutil, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import companion  # noqa: E402


class FakeConv:
    version = "v-fake"

    def __init__(self):
        self.calls = []

    def build(self, cache_dir, mod, game_root, log=print):
        self.calls.append(mod)
        return {"size": 10, "cached": False, "seconds": 0.01, "path": "/x", "key": mod, "parts": []}


class Blocker:
    """stands in for TilePrebuild: step() blocks until released (a tile build whose converter the scheduler paused)"""
    def __init__(self):
        self.entered, self.release, self.steps = threading.Event(), threading.Event(), 0

    def active(self):
        return self.steps == 0

    def step(self, state, builder, log=print):
        self.steps += 1
        self.entered.set()
        self.release.wait(20)
        return True


class LiveVsBackground(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsvrbg")
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.tmp, steam_root=None, mods=None, no_war3=True, war3_root=None,
                                  war3_maps=None, cache_dir=os.path.join(self.tmp, "c"), world_allow=set(), world_list=None, relay_url="",
                                  vrchat_log_dir=None, wait_max=0, http_log=None)
        self.orig_log, companion.log = companion.log, lambda *_a: None
        self.st = companion.State(a)
        self.conv = FakeConv()
        self.st.mconv = self.conv
        self.st.index = {"valve": {"game_root": "/g", "maps": {}}}
        self.st.ownership = {}
        self.st.nfsmodels = object()
        self.tile = Blocker()
        self.st.tileprebuild = self.tile
        self.st.bg_allowed = lambda mod: True
        self.stop = threading.Event()
        self.threads = [threading.Thread(target=self.st.models_worker, args=(self.stop, False), daemon=True),
                        threading.Thread(target=self.st.models_bg_worker, args=(self.stop,), daemon=True)]
        for t in self.threads:
            t.start()

    def tearDown(self):
        self.stop.set()
        self.tile.release.set()
        for t in self.threads:
            t.join(5)
        companion.log = self.orig_log
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_live_request_is_answered_while_a_background_tile_build_is_stuck(self):
        self.assertTrue(self.tile.entered.wait(10), "the background tile step never started")
        self.st.handle("cmd", {"models": "valve.tom.colt.frag", "req": "m1"})
        end = time.monotonic() + 8
        while time.monotonic() < end and not (self.st.models.get("req") == "m1" and self.st.models.get("state") == "ready"):
            time.sleep(0.05)
        self.assertEqual((self.st.models.get("req"), self.st.models.get("state")), ("m1", "ready"), "live request waited behind the background build")
        self.assertFalse(self.tile.release.is_set())          # the tile build was still stuck: the live job did not wait for it
        self.assertEqual(self.conv.calls, ["valve.tom.colt.frag"])

    def test_default_models_worker_still_does_background_work_itself(self):
        """tests / tools that start only models_worker(stop) keep the old single-thread behaviour"""
        self.stop.set()
        for t in self.threads:
            t.join(5)
        st2 = companion.State(self.st.args)
        st2.mconv, st2.index, st2.ownership = self.conv, self.st.index, {}
        st2.prewarm = ["valve"]
        st2.bg_allowed = lambda mod: True
        st2.tileprebuild = types.SimpleNamespace(active=lambda: False)
        stop = threading.Event()
        th = threading.Thread(target=st2.models_worker, args=(stop,), daemon=True)
        th.start()
        end = time.monotonic() + 8
        while time.monotonic() < end and "valve" not in self.conv.calls:
            time.sleep(0.05)
        stop.set()
        th.join(5)
        self.assertIn("valve", self.conv.calls)


if __name__ == "__main__":
    unittest.main()
