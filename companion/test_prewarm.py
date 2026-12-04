"""Hub portal prewarm (`prewarm=<game>`, companion/prewarm.py).

Run: python3 -I companion/test_prewarm.py   (unit tests + a live companion on --prebuilt-dir packs; no game install needed).
Also run by tools/usharp_offline/check.sh. The hub trigger itself (4 m / 1 s / 5 s budget / one per game / max one pending) is
checked offline by tools/usharp_offline/hubprewarm_check.py.
"""
import json, os, shutil, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import prewarm                                        # noqa: E402
prewarm.SPAWN["svencoop"] = "sc_dome"                  # a registered game with its own start map (a plug-in game gives SPAWN_MAP)


def idx(*spec):
    """{'mod': ['map', ...]} -> an index-shaped dict."""
    out = {}
    for s in spec:
        mod, _, maps = s.partition("=")
        out[mod] = {"appid": 1, "name": mod, "game_root": "/games/" + mod, "maps": {m: {"path": "/x", "dir": mod, "size": 1}
                                                                                  for m in maps.split(",")}}
    return out


class Spawn(unittest.TestCase):
    def setUp(self):
        self.c = tempfile.mkdtemp(prefix="pwunit")

    def tearDown(self):
        shutil.rmtree(self.c, ignore_errors=True)

    def test_start_maps(self):
        ix = idx("valve=c1a0,c1a1,c2a1", "cstrike=de_dust2,de_aztec", "svencoop=sc_dome,sc_castle", "war3=__glue,a")
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "valve"), [("valve", "c1a0")])
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "cstrike"), [("cstrike", "de_dust2")])
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "svencoop"), [("svencoop", "sc_dome")])
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "war3"), [("war3", "__glue")])
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "ro"), [], "no spawn route for an unknown game")
        self.assertEqual(prewarm.spawn_maps({}, self.c, "valve"), [])

    def test_last_played_wins_and_falls_back(self):
        ix = idx("svencoop=sc_dome,sc_castle", "valve=c1a0,c1a1", "cstrike=de_aztec")
        prewarm.save_last(self.c, "svencoop", "sc_castle")
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "svencoop"), [("svencoop", "sc_castle")])
        prewarm.save_last(self.c, "svencoop", "mp_missing")            # no longer installed
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "svencoop"), [("svencoop", "sc_dome")])
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "cstrike"), [("cstrike", "de_aztec")], "no start map: the first indexed map")
        prewarm.save_last(self.c, "valve", "c1a9")
        self.assertEqual(prewarm.spawn_maps(ix, self.c, "valve"), [("valve", "c1a0")], "a last map outside the index is ignored")

    def test_last_file_robust(self):
        self.assertEqual(prewarm.load_last(self.c), {})
        with open(prewarm.last_path(self.c), "w") as fh:
            fh.write("{not json")
        self.assertEqual(prewarm.load_last(self.c), {})
        with open(prewarm.last_path(self.c), "w") as fh:
            json.dump({"svencoop": "../evil", "valve": "c1a0", "x/y": "a"}, fh)
        self.assertEqual(prewarm.load_last(self.c), {"valve": "c1a0"}, "unsafe mod / map names are never read back")
        prewarm.save_last(self.c, "svencoop", "sc_dome")
        prewarm.save_last(self.c, "cstrike", "de_dust2")
        self.assertEqual(prewarm.load_last(self.c), {"svencoop": "sc_dome", "cstrike": "de_dust2", "valve": "c1a0"},
                         "valid entries stay, the unsafe ones are dropped")
        self.assertEqual(sorted(os.listdir(self.c)), ["lastplayed.json"], "atomic write leaves no .tmp")

    def test_hot_cache(self):
        h = prewarm.Hot(10)
        self.assertEqual(h.put("/a", b"12345"), 5)
        self.assertEqual(h.put("/b", b"abcde"), 5)
        self.assertEqual(h.bytes, 10)
        self.assertEqual(h.get("/a"), b"12345")
        self.assertEqual(h.put("/c", b"XYZ"), 3, "the oldest pack is dropped for the new one")
        self.assertIsNone(h.get("/a"))
        self.assertEqual(h.bytes, 8)
        self.assertEqual(h.put("/big", b"x" * 11), 0, "a pack larger than the whole cache is not held")
        self.assertEqual(h.get("/b"), b"abcde")
        h.drop("/b")
        self.assertIsNone(h.get("/b"))
        self.assertEqual(h.bytes, 3)
        self.assertEqual(h.put("/c", b"1234567890"), 10, "replacing a path does not double count")

    def test_slot_public(self):
        s = prewarm.new_slot()
        self.assertEqual(s["state"], "idle")
        self.assertEqual(prewarm.public(dict(s, path="/secret")), s, "no path leaves the process")

    def test_wait_for_a_world_build(self):
        import threading, types
        st = types.SimpleNamespace(lock=threading.Lock(), jobs={"current": ("svencoop/sc_dome", "r", None, None)},
                                   slots={"current": {"map": "svencoop/sc_dome", "state": "building"}, "next": {}})
        t0 = time.monotonic()
        prewarm._wait_slot(st, "svencoop/sc_dome", 0.3)          # a world build of the same map: wait (do not write the same tmp)
        self.assertGreaterEqual(time.monotonic() - t0, 0.2)
        st.jobs["current"] = None
        st.slots["current"]["state"] = "ready"
        t0 = time.monotonic()
        prewarm._wait_slot(st, "svencoop/sc_dome", 0.3)
        self.assertLess(time.monotonic() - t0, 0.15, "nothing building: the prewarm goes on at once")

    def test_rose_first_contact(self):
        class RB:
            def __init__(self, ok=True):
                self.ok, self.asked = ok, []

            def packs(self):
                return ["login", "avatar", "zone_1", "zone_2"]

            def usable(self):
                return self.ok

            def request(self, name):
                self.asked.append(name)
                if not self.ok:
                    return {"state": "error", "size": 0, "error": "no install"}
                return {"state": "ready", "size": 100 if name == "login" else 50}

        import types
        st = types.SimpleNamespace(rosebuild=RB())
        self.assertEqual(prewarm._run_rose(st), {"maps": ["rose/login", "rose/avatar"], "size": 150},
                         "ROSE prewarm asks for the first-contact packs only (lobby + avatar), the start zone stays the pick")
        st = types.SimpleNamespace(rosebuild=RB(ok=False))
        with self.assertRaises(RuntimeError):
            prewarm._run_rose(st)


