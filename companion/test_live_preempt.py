"""Regression tests for live requests overtaking in-process conversion."""
import ast
import pathlib
import threading
import time
import unittest

import buildcheckpoint
import buildsched as B


class LivePreempt(unittest.TestCase):
    def test_dxt_loop_pauses_and_resumes(self):
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: True, workers=lambda: 1, ram_total=lambda: 32))
        bg = s.begin('unity.cloverpit.level0', kind=B.BG)
        s.attach_inproc(bg)
        steps = []
        stop = threading.Event()
        def dxt():
            # Run the real DXT chunk loop with fake numpy work, without needing numpy.
            import sys
            import types
            from unittest import mock
            import unitytex
            class Blocks:
                shape = (32768 * 200,)
                def __getitem__(self, _slice):
                    return self
                def astype(self, _type):
                    return self
                def tobytes(self):
                    return b"block"
            def color(_np, blocks):
                steps.append(1)
                if not stop.is_set():
                    time.sleep(.005)
                return blocks
            with buildcheckpoint.scope(lambda: s.checkpoint(bg)):
                with mock.patch.dict(sys.modules, {"numpy": types.SimpleNamespace()}), \
                        mock.patch.object(unitytex, '_blocks', return_value=Blocks()), \
                        mock.patch.object(unitytex, '_color_blocks', side_effect=color):
                    unitytex.encode_level(b'', 4, 4, unitytex.FMT_DXT1)
        thread = threading.Thread(target=dxt, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 1
            while not steps and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertTrue(steps, "fake DXT builder did not enter the chunk loop")
            live = s.begin('unity.cloverpit.main', kind=B.LIVE)
            s.attach_inproc(live)
            time.sleep(.05)
            at = len(steps)
            time.sleep(.05)
            self.assertEqual(len(steps), at)
            self.assertEqual(bg.state, B.PAUSED)
            self.assertTrue(any('preempts' in line for line in s.decisions))
            s.finish(live)
            deadline = time.monotonic() + 1
            while len(steps) == at and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertGreater(len(steps), at)
        finally:
            stop.set()
            s.finish(bg)
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_every_explicit_builder_loop_checkpoints_each_iteration(self):
        # Universal structural guard, including nested loops and compact suites.
        # N=1 explicit iteration; numpy DXT batches contain at most 32768 blocks.
        for name in ('unitygame.py', 'unitytex.py'):
            tree = ast.parse(pathlib.Path(__file__).with_name(name).read_text())
            for loop in ast.walk(tree):
                if isinstance(loop, (ast.For, ast.While)):
                    first = loop.body[0]
                    self.assertTrue(isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
                                    and isinstance(first.value.func, ast.Name)
                                    and first.value.func.id == 'checkpoint', (name, loop.lineno))

    def test_inproc_pauses_when_playing(self):
        playing = [False]
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: True, playing=lambda: playing[0]))
        bg = s.begin('unity.bg', kind=B.BG)
        s.attach_inproc(bg)
        playing[0] = True
        s.poke()
        self.assertEqual(bg.state, B.PAUSED)
        s.finish(bg)

    def test_active_world_and_pending_live_hold_preconvert(self):
        s = B.Scheduler(log=lambda _: None)
        world = ['labs']
        s.configure(B.Env(idle=lambda: True, game_now=lambda: 'unity', world=lambda: world[0]))
        self.assertEqual(s.hold_reason('unity.cloverpit'), 'world active')
        world[0] = None
        self.assertIsNone(s.hold_reason('unity.cloverpit'))
        s.request('models', 'unity.cloverpit.main', 'u1')
        self.assertEqual(s.hold_reason('ut2004'), 'live request queued')
        s.request_done('models', 'unity.cloverpit.main', 'u1')
        self.assertIsNone(s.hold_reason('ut2004'))

    def test_request_memory_collision_roundtrip(self):
        import gamereg
        import requestids
        import tempfile
        memory = {}
        for kind, spec in [('models', 'unity.cloverpit.main'), ('models', 'ut2004.dm-rankin'), ('holo', 'ut2004.dm-rankin')]:
            gamereg.note_requests(memory, {kind: {'mod': spec, 'req': 'u1', 'state': 'queued'}}, 1)
        records = memory['_requests']
        self.assertEqual(len(records), 3)
        self.assertIn(requestids.storage_key('models', 'unity.cloverpit.main', 'u1'), records)
        with tempfile.TemporaryDirectory(dir=pathlib.Path(__file__).parent) as cache:
            self.assertTrue(gamereg.save_memory(cache, memory))
            self.assertEqual(gamereg.load_memory(cache)['_requests'], records)

    def test_watchdog_is_scoped_and_fires_once_at_ten_seconds(self):
        now = [0.0]
        s = B.Scheduler(log=lambda _: None, clock=lambda: now[0])
        s.configure(B.Env(idle=lambda: True))
        a = ('models', 'unity.cloverpit.main', 'u1')
        b = ('map', 'ut2004/dm-rankin', 'u1')
        s.request(*a)
        s.request(*b)
        with s.scope(B.LIVE, request=a):
            work = s.begin(a[1])
            s.attach_inproc(work)
        now[0] = 9.99
        s.poke()
        self.assertEqual(s.status()['warnings'], [])
        now[0] = 10
        s.poke()
        warning = s.status()['warnings']
        self.assertEqual(len(warning), 1)
        self.assertIn('ut2004/dm-rankin', warning[0])
        self.assertIn('not started within 10 s', warning[0])
        s.poke()
        self.assertEqual(sum('not started within' in x for x in s.decisions), 1)
        s.request_done(*b)
        self.assertEqual(s.status()['warnings'], [])
        s.finish(work)
        s.request_done(*a)

    def test_queue_collision(self):
        import companion
        import types
        state = types.SimpleNamespace(models_queue=[], seq=0)
        state._models_queue_find_locked = lambda *a: companion.State._models_queue_find_locked(state, *a)
        for spec, kind in [('unity.cloverpit.main', 'live'), ('ut2004.dm-rankin', 'live'), ('ut2004.dm-rankin', 'warm')]:
            companion.State._models_queue_add_locked(state, spec, 'u1', kind)
        companion.State._models_queue_start_locked(state, 'ut2004.dm-rankin', 'u1', 'live')
        self.assertEqual([r['state'] for r in state.models_queue], ['queued', 'building', 'queued'])
        for row in state.models_queue:
            B.SCHED.request_done('models', row['spec'], row['req'])

    def test_boost_acknowledges_only_matching_request(self):
        s = B.Scheduler(log=lambda _: None)
        s.configure(B.Env(idle=lambda: True))
        bg = s.begin('unity.cloverpit.main', kind=B.BG)
        s.attach_inproc(bg)
        identity = ('models', bg.id, 'u1')
        s.request(*identity)
        s.request('models', 'ut2004.dm-rankin', 'u1')
        s.boost(bg.id, request=identity)
        self.assertTrue(s.requests[identity]['started'])
        self.assertFalse(s.requests[('models', 'ut2004.dm-rankin', 'u1')]['started'])
        s.finish(bg)
