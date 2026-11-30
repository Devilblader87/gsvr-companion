"""ROSE w52 SKILL SOUNDS (companion-owned rose_conv/rose_skillsnd.py) on synthetic tables + made-up wav files (no game data).

  cd companion && python3 -I test_rose_skillsnd.py
"""
import math
import os
import struct
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rose_conv  # noqa: E402,F401  (puts the converter folder on sys.path, installs the wrappers)
import rose_audio as AU  # noqa: E402
import rose_skillsnd as SS  # noqa: E402


def _row(base, fire=0, hit=0, typ=3, icon=1, page=1):
    c = [''] * 90
    c[1] = str(base); c[4] = str(page); c[5] = str(typ); c[51] = str(icon); c[73] = str(fire); c[76] = str(hit)
    return c


def _skills(rows):
    return dict(rows=len(rows) + 1, cells=[[]] + rows)


def _wav(path, seconds, rate=44100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b''.join(struct.pack('<h', int(9000 * math.sin(i * 0.2))) for i in range(int(seconds * rate))))


class Plan(unittest.TestCase):
    def test_base_key_most_common_pair(self):
        st = _skills([_row(10, 90, 67), _row(10, 90, 67), _row(10, 0, 5), _row(20, 0, 0)])
        self.assertEqual(SS.skill_sound_rows(st), {10: (90, 67)})          # base 20 has no sound; base 10 keeps the common pair of its 3 levels

    def test_tie_lowest_level_wins(self):
        st = _skills([_row(10, 90, 67), _row(10, 148, 67)])
        self.assertEqual(SS.skill_sound_rows(st)[10], (90, 67))

    def test_monster_rows_and_rows_without_base(self):
        mon = _row(30, 90, 67, icon=0)
        nobase = _row(0, 148, 0)
        st = _skills([mon, nobase])
        self.assertEqual(SS.skill_sound_rows(st), {2: (148, 0)})          # a row without a base id is its own base (row 2)

    def test_plan_names_and_existing(self):
        st = _skills([_row(10, 90, 67), _row(11, 90, 0)])
        p = SS.plan(st, existing={'skill/10/fire'})
        self.assertEqual(sorted(p), [('skill/10/hit', 67), ('skill/11/fire', 90)])

    def test_plan_most_used_sound_first(self):
        st = _skills([_row(1, 5, 9), _row(2, 5, 0), _row(3, 5, 0), _row(4, 0, 9)])
        self.assertEqual(SS.plan(st)[0][1], 5)

    def test_none_table(self):
        self.assertEqual(SS.skill_sound_rows(None), {})


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        _wav(os.path.join(self.root, 'Sound', 'skill', 'fire.wav'), 0.5)
        _wav(os.path.join(self.root, 'Sound', 'skill', 'hit.wav'), 6.0)           # longer than the cap
        rows = [[''] for _ in range(90)]
        rows[5] = ['Sound\\skill\\fire.wav']
        rows[6] = ['Sound\\skill\\hit.wav']
        rows[7] = ['Sound\\skill\\gone.wav']
        self.tables = dict(sound=dict(cells=rows, keys=[]), skill=_skills([_row(10, 5, 6), _row(11, 5, 7)]),
                           npc=dict(cells=[]), weapon=dict(cells=[]), hitsound=dict(cells=[]))

    def tearDown(self):
        self.tmp.cleanup()

    def test_clips_shared_cap_and_missing(self):
        clips, info, warn = SS.build_skill_clips(self.root, self.tables)
        names = sorted(c['name'] for c in clips)
        self.assertEqual(names, ['skill/10/fire', 'skill/10/hit', 'skill/11/fire'])          # the missing file 7 is left out
        by = {c['name']: c for c in clips}
        self.assertEqual(by['skill/10/fire']['key'], by['skill/11/fire']['key'])           # one sound, one sample range (enc_snds shares it)
        self.assertEqual(len(by['skill/10/hit']['samples']), int(SS.SKILL_MAX_SECONDS * 22050))          # 6 s cut to the cap at 22.05 kHz
        self.assertEqual(by['skill/10/fire']['rate'], 22050)
        self.assertEqual(info['skill_clips'], 3)
        self.assertEqual(info['skill_files'], 2)
        self.assertTrue(any('left out' in w for w in warn))
        self.assertTrue(max(abs(v) for c in clips for v in c['samples']) <= 1.0)

    def test_budget_drops_from_the_end(self):
        clips, info, _w = SS.build_skill_clips(self.root, self.tables, budget=int(0.5 * 22050 * 4) + 8)
        self.assertEqual(sorted(c['name'] for c in clips), ['skill/10/fire', 'skill/11/fire'])          # the 4 s hit does not fit, the fire sound is shared and free the second time
        self.assertTrue(any('budget' in s for s in info['skill_skipped']))

    def test_snds_roundtrip(self):
        clips, _i, _w = SS.build_skill_clips(self.root, self.tables)
        d = AU.enc_snds(clips)
        back = AU.dec_snds(d)
        got = sorted(c['name'] for c in (back['clips'] if isinstance(back, dict) else back))
        self.assertEqual(got, sorted(c['name'] for c in clips))


class Wrapper(unittest.TestCase):
    def test_installed_once_and_appends(self):
        self.assertIsNotNone(SS._orig)
        before = AU.build_clips
        SS.install()
        self.assertIs(AU.build_clips, before)          # idempotent
        tmp = tempfile.TemporaryDirectory()
        try:
            _wav(os.path.join(tmp.name, 'Sound', 'skill', 'fire.wav'), 0.3)
            rows = [[''] for _ in range(10)]
            rows[5] = ['Sound\\skill\\fire.wav']
            tables = dict(sound=dict(cells=rows, keys=[]), skill=_skills([_row(10, 5, 0)]), npc=dict(cells=[]), weapon=dict(cells=[]), hitsound=dict(cells=[]))
            clips, info, _w = AU.build_clips(tmp.name, tables, [], [], music=False)
            self.assertIn('skill/10/fire', [c['name'] for c in clips])
            self.assertEqual(info['skill_clips'], 1)
        finally:
            tmp.cleanup()

    def test_pack_rev_bumped_for_sns_packs_only(self):
        self.assertGreaterEqual(rose_conv.PACK_REV['birthisland'], 3)          # 2 (slope) + music + skill sounds
        self.assertEqual(rose_conv.PACK_REV['avatar'], 7)          # the avatar pack has no SNDS: untouched by w52


if __name__ == '__main__':
    unittest.main()
