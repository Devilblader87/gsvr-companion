import os
import tempfile
import unittest
from unittest import mock

import unitygame as U
from unitycache import cached_scan


class ProcessCache(unittest.TestCase):
    def test_inventory_shared_between_levels_and_invalidated(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as root:
            path = os.path.join(root, 'level0')
            with open(path, 'wb') as f:
                f.write(b'first')
            calls = []
            def scan(data_dir, allow_il2cpp=False, material_families=False):
                calls.append(data_dir)
                return {'scenes': [{'file': 'level0'}, {'file': 'level1'}]}
            # Use the production decorator and export's inventory entry point.
            with mock.patch.object(U, 'inventory', cached_scan(scan)):
                first = U.inventory(root)
                first['scenes'].clear()
                self.assertEqual(len(U.inventory(root)['scenes']), 2)
                self.assertEqual(len(calls), 1)
                with open(path, 'ab') as f:
                    f.write(b'changed')
                U.inventory(root)
                self.assertEqual(len(calls), 2)
        self.assertTrue(hasattr(U.inventory, 'cache_clear'))

    def test_parsed_typetrees_reused_across_build_generators(self):
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as root:
            path = os.path.join(root, 'Game.dll')
            with open(path, 'wb') as f:
                f.write(b'assembly')
            with mock.patch.object(U, '_load_dll_folder', return_value={}), \
                    mock.patch.object(U._TypeTreeGen, '_nodes_from', return_value=[{'name': 'field'}]) as parse:
                def generator():
                    g = U._TypeTreeGen(object(), unity_version='2022.3')
                    g.load_dll_folder(root)
                    return g
                nodes = generator().get_nodes_up('Game', 'Player')
                nodes[0]['name'] = 'mutated'
                self.assertEqual(generator().get_nodes_up('Game', 'Player'), [{'name': 'field'}])
                self.assertEqual(parse.call_count, 1)
                with open(path, 'ab') as f:
                    f.write(b'changed')
                generator().get_nodes_up('Game', 'Player')
                self.assertEqual(parse.call_count, 2)
