"""comp-status: status.json "hub" (hubstatus.py) + rosebuild stall watchdog / size check + codprebuild state (2026-11-30 RO "73 % hang" audit)."""
import json, os, sys, tempfile, time, unittest

import codprebuild, hubstatus, rosebuild


def packs(**kw):
    return {n: {"state": s, "bytes": 0, "built": None, "label": n} for n, s in kw.items()}


def st(pk, running=(), queue=(), install_ok=True, age=1, failed=0):
    return {"install_ok": install_ok, "packs": pk, "running": list(running), "queue": list(queue), "rows_age_s": age, "failed_n": failed}


class Game(unittest.TestCase):
    def test_ro_prebuild_done_is_100_not_73(self):
        """the Stefan case: every background pack fresh, 3 NO_PREBUILD packs missing -> ready == total, state ready, on-demand counted apart"""
        pk = packs(a="fresh", b="fresh", c="fresh", dun1="missing", dun2="missing", dun3="fresh")
        g = hubstatus.game(st(pk), no_prebuild=("dun1", "dun2", "dun3"))
        self.assertEqual((g["ready"], g["total"], g["st"]), (3, 3, "ready"))
        self.assertEqual((g["od"], g["od_ready"]), (3, 1))

    def test_stale_pack_blocks_100(self):
        g = hubstatus.game(st(packs(a="fresh", b="stale")))
        self.assertEqual((g["ready"], g["total"], g["stale"], g["st"]), (1, 2, 1, "idle"))

    def test_states(self):
        pk = packs(a="fresh", b="missing")
        run = {"name": "b", "stalled_s": 10}
        self.assertEqual(hubstatus.game(st(pk, running=[run]))["st"], "building")
        self.assertEqual(hubstatus.game(st(pk, queue=["b"]))["st"], "building")
        self.assertEqual(hubstatus.game(st(pk, running=[dict(run, stalled_s=301)]))["st"], "stuck")
        self.assertEqual(hubstatus.game(st(pk, running=[dict(run, stalled_s=301)]))["stall_s"], 301)
        self.assertEqual(hubstatus.game(st(pk), pause="world")["st"], "paused")
        self.assertEqual(hubstatus.game(st(pk, failed=1))["st"], "error")
        self.assertEqual(hubstatus.game(st(pk, install_ok=False))["st"], "noinst")
        self.assertEqual(hubstatus.game(st({}))["st"], "noinst")
        self.assertEqual(hubstatus.game(None)["st"], "noinst")
        self.assertEqual(hubstatus.game(st(pk, age=77))["age"], 77)

    def test_pack_error_counts(self):
        pk = packs(a="missing")
        pk["a"]["error"] = "boom"
        g = hubstatus.game(st(pk, failed=1))
        self.assertEqual((g["err"], g["st"]), (1, "error"))

    def test_json_safe_and_no_paths(self):
        g = hubstatus.build(ro=hubstatus.game(st(packs(a="fresh"))), codwaw=hubstatus.cod({"ready": 3, "total": 4, "state": "building", "failed": 0}), up=12.7)
        txt = json.dumps(g)
        self.assertNotIn(":\\", txt)
        self.assertEqual(g["g"]["codwaw"]["missing"], 1)
        self.assertEqual(g["up"], 12)
        self.assertEqual(hubstatus.cod(None)["st"], "noinst")


class Cod(unittest.TestCase):
    def mk(self, **kw):
        t = [0.0]
        p = codprebuild.Prebuilder(tempfile.gettempdir(), lambda: None, lambda: None, log=lambda m: None, clock=lambda: t[0], **kw)
        return p, t

    def test_states(self):
        p, t = self.mk()
        self.assertEqual(p.public()["state"], "noinst")
        p.total = 3
        p.done = {("map", "a"): 1, ("map", "b"): 1}
        self.assertEqual(p.public()["state"], "idle")
        p.paused = "world"
        self.assertEqual(p.public()["state"], "paused")
        p.failed[("map", "c")] = (0, "x")
        self.assertEqual(p.public()["state"], "error")
        p.failed.clear()
        p.done[("map", "c")] = 1
        self.assertEqual(p.public()["state"], "ready")
        p.enabled = False
        self.assertEqual(p.public()["state"], "off")

    def test_stuck_item(self):
        p, t = self.mk()
        p.total = 3
        tok = codprebuild.buildprog.CancelToken()
        p.current, p.token = ("map", "a"), tok
        self.assertEqual((p.public()["state"], p.public()["stalled_s"]), ("building", 0))
        t[0] = codprebuild.STALL_S - 1
        self.assertEqual(p.public()["state"], "building")
        t[0] = codprebuild.STALL_S + 5
        pub = p.public()
        self.assertEqual(pub["state"], "stuck")
        self.assertGreaterEqual(pub["stalled_s"], codprebuild.STALL_S)
        p.current, p.token = None, None                      # item finished: the stall clock resets
        self.assertEqual(p.public()["stalled_s"], 0)


