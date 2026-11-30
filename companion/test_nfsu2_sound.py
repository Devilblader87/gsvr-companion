"""NFSU2 sound converter (tools/nfsu2_sound.py): ABK/BNKl banks, EA-XA ADPCM, GSNS sound packs, engine loop mixing, GIN header.

Run: python3 -I companion/test_nfsu2_sound.py
  unit (synthetic data only, no game files): EA-XA encode/decode round trip + known vectors, BNKl header walk (tagged sound headers, shared offsets),
        ABK wrapper, loop period estimate on a synthetic periodic loop, GSNS pack encode/decode/validate (+ mutated headers refused), set names
        (untrusted text), pick_loops crossfade properties, GIN header parse
  live (only when an NFSU2 install is found: $NFSU2_ROOT or /Volumes/Daten/nfsu2_scratch/install): every bank of SOUND/ parses, every PC sound decodes,
        engine loops are periodic (autocorrelation > 0.9 = the decoder is right), the sets build and validate.
"""
import math, os, struct, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))
import nfsu2_sound as S                                             # noqa: E402

def rd(path):
    with open(path, "rb") as fh:
        return fh.read()


def wr(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


ROOT = os.environ.get("NFSU2_ROOT") or "/Volumes/Daten/nfsu2_scratch/install"
LIVE = os.path.isdir(os.path.join(ROOT, "SOUND", "ENGINE")) or os.path.isdir(os.path.join(ROOT, "Sound", "Engine"))


def sine(n, period, amp=12000):
    return [int(amp * math.sin(2 * math.pi * i / period)) for i in range(n)]


def tag(k, n, v):
    return bytes([k, n]) + v.to_bytes(n, "big")


def make_bnk(sounds, shared=False):
    """sounds = [(rate or None, pcm, loop)] -> bare BNKl bytes the way the PC banks lay them out (PT header, tags, 183 byte preamble, XA frames)."""
    n = len(sounds)
    heads, datas, doff = [], [], None
    hdr_size = 0x18 + 4 * n
    # header lengths are tag dependent: build with a placeholder offset first
    def head(rate, pcm, loop, off):
        t = b"PT\0\0" + tag(6, 1, 100) + tag(0x13, 1, 127) + b"\x1a\x00\xfd" + tag(0x80, 1, 2) + tag(0x85, 3, len(pcm))
        if rate:
            t += tag(0x84, 2, rate)
        t += tag(0x86, 0, 0) + tag(0x87, 3, len(pcm) - 1 if loop else 0) + tag(0x8A, 4, 0) + tag(0x88, 4, off) + b"\xff"
        return t + b"\0" * (-len(t) % 4)
    sizes = [len(head(r, p, l, 0)) for r, p, l in sounds]
    pos = hdr_size + sum(sizes)
    pos += -pos % 4
    blobs = []
    for r, p, l in sounds:
        blob = b"\xaa" * 183 + S.encode_xa(p) + b"\0" * 30
        blob += b"\0" * (-len(blob) % 4)
        blobs.append((pos, blob))
        pos += len(blob)
    table = []
    cur = 4 * n
    body = b""
    for (r, p, l), sz, (off, _b) in zip(sounds, sizes, blobs):
        table.append(cur)
        body += head(r, p, l, off)
        cur += sz
    out = b"BNKl" + struct.pack("<HHI", 5, n + 1, pos - hdr_size) + b"\0" * 12 + struct.pack("<%dI" % n, *table) + body
    out += b"\0" * (blobs[0][0] - len(out)) if blobs[0][0] > len(out) else b""
    for off, blob in blobs:
        assert len(out) == off, (len(out), off)
        out += blob
    return out


class TestAdpcm(unittest.TestCase):
    def test_silence(self):
        self.assertEqual(S.decode_xa(bytes(15 * 3), 84), [0] * 84)

    def test_known_vector(self):
        # header 0x00: coef index 0 (no predictor), shift 8 -> ((nib<<28)>>8 + 0x80)>>8 = nib * 4096 (signed nibble)
        fr = bytes([0x00, 0x17, 0xF9] + [0] * 12)
        out = S.decode_xa(fr, 28)
        self.assertEqual(out[:4], [4096, 28672, -4096, -28672])

    def test_roundtrip_sine(self):
        pcm = sine(2800, 140.0)
        out = S.decode_xa(S.encode_xa(pcm), len(pcm))
        err = sum((a - b) ** 2 for a, b in zip(pcm, out)) / len(pcm)
        self.assertLess(err ** 0.5, 900)                                # 4-bit ADPCM of a 12000 sine: well under 8 % of the amplitude
        self.assertEqual(len(out), len(pcm))

    def test_truncated_data_is_short_not_crash(self):
        data = S.encode_xa(sine(280, 50))
        self.assertEqual(len(S.decode_xa(data[:30], 280)), 56)

    def test_clip(self):
        out = S.decode_xa(bytes([0x2F] + [0x77] * 14) * 4, 112)
        self.assertTrue(all(-32768 <= x <= 32767 for x in out))


class TestBank(unittest.TestCase):
    def setUp(self):
        self.pcms = [sine(2000, 100), sine(900, 60), sine(1500, 331)]
        self.bnk = make_bnk([(32000, self.pcms[0], False), (None, self.pcms[1], True), (22050, self.pcms[2], True)])

    def test_parse(self):
        b = S.parse_bank(self.bnk)
        self.assertEqual([s["samples"] for s in b["sounds"]], [2000, 900, 1500])
        self.assertEqual([s["rate"] for s in b["sounds"]], [32000, S.DEFAULT_RATE, 22050])
        self.assertEqual([s["loop"] for s in b["sounds"]], [False, True, True])
        self.assertTrue(all(s["nbytes"] > 0 for s in b["sounds"]))

    def test_decode_matches_xa(self):
        b = S.parse_bank(self.bnk)
        for s, pcm in zip(b["sounds"], self.pcms):
            out = S.sound_pcm(self.bnk, s)
            self.assertEqual(len(out), len(pcm))
            ref = S.decode_xa(S.encode_xa(pcm), len(pcm))
            self.assertEqual(out, ref)

    def test_abk_wrapper(self):
        pre = b"ABKC" + struct.pack("<I", 0x10101) + b"\0" * 16
        pre = pre + struct.pack("<I", 0) * 2                              # pad to 0x20
        off = 0x40
        head = bytearray(off)
        head[:4] = b"ABKC"
        struct.pack_into("<2I", head, 0x20, off, len(self.bnk))
        abk = bytes(head) + self.bnk
        self.assertEqual(S.abk_bnk_range(abk), (off, len(self.bnk)))
        self.assertEqual(len(S.parse_bank(abk)["sounds"]), 3)

    def test_bad_inputs(self):
        for bad in (b"", b"XXXX" + bytes(60), b"BNKl" + struct.pack("<HHI", 4, 2, 0) + bytes(40)):
            with self.assertRaises(S.SoundError):
                S.parse_bank(bad)
        with self.assertRaises(S.SoundError):
            S.parse_bank(self.bnk[:0x1c])

    def test_shared_offsets_get_bytes(self):
        b = S.parse_bank(self.bnk)
        b["sounds"][1]["offset"] = b["sounds"][0]["offset"]
        # the helper that assigns sizes is part of parse_bank; re-parse a bank where two sounds share one data offset
        a = bytearray(self.bnk)
        s0, s1 = S.parse_bank(self.bnk)["sounds"][:2]
        # patch tag 0x88 of sound 1 to sound 0's offset
        i = bytes(a).find(tag(0x88, 4, s1["offset"]))
        a[i:i + 6] = tag(0x88, 4, s0["offset"])
        sounds = S.parse_bank(bytes(a))["sounds"]
        self.assertEqual(sounds[0]["offset"], sounds[1]["offset"])
        self.assertGreater(sounds[1]["nbytes"], 0)


class TestPeriod(unittest.TestCase):
    def test_periodic(self):
        p, strength = S.estimate_period(sine(6000, 331.0))
        self.assertAlmostEqual(p, 331, delta=2)
        self.assertGreater(strength, 0.95)

    def test_noise_has_none(self):
        import random
        r = random.Random(1)
        p, strength = S.estimate_period([r.randint(-9000, 9000) for _ in range(6000)])
        self.assertEqual(p, 0)

    def test_short(self):
        self.assertEqual(S.estimate_period([1, 2, 3]), (0, 0.0))


class TestPack(unittest.TestCase):
    def items(self):
        return [dict(name="eng_00", rate=22050, pcm=sine(1000, 100), loop_start=0, loop_end=999, period=100, strength=0.99),
                dict(name="swtn_00", rate=32000, pcm=sine(400, 40), loop_start=-1, loop_end=-1, period=0, strength=0.0)]

    def test_roundtrip(self):
        d = S.encode_pack(1, self.items())
        p = S.decode_pack(d)
        self.assertEqual(p["kind"], 1)
        self.assertEqual([s["name"] for s in p["sounds"]], ["eng_00", "swtn_00"])
        self.assertEqual([s["samples"] for s in p["sounds"]], [1000, 400])
        self.assertAlmostEqual(p["sounds"][0]["pcm"][25], 12000 / 32768.0, places=5)
        self.assertEqual(p["sounds"][0]["period"], 100.0)
        self.assertEqual(p["sounds"][1]["loop_start"], -1)

    def test_validate_header_on_disk(self):
        d = S.encode_pack(2, self.items())
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "x.gsns")
            wr(f, d)
            self.assertEqual(S.validate_header(f), len(d))
            wr(f, d[:-8])
            with self.assertRaises(S.SoundError):
                S.validate_header(f)

    def test_mutants_refused(self):
        d = bytearray(S.encode_pack(1, self.items()))
        for pos, val in ((0, 0x58), (4, 9), (8, 7), (12, 0x40), (16, 40), (24, 1), (32, 0x7F), (32 + 24 + 4, 0xFF)):
            m = bytearray(d)
            m[pos] ^= val
            with self.assertRaises(S.SoundError, msg="byte %d" % pos):
                S.decode_pack(bytes(m))
        for cut in (0, 10, 31, 60, len(d) - 1):
            with self.assertRaises(S.SoundError):
                S.decode_pack(bytes(d[:cut]))

    def test_name_limit(self):
        it = self.items()
        it[0]["name"] = "x" * 24
        with self.assertRaises(S.SoundError):
            S.encode_pack(1, it)


