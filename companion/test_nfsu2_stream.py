"""nfsu2-load: GSNM music pack -> PCM16 WAV for the world's AVPro stream (/stream/nfsu2/music/tNN.wav).
Run: cd companion && python3 -m unittest test_nfsu2_stream"""
import array, os, struct, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import nfsu2  # noqa: E402


def gsnm(path, samples, ch=2, rate=44100):
    a = array.array("f", samples)
    frames = len(a) // ch
    with open(path, "wb") as f:
        f.write(struct.pack("<4sIIIIIII", b"GSNM", 1, ch, rate, frames, 32, 0, 0))
        f.write(a.tobytes())


class Wav(unittest.TestCase):
    def test_convert_and_header(self):
        with tempfile.TemporaryDirectory() as d:
            g = os.path.join(d, "nfsu2-music-t03-x.gsm")
            gsnm(g, [0.0, 0.5, -0.5, 1.5, -2.0, 0.25])
            out = nfsu2.ensure_music_wav(d, g, log=lambda *_a: None)
            b = open(out, "rb").read()
            self.assertEqual(b[:4], b"RIFF")
            self.assertEqual(b[8:16], b"WAVEfmt ")
            ch, rate = struct.unpack_from("<HI", b, 22)
            self.assertEqual((ch, rate), (2, 44100))
            self.assertEqual(struct.unpack_from("<I", b, 40)[0], 12)
            self.assertEqual(len(b), 44 + 12)
            self.assertEqual(struct.unpack_from("<6h", b, 44), (0, 16383, -16383, 32767, -32767, 8191))
            self.assertEqual(nfsu2.ensure_music_wav(d, g), out)                 # second call = cached

    def test_rejects_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            g = os.path.join(d, "x.gsm")
            open(g, "wb").write(b"NOPE" * 20)
            with self.assertRaises(ValueError):
                nfsu2.ensure_music_wav(d, g)


if __name__ == "__main__":
    unittest.main()
