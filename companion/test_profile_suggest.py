"""profile_suggest: synthetic DATA only (invented class / field names of a made-up game, no game data).

  cd companion && python3 -I -m unittest discover -p "test_profile_suggest.py"
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import profile_suggest as ps  # noqa: E402


def obj(name, **f):
    return {"name": name, "fields": f}


def synth():
    items = [obj("i%d" % i, itemName="thing%d" % i, itemId=0, weight=1.0 + i * 0.05, minValue=10 * i, maxValue=10 * i + 40, isScrap=1,
                 twoHanded=i % 2, canBeInspected=1, soundClip=(5, 0)) for i in range(1, 8)]
    enemies = [obj("e%d" % i, enemyName="mon%d" % i, PowerLevel=float(i % 3 + 1), MaxCount=i, stunTimeMultiplier=0.5 * i,
                   doorSpeedMultiplier=1.0, isOutsideEnemy=i % 2) for i in range(1, 6)]
    levels = [obj("l%d" % i, PlanetName="moon%d" % i, levelID=i, minScrap=5 + i, maxScrap=9 + i, maxEnemyPowerCount=4 + i, DaySpeedMultiplier=1.0,
                  **{"Enemies": 2, "Enemies[0].enemyType": (100 + i, 0), "Enemies[0].rarity": 10, "Enemies[1].enemyType": (101, 0), "Enemies[1].rarity": 5})
              for i in range(1, 5)]
    clock = [obj("clock", lengthOfHours=60.0, numberOfHours=18, globalTimeSpeedMultiplier=1.4, shipLeaveAutomaticallyTime=0.996,
                 **{"quotaVariables.startingQuota": 130, "quotaVariables.deadlineDaysAmount": 3, "quotaVariables.increaseSteepness": 16.0,
                    "quotaVariables.baseIncrease": 100.0, "quotaVariables.randomizerMultiplier": 1.0, "quotaVariables.startingCredits": 60})]
    player = [obj("p", movementSpeed=4.6, sprintTime=11.0, jumpForce=13.0, health=100, grabDistance=3.0, climbSpeed=3.0, slopeModifierSpeed=1.0)]
    noise = [obj("n%d" % i, foo=i, barBaz=float(i), m_Enabled=1) for i in range(4)]
    return {c: {"kind": 1 if c in ("ItemDef", "MonType", "MoonDef") else 0, "objects": o} for c, o in
            (("ItemDef", items), ("MonType", enemies), ("MoonDef", levels), ("WorldClock", clock), ("PlayerCtl", player), ("Misc", noise))}


class SuggestTest(unittest.TestCase):
    def setUp(self):
        self.r = ps.suggest(synth())
        self.kit = self.r["kit"]

    def test_roles_found(self):
        self.assertEqual(self.kit["items"]["type"], "ItemDef")
        self.assertEqual(self.kit["enemies"]["type"], "MonType")
        self.assertEqual(self.kit["levels"]["type"], "MoonDef")
        self.assertEqual(self.kit["player"]["type"], "PlayerCtl")
        self.assertNotIn("Misc", [v["type"] for v in self.kit.values()])

    def test_item_slots_and_min_max_not_swapped(self):
        f = self.kit["items"]["fields"]
        self.assertEqual((f["value_min"], f["value_max"]), ("minValue", "maxValue"))
        self.assertEqual(f["two_hand"], "twoHanded")      # "twoHanded" -> two + hand
        self.assertEqual(f["weight"], "weight")
        self.assertEqual(f["is_scrap"], "isScrap")

    def test_non_unique_id_falls_back_to_name(self):
        self.assertEqual(self.kit["items"]["id"], "$name")   # itemId is 0 on every row
        self.assertEqual(self.kit["levels"]["id"], "levelID")

    def test_nested_struct_becomes_quota_group(self):
        q = self.kit["quota"]
        self.assertEqual(q["type"], "WorldClock.quotaVariables")
        self.assertEqual(q["fields"]["start_quota"], "quotaVariables.startingQuota")
        self.assertEqual(q["fields"]["deadline_days"], "quotaVariables.deadlineDaysAmount")
        self.assertEqual(q["fields"]["steepness"], "quotaVariables.increaseSteepness")
        self.assertEqual(q["fields"]["base_increase"], "quotaVariables.baseIncrease")

    def test_phase_hours_vs_length(self):
        f = self.kit["phase"]["fields"]
        self.assertEqual((f["hour_len"], f["hours"]), ("lengthOfHours", "numberOfHours"))
        self.assertEqual(f["speed_mult"], "globalTimeSpeedMultiplier")

    def test_player_forbidden_speeds(self):
        f = self.kit["player"]["fields"]
        self.assertEqual(f["move_speed"], "movementSpeed")  # climbSpeed / slopeModifierSpeed must not win
        self.assertEqual(f["jump_force"], "jumpForce")

    def test_spawn_list_detected(self):
        lists = self.kit["levels"]["lists"]
        self.assertEqual(lists["enemy_spawns"], {"array": "Enemies", "ref": "enemyType", "weight": "rarity"})

    def test_missing_slots_reported(self):
        miss = self.r["suggest"]["missing"]["enemies"]
        for s in ("speed", "damage", "attack_range"):
            self.assertIn(s, miss)

    def test_confidence_reasons_and_no_values(self):
        row = self.r["suggest"]["per_role"]["items"]
        self.assertTrue(all(0 < c <= 1 for c in row["confidence"].values()))
        self.assertTrue(all(row["reasons"][s] for s in row["confidence"]))
        blob = json.dumps(self.r)
        self.assertNotIn("thing3", blob)                     # string values never leave the reader
        self.assertNotIn("mon2", blob)

    def test_deterministic_and_review_sorted(self):
        again = ps.suggest(synth())
        self.assertEqual(json.dumps(self.r, sort_keys=True), json.dumps(again, sort_keys=True))
        cs = [x["confidence"] for x in self.r["suggest"]["review"]]
        self.assertEqual(cs, sorted(cs))
        self.assertIn("Check each", ps.review_brief(self.r))

    def test_min_conf_drops_weak(self):
        strict = ps.suggest(synth(), min_conf=0.99)
        self.assertLess(sum(len(v["fields"]) for v in strict["kit"].values()), sum(len(v["fields"]) for v in self.kit.values()))

    def test_unrelated_data_gives_nothing(self):
        r = ps.suggest({"Misc": synth()["Misc"]})
        self.assertEqual(r["kit"], {})
        self.assertTrue(all(v == ["(role not found)"] for v in r["suggest"]["missing"].values()))

    def test_class_family_hp(self):
        base = {"enemyHP": 3, "AIIntervalTime": 0.2, "agentMask": -1, "stunNormalizedTimer": 0.0, "moveTowardsDestination": 1, "isEnemyDead": 0,
                "inSpecialAnimation": 0, "serverPosition.x": 0.0, "currentSearch.inProgress": 0, "destination.x": 0.0}
        t = synth()
        for n, hp in (("WolfAI", 3), ("CrabAI", 5), ("BugAI", 2), ("OwlAI", 7)):
            t[n] = {"kind": 0, "objects": [obj(n, **dict(base, enemyHP=hp))]}
        r = ps.suggest(t)
        self.assertEqual(r["kit"]["enemies"]["also"]["*ai"]["hp"], "enemyHP")

    def test_nested_json_loader(self):
        doc = {"classes": {"ItemDef": {"kind": "scriptable", "objects": [
            {"name": "a%d" % i, "fields": {"itemName": "x", "weight": 1.0 + i * .1, "minValue": i, "maxValue": i + 9, "stats": {"inner": 1}, "tags": [1, 2],
                                          "link": {"$ref": 5, "$file": 0}}} for i in range(4)]}}}
        t = ps.normalize(doc)
        f = t["ItemDef"]["objects"][0]["fields"]
        self.assertEqual(f["stats.inner"], 1)
        self.assertEqual(f["tags"], 2)
        self.assertEqual(f["link"], (5, 0))
        self.assertEqual(ps.suggest(t)["kit"]["items"]["fields"]["value_max"], "maxValue")


if __name__ == "__main__":
    unittest.main()
