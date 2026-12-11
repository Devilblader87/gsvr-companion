"""Converter equivalence (companion/convequiv.py + tools/converter_equiv.py): a byte-identical converter update keeps the cache.

Run: python3 -I companion/test_convequiv.py
  * canonical(): chains, cycles, unknown versions, the off switch, a broken table
  * builder.Converter end to end with a fake converter: an EQUIVALENT new version serves the pack the old version built (the
    converter does not run), a NON-equivalent one rebuilds; without the table the old behaviour (rebuild) is unchanged
  * nfsu2 / ut2004 / gtavc builders apply the same mapping (incl. the per-kind gtavc versions)
  * the shipped table: well formed, every row has a proof, and the Half-Life converter of THIS tree maps to the beta.23 version
    (0.9.67-beta.24's navigation speed-up 881592e93 is byte-identical: players coming from beta.23 keep their packs)
  * tools/converter_equiv.py prove: identical trees give rows only for changed sources; a tree whose output differs gives exit 1
No game data.
"""
import os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import builder, convequiv, gtavc, nfsu2, ut2004     # noqa: E402

FAKE = '''import sys
VARIANT = %r
a = sys.argv
bsp, out = a[a.index("--bsp") + 1], a[a.index("--bsp") + 2]
open(out, "wb").write(b"GSV1" + open(bsp, "rb").read() + %r)
open(out + ".ran", "a").write("x")
'''


def fake_tools(root, variant, payload=b"same"):
    d = os.path.join(root, "tools-" + variant)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "pack.py"), "w") as fh:
        fh.write(FAKE % (variant, payload))
    return d


def rd(path, mode="rb"):
    with open(path, mode) as fh:
        return fh.read()


def conv(tools):
    return builder.Converter(os.path.join(tools, "pack.py"), template="{python} -I {converter} --bsp {bsp} {out}", frozen=False)


class Canonical(unittest.TestCase):
    def test_rules(self):
        t = {"pack.py": {"s-c": "s-b", "s-b": "s-a"}, "x.py": {"v-1": "v-2", "v-2": "v-1"}}
        self.assertEqual(convequiv.canonical("pack.py", "s-c", t), "s-a")
        self.assertEqual(convequiv.canonical("/some/where/pack.py", "s-b", t), "s-a")
        self.assertEqual(convequiv.canonical("pack.py", "s-zz", t), "s-zz")
        self.assertEqual(convequiv.canonical("other.py", "s-c", t), "s-c")
        self.assertIn(convequiv.canonical("x.py", "v-1", t), ("v-1", "v-2"))        # a cycle ends, never hangs
        self.assertTrue(convequiv.problems(t))
        self.assertEqual(convequiv.problems({"pack.py": {"s-c": "s-a"}}), [])
        self.assertEqual(convequiv.canonical("pack.py", "s-c", {"pack.py": {"s-c": 7}}), "s-c")
        self.assertEqual(convequiv.canonical("pack.py", "", t), "")
        os.environ[convequiv.ENV_OFF] = "1"
        try:
            self.assertEqual(convequiv.canonical("pack.py", "s-c", t), "s-c")
        finally:
            del os.environ[convequiv.ENV_OFF]


