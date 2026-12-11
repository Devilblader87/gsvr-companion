"""RO maps wave 5 (docs/design/ro_maps5.md, w57 lane "maps5"): the missing Prontera field ring (prt_fild01-03, 06, 07, 09-11) and the pre-renewal Novice Training
Grounds new_zone01-04 (the owner client's names of rAthena's new_1-1 .. new_1-4), 12 maps.

Table == builder == warps == data rows == generated module, registration (on demand, never prebuilt), the loading plan numbers, the Novice chain, the generator on a
synthetic rAthena tree, the real packs / RSM survey on the Mac (skipped without the owner's client). Stdlib only.

  cd companion && python3 -I test_ro_maps5.py
"""
import importlib.util
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'rose_conv'))
import ro_warpcap as wc  # noqa: E402
from ro_conv import api, dungeons, jobmaps, maps2, maps3, maps4a, maps4b, maps5, maps5_data, mobsets, towns  # noqa: E402

ED = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
CLIENT = '/Volumes/Daten/ro_data/Ragnarok Online/'
PACKS = os.environ.get('RO_MAPS5_PACKS', os.path.join(tempfile.gettempdir(), 'opencode', 'maps5_out'))


def rd(*p):
    with open(os.path.join(*p), encoding='utf-8') as fh:
        return fh.read()


