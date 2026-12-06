"""Games overview (GUI): status.json "game_progress" renders one row per game with a bar, failed link, ETA and toggle.

The pure row model runs here; the rendering test opens the real window in a child process (gui_sim, no network / disk /
companion), like test_ro_pick.py / test_advanced_view.py.

  cd companion && python3 -I test_gameprogress_gui.py
"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gui      # noqa: E402
import gui_sim  # noqa: E402
import i18n     # noqa: E402


def walk(w):
    yield w
    for ch in w.winfo_children():
        yield from walk(ch)


def texts(w):
    out = []
    for x in walk(w):
        try:
            t = str(x.cget("text"))
        except Exception:                                  # noqa: BLE001 - frames / canvases have no text
            continue
        if t:
            out.append(t)
    return out


def find_button(w, text):
    for x in walk(w):
        try:
            if str(x.cget("text")) == text and str(x.winfo_class()).endswith("Button"):
                return x
        except Exception:                                  # noqa: BLE001
            pass
    return None


class Rows(unittest.TestCase):
    def test_rows_sorted_with_parts_eta_and_failures(self):
        i18n.set_lang("en")
        data = {"rev": 1, "games": {
            "rose": {"name": "ROSE Online", "ready": 1, "total": 2, "failed": 0, "eta_s": -1, "paused": True,
                     "parts": {"zones": [1, 2]}},
            "hl": {"name": "Half-Life / GoldSrc", "ready": 3, "total": 7, "failed": 1, "eta_s": 120, "paused": False,
                   "parts": {"valve": [3, 5], "cstrike": [0, 2]},
                   "failed_items": [{"name": "cstrike/de_dust2", "reason": "converter exit 2"}]},
        }}
        rows = gui.game_progress_rows(data)
        self.assertEqual([r[1] for r in rows], ["Half-Life / GoldSrc", "ROSE Online"])
        hl = rows[0]
        self.assertEqual((hl[2], hl[3], hl[4], hl[5]), (3, 7, 43, 1))
        self.assertEqual(hl[6], "about 2 min left")
        self.assertEqual(hl[7], "Half-Life 3/5 · Counter-Strike 1.6 0/2")
        self.assertFalse(hl[8])
        self.assertEqual(hl[9][0]["name"], "cstrike/de_dust2")
        rose = rows[1]
        self.assertTrue(rose[8])
        self.assertEqual(rose[7], "zones 1/2")

    def test_on_demand_has_cached_parts_and_no_eta(self):
        try:
            i18n.set_lang("de")
            row, = gui.game_progress_rows({"games": {"hl": {
                "ready": 37, "total": 422, "on_demand": True, "eta_s": 123,
                "parts": {"cstrike": [37, 37]}}}})
            self.assertEqual(row[6], "")
            self.assertIn("37 gecacht", row[7])
            self.assertNotIn("/", row[7])
            self.assertEqual(i18n.tr("gp.on_demand", ready=37), "bei Bedarf · 37 gecacht")
        finally:
            i18n.set_lang("en")

    def test_part_labels_are_localized(self):
        try:
            i18n.set_lang("de")
            self.assertEqual(gui.part_label("zones"), "Zonen")
            i18n.set_lang("ja")
            self.assertEqual(gui.part_label("zones"), "ゾーン")
        finally:
            i18n.set_lang("en")


def run_child():
    out = {}
    seen = {}

    class S(gui_sim.Sim):
        def ready(self, leave_first_run, nb, tabs):
            super().ready(leave_first_run, nb, tabs)
            r = self.root
            gm = tabs["games"]

            def inspect():
                ts = texts(gm)
                seen["texts"] = ts
                bars = [int(float(x.cget("value"))) for x in walk(gm) if x.winfo_class() == "TProgressbar"]
                seen["bars"] = bars
                seen["failed_button"] = any(t.endswith("failed") for t in ts)
                seen["convert"] = i18n.tr("gp.convert") in ts
                seen["pause"] = i18n.tr("gp.pause") in ts
                btn = find_button(gm, i18n.tr("gp.failed", n=1))
                if btn is not None:
                    btn.invoke()
                    seen["dialog"] = []
                    for w in walk(r):
                        if w.winfo_class() == "Toplevel":
                            for t in walk(w):
                                if t.winfo_class() == "Text":
                                    seen["dialog"].append(t.get("1.0", "end").strip())
                togg = find_button(gm, i18n.tr("gp.convert"))
                if togg is not None:
                    togg.invoke()                          # sim controller: no network; the pump redraws without a crash
                    seen["toggled"] = True
                r.after(300, r.destroy)

            r.after(3500, inspect)
            r.after(7000, r.destroy)

    i18n.set_lang("en")
    gui.run_gui(S("en", view="advanced", tab="games"))
    out.update(seen)
    return out


class Render(unittest.TestCase):
    def child(self):
        try:
            p = subprocess.run([sys.executable, "-I", "-B", os.path.abspath(__file__), "--child"], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.skipTest("Tk window did not come up")
        if p.returncode != 0 and "TclError" in p.stderr + p.stdout and "display" in p.stderr + p.stdout:
            self.skipTest("no display")
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_overview_renders(self):
        out = self.child()
        self.assertIn("Half-Life / GoldSrc", out["texts"])
        self.assertIn("ROSE Online", out["texts"])
        self.assertIn("3/7 ready", out["texts"])
        self.assertIn("1/2 ready", out["texts"])
        self.assertIn("1 failed", out["texts"])
        self.assertTrue(out["failed_button"])
        self.assertTrue(out["convert"] and out["pause"])   # one paused game offers Convert now, the other Pause
        self.assertIn(43, out["bars"])
        self.assertIn(50, out["bars"])
        self.assertTrue(out.get("dialog"), out)            # the failed link shows the item and its reason
        self.assertIn("de_dust2", out["dialog"][0])
        self.assertIn("converter exit 2", out["dialog"][0])
        self.assertTrue(out.get("toggled"))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        print(json.dumps(run_child()), flush=True)
        os._exit(0)
    else:
        unittest.main()
