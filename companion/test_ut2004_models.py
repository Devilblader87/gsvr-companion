"""ut2004_skel (psk / psa read, CPU pose bake), ut2004_sound (wave -> mono float PCM), ut2004_models.parse_upl: synthetic data only (written here, no game data)."""
import array, math, os, struct, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import ut2004_skel as sk, ut2004_sound as us, ut2004_models as um   # noqa: E402


def chunk(name, size, items):
    return name.encode().ljust(20, b"\0") + struct.pack("<iii", 0, size, len(items)) + b"".join(items)


def bone(name, parent, pos, q):
    return name.encode().ljust(64, b"\0") + struct.pack("<iii4f3f4f", 0, 0, parent, *q, *pos, 1.0, 1, 1, 1)


def make_psk(path):
    pts = [(0, 0, 0), (10, 0, 0), (10, 5, 0)]
    b = chunk("ACTRHEAD", 0, [])
    b += chunk("PNTS0000", 12, [struct.pack("<3f", *p) for p in pts])
    b += chunk("VTXW0000", 16, [struct.pack("<HHffBBH", i, 0, 0.1 * i, 0.2, 0, 0, 0) for i in range(3)])
    b += chunk("FACE0000", 12, [struct.pack("<3HBBI", 0, 1, 2, 0, 0, 1)])
    b += chunk("MATT0000", 88, [b"mat".ljust(88, b"\0")])
    b += chunk("REFSKELT", 120, [bone("root", -1, (0, 0, 0), (0, 0, 0, 1)), bone("child", 0, (10, 0, 0), (0, 0, 0, 1))])
    b += chunk("RAWWEIGHTS", 12, [struct.pack("<fii", 1.0, 0, 0), struct.pack("<fii", 1.0, 1, 1), struct.pack("<fii", 1.0, 2, 1)])
    open(path, "wb").write(b)


def make_psa(path):
    s = math.sqrt(0.5)
    keys = [(0, 0, 0), (0, 0, 0, 1), (10, 0, 0), (0, 0, 0, 1)]                                    # frame 0: rest
    frames = [[((0, 0, 0), (0, 0, 0, 1)), ((10, 0, 0), (0, 0, 0, 1))], [((0, 0, 0), (0, 0, 0, 1)), ((10, 0, 0), (0, 0, s, s))]]
    b = chunk("ANIMHEAD", 0, [])
    b += chunk("BONENAMES", 120, [bone("root", -1, (0, 0, 0), (0, 0, 0, 1)), bone("child", 0, (0, 0, 0), (0, 0, 0, 1))])
    info = b"Wave".ljust(64, b"\0") + b"None".ljust(64, b"\0") + struct.pack("<iiiiiffiii", 2, 0, 0, 4, 0, 2.0, 30.0, 0, 0, 2)
    b += chunk("ANIMINFO", len(info), [info])
    b += chunk("ANIMKEYS", 32, [struct.pack("<3f4ff", *p, *q, 1.0) for fr in frames for p, q in fr])
    open(path, "wb").write(b)


def wav(rate, ch, bits, samples):
    data = array.array("h", samples).tobytes() if bits == 16 else bytes(samples)
    fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * ch * bits // 8, ch * bits // 8, bits)
    return b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(data)) + data


