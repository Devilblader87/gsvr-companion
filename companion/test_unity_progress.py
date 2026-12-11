"""live-progress 2026-12-05: a Unity conversion is no longer silent in the companion log / status.json. BuildProgress emits
`unity build <spec> <stage> <pct>% (<s> s)` at every stage change and at least every 30 s (typetree load, objects, meshes,
textures DXT, audio, write), feeds @plan / @progress to buildprog (status.json "build": stage + pct for the Labs load room) and a final
`ready ... (built in N s)` / error line. No game data: fake clock, log and feed.
Run: cd companion && python3 -m unittest test_unity_progress"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import buildprog, unitygame as ug  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def add(self, s):
        self.t += s


class Progress(unittest.TestCase):
    def mk(self, **kw):
        self.lines, self.feeds = [], []
        self.clock = Clock()
        p = ug.BuildProgress("unity.lethal.level3", log=self.lines.append, feed=self.feeds.append, clock=self.clock,
                             heartbeat=False, **kw)
        return p

    def test_every_stage_and_a_line_at_least_every_30_s(self):
        p = self.mk().start()
        p.set("typetree load", 0, 1)
        self.clock.add(31)
        p.poll()                                      # a long stage: the heartbeat emits at 31 s
        p.set("objects", 50, 100)
        p.set("meshes", 1, 1)
        p.set("textures DXT", 1, 1)
        p.set("audio", 1, 1)
        p.set("write", 1, 1)
        p.finish(True, detail="1234 bytes")
        text = "\n".join(self.lines)
        for stage in ("typetree load", "objects", "meshes", "textures DXT", "audio", "write"):
            self.assertIn(stage, text)
        self.assertTrue(re.search(r"^unity build unity\.lethal\.level3 objects \d+% \(\d+ s\)$", text, re.M))
        self.assertIn("unity build unity.lethal.level3 ready 1234 bytes (built in", text)
        self.assertEqual(text.count("typetree load"), 2)      # start + heartbeat at 31 s
        self.assertTrue(all(re.match(r"^unity build unity\.lethal\.level3 \S", l) for l in self.lines))

    def test_status_feed_has_plan_and_stage_progress(self):
        p = self.mk().start()
        p.set("objects", 2, 8)
        self.assertTrue(self.feeds[0].startswith("@plan "))
        self.assertIn("objects=38", self.feeds[0])
        self.assertIn("@progress objects 2 8", self.feeds)
        p.finish(True)
        self.assertEqual(self.feeds[-1], "@progress write 1 1")

    def test_prefab_pass_has_its_own_stage_with_real_counts(self):
        p = self.mk().start()
        p.set("typetree load", 1, 1)
        p.set("prefabs", 250, 1000)
        self.assertIn("prefabs=10", self.feeds[0])
        self.assertIn("@progress prefabs 250 1000", self.feeds)
        self.assertIn("unity build unity.lethal.level3 prefabs %d%% (0 s)" % p.pct, self.lines)
        self.assertGreater(p.pct, 2)                  # the bar moves inside the prefab pass instead of sitting at the typetree share
        p.finish(True)

    def test_pct_is_monotonic_and_never_goes_back(self):
        p = self.mk().start()
        p.set("objects", 8, 8)
        high = p.pct
        p.set("meshes", 0, 1)                          # a fast stage start must not show a smaller %
        self.assertGreaterEqual(p.pct, high)
        p.finish(True)

    def test_error_line(self):
        p = self.mk().start()
        p.set("typetree load", 0, 1)
        p.finish(False, error="boom")
        self.assertIn("unity build unity.lethal.level3 error after 0 s: boom", self.lines)

    def test_checkpoint_is_called_on_every_update(self):
        seen = []
        p = self.mk(checkpoint=lambda: seen.append(1)).start()
        p.set("objects", 1, 2)
        p.set("objects", 2, 2)
        self.assertEqual(len(seen), 2)
        p.finish(True)


class BuildRow(unittest.TestCase):
    def test_status_build_row_carries_the_stage(self):
        """buildprog.Job snapshot -> status.json "build"[]: the Labs load room can show the real conversion stage + pct"""
        t = buildprog.Tracker()
        with t.job("models", "unity.lethal.level3", "unity.lethal.level3") as j:
            j.feed("@plan typetree=12 objects=38")
            j.feed("@progress objects 3 10")
            row = j.snapshot()
        self.assertEqual((row["kind"], row["mod"], row["stage"]), ("models", "unity.lethal.level3", "objects"))
        self.assertGreater(row["pct"], 0)


if __name__ == "__main__":
    unittest.main()
