"""Other languages: (1) converter / probe child output in cp932 (Japanese), cp936 (Chinese), cp949 (Korean), cp1251, cp850, cp1252 never crashes the reader
(errors=replace, the line is logged with replacement characters); (2) non-ASCII PATHS (Windows user name / Steam library like C:\\Users\\<Japanese>\\..,
D:\\<Chinese>\\Steam, game folders with umlauts): libraryfolders.vdf (UTF-8) parsing, Steam install detection, argv + output file of a converter child,
cache validation, JSON status round trip.
Run: cd companion && python3 -m unittest test_unicode_paths_and_output"""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import builder, steam, unitygame, vdf  # noqa: E402

TEXTS = {"cp932": "変換に失敗しました", "cp936": "转换失败了", "cp949": "변환 실패", "cp1251": "Ошибка преобразования", "cp850": "Fehler: für Größe",
         "cp1252": "Fehler: für Größe"}
NAMES = ["山田", "游戏", "Müller Straße", "한국", "Юзер"]


class ChildOutput(unittest.TestCase):
    def child(self, enc, text):
        code = "import sys; sys.stdout.buffer.write(%r); sys.stdout.buffer.write(b'\\n'); sys.stderr.buffer.write(%r)" % (
            ("OK " + text).encode(enc), ("ERR " + text).encode(enc))
        return [sys.executable, "-c", code]

    def test_text_mode_reader_never_crashes(self):
        for enc, text in TEXTS.items():
            for kw in ({"encoding": "utf-8", "errors": "replace"},):
                r = subprocess.run(self.child(enc, text), capture_output=True, text=True, **kw)
                self.assertTrue(r.stdout.startswith("OK "), enc)         # decoded (with replacement characters where needed), no exception
                self.assertIn("ERR", r.stderr)

    def test_buildprog_run_streams_lines(self):
        import buildprog
        for enc, text in TEXTS.items():
            lines = []
            r = buildprog.run(self.child(enc, text), 30, on_line=lambda l: lines.append(l))
            self.assertEqual(r.returncode, 0, enc)
            self.assertTrue(any(l.startswith("OK") for l in lines) or r.stdout.startswith("OK"), enc)


class Paths(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ugu")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_steam_libraries_with_unicode_paths(self):
        for name in NAMES:
            root = os.path.join(self.d, name, "Steam")
            lib = os.path.join(self.d, name + "-lib", "SteamLibrary")
            os.makedirs(os.path.join(root, "steamapps"))
            gamedir = os.path.join(lib, "steamapps", "common", "Lethal Company", "Lethal Company_Data")
            os.makedirs(gamedir)
            for f in ("globalgamemanagers", "level0"):
                with open(os.path.join(gamedir, f), "wb") as g:
                    g.write(b"x" * 64)
            esc = lib.replace("\\", "\\\\")
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), "w", encoding="utf-8") as fh:
                fh.write('"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % esc)
            with open(os.path.join(lib, "steamapps", "appmanifest_1966720.acf"), "w", encoding="utf-8") as fh:
                fh.write('"AppState"\n{\n\t"appid"\t\t"1966720"\n\t"StateFlags"\t\t"4"\n\t"installdir"\t\t"Lethal Company"\n}\n')
            self.assertIn(os.path.normpath(lib), steam.library_folders(root), name)
            m = steam.read_manifest(lib, 1966720)
            self.assertTrue(m and m["installed"], name)
            inst = unitygame._steam_installs(root)
            self.assertTrue(any(p.endswith("Lethal Company") for p, _s in inst), name)

    def test_vdf_with_bom_and_unicode(self):
        p = os.path.join(self.d, "游戏.vdf")
        with open(p, "wb") as fh:
            fh.write(b"\xef\xbb\xbf" + '"libraryfolders"\n{\n"0"\n{\n"path"\t"D:\\\\游戏\\\\Steam"\n}\n}\n'.encode("utf-8"))
        self.assertEqual(vdf.load(p)["libraryfolders"]["0"]["path"], "D:\\游戏\\Steam")

    def test_converter_child_with_unicode_argv_and_output(self):
        for name in NAMES:
            wd = os.path.join(self.d, name, "cache")
            os.makedirs(wd)
            out = os.path.join(wd, "pack-%s.bin" % name)
            code = "import sys; open(sys.argv[1], 'wb').write(b'ok'); print('wrote', sys.argv[1].encode('utf-8').decode('utf-8'))"
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", code, out], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=wd)
            self.assertEqual(r.returncode, 0, name + r.stderr)
            self.assertTrue(os.path.isfile(out), name)

    def test_cache_validate_and_status_json_roundtrip(self):
        import cachedir
        for name in NAMES:
            p = os.path.join(self.d, name, "GSVR cache")
            errs, _warns = cachedir.validate(p)
            self.assertEqual(errs, [], name)
            st = {"games": [{"id": "x", "root": p}], "world": name}
            s = json.dumps(st, ensure_ascii=False).encode("utf-8")
            self.assertEqual(json.loads(s.decode("utf-8")), st)


if __name__ == "__main__":
    unittest.main()
