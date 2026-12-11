"""Persistent type database: hit / miss on changed inputs / corrupt file ignored / atomic write / single-flight. No game needed."""
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import unitycache as C
import unitygame as U


def _nodes():
    return [dict(m_Level=0, m_Type="Player", m_Name="Base", m_ByteSize=0, m_Version=0),
            dict(m_Level=1, m_Type="int", m_Name="hp", m_ByteSize=4, m_Version=1, m_MetaFlag=0)]


class TypeDbStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dll = os.path.join(self.tmp.name, "Managed")
        os.makedirs(self.dll)
        with open(os.path.join(self.dll, "A.dll"), "wb") as f:
            f.write(b"abc")
        self.dir = os.path.join(self.tmp.name, "typetree")

    def tearDown(self):
        self.tmp.cleanup()

    def test_hit_after_flush_in_new_object(self):
        key = C.typedb_key(self.dll, "2022.3.9f1")
        db = C.TypeDb(self.dir, key)
        self.assertIsNone(db.get("A", "Player"))
        db.put("A", "Player", _nodes())
        self.assertTrue(db.flush())
        again = C.TypeDb(self.dir, key)                        # a new process / companion start
        self.assertEqual(again.get("A", "Player"), _nodes())
        self.assertEqual(again.loaded_from_disk, 1)

    def test_key_changes_with_inputs(self):
        k = C.typedb_key(self.dll, "2022.3.9f1")
        self.assertEqual(k, C.typedb_key(self.dll, "2022.3.9f1"))
        self.assertNotEqual(k, C.typedb_key(self.dll, "2022.3.10f1"))
        self.assertNotEqual(k, C.typedb_key(self.dll, "2022.3.9f1", backend="alt"))
        with open(os.path.join(self.dll, "A.dll"), "ab") as f:
            f.write(b"d")                                      # size + mtime changed
        self.assertNotEqual(k, C.typedb_key(self.dll, "2022.3.9f1"))
        with open(os.path.join(self.dll, "B.dll"), "wb") as f:
            f.write(b"x")
        k2 = C.typedb_key(self.dll, "2022.3.9f1")
        os.remove(os.path.join(self.dll, "B.dll"))
        self.assertNotEqual(k2, C.typedb_key(self.dll, "2022.3.9f1"))
        with mock.patch.object(C, "TYPEDB_FORMAT", C.TYPEDB_FORMAT + 1):
            self.assertNotEqual(k, C.typedb_key(self.dll, "2022.3.9f1"))
        self.assertEqual(C.typedb_key(os.path.join(self.tmp.name, "missing"), "x"), "")

    def test_miss_on_changed_inputs(self):
        db = C.TypeDb(self.dir, C.typedb_key(self.dll, "2022.3.9f1"))
        db.put("A", "Player", _nodes())
        db.flush()
        with open(os.path.join(self.dll, "A.dll"), "ab") as f:
            f.write(b"more")
        other = C.TypeDb(self.dir, C.typedb_key(self.dll, "2022.3.9f1"))
        self.assertIsNone(other.get("A", "Player"))

    def test_corrupt_or_foreign_file_is_ignored_and_rebuilt(self):
        key = C.typedb_key(self.dll, "2022.3.9f1")
        db = C.TypeDb(self.dir, key)
        os.makedirs(self.dir)
        good = dict(protocol="gsvr-typedb", format=C.TYPEDB_FORMAT, key=key, classes={"A\x00Player": _nodes()})
        bad_docs = [b"", b"\x00\xff garbage", b"{", b"[]", b'{"protocol":"x"}',
                    json.dumps(dict(good, key="other")).encode(), json.dumps(dict(good, format=99)).encode(),
                    json.dumps(dict(good, classes=[1])).encode(), json.dumps(dict(good, classes={"A\x00P": [1]})).encode()]
        for blob in bad_docs:
            with open(db.path, "wb") as f:
                f.write(blob)
            fresh = C.TypeDb(self.dir, key)
            self.assertIsNone(fresh.get("A", "Player"), blob[:30])      # ignored, no exception
            fresh.put("A", "Player", _nodes())
            self.assertTrue(fresh.flush())                              # rebuilt over the bad file
            self.assertEqual(C.TypeDb(self.dir, key).get("A", "Player"), _nodes())
        with open(db.path, "wb") as f:
            f.write(json.dumps(good).encode())
        self.assertEqual(C.TypeDb(self.dir, key).get("A", "Player"), _nodes())

    def test_atomic_write_keeps_old_file_when_replace_fails_and_leaves_no_tmp(self):
        key = C.typedb_key(self.dll, "2022.3.9f1")
        db = C.TypeDb(self.dir, key)
        db.put("A", "One", _nodes())
        db.flush()
        before = open(db.path, "rb").read()
        db.put("A", "Two", _nodes())
        with mock.patch.object(C.os, "replace", side_effect=OSError("disk full")):
            self.assertFalse(db.flush())
        self.assertEqual(open(db.path, "rb").read(), before)            # the old file is intact (never half written)
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [])
        self.assertTrue(db.flush())                                     # the pending class is still there and is written next time
        self.assertIsNotNone(C.TypeDb(self.dir, key).get("A", "Two"))

    def test_flush_merges_with_a_file_written_by_another_process(self):
        key = C.typedb_key(self.dll, "2022.3.9f1")
        a, b = C.TypeDb(self.dir, key), C.TypeDb(self.dir, key)
        a.put("A", "FromA", _nodes())
        b.put("A", "FromB", _nodes())
        a.flush()
        b.flush()
        both = C.TypeDb(self.dir, key)
        self.assertIsNotNone(both.get("A", "FromA"))
        self.assertIsNotNone(both.get("A", "FromB"))

    def test_without_directory_memory_only(self):
        old = C._disk_dir[0]
        try:
            C.set_typedb_dir("")
            db = C.typedb_for("memonly")
            db.put("A", "P", _nodes())
            self.assertFalse(db.flush())                                # nothing written anywhere
            self.assertIs(C.typedb_for("memonly"), db)                  # shared by every level of the process
            self.assertEqual(db.get("A", "P"), _nodes())
            self.assertIsNone(C.typedb_for(""))
        finally:
            C._disk_dir[0] = old
            C._dbs.clear()

    def test_flat_nodes_roundtrip_with_native_nodes(self):
        try:
            from UnityPy.helpers.TypeTreeNode import TypeTreeNode
        except ImportError:
            self.skipTest("UnityPy not installed")
        tree = TypeTreeNode.from_list(_nodes())
        flat = C.flat_nodes(tree)
        json.dumps(flat)
        import copy
        copy.deepcopy(flat)
        self.assertEqual(C.flat_nodes(TypeTreeNode.from_list(flat)), flat)
        self.assertEqual(TypeTreeNode.from_list(flat).dump_structure(), tree.dump_structure())


