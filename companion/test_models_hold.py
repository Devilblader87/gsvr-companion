"""nfsu2-load: wait_models holds a repeated GET of an already served models slot for the world's NEXT request line (one string load per request, no
status poll / wrong-pack retry), and answers at once when the slot was never served or a newer request is pending.

Run: cd companion && python3 -m unittest test_models_hold"""
import os, sys, threading, time, types, unittest, tempfile, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import companion  # noqa: E402


class Hold(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsvrhold")
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.tmp, steam_root=None, mods=None, no_war3=True,
                                  war3_root=None, war3_maps=None, cache_dir=os.path.join(self.tmp, "c"), world_allow=set(), world_list=None,
                                  relay_url="", vrchat_log_dir=None, wait_max=20, http_log=None)
        self.orig_log, companion.log = companion.log, lambda *_a: None
        self.st = companion.State(a)
        self.st.world_ok = True
        companion.MODELS_GRACE_S, self.grace = 0.6, companion.MODELS_GRACE_S

    def tearDown(self):
        companion.log = self.orig_log
        companion.MODELS_GRACE_S = self.grace
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ready(self, req):
        with self.st.changed:
            self.st.models.update(state="ready", req=req, path="/x", key="k")
            self.st.changed.notify_all()

    def test_unserved_answers_at_once(self):
        self.ready("r1")
        t0 = time.monotonic()
        self.assertEqual(self.st.wait_models()["req"], "r1")
        self.assertLess(time.monotonic() - t0, 0.3)

    def test_served_slot_holds_until_grace(self):
        self.ready("r1")
        self.st.models_served = "r1"
        t0 = time.monotonic()
        s = self.st.wait_models()
        self.assertEqual(s["req"], "r1")                      # nothing new came: the stale slot is answered after the grace
        self.assertGreaterEqual(time.monotonic() - t0, 0.5)

    def test_served_slot_released_by_new_request(self):
        self.ready("r1")
        self.st.models_served = "r1"
        def newreq():
            time.sleep(0.15)
            with self.st.changed:
                self.st.models.update(state="queued", req="r2", path=None)
                self.st.models_job = ("nfsu2.car.x", "r2")
                self.st.changed.notify_all()
            time.sleep(0.15)
            with self.st.changed:
                self.st.models.update(state="ready", req="r2", path="/y")
                self.st.models_job = None
                self.st.changed.notify_all()
        threading.Thread(target=newreq, daemon=True).start()
        t0 = time.monotonic()
        s = self.st.wait_models()
        self.assertEqual(s["req"], "r2")
        self.assertLess(time.monotonic() - t0, 1.5)


if __name__ == "__main__":
    unittest.main()
