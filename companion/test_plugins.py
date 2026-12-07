"""plugins.py: the optional module hook loads good modules, skips broken / incompatible ones and is inert without any (stdlib only)."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import plugins  # noqa: E402

PLUGIN = '''
import plugins
class Demo:
    MOD = "demo"
    WORLD = ("demo", "wrld_00000000-0000-0000-0000-000000000000", "Demo world", ("demo",))
    STRINGS = {"demo.hello": ("Hello", "Hallo", "Konnichiwa")}
    SETTINGS = {"demo_root": ""}
    def owns(self, spec): return spec.split(".")[0] == "demo"
    def conv_rev(self): return 7
    def scan(self, a): return {"demo": {"allowed": True}}, {"demo": {"maps": {}}}
    def game_progress(self, state, d): return {"id": "demo", "name": "Demo", "parts": {"maps": [1, 2]}}
    def game_control(self, state, action): return action
def register(api):
    api.register_game(Demo())
    api.hook("about.label", lambda: "demo build")
    api.hook("update.result", lambda r: dict(r, seen=True))
    api.add_menu_entry("demo", "Demo", lambda: None)
    api.add_converter("demo_pack.py")
'''


def make_module(root, name, plugin=PLUGIN, api=1, manifest=True):
    d = os.path.join(root, name)
    os.makedirs(os.path.join(d, "tools"))
    if manifest:
        with open(os.path.join(d, "module.json"), "w") as fh:
            json.dump({"name": name, "api": api}, fh)
    with open(os.path.join(d, "gsvr_plugin.py"), "w") as fh:
        fh.write(plugin)
    return d


class PluginHook(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="gsvr_plug_")
        plugins.reset()

    def tearDown(self):
        plugins.reset()
        shutil.rmtree(self.t, ignore_errors=True)

    def test_registry_hooks_load_reload_and_rollback(self):
        import gamereg
        import gameprogress
        import preconvert
        import worlds
        from unittest.mock import patch

        code = '''
import re
import gamereg

def register(api):
    api.add_registry_game(
        gamereg.Game("plugdemo", "Demo", mods=("demomod",), installs=("demomod",), world="demo"),
        world=("demo", "", "Demo world", ("demomod",), True),
        progress=("plugdemo", "Demo", "demomod", ".bin",
                  re.compile(r"^demomod-([a-z0-9_]+)-[0-9a-f]{16}-.*\\.bin$"), None),
        preconvert_mods=("demomod",), before="nfsu2")
'''
        make_module(self.t, "demo", plugin=code)
        index = {"demomod": {"maps": {"one": {}, "two": {}}}}
        files = ["demomod-one-0123456789abcdef-v1.bin", "demomod-extra-0123456789abcdef-v1.bin"]
        for _ in range(2):
            self.assertEqual(plugins.load_all(dirs=[self.t], force=True), ["demo"])
            self.assertEqual(gamereg.ids().count("plugdemo"), 1)
            self.assertEqual(gamereg.ids().index("plugdemo") + 1, gamereg.ids().index("nfsu2"))
            self.assertEqual(gamereg.game_of_spec("demomod/one"), "plugdemo")
            self.assertIn(("demo", "", "Demo world", ("demomod",), True), gamereg.worlds_of())
            with patch.dict(worlds.WORLDS, {"installed_demo": ("", "Installed", ("demomod",))}):
                self.assertNotIn("demo", [w[0] for w in gamereg.worlds_of()])
                self.assertEqual(gamereg.world_key(gamereg.get("plugdemo")), "installed_demo")
                self.assertIn("cloverpit", [w[0] for w in gamereg.worlds_of()])
            jobs = preconvert.plan(index)
            self.assertEqual([(j.game, j.mod, j.name) for j in jobs],
                             [("plugdemo", "demomod", "one"), ("plugdemo", "demomod", "two")])
            row = gameprogress.build(index=index, cache_files=files)["games"]["plugdemo"]
            self.assertEqual((row["ready"], row["total"]), (2, 3))
            self.assertTrue(preconvert.job_cached(jobs[0], files))
            self.assertFalse(preconvert.job_cached(jobs[1], files))
        plugins.reset()
        plugins.load_all(dirs=[])
        self.assertNotIn("plugdemo", gamereg.ids())
        self.assertNotIn("demo", [w[0] for w in gamereg.worlds_of()])
        self.assertNotIn("plugdemo", gameprogress.build(index=index, cache_files=files)["games"])
        self.assertEqual(preconvert.plan(index), [])
        with open(os.path.join(self.t, "demo", "gsvr_plugin.py"), "w") as fh:
            fh.write(code + "\n    raise RuntimeError('broken registration')\n")
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), [])
        self.assertEqual(len(plugins.SKIPPED), 1)
        self.assertNotIn("plugdemo", gamereg.ids())
        self.assertFalse(plugins.has_hook("registry.progress"))
        self.assertFalse(plugins.has_hook("registry.worlds"))
        self.assertFalse(plugins.has_hook("registry.preconvert"))

    def test_no_modules_is_inert(self):
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), [])
        self.assertEqual((plugins.games(), plugins.strings(), plugins.worlds(), plugins.converters()), ([], {}, {}, ()))
        self.assertIsNone(plugins.first("about.label"))
        self.assertEqual(plugins.apply("update.result", {"a": 1}), {"a": 1})
        self.assertEqual(plugins.mod_of("valve.x"), "valve")
        self.assertEqual(plugins.each_game("scan", None), [])
        self.assertEqual(plugins.load_all(dirs=[os.path.join(self.t, "does-not-exist")], force=True), [])

    def test_module_loads_and_registers(self):
        make_module(self.t, "demo")
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), ["demo"])
        self.assertEqual([g.MOD for g in plugins.games()], ["demo"])
        self.assertEqual(plugins.strings()["demo.hello"][1], "Hallo")
        self.assertEqual(plugins.worlds()["demo"][1], "Demo world")
        self.assertEqual(plugins.first("about.label"), "demo build")
        self.assertEqual(plugins.apply("update.result", {"a": 1}), {"a": 1, "seen": True})
        self.assertEqual(plugins.game_of("demo.sub").MOD, "demo")
        self.assertIsNone(plugins.game_of("valve"))
        self.assertEqual(plugins.mod_of("demo.sub.x"), "demo")
        self.assertEqual(plugins.settings_defaults(), {"demo_root": ""})
        self.assertEqual(plugins.converters(), ("demo_pack.py",))
        self.assertEqual(plugins.converter_dirs(), (os.path.join(self.t, "demo", "tools"),))
        self.assertEqual(plugins.menu_entries()[0][0], "demo")
        (_g, (own, idx)), = plugins.each_game("scan", None)
        self.assertTrue(own["demo"]["allowed"] and "demo" in idx)
        (_g, prog), = plugins.each_game("game_progress", None, {})
        self.assertEqual(prog["parts"], {"maps": [1, 2]})
        (_g, act), = plugins.each_game("game_control", None, "convert")
        self.assertEqual(act, "convert")

    def test_load_is_idempotent(self):
        make_module(self.t, "demo")
        plugins.load_all(dirs=[self.t], force=True)
        plugins.load_all(dirs=[self.t])
        self.assertEqual(len(plugins.games()), 1)

    def test_incompatible_or_broken_modules_are_skipped(self):
        make_module(self.t, "old", api=0)
        make_module(self.t, "boom", plugin="def register(api):\n    api.register_game(type('G', (), {'MOD': 'half'})())\n    api.add_strings({'half.k': ('a', 'b', 'c')})\n    raise RuntimeError('x')\n")
        make_module(self.t, "syntax", plugin="def register(:\n")
        make_module(self.t, "noreg", plugin="X = 1\n")
        make_module(self.t, "nomanifest", manifest=False)
        make_module(self.t, "good")
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), ["good"])
        self.assertEqual({n for n, _w in plugins.SKIPPED}, {"old", "boom", "syntax", "noreg"})
        self.assertEqual([g.MOD for g in plugins.games()], ["demo"])       # a half-registered module leaves nothing behind
        self.assertNotIn("half.k", plugins.strings())

    def test_duplicate_game_is_refused(self):
        make_module(self.t, "a")
        make_module(self.t, "b")
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), ["a"])
        self.assertEqual(plugins.SKIPPED[0][0], "b")

    def test_env_path_and_search_order(self):
        make_module(self.t, "demo")
        old = os.environ.get(plugins.ENV)
        os.environ[plugins.ENV] = self.t
        try:
            self.assertEqual(plugins.search_dirs()[0], self.t)
            self.assertEqual(plugins.load_all(force=True), ["demo"])
        finally:
            if old is None:
                os.environ.pop(plugins.ENV)
            else:
                os.environ[plugins.ENV] = old

    def test_bad_converter_name_refused(self):
        make_module(self.t, "demo", plugin="def register(api):\n    api.add_converter('../x.py')\n")
        self.assertEqual(plugins.load_all(dirs=[self.t], force=True), [])
        self.assertTrue(plugins.SKIPPED)

    def test_failing_game_method_does_not_stop_the_others(self):
        make_module(self.t, "demo", plugin="class G:\n    MOD='demo'\n    def scan(self, a): raise ValueError('x')\ndef register(api):\n    api.register_game(G())\n")
        plugins.load_all(dirs=[self.t], force=True)
        self.assertEqual(plugins.each_game("scan", None), [])


class VersionFlavor(unittest.TestCase):
    def test_flavor_suffix_compares_equal_to_the_public_version(self):
        import updater
        self.assertEqual(updater.compare_versions("0.9.67-beta.10-p", "0.9.67-beta.10"), 0)
        self.assertEqual(updater.compare_versions("0.9.68-p", "v0.9.68"), 0)
        self.assertEqual(updater.compare_versions("0.9.68-p", "0.9.67"), 1)
        self.assertEqual(updater.compare_versions("0.9.67-beta.9-p", "beta/0.9.67-beta.10"), -1)


if __name__ == "__main__":
    unittest.main()
