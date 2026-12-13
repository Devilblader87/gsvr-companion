"""Private manifest validation and legacy cache-key protection, no client required."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from ro_conv import api, wave_b_content

class Content(unittest.TestCase):
    def test_reject_legacy_injection_and_invalid_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'sprites.json'
            for sprites, drops in [({'prontera':['poring']},{}), ({'gef_fild01':['../x']},{}), ({},{'gef_fild01':[-1]})]:
                path.write_text(json.dumps({'schema':1,'sprites':sprites,'drops':drops}))
                with self.assertRaises(ValueError): wave_b_content.load(folder)

    def test_only_new_map_cache_keys_change(self):
        with patch.dict(os.environ, {}, clear=True):
            before = {n:api.pack_version(n) for n in api.LEGACY_MAP_ORDER}
            unprepared = api.pack_version('gef_fild01')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'sprites.json'
            path.write_text(json.dumps({'schema':1,'sprites':{n:['poring'] for n in wave_b_content.NAMES},'drops':{n:[501] for n in wave_b_content.NAMES}}))
            with patch.dict(os.environ, {'GSVR_RO_WAVE_B_DATA':folder}):
                self.assertEqual(before, {n:api.pack_version(n) for n in api.LEGACY_MAP_ORDER})
                self.assertNotEqual(unprepared, api.pack_version('gef_fild01'))
                first = api.pack_version('gef_fild01')
                path.write_text(path.read_text().replace('poring','poporing'))
                self.assertNotEqual(first, api.pack_version('gef_fild01'))

    def test_incomplete_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'sprites.json').write_text(json.dumps({'schema':1,'sprites':{},'drops':{}}))
            with self.assertRaisesRegex(ValueError,'incomplete'): wave_b_content.load(folder)

    def test_required_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'GSVR_RO_WAVE_B_DATA'): wave_b_content.load()

    def test_unavailable_hook(self):
        from ro_conv.wave_b_data import NAMES
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(api.unavailable(NAMES[0]))
            self.assertFalse(api.unavailable('prontera'))
            self.assertEqual(api.pack_version(NAMES[0])[-len('-wave-b-unprepared'):], '-wave-b-unprepared')   # cache key unchanged
        with patch.dict(os.environ, {'GSVR_RO_WAVE_B_DATA': '/x'}):
            self.assertFalse(api.unavailable(NAMES[0]))

    def test_sprite_alias_preserves_runtime_tag(self):
        from unittest.mock import Mock
        vfs = Mock()
        vfs.read.return_value = b'synthetic'
        with patch.object(api.sprite, 'convert_sprite', return_value={}) as convert, patch.object(api, 'item_resnames', return_value={}), patch.object(api, '_pair', side_effect=KeyError), patch.object(api.sprite,'build_set',return_value=(b'a',b'b')):
            api.mob_sprite_sections(vfs,'gef_fild01',sprite_names=['thief_bug_'],drop_items=[],source_aliases={'thief_bug_':'thief_bug_female'})
        self.assertEqual(convert.call_args.args[0],'thief_bug_')
        vfs.read.assert_any_call(api.PATH_MONSTER+'thief_bug_female.spr')
        vfs.read.assert_any_call(api.PATH_MONSTER+'thief_bug_female.act')
