"""GSVR companion — GUI (Tkinter, Python stdlib only). Also the GSVR.exe of the frozen build.

Start:  GSVR.exe (frozen build)  ·  pyw -3 companion\\gui.py  ·  double-click companion\\run-gui.bat

One window:
  top     big Start/Stop button, status lamp + one-line headline (running on port … / stopped / could not start),
          update banner ("Update available vX → Install") when the release feed has a newer version
  Status  companion version, port, games found, VRChat world, last map request, prefetch, weapon models, errors;
          if the companion can't start (exit code 3: no free port) its message is shown in red
  bars    (between headline and tabs, only while a converter runs) one progress bar per build job with percent + time left
          (status.json "build", companion/buildprog.py)
  Spiele  per game: folder, how it was found (Steam / Registry / Ordner-Suche / manuell), Aendern... / Zuruecksetzen;
          above it the conversion overview (status.json "game_progress"): ready/total bar, parts, failed items, ETA,
          Jetzt konvertieren / Pausieren (gameprogress.py)
  Log     live companion output + GUI/update messages (Copy / Clear)
  Settings allowed world IDs, extra arguments, update server + optional read token, auto check, cache tools
Settings: %APPDATA%\\GSVR\\gui.json (macOS/Linux: ~/.config/gsvr/gui.json) — kept across updates.
Updates come from the Gitea release feed (updater.py); no git needed.

The logic lives in `Controller` (no Tkinter) so it can be tested headless: `python3 -I companion/gui.py --selftest`.
"""
import collections, json, os, queue, shutil, socket, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                                            # -I drops the script dir from sys.path
import convert_speed
import cachedir, companion, gamereg, firstrun, firstrun_ui, games, plugins, tray as tray_mod, i18n, ui_theme, logwatch, modules, rofind, rosefind, instance_guard, runtime, steam, updater, updsched, worlds                                 # noqa: E402  (PORT_CANDIDATES, APP, default cache)
from i18n import tr                                                                   # noqa: E402
import worlds as worlds_mod                                                          # noqa: E402  (argv: the local name worlds is the settings string)
from version import DEFAULT_UPDATE_BASE, REPO_NAME, REPO_OWNER, VERSION                    # noqa: E402

REPO = os.path.dirname(HERE)                                        # source checkout root (test data in work/)
DEFAULT_WORLDS = "wrld_5ab8566b-7e6a-4cfb-a0ac-b6d099b94ffb"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW
STATUS_TIMEOUT_S = 3.0      # status.json poll timeout (was 1 s: a busy companion flipped the headline to "Starting")
GIL_SWITCH_S = 0.001        # GUI process: hand the GIL back to the Tk thread quickly (see run_gui)
STATUS_MISSES_MAX = 3       # this many failed polls in a row before the last good status is dropped ("Starting")
DEFAULT_SETTINGS = {"convert_speed": convert_speed.DEFAULT, "game_order": [], "worlds": DEFAULT_WORLDS, "extra": "", "war3_root": "", "war3_maps": "", "hl_root": "",
                    "relay_url": "https://w3relay.heimserver.me", "map_autodownload": "on",
                    "update_base": DEFAULT_UPDATE_BASE, "update_token": "",
                    "auto_update_check": True, "tray_hint_shown": False, "channel": "stable", "auto_start": True,
                    "cache_dir": "", "rose_install": "", "ro_install": "", "vrchat_log_dir": "",
                    "lang": "auto", "first_run_done": False, "view": "simple", "wheel_osc": False, "wheel_cal": {},
                    }                                                                                                  # cache_dir "" = default cache folder
plugins.load_all()
DEFAULT_SETTINGS.update(plugins.settings_defaults())      # settings of plug-in games (none in a public build)
CHANNELS = ("stable", "beta")      # 0.9.67: update channel; beta = also pre-releases (test builds v<core>-beta.N for new games)
# "channel" replaced the "prereleases" checkbox (0.9.67). Without a saved "channel" the channel follows the installed build: a pre-release
# build (0.9.67-beta.1, installed from GSVR-Setup-beta.exe) starts on beta, a regular build on stable; an old checkbox that was explicitly
# off always means stable. Beta builds are tagged beta/<version>, which <= 0.9.66 updaters cannot parse (stable users never see them). "prereleases" is still written for older builds.
# "view" is kept for old gui.json files only: the window ALWAYS opens in the simple view (firstrun.start_view)


def channel_prereleases(settings):
    """True = the beta channel (pre-releases included in the update check)"""
    return settings.get("channel") == "beta"


def about_suffix():
    """" · <label>" from a plug-in (about.label hook), "" in a public build"""
    lbl = plugins.first("about.label")
    return (" · " + lbl) if lbl else ""


def migrate_channel(saved, settings, version=VERSION):
    """no valid saved "channel" (new install, or gui.json of <= 0.9.66 with the "prereleases" checkbox) -> settings["channel"]"""
    if saved.get("channel") in CHANNELS:
        return
    if saved.get("prereleases") is False:
        settings["channel"] = "stable"
    else:
        settings["channel"] = "beta" if updater.parse_version(version)[1] == 0 else "stable"     # [1] == 0: a pre-release build


def settings_path():
    return rosefind.settings_file()                 # one place: the companion's ROSE auto-find reads the same gui.json


GUI_LOG_MAX = 512 * 1024


def gui_log_path():
    """GUI error log next to gui.json (%APPDATA%\\GSVR\\gui.log): the windowed GSVR.exe has no console, so a Tk callback error
    used to vanish without a trace (t9b: 'Advanced view' showed an empty window and nothing was logged anywhere)"""
    return os.path.join(os.path.dirname(settings_path()), "gui.log")


