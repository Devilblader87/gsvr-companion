"""win_smoke item `service` (gsvr-cli.exe --service-smoke <out.json> [port]): start the REAL service entry
(`<this exe> --companion --port N`, the path Stefan's PC runs), wait for the 'listening' log line, require
status.json and index.json to answer 200, then stop only that child. beta.20.1 died here with KeyError 'service'
(instance-guard decorator on the wrong function) while every other smoke item still passed."""
import json
import subprocess
import sys
import threading
import time
import urllib.request


def _argv(port):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--companion", "--port", str(port)]
    import os
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gsvr_main.py"), "--companion", "--port", str(port)]


def run(out_path, port=38499, wait_s=40):
    res = {"ok": False, "port": port, "listening": False, "status": None, "index": None, "rc": None, "tail": []}
    p = subprocess.Popen(_argv(port), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    lines = []
    threading.Thread(target=lambda: [lines.append(l.rstrip()) for l in p.stdout], daemon=True).start()
    try:
        end = time.time() + wait_s
        while time.time() < end and p.poll() is None:
            if any("listening on http://127.0.0.1:%d/" % port in l for l in lines):
                res["listening"] = True
                break
            time.sleep(0.5)
        if res["listening"]:
            for name in ("status", "index"):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/%s.json" % (port, name), timeout=20) as r:
                        res[name] = r.status
                        r.read()
                except Exception as e:                     # noqa: BLE001 - recorded, not raised
                    res[name] = "ERR %s" % e
        res["ok"] = bool(res["listening"] and res["status"] == 200 and res["index"] == 200)
    finally:
        res["rc"] = p.poll()
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        res["tail"] = lines[-8:]
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(res, fh)
    print("service smoke: listening=%s status=%s index=%s -> %s" % (res["listening"], res["status"], res["index"], "OK" if res["ok"] else "FAIL"))
    return 0 if res["ok"] else 1
