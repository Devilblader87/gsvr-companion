"""RO world walk graph (docs/ro_wave_a_world.md): the town pairs a player can WALK through the field maps the world registers
(legacy 110 maps + wave A ids 110-120 with the 44 wave A portals). Pure data test, no game files.
Every pair must be reachable in BOTH directions, except the pinned source gap: Morocc and Comodo have no walking route OUT
(the return transport needs wave B+ maps or a ship, see docs/ro_all_maps_plan.md "NO WALKING PATH")."""
import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'companion'))
sys.path.insert(0, str(ROOT / 'tools'))
from ro_conv import api
import ro_all_maps_plan as plan

WORLD_MAPS = frozenset(api.MAP_ORDER[:121])            # the maps the wave A world registers (ids 0..120)
SOURCE_GAP_FROM = frozenset(('morocc', 'comodo'))      # no walking route out of these two (pinned, not hidden)


def world_rows():
    wave_a = plan.parse_text_rows((plan.EDITOR / 'ro_wave_a_portals.txt').read_text())
    return plan.existing_rows(), wave_a


class TownWalk(unittest.TestCase):
    def test_wave_a_rows_stay_inside_the_world(self):
        _, wave_a = world_rows()
        self.assertEqual(len(wave_a), 44)
        for r in wave_a:
            self.assertIn(r[0], WORLD_MAPS)
            self.assertIn(r[5], WORLD_MAPS)
            self.assertTrue(r[0] in api.MAP_ORDER[110:121] or r[5] in api.MAP_ORDER[110:121], r)

    def test_every_town_pair_reachable_both_ways(self):
        old, wave_a = world_rows()
        g = plan.graph(old + wave_a)
        missing = {(a, b) for a, b in itertools.permutations(plan.TOWNS, 2) if plan.shortest(g, a, b, WORLD_MAPS) is None}
        self.assertEqual(sorted(p for p in missing if p[0] not in SOURCE_GAP_FROM), [], 'a town pair lost its walking route')
        self.assertTrue(all(p[0] in SOURCE_GAP_FROM for p in missing))
        self.assertEqual(len(missing), 14, 'the pinned source gap (Morocc/Comodo outbound) changed')
        for a, b in itertools.permutations(plan.TOWNS, 2):
            if a not in SOURCE_GAP_FROM and b not in SOURCE_GAP_FROM:
                self.assertIsNotNone(plan.shortest(g, a, b, WORLD_MAPS), (a, b))
            if b in SOURCE_GAP_FROM and a not in SOURCE_GAP_FROM:
                self.assertIsNotNone(plan.shortest(g, a, b, WORLD_MAPS), (a, b))     # every town can still WALK INTO Morocc / Comodo

    def test_prontera_geffen_both_ways_through_wave_a(self):
        old, wave_a = world_rows()
        g = plan.graph(old + wave_a)
        want = ['prontera', 'prt_fild05', 'mjolnir_09', 'prt_fild00', 'gef_fild00', 'geffen']
        self.assertEqual(plan.shortest(g, 'prontera', 'geffen', WORLD_MAPS), want)
        self.assertEqual(plan.shortest(g, 'geffen', 'prontera', WORLD_MAPS), want[::-1])

    def test_wave_a_adds_edges_without_removing_any(self):
        old, wave_a = world_rows()
        g0, g1 = plan.graph(old), plan.graph(old + wave_a)
        for node, outs in g0.items():
            self.assertTrue(outs <= g1[node])

    def test_mutation_cut_edge_is_detected(self):
        old, wave_a = world_rows()
        rows = [r for r in old + wave_a if not (r[0] == 'prt_fild00' and r[5] == 'gef_fild00')]
        g = plan.graph(rows)
        self.assertIsNone(plan.shortest(g, 'prontera', 'geffen', WORLD_MAPS))


if __name__ == '__main__':
    unittest.main()
