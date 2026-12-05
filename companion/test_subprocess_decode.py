"""Every text-mode subprocess of the companion decodes with errors="replace": a child printing German console bytes (cp850 0x81 = u-umlaut, seen live
2026-12-05 19:49: tasklist -> UnicodeDecodeError in subprocess._readerthread, 'Fertig 91 - 10 fehlgeschlagen') must never kill a reader thread.
Run: cd companion && python3 -m unittest test_subprocess_decode"""
import ast, glob, os, subprocess, sys, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


class Static(unittest.TestCase):
    def test_every_text_mode_subprocess_has_errors(self):
        bad = []
        for f in sorted(glob.glob(os.path.join(HERE, "*.py"))):
            b = os.path.basename(f)
            if b.startswith(("test_", "selftest")):
                continue
            tree = ast.parse(open(f, encoding="utf-8").read())
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("run", "Popen", "check_output") \
                        and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess":
                    kw = {k.arg for k in n.keywords}
                    if kw & {"text", "universal_newlines", "encoding"} and "errors" not in kw:
                        bad.append("%s:%d" % (b, n.lineno))
        self.assertEqual(bad, [])


class Functional(unittest.TestCase):
    CHILD = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'Informationen: Es wurden keine Aufgaben (VRChat.exe) f\\x81r die Kriterien\\n')"]

    def test_vrchat_probe_survives_cp850_output(self):
        import buildsched
        real = subprocess.run
        with mock.patch.object(buildsched.sys, "platform", "win32"), \
             mock.patch.object(buildsched.subprocess, "run", lambda argv, **kw: real(self.CHILD, **{k: v for k, v in kw.items() if k != "creationflags"})):
            self.assertTrue(buildsched.ProcessProbe._run())      # "vrchat.exe" is in the (replaced) output

    def test_hostinfo_vm_stat_survives(self):
        import hostinfo
        real = subprocess.run
        with mock.patch.object(hostinfo.subprocess, "run", lambda argv, **kw: real(self.CHILD, **kw)):
            hostinfo._mac_mem()          # must not raise UnicodeDecodeError


if __name__ == "__main__":
    unittest.main()
