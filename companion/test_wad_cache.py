"""Offline palette-change regression through Converter.build and GSV3."""
import contextlib
import io
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("companion", "tools")]
import builder
import pack
from bsp30 import Bsp
from test_pack_sven import wad_bytes


class WadCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mod = self.root / "valve"
        self.mod.mkdir()
        self.bsp = self.mod / "probe.bsp"
        entities = b'{"wad" "probe.wad"}\0'
        textures = struct.pack("<ii16s6I", 1, 8, b"tile", 16, 16, 0, 0, 0, 0)
        self.bsp.write_bytes(struct.pack("<7i", 30, 124, len(entities), 0, 0,
                                         124 + len(entities), len(textures)) + bytes(96) + entities + textures)
        self.wad = self.mod / "probe.wad"
        self.raw = bytearray(wad_bytes(["tile"]))
        self.paint("ff0000")
        self.converter = builder.Converter(str(ROOT / "tools/pack.py"),
                                           template="{out} --game-root {game_root} --mod {mod}")
        self.converter.zfix = None
        self.cache = self.root / "cache"

    def paint(self, rgb):
        offset = 12 + 40 + 256 + 64 + 16 + 4 + 2
        self.raw[offset:offset+3] = bytes.fromhex(rgb)
        self.wad.write_bytes(self.raw)

    def convert(self, argv, *args, **kwargs):
        textures, _ = pack.load_textures(Bsp(self.bsp), [0], str(self.root), "valve", print)
        mesh = pack.synthetic(n=8)
        mesh["atlas"] = pack.build_atlas(textures, 64, print)[:3]
        pack.write_v3(argv[0], mesh)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def build(self):
        with patch.object(builder.buildprog, "run", self.convert), patch.object(
                builder.cacheguard, "ENCRYPT", False), contextlib.redirect_stdout(io.StringIO()):
            return self.converter.build(str(self.cache), "valve", "probe", str(self.bsp),
                                        str(self.root), str(self.mod))

    def test_change_with_same_timestamp(self):
        first = self.build()
        path = Path(first["path"])
        red = path.read_bytes()
        self.assertIn(bytes.fromhex("ff0000ff") * 16, red)
        self.assertTrue(self.build()["cached"])
        stamp = self.wad.stat()
        self.paint("00ff00")
        os.utime(self.wad, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        second = self.build()
        self.assertFalse(second["cached"])
        self.assertEqual(first["key"], second["key"])
        self.assertIn(bytes.fromhex("00ff00ff") * 16, path.read_bytes())
        self.assertNotEqual(red, path.read_bytes())
        self.assertTrue(self.build()["cached"])

    def test_legacy(self):
        path = Path(self.build()["path"])
        path.with_suffix(".deps.json").unlink()
        self.paint("00ff00")
        self.assertTrue(self.build()["cached"])

    def test_missing_and_fallback(self):
        self.build()
        self.wad.unlink()
        self.assertFalse(self.build()["cached"])
        self.assertTrue(self.build()["cached"])
        (self.mod / "other.wad").write_bytes(self.raw)
        self.assertFalse(self.build()["cached"])

    def test_prune_and_migration(self):
        self.converter.version = "s-aaaaaaaaaaaa"  # legacy prune_cache pattern
        path = Path(self.build()["path"])
        deps = path.with_suffix(".deps.json")
        raw = deps.read_bytes()
        with patch.object(builder.cacheguard, "ENCRYPT", True), patch.object(
                builder.cacheguard, "protect") as protect:
            builder.cacheguard.migrate_directory(self.cache)
            protect.assert_called_once_with(str(path))
        self.assertEqual(raw, deps.read_bytes())
        builder.prune_cache(self.cache, ["v-000000000000"])
        self.assertFalse(path.exists() or deps.exists())
