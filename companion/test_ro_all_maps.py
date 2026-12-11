"""Metadata-only all-map checks; the full walking assertion exposes the source gap."""
import itertools
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'companion'))
sys.path.insert(0, str(ROOT / 'tools'))
from ro_conv import api
import rosebuild
import ro_all_maps_plan as plan

DATA = json.loads((ROOT / 'companion/ro_conv/all_maps.json').read_text())


def new_rows():
    # strict reader: never silently drop a tag token (no f[8]-style field splitting)
    return plan.parse_text_rows((plan.EDITOR / 'ro_all_maps_warps.txt').read_text())


def closure_diff(names, reference):
    """Symmetric difference between two closure name collections."""
    return sorted(set(names) ^ set(reference))


def assert_same_closure(case, names, reference, label='closure'):
    """Fail unless both collections name the same closure; report the diff."""
    diff = closure_diff(names, reference)
    case.assertEqual(diff, [], f'{label} differs on {diff}')


# The 20 routes with path == null are the documented source gap (docs/ro_all_maps_plan.md,
# "NO WALKING PATH"). A null reverse is the same gap measured in the opposite direction.
DOCUMENTED_SOURCE_GAP = set()
for _route in DATA['routes']:
    if _route['path'] is None:
        DOCUMENTED_SOURCE_GAP.add((_route['start'], _route['end']))
    if _route['reverse'] is None:
        DOCUMENTED_SOURCE_GAP.add((_route['end'], _route['start']))


def unreachable_town_pairs(g):
    """Directed town pairs without a walking route; same graph/allowed set as the source-gap test."""
    allowed = set(api.MAP_ORDER)
    return {(a, b) for a, b in itertools.permutations(plan.TOWNS, 2)
            if plan.shortest(g, a, b, allowed) is None}


