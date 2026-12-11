"""Loading package tests (loadpkg.py, oscgate.py): unit tests + the real companion as a subprocess with a fake converter (no game data).

  python3 -I companion/test_loadpkg.py                 unit + service tests (~40 s)
  python3 -I companion/test_loadpkg.py Replay          the slot-schedule regression (S0 today / S1 held GET / S3 start box by URL), ~1 min
  GSVR_REPLAY_SCALE=1 python3 -I ... Replay            the same in real time (~4 min): expected ~129 s -> ~63 s -> ~27 s
"""
import json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, types, unittest, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import loadpkg, nfsu2, oscgate   # noqa: E402

WID = "wrld_64700693-3a93-4964-84c4-4c43b4f29945"
N_TILES = 64                                    # an 8 x 8 grid of 200 m cells; spawn in a27 (inner tile: 8 neighbours)

FAKE = r'''
import sys, os, json, struct, time
sys.path.insert(0, os.path.join(%(repo)r, "tools"))
import gtavc_pack as G
DELAY = float(os.environ.get("FAKE_DELAY", "0"))
SIZE = int(os.environ.get("FAKE_BYTES", "200000"))
N, W = %(n)d, 8

def tile(out, kind, ident):
    pk = G.Pack(G.KIND_TILE, "gtavc.%%s.%%s\nfake" %% (kind, ident))
    v = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    a = ([(0.0, 0.0)] * 3, [(0.0, 0.0, 0.0, 0.0)] * 3, [(255, 255, 255, 255)] * 3, [0] * 3)
    pk.add_mesh(G.ROLE_WORLD, v, *a, [(0, 1, 2)])
    pk.add_mesh(G.ROLE_COLLIDE, v, *a, [(0, 1, 2)])
    seed = (kind + ident).encode()
    pk.section(b"ATLB", struct.pack("<3i", 256, 256, 1) + (seed * (SIZE // len(seed) + 1))[:SIZE], 1)
    pk.section(b"PATH", b"\0" * 64, 4); pk.section(b"TRAK", b"\0" * 64, 16)
    open(out, "wb").write(pk.to_bytes())

def nb(i):
    x, z = i %% W, i // W
    return ["a%%d" %% (zz * W + xx) for zz in (z - 1, z, z + 1) for xx in (x - 1, x, x + 1) if 0 <= xx < W and 0 <= zz < N // W and (xx, zz) != (x, z)]

def city(out):
    tiles = [{"id": "a%%d" %% i, "bounds": [(i %% W) * 200, (i // W) * 200, (i %% W) * 200 + 200, (i // W) * 200 + 200], "neighbours": nb(i)} for i in range(N)]
    json.dump({"format": "gtavc-city-tiles", "tiles": tiles, "spawn": {"x": 3 * 200 + 50, "z": 3 * 200 + 50, "tile": "a27"}}, open(out, "w"))

def city2(out):
    nbr, nbo = [], [0]
    for i in range(N):
        nbr += [int(t[1:]) for t in nb(i)]; nbo.append(len(nbr))
    json.dump({"format": "gtavc-city2", "n": N, "ids": list(range(N)), "b": [0] * (4 * N), "nb": nbr, "nbo": nbo, "est": [200] * N, "inst": [1] * N}, open(out, "w"))

def one(kind, ident, out):
    if DELAY: time.sleep(DELAY)
    if kind == "city": city(out)
    elif kind == "city2": city2(out)
    elif kind in ("tile", "tile2", "tile3", "car", "car2"): tile(out, kind, ident)
    else: raise SystemExit("fake converter: no %%s" %% kind)

a = sys.argv[1:]
if a[0] == "batch":
    lst = a[a.index("--list") + 1]
    for ln in open(lst):
        k, i, o = ln.rstrip("\r\n").split("\t")
        try:
            one(k, i, o); print("@done", k + "." + i, 1, flush=True)
        except SystemExit as e:
            print("@fail", k + "." + i, e, flush=True)
else:
    one(a[1], a[2], a[a.index("--out") + 1])
'''


def free_port(udp=False):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(url, timeout=150):
    """-> (status, body bytes, seconds)"""
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read(), time.perf_counter() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.perf_counter() - t


def box_parts(data):
    """GSB1 -> (req, [part bytes])"""
    assert data[:4] == b"GSB1", data[:16]
    ver, n, rl = struct.unpack_from("<iii", data, 4)
    assert ver == 1
    req = data[16:16 + rl].rstrip(b"\0").decode()
    sizes = struct.unpack_from("<%di" % n, data, 16 + rl)
    off = 16 + rl + 4 * n
    out = []
    for z in sizes:
        out.append(data[off:off + z]); off += z
    assert off == len(data)
    return req, out


