"""ROSE w46 CONTENT: the companion-owned rose_aidrop.py (AIP action 18 "drop random item" keeps its five item numbers in the AIPS record), on synthetic bytes (no game files,
made-up item numbers). docs/design/rose_w46_content.md

  cd companion && python3 -I test_rose_w46_aidrop.py
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rose_conv  # noqa: E402,F401  (puts the converter folder on sys.path, installs the wrappers)
import rose_aidrop as D  # noqa: E402
import rose_aips as A  # noqa: E402


def act18(items):
    """AIP action 18 payload: five u16 + 2 padding bytes (uninitialised 0xcd in the files)"""
    return struct.pack('<5H', *items) + b'\xcd\xcd'


def aip_file(acts):
    """a one-trigger, one-event AIP file (rose_ai.parse layout: count, idle, chance, title; trigger name, events; event name, conditions, actions)"""
    import rose_ai
    body = struct.pack('<3I', 1, 2, 50) + struct.pack('<I', 0)
    body += b'trig'.ljust(32, b'\0') + struct.pack('<I', 1)
    body += b'ev'.ljust(32, b'\0') + struct.pack('<I', 0) + struct.pack('<I', len(acts))
    for op, pl in acts:
        body += struct.pack('<2I', 8 + len(pl), op | rose_ai.ACT_BASE) + pl
    return body


class AiDrop(unittest.TestCase):
    def test_record(self):
        r = A.norm_act(18, act18((10123, 0, 12045, 14999, 1001)))
        self.assertEqual(r[0], 18)
        self.assertEqual(D.unpack(r), (10123, 0, 12045, 14999, 1001))
        self.assertTrue(all(-2 ** 31 <= v < 2 ** 31 for v in r[4:]))

    def test_not_items(self):
        self.assertEqual(D.unpack(A.norm_act(18, act18((0, 0x8000, 0xFFFF, 7, 0)))), (0, 0, 0, 7, 0))          # > 0x7FFF is no item number (the runtime also refuses < 1000)
        self.assertEqual(D.unpack(A.norm_act(18, b'\x01')), (0, 0, 0, 0, 0))          # short payload

    def test_other_ops_unchanged(self):
        self.assertEqual(A.norm_act(10, struct.pack('<H', 703) + b'\xcd\xcd'), D._orig(10, struct.pack('<H', 703) + b'\xcd\xcd'))
        self.assertEqual(A.norm_act(2, b'\x07\xcd\xcd\xcd'), (2, 0, 0, 0, 7, 0, 0))
        self.assertEqual(D._orig(18, act18((10123, 1, 2, 3, 4))), (18, 0, 0, 0, 0, 0, 0))          # the vendored normaliser drops the list (why w46 exists)

    def test_program_and_section_roundtrip(self):
        prog = A.program(aip_file([(18, act18((10120, 10121, 0, 12003, 12004))), (2, b'\x08\xcd\xcd\xcd')]))
        acts = prog['triggers'][0][0][1]
        self.assertEqual(D.unpack(acts[0]), (10120, 10121, 0, 12003, 12004))
        npcs, progs = A.decode(A.encode([(5, 0)], [prog]))
        self.assertEqual(D.unpack(progs[0]['triggers'][0][0][1][0]), (10120, 10121, 0, 12003, 12004))
        self.assertEqual(progs[0]['triggers'][0][0][1][1][:5], (2, 0, 0, 0, 8))

    def test_installed_once(self):
        f = A.norm_act
        D.install()
        self.assertIs(A.norm_act, f)
        self.assertIsNot(A.norm_act, D._orig)


if __name__ == '__main__':
    unittest.main()
