"""models=unity.<game>.<scene> builds from the install of THAT game (field log 2026-12-05: unity.lethal.level3 was converted from the CloverPit folder = the first
install in the index -> 'type trees could not be loaded' after 39 s). Run: cd companion && python3 -m unittest test_unity_roots"""
import os, sys, tempfile, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import models, unitygame as ug  # noqa: E402


class Roots(unittest.TestCase):
    def mkstate(self, roots):
        st = types.SimpleNamespace(args=types.SimpleNamespace(cache_dir=tempfile.gettempdir()), seq=0, models={}, lock=__import__("threading").Lock(),
                                   index={"unity": {"game_root": "/g/CloverPit", "games": sorted(roots), "roots": roots}}, ownership={})
        st.models_changed = lambda: None
        return st

    def test_each_game_gets_its_own_install(self):
        calls = []

        class B:
            def build(self, cache, mod, root, log=print):
                calls.append((mod, root))
                return {"size": 1, "cached": False, "seconds": 0.0, "key": mod, "path": "/x"}
        st = self.mkstate({"cloverpit": "/g/CloverPit", "lethal": "/d/Lethal Company"})
        for mod in ("unity.lethal.level3", "unity.cloverpit.main"):
            models.run_job(st, B(), (mod, "r1"), lambda *_a: None)
        self.assertEqual(calls, [("unity.lethal.level3", "/d/Lethal Company"), ("unity.cloverpit.main", "/g/CloverPit")])

    def test_index_carries_the_roots(self):
        own = {"unity": {"allowed": True, "appid": 1, "name": "x", "installs": [
            {"root": "/g/CloverPit", "game": "cloverpit", "supported": True}, {"root": "/d/Lethal Company", "game": "lethal", "supported": True}]}}
        e = ug.build_index(own)["unity"]
        self.assertEqual(e["roots"], {"cloverpit": "/g/CloverPit", "lethal": "/d/Lethal Company"})
        self.assertEqual(e["game_root"], "/g/CloverPit")

    def test_builder_refuses_the_wrong_install(self):
        d = tempfile.mkdtemp()
        root = os.path.join(d, "CloverPit"); os.makedirs(os.path.join(root, "CloverPit_Data"))
        open(os.path.join(root, "CloverPit_Data", "globalgamemanagers"), "wb").close()
        with self.assertRaises(RuntimeError) as cm:
            ug.CompanionBuilder().build(d, "unity.lethal.level3", root, log=lambda *a: None)
        self.assertIn("lethal", str(cm.exception)); self.assertIn("cloverpit", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class V2Suffix(unittest.TestCase):
    def test_fmt2_spec_is_a_valid_mod_name(self):
        """field log 2026-12-05 (CT109): every fmt=2 request failed with 'bad mod name' - the internal spec unity.<game>.<scene>@v2 failed steam.SAFE_NAME"""
        calls = []

        class B:
            def build(self, cache, mod, root, log=print):
                calls.append((mod, root))
                return {"size": 1, "cached": False, "seconds": 0.0, "key": mod, "path": "/x"}
        st = Roots().mkstate({"lethal": "/d/Lethal Company"})
        errs = []
        models.run_job(st, B(), ("unity.lethal.level3@v2", "r1"), errs.append)
        self.assertEqual(st.models.get("state"), "ready", st.models)
        self.assertEqual(calls, [("unity.lethal.level3@v2", "/d/Lethal Company")])
