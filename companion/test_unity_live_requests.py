"""Replay the beta.19 field requests through the real handler and worker."""
import threading
import time
from unittest import mock

import buildsched as B
import companion
import unitygame as U
from test_models_queue import Base


class UnityRequests(Base):
    def test_field_requests_register_before_preflight_and_finish(self):
        scheduler = B.Scheduler(log=lambda _: None)
        scheduler.configure(B.Env(idle=lambda: True, workers=lambda: 1))
        self.st.umodels = U.CompanionBuilder()
        self.st.index['unity'] = {'game_root': '/fake', 'roots': {}}
        self.st.playing = lambda: True  # warm world demand must also run during play
        requests = [
            {'models': 'unity.cloverpit.main', 'req': 'u1', 'fmt': '2'},
            {'models': 'unity.cloverpit.main', 'req': 'u3', 'fmt': '2'},
            {'models': 'unity.cloverpit.main', 'req': 'u1'},
            *[{'models': 'unity.lethal.level' + str(n), 'req': 'warm2', 'warm': '1', 'fmt': '2'}
              for n in (3, 4, 7)],
        ]
        calls, logs = [], []
        def preflight(cache, spec, root, log, pause=None):
            # Fake expensive preflight: scheduler admission must already exist.
            self.assertTrue(any(spec in line and 'P1' in line for line in scheduler.decisions))
            calls.append(spec)
            if 'level7' in spec:
                raise RuntimeError('fixture unreadable')
            return dict(size=10, cached=False, seconds=.01, path='/fake', key=spec, parts=[])
        with mock.patch.object(B, 'SCHED', scheduler), mock.patch.object(companion, 'log', logs.append), \
                mock.patch.object(self.st.umodels, '_build', side_effect=preflight):
            for i, request in enumerate(requests):
                self.st.handle('cmd', request)
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    with self.st.lock:
                        rows = list(self.st.models_queue)
                    if len(rows) == i + 1 and rows[-1]['state'] in ('ready', 'error'):
                        break
                    time.sleep(.01)
                self.assertEqual(len(calls), i + 1, logs)
                self.assertEqual(rows[-1]['state'], 'error' if i == 5 else 'ready', logs)
                self.assertEqual(rows[-1]['_kind'], 'live')
            self.assertEqual(sum('models: ready' in line for line in logs), 5)
            self.assertIn('fixture unreadable', self.st.models['error'])
