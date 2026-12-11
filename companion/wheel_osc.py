"""Steering wheel (Logitech G923 etc.) -> VRChat OSC input.

The fallback for worlds where Udon's direct joystick axes are unusable (VRChat Joy axis dead zone 0.19; Joy Axis1/2 read 0 in VR).
The companion reads the wheel through SDL2 (ctypes, no extra package), normalises it, and sends OSC to VRChat (127.0.0.1:9000):

    /input/Horizontal      float  steering  -1..1 (right = +)
    /input/Vertical        float  throttle - brake  (-1..1)
    /input/LookHorizontal  float  clutch 0..1 (spare axis; 0 when no clutch is calibrated)
    /input/<Button>        int    0 / 1: paddles and two extra buttons (default Jump / DropRight / UseRight / GrabRight)

Only while (a) the feature is switched on, (b) a wheel is present, (c) the current world is an allowed driving world (allowed() callback).
Leaving the world / disabling / unplugging sends zeros (VRChat keeps the last OSC value until it gets a new one).
No force feedback (design only: docs/wheel_support_design.md on nfs-wheel-input).

Calibration (persisted by the caller in the companion config, dict `cal`): per role the axis index and the rest / full value, learnt by
`cal_start(role)` + moving that control. Without a calibration only steering (axis 0, -1..1) is sent; pedals and buttons stay 0.

Run the tests: python3 -I companion/test_wheel_osc.py
"""
import ctypes
import ctypes.util
import os
import socket
import struct
import sys
import threading
import time

OSC_HOST, OSC_PORT = "127.0.0.1", 9000
TICK_S = 1.0 / 60
KEEPALIVE_S = 0.5            # resend an unchanged value this often (cheap, survives a VRChat restart of the OSC server)
IDLE_ZERO_REPEATS = 3        # zero frames after leaving (UDP may drop one)
AXIS_ADDRS = ("/input/Horizontal", "/input/Vertical", "/input/LookHorizontal")
AXIS_ROLES = ("steer", "throttle", "brake", "clutch")
BUTTON_ROLES = ("shift_up", "shift_down", "btn1", "btn2")
DEFAULT_BUTTON_OSC = {"shift_up": "/input/Jump", "shift_down": "/input/DropRight", "btn1": "/input/UseRight", "btn2": "/input/GrabRight"}
VALID_BUTTON_OSC = {"/input/" + n for n in ("MoveForward MoveBackward MoveLeft MoveRight LookLeft LookRight Jump Run ComfortLeft ComfortRight "
                                            "DropRight UseRight GrabRight DropLeft UseLeft GrabLeft Voice").split()}
WHEEL_WORDS = ("g923", "g29", "g920", "g27", "g25", "driving force", "wheel", "racing", "steering", "t300", "t150", "tx ", "fanatec", "simagic", "moza")
PAD_WORDS = ("xbox", "xinput", "gamepad", "dualshock", "dualsense", "wireless controller", "pro controller", "joy-con", "stadia")
CAL_MOVE = 0.35              # an axis must travel this much (fraction of its -1..1 range) to be picked
CAL_HOLD_S = 0.4


# ---------------------------------------------------------------- OSC
def _pad(b):
    return b + b"\0" * (-len(b) % 4)


