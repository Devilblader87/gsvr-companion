"""cod9b: 'Advanced view' (Erweiterte Ansicht) with Call of Duty owned and the CoD pre-build running (owner 2026-11-29: an EMPTY dark
window after the click in 0.9.66-cod9). The whole window is built in DE / EN / JA with such a status and the click must show the tabs,
with no Tk callback error. A broken status redraw must not blank the window either: the tabs stay and the traceback goes to gui.log.
Each window runs in a child process (a second Tk() in one process crashes on macOS)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import firstrun     # noqa: E402
import gui          # noqa: E402
import i18n         # noqa: E402


def cod_status():
    """status.json of a player who owns CoD while the pre-build is converting (shape of codprebuild.PreBuild.public)"""
    import gui_sim
    st = gui_sim.sim_status()
    st["ownership"] = dict(st.get("ownership") or {}, codwaw=True, cstrike=True, war3=True)
    st["games"] = list(st.get("games") or []) + [{"id": "codwaw", "name": "Call of Duty: World at War", "found": True,
                                                   "root": "C:\\Games\\CoD WaW", "source": "registry", "mods": [], "hint": ""}]
    st["codwaw_prebuild"] = {"enabled": True, "ready": 2, "total": 35, "bytes": 195838812, "current": "mp_castle", "paused": None,
                             "failed": 1, "done": False}
    st["log_ok"] = False
    return st


def run_child(lang, break_status):
    import tkinter as tk
    import gui_sim
    out = {"errs": []}
    log = os.path.join(tempfile.mkdtemp(), "gui.log")
    gui.gui_log_path = lambda: log
    real_log_exception = gui.log_exception

    def log_exception(c, where, exc_info=None):
        exc_info = exc_info or sys.exc_info()
        out["errs"].append("%s: %r" % (where, exc_info[1]))
        real_log_exception(c, where, exc_info)
    gui.log_exception = log_exception
    if break_status:
        real_rows = gui.status_rows

        def boom(st, *a, **k):
            if st is not None and (st.get("codwaw_prebuild") or {}).get("current"):   # the live CoD status only (startup row stays)
                raise RuntimeError("status redraw broke")
            return real_rows(st, *a, **k)
        gui.status_rows = boom

    class C(gui_sim.SimController):
        def status(self):
            return cod_status() if self._run else None

    class S(gui_sim.Sim):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.controller = C()

        def ready(self, leave_first_run, nb, tabs):
            super().ready(leave_first_run, nb, tabs)
            r = self.root

            def click():
                try:
                    leave_first_run()
                except Exception as e:                   # noqa: BLE001
                    out["errs"].append("click: %r" % (e,))
                out["after_click"] = bool(nb.winfo_ismapped())

            def check():
                out["mapped"] = bool(nb.winfo_ismapped())
                out["tabs"] = len(nb.tabs())
            r.after(2500, click)                         # after a few status polls (the simple view keeps the last status)
            r.after(4500, check)
            r.after(5000, r.destroy)
    i18n.set_lang(lang)
    gui.run_gui(S(lang, view="simple"))
    out["log"] = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
    return out


class Texts(unittest.TestCase):
    def test_status_rows_and_world_card(self):
        st = cod_status()
        for lang in ("de", "en", "ja"):
            i18n.set_lang(lang)
            rows = dict(gui.status_rows(st))
            self.assertIn(i18n.tr("row.codwaw"), rows)
            self.assertIn("mp_castle", rows[i18n.tr("row.codwaw")])
            cards = firstrun.world_rows(firstrun.entries_from_view(st["games"], "", ""), st, True)
            cod = [r for r in cards if r["key"] == "codwaw"]
            self.assertEqual(len(cod), 1)
        i18n.set_lang("en")

    def test_odd_values_never_raise(self):
        for key in ("total", "ready", "failed", "bytes", "current"):
            for v in (None, "x", [], {}, 0, "12"):
                st = cod_status()
                st["codwaw_prebuild"][key] = v
                gui.status_rows(st)
                firstrun.codwaw_prebuild_text(st)
        for v in (None, [], "x", 0):
            st = cod_status()
            st["ownership"] = v
            gui.status_rows(st)
            self.assertEqual(firstrun.codwaw_prebuild_text(st), "")


class Drive(unittest.TestCase):
    def child(self, lang, broken=False):
        args = [sys.executable, "-I", "-B", os.path.abspath(__file__), "--child", lang] + (["broken"] if broken else [])
        try:
            p = subprocess.run(args, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:                # Xcode's python 3.9 + Tk 8.5 never maps the window on macOS
            self.skipTest("Tk window did not come up")
        if p.returncode != 0 and "TclError" in p.stderr + p.stdout and "display" in p.stderr + p.stdout:
            self.skipTest("no display")
        self.assertEqual(p.returncode, 0, p.stderr[-1500:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_advanced_view_cod_all_languages(self):
        for lang in ("de", "en", "ja"):
            with self.subTest(lang=lang):
                out = self.child(lang)
                self.assertEqual(out["errs"], [])
                self.assertTrue(out["after_click"])
                self.assertTrue(out["mapped"])
                self.assertEqual(out["tabs"], 5)
                self.assertEqual(out["log"], "")

    def test_broken_status_redraw_keeps_tabs_and_logs(self):
        out = self.child("de", broken=True)
        self.assertTrue(out["after_click"])               # the tabs are up although the status redraw raised
        self.assertTrue(out["mapped"])
        self.assertTrue(any("status redraw broke" in e for e in out["errs"]))
        self.assertIn("status redraw broke", out["log"])  # full traceback in gui.log
        self.assertIn("Traceback", out["log"])


class Log(unittest.TestCase):
    def test_write_gui_log_rotates_and_never_raises(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "sub", "gui.log")
        gui.write_gui_log("hello", p)
        self.assertIn("hello", open(p, encoding="utf-8").read())
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("x" * (gui.GUI_LOG_MAX + 1))
        gui.write_gui_log("after", p)
        self.assertTrue(os.path.exists(p + ".1"))
        self.assertIn("after", open(p, encoding="utf-8").read())
        gui.write_gui_log("no folder", os.path.join(p, "not_a_dir", "x.log"))   # parent is a file: swallowed

    def test_callback_errors_are_logged(self):
        self.assertIn("root.report_callback_exception", open(os.path.join(HERE, "gui.py"), encoding="utf-8").read())


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        print(json.dumps(run_child(sys.argv[2], len(sys.argv) > 3 and sys.argv[3] == "broken")), flush=True)
        sys.exit(0)
    unittest.main()
