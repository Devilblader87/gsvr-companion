"""_pcm_from_wav (numpy / optional Rust) is byte-identical to the beta.25 pure Python _pcm_from_wav_py: fixed cases + random WAV fuzz."""
import io, os, random, struct, sys, unittest, wave
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug


def mkwav(ch, sw, sr, frames):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(frames)
    return b.getvalue()


def outcome(fn, wav, cap):
    try:
        return ("ok", fn(wav, cap))
    except Exception as e:                                     # noqa: BLE001
        return ("err", type(e).__name__)


class PcmEquiv(unittest.TestCase):
    def check(self, wav, cap):
        a = outcome(ug._pcm_from_wav_py, wav, cap)
        b = outcome(ug._pcm_from_wav, wav, cap)
        self.assertEqual(a, b)
        return a

    def test_fixed(self):
        rnd = random.Random(1)
        for ch in (1, 2, 3, 6):
            for sw in (1, 2):
                for sr in (8000, 22050, 44100, 48000, 96000):
                    for nfr in (0, 1, 2, 5, 33, 1000):
                        raw = bytes(rnd.randrange(256) for _ in range(nfr * ch * sw))
                        for cap in (22050, 11025, 48000, 7000):
                            self.check(mkwav(ch, sw, sr, raw), cap)

    def test_extremes(self):
        for sw in (1, 2):
            for v in (b"\x00", b"\xff", b"\x80", b"\x7f"):
                self.check(mkwav(2, sw, 44100, v * (sw * 2 * 101)), 22050)

    def test_bad_input(self):
        self.assertIsNone(ug._pcm_from_wav(b"RIFFnope", 22050))
        self.assertEqual(ug._pcm_from_wav(b"", 22050), ug._pcm_from_wav_py(b"", 22050))
        self.assertIsNone(ug._pcm_from_wav(mkwav(1, 4, 22050, b"\0" * 16), 22050))     # 32 bit: unsupported -> None like before

    def test_truncated_data_chunk(self):
        w = bytearray(mkwav(2, 2, 44100, bytes(range(256)) * 4))
        for cut in (1, 2, 3, 5, 7):                                                    # header claims more data than present, odd lengths
            self.check(bytes(w[:-cut]), 22050)

    def test_fuzz(self):
        rnd = random.Random(20261211)
        for _ in range(600):
            ch, sw = rnd.choice((1, 2, 3, 4, 8)), rnd.choice((1, 2))
            sr = rnd.choice((4000, 8000, 11025, 22050, 32000, 44100, 48000, 88200, 192000))
            nfr = rnd.randrange(0, 4000)
            raw = bytes(rnd.randrange(256) for _ in range(nfr * ch * sw))
            wav = mkwav(ch, sw, sr, raw)
            if rnd.random() < 0.3:
                wav = wav[:max(0, len(wav) - rnd.randrange(0, 9))]
            self.check(wav, rnd.choice((22050, 16000, 44100, 8000)))

    def test_header_fuzz(self):
        rnd = random.Random(7)
        base = mkwav(2, 2, 44100, bytes(rnd.randrange(256) for _ in range(4000)))
        for _ in range(400):
            w = bytearray(base)
            for _k in range(rnd.randrange(1, 4)):
                w[rnd.randrange(0, 60)] = rnd.randrange(256)
            self.check(bytes(w), 22050)


class PcmRust(PcmEquiv):
    """same cases through the Rust library (GSVR_RUST_PCM=1); skipped when gsvr_pcm is not built for this host."""

    def setUp(self):
        os.environ["GSVR_RUST_PCM"] = "1"
        ug._RUST_PCM[:] = [None, False]
        if ug._rust_pcm_load() is None:
            self.skipTest("gsvr_pcm library not built (tools/native/build_rust.sh host)")

    def tearDown(self):
        os.environ.pop("GSVR_RUST_PCM", None)

    def test_actually_rust(self):
        self.assertIsNotNone(ug._pcm_rust())

    def test_default_off(self):
        os.environ.pop("GSVR_RUST_PCM", None)
        self.assertIsNone(ug._pcm_rust())

    def test_missing_library_falls_back(self):
        old = os.environ.get("GSVR_RUST_PCM_DIR")
        try:
            ug._RUST_PCM[:] = [None, False]
            real = ug._rust_pcm_dirs
            ug._rust_pcm_dirs = lambda: ["/nonexistent"]
            self.assertIsNone(ug._pcm_rust())
            w = mkwav(2, 2, 44100, b"\x01\x02\x03\x04" * 50)
            self.assertEqual(ug._pcm_from_wav(w, 22050), ug._pcm_from_wav_py(w, 22050))
        finally:
            ug._rust_pcm_dirs = real
            ug._RUST_PCM[:] = [None, False]


if __name__ == "__main__":
    unittest.main()