def osc_message(address, value):
    """minimal OSC 1.0 encoder: float32 ('f') or int32 ('i') argument. Returns the datagram bytes."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        return _pad(address.encode() + b"\0") + _pad(b",i\0") + struct.pack(">i", value)
    return _pad(address.encode() + b"\0") + _pad(b",f\0") + struct.pack(">f", float(value))


def osc_parse(data):
    """inverse of osc_message (tests): -> (address, value)"""
    end = data.index(b"\0")
    addr = data[:end].decode()
    pos = (end // 4 + 1) * 4
    tend = data.index(b"\0", pos)
    tag = data[pos:tend].decode()
    pos = (tend // 4 + 1) * 4
    return addr, (struct.unpack(">f", data[pos:pos + 4])[0] if tag == ",f" else struct.unpack(">i", data[pos:pos + 4])[0])


# ---------------------------------------------------------------- joystick backends
class SdlJoystick:
    """one opened SDL2 joystick; same interface as the test fake: name, naxes, nbuttons, axis(i) -> -1..1, button(i) -> bool, attached()"""

    def __init__(self, sdl, idx):
        self.sdl = sdl
        self.handle = sdl.SDL_JoystickOpen(idx)
        if not self.handle:
            raise OSError("SDL_JoystickOpen failed")
        n = sdl.SDL_JoystickName(self.handle)
        self.name = n.decode("utf-8", "replace") if n else ""
        self.naxes = sdl.SDL_JoystickNumAxes(self.handle)
        self.nbuttons = sdl.SDL_JoystickNumButtons(self.handle)

    def update(self):
        self.sdl.SDL_JoystickUpdate()

    def axis(self, i):
        return max(-1.0, self.sdl.SDL_JoystickGetAxis(self.handle, i) / 32767.0)

    def button(self, i):
        return bool(self.sdl.SDL_JoystickGetButton(self.handle, i))

    def attached(self):
        return bool(self.sdl.SDL_JoystickGetAttached(self.handle))

    def close(self):
        try:
            self.sdl.SDL_JoystickClose(self.handle)
        except Exception:                                  # noqa: BLE001
            pass


def _sdl_candidates():
    here = os.path.dirname(os.path.abspath(__file__))
    root = getattr(sys, "_MEIPASS", here)
    names = []
    if sys.platform == "win32":
        # The frozen build is x64: gsvr.spec puts the x64 SDL2.dll (tools/sdl2, staged by packaging/stage_umodel.sh) next to the executable. The SDL2.dll of
        # umodel is 32 bit (umodel.exe is x86) and can NOT be loaded here (WinError 193); it stays in the list only for a 32-bit Python run from source.
        names += [os.path.join(root, "SDL2.dll"), os.path.join(root, "tools", "sdl2", "SDL2.dll"), os.path.join(here, "..", "tools", "sdl2", "SDL2.dll"),
                  os.path.join(root, "tools", "umodel", "SDL2.dll"), os.path.join(here, "..", "tools", "umodel", "SDL2.dll"), "SDL2.dll"]
    elif sys.platform == "darwin":
        names += ["libSDL2-2.0.0.dylib", "/opt/homebrew/lib/libSDL2.dylib", "/usr/local/lib/libSDL2.dylib"]
    else:
        names += ["libSDL2-2.0.so.0", "libSDL2.so"]
    f = ctypes.util.find_library("SDL2")
    if f:
        names.append(f)
    return names


class SdlBackend:
    """loads SDL2 with ctypes (SDL2.dll bundled for the frozen build, see gsvr.spec); `available` False when not found"""

    def __init__(self, loader=None):
        self.sdl = None
        self.error = ""
        self.path = ""
        for cand in _sdl_candidates():
            try:
                self.sdl = (loader or ctypes.CDLL)(cand)
                self.path = cand
                break
            except OSError as e:
                self.error = str(e)
        if self.sdl is None:
            self.error = self.error or "SDL2 not found"
            return
        s = self.sdl
        s.SDL_Init.argtypes = [ctypes.c_uint32]
        s.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        s.SDL_QuitSubSystem.argtypes = [ctypes.c_uint32]
        s.SDL_NumJoysticks.restype = ctypes.c_int
        s.SDL_JoystickOpen.argtypes = [ctypes.c_int]
        s.SDL_JoystickOpen.restype = ctypes.c_void_p
        s.SDL_JoystickName.argtypes = [ctypes.c_void_p]
        s.SDL_JoystickName.restype = ctypes.c_char_p
        s.SDL_JoystickNameForIndex.argtypes = [ctypes.c_int]
        s.SDL_JoystickNameForIndex.restype = ctypes.c_char_p
        for fn in ("NumAxes", "NumButtons", "GetAttached"):
            getattr(s, "SDL_Joystick" + fn).argtypes = [ctypes.c_void_p]
        s.SDL_JoystickGetAxis.argtypes = [ctypes.c_void_p, ctypes.c_int]
        s.SDL_JoystickGetAxis.restype = ctypes.c_int16
        s.SDL_JoystickGetButton.argtypes = [ctypes.c_void_p, ctypes.c_int]
        s.SDL_JoystickGetButton.restype = ctypes.c_uint8
        s.SDL_JoystickClose.argtypes = [ctypes.c_void_p]
        self.inited = False

    @property
    def available(self):
        return self.sdl is not None

    def init(self):
        if self.inited:
            return True
        os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")      # we run without a window
        os.environ.setdefault("SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
        self.inited = self.sdl.SDL_InitSubSystem(0x200) == 0                    # SDL_INIT_JOYSTICK
        return self.inited

    def refresh(self):
        """re-scan for hot-plugged devices"""
        self.sdl.SDL_PumpEvents()

    def devices(self):
        """[(index, name, ...)] - names only, nothing is opened"""
        out = []
        for i in range(self.sdl.SDL_NumJoysticks()):
            n = self.sdl.SDL_JoystickNameForIndex(i)
            out.append((i, n.decode("utf-8", "replace") if n else ""))
        return out

    def open(self, idx):
        return SdlJoystick(self.sdl, idx)

    def quit(self):
        if self.sdl is not None and self.inited:
            self.sdl.SDL_QuitSubSystem(0x200)
            self.inited = False


def pe_machine(path):
    """machine field of a PE file (0x8664 = x64, 0x14c = x86), None when it is not a PE file. Used by gsvr.spec and the smoke check: a 32-bit SDL2.dll in the
    x64 build loads nowhere and the feature would only ever say 'no SDL2'."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    if head[:2] != b"MZ" or len(head) < 64:
        return None
    off = struct.unpack_from("<I", head, 60)[0]
    if off + 6 > len(head) or head[off:off + 4] != b"PE\0\0":
        return None
    return struct.unpack_from("<H", head, off + 4)[0]


