"""Universal responsiveness checker for the GTA VC companion (and every status endpoint): while the service converts a 24-tile box (live) AND runs the background
pre-build of the whole city, /status.json and /gui/status.json must keep answering fast: p95 latency < 300 ms, no failed request. The cache dir holds 2400
files (the size of a real session), the converter is a fake that writes valid GSN1 tile packs of ~300 KB, so no game data is needed.

Run: python3 -I companion/test_gtavc_load.py        (stop any other companion first: one instance per install)
"""
import json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
P95_MS = 300.0

FAKE = r'''
import sys, os, json, struct
sys.path.insert(0, os.path.join(%(repo)r, "tools"))
import gtavc_pack as G

def tile(out, ident):
    pk = G.Pack(G.KIND_TILE, "gtavc.tile3.%%s\nfake" %% ident)
    v = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    a = ([(0.0, 0.0)] * 3, [(0.0, 0.0, 0.0, 0.0)] * 3, [(255, 255, 255, 255)] * 3, [0] * 3)
    pk.add_mesh(G.ROLE_WORLD, v, *a, [(0, 1, 2)])
    pk.add_mesh(G.ROLE_COLLIDE, v, *a, [(0, 1, 2)])
    pk.section(b"ATLB", struct.pack("<3i", 256, 256, 1) + os.urandom(300000), 1)
    pk.section(b"PATH", b"\0" * 64, 4); pk.section(b"TRAK", b"\0" * 64, 16)
    open(out, "wb").write(pk.to_bytes())

def city(out):
    tiles = [{"id": "a%%d" %% i, "bounds": [i * 200, 0, i * 200 + 200, 200]} for i in range(60)]
    json.dump({"format": "gtavc-city-tiles", "tiles": tiles, "spawn": {"x": 0, "z": 0}}, open(out, "w"))

def one(kind, ident, out):
    if kind == "city":
        city(out)
    else:
        tile(out, ident)

a = sys.argv[1:]
if a[0] == "batch":
    lst = a[a.index("--list") + 1]
    for ln in open(lst):
        k, i, o = ln.rstrip("\r\n").split("\t")
        one(k, i, o)
        print("@done", k + "." + i, 1, flush=True)
else:
    one(a[1], a[2], a[a.index("--out") + 1])
'''


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(url, headers=None):
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=20) as r:
            r.read()
        ok = True
    except (urllib.error.URLError, OSError):
        ok = False
    return (time.perf_counter() - t) * 1000.0, ok


class LoadLatency(unittest.TestCase):
    def test_status_latency_during_box_and_prebuild(self):
        tmp = tempfile.mkdtemp()
        proc = None
        try:
            root = os.path.join(tmp, "vc")
            for d in ("data", "models", "audio"):
                os.makedirs(os.path.join(root, d))
            open(os.path.join(root, "data", "gta_vc.dat"), "w").write("x\n")
            open(os.path.join(root, "data", "default.ide"), "w").write("cars\nend\n")
            open(os.path.join(root, "models", "gta3.img"), "wb").write(b"\0" * 64)
            open(os.path.join(root, "Mss32.dll"), "wb").write(b"MZ" * 8)                  # a key file for cacheguard's source fingerprint
            fake = os.path.join(tmp, "fake_conv.py")
            open(fake, "w").write(FAKE % {"repo": REPO})
            cache = os.path.join(tmp, "cache")
            os.makedirs(cache)
            for i in range(2400):
                open(os.path.join(cache, "junk_%d.gsn" % i), "wb").close()
            vl = os.path.join(tmp, "vl")
            os.makedirs(vl)
            wid = "wrld_64700693-3a93-4964-84c4-4c43b4f29945"
            lg = os.path.join(vl, "output_log_2026-12-09_23-50-00.txt")
            open(lg, "w").write("2026.12.09 23:50:00 Debug - Joining %s\n" % wid)
            port = free_port()
            proc = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "companion.py"), "--port", str(port), "--cache-dir", cache, "--vrchat-log-dir", vl,
                                     "--gtavc-root", root, "--gtavc-world-id", wid, "--gtavc-converter", fake, "--no-nfsu2", "--no-unity", "--no-war3", "--no-ut2004"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=tmp)
            base = "http://127.0.0.1:%d" % port
            for _ in range(80):
                if get(base + "/status.json")[1]:
                    break
                time.sleep(0.25)
            else:
                self.fail("companion did not start")
            res = {"/status.json": [], "/gui/status.json": []}
            stop = threading.Event()

            def poll():
                while not stop.is_set():
                    res["/status.json"].append(get(base + "/status.json"))
                    res["/gui/status.json"].append(get(base + "/gui/status.json", {"X-GSVR-Gui": "1", "Host": "127.0.0.1"}))
                    time.sleep(0.15)
            th = threading.Thread(target=poll, daemon=True)
            th.start()
            time.sleep(7.0)                                            # the pre-build starts (5 s grace) and builds in the background
            specs = ",".join("gtavc.tile3.a%d" % i for i in range(30, 54))
            with open(lg, "a") as fh:
                fh.write("2026.12.09 23:50:10 Debug - [GSVR-REQ] models=%s box=1 req=991\n" % specs)
            t0 = time.time()
            box_ok = False
            while time.time() - t0 < 40:
                code, ms = 0, 0
                try:
                    with urllib.request.urlopen(base + "/status.json", timeout=20) as r:
                        m = json.loads(r.read()).get("models", {})
                    if m.get("req") == "991" and m.get("state") in ("ready", "error"):
                        box_ok = m.get("state") == "ready"
                        break
                except OSError:
                    pass
                time.sleep(0.3)
            if box_ok:
                with urllib.request.urlopen(base + "/pack/models.bin", timeout=60) as r:       # the box download itself runs while the pollers keep polling
                    n = len(r.read())
                self.assertGreater(n, 24 * 300000)
            time.sleep(3.0)
            stop.set()
            th.join(5)
            self.assertTrue(box_ok, "the 24-tile box was not built")
            for path, rows in res.items():
                ms = sorted(r[0] for r in rows)
                self.assertGreater(len(ms), 20, path)
                self.assertEqual(sum(1 for r in rows if not r[1]), 0, path + ": failed requests")
                p95 = ms[int(len(ms) * 0.95)]
                print("%s: n=%d p50=%.0f p95=%.0f max=%.0f ms" % (path, len(ms), ms[len(ms) // 2], p95, ms[-1]))
                self.assertLess(p95, P95_MS, "%s p95 %.0f ms" % (path, p95))
        finally:
            if proc is not None:
                proc.kill()
                proc.wait()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
