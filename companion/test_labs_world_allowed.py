"""The Labs world (Lethal Company + CloverPit) is allowed in EVERY companion variant without a manual setting: the GUI adds every
built-in worlds.WORLDS id to --world-allow, and the id is registered with both Unity games."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import worlds

LABS = "wrld_9c5010ab-807d-4746-8c27-5edd8b665285"


class LabsWorld(unittest.TestCase):
    def test_registered(self):
        self.assertEqual(worlds.WORLDS["labs"][0], LABS)
        self.assertEqual(set(worlds.WORLDS["labs"][2]), {"cloverpit", "lethal"})

    def test_all_builtin_worlds_in_gui_allow_list(self):
        import gui
        c = gui.Controller.__new__(gui.Controller)
        c.settings = {"worlds": gui.DEFAULT_WORLDS}
        c.official_worlds = lambda: []
        c.extra_args = []
        argv = c.argv()
        allow = argv[argv.index("--world-allow") + 1].split(",")
        for k, v in worlds.WORLDS.items():
            self.assertIn(v[0], allow, k)
        self.assertIn(LABS, allow)


class Chips(unittest.TestCase):
    """the 'Deine Spiele' chips list NFSU2 + the Unity games (found by their own detectors), read-only (no folder picker)"""
    def test_extra_chips_found_and_missing(self):
        import firstrun, nfsu2, unitygame
        real = (nfsu2.find_installs, unitygame.find_installs)
        try:
            nfsu2.find_installs = lambda manual=(): [{"root": "C:/NFS", "source": "registry"}]
            unitygame.find_installs = lambda manual=(), steam_root=None: [{"root": "D:/Lethal", "source": "steam", "game": "lethal"}]
            es = {e["id"]: e for e in firstrun.detect({}, local_view=lambda *a, **k: [], rose_find=lambda c: [], ro_find=lambda c: [])}
            self.assertTrue(es["nfsu2"]["found"] and es["nfsu2"]["how"] == "registry" and es["nfsu2"].get("readonly"))
            self.assertTrue(es["lethal"]["found"])
            self.assertFalse(es["cloverpit"]["found"])
            self.assertEqual(es["lethal"]["name"], "Lethal Company")
            unitygame.find_installs = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))     # a broken detector must not break the list
            es = {e["id"]: e for e in firstrun.detect({}, local_view=lambda *a, **k: [], rose_find=lambda c: [], ro_find=lambda c: [])}
            self.assertFalse(es["lethal"]["found"])
        finally:
            nfsu2.find_installs, unitygame.find_installs = real


if __name__ == "__main__":
    unittest.main()
