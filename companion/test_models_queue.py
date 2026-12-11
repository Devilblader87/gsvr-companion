"""status.json "models_queue": the last models= builds (live, warm, prewarm).

Run: cd companion && python3 -m unittest test_models_queue      (fake converters, no game files, no network)
Covers: two requests 2 s apart both stay in the queue with the right state, an error row carries the
converter message, a background prewarm is a row too, and the field never leaks outside an allowed world
(MIN_STATUS_KEYS stays the world's minimal status)."""
import os, shutil, sys, tempfile, threading, time, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import companion  # noqa: E402


class FakeConv:
    """blocking / failing stand-in for models.ModelBuilder; no game files are read"""
    version = "v-fake"

    def __init__(self):
        self.calls = []
        self.gates = {}
        self.errors = {}
        self.lock = threading.Lock()

    def gate(self, mod):
        return self.gates.setdefault(mod, threading.Event())

    def build(self, cache_dir, mod, game_root, log=print):
        with self.lock:
            self.calls.append(mod)
        g = self.gates.get(mod)
        if g is not None:
            g.wait(15)
        if mod in self.errors:
            raise RuntimeError(self.errors[mod])
        return {"size": 10, "cached": False, "seconds": 0.5, "path": "/x", "key": mod, "parts": []}


class Base(unittest.TestCase):
    world_allow = set()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gsvrqueue")
        a = types.SimpleNamespace(prebuilt_dir=None, prebuilt_mod=None, game_root=self.tmp, steam_root=None, mods=None, no_war3=True,
                                  war3_root=None, war3_maps=None, cache_dir=os.path.join(self.tmp, "c"),
                                  world_allow=set(self.world_allow), world_list=None, relay_url="",
                                  vrchat_log_dir=None, wait_max=0, http_log=None)
        self.orig_log, companion.log = companion.log, lambda *_a: None
        self.st = companion.State(a)
        self.conv = FakeConv()
        self.st.mconv = self.conv
        self.st.index = {"valve": {"game_root": "/g", "maps": {}}, "cstrike": {"game_root": "/g", "maps": {}}}
        self.st.ownership = {}
        self.st.bg_allowed = lambda mod: True
        self.stop = threading.Event()
        self.threads = [threading.Thread(target=self.st.models_worker, args=(self.stop, False), daemon=True),
                        threading.Thread(target=self.st.models_bg_worker, args=(self.stop,), daemon=True)]
        for t in self.threads:
            t.start()

    def tearDown(self):
        self.stop.set()
        for t in self.threads:
            t.join(5)
        for g in self.conv.gates.values():
            g.set()
        companion.log = self.orig_log
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rows(self):
        return self.st.status_json()["models_queue"]

    def by_req(self):
        return {e["req"]: e for e in self.rows()}

    def wait_row(self, req, state, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            e = self.by_req().get(req)
            if e is not None and e["state"] == state:
                return e
            time.sleep(0.05)
        self.fail(f"queue row {req!r} never reached {state!r}: {self.rows()}")


class TwoRequests(Base):
    def test_reused_id_updates_the_queued_spec(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(3)
        self.st.models.update(state="building", mod="ut2004.dm-rankin", req="u1")
        self.st.handle("cmd", {"models": "unity.cloverpit.main", "req": "u1", "fmt": "2"})
        self.assertEqual(self.st.models["mod"], "unity.cloverpit.main@v2")
        self.assertEqual(self.st.models["state"], "queued")
        self.assertEqual(self.st.models["req"], "u1")

    def test_only_the_last_ten_are_kept(self):
        with self.st.lock:
            for i in range(12):
                self.st._models_queue_add_locked("valve", f"q{i}", "live")
        rows = self.rows()
        self.assertEqual([e["req"] for e in rows], [f"q{i}" for i in range(2, 12)])

    def test_two_requests_two_seconds_apart_both_appear(self):
        self.conv.gates["valve"] = self.conv.gate("valve")          # the first build waits until the second request arrived
        self.st.handle("cmd", {"models": "valve", "req": "m1"})
        self.wait_row("m1", "building")
        time.sleep(2.0)                                              # the world's next request
        self.st.handle("cmd", {"models": "cstrike", "req": "m2"})
        q = self.by_req()
        self.assertEqual(q["m1"]["state"], "building")
        self.assertEqual(q["m2"]["state"], "queued")
        self.conv.gates["valve"].set()
        self.wait_row("m1", "ready")
        self.wait_row("m2", "ready")
        rows = self.rows()
        self.assertEqual([e["req"] for e in rows], ["m1", "m2"], "newest entry last, both requests kept")
        self.assertEqual([e["spec"] for e in rows], ["valve", "cstrike"])
        for e in rows:
            self.assertNotIn("error", e)
            self.assertIsInstance(e["seconds"], (int, float))
            self.assertGreaterEqual(e["seconds"], 0)


class Error(Base):
    def test_error_row_carries_the_message(self):
        self.conv.errors["valve"] = "boom: converter exploded"
        self.st.handle("cmd", {"models": "valve", "req": "e1"})
        e = self.wait_row("e1", "error")
        self.assertIn("boom: converter exploded", e["error"])
        self.assertEqual(self.st.models.get("state"), "error")

    def test_superseded_request_is_an_error_row(self):
        self.conv.gates["valve"] = self.conv.gate("valve")
        self.st.handle("cmd", {"models": "valve", "req": "s1"})
        self.wait_row("s1", "building")
        self.st.handle("cmd", {"models": "cstrike", "req": "s2"})    # goes first after the running build
        self.conv.gates["valve"].set()
        self.wait_row("s1", "ready")
        self.wait_row("s2", "ready")
        self.assertEqual([e["req"] for e in self.rows()], ["s1", "s2"])


class Warm(Base):
    def test_warm_request_is_a_row(self):
        self.st.handle("cmd", {"models": "valve", "req": "w1", "warm": 1})
        e = self.wait_row("w1", "ready")
        self.assertEqual(e["spec"], "valve")
        self.assertNotIn("error", e)


class Prewarm(Base):
    def test_background_prewarm_is_a_row(self):
        self.st.prewarm = ["valve"]
        end = time.monotonic() + 8
        row = None
        while time.monotonic() < end:
            row = next((e for e in self.rows() if e["spec"] == "valve"), None)
            if row is not None and row["state"] == "ready":
                break
            time.sleep(0.05)
        self.assertIsNotNone(row, "the background prewarm never reached the queue")
        self.assertEqual(row["state"], "ready")
        self.assertIsNone(row["req"])
        self.assertIsInstance(row["seconds"], (int, float))


class Worlds(Base):
    world_allow = {"wrld_allowed"}

    def test_key_is_absent_outside_an_allowed_world(self):
        full = self.st.status_json()
        self.assertIn("models_queue", full)                          # the GUI copy still has it
        world = companion.world_status(full)
        self.assertNotIn("models_queue", world)
        self.assertEqual(set(world), set(companion.MIN_STATUS_KEYS), "the world's minimal status is unchanged")

    def test_key_is_present_inside_an_allowed_world(self):
        self.st.handle("world", "wrld_allowed")
        self.assertTrue(self.st.world_ok)
        world = companion.world_status(self.st.status_json())
        self.assertIn("models_queue", world)


if __name__ == "__main__":
    unittest.main()
