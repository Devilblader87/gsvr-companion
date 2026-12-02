"""RO world <-> companion map cross-check: every map name the world (ro-v13) can request is a companion pack.

The world side lives in unity/Assets/GoldSrcVR/Editor: the ro_*warps*.txt tables (map + target columns) and the ro_maps*.txt
spawn rows. This branch carries the world files only up to the maps3 lane, so the ro-v13 branch is read through
`git show ro-v13:<path>` as well (the world branch the companion is built for). A map name in either source that is not in
ro_conv.PACKS is a pack the companion cannot build: the world then logs "error (no ro__<map>.pack ...)".
Stdlib only.

  cd companion && python3 -I test_ro_mapnames.py
"""
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from ro_conv import api, maps4a, maps4b  # noqa: E402

ED = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')
REF = 'ro-v13'
WORLD_RE = re.compile(r'^ro_(?:.*warps.*|maps.*)\.txt$')


def _git(*args):
    """stdout of a read-only git command in the repo, or None when git / the ref is unavailable."""
    try:
        return subprocess.check_output(['git'] + list(args), cwd=ROOT, stderr=subprocess.DEVNULL).decode('utf-8')
    except (OSError, subprocess.CalledProcessError):
        return None


def _sources():
    """[(name, text)] of the world map tables in the working tree and on ro-v13 (the working tree wins on a duplicate)."""
    out = {}
    if os.path.isdir(ED):
        for name in sorted(os.listdir(ED)):
            if WORLD_RE.match(name):
                with open(os.path.join(ED, name), encoding='utf-8') as fh:
                    out[name] = fh.read()
    tree = _git('ls-tree', '-r', '--name-only', REF, '--', 'unity/Assets/GoldSrcVR/Editor/')
    if tree:
        for path in tree.splitlines():
            name = path.rsplit('/', 1)[-1]
            if not WORLD_RE.match(name):
                continue
            text = _git('show', '%s:%s' % (REF, path))
            if text is not None:
                out.setdefault(name, text)
    return sorted(out.items())


def _maps(name, text):
    """map names of one table: the map + target columns of a warp table, the map column (9) of a spawn row."""
    found = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        f = line.split()
        if 'warps' in name:
            if len(f) >= 6:
                found.add(f[0])
                found.add(f[5])
        elif f[0] == 'spawn' and len(f) >= 10:
            found.add(f[9])
    return found


def world_maps():
    """(every world map name, {map: source file names}) from the working tree + ro-v13."""
    seen = {}
    for name, text in _sources():
        for m in _maps(name, text):
            seen.setdefault(m, set()).add(name)
    return set(seen), seen


class WorldMapPacks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = _sources()
        cls.world, cls.origin = world_maps()

    def test_world_tables_found(self):
        self.assertTrue(self.sources, 'no world map tables (working tree or %s)' % REF)
        self.assertGreaterEqual(len(self.world), 75)              # at least the maps3 world; ro-v13 has 98
        for name in ('ro_warps.txt', 'ro_maps2.txt', 'ro_maps3.txt', 'ro_jobmap_warps.txt'):
            self.assertIn(name, dict(self.sources))

    def test_every_world_map_is_a_companion_pack(self):
        missing = sorted(self.world - set(api.PACKS))
        self.assertFalse(missing, 'world maps the companion has no pack for: %s' %
                         ', '.join('%s (%s)' % (m, ', '.join(sorted(self.origin[m]))) for m in missing))

    def test_world_maps_keep_the_world_id_order(self):
        # the world indexes GsvrRoMaps by MAP_ORDER position; a pack appended out of order shifts every later map id
        self.assertTrue(self.world <= set(api.MAP_ORDER))
        self.assertEqual(tuple(api.MAP_ORDER[maps4a.MAPS4A_BASE:maps4a.MAPS4A_BASE + len(maps4a.NAMES)]), maps4a.NAMES)
        self.assertEqual(tuple(api.MAP_ORDER[maps4b.MAPS4B_BASE:maps4b.MAPS4B_BASE + len(maps4b.NAMES)]), maps4b.NAMES)
        self.assertEqual(maps4b.MAPS4B_BASE, maps4a.MAPS4A_BASE + len(maps4a.NAMES))       # contiguous behind maps4a

    def test_new_maps_are_on_demand(self):
        for n in maps4a.NAMES + maps4b.NAMES:
            self.assertEqual(api.PACKS[n]['kind'], 'zone')
            self.assertTrue(api.PACKS[n]['label'])
            self.assertIn(n, api.NO_PREBUILD)                    # never prebuilt in the background: only when the world asks
            self.assertNotIn(n, api.PREBUILD_ORDER)
            self.assertEqual(api.warm_after(n), [])
            self.assertIn('snd_' + n, api.AUDIO_PACKS)           # every map pack gets its own music pack

    def test_reported_missing_map(self):
        self.assertIn('moc_fild19', api.PACKS)                   # the world's "no ro__moc_fild19.pack" (maps4b)
        self.assertIn('moc_fild19', api.NO_PREBUILD)


if __name__ == '__main__':
    unittest.main(verbosity=2)
