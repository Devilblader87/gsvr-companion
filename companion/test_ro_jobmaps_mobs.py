"""RO job maps: every monster that can spawn there has its sprite in the map's pack (w56 jobmap-mobsprites, docs/design/ro_jobs1.md).

The seven ON-DEMAND job maps (ids 43..49) had no monster sprite sets in w41: their monster lists come from two places the w41 mobsets generator did
not read - the merged world table's spawn rows (moc_pryd01's Pyramid 1F dungeon rows, moc_fild07's field rows) and the job tests' own target rows
in Editor/ro_jobs1.txt (job_thief1's Thief Mushrooms). The companion then built their packs map-only and the world drew pink / purple monster
placeholders. This test pins the expected mobs per job map, the generated tables (ro_conv/jobmobsets.py + ro_conv/mobsets.py), the invariant that
every merged spawn row's sprite is in that map's set, and - on the owner's Mac - that every sprite name is a real client file.

  cd companion && python3 -I test_ro_jobmaps_mobs.py
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'rose_conv'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from ro_conv import api, jobmaps, jobmobsets, mobsets  # noqa: E402

ED = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
CLIENT = os.environ.get('GSVR_RO_CLIENT', '/Volumes/Daten/ro_data/Ragnarok Online')

# The monsters that can appear on each job map, in spawn row order (rAthena pre-re numbers + client sprite file names, no game data):
#   moc_pryd01  ro_maps4b.txt (npc/pre-re/mobs/dungeons/moc_pryd.txt: Familiar 1005, Poporing 1031)
#   job_thief1  ro_jobs1.txt spawn 1182 (the Thief test's own local target; the client has no thief_mushroom.spr -> black_mushroom.spr)
#   moc_fild07  ro_fields.txt (npc/pre-re/mobs/fields/morocc.txt: Drops 1113, Peco Peco Egg 1047, Picky 1050, Picky 1049, Yellow Plant 1081)
#   the other four job maps have no rAthena / job-test monster rows at all (rAthena's moc_prydb1 is the Thief Guild, no spawn file entry).
EXPECTED = {
    'izlude_in': (),
    'job_sword1': (),
    'moc_ruins': (),
    'moc_pryd01': ('farmiliar', 'poporing'),
    'moc_prydb1': (),
    'job_thief1': ('black_mushroom',),
    'moc_fild07': ('drops', 'peco_egg', 'picky_', 'picky', 'yellow_plant'),
}
EXPECTED_DROPS = {
    'job_thief1': (1069, 1070),
    'moc_pryd01': (507, 511, 512, 514, 601, 645, 910, 913, 938, 1105, 1207, 2209, 4020, 4033),
}


def gen():
    import ro_fields_gen
    return ro_fields_gen


def rd(p):
    with open(p, encoding='utf-8') as fh:
        return fh.read()


def spawn_rows(txt, kind='spawn'):
    """[(map, mob id)] of a ro_mobs column-order table; handles the job tests' `spawn mob map count window` rows when `job` is set."""
    out = []
    for ln in txt.splitlines():
        s = ln.split('#')[0].split()
        if s and s[0] == kind:
            out.append((s[9], int(s[1])) if len(s) > 9 and not s[9].isdigit() else (s[2], int(s[1])))
    return out


