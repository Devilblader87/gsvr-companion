"""Radio contract tests: synthetic ADF/TXD only; no external service required."""
import base64
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'tools')]
import gtavc
from gta_rw import radio
from gta_rw.test_readers import dictionary
from gtavc_pack import Install


class RadioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'audio').mkdir()
        (self.root / 'models').mkdir()
        self.adf = self.root / 'audio/FLASH.ADF'
        self.mp3 = bytes.fromhex('fffb906c') + b'\0' * 15996
        self.adf.write_bytes(gtavc.xor_block(self.mp3))
        self.builder = gtavc.PackBuilder(converter=str(HERE.parent / 'tools/gtavc_pack.py'), frozen=False)
        self.out = self.root / 'radio.json'

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        radio.build(Install(str(self.root)), self.out)
        self.assertGreater(gtavc.validate_pack(self.out), 0)
        return json.loads(self.out.read_text())

    def key(self):
        gtavc.invalidate_inputs()
        return self.builder.cache_key(str(self.root), 'gtavc.radioinfo.a', str(self.root))[0]

    def test_order_names_missing_audio_and_art(self):
        doc = self.build()
        self.assertEqual(len(doc['stations']), 9)
        self.assertEqual(doc['off_title'], 'Radio Off')
        self.assertEqual([r['id'] for r in doc['stations']], [r[0] for r in radio.STATIONS])
        self.assertEqual([r['available'] for r in doc['stations']], [False, True] + [False]*7)
        self.assertEqual(doc['stations'][1]['seconds'], 1.0)
        self.assertTrue(all(r['logo'] is None for r in doc['stations']))
        self.adf.write_bytes(b'bad audio')
        self.assertFalse(self.build()['stations'][1]['available'])

    def test_frontend_logo_preferred_hud_fallback_and_rgba(self):
        original = dictionary()
        def texture(name):
            return original.replace(b'paint' + b'\0'*27, name.encode().ljust(32, b'\0'))
        (self.root / 'models/HUD.TXD').write_bytes(texture('RFlash'))
        row = self.build()['stations'][1]
        self.assertEqual(row['logo']['texture'], 'RFlash')
        self.assertEqual(base64.b64decode(row['logo']['rgba']), bytes([255,0,0,255])*16)
        # Distinct top/bottom rows ensure raw Unity uploads aren't upside down.
        asymmetric = texture('flash').replace(bytes([0,0,255,255])*16,
                                               bytes([0,0,255,255])*8 + bytes([255,0,0,255])*8)
        (self.root / 'models/fronten2.txd').write_bytes(asymmetric)
        logo = self.build()['stations'][1]['logo']
        self.assertEqual(logo['source'], 'models/fronten2.txd')
        self.assertEqual(base64.b64decode(logo['rgba'])[:4], bytes([0,0,255,255]))
        (self.root / 'models/fronten2.txd').write_bytes(b'truncated')
        doc = self.build()
        self.assertEqual(doc['stations'][1]['logo']['source'], 'models/hud.txd')
        self.assertTrue(doc['warnings'])

    def test_keys_follow_adf_and_every_logo_input(self):
        key = self.key()
        self.adf.write_bytes(self.adf.read_bytes() + b'x')
        self.assertNotEqual(key, self.key())
        key = self.key()
        for name in radio.TEXTURES:
            path = self.root / 'models' / name
            path.write_bytes(b'fixture')
            self.assertNotEqual(key, self.key(), name)
            key = self.key()
            st = path.stat()
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1))
            self.assertNotEqual(key, self.key(), 'nanosecond update ' + name)
            key = self.key()
            path.unlink()
            self.assertNotEqual(key, self.key(), 'remove ' + name)
            key = self.key()
        self.assertTrue(self.builder.cache_path(str(self.root), 'gtavc.radioinfo.a', str(self.root)).endswith('.json'))

    def test_validation_rejects_malformed_contract(self):
        doc = self.build()
        mutations = [lambda d: d.update(version=2), lambda d: d['stations'].pop(),
                     lambda d: d['stations'][0].update(id='flash'),
                     lambda d: d['stations'][0].update(url='https://untrusted.invalid'),
                     lambda d: d['stations'][0].update(seconds=float('nan')),
                     lambda d: d['stations'][0].update(available=1),
                     lambda d: d['stations'][0].update(index=True),
                     lambda d: d['stations'][0].update(logo=dict(width=999999, height=2, rgba='')),
                     lambda d: d['stations'][0].update(logo=dict(width=2, height=2, rgba='!!!!'))]
        for mutate in mutations:
            broken = copy.deepcopy(doc); mutate(broken)
            self.out.write_text(json.dumps(broken))
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(self.out)

    def test_dispatch_single_batch_and_cached_rebuild(self):
        self.assertEqual(gtavc.parse_spec('gtavc.radioinfo.a'), ('radioinfo','a'))
        self.assertIsNone(gtavc.parse_spec('gtavc.radioinfo.b'))
        self.assertEqual(gtavc.parse_batch('gtavc.car.infernus,radioinfo.a'), ['gtavc.car.infernus','gtavc.radioinfo.a'])
        run = subprocess.run([sys.executable, self.builder.converter, 'build', 'radioinfo', 'a',
                              '--game-root', str(self.root), '--out', str(self.out)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        gtavc.validate_pack(self.out)
        batch = self.root / 'batch.txt'
        batch.write_text('radioinfo\ta\t' + str(self.out) + '\n')
        run = subprocess.run([sys.executable, self.builder.converter, 'batch', '--game-root', str(self.root),
                              '--list', str(batch)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('@done radioinfo.a ', run.stdout)
        # Bypass only the real-install encryption guard for these synthetic files.
        self.builder._build = self.builder._build.__wrapped__.__get__(self.builder)
        result = self.builder.build(str(self.root), 'gtavc.radioinfo.a', str(self.root), log=lambda _: None)
        self.assertTrue(self.builder.hit(str(self.root), 'gtavc.radioinfo.a', str(self.root)))
        Path(result['path']).write_text('{"format":"gtavc-radio"}')
        self.assertIsNone(self.builder.hit(str(self.root), 'gtavc.radioinfo.a', str(self.root)))
        self.builder.build(str(self.root), 'gtavc.radioinfo.a', str(self.root), log=lambda _: None)

    def test_catalogue_http_route_without_network(self):
        import companion
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        state = SimpleNamespace(args=SimpleNamespace(http_log=None, cache_dir=str(self.root)),
                                lock=threading.Lock(), index={'gtavc': {'game_root': str(self.root)}},
                                xg={'gtavc': {'builder': self.builder}}, world_ok=True,
                                note_world_contact=lambda *args: None)
        handler_type = companion.make_handler(state)
        h = handler_type.__new__(handler_type)
        h.path = '/stream/gtavc/radio/catalog.json'
        h.headers = {'Host': '127.0.0.1:38499'}
        h.client_address = ('127.0.0.1', 12345)
        h.command = 'GET'
        codes, headers = [], {}
        h.send_response = codes.append
        h.send_header = lambda key, val: headers.update({key: val})
        h.end_headers = lambda: None
        def request():
            h.wfile = io.BytesIO()
            with patch.object(companion, 'log'):
                h._route_inner()
            return codes[-1], h.wfile.getvalue()
        self.assertEqual(request()[0], 404)
        final = self.builder.cache_path(str(self.root), 'gtavc.radioinfo.a', str(self.root))
        radio.build(Install(str(self.root)), final)
        code, body = request()
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['spec'], 'gtavc.radioinfo.a')
        self.assertEqual(headers['Content-Type'], 'application/json')
        h.command = 'HEAD'
        self.assertEqual(request(), (200, b''))
        state.world_ok = False
        self.assertEqual(request()[0], 403)
        state.world_ok = True
        h.command = 'GET'
        Path(final).write_text('{"format":"gtavc-radio"}')
        self.assertEqual(request()[0], 404)

    def test_range_head_missing_and_xor(self):
        class Handler:
            headers = {'Range': 'bytes=8-23'}
            command = 'GET'
            def __init__(self): self.wfile = io.BytesIO(); self.response = {}; self.code = None
            def send_response(self, code): self.code = code
            def send_header(self, key, value): self.response[key] = value
            def end_headers(self): pass
        h = Handler()
        gtavc.send_radio(h, str(self.root), 'flash', lambda code, text: self.fail(text))
        self.assertEqual(h.code, 206)
        self.assertEqual(h.wfile.getvalue(), self.mp3[8:24])
        h = Handler(); h.command = 'HEAD'
        gtavc.send_radio(h, str(self.root), 'flash', lambda code, text: self.fail(text))
        self.assertEqual(h.wfile.getvalue(), b'')
        h = Handler(); h.headers = {'Range': 'bytes=999999-'}
        gtavc.send_radio(h, str(self.root), 'flash', lambda code, text: self.fail(text))
        self.assertEqual(h.code, 416)
        missing = []
        gtavc.send_radio(Handler(), str(self.root), 'wave', lambda code, text: missing.append(code))
        self.assertEqual(missing, [404])


if __name__ == '__main__':
    unittest.main()
