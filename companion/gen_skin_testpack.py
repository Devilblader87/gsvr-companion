#!/usr/bin/env python3
"""Writes a small synthetic skinned test pack (no game data) for the Unity batchmode skin check (unity/Assets/GoldSrcVR/Editor/GsvrSkinCheck.cs).
Usage: python3 gen_skin_testpack.py <out.bytes>    3-bone rig in the UNSORTED order [knee, hip, foot] (parents after children), 4-vertex quad."""
import sys, unittest
import test_unitygame as t
import unitygame as ug

def main(out):
    case = t.TestSkinSection("test_skin_export_roundtrip")
    case.setUp()
    try:
        case.add_skin_rig(bone_order=(142, 141, 143))
        data, rep = ug.export_scene(case.dir, "level0")
    finally:
        case.doCleanups()
    s = ug.validate_pack(data)
    assert "SKIN" in s, "no SKIN section"
    open(out, "wb").write(data)
    print("wrote %s: %d bytes, skins=%d bones=%d" % (out, len(data), rep["skins_exported"], rep["skin_bones"]))

if __name__ == "__main__":
    main(sys.argv[1])
