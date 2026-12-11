"""Replay model requests through common routing with registered, game-free builders."""
import itertools
import types
from unittest import mock

import buildsched as B
import models
import plugins
import ut2004
from test_models_queue import Base, FakeConv


class ModelKinds(Base):
    def test_all_kinds_reach_scheduler_or_explicit_error(self):
        scheduler = B.Scheduler(log=lambda _: None)
        scheduler.configure(B.Env(idle=lambda: False, workers=lambda: 1))
        admissions = []

        class ScheduledConv(FakeConv):
            def build(inner, cache_dir, mod, game_root, log=print):
                work = scheduler.begin(mod)
                try:
                    admissions.append((mod, scheduler.label()[0]))
                    return super().build(cache_dir, mod, game_root, log)
                finally:
                    scheduler.finish(work)

        conv = ScheduledConv()
        fixture = types.SimpleNamespace(MOD='fixture', models_conv=lambda state: conv)
        self.st.mconv = self.st.umodels = self.st.nfsmodels = conv
        for mod in ('unity', 'fixture', 'nfsu2', 'ut2004', *models.PREWARM_MODS):
            self.st.index[mod] = {'game_root': '/fake', 'maps': {}}
        specs = ('unity.cloverpit.main', 'unity.lethal.level3',
                 'fixture.tom.colt.frag', *models.PREWARM_MODS,
                 'nfsu2.car.240sx', 'ut2004.dm-rankin', 'unknown.pack')
        with mock.patch.object(B, 'SCHED', scheduler), \
                mock.patch.object(plugins, '_loaded', True), \
                mock.patch.object(plugins, '_games', [fixture, ut2004]):
            for spec, fmt, warm, playing, req in itertools.product(
                    specs, (None, '2'), (False, True), (False, True), ('m791250', 'm70049')):
                request = {'models': spec, 'req': req}
                if fmt:
                    request['fmt'] = fmt
                if warm:
                    request['warm'] = '1'
                self.st.playing = lambda: playing
                with self.subTest(request=request, playing=playing):
                    with self.st.lock:
                        self.st.models_queue.clear()
                    before = len(admissions)
                    self.st.handle('cmd', request)
                    row = self.wait_row(req, 'error' if spec == 'unknown.pack' else 'ready', timeout=4)
                    negotiated = spec + '@v2' if fmt and spec.startswith(('unity.', 'ut2004.')) else spec
                    self.assertEqual(row['spec'], negotiated)
                    self.assertEqual(self.st.models['req'], req)
                    if spec == 'unknown.pack':
                        self.assertIn('unknown mod', row['error'])
                    else:
                        self.assertEqual(len(admissions), before + 1)
                        self.assertEqual(admissions[-1][0], row['spec'])
                        expected = B.HINT if warm and not spec.startswith('unity.') else B.LIVE
                        self.assertEqual(admissions[-1][1], expected)
                    self.assertFalse(scheduler.requests)
