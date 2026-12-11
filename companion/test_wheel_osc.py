"""wheel_osc: OSC encoder, wheel detection, normalisation, calibration, send / zero rules with a fake joystick.

Run: python3 -I companion/test_wheel_osc.py
"""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wheel_osc as W


class FakeJoy:
    def __init__(self, name="Logitech G923 Racing Wheel", naxes=6, nbuttons=24):
        self.name, self.naxes, self.nbuttons = name, naxes, nbuttons
        self.a = [0.0] * naxes
        self.b = [False] * nbuttons
        self.plugged = True
        self.closed = False

    def update(self): pass
    def axis(self, i): return self.a[i]
    def button(self, i): return self.b[i]
    def attached(self): return self.plugged
    def close(self): self.closed = True


class FakeBackend:
    available = True

    def __init__(self, *joys):
        self.joys = list(joys)

    def init(self): return True
    def refresh(self): pass
    def devices(self): return [(i, j.name) for i, j in enumerate(self.joys) if j.plugged]
    def open(self, i): return self.joys[i]
    def quit(self): pass


class Clock:
    t = 100.0
    def __call__(self): return self.t
    def adv(self, d=0.02): self.t += d


def make(joy, allowed=True, cal=None, drive=True):
    clk, pk, flags = Clock(), [], {"allowed": allowed}
    saved = []
    w = W.WheelOsc(FakeBackend(joy) if joy else FakeBackend(), send=pk.append, allowed=lambda: flags["allowed"], cal=cal, on_cal_change=saved.append, now=clk)
    w.set_enabled(True)
    w.drive = drive
    return w, clk, pk, flags, saved


def last(pk):
    d = {}
    for p in pk:
        a, v = W.osc_parse(p)
        d[a] = v
    return d


CAL = {"steer": {"axis": 0, "lo": -1.0, "hi": 1.0}, "throttle": {"axis": 2, "rest": 1.0, "full": -1.0}, "brake": {"axis": 3, "rest": 1.0, "full": -1.0},
       "clutch": {"axis": 1, "rest": 1.0, "full": -1.0}, "shift_up": {"button": 4, "osc": "/input/Jump"}, "shift_down": {"button": 5, "osc": "/input/DropRight"}}


