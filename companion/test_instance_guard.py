import json
import os
import tempfile
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import instance_guard as ig


class FakeLock:
    available = True

    def __init__(self, path):
        self.closed = False

    def acquire(self):
        return self.available

    def close(self):
        self.closed = True


class InstanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def guard(self, role='gui', **kw):
        g = ig.Guard(role, directory=self.tmp.name, env={}, **kw)
        self.addCleanup(g.close)
        return g

    @unittest.skipIf(ig.runtime.WIN, 'POSIX process lookup')
    def test_dead_pid_identity(self):
        with mock.patch.object(ig.os, 'kill', side_effect=ProcessLookupError):
            self.assertIsNone(ig.identity(123))

    def test_fake_contention(self):
        with mock.patch.object(FakeLock, 'available', False):
            g = self.guard(lock_factory=FakeLock)
            self.assertFalse(g.acquire())
            self.assertIsNone(g.server)

    def test_opt_out_never_touches_lock(self):
        factory = mock.Mock(side_effect=AssertionError)
        g = ig.Guard('gui', directory=self.tmp.name, lock_factory=factory, env={'GSVR_ALLOW_MULTI': '1'})
        self.assertTrue(g.acquire())
        g.close()
        factory.assert_not_called()
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_os_lock_roles_release_and_stale_record(self):
        patch = mock.patch.object(ig.socket, 'socket')
        sock = patch.start()
        sock.return_value.getsockname.return_value = ('127.0.0.1', 1234)
        self.addCleanup(patch.stop)
        first, second, service = self.guard(), self.guard(), self.guard('service')
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        self.assertTrue(service.acquire())
        first.close()
        # Dead PID, changed executable and old creation time cannot block a new owner.
        with open(first.path + '.json', 'w') as f:
            json.dump({'identity': [99999999, '/old/executable', 'old']}, f)
        third = self.guard()
        self.assertTrue(third.acquire())
        self.assertEqual(third.read()['identity'], ig.identity(os.getpid()))

    def test_stale_identity_never_contacted_or_terminated(self):
        g = self.guard()
        with mock.patch.object(g, 'read', return_value={'identity': [123, '/old', 'old']}), \
                mock.patch.object(ig, 'identity', return_value=[123, '/new', 'new']), \
                mock.patch.object(ig.socket, 'create_connection') as connect, \
                mock.patch.object(ig.os, 'kill') as kill:
            self.assertFalse(g.notify())
            g.terminate_owner()
            connect.assert_not_called()
            kill.assert_not_called()

    def test_poll_authentication_and_commands(self):
        g = self.guard()
        g.server = mock.Mock()
        g.record = {'token': 'secret'}
        g.callback = mock.Mock()
        client = mock.MagicMock()
        g.server.accept.return_value = (client, ('127.0.0.1', 1234))
        client.__enter__.return_value = client
        client.recv.return_value = b'wrong close'
        g.poll()
        g.callback.assert_not_called()
        client.sendall.assert_not_called()
        client.recv.return_value = b'secret focus'
        g.poll()
        g.callback.assert_called_once_with('focus')
        client.sendall.assert_called_once_with(b'ok')

    def test_gui_activation_and_close(self):
        g = self.guard()
        root, close = mock.Mock(), mock.Mock()
        g.attach_gui(root, close)
        g.callback('focus')
        root.deiconify.assert_called_once()
        root.lift.assert_called_once()
        root.focus_force.assert_called_once()
        g.callback('close')
        close.assert_called_once()

    def test_authenticated_activation(self):
        owner, other = self.guard(), self.guard()
        try:
            self.assertTrue(owner.acquire())
        except PermissionError as exc:
            self.skipTest(f'Loopback sockets unavailable: {exc}')
        seen = []
        owner.callback = seen.append
        thread = threading.Thread(target=lambda: [owner.poll() for _ in range(100)])
        thread.start()
        try:
            self.assertTrue(other.notify())
            self.assertEqual(seen, ['focus'])
        finally:
            owner.close()
            thread.join()

    def test_guard_releases_on_exception_and_duplicate_does_not_run(self):
        g = self.guard(lock_factory=FakeLock)
        fn = mock.Mock(side_effect=RuntimeError)
        with mock.patch.object(ig, 'Guard', return_value=g), mock.patch.object(ig.socket, 'socket') as sock:
            sock.return_value.getsockname.return_value = ('127.0.0.1', 1234)
            with self.assertRaises(RuntimeError):
                ig.guarded('gui')(fn)()
        self.assertTrue(g.lock.closed)
        with mock.patch.object(ig, 'Guard') as cls:
            cls.return_value.acquire.return_value = False
            fn.reset_mock()
            self.assertEqual(ig.guarded('service')(fn)(), 0)
            fn.assert_not_called()
            cls.return_value.close.assert_called_once()

    def test_release_frees_lock_while_owner_is_still_running(self):
        parent = self.guard()
        self.assertTrue(parent.acquire())
        with mock.patch.dict(ig.active, {'gui': parent}, clear=True):
            self.assertIs(ig.release('gui'), parent)
            replacement = self.guard()              # the replacement starts during parent teardown
            self.assertTrue(replacement.acquire())
        self.assertTrue(parent.closed)

    def test_update_relaunch_hands_lock_to_replacement_before_spawn(self):
        import gui
        parent = self.guard()
        self.assertTrue(parent.acquire())
        order = []

        def spawn(argv, cwd=None):
            order.append('spawn')
            replacement = self.guard()
            order.append('acquired' if replacement.acquire() else 'duplicate')
            replacement.close()
            return mock.Mock()

        with mock.patch.dict(ig.active, {'gui': parent}, clear=True), \
                mock.patch.object(gui.updater, 'spawn_detached', side_effect=spawn):
            gui.relaunch_after_update(['replacement'])
        self.assertEqual(order, ['spawn', 'acquired'])
        self.assertTrue(parent.closed)


if __name__ == '__main__':
    unittest.main()
