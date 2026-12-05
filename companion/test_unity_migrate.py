"""A pack with header 4 (DXT = pack format v2) under the v1 prefix `unity-` (beta.12.dev1 wrote them before the fmt negotiation) is a v2 pack: it moves to
`unity2-` and a fmt-less (v1) request is never served it as 'the older pack' (field log 2026-12-05 02:27).
Run: cd companion && python3 -m unittest test_unity_migrate"""
import os, shutil, struct, sys, tempfile, unittest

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


if __name__ == "__main__":
    unittest.main()
