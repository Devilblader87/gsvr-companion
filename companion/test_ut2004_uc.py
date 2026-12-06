"""tools/ut2004_uc.py: synthetic .uc fixtures only (no game text). Checks inheritance, vectors, text/sound dropping, class collection."""
import json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), "tools")]
import ut2004_uc as uc   # noqa: E402

FILES = {
    "Engine/Weapon.uc": "class Weapon extends Inventory;\n",
    "Engine/Inventory.uc": "class Inventory extends Actor;\n",
    "Engine/Actor.uc": "class Actor extends Object;\ndefaultproperties\n{\n  DrawScale=1.0\n}\n",
    "Engine/Pickup.uc": "class Pickup extends Actor;\n// RespawnTime=1\ndefaultproperties\n{\n  RespawnTime=30.000000\n  MaxDesireability=0.1\n}\n",
    "XWeapons/WeaponFire.uc": "class WeaponFire extends Actor;\n",
    "XWeapons/Weapon2.uc": "class ZapGun extends Weapon;\n/* block */\ndefaultproperties\n{\n  AIRating=0.63\n  FireModeClass(0)=Class'XWeapons.ZapFire'\n  ItemName=\"Zap Gun\"\n  SelectSound=Sound'A.B.C'\n  PlayerViewOffset=(X=4.0,Y=-8.0,Z=-2)\n  bCanThrow=True\n  Priority=6\n}\n",
    "XWeapons/ZapFire.uc": "class ZapFire extends WeaponFire;\ndefaultproperties\n{\n  DamageMin=45\n  FireRate=0.7\n  SpreadStyle=SS_Random\n  Msg=\"hello\"\n}\n",
    "XPickups/Big.uc": "class BigPack extends Pickup;\ndefaultproperties\n{\n  RespawnTime=60.000000\n  StaticMesh=StaticMesh'E.Big'\n  PickupSound=Sound'x.y'\n}\n",
}


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for k, v in FILES.items():
            p = os.path.join(self.d, k); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(v)
        self.t = uc.Tree(self.d)

    def test_inherit_and_types(self):
        p = self.t.resolved("BigPack")
        self.assertEqual(p["RespawnTime"], 60.0); self.assertEqual(p["MaxDesireability"], 0.1); self.assertEqual(p["StaticMesh"], "E.Big")
        self.assertNotIn("PickupSound", p)
        self.assertEqual(self.t.resolved("Pickup")["RespawnTime"], 30.0)

    def test_text_dropped(self):
        w = self.t.resolved("ZapGun")
        self.assertNotIn("ItemName", w); self.assertNotIn("SelectSound", w)
        self.assertEqual(w["FireModeClass[0]"], "XWeapons.ZapFire"); self.assertEqual(w["PlayerViewOffset"], {"X": 4.0, "Y": -8.0, "Z": -2}); self.assertIs(w["bCanThrow"], True)
        f = self.t.resolved("ZapFire"); self.assertNotIn("Msg", f); self.assertEqual(f["SpreadStyle"], "SS_Random")
        self.assertNotIn("hello", json.dumps(uc.collect(self.t)))

    def test_collect(self):
        c = uc.collect(self.t)
        self.assertIn("ZapGun", c["weapons"]); self.assertIn("ZapFire", c["fire"]); self.assertIn("BigPack", c["pickups"])


if __name__ == "__main__":
    unittest.main()
