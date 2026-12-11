import os, sys, tempfile, shutil, time, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cacheprune


class Prune(unittest.TestCase):
    def mk(self, d, name, age, size=10):
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(b"x" * size)
        t = time.time() - age
        os.utime(p, (t, t))

    def test_keeps_current_and_previous_only(self):
        d = tempfile.mkdtemp()
        try:
            h = "0123456789abcdef"
            for i, age in enumerate((500, 400, 300, 200, 100)):           # five converter versions of one tile, oldest first
                self.mk(d, "gtavc-tile-a1-%s-v-%012x.gsn" % (h, i + 1), age)
            self.mk(d, "gtavc-tile-a2-%s-v-%012x.gsn" % (h, 5), 100)      # another pack, one version only
            self.mk(d, "valve-c1a0-%s-s-b9d79ee2e19f-z958d00ce.bin" % h, 50)
            self.mk(d, "valve-c1a0-%s-s-aaaaaaaaaaaa-z958d00ce.bin" % h, 900)
            self.mk(d, "ut2004-dm-x-%s-v-111111111111-v1.gup" % h, 10)    # tail variant is its own pack
            self.mk(d, "ut2004-dm-x-%s-v-222222222222.gup" % h, 20)
            self.mk(d, "gtavc-tile-a3-%s-v-%012x.tmp" % (h, 1), 999)      # half built: never touched
            self.mk(d, "notes.json", 999)
            n, b = cacheprune.prune(d, log=lambda *a: None)
            left = sorted(os.listdir(d))
            self.assertEqual(n, 3)
            self.assertIn("gtavc-tile-a1-%s-v-%012x.gsn" % (h, 5), left)   # current
            self.assertIn("gtavc-tile-a1-%s-v-%012x.gsn" % (h, 4), left)   # previous
            self.assertNotIn("gtavc-tile-a1-%s-v-%012x.gsn" % (h, 3), left)
            self.assertEqual(len([x for x in left if x.startswith("valve-c1a0")]), 2)
            self.assertEqual(len([x for x in left if x.startswith("ut2004")]), 2)
            self.assertIn("notes.json", left)
            self.assertIn("gtavc-tile-a3-%s-v-%012x.tmp" % (h, 1), left)
        finally:
            shutil.rmtree(d)

    def test_never_deletes_current_version_variants(self):
        d = tempfile.mkdtemp()
        try:
            for hh in ("0000000000000001", "0000000000000002"):             # same version, two input hashes: both are "current"
                self.mk(d, "nfsu2-car-350z-%s-v-fae9d2ac4d79-z958d00ce.gsn" % hh, 10)
            self.mk(d, "nfsu2-car-350z-0000000000000003-v-bbbbbbbbbbbb-z958d00ce.gsn", 900)
            self.assertEqual(cacheprune.prune(d, log=lambda *a: None)[0], 0)  # the old one is the previous pack: kept
            self.mk(d, "nfsu2-car-350z-0000000000000004-v-cccccccccccc-z958d00ce.gsn", 800)
            self.assertEqual(cacheprune.prune(d, log=lambda *a: None)[0], 1)
            self.assertEqual(len(os.listdir(d)), 3 + 0)
        finally:
            shutil.rmtree(d)

    def test_dry_run_deletes_nothing(self):
        d = tempfile.mkdtemp()
        try:
            for i in range(3):
                self.mk(d, "gtavc-tile-a1-0123456789abcdef-v-%012x.gsn" % i, 100 - i)
            self.assertEqual(cacheprune.prune(d, apply=False, log=lambda *a: None)[0], 1)
            self.assertEqual(len(os.listdir(d)), 3)
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