class Companion:
    """the real companion.py as a subprocess with the fake GTA converter"""

    def __init__(self, delay=0.0, tile_bytes=200000, extra=()):
        self.tmp = tempfile.mkdtemp()
        root = os.path.join(self.tmp, "vc")
        for d in ("data", "models", "audio"):
            os.makedirs(os.path.join(root, d))
        open(os.path.join(root, "data", "gta_vc.dat"), "w").write("x\n")
        open(os.path.join(root, "data", "default.ide"), "w").write("cars\nend\n")
        open(os.path.join(root, "models", "gta3.img"), "wb").write(b"\0" * 64)
        open(os.path.join(root, "Mss32.dll"), "wb").write(b"MZ" * 8)
        fake = os.path.join(self.tmp, "fake_conv.py")
        open(fake, "w").write(FAKE % {"repo": REPO, "n": N_TILES})
        self.cache = os.path.join(self.tmp, "cache")
        os.makedirs(self.cache)
        vl = os.path.join(self.tmp, "vl")
        os.makedirs(vl)
        self.log = os.path.join(vl, "output_log_2026-12-10_23-50-00.txt")
        open(self.log, "w").write("2026.12.10 23:50:00 Debug - Joining %s\n" % WID)
        self.port = free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.out = open(os.path.join(self.tmp, "companion.out"), "w")
        env = dict(os.environ, FAKE_DELAY=str(delay), FAKE_BYTES=str(tile_bytes))
        self.proc = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "companion.py"), "--port", str(self.port), "--cache-dir", self.cache,
                                      "--vrchat-log-dir", vl, "--gtavc-root", root, "--gtavc-world-id", WID, "--gtavc-converter", fake, "--no-gtavc-prebuild",
                                      "--no-nfsu2", "--no-unity", "--no-war3", "--no-ut2004", "--no-prewarm"] + list(extra),
                                     stdout=self.out, stderr=subprocess.STDOUT, cwd=self.tmp, env=env)
        for _ in range(160):
            try:
                st = json.loads(http(self.base + "/status.json", 5)[1])
                if st.get("world_ok") and st.get("world") == WID:
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
        self.close()
        raise RuntimeError("companion did not start:\n" + open(os.path.join(self.tmp, "companion.out")).read()[-3000:])

    def line(self, text):
        with open(self.log, "a") as fh:
            fh.write("2026.12.10 23:51:00 Debug      -  " + text + "\n")

    def status(self):
        return json.loads(http(self.base + "/status.json")[1])

    def output(self):
        self.out.flush()
        return open(os.path.join(self.tmp, "companion.out")).read()

    def close(self):
        if self.proc is not None:
            self.proc.kill()
            self.proc.wait()
        self.out.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


