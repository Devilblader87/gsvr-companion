"""NFSU2 music converter (tools/nfsu2_music.py + tools/nfsu2_mp3.py + tools/nfsu2_mp3tab.py): BIG4, PFDx, SCHl/EALayer3, MPEG-1 Layer III, GSNM packs.

Run: python3 -I companion/test_nfsu2_music.py
  unit (synthetic data only, no game files): Huffman tables (complete prefix codes, every code decodes through the lookup, known codes),
        32 point DCT / IMDCT long + short / polyphase synthesis vs the direct ISO formulas, a hand-built granule vs the reference chain,
        a synthetic EALayer3 SCHl stream (EA-frame walk, start PCM block, discard, length), BIG4 reader, GSNM pack round trip + mutations,
        index JSON + validate_header, tracks_in on an empty dir; optional: a lame-encoded MP3 vs ffmpeg (only if both tools exist)
  live (only when an NFSU2 install is found: $NFSU2_ROOT / $NFSU2_INSTALL or /Volumes/Daten/nfsu2_scratch/install): 43 tracks from the
        header scan, the .mpf sample table = the .mus stream offsets, `build index` is fast and well formed, the first seconds of t00
        decode and (if the scratch vgmstream reference WAV exists) match vgmstream-cli to 1 LSB.
"""
import array, json, math, os, random, shutil, struct, subprocess, sys, tempfile, time, unittest, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools"))
import nfsu2_music as M                                             # noqa: E402
import nfsu2_mp3 as MP3                                             # noqa: E402
import nfsu2_mp3tab as TAB                                          # noqa: E402

ROOT = os.environ.get("NFSU2_ROOT") or os.environ.get("NFSU2_INSTALL") or "/Volumes/Daten/nfsu2_scratch/install"
LIVE = bool(M.ci_path(ROOT, "SDATA", "sdat.viv"))
REFWAV = "/Volumes/Daten/nfsu2_scratch/music/refwav/ref_00.wav"


class BitWriter(object):
    def __init__(self):
        self.bits = []

    def put(self, n, v):
        for i in range(n - 1, -1, -1):
            self.bits.append((v >> i) & 1)

    def tobytes(self):
        b = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int("".join(map(str, b[i:i + 8])), 2) for i in range(0, len(b), 8))


def code_of(table_id, x, y):
    for c, ln, cx, cy in MP3.huff_codes(table_id):
        if (cx, cy) == (x, y):
            return c, ln
    raise KeyError((x, y))


