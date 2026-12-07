"""UT2004 mover records (synthetic actors only; no game data).

Covers the real `ut2004_pack.Converter.mover_record` / `gameplay` dispatch used to build the UTGP
`movers[]` entries: key positions/rotations, MoveTime / StayOpenTime / DelayTime, the initial state,
the base position and the two-key fallback.  (Brush-geometry movers and client timing remain untested.)

usage: python3 -I companion/test_ut2004_movers.py
"""
import os
import struct
import sys
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import ut2004_pack as up                                          # noqa: E402


def f3(v):
    return struct.pack('<3f', *v)


def r3(v):
    return struct.pack('<3i', *v)


def mover(**props):
    d = {"NumKeys": 3, "MoveTime": 1.5, "StayOpenTime": 3.0, "DelayTime": 0.25,
         "InitialState": "TriggerOpenTimed", "KeyPos": {0: f3((0.0, 0.0, 0.0)), 1: f3((100.0, 0.0, 0.0)), 2: f3((200.0, 0.0, 0.0))},
         "KeyRot": {0: r3((0, 0, 0)), 1: r3((0, 16384, 0)), 2: r3((0, 0, 0))}}
    d.update(props)
    return {"cls": "Mover", "name": "Mover0", "loc": (100.0, 200.0, 300.0), "rot": (0, 16384, 0), "d": d}


class MoverRecord(unittest.TestCase):
    def record(self, a, rec=None):
        rec = rec or {"name": a["name"], "pos": [2.0, 3.0, 1.0], "yaw": 90.0}
        return up.Converter.mover_record(None, a, rec)

    def test_keys_timing_and_state(self):
        a = mover()
        rec = self.record(a)
        self.assertEqual(rec["node"], "Mover0")
        self.assertEqual(rec["state"], "TriggerOpenTimed")
        self.assertEqual(len(rec["keys"]), 3)
        self.assertEqual(rec["keys"][0]["pos"], [0.0, 0.0, 0.0])
        self.assertEqual(rec["keys"][1]["pos"], [0.0, 0.0, 2.0])       # UE x,y,z -> Unity y,z,x; 0.02 m/uu
        self.assertEqual(rec["keys"][2]["pos"], [0.0, 0.0, 4.0])
        self.assertEqual(rec["keys"][0]["rot"], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(rec["keys"][1]["rot"][1], 90.0, places=3)  # yaw-only rotator -> Unity yaw
        self.assertEqual(rec["move_time"], 1.5)
        self.assertEqual(rec["stay_open"], 3.0)
        self.assertEqual(rec["delay"], 0.25)
        self.assertEqual(rec["base"], [4.0, 6.0, 2.0])                 # BasePos absent -> actor location
        self.assertEqual(rec["rot"], up.euler_unity(a["rot"]))

    def test_base_pos_and_two_key_fallback(self):
        a = mover(BasePos=f3((10.0, 20.0, 30.0)), NumKeys=1, KeyPos={0: f3((0.0, 0.0, 0.0))}, KeyRot={})
        rec = self.record(a)
        self.assertEqual(len(rec["keys"]), 2)                          # at least two keys
        self.assertEqual(rec["base"], [0.4, 0.6, 0.2])
        self.assertEqual(rec["keys"][1]["pos"], [0.0, 0.0, 0.0])

    def test_float_only_timing_is_kept(self):
        a = mover(MoveTime=2, StayOpenTime="3.0")
        rec = self.record(a)
        self.assertNotIn("move_time", rec)                             # int / non-float timing is not accepted
        self.assertNotIn("stay_open", rec)

    def test_gameplay_dispatch(self):
        obj = object.__new__(up.Converter)
        obj.p = SimpleNamespace(full=lambda i: "")                     # only weapon bases use this; not in this actor list
        g = up.Converter.gameplay(obj, [mover()], [], "DM-Synthetic")
        self.assertEqual(len(g["movers"]), 1)
        self.assertEqual(g["movers"][0]["node"], "Mover0")
        self.assertEqual(g["movers"][0]["move_time"], 1.5)
        self.assertEqual(g["jumpspots"], [])
        self.assertEqual(g["teleporters"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