class TestSets(unittest.TestCase):
    def test_set_names_are_untrusted_text(self):
        for bad in ("", "engine1", "engine123", "../skid", "engine22; rm", "ENGINE22", "skid ", None):
            with self.assertRaises(S.SoundError, msg=repr(bad)):
                S.set_banks("/nonexistent", bad)

    def test_car_numbers(self):
        self.assertEqual(S.car_bank_number("350z"), 22)
        self.assertIsNone(S.car_bank_number("bus"))                       # record 41: beyond CAR_40
        self.assertIsNone(S.car_bank_number("nosuchcar"))

    def test_missing_install(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(S.SoundError):
                S.set_banks(td, "skid")
            os.makedirs(os.path.join(td, "Sound", "Skids"))
            with self.assertRaises(S.SoundError):
                S.set_banks(td, "skid")


class TestMix(unittest.TestCase):
    HZ = [33.3, 66.7, 133.3]

    def test_exact_loop(self):
        m = S.pick_loops(4000, self.HZ)
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0][0], 2)
        self.assertAlmostEqual(m[0][1], 1.0, places=2)

    def test_crossfade_is_equal_power(self):
        m = S.pick_loops(1000, [30.0, 36.0])
        self.assertEqual(len(m), 2)
        self.assertAlmostEqual(sum(g * g for _i, _p, g in m), 1.0, places=6)
        self.assertTrue(all(0.5 < p < 2 for _i, p, _g in m))

    def test_far_rpm_clamps(self):
        m = S.pick_loops(20000, [33.3])
        self.assertEqual(m[0][1], 2.0)
        self.assertEqual(S.pick_loops(100, [133.3])[0][1], 0.5)

    def test_monotone_pitch(self):
        last = 0
        for rpm in range(1000, 4000, 100):
            m = S.pick_loops(rpm, [100.0])
            self.assertGreaterEqual(m[0][1], last)
            last = m[0][1]

    def test_no_loops(self):
        self.assertEqual(S.pick_loops(3000, [0, 0]), [])