class CacheReuse(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="convequiv")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old_table = convequiv.TABLE
        self.addCleanup(setattr, convequiv, "TABLE", self.old_table)
        self.cache = os.path.join(self.tmp, "cache")
        self.bsp = os.path.join(self.tmp, "m.bsp")
        with open(self.bsp, "wb") as fh:
            fh.write(b"map bytes")

    def build(self, c):
        return c.build(self.cache, "valve", "m", self.bsp, self.tmp, self.tmp, log=lambda m: None)

    def runs(self):
        return sum(len(rd(os.path.join(self.cache, f), "r")) for f in os.listdir(self.cache) if f.endswith(".ran")) if os.path.isdir(self.cache) else 0

    def test_equivalent_reuses_and_other_rebuilds(self):
        convequiv.TABLE = {}
        a, b, c = (conv(fake_tools(self.tmp, v, p)) for v, p in (("a", b"same"), ("b", b"same"), ("c", b"different")))
        self.assertEqual(len({a.raw_version, b.raw_version, c.raw_version}), 3)
        self.assertEqual(a.version, a.raw_version)
        r1 = self.build(a)
        self.assertFalse(r1["cached"])
        packs = lambda: sorted(f for f in os.listdir(self.cache) if f.endswith(".bin"))      # noqa: E731
        self.assertEqual(len(packs()), 1)
        # without a row: the faster-but-identical converter b rebuilds under a new key (the behaviour until now)
        r2 = self.build(b)
        self.assertFalse(r2["cached"])
        self.assertNotEqual(r1["key"], r2["key"])
        os.remove(r2["path"])
        # with the proven row b -> a: same key, same file, the converter is not started
        convequiv.TABLE = {"pack.py": {b.raw_version: a.raw_version}}
        b2 = conv(fake_tools(self.tmp, "b"))
        self.assertEqual(b2.raw_version, b.raw_version)
        self.assertEqual(b2.version, a.version)
        n = self.runs()
        r3 = self.build(b2)
        self.assertTrue(r3["cached"])
        self.assertEqual((r3["key"], r3["path"]), (r1["key"], r1["path"]))
        self.assertEqual(self.runs(), n)
        self.assertEqual(rd(r3["path"]), b"GSV1map bytessame")
        # c is not in the table: it builds its own pack
        c2 = conv(fake_tools(self.tmp, "c", b"different"))
        r4 = self.build(c2)
        self.assertFalse(r4["cached"])
        self.assertNotEqual(r4["key"], r1["key"])
        self.assertEqual(rd(r4["path"]), b"GSV1map bytesdifferent")
        self.assertEqual(len(packs()), 2)
        # a fresh pack built by the mapped converter lands under the canonical key too
        os.remove(r1["path"])
        r5 = self.build(b2)
        self.assertFalse(r5["cached"])
        self.assertEqual(r5["key"], r1["key"])

    def test_pack_of_an_equivalent_version_is_adopted(self):
        # the user ran build b (identical output, released before its row existed): its packs carry b's own key. A later build d that maps
        # to a must take b's file over instead of converting again; a non-equivalent pack (c) is left alone.
        convequiv.TABLE = {}
        a, b, c, d = (conv(fake_tools(self.tmp, v, p)) for v, p in (("a", b"same"), ("b", b"same"), ("c", b"different"), ("d", b"same")))
        rb, rc = self.build(b), self.build(c)
        convequiv.TABLE = {"pack.py": {b.raw_version: a.raw_version, d.raw_version: a.raw_version}}
        self.assertEqual(sorted(convequiv.aliases("pack.py", a.raw_version)), sorted([b.raw_version, d.raw_version]))
        d2 = conv(fake_tools(self.tmp, "d"))
        n = self.runs()
        r = self.build(d2)
        self.assertTrue(r["cached"])
        self.assertEqual(self.runs(), n)
        self.assertEqual(os.path.basename(r["path"]), "valve-m-%s-%s.bin" % (r["key"].split("-")[2], a.raw_version))
        self.assertFalse(os.path.exists(rb["path"]))
        self.assertTrue(os.path.exists(rc["path"]))
        self.assertEqual(rd(r["path"]), b"GSV1map bytessame")
        os.environ[convequiv.ENV_OFF] = "1"
        try:
            self.assertEqual(convequiv.aliases("pack.py", a.raw_version), [])
        finally:
            del os.environ[convequiv.ENV_OFF]

    def test_other_games_apply_the_mapping(self):
        convequiv.TABLE = {}
        n0, u0, g0 = nfsu2.PackBuilder(frozen=False), ut2004.PackBuilder(frozen=False), gtavc.PackBuilder(frozen=False)
        k0 = g0.kind_version("tile")
        strip = lambda v: v.split("-z")[0]                     # noqa: E731 - nfsu2 appends the z-fix pass version after the mapping
        self.assertEqual(strip(n0.version), n0.raw_version)
        convequiv.TABLE = {"nfsu2_pack.py": {n0.raw_version: "v-000000000001"}, "ut2004_pack.py": {u0.raw_version: "v-000000000002"},
                           "gtavc_pack.py": {g0.raw_version: "v-000000000003", k0: "k-000000000004"}}
        n1, u1, g1 = nfsu2.PackBuilder(frozen=False), ut2004.PackBuilder(frozen=False), gtavc.PackBuilder(frozen=False)
        self.assertEqual(strip(n1.version), "v-000000000001")
        self.assertEqual(n1.version[len("v-000000000001"):], n0.version[len(n0.raw_version):])       # the z-fix suffix is untouched
        self.assertEqual(u1.version, "v-000000000002")
        self.assertEqual(g1.version, "v-000000000003")
        self.assertEqual(g1.kind_version("tile"), "k-000000000004")
        self.assertEqual(g1.kind_version("car"), g0.kind_version("car"))


