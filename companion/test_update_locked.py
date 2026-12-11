"""Offline lock, process-boundary and detached-worker regression tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(__file__))
import updater
import update_helper
import update_processes


class LockedUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'install'
        self.stage = self.root / updater.STAGING / 'new'
        self.stage.mkdir(parents=True)
        self.files = ['GSVR.exe', '_internal/base_library.zip']
        for tree, content in ((self.root, 'old'), (self.stage, 'new')):
            for f in self.files:
                p = tree / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content)
            updater.write_manifest(str(tree), '1.0' if content == 'old' else '2.0', 'windows-x64', self.files)
        (self.root / updater.STAGING / 'pending').touch()
        self.job = dict(root=str(self.root), stage=str(self.stage), kind='frozen', files=self.files,
                        pids=[[123, str(self.root / 'GSVR.exe'), 42]], timeout=1,
                        argv=[str(self.root / 'GSVR.exe'), '--gui', 'with spaces'])

    def apply(self, **kw):
        return updater.apply(str(self.stage), str(self.root), 'frozen', self.files, log=lambda _: None, **kw)

    def test_locked_path_rolls_back_and_preserves_stage(self):
        rename = os.rename
        def locked(src, dst):
            if str(src) == str(self.root / self.files[1]):
                e = PermissionError('sharing violation')
                e.winerror = 32
                raise e
            return rename(src, dst)
        with patch.object(updater.os, 'rename', side_effect=locked), patch.object(updater.time, 'sleep'):
            with self.assertRaises(updater.FilesLocked):
                self.apply()
        for f in self.files:
            self.assertEqual((self.root / f).read_text(), 'old')
            self.assertEqual((self.stage / f).read_text(), 'new')
        self.apply()
        self.assertEqual((self.root / self.files[1]).read_text(), 'new')

    def test_injected_failure_preserves_stage(self):
        with self.assertRaises(updater.UpdateError):
            self.apply(_fail_after=1)
        self.apply()
        self.assertEqual(updater.read_manifest(str(self.root))[0], '2.0')

    def test_helper_wait_then_swap_then_relaunch(self):
        events = []
        def wait(pids, timeout):
            self.assertEqual(pids, self.job['pids'])
            events.append('wait')
            return True
        def apply(*args):
            events.append('swap')
            updater.apply(*args, log=lambda _: None)
        def spawn(argv, cwd):
            self.assertEqual(argv, self.job['argv'])
            self.assertEqual(cwd, str(self.root))
            events.append('launch')
        self.assertEqual(update_helper.run(self.job, wait=wait, spawn=spawn, apply=apply), 0)
        self.assertEqual(events, ['wait', 'swap', 'launch'])
        self.assertFalse((self.root / updater.STAGING / 'pending').exists())

    def test_helper_timeout_does_not_swap_or_launch(self):
        with patch.object(updater, 'spawn_detached') as spawn:
            self.assertEqual(update_helper.run(self.job, wait=lambda *_: False, spawn=spawn), 1)
            spawn.assert_not_called()
        self.assertEqual((self.root / self.files[0]).read_text(), 'old')
        self.assertFalse(json.loads((self.root / '.gsvr-update-result.json').read_text())['ok'])

    def test_helper_failure_rolls_back_and_relaunches_old(self):
        def fail(*args):
            updater.apply(*args, log=lambda _: None, _fail_after=1)
        calls = []
        self.assertEqual(update_helper.run(self.job, wait=lambda *_: True,
                                          spawn=lambda *a, **k: calls.append(a), apply=fail), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual((self.root / self.files[0]).read_text(), 'old')

    def test_pending_cleanup_does_not_delete_stage(self):
        updater.cleanup_old(str(self.root), 'frozen')
        self.assertTrue(self.stage.exists())

    def test_helper_start_handshake_and_protocol(self):
        helper_dir = Path(self.tmp.name) / 'detached'
        helper_dir.mkdir()
        (self.stage / 'gsvr-update-helper.exe').write_bytes(b'helper')
        parent = [456, str(self.root / 'GSVR.exe'), 99]
        captured = []
        def spawn(argv, cwd):
            captured.append((argv, cwd))
            Path(argv[-1] + '.ready').touch()
            return object()
        with patch.object(updater.tempfile, 'mkdtemp', return_value=str(helper_dir)), \
             patch.object(update_processes, 'identity', return_value=parent), \
             patch.object(updater, 'spawn_detached', side_effect=spawn):
            updater.start_helper(str(self.stage), str(self.root), 'frozen', self.files, self.job['pids'])
        job = json.loads((helper_dir / 'job.json').read_text())
        self.assertEqual(job['pids'], self.job['pids'] + [parent])
        self.assertEqual(job['files'], self.files)
        self.assertEqual(captured[0][1], str(helper_dir))
        self.assertEqual((helper_dir / 'gsvr-update-helper.exe').read_bytes(), b'helper')
        self.assertNotIn('token', job)

    def test_shutdown_only_targets_matching_process_identity(self):
        class Kernel:
            def __init__(self):
                self.signalled = []
            def SetEvent(self, handle):
                self.signalled.append(handle)
            def CloseHandle(self, handle):
                pass
        k = Kernel()
        p = self.job['pids'][0]
        with patch.object(update_processes, 'siblings', return_value=[p]), \
             patch.object(update_processes, 'identity', return_value=[p[0], 'other.exe', 999]), \
             patch.object(update_processes, 'kernel', return_value=k), \
             patch.object(update_processes, 'wait', return_value=True):
            update_processes.request_exit(str(self.root))
        self.assertEqual(k.signalled, [])

    def test_wait_release_and_timeout(self):
        ticks = [0]
        def sleep(_):
            ticks[0] += 1
        self.assertTrue(update_processes.wait([1], 5, alive=lambda _: ticks[0] < 2,
                                             sleep=sleep, clock=lambda: ticks[0]))
        self.assertFalse(update_processes.wait([1], 1, alive=lambda _: True,
                                              sleep=sleep, clock=lambda: ticks[0]))

    def test_pid_reuse_is_not_waited_for(self):
        with patch.object(update_processes, 'identity', return_value=[123, 'other.exe', 43]):
            self.assertTrue(update_processes.wait(self.job['pids'], 0))

    def test_install_boundary(self):
        self.assertTrue(update_processes.under_root(str(self.root / 'child.exe'), str(self.root)))
        self.assertFalse(update_processes.under_root(str(self.root) + '-other/child.exe', str(self.root)))


if __name__ == '__main__':
    unittest.main()
