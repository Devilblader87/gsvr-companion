"""tools/check_mesh_export.py: synthetic psk written here (no game data); every defect class the checker claims to find is injected into a copy of a good converted mesh."""
import copy, os, struct, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
import check_mesh_export as cx   # noqa: E402


def chunk(name, size, items):
    return name.encode().ljust(20, b"\0") + struct.pack("<iii", 0, size, len(items)) + b"".join(items)


# a tetrahedron-ish mesh: 4 points, 2 triangles in material slot 0 and 2 in slot 3 (slot 1 / 2 unused -> sections must be [2, 2])
PTS = [(0, 0, 0), (50, 0, 0), (0, 50, 0), (0, 0, 50), (50, 50, 50)]
TRI = [(0, 1, 2, 0), (0, 2, 3, 0), (1, 3, 2, 3), (1, 4, 3, 3)]
UV = {0: (0.0, 0.0), 1: (1.0, 0.0), 2: (0.0, 0.5), 3: (0.25, 0.75), 4: (0.9, 0.1)}


def make_psk(path, mirror=False):
    b = chunk("ACTRHEAD", 0, [])
    b += chunk("PNTS0000", 12, [struct.pack("<3f", p[0], -p[1] if mirror else p[1], p[2]) for p in PTS])
    b += chunk("VTXW0000", 16, [struct.pack("<HHffBBH", i, 0, UV[i][0], UV[i][1], 0, 0, 0) for i in range(5)])
    b += chunk("FACE0000", 12, [struct.pack("<3HBBI", a, b_, c, m, 0, 1) for a, b_, c, m in TRI])
    b += chunk("MATT0000", 88, [b"m".ljust(88, b"\0")] * 4)
    open(path, "wb").write(b)


def good_mesh(scale=0.02):
    v = [(p[1] * scale, p[2] * scale, p[0] * scale) for p in PTS]       # ue2unity
    subs = [[], []]
    for a, b, c, m in TRI:
        subs[0 if m == 0 else 1] += [a, b, c]
    return dict(v=v, uv=[UV[i] for i in range(5)], subs=subs)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "m.psk")
        make_psk(self.p)
        self.ref = cx.ref_to_mesh(cx.read_psk(self.p))

    def test_good(self):
        self.assertEqual(cx.compare(self.ref, good_mesh()), [])

    def test_mirrored_reference_with_flag(self):
        make_psk(self.p, mirror=True)
        ref = cx.ref_to_mesh(cx.read_psk(self.p), mirror_y=True)
        self.assertEqual(cx.compare(ref, good_mesh()), [])

    def test_winding(self):
        m = good_mesh()
        m["subs"] = [[s[k + i] for k in range(0, len(s), 3) for i in (0, 2, 1)] for s in m["subs"]]
        self.assertTrue(any("winding reversed" in p for p in cx.compare(self.ref, m)))

    def test_uv_flip(self):
        m = good_mesh(); m["uv"] = [(u, 1.0 - v) for u, v in m["uv"]]
        self.assertTrue(any("UV V flipped" in p for p in cx.compare(self.ref, m)))

    def test_dropped_section(self):
        m = good_mesh(); m["subs"] = m["subs"][:1]
        probs = cx.compare(self.ref, m)
        self.assertTrue(any("dropped" in p for p in probs), probs)

    def test_swapped_sections(self):
        m = good_mesh(); m["subs"] = [m["subs"][1], m["subs"][0]]
        self.assertTrue(any("section" in p or "match" in p for p in cx.compare(self.ref, m)))

    def test_scale(self):
        probs = cx.compare(self.ref, good_mesh(0.04))
        self.assertTrue(any("bounding box" in p for p in probs), probs)
        self.assertTrue(any("scale" in p for p in cx.compare(self.ref, good_mesh(0.2), loose=True)))

    def test_axis_swap(self):
        m = good_mesh(); m["v"] = [(z, y, x) for x, y, z in m["v"]]
        self.assertTrue(cx.compare(self.ref, m))

    def test_degenerate(self):
        m = good_mesh(); m["subs"][0] += [0, 0, 1]
        self.assertTrue(any("degenerate" in p for p in cx.compare(self.ref, m)))

    def test_cli(self):
        import json
        j = os.path.join(self.d, "m.json"); json.dump(good_mesh(), open(j, "w"))
        self.assertEqual(cx.main([self.p, j]), 0)


if __name__ == "__main__":
    unittest.main()
