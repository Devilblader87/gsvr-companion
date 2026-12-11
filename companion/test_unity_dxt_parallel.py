"""DXT workers preserve block order and therefore byte-identical pack output."""
import struct
import sys
import threading
import time
import types
import unittest
from unittest import mock

import unitygame as U
import unitytex as T


class ParallelDXT(unittest.TestCase):
    def pack(self, data, width=2048, height=2048):
        pb = U.PackBuilder()
        pb.texs.append(dict(w=width, h=height, mips=1, flags=0, fmt=T.FMT_DXT1,
                            data=data, name=pb.name('texture')))
        return pb.build_bundle({})

    def test_bounded_workers_and_pack_order(self):
        threads = set()
        class Blocks:
            def __init__(self, start=0, end=262144):
                self.start, self.end = start, end
                self.shape = (end - start,)
            def __getitem__(self, sl):
                return Blocks(sl.start, min(sl.stop, self.end))
            def astype(self, dtype):
                return self
            def tobytes(self):
                return struct.pack('<Q', self.start) * (self.end - self.start)
        def color(np, blocks):
            threads.add(threading.current_thread().name)
            time.sleep(.005)
            return blocks
        with mock.patch.dict(sys.modules, {'numpy': types.SimpleNamespace()}), \
                mock.patch.object(T, '_blocks', return_value=Blocks()), \
                mock.patch.object(T, '_color_blocks', side_effect=color):
            with mock.patch.object(T, 'DXT_WORKERS', 1):
                serial = T.encode_level(b'', 2048, 2048, T.FMT_DXT1)
            threads.clear()
            with mock.patch.object(T, 'DXT_WORKERS', 4):
                parallel = T.encode_level(b'', 2048, 2048, T.FMT_DXT1)
            self.assertGreater(len(threads), 1)
            self.assertLessEqual(len(threads), 4)
            self.assertEqual(serial, parallel)
            self.assertEqual(self.pack(serial), self.pack(parallel))

    def test_real_numpy_dxt1_and_dxt5(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('NumPy not installed')
        data = np.random.default_rng(42).integers(0, 256, (1024, 1024, 4), dtype=np.uint8).tobytes()
        for fmt in (T.FMT_DXT1, T.FMT_DXT5):
            with mock.patch.object(T, 'DXT_WORKERS', 1):
                serial = T.encode_level(data, 1024, 1024, fmt)
            with mock.patch.object(T, 'DXT_WORKERS', 4):
                parallel = T.encode_level(data, 1024, 1024, fmt)
            self.assertEqual(serial, parallel)
