"""RO maps wave 4b (docs/design/ro_maps4b.md, w54 lane "maps4b"): the Morroc desert field moc_fild19, the Sphinx (in_sphinx1-5) and the Pyramid 2F-B3 (moc_pryd02-06), 11 maps.

Table == builder == warps == data rows == generated module, registration (on demand, never prebuilt), the loading plan numbers, the MVP rows, the generator on a synthetic rAthena tree,
the real packs / RSM survey on the Mac (skipped without the owner's client). Stdlib only.

  cd companion && python3 -I test_ro_maps4b.py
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
from ro_conv import api, dungeons, jobmaps, maps2, maps3, maps4b, maps4b_data, mobsets, towns  # noqa: E402

ED = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
CLIENT = '/Volumes/Daten/ro_data/Ragnarok Online/'
PACKS = os.environ.get('RO_MAPS4B_PACKS', '/Volumes/Daten/w54/maps4b_out')


def rd(*p):
    with open(os.path.join(*p), encoding='utf-8') as fh:
        return fh.read()


def load_tool():
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    spec = importlib.util.spec_from_file_location('ro_maps4b_gen', os.path.join(ROOT, 'tools', 'ro_maps4b_gen.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


T = load_tool()
WARPS = T.m2.parse_rows(rd(ED, 'ro_maps4b_warps.txt'))
N = len(maps4b.NAMES)


def builder_list(src, name, quoted):
    src = re.sub(r'//[^\n]*', '', src)
    body = re.search(name + r'\s*=\s*\{([^}]*)\}', src).group(1)
    return re.findall(r'"([^"]+)"', body) if quoted else [int(x) for x in re.findall(r'-?\d+', body)]


class Table(unittest.TestCase):
    def test_world(self):
        self.assertEqual(N, 11)
        self.assertEqual(len(set(maps4b.NAMES)), N)
        self.assertEqual(maps4b.MAPS4B_BASE, len(towns.NAMES) + 4 + 12 + 7 + len(maps2.NAMES) + len(maps3.NAMES) + 12)          # 87: w55 integration, contiguous right behind the 12 maps4a maps (75..86)
        self.assertEqual(tuple(api.MAP_ORDER[maps4b.MAPS4B_BASE:maps4b.MAPS4B_BASE + N]), maps4b.NAMES)
        self.assertEqual([maps4b.world_id(m) for m in maps4b.NAMES], list(range(87, 87 + N)))
        self.assertEqual(maps4b.PLANNED_BASE, maps4b.MAPS4B_BASE)                        # w55: the gap plan is dropped, maps4b follows maps4a contiguously
        self.assertLessEqual(len(api.LEGACY_MAP_ORDER), towns.MAX_MAPS)                   # ids above 254 are extended (docs/ro_map_limit.md)
        self.assertEqual(len(api.LEGACY_MAP_ORDER), 110)
        for n in maps4b.NAMES:
            self.assertRegex(n, r'^[a-z0-9_]{1,32}$')
            self.assertIn(maps4b.AREA[n], maps4b.AREAS)
            self.assertTrue(maps4b.LABEL[n])
            self.assertEqual(api.PACKS[n]['kind'], 'zone')
            self.assertIn(n, maps4b.MEASURED)
            t, o, mb = maps4b.MEASURED[n]
            self.assertTrue(0 < t <= 80 and 0 < o <= 700, n)                             # converter limits: 80 terrain blocks, 700 chunks
        self.assertEqual(set(maps4b.MEASURED), set(maps4b.NAMES))
        self.assertTrue(set(maps4b.NO_MOBS) <= set(maps4b.NAMES))
        self.assertEqual(sorted(maps4b.AREAS), sorted(set(maps4b.AREA.values())))

    def test_registered_in_api(self):
        for n in maps4b.NAMES:
            self.assertIn(n, api.NO_PREBUILD)
            self.assertNotIn(n, api.PREBUILD_ORDER)                                      # never built in the background
            self.assertEqual(api.warm_after(n), [])
            self.assertIn('snd_' + n, api.AUDIO_PACKS)                                   # music + the map's monsters' sounds: automatic for every map of PACKS
        for t in ('prontera', 'geffen', 'morocc', 'moc_ruins'):
            self.assertTrue(set(api.warm_after(t)).isdisjoint(maps4b.NAMES))

    def test_town_ends_are_loaded_maps_of_other_lanes(self):
        for e in maps4b.TOWN_ENDS:
            self.assertNotIn(e, maps4b.NAMES)
            self.assertIn(e, api.MAP_ORDER)
            self.assertLess(api.MAP_ORDER.index(e), maps4b.MAPS4B_BASE)
        self.assertIn('moc_pryd01', jobmaps.NAMES)
        self.assertIn('moc_prydb1', jobmaps.NAMES)

    def test_pyramid_one_gets_its_monsters_and_a_pack_rebuild(self):
        self.assertIn('moc_pryd01', mobsets.MOB_SPRITES)
        self.assertGreaterEqual(api.PACK_REV['moc_pryd01'], 1)                           # the w41 job map's pack is rebuilt with the Familiar + Poporing sprites
        for n in maps4b.NAMES:
            if n not in maps4b.NO_MOBS:
                self.assertGreaterEqual(api.PACK_REV[n], 1, n)

    def test_budget_and_residency(self):
        ram = dict((n, v[2]) for n, v in maps4b.MEASURED.items())
        ram.update((n, v[2]) for n, v in maps3.MEASURED.items())
        ram.update((n, v[2]) for n, v in maps2.MEASURED.items())
        ram.update(dungeons.RAM_MB)
        od = set(maps4b.NAMES)
        g = {}
        for r in WARPS:
            if r[0] != r[5]:
                g.setdefault(r[0], set()).add(r[5])
        worst, at = 0, ''
        for cur in maps4b.NAMES:
            res = [m for m in od if m == cur or m in g.get(cur, ())]
            s = sum(ram[m] for m in res)
            if s > worst:
                worst, at = s, cur
        self.assertLessEqual(worst, maps4b.ONDEMAND_BUDGET_MB * 10, 'resident set of %s' % at)
        self.assertEqual(sorted(maps4b.resident('moc_pryd03')), ['moc_pryd02', 'moc_pryd03', 'moc_pryd04'])
        self.assertEqual(maps4b.resident('morocc'), [])


class Warps(unittest.TestCase):
    def test_links_equal_the_warp_table(self):
        got = dict((k, tuple(sorted(v))) for k, v in T.links_of(WARPS).items())
        want = dict((k, tuple(sorted(v))) for k, v in maps4b_data.LINKS.items())
        self.assertEqual(got, want)

    def test_every_warp_has_a_way_back(self):
        g = T.links_of(WARPS)
        for a, bs in g.items():
            for b in bs:
                self.assertIn(a, g.get(b, ()), '%s -> %s has no way back' % (a, b))

    def test_every_map_reachable_from_the_loaded_maps(self):
        g = T.links_of(WARPS)
        seen = set(maps4b.TOWN_ENDS)
        todo = list(seen)
        while todo:
            c = todo.pop()
            for n in g.get(c, ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        self.assertEqual(set(maps4b.NAMES) - seen, set())

    def test_the_two_pyramid_parts_are_separate_like_in_rathena(self):
        g = T.links_of(WARPS)
        self.assertNotIn('moc_pryd05', g.get('moc_pryd04', ()))                          # no road from floors 1-4 to the basement chain except through moc_prydb1
        self.assertIn('moc_prydb1', g['moc_pryd05'])
        self.assertIn('moc_pryd01', g['moc_pryd02'])

    def test_no_synthetic_rows(self):
        self.assertFalse([w for w in WARPS if 'bridge#' in w[8]])                        # every road is a plain rAthena warp
        self.assertEqual(len(WARPS), 42)

    def test_rathena_rows_are_the_expected_ones(self):
        names = set(w[8] for w in WARPS)
        for nm in ('moc004', 'moc007', 'mocf004', 'mocf018', 'mocf019', 'sphx001', 'sphx01', 'sphx01-1', 'sphx02', 'sphx05', 'sphx06', 'sphx06-1', 'sphx08-6', 'mocp01', 'mocp01-1', 'mocp03',
                   'mocp04', 'mocp07-1', 'mocp08', 'mocp08-1', 'mocp09', 'mocp09-1'):
            self.assertIn(nm, names)

    def test_rows_use_lane_or_town_end_maps_only(self):
        ok = set(maps4b.NAMES) | set(maps4b.TOWN_ENDS)
        for w in WARPS:
            self.assertIn(w[0], ok)
            self.assertIn(w[5], ok)
            self.assertTrue(w[0] in maps4b.NAMES or w[5] in maps4b.NAMES)

    def test_total_fits_the_warp_table(self):
        n = 0
        for f in ('ro_warps.txt', 'ro_culvert_warps.txt', 'ro_dungeon_warps.txt', 'ro_jobmap_warps.txt', 'ro_maps2_warps.txt', 'ro_maps3_warps.txt', 'ro_maps4a_warps.txt', 'ro_maps4b_warps.txt', 'ro_maps5_warps.txt'):
            n += len([ln for ln in rd(ED, f).splitlines() if ln.strip() and not ln.startswith('#')])
        self.assertEqual(n, 658)
        self.assertLessEqual(n, wc.max_warps())                                          # GsvrRoMaps.MaxWarps, read from the source

    def test_chains_are_real_hops(self):
        g = T.links_of(WARPS)
        for ch in maps4b.CHAINS:
            for a, b in zip(ch, ch[1:]):
                self.assertIn(b, g.get(a, ()), '%s -> %s' % (a, b))


class Builder(unittest.TestCase):
    def test_builder_tables(self):
        src = rd(ED, 'GsvrSceneBuilder.Ragnarok.cs')
        names = builder_list(src, 'RoMapNames', True)
        self.assertEqual(names, list(api.LEGACY_MAP_ORDER))                                # the static table keeps every legacy id; wave A appends the rest at build time
        b = maps4b.MAPS4B_BASE
        self.assertIn('RoMaps4bBase = %d' % b, src)
        self.assertEqual(builder_list(src, 'RoMapLabels', True)[b:b + N], [maps4b.LABEL[m] for m in maps4b.NAMES])
        self.assertEqual(builder_list(src, 'RoMapCluster', False)[b:b + N], [-2] * N)
        self.assertEqual(builder_list(src, 'RoMapTerrNeed', False)[b:b + N], [maps4b.MEASURED[m][0] for m in maps4b.NAMES])
        self.assertEqual(builder_list(src, 'RoMapObjNeed', False)[b:b + N], [maps4b.MEASURED[m][1] for m in maps4b.NAMES])
        self.assertIn('const float RoOnDemandBudgetMB = %df;' % maps4b.ONDEMAND_BUDGET_MB, src)
        self.assertIn('RoMaps4bWarpsPath', src)
        self.assertIn('ro_maps4b_warps.txt', src)


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.txt = rd(ED, 'ro_maps4b.txt')
        cls.rows = [ln.split('#')[0].split() for ln in cls.txt.splitlines() if ln.strip() and not ln.startswith('#')]
        cls.all = [ln.split('#')[0].split() for ln in rd(ED, 'ro_mobs_all.txt').splitlines() if ln.strip() and not ln.startswith('#')]

    def kind(self, k, rows=None):
        return [r for r in (self.rows if rows is None else rows) if r[0] == k]

    def test_spawns_map_to_lane_maps_and_known_classes(self):
        mobs = set(int(r[1]) for r in self.kind('mob'))
        sp = self.kind('spawn')
        per = {}
        for r in sp:
            self.assertIn(r[9], maps4b.MOB_MAPS)
            self.assertIn(int(r[1]), mobs, r)
            per[r[9]] = per.get(r[9], 0) + int(r[2])
        self.assertEqual(set(per), set(n for n in maps4b.MOB_MAPS if n not in maps4b.NO_MOBS))
        self.assertTrue(all(v <= 320 for v in per.values()), per)                       # GsvrRoMobs.MaxMobs
        for n in maps4b.NO_MOBS:
            self.assertNotIn(n, per)
        self.assertEqual(per['moc_pryd01'], 70)                                          # Familiar 50 + Poporing 20 (the Pyramid 1F rows of moc_pryd.txt)

    def test_mvps(self):
        by = dict((int(r[1]), int(r[3])) for r in self.kind('mob'))
        for mid, mp in maps4b.MVPS:
            self.assertIn(mid, by)
            self.assertEqual(len([r for r in self.kind('spawn') if int(r[1]) == mid and r[9] == mp]), 1, mid)
        boss = set(int(ln.split()[1]) for ln in self.txt.splitlines() if ln.startswith('spawn ') and '(boss)' in ln)
        self.assertEqual(boss, set(dict(maps4b.MVPS)))                                   # the only boss_monster rows of the lane are the three MVPs
        dg = rd(ED, 'ro_dungeons.txt')
        for mid, mp in maps4b.MVPS:
            self.assertRegex(dg, r'(?m)^mvp %d %s ' % (mid, mp))
            self.assertRegex(dg, r'(?m)^mvpexp %d \d+' % mid)
            self.assertRegex(dg, r'(?m)^mvpdrop %d \d+ \d+' % mid)
        self.assertRegex(dg, r'(?m)^mvpexp 1157 57495$')                                 # Pharaoh
        self.assertRegex(dg, r'(?m)^mvpexp 1038 35750$')                                 # Osiris
        self.assertRegex(dg, r'(?m)^mvpexp 1511 43632$')                                 # Amon Ra
        self.assertEqual(len(re.findall(r'(?m)^mvp \d+ ', dg)), 13)                      # 2 dungeon lane + 5 (w52) + 3 (w53) + 3 (w54) = 13 <= GsvrRoDungeon.SlotN
        src = rd(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Scripts', 'GsvrRoDungeon.cs')
        self.assertIn('SlotN = 16;', src)

    def test_merged_table_holds_the_lane(self):
        spawn_all = self.kind('spawn', self.all)
        have = set(r[9] for r in spawn_all)
        for n in maps4b.MOB_MAPS:
            if n not in maps4b.NO_MOBS:
                self.assertIn(n, have, n)
        cls = len(self.kind('mob', self.all))
        self.assertEqual(cls, len(set(r[1] for r in self.kind('mob', self.all))))      # a class once
        self.assertEqual(len(self.kind('mobel', self.all)), cls)
        self.assertLess(cls, 224)                                                        # GsvrRoMobs.MaxCls (w57 maps5)
        self.assertLess(len(self.kind('drop', self.all)), 1536)                          # MaxDropRows
        self.assertLess(len(self.kind('item', self.all)), 1024)                          # MaxItems (w57 maps5)
        src = rd(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Scripts', 'GsvrRoMobs.cs')
        self.assertIn('MaxCls = 224, MaxDropRows = 1536, MaxItems = 1024, MaxSpawns = 1280', src)
        self.assertLess(len(spawn_all), 1280)                                            # MaxSpawns (w57 maps5: 1024 -> 1280)

    def test_merge_is_reproducible(self):
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import ro_fields_gen as F
        self.assertEqual(F.merge(ROOT), rd(ED, 'ro_mobs_all.txt'))                      # the committed merged table == a fresh merge of the repo files

    def test_sprite_sets_per_map(self):
        for n in maps4b.MOB_MAPS:
            self.assertTrue(len(mobsets.MOB_SPRITES[n]) >= 2, n)
            self.assertIn(n, mobsets.DROP_ITEMS)
        self.assertNotIn('moc_fild19', mobsets.MOB_SPRITES)
        self.assertIn('pharaoh', mobsets.MOB_SPRITES['in_sphinx5'])
        self.assertIn('osiris', mobsets.MOB_SPRITES['moc_pryd04'])
        self.assertIn('amon_ra', mobsets.MOB_SPRITES['moc_pryd06'])

    def test_mapflags_of_the_lane(self):
        fl = rd(ED, 'ro_mapflags.txt')
        for n in maps4b.NAMES:
            if n == 'moc_fild19':
                self.assertNotRegex(fl, r'(?m)^mapflag moc_fild19 ')                      # a plain field: no flag in rAthena's mapflag files
            else:
                self.assertRegex(fl, r'(?m)^mapflag %s [a-z ]*nomemo' % n)               # npc/mapflag/nomemo.txt lists in_sphinx1-5 + moc_pryd02-06

    def test_no_game_data_words(self):
        self.assertNotRegex(self.txt.lower(), r'\.(spr|act|gat|gnd|rsw|rsm|bmp)\b')


class Generator(unittest.TestCase):
    def tree(self, d):
        files = {
            'npc/scripts_warps.conf': 'npc: npc/warps/a.txt\n',
            'npc/pre-re/scripts_warps.conf': '',
            'npc/warps/a.txt': ('moc_fild19,98,99,0\twarp\tmocf019\t1,1,in_sphinx1,288,9\n'
                                'in_sphinx1,288,6,0\twarp\tsphx001\t5,1,moc_fild19,100,99\n'
                                'in_sphinx5,11,16,0\twarp\tsphx07\t3,1,in_sphinx5,189,181\n'
                                'moc_pryd01,10,195,0\twarp\tmocp01\t5,2,moc_pryd02,10,192\n'
                                'moc_pryd01,195,9,0\twarp\tmocp001\t2,5,moc_ruins,60,161\n'
                                'moc_prydb1,100,104,0\twarp\tmocp10\t5,2,moc_prydb1,100,74\n'
                                'geffen,10,10,0\twarp\tboth_ends_not_lane\t1,1,prt_fild00,5,5\n'
                                '//in_sphinx2,1,1,0\twarp\tcommented\t1,1,in_sphinx1,1,1\n'),
            'npc/pre-re/mobs/dungeons/in_sphinx.txt': ('in_sphinx1,0,0\tmonster\tZombie\t1015,5,5000,2000\n'
                                                       'in_sphinx5,0,0,0,0\tboss_monster\tPharaoh\t1157,1,3600000,600000,1\n'),
            'npc/pre-re/mobs/dungeons/moc_pryd.txt': ('moc_pryd01,0,0\tmonster\tZombie\t1015,50\n'
                                                      'moc_pryd04,0,0,0,0\tboss_monster\tBig Boss\t1999,1,7200000,600000,1\n'),
            'db/pre-re/mob_db.yml': ('  - Id: 1015\n    AegisName: ZOMBIE\n    Name: Zombie\n    Level: 15\n    Hp: 534\n    Ai: 04\n    Element: Undead\n    ElementLevel: 1\n    Race: Undead\n    Size: Medium\n'
                                     '    Drops:\n      - Item: Jellopy\n        Rate: 7000\n'
                                     '  - Id: 1157\n    AegisName: PHARAOH\n    Name: Pharaoh\n    Hp: 445997\n    Ai: 21\n    Modes:\n      Mvp: true\n'
                                     '  - Id: 1999\n    AegisName: BIG_BOSS\n    Name: Big Boss\n    Hp: 900000\n    Ai: 21\n'),
            'db/pre-re/item_db_usable.yml': '', 'db/pre-re/item_db_equip.yml': '',
            'db/pre-re/item_db_etc.yml': '  - Id: 909\n    AegisName: Jellopy\n    Type: Etc\n    Buy: 6\n    Weight: 10\n',
        }
        for f, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
            open(os.path.join(d, f), 'w').write(body)

    def test_lane_warps(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            rows = T.lane_warps(d)
        self.assertEqual([(r[0], r[1], r[5]) for r in rows], [('moc_fild19', 98, 'in_sphinx1'), ('in_sphinx1', 288, 'moc_fild19'), ('in_sphinx5', 11, 'in_sphinx5'), ('moc_pryd01', 10, 'moc_pryd02')])   # not-lane / commented / job-map-only rows are dropped
        lines = T.warp_lines(rows)
        self.assertEqual(len([ln for ln in lines if ' bridge#' in ln]), 0)
        self.assertEqual(T.links_of(rows)['moc_fild19'], {'in_sphinx1'})
        self.assertNotIn('in_sphinx5', T.links_of(rows))                                 # a same-map warp is no link

    def test_mobs_and_the_boss_rule_on_a_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            ml, per, skipped, ids = T.mob_lines(d)
        self.assertEqual(ids, [1015, 1157])
        self.assertEqual(per, {'in_sphinx1': 5, 'moc_pryd01': 50, 'in_sphinx5': 1})
        self.assertEqual(skipped, [('moc_pryd04', 1999, 'boss HP 900000')])              # a boss above the HP cap that is no listed MVP is skipped, listed; Pharaoh (ALLOW_BOSS) is kept
        txt = '\n'.join(ml)
        self.assertIn('spawn 1015 5 0 0 0 0 5000 2000 in_sphinx1', txt)
        self.assertIn('spawn 1157 1 0 0 0 0 3600000 600000 in_sphinx5', txt)
        self.assertIn('drop 1015 909 7000', txt)
        self.assertIn('item 909 0 6 10 0 0 0 Jellopy', txt)
        self.assertIn('mobel 1015 9 1 1 1', txt)

    def test_py_text_is_importable(self):
        src = T.py_text({'a': {'b'}}, {'moc_fild19': (1, 2, 3)})
        ns = {}
        exec(compile(src, 'maps4b_data', 'exec'), ns)
        self.assertEqual(ns['LINKS'], {'a': ('b',)})
        self.assertEqual(ns['MEASURED'], {'moc_fild19': (1, 2, 3)})

    def test_flood_and_reach(self):
        walls = {(2, 0), (2, 1), (2, 2)}
        grid = (5, 3, lambda x, y: (x, y) not in walls)
        self.assertEqual(T.flood(grid, 0, 0), set((x, y) for x in (0, 1) for y in range(3)))        # a wall column splits the map
        self.assertEqual(len(T.flood(grid, 4, 1)), 6)
        self.assertEqual(T.flood(grid, 2, 1), set())                                      # a blocked start reaches nothing
        diag = (3, 3, lambda x, y: (x, y) in ((0, 0), (1, 1), (2, 2)))
        self.assertEqual(T.flood(diag, 0, 0), {(0, 0)})                                   # no corner cutting through blocked cells


@unittest.skipUnless(all(os.path.isfile(os.path.join(PACKS, 'ro__%s.pack' % m)) for m in list(maps4b.NAMES) + list(maps4b.TOWN_ENDS)), 'no converted maps4b packs on this machine (Mac only)')
class RealPacks(unittest.TestCase):
    def test_measured_equals_the_packs(self):
        for n in maps4b.NAMES:
            d = T.tw.measure(os.path.join(PACKS, 'ro__%s.pack' % n))
            self.assertEqual((d['terr'], d['chunks'], int(round(d['mb'] * 10))), maps4b.MEASURED[n], n)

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
        for m in maps4b.NAMES:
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
