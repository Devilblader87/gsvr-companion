"""Synthetic animation coverage, missing-track regression and VAT budget checks."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path[:0] = [os.path.dirname(__file__), os.path.join(os.path.dirname(__file__), '..', 'tools')]
import test_ut2004_models as fixtures
import ut2004_models as models
import ut2004_skel as sk
import ut2004_pack_check as check
import vat_adapters as adapters
import vat_baker as baker


class Animations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pskpath = os.path.join(self.tmp.name, 'mesh.psk')
        self.psapath = os.path.join(self.tmp.name, 'anim.psa')
        fixtures.make_psk(self.pskpath)
        fixtures.make_psa(self.psapath)
        self.psk, self.psa = sk.read_psk(self.pskpath), sk.read_psa(self.psapath)

    def test_all_sequences_and_roles(self):
        names = ['Select', 'Pickup', 'PutDown', 'Idle', 'Fire', 'AltFire', 'load',
                 'FireLoop', 'FireEnd', 'Charge', 'Charged', 'Shield', 'HOLD', 'Run']
        self.psa['seqs'] = {n: dict(self.psa['seqs']['Wave']) for n in names}
        cm, loops, records = models.animation_clips(self.psa, {'idle': 'Idle', 'fire0': 'Fire'}, weapon='Minigun')
        self.assertEqual(set(cm.values()), set(names))
        self.assertEqual(len(cm), len(names))
        roles = {a['sequence']: a['role'] for a in records}
        self.assertEqual([roles[n] for n in names], ['draw', 'draw', 'holster', 'idle', 'fire', 'altfire', 'reload', 'loop', 'loop_end', 'charge', 'charge', 'altfire', 'charge', 'loop'])
        rig = adapters.ut2004_rig(sk, self.psk, self.psa, cm, loop=loops)
        baked = baker.bake_rig(rig)
        self.assertEqual(len(baked['meta']['clips']), len(names))
        self.assertFalse(loops['FireEnd'])
        self.assertTrue(loops['HOLD'])
        self.assertIn('altfire', next(a for a in records if a['sequence'] == 'Fire')['roles'])

    def test_model_library_emits_complete_vat_tables(self):
        import unitygame
        names = ['Select', 'Idle', 'Fire', 'AltFire', 'PutDown', 'HOLD',
                 'Idle_Rest', 'RunF', 'DeathF', 'WalkF', 'HitB', 'Jump_Land']
        self.psa['seqs'] = {n: dict(self.psa['seqs']['Wave']) for n in names}
        pb = unitygame.PackBuilder()
        lib = models.ModelLib(SimpleNamespace(pb=pb, inst=None), self.tmp.name, 'synthetic')
        lib.vatm = baker, adapters
        patch.object(models, 'VAT_WEAPONS', True).start(); self.addCleanup(patch.stopall)   # pack-12: weapons are pose snapshots unless GSVR_UT2_VAT_WEAPONS=1
        lib.skel_mesh = lambda path: (self.psk, self.psa, [], 1.0)
        mat0 = pb.add_material('t', lambda: {'k': 0})
        lib.mat = lambda *args: mat0
        lib.weapon('BioRifle', {'weapon': {'Mesh': 'Synthetic.Weapon'}})
        os.mkdir(os.path.join(self.tmp.name, 'System'))
        with open(os.path.join(self.tmp.name, 'System', 'test.upl'), 'w') as f:
            f.write('Player=(DefaultName="Bot",Mesh=HumanTest.Bot,BodySkin=Test.Skin,BotUse=1)')
        lib.characters(1)
        self.assertEqual(check.problems(lib.meta), [])
        self.assertEqual(len(pb.vats), 2)
        for item, vat in zip([lib.meta['weapons']['BioRifle'], lib.meta['chars'][0]], pb.vats):
            self.assertEqual({a['sequence'] for a in item['animations']}, set(names))
            self.assertEqual(item['vat'], [c[0] for c in vat['clips']])
            self.assertEqual(item['poses'], [])
            self.assertEqual(item['vat_budget']['clips'], len(names))

    def test_character_roles(self):
        names = ['WalkF', 'RunL', 'RunR', 'RunB', 'JumpF_Takeoff', 'JumpF_Land', 'CrouchF', 'HitB', 'Gesture_Taunt01', 'Idle_Rest', 'RunF', 'DeathF']
        self.assertEqual([models.animation_role(n, True) for n in names], ['walk', 'strafe_l', 'strafe_r', 'back_run', 'jump', 'land', 'crouch', 'hit', 'taunt', 'idle', 'run', 'death'])

    def test_linkgun_missing_helper(self):
        self.psk['bones'].append(('Dummy02', 0, (0, 0, 0), (0, 0, 0, 1)))
        lib = models.ModelLib.__new__(models.ModelLib)
        lib.psa = {}; lib.inst = object()
        lib.ukx_dir = lambda pkg: self.tmp.name
        with patch.object(models.os.path, 'isfile', return_value=True), patch.object(models.glob, 'glob', return_value=[]), patch.object(sk, 'read_psk', return_value=self.psk), patch.object(sk, 'read_psa', return_value=self.psa), patch.object(models.us, 'lookup_cls', return_value=None):
            psk, psa, _, _ = lib.skel_mesh('NewWeapons2004.FatLinkGun')
        self.assertIs(psa, self.psa)
        rig = adapters.ut2004_rig(sk, psk, psa, {'fire0': 'Wave'})
        self.assertIsNone(rig['clips']['fire0']['frames'][1][-1])
        baked = baker.bake_rig(rig)
        a, _ = baker.sample_vertex(baked, 2, 'fire0', 0)
        b, _ = baker.sample_vertex(baked, 2, 'fire0', 1 / 30)
        self.assertGreater(sum(abs(x-y) for x,y in zip(a,b)), .01)

    def test_budget_retains_clips_endpoints_duration(self):
        rig = adapters.ut2004_rig(sk, self.psk, self.psa, {'a': 'Wave', 'b': 'Wave'})
        for c in rig['clips'].values():
            c['frames'] = c['frames'] * 11
        baked = baker.bake_rig(rig, max_height=6, max_bytes=144)
        self.assertLessEqual(baked['meta']['bytes'], 144)
        self.assertEqual(len(baked['meta']['clips']), 2)
        for c in baked['meta']['clips']:
            self.assertAlmostEqual((c['frames']-1)/c['fps'], 21/30, places=4)
        with self.assertRaisesRegex(ValueError, 'budget'):
            baker.bake_rig(rig, max_height=3)

    def test_checker_reports_each_item_and_missing_death(self):
        m = dict(weapons={'A': {}, 'B': dict(w1='b', vat=['idle', 'fire0'])}, chars=[dict(name='Bot', vat=['idle', 'run'])])
        errors = check.problems(m)
        self.assertTrue(any('weapon A: missing roles draw, fire, holster, idle' in e for e in errors))
        self.assertTrue(any('weapon B: missing roles draw, holster' in e for e in errors))
        self.assertIn('char Bot: missing roles death', errors)
        cm, _, records = models.animation_clips({'seqs': dict.fromkeys(['Select', 'PutDown', 'Idle', 'Fire'])}, {})
        m['weapons'] = {'A': dict(w1='a', vat=list(cm), animations=records)}
        m['chars'][0]['vat'].append('death')
        self.assertEqual(check.problems(m), [])
        m['weapons']['A']['vat'].remove('Select')
        self.assertIn('weapon A: missing roles draw', check.problems(m))


if __name__ == '__main__':
    unittest.main()