def _start(work, name, pdir, cache, logdir, lg, port):
    proc = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "companion.py"), "--prebuilt-dir", pdir,
                             "--vrchat-log-dir", logdir, "--cache-dir", cache, "--port", str(port), "--no-prewarm"],
                            stdout=open(os.path.join(work, "companion_" + name + ".out"), "w"), stderr=subprocess.STDOUT)
    return proc


def live_prewarm(work):
    import selftest as st
    check, http, wait_status, append, free_port = st.check, st.http, st.wait_status, st.append, st.free_port
    print("[prewarm] hub portal prewarm (prebuilt packs: ready on disk + hot in RAM; default / last-played map)")
    pdir = os.path.join(work, "pw_prebuilt")
    shutil.rmtree(pdir, ignore_errors=True)
    os.makedirs(pdir)
    dome = b"GSV1" + b"D" * 4096
    castle = b"GSV1" + b"C" * 8192
    with open(os.path.join(pdir, "svencoop__sc_dome.bin"), "wb") as fh:
        fh.write(dome)
    with open(os.path.join(pdir, "svencoop__sc_castle.bin"), "wb") as fh:
        fh.write(castle)
    cache = os.path.join(work, "cache_pw")
    shutil.rmtree(cache, ignore_errors=True)
    os.makedirs(cache)
    with open(os.path.join(cache, "lastplayed.json"), "w") as fh:
        json.dump({"svencoop": "sc_castle"}, fh)          # last played: a world hello prewarm must pick this, not sc_dome
    logdir = os.path.join(work, "vrclog_pw")
    shutil.rmtree(logdir, ignore_errors=True)
    os.makedirs(logdir)
    lg = os.path.join(logdir, "output_log_2026-12-02_10-00-00.txt")
    append(lg, "start")
    port = free_port()
    proc = _start(work, "pw", pdir, cache, logdir, lg, port)
    out = os.path.join(work, "companion_pw.out")
    try:
        s = wait_status(port, lambda s: True, 20)
        if not check(s is not None and s.get("prewarm", {}).get("state") == "idle", "status.json has the prewarm slot (idle)"):
            return
        check(s["state"] == "idle" and s["map"] is None, "prewarm starts idle and never touches the map slot")

        append(lg, "[GSVR-REQ] prewarm=svencoop req=w1")
        s = wait_status(port, lambda s: s["prewarm"]["req"] == "w1" and s["prewarm"]["state"] in ("ready", "error"), 30)
        w = s and s["prewarm"]
        if check(w is not None and w["state"] == "ready", "prewarm=svencoop ready (" + str(w and w.get("error")) + ")"):
            check(w["game"] == "svencoop" and w["maps"] == ["svencoop/sc_castle"], "last-played map chosen (sc_castle, not the lobby default)")
            check(w["size"] == len(castle), "status size = the pack size (" + str(w["size"]) + ")")
            check(w["seconds"] is not None and isinstance(w["seconds"], (int, float)), "build seconds reported")
            text = ""
            for _ in range(20):                            # the status is set just before the log line is printed
                try:
                    with open(out, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    text = ""
                if "[prewarm] svencoop ready " in text:
                    break
                time.sleep(0.1)
            check("[prewarm] svencoop ready " in text and " MB in " in text and " s" in text,
                  "log line '[prewarm] <game> ready <N> MB in <T> s'")
            check(http(port, "/pack/current.bin")[0] == 503 and http(port, "/pack/next.bin")[0] == 503,
                  "the prewarm did not fill the current / next slots")
            check(s["state"] == "idle", "map slot untouched by the prewarm")
        append(lg, "[GSVR-REQ] prewarm=svencoop req=w2")
        s = wait_status(port, lambda s: s["prewarm"]["req"] == "w2" and s["prewarm"]["state"] in ("ready", "error"), 30)
        check(s is not None and s["prewarm"]["state"] == "ready" and s["prewarm"]["seconds"] < 5.0,
              "a second prewarm of the same game is a cache hit (ready at once)")

        # the target world's first map request: served byte-identical (the pack was already converted / hot)
        append(lg, "[GSVR-REQ] map=svencoop/sc_castle req=m1")
        s = wait_status(port, lambda s: s["req"] == "m1" and s["state"] in ("ready", "error"), 30)
        if check(s is not None and s["state"] == "ready", "map=svencoop/sc_castle ready after the prewarm (" + str(s and s.get("error")) + ")"):
            code, data = http(port, "/pack/current.bin")
            check(code == 200 and data == castle, "current.bin serves the prewarmed pack byte-identical")
            check(http(port, "/pack/current.bin")[0] == 200, "served again (hot path / disk)")
        with open(os.path.join(cache, "lastplayed.json"), encoding="utf-8") as fh:
            last = json.load(fh)
        check(last.get("svencoop") == "sc_castle", "last-played map persisted for the next prewarm")

        append(lg, "[GSVR-REQ] prewarm=valve req=w3")
        s = wait_status(port, lambda s: s["prewarm"]["req"] == "w3" and s["prewarm"]["state"] in ("ready", "error"), 20)
        check(s is not None and s["prewarm"]["state"] == "error" and "not allowed" in (s["prewarm"]["error"] or ""),
              "a game without packs answers error ('not allowed'), never a silent pending")
        append(lg, "[GSVR-REQ] prewarm=../evil req=w4")
        s = wait_status(port, lambda s: s["prewarm"]["req"] == "w4" and s["prewarm"]["state"] in ("ready", "error"), 20)
        check(s is not None and s["prewarm"]["state"] == "error", "a path-like game id is refused")
        append(lg, "[GSVR-REQ] map=svencoop/sc_dome req=m2")
        s = wait_status(port, lambda s: s["req"] == "m2" and s["state"] in ("ready", "error"), 30)
        check(s is not None and s["state"] == "ready" and s["map"] == "svencoop/sc_dome", "later map requests still work after a prewarm error")
    finally:
        proc.terminate()
        proc.wait(10)


if __name__ == "__main__":
    r = unittest.main(argv=[sys.argv[0]], exit=False, verbosity=1)
    import selftest
    work = os.path.join(REPO, "work", "selftest")
    os.makedirs(work, exist_ok=True)
    live_prewarm(work)
    ok = r.result.wasSuccessful() and not selftest.FAILS
    print("RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
