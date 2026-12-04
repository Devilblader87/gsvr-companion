"""comp-scheduler: per-game cache keys (gamekeys.py + the builders). A companion update that changes one game's converter keeps the packs of every
other game valid: editing nfsu2_pack.py must not change the ROSE, RO, Half-Life (builder.Converter fallback key), WC3 or hologram key.

Run: cd companion && python3 -m unittest test_gamekeys      (copies tools/ to a temp dir; no game files, no network)"""
import os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, HERE)
import builder, gamekeys, nfsu2, ro_conv, rose_conv    # noqa: E402


def copy_tools(with_source=True):
    d = tempfile.mkdtemp(prefix="gk")
    for f in os.listdir(TOOLS):
        p = os.path.join(TOOLS, f)
        if os.path.isfile(p) and (f.endswith(".py") or (with_source and f.endswith("_SOURCE.txt"))):
            shutil.copy(p, d)
    return d


def fake_hl_converter(tools):
    """builder.Converter on a copy of pack.py with the real folder (no --version -> the fallback key)"""
    return builder.Converter(os.path.join(tools, "pack.py"), template="{python} -I {converter} --bsp {bsp} {out}", frozen=False)


def keys(tools):
    return {
        "hl": gamekeys.converter_key("hl", tools),
        "hl_builder": fake_hl_converter(tools)._version(),
        "war3": gamekeys.converter_key("war3", tools),
        "holo": gamekeys.converter_key("holo", tools),
        "nfsu2": gamekeys.converter_key("nfsu2", tools) + "|" + nfsu2.source_version(tools),
        "rose": gamekeys.converter_key("rose", tools),
        "ro": gamekeys.converter_key("ro", tools),
    }


def touch(d, fn):
    with open(os.path.join(d, fn), "ab") as fh:
        fh.write(b"\n# companion update\n")


class Independence(unittest.TestCase):
    def check(self, fn, changes, with_source=False):
        d = copy_tools(with_source)
        try:
            before = keys(d)
            touch(d, fn)
            after = keys(d)
            for k in before:
                if k in changes:
                    self.assertNotEqual(before[k], after[k], "%s should change with %s" % (k, fn))
                else:
                    self.assertEqual(before[k], after[k], "%s must NOT change with %s" % (k, fn))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_nfsu2_pack_does_not_invalidate_other_games(self):
        self.check("nfsu2_pack.py", {"nfsu2"})

    def test_nfsu2_pack_with_source_file_present(self):
        """the shipped layout (nfsu2_SOURCE.txt next to the converters): the SOURCE file is the NFS key, the closure key still tracks the edit"""
        d = copy_tools(True)
        try:
            b = keys(d)
            touch(d, "nfsu2_pack.py")
            a = keys(d)
            for k in ("hl", "hl_builder", "war3", "holo", "rose", "ro"):
                self.assertEqual(b[k], a[k], k)
            self.assertNotEqual(b["nfsu2"], a["nfsu2"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_hl_pack_only_changes_hl(self):
        self.check("pack.py", {"hl", "hl_builder"})

    def test_w3_converter_only_changes_war3(self):
        self.check("w3pack.py", {"war3"})

    def test_unrelated_tool_changes_nothing(self):
        d = copy_tools(False)
        try:
            with open(os.path.join(d, "unrelated_tool.py"), "w") as fh:
                fh.write("x = 1\n")
            b = keys(d)
            touch(d, "unrelated_tool.py")
            self.assertEqual(b, keys(d))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_rose_and_ro_keys_do_not_depend_on_tools_at_all(self):
        a, b = copy_tools(), tempfile.mkdtemp(prefix="gk")
        try:
            self.assertEqual(gamekeys.converter_key("rose", a), gamekeys.converter_key("rose", b))
            self.assertEqual(gamekeys.converter_key("ro", a), gamekeys.converter_key("ro", b))
            self.assertIn(rose_conv.VERSION, gamekeys.converter_key("rose", a))
            self.assertIn(ro_conv.VERSION, gamekeys.converter_key("ro", a))
        finally:
            shutil.rmtree(a, ignore_errors=True)
            shutil.rmtree(b, ignore_errors=True)


class Closure(unittest.TestCase):
    def test_closures_do_not_leak_across_games(self):
        cl = {g: set(gamekeys.closure(TOOLS, e)) for g, (e, _f) in gamekeys.GAMES.items()}
        self.assertIn("nfsu2_pack.py", cl["nfsu2"])
        for g in ("hl", "war3", "holo"):
            self.assertNotIn("nfsu2_pack.py", cl[g], g)
        self.assertNotIn("pack.py", cl["nfsu2"])

    def test_lazy_imports_inside_functions_count(self):
        d = tempfile.mkdtemp(prefix="gk")
        try:
            with open(os.path.join(d, "main.py"), "w") as fh:
                fh.write("import os\ndef f():\n    import lazy\n    from other import x\n")
            for n in ("lazy.py", "other.py", "unused.py"):
                with open(os.path.join(d, n), "w") as fh:
                    fh.write("y = 1\n")
            self.assertEqual(gamekeys.closure(d, "main.py"), ["lazy.py", "main.py", "other.py"])
            self.assertEqual(gamekeys.closure(d, "missing.py"), [])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_format_version_is_part_of_the_key(self):
        k = gamekeys.converter_key("hl", TOOLS)
        self.assertTrue(k.endswith("-f%d" % gamekeys.GAMES["hl"][1]), k)


if __name__ == "__main__":
    unittest.main()
