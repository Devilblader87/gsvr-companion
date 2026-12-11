"""Wave B registry, queue, portal and estimate validation (metadata only, no client build)."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'companion'))
sys.path.insert(0, str(ROOT / 'tools'))
from ro_conv import api, wave_b_data as wb          # noqa: E402
from ro_conv.all_maps_data import WORLD             # noqa: E402
import rosebuild                                    # noqa: E402
import ro_all_maps_plan as plan                     # noqa: E402

EDITOR = ROOT / 'unity/Assets/GoldSrcVR/Editor'
GRF = Path('/Volumes/Daten/ro_data/Ragnarok Online')
B = set(wb.NAMES)
A = {r[0] for r in WORLD if r[1] == 'A'}
LEGACY = set(api.LEGACY_MAP_ORDER)


def rows(path):
    out = []
    for line in path.read_text().splitlines():
        f = line.split()
        if f and not line.startswith('#'):
            out.append((f[0], *map(int, f[1:5]), f[5], *map(int, f[6:8]), f[8]))
    return out


def reachable(rows_, start=LEGACY):
    allowed = set(api.MAP_ORDER)
    seen = set(start)
    todo = list(start)
    while todo:
        node = todo.pop()
        for r in rows_:
            if r[0] == node and r[5] in allowed and r[5] not in seen:
                seen.add(r[5])
                todo.append(r[5])
    return seen



def _old_rosebuild():
    """This world tree carries the pre-beta.18 rosebuild (on-demand packs dropped from the queue); the companion line (beta.18+) queues them last (docs/status/ro.md)."""
    import rosebuild
    from ro_conv import api as _api
    return not set(_api.NO_PREBUILD) <= set(rosebuild.prebuild_order(_api, list(_api.PACKS)))

class WaveB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = rows(EDITOR / 'ro_all_maps_warps.txt')
        cls.wave_a = rows(EDITOR / 'ro_wave_a_portals.txt')
        cls.wave_b = rows(EDITOR / 'ro_wave_b_portals.txt')
        cls.world = json.loads((EDITOR / 'ro_wave_b_world.json').read_text())
        cls.estimates = json.loads((ROOT / 'docs/ro_wave_b_estimates.json').read_text())
        cls.all_maps = json.loads((ROOT / 'companion/ro_conv/all_maps.json').read_text())

    def test_registry_validator(self):
        self.assertTrue(wb.validate())
        self.assertEqual(len(wb.NAMES), 57)
        self.assertEqual(len(set(wb.NAMES)), 57)
        self.assertEqual(list(wb.IDS.values()), list(range(121, 178)))
        self.assertEqual([wb.IDS[n] for n in wb.NAMES], list(range(121, 178)))

    def test_registry_rows_match_plan(self):
        world_b = [r for r in WORLD if r[1] == 'B']
        self.assertEqual([r[0] for r in world_b], list(wb.NAMES))
        for name, wave, category, era in world_b:
            self.assertEqual(category, wb.CATEGORY[name])
            self.assertIn(category, ('field', 'dungeon'))
            self.assertEqual(era, 'classic')
            self.assertEqual(api.MAP_ORDER[wb.IDS[name]], name)
            self.assertEqual(api.PACKS[name], {'kind': 'zone', 'label': name})
            self.assertIn(name, api.NO_PREBUILD)
        records = {r['name']: r for r in self.all_maps['maps']}
        for name in wb.NAMES:
            self.assertEqual(records[name]['wave'], 'B')
            self.assertEqual(records[name]['id'], wb.IDS[name])
            self.assertEqual(records[name]['category'], wb.CATEGORY[name])
        self.assertEqual(sorted(r['name'] for r in self.all_maps['maps'] if r['wave'] == 'B'), sorted(wb.NAMES))

    @unittest.skipIf(_old_rosebuild(), "pre-beta.18 rosebuild in this tree")
    def test_preconvert_queue_order(self):
        self.assertEqual(wb.QUEUE, wb.NAMES)
        added = list(api.ADDED_MAPS)
        start = len([r for r in WORLD if r[1] == 'A'])
        self.assertEqual(added[:start], [r[0] for r in WORLD if r[1] == 'A'])
        self.assertEqual(added[start:start + len(wb.NAMES)], list(wb.NAMES))
        self.assertEqual(list(api.MAP_ORDER[wb.IDS[wb.NAMES[0]]:wb.IDS[wb.NAMES[-1]] + 1]), list(wb.NAMES))
        order = rosebuild.prebuild_order(api, list(api.PACKS))
        self.assertEqual(order[-len(added):], added)
        tail = order[order.index(wb.NAMES[0]):]
        self.assertEqual([n for n in tail if n in B][:len(wb.NAMES)], list(wb.NAMES))

    def test_bgm_and_minimap_rows(self):
        for name in wb.NAMES:
            self.assertEqual(wb.MINIMAP[name][0], 'map_' + name)
            self.assertTrue(wb.MINIMAP[name][1], 'missing client minimap: ' + name)
            self.assertGreaterEqual(wb.BGM[name], 0, 'missing client BGM: ' + name)
            self.assertIn('snd_' + name, api.AUDIO_PACKS)
        table = {r['name']: r for r in self.world['maps']}
        self.assertEqual(list(table), list(wb.NAMES))
        for name, row in table.items():
            self.assertEqual(row['id'], wb.IDS[name])
            self.assertEqual(row['minimap'], wb.MINIMAP[name][0])
            self.assertEqual(row['minimap_present'], wb.MINIMAP[name][1])
            self.assertEqual(row['bgm_pack'], 'snd_' + name)
            self.assertEqual(row['bgm_clip'], 'bgm/' + name)
            self.assertEqual(row['bgm_track'], wb.BGM[name])
            self.assertTrue(row['bgm_present'])
            self.assertEqual(row['cluster'], -2)
            self.assertEqual(row['label'], name)

    def test_size_estimates(self):
        self.assertEqual(self.world['totals'], wb.TOTALS)
        self.assertEqual(self.estimates['totals'], wb.TOTALS)
        self.assertEqual(self.estimates['calibration'], wb.CALIBRATION)
        self.assertEqual(self.estimates['queue'], list(wb.NAMES))
        for name in wb.NAMES:
            mb_low, mb, mb_high, s_low, s, s_high = wb.ESTIMATES[name]
            self.assertTrue(0 < mb_low <= mb <= mb_high)
            self.assertTrue(0 < s_low <= s <= s_high)
            blocks, instances, models, textures, source_bytes, tiles, walk = wb.PROFILE[name]
            self.assertGreater(blocks, 0)
            self.assertGreater(tiles, 0)
            self.assertGreater(walk, 0)
            self.assertGreaterEqual(instances, models)
            self.assertGreater(source_bytes, 0)
            row = next(r for r in self.world['maps'] if r['name'] == name)
            self.assertEqual((row['terrain_blocks'], row['object_instances'], row['distinct_models'],
                              row['ground_textures'], row['source_bytes'], row['gnd_tiles'], row['walkable_cells']),
                             (blocks, instances, models, textures, source_bytes, tiles, walk))
            self.assertEqual((row['est_mb_low'], row['est_mb'], row['est_mb_high'],
                              row['est_seconds_low'], row['est_seconds'], row['est_seconds_high']),
                             (mb_low, mb, mb_high, s_low, s, s_high))
        self.assertAlmostEqual(wb.TOTALS['mb'], sum(wb.ESTIMATES[n][1] for n in wb.NAMES), places=3)
        self.assertAlmostEqual(sum(r['est_mb'] for r in self.world['maps']), wb.TOTALS['mb'], places=3)

    def test_warps_registered_no_dangling_and_partitioned(self):
        for r in self.registry:
            self.assertIn(r[0], api.PACKS, 'dangling source: ' + r[0])
            self.assertIn(r[5], api.PACKS, 'dangling target: ' + r[5])
        self.assertEqual(len(wb.NAMES), wb.TOTALS['maps'])
        self.assertEqual(len(self.wave_b), wb.PORTAL_COUNT)
        expected = [r for r in self.registry
                    if r[0] in LEGACY | A | B and r[5] in LEGACY | A | B and (r[0] in B or r[5] in B)]
        self.assertEqual(self.wave_b, expected)
        origins_a = {(r[0], r[1], r[2]) for r in self.wave_a}
        origins_b = {(r[0], r[1], r[2]) for r in self.wave_b}
        origins_old = {(r[0], r[1], r[2]) for r in plan.existing_rows()}
        self.assertFalse(origins_a & origins_b, 'a row is in both wave portal files')
        self.assertFalse(origins_a & origins_old, 'wave A rewrites a legacy trigger')
        self.assertFalse(origins_b & origins_old, 'wave B rewrites a legacy trigger')
        attached = {x for r in self.registry for x in (r[0], r[5])}
        self.assertEqual(sorted(B - attached), [])

    def test_connectivity_and_source_gaps(self):
        combined = plan.existing_rows() + self.wave_a + self.wave_b
        seen = reachable(combined)
        gaps = sorted(B - seen)
        self.assertEqual(gaps, sorted(wb.SOURCE_GAPS))
        self.assertEqual(self.estimates['source_gaps'], wb.SOURCE_GAPS)
        for name, reason in wb.SOURCE_GAPS.items():
            self.assertTrue(reason.strip(), name)
        for name in wb.NAMES:
            if name in wb.SOURCE_GAPS:
                continue
            self.assertIn(name, seen, 'no directed legacy route: ' + name)
            # every non-gap map also has a route through registered-only rows
            self.assertIsNotNone(plan.shortest(plan.graph(combined), 'prontera', name, set(api.MAP_ORDER))
                                 or plan.shortest(plan.graph(combined), 'geffen', name, set(api.MAP_ORDER))
                                 or plan.shortest(plan.graph(combined), 'comodo', name, set(api.MAP_ORDER)),
                                 'no town route: ' + name)
        # weak connectivity for the review set: gaps are one-way or attached to a later wave only
        weak = {}
        for r in combined:
            weak.setdefault(r[0], set()).add(r[5])
            weak.setdefault(r[5], set()).add(r[0])
        reached, todo = set(LEGACY), list(LEGACY)
        while todo:
            node = todo.pop()
            for nxt in weak.get(node, ()):
                if nxt not in reached:
                    reached.add(nxt)
                    todo.append(nxt)
        self.assertEqual(sorted(B - reached), ['moc_fild22b'])

    @unittest.skipUnless(GRF.is_dir(), 'owner RO client not available')
    def test_generated_outputs_reproduce(self):
        subprocess.run([sys.executable, '-B', str(ROOT / 'tools/ro_wave_b.py'), '--grf', str(GRF), '--check'],
                       cwd=str(ROOT), check=True, stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    unittest.main()
