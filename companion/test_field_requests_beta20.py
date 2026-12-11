"""beta.20 regression: every request dict seen in the beta.19 field log reaches the build scheduler (P1 live) or gets an explicit error.

Run: cd companion && python3 -m unittest test_field_requests_beta20   (fake builders, no game files, no network)
A plug-in game is stood in by FakeXGame (MOD = XMOD); the private module test subclasses this with the real plug-in's MOD."""
import os, sys, types, threading, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import buildsched as B          # noqa: E402
import companion                # noqa: E402
import plugins                  # noqa: E402
import unitygame as U           # noqa: E402
from test_models_queue import Base, FakeConv   # noqa: E402

XMOD = "xgame"


class FakeXGame:
    """duck-typed plug-in game: owns xgame.*, own weapon builder and map converter"""
    def __init__(self, mod, conv, mapconv):
        self.MOD, self.conv, self.mapconv = mod, conv, mapconv

    def owns(self, spec):
        return spec.split(".")[0].split("/")[0].lower() == self.MOD

    def models_conv(self, state):
        return self.conv

    def map_conv(self, state):
        return self.mapconv


class FakeMapConv:
    def __init__(self):
        self.calls = []

    def build(self, cache_dir, mod, name, path, root, mod_dir, log=print):
        self.calls.append((mod, name))
        return {"size": 5, "cached": False, "seconds": .01, "path": "/m", "key": name}


class FieldRequests(Base):
    MOD = XMOD

    def make_game(self):
        self.xconv, self.mapconv = FakeConv(), FakeMapConv()
        game = FakeXGame(self.MOD, self.xconv, self.mapconv)
        plugins._ensure()
        plugins._games.append(game)
        self.addCleanup(lambda: plugins._games.remove(game))
        return game

    def setUp(self):
        super().setUp()
        self.make_game()
        self.sched = B.Scheduler(log=lambda _: None)
        self.sched.configure(B.Env(idle=lambda: True, workers=lambda: 1))
        p = mock.patch.object(B, "SCHED", self.sched)
        p.start()
        self.addCleanup(p.stop)
        self.registered = []                 # every request the handler hands to the scheduler (P1 live registration)
        real_request = self.sched.request
        def spy(kind, spec, req):
            self.registered.append((kind, spec, req))
            return real_request(kind, spec, req)
        self.sched.request = spy
        self.st.robuild = types.SimpleNamespace(request=lambda name: {"state": "building", "size": 0, "path": None, "stage": "scan", "progress": 0.0})
        self.st.umodels = U.CompanionBuilder()
        self.st.index["unity"] = {"game_root": "/fake", "roots": {}}
        self.st.index["ut2004"] = {"game_root": "/g", "maps": {}}
        self.st.index[self.MOD] = {"game_root": "/g", "maps": {"dm_arena": {"dir": "m", "path": "/g/m/dm_arena"}}}
        p = mock.patch.object(self.st.umodels, "_build", side_effect=lambda cache, spec, root, log, pause=None: dict(
            size=10, cached=False, seconds=.01, path="/f", key=spec, parts=[]))
        p.start()
        self.addCleanup(p.stop)
        self.st.world_ok = True
        self.st.playing = lambda: True            # Stefan was in a match: nothing may be held back by the play= throttle
        self.mthread = threading.Thread(target=self.st.worker, args=(self.mapconv, self.stop), daemon=True)
        self.mthread.start()
        self.threads.append(self.mthread)

    def wait_row(self, spec_part, req):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            with self.st.lock:
                rows = [r for r in self.st.models_queue if r["req"] == req and spec_part in r["spec"]]
            if rows and rows[-1]["state"] in ("ready", "error"):
                return rows[-1]
            time.sleep(.02)
        self.fail("request never finished: %s req=%s queue=%s" % (spec_part, req, self.st.models_queue))

    def test_models_requests_are_scheduled_p1_live(self):
        reqs = [
            ({"models": "unity.cloverpit.main", "req": "u1", "fmt": "2"}, "unity.cloverpit.main"),
            ({"models": "unity.cloverpit.main", "req": "u1"}, "unity.cloverpit.main"),
            ({"models": "unity.lethal.level3", "req": "warm2", "warm": "1", "fmt": "2"}, "unity.lethal.level3"),
            ({"models": self.MOD + ".tom.colt.frag", "req": "m791250"}, self.MOD + ".tom.colt.frag"),
            ({"models": self.MOD + ".tom.colt.frag", "req": "w1", "warm": "1"}, self.MOD + ".tom.colt.frag"),
            ({"models": "ut2004.dm-gael", "req": "a1", "fmt": "2"}, "ut2004.dm-gael"),
        ]
        for cmd, part in reqs:
            with self.subTest(cmd=cmd):
                self.st.handle("cmd", dict(cmd))
                row = self.wait_row(part, cmd["req"])
                # served (ready) or an explicit error text: never silently dropped
                self.assertIn(row["state"], ("ready", "error"))
                if row["state"] == "error":
                    self.assertTrue(row.get("error"), row)
                warm = cmd.get("warm") == "1" and not part.startswith("unity.")      # unity warm = explicit world demand = live
                self.assertEqual(row["_kind"], "warm" if warm else "live", row)
                # handed to the scheduler as a live request (P1) before any converter could block it
                if not warm:
                    self.assertIn(("models", row["spec"], cmd["req"]), self.registered, (self.registered, row))

    def test_xgame_models_reach_the_builder(self):
        self.st.handle("cmd", {"models": self.MOD + ".tom.colt.frag", "req": "m791250"})
        row = self.wait_row(".tom.colt.frag", "m791250")
        self.assertEqual(row["state"], "ready", row)
        self.assertIn(self.MOD + ".tom.colt.frag", self.xconv.calls)

    def test_map_and_ro_requests(self):
        self.st.handle("cmd", {"map": self.MOD + "/dm_arena", "req": "1x92164"})
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and self.st.slots["current"]["state"] not in ("ready", "error"):
            time.sleep(.02)
        self.assertEqual(self.st.slots["current"]["state"], "ready", self.st.slots["current"])
        self.assertEqual(self.st.slots["current"]["req"], "1x92164")
        self.assertEqual(self.mapconv.calls, [(self.MOD, "dm_arena")])
        self.assertEqual(self.sched.requests, {})              # request_done: nothing left registered
        self.st.handle("cmd", {"ro": "prontera", "req": "r1"})
        self.assertEqual(self.st.ro.get("req"), "r1")
        self.assertIn(self.st.ro.get("state"), ("queued", "building", "ready", "error"))
        if self.st.ro.get("state") == "error":
            self.assertTrue(self.st.ro.get("error"))


if __name__ == "__main__":
    unittest.main()
