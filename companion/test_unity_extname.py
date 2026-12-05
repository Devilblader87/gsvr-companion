"""_ext_name resolves file_id through the externals of the file the pointer lives in (builtin Cube / Sphere meshes of prefabs).
Run: cd companion && python3 -m unittest test_unity_extname"""
import os, sys, types, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unitygame as ug  # noqa: E402


def af(*names):
    return types.SimpleNamespace(externals=[types.SimpleNamespace(path=n) for n in names])


class T(unittest.TestCase):
    def test_uses_the_pointer_own_file(self):
        scene = af("globalgamemanagers.assets", "sharedassets3.assets", "sharedassets0.assets")           # file_id 3 = sharedassets0 here
        prefab_file = af("globalgamemanagers.assets", "Resources/unity_builtin_extra", "Library/unity default resources")   # file_id 3 = default resources there
        env = types.SimpleNamespace(assets=[scene])
        ptr = types.SimpleNamespace(file_id=3, path_id=10202, assetsfile=prefab_file)
        self.assertIn("default resources", ug._ext_name(env, ptr))
        self.assertEqual(ug._ext_name(env, types.SimpleNamespace(file_id=3, path_id=1)), "sharedassets0.assets")   # no own file: the scene (old behaviour)
        self.assertEqual(ug._ext_name(env, types.SimpleNamespace(file_id=0, path_id=1)), "")
        self.assertEqual(ug._ext_name(env, types.SimpleNamespace(file_id=99, path_id=1)), "")


if __name__ == "__main__":
    unittest.main()
