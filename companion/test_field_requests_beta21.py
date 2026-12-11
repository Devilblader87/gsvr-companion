"""beta.21 regression: the beta.20 field requests still work (inherited tests re-run below) and every request kind the
Labs bays (CS/HL/RO/ROSE modules) send is answered: ro=, rose= (valid + invalid names), holo=, prewarm=, models=, map=,
nfstrack= and the moderate cache guard serves plaintext packs byte-identical.
Run: cd companion && python3 -m unittest test_field_requests_beta21"""
import os, sys, tempfile, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cacheguard                                          # noqa: E402
from test_field_requests_beta20 import FieldRequests as _B20    # noqa: E402


class FieldRequestsBeta21(_B20):
    """re-runs every beta.20 case, plus the labs kinds"""

    def test_labs_bay_kinds_answered(self):
        self.st.rosebuild = types.SimpleNamespace(request=lambda name: {"state": "building", "size": 0, "path": None, "stage": "scan", "progress": 0.0})
        for cmd, slot in (({"ro": "prontera", "req": "r7"}, "ro"), ({"rose": "birthisland", "req": "q7"}, "rose")):
            with self.subTest(cmd=cmd):
                self.st.handle("cmd", dict(cmd))
                s = getattr(self.st, slot)
                self.assertEqual(s.get("req"), cmd["req"])
                self.assertIn(s.get("state"), ("queued", "building", "ready", "error"))
        for bad in ({"ro": "../x", "req": "b1"}, {"rose": "Bad Name", "req": "b2"}):
            with self.subTest(cmd=bad):
                self.st.handle("cmd", dict(bad))
                s = self.st.ro if "ro" in bad else self.st.rose
                self.assertEqual(s.get("state"), "error")
                self.assertTrue(s.get("error"))
        self.st.handle("cmd", {"holo": "xgame", "maps": "dm_arena", "req": "h1"})
        self.assertEqual(self.st.holo.get("req"), "h1")
        self.st.handle("cmd", {"prewarm": "xgame", "req": "p1"})
        self.assertEqual(self.st.warm.get("req"), "p1")

    def test_ro_wave_a_map_request_and_legacy_ids_frozen(self):
        import json
        from ro_conv import api
        legacy = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests", "compat", "ro_legacy_maps.json")))
        self.assertEqual(list(api.MAP_ORDER[:110]), legacy["order"])          # ids 0..109 never move
        self.assertIn("mjolnir_09", api.MAP_ORDER[110:])                       # wave A map = additive id >= 110
        self.assertIn("mjolnir_09", api.NO_PREBUILD)
        self.st.rosebuild = types.SimpleNamespace(request=lambda name: {"state": "building", "size": 0, "path": None, "stage": "scan", "progress": 0.0})
        self.st.robuild = types.SimpleNamespace(request=lambda name: {"state": "building", "size": 0, "path": None, "stage": "scan", "progress": 0.0})
        self.st.handle("cmd", {"ro": "mjolnir_09", "req": "wA1"})
        self.assertEqual(self.st.ro.get("req"), "wA1")
        self.assertEqual(self.st.ro.get("name"), "mjolnir_09")
        self.assertNotEqual(self.st.ro.get("state"), "error", self.st.ro)

    def test_default_moderate_serves_plaintext_unchanged(self):
        self.assertFalse(cacheguard.ENCRYPT)
        raw = b"GSV1" + bytes(range(256)) * 8
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.bin"); open(p, "wb").write(raw)
            cacheguard.protect(p, None)
            self.assertEqual(open(p, "rb").read(), raw)
            self.assertEqual(cacheguard.served(p).read(), raw)
            self.assertEqual(cacheguard.size(p), len(raw))


if __name__ == "__main__":
    unittest.main()
