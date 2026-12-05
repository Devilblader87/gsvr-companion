"""Every Unity game of the plug-in table (unitygame.GAMES) must ship a non-empty profile JSON, and the PyInstaller spec must bundle the whole folder.
2026-12-04: lethal was in GAMES but had no companion/unitygame_profiles/lethal.json -> the PC companion refused every Lethal Company build as a 'broken install'."""
import json
import os
import re
import unittest

import unitygame as ug

HERE = os.path.dirname(os.path.abspath(__file__))


class TestUnityProfiles(unittest.TestCase):
    def test_every_game_has_a_profile(self):
        for game in sorted(ug.GAMES):
            p = os.path.join(ug.PROFILE_DIR, game + ".json")
            self.assertTrue(os.path.isfile(p), "no unity profile for %s: %s" % (game, p))
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            self.assertTrue(d, "profile %s.json is empty (build refuses an empty profile)" % game)
            self.assertEqual(d.get("game"), game, "%s.json names another game" % game)
            self.assertTrue(ug.load_profile(game))

    def test_no_orphan_profile(self):
        for f in os.listdir(ug.PROFILE_DIR):
            if f.endswith(".json"):
                self.assertIn(f[:-5], ug.GAMES, "profile %s has no entry in unitygame.GAMES" % f)

    def test_spec_bundles_all_profiles(self):
        spec = open(os.path.join(HERE, "packaging", "gsvr.spec"), encoding="utf-8").read()
        self.assertRegex(spec, r"os\.listdir\(os\.path\.join\(COMP, \"unitygame_profiles\"\)\)")
        self.assertIn("endswith(\".json\")", spec)


if __name__ == "__main__":
    unittest.main()
