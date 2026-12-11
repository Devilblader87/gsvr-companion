"""Headless GUI build: the whole companion window (every notebook tab, scrollable canvas frames included) is built by
gui.run_gui and every tab is selected once. Regression for beta.20 'TclError: cannot use geometry manager grid inside
.!notebook.!frame5.!canvas.!frame which already has slaves managed by pack' (Settings tab) that crashed the GUI at start.
Also runs the universal static checker tools/check_tk_geometry.py over companion/*.py.
Skips cleanly when no display / no Tk is available (the window runs in a child process: one Tk() per process)."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def run_child():
    import gui
    import gui_sim
    out = {"tabs": 0, "selected": 0, "titles": []}

    class S(gui_sim.Sim):
        def ready(self, leave_first_run, nb, tabs):
            super().ready(leave_first_run, nb, tabs)
            r = self.root

            def walk():
                ids = nb.tabs()
                out["tabs"] = len(ids)
                for t in ids:
                    nb.select(t)
                    r.update_idletasks()
                    out["selected"] += 1
                    out["titles"].append(nb.tab(t, "text"))
                r.destroy()
            r.after(300, walk)

    with mock.patch.object(gui.subprocess, "Popen", mock.Mock()), \
            mock.patch.object(gui.instance_guard, "identity", return_value=[os.getpid(), "test", "now"]):
        gui.run_gui(S("en", view="advanced"))
    return out


class GuiBuild(unittest.TestCase):
    def test_every_tab_builds_and_opens(self):
        try:
            p = subprocess.run([sys.executable, "-I", "-B", os.path.abspath(__file__), "--child"], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("GUI did not finish building in 90 s (a crash dialog / hang counts as a failure)")
        text = p.stderr + p.stdout
        if p.returncode != 0 and ("no display" in text or "couldn't connect to display" in text or "No module named '_tkinter'" in text):
            self.skipTest("no display / no Tk")
        self.assertNotIn("geometry manager", text, text[-1500:])
        self.assertEqual(p.returncode, 0, text[-1500:])
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertGreaterEqual(out["tabs"], 5, out)
        self.assertEqual(out["selected"], out["tabs"], out)


class StaticChecker(unittest.TestCase):
    def test_no_container_mixes_pack_and_grid(self):
        sys.path.insert(0, os.path.join(HERE, "..", "tools"))
        import check_tk_geometry as chk
        bad = []
        for name in sorted(os.listdir(HERE)):
            if name.endswith(".py") and not name.startswith("test_"):
                bad += chk.check_file(os.path.join(HERE, name))
        self.assertEqual(bad, [])

    def test_checker_detects_a_mix(self):
        sys.path.insert(0, os.path.join(HERE, "..", "tools"))
        import check_tk_geometry as chk
        import tempfile
        src = "import tkinter.ttk as ttk\ndef f(root):\n    se = ttk.Frame(root)\n    ttk.Label(se).pack()\n    ttk.Label(se).grid(row=0)\n"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.py")
            open(p, "w").write(src)
            self.assertEqual(len(chk.check_file(p)), 1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        print(json.dumps(run_child()), flush=True)
        os._exit(0)
    unittest.main()
