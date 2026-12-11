"""Resource policy, settings compatibility, live admission and complete synthetic NFS pack identity."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'tools')]
import buildprog
import buildsched as B
import convert_speed as C
import gui
import preconvert
from test_nfsu2_car_classes import fixture


class Policy(unittest.TestCase):
    def test_service_changes_persist_before_resizing(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as td:
            state = types.SimpleNamespace(lock=threading.Lock(), convert_speed='balanced',
                                          convert_speed_path=str(Path(td) / 'conversion_settings.json'),
                                          worker_rule=types.SimpleNamespace(at=10))
            with patch.object(B.SCHED, 'speed_changed') as resize:
                self.assertFalse(gui.companion.State.set_convert_speed(state, 'bad')['ok'])
                resize.assert_not_called()
                self.assertTrue(gui.companion.State.set_convert_speed(state, 'max')['ok'])
                self.assertEqual(C.load(state.convert_speed_path), 'max')
                self.assertIsNone(state.worker_rule.at)
                resize.assert_called_once()
                with patch.object(C, 'save', side_effect=OSError('read only')):
                    self.assertFalse(gui.companion.State.set_convert_speed(state, 'eco')['ok'])
                self.assertEqual(state.convert_speed, 'max')
                resize.assert_called_once()

    def test_http_speed_validation_without_socket(self):
        calls = []
        state = types.SimpleNamespace(set_convert_speed=lambda value: (calls.append(value) or {'ok': value in C.LEVELS}))
        handler_class = gui.companion.make_handler(state)
        handler = object.__new__(handler_class)
        handler.client_address = ('127.0.0.1', 1234)
        handler.path = '/conversion/speed?level=max'
        responses = []
        handler._send = lambda code, *args: (responses.append(code) or code)
        handler.headers = {'Host': '127.0.0.1'}
        handler.do_POST()
        self.assertEqual(responses[-1], 405)
        self.assertFalse(calls)
        handler.headers[gui.companion.GUI_HEADER] = '1'
        self.assertEqual(handler.do_POST(), 200)
        self.assertEqual(calls, ['max'])
        handler.path = '/conversion/speed?level=invalid'
        self.assertEqual(handler.do_POST(), 400)
        handler.client_address = ('192.0.2.1', 1234)
        handler.do_POST()
        self.assertIn(responses[-1], (403, 405))        # beta.21: a non-loopback peer is refused (403) before the route is looked at

    def test_cli_settings_persistence(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as td:
            path = str(Path(td) / 'conversion_settings.json')
            self.assertEqual(C.load(path), C.DEFAULT)
            Path(path).write_text('{}')
            self.assertEqual(C.load(path), C.DEFAULT)
            for level in C.LEVELS:
                C.save(path, level)
                self.assertEqual(C.load(path), level)
            C.save(path, C.DEFAULT)
            self.assertEqual(C.load(path), C.DEFAULT)

    def test_counts(self):
        for cores, free, expected in [(1, 32, (1, 1, 1)), (4, 32, (2, 2, 3)),
                                      (16, 64, (2, 4, 15)), (16, 3, (2, 2, 2)),
                                      (None, 32, (1, 1, 1)), (16, None, (1, 1, 1))]:
            self.assertEqual(tuple(C.workers(v, cores, free, 32) for v in C.LEVELS), expected)
        for free in (float('nan'), float('inf'), -1):
            self.assertEqual(C.workers('max', 16, free), 1)
        self.assertEqual(C.workers('balanced', 16, 32, 8), 2)
        self.assertEqual(C.workers(C.DEFAULT, 8, 32, 32), B.worker_count(8, 32, False))
        self.assertEqual(C.workers(C.DEFAULT, 8, 32, 32, vrchat_running=True), 1)
        self.assertEqual(C.normalize([]), C.DEFAULT)
        self.assertEqual(C.normalize('garbage'), C.DEFAULT)
        self.assertEqual(C.normalize('balanced'), 'balanced')
        self.assertFalse(C.is_level(C.DEFAULT))
        self.assertTrue(C.is_level('balanced'))

    def test_worker_counts_per_level_idle_and_game_running(self):
        def configured(level, vrchat_running, idle=True, playing=False):
            rule = B.WorkerRule(cpu=lambda: 8, free=lambda: 32, vrchat=lambda: vrchat_running, speed=lambda: level)
            scheduler = B.Scheduler(log=lambda _: None)
            scheduler.configure(B.Env(idle=lambda: idle, playing=lambda: playing, workers=rule,
                                      speed=lambda: level, ram_total=lambda: 32))
            return rule(), scheduler.cap()

        # idle (no game / VRChat): DEFAULT is the beta.19 pool, capped by the shared background limit.
        self.assertEqual(configured(C.DEFAULT, False), (6, 4))
        self.assertEqual(configured('eco', False), (2, 2))
        self.assertEqual(configured('balanced', False), (4, 4))
        self.assertEqual(configured('max', False), (7, 7))
        # VRChat / another detected game runs (but the player is still in the hub): DEFAULT stays at 1;
        # only an explicitly chosen level raises the pool.
        self.assertEqual(configured(C.DEFAULT, True), (1, 1))
        self.assertEqual(configured('eco', True), (2, 2))
        self.assertEqual(configured('balanced', True), (4, 4))
        self.assertEqual(configured('max', True), (7, 7))
        # A world's play heartbeat keeps the existing absolute single-worker hold for every level.
        for level in (C.DEFAULT,) + C.LEVELS:
            self.assertEqual(configured(level, True, idle=False, playing=True)[1], 1)

    def test_old_settings_files_load_as_default(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as td:
            path = str(Path(td) / 'conversion_settings.json')
            for saved in ('', '{}', 'not json', '{"worlds": "legacy"}',
                          '{"convert_speed": null}', '{"convert_speed": "garbage"}'):
                Path(path).write_text(saved)
                self.assertEqual(C.load(path), C.DEFAULT, saved)
            Path(path).write_text('{"convert_speed": "max"}')
            self.assertEqual(C.load(path), 'max')

    def test_preconvert_uses_same_policy(self):
        for level in C.LEVELS:
            self.assertEqual(preconvert.background_workers(cpu=12, free_ram_gb=24, total_ram_gb=32, speed=level),
                             C.workers(level, 12, 24, 32))

    def test_live_resize_drains_and_admits(self):
        level = ['max']
        rule = B.WorkerRule(cpu=lambda: 8, free=lambda: 32, vrchat=lambda: False, speed=lambda: level[0])
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: True, workers=rule, speed=lambda: level[0]))
        work = [s.begin(str(i), game='hl', kind=B.BG) for i in range(7)]
        level[0] = 'eco'
        rule.at = None
        s.speed_changed()
        self.assertEqual(s.cap(), 2)
        self.assertEqual(len([w for w in work if w.state == B.RUNNING]), 7)
        self.assertEqual(s.background_headroom(), 0)
        ready = threading.Event()
        added = []
        th = threading.Thread(target=lambda: (added.append(s.begin('new', game='ro', kind=B.BG)), ready.set()), daemon=True)
        th.start()
        self.assertFalse(ready.wait(.1))
        level[0] = 'max'
        rule.at = None
        s.speed_changed()
        self.assertFalse(ready.wait(.1))  # seven old jobs still occupy the seven slots
        s.finish(work.pop())
        self.assertTrue(ready.wait(2))
        for w in work + added:
            s.finish(w)
        th.join(2)
        self.assertEqual(s.status()['conversion_speed'], 'max')

    def test_play_holds_do_not_change_choice(self):
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: False, playing=lambda: True, workers=lambda: 15, speed=lambda: 'max'))
        self.assertEqual(s.cap(), 1)
        self.assertEqual(s.background_headroom(), 0)
        self.assertEqual(s.status()['conversion_speed'], 'max')
        self.assertEqual(preconvert.hold_reason(0), 'disk')

    def test_settings_compatibility_and_controller_smoke(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as td:
            path = Path(td) / 'gui.json'
            with patch.object(gui, 'settings_path', return_value=str(path)):
                for saved in ({'worlds': 'legacy'}, {'convert_speed': 'garbage'}, {'convert_speed': None}):
                    path.write_text(json.dumps(saved))
                    c = gui.Controller()
                    self.assertEqual(c.settings['convert_speed'], C.DEFAULT)
                    self.assertNotIn('--convert-speed', c.argv())
                c = gui.Controller()
                c.active_port = None
                for level in C.LEVELS:
                    self.assertTrue(c.conversion_speed(level))
                    loaded = gui.Controller()
                    self.assertEqual(loaded.settings['convert_speed'], level)
                    with patch.object(loaded, 'official_worlds', return_value=[]):
                        argv = loaded.argv()
                    self.assertEqual(argv[argv.index('--convert-speed') + 1], level)
                self.assertTrue(c.conversion_speed(C.DEFAULT))
                self.assertEqual(gui.Controller().settings['convert_speed'], C.DEFAULT)
                self.assertNotIn('--convert-speed', gui.Controller().argv())
                self.assertFalse(c.conversion_speed('invalid'))

    def test_cli_smoke(self):
        r = subprocess.run([sys.executable, '-B', str(HERE / 'companion.py'), '--help'], capture_output=True, text=True, timeout=30, env=dict(os.environ, GSVR_ALLOW_MULTI='1'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--convert-speed {eco,balanced,max}', r.stdout)

    def test_priority_applies_to_attached_and_running_child(self):
        level = ['eco']
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: True, workers=lambda: 2, speed=lambda: level[0]))
        w = s.begin('one', game='hl', kind=B.BG)
        proc = object()
        with patch.object(C, 'set_priority', return_value=True) as apply:
            s.attach(w, proc)
            apply.assert_called_with(proc, 'eco')
            level[0] = 'max'
            s.speed_changed()
            apply.assert_called_with(proc, 'max')
        s.finish(w)

    def test_all_ui_languages(self):
        for key in ('title', 'eco', 'balanced', 'max', 'default', 'warning', 'badge', 'back', 'game', 'laptop', 'failed'):
            self.assertTrue(all(gui.i18n.CATALOG['speed.' + key]))
            self.assertEqual(len(gui.i18n.CATALOG['speed.' + key]), 3)


class Determinism(unittest.TestCase):
    def test_complete_packs_serial_and_levels(self):
        with tempfile.TemporaryDirectory(dir=HERE.parent) as td:
            root = fixture(Path(td) / 'input')
            cars = ['350z', 'corolla', 'taxi', 'suv']
            baseline = None
            for level in ('serial', C.DEFAULT) + C.LEVELS:
                n = 1 if level == 'serial' else C.workers(level, 8, 32, 32)
                scheduler = B.Scheduler(log=lambda _: None)
                scheduler.configure(B.Env(idle=lambda: True, workers=lambda: n,
                                          speed=lambda: C.DEFAULT if level == 'serial' else level))
                def build(car):
                    out = Path(td) / (level + '-' + car + '.gsn')
                    with scheduler.scope(B.BG, 'nfsu2'):
                        result = buildprog.run([sys.executable, '-B', str(HERE.parent / 'tools/nfsu2_pack.py'),
                                                'build', 'car', car, '--game-root', str(root), '--out', str(out)], timeout=60)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    return hashlib.sha256(out.read_bytes()).hexdigest()
                started = time.perf_counter()
                with patch.object(B, 'SCHED', scheduler), concurrent.futures.ThreadPoolExecutor(max_workers=n) as pool:
                    hashes = list(pool.map(build, cars))
                print('synthetic NFS packs: %s workers=%d wall=%.3fs' % (level, n, time.perf_counter() - started), flush=True)
                if baseline is None:
                    baseline = hashes
                self.assertEqual(hashes, baseline)
            print('synthetic NFS serial SHA256:', dict(zip(cars, baseline)), flush=True)


if __name__ == '__main__':
    unittest.main()
