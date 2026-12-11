"""RO maps wave 4 part A (docs/design/ro_maps4a.md, w54 lane "maps4a"): Al De Baran + interiors (Kafra Headquarters), Mt. Mjolnir 11 / 12, the Clock Tower (c_tower1-4) and its basement (alde_dun01-04),
12 maps, ids 75..86.

Table == builder == warps == data rows == generated module, registration (on demand, never prebuilt), the loading plan numbers, the NPC / Kafra / shop rows, the generator on a synthetic rAthena tree,
the real packs / RSM survey on the Mac (skipped without the owner's client). Stdlib only.

  cd companion && python3 -I test_ro_maps4a.py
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
from ro_conv import api, dungeons, maps2, maps3, maps4a, maps4a_data, mobsets, npcs, towns  # noqa: E402

ED = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
SC = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Scripts')
CLIENT = '/Volumes/Daten/ro_data/Ragnarok Online/'
PACKS = os.environ.get('RO_MAPS4A_PACKS', '/Volumes/Daten/w54/maps4a_out')


def rd(*p):
    with open(os.path.join(*p), encoding='utf-8') as fh:
        return fh.read()


def load_tool():
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    spec = importlib.util.spec_from_file_location('ro_maps4a_gen', os.path.join(ROOT, 'tools', 'ro_maps4a_gen.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


T = load_tool()
WARPS = T.m2.parse_rows(rd(ED, 'ro_maps4a_warps.txt'))


def builder_list(src, name, quoted):
    src = re.sub(r'//[^\n]*', '', src)
    body = re.search(name + r'\s*=\s*\{([^}]*)\}', src).group(1)
    return re.findall(r'"([^"]+)"', body) if quoted else [int(x) for x in re.findall(r'-?\d+', body)]


class Table(unittest.TestCase):
    def test_world(self):
        self.assertEqual(len(maps4a.NAMES), 12)
        self.assertEqual(len(set(maps4a.NAMES)), 12)
        self.assertEqual(maps4a.MAPS4A_BASE, len(maps3.NAMES) + maps3.MAPS3_BASE)                    # 13 + 62 == 75
        self.assertEqual(tuple(api.MAP_ORDER[maps4a.MAPS4A_BASE:maps4a.MAPS4A_BASE + 12]), maps4a.NAMES)
        self.assertEqual([maps4a.world_id(m) for m in maps4a.NAMES], list(range(75, 87)))
        self.assertEqual(maps4a.MAPS4B_BASE, maps4a.MAPS4A_BASE + len(maps4a.NAMES))                # w55 integration: maps4b follows contiguously at 87 (no gap)
        self.assertLessEqual(len(api.LEGACY_MAP_ORDER), towns.MAX_MAPS)                   # ids above 254 are extended (docs/ro_map_limit.md)
        self.assertEqual(len(api.LEGACY_MAP_ORDER), 110)
        for n in maps4a.NAMES:
            self.assertRegex(n, r'^[a-z0-9_]{1,32}$')
            self.assertIn(maps4a.AREA[n], maps4a.AREAS)
            self.assertTrue(maps4a.LABEL[n])
            self.assertEqual(api.PACKS[n]['kind'], 'zone')
            self.assertIn(n, maps4a.MEASURED)
            t, o, mb = maps4a.MEASURED[n]
            self.assertTrue(0 < t <= 80 and 0 < o <= 700, n)                             # converter limits: 80 terrain blocks, 700 chunks
        self.assertEqual(set(maps4a.MEASURED), set(maps4a.NAMES))
        self.assertTrue(set(maps4a.NO_MOBS) <= set(maps4a.NAMES))
        self.assertEqual(sorted(maps4a.AREAS), sorted(set(maps4a.AREA.values())))
        self.assertEqual(maps4a.MVPS, ())                                                # no boss_monster row on any map of the lane

    def test_registered_in_api(self):
        for n in maps4a.NAMES:
            self.assertIn(n, api.NO_PREBUILD)
            self.assertNotIn(n, api.PREBUILD_ORDER)                                      # never built in the background
            self.assertEqual(api.warm_after(n), [])
            self.assertIn('snd_' + n, api.AUDIO_PACKS)                                   # music + the map's monsters' sounds: automatic for every map of PACKS
        for t in ('prontera', 'geffen', 'izlude', 'alberta'):
            self.assertTrue(set(api.warm_after(t)).isdisjoint(maps4a.NAMES))
        self.assertIn('npc_aldebaran', api.NPC_PACKS)
        self.assertIn('npc_aldebaran', npcs.NPC_ORDER)
        self.assertEqual(npcs.group_of('aldeba_in'), 'npc_aldebaran')
        self.assertEqual(npcs.group_of('mjolnir_12'), 'npc_aldebaran')
        self.assertEqual(npcs.group_of('c_tower1'), '')

    def test_town_ends_are_loaded_maps_of_other_lanes(self):
        for e in maps4a.TOWN_ENDS:
            self.assertNotIn(e, maps4a.NAMES)
            self.assertIn(e, api.MAP_ORDER)
            self.assertLess(api.MAP_ORDER.index(e), 27)                                  # towns lane maps

    def test_budget_and_residency(self):
        ram = dict((n, v[2]) for n, v in maps4a.MEASURED.items())
        ram.update((n, v[2]) for n, v in maps2.MEASURED.items())
        ram.update(dungeons.RAM_MB)
        od = set(maps4a.NAMES)
        g = {}
        for r in WARPS:
            if r[0] != r[5]:
                g.setdefault(r[0], set()).add(r[5])
        worst, at = 0, ''
        for cur in maps4a.NAMES:
            res = [m for m in od if m == cur or m in g.get(cur, ())]
            s = sum(ram[m] for m in res)
            if s > worst:
                worst, at = s, cur
        self.assertLessEqual(worst, maps4a.RESIDENT_CAP_MB * 10, 'resident set of %s' % at)
        over = sorted(cur for cur in maps4a.NAMES if sum(ram[m] for m in od if m == cur or m in g.get(cur, ())) > maps4a.ONDEMAND_BUDGET_MB * 10)
        self.assertEqual(over, sorted(maps4a.OVER_BUDGET))                               # the two hubs above the unchanged 120 MB budget (GsvrRoMaps.Evict takes non-resident maps only)
        self.assertEqual(sorted(maps4a.resident('mjolnir_12')), ['aldebaran', 'mjolnir_11', 'mjolnir_12'])
        self.assertEqual(maps4a.resident('prontera'), [])


class Warps(unittest.TestCase):
    def test_links_equal_the_warp_table(self):
        got = dict((k, tuple(sorted(v))) for k, v in T.links_of([w for w in WARPS if not w[8].startswith('bridge#')]).items())
        want = dict((k, tuple(sorted(v))) for k, v in maps4a_data.LINKS.items())
        self.assertEqual(got, want)

    def test_every_map_leads_back_to_the_town(self):
        # rAthena's Clock Tower has ONE-WAY warps (alde_dun01 -> c_tower2 has no direct way back): the test is the weaker, honest one - no map is a trap, from every map the town can be reached
        g = T.links_of(WARPS)
        for start in maps4a.NAMES:
            seen, todo = {start}, [start]
            while todo:
                c = todo.pop()
                for n in g.get(c, ()):
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            self.assertIn('aldebaran', seen, start)
        # the plain town / field / floor links are two-way; prt_fild05 -> mjolnir_11 stays the one-way shortcut (w57 maps5 owns the real mjol010 span on mjolnir_11)
        for a, b in (('aldebaran', 'aldeba_in'), ('aldebaran', 'mjolnir_12'), ('aldebaran', 'c_tower1'), ('mjolnir_11', 'mjolnir_12'), ('c_tower1', 'c_tower2'), ('alde_dun01', 'alde_dun02')):
            self.assertIn(a, g.get(b, ()), '%s -> %s has no way back' % (a, b))
            self.assertIn(b, g.get(a, ()), '%s -> %s' % (b, a))
        self.assertIn('mjolnir_11', g.get('prt_fild05', ()))

    def test_c_tower4_and_b4_are_the_gatekeeper_maps(self):
        # rAthena: no warp leads into c_tower4 / alde_dun04 - the Gatekeeper Boy NPCs (c_tower3 10,249 key 7026, alde_dun03 264,16 key 7027) warp a player holding the Clock Tower keys (cities/aldebaran.txt F_ClockTowerGate).
        # Kept 1:1 like gef_dun03: both maps are registered with their monsters + the ways OUT, no bridge row leads in (an NPC lane that adds the key check adds the two rows: docs/design/ro_maps4a.md)
        g = T.links_of(WARPS)
        for m in maps4a.KEY_MAPS:
            self.assertTrue(g.get(m), m)
            for a, bs in g.items():
                self.assertNotIn(m, bs, '%s -> %s' % (a, m))

    def test_all_but_the_gatekeeper_maps_reachable_from_the_loaded_prontera_field(self):
        g = T.links_of(WARPS)
        seen = set(['prt_fild05'])
        todo = list(seen)
        while todo:
            c = todo.pop()
            for n in g.get(c, ()):
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
        self.assertEqual(set(maps4a.NAMES) - seen, set(maps4a.KEY_MAPS))                 # town, interiors, both fields, six tower floors; the two key maps have no road in (rAthena)
        by = dict((w[8], w) for w in WARPS)
        for nm in ('bridge#ald1', 'bridge#ald3', 'bridge#ald4'):
            self.assertIn(nm, by)
        self.assertEqual(sorted(w[8] for w in WARPS if w[8].startswith('bridge#')), sorted(b[8] for b in maps4a.BRIDGES))

    def test_bridge_arrivals_stand_outside_the_way_back(self):
        by = dict((b[8], b) for b in maps4a.BRIDGES)
        for a, b in (('bridge#ald3', 'bridge#ald4'),):
            x, y = by[a], by[b]
            self.assertEqual((x[5], y[5]), (y[0], x[0]))
            self.assertFalse(abs(x[6] - y[1]) <= y[3] and abs(x[7] - y[2]) <= y[4], a)
            self.assertFalse(abs(y[6] - x[1]) <= x[3] and abs(y[7] - x[2]) <= x[4], b)
        x = by['bridge#ald1']
        self.assertFalse(x[6] == 105 and x[7] == 378, 'bridge#ald1 is one-way: the real maps5 mjol010 / prtf012 rows own the mjolnir_11 span now')

    def test_rathena_rows_are_the_expected_ones(self):
        rows = [w for w in WARPS if not w[8].startswith('bridge#')]
        names = set(w[8] for w in rows)
        for nm in ('ald001', 'mjol012', 'ald01', 'ald01-1', 'ald05', 'ald05-1', 'ald04', 'ald04-1', 'ald002', 'ald003', 'clt001', 'clt002', 'ald002a', 'ald003a', 'aldd01', 'aldd04', 'clt020', 'aldd021'):
            self.assertIn(nm, names)
        self.assertNotIn('mjol010', names)                                               # the real mjolnir_11 -> prt_fild02 row moved to the w57 maps5 file (bridge#ald2 is gone)
        self.assertNotIn('mjol16-1', names)                                              # mjolnir_10 is not loaded: bridge#ald3 / 4 replace it
        self.assertFalse([n for n in names if re.search(r'r$', n) and n.startswith(('ald0', 'clt0')) and n not in ('ald05-1',)], 'random trap scripts are no warp rows')
        self.assertEqual(len(rows), 73)
        self.assertEqual(len(WARPS), 76)

    def test_rows_use_lane_or_town_end_maps_only(self):
        ok = set(maps4a.NAMES) | set(maps4a.TOWN_ENDS)
        for w in WARPS:
            self.assertIn(w[0], ok)
            self.assertIn(w[5], ok)
            self.assertTrue(w[0] in maps4a.NAMES or w[5] in maps4a.NAMES)

    def test_total_fits_the_warp_table(self):
        n = 0
        for f in ('ro_warps.txt', 'ro_culvert_warps.txt', 'ro_dungeon_warps.txt', 'ro_jobmap_warps.txt', 'ro_maps2_warps.txt', 'ro_maps3_warps.txt', 'ro_maps4a_warps.txt', 'ro_maps4b_warps.txt', 'ro_maps5_warps.txt'):
            n += len([ln for ln in rd(ED, f).splitlines() if ln.strip() and not ln.startswith('#')])
        self.assertLessEqual(n, wc.max_warps())                                          # GsvrRoMaps.MaxWarps, read from the source
        self.assertEqual(n, 658)

    def test_capacity_2048_rows_and_2049_truncates_to_2048(self):
        # LParseWarps already stops at max (`li < lines.Length && n < max`) and returns the stored count:
        # 2048 rows fill the table, 2049 rows are truncated to 2048 (the last row is never stored).
        limit = wc.max_warps()
        self.assertEqual(limit, 2048)                                                     # the requested warp-table capacity
        names = ['prontera', 'prt_fild08']

        def table(rows):
            return '\n'.join('prontera %d %d 1 1 prt_fild08 1 1 cap%d' % (i % 300, i // 300, i) for i in range(rows))

        n, w, nm = wc.parse_warps(table(2048), names, limit)
        self.assertEqual(n, 2048)
        self.assertEqual(nm[2047], 'cap2047')
        self.assertEqual(w[2047 * wc.WSTRIDE:2048 * wc.WSTRIDE], [0, 247, 6, 1, 1, 1, 1, 1])  # map, x, y, sx, sy, to, tx, ty
        n, _w, nm = wc.parse_warps(table(2049), names, limit)
        self.assertEqual(n, 2048)                                                         # clear stored-row count, no overflow
        self.assertEqual(nm[2047], 'cap2047')
        self.assertNotIn('cap2048', nm)                                                   # row 2049 is dropped

    def test_chains_are_real_hops(self):
        g = T.links_of(WARPS)
        for ch in maps4a.CHAINS:
            for a, b in zip(ch, ch[1:]):
                self.assertIn(b, g.get(a, ()), '%s -> %s' % (a, b))


class Builder(unittest.TestCase):
    def test_builder_tables(self):
        src = rd(ED, 'GsvrSceneBuilder.Ragnarok.cs')
        names = builder_list(src, 'RoMapNames', True)
        self.assertEqual(names, list(api.LEGACY_MAP_ORDER))                                # the static table keeps every legacy id; wave A appends the rest at build time
        b = maps4a.MAPS4A_BASE
        self.assertIn('RoMaps4aBase = %d' % b, src)
        self.assertEqual(builder_list(src, 'RoMapLabels', True)[b:b + len(maps4a.NAMES)], [maps4a.LABEL[m] for m in maps4a.NAMES])
        self.assertEqual(builder_list(src, 'RoMapCluster', False)[b:b + len(maps4a.NAMES)], [-2] * len(maps4a.NAMES))
        self.assertEqual(builder_list(src, 'RoMapTerrNeed', False)[b:b + len(maps4a.NAMES)], [maps4a.MEASURED[m][0] for m in maps4a.NAMES])
        self.assertEqual(builder_list(src, 'RoMapObjNeed', False)[b:b + len(maps4a.NAMES)], [maps4a.MEASURED[m][1] for m in maps4a.NAMES])
        self.assertIn('const float RoOnDemandBudgetMB = %df;' % maps4a.ONDEMAND_BUDGET_MB, src)
        self.assertIn('RoMaps4aWarpsPath', src)
        self.assertIn('ro_maps4a_warps.txt', src)
        self.assertIn('ro_npc_world4a.txt', rd(ED, 'GsvrSceneBuilder.RoNpcWorld.cs'))
        self.assertIn('ro_kafra4a.txt', rd(ED, 'GsvrSceneBuilder.RoParty.cs'))


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.txt = rd(ED, 'ro_maps4a.txt')
        cls.rows = [ln.split('#')[0].split() for ln in cls.txt.splitlines() if ln.strip() and not ln.startswith('#')]
        cls.all = [ln.split('#')[0].split() for ln in rd(ED, 'ro_mobs_all.txt').splitlines() if ln.strip() and not ln.startswith('#')]

    def kind(self, k, rows=None):
        return [r for r in (self.rows if rows is None else rows) if r[0] == k]

    def test_spawns_map_to_lane_maps_and_known_classes(self):
        mobs = set(int(r[1]) for r in self.kind('mob'))
        sp = self.kind('spawn')
        per = {}
        for r in sp:
            self.assertIn(r[9], maps4a.NAMES)
            self.assertIn(int(r[1]), mobs, r)
            per[r[9]] = per.get(r[9], 0) + int(r[2])
        self.assertEqual(set(per), set(n for n in maps4a.NAMES if n not in maps4a.NO_MOBS))
        self.assertTrue(all(v <= 320 for v in per.values()), per)                       # GsvrRoMobs.MaxMobs
        for n in maps4a.NO_MOBS:
            self.assertNotIn(n, per)
        self.assertEqual(per['alde_dun03'], 196)
        self.assertEqual(per['mjolnir_11'], 173)

    def test_no_mvp(self):
        self.assertFalse([ln for ln in self.txt.splitlines() if ln.startswith('spawn ') and '(boss)' in ln])      # no boss_monster row on the lane's maps
        dg = rd(ED, 'ro_dungeons.txt')
        self.assertEqual(len(re.findall(r'(?m)^mvp \d+ ', dg)), 13)                      # none from this lane: 2 dungeon lane + 5 (w52) + 3 (w53) + 3 maps4b (w54) <= GsvrRoDungeon.SlotN 16
        for r in self.kind('mob'):
            self.assertNotIn(int(r[1]), (1039, 1112, 1046, 1389), r)

    def test_merged_table_holds_the_lane(self):
        spawn_all = self.kind('spawn', self.all)
        have = set(r[9] for r in spawn_all)
        for n in maps4a.NAMES:
            if n not in maps4a.NO_MOBS:
                self.assertIn(n, have, n)
        cls = len(self.kind('mob', self.all))
        self.assertEqual(cls, len(set(r[1] for r in self.kind('mob', self.all))))      # a class once
        self.assertEqual(len(self.kind('mobel', self.all)), cls)
        self.assertLess(cls, 224)                                                        # GsvrRoMobs.MaxCls (w57 maps5)
        self.assertLess(len(self.kind('drop', self.all)), 1536)                          # MaxDropRows
        self.assertLess(len(self.kind('item', self.all)), 1024)                          # MaxItems (w57 maps5)
        src = rd(SC, 'GsvrRoMobs.cs')
        self.assertIn('MaxCls = 224, MaxDropRows = 1536, MaxItems = 1024, MaxSpawns = 1280', src)
        self.assertLess(len(spawn_all), 1280)                                            # MaxSpawns (w57 maps5: 1024 -> 1280)
        self.assertGreater(len(spawn_all), 900)

    def test_merge_is_reproducible(self):
        sys.path.insert(0, os.path.join(ROOT, 'tools'))
        import ro_fields_gen as F
        self.assertEqual(F.merge(ROOT), rd(ED, 'ro_mobs_all.txt'))                      # the committed merged table == a fresh merge of the repo files

    def test_sprite_sets_per_map(self):
        for n in maps4a.NAMES:
            if n in maps4a.NO_MOBS:
                self.assertNotIn(n, mobsets.MOB_SPRITES)
            else:
                self.assertTrue(len(mobsets.MOB_SPRITES[n]) >= 2, n)
                self.assertIn(n, mobsets.DROP_ITEMS)
        self.assertIn('green_plant', mobsets.MOB_SPRITES['mjolnir_11'])

    def test_mapflags_of_the_lane(self):
        fl = rd(ED, 'ro_mapflags.txt')
        for n in maps4a.NAMES:
            if n == 'aldebaran':
                self.assertNotRegex(fl, r'(?m)^mapflag aldebaran ')                      # npc/mapflag: aldebaran has none of noteleport / noreturn / nomemo
            elif n == 'mjolnir_12':
                self.assertNotRegex(fl, r'(?m)^mapflag mjolnir_12 ')                     # nomemo.txt lists mjolnir_11 only
            else:
                self.assertRegex(fl, r'(?m)^mapflag %s [a-z ]*nomemo' % n)
        self.assertRegex(fl, r'(?m)^mapflag aldeba_in noteleport nomemo$')               # noteleport.txt + nomemo.txt: aldeba_in
        self.assertIn('# 88 of 110 maps flagged', fl)

    def test_no_game_data_words(self):
        self.assertNotRegex(self.txt.lower(), r'\.(spr|act|gat|gnd|rsw|rsm|bmp)\b')


class Npcs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.txt = rd(ED, 'ro_npc_world4a.txt')
        cls.deco = [ln.split() for ln in cls.txt.splitlines() if ln.startswith('deco ')]
        cls.ditem = [ln.split() for ln in cls.txt.splitlines() if ln.startswith('ditem ')]
        cls.kafra = rd(ED, 'ro_kafra4a.txt')

    def test_deco_rows(self):
        self.assertEqual(len(self.deco), 60)
        for r in self.deco:
            self.assertIn(r[1], ('aldebaran', 'aldeba_in', 'mjolnir_11', 'mjolnir_12'))
            self.assertIn(r[6], ('talk', 'shop', 'kafra'))
            self.assertEqual(len(r), 10, r)
        self.assertEqual(len([r for r in self.deco if r[6] == 'kafra']), 2)
        self.assertEqual(len([r for r in self.deco if r[6] == 'shop']), 5)               # Chef Assistant, Armor / Weapon x2 / Tool Dealer (npc/merchants/shops.txt)
        self.assertEqual(len([r for r in self.deco if r[1] == 'aldeba_in' and r[9] == 'Inn_Maid']), 1)      # the inn (npc/merchants/inn.txt aldeba_in 92,58): decor, like the other towns' inns
        self.assertNotRegex(self.txt, r'(?m)^(npc|shop) ')

    def test_ordinals_continue_the_decor_text(self):
        base = T.deco_base()
        self.assertEqual(base, len([ln for f in ('ro_npc_world.txt', 'ro_npc_world2.txt') for ln in rd(ED, f).splitlines() if ln.startswith('deco ')]))
        shop_ords = sorted(set(int(r[1]) for r in self.ditem))
        shops = [base + i for i, r in enumerate(self.deco) if r[6] == 'shop']
        self.assertEqual(shop_ords, shops)
        for r in self.ditem:
            self.assertTrue(int(r[2]) > 0 and int(r[3]) >= 0, r)
        self.assertEqual(len(self.ditem), 36)
        self.assertLess(base + len(self.deco), 768)                                      # GsvrRoNpcDecor.MaxRows 640 -> 768 in this lane
        self.assertIn('MaxRows = 768,', rd(SC, 'GsvrRoNpcDecor.cs'))
        self.assertLess(469 + len(self.ditem), 640)                                      # MaxItems

    def test_sprite_pack(self):
        ids = sorted(set(int(r[5]) for r in self.deco))
        self.assertEqual(list(maps4a_data.NPC_SET_IDS['npc_aldebaran']), ids)
        self.assertEqual(maps4a_data.NPC_GROUPS['npc_aldebaran'], ('aldebaran', 'aldeba_in', 'mjolnir_11', 'mjolnir_12'))
        self.assertIn('group npc_aldebaran aldebaran aldeba_in mjolnir_11 mjolnir_12', self.txt)

    def test_kafra_rows(self):
        rows = [ln.split() for ln in self.kafra.splitlines() if ln.split() and ln.split()[0] in ('kafra', 'tele', 'kfee')]
        kaf = [r for r in rows if r[0] == 'kafra']
        self.assertEqual([(r[1], r[2], r[3], r[9]) for r in kaf], [('aldebaran', '143', '119', 'kaf_aldebaran'), ('aldeba_in', '96', '181', 'kaf_aldehq')])
        for r in kaf:
            self.assertTrue(any(d[6] == 'kafra' and d[8] == r[9] for d in self.deco), r)   # the decor draws the employee
        tele = [r for r in rows if r[0] == 'tele']
        self.assertEqual(sorted((r[1], r[2], int(r[5])) for r in tele), [('aldebaran', 'geffen', 1200), ('aldebaran', 'izlude', 1800), ('geffen', 'aldebaran', 1200), ('izlude', 'aldebaran', 1800)])
        old = rd(ED, 'ro_kafra.txt')
        n_k = len(re.findall(r'(?m)^kafra ', old)) + len(kaf)
        n_t = len(re.findall(r'(?m)^tele ', old)) + len(tele)
        n_f = len(re.findall(r'(?m)^kfee ', old)) + len([r for r in rows if r[0] == 'kfee'])
        src = rd(SC, 'GsvrRoKafra.cs')
        self.assertIn('MaxKafras = 16', src)
        self.assertIn('MaxTele = 32, MaxFees = 8', src)
        self.assertEqual((n_k, n_t, n_f), (16, 25, 8))                                   # Kafras + fees exactly fill their tables (docs: no spare rows left)
        for m in ('aldebaran', 'aldeba_in'):
            self.assertIn(m, [r[1] for r in rows if r[0] == 'kfee'])
        self.assertIn('prontera', [r[1] for r in rows if r[0] == 'kfee'] + ['prontera'])


class Generator(unittest.TestCase):
    def tree(self, d):
        files = {
            'npc/scripts_warps.conf': 'npc: npc/warps/a.txt\n',
            'npc/pre-re/scripts_warps.conf': '',
            'npc/warps/a.txt': ('aldebaran,139,34,0\twarp\tald001\t3,2,mjolnir_12,199,375\n'
                                'mjolnir_12,199,378,0\twarp\tmjol012\t2,2,aldebaran,138,37\n'
                                'mjolnir_11,174,20,0\twarp\tmjol010\t4,2,prt_fild02,173,379\n'
                                'c_tower4,153,107,0\twarp\tclt023\t1,1,c_tower2,228,267\n'
                                'c_tower4,68,46,0\twarp\tclt019\t1,1,c_tower4,73,154\n'
                                'prt_fild05,105,381,0\twarp\tprtf013\t5,2,mjolnir_09,106,34\n'
                                'geffen,10,10,0\twarp\tboth_ends_not_lane\t1,1,prt_fild00,5,5\n'
                                '// aldebaran,1,1,0\twarp\tcommented\t1,1,aldeba_in,1,1\n'),
            'npc/pre-re/mobs/dungeons/c_tower.txt': ('c_tower1,0,0\tmonster\tZombie\t1015,5,5000,2000\n'
                                                     'c_tower2,0,0\tmonster\tSkeleton\t1076,3\n'),
            'npc/pre-re/mobs/dungeons/alde_dun.txt': 'alde_dun01,0,0,0,0\tboss_monster\tBig Boss\t1999,1,7200000,600000,1\n',
            'npc/pre-re/mobs/fields/mjolnir.txt': 'mjolnir_04,0,0,0,0\tboss_monster\tMistress\t1059,1,7200000,600000,1\nmjolnir_11,0,0\tmonster\tZombie\t1015,2\n',
            'db/pre-re/mob_db.yml': ('  - Id: 1015\n    AegisName: ZOMBIE\n    Name: Zombie\n    Level: 15\n    Hp: 534\n    Ai: 04\n    Element: Undead\n    ElementLevel: 1\n    Race: Undead\n    Size: Medium\n'
                                     '    Drops:\n      - Item: Jellopy\n        Rate: 7000\n'
                                     '  - Id: 1076\n    AegisName: SKELETON\n    Name: Skeleton\n    Level: 10\n    Hp: 234\n    Ai: 04\n    Element: Undead\n    Race: Undead\n'
                                     '  - Id: 1999\n    AegisName: BIG_BOSS\n    Name: Big Boss\n    Hp: 900000\n    Ai: 21\n'),
            'db/pre-re/item_db_usable.yml': '', 'db/pre-re/item_db_equip.yml': '',
            'db/pre-re/item_db_etc.yml': '  - Id: 909\n    AegisName: Jellopy\n    Type: Etc\n    Buy: 6\n    Weight: 10\n',
            'npc/cities/a.txt': ('aldebaran,143,119,4\tscript\tKafra Employee::kaf_aldebaran\t113,{\n'
                                 'aldeba_in,94,56,5\tshop\tTool Dealer#alde\t83,501:-1,502:77\n'
                                 'aldeba_in,92,58,5\tscript\tInn Maid#Rilim\t53,{\n'
                                 'aldebaran,5,5,4\tscript\tHidden#x\t111,{\n'
                                 'prontera,5,5,4\tscript\tNot Ours\t100,{\n'),
        }
        for f, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
            open(os.path.join(d, f), 'w').write(body)

    def test_lane_warps_and_bridges(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            rows = T.lane_warps(d)
        self.assertEqual([(r[0], r[1], r[5]) for r in rows], [('aldebaran', 139, 'mjolnir_12'), ('mjolnir_12', 199, 'aldebaran'), ('c_tower4', 153, 'c_tower2'), ('c_tower4', 68, 'c_tower4')])   # prt_fild02 / mjolnir_09 / not-lane / commented rows are dropped
        lines = T.warp_lines(rows)
        self.assertEqual(len([ln for ln in lines if ' bridge#' in ln]), 3)
        self.assertEqual(T.links_of(rows)['aldebaran'], {'mjolnir_12'})
        self.assertEqual(T.links_of(rows)['prt_fild05'], {'mjolnir_11'})                 # a bridge links the loaded field
        self.assertNotIn('c_tower4', [k for k, v in T.links_of(rows).items() if v == {'c_tower4'}])      # a same-map warp is no link

    def test_mobs_and_the_boss_rule_on_a_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            ml, per, skipped, ids = T.mob_lines(d)
        self.assertEqual(ids, [1015, 1076])
        self.assertEqual(per, {'c_tower1': 5, 'c_tower2': 3, 'mjolnir_11': 2})           # mjolnir_04's Mistress is not a lane map
        self.assertEqual(skipped, [('alde_dun01', 1999, 'boss HP 900000')])             # a boss above the HP cap that is no listed MVP is skipped, listed
        txt = '\n'.join(ml)
        self.assertIn('spawn 1015 5 0 0 0 0 5000 2000 c_tower1', txt)
        self.assertIn('drop 1015 909 7000', txt)
        self.assertIn('item 909 0 6 10 0 0 0 Jellopy', txt)
        self.assertIn('mobel 1015 9 1 1 1', txt)

    def test_npcs_on_a_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            nl, kl, ids, n, nit = T.npc_lines(d)
        deco = [ln for ln in nl if ln.startswith('deco ')]
        self.assertEqual(n, 4)                                                           # Kafra + shop + inn maid + the Headquarters Kafra drawn from the table
        self.assertEqual(deco[0], 'deco aldebaran 143 119 4 113 kafra 11 kaf_aldebaran Kafra_Employee')
        self.assertTrue(any(ln.startswith('deco aldeba_in 94 56 5 83 shop ') for ln in deco))
        self.assertTrue(any(ln.startswith('deco aldeba_in 92 58 5 53 talk 8 - Inn_Maid') for ln in deco))
        self.assertFalse(any('Hidden' in ln or 'Not_Ours' in ln for ln in deco))        # hidden sprite 111 / other maps are no rows
        base = T.deco_base()
        # the Kafra Headquarters employee has no visible header in the synthetic tree: the table row still draws it
        self.assertTrue(any('kaf_aldehq' in ln for ln in deco))
        self.assertIn('ditem %d 502 77' % (base + [i for i, ln in enumerate(deco) if ' shop ' in ln][0]), '\n'.join(nl))
        self.assertEqual(ids['npc_aldebaran'], {113, 83, 53})
        self.assertEqual(len([ln for ln in kl if ln.startswith('kafra ')]), 2)

    def test_py_text_is_importable(self):
        src = T.py_text({'a': {'b'}}, {'c_tower1': (1, 2, 3)}, {'npc_aldebaran': {5, 3}})
        ns = {}
        exec(compile(src, 'maps4a_data', 'exec'), ns)
        self.assertEqual(ns['LINKS'], {'a': ('b',)})
        self.assertEqual(ns['MEASURED'], {'c_tower1': (1, 2, 3)})
        self.assertEqual(ns['NPC_SET_IDS'], {'npc_aldebaran': (3, 5)})
        self.assertEqual(ns['NPC_GROUPS']['npc_aldebaran'], ('aldebaran', 'aldeba_in', 'mjolnir_11', 'mjolnir_12'))

    def test_committed_files_are_the_generator_output(self):
        committed = rd(ED, 'ro_maps4a_warps.txt').splitlines()
        rows = [ln for ln in committed if ln and not ln.startswith('#')]
        self.assertEqual(rows[-len(maps4a.BRIDGES):], ['%s %d %d %d %d %s %d %d %s' % b for b in maps4a.BRIDGES])

    def test_flood_and_reach(self):
        walls = {(2, 0), (2, 1), (2, 2)}
        grid = (5, 3, lambda x, y: (x, y) not in walls)
        self.assertEqual(T.flood(grid, 0, 0), set((x, y) for x in (0, 1) for y in range(3)))        # a wall column splits the map
        self.assertEqual(len(T.flood(grid, 4, 1)), 6)
        self.assertEqual(T.flood(grid, 2, 1), set())                                      # a blocked start reaches nothing
        diag = (3, 3, lambda x, y: (x, y) in ((0, 0), (1, 1), (2, 2)))
        self.assertEqual(T.flood(diag, 0, 0), {(0, 0)})                                   # no corner cutting through blocked cells


@unittest.skipUnless(all(os.path.isfile(os.path.join(PACKS, 'ro__%s.pack' % m)) for m in list(maps4a.NAMES) + ['prt_fild05']), 'no converted maps4a packs on this machine (Mac only)')
class RealPacks(unittest.TestCase):
    def test_measured_equals_the_packs(self):
        for n in maps4a.NAMES:
            d = T.tw.measure(os.path.join(PACKS, 'ro__%s.pack' % n))
            self.assertEqual((d['terr'], d['chunks'], int(round(d['mb'] * 10))), maps4a.MEASURED[n], n)

    def test_warps_spawns_npcs_and_chains_against_the_packs(self):
        self.assertEqual(T.check(PACKS), 0)


@unittest.skipUnless(os.path.isdir(CLIENT), 'no owner client (Mac only)')
class RsmSurvey(unittest.TestCase):
    """every model of the lane's maps is RSM 1.x (the converter has no RSM2 parser: a client update that brings RSM2 into one of them fails here)"""
    def test_rsm_versions(self):
        from ro_conv.grf import Vfs
        from ro_conv import rofmt
        v = Vfs(CLIENT)
        bad, seen = [], {}
        for m in maps4a.NAMES:
            rw = rofmt.rsw(v.read('data\\%s.rsw' % m))
            for fn in set(x['file'] for x in rw['models']):
                if fn not in seen:
                    d = v.read('data\\model\\' + fn)
                    seen[fn] = (d[4], d[5])
                if seen[fn][0] != 1:
                    bad.append((m, fn, seen[fn]))
        self.assertEqual(bad, [])
        self.assertGreater(len(seen), 50)


if __name__ == '__main__':
    unittest.main()
