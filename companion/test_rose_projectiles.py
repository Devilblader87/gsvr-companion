"""ROSE w51 PROJECTILES (companion-owned rose_conv/rose_projectiles.py): bullet move types in the EFCT file records, the vehicle arms table, the ranged weapons' bullet hits,
on synthetic data only (made-up tables, no game files). docs/design/rose_w51_projectiles.md; the runtime twin is checked in tools/usharp_offline/rosew51projrules.cs.

  cd companion && python3 -I test_rose_projectiles.py
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rose_conv  # noqa: E402,F401  (puts the converter folder on sys.path, installs the wrappers)
import rose_effects as E  # noqa: E402
import rose_projectiles as P  # noqa: E402
import rose_skillvis as V  # noqa: E402


def _stb(rows, width=80):
    n = max(rows) + 1
    cells = [[''] * width for _ in range(n)]
    for r, cs in rows.items():
        for c, v in cs.items():
            cells[r][c] = str(v)
    return dict(rows=n, cells=cells)


class _FakeB:
    def __init__(self):
        self.added = []

    def add_file(self, fid, path):
        self.added.append(fid)
        return fid != 99                     # file 99 has no drawable part


def _efct(file_ids):
    """a minimal encoded EFCT: header + a file table of `file_ids` (16 byte records, tail 0)"""
    h = bytearray(E.HDR.size)
    struct.pack_into('<III', h, 0, E.VERSION, len(file_ids), E.HDR.size)
    return bytes(h) + b''.join(E.FILE.pack(f, 0, 1, 0, 0.0, 0) for f in file_ids)


class MoveTypes(unittest.TestCase):
    def test_from_list_effect(self):
        le = _stb({1: {11: 33, 13: 2}, 2: {11: 34, 13: 1}, 3: {11: 35, 13: 3}, 4: {11: 33, 13: 1}, 5: {11: 36, 13: 9}, 6: {11: 0, 13: 2}, 7: {11: 37}}, 18)
        self.assertEqual(P.move_types(le), {33: 2, 34: 1, 35: 3})          # 4: same file, the lowest row wins; 5: unknown type; 6: no bullet; 7: no move type
        self.assertEqual(P.move_types(None), {})

    def test_file_records(self):
        d = _efct([10, 33, 35, 40])
        out = P.set_file_moves(d, {33: 2, 35: 3, 77: 1})
        self.assertEqual(len(out), len(d))
        self.assertEqual(P.dec_file_moves(out), {33: 2, 35: 3})
        self.assertEqual(P.dec_file_moves(d), {})
        self.assertEqual(out[:E.HDR.size], d[:E.HDR.size])
        for i, fid in enumerate([10, 33, 35, 40]):          # only bytes 12..13 of a bullet's record change; the rest of the record is the vendored encoder's
            r = E.HDR.size + 16 * i
            self.assertEqual(out[r:r + 12], d[r:r + 12])
            self.assertEqual(out[r + 14:r + 16], b'\0\0')
        self.assertEqual(P.set_file_moves(d, {}), d)
        bad = bytearray(out)
        struct.pack_into('<H', bad, E.HDR.size + 16 + 12, 4)
        with self.assertRaises(ValueError):
            P.dec_file_moves(bytes(bad))
        E.dec_efct  # the vendored decoder reads the tail as one u32 it does not check

    def test_runtime_sees_linear_for_old_packs(self):
        """an EFCT without move types (older pack) decodes to no moves: every bullet stays linear (GsvrRoseFx.FileMove)"""
        self.assertEqual(P.dec_file_moves(_efct([1, 2, 3])), {})


class Vehicles(unittest.TestCase):
    def test_rows_and_section(self):
        le = _stb({5: {9: 21, 11: 33, 13: 2, 15: 3000}, 6: {9: 22}, 7: {11: 99, 15: 2500}, 8: {9: 23}}, 18)
        pat = _stb({311: {53: 0, 55: 5}, 331: {53: 6}, 340: {53: 8, 55: 7}, 350: {}, 360: {53: 6, 55: 5}}, 70)
        fe = {21: 'a.eft', 22: 'b.eft', 23: 'c.eft', 33: 'd.eft', 99: 'x.eft'}
        rows = P.vehicle_rows(_FakeB(), fe, le, pat)
        self.assertEqual(rows, [dict(id=311, hit=21, bullet=33, speed=3000),          # a bullet: its own row's hit (hit_event_system: the projectile's effect id)
                                dict(id=331, hit=22, bullet=0, speed=0),               # melee arms: cell 53's hit normal
                                dict(id=340, hit=23, bullet=0, speed=0),               # the bullet has nothing to draw: the melee hit only
                                dict(id=360, hit=21, bullet=33, speed=3000)])          # both cells: the bullet's hit wins
        self.assertEqual(P.vehicle_rows(_FakeB(), fe, le, None), [])
        data = _efct([21])
        data = V.append_ammo(data, [dict(id=301, hit=21, bullet=33, speed=3000)])
        out = P.append_vehicles(data, rows)
        self.assertEqual(len(out) % 4, 0)
        self.assertEqual(P.dec_vehicles(out), [(311, 21, 33, 3000), (331, 22, 0, 0), (340, 23, 0, 0), (360, 21, 33, 3000)])
        self.assertEqual(V.dec_ammo(out), [(301, 21, 33, 3000)])          # the ammo table stays where it was
        self.assertEqual(out[:4 * 45], data[:4 * 45])
        self.assertEqual(P.append_vehicles(data, []), data)
        self.assertEqual(P.dec_vehicles(data), [])
        with self.assertRaises(ValueError):
            P.append_vehicles(data, rows + rows)
        bad = bytearray(out)
        struct.pack_into('<I', bad, 4 * P.HDR_VEH_OFF, len(out))
        with self.assertRaises(ValueError):
            P.dec_vehicles(bytes(bad))


class WeaponHits(unittest.TestCase):
    def test_bullet_weapons_take_their_bullet_hit(self):
        le = _stb({5: {9: 21, 11: 33, 15: 3000}, 6: {9: 22}}, 18)
        ws = _stb({61: {38: 5, 39: 0}, 62: {38: 5, 39: 6}, 70: {39: 6}}, 45)
        fe = {21: 'a.eft', 22: 'b.eft', 33: 'c.eft'}
        weapons = [dict(id=61, hit=0, bullet=33, speed=3000), dict(id=62, hit=22, bullet=33, speed=3000), dict(id=70, hit=22, bullet=0, speed=0)]
        self.assertEqual(P.weapon_bullet_hits(_FakeB(), fe, le, ws, weapons), 2)
        self.assertEqual([w['hit'] for w in weapons], [21, 21, 22])          # bows: the arrow's hit; a melee weapon keeps cell 39
        self.assertEqual(P.weapon_bullet_hits(_FakeB(), fe, le, None, weapons), 0)


class Installed(unittest.TestCase):
    def test_hooks(self):
        self.assertTrue(P._orig)
        self.assertIs(P._orig['enc_efct'].__name__, 'enc_efct')
        self.assertIsNot(E.enc_efct, P._orig['enc_efct'])
        self.assertIs(P._orig['build_tables'], P._orig['build_tables'])
        self.assertIsNot(P._orig['enc_efct'], V._orig['enc_efct'])          # it wraps rose_skillvis' wrapper (the ammo table first, the vehicles after it)
        P.install()          # idempotent
        self.assertEqual(rose_conv.PACK_REV["avatar"], 7)
        self.assertEqual(rose_conv.pack_version("avatar"), rose_conv.VERSION + "-p7")

    def test_end_to_end_tables(self):
        """build_tables + enc_efct with made-up tables: the wrapped encoder writes the move type of the arrow file and the vehicle table"""
        le = _stb({5: {9: 21, 11: 33, 13: 2, 15: 3000}}, 18)
        b = _FakeB()
        b.files = {}
        b.bullet_moves = P.move_types(le)
        b.vehicles = P.vehicle_rows(b, {21: 'a', 33: 'b'}, le, _stb({311: {55: 5}}, 70))
        enc = P._wrap_enc_efct(lambda b_, s, n=(), w=(): _efct([21, 33]))
        out = enc(b, [])
        self.assertEqual(P.dec_file_moves(out), {33: 2})
        self.assertEqual(P.dec_vehicles(out), [(311, 21, 33, 3000)])


if __name__ == "__main__":
    unittest.main()