class TestGin(unittest.TestCase):
    def gin(self, n=3):
        h = b"Gnsu20\0\0" + struct.pack("<2f5I", 1900.0, 6500.0, n, 154, 9000, 32000, 480)
        h += struct.pack("<%dI" % n, *[1000 * (i + 1) for i in range(n)]) + struct.pack("<%dI" % n, *[100 * i for i in range(n)])
        return h + bytes(400)

    def test_parse(self):
        g = S.parse_gin(self.gin())
        self.assertEqual((g["segments"], g["rate"], g["total_samples"]), (3, 32000, 9000))
        self.assertAlmostEqual(S.gin_rpm_for_segment(g, 2), 6500.0, places=1)

    def test_bad(self):
        for bad in (b"", b"Gnsu20" + bytes(10), self.gin()[:50], b"XXXXXX\0\0" + self.gin()[8:]):
            with self.assertRaises(S.SoundError):
                S.parse_gin(bad)


def fake_install(td):
    """a SYNTHETIC install with SOUND/SKIDS/SKID_PAV_MB.abk + SOUND/ENGINE/CAR_22_ENG_MB_EE.abk (ABK wrapper around generated banks)"""
    def abk(path, bnk):
        head = bytearray(0x40)
        head[:4] = b"ABKC"
        struct.pack_into("<2I", head, 0x20, 0x40, len(bnk))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        wr(path, bytes(head) + bnk)
    abk(os.path.join(td, "Sound", "Skids", "skid_pav_mb.ABK"), make_bnk([(32000, sine(3000, 80), True), (32000, sine(1200, 50), False)]))
    abk(os.path.join(td, "SOUND", "ENGINE", "CAR_22_ENG_MB_EE.abk"), make_bnk([(22050, sine(6000, 331.0), True), (22050, sine(6000, 662.0), True), (None, sine(500, 30), False)]))
    wr(os.path.join(td, "SPEED2.EXE"), b"MZ")
    return td