def sdl_smoke(out_path):
    """win_smoke item `wheel` (gsvr-cli.exe --wheel-smoke <out.json>): the FROZEN build must load its bundled SDL2 and start the joystick subsystem.
    Nothing is opened, no OSC is sent, device names are not written. -> 0 ok / 1 (no output file on failure, the reason goes to stdout)"""
    import json
    b = SdlBackend()
    out = {"available": b.available, "error": b.error if not b.available else "", "bundled": False, "init": False, "joysticks": 0, "frozen": bool(getattr(sys, "frozen", False))}
    if b.available:
        root = getattr(sys, "_MEIPASS", "")
        out["bundled"] = bool(root) and os.path.normcase(os.path.abspath(b.path)) == os.path.normcase(os.path.join(os.path.abspath(root), "SDL2.dll"))
        try:
            out["init"] = bool(b.init())
            if out["init"]:
                b.refresh()
                out["joysticks"] = len(b.devices())
        finally:
            b.quit()
    ok = out["available"] and out["init"] and (out["bundled"] or not out["frozen"])
    print("wheel smoke: " + json.dumps(out, separators=(",", ":")))
    if ok:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
    return 0 if ok else 1


def wheel_score(name, naxes):
    """how much a device looks like a steering wheel: <= 0 = ignore (pad / too few axes)"""
    n = (name or "").lower()
    if naxes < 2:
        return 0
    s = 0
    if any(w in n for w in WHEEL_WORDS):
        s += 10
    if any(w in n for w in PAD_WORDS):
        s -= 6
    if naxes >= 4:
        s += 2
    if naxes >= 3:
        s += 1
    return s