class T(unittest.TestCase):
    def test_osc_bytes(self):
        # captured / spec packets: "/input/Horizontal" + ",f" + float32 BE; int variant
        self.assertEqual(W.osc_message("/input/Jump", 1), b"/input/Jump\0" + b",i\0\0" + b"\0\0\0\1")
        m = W.osc_message("/input/Horizontal", 0.5)
        self.assertEqual(m, b"/input/Horizontal\0\0\0" + b",f\0\0" + bytes.fromhex("3f000000"))
        self.assertEqual(len(m) % 4, 0)
        self.assertEqual(W.osc_parse(m), ("/input/Horizontal", 0.5))
        self.assertEqual(W.osc_parse(W.osc_message("/input/Vertical", -1.0)), ("/input/Vertical", -1.0))
        self.assertEqual(W.osc_parse(W.osc_message("/input/Jump", True)), ("/input/Jump", 1))

    def test_detect(self):
        pad = FakeJoy("Xbox Controller", 6, 15)
        wheel = FakeJoy()
        w, *_ = make(None)
        w.backend = FakeBackend(pad, wheel)
        self.assertIs(w._pick(), wheel)
        self.assertTrue(pad.closed)
        self.assertEqual(W.wheel_score("Xbox Controller", 6) > 0, False)
        self.assertEqual(W.wheel_score("Mouse-ish", 1), 0)
        self.assertGreater(W.wheel_score("Generic USB Joystick", 4), 0)

    def test_norm(self):
        self.assertEqual(W.norm_pedal(1.0, {"rest": 1.0, "full": -1.0}), 0.0)
        self.assertEqual(W.norm_pedal(-1.0, {"rest": 1.0, "full": -1.0}), 1.0)
        self.assertAlmostEqual(W.norm_pedal(0.0, {"rest": -1.0, "full": 1.0}), 0.5)
        self.assertEqual(W.norm_pedal(5, {"rest": 0.0, "full": 0.01}), 0.0)         # degenerate span
        self.assertAlmostEqual(W.norm_steer(0.25, {"lo": -0.5, "hi": 0.5}), 0.5)     # reduced range
        self.assertEqual(W.norm_steer(2, {}), 1.0)

    def test_sends_only_when_allowed_and_zeroes_on_leave(self):
        j = FakeJoy(); j.a = [0.5, 1, 1, 1, 0, 0]
        w, clk, pk, fl, _ = make(j, cal=CAL)
        w.step()
        self.assertAlmostEqual(last(pk)["/input/Horizontal"], 0.5)
        self.assertEqual(last(pk)["/input/Vertical"], 0.0)
        j.a[2] = -1.0                                   # full throttle
        clk.adv(); w.step()
        self.assertEqual(last(pk)["/input/Vertical"], 1.0)
        j.a[3] = -1.0                                   # + full brake -> 0
        clk.adv(); w.step()
        self.assertEqual(last(pk)["/input/Vertical"], 0.0)
        j.b[4] = True
        clk.adv(); w.step()
        self.assertEqual(last(pk)["/input/Jump"], 1)
        fl["allowed"] = False                           # leave the world
        pk.clear(); clk.adv(); w.step()
        d = last(pk)
        self.assertEqual((d["/input/Horizontal"], d["/input/Vertical"], d["/input/LookHorizontal"], d["/input/Jump"]), (0.0, 0.0, 0.0, 0))
        n = len(pk)
        for _ in range(5):
            clk.adv(); w.step()
        self.assertLessEqual(len(pk) - n, 4 * 6)        # a few more zero frames, then silence
        n = len(pk)
        for _ in range(10):
            clk.adv(); w.step()
        self.assertEqual(len(pk), n)

    def test_never_sends_outside_world(self):
        j = FakeJoy(); j.a = [0.9, 0, 0, 0, 0, 0]
        w, clk, pk, fl, _ = make(j, allowed=False, cal=CAL)
        for _ in range(20):
            clk.adv(); w.step()
        self.assertEqual(pk, [])

    def test_disconnect_zeroes(self):
        j = FakeJoy(); j.a = [0.7, 1, 1, 1, 0, 0]
        w, clk, pk, fl, _ = make(j, cal=CAL)
        w.step(); pk.clear()
        j.plugged = False
        clk.adv(); w.step()
        self.assertEqual(last(pk)["/input/Horizontal"], 0.0)
        self.assertEqual(w.status()["state"], "no wheel")

    def test_disable_zeroes_and_unchanged_not_spammed(self):
        j = FakeJoy(); j.a = [0.3, 1, 1, 1, 0, 0]
        w, clk, pk, fl, _ = make(j, cal=CAL)
        w.step(); n = len(pk)
        clk.adv(0.02); w.step()
        self.assertEqual(len(pk), n)                    # unchanged within the keepalive window: nothing
        clk.adv(0.6); w.step()
        self.assertGreater(len(pk), n)                  # keepalive
        w.set_enabled(False)
        self.assertEqual(last(pk)["/input/Horizontal"], 0.0)

    def test_uncalibrated_only_steering(self):
        j = FakeJoy(); j.a = [-0.4, 0.9, -1, -1, 0, 0]; j.b[4] = True
        w, clk, pk, *_ = make(j)
        w.step()
        d = last(pk)
        self.assertAlmostEqual(d["/input/Horizontal"], -0.4, places=6)
        self.assertEqual(d["/input/Vertical"], 0.0)
        self.assertNotIn("/input/Jump", d)

    def test_calibrate_pedal_and_button(self):
        j = FakeJoy(); j.a = [0, 1, 1, 1, 0, 0]
        w, clk, pk, fl, saved = make(j)
        w.step()
        self.assertTrue(w.cal_start("throttle"))
        for v in (1.0, 0.2, -0.8, -1.0, -1.0):
            j.a[2] = v; clk.adv(0.1); w.step()
        for _ in range(8):
            clk.adv(0.1); w.step()
        self.assertEqual(w.cal["throttle"], {"axis": 2, "rest": 1.0, "full": -1.0})
        self.assertTrue(saved and "throttle" in saved[-1])
        w.cal_start("shift_up"); j.b[7] = True; clk.adv(); w.step()
        self.assertEqual(w.cal["shift_up"]["button"], 7)
        self.assertEqual(W.clean_cal(w.cal), w.cal)     # survives the persisted-config validation
        self.assertEqual(W.clean_cal({"steer": {"axis": "x"}, "btn1": {"button": 3, "osc": "/evil"}}), {"btn1": {"button": 3, "osc": "/input/UseRight"}})

    def test_calibrate_steer_mirror(self):
        j = FakeJoy(); j.a = [0.0, 1, 1, 1, 0, 0]
        w, clk, pk, fl, saved = make(j)
        w.step(); w.cal_start("steer")
        for v in (0.0, 0.3, 0.7, 0.5, 0.5, 0.5):
            j.a[0] = v; clk.adv(0.1); w.step()
        for _ in range(8):
            clk.adv(0.1); w.step()
        self.assertEqual(w.cal["steer"]["axis"], 0)
        self.assertAlmostEqual(w.cal["steer"]["hi"], 0.7)  # furthest point seen
        self.assertAlmostEqual(w.cal["steer"]["lo"], -0.7)

    def test_drive_gate(self):
        j = FakeJoy(); j.a = [0.6, 1, -1, 1, 0, 0]
        w, clk, pk, fl, _ = make(j, cal=CAL, drive=False)
        for _ in range(10):                              # on foot in an allowed world: nothing, however the wheel is held
            clk.adv(); w.step()
        self.assertEqual(pk, [])
        self.assertEqual(w.status()["state"], "waiting for driver seat")
        w.set_drive(True); clk.adv(); w.step()
        self.assertAlmostEqual(last(pk)["/input/Horizontal"], 0.6, places=5)
        self.assertEqual(last(pk)["/input/Vertical"], 1.0)
        pk.clear(); w.set_drive(False)                   # leave the seat: zeros at once, then silence
        d = last(pk)
        self.assertEqual((d["/input/Horizontal"], d["/input/Vertical"]), (0.0, 0.0))
        pk.clear()
        for _ in range(10):
            clk.adv(); w.step()
        self.assertLessEqual(len(pk), 2 * 5)

    def test_log_line(self):
        import logwatch
        self.assertEqual(logwatch.parse_line("2026.12.10 Debug - [GSVR-WHEEL] drive=1"), ("wheeldrive", True))
        self.assertEqual(logwatch.parse_line("x [GSVR-WHEEL] drive=0"), ("wheeldrive", False))
        self.assertIsNone(logwatch.parse_line("x [GSVR-WHEEL] WHEEL 1/8: keep wheel centred"))
        self.assertIsNone(logwatch.parse_line("x [GSVR-WHEEL] v=80 s=2 h=14"))

    def test_no_sdl(self):
        class B(FakeBackend):
            available = False
        w = W.WheelOsc(B(), send=lambda b: None, allowed=lambda: True)
        w.set_enabled(True); w.step()
        self.assertEqual(w.status()["state"], "no SDL2")

    def test_sdl_loader_failure_is_soft(self):
        def bad(_n): raise OSError("nope")
        b = W.SdlBackend(loader=bad)
        self.assertFalse(b.available)


    # ---- frozen-build wiring (beta.25): the x64 companion needs an x64 SDL2.dll; umodel's is 32 bit
    @staticmethod
    def _pe(machine):
        import struct
        return b"MZ" + b"\0" * 58 + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<H", machine) + b"\0" * 32

    def test_pe_machine(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            for name, data, want in (("x64.dll", self._pe(0x8664), 0x8664), ("x86.dll", self._pe(0x14c), 0x14c), ("txt.dll", b"hello", None), ("cut.dll", b"MZ" + b"\0" * 70, None)):
                p = os.path.join(t, name)
                open(p, "wb").write(data)
                self.assertEqual(W.pe_machine(p), want, name)
            self.assertIsNone(W.pe_machine(os.path.join(t, "missing.dll")))

    def test_spec_bundles_the_x64_sdl2_not_umodels(self):
        spec = open(os.path.join(HERE, "packaging", "gsvr.spec"), encoding="utf-8").read()
        self.assertIn('SDL2_X64 = os.path.join(TOOLS, "sdl2", "SDL2.dll")', spec)
        self.assertIn('WHEEL_DATAS = [(SDL2_X64, ".")] if _pe_machine(SDL2_X64) == 0x8664 else []', spec)       # a 32-bit file is never bundled as the wheel SDL2
        self.assertIn("+ PLUGIN_DATAS + UMODEL_DATAS + WHEEL_DATAS", spec)
        self.assertIn('"wheel_osc"', spec)
        self.assertNotIn('(os.path.join(UMODEL_DIR, "SDL2.dll"), ".")', spec)
        stage = open(os.path.join(HERE, "packaging", "stage_umodel.sh"), encoding="utf-8").read()
        self.assertIn("libs/SDL2/x64/SDL2.dll", stage)
        local = os.path.join(HERE, "..", "tools", "sdl2", "SDL2.dll")
        if os.path.isfile(local):                                # staged on the build host: must be the x64 one
            self.assertEqual(W.pe_machine(local), 0x8664)

    def test_frozen_candidates_prefer_the_bundled_dll(self):
        import unittest.mock as um
        with um.patch.object(W.sys, "platform", "win32"), um.patch.object(W.sys, "_MEIPASS", os.path.join("C:", "app", "_internal"), create=True), \
                um.patch.object(W.ctypes.util, "find_library", lambda _n: None):
            c = W._sdl_candidates()
        self.assertEqual(c[0], os.path.join("C:", "app", "_internal", "SDL2.dll"))
        self.assertLess(next(i for i, n in enumerate(c) if os.path.join("tools", "sdl2") in n), next(i for i, n in enumerate(c) if os.path.join("tools", "umodel") in n))

    def test_sdl_smoke_fails_without_a_library_and_writes_nothing(self):
        import tempfile, unittest.mock as um, io, contextlib

        class NoSdl:
            available, error, path = False, "nope", ""
            def quit(self): pass
        with tempfile.TemporaryDirectory() as t, um.patch.object(W, "SdlBackend", NoSdl), contextlib.redirect_stdout(io.StringIO()) as out:
            p = os.path.join(t, "w.json")
            self.assertEqual(W.sdl_smoke(p), 1)
            self.assertFalse(os.path.exists(p))
            self.assertIn('"available":false', out.getvalue())

    def test_sdl_smoke_frozen_needs_the_bundled_copy(self):
        import tempfile, unittest.mock as um, io, contextlib, json

        def backend(path):
            class B:
                available, error = True, ""
                def init(self): return True
                def refresh(self): pass
                def devices(self): return [(0, "G923")]
                def quit(self): pass
            B.path = path
            return B
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(io.StringIO()) as out:
            p = os.path.join(t, "w.json")
            with um.patch.object(W.sys, "frozen", True, create=True), um.patch.object(W.sys, "_MEIPASS", t, create=True):
                with um.patch.object(W, "SdlBackend", backend("SDL2.dll")):              # found somewhere on PATH, not the bundled file: FAIL
                    self.assertEqual(W.sdl_smoke(p), 1)
                self.assertFalse(os.path.exists(p))
                with um.patch.object(W, "SdlBackend", backend(os.path.join(t, "SDL2.dll"))):
                    self.assertEqual(W.sdl_smoke(p), 0)
            d = json.load(open(p))
            self.assertEqual((d["available"], d["bundled"], d["init"], d["joysticks"]), (True, True, True, 1))
            self.assertNotIn("G923", out.getvalue() + open(p).read())                   # device names are not written


if __name__ == "__main__":
    unittest.main()