def write_gui_log(text, path=None):
    """append one entry (timestamp + version + text) to gui.log; keeps one old file (gui.log.1) past GUI_LOG_MAX. Never raises."""
    path = path or gui_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > GUI_LOG_MAX:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8", errors="replace") as fh:
            fh.write("%s %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), VERSION, text.rstrip("\n")))
    except Exception:                               # noqa: BLE001 - logging must never break the GUI
        pass


def companion_log_path():
    """comp-status: %APPDATA%\\GSVR\\companion.log - the Log tab's lines (companion stdout + [gui] lines) kept on disk, so a hang can be
    diagnosed afterwards (the windowed GSVR.exe has no console; before this the lines lived in the Log tab only)"""
    return os.path.join(os.path.dirname(settings_path()), "companion.log")


def log_exception(c, where, exc_info=None):
    """one GUI error: the full traceback to gui.log, a short line to the Log tab"""
    import traceback
    exc_info = exc_info or sys.exc_info()
    write_gui_log("[%s]\n%s" % (where, "".join(traceback.format_exception(*exc_info))))
    try:
        c.log("[gui] %s failed: %r (details: %s)" % (where, exc_info[1], gui_log_path()))
    except Exception:                               # noqa: BLE001
        pass


def cache_dir(setting=""):
    """The cache folder: the user's choice (settings "cache_dir"; a bare drive root becomes <root>GSVR\\cache) or the CLI default."""
    return cachedir.resolve(setting, companion.default_cache_dir())


def ports_from_args(args):
    """Ports the companion may be on, given its argv: --port N → [N] first; --port-candidates replaces the list."""
    cands = list(companion.PORT_CANDIDATES)
    first = []
    for i, x in enumerate(args[:-1]):
        try:
            if x == "--port-candidates":
                cands = [int(v) for v in args[i + 1].split(",") if v.strip()]
            elif x == "--port" and args[i + 1] != "auto":
                first = [int(args[i + 1])]
        except ValueError:
            pass
    return first + [p for p in cands if p not in first]


python_cmd = runtime.console_python                                 # kept for older callers



def rose_live_text(d):
    """status.json "rose" dict -> status line text, "" when idle / unknown.
    Keys: state building|ready|error, name, progress 0..1, text, all_ready."""
    if not isinstance(d, dict):
        return ""
    s = d.get("state")
    if s == "building":
        return tr("rose.building", n=d.get("name", "?"), pct=int(round(100 * float(d.get("progress") or 0))))
    if s == "ready" and d.get("all_ready"):
        return tr("rose.all_ready")
    if s == "error":
        return tr("rose.error", why=d.get("text") or d.get("error") or "?")
    return ""


def _is_old_lan_feed(url):
    """<= 0.4.x saved a private-LAN Gitea (http://<private IPv4>:3000) as the update server."""
    import ipaddress, urllib.parse
    try:
        u = urllib.parse.urlparse(url.rstrip("/"))
        return u.scheme == "http" and u.port == 3000 and ipaddress.ip_address(u.hostname or "").is_private
    except ValueError:
        return False

class Controller:
    """Start/stop/update/status logic. All output goes to `self.log_queue` as text lines."""

    log_file = None                      # comp-beta5: class default, so a subclass that skips __init__ (gui_sim.SimController) has it too

    def __init__(self, extra_args=None):
        self.proc = None
        self.log_queue = queue.Queue()
        self.log_file = None             # comp-status: path of the on-disk copy of the Log tab (set by the real GUI only, never in tests)
        self.extra_args = extra_args or []
        self.settings = dict(DEFAULT_SETTINGS)
        self.active_port = None          # port where the GSVR companion answered last
        self.foreign = set()             # candidate ports where ANOTHER program answers (not app=gsvr-companion)
        self._last_status, self._status_misses = None, 0    # status(): one slow poll keeps the last good status
        self.fatal = None                # companion's startup error (exit code 3), shown in red in the Status tab
        self.update_info = None          # last updater.check_for_update() result
        self.update_error = None
        self._tail = collections.deque(maxlen=40)
        self._start_lock = threading.Lock()   # start() runs off the Tk thread (argv() may fetch the world list, Popen is slow on Windows)
        self.fresh_install = not os.path.isfile(settings_path())     # no gui.json yet = first start on this PC -> first-run screen
        self.load_settings()

    # ---- settings ----
    def load_settings(self):
        migrate_channel({}, self.settings)          # no gui.json yet: the channel of this build (beta build -> beta)
        try:
            with open(settings_path(), encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                self.settings.update({k: v for k, v in d.items() if k in DEFAULT_SETTINGS})
                migrate_channel(d, self.settings)
                # <= 0.4.x saved the LAN Gitea feed as the update server: move to the public default (GitHub)
                if _is_old_lan_feed(str(self.settings.get("update_base", ""))):
                    self.settings["update_base"] = DEFAULT_UPDATE_BASE
        except (OSError, ValueError):
            pass

        self.settings["convert_speed"] = convert_speed.normalize(self.settings.get("convert_speed"))

    def save_settings(self):
        p = settings_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(self.settings, prereleases=channel_prereleases(self.settings)), fh, indent=1)   # "prereleases": for downgrades
        os.replace(tmp, p)

    def log(self, line):
        self.log_queue.put(time.strftime("%H:%M:%S ") + line)
        if self.log_file:
            write_gui_log(line, self.log_file)

    # ---- companion process ----
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    # official GSVR worlds (one per mod), published next to the releases: a new world needs no companion update
    WORLDS_URL = "https://raw.githubusercontent.com/Devilblader87/gsvr-companion/main/worlds.txt"

    def official_worlds(self):
        """wrld_… ids from WORLDS_URL (one per line, # comments), cached for the session; [] when offline."""
        if getattr(self, "_official", None) is not None:
            return self._official
        ids = []
        try:
            ids = companion.fetch_world_list(self.WORLDS_URL)
            self.log("[gui] official worlds: %d (from %s)" % (len(ids), self.WORLDS_URL))
        except (OSError, ValueError) as e:
            self.log("[gui] official world list not reachable (%s) - using the settings only" % e)
        self._official = ids
        return ids

    def argv(self):
        a = runtime.companion_argv()
        level = convert_speed.normalize(self.settings.get("convert_speed"))
        if convert_speed.is_level(level):          # saved DEFAULT = no flag: beta.19 policy
            a += ["--convert-speed", level]
        worlds = self.settings.get("worlds", "").strip().replace(" ", "")
        # built-in worlds.py ids too (the private RO test world is not in the public worlds.txt)
        builtin = [v[0] for v in worlds_mod.WORLDS.values()]
        extra_w = list(dict.fromkeys(w for w in list(self.official_worlds()) + builtin if w not in worlds.split(",")))
        if extra_w:
            worlds = ",".join([w for w in worlds.split(",") if w] + extra_w)
        if worlds:
            a += ["--world-allow", worlds, "--world-list", self.WORLDS_URL]
        hl = self.settings.get("hl_root", "").strip()               # HL-DETECT: non-Steam / custom GoldSrc folder
        if hl:
            a += ["--game-root", hl]
        # Warcraft III: an own install folder (besides the registry / usual folders) and a fan-map folder
        for key, flag in (("war3_root", "--war3-root"), ("war3_maps", "--war3-maps")):
            v = self.settings.get(key, "").strip()
            if v:
                a += [flag, v]
        for _g, extra in plugins.each_game("gui_args", self.settings):      # plug-in games: their command line options (plugins.py)
            a += list(extra or [])
        if self.settings.get("wheel_osc"):                          # steering wheel -> VRChat OSC input (wheel_osc.py); calibration is kept here
            a += ["--wheel-osc"]
            cal = self.settings.get("wheel_cal")
            if isinstance(cal, dict) and cal:
                a += ["--wheel-cal", json.dumps(cal, separators=(",", ":"))]
        vlog = self.settings.get("vrchat_log_dir", "").strip()      # VRChat log folder override (Linux/Proton); empty = auto-detect
        if vlog:
            a += ["--vrchat-log-dir", vlog]
        rose = self.settings.get("rose_install", "").strip()        # ROSE: own install folder (empty = auto-detect)
        if rose:
            a += ["--rose-install", rose]
        ro = self.settings.get("ro_install", "").strip()            # Ragnarok Online: own client folder with data.grf (empty = auto-detect)
        if ro:
            a += ["--ro-install", ro]
        relay = self.settings.get("relay_url", "").strip()          # MAP-RELAY: empty = feature off
        if relay:
            a += ["--relay-url", relay]
            mode = self.settings.get("map_autodownload", "on")
            if mode in ("on", "ask", "off"):
                a += ["--map-autodownload", mode]
        if self.settings.get("cache_dir", "").strip():
            a += ["--cache-dir", self.cache_dir()]                  # before "extra": an explicit --cache-dir there still wins
        extra = self.settings.get("extra", "").strip()
        if extra:
            a += extra.split()
        return a + self.extra_args

    def child_env(self):
        """the companion process gets the GUI's language (its status.json hint texts come from i18n)"""
        env = dict(os.environ)
        env["GSVR_LANG"] = i18n.lang()
        return env

    def start(self):
        lock = getattr(self, "_start_lock", None)
        if lock is None:
            return self._start()
        with lock:                                   # two background starts (button + auto start) must not spawn two companions
            return self._start()

    def shutdown(self):
        """quit / restart: wait for a start in flight (background thread), then stop; no later start may spawn an orphan companion"""
        lock = getattr(self, "_start_lock", None)
        if lock is None:
            self.closing = True
            return self.stop()
        with lock:
            self.closing = True
            return self.stop()

    closing = False

    def _start(self):
        if self.closing:
            return False
        if self.running():
            self.log("[gui] companion already running (pid %d)" % self.proc.pid)
            return False
        argv = self.argv()
        self.fatal = None
        self._tail.clear()
        self.log("[gui] starting: " + " ".join(argv))
        try:
            self.proc = subprocess.Popen(argv, cwd=runtime.install_root(), stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                         env=self.child_env(), encoding="utf-8", errors="replace", bufsize=1, creationflags=NO_WINDOW)
        except OSError as e:
            self.log("[gui] ERROR: could not start companion: %s" % e)
            self.proc = None
            return False
        threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        return True

    def _pump(self, proc):
        for line in proc.stdout:
            self.log_queue.put(line.rstrip("\n"))
            if self.log_file:
                write_gui_log(line, self.log_file)
            self._tail.append(line.rstrip("\n"))
        code = proc.wait()
        self.log("[gui] companion exited with code %s" % code)
        if code == companion.EXIT_NO_PORT:
            tail = list(self._tail)
            first = next((i for i, l in enumerate(tail) if "ERROR" in l), max(0, len(tail) - 10))
            msg = [l.split(" ", 1)[1] if l[:2].isdigit() and l[2:3] == ":" else l for l in tail[first:]]
            self.fatal = "\n".join(msg) or "companion could not start (exit code 3)"

    def stop(self):
        if not self.running():
            return False
        self.log("[gui] stopping companion (pid %d)" % self.proc.pid)
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        return True

    # ---- update (Gitea release feed, see updater.py) ----
    def _client(self, private=False):
        if private:
            c = plugins.first("update.client", self)         # a plug-in's own update source (None: not configured)
            if c is not None:
                return c
        return updater.Client(self.settings.get("update_base") or DEFAULT_UPDATE_BASE,
                              self.settings.get("update_token") or None)

    def check_update(self, quiet=False):
        """→ updater result dict (status available/current/no-asset/none) or None on error (logged)."""
        r = None
        try:
            r = plugins.first("update.check", self)          # a plug-in's own update source first (None: use the public one)
        except updater.UpdateError as e:
            self.log("[update] plug-in update source: %s - using the public channel" % e)
        try:
            if r is None:
                r = updater.check_for_update(prereleases=channel_prereleases(self.settings), client=self._client())
        except updater.UpdateError as e:
            self.update_info, self.update_error = None, str(e)
            self.log("[update] check failed: %s" % e)
            return None
        r = plugins.apply("update.result", r)
        self.update_info, self.update_error = r, None
        if not quiet or r["status"] != "current":
            self.log("[update] " + r["message"])
        return r

    def install_update(self, root=None, kind=None, progress=None):
        """Stop the companion, download + verify + swap. → relaunch argv, or None on error (logged)."""
        info = self.update_info
        if not info or info.get("status") != "available":
            self.log("[update] nothing to install")
            return None
        was_running = self.running()
        self.stop()
        try:
            argv = updater.install(info, root=root, kind=kind, client=self._client(bool(info.get("private"))),
                                   log=self.log, progress=progress)
        except updater.UpdateError as e:
            self.update_error = str(e)
            self.log("[update] ERROR: %s" % e)
            if was_running:
                self.start()
            return None
        if isinstance(argv, updater.DeferredUpdate):
            self.log("[update] " + tr("d.update_deferred"))
        else:
            self.log("[update] installed %s — restarting" % info["latest"])
        return argv

    # ---- GAME-FOLDERS ----
    @staticmethod
    def game_setting(game_id):
        """Setting behind a game's folder: war3_root for Warcraft III, hl_root (one GoldSrc folder) for everything else."""
        xg = plugins.game(game_id)
        return "war3_root" if game_id == "war3" else getattr(xg, "ROOT_SETTING", "hl_root") if xg is not None else "hl_root"

    def set_game_folder(self, game_id, path):
        key = self.game_setting(game_id)
        self.settings[key] = (path or "").strip()
        self._games_cache = None
        try:
            self.save_settings()
        except OSError as e:
            self.log("[gui] could not save settings: %s" % e)
        return key

    def reset_game_folder(self, game_id):
        return self.set_game_folder(game_id, "")

    def games_view(self, st):
        """-> (games, live). The running companion's list (status.json "games"); otherwise the same detection run
        locally (cached 20 s per settings)."""
        if st and st.get("games"):
            return st["games"], True
        key = (self.settings.get("hl_root", ""), self.settings.get("war3_root", ""), self.settings.get("war3_maps", ""),
               repr(sorted((k, str(v)) for k, v in self.settings.items() if k in plugins.settings_defaults())))
        cache = getattr(self, "_games_cache", None)
        if not cache or cache[0] != key or time.monotonic() - cache[1] > 20:
            try:
                plugins.call("log_dir", (self.settings.get("vrchat_log_dir") or "").strip() or None)
                g = games.local_view(key[0].strip() or None, key[1].strip() or None, key[2].strip() or None, plugin_settings=self.settings)
            except Exception as e:                                  # noqa: BLE001 - never break the GUI poll
                self.log("[gui] local game detection failed: %s" % e)
                g = []
            self._games_cache = cache = (key, time.monotonic(), g)
        return cache[2], False

    # ---- status ----
    def ports(self):
        return ports_from_args(self.argv()[1:])

    @staticmethod
    def fetch_status(port, timeout=STATUS_TIMEOUT_S):
        """→ ("gsvr", dict) | ("foreign", None) | ("slow", None) = the port answers but status.json timed out |
        (None, None) = nothing listening."""
        try:            # connect first (Windows needs ~2 s to report "refused" on loopback): no listener → None
            socket.create_connection(("127.0.0.1", port), timeout=2.5).close()
        except OSError:
            return None, None
        try:
            d = None
            for path in ("/gui/status.json", "/status.json"):    # GUI route (full, with paths); 404 / 403 = an older companion
                req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                             headers={"Host": "127.0.0.1", companion.GUI_HEADER: "1"})   # not world contact
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as r:
                        d = json.loads(r.read(1 << 20).decode("utf-8"))
                    break
                except urllib.error.HTTPError as e:
                    if e.code not in (403, 404) or path == "/status.json":   # older companion: 403 "world not allowed" outside an allowed world
                        raise
        except urllib.error.HTTPError:
            return "foreign", None
        except socket.timeout:
            return "slow", None
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), socket.timeout):
                return "slow", None
            return "foreign", None
        except (OSError, ValueError):
            return "foreign", None
        if isinstance(d, dict) and d.get("app") == companion.APP:
            return "gsvr", d
        return "foreign", None

    def status(self):
        """status.json of the GSVR companion (tries the candidate ports, last good one first) or None.
        Only a status with app == "gsvr-companion" is accepted; other answers mark that port as foreign."""
        ports = self.ports()
        if self.active_port in ports:
            ports.remove(self.active_port)
            ports.insert(0, self.active_port)
        slow = False
        for p in ports:
            kind, d = self.fetch_status(p)
            if kind == "gsvr":
                self.active_port = p
                self.foreign.discard(p)
                self._last_status, self._status_misses, self._last_ok_t = d, 0, time.monotonic()
                return d
            if kind == "slow" and p == self.active_port:
                slow = True                  # our companion is busy: not "another program", no other port to try
                break
            if kind in ("foreign", "slow"):
                self.foreign.add(p)
            else:
                self.foreign.discard(p)
        # one slow / missed poll keeps the last good status (the headline stays "Running"); STATUS_MISSES_MAX in a row -> None
        last = self._last_status
        self._status_misses += 1
        # a SLOW answer (the port accepts, the service is busy converting) never drops the status: the GUI shows "busy (last status N s old)" and keeps the
        # data until the next good poll; only a port that stops answering at all is given up after STATUS_MISSES_MAX polls
        if last is not None and (slow or (self._status_misses < STATUS_MISSES_MAX and self.running())):
            if self._status_misses in (1, 2, 5, 10) or self._status_misses % 30 == 0:
                self.log("[gui] status poll %s (%d in a row), keeping the last status" % ("slow" if slow else "missed", self._status_misses))
            return dict(last, _stale=self._status_misses, _age=int(time.monotonic() - (getattr(self, "_last_ok_t", None) or time.monotonic())))
        self.active_port = None
        self._last_status = None
        return None

    def answer_ask(self, key, yes):
        """MAP-RELAY ask mode: tell the companion the player's decision (POST /ask, custom header = no CSRF from a page)."""
        if self.active_port is None:
            return False
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/ask?sha=%s&answer=%s" % (self.active_port, key, "yes" if yes else "no"),
                                         data=b"", method="POST", headers={"Host": "127.0.0.1", "X-GSVR-Ask": "1"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status == 200
        except OSError:
            return False

    def ro_post(self, path):
        """Ragnarok build control in the running companion (POST /ro/install?dir=... | /ro/build_all | /ro/cancel; same header as rose_post)"""
        return self.rose_post(path)

    def game_pause(self, game_id, paused):
        """Games overview: POST /game/pause?game=<id>&paused=1|0 (GUI header = no CSRF from a page). -> parsed JSON or None."""
        if self.active_port is None:
            return None
        q = urllib.parse.urlencode({"game": game_id, "paused": "1" if paused else "0"})
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/game/pause?%s" % (self.active_port, q), data=b"", method="POST",
                                         headers={"Host": "127.0.0.1", companion.GUI_HEADER: "1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read(1 << 16).decode("utf-8", "replace"))
        except (OSError, ValueError):
            return None

    def conversion_speed(self, level):
        if level not in convert_speed.LEVELS and level != convert_speed.DEFAULT:
            return False
        if self.active_port is not None:
            try:
                req = urllib.request.Request("http://127.0.0.1:%d/conversion/speed?%s" %
                                             (self.active_port, urllib.parse.urlencode({"level": level})),
                                             data=b"", method="POST",
                                             headers={"Host": "127.0.0.1", companion.GUI_HEADER: "1"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    if not json.loads(r.read(4096)).get("ok"):
                        return False
            except (OSError, ValueError):
                return False
        self.settings["convert_speed"] = level
        try:
            self.save_settings()
        except OSError:
            return False
        return True

    def game_order(self, order):
        """Games list order = pre-conversion order: stored in gui.json and sent to the companion (POST /game/order, GUI header)"""
        self.settings["game_order"] = list(order)
        try:
            self.save_settings()
        except Exception:                                  # noqa: BLE001
            pass
        if self.active_port is None:
            return None
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/game/order?%s" % (self.active_port, urllib.parse.urlencode({"order": ",".join(order)})),
                                         data=b"", method="POST", headers={"Host": "127.0.0.1", companion.GUI_HEADER: "1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read(1 << 16).decode("utf-8", "replace"))
        except (OSError, ValueError):
            return None

    def save_import(self, path, slot):
        """GET /save/import?file=..&slot=.. (GUI header = no CSRF from a page): the companion converts the file and keeps it as the pending
        import the world pulls. -> (ok, parsed json | error text)."""
        if self.active_port is None:
            return False, "no companion"
        q = urllib.parse.urlencode({"file": path, "slot": slot})
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/save/import?%s" % (self.active_port, q),
                                         headers={"Host": "127.0.0.1", companion.GUI_HEADER: "1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return True, json.loads(r.read(1 << 16).decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            return False, e.read(512).decode("utf-8", "replace").strip()
        except (OSError, ValueError) as e:
            return False, str(e)

    def rose_post(self, path):
        """ROSE build control in the running companion (POST /rose/install?dir=... | /rose/build_all; custom header = no CSRF
        from a page). -> parsed JSON answer, or None when the companion is not reachable / refused."""
        if self.active_port is None:
            return None
        try:
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.active_port, path), data=b"", method="POST",
                                         headers={"Host": "127.0.0.1", "X-GSVR-Rose": "1"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except (OSError, ValueError):
            return None

    def rose_state(self):
        """GET /rose/state (GUI only, header X-GSVR-Rose): the companion's full ROSE build state incl. the install path
        (status.json carries a scrubbed copy). -> dict or None. Blocking: call it off the Tk thread."""
        if self.active_port is None:
            return None
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/rose/state" % self.active_port,
                                         headers={"Host": "127.0.0.1", "X-GSVR-Rose": "1"})
            with urllib.request.urlopen(req, timeout=5) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None

    def cache_dir(self):
        return cache_dir(self.settings.get("cache_dir", ""))

    def game_roots(self):
        try:
            return [g.get("root", "") for g in self.games_view(None)[0]]
        except Exception:                                           # noqa: BLE001
            return []

    def check_cache_choice(self, picked):
        """picked = folder from the dialog ("" = default) -> (final_dir, errors, warnings)."""
        final = cache_dir(picked)
        errs, warns = cachedir.validate(final, self.game_roots())
        return final, errs, warns

    def change_cache_dir(self, picked, move, progress=None, cancel=None):
        """Switch to `picked` ("" = default). move=True: copy the existing cache over first (verified, then the old files
        are deleted). The companion is stopped for that and restarted afterwards. -> (ok, old_dir, new_dir)."""
        old, new = self.cache_dir(), cache_dir(picked)
        was_running = self.running()
        if was_running:
            self.stop()
        ok = True
        if move and os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new)):
            self.log("[cache] moving %s -> %s" % (old, new))
            ok = cachedir.move_cache(old, new, progress=progress, cancel=cancel, log=self.log)[0]
        if ok:
            self.settings["cache_dir"] = picked
            try:
                self.save_settings()
            except OSError as e:
                self.log("[gui] could not save settings: %s" % e)
            self.log("[cache] cache folder is now %s" % self.cache_dir())
        if was_running:
            self.start()
        return ok, old, new

    def clear_cache(self, d=None):
        d = d or self.cache_dir()
        n = 0
        if os.path.isdir(d):
            for f in os.listdir(d):
                p = os.path.join(d, f)
                if os.path.isfile(p):
                    os.remove(p)
                    n += 1
        self.log("[gui] cache cleared (%d files) in %s" % (n, d))
        return n


def _mb(n):
    return ("%.1f MB" % (n / 1e6)) if n else ""


def _slot(d, name_key="map"):
    if not isinstance(d, dict) or d.get("state") in (None, "idle"):
        return "-"
    s = "%s — %s" % (d.get(name_key) or "?", d.get("state"))
    if d.get("state") == "ready":
        s += "  %s%s" % (_mb(d.get("size", 0)), ("  (%.2f s)" % d["seconds"]) if d.get("seconds") is not None else "")
    if d.get("error"):
        s += "  " + str(d["error"])
    return s


KINDS = ("map", "models", "hologram", "war3")


def fmt_eta(eta_s):
    """seconds left (-1 / None = unknown) -> "about 1 min left" / "40 s left" / "" (current language)"""
    return i18n.format_eta(eta_s)


def convert_summary(st):
    """status.json sched -> (text, pct, eta text) of the one honest line above the progress bars: how many workers really convert (pool + gtavc's own
    processes), for which games, how many packs wait and WHY nothing runs when nothing does; None when there is nothing to say."""
    sc = (st or {}).get("sched") or {}
    if not sc.get("enabled") or "running_n" not in sc:
        return None
    run, wait, paused = int(sc.get("running_n") or 0), int(sc.get("waiting_n") or 0), int(sc.get("paused_n") or 0)
    if not run and not wait and not paused:
        return None
    gp = ((st or {}).get("game_progress") or {}).get("games") or {}
    tot = rdy = 0
    eta = -1
    for v in gp.values():
        if isinstance(v, dict) and v.get("state") in ("building", "waiting", "waiting_world"):
            tot += int(v.get("total") or 0)
            rdy += int(v.get("ready") or 0)
            if isinstance(v.get("eta_s"), (int, float)):
                eta = max(eta, int(v["eta_s"]))
    pct = int(100 * rdy / tot) if tot else 0
    if run:
        by = sc.get("by_game") or {}
        games = ", ".join("%s %d" % (str(g).upper(), r["running"]) for g, r in sorted(by.items(), key=lambda kv: -kv[1].get("running", 0)) if r.get("running"))
        text = tr("conv.sum_run", run=run, cap=max(int(sc.get("cap") or 1), run), games=games, wait=wait + paused)
    else:
        hold = sc.get("hold") or {}
        why = next(iter(hold.values()), "")
        key = {"idle only": "idle", "idle": "idle", "world": "world", "world active": "world", "play": "play", "loading": "loading",
               "unowned": "unowned", "live request queued": "live"}.get(why, "")
        text = tr("conv.sum_wait", wait=wait + paused, why=tr("conv.why." + key) if key else (why or "-"))
    return text, pct, fmt_eta(eta if eta >= 0 else None)


def build_rows(st):
    """status.json "build" -> [(label, pct 0-100, eta text)] for the progress bars (empty list = idle / old companion).
    First the honest summary line (workers / queue / why idle), then only the jobs that REALLY convert: a job the scheduler holds
    (state waiting / paused) is no progress bar (it used to show as 'building 0 %' for hours)."""
    out = []
    summ = convert_summary(st)
    if summ is not None:
        out.append(summ)
    shown = 0
    for j in (st or {}).get("build") or ():
        if not isinstance(j, dict) or j.get("state", "building") != "building":
            continue
        if shown >= 6:
            break
        shown += 1
        what = tr("kind." + j["kind"]) if j.get("kind") in KINDS else str(j.get("kind") or "?")
        who = j.get("name") if j.get("kind") in ("map", "war3") else j.get("mod")
        try:
            pct = max(0, min(100, int(j.get("pct", 0))))
        except (TypeError, ValueError):
            pct = 0
        eta = j.get("eta_s")
        out.append(("%s: %s" % (what, who or "?"), pct, fmt_eta(eta if isinstance(eta, (int, float)) else None)))
    return out


def headline(st, running, fatal):
    """→ (lamp colour, one-line text) for the top of the window."""
    if running and st and st.get("_stale", 0) >= 3:           # 1-2 slow polls keep "Running" (hysteresis), more = busy
        return "orange", tr("head.busy", port=st.get("port", "?"), s=st.get("_age", 0))
    if running and st:
        return "green", tr("head.running", port=st.get("port", "?"))
    if running:
        return "orange", tr("head.starting")
    if fatal:
        return "red", tr("head.fatal")
    return "grey", tr("head.stopped")


def game_rows(gs):
    """games list (status.json "games") -> [(game_id, name, folder, source, found)] for the Spiele table."""
    rows = []
    for g in gs:
        if g.get("found"):
            folder = g.get("root", "")
            if g.get("version"):
                folder += "   " + tr("g.version", v=g["version"])
            if g.get("maps_root"):
                folder += "   " + tr("g.maps", p=g["maps_root"])
            if g.get("hint"):                              # e.g. a found IL2CPP Unity game: show the localized notice
                folder += "   - " + g["hint"]
        elif g.get("root"):
            folder = "%s - %s" % (g["root"], g.get("hint", ""))
        else:
            folder = tr("g.not_found", hint=g.get("hint") or "")
        rows.append((g.get("id", ""), g.get("name", "?"), folder, firstrun.how_text(g.get("source") or "none"),
                     bool(g.get("found"))))
    return rows


def part_label(key):
    """a gameprogress part key -> the localized label (generic gp.part.<key>, then a game name, else the key)."""
    for candidate in ("gp.part." + key, "game." + key):
        s = tr(candidate)
        if s != candidate:
            return s
    return key


def part_summary(parts):
    """'tracks 3/8 - cars 4/29' (localized labels, catalogue order as the companion sent it)"""
    out = []
    for k, v in (parts or {}).items():
        try:
            out.append("%s %d/%d" % (part_label(k), int(v[0]), int(v[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return " \u00b7 ".join(out)


def queue_order(st, settings_order=()):
    """the Games list order: gui.json (the GUI sends it to the companion, which also keeps <cache>/game_order.json), new games at the bottom"""
    base = list(settings_order or [])
    return base + [g for g in gamereg.ids() if g not in base]


def move_game(order, gid, delta):
    """-> the order with `gid` moved by delta places (clamped); drag & drop and the up / down buttons both use it"""
    order = list(order)
    if gid not in order:
        return order
    i = order.index(gid)
    j = max(0, min(len(order) - 1, i + delta))
    order.insert(j, order.pop(i))
    return order


def queue_rows(st, order, local_games=None, memory=None, running=True):
    """registry views in the player's order -> [dict] for the Games tab queue (every registry game has a row, found or not)"""
    views = {v["id"]: v for v in gamereg.view(st, local_games, memory, running)}
    gp = ((st or {}).get("game_progress") or {}).get("games") or {}
    out = []
    for gid in order:
        v = views.get(gid)
        if v is None:
            continue
        pct = int(round(100.0 * v["ready"] / v["total"])) if v["total"] else 0
        reg = gamereg.get(gid)
        row = gp.get(reg.progress[0]) or {}
        exp = int(row.get("expected_bytes") or 0) if reg.parts is None else 0
        v = dict(v, pct=pct, paused=v["state"] == "paused", row_id=reg.progress[0], expected=exp,
                 state_text=game_state_text(v), parts_text=part_summary(v["parts"])
                 + (" · not applicable %d" % len(row["not_applicable"]) if row.get("not_applicable") else ""))
        out.append(v)
    return out


def rose_status_text(st):
    """Status tab "ROSE Online" line: folder found / not found + build progress or "all zones ready" (status.json "rose" +
    "rose_build"; the GUI's own GET /rose/state copy "_rose_state" for the real folder path). "" = companion without ROSE."""
    rb = (st or {}).get("rose_build")
    if not isinstance(rb, dict):
        return ""
    full = (st or {}).get("_rose_state")
    full = full if isinstance(full, dict) else {}
    slot = (st or {}).get("rose") if isinstance((st or {}).get("rose"), dict) else {}
    install = full.get("install") or rb.get("install")
    if not rb.get("conv"):
        where = tr("rose.conv_missing")
    elif not install:
        where = tr("rose.no_folder")
    elif not rb.get("install_ok"):
        where = tr("rose.bad_folder", p=install, why=rb.get("install_reason") or "?")
    else:
        where = tr("rose.found", p=install)
    cur = rb.get("current") if isinstance(rb.get("current"), dict) else None
    packs = rb.get("packs") if isinstance(rb.get("packs"), dict) else {}
    if slot.get("state") == "building":
        prog = tr("rose.building", n=slot.get("name") or "?", pct=int(round(100 * float(slot.get("progress") or 0))))
        eta = fmt_eta(slot.get("eta_s") if isinstance(slot.get("eta_s"), (int, float)) else None)
        prog += ("  " + eta) if eta else ""
    elif cur:
        prog = tr("rose.building_bg", n=cur.get("name") or "?", pct=int(round(100 * float(cur.get("progress") or 0))))
        eta = fmt_eta(cur.get("eta_s") if isinstance(cur.get("eta_s"), (int, float)) else None)
        prog += ("  " + eta) if eta else ""
    elif slot.get("all_ready"):
        prog = tr("rose.all_ready")
    elif packs and rb.get("install_ok"):
        prog = tr("rose.some_ready", a=sum(1 for p in packs.values() if isinstance(p, dict) and p.get("state") == "fresh"),
                  b=len(packs))
    else:
        prog = ""
    queued = len(rb.get("queue") or ())
    if (slot.get("state") == "building" or cur) and queued:
        prog += tr("rose.queued", n=queued)
    return where + (" — " + prog if prog else "")


def game_state_text(v):
    """the one-line state of a registry view ("converting - 45 % - about 2 min left" only while a job really runs; a held game
    says WHY it waits: another game's world, the play heartbeat, a low disk)."""
    s = tr("gr.state." + v["state"])
    if v["state"] == "building":
        eta = fmt_eta(v["eta_s"] if v["eta_s"] >= 0 else None)
        if eta:
            s += " - " + eta
    elif v["state"] == "waiting_world":
        why = tr("gr.hold." + (v.get("hold") or "world"))
        if why != "gr.hold." + (v.get("hold") or "world"):
            s += " - " + why
    return s


def game_lines(v):
    """one registry view -> the uniform Status-tab lines: install, cache (real counts), converting now, last request, last error"""
    if v["found"]:
        inst = tr("gr.found", p=v["root"]) if v["root"] else tr("gr.found_nop")
    else:
        inst = tr("gr.notfound")
    lines = [(tr("gr.row.install"), inst)]
    if not v["found"]:
        return lines
    if v["total"]:
        cache = tr("gr.cache_line", ready=v["ready"], total=v["total"], size=cachedir.fmt_bytes(v["bytes"]))
    elif v["bytes"]:
        cache = cachedir.fmt_bytes(v["bytes"])
    else:
        cache = tr("gr.cache_none")
    lines.append((tr("gr.row.cache"), cache))
    if v["state"] == "building" and v["building"]:
        now = []
        for b in v["building"][:3]:
            now.append(tr("gr.now_line", item=tr(b["label"]), name=b["name"], pct=b["pct"]))
        lines.append((tr("gr.row.now"), "; ".join(now)))
    else:
        lines.append((tr("gr.row.now"), game_state_text(v)))
    last = v.get("last")
    if last:
        lines.append((tr("gr.row.last"), tr("gr.req_line", item=tr(last["label"]), name=last["name"], state=last["state"])
                      + (("  " + str(last["error"])) if last.get("error") else "")))
    else:
        lines.append((tr("gr.row.last"), tr("gr.no_request")))
    lines.append((tr("gr.row.error"), v["error"] or tr("gr.none")))
    return lines


def status_rows(st, foreign=(), memory=None, local_games=None, running=True):
    """status.json -> [(label, value)] for the Status tab: a common header (version, port, VRChat world, Untrusted URLs hint), then ONE uniform
    block per registry game (gamereg.view): install, cache x of y (real size), converting now, last request, last error."""
    notes = [(tr("row.note"), tr("v.foreign_port", p=p)) for p in sorted(foreign)]
    if st is None:
        return [(tr("row.companion"), tr("v.unreachable", ports=", ".join(map(str, companion.PORT_CANDIDATES))))] + notes
    rows = [(tr("row.companion"), "%s - %s" % (st.get("companion", "?"), st.get("state"))),
            (tr("row.port"), "127.0.0.1:%s" % st.get("port", "?")),
            (tr("gr.hdr.world"), "%s %s" % (st.get("world") or tr("v.no_world"),
                                              (tr("v.allowed") if st.get("world_ok") else tr("v.not_allowed")) if st.get("world") else "")),
            (tr("row.note"), tr("m.vrc_hint"))]
    if memory is not None:
        gamereg.note_requests(memory, st, time.time())
    for v in gamereg.view(st, local_games, memory, running):
        lines = game_lines(v)
        if v["id"] == "rose" and v["found"]:
            rt = rose_status_text(st)                      # the ROSE build detail (folder check, zone being built, queue) stays visible
            if rt:
                lines.append((tr("row.rose"), rt))
        rows.append((v["name"], "\n".join("%s: %s" % kv for kv in lines)))
    rows.extend(firstrun.plugin_progress_lines(st))                 # plug-in games: their background-build lines
    if st.get("log") is False:
        rows.append((tr("row.note"), tr("v.no_log")))
    elif st.get("log_ok") is False:
        rows.append((tr("row.warning"), logwatch.LOG_WARNING))
    return rows + notes


def describe(st, foreign=()):
    """Plain-text lines of status_rows (log / selftest)."""
    return ["%s: %s" % r for r in status_rows(st, foreign)]


# ===================================================================================================== GUI
def restart_argv(argv, advanced):
    """argv of the restarted GUI: a one-shot '--advanced' only when the player was in / asked for the Advanced view"""
    argv = [a for a in argv if a != "--advanced"]
    return argv + ["--advanced"] if advanced else argv


def relaunch_after_update(argv):
    """Start the replacement GUI after handing the single-instance lock over.

    `run_gui` is decorated: its lock is released only after it has fully returned. A
    replacement spawned before that point would be classified as a duplicate, try to
    focus the exiting owner and exit, leaving no window. Release first, then spawn.
    """
    instance_guard.release("gui")
    return updater.spawn_detached(argv, cwd=runtime.install_root())


@instance_guard.guarded("gui")
def run_gui(sim=None):
    """sim = gui_sim.Sim (demo / screenshots / timing harness): simulated controller, games, VRChat, no tray, no network"""
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    from tkinter import font as tkfont
    demo = os.environ.get("GSVR_UI_DEMO")
    if demo and sim is None:
        if demo.startswith("advanced") or demo == "simple":    # the whole window (both views) with simulated inputs
            import gui_sim
            sim = gui_sim.Sim(os.environ.get("GSVR_LANG", "en"), view="advanced" if demo.startswith("advanced") else "simple",
                              tab=os.environ.get("GSVR_UI_TAB", "worlds"), shot=os.environ.get("GSVR_UI_SHOT") or None)
        else:                                          # simple view states only: no settings, folders or network
            firstrun_ui.run_demo(demo, os.environ.get("GSVR_LANG", "en"), os.environ.get("GSVR_UI_SHOT") or None)
            return

    # Tk releases the GIL on every Tcl call and must win it back from the background scans (drive walk, Steam libraries, status
    # polls): with the default 5 ms switch interval one redraw of ~40 Tcl calls took 200+ ms while a scan ran = the window lagged
    # while dragged until the games were found. 1 ms keeps the main thread responsive; the scans barely slow down.
    sys.setswitchinterval(GIL_SWITCH_S)
    c = sim.controller if sim else Controller()
    if not sim:
        c.log_file = companion_log_path()
    i18n.set_lang((sim.lang if sim else None) or os.environ.get("GSVR_LANG") or i18n.resolve(c.settings.get("lang", "auto")))
    if not sim:
        threading.Thread(target=lambda: updater.cleanup_old(retries=20), daemon=True).start()   # *.gsvr-old of the last update
        threading.Thread(target=c.official_worlds, daemon=True).start()   # the (existing) world-list fetch, never on the Tk thread
    firstrun_ui.dpi_aware()                            # Windows: sharp text at 125-200 % (must run before the first Tk())
    root = tk.Tk()
    # every Tk callback error (button, link, after()) into gui.log + the Log tab; Tk's default prints to stderr = nowhere in GSVR.exe
    root.report_callback_exception = lambda *exc: log_exception(c, "tk callback", exc)
    ui_theme.set_window_icon(root)
    if sim:
        sim.attach(root)
    C = ui_theme.COL
    root_bg = C["bg"]
    root.configure(bg=root_bg)
    root.title("GSVR Companion %s" % VERSION)
    ui_theme.dark_title_bar(root)                      # Windows: dark caption in our palette (simple + Advanced view share this window)
    sc = min(3.0, max(1.0, ui_theme.scale(root)))      # the Advanced view's start size follows the display scaling (fonts do already)
    PX = lambda n: ui_theme.px(root, n)                # noqa: E731
    root.geometry("%dx%d" % (min(int(820 * sc), max(620, root.winfo_screenwidth() - 40)),
                             min(int(560 * sc), max(420, root.winfo_screenheight() - 110))))
    root.minsize(620, 420)
    UIF = ui_theme.family(root) or "Segoe UI"          # Segoe UI has no Japanese glyphs; cached (enumerating fonts is slow on Windows)
    for fname in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkTooltipFont"):
        try:
            tkfont.nametofont(fname).configure(family=UIF)
        except tk.TclError:
            pass
    ui_theme.apply_ttk(root, UIF)                      # the Advanced view in the same dark design system as the simple view
    MUTED, BAD, MONO = C["muted"], C["bad"], ui_theme.mono(root)
    ui_q = queue.Queue()                 # Tk may only be touched from the main thread → background results go here

    def bg(fn):                          # run blocking actions off the UI thread
        threading.Thread(target=fn, daemon=True).start()

    def start_bg():
        """start the companion off the Tk thread: argv() may fetch the world list (first call) and Popen takes 50-500 ms on Windows
        (virus scan) - on the Tk thread that froze the window while it was dragged in the first seconds"""
        bg(lambda: (c.start(), ui_q.put(("refresh", None))))

    def scrollable(tab_title, padding):
        """Add a scrollable tab to the notebook: Canvas + vertical Scrollbar + inner Frame (width follows the canvas).
        Mouse wheel (Windows/macOS <MouseWheel>, Linux <Button-4/5>) only while the pointer is over this tab. -> inner frame"""
        outer = ttk.Frame(nb)
        nb.add(outer, text=tab_title)
        cv = tk.Canvas(outer, highlightthickness=0, borderwidth=0,
                       background=ttk.Style().lookup("TFrame", "background") or root.cget("background"))
        vs = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=vs.set)
        cv.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)
        inner = ttk.Frame(cv, padding=padding)
        win = cv.create_window(0, 0, window=inner, anchor="nw")

        def fit(_e=None):
            cv.itemconfigure(win, width=cv.winfo_width(), height=max(inner.winfo_reqheight(), cv.winfo_height()))
            cv.configure(scrollregion=(0, 0, cv.winfo_width(), max(inner.winfo_reqheight(), cv.winfo_height())))
        cv.bind("<Configure>", fit)
        inner.bind("<Configure>", fit)

        def wheel(e):
            if inner.winfo_reqheight() <= cv.winfo_height():
                return
            if getattr(e, "num", 0) == 4:
                d = -1
            elif getattr(e, "num", 0) == 5:
                d = 1
            elif sys.platform == "darwin":
                d = -int(e.delta) or 0               # macOS: small deltas (1..N), no /120
            else:
                d = -int(e.delta / 120)
            if d:
                cv.yview_scroll(d, "units")

        def over(_e=None):
            root.bind_all("<MouseWheel>", wheel)
            root.bind_all("<Button-4>", wheel)
            root.bind_all("<Button-5>", wheel)

        def leave(e=None):
            try:
                w = outer.winfo_containing(*outer.winfo_pointerxy())
            except Exception:                        # noqa: BLE001
                w = None
            while w is not None and w is not outer:
                w = w.master
            if w is None:                            # really left the tab (not just entered a child)
                root.unbind_all("<MouseWheel>")
                root.unbind_all("<Button-4>")
                root.unbind_all("<Button-5>")
        outer.bind("<Enter>", over)
        outer.bind("<Leave>", leave)
        inner.scroll_canvas = cv
        inner.scroll_bar = vs
        inner.tab = outer          # the notebook child: select / hide by this, not by the inner frame (0.9.40 audit)
        return inner

    # ---- top: big Start/Stop + headline ----
    top = ttk.Frame(root, padding=(PX(16), PX(14), PX(16), PX(10)))
    top.pack(fill="x")
    btn_toggle = ttk.Button(top, text=tr("m.start"), width=9, style="Primary.TButton")
    btn_toggle.pack(side="left")
    lamp = tk.Label(top, text="\u25cf", fg=ui_theme.LIGHTS["grey"], bg=root_bg, font=(UIF, 20))
    lamp.pack(side="left", padx=(PX(14), PX(4)))
    head_lbl = tk.Label(top, text=tr("head.stopped"), font=(UIF, 13, "bold"), anchor="w", bg=root_bg, fg=C["text"])
    head_lbl.pack(side="left", fill="x", expand=True)
    lang_var = tk.StringVar(value=i18n.LANG_NAMES[i18n.lang()])
    lang_cb = ttk.Combobox(top, textvariable=lang_var, values=[i18n.LANG_NAMES[l] for l in i18n.UI_LANGS], state="readonly", width=9)
    lang_cb.pack(side="right")
    ttk.Label(top, text=tr("m.language") + ": ", style="Muted.TLabel").pack(side="right")
    btn_easy = ttk.Button(top, text=tr("fr.easy"), style="Link.TButton")     # back to the simple view
    btn_easy.pack(side="right", padx=(0, PX(14)))
    speed_row = ttk.Frame(root, padding=(PX(16), 0))
    speed_row.pack(fill="x")
    ttk.Label(speed_row, text=tr("speed.title")).pack(side="left")
    speed_choices = (convert_speed.DEFAULT,) + convert_speed.LEVELS
    speed_var = tk.StringVar(value=tr("speed." + c.settings["convert_speed"]))
    speed_box = ttk.Combobox(speed_row, state="readonly", width=22, textvariable=speed_var,
                             values=[tr("speed." + v) for v in speed_choices])
    speed_box.pack(side="left", padx=PX(8))
    speed_badge = ttk.Label(speed_row, text=tr("speed.badge") if c.settings["convert_speed"] == "max" else "")
    speed_badge.pack(side="left")
    speed_notice = {"game": False, "pending": False}

    def speed_select(level):
        if speed_notice["pending"]:
            return
        if level == "max" and c.settings["convert_speed"] != "max":
            if not messagebox.askyesno(tr("speed.title"), tr("speed.warning"), parent=root):
                speed_var.set(tr("speed." + c.settings["convert_speed"]))
                return
        speed_notice["pending"] = True
        bg(lambda: ui_q.put(("conversion_speed", (level, c.conversion_speed(level)))))

    speed_box.bind("<<ComboboxSelected>>", lambda e: speed_select(speed_choices[speed_box.current()]))
    speed_back = ttk.Button(speed_row, text=tr("speed.back"), command=lambda: speed_select(convert_speed.DEFAULT))
    speed_back.pack(side="right")

    def speed_status(st):
        info = (st or {}).get("conversion") or {}
        level = info.get("speed", c.settings["convert_speed"])
        speed_var.set(tr("speed." + level))
        speed_badge.configure(text=tr("speed.badge") if level == "max" else "")
        tray.speed = level
        running = level == "max" and bool(info.get("game_running"))
        if running and not speed_notice["game"]:
            speed_notice["game"] = True
            if messagebox.askyesno(tr("speed.title"), tr("speed.game"), parent=root):
                speed_select("balanced")
        elif not running:
            speed_notice["game"] = False

    top_line = tk.Frame(root, bg=C["line"], height=1)

    # ---- update banner (hidden until an update is found) ----
    banner = tk.Frame(root, background=C["panel"], padx=PX(12), pady=PX(7), highlightthickness=1, highlightbackground=C["line"])
    banner_lbl = tk.Label(banner, text="", background=C["panel"], foreground=C["text"], anchor="w", justify="left", font=(UIF, 10))
    banner_lbl.pack(side="left", fill="x", expand=True)
    btn_install = ttk.Button(banner, text=tr("d.install"))
    btn_install.pack(side="right")

    # ---- build progress (hidden while idle): one bar per running converter job (status.json "build") ----
    prog_frame = ttk.Frame(root, padding=(PX(10), PX(4), PX(10), PX(2)))
    prog_widgets = []                                        # (label, bar, pct/eta label)

    nb = ttk.Notebook(root)
    top_line.pack(fill="x")
    nb.pack(fill="both", expand=True, padx=PX(12), pady=(PX(8), PX(12)))

    def show_build(rows):
        while len(prog_widgets) < len(rows):
            lb = ttk.Label(prog_frame, width=34, anchor="w")
            bar = ttk.Progressbar(prog_frame, orient="horizontal", mode="determinate", maximum=100, length=260)
            tx = ttk.Label(prog_frame, width=24, anchor="w")
            i = len(prog_widgets)
            lb.grid(row=i, column=0, sticky="w")
            bar.grid(row=i, column=1, sticky="we", padx=8, pady=1)
            tx.grid(row=i, column=2, sticky="w")
            prog_widgets.append((lb, bar, tx))
        prog_frame.columnconfigure(1, weight=1)
        for i, (lb, bar, tx) in enumerate(prog_widgets):
            if i < len(rows):
                lb.configure(text=rows[i][0])
                bar.configure(value=rows[i][1])
                tx.configure(text=("%d %%  %s" % (rows[i][1], rows[i][2])).strip())
                lb.grid()
                bar.grid()
                tx.grid()
            else:
                lb.grid_remove()
                bar.grid_remove()
                tx.grid_remove()
        if rows:
            if not prog_frame.winfo_ismapped():
                prog_frame.pack(fill="x", padx=8, before=nb)
        else:
            prog_frame.pack_forget()

    # ---- Worlds tab: one row per GSVR world (traffic light, state, Open world, Help + a one-line hint) ----
    wd_tab = scrollable(tr("tab.worlds"), PX(14))
    ttk.Label(wd_tab, text=tr("w.title"), style="Head.TLabel").grid(row=0, column=0, sticky="w")
    wd_frame = ttk.Frame(wd_tab)
    wd_frame.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
    wd_tab.columnconfigure(0, weight=1)
    wd_state = {"sig": None}

    def worlds_draw(st=None):
        st = st if st is not None else last_status.get("st")
        gs = (gm_state.get("val") or ([], False))[0]
        rows = firstrun.world_rows(firstrun.entries_from_view(gs, rose_found["path"], ro_found["path"]), st, c.running())
        sig = [(r["key"], r["light"], r["state"], r["hint"], r["can_open"], r["can_rebuild"]) for r in rows]
        if sig == wd_state["sig"]:
            return
        wd_state["sig"] = sig
        for w in wd_frame.winfo_children():
            w.destroy()
        for i, r in enumerate(rows):                         # one dark card per world (same panel/line colours as the simple view)
            card = tk.Frame(wd_frame, bg=C["panel"], highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["line"])
            card.grid(row=i, column=0, sticky="we", pady=(0, PX(8)))
            cell = ttk.Frame(card, style="Panel.TFrame", padding=(PX(12), PX(10)))
            cell.pack(fill="x")
            wd_frame.columnconfigure(0, weight=1)
            tk.Label(cell, text="\u25cf", fg=ui_theme.LIGHTS[r["light"]], bg=C["panel"], font=(UIF, 18)).grid(
                row=0, column=0, rowspan=2, padx=(0, PX(10)), sticky="n")
            ttk.Label(cell, text=r["name"], style="PanelName.TLabel", wraplength=PX(330), justify="left").grid(row=0, column=1, sticky="w")
            ttk.Label(cell, text=r["state"], style="Panel.TLabel").grid(row=0, column=2, sticky="w", padx=PX(12))
            bf = ttk.Frame(cell, style="Panel.TFrame")
            bf.grid(row=0, column=3, sticky="e")
            cell.columnconfigure(2, weight=1)
            if r["can_open"]:
                ttk.Button(bf, text=tr("w.open"), command=lambda u=r["url"]: firstrun_ui.open_world(root, u)).pack(side="left")
                ttk.Button(bf, text=tr("fr.copy_link"), command=lambda u=r["url"]: firstrun_ui.copy_to_clipboard(root, u)).pack(side="left", padx=4)
            if r["can_rebuild"]:
                ttk.Button(bf, text=tr("w.rebuild"), command=lambda p=r["rebuild"]: bg(lambda: c.rose_post(p))).pack(side="left", padx=(0, 4))
            if r["help"]:
                ttk.Button(bf, text=tr("w.help"), command=lambda k=r["help"]: firstrun_ui.help_dialog(root, k)).pack(side="left")
            ttk.Label(cell, text=r["hint"], style="PanelMuted.TLabel" if r["light"] != "red" else "PanelBad.TLabel", wraplength=PX(620),
                      justify="left").grid(row=1, column=1, columnspan=3, sticky="w", pady=(PX(2), 0))

    # ---- Status tab ----
    st_tab = scrollable(tr("tab.status"), PX(14))
    fatal_lbl = tk.Label(st_tab, text="", fg=BAD, bg=root_bg, justify="left", anchor="w", font=(MONO, 9, "bold"))
    fatal_lbl.grid(row=0, column=0, columnspan=2, sticky="we")
    rows_frame = ttk.Frame(st_tab)
    rows_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(6, 0))
    row_widgets = []
    req_memory = gamereg.load_memory(c.cache_dir())            # gamereg.note_requests: the world's latest request per game (kept across restarts)
    mem_saved = {"sig": None}
    ttk.Label(st_tab, text=tr("m.vrc_hint"),
              foreground=MUTED).grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))
    st_upd = ttk.Frame(st_tab)                               # always visible (the Settings tab can be taller than the window)
    st_upd.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
    ttk.Label(st_upd, text=tr("m.version", v=VERSION) + about_suffix(), foreground=MUTED).pack(side="left", padx=(0, 10))
    st_btn_check = ttk.Button(st_upd, text=tr("m.check_updates"), command=lambda: check_now())
    st_btn_check.pack(side="left")
    st_tab.columnconfigure(0, weight=1)
    st_tab.rowconfigure(1, weight=1)

    def show_rows(rows):
        while len(row_widgets) < len(rows):
            i = len(row_widgets)
            k = ttk.Label(rows_frame, font=(UIF, 10, "bold"))
            v = ttk.Label(rows_frame, wraplength=560, justify="left")
            k.grid(row=i, column=0, sticky="nw", padx=(0, 12), pady=2)
            v.grid(row=i, column=1, sticky="nw", pady=2)
            row_widgets.append((k, v))
        for i, (k, v) in enumerate(row_widgets):
            if i < len(rows):
                k.configure(text=rows[i][0])
                v.configure(text=rows[i][1])
            else:
                k.configure(text="")
                v.configure(text="")

    # ---- Spiele tab (GAME-FOLDERS): game | folder | source | Aendern... / Zuruecksetzen ----
    gm_tab = scrollable(tr("tab.games"), PX(14))
    gm_tab_scroll = gm_tab.scroll_bar
    #                                   # 2nd tab (Status first); insert(1, …) needs an existing tab 1
    gm_frame = ttk.Frame(gm_tab)
    gm_frame.grid(row=1, column=0, sticky="nsew")
    gm_note = ttk.Label(gm_tab, text="", foreground=MUTED, wraplength=700, justify="left")
    gm_note.grid(row=2, column=0, sticky="w", pady=(8, 0))
    ttk.Label(gm_tab, text=tr("g.legal"),
              foreground=MUTED, wraplength=700, justify="left").grid(row=3, column=0, sticky="w", pady=(4, 0))
    gm_tab.columnconfigure(0, weight=1)

    # ---- Games overview: per-game conversion progress (status.json "game_progress", gameprogress.py) ----
    gp_box = ttk.LabelFrame(gm_tab, text=tr("gp.title"), padding=PX(10))
    gp_box.grid(row=0, column=0, sticky="ew", pady=(0, PX(10)))
    gp_box.columnconfigure(0, weight=1)
    ttk.Label(gp_box, text=tr("gp.help") + "  " + tr("gr.order_help"), foreground=MUTED, wraplength=700, justify="left").grid(
        row=0, column=0, columnspan=6, sticky="w")
    ttk.Label(gp_box, text=tr("gp.order_hint"), foreground=MUTED, wraplength=700, justify="left").grid(
        row=1, column=0, columnspan=6, sticky="w", pady=(PX(2), 0))
    gp_rows_frame = ttk.Frame(gp_box)
    gp_rows_frame.grid(row=2, column=0, columnspan=6, sticky="ew", pady=(PX(6), 0))
    gp_rows_frame.columnconfigure(1, weight=1)
    gp_state = {"sig": None, "order": None}

    def gp_failed_dialog(name, items):
        win = tk.Toplevel(root)
        win.title(tr("gp.failed_title", game=name))
        win.configure(background=root_bg)
        ttk.Label(win, text=tr("gp.failed_title", game=name), font=(UIF, 11, "bold")).pack(anchor="w", padx=PX(12), pady=(PX(10), PX(4)))
        txt = tk.Text(win, width=78, height=min(18, max(4, len(items) + 1)), wrap="word", font=(UIF, 10))
        txt.pack(fill="both", expand=True, padx=PX(12))
        txt.insert("1.0", "\n".join(tr("gp.failed_line", name=f.get("name") or "?", reason=f.get("reason") or "?")
                                    for f in items) or tr("gp.failed_empty"))
        txt.configure(state="disabled")
        ttk.Button(win, text=tr("gp.close"), command=win.destroy).pack(anchor="e", padx=PX(12), pady=PX(10))

    def gp_toggle(game_id, paused):
        def work():
            r = c.game_pause(game_id, not paused)          # paused -> Convert now, running -> Pause
            ui_q.put(("game_pause", (game_id, r)))
        bg(work)

    def gp_order_now(st):
        return queue_order(st, c.settings.get("game_order") or ())

    def gp_set_order(order):
        def work():
            c.game_order(order)
        gp_state["sig"] = None
        gp_state["order"] = list(order)
        show_game_progress()
        bg(work)

    def show_game_progress(st=None):
        st = st if st is not None else last_status.get("st")
        if st is not None and not gp_state.get("sent") and c.settings.get("game_order"):
            gp_state["sent"] = True                              # the companion follows the player's saved order from its first status on
            bg(lambda: c.game_order(list(c.settings.get("game_order") or [])))
        gs = (gm_state.get("val") or ([], False))[0]
        order = gp_state.get("order") or gp_order_now(st)
        rows = queue_rows(st, order, gs, req_memory, c.running() and st is not None)
        gp_box.grid()
        sig = [(r["id"], r["found"], r["ready"], r["total"], r["state"], r["eta_s"], r["bytes"], r["expected"], r["failed_n"], r["parts_text"]) for r in rows]
        if sig == gp_state["sig"] and not gp_state.get("drag"):
            return
        gp_state["sig"] = sig
        gp_state["rows"] = [r["id"] for r in rows]
        for w in gp_rows_frame.winfo_children():
            w.destroy()
        names = []
        for i, r in enumerate(rows):
            gid = r["id"]
            nm = ttk.Label(gp_rows_frame, text="\u2630 " + r["name"], font=(UIF, 10, "bold"), cursor="fleur")
            nm.grid(row=i * 2, column=0, sticky="nw", padx=(0, PX(10)), pady=(PX(3), 0))
            names.append(nm)
            nm.bind("<ButtonPress-1>", lambda e, g=gid: gp_state.update(drag=g))
            nm.bind("<ButtonRelease-1>", lambda e, g=gid: gp_drop(g, e))
            if r["found"]:
                bar = ttk.Progressbar(gp_rows_frame, orient="horizontal", mode="determinate", maximum=100, value=r["pct"], length=200)
                bar.grid(row=i * 2, column=1, sticky="we", padx=(0, PX(8)), pady=(PX(3), 0))
                ttk.Label(gp_rows_frame, text=tr("gp.ready", ready=r["ready"], total=r["total"]) if r["total"] else "").grid(
                    row=i * 2, column=2, sticky="w", padx=(0, PX(8)))
                if r["failed_n"]:
                    ttk.Button(gp_rows_frame, text=tr("gp.failed", n=r["failed_n"]), style="Link.TButton",
                               command=lambda n=r["name"], f=r["failed_items"]: gp_failed_dialog(n, f)).grid(
                        row=i * 2, column=3, sticky="w", padx=(0, PX(8)))
                ttk.Button(gp_rows_frame, text=tr("gp.convert") if r["paused"] else tr("gp.pause"),
                           command=lambda g=r["row_id"], p=r["paused"]: gp_toggle(g, p)).grid(row=i * 2, column=5, sticky="e")
            ttk.Button(gp_rows_frame, text="\u25b2", width=3, command=lambda g=gid: gp_set_order(move_game([x["id"] for x in rows], g, -1))
                       ).grid(row=i * 2, column=6, padx=(PX(6), 0))
            ttk.Button(gp_rows_frame, text="\u25bc", width=3, command=lambda g=gid: gp_set_order(move_game([x["id"] for x in rows], g, 1))
                       ).grid(row=i * 2, column=7)
            sub = r["state_text"]
            if r["found"] and r["parts_text"]:
                sub = r["parts_text"] + "   " + sub
            if r["found"] and r["expected"]:
                sub += "   " + tr("gr.cache_expected", size=cachedir.fmt_bytes(r["expected"]))
            ttk.Label(gp_rows_frame, text=sub, foreground=MUTED, wraplength=620, justify="left").grid(
                row=i * 2 + 1, column=0, columnspan=6, sticky="w", pady=(0, PX(3)))
        gp_state["names"] = names
        gp_rows_frame.columnconfigure(1, weight=1)

    def gp_drop(gid, e):
        """drag & drop: release over another row's name -> the dragged game takes that place"""
        gp_state["drag"] = None
        names, ids = gp_state.get("names") or [], gp_state.get("rows") or []
        y = e.widget.winfo_pointery() - gp_rows_frame.winfo_rooty()
        target = None
        for i, w in enumerate(names):
            if w.winfo_y() <= y < w.winfo_y() + max(w.winfo_height(), PX(24)) + PX(12):
                target = i
        if target is not None and gid in ids and ids[target] != gid:
            gp_set_order(move_game(ids, gid, target - ids.index(gid)))

    # ---- save backup / import (saveio.py, docs/save_import_export.md of the world repo) ----
    sv_box = ttk.LabelFrame(gm_tab, text=tr("sv.box"), padding=PX(10))
    sv_box.grid(row=6, column=0, sticky="ew", pady=(12, 0))
    ttk.Label(sv_box, text=tr("sv.help"), foreground=MUTED, wraplength=700, justify="left").grid(row=0, column=0, columnspan=4, sticky="w")
    sv_slot = tk.StringVar(value="1")
    ttk.Label(sv_box, text=tr("sv.slot")).grid(row=1, column=0, sticky="w", pady=(8, 0))
    ttk.Combobox(sv_box, textvariable=sv_slot, values=("1", "2", "3"), width=3, state="readonly").grid(row=1, column=1, sticky="w", pady=(8, 0), padx=(6, 12))
    sv_msg = ttk.Label(sv_box, text="", foreground=MUTED, wraplength=700, justify="left")
    sv_msg.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def sv_save_dir():
        return companion.default_save_dir()

    def sv_pick():
        if c.active_port is None:
            sv_msg.configure(text=tr("sv.nocomp"))
            return
        p = filedialog.askopenfilename(title=tr("sv.pick_title"), initialdir=sv_save_dir() if os.path.isdir(sv_save_dir()) else None,
                                       filetypes=[("GSVR / GoldSrc", "*.gsvrsave *.sav"), ("*", "*")])
        if not p:
            return
        ok, d = c.save_import(p, sv_slot.get())
        if ok and isinstance(d, dict):
            sv_msg.configure(text=tr("sv.ready", game=d.get("game", "?"), slot=d.get("slot", "?"), len=d.get("len", 0)))
        else:
            sv_msg.configure(text=tr("sv.failed", why=str(d)[:200]))

    def sv_open_folder():
        d = sv_save_dir()
        os.makedirs(d, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(d)                                             # noqa: S606 (local folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", d])
    ttk.Button(sv_box, text=tr("sv.pick"), command=sv_pick).grid(row=1, column=2, sticky="w", pady=(8, 0))
    ttk.Button(sv_box, text=tr("sv.folder"), command=sv_open_folder).grid(row=1, column=3, sticky="w", pady=(8, 0), padx=(8, 0))

    # ---- game modules (modules.py, docs/design/companion_modules.md): version / update / rollback per module; off by default ----
    mod_box = ttk.LabelFrame(gm_tab, text="Module (experimentell)", padding=PX(10))
    mod_box.grid(row=5, column=0, sticky="ew", pady=(12, 0))          # below the folder box (both sat on row 3)
    mod_on = tk.BooleanVar(value=modules.enabled())
    mod_info = {"avail": {}, "msg": ""}

    def mod_toggle():
        try:
            modules.set_enabled(mod_on.get())
            mod_info["msg"] = "Gespeichert. Companion und App neu starten, damit es gilt."
        except modules.ModuleError as e:
            mod_on.set(modules.enabled())
            mod_info["msg"] = "Nicht gespeichert: %s" % e
        mod_draw()

    def mod_work(kind, name):
        def work():
            st = modules.Store()
            try:
                if kind == "check":
                    r = st.check(name)
                    ui_q.put(("modules", ("check", name, r["message"], r)))
                elif kind == "install":
                    v = st.install(name)
                    ui_q.put(("modules", ("done", name, "%s installiert - Neustart n\u00f6tig" % v, None)))
                elif kind == "rollback":
                    v = st.rollback(name)
                    ui_q.put(("modules", ("done", name, "zur\u00fcck auf %s - Neustart n\u00f6tig" % v, None)))
                else:
                    st.disable(name)
                    ui_q.put(("modules", ("done", name, "eingebaute Version beim n\u00e4chsten Start", None)))
            except modules.ModuleError as e:
                ui_q.put(("modules", ("done", name, "Fehler: %s" % e, None)))
        bg(work)

    def mod_done(val):
        kind, name, msg, info = val
        mod_info["msg"] = "%s: %s" % (name, msg)
        if kind == "check":
            mod_info["avail"][name] = info
        else:
            mod_info["avail"].pop(name, None)
        mod_draw()

    def mod_draw():
        for w in mod_box.winfo_children():
            w.destroy()
        ttk.Checkbutton(mod_box, text="Module verwenden (signierte Zusatzpakete von GitHub; sonst l\u00e4uft die eingebaute Version)",
                        variable=mod_on, command=mod_toggle).grid(row=0, column=0, columnspan=6, sticky="w")
        for i, h in enumerate(("Modul", "L\u00e4uft", "Installiert", "Verf\u00fcgbar", "")):
            ttk.Label(mod_box, text=h, font=(UIF, 10, "bold")).grid(row=1, column=i, sticky="w", padx=(0, 10))
        for i, r in enumerate(modules.rows(), 2):
            av = mod_info["avail"].get(r["name"]) or {}
            ttk.Label(mod_box, text=r["title"]).grid(row=i, column=0, sticky="w", padx=(0, 10))
            ttk.Label(mod_box, text=r["running"]).grid(row=i, column=1, sticky="w", padx=(0, 10))
            ttk.Label(mod_box, text=r["installed"] + (" (Vorg\u00e4nger %s)" % r["previous"] if r["previous"] else "")).grid(
                row=i, column=2, sticky="w", padx=(0, 10))
            ttk.Label(mod_box, text=(av.get("version") or "-") if av.get("status") != "incompatible" else "App-Update n\u00f6tig").grid(
                row=i, column=3, sticky="w", padx=(0, 10))
            bf = ttk.Frame(mod_box)
            bf.grid(row=i, column=4, sticky="e")
            ttk.Button(bf, text="Suchen", command=lambda n=r["name"]: mod_work("check", n)).pack(side="left")
            ttk.Button(bf, text="Aktualisieren", command=lambda n=r["name"]: mod_work("install", n),
                       state="normal" if av.get("status") == "available" else "disabled").pack(side="left", padx=(4, 0))
            ttk.Button(bf, text="Zur\u00fcck auf %s" % (r["previous"] or "-"), command=lambda n=r["name"]: mod_work("rollback", n),
                       state="normal" if r["can_rollback"] else "disabled").pack(side="left", padx=(4, 0))
            if r["error"]:
                ttk.Label(mod_box, text="eingebaute/vorherige Version aktiv: " + r["error"], foreground=BAD, wraplength=620,
                          justify="left").grid(row=i + 1, column=0, columnspan=6, sticky="w")
        ttk.Label(mod_box, text=mod_info["msg"], foreground=MUTED).grid(row=99, column=0, columnspan=6, sticky="w", pady=(4, 0))
    mod_draw()
    gm_state = {"rows": None, "val": None}
    ROSE_HOW = {"registry": "registry", "steam": "steam", "common folder": "common", "drive scan": "scan", "configured": "configured"}

    def rose_row():
        """-> ("rose", "ROSE Online", folder, source, found) for the Spiele table (detection runs off the Tk thread)."""
        if rose_found["path"]:
            return ("rose", tr("game.rose"), rose_found["path"], firstrun.how_text(ROSE_HOW.get(rose_found["how"], "none")), True)
        if rose_found["busy"]:
            return ("rose", tr("game.rose"), tr("g.searching"), "-", True)
        typed = rose_var.get().strip()
        if typed:
            return ("rose", tr("game.rose"), tr("g.rose_invalid", p=typed), firstrun.how_text("configured"), False)
        return ("rose", tr("game.rose"), tr("g.hint_rose"), "-", False)

    def rose_change():
        d = filedialog.askdirectory(initialdir=rose_var.get() or None, title=tr("fr.pick_title", game=tr("game.rose")))
        if not d:
            return

        def work():
            ok, why = rosefind.check(d)
            ui_q.put(("rose_picked", (d, ok, why)))
        bg(work)

    def rose_reset():
        rose_set("")
        rose_detect()

    # ---- Ragnarok Online row (iRO client folder with data.grf; same flow as the ROSE row, own setting ro_install) ----
    ro_found = {"path": "", "how": "", "busy": False, "gen": 0}     # gen: a scan started before a folder pick must not undo the pick

    def ro_row():
        if ro_found["path"]:
            return ("ro", tr("game.ro"), ro_found["path"], firstrun.how_text(ROSE_HOW.get(ro_found["how"], "none")), True)
        if ro_found["busy"]:
            return ("ro", tr("game.ro"), tr("g.searching"), "-", True)
        typed = c.settings.get("ro_install", "").strip()
        if typed:
            return ("ro", tr("game.ro"), tr("g.ro_invalid", p=typed), firstrun.how_text("configured"), False)
        return ("ro", tr("game.ro"), tr("g.hint_ro"), "-", False)

    def ro_apply(path):
        bg(lambda: c.ro_post("/ro/install?dir=" + urllib.parse.quote(path or "")))

    def ro_set(path):
        c.settings.update(ro_install=path)
        try:
            c.save_settings()
        except OSError as e:
            c.log("[gui] could not save settings: %s" % e)
        if c.running():
            ro_apply(path)
        ro_found.update(path="", how="")

    def ro_redraw(ask=True):
        """the Spiele table + the Worlds tab follow the RO row at once (owner 2026-11-25: a picked folder only showed up after a
        second search); without a games list yet, ask for one (it draws both)"""
        gm_state["rows"] = None
        wd_state["sig"] = None
        if gm_state["val"] is not None:
            show_games(gm_state["val"])
        elif ask:
            bg(lambda st=last_status.get("st"): ui_q.put(("games", c.games_view(st))))

    def ro_detect():
        ro_found["gen"] += 1
        ro_found["busy"] = True
        gen = ro_found["gen"]
        ro_redraw(ask=False)                           # 'Searching ...' now, not the old row until the slow drive scan is over

        def work():
            ui_q.put(("ro_found", (gen, rofind.find(configured=c.settings.get("ro_install", "").strip() or None, with_reasons=True))))
        bg(work)

    def ro_picked(d):
        """a checked folder pick: saved, sent to the running companion and shown in the row NOW - no rescan (the drive scan of
        rofind.find takes seconds and used to keep the old row until it was over)"""
        ro_set(d)
        ro_found["gen"] += 1                           # a scan still running from before the pick is ignored
        ro_found.update(path=d, how="configured", busy=False)
        ro_redraw()

    def ro_change():
        d = filedialog.askdirectory(initialdir=c.settings.get("ro_install", "") or None, title=tr("fr.pick_title", game=tr("game.ro")))
        if not d:
            return

        def work():
            ok, why = rofind.check(d)
            if not ok:                                     # the pick may be the parent of the client folder
                for q in rofind.rosefind.child_dirs(d):
                    ok2, _w = rofind.check(q)
                    if ok2:
                        d2, ok, why = q, True, ""
                        break
                else:
                    d2 = d
            else:
                d2 = d
            ui_q.put(("ro_picked", (d2, ok, why)))
        bg(work)

    def ro_reset():
        ro_set("")
        ro_detect()

    def game_changed(gid, path):
        key = c.set_game_folder(gid, path)
        (war3_var if key == "war3_root" else hl_var).set(path or "")
        gm_state["rows"] = None
        gm_note.configure(text=tr("g.saved") + (tr("g.saved_restart") if c.running() else tr("g.saved_next")))
        bg(lambda: ui_q.put(("games", c.games_view(c.status()))))

    def game_change(gid):
        cur = c.settings.get(c.game_setting(gid), "")
        d = filedialog.askdirectory(initialdir=cur or None, title=tr("g.choose_folder"))
        if d:
            game_changed(gid, d)

    def open_get_page(url):
        import webbrowser
        try:
            webbrowser.open(url)
        except Exception as e:                                        # noqa: BLE001
            c.log("[gui] cannot open %s: %s" % (url, e))

    def show_games(val):
        gm_state["val"] = val
        show_game_progress()
        worlds_draw()
        gs, live = val
        rows = game_rows(gs) + [rose_row(), ro_row()]
        if rows == gm_state["rows"]:
            return
        gm_state["rows"] = rows
        for w in gm_frame.winfo_children():
            w.destroy()
        for i, h in enumerate((tr("g.col_game"), tr("g.col_folder"), tr("g.col_source"), "")):
            ttk.Label(gm_frame, text=h, font=(UIF, 10, "bold")).grid(row=0, column=i, sticky="w", padx=(0, 10))
        for i, (gid, name, folder, src, found) in enumerate(rows, 1):
            ttk.Label(gm_frame, text=name).grid(row=i, column=0, sticky="nw", padx=(0, 10), pady=2)
            ttk.Label(gm_frame, text=folder, wraplength=330, justify="left",
                      foreground=C["text"] if found else BAD).grid(row=i, column=1, sticky="nw", padx=(0, 10), pady=2)
            ttk.Label(gm_frame, text=src).grid(row=i, column=2, sticky="nw", padx=(0, 10), pady=2)
            bf = ttk.Frame(gm_frame)
            bf.grid(row=i, column=3, sticky="ne", pady=2)
            chg, rst = ((rose_change, rose_reset) if gid == "rose" else (ro_change, ro_reset) if gid == "ro" else
                        ((lambda g=gid: game_change(g)), (lambda g=gid: game_changed(g, ""))))
            ttk.Button(bf, text=tr("g.change"), command=chg).pack(side="left")
            ttk.Button(bf, text=tr("g.reset"), command=rst).pack(side="left", padx=(4, 0))
            get_url = next((x.get("get_url") for x in gs if x.get("id") == gid and not x.get("found")), "") if gid not in ("rose", "ro") else ""
            if get_url and str(get_url).startswith("https://"):        # "Get <game>": only opens the official download page in the browser
                ttk.Button(bf, text=tr("g.get", name=name), command=lambda u=get_url: open_get_page(u)).pack(side="left", padx=(4, 0))
        gm_frame.columnconfigure(1, weight=1)

    # ---- Log tab ----
    log_tab = ttk.Frame(nb, padding=4)
    nb.add(log_tab, text=tr("tab.log"))
    log_txt = ui_theme.style_text(tk.Text(log_tab, wrap="none", font=(MONO, 9), padx=PX(6), pady=PX(4)))
    ys = ttk.Scrollbar(log_tab, orient="vertical", command=log_txt.yview)
    log_txt.configure(yscrollcommand=ys.set)
    log_txt.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    lb = ttk.Frame(log_tab)
    lb.grid(row=1, column=0, sticky="w", pady=(4, 0))
    log_tab.columnconfigure(0, weight=1)
    log_tab.rowconfigure(0, weight=1)

    def copy_log():
        root.clipboard_clear()
        root.clipboard_append(log_txt.get("1.0", "end"))
    ttk.Button(lb, text=tr("s.copy"), command=copy_log).pack(side="left", padx=3)
    ttk.Button(lb, text=tr("s.clear"), command=lambda: log_txt.delete("1.0", "end")).pack(side="left", padx=3)

    # ---- Settings tab ----
    se = scrollable(tr("tab.settings"), PX(14))
    # ONE geometry manager per container: the Settings frame `se` is gridded below, so the hint rows live in their own pack frame (beta.20 packed them into `se` -> TclError at start)
    se_hint = ttk.Frame(se)
    se_hint.grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(se_hint, text=tr("speed.warning"), wraplength=650).pack(anchor="w", pady=8)
    if convert_speed.battery_hint():
        ttk.Label(se_hint, text=tr("speed.laptop"), wraplength=650).pack(anchor="w", pady=8)
    worlds_var = tk.StringVar(value=c.settings.get("worlds", ""))
    extra_var = tk.StringVar(value=c.settings.get("extra", ""))
    base_var = tk.StringVar(value=c.settings.get("update_base", DEFAULT_UPDATE_BASE))
    token_var = tk.StringVar(value=c.settings.get("update_token", ""))
    auto_var = tk.BooleanVar(value=bool(c.settings.get("auto_update_check", True)))
    chan_var = tk.StringVar(value=c.settings.get("channel") if c.settings.get("channel") in CHANNELS else "stable")
    xbool = [(k, lbl, tk.BooleanVar(value=bool(c.settings.get(k, dflt)))) for g in plugins.games() for k, lbl, dflt in getattr(g, "SETTINGS_BOOLS", ())]   # plug-in checkboxes
    war3_var = tk.StringVar(value=c.settings.get("war3_root", ""))
    w3maps_var = tk.StringVar(value=c.settings.get("war3_maps", ""))
    hl_var = tk.StringVar(value=c.settings.get("hl_root", ""))
    rose_var = tk.StringVar(value=c.settings.get("rose_install", ""))
    vlog_var = tk.StringVar(value=c.settings.get("vrchat_log_dir", ""))
    # GAME-FOLDERS (maintainer 2026-10-29): folder settings live only on the Spiele tab, not on Settings
    gx = ttk.LabelFrame(gm_tab, text=tr("g.manual_box"), padding=PX(10))
    gx.grid(row=4, column=0, sticky="we", pady=(10, 0))
    gx.columnconfigure(0, weight=1)
    r = 0
    # Half-Life / Counter-Strike folder (HL-DETECT): empty = Steam detection; set = used as-is (no ownership check)
    ttk.Label(gx, text=tr("g.hl_label")
              ).grid(row=r, column=0, columnspan=3, sticky="w")
    ttk.Entry(gx, textvariable=hl_var, width=70).grid(row=r + 1, column=0, columnspan=2, sticky="we")
    ttk.Button(gx, text=tr("g.browse"), command=lambda: hl_var.set(filedialog.askdirectory(initialdir=hl_var.get() or None) or hl_var.get())
               ).grid(row=r + 1, column=2, sticky="w", padx=(6, 0))
    hl_lbl = ttk.Label(gx, text="",
                       foreground=MUTED, wraplength=640, justify="left")
    hl_lbl.grid(row=r + 2, column=0, columnspan=2, sticky="w")

    def hl_validate(*_):
        v = hl_var.get().strip()
        if v:
            d = steam.describe_root(v)
            hl_lbl.configure(text=tr("g.ok" if d["valid"] else "g.problem", why=d["reason"]))

    def hl_search():
        hl_lbl.configure(text=tr("g.searching"))

        def work():
            cands = steam.detect_non_steam(force=True)
            ui_q.put(("hl_found", cands))
        bg(work)
    ttk.Button(gx, text=tr("g.search"), command=hl_search).grid(row=r + 2, column=2, sticky="w", padx=(6, 0))
    hl_list = ui_theme.style_text(tk.Listbox(gx, height=3, width=70, font=(UIF, 10)))
    hl_list.grid(row=r + 3, column=0, columnspan=2, sticky="we")
    hl_items = []

    def hl_pick(_e=None):
        sel = hl_list.curselection()
        if sel and sel[0] < len(hl_items):
            hl_var.set(hl_items[sel[0]]["root"])
            hl_validate()
    hl_list.bind("<<ListboxSelect>>", hl_pick)
    ttk.Button(gx, text=tr("g.check"), command=hl_validate).grid(row=r + 3, column=2, sticky="nw", padx=(6, 0))
    r += 4
    # Warcraft III folders (maintainer 2026-10-22: the companion finds the install or lets the player pick it)
    for label, var in ((tr("g.w3_label"), war3_var),
                       (tr("g.w3maps_label"), w3maps_var)):
        ttk.Label(gx, text=label).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8 if r else 0, 0))
        ttk.Entry(gx, textvariable=var, width=70).grid(row=r + 1, column=0, columnspan=2, sticky="we")
        ttk.Button(gx, text=tr("g.browse"), command=lambda v=var: v.set(filedialog.askdirectory(initialdir=v.get() or None) or v.get())
                   ).grid(row=r + 1, column=2, sticky="w", padx=(6, 0))
        r += 2
    w3_lbl = ttk.Label(gx, text="", foreground=MUTED, wraplength=640, justify="left")
    w3_lbl.grid(row=r, column=0, columnspan=2, sticky="w")

    def war3_detect():
        import war3
        e = war3.ownership(war3_var.get().strip() or None)["war3"]
        w3_lbl.configure(text=tr("g.found_w3", why=e["reason"]) if e["allowed"] else tr("g.notfound_w3", why=e["reason"]))
    ttk.Button(gx, text=tr("g.detect"), command=war3_detect).grid(row=r, column=2, sticky="w", padx=(6, 0))
    r += 1
    # ROSE Online folder (BYOG: the companion builds the ROSE packs from the player's own install)
    ttk.Label(gx, text=tr("g.rose_label")
              ).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
    rose_ent = ttk.Entry(gx, textvariable=rose_var, width=70)
    rose_ent.grid(row=r + 1, column=0, columnspan=2, sticky="we")
    rose_ent.bind("<Return>", lambda _e: (remember(), rose_show()))      # Enter = save the typed folder (and tell the companion)
    rose_btns = ttk.Frame(gx)
    rose_btns.grid(row=r + 1, column=2, sticky="w", padx=(6, 0))
    rose_lbl = ttk.Label(gx, text="", foreground=MUTED, wraplength=640, justify="left")
    rose_lbl.grid(row=r + 2, column=0, columnspan=2, sticky="w")
    # VRChat log folder (Linux/Proton/Steam Deck): empty = auto-detect; set = used as-is
    ttk.Label(gx, text=tr("g.vlog_label")
              ).grid(row=30, column=0, columnspan=3, sticky="w", pady=(8, 0))
    ttk.Entry(gx, textvariable=vlog_var, width=70).grid(row=31, column=0, columnspan=2, sticky="we")
    ttk.Button(gx, text=tr("g.browse"), command=lambda: vlog_var.set(filedialog.askdirectory(initialdir=vlog_var.get() or None) or vlog_var.get())
               ).grid(row=31, column=2, sticky="w", padx=(6, 0))
    rose_found = {"path": "", "how": "", "busy": False, "silent": False}
    rose_chk = {"path": None, "text": "", "busy": False}          # rosefind.check result of the typed folder (computed off the Tk thread)

    def rose_check_bg(path):
        if rose_chk["busy"]:
            return
        rose_chk["busy"] = True

        def work():
            ok, why = rosefind.check(path)
            ui_q.put(("rose_check", (path, tr("g.found_w3" if ok else "g.notfound_w3", why=why))))
        bg(work)

    def rose_show(st=None):
        """Status line: live build state (status.json "rose" / GET /rose/state) wins over the detection result.
        The folder check runs in the background (bg + ui_q); the label shows its last result."""
        live = rose_live(st)
        typed = rose_var.get().strip()
        if live:
            rose_lbl.configure(text=live)
        elif typed:
            if rose_chk["path"] == typed:
                rose_lbl.configure(text=rose_chk["text"])
            else:
                rose_lbl.configure(text=tr("g.searching"))
                rose_check_bg(typed)
        elif rose_found["path"]:
            rose_lbl.configure(text=tr("rose.found", p=rose_found["path"]))
        elif rose_found["busy"]:
            rose_lbl.configure(text=tr("g.searching"))

    def rose_apply(path):
        """the companion is a separate process: tell it over its local control route (it also gets --rose-install on restart).
        The POST runs off the Tk thread; the answer comes back through ui_q."""
        rose_sent["v"] = path or ""
        q = "/rose/install?dir=" + urllib.parse.quote(path or "")
        bg(lambda: ui_q.put(("rose_applied", c.rose_post(q))))

    def rose_redraw():
        worlds_draw()
        if gm_state["val"] is not None:
            show_games(gm_state["val"])

    def rose_set(path):
        """save rose_install (empty = auto-detect) and tell the running companion"""
        rose_var.set(path)
        c.settings.update(rose_install=path)
        try:
            c.save_settings()
        except OSError as e:
            c.log("[gui] could not save settings: %s" % e)
        rose_sent["v"] = path
        if c.running():
            rose_apply(path)
        rose_found.update(path="", how="")
        rose_show()

    def rose_detect(silent=False):
        rose_found["busy"] = True
        rose_found["silent"] = silent
        if not silent:
            rose_lbl.configure(text=tr("g.searching"))
        rose_redraw()

        def work():
            find = sim.rose_find if sim else rosefind.find
            ui_q.put(("rose_found", find(configured=rose_var.get().strip() or None, with_reasons=True)))
        bg(work)

    def rose_browse():
        p = filedialog.askdirectory(initialdir=rose_var.get() or None)
        if p:
            rose_var.set(p)
            remember()                              # saves + POSTs the new folder to the running companion
            rose_show()

    def rose_build_all():
        rose_lbl.configure(text=tr("g.asking"))
        bg(lambda: ui_q.put(("rose_built", c.rose_post("/rose/build_all"))))

    def rose_built(ans):
        if ans is None:
            rose_lbl.configure(text=tr("g.not_running"))
        else:
            q = ans.get("queued") or []
            rose_lbl.configure(text=tr("g.queued", l=", ".join(q)) if q else tr("g.all_current"))
    ttk.Button(rose_btns, text=tr("g.browse"), command=rose_browse).pack(side="left")
    ttk.Button(rose_btns, text=tr("g.auto_detect"), command=rose_detect).pack(side="left", padx=(4, 0))
    ttk.Button(gx, text=tr("g.build_all"), command=rose_build_all).grid(row=r + 2, column=2, sticky="w", padx=(6, 0))
    r += 3
    r = 1                                         # row 0 = se_hint
    relay_var = tk.StringVar(value=c.settings.get("relay_url", ""))
    dl_var = tk.StringVar(value=c.settings.get("map_autodownload", "on"))
    ttk.Label(se, text=tr("s.relay")
              ).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
    ttk.Entry(se, textvariable=relay_var, width=80).grid(row=r + 1, column=0, columnspan=3, sticky="we")
    dlf = ttk.Frame(se)
    dlf.grid(row=r + 2, column=0, columnspan=3, sticky="w")
    ttk.Label(dlf, text=tr("s.download")).pack(side="left")
    ttk.Combobox(dlf, textvariable=dl_var, values=("on", "ask", "off"), width=6, state="readonly").pack(side="left", padx=6)
    r += 3
    # maintainer 2026-10-29: no world-ID row any more - the official worlds come from worlds.txt on GitHub (WORLDS_URL);
    # a value already in gui.json still counts (worlds_var is saved unchanged)
    for label, var, kw in ((tr("s.extra"), extra_var, {}),
                           (tr("s.update_server", o=REPO_OWNER, r=REPO_NAME), base_var, {}),
                           (tr("s.token"), token_var, {"show": "•"})):
        ttk.Label(se, text=label).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8 if r else 0, 0))
        ttk.Entry(se, textvariable=var, width=80, **kw).grid(row=r + 1, column=0, columnspan=3, sticky="we")
        r += 2
    ttk.Checkbutton(se, text=tr("s.auto_update"), variable=auto_var).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
    chf = ttk.Frame(se)                        # 0.9.67: update channel Stable / Beta (replaces the pre-release checkbox)
    chf.grid(row=r + 1, column=0, columnspan=3, sticky="w")
    ttk.Label(chf, text=tr("s.channel")).pack(side="left")
    for val, label in (("stable", tr("s.channel_stable")), ("beta", tr("s.channel_beta"))):
        ttk.Radiobutton(chf, text=label, value=val, variable=chan_var).pack(side="left", padx=(6, 0))
    ttk.Label(chf, text=tr("s.channel_hint"), foreground=MUTED).pack(side="left", padx=(10, 0))
    xf = ttk.Frame(se)
    xf.grid(row=r + 2, column=0, columnspan=3, sticky="w")
    # ---- steering wheel over the companion (OSC): default off; live axis meter + calibration (wheel_osc.py, docs/wheel_support_design.md)
    wheel_var = tk.BooleanVar(value=bool(c.settings.get("wheel_osc", False)))
    wf = ttk.LabelFrame(xf, text=tr("s.wheel"), padding=PX(8))
    wf.pack(anchor="w", fill="x", pady=(8, 0))
    wheel_bars = {}

    def wheel_post(path):
        bg(lambda: ui_q.put(("wheel", c.rose_post(path))))

    def wheel_toggle():
        c.settings.update(wheel_osc=bool(wheel_var.get()))
        try:
            c.save_settings()
        except OSError as e:
            c.log("[gui] could not save settings: %s" % e)
        if c.running():
            wheel_post("/wheel/enable?on=%d" % (1 if wheel_var.get() else 0))
    ttk.Checkbutton(wf, text=tr("s.wheel_on"), variable=wheel_var, command=wheel_toggle).pack(anchor="w")
    ttk.Label(wf, text=tr("s.wheel_hint"), foreground=MUTED, wraplength=620, justify="left").pack(anchor="w")
    for _role, _txt in (("steer", "s.wheel_steer"), ("throttle", "s.wheel_gas"), ("brake", "s.wheel_brake"), ("clutch", "s.wheel_clutch")):
        _row = ttk.Frame(wf)
        _row.pack(anchor="w", fill="x")
        ttk.Label(_row, text=tr(_txt), width=14).pack(side="left")
        _bar = ttk.Progressbar(_row, orient="horizontal", mode="determinate", maximum=100, length=260)
        _bar.pack(side="left")
        wheel_bars[_role] = _bar
    wheel_lbl = ttk.Label(wf, text="", foreground=MUTED, wraplength=620, justify="left")
    wheel_lbl.pack(anchor="w", pady=(4, 0))
    _cb = ttk.Frame(wf)
    _cb.pack(anchor="w", pady=(4, 0))
    for _role, _txt in (("steer", "s.wheel_steer"), ("throttle", "s.wheel_gas"), ("brake", "s.wheel_brake"), ("clutch", "s.wheel_clutch"),
                        ("shift_up", "s.wheel_up"), ("shift_down", "s.wheel_down")):
        ttk.Button(_cb, text=tr(_txt), command=lambda r_=_role: wheel_post("/wheel/cal?role=" + r_)).pack(side="left", padx=(0, 4))
    ttk.Button(_cb, text=tr("s.wheel_reset"), command=lambda: wheel_post("/wheel/cal?role=reset")).pack(side="left", padx=(8, 0))

    def wheel_update(val):
        """answer of POST /wheel/state: axis meter, status line, calibration -> settings (the companion is a separate process)"""
        if not val:
            for _b in wheel_bars.values():
                _b["value"] = 0
            wheel_lbl.configure(text=tr("s.wheel_state_off") if wheel_var.get() else "")
            return
        ax = val.get("axes") or {}
        for _role, _b in wheel_bars.items():
            v = float(ax.get(_role, 0.0))
            _b["value"] = (v + 1.0) * 50.0 if _role == "steer" else v * 100.0
        txt = val.get("state", "")
        if val.get("device"):
            txt = "%s - %s" % (val["device"], txt)
        if val.get("calibrating"):
            txt += " | " + tr("s.wheel_cal_now", r=val["calibrating"])
        elif val.get("cal_msg"):
            txt += " | " + val["cal_msg"]
        wheel_lbl.configure(text=txt)
        cal = val.get("cal")
        if isinstance(cal, dict) and cal != c.settings.get("wheel_cal"):
            c.settings.update(wheel_cal=cal)
            try:
                c.save_settings()
            except OSError as e:
                c.log("[gui] could not save settings: %s" % e)

    def wheel_poll():
        try:
            if wheel_var.get() and c.running():
                wheel_post("/wheel/state")
        finally:
            root.after(300, wheel_poll)
    for _k, _lbl, _var in xbool:
        ttk.Checkbutton(xf, text=tr(_lbl), variable=_var).pack(anchor="w")
    r += 1
    ttk.Label(se, text=tr("s.cache")).grid(row=r + 2, column=0, columnspan=3, sticky="w", pady=(10, 0))
    cf = ttk.Frame(se)
    cf.grid(row=r + 3, column=0, columnspan=3, sticky="we")
    cache_lbl = ttk.Label(cf, text="", anchor="w")
    cache_lbl.pack(side="left", fill="x", expand=True)
    btn_cdef = ttk.Button(cf, text=tr("s.default"))
    btn_cdef.pack(side="right", padx=(6, 0))
    btn_cchg = ttk.Button(cf, text=tr("s.change"))
    btn_cchg.pack(side="right")
    sb = ttk.Frame(se)
    sb.grid(row=r + 4, column=0, columnspan=3, sticky="w", pady=(10, 0))
    btn_check = ttk.Button(sb, text=tr("s.check_now"))
    btn_cache = ttk.Button(sb, text=tr("s.open_cache"))
    btn_clear = ttk.Button(sb, text=tr("s.clear_cache"))
    for b in (btn_check, btn_cache, btn_clear):
        b.pack(side="left", padx=(0, 6))
    upd_lbl = ttk.Label(se, text="", foreground=MUTED, wraplength=640, justify="left")
    upd_lbl.grid(row=r + 5, column=0, columnspan=3, sticky="w", pady=(8, 0))
    ttk.Label(se, text="Version %s · %s install (%s) · %s" % (VERSION, runtime.install_kind(), updater.platform_key(),
                                                              runtime.install_root()) + about_suffix(),
              foreground=MUTED).grid(row=r + 6, column=0, columnspan=3, sticky="w", pady=(12, 0))
    se.columnconfigure(0, weight=1)

    rose_sent = {"v": c.settings.get("rose_install", "").strip()}     # the ROSE folder the running companion knows

    sync = {"job": None}

    def sync_first_run():
        """folders the first-run job saved into c.settings must reach the Settings variables, or remember() would blank them"""
        job = getattr(first, "job", None)
        if job is not None and job is not sync["job"]:
            sync["job"] = job
            rose_var.set(c.settings.get("rose_install", ""))
            hl_var.set(c.settings.get("hl_root", ""))

    def remember():
        sync_first_run()
        typed_rose = rose_var.get().strip()
        if typed_rose != rose_sent["v"] and c.running():
            rose_apply(typed_rose)                  # Save of a typed ROSE folder also reaches the running companion (POST /rose/install)
        rose_sent["v"] = typed_rose
        c.settings.update(worlds=worlds_var.get(), extra=extra_var.get(), war3_root=war3_var.get().strip(), hl_root=hl_var.get().strip(), vrchat_log_dir=vlog_var.get().strip(), rose_install=rose_var.get().strip(),
                          war3_maps=w3maps_var.get().strip(), relay_url=relay_var.get().strip(),
                          map_autodownload=dl_var.get() if dl_var.get() in ("on", "ask", "off") else "on", update_base=base_var.get().strip(),
                          update_token=token_var.get().strip(), auto_update_check=bool(auto_var.get()),
                          channel=chan_var.get() if chan_var.get() in CHANNELS else "stable", **{k: bool(v.get()) for k, _l, v in xbool})
        try:
            c.save_settings()
        except OSError as e:
            c.log("[gui] could not save settings: %s" % e)

    # ---- actions ----
    installing = threading.Event()

    def toggle():
        if c.running():
            btn_toggle.configure(state="disabled", text=tr("m.stopping"))
            bg(lambda: (c.stop(), ui_q.put(("refresh", None))))
            return
        remember()
        btn_toggle.configure(state="disabled")                 # until the background start reports back ("refresh")
        start_bg()
        nb.select(getattr(st_tab, "tab", st_tab))
    btn_toggle.configure(command=toggle)

    def refresh_buttons():
        run = c.running()
        btn_toggle.configure(state="disabled" if installing.is_set() or cache_busy.is_set() else "normal", text=tr("m.stop") if run else tr("m.start"),
                             style="Stop.TButton" if run else "Primary.TButton")

    sched = updsched.Scheduler(time.time())          # periodic / on-restore re-checks (updsched.py); the startup check below is the first

    def check_now(quiet=False):
        if installing.is_set():                      # never touch update_info / the banner while an install runs (a second Install click would be possible)
            if not quiet:
                first.update_result(c.update_info)   # a simple-view click must not stay on "checking"
            return
        if sched.inflight:                           # one check at a time; its result reaches every label (banner, Settings, simple view)
            return
        sched.started()
        remember()
        btn_check.configure(state="disabled")
        upd_lbl.configure(text="checking %s …" % base_var.get())
        bg(lambda: ui_q.put(("update", c.check_update(quiet=quiet))))
    btn_check.configure(command=check_now)

    def install():
        info = c.update_info or {}
        if not messagebox.askyesno(tr("d.install_title"), tr("d.install_q", v=info.get("latest"))):
            return
        remember()
        installing.set()
        btn_install.configure(state="disabled")
        btn_toggle.configure(state="disabled")
        banner_lbl.configure(text="Installing %s …" % info.get("latest"))

        def prog(n, total):
            ui_q.put(("progress", "Downloading %s … %s%s" % (info.get("latest"), _mb(n) or "0 MB",
                                                             (" of " + _mb(total)) if total else "")))
        bg(lambda: ui_q.put(("installed", c.install_update(progress=prog))))
    btn_install.configure(command=install)

    cache_busy = threading.Event()

    def show_cache_path():
        d = c.cache_dir()
        cache_lbl.configure(text=tr("s.free", d=d, f=cachedir.fmt_bytes(cachedir.free_bytes(d))))

    def switch_cache(picked):
        """picked = chosen folder ("" = default). Validate, ask about moving the existing cache, run it in the background."""
        final, errs, warns = c.check_cache_choice(picked)
        if errs:
            messagebox.showerror("Cache folder", "\n".join(errs))
            return
        old = c.cache_dir()
        if os.path.normcase(os.path.abspath(final)) == os.path.normcase(os.path.abspath(old)):
            return
        if warns and not messagebox.askyesno("Cache folder", "\n".join(warns) + "\n\nUse this folder anyway?"):
            return
        n = cachedir.cache_size(old)
        move = False
        if n > 0:
            okm, why, need_more, free = cachedir.move_check(old, final)
            if not okm:
                if why == "vrchat":
                    messagebox.showerror("Cache folder", "VRChat is running. Close VRChat first: moving the cache stops the companion.")
                    return
                if not messagebox.askyesno("Cache folder", "The existing cache cannot be moved: %s still has to be copied, the target drive has %s free "
                                           "and a move needs that plus %s of margin.\n\nFree some space (or clean the old packs) and try again.\n\n"
                                           "Use the new folder with an EMPTY cache instead? (the old cache stays in\n%s)"
                                           % (cachedir.fmt_bytes(need_more), cachedir.fmt_bytes(free), cachedir.fmt_bytes(cachedir.MOVE_MARGIN_BYTES), old)):
                    return
                ans = False
            else:
                ans = None
            if ans is None:
              ans = messagebox.askyesnocancel("Cache folder", "Move the existing cache (%s) to the new folder?\n\n"
                                            "Yes = move it (the companion is stopped meanwhile and restarted afterwards)\n"
                                            "No = start empty in the new folder, the old cache stays in\n%s" % (cachedir.fmt_bytes(n), old))
            if ans is None:
                return
            move = ans
        cache_busy.set()
        btn_cchg.configure(state="disabled")
        btn_cdef.configure(state="disabled")
        btn_toggle.configure(state="disabled")
        last = [-1]

        def prog(done, total):
            pct = int(done * 100 / total) if total else 100
            if pct // 5 != last[0]:
                last[0] = pct // 5
                c.log("[cache] moving … %d %% (%s of %s)" % (pct, cachedir.fmt_bytes(done), cachedir.fmt_bytes(total)))
        bg(lambda: ui_q.put(("cache_done", (c.change_cache_dir(picked, move, progress=prog), move, n))))

    def pick_cache():
        d = filedialog.askdirectory(initialdir=c.cache_dir() if os.path.isdir(c.cache_dir()) else None, title="Cache folder")
        if d:
            switch_cache(d)
    btn_cchg.configure(command=pick_cache)
    btn_cdef.configure(command=lambda: switch_cache(""))

    def cache_done(val):
        (ok, old, new), move, n = val
        cache_busy.clear()
        btn_cchg.configure(state="normal")
        btn_cdef.configure(state="normal")
        refresh_buttons()
        show_cache_path()
        if not ok:
            messagebox.showwarning("Cache folder", "The cache could not be moved. The old cache is untouched in\n%s\n"
                                   "and is still used. See the Log tab." % old)
        elif not move and os.path.isdir(old) and cachedir.cache_size(old) > 0:
            if messagebox.askyesno("Cache folder", "The old cache (%s) is still in\n%s\n\nDelete it now? (Packs are rebuilt on demand.)"
                                   % (cachedir.fmt_bytes(cachedir.cache_size(old)), old)):
                c.clear_cache(old)

    def open_cache():
        d = c.cache_dir()
        os.makedirs(d, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(d)                                             # noqa: S606 (local folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", d])
    btn_cache.configure(command=open_cache)

    def clear_cache():
        if messagebox.askyesno(tr("d.clear_title"), tr("d.clear_q")):
            c.clear_cache()
    btn_clear.configure(command=clear_cache)

    # ---- language switch (the whole window is built with one language: restart the app) and first run ----
    def restart_app(advanced=False):
        """advanced=True: the new process opens the Advanced view (--advanced), because the player was in it / just asked for it;
        the plain start is always the simple view"""
        argv = [sys.executable] + (sys.argv[1:] if runtime.FROZEN else sys.argv)
        argv = restart_argv(argv, advanced)
        try:
            c.shutdown()
            instance_guard.release("gui")
            subprocess.Popen(argv, cwd=runtime.install_root(), creationflags=NO_WINDOW)
        except OSError as e:
            c.log("[gui] restart failed: %s" % e)
            if not instance_guard.active["gui"].acquire():
                tray.stop()
                root.destroy()
            return
        tray.stop()                                      # no ghost icon of the old process
        root.destroy()

    def save_lang(code):
        c.settings.update(lang=code)
        try:
            c.save_settings()
        except OSError as e:
            c.log("[gui] could not save settings: %s" % e)

    def lang_changed(_e=None):
        code = next((l for l in i18n.LANGS if i18n.LANG_NAMES[l] == lang_var.get()), "en")
        if code != i18n.lang():
            save_lang(code)
            restart_app(advanced=True)                   # the language box is on the Settings tab = the Advanced view
    lang_cb.bind("<<ComboboxSelected>>", lang_changed)

    built_lang = i18n.lang()
    first = firstrun_ui.FirstRun(root, c, bg, on_advanced=lambda: leave_first_run(), on_lang=lambda code: (i18n.set_lang(code), save_lang(code)),
                                 on_check=lambda: check_now(quiet=False), on_install=lambda: install(), tray_ok=lambda: tray.ok,
                                 detect_fn=sim.detect if sim else None, vrc_fn=sim.vrc if sim else None)

    upd_state = {"avail": False}

    def place_banner():
        """the update banner sits on top of whichever view is shown (simple view or tabs); packing it 'before' a
        hidden widget raised TclError and stopped the UI pump in the simple view (0.9.49)"""
        banner.pack_forget()
        if not upd_state["avail"]:
            return
        anchor = first.frame if first.visible else nb       # both views are dark: one bar style
        try:
            banner.pack(fill="x", padx=PX(12), pady=(PX(8), 0), before=anchor)
        except tk.TclError:
            banner.pack(fill="x", padx=PX(12), side="top")

    adv = {"shown": False}

    def show_main():
        root.configure(bg=root_bg)
        nb.pack(fill="both", expand=True, padx=PX(12), pady=(PX(8), PX(12)))
        top.pack(fill="x", before=speed_row)
        top_line.pack(fill="x", before=nb)
        place_banner()
        fit_advanced()

    def fit_advanced():
        """Advanced view: never smaller than its content (JA / DE texts are longer than EN) - grow only, capped to the screen;
        minsize back to the base (the simple view sets its own content size as minsize)"""
        try:
            root.update_idletasks()
            need_w = nb.winfo_reqwidth() + 2 * PX(12)
            need_h = top.winfo_reqheight() + top_line.winfo_reqheight() + nb.winfo_reqheight() + PX(20)
            w = min(max(root.winfo_width(), need_w), max(620, root.winfo_screenwidth() - 40))
            h = min(max(root.winfo_height(), need_h), max(420, root.winfo_screenheight() - 110))
            root.minsize(min(w, 620), min(h, 420))
            if (w, h) != (root.winfo_width(), root.winfo_height()):
                root.geometry("%dx%d" % (w, h))
        except tk.TclError:
            pass

    def leave_first_run():
        """'Advanced view' button: the tabs, for this session only (the next start opens the simple view again)"""
        first.hide()
        if not c.settings.get("first_run_done"):
            c.settings.update(first_run_done=True)
            try:
                c.save_settings()
            except OSError:
                pass
        if i18n.lang() != built_lang:                      # language picked in the simple view: rebuild, but come back to the Advanced view
            restart_app(advanced=True)
            return
        # t9b: the tabs go up FIRST. Before, the status redraw ran between first.hide() and show_main(): one exception in it
        # (raised into a Tk callback = invisible in the windowed exe) left the window empty - the owner saw only the dark background.
        # Every step below is guarded on its own and logged to the Log tab + gui.log; the window is never left empty.
        try:
            show_main()
        except Exception:                                  # noqa: BLE001
            log_exception(c, "advanced view: show tabs")
            try:
                nb.pack(fill="both", expand=True)
            except tk.TclError:
                pass

        def first_scans():
            if not adv["shown"]:                           # first time this session: ROSE row + games table (scans off the Tk thread)
                adv["shown"] = True
                rose_detect(silent=True)
                ro_detect()

        def select_worlds():
            nb.select(0)                                   # Worlds tab first

        def autostart():
            if c.settings.get("auto_start", True) and not c.running():
                start_bg()
        st0 = last_status.get("st")
        for where, step in (("status", lambda: show_status(st0) if st0 is not None else None),   # tabs not redrawn while the simple view was on top
                            ("rose/ro detect", first_scans),
                            ("games", lambda: bg(lambda: ui_q.put(("games", c.games_view(st0))))),
                            ("select tab", select_worlds),
                            ("autostart", autostart),
                            ("buttons", refresh_buttons)):
            try:
                step()
            except Exception:                              # noqa: BLE001 - one broken part must not blank the whole view
                log_exception(c, "advanced view: " + where)

    def hide_main():
        top.pack_forget()
        top_line.pack_forget()
        banner.pack_forget()
        nb.pack_forget()

    def enter_first_run():
        hide_main()
        first.show()
        place_banner()

    def enter_simple():
        """the simple view = home screen of the first run (setup already done); the window always opens here"""
        hide_main()
        first.show_home()
        place_banner()
        if c.settings.get("auto_start", True) and not c.running():
            start_bg()
    btn_easy.configure(command=lambda: enter_simple() if c.settings.get("first_run_done") else enter_first_run())

    # ---- periodic work ----
    def pump_logs():
        n = 0
        at_end = log_txt.yview()[1] >= 0.999                        # follow the log only while the view is at its end
        while n < 500:
            try:
                line = c.log_queue.get_nowait()
            except queue.Empty:
                break
            log_txt.insert("end", line + "\n")
            n += 1
        if n and at_end:
            log_txt.see("end")
        if n and int(log_txt.index("end-1c").split(".")[0]) > 5000:    # keep the widget light
            log_txt.delete("1.0", "1000.0")
        root.after(200, pump_logs)

    polling = threading.Event()          # at most one status poll in flight (each port may take ~2 s on Windows)

    def poll_once():
        try:
            st = c.status()
            if st is not None:
                st["_rose_state"] = c.rose_state()        # GUI-only full ROSE state (GET /rose/state), off the Tk thread
            ui_q.put(("status", st))
            if not first.visible:                         # the simple view scans the games itself; the tabs get them when shown
                ui_q.put(("games", c.games_view(st)))
        finally:
            polling.clear()

    def poll_status():
        if not polling.is_set():
            polling.set()
            bg(poll_once)
        root.after(2000, poll_status)

    def show_update(info):
        btn_check.configure(state="normal")
        sched.finished(info is not None, time.time())
        if installing.is_set():                      # a check that was in flight when Install was pressed: leave the install banner alone
            return
        first.update_result(info)
        if info is None:
            upd_lbl.configure(text=tr("d.update_check_failed", why=c.update_error or "?"))
            return
        upd_lbl.configure(text=info["message"])
        if info["status"] == "available":
            banner_lbl.configure(text=tr("d.update_avail", a=VERSION, b=info["latest"]))
            btn_install.configure(state="normal")
            upd_state["avail"] = True
        else:
            upd_state["avail"] = False
        place_banner()

    asked = set()

    def ask_map(key):
        asked.add(key)
        yes = messagebox.askyesno(tr("d.map_title"), tr("d.map_q", k=key), parent=root)
        bg(lambda: c.answer_ask(key, yes))

    last_status = {}

    def rose_live(st=None):
        st = st if st is not None else last_status.get("st")
        txt = rose_live_text((st or {}).get("rose"))
        if txt:
            return txt
        full = (st or {}).get("_rose_state") or {}             # GET /rose/state: a background build the world is not waiting for
        cur = full.get("current") if isinstance(full, dict) else None
        if isinstance(cur, dict) and cur.get("name"):
            return "building %s %d%% (background)" % (cur["name"], int(round(100 * float(cur.get("progress") or 0))))
        return ""

    def show_status(st):
        last_status["st"] = st
        rose_show(st)
        for key in (st or {}).get("ask") or ():
            if key not in asked:
                ask_map(key)
        colour, text = headline(st, c.running(), c.fatal)
        lamp.configure(fg=ui_theme.LIGHTS.get(colour, colour))
        head_lbl.configure(text=text)
        fatal_lbl.configure(text=(tr("m.fatal") + c.fatal) if (c.fatal and not c.running()) else "")
        gamereg.note_requests(req_memory, st or {}, time.time())
        sig = json.dumps({g: [r.get("name"), r.get("state"), r.get("error")] for g, r in req_memory.items()}, sort_keys=True)
        if sig != mem_saved["sig"]:
            mem_saved["sig"] = sig
            gamereg.save_memory(c.cache_dir(), req_memory)
        show_rows(status_rows(st, c.foreign, req_memory, gm_state.get("val", ([], False))[0] if gm_state.get("val") else None, c.running()))
        show_build(build_rows(st))
        show_game_progress(st)
        worlds_draw(st)
        refresh_buttons()

    def pump_ui():
        try:
            pump_ui_inner()
        except Exception:                            # noqa: BLE001 - never let one message stop the UI pump
            log_exception(c, "ui message")
        try:
            root.after(200, pump_ui)
        except tk.TclError:                          # window already destroyed (update install restarts the app)
            pass

    def pump_ui_inner():
        try:
            while True:
                kind, val = ui_q.get_nowait()
                if kind == "conversion_speed":
                    level, ok = val
                    speed_notice["pending"] = False
                    speed_var.set(tr("speed." + c.settings["convert_speed"]))
                    if not ok:
                        messagebox.showerror(tr("speed.title"), tr("speed.failed"), parent=root)
                    speed_badge.configure(text=tr("speed.badge") if c.settings["convert_speed"] == "max" else "")
                    tray.speed = c.settings["convert_speed"]
                elif kind == "status":
                    speed_status(val)
                    if first.visible:                    # simple view on top: keep the status, redraw the tabs when they show
                        last_status["st"] = val
                    else:
                        show_status(val)
                elif kind == "games":
                    if not first.visible:
                        show_games(val)
                elif kind == "game_pause":
                    gid, r = val
                    if not r:
                        c.log("[gui] pause/convert for %s failed: companion not reachable" % gid)
                    gp_state["sig"] = None
                    show_game_progress()
                    if not first.visible:
                        bg(poll_once)
                elif kind == "modules":
                    mod_done(val)
                elif kind == "update":
                    show_update(val)
                elif kind == "progress":
                    banner_lbl.configure(text=val)
                elif kind == "installed":
                    if val:
                        if isinstance(val, updater.DeferredUpdate):
                            messagebox.showinfo("GSVR", tr("d.update_deferred") + "\n\n" + tr("d.update_close_copies"), parent=root)
                        else:
                            try:
                                relaunch_after_update(val)
                            except OSError as e:
                                c.log("[gui] restart after update failed: %s" % e)
                                if not instance_guard.active["gui"].acquire():
                                    tray.stop()
                                    root.destroy()
                                    return
                                installing.clear()
                                banner_lbl.configure(text=tr("d.update_failed", why=tr("tab.log")))
                                btn_install.configure(state="normal")
                                refresh_buttons()
                                continue
                        tray.stop()
                        root.destroy()
                        return
                    installing.clear()
                    banner_lbl.configure(text=tr("d.update_failed", why=c.update_error or tr("tab.log")))
                    btn_install.configure(state="normal")
                    refresh_buttons()
                elif kind == "cache_done":
                    cache_done(val)
                elif kind == "refresh":
                    refresh_buttons()
                elif kind == "rose_check":
                    rose_chk["busy"] = False
                    rose_chk["path"], rose_chk["text"] = val
                    rose_show()
                elif kind == "wheel":
                    wheel_update(val)
                elif kind == "rose_applied":
                    if val is not None and not val.get("ok", False):
                        rose_lbl.configure(text=tr("g.not_usable", why=str(val.get("reason", ""))))
                elif kind == "rose_built":
                    rose_built(val)
                elif kind == "rose_found":
                    rose_found["busy"] = False
                    if val:
                        rose_found["path"], rose_found["how"] = val[0][0], val[0][1]
                        if not rose_var.get().strip() and not rose_found["silent"]:
                            rose_apply(val[0][0])
                        rose_show()
                    else:
                        rose_found["path"] = ""
                        if not rose_found["silent"]:
                            rose_lbl.configure(text=tr("g.not_found_pick"))
                    rose_redraw()
                elif kind == "ro_found":
                    gen, found = val
                    if gen == ro_found["gen"]:                 # else: a folder was picked / reset while this scan ran
                        ro_found["busy"] = False
                        if found:
                            ro_found["path"], ro_found["how"] = found[0][0], found[0][1]
                        else:
                            ro_found["path"] = ""
                        ro_redraw()
                elif kind == "ro_picked":
                    d, ok, why = val
                    if ok:
                        ro_picked(d)
                        gm_note.configure(text=tr("g.ro_saved"))
                    else:
                        gm_note.configure(text=tr("err.bad.ro", why=why))
                elif kind == "rose_picked":
                    d, ok, why = val
                    if ok:
                        rose_set(d)
                        rose_detect()
                        gm_note.configure(text=tr("g.rose_saved", p=d))
                    else:
                        gm_note.configure(text=tr("g.rose_bad", why=why))
                elif kind == "hl_found":
                    hl_items[:] = val
                    hl_list.delete(0, "end")
                    for it in val:
                        hl_list.insert("end", "%s  [%s]" % (it["root"], ", ".join(it["mods"]) or "?"))
                    hl_lbl.configure(text=tr("g.hl_found_n", n=len(val)) if val else tr("g.hl_found_none"))
        except queue.Empty:
            pass

    def quit_app():
        remember()
        try:
            tray.stop()
        except Exception:                                # noqa: BLE001
            pass
        c.shutdown()
        root.destroy()

    def show_window():
        try:
            root.deiconify()
            root.lift()
            root.focus_force()
        except tk.TclError:
            pass

    def on_close():
        """closing the window keeps the companion running (tray icon: Open / Quit); without a tray it only minimises"""
        what, hint = tray_mod.close_action(tray.ok, bool(c.settings.get("tray_hint_shown")))
        remember()
        if hint and what == "hide":                      # one-time hint, shown before the window disappears
            c.settings["tray_hint_shown"] = True
            try:
                c.save_settings()
                messagebox.showinfo("GSVR", tr("tray.hint"), parent=root)
            except Exception:                            # noqa: BLE001
                pass
        if what == "hide":
            root.withdraw()
        else:
            root.iconify()

    instance_guard.active["gui"].attach_gui(root, quit_app)

    update_exit_event = None
    if runtime.WIN:
        import update_processes
        update_exit_event = update_processes.event(runtime.install_root())

    def tray_pump():
        if update_exit_event and update_processes.requested(update_exit_event):
            quit_app()
            return
        try:
            while True:
                ev = tray.events.get_nowait()
                if ev == "open":
                    show_window()
                elif ev.startswith("speed:"):
                    speed_select(ev.split(":", 1)[1])
                elif ev == "quit":
                    quit_app()
                    return
        except queue.Empty:
            pass
        try:
            root.after(300, tray_pump)
        except tk.TclError:
            pass
    tray = sim.tray() if sim else tray_mod.Tray(tr("tray.tip"), tr("tray.open"), tr("tray.quit"))
    tray.speed = c.settings["convert_speed"]
    tray.speed_labels = [(v, tr("speed." + v)) for v in (convert_speed.DEFAULT,) + convert_speed.LEVELS]
    tray.speed_title = tr("speed.title")
    tray.start()
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(300, tray_pump)

    c.log("[gui] GSVR companion %s (%s install, %s) in %s" % (VERSION, runtime.install_kind(), updater.platform_key(),
                                                            runtime.install_root()))
    result_path = os.path.join(runtime.install_root(), ".gsvr-update-result.json")
    if os.path.isfile(result_path):
        try:
            with open(result_path, encoding="utf-8") as result_file:
                result = json.load(result_file)
            if not result.get("ok"):
                messagebox.showwarning("GSVR", tr("d.update_close_copies"), parent=root)
            os.remove(result_path)
        except (OSError, ValueError):
            pass
    show_rows(status_rows(None))
    refresh_buttons()
    show_cache_path()
    pump_logs()
    poll_status()
    wheel_poll()
    pump_ui()
    # the ROSE + Ragnarok Online rows of the Spiele table is detected when the Advanced view opens (leave_first_run): no second drive scan at start
    if c.settings.get("auto_update_check", True):
        root.after(800, lambda: check_now(quiet=True))

    def auto_enabled():
        return bool(c.settings.get("auto_update_check", True))

    def update_tick():
        """the companion runs for days: re-check every 6 h (backoff after errors), never during an install"""
        try:
            if sched.due(time.time(), auto_enabled(), installing.is_set()):
                check_now(quiet=True)
        finally:
            try:
                root.after(60000, update_tick)
            except tk.TclError:
                pass
    root.after(60000, update_tick)

    def on_map(e):
        """window restored from the tray / minimised state (autostart --minimized): look for an update if the last one is old"""
        if e.widget is root and sched.on_restore(time.time(), auto_enabled(), installing.is_set()):
            root.after(500, lambda: check_now(quiet=True))
    root.bind("<Map>", on_map)
    # players just want it running: start the companion right away (Windows autostart passes --minimized)
    # ALWAYS the simple view first (owner 2026-11-24); shown before the main loop, so the tabs never flash up
    start_view = "firstrun" if os.environ.get("GSVR_FIRSTRUN") == "1" else firstrun.start_view(c.settings, c.fresh_install)
    if start_view == "firstrun":
        enter_first_run()                                # 1-click first run (docs/design/companion_first_run.md); the job starts the companion
    elif "--advanced" in sys.argv:
        leave_first_run()                                # restart after a language switch asked for the Advanced view (one-shot)
    else:
        enter_simple()
    if "--minimized" in sys.argv:
        root.withdraw() if tray.ok else root.iconify()
    if sim:
        sim.ready(leave_first_run=leave_first_run, nb=nb, tabs={"worlds": wd_tab, "status": st_tab, "games": gm_tab,
                                                                "log": log_tab, "settings": se})
    root.mainloop()


# ===================================================================================================== GUI smoke
def gui_smoke(out_path):
    """win_smoke item `gui` (gsvr-cli.exe --gui-smoke <out.json>): build the WHOLE window once (simulated controller: no disk, network, tray or
    companion process; the single-instance guard is bypassed so a running companion does not hide a crash), select every notebook tab, close.
    Any exception (e.g. a Tk geometry-manager mix) propagates -> rc != 0 and no output file. -> 0 ok / 1 too few tabs"""
    import gui_sim
    out = {"tabs": 0, "selected": 0, "titles": []}

    class S(gui_sim.Sim):
        def ready(self, leave_first_run, nb, tabs):
            super().ready(leave_first_run, nb, tabs)
            r = self.root

            def walk():
                ids = nb.tabs()
                out["tabs"] = len(ids)
                for t in ids:
                    nb.select(t)
                    r.update_idletasks()
                    out["selected"] += 1
                    out["titles"].append(nb.tab(t, "text"))
                r.destroy()
            r.after(400, walk)
    import types
    instance_guard.active["gui"] = types.SimpleNamespace(attach_gui=lambda *a, **k: None)
    try:
        getattr(run_gui, "__wrapped__", run_gui)(S("en", view="advanced"))
    finally:
        instance_guard.active.pop("gui", None)
    ok = out["tabs"] >= 5 and out["selected"] == out["tabs"]
    if ok:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
    print("GUISMOKE %s tabs=%d selected=%d" % ("OK" if ok else "FAIL", out["tabs"], out["selected"]), flush=True)
    return 0 if ok else 1


# ===================================================================================================== selftest
def _foreign_server(port):
    """A dummy 'other program' on a candidate port: answers every GET with JSON that is NOT a GSVR status."""
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = b'{"v":1,"state":"idle","app":"lmgrd-ish","ownership":{"cstrike":true}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _free_ports(n):
    socks, ports = [], []
    for _ in range(n):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); socks.append(s); ports.append(s.getsockname()[1])
    for s in socks:
        s.close()
    return ports


