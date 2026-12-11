"""Drive gate for the wheel (2026-12-10): when may the companion send OSC wheel input?

Until now only the world's log line `[GSVR-WHEEL] drive=1|0` opened the gate. VRChat itself sends the local avatar's built-in
parameters to OSC port 9001 (docs: OSC overview, animator parameters): `InStation` / `Seated` are true while the player sits in a
station, `VelocityX/Y/Z`, `VelocityMagnitude`, `AngularY` update ten times per second. This module listens there and lets the gate
work WITHOUT a log line; the log line stays as the fallback.

The companion starts with `--drive-gate log` (lines only, the behaviour before this module) until the client test T7 has passed:
in `auto` a passenger who sits down in an old world before its first drive line would open the gate.
Gate rule of mode `auto`:
  * a world that wrote a drive line since the join is a "log world": its lines decide (they know the DRIVER seat; InStation is true in
    every station);
  * a world that wrote none: `InStation` decides, as soon as OSC-out was heard in this session.
mode `log` = lines only (the behaviour before this module), mode `osc` = InStation whenever OSC-out is heard, else lines.
The caller ANDs the result with "this is a driving world" (State.wheel_allowed) as before.

status.json `drivegate`: "osc" when the companion hears OSC-out (a new world may then skip its drive line), else "log".
The listener binds 127.0.0.1:<port> with SO_REUSEADDR; when another OSC tool owns the port the gate simply stays on the log line.
`--osc-listen-log <file>`: every received message as a TSV line (time, address, value) - the client test T7 uses it.
Not verified in the client yet (T7): the flip latency of InStation and what Velocity* reports inside a moving station.
"""
import socket
import struct
import threading
import time

OSC_OUT_PORT = 9001
PREFIX = "/avatar/parameters/"
STATION = ("InStation", "Seated")
TELEMETRY = ("VelocityX", "VelocityY", "VelocityZ", "VelocityMagnitude", "AngularY")
MODES = ("auto", "log", "osc")


def _str(data, pos):
    end = data.index(b"\0", pos)
    return data[pos:end].decode("utf-8", "replace"), (end // 4 + 1) * 4


def osc_decode(data, depth=0):
    """OSC 1.0 datagram -> [(address, [args])]; bundles are flattened; unknown type tags end that message's argument list.
    Malformed input -> what could be read (never raises)."""
    out = []
    try:
        if data[:8] == b"#bundle\0":
            pos = 16
            while pos + 4 <= len(data) and depth < 4:
                n = struct.unpack(">i", data[pos:pos + 4])[0]
                pos += 4
                if n <= 0 or pos + n > len(data):
                    break
                out += osc_decode(data[pos:pos + n], depth + 1)
                pos += n
            return out
        addr, pos = _str(data, 0)
        if not addr.startswith("/"):
            return out
        args = []
        if pos < len(data) and data[pos:pos + 1] == b",":
            tags, pos = _str(data, pos)
            for t in tags[1:]:
                if t == "f":
                    args.append(struct.unpack(">f", data[pos:pos + 4])[0]); pos += 4
                elif t == "i":
                    args.append(struct.unpack(">i", data[pos:pos + 4])[0]); pos += 4
                elif t == "T":
                    args.append(True)
                elif t == "F":
                    args.append(False)
                elif t == "s":
                    s, pos = _str(data, pos)
                    args.append(s)
                else:
                    break
        out.append((addr, args))
    except (ValueError, struct.error, IndexError):
        pass
    return out


class DriveGate:
    """apply(bool) is called on every change of the gate. Thread-safe."""

    def __init__(self, apply=None, mode="auto", log=None):
        self.apply = apply or (lambda on: None)
        self.mode = mode if mode in MODES else "auto"
        self.log = log or (lambda m: None)
        self._lock = threading.RLock()
        self.log_seen = False          # the current world wrote a drive line since the join
        self.log_drive = False
        self.osc_heard = False         # any avatar parameter arrived on the OSC-out port in this session
        self.station = None            # last InStation / Seated (None = not known in this world)
        self.telemetry = {}            # last Velocity* / AngularY (for a later force-feedback feed; nothing reads it yet)
        self.telemetry_t = None
        self.listening = False
        self.value = False
        self._src = "log"

    # -- inputs
    def on_log(self, on):
        with self._lock:
            self.log_seen, self.log_drive = True, bool(on)
            self._update()

    def on_world(self):
        """join / rejoin / log rotation: nobody is seated, the new world has not spoken yet"""
        with self._lock:
            self.log_seen, self.log_drive, self.station = False, False, None
            self._update()

    def on_osc(self, addr, args):
        if not addr.startswith(PREFIX) or not args:
            return
        name, v = addr[len(PREFIX):], args[0]
        with self._lock:
            self.osc_heard = True
            if name in STATION:
                self.station = bool(v)
                self._update()
            elif name in TELEMETRY and isinstance(v, (int, float)) and not isinstance(v, bool):
                self.telemetry[name] = float(v)
                self.telemetry_t = time.monotonic()

    # -- outputs
    def source(self):
        with self._lock:
            osc_ok = self.osc_heard and self.station is not None
            if self.mode == "log":
                return "log"
            if self.mode == "osc":
                return "osc" if osc_ok else "log"
            return "log" if self.log_seen or not osc_ok else "osc"

    def public(self):
        """status.json: what a world may rely on"""
        with self._lock:
            return "osc" if (self.mode != "log" and self.listening and self.osc_heard) else "log"

    def state(self):
        with self._lock:
            return {"mode": self.mode, "source": self._src, "drive": self.value, "listening": self.listening, "osc_heard": self.osc_heard,
                    "station": self.station, "log_seen": self.log_seen, "telemetry": dict(self.telemetry)}

    def _update(self):
        src = self.source()
        val = bool(self.station) if src == "osc" else self.log_drive
        changed = val != self.value
        if src != self._src:
            self.log("drive gate: source %s" % src)
        self._src, self.value = src, val
        if changed:
            self.apply(val)


class Listener:
    """UDP listener on VRChat's OSC-out port; feeds gate.on_osc. start() -> True when the port could be bound."""

    def __init__(self, gate, port=OSC_OUT_PORT, log=None, dump=None):
        self.gate, self.port, self.log, self.dump = gate, port, log or (lambda m: None), dump
        self._sock = None
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is not None:
            return self.gate.listening
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.settimeout(0.5)
        except OSError as e:
            s.close()
            self.log("drive gate: OSC-out port %d not available (%s): the world's drive line is used" % (self.port, e))
            return False
        self._sock = s
        self.port = s.getsockname()[1]
        self.gate.listening = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self.log("drive gate: listening for VRChat OSC-out on 127.0.0.1:%d" % self.port)
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
        if self._sock is not None:
            self._sock.close()
        self.gate.listening = False

    def _run(self):
        fh = None
        if self.dump:
            try:
                fh = open(self.dump, "a", encoding="utf-8")
            except OSError as e:
                self.log("drive gate: cannot write %s (%s)" % (self.dump, e))
        try:
            while not self._stop.is_set():
                try:
                    data, peer = self._sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if peer[0] != "127.0.0.1":
                    continue
                for addr, args in osc_decode(data):
                    if fh is not None:
                        fh.write("%.3f\t%s\t%s\n" % (time.time(), addr, args[0] if args else ""))
                        fh.flush()
                    self.gate.on_osc(addr, args)
        finally:
            if fh is not None:
                fh.close()
