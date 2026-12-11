"""UT2004 weapon models against the owner's own install: golden counts per weapon (first-person w1 idle pose, attachment w3, pickup) + attachment mesh vs the UE Viewer psk through
tools/check_mesh_export.py (counts, bounds, winding, UV, sections). Skipped without the install (no game data in git).
  GSVR_UT2004_SMOKE=<UT2004 root> UMODEL=<umodel binary> [UT2_RULES=<dm rules json>] python3 -m unittest companion.test_ut2004_weapon_models"""
import glob, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "tools")]
ROOT = os.environ.get("GSVR_UT2004_SMOKE", "")
UMODEL = os.environ.get("UMODEL", "")
RULES = os.environ.get("UT2_RULES", os.environ.get("UT2004_RULES", ""))

# (triangles, triangles per section) measured 2026-12-08 on the retail 3369 / OldUnreal 3374 files; the umodel psk of the same mesh has exactly these counts (nothing dropped)
GOLD = {"AssaultRifle": {"w1": (573, [573]), "w3": (581, [581]), "pk": (581, [581])}, "BioRifle": {"w1": (1044, [1006, 28, 10]), "w3": (789, [789]), "pk": (480, [473, 7])},
        "FlakCannon": {"w1": (879, [855, 2, 22]), "w3": (577, [577]), "pk": (387, [387])}, "LinkGun": {"w1": (1184, [1044, 70, 70]), "w3": (492, [492]), "pk": (492, [492])},
        "Minigun": {"w1": (1190, [1190]), "w3": (414, [414]), "pk": (406, [406])}, "RocketLauncher": {"w1": (1060, [1060]), "w3": (390, [390]), "pk": (390, [390])},
        "ShieldGun": {"w1": (1478, [1478]), "w3": (824, [824]), "pk": (489, [489])}, "ShockRifle": {"w1": (1084, [1070, 14]), "w3": (693, [683, 10]), "pk": (693, [683, 10])},
        "SniperRifle": {"w1": (1096, [1080, 14, 2]), "w3": (757, [757]), "pk": (491, [491])}}


@unittest.skipUnless(ROOT and UMODEL and RULES and os.path.isfile(RULES), "needs GSVR_UT2004_SMOKE, UMODEL, UT2_RULES")
class WeaponModels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ut2004_pack as up, ut2004_models as um
        um.VAT_ON = False                                  # pose meshes: plain static meshes, comparable with the psk
        mp = up.map_file(ROOT, "DM-Gael")
        cls.inst = up.Install(ROOT); pkg = cls.inst.add(up.Pkg(mp))
        cls.work = tempfile.mkdtemp()
        cv = up.Converter(cls.inst, pkg, up.Cache(cls.work, lambda *a: None), UMODEL, os.path.dirname(mp), tex_cap=512, log=lambda *a: None)
        cv.rules = json.load(open(RULES))
        cls.ml = um.ModelLib(cv, ROOT, UMODEL, lambda *a: None); cls.cv = cv
        cls.vis = cv.rules["visual"]["weapons"]
        for w, v in cls.vis.items():
            cls.ml.weapon(w, v)

    def mesh(self, prefab):
        pb = self.cv.pb
        for p in pb.prefabs:
            if pb.names[p["name"]] == prefab:
                return [pb.meshes[n[0]] for n in pb.pnodes[p["first"]:p["first"] + p["count"]] if n[0] >= 0]
        return []

    def test_golden_counts(self):
        for w, g in GOLD.items():
            for kind, pre in (("w1", "ut2/w1/"), ("w3", "ut2/w3/"), ("pk", "ut2/pk/")):
                ms = self.mesh(pre + w)
                self.assertTrue(ms, "%s %s missing" % (w, kind))
                m = ms[0]
                self.assertEqual((sum(len(s) for s in m["subs"]) // 3, [len(s) // 3 for s in m["subs"]]), (g[kind][0], g[kind][1]), "%s %s" % (w, kind))
                self.assertEqual(len(m["v"]), len(m["uv"])); self.assertTrue(all(0 <= i < len(m["v"]) for s in m["subs"] for i in s))

    def test_attachment_vs_umodel(self):
        import check_mesh_export as cx
        for w, v in self.vis.items():
            mp = v["attach"]["Mesh"]
            psk, anim, texs, msc = self.ml.skel_mesh(mp)
            f = glob.glob(os.path.join(self.cv.mesh_export_dir(), "**", "SkeletalMesh", mp.split(".")[1] + ".psk"), recursive=True)[0]
            ds = float(v["attach"].get("DrawScale", 1.0)) * msc
            ref = cx.ref_to_mesh(cx.read_psk(f), scale=0.02 * ds, mirror_y=True)
            self.assertEqual(cx.compare(ref, self.mesh("ut2/w3/" + w)[0]), [], w)

    def test_viewmodel_vs_umodel_loose(self):
        import check_mesh_export as cx
        for w, v in self.vis.items():
            mp = v["weapon"]["Mesh"]
            psk, anim, texs, msc = self.ml.skel_mesh(mp)
            f = glob.glob(os.path.join(self.cv.mesh_export_dir(), "**", "SkeletalMesh", mp.split(".")[1] + ".psk"), recursive=True)[0]
            ds = float(v["weapon"].get("DrawScale", 1.0)) * msc
            ref = cx.ref_to_mesh(cx.read_psk(f), scale=0.02 * ds, mirror_y=True)
            probs = [p for p in cx.compare(ref, self.mesh("ut2/w1/" + w)[0], loose=True)]
            self.assertEqual(probs, [], w)


@unittest.skipUnless(ROOT and UMODEL and RULES and os.path.isfile(RULES), "needs GSVR_UT2004_SMOKE, UMODEL, UT2_RULES")
class VatMaterialsPrivate(unittest.TestCase):
    def test_vat_material_records_are_private(self):
        """a VAT asset's material records must not be used by any other prefab node / node (the loader swaps the VAT shader into them)"""
        import ut2004_pack as up, ut2004_models as um
        um.VAT_ON, um.VAT_WEAPONS = True, True
        mp = up.map_file(ROOT, "DM-Gael"); inst = up.Install(ROOT); pkg = inst.add(up.Pkg(mp))
        cv = up.Converter(inst, pkg, up.Cache(tempfile.mkdtemp(), lambda *a: None), UMODEL, os.path.dirname(mp), tex_cap=512, log=lambda *a: None)
        cv.rules = json.load(open(RULES)); ml = um.ModelLib(cv, ROOT, UMODEL, lambda *a: None)
        for w, v in cv.rules["visual"]["weapons"].items():
            ml.weapon(w, v)
        pb = cv.pb
        self.assertTrue(pb.vats)
        owners = {}
        for ni, n in enumerate(pb.pnodes):
            for m in pb.pnmat[n[1]:n[1] + n[2]]:
                owners.setdefault(m, set()).add(ni)
        for a in pb.vats:
            for m in range(a["material"], a["material"] + a["material_count"]):
                self.assertEqual(len(owners.get(m, ())), 1, "VAT material %d of %s shared by prefab nodes %s" % (m, pb.names[a["name"]] if isinstance(a["name"], int) else a["name"], owners.get(m)))


if __name__ == "__main__":
    unittest.main()
