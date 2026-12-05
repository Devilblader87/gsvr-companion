"""code_constants: synthetic C# snippets only (invented classes / numbers, no game data).

  cd companion && python3 -I -m unittest discover -p "test_code_constants.py"
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import code_constants as cc  # noqa: E402


SNIPPETS = {
    "CaveStalkerAI.cs": """
public class CaveStalkerAI : EnemyAI
{
    private float timeSinceHittingPlayer;
    private float checkLineOfSightInterval;

    public override void Update()
    {
        switch (currentBehaviourStateIndex)
        {
        case 0:
            if (stunNormalizedTimer > 0f)
            {
                agent.speed = 0f;
            }
            else
            {
                agent.speed = 4.5f;
            }
            PlayerControllerB seen = CheckLineOfSightForPlayer(42f);
            break;
        case 1:
            agent.speed = Mathf.Clamp(agent.speed + Time.deltaTime * 2f, 1f, 11f);
            break;
        }
        if (GameNetworkManager.Instance.localPlayerController.HasLineOfSightToPosition(transform.position, 80f))
        {
            checkLineOfSightInterval = 0.2f;
        }
    }

    public override void OnCollideWithPlayer(Collider other)
    {
        if (!(timeSinceHittingPlayer < 0.35f))
        {
            PlayerControllerB p = MeetsStandardPlayerCollisionConditions(other);
            if (p != null)
            {
                p.DamagePlayer(17, hasDamageSFX: true, callRPC: true);
            }
        }
    }
}
""",
    "LurkerAI.cs": """
public class LurkerAI : EnemyAI
{
    public void Roam()
    {
        agent.speed = 3f;
        if (GameNetworkManager.Instance.localPlayerController.HasLineOfSightToPosition(transform.position, 55f))
        {
            agent.speed = 0f;
        }
    }

    public override void OnCollideWithPlayer(Collider other)
    {
        PlayerControllerB p = MeetsStandardPlayerCollisionConditions(other);
        if (p != null)
        {
            p.KillPlayer(Vector3.zero, spawnBody: true);
        }
    }

    private IEnumerator killAnimation()
    {
        yield return new WaitForSeconds(0.8f);
    }
}
""",
    "TurretBugAI.cs": """
public class TurretBugAI : EnemyAI
{
    private float attackCooldown = 1.25f;

    public void Update()
    {
        agent.speed = 5f;
        if (Vector3.Distance(transform.position, player.position) < 7.5f)
        {
            player.DamagePlayer(23);
        }
    }
}
""",
    "NoiseAI.cs": """
// agent.speed = 99f; player.DamagePlayer(999);
public class NoiseAI : EnemyAI
{
    private string fake = "agent.speed = 98f; DamagePlayer(998)";
    /* agent.speed = 97f; DamagePlayer(997); */
    public void Update()
    {
        agent.speed = 2.5f;
    }
}
""",
    "OuterAI.cs": """
public class OuterAI : EnemyAI
{
    public class Helper
    {
        public void Cheat()
        {
            agent.speed = 90f;
            player.DamagePlayer(900);
        }
    }

