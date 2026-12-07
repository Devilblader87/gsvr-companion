"""Synthetic UI packages only: glyph layout, asset extraction and pack validation."""
import copy
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

from test_ut2004 import PkgWriter, C, end, texture_export, dxt1_block
import ut2004_pkg as pk
import ut2004_ui as ui
import ut2004_pack_check as checker
import unitygame as ug
import ut2004


def valid_ui():
    layout = ui.layout()
    textures = {}
    for w in layout['widgets'].values():
        for field in ('WidgetTexture', 'DigitTexture'):
            if field in w:
                textures[w[field]] = dict(index=0, width=512, height=512)
    return dict(version=1, hud_layout=layout, textures=textures, materials={}, missing=[],
                fonts={name: dict(pages=[0], glyphs=[dict(codepoint=65, rect=[1, 2, 3, 4], page=0, advance=4)]) for name in ui.FONTS},
                strings={package+'.'+cls: {'Synthetic': 'fixture'} for package, classes in ui.TEXT_CLASSES.items() for cls in classes},
                sounds={ui.ANNOUNCER + '.Generic.' + name: 0 for name in ui.EVENT_SOUNDS})


class UI(unittest.TestCase):
    def test_font_binary_pages_and_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            w = PkgWriter()
            tc = w.imp('Engine', 'Class', 'Texture')
            fc = w.imp('Engine', 'Class', 'Font')
            # A package/group sharing the Font's name must not hide the font.
            w.exp(w.imp('Core', 'Class', 'Package'), 'Synthetic', end(w))
            t = w.exp(tc, 'Page', texture_export(w, pk.TEXF_DXT1, 8, [(8, 8, dxt1_block()*4)]))
            body = end(w) + C(2) + struct.pack('<iiiiB', 0, 0, 0, 0, 0) + struct.pack('<iiiiB', 1, 2, 3, 4, 0)
            body += C(1) + C(t) + struct.pack('<ii', 2, 0) + C(0)
            f = w.exp(fc, 'Synthetic', body)
            Path(d, 'Textures').mkdir()
            path = Path(d, 'Textures', 'UT2003Fonts.utx')
            path.write_bytes(w.build())
            inst = pk.Install(d)
            try:
                p = inst.package('UT2003Fonts')
                result = ui.read_font(p, f)
                self.assertEqual(result['glyphs'][1], dict(codepoint=1, rect=[1, 2, 3, 4], page=0, advance=5))
                b = ug.PackBuilder()
                exp = ui.Exporter(inst, b)
                exp.font('UT2003Fonts.Synthetic')
                self.assertEqual(exp.ui['fonts']['UT2003Fonts.Synthetic']['pages'], [0])
                self.assertEqual((b.texs[0]['w'], b.texs[0]['h']), (8, 8))
                exp.font('UT2003Fonts.Synthetic')
                self.assertEqual(len(b.texs), 1)
            finally:
                inst.close()

    def test_ui_keeps_uncompressed_atlas_coordinates(self):
        import ut2004_assets as assets
        raw = dict(name='synthetic', fmt=pk.TEXF_RGBA8, mips=[
            (1024, 1024, b'\xff' * (1024*1024*4)),
            (512, 512, b'\xff' * (512*512*4))])
        self.assertEqual(assets.convert_texture(raw)['w'], 512)
        self.assertEqual(assets.convert_texture(raw, 16384, rgba_cap=16384)['w'], 1024)

    def test_sound_and_localization_from_synthetic_install(self):
        from test_ut2004_models import wav
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'Sounds').mkdir(); Path(d, 'System').mkdir()
            w = PkgWriter()
            sc = w.imp('Engine', 'Class', 'Sound')
            group = w.exp(w.imp('Core', 'Class', 'Package'), 'Generic', end(w))
            w.exp(sc, 'Double_Kill', end(w) + wav(8000, 1, 16, [0, 16384, -16384]), outer=group)
            Path(d, 'Sounds', 'announcermale2k4.uax').write_bytes(w.build())
            Path(d, 'System', 'xgame.int').write_text('[MultiKillMessage]\nKillString[0]="synthetic 100% reward"\n')
            inst = pk.Install(d)
            try:
                b = ug.PackBuilder(); result = ui.Exporter(inst, b).run()
                self.assertEqual(result['sounds'][ui.ANNOUNCER + '.Generic.Double_Kill'], 0)
                self.assertEqual(struct.unpack('<3f', b.audio[0]['pcm']), (0, .5, -.5))
                self.assertEqual(result['strings']['XGame.MultiKillMessage']['KillString[0]'], 'synthetic 100% reward')
            finally:
                inst.close()

    def test_font_truncated_or_invalid_page_rejected(self):
        for glyph_page, tail in ((1, b'\0'), (0, b'')):
            with tempfile.TemporaryDirectory() as d:
                w = PkgWriter()
                fc = w.imp('Engine', 'Class', 'Font')
                data = end(w) + C(1) + struct.pack('<iiiiB', 0, 0, 2, 3, glyph_page)
                data += C(1) + C(1) + struct.pack('<ii', 0, 0) + tail
                f = w.exp(fc, 'Font', data)
                path = Path(d, 'Font.utx'); path.write_bytes(w.build())
                p = pk.Pkg(str(path))
                try:
                    with self.assertRaises((ValueError, IndexError)):
                        ui.read_font(p, f)
                finally:
                    p.close()

    def test_checker_requires_every_element_and_assets(self):
        complete = valid_ui()
        self.assertEqual(checker.ui_problems(complete, 1, 1), [])
        for name in ui.REQUIRED:
            broken = copy.deepcopy(complete)
            del broken['hud_layout']['elements'][name]
            self.assertTrue(checker.ui_problems(broken, 1, 1), name)
        for table in ('fonts', 'sounds', 'textures', 'strings'):
            broken = copy.deepcopy(complete); broken[table] = {}
            self.assertTrue(checker.ui_problems(broken, 1, 1), table)
        broken = copy.deepcopy(complete)
        broken['fonts'][ui.FONTS[0]]['pages'] = [1]
        self.assertTrue(checker.ui_problems(broken, 1, 1))
        self.assertTrue(checker.ui_problems(complete, 0, 0))
        self.assertTrue(checker.ui_problems(None))

    def test_checker_reads_section_directory(self):
        with tempfile.TemporaryDirectory() as d:
            b = ug.PackBuilder()
            b.texs.append(dict(w=512, h=512, mips=1, flags=0, name=b.name('synthetic'), data=b'\0'*(512*512*4)))
            b.audio.append(dict(rate=8000, pcm=b'\0'*32, name=b.name('synthetic')))
            g = dict(models=dict(weapons={}, chars=[]), ui=valid_ui())
            b.extra.append(('UTGP', json.dumps(g).encode(), 1))
            path = Path(d, 'test.gup'); path.write_bytes(b.build({}))
            self.assertEqual(checker.check(path, default_roster=False, min_chars=0, min_weapons=0), [])
            del g['ui']
            b.extra = [('UTGP', json.dumps(g).encode(), 1)]
            path.write_bytes(b.build({}))
            self.assertTrue(checker.check(path, default_roster=False, min_chars=0, min_weapons=0))
            g['ui'] = {'hud_layout': [1]}
            b.extra = [('UTGP', json.dumps(g).encode(), 1)]
            path.write_bytes(b.build({}))
            self.assertTrue(checker.check(path, default_roster=False, min_chars=0, min_weapons=0))
            path.write_bytes(b'not a pack ' + json.dumps(g).encode())
            self.assertTrue(checker.check(path, default_roster=False, min_chars=0, min_weapons=0))

    def test_missing_install_explicit_and_cache_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            result = ui.Exporter(pk.Install(d), ug.PackBuilder()).run()
            self.assertIn('HudContent', result['missing'])
            self.assertTrue(checker.ui_problems(result))
            Path(d, 'Sounds').mkdir(); Path(d, 'System').mkdir()
            Path(d, 'Sounds', 'announcer.uax').write_bytes(b'synthetic')
            Path(d, 'System', 'XGame.int').write_text('[MultiKillMessage]\n')
            self.assertEqual(len(ut2004.input_files(d, 'dm-test')), 2)
            self.assertIn('ut2004_ui.py', ut2004.CONVERTER_FILES)
            self.assertIn('ut2004_ui_layout.py', ut2004.CONVERTER_FILES)


if __name__ == '__main__':
    unittest.main()
