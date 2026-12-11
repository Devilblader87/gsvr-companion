"""win_smoke item `gtavc` (gsvr-cli.exe --gtavc-smoke <out.json> <gta_root> <cache_dir> [port]): with GTA Vice City installed, the REAL pipeline must work:
the city index and one tile2 pack convert (the same PackBuilder the companion uses; frozen = this exe's converter entry), then the real service entry
(`--companion --port N --gtavc-root ...`, no pre-build) lists the game in /index.json and answers a ranged radio request with 206 and the right length."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request


def _argv(port, root, cache):
    tail = ["--companion", "--port", str(port), "--gtavc-root", root, "--cache-dir", cache, "--no-gtavc-prebuild"]
    if getattr(sys, "frozen", False):
        return [sys.executable] + tail
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gsvr_main.py")] + tail


def run(out_path, root, cache, port=38498, wait_s=60):
    import gtavc
    res = {"ok": False, "city": None, "tile2": None, "index": None, "radio_status": None, "radio_len": None, "error": None}
    p = None
    try:
        os.makedirs(cache, exist_ok=True)
        if not gtavc.is_install(root):
            raise RuntimeError("not a GTA Vice City install: " + root)
        b = gtavc.PackBuilder()
        c = b.build(cache, "gtavc.city.a", root, log=print)
        city = json.load(open(c["path"], encoding="utf-8"))
        res["city"] = {"tiles": len(city.get("tiles") or []), "size": c["size"]}
        specs = [s for s in gtavc.prebuild_order(city, cars=()) if s.startswith("gtavc.tile2.")]
        if not specs or not res["city"]["tiles"]:
            raise RuntimeError("city index has no tiles")
        t = b.build(cache, specs[0], root, log=print)
        res["tile2"] = {"spec": specs[0], "size": t["size"]}
        stations = sorted(gtavc.radio_files(root))
        p = subprocess.Popen(_argv(port, root, cache), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        lines = []
        threading.Thread(target=lambda: [lines.append(l.rstrip()) for l in p.stdout], daemon=True).start()
        end = time.time() + wait_s
        while time.time() < end and p.poll() is None and not any("listening on http://127.0.0.1:%d/" % port in l for l in lines):
            time.sleep(0.5)
        base = "http://127.0.0.1:%d" % port
        with urllib.request.urlopen(base + "/index.json", timeout=30) as r:
            idx = json.loads(r.read().decode("utf-8", "replace"))
        res["index"] = "gtavc" in (idx.get("mods") or idx)
        if stations:
            rq = urllib.request.Request(base + "/stream/gtavc/radio/" + stations[0], headers={"Range": "bytes=0-1023"})
            with urllib.request.urlopen(rq, timeout=30) as r:
                res["radio_status"] = r.status
                res["radio_len"] = len(r.read())
        res["ok"] = bool(res["index"] and (not stations or (res["radio_status"] == 206 and res["radio_len"] == 1024)))
        res["tail"] = lines[-6:]
    except Exception as e:                      # noqa: BLE001 - recorded
        res["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(res, fh)
    print("gtavc smoke: city=%s tile2=%s index=%s radio=%s/%s -> %s%s" % (res["city"], res["tile2"], res["index"], res["radio_status"], res["radio_len"],
          "OK" if res["ok"] else "FAIL", " (%s)" % res["error"] if res["error"] else ""))
    return 0 if res["ok"] else 1
