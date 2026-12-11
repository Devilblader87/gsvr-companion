"""Cross-level leaf cache of unitygame (beta.26): DXT chains keyed by content + encoder identity; hit == encoder output, corrupt = miss, LRU trim."""
import os, random, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug
import unitytex


def tex(seed, w=64, h=64, mips=3):
    rnd = random.Random(seed)
    data, ww, hh = bytearray(), w, h
    for _ in range(mips):
        data += bytes(rnd.randrange(256) for _k in range(ww * hh * 4))
        ww, hh = max(1, ww // 2), max(1, hh // 2)
    return dict(w=w, h=h, mips=mips, flags=0, data=bytes(data))


class LeafCache(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = dict(ug._LEAF)
        ug._LEAF.update(dir=os.path.join(self.d, "unity-leaf"), trimmed=set(), hits=0, misses=0)
        os.environ.pop("GSVR_UNITY_LEAF", None)

    def tearDown(self):
        ug._LEAF.update(self.old)
        os.environ.pop("GSVR_UNITY_LEAF", None)
        shutil.rmtree(self.d, ignore_errors=True)

    def test_hit_equals_encoder(self):
        fmt = unitytex.choose_format(64, 64, False, False, False)
        self.assertNotEqual(fmt, 0)
        ref = unitytex.encode_chain(tex(1)["data"], 64, 64, 3, fmt)
        a = ug.compress_texture(tex(1))
        self.assertEqual((ug._LEAF["hits"], ug._LEAF["misses"]), (0, 1))
        b = ug.compress_texture(tex(1))
        self.assertEqual(ug._LEAF["hits"], 1)
        self.assertEqual(a["data"], ref)
        self.assertEqual(b["data"], ref)
        self.assertEqual((a["fmt"], b["fmt"]), (fmt, fmt))

    def test_different_content_misses(self):
        ug.compress_texture(tex(1))
        ug.compress_texture(tex(2))
        self.assertEqual(ug._LEAF["hits"], 0)
        self.assertEqual(len(os.listdir(ug._LEAF["dir"])), 2)

    def test_corrupt_file_is_a_miss_and_heals(self):
        ug.compress_texture(tex(1))
        f = os.path.join(ug._LEAF["dir"], os.listdir(ug._LEAF["dir"])[0])
        raw = bytearray(open(f, "rb").read())
        raw[-1] ^= 0xFF
        open(f, "wb").write(bytes(raw))
        r = ug.compress_texture(tex(1))
        self.assertEqual(ug._LEAF["hits"], 0)
        self.assertEqual(r["data"], unitytex.encode_chain(tex(1)["data"], 64, 64, 3, r["fmt"]))
        ug.compress_texture(tex(1))
        self.assertEqual(ug._LEAF["hits"], 1)

    def test_disabled(self):
        os.environ["GSVR_UNITY_LEAF"] = "0"
        ug.compress_texture(tex(1))
        self.assertFalse(os.path.isdir(ug._LEAF["dir"]))
        ug._LEAF["dir"] = ""
        os.environ.pop("GSVR_UNITY_LEAF")
        ug.compress_texture(tex(1))

    def test_trim_lru(self):
        for i in range(4):
            ug.compress_texture(tex(i))
        names = sorted(os.listdir(ug._LEAF["dir"]))
        for i, n in enumerate(names):
            os.utime(os.path.join(ug._LEAF["dir"], n), (1000 + i, 1000 + i))
        size = sum(os.path.getsize(os.path.join(ug._LEAF["dir"], n)) for n in names)
        freed = ug.leaf_trim(ug._LEAF["dir"], max_bytes=size - 1, force=True)
        self.assertGreater(freed, 0)
        left = sorted(os.listdir(ug._LEAF["dir"]))
        self.assertNotIn(names[0], left)
        self.assertIn(names[-1], left)

    def test_cache_prune_ignores_leaf_folder(self):
        import cacheprune
        ug.compress_texture(tex(1))
        self.assertEqual(cacheprune.scan(self.d), [])


if __name__ == "__main__":
    unittest.main()