def load_tool():
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    spec = importlib.util.spec_from_file_location('ro_maps5_gen', os.path.join(ROOT, 'tools', 'ro_maps5_gen.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


T = load_tool()
WARPS = T.m2.parse_rows(rd(ED, 'ro_maps5_warps.txt'))
N = len(maps5.NAMES)


def builder_list(src, name, quoted):
    src = re.sub(r'//[^\n]*', '', src)
    body = re.search(name + r'\s*=\s*\{([^}]*)\}', src).group(1)
    return re.findall(r'"([^"]+)"', body) if quoted else [int(x) for x in re.findall(r'-?\d+', body)]


class Table(unittest.TestCase):
    def test_world(self):
        self.assertEqual(N, 12)
        self.assertEqual(len(set(maps5.NAMES)), N)
        self.assertEqual(maps5.MAPS5_BASE, maps4b.MAPS4B_BASE + len(maps4b.NAMES))          # 98: contiguous right behind maps4b 87..97
        self.assertEqual(tuple(api.MAP_ORDER[maps5.MAPS5_BASE:maps5.MAPS5_BASE + N]), maps5.NAMES)
        self.assertEqual([maps5.world_id(m) for m in maps5.NAMES], list(range(98, 98 + N)))
        self.assertLessEqual(len(api.LEGACY_MAP_ORDER), towns.MAX_MAPS)
        self.assertEqual(len(api.LEGACY_MAP_ORDER), 110)
        for n in maps5.NAMES:
            self.assertRegex(n, r'^[a-z0-9_]{1,32}$')
            self.assertIn(maps5.AREA[n], maps5.AREAS)
            self.assertTrue(maps5.LABEL[n])
            self.assertEqual(api.PACKS[n]['kind'], 'zone')
            self.assertIn(n, maps5.MEASURED)
            t, o, mb = maps5.MEASURED[n]
            self.assertTrue(0 < t <= 80 and 0 < o <= 700, n)                             # converter limits: 80 terrain blocks, 700 chunks
        self.assertEqual(set(maps5.MEASURED), set(maps5.NAMES))
        self.assertTrue(set(maps5.NO_MOBS) <= set(maps5.NAMES))
        self.assertEqual(sorted(maps5.AREAS), sorted(set(maps5.AREA.values())))

    def test_registered_in_api(self):
        for n in maps5.NAMES:
            self.assertIn(n, api.NO_PREBUILD)
            self.assertNotIn(n, api.PREBUILD_ORDER)                                      # never built in the background
            self.assertEqual(api.warm_after(n), [])
            self.assertIn('snd_' + n, api.AUDIO_PACKS)                                   # music + the map's monsters' sounds: automatic for every map of PACKS
        for t in ('prontera', 'prt_fild08', 'prt_fild05', 'mjolnir_11', 'moc_fild01'):
            self.assertTrue(set(api.warm_after(t)).isdisjoint(maps5.NAMES))

    def test_town_ends_are_loaded_maps_of_other_lanes(self):
        for e in maps5.TOWN_ENDS:
            self.assertNotIn(e, maps5.NAMES)
            self.assertIn(e, api.MAP_ORDER)
            self.assertLess(api.MAP_ORDER.index(e), maps5.MAPS5_BASE)

    def test_monster_maps_get_their_pack_revision(self):
        for n in maps5.MOB_MAPS:
            self.assertIn(n, mobsets.MOB_SPRITES)
            self.assertGreaterEqual(api.PACK_REV[n], 1, n)                              # w41 / MOB_PACK_REV: a pack with monster sprites is rebuilt at rev >= 2

    def test_budget_and_residency(self):
        ram = dict((n, v[2]) for n, v in maps5.MEASURED.items())
        for lane in (maps4a, maps4b, maps3, maps2):
            ram.update((n, v[2]) for n, v in lane.MEASURED.items())
        ram.update(dungeons.RAM_MB)
        od = set(maps5.NAMES)
        g = {}
        for r in WARPS:
            if r[0] != r[5]:
                g.setdefault(r[0], set()).add(r[5])
        worst, at = 0, ''
        for cur in maps5.NAMES:
            res = [m for m in od if m == cur or m in g.get(cur, ())]
            s = sum(ram[m] for m in res)
            if s > worst:
                worst, at = s, cur
        self.assertLessEqual(worst, maps5.ONDEMAND_BUDGET_MB * 10, 'resident set of %s' % at)
        self.assertEqual(sorted(maps5.resident('prt_fild09')), ['prt_fild07', 'prt_fild09', 'prt_fild10'])
        self.assertEqual(maps5.resident('prontera'), [])


class Warps(unittest.TestCase):
    def test_links_equal_the_warp_table(self):
        got = dict((k, tuple(sorted(v))) for k, v in T.links_of(WARPS).items())
        want = dict((k, tuple(sorted(v))) for k, v in maps5_data.LINKS.items())
        self.assertEqual(got, want)

    def test_every_map_reachable_from_the_loaded_maps(self):
        g = T.links_of(WARPS)
        seen = set(maps5.TOWN_ENDS)
        todo = list(seen)
        while todo:
            c = todo.pop()
            for n in g.get(c, ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        self.assertEqual(set(maps5.NAMES) - seen, set())

    def test_the_prontera_gaps_are_closed(self):
        g = T.links_of(WARPS)
        self.assertIn('prt_fild06', g.get('prontera', ()))                              # east gate (rAthena prt003) - the reported missing portal
        self.assertIn('prt_fild07', g.get('prt_fild08', ()))                            # west of the start field (prtf14-1 / prtf15-1)
        self.assertIn('prt_fild01', g.get('prt_fild02', ()))                            # the northern ring joins prt_fild01
        self.assertIn('mjolnir_11', g.get('prt_fild02', ()))                            # the real prtf012 row over the Mjolnir road
        self.assertIn('prt_fild09', g.get('moc_fild01', ()))                            # the Sograt field's west exit (mocf005)

    def test_the_novice_chain_is_walkable_by_the_links(self):
        g = T.links_of(WARPS)
        self.assertIn('new_zone01', g.get('prontera', ()))                              # bridge#nov1 (the training-ground entrance)
        self.assertIn('new_zone02', g.get('new_zone01', ()))                            # bridge#nov2
        self.assertIn('new_zone03', g.get('new_zone02', ()))                            # bridge#nov3
        self.assertIn('new_zone04', g.get('new_zone03', ()))                            # bridge#nov4
        self.assertIn('prontera', g.get('new_zone04', ()))                              # bridge#nov5 (back to Prontera)
        self.assertIn('new_zone01', g.get('new_zone02', ()))                            # bridge#nov2r (the rooms are two-way)
        self.assertIn('new_zone02', g.get('new_zone03', ()))                            # bridge#nov3r
        self.assertIn('new_zone03', g.get('new_zone04', ()))                            # bridge#nov4r
        self.assertIn('prontera', g.get('new_zone01', ()))                              # bridge#nov1r (back out early)

    def test_rathena_rows_are_the_expected_ones(self):
        names = set(w[8] for w in WARPS)
        for nm in ('prt003', 'prtf14-1', 'prtf15-1', 'prtf17', 'prtf20', 'prtf025', 'mocf005', 'mjol010',
                   'bridge#nov1', 'bridge#nov2', 'bridge#nov3', 'bridge#nov4', 'bridge#nov5'):
            self.assertIn(nm, names)

    def test_rows_use_lane_or_town_end_maps_only(self):
        ok = set(maps5.NAMES) | set(maps5.TOWN_ENDS)
        for w in WARPS:
            self.assertIn(w[0], ok)
            self.assertIn(w[5], ok)
            self.assertTrue(w[0] in maps5.NAMES or w[5] in maps5.NAMES)

    def test_total_fits_the_warp_table(self):
        n = 0
        for f in ('ro_warps.txt', 'ro_culvert_warps.txt', 'ro_dungeon_warps.txt', 'ro_jobmap_warps.txt', 'ro_maps2_warps.txt', 'ro_maps3_warps.txt', 'ro_maps4a_warps.txt', 'ro_maps4b_warps.txt', 'ro_maps5_warps.txt'):
            n += len([ln for ln in rd(ED, f).splitlines() if ln.strip() and not ln.startswith('#')])
        self.assertEqual(len(WARPS), 48)
        self.assertEqual(n, 658)
        self.assertLessEqual(n, wc.max_warps())                                          # GsvrRoMaps.MaxWarps, read from the source

    def test_chains_are_real_hops(self):
        g = T.links_of(WARPS)
        for ch in maps5.CHAINS:
            for a, b in zip(ch, ch[1:]):
                self.assertIn(b, g.get(a, ()), '%s -> %s' % (a, b))

    def test_no_game_data_words(self):
        self.assertNotRegex(rd(ED, 'ro_maps5_warps.txt').lower(), r'\.(spr|act|gat|gnd|rsw|rsm|bmp)\b')


class Builder(unittest.TestCase):
    def test_builder_tables(self):
        src = rd(ED, 'GsvrSceneBuilder.Ragnarok.cs')
        names = builder_list(src, 'RoMapNames', True)
        self.assertEqual(names, list(api.LEGACY_MAP_ORDER))
        b = maps5.MAPS5_BASE
        self.assertIn('RoMaps5Base = %d' % b, src)
        self.assertEqual(builder_list(src, 'RoMapLabels', True)[b:], [maps5.LABEL[m] for m in maps5.NAMES])
        self.assertEqual(builder_list(src, 'RoMapCluster', False)[b:], [-2] * N)
        self.assertEqual(builder_list(src, 'RoMapTerrNeed', False)[b:], [maps5.MEASURED[m][0] for m in maps5.NAMES])
        self.assertEqual(builder_list(src, 'RoMapObjNeed', False)[b:], [maps5.MEASURED[m][1] for m in maps5.NAMES])
        self.assertIn('const float RoOnDemandBudgetMB = %df;' % maps5.ONDEMAND_BUDGET_MB, src)
        self.assertIn('RoMaps5WarpsPath', src)
        self.assertIn('ro_maps5_warps.txt', src)


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.txt = rd(ED, 'ro_maps5.txt')
        cls.rows = [ln.split('#')[0].split() for ln in cls.txt.splitlines() if ln.strip() and not ln.startswith('#')]
        cls.all = [ln.split('#')[0].split() for ln in rd(ED, 'ro_mobs_all.txt').splitlines() if ln.strip() and not ln.startswith('#')]

    def kind(self, k, rows=None):
        return [r for r in (self.rows if rows is None else rows) if r[0] == k]

    def test_spawns_map_to_lane_maps_and_known_classes(self):
        mobs = set(int(r[1]) for r in self.kind('mob'))
        sp = self.kind('spawn')
        per = {}
        for r in sp:
            self.assertIn(r[9], maps5.MOB_MAPS)
            self.assertIn(int(r[1]), mobs, r)
            per[r[9]] = per.get(r[9], 0) + int(r[2])
        self.assertEqual(set(per), set(maps5.MOB_MAPS))
        self.assertTrue(all(v <= 320 for v in per.values()), per)                       # GsvrRoMobs.MaxMobs
        for n in maps5.NO_MOBS:
            self.assertNotIn(n, per)
        self.assertEqual(per['prt_fild02'], 184)
        self.assertEqual(per['new_zone03'], 45)
        self.assertEqual(len(self.kind('mob')), 37)

    def test_merged_table_holds_the_lane(self):
        spawn_all = self.kind('spawn', self.all)
        have = set(r[9] for r in spawn_all)
        for n in maps5.MOB_MAPS:
            self.assertIn(n, have, n)
        cls = len(self.kind('mob', self.all))
        self.assertEqual(cls, len(set(r[1] for r in self.kind('mob', self.all))))      # a class once
        self.assertEqual(len(self.kind('mobel', self.all)), cls)
        self.assertLess(cls, 224)                                                        # GsvrRoMobs.MaxCls (w57)
        self.assertLess(len(self.kind('drop', self.all)), 1536)                          # MaxDropRows
        self.assertLess(len(self.kind('item', self.all)), 1024)                          # MaxItems (w57)
        src = rd(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Scripts', 'GsvrRoMobs.cs')
        self.assertIn('MaxCls = 224, MaxDropRows = 1536, MaxItems = 1024, MaxSpawns = 1280', src)
        self.assertLess(len(spawn_all), 1280)                                            # MaxSpawns (w57)

    def test_no_mvps(self):
        self.assertEqual(maps5.MVPS, ())
        self.assertFalse([ln for ln in self.txt.splitlines() if ln.startswith('spawn ') and '(boss)' in ln])

    def test_merge_is_reproducible(self):
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import ro_fields_gen as F
        self.assertEqual(F.merge(ROOT), rd(ED, 'ro_mobs_all.txt'))                      # the committed merged table == a fresh merge of the repo files

    def test_sprite_sets_per_map(self):
        for n in maps5.MOB_MAPS:
            self.assertTrue(len(mobsets.MOB_SPRITES[n]) >= 2, n)
            self.assertIn(n, mobsets.DROP_ITEMS)
        for n in maps5.NO_MOBS:
            self.assertNotIn(n, mobsets.MOB_SPRITES)

    def test_mapflags_of_the_lane(self):
        fl = rd(ED, 'ro_mapflags.txt')
        for n in ('prt_fild03', 'prt_fild09', 'prt_fild10', 'prt_fild11'):
            self.assertRegex(fl, r'(?m)^mapflag %s nomemo$' % n)                        # npc/mapflag/nomemo.txt
        for n in maps5.NO_MOBS + ('new_zone03',):
            self.assertRegex(fl, r'(?m)^mapflag %s noteleport nomemo$' % n)
        for n in ('prt_fild01', 'prt_fild02', 'prt_fild06', 'prt_fild07'):
            self.assertNotRegex(fl, r'(?m)^mapflag %s ' % n)

    def test_no_game_data_words(self):
        self.assertNotRegex(self.txt.lower(), r'\.(spr|act|gat|gnd|rsw|rsm|bmp)\b')


class Generator(unittest.TestCase):
    def tree(self, d):
        files = {
            'npc/scripts_warps.conf': 'npc: npc/warps/a.txt\n',
            'npc/pre-re/scripts_warps.conf': 'npc: npc/pre-re/warps/b.txt\n',
            'npc/warps/a.txt': ('prontera,289,203,0\twarp\tprt003\t2,3,prt_fild06,27,193\n'
                                'prt_fild06,23,193,0\twarp\tprtf003\t2,3,prontera,285,203\n'
                                'new_1-1,148,112,0\twarp\tnewwarp6001a\t2,2,new_1-2,100,9\n'
                                'new_1-2,100,6,0\twarp\tnewwarp6002a\t2,2,new_1-1,144,112\n'
                                'geffen,10,10,0\twarp\tboth_ends_not_lane\t1,1,prt_fild00,5,5\n'
                                '//prt_fild01,1,1,0\twarp\tcommented\t1,1,prt_fild02,1,1\n'),
            'npc/pre-re/warps/b.txt': ('prt_fild08,16,187,0\twarp\tprtf15-1\t3,17,prt_fild07,380,186\n'
                                        'prt_fild07,385,186,0\twarp\tprtf15\t3,20,prt_fild08,20,186\n'),
            'npc/pre-re/mobs/fields/prontera.txt': ('prt_fild02,0,0\tmonster\tMandragora\t1020,70\n'
                                                    'prt_fild02,0,0\tmonster\tEclipse\t1093,1,1800000,1200000\n'),
            'npc/pre-re/jobs/novice/novice.txt': ('new_1-3,0,0\tmonster\tPoring\t1002,10\n'
                                                  'new_1-3,0,0\tmonster\tChonChon\t1011,10\n'
                                                  'new_2-3,0,0\tmonster\tCondor\t1009,10\n'),
            'db/pre-re/mob_db.yml': ('  - Id: 1020\n    AegisName: MANDRAGORA\n    Name: Mandragora\n    Level: 12\n    Hp: 405\n    Ai: 04\n    Element: Earth\n    ElementLevel: 1\n    Race: Plant\n    Size: Medium\n'
                                     '    Drops:\n      - Item: Jellopy\n        Rate: 7000\n'
                                     '  - Id: 1093\n    AegisName: ECLIPSE\n    Name: Eclipse\n    Hp: 4500\n    Ai: 21\n'
                                     '  - Id: 1002\n    AegisName: PORING\n    Name: Poring\n    Level: 1\n    Hp: 50\n    Ai: 02\n    Element: Water\n    ElementLevel: 1\n    Race: Plant\n    Size: Medium\n'
                                     '  - Id: 1011\n    AegisName: CHONCHON\n    Name: ChonChon\n    Level: 4\n    Hp: 57\n    Ai: 02\n    Element: Wind\n    ElementLevel: 1\n    Race: Insect\n    Size: Small\n'),
            'db/pre-re/item_db_usable.yml': '', 'db/pre-re/item_db_equip.yml': '',
            'db/pre-re/item_db_etc.yml': '  - Id: 909\n    AegisName: Jellopy\n    Type: Etc\n    Buy: 6\n    Weight: 10\n',
        }
        for f, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
            open(os.path.join(d, f), 'w').write(body)

    def test_lane_warps_translate_the_novice_names(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            rows = T.lane_warps(d)
        self.assertEqual([(r[0], r[1], r[5]) for r in rows],
                         [('prontera', 289, 'prt_fild06'), ('prt_fild06', 23, 'prontera'),
                          ('prt_fild08', 16, 'prt_fild07'), ('prt_fild07', 385, 'prt_fild08')])   # not-lane / commented / new_1 rows are dropped (the client clones have another layout)
        lines = T.warp_lines(rows)
        self.assertEqual(len([ln for ln in lines if ' bridge#' in ln]), 9)

    def test_mobs_on_a_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            ml, per, skipped, ids = T.mob_lines(d)
        self.assertEqual(ids, [1020, 1093, 1002, 1011])
        self.assertEqual(per, {'prt_fild02': 71, 'new_zone03': 20})
        self.assertEqual(skipped, [])
        txt = '\n'.join(ml)
        self.assertIn('spawn 1020 70 0 0 0 0 0 0 prt_fild02', txt)
        self.assertIn('spawn 1002 10 0 0 0 0 0 0 new_zone03', txt)
        self.assertIn('drop 1020 909 7000', txt)
        self.assertIn('item 909 0 6 10 0 0 0 Jellopy', txt)
        self.assertIn('mobel 1020 2 1 3 1', txt)

    def test_py_text_is_importable(self):
        src = T.py_text({'a': {'b'}}, {'prt_fild01': (1, 2, 3)})
        ns = {}
        exec(compile(src, 'maps5_data', 'exec'), ns)
        self.assertEqual(ns['LINKS'], {'a': ('b',)})
        self.assertEqual(ns['MEASURED'], {'prt_fild01': (1, 2, 3)})

    def test_flood_and_reach(self):
        walls = {(2, 0), (2, 1), (2, 2)}
        grid = (5, 3, lambda x, y: (x, y) not in walls)
        self.assertEqual(T.flood(grid, 0, 0), set((x, y) for x in (0, 1) for y in range(3)))        # a wall column splits the map
        self.assertEqual(len(T.flood(grid, 4, 1)), 6)
        self.assertEqual(T.flood(grid, 2, 1), set())                                      # a blocked start reaches nothing
        diag = (3, 3, lambda x, y: (x, y) in ((0, 0), (1, 1), (2, 2)))
        self.assertEqual(T.flood(diag, 0, 0), {(0, 0)})                                   # no corner cutting through blocked cells


@unittest.skipUnless(all(os.path.isfile(os.path.join(PACKS, 'ro__%s.pack' % m)) for m in maps5.NAMES), 'no converted maps5 packs on this machine (Mac only)')
class RealPacks(unittest.TestCase):
    def test_measured_equals_the_packs(self):
        for n in maps5.NAMES:
            d = T.tw.measure(os.path.join(PACKS, 'ro__%s.pack' % n))
            self.assertEqual((d['terr'], d['chunks'], int(round(d['mb'] * 10))), maps5.MEASURED[n], n)

    def test_warps_spawns_and_chains_against_the_packs(self):
        self.assertEqual(T.check(PACKS), 0)


@unittest.skipUnless(os.path.isdir(CLIENT), 'no owner client (Mac only)')
class RsmSurvey(unittest.TestCase):
    """every model of the lane's maps is RSM 1.x (the converter has no RSM2 parser: a client update that brings RSM2 into one of them fails here)"""
    def test_rsm_versions(self):
        from ro_conv.grf import Vfs
        from ro_conv import rofmt
        v = Vfs(CLIENT)
        bad, seen = [], {}
        for m in maps5.NAMES:
            rw = rofmt.rsw(v.read('data\\%s.rsw' % m))
            for fn in set(x['file'] for x in rw['models']):
                if fn not in seen:
                    d = v.read('data\\model\\' + fn)
                    seen[fn] = (d[4], d[5])
                if seen[fn][0] != 1:
                    bad.append((m, fn, seen[fn]))
        self.assertEqual(bad, [])
        self.assertGreater(len(seen), 20)


if __name__ == '__main__':
    unittest.main()