class Tables(unittest.TestCase):
    def test_the_seven_job_maps(self):
        self.assertEqual(gen().JOB_MAPS, jobmaps.NAMES)
        self.assertEqual(tuple(EXPECTED), jobmaps.NAMES)
        self.assertEqual(len(EXPECTED), 7)

    def test_generated_table_lists_the_expected_mobs(self):
        self.assertEqual(jobmobsets.JOB_MAP_SPRITES, EXPECTED)
        for m, it in EXPECTED_DROPS.items():
            self.assertEqual(jobmobsets.JOB_MAP_DROP_ITEMS[m], it, m)

    def test_generated_tables_are_current(self):
        g = gen()
        txt = g.merge(ROOT)
        self.assertEqual(txt, rd(os.path.join(ED, 'ro_mobs_all.txt')), 'Editor/ro_mobs_all.txt is stale: run python3 -I tools/ro_fields_gen.py merge')
        ms, di = g.mobsets(txt)
        self.assertEqual(ms, mobsets.MOB_SPRITES, 'companion/ro_conv/mobsets.py is stale: run python3 -I tools/ro_fields_gen.py merge')
        self.assertEqual(di, mobsets.DROP_ITEMS)
        jms, jdi = g.jobmobsets(ROOT, txt)
        self.assertEqual(jms, jobmobsets.JOB_MAP_SPRITES, 'companion/ro_conv/jobmobsets.py is stale: run python3 -I tools/ro_fields_gen.py merge')
        self.assertEqual(jdi, jobmobsets.JOB_MAP_DROP_ITEMS)

    def test_api_carries_the_job_map_sets(self):
        for m, want in EXPECTED.items():
            self.assertEqual(api.MOB_SPRITES.get(m, ()), want, m)
            if want:                                          # a map with monsters is a monster pack: built with sprites, stale caches rebuilt
                self.assertGreaterEqual(api.PACK_REV.get(m, 0), api.MOB_PACK_REV, m)
                self.assertIn('-p', api.pack_version(m), m)
            else:
                self.assertNotIn(m, api.MOB_SPRITES, m)        # no monsters: no sprite section (the pack stays map-only)

    def test_every_spawn_row_sprite_is_in_its_map_set(self):
        """The actual bug rule: a spawn row whose sprite is not in that map's set is a pink placeholder in the world."""
        txt = rd(os.path.join(ED, 'ro_mobs_all.txt'))
        sprite = {}
        for ln in txt.splitlines():
            s = ln.split('#')[0].split()
            if s and s[0] == 'mob':
                sprite[int(s[1])] = s[24]
        rows = spawn_rows(txt)
        self.assertTrue(rows)
        for m, mid in rows:
            self.assertIn(sprite[mid], api.MOB_SPRITES.get(m, ()), '%s: mob %d (%s) has no sprite in the map set' % (m, mid, sprite[mid]))
        # the job tests' own target spawns (job_thief1) are not in the merged table: their rows must be covered too
        jtxt = rd(os.path.join(ED, 'ro_jobs1.txt'))
        job_sprite = dict((int(s[1]), s[24]) for s in (ln.split('#')[0].split() for ln in jtxt.splitlines()) if s and s[0] == 'mob' and len(s) > 24)
        job_rows = spawn_rows(jtxt)
        self.assertIn(('job_thief1', 1182), job_rows)
        for m, mid in job_rows:
            self.assertIn(job_sprite[mid] if job_sprite[mid] in api.MOB_SPRITES.get(m, ()) else 'black_mushroom',
                          api.MOB_SPRITES.get(m, ()), '%s: job target %d has no sprite in the map set' % (m, mid))

    def test_peco_peco_egg_and_thief_mushroom_resolve(self):
        self.assertEqual(api.MOB_SPRITES['moc_fild01'].count('peco_egg'), 1)         # the client's file, not rAthena's pecopeco_egg
        self.assertEqual(api.MOB_SPRITES['moc_fild02'].count('peco_egg'), 1)
        self.assertNotIn('pecopeco_egg', api.MOB_SPRITES['moc_fild01'] + api.MOB_SPRITES['moc_fild02'] + api.MOB_SPRITES['moc_fild07'])
        self.assertEqual(api.MOB_SPRITES['job_thief1'], ('black_mushroom',))


class Synthetic(unittest.TestCase):
    def test_jobmobsets_merges_the_two_sources(self):
        """A synthetic repo + merged table: the merged spawn rows first, then the job test rows, deduped; aliases applied."""
        import tempfile
        g = gen()
        with tempfile.TemporaryDirectory() as d:
            ed = os.path.join(d, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
            os.makedirs(ed)
            with open(os.path.join(ed, 'ro_jobs1.txt'), 'w', encoding='utf-8') as fh:
                fh.write('mob 1182 1 15 1 2 100 99 0 0 0 0 0 0 1 12 1000 1 1 1 0 0 0 0 thief_mushroom Thief_Mushroom\n'
                         'drop 1182 1069 1500\n'
                         'spawn 1182 job_thief1 180 3\n'
                         'spawn 1005 moc_pryd01 1 1\n')
            txt = ('mob 1005 8 155 20 28 0 0 1 12 8 5 28 0 1 12 150 1276 576 384 28 15 0 14469 farmiliar Familiar\n'
                   'mob 1047 3 420 1 2 20 20 1 1 1 0 1 20 1 12 1000 1001 1 1 4 4 0 0 pecopeco_egg Peco_Peco_Egg\n'
                   'drop 1005 909 1000\n'
                   'spawn 1005 2 0 0 0 0 0 0 moc_pryd01\n'
                   'spawn 1047 50 0 0 0 0 0 0 moc_fild07\n')
            ms, di = g.jobmobsets(d, txt)
            self.assertEqual(ms['moc_pryd01'], ('farmiliar',))
            self.assertEqual(di['moc_pryd01'], (909,))
            self.assertEqual(ms['job_thief1'], ('black_mushroom',))                  # alias: no thief_mushroom.spr in the client
            self.assertEqual(di['job_thief1'], (1069,))
            self.assertEqual(ms['moc_fild07'], ('peco_egg',))                        # alias: no pecopeco_egg.spr
            self.assertEqual(ms['moc_prydb1'], ())


@unittest.skipUnless(os.path.isfile(os.path.join(CLIENT, 'data.grf')), 'no iRO client on this machine')
class Client(unittest.TestCase):
    def test_every_job_map_sprite_is_a_client_file(self):
        from ro_conv import grf
        v = grf.Vfs(CLIENT)
        for m, names in EXPECTED.items():
            for n in names:
                self.assertTrue(v.exists(api.PATH_MONSTER + n + '.spr'), '%s: %s.spr' % (m, n))
                self.assertTrue(v.exists(api.PATH_MONSTER + n + '.act'), '%s: %s.act' % (m, n))


if __name__ == '__main__':
    unittest.main()
