"""Resource-level guards: synthetic PSK/PSA -> real packed VAT, then corruption."""
import copy
import json
import os
import struct
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import test_ut2004_animations as fixtures
import unitygame as ug
import ut2004_assets as assets
import ut2004_models as models
import ut2004_pack_check as checker


class PackResources(unittest.TestCase):
    setUp = fixtures.Animations.setUp
    def make_sections(self, vat=True):
        seqs = 'Idle Fire AltFire Select PutDown Idle_Rest RunF DeathF'.split()
        self.psa['seqs'] = {n: dict(self.psa['seqs']['Wave']) for n in seqs}
        pb = ug.PackBuilder()
        tex = pb.add_texture('skin', lambda: dict(w=2, h=2, mips=1, flags=0,
            fmt=0, data=b'\xff\x80\x40\xff' * 4, name=pb.name('original-skin')))
        mat = pb.add_material('skin', lambda: ug.make_material(tex=tex, name=pb.name('original')))
        lib = models.ModelLib(SimpleNamespace(pb=pb, inst=None), self.tmp.name, 'synthetic')
        patch.object(models, 'VAT_WEAPONS', vat).start(); self.addCleanup(patch.stopall)   # pack-12: weapons are pose snapshots unless GSVR_UT2_VAT_WEAPONS=1
        lib.skel_mesh = lambda path: (self.psk, self.psa, [], 1.0)
        lib.mat = lambda *args: mat
        lib.weapon('LinkGun', {'weapon': {'Mesh': 'Synthetic.Weapon'}})
        os.mkdir(os.path.join(self.tmp.name, 'System'))
        with open(os.path.join(self.tmp.name, 'System', 'test.upl'), 'w') as f:
            f.write('Player=(DefaultName="Bot",Mesh=HumanTest.Bot,BodySkin=Test.Skin,BotUse=1)')
        lib.characters(1)
        pb.extra.append(('UTGP', json.dumps({'models': lib.meta}).encode(), 1))
        self.pb = pb
        return ug.read_pack(pb.build({})), lib.meta

    def audit_sections(self, sections):
        path = os.path.join(self.tmp.name, 'test.gup')
        with open(path, 'wb') as f:
            f.write(ug.write_pack([(t, b, n) for t, (b, n) in sections.items()]))
        return checker.check(path, default_roster=False, require_ui=False)

    def test_resource_mutations(self):
        sections, meta = self.make_sections()
        self.assertEqual(self.audit_sections(sections), [])
        for tag in ('PREF', 'VATX'):
            with self.subTest(missing=tag):
                bad = dict(sections); bad.pop(tag)
                self.assertTrue(self.audit_sections(bad))
        for tag, offset, value in [('MATS', (sections['MATS'][1] - 1) * ug.MAT_W * 4, -1),   # pack-12: the VAT materials are private clones at the end of MATS
                                     ('MESH', 4, 0), ('PNOD', ug.PNOD_W*4, -1)]:
            with self.subTest(tag=tag):
                bad = dict(sections); data = bytearray(bad[tag][0]); struct.pack_into('<i', data, offset, value)
                bad[tag] = bytes(data), bad[tag][1]
                self.assertTrue(self.audit_sections(bad))
        bad = dict(sections)
        bad['TEXD'] = bytes(len(sections['TEXD'][0])), sections['TEXD'][1]
        self.assertTrue(any('no vertex motion' in p for p in self.audit_sections(bad)))
        # Freeze only Fire while leaving other clips moving.
        vat = sections['VATX'][0]
        _, na, _, _ = struct.unpack_from('<4i', vat)
        asset = struct.unpack_from('<20i', vat, 16)
        strings = sections['STRS'][0].decode().split('\n')
        data = bytearray(sections['TEXD'][0])
        tex = struct.unpack_from('<8i', sections['TEXI'][0], asset[3] * 32)
        stride = asset[6] * asset[8] * 4
        for k in range(asset[10], asset[10] + asset[11]):
            cn, start, count, _, _ = struct.unpack_from('<3ifi', vat, 16 + na * 80 + k * 20)
            if strings[cn] == 'fire0':
                offset = tex[3] + start * stride
                data[offset:offset+count*stride] = data[offset:offset+stride] * count
        bad = dict(sections); bad['TEXD'] = bytes(data), sections['TEXD'][1]
        self.assertTrue(any('placeholder animation fire0' in p for p in self.audit_sections(bad)))
        # Removing a source sequence AND its metadata cannot evade source coverage.
        changed = copy.deepcopy(meta)
        changed['weapons']['LinkGun']['animations'] = [a for a in changed['weapons']['LinkGun']['animations'] if a['sequence'] != 'Select']
        self.assertTrue(any('Select' in p for p in checker.inspect_library(sections, changed, False)[0]))
        changed = copy.deepcopy(meta); changed['chars'][0]['prefab'] = 'nonexistent'
        self.assertTrue(any('char Bot: missing/placeholder mesh' in p for p in checker.inspect_library(sections, changed, False)[0]))
        self.assertTrue(any('missing default' in p for p in checker.inspect_library(sections, meta)[0]))

    def test_pose_snapshot_weapons_are_the_default(self):
        sections, meta = self.make_sections(vat=False)
        weapon = meta['weapons']['LinkGun']
        self.assertEqual(weapon['poses'], ['idle', 'fire0', 'fire1'])
        self.assertNotIn('vat', weapon)
        self.assertNotIn('animations', weapon)
        self.assertEqual(self.audit_sections(sections), [])
        # A pose-only weapon library is not held to the VAT asset contract ...
        self.assertEqual(checker.inspect_library(sections, meta, False)[0], [])
        # ... but it must still provide idle and fire snapshots in the prefab.
        broken = copy.deepcopy(meta)
        broken['weapons']['LinkGun']['poses'] = ['idle']
        self.assertTrue(any('missing pose roles fire' in p for p in checker.problems(broken)))
        broken = copy.deepcopy(meta)
        broken['weapons']['LinkGun']['poses'] = []
        self.assertTrue(any('missing pose snapshots' in p for p in checker.problems(broken)))
        # A pack that declares weapon VAT is checked against the VAT contract again.
        declared = copy.deepcopy(meta)
        declared['weapons']['LinkGun']['vat'] = ['idle']
        self.assertTrue(any('missing VAT animation mesh' in p
                            for p in checker.inspect_library(sections, declared, False)[0]))

    def test_vat_weapon_mode_is_opt_in(self):
        _, meta = self.make_sections(vat=False)
        with patch.dict(os.environ, {'GSVR_UT2_VAT_WEAPONS': '1'}):
            self.assertTrue(any('missing roles draw, holster' in p
                                for p in checker.problems(meta)))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(checker.problems(meta), [])
        self.assertTrue(any('missing roles draw, holster' in p
                            for p in checker.problems(meta, vat_weapons=True)))
        self.assertEqual(checker.problems(meta, vat_weapons=False), [])

    def test_missing_and_corrupt_split_payload(self):
        self.make_sections()
        for i in range(2):
            self.pb.add_texture(('extra', i), lambda: dict(w=128, h=128, mips=1, flags=0,
                fmt=0, data=b'\xff' * 65536, name=self.pb.name('extra')))
        main, parts = self.pb.build_bundle({}, part_limit=100000)
        self.assertTrue(parts)
        path = os.path.join(self.tmp.name, 'split.gup')
        with open(path, 'wb') as f:
            f.write(main)
        self.assertTrue(checker.check(path, default_roster=False, require_ui=False))
        for part in parts:
            with open(path + '.' + part['name'] + '.part', 'wb') as f:
                f.write(part['bytes'])
        self.assertEqual(checker.check(path, default_roster=False, require_ui=False), [])
        with open(path + '.' + parts[0]['name'] + '.part', 'r+b') as f:
            f.write(b'BAD!')
        self.assertIn('checksum/size', checker.check(path, default_roster=False, require_ui=False)[0])

    def test_not_json_search(self):
        path = os.path.join(self.tmp.name, 'fake.gup')
        with open(path, 'wb') as f:
            f.write(b'junk' + json.dumps({'models': {'weapons': {}, 'chars': []}}).encode())
        self.assertIn('invalid/incomplete pack', checker.check(path)[0])


