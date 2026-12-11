"""Security boundary tests use synthetic assets, never a real game or profile key."""
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cacheguard


class CacheGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.install = self.root / 'game'
        self.install.mkdir()
        self.asset = self.install / 'game.pak'
        self.asset.write_bytes(b'own source assets')
        self.pack = self.root / 'cache.bin'
        self.raw = b'GSV1' + bytes(range(256)) * 100
        self.pack.write_bytes(self.raw)
        self.key = patch.object(cacheguard, '_KEY', b'a' * 32)
        self.key.start()
        self.addCleanup(self.key.stop)
        self.enc = patch.object(cacheguard, 'ENCRYPT', True)      # opt-in encryption path; default-off is tested below
        self.enc.start()
        self.addCleanup(self.enc.stop)

    def seal(self):
        cacheguard.protect(self.pack, cacheguard.fingerprint(self.install))

    def test_migration_and_served_bytes_identical(self):
        self.seal()
        first = self.pack.read_bytes()
        self.assertTrue(first.startswith(cacheguard.MAGIC))
        self.assertNotIn(self.raw, first)
        self.assertEqual(cacheguard.served(self.pack).read(), self.raw)
        self.assertEqual(cacheguard.size(self.pack), len(self.raw))
        self.seal()
        self.assertEqual(self.pack.read_bytes(), first)

    def test_copied_cache_wrong_machine_key_and_tamper(self):
        self.seal()
        with patch.object(cacheguard, '_KEY', b'b' * 32):
            with self.assertRaises(cacheguard.CacheDenied):
                cacheguard.served(self.pack)
        raw = bytearray(self.pack.read_bytes()); raw[-1] ^= 1
        self.pack.write_bytes(raw)
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.served(self.pack)

    def test_missing_and_resized_source_light_check(self):
        self.seal()
        stat = self.asset.stat()
        self.asset.write_bytes(b'x' * stat.st_size)              # moderate: same-size content change is NOT detected (no deep hashing)
        self.assertEqual(cacheguard.served(self.pack).read(), self.raw)
        self.asset.write_bytes(b'x' * (stat.st_size + 1))
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.served(self.pack)
        self.asset.unlink()
        self.install.rmdir()
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.served(self.pack)

    def test_empty_install_and_plain_prebuilt_refused(self):
        self.asset.unlink()
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.fingerprint(self.install)
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.served(self.pack)

    def test_builder_records_before_conversion_and_migrates_without_rebuild(self):
        @cacheguard.protected_build
        def build(game_root):
            return {'path': str(self.pack), 'cached': True}
        self.assertTrue(build(self.install)['cached'])
        self.assertEqual(cacheguard.served(self.pack).read(), self.raw)
        self.pack.write_bytes(self.raw)
        @cacheguard.protected_build
        def changed(game_root):
            self.asset.write_bytes(b'changed during build')
            return {'path': str(self.pack)}
        with self.assertRaises(cacheguard.CacheDenied):
            changed(self.install)

    def test_startup_migration_encrypts_but_does_not_invent_provenance(self):
        cacheguard.migrate_directory(self.root)
        self.assertTrue(self.pack.read_bytes().startswith(cacheguard.MAGIC))
        with cacheguard.open_cache(self.pack, 'rb') as f:
            self.assertEqual(f.read(), self.raw)
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.served(self.pack)
        self.seal()  # a real builder enrolls the existing bytes without conversion
        self.assertEqual(cacheguard.served(self.pack).read(), self.raw)

    def test_atomic_migration_failure_leaves_plain_file(self):
        with patch.object(cacheguard.os, 'replace', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                self.seal()
        self.assertEqual(self.pack.read_bytes(), self.raw)
        self.assertEqual(list(self.root.glob('.encrypted-*')), [])


class HTTPBoundaryTests(CacheGuardTests):
    def request(self, route, slot=None, method='GET', peer='127.0.0.1', host='localhost:38427'):
        import companion
        import threading
        from email.message import Message
        from types import SimpleNamespace
        slot = slot or {'state': 'ready', 'path': str(self.pack), 'key': 'key', 'req': '1', 'map': 'valve/test'}
        st = SimpleNamespace(args=SimpleNamespace(http_log=None, wait_max=0), lock=threading.Lock(),
                             world_ok=True, slots={'current': slot, 'next': slot}, models=slot, holo=slot,
                             rose=slot, ro=slot, hot={str(self.pack): self.raw},
                             note_world_contact=lambda *a: None,
                             wait_current=lambda: (slot, {'world_ok': True}),
                             wait_models=lambda: slot)
        handler = companion.make_handler(st).__new__(companion.make_handler(st))
        handler.command = method
        handler.path = route
        handler.client_address = (peer, 1234)
        handler.headers = Message(); handler.headers['Host'] = host
        handler.wfile = io.BytesIO()
        handler.request_version = 'HTTP/1.1'
        handler.requestline = method + ' ' + route + ' HTTP/1.1'
        with patch.object(companion, 'world_status', side_effect=lambda s: s):
            handler._route()
        head, body = handler.wfile.getvalue().split(b'\r\n\r\n', 1)
        return head, body

    def test_http_bytes_head_hot_and_missing_install(self):
        self.seal()
        for path in ['/pack/current.bin', '/pack/next.bin', '/pack/models.bin',
                     '/pack/hologram.bin', '/pack/rose.rpg1', '/pack/ro.pack']:
            head, body = self.request(path)
            self.assertIn(b'200 OK', head)
            self.assertEqual(body, self.raw)
        head, body = self.request('/pack/current.bin', method='HEAD')
        self.assertIn(('Content-Length: %d' % len(self.raw)).encode(), head)
        self.assertEqual(body, b'')
        self.asset.unlink()
        head, body = self.request('/pack/current.bin')
        self.assertIn(b'403', head)
        self.assertIn(b'source install', body)

    def test_box_and_wait_and_parts(self):
        self.seal()
        slot = {'state': 'ready', 'path': str(self.pack), 'key': 'key', 'req': '1',
                '_parts': [str(self.pack)], '_head': b'box'}
        head, body = self.request('/pack/models.bin', slot)
        self.assertEqual(body, b'box' + self.raw)
        slot['parts'] = [{'path': str(self.pack)}]
        head, body = self.request('/pack/models.1.bin', slot)
        self.assertEqual(body, self.raw)
        head, body = self.request('/pack/wait.bin')
        self.assertTrue(body.startswith(self.raw))
        self.assertTrue(body.endswith(b'GSVW'))
        self.asset.unlink()
        for path in ['/pack/models.bin', '/pack/wait.bin']:
            head, body = self.request(path, slot)
            self.assertIn(b'403', head)

    def test_raw_pack_export_route_is_not_available(self):
        head, body = self.request('/pack/export.bin')
        self.assertIn(b'404', head)
        self.assertEqual(body, b'not found\n')

    def test_network_and_foreign_host_rejected_before_assets(self):
        for peer, host, code in [('192.0.2.1', 'localhost', b'403'),
                                 ('127.0.0.1', 'evil.example', b'421')]:
            head, body = self.request('/pack/current.bin', peer=peer, host=host)
            self.assertIn(code, head)
        import companion
        from email.message import Message
        headers = Message(); headers['Host'] = 'localhost'; headers['Host'] = 'evil.example'
        self.assertEqual(companion.local_request_status('127.0.0.1', headers), 421)
        for host in ['', 'localhost:bad', 'localhost:99999', 'localhost:0', '127.0.0.1.evil', '[::1]']:
            self.assertEqual(companion.local_request_status('127.0.0.1', {'Host': host}), 421)
        for host in ['localhost', '127.0.0.1', '127.0.0.1:38427']:
            self.assertIsNone(companion.local_request_status('127.0.0.1', {'Host': host}))
        server = companion.Server.__new__(companion.Server)
        server.server_address = ('0.0.0.0', 38427)
        with self.assertRaises(ValueError):
            server.server_bind()


class KeyTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX profile file permissions')
    def test_profile_key_survives_restart_and_is_private(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(cacheguard.Path, 'home', return_value=Path(folder)), patch.object(cacheguard, '_KEY', None):
                first = cacheguard.key()
                cacheguard._KEY = None
                self.assertEqual(cacheguard.key(), first)
                keyfile = Path(folder) / '.config/gsvr/cache-key-v1'
                self.assertEqual(keyfile.stat().st_mode & 0o777, 0o600)
                self.assertEqual(len(first), 32)

    @unittest.skipUnless(os.name == 'nt', 'requires native Windows DPAPI')
    def test_dpapi_roundtrip_and_tamper(self):
        secret = b'user-bound key' * 3
        wrapped = cacheguard._dpapi(secret)
        self.assertNotIn(secret, wrapped)
        self.assertEqual(cacheguard._dpapi(wrapped, True), secret)
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard._dpapi(wrapped[:-8] + b'corrupt!', True)


if __name__ == '__main__':
    unittest.main()


class ModerateDefaultTests(unittest.TestCase):
    """beta.21 default: no cache encryption, no deep hashing; light ownership check only."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.install = self.root / 'game'
        self.install.mkdir()
        (self.install / 'game.pak').write_bytes(b'own source assets')
        self.pack = self.root / 'cache.bin'
        self.raw = b'GSV1' + bytes(range(256)) * 10
        self.pack.write_bytes(self.raw)

    def test_default_off_and_plaintext_untouched(self):
        self.assertFalse(cacheguard.ENCRYPT)
        cacheguard.protect(self.pack, cacheguard.fingerprint(self.install))
        self.assertEqual(self.pack.read_bytes(), self.raw)
        self.assertEqual(cacheguard.served(self.pack).read(), self.raw)
        self.assertEqual(cacheguard.size(self.pack), len(self.raw))
        cacheguard.migrate_directory(str(self.root))
        self.assertEqual(self.pack.read_bytes(), self.raw)

    def test_light_fingerprint_is_size_only(self):
        fp = cacheguard.fingerprint(self.install)
        self.assertEqual(list(fp['files'].values()), [[17]])
        cacheguard.verify(fp)
        (self.install / 'game.pak').write_bytes(b'x' * 18)
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.verify(fp)

    def test_fingerprint_memo(self):
        calls = []
        real = cacheguard.fingerprint
        cacheguard._FP_MEMO.clear()
        def counting(r):
            calls.append(r)
            return real(r)
        cacheguard.fingerprint = counting
        try:
            a = cacheguard.fingerprint_cached(self.install)
            b = cacheguard.fingerprint_cached(str(self.install))
            self.assertEqual(len(calls), 1)             # memo hit, no second walk
            self.assertIs(a, b)
            (self.install / 'game.pak').write_bytes(b'x' * 18)   # key file size changed -> invalidated
            cacheguard.fingerprint_cached(self.install)
            self.assertEqual(len(calls), 2)
            cacheguard._FP_MEMO[os.path.realpath(self.install)] = (-1e9, a)   # expired -> re-walk
            cacheguard.fingerprint_cached(self.install)
            self.assertEqual(len(calls), 3)
            (self.install / 'game.pak').unlink()          # install gone -> still refused despite memo
            with self.assertRaises(cacheguard.CacheDenied):
                cacheguard.fingerprint_cached(self.install)
        finally:
            cacheguard.fingerprint = real
            cacheguard._FP_MEMO.clear()

    def test_missing_or_empty_install_refused(self):
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.fingerprint(self.root / 'nope')
        (self.install / 'game.pak').write_bytes(b'')
        with self.assertRaises(cacheguard.CacheDenied):
            cacheguard.fingerprint(self.install)
