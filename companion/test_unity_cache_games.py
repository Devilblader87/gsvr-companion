"""Unity pack cache: the game id is part of the file name (two games share scene names like level2), and a replaced pack is kept for a grace time
(a world that fetched the old main pack may still be downloading its parts).
Run: cd companion && python3 -m unittest test_unity_cache_games"""
import os, shutil, struct, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import unitygame as ug  # noqa: E402

A, B, C = "a" * 16, "b" * 16, "c" * 16


def touch(path, ver=3, age=0):
    with open(path, "wb") as fh:
        fh.write(struct.pack("<4s7i", ug.MAGIC, ver, 1, 1, ug.HEADER, 0, 0, 0) + b"x" * 64)
    if age:
        t = time.time() - age
        os.utime(path, (t, t))


class Games(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ugcg")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, n):
        return os.path.join(self.d, n)

    def test_stale_lookup_never_crosses_games(self):
        touch(self.p("unity-lethal-level2-%s.gup" % A))
        self.assertEqual(ug.stale_keys(self.d, "level2", C, "unity-cloverpit"), set())
        self.assertEqual(ug.stale_keys(self.d, "level2", C, "unity-lethal"), {A})
        self.assertIsNone(ug._find_stale(self.d, "level2", C, lambda *_a: None, "unity-cloverpit"))

    def test_cleanup_of_one_game_keeps_the_other(self):
        for g in ("lethal", "cloverpit"):
            touch(self.p("unity-%s-level2-%s.gup" % (g, A)), age=99999)
            touch(self.p("unity-%s-level2-%s.audio.gup" % (g, A)), age=99999)
        ug.cleanup_stale(self.d, "level2", B, lambda *_a: None, "unity-lethal")
        self.assertEqual(sorted(os.listdir(self.d)), sorted(["unity-cloverpit-level2-%s.gup" % A, "unity-cloverpit-level2-%s.audio.gup" % A]))

    def test_replaced_pack_is_kept_while_in_use_and_removed_later(self):
        touch(self.p("unity2-lethal-level3-%s.gup" % A), 4, age=10)               # served 10 s ago
        touch(self.p("unity2-lethal-level3-%s.tex-0.gup" % A), 4, age=10)
        self.assertEqual(ug.cleanup_stale(self.d, "level3", B, lambda *_a: None, "unity2-lethal"), 0)
        self.assertEqual(len(os.listdir(self.d)), 2)
        self.assertGreater(ug.cleanup_stale(self.d, "level3", B, lambda *_a: None, "unity2-lethal", now=time.time() + ug.STALE_GRACE_S + 5), 0)
        self.assertEqual(os.listdir(self.d), [])

    def test_a_part_touched_recently_keeps_the_whole_key(self):
        touch(self.p("unity-lethal-level3-%s.gup" % A), age=99999)
        touch(self.p("unity-lethal-level3-%s.tex-0.gup" % A), age=5)               # a part is still being served
        self.assertEqual(ug.cleanup_stale(self.d, "level3", B, lambda *_a: None, "unity-lethal"), 0)
        self.assertEqual(len(os.listdir(self.d)), 2)

    def test_legacy_packs_without_game_are_not_served_and_get_removed(self):
        touch(self.p("unity-level2-%s.gup" % A), age=99999)
        touch(self.p("unity2-level2-%s.gup" % A, ), 4, age=10)                    # still in use: stays for now
        self.assertIsNone(ug._find_stale(self.d, "level2", C, lambda *_a: None, "unity-lethal"))
        ug.migrate_legacy_nogame(self.d, lambda *_a: None)
        self.assertEqual(os.listdir(self.d), ["unity2-level2-%s.gup" % A])
        ug.migrate_legacy_nogame(self.d, lambda *_a: None, now=time.time() + ug.STALE_GRACE_S + 5)
        self.assertEqual(os.listdir(self.d), [])

    def test_new_names_are_not_legacy(self):
        touch(self.p("unity-lethal-level2-%s.gup" % A), age=99999)
        ug.migrate_legacy_nogame(self.d, lambda *_a: None)
        self.assertEqual(len(os.listdir(self.d)), 1)


if __name__ == "__main__":
    unittest.main()
