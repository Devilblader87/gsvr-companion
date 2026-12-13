"""Wave B maps without their owner data must never be background-prebuilt through the REAL ro_conv package
(beta.28 log: 'Prepare Wave B ...' failures for every Wave B map). Root cause: ro_conv/__init__.py did not export
`unavailable`, so rosebuild.conv_unavailable(merge_audio(ro_conv), name) was always False."""
import os, unittest
from unittest.mock import patch

import ro_conv, rosebuild
from ro_conv.wave_b_data import NAMES


class WaveBPrebuildSkip(unittest.TestCase):
    def test_package_exports_hook(self):
        self.assertTrue(callable(getattr(ro_conv, "unavailable", None)))

    def test_unprepared_wave_b_is_skipped_through_the_audio_view(self):
        conv = rosebuild.merge_audio(ro_conv)
        env = {k: v for k, v in os.environ.items() if k != "GSVR_RO_WAVE_B_DATA"}
        with patch.dict(os.environ, env, clear=True):
            for name in ("pay_fild05", "gl_knt02", "mjolnir_01"):
                self.assertIn(name, NAMES)
                self.assertTrue(rosebuild.conv_unavailable(conv, name), name)
            self.assertFalse(rosebuild.conv_unavailable(conv, "prontera"))

    def test_prepared_wave_b_is_built(self):
        conv = rosebuild.merge_audio(ro_conv)
        with patch.dict(os.environ, {"GSVR_RO_WAVE_B_DATA": "/x"}):
            self.assertFalse(rosebuild.conv_unavailable(conv, "pay_fild05"))


if __name__ == "__main__":
    unittest.main()