class T(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.pskf, self.psaf = os.path.join(self.d, "a.psk"), os.path.join(self.d, "a.psa")
        make_psk(self.pskf); make_psa(self.psaf)

    def test_read(self):
        psk = sk.read_psk(self.pskf); psa = sk.read_psa(self.psaf)
        self.assertEqual(len(psk["points"]), 3); self.assertEqual([b[0] for b in psk["bones"]], ["root", "child"]); self.assertEqual(len(psk["weights"]), 3)
        self.assertEqual(psa["seqs"]["Wave"], dict(frames=2, rate=30.0, first=0)); self.assertEqual(len(psa["keys"]), 4)

    def test_bake(self):
        psk = sk.read_psk(self.pskf); psa = sk.read_psa(self.psaf)
        rest = sk.bake(psk, psa, "Wave", 0, um.CONV)
        for p, q in zip(rest, psk["points"]):
            self.assertAlmostEqual(p[0], q[0], 4); self.assertAlmostEqual(p[1], -q[1], 4)          # un-mirrored in Y
        f1 = sk.bake(psk, psa, "Wave", 1, um.CONV)
        self.assertAlmostEqual(f1[0][0], 0.0, 4)                                                       # root point stays
        self.assertAlmostEqual(f1[1][0], 10.0, 4)                                                      # child origin stays
        self.assertAlmostEqual(math.dist(f1[2], f1[1]), 5.0, 4)                                        # rigid: the arm keeps its length
        self.assertGreater(math.dist(f1[2], rest[2]), 4.0)                                             # and it moved

    def test_mesh(self):
        psk = sk.read_psk(self.pskf)
        m, slots = sk.to_mesh(psk, sk.bake(psk, None, None, 0, um.CONV), lambda v: (v[1] * 0.02, v[2] * 0.02, v[0] * 0.02), 2.0)
        self.assertEqual(slots, [0]); self.assertEqual(len(m["v"]), 3); self.assertEqual(len(m["subs"][0]), 3)
        self.assertAlmostEqual(max(v[2] for v in m["v"]), 10 * 2.0 * 0.02, 5)                                       # UE x -> Unity z, scaled

    def test_wave(self):
        rate, pcm = us.wav_to_pcm(wav(22050, 1, 16, [0, 16384, -16384]))
        self.assertEqual(rate, 22050); self.assertAlmostEqual(pcm[1], 0.5, 3); self.assertAlmostEqual(pcm[2], -0.5, 3)
        rate, pcm = us.wav_to_pcm(wav(8000, 2, 16, [16384, 0, 0, -16384]))
        self.assertEqual(len(pcm), 2); self.assertAlmostEqual(pcm[0], 0.25, 3)                          # stereo -> mono average
        rate, pcm = us.wav_to_pcm(wav(8000, 1, 8, [128, 255]))
        self.assertAlmostEqual(pcm[1], 127 / 128.0, 3)
        bad = bytearray(wav(8000, 1, 16, [1, 2])); bad[20] = 2                                          # ADPCM tag
        with self.assertRaises(us.SoundError):
            us.wav_to_pcm(bytes(bad))

    def test_upl(self):
        p = os.path.join(self.d, "x.upl")
        open(p, "w").write('[Public]\nPlayer=(DefaultName="Ann",Race="R",Mesh=HumanFemaleA.MercFemaleC,species=xGame.SPECIES_Merc,BodySkin=PlayerSkins.A,FaceSkin=PlayerSkins.B,BotUse=1)\n\nPlayer=(DefaultName="Bob")\n')
        r = um.parse_upl(p)
        self.assertEqual(r, [dict(name="Ann", mesh="HumanFemaleA.MercFemaleC", body="PlayerSkins.A", face="PlayerSkins.B", botuse="1")])


class TestWeaponPivot(unittest.TestCase):
    """PlayerViewPivot must reach the pack (2026-12-07: the world held the first-person meshes unrotated, so Flak (yaw 93 deg) etc. pointed sideways)."""

    def test_pivot(self):
        ident = um.weapon_pivot({})
        self.assertEqual(ident, [0.0, 0.0, 0.0, 1.0])
        self.assertEqual(um.weapon_pivot({"PlayerViewPivot": None}), ident)
        q = um.weapon_pivot({"PlayerViewPivot": {"Yaw": 16384}})                       # 90 deg about the vertical axis (Unity Y)
        self.assertAlmostEqual(abs(q[1]), math.sqrt(0.5), places=3)
        self.assertAlmostEqual(q[0], 0.0, places=3); self.assertAlmostEqual(q[2], 0.0, places=3)
        self.assertEqual(len(um.weapon_pivot({"PlayerViewPivot": {"Roll": 1000, "Yaw": 500}})), 4)
        # yaw right (UE +Yaw, forward X -> right Y) is Unity +Y rotation (forward Z -> right X): sign check on the forward vector
        yq = um.weapon_pivot({"PlayerViewPivot": {"Yaw": 16384}})
        x, y, z, w = yq
        fx = 2 * (x * z + w * y)                                                       # rotated (0,0,1).x
        self.assertGreater(fx, 0.9)


class TestModelLibraryGuard(unittest.TestCase):
    """2026-12-06: the Windows companion had no umodel -> packs with 0 bot characters / 0 weapon viewmodels, silently. These checks fail on such a pack."""

    def test_pack_check(self):
        import ut2004_pack_check as pc
        good = dict(weapons={"AssaultRifle": dict(w1="ut2/w1/AssaultRifle", vat=["draw", "holster", "idle", "fire0", "fire1"])}, chars=[dict(name="A", vat=["idle", "run", "fire", "death"])])
        self.assertEqual(pc.problems(good), [])
        bad = dict(weapons={"AssaultRifle": dict(pk="ut2/pk/AssaultRifle")}, chars=[])
        pr = pc.problems(bad)
        self.assertTrue(any("bot characters" in x for x in pr) and any("weapon viewmodels" in x for x in pr), pr)
        self.assertTrue(pc.problems(dict(good, degraded="x")))
        self.assertTrue(pc.problems(None))
        blob = b"junk" + __import__("json").dumps(dict(models=bad)).encode() + b"tail"
        self.assertEqual(pc.models_table(blob)["chars"], [])

    def test_degraded_without_umodel(self):
        lib = um.ModelLib.__new__(um.ModelLib)
        lib.umodel = None; lib.meta = dict(weapons={}, chars=[])
        self.assertIn("umodel", lib.degraded())
        lib.umodel = "/x/umodel"
        self.assertIn("no bot characters", lib.degraded())
        lib.meta = dict(weapons={"A": dict(w1="p")}, chars=[dict(name="c")])
        self.assertEqual(lib.degraded(), "")

    def test_bundled_umodel_is_found(self):
        import tempfile, ut2004_assets as ua, ut2004
        d = tempfile.mkdtemp()
        self.assertIsNone(ua.find_umodel(os.path.join(d, "none")) if not os.environ.get("UMODEL") and not __import__("shutil").which("umodel") and not ua.bundled_umodel() else None)
        old = ua.__file__
        try:
            os.makedirs(os.path.join(d, "umodel")); open(os.path.join(d, "umodel", "umodel"), "w").close()
            ua.__file__ = os.path.join(d, "ut2004_assets.py")
            self.assertEqual(ua.bundled_umodel(), os.path.join(d, "umodel", "umodel"))
        finally:
            ua.__file__ = old

    def test_spec_requires_umodel_on_windows(self):
        spec = open(os.path.join(HERE, "packaging", "gsvr.spec"), encoding="utf-8").read()
        self.assertIn("tools/umodel", spec); self.assertIn("umodel.exe missing", spec)


if __name__ == "__main__":
    unittest.main()
