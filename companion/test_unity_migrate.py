"""A pack with header 4 (DXT = pack format v2) under the v1 prefix `unity-` (beta.12.dev1 wrote them before the fmt negotiation) is a v2 pack: it moves to
`unity2-` and a fmt-less (v1) request is never served it as 'the older pack' (field log 2026-12-05 02:27).
Run: cd companion && python3 -m unittest test_unity_migrate"""
import os, json, shutil, struct, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import unitygame as ug  # noqa: E402

K = "0123456789abcdef"


def fake(path, ver):
    with open(path, "wb") as fh:
        fh.write(struct.pack("<4s7i", ug.MAGIC, ver, 1, 1, ug.HEADER, 0, 0, 0) + b"x" * 64)


class Migrate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ugmig")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, n):
        return os.path.join(self.d, n)

    def pack(self, name, game=None, prof=None, ver=None, extra=()):
        secs = []
        if game is not None:
            secs.append(("INDX", json.dumps({"game": game, "scene": "level3"}).encode("utf-8"), 1))
        if prof is not None:
            secs.append(("PROF", json.dumps({"game": prof}).encode("utf-8"), 1))
        secs.extend(extra)
        old = getattr(ug._PACKVER, "v", ug.PACK_WRITE_REV)
        try:
            if ver is not None:
                ug._PACKVER.v = ver
            b = ug.write_pack(secs or [("STRS", b"", 0)])
        finally:
            ug._PACKVER.v = old
        with open(self.p(name), "wb") as fh:
            fh.write(b)

    def test_v4_under_the_v1_prefix_moves_with_its_parts(self):
        fake(os.path.join(self.d, "unity-level2-%s.gup" % K), 4)
        fake(os.path.join(self.d, "unity-level2-%s.audio.gup" % K), 3)         # a part of a v2 main follows it whatever its own header says
        fake(os.path.join(self.d, "unity-level3-%s.gup" % K), 3)               # a real v1 pack stays
        n = ug.migrate_v2_prefix(self.d, lambda *_a: None)
        self.assertEqual(n, 1)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(["unity2-level2-%s.gup" % K, "unity2-level2-%s.audio.gup" % K, "unity-level3-%s.gup" % K]))

    def test_v1_request_is_never_served_a_v2_pack(self):
        fake(os.path.join(self.d, "unity-level2-%s.gup" % K), 4)               # still under the old prefix (no migration yet)
        self.assertIsNone(ug._find_stale(self.d, "level2", "unity-level2-" + "f" * 16, lambda *_a: None, "unity"))

    def test_duplicate_is_dropped_not_overwritten(self):
        fake(os.path.join(self.d, "unity-level2-%s.gup" % K), 4)
        fake(os.path.join(self.d, "unity2-level2-%s.gup" % K), 4)
        ug.migrate_v2_prefix(self.d, lambda *_a: None)
        self.assertEqual(os.listdir(self.d), ["unity2-level2-%s.gup" % K])

    # ── beta.15 lesson: only the cache NAME scheme changed -> rename the old packs, never delete + rebuild 10 minutes ──
    def test_pack_with_the_game_in_indx_is_renamed_with_its_parts(self):
        self.pack("unity-level3-%s.gup" % K, game="lethal")
        self.pack("unity-level3-%s.tex-0.gup" % K, game="lethal")
        r = ug.migrate_game_names(self.d, lambda *_a: None)
        self.assertEqual(r["renamed"], 1)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(["unity-lethal-level3-%s.gup" % K, "unity-lethal-level3-%s.tex-0.gup" % K]))
        self.assertEqual(ug.pack_game(self.p("unity-lethal-level3-%s.gup" % K)), "lethal")

    def test_any_game_pack_gets_the_real_game_id(self):
        self.pack("unity-any-level0-%s.gup" % K, game="cloverpit")
        self.pack("unity-any-level0-%s.audio.gup" % K, game="cloverpit")
        ug.migrate_game_names(self.d, lambda *_a: None)
        self.assertTrue(os.path.isfile(self.p("unity-cloverpit-level0-%s.gup" % K)))
        self.assertTrue(os.path.isfile(self.p("unity-cloverpit-level0-%s.audio.gup" % K)))

    def test_game_from_the_profile_or_the_sidecar_json(self):
        self.pack("unity2-level3-%s.gup" % K, prof="cloverpit")
        self.pack("unity-level2-%s.gup" % K)
        with open(self.p("unity-level2-%s.json" % K), "w", encoding="utf-8") as fh:
            json.dump({"game": "cloverpit"}, fh)
        ug.migrate_game_names(self.d, lambda *_a: None)
        self.assertTrue(os.path.isfile(self.p("unity2-cloverpit-level3-%s.gup" % K)))     # already v2: the [2] prefix stays
        self.assertTrue(os.path.isfile(self.p("unity-cloverpit-level2-%s.gup" % K)))

    def test_v4_pack_gets_the_unity2_prefix(self):
        self.pack("unity-level3-%s.gup" % K, game="lethal", ver=ug.PACK_REV_DXT)
        ug.migrate_game_names(self.d, lambda *_a: None)
        self.assertEqual(sorted(os.listdir(self.d)), ["unity2-lethal-level3-%s.gup" % K])

    def test_unknown_game_is_kept_30_min_then_deleted(self):
        self.pack("unity-level3-%s.gup" % K)
        self.pack("unity-level3-%s.tex-0.gup" % K)
        t0 = time.time()
        r = ug.migrate_game_names(self.d, lambda *_a: None, now=t0)
        self.assertEqual((r["renamed"], r["kept"], r["removed"]), (0, 1, 0))
        self.assertEqual(len(os.listdir(self.d)), 3)                          # 2 packs + the marker
        r = ug.migrate_game_names(self.d, lambda *_a: None, now=t0 + ug.MIGRATE_KEEP_S - 5)
        self.assertEqual(r["removed"], 0)                                     # still inside the 30 min window
        r = ug.migrate_game_names(self.d, lambda *_a: None, now=t0 + ug.MIGRATE_KEEP_S + 1)
        self.assertEqual(r["removed"], 1)
        self.assertEqual(os.listdir(self.d), [])                              # main + part gone

    def test_already_named_packs_are_never_touched(self):
        self.pack("unity-lethal-level3-%s.gup" % K, game="lethal")
        self.pack("unity2-cloverpit-level3-%s.gup" % K, prof="cloverpit")
        before = sorted(os.listdir(self.d))
        r = ug.migrate_game_names(self.d, lambda *_a: None, now=time.time() + 10 * ug.MIGRATE_KEEP_S)
        self.assertEqual((r["renamed"], r["removed"]), (0, 0))
        self.assertEqual(sorted(os.listdir(self.d)), before)


if __name__ == "__main__":
    unittest.main()
