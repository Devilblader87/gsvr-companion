"""ROSE w47: AI speech table (rose_aispeech.py), transform actors and the clan material drop rows (rose_clanmat.py) on synthetic bytes (no game files, made-up texts / ids).
docs/design/rose_w47_speech.md

  cd companion && python3 -I test_rose_w47_speech.py
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rose_conv  # noqa: E402,F401  (puts the converter folder on sys.path, installs the wrappers)
import rose_aispeech as S  # noqa: E402
import rose_clanmat as C  # noqa: E402
import rose_aips as A  # noqa: E402
import rose_zonerow as Z  # noqa: E402
import rose_gameplay as G  # noqa: E402
import test_rose_w46_aidrop as W46  # noqa: E402  (aip_file)


def wide_stb(rows):
    """a wide STB: rows = [[cell0, cell1, ...]] (cells without the key column); version 1; strings = u16 BYTE length + UTF-16LE"""
    ncol = len(rows[0]) + 1
    nrow = len(rows) + 1

    def w(s):
        b = s.encode('utf-16-le')
        return struct.pack('<H', len(b)) + b
    head = b'STB1' + struct.pack('<4I', 0, nrow, ncol, 20) + b'\0\0' * (ncol + 1)
    head += b''.join(w('c%d' % i) for i in range(ncol)) + w('')
    head += b''.join(w('') for _ in range(nrow - 1))
    data = b''.join(w(c) for r in rows for c in r)
    d = bytearray(head + data)
    struct.pack_into('<I', d, 4, len(head))
    return bytes(d)


def pl3(i):
    return struct.pack('<I', i)


def pl29(t, i):
    return bytes([t, 0xcd, 0xcd, 0xcd]) + struct.pack('<I', i)


def pl10(n):
    return struct.pack('<H', n) + b'\xcd\xcd'


class FakeVfs:
    def __init__(self, files):
        self.files = files

    def read(self, p):
        if p not in self.files:
            raise KeyError(p)
        return self.files[p]


class Speech(unittest.TestCase):
    def test_wide_stb(self):
        t = wide_stb([['kr0', 'Hello <b> there', 'jp0'], ['', 'second\x00junk', '']])
        s = S.stb_wide(t)
        self.assertEqual((s['rows'], s['cols']), (2, 3))
        self.assertEqual(s['cells'][0][1], 'Hello <b> there')
        self.assertEqual(s['cells'][1][1], 'second')          # cut at the first NUL pair
        self.assertEqual(S.line_of(s, 0, 1), 'Hello <b> there')
        self.assertEqual(S.line_of(s, 5, 1), '')
        with self.assertRaises(ValueError):
            S.stb_wide(b'XXXx')

    def test_clean_line(self):
        self.assertEqual(S.clean_line('a<b>c\r\nd\x00'), 'a‹b›c d')
        self.assertEqual(len(S.clean_line('ä' * 400).encode('utf-8')) <= S.MAX_TEXT, True)
        self.assertEqual(S.clean_line('  '), '')

    def prog(self):
        return A.program(W46.aip_file([(3, pl3(7)), (29, pl29(1, 9)), (29, pl29(0, 7)), (10, pl10(703)), (2, b'\x08\xcd\xcd\xcd')]))

    def test_ids_and_targets(self):
        pr = self.prog()
        self.assertEqual(S.speech_ids([pr]), [7, 9])
        self.assertEqual(S.transform_targets_of([pr]), [703])
        acts = pr['triggers'][0][0][1]
        self.assertEqual(acts[1][:5], (29, 1, 0, 0, 9))

    def test_table_roundtrip(self):
        base = A.encode([(5, 0)], [self.prog()])
        sec = S.append_table(base, [(7, 'Seven'), (9, 'Nine ü'), (11, ''), (9, 'dup?')])
        self.assertEqual(len(sec) % 4, 0)
        t = S.dec_table(sec)
        self.assertEqual(t[7], 'Seven')
        self.assertIn(9, t)
        self.assertNotIn(11, t)
        self.assertEqual(sec[-16:-12], b'SPCH')
        self.assertEqual(A.decode(sec)[1][0]['triggers'][0][0][1][0][4], 7)          # the section still decodes (the trailer is ignored)
        self.assertEqual(S.append_table(base, [(3, '')]), base)          # nothing to say = unchanged
        self.assertEqual(S.dec_table(base), {})
        self.assertEqual(S.dec_table(sec[:-1]), {})
        bad = bytearray(sec)
        struct.pack_into('<I', bad, len(bad) - 8, 1 << 20)          # table offset out of bounds
        self.assertEqual(S.dec_table(bytes(bad)), {})

    def test_equal_texts_once(self):
        base = A.encode([(5, 0)], [self.prog()])
        sec = S.append_table(base, [(1, 'same'), (2, 'same'), (3, 'other')])
        n, off = struct.unpack_from('<II', sec, len(sec) - 12)
        self.assertEqual(n, 3)
        recs = [struct.unpack_from('<HHI', sec, off + i * 8) for i in range(3)]
        self.assertEqual(recs[0][2], recs[1][2])

    def test_build_with_speech(self):
        base = A.encode([(5, 0)], [self.prog()])
        stb = wide_stb([['', 'zero', ''], ['', 'one', ''], ['', 'two', ''], ['', 'three', ''], ['', 'four', ''], ['', 'five', ''], ['', 'six', ''], ['ko', 'seven line', 'ja seven'],
                        ['', '', ''], ['', 'nine line', '']])
        vfs = FakeVfs({'3DDATA/AI/AI_S.STB': stb})

        def orig(v, side, rd):
            return (A.TAG, 1, 1, base), [], {}
        TXm = S.TX
        TXm.reset()
        sec, warn, info = S.build_with_speech(orig, vfs, {}, None)
        self.assertEqual(info['speech'], 2)
        t = S.dec_table(sec[3])
        self.assertEqual(t, {7: 'seven line', 9: 'nine line'})
        self.assertIn((S.D_AISAY, 0, 7), TXm.current().d)
        # no AI_S.STB: unchanged + a warning
        sec2, warn2, _ = S.build_with_speech(orig, FakeVfs({}), {}, None)
        self.assertEqual(sec2[3], base)
        self.assertTrue(any('AI_S' in w for w in warn2))
        # no speech action: untouched without a warning
        base2 = A.encode([(5, 0)], [A.program(W46.aip_file([(2, b'\x08\xcd\xcd\xcd')]))])
        sec3, warn3, _ = S.build_with_speech(lambda v, s, r: ((A.TAG, 1, 1, base2), [], {}), vfs, {}, None)
        self.assertEqual((sec3[3], warn3), (base2, []))

    def test_installed_last(self):
        self.assertIs(A.build_section.__doc__, S.build_with_speech.__doc__)
        f = A.build_section
        S.install()
        self.assertIs(A.build_section, f)


class Transform(unittest.TestCase):
    def test_transform_ids_follow_chain(self):
        # npc 5 -> AI 1 -> yeti program says "become 703"; 703 -> AI 2 -> "become 5" (the way back) and "become 704"
        def stb(rows):
            return None
        files = {}
        import rosefmt  # noqa: F401

        class V(FakeVfs):
            pass
        p1 = W46.aip_file([(10, pl10(703))])
        p2 = W46.aip_file([(10, pl10(5)), (10, pl10(704))])
        files['a1.aip'] = p1
        files['a2.aip'] = p2
        orig_paths = S.program_paths

        def paths(v, ids):
            m = {5: 'a1.aip', 703: 'a2.aip'}
            return sorted(m[i] for i in ids if i in m)
        S.program_paths = paths
        try:
            self.assertEqual(S.transform_ids(V(files), {5}), [703, 704])
            self.assertEqual(S.transform_ids(V(files), {5, 703, 704}), [])
        finally:
            S.program_paths = orig_paths


class ClanMaterials(unittest.TestCase):
    def rows(self, n, with_zone=True, full=()):
        out = []
        for i in range(n):
            slots = [0] * 30
            slots[0] = 1001 + i
            if i in full:
                slots = [2000 + k for k in range(30)]
            out.append(dict(npc=100 + i, drop_row=7, slots=slots, pools=[[0] * 5 for _ in range(4)]))
        if with_zone:
            out.append(dict(npc=Z.ZONE_DROP_NPC, drop_row=11, slots=[3001] + [0] * 29, pools=[[0] * 5 for _ in range(4)]))
        return out

    def test_every_item_lands_once_at_least(self):
        for n in (1, 2, 3, 6, 7, 14, 20):
            rows = C.add_materials(self.rows(n), C.JUNON_CLAN)
            found = set()
            for r in rows:
                if r['npc'] == Z.ZONE_DROP_NPC:
                    self.assertEqual(r['slots'], [3001] + [0] * 29)          # the zone row stays
                    continue
                for c in C.JUNON_CLAN:
                    if c in r['slots']:
                        found.add(c)
                self.assertEqual(r['slots'][0], 1001 + r['npc'] - 100)          # existing items stay
                self.assertEqual(len(set(x for x in r['slots'] if x in C.JUNON_CLAN)), len([x for x in r['slots'] if x in C.JUNON_CLAN]))          # none twice
            self.assertEqual(found, set(C.JUNON_CLAN), n)

    def test_copies_spread_and_rate(self):
        rows = C.add_materials(self.rows(18, False), C.JUNON_CLAN)
        for c in C.JUNON_CLAN:
            self.assertEqual(sum(1 for r in rows if c in r['slots']), 3)          # 18 types // 6 items = 3 copies
        for r in rows:
            self.assertLessEqual(sum(1 for x in r['slots'] if x in C.JUNON_CLAN), 1)          # one slot = 1 / 30 of the item rolls

    def test_full_rows_and_input_untouched(self):
        src = self.rows(4, False, full=(0, 1, 2, 3))
        copy = [dict(r, slots=list(r['slots'])) for r in src]
        self.assertEqual(C.add_materials(src, C.LUNA_CLAN), copy)          # no empty slot, nothing is replaced
        src2 = self.rows(3, False)
        before = [list(r['slots']) for r in src2]
        C.add_materials(src2, C.LUNA_CLAN)
        self.assertEqual([r['slots'] for r in src2], before)

    def test_zone_wrapper(self):
        calls = []

        def orig(vfs, side, mons=None):
            calls.append(1)
            return self.rows(7), 'stb'
        old = Z.ZONE
        try:
            Z.ZONE = 11
            rows, stb = C.drop_rows_with_clan(orig, None, {}, None)
            self.assertEqual(stb, 'stb')
            self.assertTrue(any(12007 in r['slots'] for r in rows))
            Z.ZONE = 22
            rows, _ = C.drop_rows_with_clan(orig, None, {}, None)
            self.assertFalse(any(12007 in r['slots'] for r in rows))
            Z.ZONE = None
            rows, _ = C.drop_rows_with_clan(orig, None, {}, None)
            self.assertEqual(rows, self.rows(7))
            Z.ZONE = 59
            self.assertEqual(C.drop_rows_with_clan(lambda *a: ([], None), None, {}, None), ([], None))
            rows, _ = C.drop_rows_with_clan(orig, None, {}, None)
            self.assertTrue(any(13498 in r['slots'] for r in rows))
        finally:
            Z.ZONE = old

    def test_installed_once(self):
        f = G.drop_rows
        C.install()
        self.assertIs(G.drop_rows, f)
        self.assertEqual(set(C.CLAN_MATERIALS), {11, 15, 59})
        self.assertTrue(all(c >= 1000 for v in C.CLAN_MATERIALS.values() for c in v))


if __name__ == '__main__':
    unittest.main()
