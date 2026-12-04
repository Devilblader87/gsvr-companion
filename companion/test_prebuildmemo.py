"""Pre-build failure memory (companion/prebuildmemo.py): persisted per converter version, one retry after an update.

Run: python3 -I companion/test_prebuildmemo.py
Synthetic temp dirs only (no game files, no network).
"""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prebuildmemo                                    # noqa: E402


class Memo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="gsvr-memo-")
        self.logs = []

    def tearDown(self):
        prebuildmemo._MEMOS.clear()
        shutil.rmtree(self.d, ignore_errors=True)

    def log(self, *a):
        self.logs.append(" ".join(str(x) for x in a))

    def test_persist_same_version(self):
        """a failure is remembered across instances of the same converter version (the field log: 10 min every cycle)."""
        m = prebuildmemo.FailureMemo(self.d, "v-one", log=self.log)
        self.assertFalse(m.failed("nfsu2.track.a4023"))
        self.assertTrue(m.record("nfsu2.track.a4023", "nfsu2 converter timeout after 600s"))
        self.assertFalse(m.record("nfsu2.track.a4023", "again"))          # not "first" any more
        self.assertTrue(m.failed("nfsu2.track.a4023"))
        m2 = prebuildmemo.FailureMemo(self.d, "v-one", log=self.log)        # new companion session
        self.assertTrue(m2.failed("nfsu2.track.a4023"))
        self.assertIn("again", m2.error("nfsu2.track.a4023"))
        with open(os.path.join(self.d, prebuildmemo.FILENAME), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual(d["version"], "v-one")
        self.assertIn("nfsu2.track.a4023", d["failed"])

    def test_converter_update_retries_once(self):
        """a new converter version ignores the old failures (one retry) and re-records a new failure under its version."""
        m = prebuildmemo.FailureMemo(self.d, "v-one", log=self.log)
        m.record("nfsu2.tile.a17", "timeout")
        m.record("nfsu2.tile.a18", "timeout")
        n = prebuildmemo.FailureMemo(self.d, "v-two", log=self.log)
        self.assertFalse(n.failed("nfsu2.tile.a17"))
        self.assertEqual(n.failed("nfsu2.tile.a18"), False)
        self.assertEqual(len(self.logs), 1)                              # "converter changed" once, not twice
        self.assertIn("v-one -> v-two", self.logs[0])
        self.assertTrue(n.record("nfsu2.tile.a17", "timeout again"))
        self.assertTrue(n.failed("nfsu2.tile.a17"))
        with open(os.path.join(self.d, prebuildmemo.FILENAME), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual(d["version"], "v-two")
        self.assertEqual(list(d["failed"]), ["nfsu2.tile.a17"])          # a18 succeeded once -> not in the new memo
        # same version later: a17 stays failed, no "converter changed" line
        self.assertTrue(prebuildmemo.FailureMemo(self.d, "v-two", log=self.log).failed("nfsu2.tile.a17"))

    def test_clear_and_corrupt_file(self):
        """a live build can clear an entry; a corrupt / unreadable memo is ignored (in-memory still works)."""
        m = prebuildmemo.FailureMemo(self.d, "v-one", log=self.log)
        m.record("nfsu2.track.a4084", "zfix budget")
        self.assertTrue(m.clear("nfsu2.track.a4084"))
        self.assertFalse(m.clear("nfsu2.track.a4084"))
        with open(os.path.join(self.d, prebuildmemo.FILENAME), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        c = prebuildmemo.FailureMemo(self.d, "v-one", log=self.log)
        self.assertEqual(len(c), 0)
        self.assertTrue(any("ignored" in x for x in self.logs))
        self.assertTrue(c.record("nfsu2.track.a4104", "timeout"))
        with open(os.path.join(self.d, prebuildmemo.FILENAME), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["version"], "v-one")

    def test_memo_for_version_change_in_session(self):
        """memo_for gives one memo per (cache dir, version): the same version reuses it, an update starts a clean one."""
        m = prebuildmemo.memo_for(self.d, "v-one", log=self.log)
        m.record("nfsu2.tile.a0", "timeout")
        self.assertIs(prebuildmemo.memo_for(self.d, "v-one", log=self.log), m)
        n = prebuildmemo.memo_for(self.d, "v-two", log=self.log)
        self.assertIsNot(n, m)
        self.assertFalse(n.failed("nfsu2.tile.a0"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
