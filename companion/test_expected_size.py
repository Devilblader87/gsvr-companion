"""UNIVERSAL checker for preconvert.expected_bytes(): synthetic cache listings of EVERY registered game (no game data, no network).

  * expected_total >= cached (current-version bytes on disk);
  * at 20 % done the estimate is within 3x of the true final size;
  * the done count / average of a category come from the SAME set of current-version files (never stale versions / .tmp / .prezfix);
  * a dedicated NFSU2 fixture reproduces the 102/298 field case (175 files, ~41 MB tracks, ~5 MB tiles, ~2 MB cars, stale + .tmp).
  * one absurd category is stopped by the sanity bound and only logged once.

Run: cd companion && python3 -m unittest test_expected_size
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gamereg  # noqa: E402
import nfsu2  # noqa: E402
import preconvert as pc  # noqa: E402

H16 = "0123456789abcdef"
VER = "v-0123456789ab"
VER_HL = "s-aaaaaaaaaaaa"
OLD = "v-bbbbbbbbbbbb"
MB = 1 << 20
DONE, TOTAL = 2, 10                                   # every general fixture: 20 % done


def add(sizes, name, size):
    assert name not in sizes, name
    sizes[name] = size


def hl_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "valve-c0a%d-%s-%s.bin" % (i, H16, VER_HL), 25 * MB)
    return {"parts": {"valve": [DONE, TOTAL]}}, sizes, {"": VER_HL}, TOTAL * 25 * MB


def cs_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "cstrike-de_dust%d-%s-%s.bin" % (i, H16, VER_HL), 30 * MB)
    return {"parts": {"cstrike": [DONE, TOTAL]}}, sizes, {"": VER_HL}, TOTAL * 30 * MB


def war3_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "war3-w3map%02d@v1-%s-%s.bin" % (i, H16, VER), 20 * MB)
    return {"parts": {"maps": [DONE, TOTAL]}}, sizes, {"war3": VER}, TOTAL * 20 * MB


def ut2004_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "ut2004-DM-Map%02d-%s-%s.gup" % (i, H16, VER), 30 * MB)
    return {"parts": {"maps": [DONE, TOTAL]}}, sizes, {"ut2004": VER}, TOTAL * 30 * MB


def unity_fixture(game):
    sizes = {}
    for i in range(DONE):
        add(sizes, "unity2-%s-level%d-%s.gup" % (game, i, H16), 60 * MB)
    return {"parts": {"scenes": [DONE, TOTAL]}}, sizes, {}, TOTAL * 60 * MB


def ro_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "ro/ro__m%d.pack" % i, 15 * MB)
    return {"parts": {"maps": [DONE, TOTAL]}}, sizes, {}, TOTAL * 15 * MB


def rose_fixture():
    sizes = {}
    for i in range(DONE):
        add(sizes, "rose/rose__z%d.rpg1" % i, 8 * MB)
    return {"parts": {"zones": [DONE, TOTAL]}}, sizes, {}, TOTAL * 8 * MB


def nfsu2_fixture():
    sizes = {}
    garage = list(nfsu2.GARAGE_CARS)[:TOTAL]
    other = ["car%02d" % i for i in range(TOTAL)]
    for ident in garage[:DONE] + other[:DONE]:
        add(sizes, "nfsu2-car-%s-%s-%s.gsn" % (ident, H16, VER), 1 * MB)
        add(sizes, "nfsu2-tune-%s-%s-%s.gsn" % (ident, H16, VER), 1 * MB)
    for i in range(DONE):
        add(sizes, "nfsu2-track-t%02d-%s-%s.gsn" % (i, H16, VER), 41 * MB)
        add(sizes, "nfsu2-tile-a%d-%s-%s.gsn" % (i, H16, VER), 5 * MB)
    for room in list(nfsu2.ROOMS)[:DONE]:
        add(sizes, "nfsu2-room-%s-%s-%s.gsn" % (room, H16, VER), 5 * MB)
    row = {"parts": {"cars": [DONE, TOTAL], "cars_more": [DONE, TOTAL], "tracks": [DONE, TOTAL],
                     "tiles": [DONE, TOTAL], "rooms": [DONE, TOTAL]}}
    true = (TOTAL * 2 + TOTAL * 2 + TOTAL * 41 + TOTAL * 5 + TOTAL * 5) * MB
    return row, sizes, {"nfsu2": VER}, true


FIXTURES = {
    "hl": hl_fixture, "cs": cs_fixture, "war3": war3_fixture, "ut2004": ut2004_fixture,
    "unity.cloverpit": lambda: unity_fixture("cloverpit"), "unity.lethal": lambda: unity_fixture("lethal"),
    "ro": ro_fixture, "rose": rose_fixture, "nfsu2": nfsu2_fixture,
}


class UniversalExpectedSize(unittest.TestCase):
    def test_every_registered_game(self):
        for g in gamereg.games():
            self.assertIn(g.id, FIXTURES, "registry game %s has no expected-size fixture" % g.id)
            row, sizes, versions, true = FIXTURES[g.id]()
            files = sorted(sizes)
            d = pc.estimate_breakdown(g.id, [], files, sizes, versions=versions, row=row)
            self.assertGreaterEqual(d["expected"], d["cached"], g.id)
            self.assertLessEqual(d["expected"], true * 3, g.id)             # 20 % done: never wildly high
            self.assertGreaterEqual(d["expected"] * 3, true, g.id)          # ... and never wildly low
            self.assertEqual(d["cached"], sum(sizes.values()), g.id)
            # every file is counted exactly once, and every category uses its own file set for bytes AND done
            self.assertEqual(sum(len(c["files"]) for c in d["categories"].values()), len(sizes), g.id)
            self.assertEqual(d["cached"], sum(c["bytes"] for c in d["categories"].values()), g.id)
            for cat, (_ready, total) in row["parts"].items():
                c = d["categories"][cat]
                self.assertEqual(c["total"], total, (g.id, cat))
                self.assertEqual(c["done"], _ready, (g.id, cat))
                self.assertEqual(c["bytes"], sum(sizes[f] for f in c["files"]), (g.id, cat))
                if c["done"]:
                    self.assertAlmostEqual(c["avg"], c["bytes"] / c["done"], msg=(g.id, cat))
                self.assertLessEqual(c["done"], len(c["files"]), (g.id, cat))
            self.assertEqual(d["done"], sum(v[0] for v in row["parts"].values()), g.id)

    def test_nfsu2_field_case_is_bounded(self):
        """Stefan's 102/298 NFSU2 row: 175 nfsu2-*.gsn files, stale versions + .tmp/.prezfix/.old leftovers, real total ~5-8 GB."""
        sizes, n = {}, 0
        garage = list(nfsu2.GARAGE_CARS)
        self.assertEqual(len(garage), 29)

        def put(name, size):
            nonlocal n
            add(sizes, name, size)
            n += 1

        for c in garage:                                                       # cars 29/29: car + tune pack, ~2 MB per car
            put("nfsu2-car-%s-%s-%s.gsn" % (c, H16, VER), 1 * MB)
            put("nfsu2-tune-%s-%s-%s.gsn" % (c, H16, VER), 1 * MB)
        for i in range(6):                                                     # tracks 6/105, ~41 MB each
            put("nfsu2-track-t%03d-%s-%s.gsn" % (i, H16, VER), 41 * MB)
        for i in range(66):                                                    # tiles 66/128, ~5 MB each
            put("nfsu2-tile-a%d-%s-%s.gsn" % (i, H16, VER), 5 * MB)
        put("nfsu2-room-crib01-%s-%s.gsn" % (H16, VER), 5 * MB)                # rooms 1/8
        for c in garage[:10]:                                                  # 20 stale-version packs of an older build
            put("nfsu2-car-%s-%s-%s.gsn" % (c, "ffffffffffffffff", OLD), 2 * MB)
            put("nfsu2-tune-%s-%s-%s.gsn" % (c, "ffffffffffffffff", OLD), 2 * MB)
        for i in range(12):                                                    # 12 half-written files
            put("nfsu2-track-t%03d-%s-%s.gsn.tmp" % (100 + i, H16, VER), 50 * MB)
        for i in range(8):                                                     # 8 zfix backups
            put("nfsu2-tile-b%d-%s-%s.gsn.prezfix" % (i, H16, VER), 40 * MB)
        for i in range(4):                                                     # 4 renamed-away old files
            put("nfsu2-car-old%02d-%s-%s.gsn.old" % (i, H16, VER), 30 * MB)
        self.assertEqual(len(sizes), 175)
        row = {"parts": {"cars": [29, 29], "tracks": [6, 105], "tiles": [66, 128], "rooms": [1, 8], "cars_more": [0, 28]}}
        d = pc.estimate_breakdown("nfsu2", [], sorted(sizes), sizes, versions={"nfsu2": VER}, row=row)
        current = (29 * 2 + 6 * 41 + 66 * 5 + 1 * 5) * MB
        true = (29 * 2 + 105 * 41 + 128 * 5 + 8 * 5 + 28 * 2) * MB
        self.assertEqual(d["cached"], current)                                  # stale / .tmp / .prezfix / .old excluded
        self.assertLess(d["cached"], sum(sizes.values()) / 2)                   # the leftovers are not small in this fixture
        self.assertGreaterEqual(d["expected"], d["cached"])
        self.assertAlmostEqual(d["expected"], true, delta=true * 0.01)
        self.assertTrue(4 << 30 <= d["expected"] <= 9 << 30, d["expected"])     # the real total is ~5-8 GB, never ~80 GB
        cats = d["categories"]
        self.assertEqual((cats["cars"]["done"], cats["cars"]["total"]), (29, 29))
        self.assertEqual((cats["tracks"]["done"], cats["tracks"]["total"]), (6, 105))
        self.assertEqual((cats["tiles"]["done"], cats["tiles"]["total"]), (66, 128))
        self.assertEqual((cats["rooms"]["done"], cats["rooms"]["total"]), (1, 8))
        self.assertEqual((cats["cars_more"]["done"], cats["cars_more"]["total"]), (0, 28))
        self.assertEqual(cats["tracks"]["bytes"], 6 * 41 * MB)
        self.assertEqual(cats["cars"]["bytes"], 29 * 2 * MB)

    def test_absurd_category_is_capped_and_logged_once(self):
        sizes = {"valve-c0a0-%s-%s.bin" % (H16, VER_HL): 1 * MB}
        row = {"parts": {"valve": [1, 100000]}}
        lines = []
        d1 = pc.estimate_breakdown("hl", [], sorted(sizes), sizes, versions={"": VER_HL}, row=row, log=lines.append)
        d2 = pc.estimate_breakdown("hl", [], sorted(sizes), sizes, versions={"": VER_HL}, row=row, log=lines.append)
        bound = 6 * (1 * MB / 0.05)
        self.assertGreaterEqual(d1["expected"], d1["cached"])
        self.assertLessEqual(d1["expected"], bound + 1)
        self.assertEqual(d1["expected"], d2["expected"])
        self.assertEqual(len(lines), 1)                                         # log once, not on every status poll


if __name__ == "__main__":
    unittest.main()
