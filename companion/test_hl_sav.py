"""hl_sav.py: GoldSrc .sav level-grain reader. Synthetic saves are built here from scratch (own bytes); the real samples are read from
$GSVR_HL_SAMPLES (default ~/.config/gsvr/hl_saves_samples/<mod>/*.sav) and the tests that need them skip when the folder is missing.
The real saves are never copied into the repo.

Run: python3 -I companion/test_hl_sav.py
"""
import datetime, glob, os, random, struct, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hl_sav, saveio

SAMPLES = os.environ.get("GSVR_HL_SAMPLES") or os.path.expanduser("~/.config/gsvr/hl_saves_samples")
HAVE = bool(glob.glob(os.path.join(SAMPLES, "*", "*.sav")))


class Tok:
    """Token table in the file's hash-slot form: a name gets a slot, the table is `slots` strings (empty = unused)."""
    def __init__(self, slots=4095):
        self.slots, self.names = slots, {}

    def idx(self, name):
        if name not in self.names:
            self.names[name] = len(self.names) + 7
        return self.names[name]

    def blob(self):
        by = {v: k for k, v in self.names.items()}
        return b"".join(by.get(i, "").encode("latin-1") + b"\0" for i in range(self.slots))


def fld(tok, name, val):
    if isinstance(val, int):
        val = struct.pack("<i", val)
    elif isinstance(val, float):
        val = struct.pack("<f", val)
    return struct.pack("<HH", len(val), tok.idx(name)) + val


def build_sav(map_name="c1a2", skill=2, health=88.0, armor=33.0, weapons=((9, "weapon_9mmhandgun", 17, 2, -1), (1, "weapon_crowbar", -1, -1, -1)),
              ammo=((2, 55),), suit=True, active_idx=0, comment="TEST"):
    lt = Tok()
    pid = 1
    wids = {}
    # entities: worldspawn (id 0 omitted), player, weapons
    ents = [dict(classname="worldspawn", data=fld(lt, "ENTVARS", 1) + fld(lt, "classname", b"worldspawn\0")),
            dict(id=pid, flags=-0x80000000, classname="player", data=b"")]
    wbits = 0x80000000 if suit else 0
    for k, (src, cls, clip, a1, a2) in enumerate(weapons):
        wbits |= 1 << src
        wid = 10 + k
        wids[k] = wid
        ents.append(dict(id=wid, flags=0x20000001, classname=cls,
                         data=fld(lt, "CBasePlayerItem", 2) + fld(lt, "m_pPlayer", pid) + fld(lt, "m_iId", src) +
                         fld(lt, "CBasePlayerWeapon", 3) + fld(lt, "m_iPrimaryAmmoType", a1) + fld(lt, "m_iSecondaryAmmoType", a2) + fld(lt, "m_iClip", clip)))
    ra = bytearray(128)
    for i, n in ammo:
        struct.pack_into("<i", ra, i * 4, n)
    ents[1]["data"] = (fld(lt, "ENTVARS", 3) + fld(lt, "health", health) + fld(lt, "armorvalue", armor) + fld(lt, "weapons", wbits & 0xFFFFFFFF if wbits < 2**31 else wbits - 2**32)
                       + fld(lt, "PLAYER", 2) + fld(lt, "m_pActiveItem", wids.get(active_idx, 0)) + fld(lt, "m_rgAmmo", bytes(ra)))
    # data blocks: after the table come the Save Header block, then the entities back to back (locations count from the end of the table)
    sh = fld(lt, "Save Header", 3) + fld(lt, "skillLevel", skill) + fld(lt, "mapName", map_name.encode().ljust(32, b"\0"))
    body, off = b"", len(sh)
    for e in ents:
        e["location"], e["size"] = off, len(e["data"])
        body += e["data"]
        off += len(e["data"])
    table = b""
    for e in ents:
        table += fld(lt, "ETABLE", 4)
        if e.get("id"):
            table += fld(lt, "id", e["id"])
        table += fld(lt, "location", e["location"]) + fld(lt, "size", e["size"])
        if e.get("flags"):
            table += fld(lt, "flags", e["flags"])
        table += fld(lt, "classname", e["classname"].encode() + b"\0")
    data = table + sh + body
    lv = struct.pack("<4sIIIII", b"VALV", 0x71, len(data), len(ents), 4095, len(lt.blob())) + lt.blob() + data
    gt = Tok()
    gdata = fld(gt, "GameHeader", 3) + fld(gt, "mapName", map_name.encode().ljust(32, b"\0")) + fld(gt, "comment", comment.encode().ljust(80, b"\0"))
    out = struct.pack("<4sIIII", b"JSAV", 0x71, len(gdata), 4095, len(gt.blob())) + gt.blob() + gdata
    out += (map_name + ".HL1").encode().ljust(260, b"\0") + struct.pack("<I", len(lv)) + lv
    return out


