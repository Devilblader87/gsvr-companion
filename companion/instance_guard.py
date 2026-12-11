"""Per-install, per-role lifetime locks and authenticated loopback activation.

The OS lock is authoritative: stale metadata never permits stealing a live lock.
Files remain in place on release so contenders cannot lock different inodes.
"""
import functools
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time

import runtime


def identity(pid):
    if runtime.WIN:
        import update_processes
        return update_processes.identity(pid)
    try:
        os.kill(pid, 0)
        # ps is available on both macOS and Linux; includes process creation time.
        start = subprocess.check_output(['ps', '-p', str(pid), '-o', 'lstart='], text=True, errors='replace').strip()
        exe = (os.path.realpath(f'/proc/{pid}/exe') if sys.platform.startswith('linux') else
               subprocess.check_output(['ps', '-p', str(pid), '-o', 'comm='], text=True, errors='replace').strip())
        return [pid, exe, start] if start else None
    except Exception:                    # noqa: BLE001 - an unreadable identity must never stop the app from starting
        return None


class FileLock:
    def __init__(self, path):
        self.file = open(path, 'a+b')

    def acquire(self):
        try:
            if runtime.WIN:
                import msvcrt
                self.file.seek(0)
                if not self.file.read(1):
                    self.file.write(b' ')
                    self.file.flush()
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except (BlockingIOError, PermissionError):
            return False
        except OSError as exc:
            if exc.errno in (11, 13, 36):
                return False
            raise

    def close(self):
        self.file.close()


class Guard:
    def __init__(self, role, directory=None, lock_factory=FileLock, env=None):
        self.role = role
        self.disabled = (os.environ if env is None else env).get('GSVR_ALLOW_MULTI') == '1'
        self.lock = None
        self.server = None
        self.closed = False
        self.callback = None
        self.lock_factory = lock_factory
        root = os.path.normcase(os.path.realpath(runtime.install_root()))
        digest = hashlib.sha256(root.encode()).hexdigest()[:24]
        base = directory or (os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'GSVR') if runtime.WIN
                             else os.path.join(os.path.expanduser('~'), '.cache', 'GSVR'))
        self.path = os.path.join(base, f'instance-{digest}-{role}')

    def read(self):
        try:
            with open(self.path + '.json', encoding='utf-8') as f:
                record = json.load(f)
                return record if isinstance(record, dict) else {}
        except (OSError, ValueError):
            return {}

    def acquire(self):
        if self.disabled:
            return True
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.lock = self.lock_factory(self.path + '.lock')
        if not self.lock.acquire():
            return False
        try:
            self.server = socket.socket()
            self.server.bind(('127.0.0.1', 0))
            self.server.listen(8)
            self.server.settimeout(0.01)
            self.closed = False
            self.record = {'identity': identity(os.getpid()), 'token': secrets.token_hex(32),
                           'port': self.server.getsockname()[1], 'started': time.time()}
            # Lock ownership makes stale records (dead PID, reused PID, changed exe) harmless.
            with open(self.path + '.json', 'w', encoding='utf-8') as f:
                json.dump(self.record, f)
            return True
        except BaseException:
            self.close()
            raise

    def notify(self, command='focus'):
        record = self.read()
        owner = record.get('identity')
        if not isinstance(owner, list) or len(owner) != 3 or not isinstance(owner[0], int) or identity(owner[0]) != owner:
            return False
        try:
            with socket.create_connection(('127.0.0.1', record['port']), timeout=2) as client:
                client.sendall((record['token'] + ' ' + command).encode())
                return client.recv(16) == b'ok'
        except (OSError, KeyError, TypeError):
            return False

    def poll(self):
        if not self.server or self.closed:
            return
        try:
            client, _ = self.server.accept()
        except (socket.timeout, OSError):
            return
        with client:
            client.settimeout(0.2)
            try:
                request = client.recv(256).decode()
                token, command = request.split(' ', 1)
                if secrets.compare_digest(token, self.record['token']) and command in ('focus', 'close'):
                    if self.callback:
                        self.callback(command)
                    client.sendall(b'ok')
            except (OSError, ValueError):
                pass

    def attach_gui(self, root, close):
        def action(command):
            if command == 'close':
                close()
                self.closed = True
            else:
                root.deiconify()
                root.lift()
                root.focus_force()
        self.callback = action
        def pump():
            self.poll()
            if not self.closed and root.winfo_exists():
                root.after(100, pump)
        root.after(100, pump)

    def attach_service(self, close):
        def action(command):
            if command == 'close':
                close()
            else:
                Guard('gui').notify()
        self.callback = action
        def pump():
            while not self.closed:
                self.poll()
        if self.server:
            threading.Thread(target=pump, daemon=True).start()

    def duplicate(self, gui=False):
        owner = self.read().get('identity')
        # A service launch should raise the GUI too, if one exists.
        if self.role == 'service' and Guard('gui').notify():
            return
        if self.notify():
            return
        import i18n
        i18n.set_lang(os.environ.get('GSVR_LANG') or i18n.resolve('auto'))
        from i18n import tr
        if gui:
            from tkinter import messagebox
            if messagebox.askyesno('GSVR', tr('instance.unresponsive')):
                Guard('service').notify('close')
                self.terminate_owner(owner)
        else:
            print(tr('instance.running'), file=sys.stderr)
            if sys.stdin is not None and sys.stdin.isatty():
                if input(tr('instance.unresponsive') + ' [y/N] ').strip().lower() == 'y':
                    self.terminate_owner(owner)

    def terminate_owner(self, expected=None):
        """Only called after explicit confirmation; verify identity again before closing."""
        owner = self.read().get('identity')
        if expected is not None and owner != expected:
            return
        if not isinstance(owner, list) or len(owner) != 3 or not isinstance(owner[0], int) or identity(owner[0]) != owner:
            return
        if runtime.WIN:
            import ctypes
            import update_processes
            k = update_processes.kernel()
            k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            handle = k.OpenProcess(0x1001, False, owner[0])
            if handle:
                try:
                    if identity(owner[0]) == owner:
                        k.TerminateProcess(handle, 0)
                finally:
                    k.CloseHandle(handle)
        else:
            import signal
            os.kill(owner[0], signal.SIGTERM)

    def close(self):
        self.closed = True
        if self.server:
            self.server.close()
        if self.lock:
            self.lock.close()


active = {}


def release(role):
    """Release a role's lifetime lock before starting its replacement process.

    The decorated entry point keeps the OS lock until it has fully returned, so a
    replacement that starts during teardown would otherwise look like a duplicate,
    focus the exiting owner and quit. The guard stays in `active`; the decorator
    closes it again (harmlessly) when the entry point returns. On a failed spawn the
    caller may `acquire()` it again.
    """
    guard = active.get(role)
    if guard is not None:
        guard.close()
    return guard


def guarded(role):
    """Guard actual GUI/service entry points, never converters, installer or update helper."""
    def decorate(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            guard = Guard(role)
            try:
                if not guard.acquire():
                    guard.duplicate(gui=role == 'gui')
                    return 0
                active[role] = guard
                return fn(*args, **kwargs)
            finally:
                active.pop(role, None)
                guard.close()
        return run
    return decorate
