"""ut2004_ucc: rules export with a FAKE UCC (a python script that writes synthetic .uc files, no game text); game folder untouched, work dir removed, failure marker, platform skip."""
import hashlib, json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import ut2004_ucc as uu, ut2004   # noqa: E402

FAKE = r'''
import os, sys
# cwd must be the work System copy with the script packages, content folders linked next to it, the game folder must not be the cwd
assert os.path.basename(os.getcwd()) == "System", os.getcwd()
assert os.path.isfile("XWeapons.u") and not os.path.exists("Textures"), os.listdir(".")
assert os.path.isdir(os.path.join("..", "Textures")), "content link missing"
assert sys.argv[1] == "batchexport" and sys.argv[3:5] == ["class", "uc"]
pkg, out = sys.argv[2], sys.argv[5]
d = os.path.join(out, pkg, "Classes"); os.makedirs(d, exist_ok=True)
FILES = {
 "XWeapons": {"ShieldGun.uc": "class ShieldGun extends Weapon;\ndefaultproperties\n{\n  FireModeClass(0)=Class'XWeapons.ZapFire'\n  PickupClass=Class'XWeapons.ZapPickup'\n  AIRating=0.6\n  ItemName=\"Zap\"\n}\n",
              "ZapFire.uc": "class ZapFire extends WeaponFire;\ndefaultproperties\n{\n  DamageMin=45\n  DamageMax=45\n  FireRate=0.7\n}\n"},
 "Engine": {"Weapon.uc": "class Weapon extends Actor;\n", "Actor.uc": "class Actor extends Object;\n", "WeaponFire.uc": "class WeaponFire extends Actor;\n"},
}
for f, t in FILES.get(pkg, {}).items():
    open(os.path.join(d, f), "w").write(t)
if os.environ.get("FAKE_FAIL"):
    sys.exit(3)
'''


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ut2004ucc")
        self.game = os.path.join(self.tmp, "UT2004")
        for d in ("System", "Textures", "Sounds", "Maps"):
            os.makedirs(os.path.join(self.game, d))
        for p in uu.PACKAGES:
            open(os.path.join(self.game, "System", p + ".u"), "wb").write(b"x" * 10)
        open(os.path.join(self.game, "System", "UT2004.ini"), "w").write("[a]\n")
        open(os.path.join(self.game, "Textures", "t.utx"), "wb").write(b"t")
        self.fake = os.path.join(self.tmp, "fake_ucc.py"); open(self.fake, "w").write(FAKE)
        self.cache = os.path.join(self.tmp, "cache")
        self.log = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop("FAKE_FAIL", None)

    def snap(self):
        out = []
        for dp, _dn, fn in os.walk(self.game):
            out += [(os.path.join(dp, f), os.path.getsize(os.path.join(dp, f))) for f in fn]
        return sorted(out)

    def test_export(self):
        before = self.snap()
        p = uu.export_rules(self.game, self.cache, self.log.append, ucc=[sys.executable, self.fake])
        self.assertTrue(p and os.path.isfile(p), self.log)
        r = json.load(open(p))
        z = [w for w in r["weapons"] if w["name"] == "ShieldGun"]
        self.assertTrue(r["weapons"])
        self.assertEqual(self.snap(), before)                                    # game folder untouched
        self.assertFalse(os.path.exists(os.path.join(self.cache, "ut2004-work", "ucc")))
        self.assertNotIn("ItemName", open(p).read())                                  # no script text
        self.assertEqual(uu.rules_path(self.cache, self.game), p)
        self.assertTrue(uu.rules_tag(p).startswith("-r"))
        self.assertEqual(uu.export_rules(self.game, self.cache, self.log.append, ucc=["/nonexistent"]), p)   # cached: ucc not run

    def test_failure_marker(self):
        os.environ["FAKE_FAIL"] = "1"
        self.assertIsNone(uu.export_rules(self.game, self.cache, self.log.append, ucc=[sys.executable, self.fake]))
        self.assertTrue(any(f.endswith(".failed") for f in os.listdir(self.cache)))
        os.environ.pop("FAKE_FAIL")
        self.assertIsNone(uu.export_rules(self.game, self.cache, self.log.append, ucc=[sys.executable, self.fake]))   # not retried
        self.assertIn("not retrying", self.log[-1])
        self.assertTrue(uu.export_rules(self.game, self.cache, self.log.append, ucc=[sys.executable, self.fake], force=True))

    def test_skip_without_windows(self):
        if uu.supported():
            self.skipTest("windows")
        uu._skip_logged = False
        self.assertIsNone(uu.export_rules(self.game, self.cache, self.log.append))
        self.assertIn("Windows", self.log[-1])
        self.assertEqual(uu.rules_tag(None), "")

    def test_missing_scripts(self):
        os.remove(os.path.join(self.game, "System", "XWeapons.u"))
        self.assertIsNone(uu.export_rules(self.game, self.cache, self.log.append, ucc=[sys.executable, self.fake]))


if __name__ == "__main__":
    unittest.main()