class SingleFlight(unittest.TestCase):
    def setUp(self):
        C._nodes.clear()

    def test_two_threads_generate_once(self):
        calls, gate = [], threading.Event()

        def load():
            calls.append(1)
            gate.wait(5)
            return [{"x": 1}]
        results = []
        key = ("fp", "2022", "A", "Player")
        ts = [threading.Thread(target=lambda: results.append(C.parsed_nodes_single_flight(key, load))) for _ in range(2)]
        ts[0].start()
        time.sleep(0.1)
        ts[1].start()
        time.sleep(0.2)
        gate.set()
        for t in ts:
            t.join(10)
            self.assertFalse(t.is_alive())
        self.assertEqual(len(calls), 1)
        self.assertEqual(results, [[{"x": 1}], [{"x": 1}]])

    def test_owner_failure_does_not_deadlock_the_waiter(self):
        gate, n = threading.Event(), []

        def load():
            n.append(1)
            if len(n) == 1:
                gate.wait(5)
                raise RuntimeError("boom")
            return ["ok"]
        key = ("fp", "2022", "A", "Fail")
        out = []

        def second():
            out.append(C.parsed_nodes_single_flight(key, load))
        t1 = threading.Thread(target=lambda: self.assertRaises(RuntimeError, C.parsed_nodes_single_flight, key, load))
        t1.start()
        time.sleep(0.1)
        t2 = threading.Thread(target=second)
        t2.start()
        time.sleep(0.2)
        gate.set()
        t1.join(10)
        t2.join(10)
        self.assertFalse(t2.is_alive())
        self.assertEqual(out, [["ok"]])

    def test_waiter_gives_up_when_the_owner_is_stuck(self):
        gate = threading.Event()
        key = ("fp", "2022", "A", "Stuck")
        t = threading.Thread(target=lambda: C.parsed_nodes_single_flight(key, lambda: (gate.wait(5), ["slow"])[1]))
        t.start()
        time.sleep(0.1)
        t0 = time.monotonic()
        self.assertEqual(C.parsed_nodes_single_flight(key, lambda: ["mine"], wait_s=0.5), ["mine"])
        self.assertLess(time.monotonic() - t0, 3)
        gate.set()
        t.join(10)


class GeneratorFacade(unittest.TestCase):
    """_TypeTreeGen over a fake native generator: the second generator (= next level / next process) never calls it."""

    def test_second_generator_reads_the_disk_database(self):
        try:
            from UnityPy.helpers.TypeTreeNode import TypeTreeNode
        except ImportError:
            self.skipTest("UnityPy not installed")
        with tempfile.TemporaryDirectory() as tmp:
            dll = os.path.join(tmp, "Managed")
            os.makedirs(dll)
            with open(os.path.join(dll, "Game.dll"), "wb") as f:
                f.write(b"asm")
            calls = []

            class Native:
                def get_nodes_up(self, asm, full):
                    calls.append((asm, full))
                    return TypeTreeNode.from_list(_nodes())

            old = C._disk_dir[0]
            C.set_typedb_dir(os.path.join(tmp, "typetree"))
            try:
                def gen():
                    g = U._TypeTreeGen(Native(), unity_version="2022.3.9f1")
                    with mock.patch.object(U, "_load_dll_folder", return_value={}):
                        g.load_dll_folder(dll)
                    return g
                first = C.flat_nodes(gen().get_nodes_up("Game", "Player"))
                C.flush_typedbs()
                C._nodes.clear()                                # a new process: nothing in memory
                C._dbs.clear()
                second = C.flat_nodes(gen().get_nodes_up("Game", "Player"))
                self.assertEqual(calls, [("Game", "Player")])
                self.assertEqual(first, second)
            finally:
                C._disk_dir[0] = old
                C._nodes.clear()
                C._dbs.clear()


if __name__ == "__main__":
    unittest.main()