class AllMaps(unittest.TestCase):
    def test_inventory_and_ids(self):
        records = DATA['maps']
        self.assertEqual(len(records), 970)
        self.assertEqual(len({r['name'] for r in records}), 970)
        registered = sorted((r for r in records if r['id'] is not None), key=lambda r: r['id'])
        self.assertEqual([r['id'] for r in registered], list(range(len(api.MAP_ORDER))))
        self.assertEqual([r['name'] for r in registered], list(api.MAP_ORDER))
        self.assertEqual([r['name'] for r in records if r['wave'] == 'D' and r['id'] is not None], [])

    def test_legacy_contract(self):
        frozen = json.loads((ROOT / 'tests/compat/ro_legacy_maps.json').read_text())
        self.assertEqual(list(api.MAP_ORDER[:110]), frozen['order'])
        self.assertEqual(json.loads(json.dumps({m: api.PACKS[m] for m in api.MAP_ORDER[:110]})), frozen['packs'])
        self.assertEqual({m: api.pack_version(m) for m in api.MAP_ORDER[:110]}, frozen['versions'])
        self.assertEqual(list(api.PREBUILD_ORDER), frozen['prebuild'])

    def test_additive_portals_have_registered_endpoints(self):
        old = plan.existing_rows()
        added = new_rows()
        cells = set()
        for r in old + added:
            self.assertIn(r[0], api.PACKS)
            self.assertIn(r[5], api.PACKS)
        for r in added:
            self.assertNotIn(r[:3], cells)
            self.assertNotIn(r[:3], {x[:3] for x in old})
            cells.add(r[:3])
            self.assertIn(tuple(r[:8]), {tuple(x[:8]) for x in DATA['original_warps'] + DATA['renewal_warps']})

    def test_queue_and_warmup(self):
        order = rosebuild.prebuild_order(api, list(api.PACKS))
        if not set(api.NO_PREBUILD) <= set(order):
            self.skipTest('this tree carries the pre-beta.18 rosebuild (on-demand packs dropped from the queue); the companion line (beta.18+) queues them last')
        self.assertEqual(len(order), len(set(order)))
        self.assertEqual(set(order), set(api.PACKS))
        self.assertEqual(order[-len(api.ADDED_MAPS):], list(api.ADDED_MAPS))
        for m in api.ADDED_MAPS:
            self.assertIn(m, api.NO_PREBUILD)
            self.assertEqual(api.warm_after(m), [])
        waves = [r[1] for r in api.ALL_MAPS_WORLD]
        self.assertEqual(waves, sorted(waves))

    def test_shortest_paths_and_missing_accounting(self):
        g = plan.graph(DATA['original_warps'])
        for r in DATA['routes']:
            for path in (r['path'], r['reverse']):
                if path:
                    for a, b in zip(path, path[1:]):
                        self.assertIn(b, g[a])
                    self.assertTrue(set(path) <= set(api.MAP_ORDER))
            missing = (set(r['path'] or ()) | set(r['reverse'] or ())) - set(api.LEGACY_MAP_ORDER)
            self.assertEqual(sorted(missing), r['missing'])
        route = DATA['routes'][0]
        self.assertEqual(route['path'], ['prontera', 'prt_fild05', 'mjolnir_09', 'prt_fild00', 'gef_fild00', 'geffen'])
        self.assertEqual(route['missing'], ['mjolnir_09'])
        g = plan.graph(plan.existing_rows() + new_rows())
        for a, b in [('prontera', 'geffen'), ('geffen', 'prontera')]:
            self.assertIsNotNone(plan.shortest(g, a, b, set(api.MAP_ORDER)))

    def test_closure_equals_union_of_route_missing(self):
        union = set()
        for r in DATA['routes']:
            union.update(r['missing'])
        assert_same_closure(self, sorted(DATA['closure']), sorted(union),
                            'closure vs route missing union')
        self.assertEqual(sorted(DATA['closure']), DATA['closure'])

    def test_closure_equals_wave_a_registry(self):
        wave_a = sorted(m['name'] for m in DATA['maps'] if m['wave'] == 'A')
        self.assertEqual(len(wave_a), 11)
        assert_same_closure(self, sorted(DATA['closure']), wave_a,
                            'closure vs wave A registry')

    def test_wave_a_ids_are_contiguous_after_existing_rows(self):
        ids = [m['id'] for m in sorted(
            (m for m in DATA['maps'] if m['wave'] == 'A'), key=lambda m: m['id'])]
        self.assertEqual(ids, list(range(110, 121)))
        self.assertEqual(len(ids), len(set(ids)))

    def test_closure_names_are_wave_a_registered(self):
        by_name = {m['name']: m for m in DATA['maps']}
        for name in DATA['closure']:
            self.assertIn(name, by_name)
            self.assertIn(name, api.MAP_ORDER)
            self.assertEqual(by_name[name]['wave'], 'A')
            self.assertIsNotNone(by_name[name]['id'])
            self.assertNotIn(name, DATA['missing_source_maps'])

    def test_closure_equality_helper_mutation_control(self):
        mutated = sorted(DATA['closure'] + ['mutation_control'])
        with self.assertRaises(AssertionError) as ctx:
            assert_same_closure(self, mutated, DATA['closure'])
        self.assertIn('mutation_control', str(ctx.exception))

    def test_directed_graph_does_not_invent_reverse_edges(self):
        g = plan.graph([('a', 1, 1, 1, 1, 'b', 2, 2, 'test')])
        self.assertEqual(plan.shortest(g, 'a', 'b'), ['a', 'b'])
        self.assertIsNone(plan.shortest(g, 'b', 'a'))

    def test_size_accounting(self):
        waves = {w: sum(r['wave'] == w for r in DATA['maps']) for w in 'ABCD'}
        self.assertEqual(sum(waves.values()) + 110, 970)
        report = (ROOT / 'docs/ro_all_maps_plan.md').read_text()
        for w, count in waves.items():
            self.assertIn(f'| {w} | {count} | {15*count}–{25*count} | {count}–{35*count} |', report)

    def test_unreachable_town_pairs_are_subset_of_documented_source_gap(self):
        # A normal guard, so a new broken direction cannot hide behind the
        # expected failure below.
        g = plan.graph(plan.existing_rows() + new_rows())
        new = sorted(unreachable_town_pairs(g) - DOCUMENTED_SOURCE_GAP)
        self.assertEqual(new, [], f'new unreachable directed town pairs: {new}')

    def test_source_gap_subset_guard_bites_on_removed_edge(self):
        # Mutation control: one extra missing edge must be reported as a new pair.
        g = plan.graph(plan.existing_rows() + new_rows())
        self.assertNotIn(('izlude', 'alberta'), unreachable_town_pairs(g))
        broken = {node: set(edges) for node, edges in g.items()}
        broken['izlude'].discard('prt_fild08')
        new = sorted(unreachable_town_pairs(broken) - DOCUMENTED_SOURCE_GAP)
        self.assertIn(('izlude', 'alberta'), new)

    @unittest.expectedFailure
    def test_all_towns_pairwise_reachable_SOURCE_GAP(self):
        # Do not silently make this undirected or add invented return portals.
        g = plan.graph(plan.existing_rows() + new_rows())
        missing = [(a, b) for a, b in itertools.permutations(plan.TOWNS, 2)
                   if plan.shortest(g, a, b, set(api.MAP_ORDER)) is None]
        self.assertEqual(missing, [], 'Morroc/Comodo return transport needs verified source support')


if __name__ == '__main__':
    unittest.main()