class CubemapMaterials(unittest.TestCase):
    def test_cube_face_through_shader_and_envmap(self):
        props = {1: {'Diffuse': ('obj', 2), 'OutputBlending': assets.OB_TRANSLUCENT},
                 2: {'Material': ('obj', 3)}, 3: {'Faces': {1: ('obj', 4)}}, 4: {}}
        pkg = SimpleNamespace(name='Test', exports=['Shader', 'TexEnvMap', 'Cubemap', 'Texture'],
                              clsname=lambda e: e, obj_props=lambda i, _: props[i], full=lambda i: str(i))
        inst = SimpleNamespace(resolve=lambda p, i: (p, i))
        mat = assets.resolve_material(inst, pkg, 1)
        self.assertEqual(mat.tex, (pkg, 4))
        self.assertEqual(mat.kind, assets.KIND_ADDITIVE)
        self.assertIn('cubemap face approximation', mat.notes)
        props[3]['Faces'] = ('obj', 4)
        self.assertEqual(assets.resolve_material(inst, pkg, 1).tex, (pkg, 4))
        props[3]['Faces'] = {0: ('obj', 3)}  # cycles terminate without a fake texture
        self.assertIsNone(assets.resolve_material(inst, pkg, 1).tex)


if __name__ == '__main__':
    unittest.main()