# ------------------------------------------------------------------------------------------------------------------ unit
class Units(unittest.TestCase):
    def test_parse_url(self):
        self.assertEqual(loadpkg.parse_url("/u/gtavc.tile3.a38.bin"), ("gtavc.tile3.a38", {}))
        self.assertEqual(loadpkg.parse_url("/u/nfsu2.car.350z~mphy2~vphy1.bin"), ("nfsu2.car.350z", {"mphy": 2, "vphy": True}))
        self.assertEqual(loadpkg.parse_url("/u/gtavc.bundle.edge-a38-a39.bin"), ("gtavc.bundle.edge-a38-a39", {}))
        for bad in ("/u/../x.bin", "/u/GTAVC.tile3.a1.bin", "/u/gtavc.tile3.a1", "/u/a.bin", "/u/gtavc.tile3.a1~evil.bin", "/u/gtavc.tile3.a1~mphy1~mphy1~mphy1~mphy1~mphy1.bin",
                    "/u/gtavc/tile3.bin", "/u/gtavc.tile3.a1.bin?x=1", "/pack/u/gtavc.tile3.a1.bin", "/u/" + "a" * 70 + ".bin"):
            self.assertIsNone(loadpkg.parse_url(bad), bad)

    def test_bundle_names(self):
        self.assertTrue(loadpkg.is_bundle("gtavc.bundle.start"))
        self.assertTrue(loadpkg.is_bundle("nfsu2.bundle.car-350z"))
        for no in ("gtavc.tile3.a1", "gtavc.bundle.", "gtavc.bundle.a,b", "nfsu2.car.a,tune.a,", "bundle.start", "gtavc.bundle.x/y"):
            self.assertFalse(loadpkg.is_bundle(no), no)

    def test_rings(self):
        tiles = {"a0": {"id": "a0", "bounds": [0, 0, 200, 200], "neighbours": ["a1", "a9", "a1"]}, "a1": {"id": "a1", "bounds": [200, 0, 400, 200], "neighbours": ["a0", "a2"]},
                 "a2": {"id": "a2", "bounds": [400, 0, 600, 200], "neighbours": ["a1"]}}
        self.assertEqual(loadpkg.gtavc_ring(tiles, "a0"), ["a0", "a1"])            # unknown neighbour a9 dropped, no duplicate
        self.assertRaises(loadpkg.NotFound, loadpkg.gtavc_ring, tiles, "a7")
        self.assertEqual(loadpkg.gtavc_spawn_tile({"spawn": {"x": 450, "z": 10}}, tiles), "a2")
        self.assertEqual(loadpkg.gtavc_spawn_tile({"spawn": {"x": 450, "z": 10, "tile": "a1"}}, tiles), "a1")
        self.assertEqual(loadpkg.gtavc_spawn_tile({"spawn": {"x": 9000, "z": 0}}, tiles), "a2")     # outside: nearest box

    def test_start_set_real_sizes_and_prebuild_order(self):
        """sizes of a real start (2026-12-11 log): the essentials fit one bundle box, only HUD + radar fall into `rest`; the pre-build starts with the same set"""
        tiles = {"a%d" % i: {"id": "a%d" % i, "bounds": [0, 0, 1, 1], "neighbours": []} for i in range(20)}
        tiles["a5"]["neighbours"] = ["a%d" % i for i in (1, 2, 3, 4, 6, 7, 8, 9)]
        city = {"tiles": list(tiles.values()), "spawn": {"x": 0, "z": 0, "tile": "a5"}}
        want = loadpkg.gtavc_start_set(city, tiles)
        self.assertEqual(want[:3], ["gtavc.city2.a", "gtavc.citylod.a", "gtavc.tile3.a5"])
        self.assertIn("gtavc.car2.taxi", want)
        self.assertEqual(want[-2:], ["gtavc.hud.a", "gtavc.radar.a"])
        sizes = {"gtavc.city2.a": 22067, "gtavc.citylod.a": 12117072, "gtavc.weapons.a": 4700000, "gtavc.pickups.a": 200000, "gtavc.wanted.a": 30000,
                 "gtavc.sidejobs.a": 750000, "gtavc.radioinfo.a": 790000, "gtavc.hud.a": 4217404, "gtavc.radar.a": 4217404, "gtavc.paths2.a": 375000,
                 "gtavc.pop.a": 60000, "gtavc.water.a": 110507}
        for i, t in enumerate(["a5", "a1", "a2", "a3", "a4", "a6", "a7", "a8"]):
            sizes["gtavc.tile3." + t] = 65432464 // 8                                            # the first tile box of the log: 8 tiles, 65.4 MB
        sizes["gtavc.tile3.a9"] = 6368260                                                       # the ninth ring tile (next box: 50.9 MB / 8)
        for c in ("infernus", "cheetah", "banshee", "comet", "stinger", "admiral", "taxi"):
            sizes["gtavc.car2." + c] = 8194420 // 7
        tmp = tempfile.mkdtemp()
        old = dict(loadpkg.RECIPES)
        try:
            st = self._state(tmp, sizes)
            loadpkg.RECIPES["zz"] = lambda state, conv, root, name, log: want
            r = loadpkg.build_bundle(st, "zz.bundle.start", None, lambda m: None)
            self.assertEqual(r["rest"], ["gtavc.hud.a", "gtavc.radar.a"])
            self.assertEqual(r["specs"], want[:-2])
            self.assertEqual(r["errors"], [])
            self.assertLess(r["size"], 100 * 1024 * 1024)                                       # under VRChat's string cap
            self.assertGreater(r["size"], nfsu2.BATCH_MAX)                                      # it would NOT have fitted a 90 MiB box
        finally:
            loadpkg.RECIPES.clear(); loadpkg.RECIPES.update(old)
            shutil.rmtree(tmp, ignore_errors=True)
        import gtavc
        base = gtavc.prebuild_order(city)
        order = loadpkg.start_first(base, city)
        self.assertEqual(order[:len(want)], want)
        self.assertEqual(sorted(order), sorted(set(base) | set(want)))                          # nothing lost, nothing twice
        self.assertEqual(len(order), len(set(order)))
        self.assertEqual(loadpkg.start_first(["x"], {"tiles": "broken"}), ["x"])
        self.assertEqual(loadpkg.start_first(["x"], {}), ["x"])

    def test_nfs_recipes(self):
        self.assertEqual(loadpkg.nfsu2_bundle(None, None, None, "start", print), ["nfsu2.art.title", "nfsu2.art.ui", "nfsu2.art.ui2", "nfsu2.music.index"])
        self.assertEqual(loadpkg.nfsu2_bundle(None, None, None, "car-350z", print), ["nfsu2.car.350z", "nfsu2.tune.350z"])
        self.assertRaises(loadpkg.NotFound, loadpkg.nfsu2_bundle, None, None, None, "nope", print)

    def _state(self, tmp, sizes, fail=()):
        class Conv:
            def build(self, cache_dir, mod, root, log=print):
                if mod in fail:
                    raise RuntimeError("converter said no")
                p = os.path.join(cache_dir, mod + ".gsn")
                if not os.path.isfile(p):
                    open(p, "wb").write(b"GSN1" + mod.encode().ljust(sizes.get(mod, 64) - 4, b"."))
                return dict(path=p, size=os.path.getsize(p), key=mod, cached=True, parts=[], seconds=0.0)
        conv = Conv()
        st = types.SimpleNamespace(lock=threading.RLock(), index={"zz": {"game_root": tmp}}, ownership={}, args=types.SimpleNamespace(cache_dir=tmp),
                                   mconv=None, nfsmodels=None, models_conv=lambda spec: conv)
        return st

    def test_build_bundle_manifest_cap_and_errors(self):
        tmp = tempfile.mkdtemp()
        old = dict(loadpkg.RECIPES), loadpkg.BUNDLE_MAX
        try:
            st = self._state(tmp, {"zz.a.1": 400, "zz.a.2": 700, "zz.a.3": 100}, fail=("zz.a.4",))
            loadpkg.RECIPES["zz"] = lambda state, conv, root, name, log: ["zz.a.1", "zz.a.2", "zz.a.3", "zz.a.4", "zz.a.1"]
            loadpkg.BUNDLE_MAX = 600
            r = loadpkg.build_bundle(st, "zz.bundle.start", "req77", lambda m: None)
            req, parts = box_parts(r["head"] + b"".join(open(p, "rb").read() for p in r["parts"]))
            self.assertEqual(req, "req77")
            man = json.loads(parts[0])
            self.assertEqual(man["format"], "gsvr-bundle")
            self.assertEqual(man["name"], "zz.bundle.start")
            self.assertEqual([p["spec"] for p in man["parts"]], ["zz.a.1", "zz.a.3"])         # a.2 does not fit after a.1, a.3 still does
            self.assertEqual(man["rest"], ["zz.a.2"])
            self.assertEqual(len(man["errors"]), 1)
            self.assertTrue(man["errors"][0].startswith("zz.a.4: "))
            self.assertEqual([len(p) for p in parts[1:]], [p["size"] for p in man["parts"]])
            self.assertEqual(len(parts[0]) % 4, 0)
            self.assertEqual(r["size"], len(r["head"]) + sum(len(p) for p in parts))
            r2 = loadpkg.build_bundle(st, "zz.bundle.start", None, lambda m: None)           # URL form: the head's req = the bundle name
            self.assertEqual(box_parts(r2["head"] + b"".join(open(p, "rb").read() for p in r2["parts"]))[0], "zz.bundle.start")
            self.assertEqual(r2["parts"][0], r["parts"][0])                                     # same manifest file (content address)
            st2 = self._state(tmp, {}, fail=("zz.a.1", "zz.a.2", "zz.a.3", "zz.a.4"))
            self.assertRaises(RuntimeError, loadpkg.build_bundle, st2, "zz.bundle.start", None, lambda m: None)
            self.assertRaises(loadpkg.NotFound, loadpkg.build_bundle, st, "qq.bundle.start", None, lambda m: None)
        finally:
            loadpkg.RECIPES.clear(); loadpkg.RECIPES.update(old[0]); loadpkg.BUNDLE_MAX = old[1]
            shutil.rmtree(tmp, ignore_errors=True)

    def test_wait_held_rules(self):
        lock = threading.RLock()
        st = types.SimpleNamespace(lock=lock, changed=threading.Condition(lock), world_ok=True, models_job=None, models_served=None,
                                   models={"state": "idle", "req": None, "mod": None})
        t0 = time.monotonic()
        self.assertEqual(loadpkg.wait_held(st, max_s=5, grace=0.3)["state"], "idle")             # nothing pending: the grace, then the slot as it is
        self.assertGreaterEqual(time.monotonic() - t0, 0.29)
        st.models = {"state": "ready", "req": "r1", "mod": "m"}
        t0 = time.monotonic()
        self.assertEqual(loadpkg.wait_held(st, max_s=5, grace=2)["req"], "r1")                   # ready and never downloaded: at once
        self.assertLess(time.monotonic() - t0, 0.2)
        st.models_served = "r1"                                                                 # downloaded: the next GET waits for the next request line

        def later():
            time.sleep(0.3)
            with st.changed:
                st.models = {"state": "building", "req": "r2", "mod": "m"}; st.changed.notify_all()
            time.sleep(0.5)
            with st.changed:
                st.models = {"state": "ready", "req": "r2", "mod": "m"}; st.changed.notify_all()
        threading.Thread(target=later, daemon=True).start()
        t0 = time.monotonic()
        self.assertEqual(loadpkg.wait_held(st, max_s=5, grace=2)["req"], "r2")
        self.assertGreaterEqual(time.monotonic() - t0, 0.75)
        st.models = {"state": "building", "req": "r3", "mod": "m"}                               # a build longer than the hold: the slot as it is (-> 503)
        self.assertEqual(loadpkg.wait_held(st, max_s=0.3, grace=2)["state"], "building")
        st.models = {"state": "error", "req": "r4", "mod": "m"}
        t0 = time.monotonic()
        self.assertEqual(loadpkg.wait_held(st, max_s=5, grace=0.4)["state"], "error")            # an error: once at once ...
        self.assertLess(time.monotonic() - t0, 0.2)
        t0 = time.monotonic()
        loadpkg.wait_held(st, max_s=5, grace=0.4)                                               # ... then it is old news (grace)
        self.assertGreaterEqual(time.monotonic() - t0, 0.39)
        st.world_ok = False
        st.models = {"state": "building", "req": "r5", "mod": "m"}
        t0 = time.monotonic()
        loadpkg.wait_held(st, max_s=5, grace=2)                                                 # outside an allowed world: never held
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_status_keys_are_declared(self):
        decl = json.load(open(os.path.join(REPO, "tests", "compat", "status_additions.json")))
        for k in list(loadpkg.status_keys()) + ["drivegate"]:
            self.assertIn("/status/" + k, decl)