def selftest():
    """Headless test of the Controller against the real companion (prebuilt mode, temp dirs). Never opens a window.
    Candidate ports are replaced by free ones (--port-candidates); candidate 0 is held by a foreign HTTP server,
    so the companion must pick candidate 1 and the Controller must find it there and skip the foreign one.
    Then the update check + install through the Controller against a fake release server (selftest_update.py)."""
    import tempfile
    ok = True

    def chk(cond, what):
        print(("  ok   " if cond else "  FAIL ") + what, flush=True)
        return bool(cond)
    tmp = tempfile.mkdtemp()
    os.environ["APPDATA"] = tmp                                         # isolate settings on Windows
    logdir = os.path.join(tmp, "vrclog"); os.makedirs(logdir)
    packs = os.path.join(tmp, "packs"); os.makedirs(packs)
    src = os.path.join(REPO, "work", "cs", "de_dust2.bin")
    if os.path.isfile(src):
        shutil.copy(src, os.path.join(packs, "cstrike__de_dust2.bin"))
    cands = _free_ports(3)
    foreign = _foreign_server(cands[0])
    base = ["--prebuilt-dir", packs, "--vrchat-log-dir", logdir, "--cache-dir", os.path.join(tmp, "cache")]
    c = Controller(extra_args=base + ["--port-candidates", ",".join(map(str, cands))])
    c.settings.update(worlds="wrld_test", extra="")                   # ignore a real gui.json's extra args
    a = c.argv()
    ok &= chk(a[:len(runtime.companion_argv())] == runtime.companion_argv(), "argv starts with the companion launcher (%s)" % runtime.install_kind())
    ok &= chk("--world-allow" in a and "wrld_test" in a[a.index("--world-allow") + 1].split(",") and (runtime.FROZEN or ("-X" in a and "utf8" in a)),
              "argv has world allowlist + utf8")
    c.settings.update(war3_root="D:\\Games\\Warcraft III", war3_maps="")
    a3 = c.argv()
    ok &= chk("--war3-root" in a3 and a3[a3.index("--war3-root") + 1] == "D:\\Games\\Warcraft III" and "--war3-maps" not in a3,
              "Warcraft III folder setting -> --war3-root (one argument, spaces kept)")
    c.settings.update(war3_root="")
    ok &= chk("--game-root" not in c.argv(), "HL-DETECT: hl_root empty -> no --game-root (Steam detection stays default)")
    c.settings.update(hl_root="D:\\Spiele\\Counter-Strike 1.6 ")
    ah = c.argv()
    ok &= chk(ah.count("--game-root") == 1 and ah[ah.index("--game-root") + 1] == "D:\\Spiele\\Counter-Strike 1.6",
              "HL-DETECT: hl_root setting -> --game-root (one argument, spaces kept)")
    c.settings.update(hl_root="")
    # GAME-FOLDERS: Aendern... / Zuruecksetzen per game -> the existing settings -> argv (save_settings goes to the temp APPDATA)
    for gid in ("cstrike", "valve", "svencoop", "gearbox"):
        c.set_game_folder(gid, "D:\\Spiele\\HL ")
        ag = c.argv()
        ok &= chk(ag.count("--game-root") == 1 and ag[ag.index("--game-root") + 1] == "D:\\Spiele\\HL" and "--war3-root" not in ag,
                  "GAME-FOLDERS: Aendern (%s) -> hl_root -> --game-root only" % gid)
        c.reset_game_folder(gid)
        ok &= chk("--game-root" not in c.argv() and c.settings["hl_root"] == "", "GAME-FOLDERS: Zuruecksetzen (%s) -> no --game-root" % gid)
    c.set_game_folder("war3", "D:\\Warcraft III")
    ag = c.argv()
    ok &= chk(ag[ag.index("--war3-root") + 1] == "D:\\Warcraft III" and "--game-root" not in ag and c.settings["hl_root"] == "",
              "GAME-FOLDERS: Aendern (war3) -> war3_root -> --war3-root only")
    c.reset_game_folder("war3")
    ok &= chk("--war3-root" not in c.argv(), "GAME-FOLDERS: Zuruecksetzen (war3) -> no --war3-root")
    gv, live = c.games_view({"games": [{"id": "valve", "name": "Half-Life", "found": False, "root": "", "source": "none", "hint": "x"}]})
    ok &= chk(live and game_rows(gv)[0][2].startswith("not found") and game_rows(gv)[0][3] == "-",
              "GAME-FOLDERS: games_view uses status.json games; not found -> 'nicht gefunden' + hint")
    c.settings.update(war3_root="")
    a0 = c.argv()
    ok &= chk("--relay-url" in a0 and a0[a0.index("--relay-url") + 1] == "https://w3relay.heimserver.me",
              "MAP-RELAY: default relay_url = https://w3relay.heimserver.me -> --relay-url")
    c.settings.update(relay_url="")
    ok &= chk("--relay-url" not in c.argv(), "MAP-RELAY: relay_url emptied -> feature off, no --relay-url argument")
    c.settings.update(relay_url="https://relay.example.org", map_autodownload="ask")
    a4 = c.argv()
    ok &= chk(a4[a4.index("--relay-url") + 1] == "https://relay.example.org" and a4[a4.index("--map-autodownload") + 1] == "ask",
              "MAP-RELAY: relay_url + map_autodownload settings -> --relay-url / --map-autodownload")
    c.settings.update(relay_url="", map_autodownload="on")
    ok &= chk(c.ports() == cands, "Controller derives the candidate ports from the companion argv")
    ok &= chk(c.start(), "companion started")
    st = None
    for _ in range(40):
        time.sleep(0.25)
        st = c.status()
        if st:
            break
    ok &= chk(st is not None and st.get("app") == "gsvr-companion" and st.get("port") == cands[1] and c.active_port == cands[1],
              "companion found on candidate 1 (%s), app=gsvr-companion" % (st and st.get("port")))
    ok &= chk(st is not None and st.get("companion") == VERSION, "status.json reports version.VERSION (%s)" % (st and st.get("companion")))
    ok &= chk(cands[0] in c.foreign, "foreign server on candidate 0 (%d) detected and skipped" % cands[0])
    ok &= chk(st is not None and st.get("world_ok") is False, "gate closed until the world is joined")
    ok &= chk(headline(st, c.running(), c.fatal) == ("green", "Running — 127.0.0.1:%d" % cands[1]), "headline: running + port")
    with open(os.path.join(logdir, "output_log_2026-10-18_23-00-00.txt"), "w") as fh:
        fh.write("2026.10.18 23:00:00 Debug - [Behaviour] Joining wrld_test:1~private\n")
    for _ in range(40):
        time.sleep(0.25)
        st = c.status()
        if st and st.get("world_ok"):
            break
    ok &= chk(st and st.get("world") == "wrld_test" and st.get("world_ok"), "world joined + allowed")
    lines = describe(st, c.foreign)
    ok &= chk(any("wrld_test" in l for l in lines) and any("Port: 127.0.0.1:%d" % cands[1] in l for l in lines)
              and any(("Port %d: used by another program" % cands[0]) in l for l in lines), "Status tab shows port + foreign port")
    ok &= chk((not os.path.isfile(src) or any(l.startswith("Games found: cstrike") for l in lines))
              and any(l.startswith("Last map request:") for l in lines),
              "Status tab shows games found + last map request")
    ok &= chk(c.stop() and not c.running(), "stopped")
    ok &= chk(c.status() is None and c.active_port is None, "no status after stop (foreign server alone is not accepted)")
    ok &= chk(headline(None, False, None) == ("grey", "Stopped"), "headline: stopped")
    logs = []
    while not c.log_queue.empty():
        logs.append(c.log_queue.get())
    ok &= chk(any("listening on http://127.0.0.1:%d/" % cands[1] in l for l in logs) and any("[gui] starting" in l for l in logs),
              "log shows the bound port")
    print("\n".join(describe(st, c.foreign)))

    # all candidates busy → companion exits with code 3, the GUI keeps its message for the red status line
    busy = [foreign, _foreign_server(cands[1]), _foreign_server(cands[2])]
    c2 = Controller(extra_args=base + ["--port-candidates", ",".join(map(str, cands))])
    c2.settings.update(worlds="", extra="")
    ok &= chk(c2.start(), "second companion started (all ports busy)")
    try:
        c2.proc.wait(30)
    except subprocess.TimeoutExpired:
        c2.stop()
    for _ in range(40):
        if c2.fatal:
            break
        time.sleep(0.05)
    ok &= chk(c2.proc.returncode == 3, "exit code 3 when no port is free (got %s)" % c2.proc.returncode)
    ok &= chk(bool(c2.fatal) and "netstat -ano" in c2.fatal and "excludedportrange" in c2.fatal and "Traceback" not in c2.fatal,
              "GUI holds the companion's message for the red status line")
    ok &= chk(headline(None, False, c2.fatal)[0] == "red", "headline: red when the companion could not start")
    print("  fatal: " + (c2.fatal or "-").splitlines()[0])
    for srv in busy:
        srv.shutdown(); srv.server_close()

    # update check + install through the Controller (fake Gitea, temp source install)
    import selftest_update
    ok &= selftest_update.controller_test(Controller, chk)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    run_gui()
