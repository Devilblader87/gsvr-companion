"""Synthetic build settings / serialized files: no installed games or UnityPy required."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import preconvert as pc
import unitygame as ug


class SettingsLoader:
    """JSON fixture on disk stands in for UnityPy's BuildSettings object."""
    def load(self, path):
        with open(path) as f:
            scenes = json.load(f)
        return NS(objects=[NS(type=NS(name='BuildSettings'), read=lambda: NS(scenes=scenes))])


def settings_fixture(data, filename, scenes):
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, filename), 'w') as f:
        json.dump(scenes, f)


class SceneCatalogue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = self.tmp.name

    def test_both_build_settings_locations_plan_every_index(self):
        for source in ('globalgamemanagers', 'data.unity3d'):
            with self.subTest(source=source):
                paths = ['Assets/Scenes/Menu.unity', 'Assets/World/Factory.unity',
                         'Assets/Other/Factory.unity']
                settings_fixture(self.data, source, paths)
                entry = dict(games=['lethal'], roots={'lethal': self.data})
                with patch.object(ug, '_unitypy', return_value=SettingsLoader()):
                    self.assertEqual(ug.scene_names(self.data), ['Menu', 'Factory', 'Factory'])
                    ug.cached_build_scene_paths(self.data, self.data, refresh=True)
                jobs = pc.plan({'unity': entry}, unity_levels=pc.unity_scene_catalogue(entry, self.data))
                self.assertEqual([j.request() for j in jobs],
                                 ['models=unity.lethal.level%d@v2' % i for i in range(3)])
                files = ['unity2-lethal-level0-0123456789abcdef.gup']
                self.assertEqual([pc.job_cached(j, files) for j in jobs], [True, False, False])
                os.remove(os.path.join(self.data, source))

    def test_loose_keys_and_cache_hash_unchanged(self):
        for name in ('level10', 'level0', 'level2', 'sharedassets0.assets', 'globalgamemanagers'):
            with open(os.path.join(self.data, name), 'wb') as f:
                f.write(name.encode())
        with patch.object(ug, '_unitypy', side_effect=AssertionError('loose scan must not load UnityPy')):
            self.assertEqual(ug.scene_pack_keys(self.data), ['level0', 'level2', 'level10'])
        expected = [('globalgamemanagers', 18), ('level2', 6), ('sharedassets0.assets', 20)]
        self.assertEqual(ug.input_files(self.data, 'level2'), expected)
        opts = {'tex_fmt': 'dxt'}
        h = hashlib.sha1(('%s|level2|%s' % (ug.REV, json.dumps(opts, sort_keys=True))).encode())
        for name, size in expected:
            h.update(('%s:%d:' % (name, size)).encode())
            h.update(name.encode())
        self.assertEqual(ug.cache_key(self.data, 'level2', opts), h.hexdigest()[:16])

    def test_cached_settings_invalidate_on_metadata_change(self):
        for source in ('globalgamemanagers', 'data.unity3d'):
            with self.subTest(source=source):
                path = os.path.join(self.data, source)
                settings_fixture(self.data, source, ['Assets/A.unity'])
                with patch.object(ug, '_unitypy', return_value=SettingsLoader()) as loader:
                    self.assertEqual(ug.cached_build_scene_paths(self.data, self.data, True), ['Assets/A.unity'])
                    loader.reset_mock()
                    self.assertEqual(ug.cached_build_scene_paths(self.data, self.data, True), ['Assets/A.unity'])
                    loader.assert_not_called()
                    st = os.stat(path)
                    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1000000))
                    self.assertEqual(ug.cached_build_scene_paths(self.data, self.data), [])
                    ug.cached_build_scene_paths(self.data, self.data, True)
                    loader.assert_called_once()
                    loader.reset_mock()
                    st = os.stat(path)
                    settings_fixture(self.data, source, ['Assets/B.unity', 'Assets/C.unity'])
                    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
                    self.assertEqual(ug.cached_build_scene_paths(self.data, self.data), [])
                    self.assertEqual(ug.cached_build_scene_paths(self.data, self.data, True),
                                     ['Assets/B.unity', 'Assets/C.unity'])
                    loader.assert_called_once()
                os.remove(path)

    def test_status_and_planning_never_load_unitypy(self):
        from test_gameprogress import CompanionIntegration
        state = CompanionIntegration().make_state()
        import shutil
        self.addCleanup(shutil.rmtree, state.args.cache_dir)
        state.index = {'unity': dict(games=['lethal'], roots={'lethal': self.data})}
        state.unity_levels = {}
        state._unity_levels_at = 0
        settings_fixture(self.data, 'data.unity3d', ['Assets/A.unity', 'Assets/B.unity'])
        with patch.object(ug, '_unitypy', return_value=SettingsLoader()):
            state._unity_scene_scan()
        with patch.object(ug, '_unitypy', side_effect=AssertionError('status must not load UnityPy')) as loader:
            self.assertEqual(state.unity_levels_scan(), {'lethal': ['level0', 'level1']})
            state._unity_levels_at = 0
            self.assertEqual(len(state.preconv_jobs()), 2)
            state._unity_levels_at = 0
            state.game_progress()
            self.assertEqual(pc.plan(state.index)[0].name, 'main')
            loader.assert_not_called()

    def test_non_level_cache_keys_match_base(self):
        settings_fixture(self.data, 'data.unity3d', ['Assets/A.unity'])
        for key in ('main', 'auto', 'StreamingAssets/a.bundle', 'level1.extra', 'Level1'):
            with self.subTest(key=key):
                opts = {'tex_fmt': 'dxt'}
                expected = hashlib.sha1(('%s|%s|%s' % (ug.REV, key, json.dumps(opts, sort_keys=True))).encode())
                self.assertEqual(ug.input_files(self.data, key), [])
                self.assertEqual(ug.cache_key(self.data, key, opts), expected.hexdigest()[:16])

    def test_exact_scene_match_precedes_case_insensitive_fallback(self):
        scenes = [dict(bundle='a.bundle', asset='assets/room.unity', name='lower'),
                  dict(bundle='b.bundle', asset='Assets/Room.unity', name='upper')]
        self.assertEqual(ug.bundle_scene_ref(self.data, 'Assets/Room.unity', {'scenes': scenes}), scenes[1])
        self.assertEqual(ug.bundle_scene_ref(self.data, 'ASSETS/ROOM.UNITY', {'scenes': scenes}), scenes[0])

    def test_archive_load_isolates_scene_and_keeps_dependencies(self):
        settings_fixture(self.data, 'data.unity3d', ['Assets/A.unity', 'Assets/B.unity'])
        assets = [NS(name=n, is_dependency=False) for n in ('level0', 'level1', 'sharedassets0.assets')]
        env = NS(assets=assets)
        with patch.object(ug, '_unitypy', return_value=NS(load=lambda path: env)):
            self.assertIs(ug.load_scene_env(self.data, 'level1'), env)
        self.assertEqual([a.is_dependency for a in assets], [True, False, True])
        self.assertIn('data.unity3d', dict(ug.input_files(self.data, 'level1')))
        before = ug.cache_key(self.data, 'level1', {})
        with open(os.path.join(self.data, 'data.unity3d'), 'ab') as f:
            f.write(b' ')
        self.assertNotEqual(before, ug.cache_key(self.data, 'level1', {}))

    def test_bundle_mapping_uses_full_build_path_not_basename(self):
        settings_fixture(self.data, 'globalgamemanagers', ['Assets/A/Room.unity', 'Assets/B/Room.unity'])
        scenes = [dict(bundle='a.bundle', asset='assets/a/room.unity', name='Room'),
                  dict(bundle='b.bundle', asset='assets/b/room.unity', name='Room')]
        with patch.object(ug, '_unitypy', return_value=SettingsLoader()):
            self.assertEqual(ug.bundle_scene_ref(self.data, 'level1', {'scenes': scenes}), scenes[1])

    def test_missing_settings_retains_main_fallback(self):
        jobs = pc.plan({'unity': dict(games=['lethal'], game_root=self.data)})
        self.assertEqual([j.spec for j in jobs], ['unity.lethal.main@v2'])



# Reuse the existing synthetic exporter fixture to compare actual pack bytes.
import test_unitygame as fixture


class ArchiveExport(fixture.Fixture):
    def test_loose_and_archived_scene_have_identical_pack_bytes(self):
        opts = dict(log=lambda *a: None, bundles=False, prefabs=False)
        loose, _, _ = ug.export_scene_once(self.dir, "level0", **opts)
        os.remove(os.path.join(self.dir, "level0"))
        with open(os.path.join(self.dir, "data.unity3d"), "wb") as f:
            f.write(b"synthetic archive")
        self.fake.world = self.world_builder()
        self.fake.world.assets[0].name = "level0"
        self.fake.world.assets[0].is_dependency = False
        self.fake.extra_envs["data.unity3d"] = self.fake.world
        archived, _, _ = ug.export_scene_once(self.dir, "level0", **opts)
        self.assertEqual(archived, loose)
        self.assertIn(os.path.join(self.dir, "data.unity3d"), self.fake.loaded)

if __name__ == '__main__':
    unittest.main()