class Synthetic(unittest.TestCase):
    def test_reads_fields(self):
        r = hl_sav.read(build_sav())
        self.assertEqual((r["map"], r["skill"], r["health"], r["armor"], r["suit"], r["active"]), ("c1a2", 2, 88.0, 33.0, True, "weapon_9mmhandgun"))
        self.assertEqual(sorted((w["cls"], w["clip"]) for w in r["weapons"]), [("weapon_crowbar", -1), ("weapon_9mmhandgun", 17)][::-1])
        self.assertEqual(r["ammo"], {2: 55})

    def test_record(self):
        rec, mod, notes = hl_sav.to_record(hl_sav.read(build_sav()), 29000000, gid="abcd")
        self.assertEqual(mod, "valve")
        self.assertEqual(rec, "gs1|valve|valve/c1a2|2|29000000|1|kp|abcd\n*|88|33|1|0|0|2|1.0,2.17|1.55")
        self.assertEqual(notes, [])

    def test_unowned_ammo_and_unknown_weapon_reported(self):
        r = hl_sav.read(build_sav(weapons=((9, "weapon_9mmhandgun", 5, 2, -1), (30, "weapon_mystery", 1, 7, -1)), ammo=((2, 10), (7, 4), (9, 3))))
        rec, mod, notes = hl_sav.to_record(r, 1)
        self.assertTrue(any("mystery" in n for n in notes) and any("pool 9" in n for n in notes))
        self.assertIn("|2.5|", rec)                          # known weapon kept
        self.assertTrue(rec.endswith("|1.10"))                # only the 9mm pool

    def test_mods(self):
        for m, want in (("of1a2", "gearbox"), ("ofboot0", "gearbox"), ("ba_hazard1", "bshift"), ("c3a1", "valve")):
            self.assertEqual(hl_sav.to_record(hl_sav.read(build_sav(map_name=m)), 1)[1], want)

    def test_bad_input_is_savererror_only(self):
        good = build_sav()
        for bad in (b"", b"JSAV", good[:40], good[:len(good) // 2], b"XXXX" + good[4:], good[:4] + struct.pack("<I", 0x70) + good[8:],
                    build_sav(skill=0), build_sav(skill=9)):
            try:
                hl_sav.to_record(hl_sav.read(bad), 1)
            except hl_sav.SavError:
                continue
            self.fail("accepted a bad save: %r" % bad[:12])

    def test_fuzz_never_crashes(self):
        good = bytearray(build_sav())
        rnd = random.Random(7)
        for _ in range(400):
            b = bytearray(good)
            for _ in range(rnd.randint(1, 12)):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            try:
                hl_sav.to_record(hl_sav.read(bytes(b)), 1)
            except hl_sav.SavError:
                pass                                          # anything else (struct.error, IndexError ...) fails the test

    def test_envelope_and_inbox(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "Half-Life-003.sav")
        with open(p, "wb") as fh:
            fh.write(build_sav())
        env = saveio.from_sav(p, "3", datetime.datetime(2026, 12, 1))
        self.assertEqual((env["game"], env["slot"], env["provenance"]["source"]), ("valve", "3", "original-import"))
        self.assertRegex(env["provenance"]["world_prov"], r"^o[0-9a-f]{8}261201$")
        self.assertEqual(env["provenance"]["origin_file"]["name"], "Half-Life-003.sav")
        ib = saveio.Inbox()
        meta = ib.set_from_file(p, "2")
        self.assertEqual((meta["game"], meta["slot"], meta["prov"][0]), ("valve", "2", "o"))
        r = saveio.parse_inbox(ib.get())
        self.assertTrue(r["payload"].startswith("gs1|valve|valve/c1a2|2|"))
        with self.assertRaises(ValueError):
            with open(p, "wb") as fh:
                fh.write(b"JSAV" + b"\0" * 100)
            ib.set_from_file(p)


@unittest.skipUnless(HAVE, "real .sav samples not found (GSVR_HL_SAMPLES / ~/.config/gsvr/hl_saves_samples)")
class RealSamples(unittest.TestCase):
    """What decodes reliably, checked against the 9 community chapter checkpoints (Half-Life FR medium, Opposing Force, Blue Shift)."""
    EXPECT = {
        "valve/Half-Life-000.sav": ("c0a0", 2, 100, 0, False, []),
        "valve/Half-Life-002.sav": ("c1a0c", 2, 100, 15, True, []),
        "valve/Half-Life-011.sav": ("c2a5", 2, 76, 45, True, [1, 2, 3, 4, 6, 7, 9, 13, 14, 15]),
        "gearbox/Half-Life-000.sav": ("ofboot0", 1, 100, 0, False, []),
        "gearbox/Half-Life-002.sav": ("ofboot2", 1, 100, 0, False, []),
        "gearbox/Half-Life-007.sav": ("of1a2", 2, 95, 15, True, [32]),
        "bshift/Half-Life-000.sav": ("ba_hazard1", 1, 100, 0, True, []),
        "bshift/Half-Life-002.sav": ("ba_security1", 2, 100, 0, True, []),
        "bshift/Half-Life-007.sav": ("ba_teleport2", 2, 65, 51, True, [1, 2, 3, 4, 7, 8, 12, 14]),
    }

    def test_all_nine(self):
        n = 0
        for rel, (mp, sk, hp, ar, suit, wids) in self.EXPECT.items():
            p = os.path.join(SAMPLES, rel)
            if not os.path.exists(p):
                continue
            n += 1
            with open(p, "rb") as fh:
                info = hl_sav.read(fh.read())
            self.assertEqual((info["map"], info["skill"], round(info["health"]), round(info["armor"]), info["suit"]), (mp, sk, hp, ar, suit), rel)
            rec, mod, notes = hl_sav.to_record(info, 29000000)
            self.assertEqual(sorted(hl_sav.WEAPONS[w["cls"]][0] for w in info["weapons"]), wids, rel)
            # cross-check: the `weapons` bit mask of the player == the engine ids of the weapon entities that name the player as owner
            bits = sorted(i for i in range(31) if info["wbits"] >> i & 1)
            self.assertEqual(bits, sorted(w["src"] for w in info["weapons"]), rel)
            self.assertEqual(notes, [], rel)
            self.assertEqual(mod, rel.split("/")[0])
        self.assertGreater(n, 0)

    def test_ammo_pools_follow_the_weapons(self):
        p = os.path.join(SAMPLES, "valve", "Half-Life-011.sav")
        if not os.path.exists(p):
            self.skipTest("sample missing")
        with open(p, "rb") as fh:
            rec = hl_sav.to_record(hl_sav.read(fh.read()), 1)[0]
        a = dict((int(k), int(v)) for k, v in (x.split(".") for x in rec.split("\n")[1].split("|")[8].split(",")))
        self.assertEqual(a[1], 27)                            # 9mm pool
        self.assertEqual(a[5], 21)                            # buckshot
        self.assertEqual(a[7], 60)                            # uranium

    def test_every_sample_survives_corruption(self):
        rnd = random.Random(3)
        for p in glob.glob(os.path.join(SAMPLES, "*", "*.sav")):
            with open(p, "rb") as fh:
                good = fh.read()
            for _ in range(25):
                b = bytearray(good)
                for _ in range(rnd.randint(1, 30)):
                    b[rnd.randrange(len(b))] = rnd.randrange(256)
                try:
                    hl_sav.to_record(hl_sav.read(bytes(b)), 1)
                except hl_sav.SavError:
                    pass
            for cut in (len(good) // 3, len(good) - 1):
                with self.assertRaises(hl_sav.SavError):
                    hl_sav.read(good[:cut])


if __name__ == "__main__":
    unittest.main()