def mono_granule(vals, gg=210, gr=0, table=1):
    """EA-frame (flag 0x00 + header byte + granule) for mono 32 kHz: long block, scalefac_compress 0 (no part 2),
    big values = vals (pairs, |v| <= 1 for table 1) all in region 0"""
    data = BitWriter()
    for x, y in zip(vals[0::2], vals[1::2]):
        c, ln = code_of(table, abs(x), abs(y))
        data.put(ln, c)
        if x:
            data.put(1, 1 if x < 0 else 0)
        if y:
            data.put(1, 1 if y < 0 else 0)
    part23 = len(data.bits)
    w = BitWriter()
    w.put(8, 0x00)                                      # v1 flag: granule
    w.put(8, 0xEC)                                      # MPEG-1, 32 kHz, mono, no mode extension
    w.put(1, gr)
    if gr:
        w.put(4, 0)                                     # scfsi
    w.put(12, part23)
    w.put(9, len(vals) // 2)
    w.put(8, gg)
    w.put(4, 0)
    w.put(1, 0)
    w.put(5, table)
    w.put(5, table)
    w.put(5, table)
    w.put(4, 15)                                        # region0_count 15 -> region 0 = all big values
    w.put(3, 7)
    w.put(3, 0)
    w.bits += data.bits
    return w.tobytes()


def schl_stream(frames, samples, nch=1):
    hdr = b"PT\0\0" + bytes([0x82, 1, nch, 0x84, 2]) + (32000).to_bytes(2, "big") + bytes([0x85, 4]) + samples.to_bytes(4, "big") \
        + bytes([0xA0, 1, 0x17, 0xFF])
    hdr += b"\0" * (-len(hdr) % 4)
    out = b"SCHl" + struct.pack("<I", 8 + len(hdr)) + hdr
    out += b"SCCl" + struct.pack("<II", 12, 1)
    payload = b"".join(frames) + b"\0\0"
    blk = struct.pack("<II", samples, 0) + b"\0" * (4 * nch - 4) + payload
    blk += b"\0" * (-len(blk) % 4)
    out += b"SCDl" + struct.pack("<I", 8 + len(blk)) + blk
    out += b"SCEl" + struct.pack("<I", 8)
    return out


class TestHuffman(unittest.TestCase):
    def test_tables_complete_and_lookup(self):
        for tid in TAB.HUFF_TABLE_IDS:
            codes = MP3.huff_codes(tid)                 # raises if not a complete prefix code
            lut = MP3._BIG[tid]
            for c, ln, x, y in codes:
                w = BitWriter()
                w.put(ln, c)
                w.put(13, 0x1555)                       # trailing junk must not matter
                W = MP3.words(w.tobytes())
                lt, k1, subs = lut
                e = lt[MP3.getbits(W, 0, k1)]
                if e < 0:
                    sub, k2 = subs[~e]
                    e = sub[MP3.getbits(W, k1, k2)]
                self.assertEqual((e >> 9, (e >> 5) & 15, e & 31), (x, y, ln), "table %d" % tid)

    def test_known_codes(self):
        self.assertEqual(code_of(1, 0, 0), (1, 1))      # ISO table 1: 00 -> "1", 11 -> "000", 01 -> "001", 10 -> "01"
        self.assertEqual(code_of(1, 1, 1), (0, 3))
        self.assertEqual(code_of(1, 0, 1), (1, 3))
        self.assertEqual(code_of(1, 1, 0), (1, 2))
        self.assertEqual(TAB.TABLE_SELECT[24], (TAB.HUFF_TABLE_IDS.index(24) + 1, 4))

    def test_quad_tables(self):
        for t in (0, 1):
            self.assertEqual(sum(1 << (32 - b) for b in TAB.QUAD_BITS[t]), 1 << 32)
            lut, k1, _subs = MP3._QUAD[t]
            for c, ln, v in MP3.quad_codes(t):
                self.assertEqual(lut[c << (k1 - ln)], v << 5 | ln)

    def test_band_tables(self):
        for r in (32000, 44100, 48000):
            self.assertEqual(sum(TAB.BAND_LONG[r]), 576)
            self.assertEqual(sum(TAB.BAND_SHORT[r]), 192)


class TestDsp(unittest.TestCase):
    def setUp(self):
        self.rnd = random.Random(11)

    def test_dct32(self):
        x = [self.rnd.uniform(-1, 1) for _ in range(32)]
        for a, b in zip(MP3.dct32(x), MP3.dct32_ref(x)):
            self.assertAlmostEqual(a, b, places=9)

    def test_imdct_impulse_and_random(self):
        for k in range(18):
            x = [0.0] * 18
            x[k] = 1.0
            y = MP3.imdct_long(x, 0)
            for i in range(36):                         # impulse in bin k -> windowed cosine of the direct formula
                self.assertAlmostEqual(y[i], MP3.WIN[0][i] * math.cos(math.pi / 72 * (2 * i + 19) * (2 * k + 1)), places=12)
        x = [self.rnd.uniform(-1, 1) for _ in range(18)]
        for bt in (0, 1, 3):
            for a, b in zip(MP3.imdct_long(x, bt), MP3.imdct_long_ref(x, bt)):
                self.assertAlmostEqual(a, b, places=10)
        for a, b in zip(MP3.imdct_short(x), MP3.imdct_short_ref(x)):
            self.assertAlmostEqual(a, b, places=10)

    def test_synthesis_vs_iso(self):
        dec = MP3.Layer3Decoder(32000, 1)
        state = [0.0] * 1024
        for _g in range(2):
            sbs = [[self.rnd.uniform(-0.01, 0.01) for _ in range(18)] for _ in range(32)]
            got = dec._synth(0, sbs)
            ref = MP3.synth_ref([list(s) for s in zip(*sbs)], state)
            self.assertLessEqual(max(abs(g - int(r)) for g, r in zip(got, ref)), 1)

    def test_window_symmetry(self):
        D = MP3.SYNTH_D
        self.assertAlmostEqual(D[256] / 32767, 75038 / 65536.0)
        self.assertAlmostEqual(D[511], -D[1])
        self.assertAlmostEqual(D[512 - 64], D[64])


class TestGranule(unittest.TestCase):
    def test_hand_built_granule(self):
        vals = [1, 0, 0, -1, 1, 1, 0, 0]
        fr = mono_granule(vals, gg=210 - 4 * 8)             # 2^-8 gain
        W = MP3.words(fr)
        g, p = MP3.parse_side_channel(W, 17)
        self.assertEqual((g.big_values, g.table_select[0], g.block_type), (4, 1, 0))
        dec = MP3.Layer3Decoder(32000, 1)
        out = dec.decode_granule(W, p, 0, [g], 0, None)[0]
        # reference chain: requantise (|v|^(4/3) * 2^-8), no alias spill (all lines in subband 0 far from the edge), IMDCT, ISO synthesis
        xr = [v / 256.0 for v in vals] + [0.0] * 10
        sb0 = MP3.imdct_long_ref(xr[:18], 0)[:18]
        state = [0.0] * 1024
        ref = MP3.synth_ref([[sb0[t]] + [0.0] * 31 for t in range(18)], state)
        self.assertEqual(len(out), 576)
        self.assertLessEqual(max(abs(a - int(b)) for a, b in zip(out, ref)), 1)
        self.assertTrue(any(out))

    def test_ealayer3_stream(self):
        frames = []
        for i in range(4):
            frames.append(mono_granule([1, -1, 1, 0] * (1 + i), gg=210 - 40, gr=i & 1))
            if i == 1:
                frames.append(b"\xEE" + struct.pack(">HH", 47, 47) + struct.pack(">47h", *range(100, 147)))
        st = schl_stream(frames, 2304 - 1105)
        got = list(M.eal3_frames(st))
        self.assertEqual([f[0] for f in got], ["G", "G", "P", "G", "G"])
        pcm, rate, ch = M.decode_stream(st)
        self.assertEqual((rate, ch, len(pcm)), (32000, 1, 2304 - 1105))
        self.assertEqual(list(pcm[:47]), list(range(100, 147)))
        raw, _r, _c = M.decode_stream(st, raw=True)
        self.assertEqual(len(raw), 2304)
        self.assertEqual(list(pcm[47:]), list(raw[1105 + 47:]))
        short, _r, _c = M.decode_stream(st, max_seconds=0.01)
        self.assertEqual(len(short), 320)

    def test_rejects(self):
        st = schl_stream([b"\x00\xAC" + b"\0" * 20], 100)       # MPEG-2 granule header byte -> clean error
        with self.assertRaises(M.MusicError):
            M.decode_stream(st)
        bad = st.replace(bytes([0xA0, 1, 0x17]), bytes([0xA0, 1, 0x0A]))
        with self.assertRaises(M.MusicError):
            list(M.eal3_frames(bad))


@unittest.skipUnless(shutil.which("lame") and shutil.which("ffmpeg"), "lame + ffmpeg not installed")
class TestRealMp3(unittest.TestCase):
    def test_vs_ffmpeg(self):
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "s.wav")
            rnd = random.Random(3)
            n = 32000
            pcm = array.array("h")
            for i in range(n):
                v = 9000 * math.sin(2 * math.pi * (200 + 2000 * i / n) * i / 32000.0) + (12000 if i % 9000 < 40 else 0) + rnd.randint(-800, 800)
                pcm.append(int(v))
                pcm.append(int(v * 0.5) + rnd.randint(-2000, 2000))
            M.write_wav(src, pcm, 32000, 2)
            mp3 = os.path.join(td, "s.mp3")
            subprocess.check_call(["lame", "--quiet", "-b", "128", "-m", "j", src, mp3])
            f32 = os.path.join(td, "s.f32")
            subprocess.check_call(["ffmpeg", "-loglevel", "error", "-y", "-flags2", "+skip_manual", "-c:a", "mp3float", "-i", mp3, "-f", "f32le", f32])
            ref = array.array("f")
            with open(f32, "rb") as fh:
                ref.frombytes(fh.read())
            with open(mp3, "rb") as fh:
                rate, nch, outs = MP3.decode_mp3(fh.read())
            self.assertEqual((rate, nch), (32000, 2))
            for c in range(2):
                R = [int(v * 32767.0) for v in ref[c::2]]
                L = outs[c][1152:]                          # ffmpeg drops the LAME info frame
                m = min(len(R), len(L))
                self.assertGreater(m, 30000)
                self.assertLessEqual(max(abs(a - b) for a, b in zip(L[:m], R[:m])), 1)


