"""updater.py version ordering: stable vs beta, natural beta numbers, dev builds, the -p flavor suffix, tag prefixes
and junk input.

Release tags reach the updater as "v0.9.67", "0.9.67-beta.2" or "beta/0.9.67-beta.2"; per-player builds of those
releases are cut with a "-p" suffix (tools/release.sh) and must compare as the public version they came from. A
malformed tag from a release feed or manifest must never crash a check/install: compare_versions() sorts it below
every valid version (parse_version() itself stays strict).
"""
import os
import sys
import unittest
from functools import cmp_to_key

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import updater  # noqa: E402


def cv(a, b):
    return updater.compare_versions(a, b)


class VersionOrder(unittest.TestCase):
    def assertOrdered(self, *versions):
        """Each version lies strictly before every later one, and equals itself."""
        for i, a in enumerate(versions):
            self.assertEqual(cv(a, a), 0, f"{a!r} must compare equal to itself")
            for b in versions[i + 1:]:
                self.assertLess(cv(a, b), 0, f"{a!r} must sort before {b!r}")
                self.assertGreater(cv(b, a), 0, f"{b!r} must sort after {a!r}")

    def test_stable_release_sorts_above_its_betas(self):
        self.assertEqual(cv("0.9.67", "0.9.67-beta.13"), 1)
        self.assertEqual(cv("0.9.67-beta.13", "0.9.67"), -1)
        self.assertOrdered(
            "0.9.67-beta.1",
            "0.9.67-beta.2",
            "0.9.67-beta.10",
            "0.9.67-beta.12",
            "0.9.67-beta.13",
            "0.9.67",
        )
        # The next beta line is still newer than the current stable release.
        self.assertOrdered("0.9.67-beta.13", "0.9.68-beta.1", "0.9.68")

    def test_beta_numbers_compare_numerically(self):
        # beta.2 < beta.10, not string order ("beta.10" < "beta.2" as text).
        self.assertEqual(cv("0.9.67-beta.2", "0.9.67-beta.10"), -1)
        self.assertEqual(cv("0.9.67-beta.10", "0.9.67-beta.2"), 1)
        self.assertOrdered(
            "0.9.67-beta.1",
            "0.9.67-beta.2",
            "0.9.67-beta.9",
            "0.9.67-beta.10",
            "0.9.67-beta.11",
            "0.9.67-beta.13",
        )

    def test_beta_12_dev_build_sits_between_beta_12_and_beta_13(self):
        self.assertEqual(cv("0.9.67-beta.12", "0.9.67-beta.12.dev1"), -1)
        self.assertEqual(cv("0.9.67-beta.12.dev1", "0.9.67-beta.13"), -1)
        self.assertOrdered(
            "0.9.67-beta.12",
            "0.9.67-beta.12.dev1",
            "0.9.67-beta.12.dev2",
            "0.9.67-beta.13",
        )

    def test_beta_14_dev_build_sits_between_beta_14_and_beta_15(self):
        self.assertOrdered("0.9.67-beta.14", "0.9.67-beta.14.dev1", "0.9.67-beta.15", "0.9.67")
        self.assertEqual(cv("0.9.67-beta.14.dev1-p", "0.9.67-beta.14.dev1"), 0)
        self.assertLess(cv("0.9.67-beta.14.dev1-p", "0.9.67-beta.15-p"), 0)

    def test_beta_0_dev_build_sorts_below_beta_1(self):
        self.assertEqual(cv("0.9.67-beta.0.dev1", "0.9.67-beta.1"), -1)
        self.assertOrdered(
            "0.9.67-beta.0",
            "0.9.67-beta.0.dev1",
            "0.9.67-beta.1",
        )

    def test_private_p_suffix_is_ignored_for_ordering(self):
        # A per-player build is the same version as the release it was cut from.
        self.assertEqual(cv("0.9.67-beta.10-p", "0.9.67-beta.10"), 0)
        self.assertEqual(cv("0.9.67-p", "0.9.67"), 0)
        self.assertEqual(cv("0.9.68-p", "0.9.68"), 0)
        self.assertEqual(cv("0.9.68-p", "v0.9.68"), 0)
        self.assertEqual(cv("beta/0.9.67-beta.10-p", "0.9.67-beta.10"), 0)
        # The suffix changes nothing in either direction of a real comparison.
        self.assertOrdered("0.9.67-beta.2-p", "0.9.67-beta.10-p", "0.9.67-p")
        self.assertEqual(cv("0.9.67-beta.13-p", "0.9.67"), -1)
        self.assertEqual(cv("0.9.68-p", "0.9.67"), 1)
        self.assertEqual(cv("0.9.67-p", "0.9.67-beta.13"), 1)

    def test_beta_slash_tag_prefix(self):
        self.assertEqual(cv("beta/0.9.67-beta.2", "0.9.67-beta.2"), 0)
        self.assertEqual(cv("beta/0.9.67-beta.2", "beta/0.9.67-beta.10"), -1)
        self.assertEqual(cv("beta/0.9.67-beta.10", "0.9.67"), -1)
        self.assertEqual(cv("BETA/0.9.68-beta.1", "0.9.67"), 1)
        # Both prefixes at once ("beta/v…") parse the same way.
        self.assertEqual(cv("beta/v0.9.67-beta.2", "beta/0.9.67-beta.2"), 0)
        self.assertEqual(updater.tag_version("beta/0.9.67-beta.1"), "0.9.67-beta.1")
        self.assertTrue(updater.is_beta_tag("beta/0.9.67-beta.1"))
        self.assertFalse(updater.is_beta_tag("v0.9.67"))

    def test_v_prefix(self):
        self.assertEqual(cv("v0.9.67", "0.9.67"), 0)
        self.assertEqual(cv("V0.9.67", "v0.9.67"), 0)
        self.assertEqual(cv("v0.9.67-beta.2", "0.9.67-beta.2"), 0)
        self.assertEqual(cv("v0.9.67", "v0.9.67-beta.13"), 1)
        self.assertOrdered("v0.9.66", "v0.9.67-beta.2", "V0.9.67-beta.10", "v0.9.67", "v0.9.68")
        self.assertEqual(updater.tag_version("v0.9.65"), "0.9.65")

    def test_garbage_input_does_not_raise(self):
        junk = ("", "   ", "latest", "v1.x", "1..2", "v1.2.3.4.5", "beta/", "v", "-p", "not-a-version")
        valid = ("0.9.66", "0.9.67-beta.13", "v0.9.67", "beta/0.9.68-beta.1", "0.9.68-p")
        for bad in junk:
            with self.subTest(junk=bad):
                # Unparseable input is treated as older than every real version.
                self.assertEqual(cv(bad, bad), 0)
                for good in valid:
                    self.assertEqual(cv(bad, good), -1)
                    self.assertEqual(cv(good, bad), 1)
        # Two different junk strings are equally unorderable.
        self.assertEqual(cv("latest", "v1.x"), 0)

    def test_junk_never_breaks_a_mixed_sort(self):
        # The release list is sorted by parse_version() after filtering; compare_versions() is used against the
        # installed version and manifest versions, which may come from outside. Sorting must stay total.
        versions = ["0.9.67-beta.10", "latest", "v0.9.67", "", "beta/0.9.67-beta.2", "0.9.66"]
        ordered = sorted(versions, key=cmp_to_key(cv))
        # Junk first (stable order keeps "latest" before ""), then the real versions.
        self.assertEqual(ordered, ["latest", "", "0.9.66", "beta/0.9.67-beta.2", "0.9.67-beta.10", "v0.9.67"])


if __name__ == "__main__":
    unittest.main()