class Stub:
    """minimal converter module for the Manager (PACKS dict + build via the in-process hook is not needed here: only state / watchdog)"""
    VERSION = "stub-1"
    PACKS = {"a": {}, "b": {}}


class Manager(unittest.TestCase):
    def mgr(self):
        d = tempfile.mkdtemp()
        self.logged = []
        m = rosebuild.Manager(d, conv=Stub(), log=self.logged.append, autoload=False, isolate=False, flavor=rosebuild.RO)
        return m, d

    def test_watchdog_warns_once_and_beats(self):
        m, d = self.mgr()
        now = time.monotonic()
        cur = {"name": "a", "kind": "background", "stage": "grf", "progress": 0.4, "t0": now - 1000, "last_change": now - 400, "stall_logged": 0.0,
               "cancel": None, "requeue": False}
        m.running.append(cur)
        self.assertEqual(m.watchdog(stall_s=300, beat_s=60), ["a"])
        self.assertEqual(sum("WARNING build a shows no progress" in l for l in self.logged), 1)
        self.assertEqual(sum("still building a" in l for l in self.logged), 1)
        self.logged.clear()
        m.watchdog(stall_s=300, beat_s=60)                  # second tick: no second warning, no second beat yet
        self.assertEqual(self.logged, [])
        cur["last_change"] = time.monotonic()               # progress again -> the next stall warns again
        self.assertEqual(m.watchdog(stall_s=300, beat_s=60), [])
        self.assertEqual(cur["stall_logged"], 0.0)
        st = m.state(cached=True)
        self.assertEqual(st["running"][0]["stalled_s"], 0)

    def test_state_has_rows_age_and_stall(self):
        m, d = self.mgr()
        s = m.state(cached=True)
        self.assertIn("rows_age_s", s)
        self.assertIn("failed_n", s)

    def test_truncated_pack_is_stale(self):
        m, d = self.mgr()
        m.install, m.install_ok = d, True
        fp = rosebuild.fingerprint(m.conv, m.install)
        pp = rosebuild.pack_path(d, "a", **m._fk)
        with open(pp, "wb") as fh:
            fh.write(b"x" * 100)
        rosebuild.write_sidecar(d, "a", {"conv": rosebuild.conv_version(m.conv, "a"), "install": fp, "bytes": 100}, **m._fk)
        self.assertTrue(m.usable())
        self.assertEqual(m.pack_state("a", fp), "fresh")
        with open(pp, "wb") as fh:
            fh.write(b"x" * 40)                              # half-copied / truncated
        self.assertEqual(m.pack_state("a", fp), "stale")
        rosebuild.write_sidecar(d, "a", {"conv": "other", "install": fp, "bytes": 40}, **m._fk)
        self.assertEqual(m.pack_state("a", fp), "stale")      # converter bump
        os.remove(pp)
        self.assertEqual(m.pack_state("a", fp), "missing")


import test_world_contact as twc


class Wire(twc.Live):
    """the real companion State: status.json carries "hub" (allowed world), the minimal status of a foreign world does not"""

    def test_status_json_hub(self):
        self.st.world, self.st.world_ok = twc.HL_ID, True
        d = json.loads(self.get("/status.json")[1])
        hub = d["hub"]
        self.assertEqual(hub["rev"], 1)
        self.assertIn("up", hub)
        self.assertIn("ro", hub["g"])
        self.assertIn("rose", hub["g"])
        for g in hub["g"].values():
            self.assertIn(g["st"], ("noinst", "off", "ready", "building", "stuck", "paused", "error", "idle"))
            self.assertEqual(set(g) >= {"ready", "total", "od", "stall_s", "age"}, True)
        self.assertNotIn(self.tmp, json.dumps(hub))
        self.st.world, self.st.world_ok = "wrld_00000000-0000-0000-0000-000000000000", False
        self.assertNotIn("hub", json.loads(self.get("/status.json")[1]))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a])