class ShippedTable(unittest.TestCase):
    def test_well_formed_and_proven(self):
        import convequiv_table
        self.assertEqual(convequiv.problems(convequiv_table.TABLE), [])
        proven = {(p["converter"], k) for p in convequiv_table.PROOF for k in p["rows"]}
        for cv, rows in convequiv_table.TABLE.items():
            for k in rows:
                self.assertIn((cv, k), proven, "row without a proof")
        for p in convequiv_table.PROOF:
            self.assertTrue(p["corpus"] and all(len(c["sha256"]) == 64 for c in p["corpus"]))

    def test_this_tree_keeps_the_beta23_half_life_packs(self):
        # 0.9.67-beta.23 (9583b3ee8) computed these two versions for tools/pack.py (source run / frozen build). Everything since - the
        # navigation speed-up of beta.24 (881592e93), the parpool fix, the optional native kernel - is proven byte-identical, so this tree
        # must still map to them. If this fails you changed a module of the Half-Life converter: either the output changed on purpose
        # (then update the two values after a release note says packs rebuild) or run tools/converter_equiv.py prove ... --write.
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import converter_equiv
        vers = converter_equiv.tree_versions(REPO)["pack.py"]
        import convequiv_table
        for label, want in (("source", "s-2ace52647fa6"), ("frozen", "s-b9d79ee2e19f")):
            self.assertEqual(convequiv.canonical("pack.py", vers[label], convequiv_table.TABLE), want, "pack.py %s version %s" % (label, vers[label]))

    def test_check_tool(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(REPO, "tools", "converter_equiv.py"), "check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class ProveTool(unittest.TestCase):
    """two copies of a miniature converter tree: prove writes rows only for byte-identical outputs"""

    def tree(self, root, name, variant, payload):
        t = os.path.join(root, name)
        for sub in ("companion", "tools"):
            os.makedirs(os.path.join(t, sub))
        for f in os.listdir(HERE):                              # the companion code that computes versions (no tests, no packaging data needed)
            if f.endswith(".py") and not f.startswith("test_"):
                shutil.copyfile(os.path.join(HERE, f), os.path.join(t, "companion", f))
        with open(os.path.join(t, "companion", "convequiv_table.py"), "w") as fh:
            fh.write("TABLE = {}\nPROOF = []\n")
        with open(os.path.join(t, "tools", "pack.py"), "w") as fh:
            fh.write(FAKE % (variant, payload))
        return t

    def test_prove(self):
        tmp = tempfile.mkdtemp(prefix="convequivtool")
        self.addCleanup(shutil.rmtree, tmp, True)
        bsp = os.path.join(tmp, "m.bsp")
        with open(bsp, "wb") as fh:
            fh.write(b"map")
        old, same, diff = self.tree(tmp, "old", "a", b"same"), self.tree(tmp, "same", "b", b"same"), self.tree(tmp, "diff", "c", b"other")
        tool = [sys.executable, "-I", os.path.join(REPO, "tools", "converter_equiv.py"), "prove", "--old", old, "--build",
                sys.executable + " -I {tree}/tools/pack.py --bsp " + bsp + " {out}"]
        r = subprocess.run(tool + ["--new", diff, "--write"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("DIFF", r.stdout)
        self.assertEqual(rd(os.path.join(diff, "companion", "convequiv_table.py"), "r"), "TABLE = {}\nPROOF = []\n")
        r = subprocess.run(tool + ["--new", same, "--write"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ns = {}
        exec(rd(os.path.join(same, "companion", "convequiv_table.py"), "r"), ns)
        rows = ns["TABLE"]["pack.py"]
        self.assertEqual(len(rows), 2, rows)                    # source + frozen variant of the new version
        self.assertEqual(len(ns["PROOF"]), 1)
        self.assertEqual(ns["PROOF"][0]["rows"], rows)
        a_src = builder.Converter(os.path.join(old, "tools", "pack.py"), template="{python} -I {converter} --bsp {bsp} {out} --game-root {game_root} --mod {mod}", frozen=False)
        b_src = builder.Converter(os.path.join(same, "tools", "pack.py"), template="{python} -I {converter} --bsp {bsp} {out} --game-root {game_root} --mod {mod}", frozen=False)
        self.assertEqual(rows[b_src.raw_version], a_src.raw_version)


if __name__ == "__main__":
    unittest.main()