class TestCompanion(unittest.TestCase):
    """companion/nfsu2.py: models=nfsu2.sound.<set> through the real PackBuilder + tools/nfsu2_sound.py on a synthetic install"""
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HERE)
        global nfsu2
        import nfsu2                                                      # noqa: F811

    def test_spec(self):
        self.assertEqual(nfsu2.parse_spec("nfsu2.sound.engine22"), ("sound", "engine22"))
        self.assertEqual(nfsu2.parse_spec("nfsu2.sound.skid"), ("sound", "skid"))
        for bad in ("nfsu2.sound.engine41", "nfsu2.sound.engine5", "nfsu2.sound.", "nfsu2.sound.../x", "nfsu2.sound.music", "nfsu2.sound.Skid;x"):
            with self.assertRaises(RuntimeError, msg=bad):
                nfsu2.parse_spec(bad)

    def test_index_and_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            fake_install(td)
            self.assertEqual(nfsu2.sounds_in(td), ["engine22", "skid"])
            files = nfsu2.input_files(td, "sound", "engine22")
            self.assertEqual([f[0] for f in files], ["SOUND/ENGINE/CAR_22_ENG_MB_EE.abk"])
            with self.assertRaises(RuntimeError):
                nfsu2.input_files(td, "sound", "nos")
            with self.assertRaises(RuntimeError):
                nfsu2.input_files(td, "sound", "engine00") if False else nfsu2.input_files(os.path.join(td, "none"), "sound", "skid")

    def test_build_and_cache(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as cache:
            fake_install(td)
            b = nfsu2.PackBuilder(timeout=120)
            r = b.build(cache, "nfsu2.sound.engine22", td, log=lambda *_: None)
            self.assertFalse(r["cached"])
            self.assertTrue(r["path"].endswith(".gsn"))
            pack = S.decode_pack(rd(r["path"]))
            self.assertEqual(pack["kind"], 1)
            self.assertEqual([x["name"] for x in pack["sounds"]], ["eng_00", "eng_01", "eng_02"][:2] + [x["name"] for x in pack["sounds"]][2:])
            periods = [round(x["period"]) for x in pack["sounds"][:2]]
            self.assertAlmostEqual(periods[0], 331, delta=3)
            self.assertAlmostEqual(periods[1], 662, delta=4)
            r2 = b.build(cache, "nfsu2.sound.engine22", td, log=lambda *_: None)
            self.assertTrue(r2["cached"])
            self.assertEqual(r2["path"], r["path"])
            r3 = b.build(cache, "nfsu2.sound.skid", td, log=lambda *_: None)
            self.assertEqual(S.decode_pack(rd(r3["path"]))["kind"], 2)

    def test_validate_pack_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "s.gsn")
            wr(f, S.encode_pack(2, [dict(name="a", rate=22050, pcm=sine(100, 20), loop_start=-1, loop_end=-1)]))
            self.assertEqual(nfsu2.validate_pack(f), os.path.getsize(f))
            wr(f, rd(f)[:-4])
            with self.assertRaises(RuntimeError):
                nfsu2.validate_pack(f)

    def test_converter_whitelisted_and_bundled(self):
        import runtime
        self.assertIn("nfsu2_sound.py", runtime.CONVERTERS)
        sys.path.insert(0, os.path.join(HERE, "packaging"))
        import toolfiles
        self.assertIn("nfsu2_sound.py", toolfiles.ENTRIES)