class TestContainers(unittest.TestCase):
    def test_viv(self):
        with tempfile.TemporaryDirectory() as td:
            names = [b"pfdata/A.mus", b"pfdata/B.mpf"]
            datas = [b"hello world", b"xDFP1234"]
            hsize = 16 + sum(8 + len(n) + 1 for n in names)
            body, off, ents = b"", hsize, b""
            for n, d in zip(names, datas):
                ents += struct.pack(">II", off, len(d)) + n + b"\0"
                body += d
                off += len(d)
            p = os.path.join(td, "sdat.viv")
            with open(p, "wb") as fh:
                fh.write(b"BIG4" + struct.pack("<I", off) + struct.pack(">II", 2, hsize) + ents + body)
            e = M.read_viv(p)
            self.assertEqual(sorted(e), ["pfdata/A.mus", "pfdata/B.mpf"])
            self.assertEqual(M.read_range(p, *e["pfdata/A.mus"]), b"hello world")
            self.assertEqual(M.viv_entry(e, "PFDATA/b.MPF"), e["pfdata/B.mpf"])
            with open(p, "r+b") as fh:
                fh.write(b"JUNK")
            with self.assertRaises(M.MusicError):
                M.read_viv(p)

    def test_tracks_in_empty(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(M.tracks_in(td), [])
            self.assertEqual(M.input_files(td), [])

    def test_track_ids(self):
        self.assertEqual(M.parse_track_id("t07"), 7)
        with self.assertRaises(M.MusicError):
            M.parse_track_id("tx")


class TestPack(unittest.TestCase):
    def test_roundtrip(self):
        pcm = array.array("h", [0, 1, -1, 32767, -32768, 1000, 5, -5])
        b = M.encode_music_pack(pcm, 32000, 2)
        self.assertEqual(b[:4], b"GSNM")
        self.assertEqual(struct.unpack_from("<7I", b, 4)[:5], (1, 2, 32000, 4, 32))
        d = M.decode_music_pack(b)
        self.assertEqual((d["channels"], d["rate"], d["frames"], d["flags"]), (2, 32000, 4, 0))
        self.assertEqual([round(v * 32768) for v in d["samples"]], list(pcm))
        self.assertEqual(struct.unpack_from("<I", b, 28)[0], zlib.crc32(b[32:]) & 0xFFFFFFFF)

    def test_mono(self):
        pcm = array.array("h", [100, 300, -100, -301])
        d = M.decode_music_pack(M.encode_music_pack(pcm, 32000, 2, mono=True))
        self.assertEqual((d["channels"], d["frames"], d["flags"]), (1, 2, M.FLAG_MONO))
        self.assertEqual([round(v * 32768) for v in d["samples"]], [200, -201])

    def test_mutations(self):
        b = M.encode_music_pack(array.array("h", [1, 2, 3, 4]), 32000, 2)
        for bad in (b[:-1], b"GSNX" + b[4:], b[:8] + struct.pack("<I", 3) + b[12:], b[:-1] + bytes([b[-1] ^ 1]),
                    b[:20] + struct.pack("<I", 0) + b[24:]):
            with self.assertRaises(M.MusicError):
                M.decode_music_pack(bad)

    def test_validate_header(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t00.bin")
            b = M.encode_music_pack(array.array("h", [1, 2, 3, 4]), 32000, 2)
            with open(p, "wb") as fh:
                fh.write(b)
            self.assertEqual(M.validate_header(p), len(b))
            j = os.path.join(td, "index.json")
            txt = M.index_json([{"index": 0, "seconds": 147.673, "rate": 32000, "channels": 2, "samples": 4725536}])
            self.assertTrue(txt.startswith('{"gsnm":1,"tracks":['))
            with open(j, "w") as fh:
                fh.write(txt)
            self.assertEqual(M.validate_header(j), len(txt))
            self.assertEqual(json.loads(txt)["tracks"][0], {"i": 0, "sec": 147.7, "rate": 32000, "ch": 2, "frames": 4725536, "name": ""})
            with open(j, "w") as fh:
                fh.write('{"gsnm":1,"tracks":[{"i":0}]}')
            with self.assertRaises(M.MusicError):
                M.validate_header(j)
            with open(j, "wb") as fh:
                fh.write(b"nothing")
            with self.assertRaises(M.MusicError):
                M.validate_header(j)


@unittest.skipUnless(LIVE, "no NFSU2 install (set NFSU2_ROOT)")
class TestLive(unittest.TestCase):
    def test_table(self):
        t = M.track_table(ROOT)
        self.assertEqual(len(t), 43)
        self.assertTrue(all(x["rate"] == 32000 and x["channels"] == 2 and x["codec2"] == 0x17 for x in t))
        self.assertEqual(M.tracks_in(ROOT)[:2], ["index", "t00"])
        self.assertEqual(len(M.tracks_in(ROOT)), 44)
        self.assertEqual(len(M.input_files(ROOT)), 1)

    def test_mpf_matches_mus(self):
        viv, mus, mpf = M.find_music(ROOT)
        m = M.parse_mpf(M.read_range(viv, mpf[0], mpf[1]))
        self.assertEqual(m["version"], 4)
        t = M.track_table(ROOT)
        self.assertEqual([o for o, _ms in m["samples"]], [x["offset"] for x in t])
        for (_o, ms), x in zip(m["samples"], t):
            self.assertLessEqual(abs(ms - x["seconds"] * 1000), 2)

    def test_build_index_fast(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "index.json")
            t0 = time.time()
            M.build("index", ROOT, out)
            self.assertLess(time.time() - t0, 1.0)
            self.assertGreater(M.validate_header(out), 100)
            with open(out, "rb") as fh:
                d = json.loads(fh.read())
            self.assertEqual(len(d["tracks"]), 43)
            self.assertEqual(d["tracks"][0]["frames"], 4725536)

    def test_decode_start_vs_vgmstream(self):
        st, info = M.read_stream(ROOT, 0)
        pcm, rate, ch = M.decode_stream(st, max_seconds=3)
        self.assertEqual((rate, ch, len(pcm)), (32000, 2, 3 * 32000 * 2))
        if os.path.exists(REFWAV):
            with open(REFWAV, "rb") as fh:
                fh.seek(44)
                ref = array.array("h")
                ref.frombytes(fh.read(len(pcm) * 2))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(pcm, ref)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