class OscGate(unittest.TestCase):
    def test_decode(self):
        import wheel_osc
        self.assertEqual(oscgate.osc_decode(wheel_osc.osc_message("/avatar/parameters/VelocityZ", 1.5)), [("/avatar/parameters/VelocityZ", [1.5])])
        t = b"/avatar/parameters/InStation\0\0\0\0" + b",T\0\0"
        self.assertEqual(oscgate.osc_decode(t), [("/avatar/parameters/InStation", [True])])
        f = b"/avatar/parameters/InStation\0\0\0\0" + b",F\0\0"
        bundle = b"#bundle\0" + b"\0" * 8 + struct.pack(">i", len(t)) + t + struct.pack(">i", len(f)) + f
        self.assertEqual([a[1] for a in oscgate.osc_decode(bundle)], [[True], [False]])
        for junk in (b"", b"\0\0\0\0", b"/x", b"#bundle\0" + b"\xff" * 20, b"/a\0\0,f\0\0\x01", os.urandom(64)):
            oscgate.osc_decode(junk)                                                            # never raises

    def test_auto_mode(self):
        seen = []
        g = oscgate.DriveGate(apply=seen.append)
        g.on_osc("/avatar/parameters/InStation", [True])                # a world that wrote no line: InStation decides
        self.assertEqual((g.value, g.source(), seen), (True, "osc", [True]))
        g.on_osc("/avatar/parameters/VelocityZ", [12.5])
        self.assertEqual(g.state()["telemetry"], {"VelocityZ": 12.5})
        g.on_osc("/avatar/parameters/InStation", [False])
        self.assertEqual(seen, [True, False])
        g.on_osc("/avatar/parameters/Seated", [True])
        g.on_log(False)                                                 # the world writes lines: they decide from now on (passenger seat: no drive)
        self.assertEqual((g.value, g.source()), (False, "log"))
        g.on_log(True)
        g.on_osc("/avatar/parameters/InStation", [False])
        self.assertTrue(g.value)
        g.on_world()                                                    # rejoin: nobody is seated, source open again
        self.assertEqual((g.value, g.source()), (False, "log"))         # station unknown until VRChat says it again
        g.on_osc("/input/Vertical", [1.0]); g.on_osc("/avatar/parameters/Other", [True]); g.on_osc("/avatar/parameters/InStation", [])
        self.assertFalse(g.value)
        self.assertEqual(seen, [True, False, True, False, True, False])

    def test_log_and_osc_modes(self):
        g = oscgate.DriveGate(mode="log")
        g.on_osc("/avatar/parameters/InStation", [True])
        self.assertFalse(g.value)
        self.assertEqual(g.public(), "log")
        g = oscgate.DriveGate(mode="osc")
        g.on_log(True)
        self.assertTrue(g.value)                                        # nothing heard yet: the line
        g.on_osc("/avatar/parameters/InStation", [False])
        self.assertEqual((g.value, g.source()), (False, "osc"))
        self.assertEqual(oscgate.DriveGate(mode="bogus").mode, "auto")

    def test_listener_and_busy_port(self):
        import wheel_osc
        g = oscgate.DriveGate()
        dump = tempfile.mktemp()
        l1 = oscgate.Listener(g, port=0, dump=dump)
        try:
            self.assertTrue(l1.start())
            self.assertEqual(g.public(), "log")                         # listening but nothing heard: a world must keep its line
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(b"/avatar/parameters/InStation\0\0\0\0" + b",T\0\0", ("127.0.0.1", l1.port))
            s.sendto(wheel_osc.osc_message("/avatar/parameters/VelocityMagnitude", 3.0), ("127.0.0.1", l1.port))
            for _ in range(50):
                if g.value and "VelocityMagnitude" in g.telemetry:
                    break
                time.sleep(0.05)
            self.assertTrue(g.value)
            self.assertEqual(g.public(), "osc")
            self.assertIn("InStation", open(dump).read())
            busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)     # another OSC tool owns a port exclusively
            busy.bind(("127.0.0.1", 0))
            g2 = oscgate.DriveGate()
            if sys.platform != "win32":                                 # SO_REUSEADDR lets two UDP sockets share a port on Windows; elsewhere the bind fails
                self.assertFalse(oscgate.Listener(g2, port=busy.getsockname()[1]).start())
                self.assertEqual(g2.public(), "log")
            busy.close(); s.close()
        finally:
            l1.stop()
            if os.path.exists(dump):
                os.remove(dump)