# ---------------------------------------------------------------- normalisation
def norm_steer(v, c):
    """raw -1..1 -> steering -1..1 with an optional centre / half-range (c: axis, lo, hi). Default profile: axis 0, -1..1"""
    lo, hi = c.get("lo", -1.0), c.get("hi", 1.0)
    mid = (lo + hi) / 2.0
    half = (hi - lo) / 2.0
    if abs(half) < 0.05:
        return 0.0
    return max(-1.0, min(1.0, (v - mid) / half))


def norm_pedal(v, c):
    """raw -> 0..1 with rest / full values (works for inverted pedals and -1..1 or 0..1 ranges)"""
    rest, full = c.get("rest", -1.0), c.get("full", 1.0)
    if abs(full - rest) < 0.1:
        return 0.0
    return max(0.0, min(1.0, (v - rest) / (full - rest)))


def clean_cal(cal):
    """validate a persisted calibration dict (from the config file): drop anything malformed"""
    out = {}
    if not isinstance(cal, dict):
        return out
    for r in AXIS_ROLES:
        c = cal.get(r)
        if isinstance(c, dict) and isinstance(c.get("axis"), int) and 0 <= c["axis"] < 16:
            vals = {k: float(c[k]) for k in (("lo", "hi") if r == "steer" else ("rest", "full")) if isinstance(c.get(k), (int, float))}
            if len(vals) == 2:
                out[r] = dict(vals, axis=c["axis"])
    for r in BUTTON_ROLES:
        c = cal.get(r)
        if isinstance(c, dict) and isinstance(c.get("button"), int) and 0 <= c["button"] < 128:
            out[r] = {"button": c["button"], "osc": c["osc"] if c.get("osc") in VALID_BUTTON_OSC else DEFAULT_BUTTON_OSC[r]}
    return out