    public void Update()
    {
        agent.speed = 2.5f;
    }
}
""",
}


def write_tree(root):
    for name, text in SNIPPETS.items():
        with open(os.path.join(root, name), "w", encoding="utf-8") as fh:
            fh.write(text)


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        write_tree(self.tmp.name)
        self.r = cc.extract([self.tmp.name])
        self.c = self.r["classes"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_roam_speed_from_state_zero_and_chase_max(self):
        v = self.c["CaveStalkerAI"]["values"]
        self.assertEqual(v["speed"], 4.5)        # state 0, stun branch (0) ignored
        self.assertEqual(v["chase_speed"], 11.0)  # clamp upper bound

    def test_first_player_sight_call_wins(self):
        v = self.c["CaveStalkerAI"]["values"]
        self.assertEqual(v["sight_range"], 42.0)
        self.assertEqual(self.c["CaveStalkerAI"]["evidence"]["sight_chosen"]["kind"], "player")

    def test_contact_damage_and_hit_guard(self):
        v = self.c["CaveStalkerAI"]["values"]
        self.assertEqual(v["damage"], 17.0)
        self.assertEqual(v["attack_range"], 0.0)
        self.assertEqual(v["attack_cooldown"], 0.35)
        self.assertEqual(self.c["CaveStalkerAI"]["attack_kind"], "contact")

    def test_instant_kill_uses_animation_wait(self):
        v = self.c["LurkerAI"]["values"]
        self.assertEqual(v["damage"], "instant_kill")
        self.assertEqual(v["attack_cooldown"], 0.8)
        self.assertEqual(v["attack_range"], 0.0)

    def test_ranged_distance_and_cooldown_field(self):
        v = self.c["TurretBugAI"]["values"]
        self.assertEqual(v["attack_range"], 7.5)
        self.assertEqual(v["damage"], 23.0)
        self.assertEqual(v["attack_cooldown"], 1.25)
        self.assertEqual(self.c["TurretBugAI"]["attack_kind"], "distance_guard")

    def test_comments_and_strings_are_ignored(self):
        v = self.c["NoiseAI"]["values"]
        self.assertEqual(v["speed"], 2.5)
        self.assertNotIn("damage", v)
        self.assertNotIn("attack_cooldown", v)

    def test_nested_class_does_not_leak_into_outer(self):
        self.assertEqual(self.c["OuterAI"]["values"]["speed"], 2.5)
        self.assertNotIn("damage", self.c["OuterAI"]["values"])
        self.assertEqual(self.c["Helper"]["values"]["speed"], 90.0)
        self.assertEqual(self.c["Helper"]["values"]["damage"], 900.0)

    def test_state_timers_are_extra_evidence(self):
        self.assertEqual(self.c["CaveStalkerAI"]["timers"]["checkLineOfSightInterval"][0]["value"], 0.2)
        self.assertEqual(self.c["NoiseAI"]["timers"], {})

    def test_only_filter_and_determinism(self):
        one = cc.extract([self.tmp.name], only={"LurkerAI"})
        self.assertEqual(sorted(one["classes"]), ["LurkerAI"])
        again = cc.extract([self.tmp.name])
        self.assertEqual(json.dumps(self.r, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_no_values_no_class(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "Empty.cs"), "w", encoding="utf-8") as fh:
                fh.write("public class Empty { public void A() { int x = 1; } }")
            self.assertEqual(cc.extract([d])["classes"], {})


class ProfileFeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        write_tree(self.tmp.name)
        self.code = cc.extract([self.tmp.name])

    def tearDown(self):
        self.tmp.cleanup()

    def result(self):
        return {
            "rev": "psug-1",
            "kit": {"enemies": {"type": "MonType", "fields": {"hp": "enemyHP"}}},
            "suggest": {
                "missing": {"enemies": ["speed", "sight_range", "attack_range", "damage", "power"]},
                "joins": [{"row": "Cave Stalker", "class_": "CaveStalkerAI"},
                          {"row": "Lurker", "class_": "LurkerAI"}],
            },
        }

    def test_four_code_slots_are_filled_for_joined_rows(self):
        out = cc.apply_to_profile(self.result(), self.code)
        self.assertIn("Cave Stalker", out["kit"]["enemies"]["code"])
        self.assertEqual(out["kit"]["enemies"]["code"]["Cave Stalker"]["speed"], 4.5)
        self.assertEqual(out["suggest"]["missing"]["enemies"], ["power"])
        self.assertEqual(out["suggest"]["code"]["filled"], ["speed", "sight_range", "attack_range", "damage"])

    def test_half_covered_slot_stays_missing(self):
        code = json.loads(json.dumps(self.code))
        del code["classes"]["LurkerAI"]["values"]["damage"]
        out = cc.apply_to_profile(self.result(), code)
        self.assertIn("damage", out["suggest"]["missing"]["enemies"])
        self.assertNotIn("speed", out["suggest"]["missing"]["enemies"])

    def test_no_join_falls_back_to_class_names(self):
        r = self.result()
        r["suggest"]["joins"] = []
        out = cc.apply_to_profile(r, self.code)
        self.assertIn("CaveStalkerAI", out["kit"]["enemies"]["code"])

    def test_original_result_is_not_mutated(self):
        r = self.result()
        before = json.dumps(r, sort_keys=True)
        cc.apply_to_profile(r, self.code)
        self.assertEqual(before, json.dumps(r, sort_keys=True))

    def test_brief_reports_values_and_filled_slots(self):
        text = cc.brief(self.code, ["speed", "sight_range"])
        self.assertIn("CaveStalkerAI", text)
        self.assertIn("speed=4.5", text)
        self.assertIn("filled from code: speed, sight_range", text)

    def test_works_with_real_profile_suggest_result(self):
        import profile_suggest as ps
        rows = [{"name": "e%d" % i, "fields": {"enemyName": "mon%d" % i, "PowerLevel": 1.0, "MaxCount": 3,
                                              "stunTimeMultiplier": 0.5, "doorSpeedMultiplier": 1.0}}
                for i in range(4)]
        r = ps.suggest({"MonsterType": {"kind": 0, "objects": rows}})
        self.assertIn("speed", r["suggest"]["missing"]["enemies"])
        out = cc.apply_to_profile(r, self.code)
        self.assertNotIn("speed", out["suggest"]["missing"]["enemies"])
        self.assertTrue(out["kit"]["enemies"]["code"])


class CliTest(unittest.TestCase):
    def test_src_cli_writes_json_and_brief(self):
        with tempfile.TemporaryDirectory() as d:
            write_tree(d)
            out = os.path.join(d, "out.json")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cc.main(["--src", d, "--classes", "LurkerAI", "--out", out, "--brief"])
            self.assertEqual(rc, 0)
            self.assertIn("LurkerAI", buf.getvalue())
            with open(out, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["classes"]["LurkerAI"]["values"]["damage"], "instant_kill")
            self.assertNotIn("CaveStalkerAI", data["classes"])


if __name__ == "__main__":
    unittest.main()