# ------------------------------------------------------------------------------------------------------------------ service
class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Companion(extra=["--world-allow", WID])

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def _ready(self, req, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            m = self.c.status().get("models", {})
            if m.get("req") == req and m.get("state") in ("ready", "error"):
                return m
            time.sleep(0.2)
        self.fail("request %s not answered:\n%s" % (req, self.c.output()[-2000:]))

    def test_1_status_capabilities(self):
        for _ in range(30):                                                                     # the status snapshot thread may still hold its first (pre-join) snapshot
            st = self.c.status()
            if "hold" in st:
                break
            time.sleep(0.2)
        self.assertIn("hold", st, st)
        self.assertEqual((st["hold"], st["bundle"], st["url"], st["drivegate"]), (110, 1, 1, "log"))
        self.assertEqual((st["batch"], st["direct"], st["wait"]), (24, 1, 20))                  # the old capability keys are untouched

    def test_2_legacy_paths_unchanged(self):
        """old request forms: a single pack and a CSV box through status + /pack/models.bin, bytes as before (head = nfsu2.box_head, parts = the cached packs)"""
        self.c.line("[GSVR-REQ] models=gtavc.tile3.a1 req=L1")
        self.assertEqual(self._ready("L1")["state"], "ready")
        code, single, _ = http(self.c.base + "/pack/models.bin")
        self.assertEqual((code, single[:4]), (200, b"GSN1"))
        self.c.line("[GSVR-REQ] models=gtavc.tile3.a1,tile3.a2,tile3.a3 box=1 req=L2")
        m = self._ready("L2")
        self.assertEqual((m["state"], m["box"]), ("ready", 3))
        code, box, _ = http(self.c.base + "/pack/models.bin")
        req, parts = box_parts(box)
        self.assertEqual((req, len(parts)), ("L2", 3))
        self.assertEqual(parts[0], single)
        self.assertEqual(box[:len(nfsu2.box_head("L2", [len(p) for p in parts]))], nfsu2.box_head("L2", [len(p) for p in parts]))
        code, again, _ = http(self.c.base + "/pack/models.bin")                                 # status-first worlds re-read at once (no hold: nothing pending for 6 s only)
        self.assertEqual(again, box)

    def test_3_held_get_before_the_line_is_read(self):
        """one string load per request: the GET leaves together with the log line; the answer is that request's box"""
        http(self.c.base + "/pack/models.bin")                                                  # the previous slot is 'served'
        res = {}
        self.c.line("[GSVR-REQ] models=gtavc.tile3.a10,tile3.a11 box=1 req=H1")
        t = threading.Thread(target=lambda: res.update(r=http(self.c.base + "/pack/held.bin")))
        t.start(); t.join(60)
        code, body, secs = res["r"]
        self.assertEqual(code, 200)
        req, parts = box_parts(body)
        self.assertEqual((req, len(parts)), ("H1", 2))
        self.c.line("[GSVR-REQ] models=gtavc.tile3.a12 req=H2")                                 # a single pack the same way
        code, body, _ = http(self.c.base + "/pack/held.bin")
        self.assertEqual((code, body[:4]), (200, b"GSN1"))
        self.assertIn(b"gtavc.tile3.a12", body[:4096])
        t0 = time.time()
        code, body, _ = http(self.c.base + "/pack/held.bin")                                    # no request follows: the grace, then the served slot again
        self.assertGreaterEqual(time.time() - t0, loadpkg.GRACE_S - 0.5)
        self.assertEqual(code, 200)

    def test_4_bundle_on_the_request_line(self):
        self.c.line("[GSVR-REQ] models=gtavc.bundle.start req=B1")
        code, body, _ = http(self.c.base + "/pack/held.bin")
        self.assertEqual(code, 200, body[:200])
        req, parts = box_parts(body)
        self.assertEqual(req, "B1")
        man = json.loads(parts[0])
        specs = [p["spec"] for p in man["parts"]]
        ring = ["gtavc.tile3.a27"] + ["gtavc.tile3.a%d" % i for i in (18, 19, 20, 26, 28, 34, 35, 36)]
        self.assertEqual(specs[0], "gtavc.city2.a")
        self.assertEqual(specs[1:10], ring)                                                     # spawn tile first, then its 8 neighbours
        self.assertEqual(specs[10:], ["gtavc.car2." + c for c in ("infernus", "cheetah", "banshee", "comet", "stinger", "admiral", "taxi")])
        self.assertEqual(sorted(e.split(":")[0] for e in man["errors"]),                        # what the fake converter cannot build is reported, not fatal
                         sorted(["gtavc.citylod.a", "gtavc.paths2.a", "gtavc.pop.a", "gtavc.water.a", "gtavc.weapons.a", "gtavc.pickups.a", "gtavc.wanted.a",
                                 "gtavc.sidejobs.a", "gtavc.radioinfo.a", "gtavc.hud.a", "gtavc.radar.a"]))
        self.assertEqual(man["rest"], [])
        for p, meta in zip(parts[1:], man["parts"]):
            self.assertEqual(len(p), meta["size"])
        self.assertIn(b"gtavc.tile3.a27", parts[2][:4096])
        m = self._ready("B1")
        self.assertEqual((m["state"], m["box"], m["req"]), ("ready", len(parts), "B1"))

    def test_5_url_packs_and_boxes(self):
        self.c.line("[GSVR-REQ] models=gtavc.tile3.a40 req=U0")
        self._ready("U0")
        ref = http(self.c.base + "/pack/models.bin")[1]
        slot_before = self.c.status()["models"]
        code, body, _ = http(self.c.base + "/u/gtavc.tile3.a40.bin")
        self.assertEqual((code, body), (200, ref))                                              # the same cached file, byte for byte
        code, body, _ = http(self.c.base + "/u/gtavc.tile3.a41.bin")                            # not built yet: built inside the GET
        self.assertEqual((code, body[:4]), (200, b"GSN1"))
        code, body, _ = http(self.c.base + "/u/gtavc.bundle.area-a0.bin")
        req, parts = box_parts(body)
        self.assertEqual(req, "gtavc.bundle.area-a0")
        self.assertEqual([p["spec"] for p in json.loads(parts[0])["parts"]], ["gtavc.tile3.a%d" % i for i in (0, 1, 8, 9)])
        code, body, _ = http(self.c.base + "/u/gtavc.bundle.edge-a27-a28.bin")
        self.assertEqual([p["spec"] for p in json.loads(box_parts(body)[1][0])["parts"]], ["gtavc.tile3.a%d" % i for i in (21, 29, 37)])
        self.assertEqual(self.c.status()["models"], slot_before)                                # URL requests never touch the models slot
        for path, want in (("/u/gtavc.tile3.zz.bin", 404), ("/u/gtavc.bundle.area-a999.bin", 404), ("/u/gtavc.bundle.nope.bin", 404), ("/u/valve.models.bin", 404),
                           ("/u/nfsu2.car.350z.bin", 503), ("/u/gtavc.water.a.bin", 500), ("/u/x.bin", 404)):
            self.assertEqual(http(self.c.base + path)[0], want, path)

    def test_6_url_requests_overlap(self):
        res = [None] * 6
        def one(i):
            res[i] = http(self.c.base + "/u/gtavc.tile3.a%d.bin" % (50 + i))
        ts = [threading.Thread(target=one, args=(i,)) for i in range(6)]
        [t.start() for t in ts]; [t.join(120) for t in ts]
        for i, r in enumerate(res):
            self.assertEqual(r[0], 200)
            self.assertIn(b"gtavc.tile3.a%d" % (50 + i), r[1][:4096])

    def test_7_gate_and_denials(self):
        import http.client as hc
        c = hc.HTTPConnection("127.0.0.1", self.c.port)
        c.request("GET", "/u/gtavc.tile3.a40.bin", headers={"Host": "evil.example"})
        self.assertEqual(c.getresponse().status, 421)
        c.close()
        self.c.line("Joining wrld_00000000-0000-4000-8000-000000000000")
        for _ in range(40):
            if not self.c.status().get("world_ok"):
                break
            time.sleep(0.2)
        st = self.c.status()
        self.assertNotIn("hold", st)                                                            # outside an allowed world: the minimal status as before
        for path in ("/u/gtavc.tile3.a40.bin", "/pack/held.bin", "/u/gtavc.bundle.start.bin"):
            self.assertEqual(http(self.c.base + path)[0], 403, path)
        self.c.line("Joining " + WID)
        for _ in range(40):
            if self.c.status().get("world_ok"):
                break
            time.sleep(0.2)


class HeldCold(unittest.TestCase):
    def test_hold_covers_a_slow_build(self):
        """a build longer than the old 20 s hold: /pack/held.bin waits for it (status-first cost 2+ loads here), /pack/models.bin still answers after --wait-max"""
        c = Companion(delay=22.0)                                                               # 3 tiles, 22 s each in the fake converter: longer than the old 20 s hold with ANY worker count (22 s with 3+ converter processes, 66 s with one; 8 x 12 s finished in 13 s on a many-core host)
        try:
            c.line("[GSVR-REQ] models=" + ",".join("gtavc.tile3.a%d" % i for i in range(3)) + " box=1 req=C1")
            t0 = time.time()
            code, body, _ = http(c.base + "/pack/held.bin")
            took = time.time() - t0
            self.assertEqual(code, 200, c.output()[-1500:])
            self.assertEqual(box_parts(body)[0], "C1")
            self.assertGreater(took, 20.0)
            print("held GET answered after %.1f s (build time of the box)" % took)
        finally:
            c.close()


# ------------------------------------------------------------------------------------------------------------------ replay
class Replay(unittest.TestCase):
    """Slot-schedule regression against the real companion: how many string loads and how long does a GTA-like world load take?
    The client side keeps VRChat's rule (one string-load start per 5 s; the world's own spacing 5.2 s + 0.5 s retry tick) scaled by
    GSVR_REPLAY_SCALE (default 4). Reported seconds are scaled back to real time."""
    SCALE = float(os.environ.get("GSVR_REPLAY_SCALE", "4"))

    def setUp(self):
        self.c = Companion(tile_bytes=60000)
        self.last = -1e9
        self.loads = 0

    def tearDown(self):
        self.c.close()

    def claim(self):
        while time.monotonic() - self.last < 5.2 / self.SCALE:
            time.sleep(0.5 / self.SCALE)
        self.last = time.monotonic()
        self.loads += 1

    def requests(self):
        """12 requests like the GTA world's start: index, 5 small ones, 6 tile boxes"""
        tiles = ["tile3.a%d" % i for i in range(N_TILES)]
        rq = ["gtavc.city.a", "gtavc.tile2.a0", "gtavc.car2.infernus,car2.cheetah", "gtavc.tile2.a1,tile2.a2", "gtavc.car.banshee,car.comet", "gtavc.tile2.a3,tile2.a4"]
        return rq + ["gtavc." + ",".join(tiles[i * 8:i * 8 + 8]) for i in range(6)]

    def run_s0(self):
        """today (GTA mode): log line, wait for the tailer, status poll(s), then the GET"""
        for i, spec in enumerate(self.requests()):
            req = "s0r%d" % i
            self.c.line("[GSVR-REQ] models=%s%s req=%s" % (spec, " box=1" if "," in spec else "", req))
            time.sleep(1.6 / self.SCALE)
            while True:
                self.claim()
                m = self.c.status().get("models", {})
                if m.get("req") == req and m.get("state") == "ready":
                    break
                self.assertNotEqual(m.get("state") if m.get("req") == req else "", "error", m)
                time.sleep(1.0 / self.SCALE)
            self.claim()
            code, body, _ = http(self.c.base + "/pack/models.bin")
            self.assertEqual(code, 200)

    def run_s1(self):
        """held GET: log line + ONE load per request"""
        for i, spec in enumerate(self.requests()):
            req = "s1r%d" % i
            self.c.line("[GSVR-REQ] models=%s%s req=%s" % (spec, " box=1" if "," in spec else "", req))
            self.claim()
            code, body, _ = http(self.c.base + "/pack/held.bin")
            self.assertEqual(code, 200, body[:200])
            if "," in spec:
                self.assertEqual(box_parts(body)[0], req)

    def run_s3(self):
        """start box + area boxes by URL: no log line, 6 loads"""
        for path in ["/u/gtavc.bundle.start.bin"] + ["/u/gtavc.bundle.area-a%d.bin" % t for t in (9, 14, 49, 54, 30)]:
            self.claim()
            code, body, _ = http(self.c.base + path)
            self.assertEqual(code, 200, body[:200])
            self.assertEqual(box_parts(body)[0], path[3:-4])

    def test_schedules(self):
        rows = []
        for name, fn, loads, lo, hi in (("S0 today: status poll + GET", self.run_s0, (24, 28), 105, 155), ("S1 held GET", self.run_s1, (12, 12), 52, 72),
                                        ("S3 start box + area boxes by URL", self.run_s3, (6, 6), 20, 34)):
            self.last, self.loads = -1e9, 0
            t0 = time.monotonic()
            fn()
            secs = (time.monotonic() - t0) * self.SCALE
            rows.append((name, self.loads, secs))
            print("%-36s string loads %2d   %.0f s (real-time equivalent, scale %g)" % (name, self.loads, secs, self.SCALE))
            self.assertTrue(loads[0] <= self.loads <= loads[1], "%s: %d string loads" % (name, self.loads))
            self.assertTrue(lo <= secs <= hi, "%s: %.0f s outside %d..%d" % (name, secs, lo, hi))
        self.assertLess(rows[1][2], rows[0][2] * 0.6)
        self.assertLess(rows[2][2], rows[1][2] * 0.6)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv += ["Units", "OscGate", "Service", "HeldCold"]
    unittest.main(verbosity=2)