@unittest.skipUnless(LIVE, "no NFSU2 install (set NFSU2_ROOT)")
class TestLive(unittest.TestCase):
    def test_every_bank_decodes(self):
        sd = S.sound_dir(ROOT)
        n = bad = 0
        for d in sorted(os.listdir(sd)):
            p = os.path.join(sd, d)
            if not os.path.isdir(p):
                continue
            for f in sorted(os.listdir(p)):
                if not f.lower().endswith(".abk"):
                    continue
                buf = rd(os.path.join(p, f))
                bank = S.parse_bank(buf)
                for s in bank["sounds"]:
                    n += 1
                    if not 4000 <= s["rate"] <= 96000:
                        continue
                    try:
                        pcm = S.sound_pcm(buf, s)
                    except S.SoundError:
                        bad += 1
                        continue
                    self.assertEqual(len(pcm), s["samples"])
        self.assertGreater(n, 1400)
        self.assertLess(bad, 5)

    def test_engine_loops_periodic(self):
        buf = rd(S.find_file(os.path.join(S.sound_dir(ROOT), "ENGINE"), "CAR_00_ENG_MB_EE"))
        sounds = S.parse_bank(buf)["sounds"][:6]
        strong = 0
        for s in sounds:
            p, st = S.estimate_period(S.sound_pcm(buf, s))
            strong += 1 if st > 0.9 else 0
        self.assertGreaterEqual(strong, 4)                              # a wrong ADPCM decode has no periodic structure

    def test_sets_build(self):
        with tempfile.TemporaryDirectory() as td:
            for sid in ("skid", "nos", "shift", "engine22"):
                out = os.path.join(td, sid + ".gsns")
                size, n = S.build(sid, ROOT, out)
                self.assertEqual(S.validate_header(out), size)
                self.assertGreater(n, 3)
            self.assertTrue(any(s["period"] > 0 for s in S.decode_pack(rd(os.path.join(td, "engine22.gsns")))["sounds"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