class WheelOsc:
    """controller: poll thread (start / stop) or step() for tests.

    backend: object with available/init/refresh/devices/open/quit (SdlBackend or a fake). send: callable(bytes).
    allowed: callable() -> bool (current world is a driving world). on_cal_change: callable(cal dict) to persist.
    """

    def __init__(self, backend=None, send=None, allowed=None, cal=None, on_cal_change=None, now=time.monotonic, log=None):
        self.backend = backend if backend is not None else SdlBackend()
        self._sock = None
        if send is None:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            send = lambda b: self._sock.sendto(b, (OSC_HOST, OSC_PORT))          # noqa: E731
        self.send = send
        self.allowed = allowed or (lambda: False)
        self.cal = clean_cal(cal)
        self.on_cal_change = on_cal_change
        self.now = now
        self.log = log or (lambda m: None)
        self.enabled = False
        self.drive = False                   # world said "[GSVR-WHEEL] drive=1": the local player sits in the driver seat
        self.joy = None
        self.joy_name = ""
        self.known = set()                   # every address sent since the last full zero
        self.sent = {}                       # address -> (value, time) last sent
        self.live = False                    # something non-zero may be on VRChat's side
        self.zero_left = 0
        self.calibrating = None              # {"role", "base": [...], "t0", "best", "hold_since"}
        self.cal_msg = ""
        self.axes_view = {"steer": 0.0, "throttle": 0.0, "brake": 0.0, "clutch": 0.0}
        self.btn_view = {}
        self.state = "off"
        self._next_scan = 0.0
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.RLock()

    # -- public
    def set_enabled(self, on):
        with self._lock:
            on = bool(on)
            if on == self.enabled:
                return
            self.enabled = on
            if not on:
                self._leave()
                self._close()
                self.state = "off"
            self.log("wheel-osc: " + ("on" if on else "off"))

    def set_drive(self, on):
        """seat enter / exit from the world's log line; leaving sends the zeros right away"""
        with self._lock:
            on = bool(on)
            if on == self.drive:
                return
            self.drive = on
            self.log("wheel-osc: drive=%d" % on)
            if not on:
                self._leave()

    def status(self):
        with self._lock:
            return {"enabled": self.enabled, "drive": self.drive, "state": self.state, "device": self.joy_name, "axes": dict(self.axes_view), "buttons": dict(self.btn_view),
                    "calibrated": sorted(self.cal), "calibrating": self.calibrating["role"] if self.calibrating else "", "cal_msg": self.cal_msg,
                    "sdl": bool(getattr(self.backend, "available", False))}

    def cal_start(self, role):
        with self._lock:
            if role not in AXIS_ROLES + BUTTON_ROLES or self.joy is None:
                self.cal_msg = "no wheel" if self.joy is None else "unknown role"
                return False
            self.calibrating = {"role": role, "base": self._raw_axes(), "btn0": self._raw_buttons(), "t0": self.now(), "best": None, "hold": None}
            self.cal_msg = "move: " + role
            return True

    def cal_cancel(self):
        with self._lock:
            self.calibrating, self.cal_msg = None, ""

    def cal_reset(self):
        with self._lock:
            self.cal = {}
            self._changed()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wheel-osc", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            self._leave()
            self._close()
        if self._thread:
            self._thread.join(2.0)

    # -- internals
    def _run(self):
        while not self._stop.wait(TICK_S):
            try:
                self.step()
            except Exception as e:                           # noqa: BLE001
                self.log("wheel-osc: %s: %s" % (type(e).__name__, e))
                self._close()
                time.sleep(1.0)

    def _changed(self):
        if self.on_cal_change:
            try:
                self.on_cal_change(dict(self.cal))
            except Exception as e:                           # noqa: BLE001
                self.log("wheel-osc: could not save calibration: %s" % e)

    def _raw_axes(self):
        return [self.joy.axis(i) for i in range(self.joy.naxes)] if self.joy else []

    def _raw_buttons(self):
        return [self.joy.button(i) for i in range(self.joy.nbuttons)] if self.joy else []

    def _close(self):
        if self.joy is not None:
            try:
                self.joy.close()
            except Exception:                                # noqa: BLE001
                pass
        self.joy, self.joy_name = None, ""
        self.calibrating = None

    def _put(self, addr, val, t, force=False):
        last = self.sent.get(addr)
        if force or last is None or last[0] != val or t - last[1] >= KEEPALIVE_S:
            self.send(osc_message(addr, val))
            self.sent[addr] = (val, t)
            self.known.add(addr)

    def _leave(self):
        """zero everything we ever sent (axes back to 0, buttons released): VRChat keeps the last value"""
        if self.live:
            self.zero_left = IDLE_ZERO_REPEATS
            self._flush_zero()
        self.live = False

    def _flush_zero(self):
        for addr in sorted(self.known | {"/input/Horizontal", "/input/Vertical", "/input/LookHorizontal"}):
            self.send(osc_message(addr, 0.0 if addr in AXIS_ADDRS else 0))
        self.sent = {}
        self.zero_left = max(0, self.zero_left - 1)
        if self.zero_left == 0:
            self.known = set()
        self.axes_view = {k: 0.0 for k in self.axes_view}

    def _pick(self):
        self.backend.refresh()
        best = None
        for idx, name in self.backend.devices():
            try:
                j = self.backend.open(idx)
            except Exception:                                # noqa: BLE001
                continue
            sc = wheel_score(j.name or name, j.naxes)
            if sc > 0 and (best is None or sc > best[0]):
                if best:
                    best[1].close()
                best = (sc, j)
            else:
                j.close()
        return best[1] if best else None

    def step(self):
        with self._lock:
            t = self.now()
            if not self.enabled:
                return
            if not getattr(self.backend, "available", True) or not self.backend.init():
                self.state = "no SDL2"
                return
            if self.joy is not None and not self.joy.attached():
                self.log("wheel-osc: wheel unplugged")
                self._leave()
                self._close()
            if self.joy is None:
                if t < self._next_scan:
                    self.state = "no wheel"
                    return self._idle_zero()
                self._next_scan = t + 2.0
                self.joy = self._pick()
                if self.joy is None:
                    self.state = "no wheel"
                    return self._idle_zero()
                self.joy_name = self.joy.name
                self.log("wheel-osc: using %r (%d axes, %d buttons)" % (self.joy.name, self.joy.naxes, self.joy.nbuttons))
            if hasattr(self.joy, "update"):
                self.joy.update()
            axes, btns = self._raw_axes(), self._raw_buttons()
            self._view(axes, btns)
            if self.calibrating:
                self._cal_step(axes, btns, t)
            if not (self.drive and self.allowed()):
                self.state = "waiting for driving world" if not self.allowed() else "waiting for driver seat"
                return self._idle_zero()
            self.state = "sending"
            self._emit(axes, btns, t)

    def _idle_zero(self):
        if self.live:
            self._leave()
        elif self.zero_left > 0:
            self._flush_zero()

    def _view(self, axes, btns):
        v = self._values(axes)
        self.axes_view = {"steer": v[0], "throttle": v[1], "brake": v[2], "clutch": v[3]}
        self.btn_view = {r: bool(self.cal[r]["button"] < len(btns) and btns[self.cal[r]["button"]]) for r in BUTTON_ROLES if r in self.cal}

    def _values(self, axes):
        def raw(role):
            c = self.cal.get(role)
            return (axes[c["axis"]] if c and c["axis"] < len(axes) else None), c
        out = []
        v, c = raw("steer")
        out.append(norm_steer(v, c) if c else (norm_steer(axes[0], {}) if axes else 0.0))     # default profile: axis 0 = steering
        for role in ("throttle", "brake", "clutch"):
            v, c = raw(role)
            out.append(norm_pedal(v, c) if c else 0.0)
        return out

    def _emit(self, axes, btns, t):
        st, th, br, cl = self._values(axes)
        self.live = True
        self._put("/input/Horizontal", round(st, 4), t)
        self._put("/input/Vertical", round(th - br, 4), t)
        self._put("/input/LookHorizontal", round(cl, 4), t)
        for role in BUTTON_ROLES:
            c = self.cal.get(role)
            if not c:
                continue
            down = int(c["button"] < len(btns) and btns[c["button"]])
            self._put(c["osc"], down, t)

    def _cal_step(self, axes, btns, t):
        c = self.calibrating
        role = c["role"]
        if role in BUTTON_ROLES:
            for i, b in enumerate(btns):
                if b and not (i < len(c["btn0"]) and c["btn0"][i]):
                    self.cal[role] = {"button": i, "osc": self.cal.get(role, {}).get("osc", DEFAULT_BUTTON_OSC[role])}
                    self.calibrating, self.cal_msg = None, "%s = button %d" % (role, i)
                    self._changed()
                    return
            return
        base = c["base"]
        travel = [abs(a - b) for a, b in zip(axes, base)]
        if c["best"] is None:
            if travel and max(travel) >= CAL_MOVE * 2:           # travel measured on a -1..1 range = 2.0 wide
                c["best"] = {"axis": travel.index(max(travel)), "ext": axes[travel.index(max(travel))]}
                c["hold"] = None
            return
        ax = c["best"]["axis"]
        v = axes[ax]
        if abs(v - base[ax]) > abs(c["best"]["ext"] - base[ax]):
            c["best"]["ext"] = v                                  # furthest point seen = full travel
            c["hold"] = None
            return
        if c["hold"] is None or abs(v - c["hold"][1]) > 0.03:
            c["hold"] = (t, v)
            return
        if t - c["hold"][0] < CAL_HOLD_S:
            return
        ext, rest = c["best"]["ext"], base[ax]
        if role == "steer":
            # one sweep to either side: the centre is the rest value, the other side is mirrored (a wheel is symmetric)
            span = abs(ext - rest)
            self.cal["steer"] = {"axis": ax, "lo": rest - span, "hi": rest + span}
        else:
            self.cal[role] = {"axis": ax, "rest": rest, "full": ext}
        self.calibrating, self.cal_msg = None, "%s = axis %d" % (role, ax)
        self._changed()
