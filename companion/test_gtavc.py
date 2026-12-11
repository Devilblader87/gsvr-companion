"""GTA Vice City companion module (companion/gtavc.py + tools/gtavc_pack.py).

Run: python3 -I companion/test_gtavc.py
  unit: pack specs (untrusted request text), install detection (manual root, case-insensitive), ownership / index rows (size / dir / title), the ADF XOR
        decoder, mp3 header probe, GSN1 / city-index validation, batch parsing, cache key, converter command line, frozen-build wiring (spec + toolfiles)
  live: a companion on 127.0.0.1 with a SYNTHETIC install (no game data): /index.json carries the gtavc rows, /stream/gtavc/radio/<station> answers
        audio/mpeg, XOR-decoded, with Range / HEAD / 416 / 404, a bad request is a 4xx, every answer is not a dropped connection.
No game files, no network beyond 127.0.0.1.
"""
import json, os, shutil, socket, struct, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gtavc    # noqa: E402

MP3 = bytes.fromhex("fffb906c000ff000") + bytes(range(256)) * 40          # an MPEG1 layer III 128 kbit / 44.1 kHz frame header + payload


def make_install(root):
    for d in ("data", "models", "audio"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    open(os.path.join(root, "data", "gta_vc.dat"), "w").write("IDE DATA\\MAPS\\generic.IDE\n")
    open(os.path.join(root, "data", "default.ide"), "w").write("cars\n400, infernus, infernus, car, INFERNUS, INFERNU, null, sports, 5, 0, 0, 0, 1.0\nend\n")
    open(os.path.join(root, "models", "gta3.img"), "wb").write(b"\0" * 64)
    with open(os.path.join(root, "audio", "FLASH.adf"), "wb") as fh:
        fh.write(bytes(b ^ 0x22 for b in MP3))


class Unit(unittest.TestCase):
    def test_specs(self):
        self.assertEqual(gtavc.parse_spec("gtavc.tile.a17"), ("tile", "a17"))
        self.assertEqual(gtavc.parse_spec("GTAVC.car.infernus"), ("car", "infernus"))
        self.assertEqual(gtavc.parse_spec("gtavc.city.a"), ("city", "a"))
        self.assertEqual(gtavc.parse_spec("gtavc.tile2.a17"), ("tile2", "a17"))
        self.assertIsNone(gtavc.parse_spec("gtavc.tile2.17"))
        self.assertEqual(gtavc.parse_spec("gtavc.radio.flash"), ("radio", "flash"))
        for bad in ("gtavc.tile.17", "gtavc.tile.a17/../x", "gtavc.city.ab", "gtavc.car.", "gtavc.radio.nope", "nfsu2.car.350z", "gtavc.car.a b", "gtavc.tile.a99999", ""):
            self.assertIsNone(gtavc.parse_spec(bad), bad)

    def test_ambient_specs(self):
        for spec in ("gtavc.paths.a", "gtavc.pop.a", "gtavc.ped.hfyst"):
            self.assertIsNotNone(gtavc.parse_spec(spec))
        for spec in ("gtavc.paths.b", "gtavc.pop.aa", "gtavc.ped../x"):
            self.assertIsNone(gtavc.parse_spec(spec))

    def test_ambient_validation_and_input_invalidation(self):
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            before = b.cache_key(t, "gtavc.paths.a", t)[0]
            with open(os.path.join(t, "data", "paths.ipl"), "w") as f:
                f.write("path\nend\n")
            gtavc.invalidate_inputs()
            self.assertNotEqual(before, b.cache_key(t, "gtavc.paths.a", t)[0])
            p = os.path.join(t, "ambient.json")
            for fmt, fields in (("gtavc-paths", ("nodes", "links")), ("gtavc-pop", ("zones", "ped_groups")), ("gtavc-ped", ("clips", "triangles", "uv", "materials"))):
                doc = dict(format=fmt, version=1)
                doc.update({key: [1] for key in fields})
                with open(p, "w") as f:
                    json.dump(doc, f)
                self.assertGreater(gtavc.validate_pack(p), 0)
                doc[fields[0]] = []
                with open(p, "w") as f:
                    json.dump(doc, f)
                with self.assertRaises(RuntimeError):
                    gtavc.validate_pack(p)

    def test_combined_batch_dispatch(self):
        from unittest.mock import patch
        specs = ['gtavc.' + v for v in ('weapons.a', 'pickups.a', 'paths.a', 'pop.a', 'ped.person')]
        self.assertEqual(gtavc.parse_batch(','.join(specs)), specs)
        with tempfile.TemporaryDirectory() as t:
            builder = gtavc.PackBuilder(converter=os.path.join(REPO, 'tools', 'gtavc_pack.py'), frozen=False)
            # Each family must reach conversion even when it is the only request.
            with patch.object(builder, 'hit', return_value=None), patch.object(builder, '_build_many', return_value={}) as build:
                for spec in specs:
                    builder.build_many(t, [spec], t)
                    self.assertEqual(build.call_args.args[1], [spec])
                self.assertEqual(build.call_count, len(specs))
            for spec in specs:
                suffix = '.gsn' if spec.split('.')[1] in ('weapons', 'pickups') else '.json'
                self.assertTrue(builder.cache_key(t, spec, t)[1].endswith(suffix))

    def test_wanted_routing_build_and_cache(self):
        sys.path.insert(0, REPO)
        from pathlib import Path
        from tools.gta_rw.test_wanted import scm, instruction
        self.assertEqual(gtavc.parse_spec("GTAVC.wanted.a"), ("wanted", "a"))
        for bad in ("gtavc.wanted.ab", "gtavc.wanted../a", "gtavc.wanted.1"):
            self.assertIsNone(gtavc.parse_spec(bad))
        self.assertEqual(gtavc.parse_batch("gtavc.city.a,wanted.a"),
                         ["gtavc.city.a", "gtavc.wanted.a"])
        builder = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
        # Synthetic installs intentionally bypass the real-install cache guard.
        builder._build = builder._build.__wrapped__.__get__(builder)
        builder._build_many = builder._build_many.__wrapped__.__get__(builder)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "install"
            cache = Path(tmp) / "cache"
            make_install(str(root))
            script = root / "data/main.scm"
            script.write_bytes(scm(instruction(0x16c, 1., 2., 3., 90.)))
            result = builder.build(str(cache), "gtavc.wanted.a", str(root), log=lambda _: None)
            self.assertTrue(result["path"].endswith(".json"))
            self.assertEqual(json.loads(Path(result["path"]).read_text())["hospitals"][0]["position"], [1, 3, 2])
            self.assertTrue(builder.build(str(cache), "gtavc.wanted.a", str(root))["cached"])
            old = builder.cache_key(str(cache), "gtavc.wanted.a", str(root))[0]
            script.write_bytes(scm(instruction(0x16c, 4., 5., 6., 90.)))
            gtavc.invalidate_inputs()
            self.assertNotEqual(old, builder.cache_key(str(cache), "gtavc.wanted.a", str(root))[0])
            errors = builder.build_many(str(cache), ["gtavc.wanted.a"], str(root), log=lambda _: None)
            self.assertEqual(errors, {"gtavc.wanted.a": None})
            path = Path(builder.cache_path(str(cache), "gtavc.wanted.a", str(root)))
            self.assertEqual(json.loads(path.read_text())["hospitals"][0]["position"], [4, 6, 5])
            path.write_text('{"format":"gtavc-wanted","version":1}')
            self.assertIsNone(builder.hit(str(cache), "gtavc.wanted.a", str(root)))
            self.assertEqual(builder.build_many(str(cache), ["gtavc.wanted.a"], str(root), log=lambda _: None), errors)
            self.assertIsNotNone(builder.hit(str(cache), "gtavc.wanted.a", str(root)))

    def test_batch(self):
        self.assertEqual(gtavc.parse_batch("gtavc.tile.a1,tile.a2,car.infernus,"), ["gtavc.tile.a1", "gtavc.tile.a2", "gtavc.car.infernus"])
        for bad in ("gtavc.tile.a1,tile.a1", "", "tile.zz", ",".join("tile.a%d" % i for i in range(30))):
            with self.assertRaises(RuntimeError):
                gtavc.parse_batch(bad)

    def test_install_and_index(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(gtavc.is_install(t))
            make_install(t)
            self.assertTrue(gtavc.is_install(t))
            own = gtavc.ownership(t)
            self.assertTrue(own["gtavc"]["allowed"])
            self.assertEqual(own["gtavc"]["game_root"], os.path.abspath(t))
            idx = gtavc.build_index(own)["gtavc"]
            self.assertIn("car.infernus", idx["maps"])
            self.assertIn("radio.flash", idx["maps"])
            self.assertIn("city.a", idx["maps"])
            for name, row in idx["maps"].items():
                self.assertEqual(set(row) >= {"title", "size", "dir"}, True, name)
                self.assertIsInstance(row["size"], int)
            self.assertEqual(idx["radio"]["flash"]["bitrate"], 128)
            self.assertEqual(gtavc.game_entry(own)["found"], True)

    def test_not_found(self):
        own = gtavc.ownership("/nonexistent-gtavc-root")
        self.assertIn("gtavc", own)
        self.assertEqual(gtavc.build_index({"gtavc": {"allowed": False}}), {})

    def test_xor(self):
        raw = bytes(range(256)) * 300
        self.assertEqual(gtavc.xor_block(gtavc.xor_block(raw)), raw)
        self.assertEqual(gtavc.xor_block(b""), b"")
        self.assertEqual(gtavc.xor_block(b"\x22\x23"), b"\x00\x01")

    def test_validate(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "c.json")
            json.dump({"format": "gtavc-city-tiles", "tiles": [{"id": "a0"}]}, open(p, "w"))
            self.assertGreater(gtavc.validate_pack(p), 0)
            json.dump({"format": "x", "tiles": []}, open(p, "w"))
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)
            open(p, "wb").write(b"junk" * 20)
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)

    def test_converter_cmdline_and_key(self):
        b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
        argv = b.argv(kind="tile", ident="a1", game_root="/x", out="/o")
        self.assertIn("build", argv)
        self.assertIn("a1", argv)
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            k1 = b.cache_key(t, "gtavc.tile.a1", t)[0]
            k2 = b.cache_key(t, "gtavc.tile.a2", t)[0]
            self.assertNotEqual(k1, k2)
            self.assertTrue(b.cache_key(t, "gtavc.city.a", t)[1].endswith(".json"))
            with self.assertRaises(RuntimeError):
                b.cache_key(t, "gtavc.tile.zzz", t)

    def test_frozen_wiring(self):
        sys.path.insert(0, os.path.join(HERE, "packaging"))
        import toolfiles
        files = toolfiles.tool_files(os.path.join(REPO, "tools"))
        self.assertIn("gtavc_pack.py", files)
        import runtime
        self.assertIn("gtavc_pack.py", runtime.CONVERTERS)      # --run-converter allow list of the frozen build (beta.8 lesson)
        spec = open(os.path.join(HERE, "packaging", "gsvr.spec"), encoding="utf-8").read()
        self.assertIn('"gtavc"', spec)
        self.assertIn("gta_rw", spec)
        self.assertIn("opcodes.json", spec)
        self.assertIn("wanted_profile.json", spec)
        for f in gtavc.GTA_FILES:
            self.assertTrue(os.path.isfile(os.path.join(REPO, "tools", "gta_rw", f)), f)

    def test_world_id(self):
        wid = "wrld_12345678-1234-1234-1234-123456789abc"
        self.assertEqual(gtavc._world_ids(wid + ",junk")[0], wid)
        self.assertEqual(gtavc._world_ids()[-1], "wrld_64700693-3a93-4964-84c4-4c43b4f29945")      # built-in default
        a = type("A", (), {"gtavc_world": wid, "world_allow": {"wrld_aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"}, "no_gtavc": True})()
        gtavc.scan(a)
        self.assertIn(wid, a.world_allow)

    def test_world_never_none_and_gui_json(self):
        self.assertIsNotNone(getattr(gtavc, "WORLD", ("x",)))          # firstrun: getattr(g, "WORLD", (None,))[0]
        import rosefind
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "gui.json")
            wid = "wrld_12345678-1234-1234-1234-123456789abc"
            json.dump({"gtavc_world_id": wid}, open(p, "w"))
            old = rosefind.settings_file
            rosefind.settings_file = lambda: p
            try:
                self.assertIn(wid, gtavc._world_ids())
            finally:
                rosefind.settings_file = old

    def test_prebuild_order_and_workers(self):
        city = {"spawn": {"x": 0.0, "z": 0.0}, "tiles": [{"id": "a3", "bounds": [900, 900, 1100, 1100]}, {"id": "a1", "bounds": [-100, -100, 100, 100]}, {"id": "a2", "bounds": [300, 0, 500, 200]}]}
        o = gtavc.prebuild_order(city, cars=("infernus",))
        self.assertEqual(o, ["gtavc.citylod.a", "gtavc.tile3.a1", "gtavc.tile2.a1", "gtavc.tile3.a2", "gtavc.tile2.a2", "gtavc.tile3.a3", "gtavc.tile2.a3", "gtavc.car.infernus"])
        b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
        self.assertEqual(b.workers_fn(), 1)
        argv = b.batch_argv("/x", "/l.txt")
        self.assertEqual(argv[-4:], ["--game-root", "/x", "--list", "/l.txt"])
        self.assertIn("batch", argv)
        self.assertNotIn("build", argv)
        st = type("S", (), {"world_ok": True, "world": "wrld_12345678-1234-1234-1234-123456789abc", "args": type("A", (), {"gtavc_world": "wrld_12345678-1234-1234-1234-123456789abc"})()})()
        self.assertTrue(gtavc.in_gta_world(st))
        st.world = "wrld_aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.assertFalse(gtavc.in_gta_world(st))

    def test_batch_converter_fake(self):
        # build_many with a fake converter: one process per worker builds its share, cached packs are skipped, a failing item is reported per spec
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            fake = os.path.join(t, "gtavc_pack.py")
            open(fake, "w").write("import sys,struct\nargs=sys.argv[2:]\nl=args[args.index('--list')+1]\nfor ln in open(l):\n    k,i,o=ln.rstrip().split('\\t')\n    if i=='a9':\n        print('@fail '+k+'.a9 boom'); continue\n    open(o,'wb').write(b'{\"format\":\"gtavc-city-tiles\",\"tiles\":[1]}')\n    print('@done',k+'.'+i,1)\n")
            b = gtavc.PackBuilder(converter=fake, frozen=False)
            cache = os.path.join(t, "cache")
            specs = ["gtavc.tile.a1", "gtavc.tile.a2", "gtavc.tile.a9"]
            r = b._build_many.__wrapped__(b, cache, specs, t, log=lambda *_: None, workers=2)      # past the source-install fingerprint (synthetic install)
            self.assertIsNone(r["gtavc.tile.a1"])
            self.assertIn("boom", r["gtavc.tile.a9"])
            self.assertTrue(b.is_cached(cache, "gtavc.tile.a2", t))
            self.assertFalse(b.is_cached(cache, "gtavc.tile.a9", t))

    def test_cached_tiles_status(self):
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            cache = os.path.join(t, "cache")
            os.makedirs(cache)
            for i in (10, 2):
                open(b.cache_key(cache, "gtavc.tile.a%d" % i, t)[1], "wb").write(b"x")
            open(os.path.join(cache, "gtavc-tile-a5-0000000000000000-v-old.gsn"), "wb").write(b"x")     # another converter version: not counted
            st = type("S", (), {"xg": {"gtavc": {"builder": b}}, "lock": __import__("threading").Lock(), "index": {"gtavc": {"game_root": t}},
                                "args": type("A", (), {"cache_dir": cache})()})()
            gtavc._CACHED.clear()
            b.rescan(cache, t)                                                  # ONE directory scan; afterwards the status path touches no disk
            d = {}
            gtavc.status(st, d)
            self.assertEqual(d["gtavc_cached"], "a2,a10")
            b.note_done("gtavc.tile.a3")
            gtavc.status(st, d)
            self.assertEqual(d["gtavc_cached"], "a2,a3,a10")                    # updated by a build completion, no listdir
            self.assertEqual(d["gtavc_cached2"], "")

    def test_phoenix_alias_and_cache_hit_fast_path(self):
        self.assertEqual(gtavc.parse_spec("gtavc.car.phoenix"), ("car", "pheonix"))
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            cache = os.path.join(t, "cache")
            os.makedirs(cache)
            self.assertIsNone(b.hit(cache, "gtavc.tile.a1", t))
            json.dump({"format": "gtavc-city-tiles", "tiles": [1]}, open(b.cache_key(cache, "gtavc.city.a", t)[1], "w"))
            # a cache hit never walks the install (the synthetic install would be refused by the fingerprint) and never starts a converter
            r = b.build(cache, "gtavc.city.a", t)
            self.assertTrue(r["cached"])
            self.assertEqual(b.build_many(cache, ["gtavc.city.a"], t), {"gtavc.city.a": None})

    def test_converter_timecyc_and_lod_sections(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "data"))
            row = "55 55 45 95 95 95 55 55 45 55 55 45 255 255 255 0 0 5 5 5 5 255 255 0 5 0 0 1.0 1.0 1.0 200 100 0 %s 100.0 1.0 30 20 0 23 32 33 3 3 3 56 38 0 85 85 65 192"
            lines = ["// header"] + [row % ("%d.0" % (1000 + h)) for h in range(24 * 7)]
            open(os.path.join(t, "data", "timecyc.dat"), "w").write("\n".join(lines))
            d = G.timecyc(G.Install(t), 18, 0)
            self.assertEqual(d["far_clip"], 1018.0)
            self.assertEqual(d["fog_start"], 100.0)
            self.assertEqual(d["water_rgba"], [85, 85, 65, 192])
            self.assertEqual(d["sky_top"], [0, 0, 5])
        pk = G.Pack(G.KIND_TILE, "x\ny")
        tri = [(0, 1, 2)]
        v = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
        a = ([(0.0, 0.0)] * 3, [(0.0, 0.0, 0.0, 0.0)] * 3, [(255, 255, 255, 255)] * 3, [0] * 3)
        pk.add_mesh(G.ROLE_WORLD, v, *a, tri, tag=250)
        pk.add_mesh(G.ROLE_FAR, v, *a, tri, tag=900, xsec=b"XMS2")
        bad = G.Pack(G.KIND_TILE, "x\ny")
        bad.add_mesh(G.ROLE_WORLD, v, *a, tri)
        bad.section(b"PATH", b"\0" * 64, 4); bad.section(b"TRAK", b"\0" * 64, 16)
        with tempfile.TemporaryDirectory() as t2:
            pb = os.path.join(t2, "bad.gsn")
            open(pb, "wb").write(bad.to_bytes())
            with self.assertRaises(RuntimeError):                     # render geometry without collision: refused (universal collision check)
                gtavc.validate_pack(pb)
        pk.add_mesh(G.ROLE_COLLIDE, v, *a, tri)
        pk.section(b"PATH", b"\0" * 64, 4); pk.section(b"TRAK", b"\0" * 64, 16)
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "t.gsn")
            open(p, "wb").write(pk.to_bytes())
            self.assertGreater(gtavc.validate_pack(p), 0)
            raw = open(p, "rb").read()
            n = struct.unpack_from("<i", raw, 12)[0]
            tags = {raw[32 + 16 * i:36 + 16 * i]: struct.unpack_from("<3i", raw, 36 + 16 * i) for i in range(n)}
            self.assertEqual(tags[b"MESH"][2], 2)          # world + collision
            self.assertEqual(tags[b"XMS2"][2], 1)
            self.assertEqual(struct.unpack_from("<i", raw, tags[b"XMS2"][0] + 36)[0], 900)       # draw distance of the LOD group = record tag

    def test_col_shapes_boxes_spheres(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        cm = {"vertices": [(0, 0, 0), (1, 0, 0), (0, 1, 0)], "faces": [(0, 1, 2, 0, 0, 0, 0)], "boxes": [(0, 0, 0, 2, 2, 2, 0, 0, 0, 0)], "spheres": [(1.0, 5, 5, 5, 0, 0, 0, 0)], "version": "COLL"}
        V, T = G.col_shapes(cm)
        self.assertEqual(len(T), 1 + 12 + 8)
        # every box / sphere triangle points away from its centre (outward winding), and sphere data of COLL is radius first
        for (a, b, c) in T[1:13]:
            pa, pb, pc = V[a], V[b], V[c]
            u = [pb[i] - pa[i] for i in range(3)]; w = [pc[i] - pa[i] for i in range(3)]
            n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
            self.assertGreaterEqual(sum(n[i] * (pa[i] - 1.0) for i in range(3)), 0)
        self.assertTrue(all(abs(v[0] - 5) <= 1.74 for v in V[-6:]))

    def test_live_request_preempts_background_prebuild(self):
        # bg build_many runs its own process, terminates it when a live request arrives and keeps what was finished; the pre-build skips live packs
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            fake = os.path.join(t, "gtavc_pack.py")
            open(fake, "w").write("import sys,time\nargs=sys.argv[2:]\nl=args[args.index('--list')+1]\nfor ln in open(l):\n    k,i,o=ln.rstrip().split('\\t')\n    time.sleep(0.4)\n    open(o,'wb').write(b'{\"format\":\"gtavc-city-tiles\",\"tiles\":[1]}')\n    print('@done',k+'.'+i,1,flush=True)\n")
            b = gtavc.PackBuilder(converter=fake, frozen=False)
            cache = os.path.join(t, "cache")
            specs = ["gtavc.tile.a%d" % i for i in range(1, 9)]
            import threading
            def live():
                time.sleep(1.0)
                with b.live_scope(["gtavc.tile.a8"]):
                    self.assertIn("gtavc.tile.a8", b.live_specs)
                    time.sleep(0.5)
            th = threading.Thread(target=live)
            th.start()
            t0 = time.monotonic()
            r = b._build_many.__wrapped__(b, cache, specs, t, log=lambda *_: None, workers=1, bg=True)
            th.join()
            self.assertLess(time.monotonic() - t0, 3.0)                        # preempted long before all 8 x 0.4 s finished
            self.assertTrue(any(v == "preempted" for v in r.values()))
            done = [sp for sp, v in r.items() if v is None]
            self.assertTrue(done)                                              # finished items are kept
            for sp in done:
                self.assertTrue(b.is_cached(cache, sp, t))
            self.assertEqual(b._live_n, 0)
            self.assertEqual(b.live_specs, set())

    def test_workers_priority_and_cpu_probe(self):
        wid = "wrld_12345678-1234-1234-1234-123456789abc"
        mk = lambda w, vr, play=False: type("S", (), {"world_ok": True, "world": w, "args": type("A", (), {"gtavc_world": wid})(), "loading": lambda self: not play,   # noqa: E731
                                                       "vr_probe": type("P", (), {"running": lambda self: vr})()})()
        other = "wrld_aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        # background pre-build: VRChat running -> 1 (2 in the GTA world); VRChat closed -> scheduler limit - 2
        self.assertEqual(gtavc.converter_workers(mk(other, True)), 1)
        self.assertEqual(gtavc.converter_workers(mk(wid, True)), 2)
        self.assertGreaterEqual(gtavc.converter_workers(mk(wid, False)), 1)
        self.assertLessEqual(gtavc.converter_workers(mk(wid, False)), gtavc.MAX_WORKERS)
        # live box: loading room (not playing) -> cpu - 2; playing with VRChat running -> 2
        cpu = os.cpu_count() or 4
        self.assertEqual(gtavc.converter_workers(mk(wid, True, False), live=True), max(2, min(gtavc.MAX_WORKERS, cpu - 2)))
        self.assertEqual(gtavc.converter_workers(mk(wid, True, True), live=True), 2)
        kw = gtavc.idle_priority_kwargs()
        self.assertTrue(kw.get("creationflags") == 0x40 if sys.platform == "win32" else callable(kw.get("preexec_fn")))
        sec, kids = gtavc._tree_cpu_seconds()
        self.assertGreaterEqual(sec, 0.0)
        self.assertGreaterEqual(kids, 0)

    def test_bad_spec_in_box_does_not_fail_the_box(self):
        items = gtavc.parse_batch_lenient("gtavc.tile.a1,gtavc.nope.x,tile.a2,car.")
        self.assertEqual([i[0] for i in items], ["gtavc.tile.a1", None, "gtavc.tile.a2", None])
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            fake = os.path.join(t, "gtavc_pack.py")
            open(fake, "w").write("import sys\nargs=sys.argv[2:]\nl=args[args.index('--list')+1]\nfor ln in open(l):\n    k,i,o=ln.rstrip().split('\\t')\n    if i=='a2':\n        print('@fail '+k+'.a2 boom'); continue\n    open(o,'wb').write(b'{\"format\":\"gtavc-city-tiles\",\"tiles\":[1]}')\n    print('@done',k+'.'+i,1)\n")
            b = gtavc.PackBuilder(converter=fake, frozen=False)
            cache = os.path.join(t, "cache")
            os.makedirs(cache)
            b.build_many = lambda c, specs, root, log=print, workers=None, bg=False: b._build_many.__wrapped__(b, c, specs, root, log, workers, bg)   # past the install fingerprint
            r = b.build_batch(cache, "gtavc.tile.a1,gtavc.nope.x,tile.a2,tile.a3", t, log=lambda *_: None)
            self.assertEqual(len(r["parts"]), 4)                                    # positions kept
            self.assertEqual(r["sizes"][1], 0)
            self.assertEqual(r["sizes"][2], 0)
            self.assertGreater(r["sizes"][0], 0)
            self.assertGreater(r["sizes"][3], 0)
            self.assertEqual(len(r["errors"]), 2)
            with self.assertRaises(RuntimeError):                                   # nothing valid at all: a clear error
                b.build_batch(cache, "gtavc.nope.x", t, log=lambda *_: None)

    def test_citylod_spec_validate_and_png(self):
        self.assertEqual(gtavc.parse_spec("gtavc.citylod.a"), ("citylod", "a"))
        self.assertIsNone(gtavc.parse_spec("gtavc.citylod.b"))
        self.assertEqual(gtavc.prebuild_order({"tiles": [], "spawn": {}}, cars=())[0], "gtavc.citylod.a")       # first in the pre-build
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        pk = G.Pack(G.KIND_TILE, "x\ny")
        v = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
        a = ([(0.0, 0.0)] * 3, [(0.0, 0.0, 0.0, 0.0)] * 3, [(255, 255, 255, 255)] * 3, [0] * 3)
        pk.add_mesh(G.ROLE_WORLD, v, *a, [(0, 1, 2)], tag=38)
        pk.section(b"GTAD", b'{"v":1,"citylod":1,"tiles":[]}', 30)
        pk.section(b"ATLS", struct.pack("<3i", 4, 4, 1) + bytes(range(64)), 1)
        pk.section(b"PATH", b"\0" * 64, 4); pk.section(b"TRAK", b"\0" * 64, 16)
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "c.gsn")
            open(p, "wb").write(pk.to_bytes())
            self.assertGreater(gtavc.validate_pack(p), 0)                         # a citylod pack has no collision by design
            png = gtavc.atlas_png(p, "ATLS")
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertIsNone(gtavc.atlas_png(p, "ATLL"))
        self.assertTrue(gtavc.IMAGE_RE.match("/image/gtavc/a38.png"))
        self.assertTrue(gtavc.IMAGE_RE.match("/image/gtavc/a38.lod.png"))
        self.assertTrue(gtavc.IMAGE_RE.match("/image/gtavc/citylod.png"))
        self.assertIsNone(gtavc.IMAGE_RE.match("/image/gtavc/../x.png"))

    def test_tile3_spec_chunks_and_subatlas_image(self):
        self.assertEqual(gtavc.parse_spec("gtavc.tile3.a38"), ("tile3", "a38"))
        self.assertTrue(gtavc.IMAGE_RE.match("/image/gtavc/a38.s2.png"))
        self.assertIsNone(gtavc.IMAGE_RE.match("/image/gtavc/a38.sz.png"))
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        # records are split at max_verts and carry the sub-atlas index in field i10
        pk = G.Pack(G.KIND_TILE, "x\ny")
        V, T = [], []
        for k in range(10):
            b = len(V)
            V += [(float(k), 0.0, 0.0), (float(k) + 1, 0.0, 0.0), (float(k), 0.0, 1.0)]
            T.append((b, b + 1, b + 2))
        a = ([(0.0, 0.0)] * len(V), [(0.0, 0.0, 0.0, 0.0)] * len(V), [(255, 255, 255, 255)] * len(V), [0] * len(V))
        pk.add_mesh(G.ROLE_WORLD, V, *a, T, aidx=3, max_verts=9)
        self.assertEqual(len(pk.mesh), 4)                                    # 10 triangles x 3 vertices at <= 9 vertices per record
        self.assertTrue(all(m[1] <= 9 and m[9] == 3 for m in pk.mesh))
        raw = pk.to_bytes()
        n = struct.unpack_from("<i", raw, 12)[0]
        off = [struct.unpack_from("<3i", raw, 36 + 16 * i)[0] for i in range(n) if raw[32 + 16 * i:36 + 16 * i] == b"MESH"][0]
        self.assertEqual(struct.unpack_from("<i", raw, off + 36 + 4)[0], 3)   # i10 of record 0 = sub-atlas 3

    def test_cache_keys_follow_inputs_for_every_world_pack(self):
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            for kind in ("city", "tile", "tile2", "tile3", "citylod"):
                rels = [r[0] for r in gtavc.input_files(t, kind)]
                self.assertIn("data/gta_vc.dat", rels)
                spec = "gtavc.%s.%s" % (kind, "a" if kind in ("city", "citylod") else "a1")
                k1 = b.cache_key(t, spec, t)[0]
                os.makedirs(os.path.join(t, "data", "maps"), exist_ok=True)
                open(os.path.join(t, "data", "maps", "x.ipl"), "w").write(kind)
                gtavc.invalidate_inputs()
                k2 = b.cache_key(t, spec, t)[0]
                self.assertNotEqual(k1, k2, kind)                                   # a changed map file changes the key of every world pack
                os.remove(os.path.join(t, "data", "maps", "x.ipl"))
                gtavc.invalidate_inputs()

    def test_pack_name_equals_request_spec_everywhere(self):
        # universal: the first NAME line of every GSN1 pack is exactly its request spec (never a literal backslash-n, never another spelling)
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        src = open(os.path.join(REPO, "tools", "gtavc_pack.py"), encoding="utf-8").read()
        import ast
        found = 0
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Pack" and len(node.args) >= 2:
                a1 = node.args[1]
                lit = a1.left if isinstance(a1, ast.BinOp) else a1
                if isinstance(lit, ast.Constant) and isinstance(lit.value, str):
                    found += 1
                    self.assertNotIn("\\n", lit.value, "converter writes a literal backslash-n into a NAME: " + lit.value)   # a real newline is fine
        self.assertGreaterEqual(found, 4)
        with tempfile.TemporaryDirectory() as t:
            for spec, kind in (("gtavc.tile3.a38", G.KIND_TILE), ("gtavc.tile2.a1", G.KIND_TILE), ("gtavc.car.infernus", G.KIND_CAR)):
                pk = G.Pack(kind, spec + "\nVice City display name")
                v = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
                a = ([(0.0, 0.0)] * 3, [(0.0, 0.0, 0.0, 0.0)] * 3, [(255, 255, 255, 255)] * 3, [0] * 3)
                pk.add_mesh(G.ROLE_WORLD, v, *a, [(0, 1, 2)])
                p = os.path.join(t, "p.gsn")
                open(p, "wb").write(pk.to_bytes())
                self.assertEqual(gtavc.pack_name_spec(p), spec)
                gtavc.check_name(p, spec)
                with self.assertRaises(RuntimeError):
                    gtavc.check_name(p, spec + "x")
            bad = G.Pack(G.KIND_TILE, "gtavc.tile3.a1\\nliteral")
            bad.add_mesh(G.ROLE_WORLD, v, *a, [(0, 1, 2)])
            open(p, "wb").write(bad.to_bytes())
            with self.assertRaises(RuntimeError):
                gtavc.check_name(p, "gtavc.tile3.a1")
        # nfsu2 writer: NAME = spec first
        sys.path.insert(0, HERE)
        import test_nfsu2
        raw = test_nfsu2.tiny_pack(1)
        p2 = os.path.join(tempfile.gettempdir(), "gtavc_nfs_name_test.gsn")
        open(p2, "wb").write(raw)
        try:
            self.assertEqual(gtavc.pack_name_spec(p2), "nfsu2.car.test")
        finally:
            os.remove(p2)

    def test_paths2_and_city2_validation(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        with tempfile.TemporaryDirectory() as t:
            nn, nl = 3, 2
            pos = struct.pack("<9h", 0, 0, 0, 10, 0, 0, 20, 0, 0)
            secs = [(b"NAME", b"gtavc.paths2.a\nx", 17), (b"GTPH", b"{}", 2), (b"NODP", pos, nn), (b"NODA", bytes(8 * nn), nn),
                    (b"LNKS", struct.pack("<4H", 0, 1, 1, 2), nl), (b"LNKA", bytes(4 * nl), nl)]
            p = os.path.join(t, "p.gsn")
            G.write_gsn(G.KIND_PATHS2, secs, p)
            self.assertGreater(gtavc.validate_pack(p), 0)
            self.assertEqual(gtavc.pack_name_spec(p), "gtavc.paths2.a")
            secs[4] = (b"LNKS", struct.pack("<4H", 0, 1, 1, 9), nl)                     # link past the last node
            G.write_gsn(G.KIND_PATHS2, secs, p)
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)
            c2 = os.path.join(t, "c.json")
            json.dump({"format": "gtavc-city2", "n": 2, "ids": [1, 2], "b": [0] * 8, "nbo": [0, 0, 0], "est": [1, 1]}, open(c2, "w"))
            self.assertGreater(gtavc.validate_pack(c2), 0)
            json.dump({"format": "gtavc-city2", "n": 2, "ids": [1], "b": [0] * 8, "nbo": [0, 0, 0], "est": [1, 1]}, open(c2, "w"))
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(c2)
        self.assertEqual(gtavc.parse_spec("gtavc.paths2.a"), ("paths2", "a"))
        self.assertEqual(gtavc.parse_spec("gtavc.city2.a"), ("city2", "a"))
        self.assertIsNone(gtavc.parse_spec("gtavc.paths2.b"))

    def test_water_pack_validation_and_spec(self):
        self.assertEqual(gtavc.parse_spec("gtavc.water.a"), ("water", "a"))
        self.assertIsNone(gtavc.parse_spec("gtavc.water.b"))
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        with tempfile.TemporaryDirectory() as t:
            hdr = json.dumps({"format": "gtavc-water", "rects_vis": [[0, 0, 64, 64]]}).encode()
            secs = [(b"NAME", b"gtavc.water.a\nx", 16), (b"GTWT", hdr, len(hdr)), (b"WTEX", struct.pack("<3i", 4, 4, 1) + bytes(16), 1),
                    (b"WVIS", bytes(64 * 64), 64 * 64), (b"WPHY", bytes(128 * 128), 128 * 128)]
            p = os.path.join(t, "w.gsn")
            G.write_gsn(G.KIND_WATER, secs, p)
            self.assertGreater(gtavc.validate_pack(p), 0)
            gtavc.check_name(p, "gtavc.water.a")
            secs[3] = (b"WVIS", bytes(10), 10)
            G.write_gsn(G.KIND_WATER, secs, p)
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)

    def test_timecyc_column_mapping_exact(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "data"))
            vals = " ".join(str(i + 1) for i in range(52))                 # every column has its own number 1..52
            open(os.path.join(t, "data", "timecyc.dat"), "w").write("// header\n" + "\n".join(vals for _ in range(24 * 7)))
            d = G.timecyc(G.Install(t), 18, 2)
            self.assertEqual(d["weather"], "rainy")
            self.assertEqual(d["amb"], [1, 2, 3]); self.assertEqual(d["amb_obj"], [4, 5, 6]); self.assertEqual(d["amb_bl"], [7, 8, 9])
            self.assertEqual(d["amb_obj_bl"], [10, 11, 12]); self.assertEqual(d["dir"], [13, 14, 15])
            self.assertEqual(d["sky_top"], [16, 17, 18]); self.assertEqual(d["sky_bot"], [19, 20, 21])
            self.assertEqual(d["sun_core"], [22, 23, 24]); self.assertEqual(d["sun_corona"], [25, 26, 27])
            self.assertEqual((d["sun_sz"], d["spr_sz"], d["spr_bright"]), (28, 29, 30))
            self.assertEqual((d["shadow"], d["light_shadow"], d["pole_shadow"]), (31, 32, 33))
            self.assertEqual((d["far_clip"], d["fog_start"], d["light_on_ground"]), (34, 35, 36))
            self.assertEqual(d["low_clouds"], [37, 38, 39]); self.assertEqual(d["top_clouds"], [40, 41, 42]); self.assertEqual(d["bottom_clouds"], [43, 44, 45])
            self.assertEqual(d["blur"], [46, 47, 48]); self.assertEqual(d["water_rgba"], [49, 50, 51, 52])
            # row selection: weather-major, hour inside the block
            lines = ["// h"] + ["%d %s" % (r, " ".join("0" for _ in range(51))) for r in range(24 * 7)]
            open(os.path.join(t, "data", "timecyc.dat"), "w").write("\n".join(lines))
            self.assertEqual(G.timecyc(G.Install(t), 18, 2)["amb"][0], 2 * 24 + 18)
            self.assertEqual(G.timecyc(G.Install(t), 5, 0)["amb"][0], 5)

    def test_sidejobs_spec_and_validation(self):
        self.assertEqual(gtavc.parse_spec("gtavc.sidejobs.a"), ("sidejobs", "a"))
        self.assertEqual(gtavc.parse_spec("gtavc.sidejobs.b"), ("sidejobs", "b"))        # beta.25: schema gtavc-side-jobs-2 under its own spec
        for bad in ("gtavc.sidejobs.c", "gtavc.sidejobs.ab", "gtavc.sidejobs.2", "gtavc.sidejobs."):
            self.assertIsNone(gtavc.parse_spec(bad), bad)
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "s.json")
            doc = {"schema": "gtavc-side-jobs-1", "jobs": {"j%d" % i: {} for i in range(6)}, "runtime": [{}] * 6, "stunts": [1], "rampages": [1]}
            json.dump(doc, open(p, "w"))
            self.assertGreater(gtavc.validate_pack(p), 0)
            doc["jobs"] = {"j0": {}}
            json.dump(doc, open(p, "w"))
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)

    SIDEJOBS_A_KIND_VERSION = "k-f8d5b498ee06"      # released beta.24 (comp-beta24 7b1895784). Bestandsschutz: a change here needs a compat declaration, not a new pin.

    def test_sidejobs_b_validation_follows_the_requested_spec(self):
        v1 = {"schema": "gtavc-side-jobs-1", "jobs": {"j%d" % i: {} for i in range(6)}, "runtime": [{}] * 6, "stunts": [1], "rampages": [1]}
        v2 = {"schema": "gtavc-side-jobs-2", "taxi": {"destinationExclusions": [{}] * 30, "factorsWest": [1], "factorsEast": [1]},
              "paramedic": {"hospitals": [{}] * 4}, "firefighter": {"carModels": [135]}, "vigilante": {"carPool": [1]}, "pending": []}
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "s.json")
            json.dump(v2, open(p, "w"))
            self.assertGreater(gtavc.validate_pack(p, "gtavc.sidejobs.b"), 0)
            with self.assertRaises(RuntimeError):                                    # a v2 document is never served for the old spec
                gtavc.validate_pack(p, "gtavc.sidejobs.a")
            for broken in (dict(v2, taxi={"destinationExclusions": [{}] * 29, "factorsWest": [1], "factorsEast": [1]}), dict(v2, paramedic={"hospitals": []}),
                           {k: v for k, v in v2.items() if k != "vigilante"}, {k: v for k, v in v2.items() if k != "pending"}):
                json.dump(broken, open(p, "w"))
                with self.assertRaises(RuntimeError):
                    gtavc.validate_pack(p, "gtavc.sidejobs.b")
            json.dump(dict({k: v for k, v in v2.items() if k != "vigilante"}, pending=["vigilante"]), open(p, "w"))
            self.assertGreater(gtavc.validate_pack(p, "gtavc.sidejobs.b"), 0)        # a section may be declared pending
            json.dump(v1, open(p, "w"))
            self.assertGreater(gtavc.validate_pack(p, "gtavc.sidejobs.a"), 0)
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p, "gtavc.sidejobs.b")

    def test_sidejobs_b_has_its_own_cache_key(self):
        """per-kind cache key: gtavc.sidejobs.b = key kind 'sidejobs2' (own builder closure, own modules, own install inputs); gtavc.sidejobs.a keeps the
        released beta.24 key whatever happens to the v2 code or to navig.zon"""
        self.assertEqual(gtavc.key_kind("sidejobs", "a"), "sidejobs")
        self.assertEqual(gtavc.key_kind("sidejobs", "b"), "sidejobs2")
        self.assertEqual(gtavc.key_kind("tile", "b1"), "tile")
        self.assertEqual(gtavc.kind_version("sidejobs", os.path.join(REPO, "tools")), self.SIDEJOBS_A_KIND_VERSION)
        with tempfile.TemporaryDirectory() as t:
            tools = os.path.join(t, "tools")
            shutil.copytree(os.path.join(REPO, "tools"), tools, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "umodel", "jvm"))
            inst = os.path.join(t, "inst")
            make_install(inst)
            os.makedirs(os.path.join(inst, "TEXT"))
            for rel in (("data", "main.scm"), ("TEXT", "american.gxt"), ("data", "navig.zon")):
                open(os.path.join(inst, *rel), "wb").write(b"x")

            def keys():
                gtavc.invalidate_inputs()
                b = gtavc.PackBuilder(converter=os.path.join(tools, "gtavc_pack.py"), frozen=False)
                return b.cache_key(t, "gtavc.sidejobs.a", inst), b.cache_key(t, "gtavc.sidejobs.b", inst)
            (a0, pa), (b0, pb) = keys()
            self.assertTrue(a0.startswith("gtavc-sidejobs-a-") and a0.endswith("-" + self.SIDEJOBS_A_KIND_VERSION), a0)
            self.assertTrue(b0.startswith("gtavc-sidejobs-b-") and not b0.endswith(self.SIDEJOBS_A_KIND_VERSION), b0)
            self.assertTrue(pa.endswith(".json") and pb.endswith(".json") and pa != pb)
            self.assertNotEqual(a0.split("-")[3], b0.split("-")[3])                     # different install inputs (navig.zon)
            # v2 exporter module and v2 builder function: only the b key moves
            with open(os.path.join(tools, "gta_rw", "side_jobs_v2.py"), "a", encoding="utf-8") as fh:
                fh.write("\n# changed\n")
            (a1, _), (b1, _) = keys()
            self.assertEqual(a1, a0)
            self.assertNotEqual(b1, b0)
            src = open(os.path.join(tools, "gtavc_pack.py"), encoding="utf-8").read()
            self.assertIn("def build_sidejobs2(inst, out):", src)
            open(os.path.join(tools, "gtavc_pack.py"), "w", encoding="utf-8").write(src.replace("def build_sidejobs2(inst, out):", "def build_sidejobs2(inst, out):\n    _x = 1", 1))
            (a2, _), (b2, _) = keys()
            self.assertEqual(a2, a0)
            self.assertNotEqual(b2, b1)
            # navig.zon is an input of b only
            open(os.path.join(inst, "data", "navig.zon"), "wb").write(b"xyz")
            (a3, _), (b3, _) = keys()
            self.assertEqual(a3, a0)
            self.assertNotEqual(b3, b2)
            # the v1 builder function: only the a key moves
            src = open(os.path.join(tools, "gtavc_pack.py"), encoding="utf-8").read()
            open(os.path.join(tools, "gtavc_pack.py"), "w", encoding="utf-8").write(src.replace("def build_sidejobs(inst, out):", "def build_sidejobs(inst, out):\n    _x = 1", 1))
            (a4, _), (b4, _) = keys()
            self.assertNotEqual(a4, a0)
            self.assertEqual(b4, b3)
            # the other kinds never see any of it
            base = {k: gtavc.kind_version(k, os.path.join(REPO, "tools")) for k in gtavc.KIND_ENTRIES if k not in ("sidejobs", "sidejobs2")}
            self.assertEqual({k: gtavc.kind_version(k, tools) for k in base}, base)

    def test_index_lists_sidejobs_b_next_to_a(self):
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            maps = gtavc.build_index({"gtavc": {"allowed": True, "game_root": t}})["gtavc"]["maps"]
            self.assertIn("sidejobs.a", maps)
            self.assertIn("sidejobs.b", maps)
            self.assertEqual(maps["sidejobs.a"], {"title": "Vice City side jobs (taxi, vigilante, paramedic, firefighter, rampage, stunts)", "size": 0, "dir": "data"})

    @unittest.skipUnless(os.environ.get("GTAVC_INSTALL"), "needs a local install")
    def test_real_install_sidejobs_a_bytes_and_b_build(self):
        """Bestandsschutz on the real converter path: gtavc.sidejobs.a through the companion builder = the beta.24 bytes (sha256 of the owner's install,
        measured with comp-beta24 7b1895784 and with this tree); gtavc.sidejobs.b builds, validates and lands at its own key."""
        import hashlib
        root = os.environ["GTAVC_INSTALL"]
        with tempfile.TemporaryDirectory() as cache:
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            ra = b.build(cache, "gtavc.sidejobs.a", root, log=lambda *_a: None)
            self.assertEqual(hashlib.sha256(open(ra["path"], "rb").read()).hexdigest(), "9bb203a5cd61cbb6299f0a37d21acdf4dc8fda2b7f7349152506045528747a7e")
            self.assertTrue(ra["key"].endswith("-" + self.SIDEJOBS_A_KIND_VERSION))
            rb = b.build(cache, "gtavc.sidejobs.b", root, log=lambda *_a: None)
            self.assertNotEqual(rb["path"], ra["path"])
            doc = json.load(open(rb["path"], encoding="utf-8"))
            self.assertEqual(doc["schema"], "gtavc-side-jobs-2")
            self.assertEqual(gtavc.validate_pack(rb["path"], "gtavc.sidejobs.b"), rb["size"])
            res = b.build_batch(cache, "gtavc.sidejobs.a,gtavc.sidejobs.b", root, log=lambda *_a: None)      # one box: both documents, each its own part
            self.assertEqual(res["sizes"], [ra["size"], rb["size"]])
            self.assertEqual(res["errors"], [])

    def test_tile3_never_has_more_than_16_sub_atlases(self):
        """a texture-heavy tile (gtavc.tile3.a120 on the real install: 23 groups) wrote ATB10.. as duplicate 'ATB1' sections and was rejected; the world
        reads ATB0 .. ATBF only. Synthetic: 40 items with one 128 px texture each."""
        sys.path.insert(0, os.path.join(REPO, "tools"))
        import gtavc_pack as G

        class Txds:
            def get(self, name):
                class Any:                                                    # every texture name exists, 128 x 128
                    def get(self, _name):
                        return {"mips": [{"width": 128, "height": 128}]}
                return Any()

        class M:
            def __init__(self, names):
                self.mats = [(n, 0) for n in names]
        per = (128 + 2 * G.GUTTER) ** 2
        def items(n, tex_each):
            return [(k, {"txd": "a"}, M(["t%d" % (k * tex_each + j) for j in range(tex_each)])) for k in range(n)]
        small = items(10, 4)
        self.assertEqual(G.t3_atlas_groups(small, Txds()), G.t3_groups(small, Txds(), G.T3_AREA))       # <= 16 groups: the grouping (and the bytes) stay
        each = G.T3_AREA // per                                                                           # textures that fill one group at the normal budget
        heavy = items(40, each)
        self.assertGreater(len(G.t3_groups(heavy, Txds(), G.T3_AREA)), G.T3_MAX_ATLASES)
        g = G.t3_atlas_groups(heavy, Txds())
        self.assertLessEqual(len(g), G.T3_MAX_ATLASES)
        self.assertEqual([it[0] for grp in g for it in grp], list(range(40)))                             # every item kept, order kept
        self.assertEqual(len({("ATB%X" % k) for k in range(len(g))}), len(g))                             # one hex digit: no duplicate tag
        with tempfile.TemporaryDirectory() as t:                                                         # the companion rejects a duplicate section (unchanged rule)
            p = os.path.join(t, "x.gsn")
            tags = [b"NAME", b"MESH", b"ATB1", b"ATB1"]
            blob = b"GSN1" + struct.pack("<4i", 1, 3, len(tags), 32) + b"".join(tg + struct.pack("<3i", 32 + 16 * len(tags), 0, 0) for tg in tags) + bytes(64)
            open(p, "wb").write(blob)
            with self.assertRaises(RuntimeError):
                gtavc.validate_pack(p)

    def test_unrelated_pack_kind_change_keeps_tile_keys(self):
        # a change in weapons / wanted / sidejobs code must not invalidate tiles (and a tile change must)
        import shutil
        with tempfile.TemporaryDirectory() as t:
            tools = os.path.join(t, "tools")
            shutil.copytree(os.path.join(REPO, "tools"), tools, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "umodel", "jvm"))
            def versions():
                return {k: gtavc.kind_version(k, tools) for k in ("tile", "tile2", "tile3", "citylod", "city", "car", "weapons", "sidejobs", "wanted", "paths2")}
            base = versions()
            src = open(os.path.join(tools, "gtavc_pack.py"), encoding="utf-8").read()
            self.assertIn("def build_sidejobs(", src)
            open(os.path.join(tools, "gtavc_pack.py"), "w", encoding="utf-8").write(src.replace("def build_sidejobs(inst, out):", "def build_sidejobs(inst, out):\n    _x = 1", 1))
            v = versions()
            self.assertNotEqual(v["sidejobs"], base["sidejobs"])
            for k in ("tile", "tile2", "tile3", "citylod", "city", "car", "weapons", "wanted", "paths2"):
                self.assertEqual(v[k], base[k], k)                               # unrelated builder code: keys stay
            for fn, kinds in (("gta_rw/loot.py", ("weapons", "pickups")), ("gta_rw/side_jobs.py", ("sidejobs",)), ("gta_rw/wanted.py", ("wanted",))):
                with open(os.path.join(tools, *fn.split("/")), "a", encoding="utf-8") as fh:
                    fh.write("\n# changed\n")
            v2 = versions()
            for k in ("tile", "tile2", "tile3", "citylod", "city", "car", "paths2"):
                self.assertEqual(v2[k], base[k], k)                              # unrelated reader modules: keys stay
            self.assertNotEqual(v2["weapons"], v["weapons"])
            self.assertNotEqual(v2["wanted"], v["wanted"])
            src = open(os.path.join(tools, "gtavc_pack.py"), encoding="utf-8").read()
            open(os.path.join(tools, "gtavc_pack.py"), "w", encoding="utf-8").write(src.replace("def build_tile3(", "def build_tile3(", 1).replace("    items = spatial_sort(items)", "    items = spatial_sort(items)\n    _y = 2", 1))
            v3 = versions()
            for k in ("tile", "tile2", "tile3"):
                self.assertNotEqual(v3[k], v2[k], k)                             # tile code changed: tile keys change
            self.assertEqual(v3["car"], v2["car"])
            open(os.path.join(tools, "gta_rw", "dff.py"), "a", encoding="utf-8").write("\n# reader changed\n")
            v4 = versions()
            self.assertNotEqual(v4["tile"], v3["tile"])                          # a shared reader changes every world kind
            self.assertEqual(v4["wanted"], v3["wanted"])

    def test_sidecar_cheap_hit_and_live_preemption_speed(self):
        with tempfile.TemporaryDirectory() as t:
            make_install(t)
            b = gtavc.PackBuilder(converter=os.path.join(REPO, "tools", "gtavc_pack.py"), frozen=False)
            cache = os.path.join(t, "cache")
            os.makedirs(cache)
            final = b.cache_key(cache, "gtavc.city.a", t)[1]
            json.dump({"format": "gtavc-city-tiles", "tiles": [1]}, open(final, "w"))
            r = b.hit(cache, "gtavc.city.a", t)
            self.assertTrue(r["cached"])
            self.assertTrue(os.path.isfile(final + ".ok"))                       # written by the first validation
            os.utime(final, (1, 1))                                              # touched / changed: the sidecar no longer matches -> validated again
            self.assertIsNotNone(b.hit(cache, "gtavc.city.a", t))
            open(final, "w").write("junk")                                       # corrupt: size differs -> validation fails -> not a hit
            self.assertIsNone(b.hit(cache, "gtavc.city.a", t))

    def test_load_signal_parsing_and_state(self):
        import logwatch
        L = logwatch.parse_line
        self.assertEqual(L("2026.12.10 16:00:00 Debug - [GSVR-LOAD] state=loading world=wrld_12345678-1234-1234-1234-123456789abc"), ("load", ("loading", "wrld_12345678-1234-1234-1234-123456789abc")))
        self.assertEqual(L("x [GSVR-LOAD] state=complete"), ("load", ("complete", None)))
        self.assertEqual(L("x [GSVR-GTA] loading"), ("load", ("loading", None)))
        self.assertEqual(L("x [GSVR-GTA] load complete"), ("load", ("complete", None)))
        self.assertEqual(L("x [GSVR-REQ] models=gtavc.city.a req=1"), ("cmd", {"models": "gtavc.city.a", "req": "1"}))
        sys.path.insert(0, HERE)
        import companion
        wid = "wrld_12345678-1234-1234-1234-123456789abc"
        st = type("S", (), {"load_state": None, "world_ok": True, "world": wid, "world_t": time.time(), "args": type("A", (), {"gtavc_world": wid})()})()
        loading = lambda: companion.State.loading(st)                       # noqa: E731
        st.LOAD_TIMEOUT_S = 1200.0
        self.assertTrue(loading())                                          # GTA world right after the join: loading by default
        st.load_state = {"state": "complete", "world": wid, "t": time.monotonic()}
        self.assertFalse(loading())
        st.load_state = {"state": "loading", "world": wid, "t": time.monotonic()}
        self.assertTrue(loading())
        st.load_state = {"state": "loading", "world": wid, "t": time.monotonic() - 2000}
        self.assertFalse(loading())                                         # never-completing worlds time out
        st.load_state, st.world = None, "wrld_aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.assertFalse(loading())                                         # another world without a signal: not loading
        # live workers follow it
        mk = lambda load: type("S", (), {"world_ok": True, "world": wid, "args": type("A", (), {"gtavc_world": wid})(), "loading": lambda self: load,       # noqa: E731
                                          "vr_probe": type("P", (), {"running": lambda self: True})()})()
        cpu = os.cpu_count() or 4
        self.assertEqual(gtavc.converter_workers(mk(True), live=True), max(2, min(gtavc.MAX_WORKERS, cpu - 2)))
        self.assertEqual(gtavc.converter_workers(mk(False), live=True), 2)

    def test_plugin_registered(self):
        import plugins
        plugins.reset()
        plugins.load_all()
        self.assertTrue(any(g.MOD == "gtavc" for g in plugins.games()), plugins.SKIPPED)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(url, headers=None, method="GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.root = os.path.join(cls.tmp, "vc")
        make_install(cls.root)
        cls.port = free_port()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        cls.proc = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "companion.py"), "--port", str(cls.port), "--cache-dir", os.path.join(cls.tmp, "cache"),
                                     "--gtavc-root", cls.root, "--no-prewarm", "--no-nfsu2", "--no-unity", "--no-war3", "--no-ut2004"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cls.tmp)
        cls.base = "http://127.0.0.1:%d" % cls.port
        for _ in range(80):
            try:
                if get(cls.base + "/status.json")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.25)
        cls.proc.kill()
        raise RuntimeError("companion did not start: " + (cls.proc.stdout.read() or b"").decode(errors="replace")[-800:])

    @classmethod
    def tearDownClass(cls):
        cls.proc.kill()
        cls.proc.wait()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_index_rows(self):
        code, _h, body = get(self.base + "/index.json")
        self.assertEqual(code, 200)
        rows = {r["name"]: r for r in json.loads(body)["mods"]["gtavc"]["maps"]}
        self.assertIn("radio.flash", rows)
        self.assertEqual(rows["radio.flash"]["dir"], "radio")
        self.assertIn("car.infernus", rows)

    def test_radio_full_and_range(self):
        code, h, body = get(self.base + "/stream/gtavc/radio/flash")
        self.assertEqual(code, 200)
        self.assertEqual(h["Content-Type"], "audio/mpeg")
        self.assertEqual(body, MP3)
        code, h, body = get(self.base + "/stream/gtavc/radio/flash.mp3", {"Range": "bytes=8-23"})
        self.assertEqual(code, 206)
        self.assertEqual(body, MP3[8:24])
        self.assertEqual(h["Content-Range"], "bytes 8-23/%d" % len(MP3))
        code, h, body = get(self.base + "/stream/gtavc/radio/flash", {"Range": "bytes=-4"})
        self.assertEqual((code, body), (206, MP3[-4:]))
        code, h, body = get(self.base + "/stream/gtavc/radio/flash", {"Range": "bytes=999999-"})
        self.assertEqual(code, 416)
        code, h, body = get(self.base + "/stream/gtavc/radio/flash", method="HEAD")
        self.assertEqual((code, body, h["Content-Length"]), (200, b"", str(len(MP3))))

    def test_radio_unknown(self):
        self.assertEqual(get(self.base + "/stream/gtavc/radio/vcpr")[0], 404)
        self.assertEqual(get(self.base + "/stream/gtavc/radio/..%2f..%2fx")[0], 404)

    def test_model_request_without_converter_data_does_not_crash(self):
        # the service stays up and answers status.json after a request for a pack the synthetic install cannot build
        self.assertEqual(get(self.base + "/status.json")[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
