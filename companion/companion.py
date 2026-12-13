"""GSVR companion v0 — serves GoldSrc map packs built from the player's OWN game install to a VRChat
world over http://127.0.0.1 only. Local caches use authenticated encryption.

usage: python3 -I companion.py [--game-root DIR [--mods a,b] | --prebuilt-dir DIR [--prebuilt-mod MOD]]
                                [--steam-root DIR] [--vrchat-log-dir DIR]
                                [--port auto|N] [--cache-dir DIR] [--converter tools/pack.py]
                                [--pack-cmd TEMPLATE] [--world-allow wrld_x,...] [--world-list URL] [--http-log FILE]

Port: `--port auto` (default) binds the first free port of PORT_CANDIDATES on 127.0.0.1; the world bakes one URL
set per candidate (unity/.../Editor/GsvrSceneBuilder.cs CompanionPorts — keep both lists equal) and accepts a
status.json only if app == "gsvr-companion". `--port N` forces one port. No free port → message + exit code 3.

Fixed URL set (VRCUrls can't be built at runtime, so the world bakes these in, per candidate port):
  GET /status.json        small JSON, poll ≤ 1 per 5 s
  GET /index.json         mods + maps + sizes (fetch once per session / after status.index_rev changes)
  GET /custom.json        OWN-CONTENT (owncontent.py, docs/own_content.md): the player's custom maps / mod folders with a
                          per-map report; additive, index.json is unchanged by it
  GET /pack/current.bin   pack for the last `map=` request
  GET /pack/wait.bin      long poll (W3VR, BUGS L-SLOT): held until the current build is ready (<= --wait-max s), then
                          the pack + trailer [status JSON][u32 LE len]["GSVW"]; otherwise the status JSON itself.
                          status.json "wait" = the hold limit in seconds (0/missing = old companion: poll instead)
                          For war3/__glue the trailer also carries "index_json" (= /index.json as a string).
  GET /pack/next.bin      pack for the last `next=` (prefetch) request
  GET /pack/models.bin    weapon model + sound pack (GSM1) for the last `models=` request (companion/models.py)
  GET /pack/models.N.bin  extra pack N of a split GUP1 export (GsvrUnityPack partUrls; same models slot)
  GET /pack/tram.bin      the original c0a0 intro tram brush model alone (empty-world GSV3, ~0.9 MB, built on first use from the
                          player's valve install; 404 when valve/c0a0 is not installed / not allowed)
  GET /pack/hologram.bin  mod hub map-hologram bundle (GSPV) for the last `holo=` request (companion/holo.py)
  GET /pack/rose.rpg1     ready ROSE pack (RPG1) of the last `rose=` request (companion/rose.py; 503 before ready, 404 file missing)
  GET /pack/ro.pack       ready Ragnarok Online pack (RPG1) of the last `ro=` request (companion/ro.py; 503 before ready, 404 file missing)
  GET /ro/state           GUI only (header X-GSVR-Rose: 1, else 403): ro_public_state() + install_set (the folder path stays inside the GUI)
  POST /ro/install?dir=<folder> | /ro/build_all[?force=1] | /ro/cancel[?scope=batch]   GUI only (header X-GSVR-Rose: 1), like /rose/*
  POST /game/retry?game=<id>                GUI only (header X-GSVR-Gui: 1): forget the background give-up of that game's failed packs (preconvert.GiveUp)
  POST /game/pause?game=<id>&paused=1|0    GUI only (header X-GSVR-Gui: 1): the Games overview's Convert now / Pause toggle; the
                          companion's background prebuilds / autorebuild skip that game (State.game_paused)
  GET /rose/state         GUI only (header X-GSVR-Rose: 1, else 403): the full rosebuild.state() incl. the install path
  GET /gui/status.json    GUI only (header X-GSVR-Gui: 1, else 403): the full status incl. games[].root / maps_root / host.
                          A world's /status.json (+ the /pack/wait.bin status) never carries a filesystem path; outside an allowed
                          world it is only {app, proto, port, v, companion, world, world_ok:false, seq, wait} (world_status()).
                          Every loopback request without that header counts as world contact.
status.json "host": {ram_total_mb, ram_free_mb, cpu_pct} = rounded numbers of this PC (-1 unknown; companion/hostinfo.py), the ROSE
                          world sizes its hidden neighbour zones from them (docs/design/rose_preload_adaptive.md)
status.json "build": [{kind: map|models|hologram|war3, mod, name, pct 0-100, eta_s (-1 unknown), state, stage}] = the converter runs in progress
(empty list when idle; companion/buildprog.py parses the converters' "@progress" stdout lines; stage = the current conversion stage, e.g. the
Unity converter's typetree / objects / textures / audio / write; old worlds ignore the extra field).
status.json "models_queue": the last 10 models= builds (live, warm, prewarm) as
[{req, spec, state: queued|building|ready|error, seconds, error?}], newest last; only inside an allowed world (never outside it).
status.json "game_progress": {"rev": 1, "games": {<game id>: {ready, total, building, failed, eta_s, parts, paused,
                          priority, failed_items}}} = per-game conversion progress against the cache (gameprogress.py;
                          "hl", "nfsu2", "ro", "rose", "unity.<game>" and plug-in rows; "games" stays the GAME-FOLDERS list).
status.json "nfsu2_prebuild": the NFSU2 background pre-builds - {ready, total, current, ...} for the garage (nfsprebuild.Prebuilder) and
.tracks {done, total, current, state} for the track packs, which is the same object as "nfsu2_track_prebuild" (nfsu2-tracks).
Requests from the world arrive as VRChat log lines:
  [GSVR-REQ] map=<mod>/<map> [req=<id>] [share=<16 hex>]   build+serve as current; share = the map's relay key (CS-SHARE:
                                            a cstrike map the player lacks is fetched from the relay by that key)
  [GSVR-REQ] next=<mod>/<map> [req=<id>]    prefetch into next slot
  [GSVR-SAVEIO] x1 <id> <i> <n> <crc> <tc> <game> <kind> <slot> <prov> <data>   save export chunk (saveio.py) -> <Documents>/GSVR/Saves/<game>/*.gsvrsave
  GET /save/inbox.txt      the pending save import (--import-save FILE or the GUI's /save/import?file=), 404 when none
  [GSVR-REQ] ping=<nonce>                   echoed in status.json "ping" (liveness + log latency check)
  [GSVR-REQ] rescan                         re-run ownership + map index
  [GSVR-REQ] play=1|0 [game=<mod>]          comp-throttle: the world is in a match / driving (heartbeat every 10-15 s; valid PLAY_TTL_S = 40 s after
                                            the last one, play=0 ends it at once). While it holds, background prebuilds (NFS / plug-in pre-build, model
                                            prewarm, warm=1 requests) wait; live requests still run. No flag = old behaviour (compatible).
                                            nfsu2-tracks: play=1 also stops the running track pre-build at once (it resumes after play=0).
  [GSVR-REQ] models=|map=|next= ... minrev=<n>   comp-conv: the world needs a converter of revision >= n (status.json "conv": {"<mod>": <rev>,
                                            "nfsu2": nfsu2pack-<n>}); an older companion answers state "error" ("companion too old ... update") instead of
                                            serving its outdated pack. Optional: no minrev = as before. Cached packs of an older converter can never be hit
                                            (the converter files are hashed into the cache key, also in the frozen build); status.json "hub".g.<mod> /
                                            .nfsu2 "stale" counts the packs an update made outdated until they are rebuilt.
  [GSVR-REQ] models=<mod> [req=<id>]        build/serve the weapon model+sound pack (status.json "models"); plug-in games add their own keys
  [GSVR-REQ] models=<mod> req=<id> warm=1  comp-preempt: a WARM request (the world stops at "ready", no download): lowest priority - a live
                                            models= request aborts its build and goes first; a plug-in pre-build item running (not nearly done)
                                            is aborted + requeued for a live request. Without warm=1 everything is as before (compatible).
  [GSVR-REQ] models=nfsu2.car.350z | nfsu2.room.crib01 | nfsu2.track.c4301 [req=<id>]   NFSU2: GSN1 pack (companion/nfsu2.py,
                                            tools/nfsu2_pack.py) on /pack/models.bin like the weapon packs
  [GSVR-REQ] models=unity.<game>.<scene> [req=<id>]   Unity game pack (GUP1, companion/unitygame.py) on /pack/models.bin,
                                            e.g. models=unity.cloverpit.main
  [GSVR-REQ] holo=<mod> maps=<a,b,c> [req=<id>]  build/serve the hub's hologram bundle of those maps (status.json "holo")
  [GSVR-REQ] ro=<map> [req=<id>]            Ragnarok Online: serve <ro dir>/ro__<map>.pack as GET /pack/ro.pack (status.json "ro", same fields as
                                            "rose"); missing / stale + data.grf folder known -> built by rosebuild.py (flavor RO, converter
                                            ro_conv), status.json "ro_build" = ro_public_state() (never a path); cache key = data.grf size + mtime.
                                            Multi map (docs/design/ro_multimap.md): the world asks for every map of ro_conv.PACKS one after the
                                            other (prontera, prt_in, prt_church, prt_fild08, izlude), one request + one download each; the slot
                                            always answers the LAST request, the other maps are built in the background in that order and
                                            status.json "ro".maps has one {state, progress} row per map
  [GSVR-REQ] rose=<name> [req=<id>]         ROSE: serve <rose dir>/rose__<name>.rpg1 as GET /pack/rose.rpg1 (status.json "rose");
                                            missing / stale + install known -> built by rosebuild.py ("rose" state "building",
                                            stage, progress 0..1, eta_s), status.json "rose_build" = rosebuild.public_state()
                                            (no user folder names: any world reads status.json)
  [GSVR-REQ] prewarm=<game> [req=<id>]      hub portal prewarm (companion/prewarm.py): build the game's spawn-area / last-played
                                            map pack into the cache and hold it in RAM, so the target world's first pack request
                                            is a cache hit. status.json "prewarm": {state, game, req, maps, size, seconds, hot};
                                            log "[prewarm] <game> ready <N> MB in <T> s". Never changes current / next.
  [GSVR-REQ] music=<Sound\\...mp3> slot=a|b  W3VR: serve that mp3 of the war3 install as GET /music/<slot>.mp3
                                            (status.json "music": {slot: path}); the world's video player decodes it
"""

import argparse, errno, http.server, json, os, queue, re, socket, struct, sys, tempfile, threading, time, types, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I drops the script dir from sys.path
import cacheguard
from cacheguard import open_cache as open
import requestids
import convert_speed
import loadpkg, oscgate   # noqa: E402  (load package: held GET / bundles / URL packs; OSC-out drive gate)
import builder, buildprog, buildsched, cachedir, gamereg, gameprogress, preconvert, hubstatus, plugins, csshare, nfsprebuild, nfsu2, games as games_mod, holo, hostinfo, i18n, logwatch, mapshare, models, prebuilt, prewarm, ro, rose, rosebuild, instance_guard, runtime, saveio, steam, unitygame, war3, wheel_osc, worlds   # noqa: E402
from version import VERSION                                        # noqa: E402  (single source of truth)
import owncontent                                                  # noqa: E402  (OWN-CONTENT: custom maps / mod folders, GET /custom.json)

APP = "gsvr-companion"          # status.json "app": the world + GUI accept a status only with this value
PROTO = 1                       # status.json "proto"
# Single source of truth for the port list (mirrored in GsvrSceneBuilder.CompanionPorts, checked by selftest.py).
# Outside 27000-27100 (Steam, FlexLM/Autodesk lmgrd uses 27080) and below 49152 (Windows dynamic range).
PORT_CANDIDATES = (38427, 41213, 44391)
EXIT_NO_PORT = 3
HERE = os.path.dirname(os.path.abspath(__file__))
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
# /pack/wait.bin (BUGS L-SLOT): VRChat allows one string load per 5 s per world; a status poll that only says "ready"
# wastes one slot, so the world may ask for the pack directly and the companion holds the answer until the build is
# done. WAIT_MAX_S stays well under the client's tolerance (warcraft3 docs/load_times.md, measured in the test
# client) and under the world's own no-answer watchdog.
WAIT_MAX_S = 20
MODELS_GRACE_S = 6.0     # nfsu2-load: hold a GET of an already served models slot this long for the world's next request line
WAIT_FRESH_S = 5.0      # a map request seen this recently (or during the hold) is what the waiting world asked for
WAIT_GRACE_S = 3.0      # no fresh request: give the log tailer this long to read the world's new request line
WAIT_MAGIC = b"GSVW"
MODELS_QUEUE_MAX = 10           # status.json "models_queue": the last models= builds (live / warm / prewarm), newest last
# PRIVACY: status.json (and the /pack/wait.bin status) is readable by ANY world (and only that). The full status with install paths
# and host numbers is GUI only: GET /gui/status.json with header GUI_HEADER: 1 (custom header = no CSRF from a web page, like /rose/state).
GUI_HEADER = "X-GSVR-Gui"
MIN_STATUS_KEYS = ("app", "proto", "port", "v", "companion", "world", "world_ok", "seq", "wait", "batch")   # the only keys outside an allowed world
_PATH_KEYS = {"root", "path", "install", "dir", "folder", "maps_root", "game_root", "cache_dir", "log_dir", "get_url"}
_PATH_KEY_SUFFIXES = ("_root", "_path", "_dir", "_folder")
# absolute paths inside free text (errors, hints): drive letters, UNC shares, POSIX home / mount / temp folders
# (a path ends at a quote / newline / ", " / "; " / ": " / " (" - but "Program Files (x86)" stays inside it)
_ABS_PATH_RE = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]|\\\\(?=[^\\\s])|<home>(?=[\\/]|$)"
                          r"|(?<![\w.~<>-])/(?:Users|home|root|Volumes|mnt|media|tmp|private|var|opt|run|srv|data)(?=/|\b))"
                          r"(?:(?! \((?!x86\))|, |; |: |[\"'<>|\r\n]).)*")


def _is_path_key(k):
    return isinstance(k, str) and (k in _PATH_KEYS or k.endswith(_PATH_KEY_SUFFIXES))


def strip_paths(obj):
    """status for a world: drops every path-like key (root, maps_root, install, *_root/_path/_dir ...) and replaces absolute
    paths inside strings with "<path>" (after rosebuild.scrub). Returns a new object; the GUI's full copy is untouched."""
    if isinstance(obj, dict):
        return {k: strip_paths(v) for k, v in obj.items() if not _is_path_key(k)}
    if isinstance(obj, (list, tuple)):
        return [strip_paths(v) for v in obj]
    if isinstance(obj, str) and obj:
        s = rosebuild.scrub(obj)
        return _ABS_PATH_RE.sub("<path>", s) if s else s
    return obj


def world_status(full):
    """status.json for a non-GUI client (= a VRChat world) from the full status: outside an allowed world only MIN_STATUS_KEYS;
    inside one the full status without any filesystem path (host numbers only there: the ROSE world's memory guard needs them)."""
    if not full.get("world_ok"):
        return {k: full.get(k) for k in MIN_STATUS_KEYS}
    out = strip_paths(full)
    return out


def changelevel_targets(bsp_path):
    """Map names of the trigger_changelevel entities in a GoldSrc BSP (v30 entity lump, lump 0): the levels a player
    can walk into from this map. Used to pre-convert them into the cache (map prefetch, no build wait at a change)."""
    import re
    try:
        with open(bsp_path, "rb") as fh:
            data = fh.read(64 << 20)
            if len(data) < 4 + 15 * 8:
                return []
            off, ln = csshare.bsp_lump_dir(data)[0]        # Blue Shift stores entities/planes swapped
            if off <= 0 or ln <= 0 or ln > 16 << 20:
                return []
            txt = data[off:off + ln].decode("latin-1", "replace")
    except (OSError, struct.error):
        return []
    out = []
    for blk in re.findall(r"\{([^{}]*)\}", txt):
        kv = dict(re.findall(r'"([^"]*)"\s*"([^"]*)"', blk))
        if kv.get("classname") == "trigger_changelevel" and kv.get("map"):
            m = kv["map"].strip().lower()
            if m and m not in out:
                out.append(m)
    return out


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def fetch_world_list(url, timeout=5):
    """wrld_… ids of a world list (one per line, # comments; worlds.txt of the release repo). Raises OSError/ValueError."""
    req = urllib.request.Request(url, headers={"User-Agent": "gsvr-companion/" + VERSION})
    ids = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r.read(64 * 1024).decode("utf-8", "replace").splitlines():
            w = line.split("#", 1)[0].strip()
            if w.startswith("wrld_") and 20 < len(w) < 64 and all(c.isalnum() or c in "_-" for c in w):
                ids.append(w)
    return ids


MAP_WATCH_S = 10                # the player's map folders are checked this often for new / changed maps
RESCAN_ON_MISS_S = 30           # a requested map that is not in the index triggers a rescan at most this often
GAMEPROGRESS_S = 5.0            # status.json "game_progress" is rebuilt this often (cache dir listing + catalogue checks)
UNITY_PARALLEL_MAX = 2             # Unity packs convert in-process (one Python process, GIL): at most this many at once
TRAM_ARGS = ("--only-model", "train", "--max-tex", "256")   # /pack/tram.bin: c0a0's intro tram (func_tracktrain "train", *12) only
WORLD_LIST_REFETCH_S = 30       # an unknown world re-reads --world-list at most this often (new official worlds)


def default_save_dir():
    """Where exported saves go: <Documents>/GSVR/Saves (plain files the user owns; nothing is uploaded)."""
    return os.path.join(os.path.expanduser("~"), "Documents", "GSVR", "Saves")


def default_cache_dir():
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "GSVR", "cache")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/GSVR")
    return os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "gsvr")


def gameprogress_row_of(gid):
    """registry game id -> the game_progress row id its pause / hold state is kept under ("cs" shares the HL row)"""
    g = gamereg.get(gid)
    return g.progress[0] if g is not None else gid


def progress_game_id(spec):
    """map request spec ('cstrike/de_dust2', 'unity.cloverpit.main', ...) -> status.json game_progress game id."""
    base = plugins.mod_of(spec)
    if base in steam.MOD_TO_APP:
        return "hl"
    if base == unitygame.MOD:
        bits = str(spec or "").split(".")
        return "unity." + bits[1] if len(bits) > 1 and bits[1] else base
    return base


_INDEX_WARNED = set()


def _index_warn(what, ex):
    """log a bad index entry once per kind (index_json must never raise, see State.index_json)"""
    key = (what.split("/")[0], type(ex).__name__)
    if key not in _INDEX_WARNED:
        _INDEX_WARNED.add(key)
        log(f"WARNING: index.json: entry {what} skipped/normalised ({type(ex).__name__}: {ex})")


def _index_row(n, i):
    """one /index.json map row; size / dir / title default when a plug-in game lists a bare entry ({"title": name})"""
    n = str(n)
    size = i.get("size", 0)
    row = {"name": n, "size": size if isinstance(size, (int, float)) and not isinstance(size, bool) else 0,
           "dir": i.get("dir") if isinstance(i.get("dir"), str) else "",
           "title": i.get("title") if isinstance(i.get("title"), str) else n}
    for k in ("folder", "cat", "info", "share"):
        if i.get(k):
            row[k] = i[k]
    return row


def _folder_sorted(maps):
    """Index order: by name; folder-annotated maps (war3) by folder path, then title, so the world meets its folders sorted."""
    if not any("folder" in i for i in maps.values()):
        return sorted(maps.items())
    low = lambda i, n: (str(i.get("folder") or {"classic": "Classic", "fun": "Fun Maps"}.get(i.get("cat"), "")).lower(),  # noqa: E731
                        str(i.get("title") or n).lower(), str(n))
    return sorted(maps.items(), key=lambda kv: low(kv[1], kv[0]))


class State:
    def __init__(self, args):
        self.args = args
        for folder in (args.cache_dir, getattr(args, "rose_dir", None), getattr(args, "ro_dir", None),
                       os.path.join(args.cache_dir, nfsu2.STREAM_DIR)):
            cacheguard.migrate_directory(folder)
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)    # notified on every slot / job change (wait_current)
        self.req_seen = None                              # monotonic time of the last map= request (wait_current)
        self.wait_delay = getattr(args, "wait_debug_delay", 0) or 0   # measurement only: first hold >= this long
        self.jobs = {"current": None, "next": None}      # latest pending request per slot (older ones dropped)
        self.wake = threading.Event()
        self.slots = {s: {"state": "idle", "map": None, "req": None, "size": 0, "key": None, "error": None,
                          "path": None, "seconds": None, "percent": None, "phase": None} for s in ("current", "next")}
        self.t_start = time.monotonic()
        self.seq, self.ping, self.world, self.world_ok = 0, None, None, not args.world_allow
        self.world_list_at = None                         # last --world-list fetch (monotonic; None = never)
        self.index_rev = 0
        self.port = None                                  # bound port (set by main before serving)
        self.ownership, self.index, self.games = {}, {}, []
        self.models, self.models_job, self.mconv = models.new_slot(), None, None   # /pack/models.bin (models.py)
        self.models_queue = []                     # status.json "models_queue": last MODELS_QUEUE_MAX models= builds (see _models_queue_*)
        self.models_warm_job = None                # comp-preempt: a warm models= request (warm=1, "stop at ready"): lowest priority, runs only when no live job waits
        self.models_warm_cancel, self.models_warm_mod = None, None   # comp-preempt: CancelToken + mod of the warm build running now (a live request for ANOTHER mod aborts it)
        self.xg = {}                               # plug-in games (plugins.py): per game id a dict of builders / pre-builders the plug-in keeps
        self.conv_revs = dict({g.MOD: g.conv_rev() for g in plugins.games() if hasattr(g, "conv_rev")}, nfsu2=nfsu2.conv_rev())   # comp-conv: converter revisions a world can require with minrev=
        self.gp_paused = set()                     # gameprogress: games the player paused in the GUI Games overview (background builds wait)
        self.game_order_path = os.path.join(args.cache_dir, "game_order.json") if getattr(args, "cache_dir", None) else None
        self.preconv = preconvert.Scheduler(order=self._load_game_order(),
                                            giveup=preconvert.GiveUp(os.path.join(args.cache_dir, preconvert.GIVEUP_FILE) if getattr(args, "cache_dir", None) else None),
                                            ver_fn=self._preconv_version,
                                            free_bytes=lambda: (cachedir.free_bytes(args.cache_dir) if getattr(args, "cache_dir", None) else None) or (1 << 60))
        self.preconv_cur = None                    # preconvert: the job the background worker builds right now
        self.gp_failures = gameprogress.FailureBook(os.path.join(args.cache_dir, "game_failures.json") if getattr(args, "cache_dir", None) else None)
        self._gp_cache = (0.0, None)               # gameprogress.build() result, refreshed every GAMEPROGRESS_S
        self.unity_levels, self._unity_levels_at = {}, 0.0   # scene request keys (level0..levelN) per installed Unity game: the pre-convert catalogue
        self.unity_scenes = {}                     # unitygame.scene_names() per installed Unity game (background scan, gameprogress)
        self._unity_scan_at = 0.0
        self._unity_scan_running = False
        self.nfspre = None                         # nfsu2-preload: NFSU2 garage background pre-build (nfsprebuild.Prebuilder), set by main
        self.nfstracks = None                      # nfsu2-tracks: NFSU2 track packs of the event catalogue in the background (nfsprebuild.TrackPrebuilder)
        self.umodels = None                        # Unity game packs (unitygame.py PackBuilder), set by main
        self.nfsmodels = None                      # Need for Speed Underground 2 GSN1 packs (nfsu2.py), set by main
        self.tileprebuild = nfsu2.TilePrebuild()   # background prebuild of the open-city tiles (docs/nfsu2_city.md), started by main
        self.models_wake = threading.Event()
        self.models_build_threads = {}                    # live-progress: in-process Unity builds run on their own thread (a paused / stale one never blocks the next live request)
        self.models_served = None                         # req of the models slot that was last downloaded (200) - wait_models holds a repeated GET for a newer request
        self.models_seen = None                           # monotonic time of the last models= request (wait_models)
        self.holo, self.holo_job, self.hconv = holo.new_slot(), None, None       # /pack/hologram.bin (holo.py)
        self.holo_wake = threading.Event()
        self.rose = rose.new_slot()             # /pack/rose.rpg1 (rose.py); packs built by rosebuild.py from the ROSE install
        self.rosebuild = rosebuild.init(getattr(args, "rose_dir", None), log=log, on_update=self.rose_update)
        self.ro = ro.new_slot()                 # /pack/ro.pack (ro.py); packs built by rosebuild.py (flavor RO) from the player's iRO data.grf folder
        self.robuild = rosebuild.Manager(getattr(args, "ro_dir", None), log=log, on_update=self.ro_update, flavor=rosebuild.RO)
        self.prewarm = []                       # mods whose model pack is built in the background (models_worker)
        self.prewarm_done = False
        self.warm = prewarm.new_slot()          # hub portal prewarm (`prewarm=<game>`, prewarm_worker)
        self.warm_job = None
        self.warm_wake = threading.Event()
        self.hot = prewarm.Hot()                # prewarmed packs in RAM (served by /pack/current.bin without a disk read)
        self.neighbors = []                     # (mod, map) levels next to the current map, pre-converted when idle
        self.wheel = None                            # wheel_osc.WheelOsc: wheel -> VRChat OSC input (--wheel-osc / POST /wheel/enable); built lazily
        self.drivegate = oscgate.DriveGate(apply=self._wheel_drive, mode=getattr(args, "drive_gate", "log"), log=log)   # log line or VRChat OSC-out InStation
        self.osc_listener = None                     # oscgate.Listener: started with the wheel (or by --osc-listen-log)
        self.vr_probe = buildsched.ProcessProbe()    # comp-scheduler: is VRChat running (idle rule); cached 10 s
        self.convert_speed_path = os.path.join(args.cache_dir, "conversion_settings.json")
        self.convert_speed = convert_speed.load(self.convert_speed_path)
        if getattr(args, "convert_speed", None) is not None:
            self.convert_speed = convert_speed.normalize(args.convert_speed)
            convert_speed.save(self.convert_speed_path, self.convert_speed)
        self.game_probe = buildsched.ProcessProbe(runner=convert_speed.GameProbe.running)
        self.game_probe.val = False
        self.on_laptop = convert_speed.battery_hint()
        # DEFAULT = beta.19 policy: one converter while VRChat or any detected game runs. A user-chosen
        # Eco/Balanced/Max level is the only thing that changes this (never selected automatically).
        self.worker_rule = buildsched.WorkerRule(
            vrchat=lambda: bool(self.vr_probe.running() or self.game_probe.running()),
            speed=lambda: self.convert_speed)   # comp-parallel: converter slots, re-read every 30 s
        self.played = {}                        # comp-scheduler: game id -> [times entered, last time (epoch s)]: P4 order (most / last played first)
        self.conv = None                        # the map converter (set by main; tram_slot builds the tram pack with it)
        self.tram_lock = threading.Lock()       # one tram pack build at a time
        self.w3conv = None                      # Warcraft III converter (tools/w3pack.py), set by main
        self.preview_lock = threading.Lock()    # one preview atlas build at a time
        self.last_miss_rescan = 0.0             # resolve(): rescan when a requested map is missing (throttled)
        self.last_watch = 0.0                   # maps_changed(): last folder check
        self.watch_sig = None
        self.music = {"a": (None, None), "b": (None, None)}   # W3VR S5: slot -> (path, mp3 bytes)
        # SAVE-IO (saveio.py): export chunks from the world log -> envelope files in the save folder; the one pending import -> /save/inbox.txt
        self.save_asm = saveio.Assembler(getattr(args, "save_dir", None) or default_save_dir(), log)
        self.save_inbox = saveio.Inbox()
        # MAP-RELAY (mapshare.py): host -> guests map file transfer through a relay; off while relay_url is empty
        self.relay_url = (getattr(args, "relay_url", "") or "").strip()
        self.autodownload = getattr(args, "map_autodownload", "on")
        self.sharer = mapshare.Sharer(self.relay_url, args.cache_dir, log) if self.relay_url else None
        # CS-SHARE (csshare.py): the same relay for custom Counter-Strike maps (+ their custom files)
        self.cs_sharer = csshare.CsSharer(self.relay_url, args.cache_dir, log) if self.relay_url else None
        self.cs_keys = csshare.ShareKeys(args.cache_dir, csshare.load_extra_stock(args.cache_dir)) if self.relay_url else None
        self.share_thread = None                           # background hasher of the CS share keys (add_share_keys)
        self.ask = {}                                      # key16 -> None (pending) | True | False (the player's answer)
        self.fetch_failed = {}                             # key16 -> monotonic time of the last failed fetch
        # OWN-CONTENT (owncontent.py): the player's custom maps / mod folders, listed at /custom.json (additive: index.json is untouched)
        self.own_content = owncontent.Scanner(args.cache_dir, log)
        self.rescan()

    # ---- ownership + index -------------------------------------------------------------------
    def rescan(self):
        a = self.args
        if a.prebuilt_dir:
            own, idx = prebuilt.scan(a.prebuilt_dir, a.prebuilt_mod)
            log(f"prebuilt dir: {os.path.abspath(a.prebuilt_dir)} (no game files used, ownership = packs present)")
            with self.lock:
                self.ownership, self.index = own, idx
                self.index_rev += 1
                self.seq += 1
            for mod, e in sorted(own.items()):
                if e["allowed"]:
                    log(f"  {mod:9s} ALLOWED ({e['reason']}): " + ", ".join(sorted(idx[mod]["maps"])))
            if not idx:
                log("WARNING: no <mod>__<map>.bin packs found (use --prebuilt-mod MOD for bare <map>.bin names)")
            self.prune_nfsu2_failures()
            return
        for line in steam.discovery_report(a.steam_root, a.game_root):
            log(line)
        if a.game_root:
            own = steam.ownership_manual(a.game_root, set(a.mods.split(",")) if a.mods else None)
        else:
            root = a.steam_root or steam.find_steam_root()
            if not root:
                log("WARNING: Steam not found - nothing will be served (use --steam-root or --game-root)")
            own = steam.ownership_from_steam(root)
        cs = own.get("cstrike", {})
        nonsteam = []
        if not cs.get("allowed"):
            for line in steam.non_steam_hint_lines(False):
                log(line)
            try:
                nonsteam = steam.detect_non_steam()          # cached by the call above
            except Exception:                                # noqa: BLE001
                nonsteam = []
        idx = steam.build_index(own)
        if not a.no_war3:                               # Warcraft III (not a Steam app: own install check, war3.py)
            w_own = war3.ownership(a.war3_root)
            own.update(w_own)
            fans = list(a.war3_maps or [])
            if getattr(self, "relay_url", ""):           # fallback folder for fetched maps (Maps folder not writable)
                fans.append(mapshare.download_fallback_dir(a.cache_dir))
            idx.update(war3.build_index(w_own, fans, a.cache_dir))
            self.watch_sig = war3.LAST_SCAN.get("pre_sig")   # baseline = taken BEFORE the scan: files that land while it hashes trigger one more rescan
        for _g, (x_own, x_idx) in plugins.each_game("scan", a):      # plug-in games (plugins.py): ownership + index
            own.update(x_own)
            idx.update(x_idx)
        if not getattr(a, "no_nfsu2", False):           # Need for Speed Underground 2 (EA registry / Program Files / --nfsu2-root; nfsu2.py)
            n_own = nfsu2.ownership(getattr(a, "nfsu2_root", None))
            own.update(n_own)
            idx.update(nfsu2.build_index(n_own))
        if not getattr(a, "no_unity", False):           # Unity games (BYOG): CloverPit via Steam app 3314790 / --unity-root (unitygame.py)
            u_own = unitygame.ownership(getattr(a, "unity_root", None), a.steam_root)
            own.update(u_own)
            idx.update(unitygame.build_index(u_own))
        missing_keys = self.add_share_keys(idx)
        games = games_mod.games_section(own, a.war3_root, a.war3_maps, nonsteam)
        ug = unitygame.game_entry(own)
        if ug is not None:
            games.append(ug)
        for _g, cg in plugins.each_game("game_entry", own):
            if cg is not None:
                games.append(cg)
        ng = nfsu2.game_entry(own)
        if ng is not None:
            games.append(ng)
        with self.lock:
            self.ownership, self.index, self.games = own, idx, games
            self.index_rev += 1
            self.seq += 1
        self.start_share_hasher(missing_keys)          # only now: the hasher writes into self.index
        self.scan_own_content(own, idx)
        self.ensure_plugin_games()
        self.prune_nfsu2_failures()
        for mod, e in own.items():
            log(f"  {mod:9s} {'ALLOWED' if e['allowed'] else 'denied '} ({e['reason']})"
                + (f" — {len(idx[mod]['maps'])} maps" if mod in idx else "")
                + (f", {idx[mod]['skipped']} skipped (unsafe names)" if idx.get(mod, {}).get("skipped") else ""))

    def scan_own_content(self, own, idx):
        """OWN-CONTENT: list custom maps / mod folders of the scanned installs (cheap) and start the per-map reports in the
        background. Never raises and never touches self.index: /index.json stays what it was."""
        oc = getattr(self, "own_content", None)
        if oc is None:
            return
        try:
            oc.set_content(owncontent.scan(own, idx, csshare.load_extra_stock(self.args.cache_dir), log))
        except Exception as ex:                          # noqa: BLE001 - extra content never stops the companion
            log(f"WARNING: own content scan failed ({type(ex).__name__}: {ex})")

    def prune_nfsu2_failures(self):
        """Forget remembered nfsu2 car/tune failures that the current capability index calls not applicable. Older
        companions scheduled tuning for every geometry folder and stored the converter's exit-1 tracebacks; traffic and
        the parts libraries have no tuning parts, so they must be skipped ('not applicable') instead of staying failed."""
        entry = (self.index or {}).get(nfsu2.MOD) or {}
        if not entry.get("car_classes"):
            return
        try:
            stale = gameprogress.nfsu2_stale_failures(self.gp_failures.items(nfsu2.MOD), entry)
        except Exception:                                   # noqa: BLE001 - a broken index just keeps the book as it is
            return
        for f in stale:
            name = f.get("name") if isinstance(f, dict) else str(f)
            if name:
                self.gp_failures.forget(nfsu2.MOD, name)
        if stale:
            log(f"nfsu2: forgot {len(stale)} not-applicable car/tune failure(s) from an older companion")

    def ensure_plugin_games(self):
        """plug-in games: converters, created as soon as the index has the game: at startup AND after a later rescan"""
        if self.args.prebuilt_dir:
            return
        plugins.each_game("ensure", self)

    def add_share_keys(self, idx):
        """CS-SHARE: every non-stock cstrike map gets "share" = the 16-hex relay key (SHA-256 prefix of its .bsp) in the index, so
        the world (map browser) can hand it to every player's companion. Only while a relay is configured. The scan itself never
        hashes: keys come from the cache; the maps without one are hashed one by one in a background thread (index_rev moves
        when keys arrive), and a map that is about to be served is hashed at once (serve_share_key). Stale cache entries are pruned."""
        if not self.cs_keys:
            return []
        live, missing = set(), []
        for mod in csshare.MODS:
            for name, m in idx.get(mod, {}).get("maps", {}).items():
                ck = self.cs_keys.cache_key(m["path"])
                if ck is not None and not csshare.is_stock_map(name, self.cs_keys.extra):
                    live.add(ck[0])
                k = self.cs_keys.key(name, m["path"], compute=False)
                if k:
                    m["share"] = k
                elif ck is not None and not csshare.is_stock_map(name, self.cs_keys.extra):
                    missing.append((mod, name, m["path"]))
        self.cs_keys.prune(live)
        self.cs_keys.save()
        return missing

    def start_share_hasher(self, missing):
        if missing and not (self.share_thread and self.share_thread.is_alive()):
            self.share_thread = threading.Thread(target=self._hash_share_keys, args=(missing,), daemon=True)
            self.share_thread.start()

    def _hash_share_keys(self, missing):
        got = 0
        for mod, name, path in missing:
            k = self.cs_keys.key(name, path)
            if not k:
                continue
            with self.lock:
                m = self.index.get(mod, {}).get("maps", {}).get(name)
                if m is not None and m.get("path") == path and m.get("share") != k:
                    m["share"] = k
                    got += 1
        if got:
            with self.changed:
                self.index_rev += 1
                self.seq += 1
                self.changed.notify_all()
        self.cs_keys.save()

    def serve_share_key(self, mod, name, m):
        """a map is being served: make sure its key is hashed and in the index now (index_rev moves when it is new)"""
        if not self.cs_keys or mod not in csshare.MODS or m.get("share"):
            return
        k = self.cs_keys.key(name, m["path"])
        if k:
            with self.changed:
                m["share"] = k
                self.index_rev += 1
                self.seq += 1
                self.changed.notify_all()
            self.cs_keys.save()

    def index_json(self):
        """Index format: "v": 1 always; "fv": 2 = maps carry "folder" / "cat" (MAP-FOLDERS, docs/NOTES_glue.md of the
        WC3 repo). A world that does not know them uses "dir" as before; a companion without them sends no "fv".
        Never raises (beta.20 hotfix: a plug-in map entry without "size"/"dir" -> KeyError -> index.json closed the
        connection and the HL/CS world got no map list): every mod / map is built on its own; a bad one is normalised
        (missing size/dir/title get defaults) or skipped, and logged once."""
        with self.lock:
            out = {"v": 1, "rev": self.index_rev, "mods": {}}
            fv = False
            for m, e in sorted(self.index.items(), key=lambda kv: str(kv[0])):
                try:
                    maps = e.get("maps") or {}
                    rows = []
                    try:
                        ordered = _folder_sorted(maps)
                    except Exception as ex:               # noqa: BLE001
                        _index_warn(f"sort {m}", ex)
                        ordered = list(maps.items())
                    for n, i in ordered:
                        try:
                            rows.append(_index_row(n, i))
                            fv = fv or "folder" in i
                        except Exception as ex:           # noqa: BLE001
                            _index_warn(f"{m}/{n}", ex)
                    out["mods"][m] = {"appid": e.get("appid", 0), "name": e.get("name", m), "maps": rows}
                except Exception as ex:                   # noqa: BLE001
                    _index_warn(f"mod {m}", ex)
            if fv:
                out["fv"] = 2
            return out

    def note_world_contact(self, path, ua):
        """any loopback request that is not the GUI (no GUI_HEADER) = probably the world (VRChat's loaders send different User-Agents
        per platform). Only feeds log_ok() (is VRChat's log being watched while the world polls?) - the GUI no longer shows a world state.
        The first one per session is logged with its User-Agent + path (no query, no private data) for diagnosis."""
        self.unity_poll_t = time.time()
        if not getattr(self, "_contact_logged", False):
            self._contact_logged = True
            log(f"world contact: first world request this session: {path} UA={(ua or '-')[:160]}")

    def log_ok(self):
        """False = the watched VRChat log folder has no fresh output_log although the world polls status.json
        (UnityPlayer). A plain bool: status.json is public, no folder names."""
        d = getattr(self.args, "vrchat_log_dir", None)
        if time.time() - getattr(self, "unity_poll_t", 0) > 120:
            return True                                 # nobody from VRChat asks: nothing to warn about
        now = time.time()
        c = getattr(self, "_log_ok_cache", None)
        if c is None or now - c[0] > 5:
            c = self._log_ok_cache = (now, logwatch.log_health(d)[0])
        if not c[1] and not getattr(self, "_log_warned", False):
            self._log_warned = True
            log("WARNING: " + logwatch.LOG_WARNING)
        return c[1]

    SNAP_MIN_S = 0.5            # the background snapshot thread: at most one status build per this many seconds ...
    SNAP_DUTY = 3.0             # ... and sleeps at least SNAP_DUTY x the build time (duty <= 25 %)

    def start_snapshots(self, stop):
        """/status.json and /gui/status.json serialise a snapshot built by ONE background thread (constant time, however many pollers and however busy the
        service is); a snapshot older than status_snapshot()'s max age falls back to a live build."""
        self._snap = None
        def loop():
            while not stop.is_set():
                t0 = time.monotonic()
                try:
                    d = self.status_json()
                    self._snap = (time.monotonic(), d, time.monotonic() - t0)
                except Exception as e:                          # noqa: BLE001 - a failing build keeps the last snapshot
                    log(f"status snapshot failed: {type(e).__name__}: {e}")
                stop.wait(max(self.SNAP_MIN_S, self.SNAP_DUTY * (time.monotonic() - t0)))
        threading.Thread(target=loop, daemon=True, name="status-snapshot").start()

    def status_snapshot(self):
        """the last snapshot (a dict: callers must not mutate it) while it is fresh enough, else a live status_json()"""
        s = getattr(self, "_snap", None)
        if s is not None:
            age = time.monotonic() - s[0]
            if age < max(2.0, 4.0 * s[2]):
                return s[1]
        return self.status_json()

    def status_json(self):
        rb = self.rosebuild.state(cached=True)            # outside self.lock; no disk IO (rows refreshed off the request path)
        with self.lock:
            d = self._status_locked()
        d["rose"].update(rose_summary(d["rose"], rb))
        d["rose"]["error"] = rosebuild.scrub(d["rose"].get("error"))      # status.json is public: no user folder names
        d["rose"]["text"] = rosebuild.scrub(d["rose"]["text"])
        d["rose_build"] = rosebuild.public_state(rb)
        d["wheel"] = {k: v for k, v in self.wheel_state().items() if k in ("enabled", "state", "calibrated")}
        rob = self.robuild.state(cached=True)
        d["ro"].update(ro_summary(d["ro"], rob))
        d["ro"]["error"] = rosebuild.scrub(d["ro"].get("error"))
        d["ro"]["text"] = rosebuild.scrub(d["ro"]["text"])
        d["ro_build"] = ro_public_state(rob)
        d["test_scenario"] = rose.test_scenario(getattr(self.args, "rose_dir", None)) or rose.test_scenario(getattr(self.args, "ro_dir", None))      # one-build test rounds (docs/testing.md); "" outside the test container
        npub = None
        xhub = {k: v for _g, r in plugins.each_game("status", self, d) for k, v in (r or {}).items()}      # plug-in games: status keys + hub entries
        if self.nfspre is not None:
            npub = d["nfsu2_prebuild"] = self.nfspre.public()      # nfsu2-preload: 29 car + 29 tune packs in the background (nfsprebuild.py)
        tpub = None
        if self.nfstracks is not None:                            # nfsu2-tracks: track packs of the event catalogue ({done, total, current})
            tpub = self.nfstracks.public()
            d["nfsu2_track_prebuild"] = tpub
            if self.nfspre is not None:
                d["nfsu2_prebuild"]["tracks"] = tpub              # the garage status keeps its fields + the track queue
            else:
                npub = d["nfsu2_prebuild"] = tpub                 # garage pre-build off: nfsu2_prebuild is the track progress
        try:      # comp-status: the hub board's honest per game summary (hubstatus.py); a failure here must never break status.json
            d["hub"] = hubstatus.build(
                ro=hubstatus.game(rob, getattr(self.robuild.conv, "NO_PREBUILD", ()), pause=self.hub_pause("ro")),   # Bestandsschutz: hub numbers stay as in beta.17
                rose=hubstatus.game(rb, getattr(self.rosebuild.conv, "NO_PREBUILD", ()), pause=self.hub_pause("rose")),
                extra=xhub, up=time.monotonic() - self.t_start,
                nfsu2=hubstatus.prebuild(npub) if npub is not None else None)
        except Exception as e:                        # noqa: BLE001
            d["hub"] = {"rev": 1, "up": 0, "g": {}, "error": str(e)[:80]}
        if convert_speed.is_level(getattr(self, "convert_speed", None)):
            # An explicit Eco/Balanced/Max choice is advertised; DEFAULT keeps the beta.19
            # status shape exactly (no automatic level is reported).
            d["conversion"] = {"speed": self.convert_speed,
                               "game_running": self.game_probe.val if self.convert_speed == "max" else False,
                               "laptop": getattr(self, "on_laptop", False)}
            if "hub" in d:
                d["hub"]["conversion_speed"] = d["conversion"]["speed"]
        d["sched"] = buildsched.SCHED.status()                   # comp-scheduler: mode / cap / running, paused, waiting jobs + the last decisions
        d["conv"] = dict(self.conv_revs)                        # comp-conv: converter revisions (per game; nfsu2 pack-<n>): worlds log / require them (minrev=)
        d["game_progress"] = self.game_progress(d, rb=rb, rob=rob, npub=npub, tpub=tpub)   # per-game conversion progress (gameprogress.py)
        d["host"] = hostinfo.HOST.public()                 # ADAPTIVE PRELOAD memory guard (docs/design/rose_preload_adaptive.md): 3 rounded numbers, cached 5 s, outside self.lock
        return d

    def rose_update(self, name, fields):
        """rosebuild -> the "rose" slot: progress / ready / error of the build the world is waiting for"""
        with self.changed:
            if self.rose.get("name") != name or self.rose.get("state") != "building":
                return
            self.rose.update(fields)
            self.seq += 1
            self.changed.notify_all()
        if fields.get("state") in ("ready", "error"):
            log(f"  rose {name}: {fields['state']}" + (f" ({fields['size']} bytes)" if fields["state"] == "ready"
                                                       else f" ({fields['error']})"))

    def ro_update(self, name, fields):
        """rosebuild (flavor RO) -> the "ro" slot: progress / ready / error of the build the world is waiting for"""
        with self.changed:
            if self.ro.get("name") != name or self.ro.get("state") != "building":
                return
            self.ro.update(fields)
            self.seq += 1
            self.changed.notify_all()
        if fields.get("state") in ("ready", "error"):
            log(f"  ro {name}: {fields['state']}" + (f" ({fields['size']} bytes)" if fields["state"] == "ready"
                                                     else f" ({fields['error']})"))

    def _status_locked(self):
        pub = {s: {k: v for k, v in d.items() if k != "path"} for s, d in self.slots.items()}
        st = pub["current"]
        return {"app": APP, "wait": getattr(self.args, "wait_max", 0), "batch": nfsu2.BATCH_PARTS, "direct": 1, "stream": 1, **loadpkg.status_keys(), "drivegate": self.drivegate.public(), "proto": PROTO, "port": self.port, "v": 1, "companion": VERSION, "seq": self.seq, "time": int(time.time()),
                "state": st["state"], "map": st["map"], "req": st["req"], "size": st["size"],
                "key": st["key"], "error": st["error"], "seconds": st["seconds"], "next": pub["next"],
                "percent": st["percent"], "phase": st["phase"],
                "ask": [k for k, v in self.ask.items() if v is None][:1],
                "ping": self.ping, "world": self.world, "world_ok": self.world_ok,
                "save_inbox": self.save_inbox.public(), "save_last": self.save_asm.last,
                "index_rev": self.index_rev, "log": self.args.vrchat_log_dir is not None, "log_ok": self.log_ok(),
                "models": models.public(self.models),
                "models_queue": [{k: v for k, v in e.items() if not k.startswith("_")} for e in self.models_queue],
                "nfsu2_tile_prebuild": self.tileprebuild.status(),
                "holo": holo.public(self.holo),
                "rose": rose.public(self.rose),
                "ro": ro.public(self.ro),
                "prewarm": prewarm.public(self.warm),
                "build": buildprog.TRACKER.public(),
                "music": {s: p for s, (p, _d) in self.music.items()},
                "ownership": {m: e["allowed"] for m, e in sorted(self.ownership.items())},
                "games": self.games,
                "war3_versions": self.index.get(war3.MOD, {}).get("versions", [])}

    def _set(self, slot, **kw):
        with self.lock:
            self.slots[slot].update(kw)
            self.seq += 1
            self.changed.notify_all()

    def tram_slot(self):
        """/pack/tram.bin: the original c0a0 intro tram (brush model "train", empty world) from the player's OWN valve install,
        built on first use (about a second) and cached. -> {state: ready|missing|failed, path, key}; missing = valve/c0a0 not
        installed / mod not allowed (the route answers 404). In --prebuilt-dir mode it is the pack valve__c0a0_tram.bin."""
        with self.lock:
            e = self.index.get("valve")
            m = e["maps"].get("c0a0_tram" if self.args.prebuilt_dir else "c0a0") if e else None
        if not m or self.conv is None:
            return {"state": "missing", "path": None, "key": None}
        try:
            with self.tram_lock:
                r = self.conv.build(self.args.cache_dir, "valve", "c0a0_tram", m["path"], e["game_root"],
                                    os.path.join(e["game_root"], m["dir"]), log=log, extra=TRAM_ARGS)
        except RuntimeError as ex:
            log(f"tram pack failed: {ex}")
            return {"state": "failed", "path": None, "key": None}
        return {"state": "ready", "path": r["path"], "key": r["key"]}

    def wait_current(self, max_s=None):
        """/pack/wait.bin: block (this request's thread only) until the current slot has an answer for the world's
        latest request, at most max_s seconds -> (slot copy, status dict) taken under one lock. Busy (queued /
        building / a job pending) -> wait; idle/ready/error with a fresh request -> at once; no fresh request -> up
        to WAIT_GRACE_S for the log tailer to read one. The world can't put its req into the URL (VRCUrls are
        baked), so it checks the trailer's req/map itself."""
        max_s = getattr(self.args, "wait_max", 0) if max_s is None else max_s
        t0 = time.monotonic()
        with self.changed:
            delay, self.wait_delay = self.wait_delay, 0
            while True:
                now = time.monotonic()
                s = self.slots["current"]
                busy = self.jobs["current"] is not None or s["state"] in ("building", "queued", "fetching")
                fresh = self.req_seen is not None and self.req_seen > t0 - WAIT_FRESH_S
                if not self.world_ok:
                    end = t0                                      # nothing will be served: answer the status now
                elif busy:
                    end = t0 + max_s
                elif fresh:
                    end = t0
                else:
                    end = t0 + min(WAIT_GRACE_S, max_s)
                end = max(end, t0 + min(delay, 600))             # --wait-debug-delay (measurement runs only)
                if now >= end:
                    return dict(s), self._status_locked()
                self.changed.wait(end - now)

    def wait_models(self, max_s=None):
        """/pack/models.bin of a box-aware world (status.json "batch"): the world asks for the pack without a status poll first; while the models
        request is queued / building hold (this request's thread only), at most max_s -> slot copy. A ready / idle / error slot is answered at once, so an
        old world that only downloads after its own status poll never waits. The world checks the req inside the GSB1 head itself (a stale slot, e.g.
        the log line not read yet, is answered as it is: the world asks again)."""
        max_s = getattr(self.args, "wait_max", 0) if max_s is None else max_s
        t0 = time.monotonic()
        with self.changed:
            while True:
                busy = self.models_job is not None or self.models.get("state") in ("building", "queued")
                end = t0 + max_s if busy and self.world_ok else t0
                if not busy and self.world_ok and self.models_served is not None and self.models.get("req") == self.models_served:
                    # nfsu2-load: this slot (a request of the world) was already downloaded once and nothing newer is pending -> this GET belongs to a
                    # request whose log line the tailer has not read yet. Hold for it (<= MODELS_GRACE_S) instead of answering the stale pack: the
                    # world then needs ONE string load per request (no status poll, no wrong-pack retry with backoff). An old world re-reading its
                    # own pack loses at most MODELS_GRACE_S once.
                    end = t0 + min(MODELS_GRACE_S, max_s)
                now = time.monotonic()
                if now >= end:
                    return dict(self.models)
                self.changed.wait(end - now)

    def refresh_world_list(self):
        """A world outside --world-allow: re-read --world-list (an official world published after the start must
        not need a companion restart). True when new ids were added."""
        url = self.args.world_list
        if not url or (self.world_list_at is not None and time.monotonic() - self.world_list_at < WORLD_LIST_REFETCH_S):
            return False
        self.world_list_at = time.monotonic()
        try:
            new = set(fetch_world_list(url)) - self.args.world_allow
        except (OSError, ValueError) as e:
            log(f"world list not reachable ({e})")
            return False
        if new:
            self.args.world_allow |= new
            log(f"world list: +{len(new)} official world(s) from {url}")
        return bool(new)

    # ---- commands from the log -----------------------------------------------------------------
    def handle(self, kind, val):
        if kind == "saveio":                                      # export chunk of the world (saveio.py); only inside an allowed world
            if self.world_ok:
                self.save_asm.feed(val)
            return
        if kind == "wheeldrive":                                    # '[GSVR-WHEEL] drive=1|0' (seat enter / exit): the only time OSC axes may be sent
            if self.world_ok:
                self.drivegate.on_log(val)                         # oscgate.DriveGate: the log line or VRChat's OSC-out InStation -> wheel.set_drive
            return
        if kind == "load":                                          # '[GSVR-LOAD] state=loading|complete world=<id>' (GTA: '[GSVR-GTA] loading' / 'load complete')
            st, wid = val
            with self.lock:
                if wid is None or wid == self.world:
                    self.load_state = {"state": st, "world": self.world, "t": time.monotonic()}
                    self.seq += 1
            log(f"load: {st} ({self.world})")
            buildsched.SCHED.poke()
            return
        if kind == "world":
            self.load_state = None                                  # a (re)join starts a new load: the world announces it again
            ok = not self.args.world_allow or val in self.args.world_allow
            if not ok and self.refresh_world_list():
                ok = val in self.args.world_allow
            changed = val != self.world
            with self.lock:
                self.world_t = time.time()                      # every join / rejoin (the GTA world counts as loading from here until its 'complete' line)
                if changed:
                    self._contact_logged = False                # log the first request inside the new world again
                self.world, self.world_ok = val, ok
                self.drivegate.on_world()                       # a (re)join: not seated until the world / OSC-out says so
                self.seq += 1
            log(f"world: {val} ({'allowed' if ok else 'NOT in --world-allow, requests ignored'})")
            if changed and ok:                                  # comp-scheduler: P3 / P4 follow the world; no converter is stopped (paused / resumed there)
                self.note_played(self.game_now())
                buildsched.SCHED.set_world(self.world_key())     # live-progress: the previous world's build is demoted / paused, the new world's live request goes first
            buildsched.SCHED.poke()
            return
        cmd = val
        if "play" in cmd:                                    # comp-throttle: heartbeat of the world ("in a match / driving")
            if self.world_ok:
                self.set_play(cmd["play"])
            if set(cmd) <= {"play", "game", "req"}:
                return                                       # heartbeats are not logged one by one (set_play logs the changes)
        log(f"request: {cmd}")
        if not self.world_ok:
            log("  ignored: current world not in --world-allow")
            return
        if "nfstrack" in cmd:                                # nfsu2-tracks: the garage highlighted / selected these tracks: build them first (hint, no pack is served)
            tp = getattr(self, "nfstracks", None)
            if tp is not None:
                for t in str(cmd["nfstrack"])[:200].split(","):
                    if tp.want(t.strip()):
                        log(f"  nfsu2 track pre-build: {t.strip().lower()} goes first (the garage selected it)")
                    buildsched.SCHED.boost("nfsu2.track." + t.strip().lower(), buildsched.HINT)      # P2: running now = no longer background
            if set(cmd) <= {"nfstrack", "game", "req"}:
                return
        if "ping" in cmd:
            with self.lock:
                self.ping, self.seq = cmd["ping"][:64], self.seq + 1
        if "rescan" in cmd:
            self.rescan()
        plugins.each_game("handle_cmd", self, cmd)                # plug-in games: their own [GSVR-REQ] keys
        if "music" in cmd and cmd.get("slot") in ("a", "b"):
            with self.lock:
                ent = self.index.get(war3.MOD)
            source = cacheguard.fingerprint(ent["game_root"]) if ent else None
            data = war3.music_bytes(ent, cmd["music"], log=log)
            with self.lock:
                self.music[cmd["slot"]] = (cmd["music"] if data else None, data)
                self.__dict__.setdefault("music_sources", {})[cmd["slot"]] = source
                self.seq += 1
            log(f"  music {cmd['slot']}: {cmd['music']} ({len(data) if data else 'not found'} bytes)")
        if "models" in cmd and not self.minrev_reject("models", cmd):
            warm = str(cmd.get("warm", "")).lower() in ("1", "true", "yes")      # comp-preempt: optional, an old companion / world ignores it
            mspec = cmd["models"]
            # Unity warm requests are explicit world demand, not preconvert work.
            # Admit them even while playing; only unsolicited prebuild stays P3/P4.
            if mspec.startswith(unitygame.MOD + "."):
                warm = False
            if (mspec.startswith(nfsu2.MOD + ".") or mspec.startswith("gtavc.")) and (cmd.get("box") or "," in mspec):       # nfsu2 / gtavc box: several packs in one download (GSB1)
                mspec = mspec[:600] + ("," if "," not in mspec else "")
            else:
                mspec = mspec[:64]
            if mspec.startswith(unitygame.MOD + ".") and unitygame.parse_spec(mspec) is not None and not mspec.endswith(unitygame.V2_SUFFIX):
                # pack format v2 (DXT textures, header 4) only for a loader that says fmt=2; a world without it (already live, v1 loader) keeps getting the v1 pack
                try:
                    fmt = int(str(cmd.get("fmt", "1"))[:3] or 1)
                except ValueError:
                    fmt = 1
                if fmt >= 2:
                    mspec += unitygame.V2_SUFFIX
            xg_fmt = plugins.game_of(mspec)
            if xg_fmt is not None and getattr(xg_fmt, "spec_v2", None) is not None:      # plug-in game with the pack format negotiation (ut2004.<map>@v2)
                try:
                    fmt = int(str(cmd.get("fmt", "1"))[:3] or 1)
                except ValueError:
                    fmt = 1
                mspec = xg_fmt.spec_v2(mspec, fmt)
            job = (mspec, cmd.get("req", "")[:32] or None)
            with self.lock:
                self.models_seen = time.monotonic()
                kind = "warm" if warm else "live"
                prev = self.models_warm_job if warm else self.models_job
                if prev is not None and prev != job:            # the pending job it replaces is never built
                    self._models_queue_fail_locked(prev[0], prev[1], kind, "superseded by a newer request")
                if self._models_queue_find_locked(mspec, job[1], kind) is None:
                    self._models_queue_add_locked(mspec, job[1], kind)
                if warm:
                    self.models_warm_job = job                      # never overwrites a pending live job
                else:
                    self.models_job = job
                    self.models_flags = {"mphy": 2 if str(cmd.get("mphy", "")) == "2" else str(cmd.get("mphy", "")) == "1", "vphy": str(cmd.get("vphy", "")) == "1", "catlas": str(cmd.get("catlas", "")) == "1", "wc": str(cmd.get("wc", "")) == "1"}        # nfsu2pack-16 negotiation (nfsu2.REQUEST): only this live job's builds may carry the MPHY section; catlas=1 (city tiles): geometry only, rectangles into the shared city atlas (nfsu2.catlas.<r>)
                    if self.models_flags.get("catlas"):
                        self.tileprebuild.catlas = True                    # a world that negotiates the shared atlas: the background tile prebuild builds that variant (+ the atlas) from now on
                    if self.models_warm_cancel is not None and self.models_warm_mod != job[0]:   # a warm build of ANOTHER pack runs: the live request must not wait behind it
                        self.models_warm_cancel.cancel()                                          # (the same pack: let it finish, the live job is then a cache hit)
                # answer at once with the new req: the world sees "building" for ITS request (not a stale req of
                # a previous visit / a prewarm build that is still running) and keeps waiting instead of re-asking
                live_busy = warm and (self.models_job is not None or self.models.get("state") == "building")
                if (self.models.get("req") != job[1] or (job[1] is not None and self.models.get("mod") != job[0])) and self.models.get("state") != "ready" and not live_busy:   # req-less legacy requests: unchanged beta.19 behaviour
                    self.models.update(state="queued", mod=job[0], req=job[1], error=None)
                    self.seq += 1
                if getattr(self, "changed", None) is not None:
                    self.changed.notify_all()
            xg = plugins.game_of(job[0])
            # comp-scheduler: a live models= request no longer aborts a pre-build item: its converter is PAUSED (buildsched, P1) while the live
            # converter runs and continues afterwards. The item the request waits for (wait_same) is boosted to live priority.
            if not warm:
                with buildsched.SCHED.scope(buildsched.LIVE, request=("models", job[0], job[1])):
                    self.boost_same(job[0])
            self.models_wake.set()
        if "rose" in cmd:
            name, req = cmd["rose"][:64], cmd.get("req", "")[:32] or None
            ok = rose.valid_name(name)
            # one lock over request() + the slot write: an instant ready / error from the build thread (rose_update, which needs
            # this lock and only applies to a "building" slot of that name) lands AFTER the slot shows this request, never before
            # (it was lost and the slot stuck in "building"). No deadlock: rosebuild never calls rose_update with its own lock held.
            with self.lock:
                r = self.rosebuild.request(name) if ok else \
                    {"state": "error", "size": 0, "path": None, "error": "bad rose pack name (expected [a-z0-9_]{1,32})"}
                self.rose.update(r, req=req, name=name if ok else None)
                self.seq += 1
            log(f"  rose {name}: {r['state']}" + (f" ({r['size']} bytes)" if r["state"] == "ready" else
                                                  f" ({r['stage']} {int(r['progress'] * 100)}%)" if r["state"] == "building"
                                                  else f" ({r['error']})"))
        if "ro" in cmd:                                  # Ragnarok Online: the same flow as rose= (own slot, own build manager)
            name, req = cmd["ro"][:64], cmd.get("req", "")[:32] or None
            ok = ro.valid_name(name)
            with self.lock:
                r = self.robuild.request(name) if ok else \
                    {"state": "error", "size": 0, "path": None, "error": "bad ro pack name (expected [a-z0-9_]{1,32})"}
                self.ro.update(r, req=req, name=name if ok else None)
                self.seq += 1
            log(f"  ro {name}: {r['state']}" + (f" ({r['size']} bytes)" if r["state"] == "ready" else
                                                f" ({r['stage']} {int(r['progress'] * 100)}%)" if r["state"] == "building"
                                                else f" ({r['error']})"))
        if "holo" in cmd:
            with self.lock:
                self.holo_job = (cmd["holo"][:64], cmd.get("maps", "")[:4000], cmd.get("req", "")[:32] or None)
                if self.holo.get("req") != self.holo_job[2] or (self.holo_job[2] is not None and self.holo.get("mod") != self.holo_job[0]):        # answer at once with the new req (never a stale "ready")
                    self.holo.update(state="queued", mod=self.holo_job[0], req=self.holo_job[2], error=None, path=None, size=0, key=None)
                    self.seq += 1
            self.holo_wake.set()
        if "prewarm" in cmd:
            # hub portal prewarm: the newest request wins (the hub sends at most one at a time); answer at once with its req
            with self.lock:
                self.warm_job = (cmd["prewarm"][:16], cmd.get("req", "")[:32] or None)
                self.warm.update(state="queued", game=self.warm_job[0].lower(), req=self.warm_job[1], maps=[], size=0,
                                 seconds=None, error=None, hot=self.hot.bytes)
                self.seq += 1
            self.warm_wake.set()
        for slot, k in (("current", "map"), ("next", "next")):
            if k in cmd and not self.minrev_reject(k, cmd, slot):
                with self.lock:
                    ver = cmd.get("ver", "")[:8]
                    share = cmd.get("share", "")
                    if slot == "current":
                        previous = self.jobs[slot]
                        if previous is not None:
                            buildsched.SCHED.request_done("map", previous[0], previous[1])
                        buildsched.SCHED.request("map", cmd[k], cmd.get("req", "")[:32] or None)
                    self.jobs[slot] = (cmd[k], cmd.get("req", "")[:32] or None,
                                       ver if ver.isalnum() else None,
                                       share if csshare.KEY16.match(share) else None)
                    # BUGS C-QUEUE: a build of another request still runs (a big Warcraft III map takes minutes on a
                    # slow PC): answer at once with the new req as "queued", else the world sees its request
                    # unanswered and reports "companion can't see VRChat"
                    if self.slots[slot]["state"] == "building" and (self.slots[slot]["req"] != self.jobs[slot][1] or (self.jobs[slot][1] is not None and self.slots[slot].get("map") != cmd[k][:96])):
                        self.slots[slot].update(state="queued", map=cmd[k][:96], req=self.jobs[slot][1], error=None,
                                                size=0, key=None, path=None, percent=None, phase=None)
                        self.seq += 1
                    if slot == "current":
                        self.req_seen = time.monotonic()
                    self.changed.notify_all()
                self.wake.set()

    def minrev_reject(self, key, cmd, slot=None):
        """comp-conv: "[GSVR-REQ] models=|map=|next= ... minrev=<n>": the world needs a converter of revision >= n (plug-in games: their converter
        revision, nfsu2: tools/nfsu2_pack.py VERSION nfsu2pack-<n>). A companion whose converter is older does NOT serve its (outdated) pack: the
        slot goes to "error" with an update hint, never a silent stale pack. No minrev / junk / another game = False (old worlds unchanged).
        Rebuilding cannot help here: the cache key already hashes the converter files (<game>.source_version / nfsu2.source_version), so a
        cached pack always comes from THIS converter; the revision says what this converter is. -> True when the request was rejected."""
        raw = str(cmd.get("minrev", ""))[:8]
        if not raw.isdigit() or int(raw) <= 0:
            return False
        spec = cmd[key][:96]
        mod = plugins.mod_of(spec) if key == "models" else spec.partition("/")[0].lower()
        have = self.conv_revs.get(mod)
        if have is None or have >= int(raw):
            return False
        why = f"companion too old: {mod} converter rev {have} < {int(raw)} the world needs - update the GSVR companion"
        req = cmd.get("req", "")[:32] or None
        log(f"  rejected {spec}: {why}")
        with self.changed:
            if key == "models":
                self.models.update(state="error", req=req, error=why)
            else:
                self.slots[slot].update(state="error", map=spec, req=req, error=why, size=0, key=None, path=None, percent=None, phase=None)
            self.seq += 1
            self.changed.notify_all()
        return True

    # ---- worker ----------------------------------------------------------------------------------
    def resolve(self, spec):
        """'<mod>/<map>' -> (mod, map, entry) using ONLY the index (no path joins on request input)."""
        mod, _, name = spec.partition("/")
        mod, name = mod.lower(), name.lower()
        if name.endswith(".bsp"):
            name = name[:-4]
        if not (steam.SAFE_NAME.match(mod) and steam.safe_map_name(name)):
            raise RuntimeError("bad map spec")
        for attempt in (0, 1):
            with self.lock:
                if mod in self.index and name in self.index[mod]["maps"]:
                    e = self.index[mod]
                    return mod, name, e, e["maps"][name]
                oc = getattr(self, "own_content", None)      # OWN-CONTENT: a map of a custom mod folder (never in index.json)
                ce = oc.custom_index().get(mod) if oc is not None and mod not in self.index else None
                if ce is not None and name in ce["maps"]:
                    return mod, name, ce, ce["maps"][name]
            # a map / pack added after the start (fan-map folder, new prebuilt pack): one rescan, at most every 30 s
            if attempt == 0 and time.time() - self.last_miss_rescan >= RESCAN_ON_MISS_S:
                self.last_miss_rescan = time.time()
                log(f"map '{mod}/{name}' not in the index: rescanning")
                self.rescan()
                continue
            break
        with self.lock:
            if mod not in self.index:
                oc = getattr(self, "own_content", None)
                g = next((g for g in oc.custom_json()["groups"] if g["game"] == mod and g["kind"] == "mod"), None) if oc is not None else None
                if g is not None and not g["supported"]:     # OWN-CONTENT: a mod folder with its own game rules: say why
                    raise RuntimeError(f"mod '{mod}' not supported yet: {g['reason']}")
                if g is not None:
                    raise RuntimeError(f"map '{mod}/{name}' not found")
                own = self.ownership.get(mod)
                raise RuntimeError(f"mod '{mod}' not allowed ({own['reason'] if own else 'unknown mod'})")
            raise RuntimeError(f"map '{mod}/{name}' not found")

    # ---- MAP-RELAY fetch -----------------------------------------------------------------------------
    ASK_WAIT_S = 120
    FETCH_RETRY_S = 15

    def answer_ask(self, key, yes):
        with self.changed:
            if key in self.ask and self.ask[key] is None:
                self.ask[key] = bool(yes)
                self.seq += 1
                self.changed.notify_all()
                return True
        return False

    def fetch_from_relay(self, slot, spec, miss, share=None):
        """A requested 'war3/sha-<16 hex>' (or, with `share`, a 'cstrike/<name>' the player lacks) is not in the index: take it from
        the relay (progress goes to the slot's status: state 'fetching', percent, phase). True = the file(s) are stored and
        the index rescanned."""
        mod, _, name = spec.lower().partition("/")
        cs = bool(share) and mod in csshare.MODS and csshare.KEY16.match(share) and mod in self.ownership \
            and self.ownership[mod].get("allowed") and steam.safe_map_name(name)
        m = mapshare.KEY_RE.match(name)
        if not (self.sharer and self.autodownload != "off" and "not found" in str(miss)
                and ((mod == war3.MOD and m and war3.MOD in self.index) or cs)):
            return False
        key = share if cs else m.group(1)
        if time.monotonic() - self.fetch_failed.get(key, -1e9) < self.FETCH_RETRY_S:
            return False
        installs = self.ownership.get(war3.MOD, {}).get("installs", [])
        if not installs and not cs:
            return False
        cancel = lambda: self.jobs[slot] is not None                      # noqa: E731 — a newer request replaces this one
        if self.autodownload == "ask":
            self._set(slot, state="fetching", percent=0, phase="ask")
            with self.changed:
                known = key in self.ask
                if not known:
                    self.ask[key] = None
                    self.seq += 1
            if not known:
                log(f"map relay: asking the player whether to download {key}")
            t0 = time.monotonic()
            with self.changed:
                while self.ask[key] is None and time.monotonic() - t0 < self.ASK_WAIT_S and not cancel():
                    self.changed.wait(1.0)
                yes = self.ask[key]
            if cancel():
                raise RuntimeError("fetch superseded")
            if not yes:
                if yes is None:
                    with self.lock:
                        self.ask.pop(key, None)                           # nobody answered: ask again next time
                return False
        last = [None]

        def progress(pct, phase):
            if (pct, phase) != last[0]:
                last[0] = (pct, phase)
                self._set(slot, state="fetching", percent=pct, phase=phase)
        progress(0, "waiting")
        log(f"map relay: {spec} not found locally, asking the relay")
        try:
            if cs:
                csshare.fetch_cs(self.relay_url, key, name, self.ownership[mod]["game_root"], mod, self.args.cache_dir,
                                 progress, cancel, log, extra=self.cs_extra())
            else:
                mapshare.fetch_map(self.relay_url, key, installs, self.args.cache_dir, progress, cancel, log)
        except mapshare.Cancelled:
            raise RuntimeError("fetch superseded")
        except (LookupError, ValueError, OSError) as ex:
            self.fetch_failed[key] = time.monotonic()
            log(f"map relay: {key} not fetched: {ex}")
            return False
        self._set(slot, state="building", percent=None, phase=None)
        self.last_miss_rescan = time.time()
        self.rescan()
        return True

    def cs_extra(self):
        return self.cs_sharer.extra if self.cs_sharer else frozenset()

    def maps_changed(self):
        """the player's map folders changed since the last index (maintainer 2026-10-24: copied maps never showed up
        until a restart): checked every MAP_WATCH_S seconds, then one rescan (the world re-reads index.json when
        status.index_rev moves)."""
        now = time.time()
        if now - self.last_watch < MAP_WATCH_S:
            return False
        self.last_watch = now
        sig = war3.watch_signature()
        if self.watch_sig is None:
            self.watch_sig = sig
            return False
        if sig == self.watch_sig:
            return False
        self.watch_sig = sig
        return True

    def worker(self, conv, stop):
        while not stop.is_set():
            self.wake.wait(1.0)
            self.wake.clear()
            if not self.args.no_war3 and self.maps_changed():
                log("map folders changed: rescanning")
                self.rescan()
            for slot in ("current", "next"):
                with self.lock:
                    job, self.jobs[slot] = self.jobs[slot], None
                if not job:
                    continue
                spec, req, ver, share = job
                self._set(slot, state="building", map=spec, req=req, error=None, percent=None, phase=None)
                try:
                    try:
                        mod, name, e, m = self.resolve(spec)
                    except RuntimeError as miss:
                        if not self.fetch_from_relay(slot, spec, miss, share):
                            raise
                        mod, name, e, m = self.resolve(spec)
                    if mod == war3.MOD and "versions" in m:
                        # Warcraft III: the requested (or newest) version's install; the cache key carries it
                        path, root, v = war3.pick(m, ver)
                        with buildsched.SCHED.scope(buildsched.LIVE if slot == "current" else buildsched.HINT, buildsched.game_id(mod), request=("map", spec, req) if slot == "current" else None):
                            r = (self.w3conv or conv).build(self.args.cache_dir, mod, name + "@" + v, path, root, root, log=log)
                        if self.sharer and m.get("sha256"):          # MAP-RELAY: offer the map file to the guests
                            self.sharer.maybe_share(m["sha256"], m["path"], self.ownership.get(war3.MOD, {}).get("installs", []))
                    else:
                        mod_dir = os.path.join(e["game_root"], m["dir"])
                        oc = getattr(self, "own_content", None)
                        own_mod = oc is not None and mod in oc.custom_index() and mod not in self.index
                        if own_mod:
                            oc.gate(mod, name)           # OWN-CONTENT offer gate: a custom mod folder's map that cannot work is never built
                        xg = plugins.game(mod)
                        if xg is not None:
                            plugins.call_game(xg, "before_map", self, name)      # plug-in game: its background build converts this map now: wait (cache hit)
                        with buildsched.SCHED.scope(buildsched.LIVE if slot == "current" else buildsched.HINT, buildsched.game_id(mod), request=("map", spec, req) if slot == "current" else None):
                            r = ((plugins.call_game(xg, "map_conv", self) if xg is not None else None) or conv).build(
                                self.args.cache_dir, mod, name, m["path"], e["game_root"], mod_dir, log=log)
                        if oc is not None:               # OWN-CONTENT deep pack check: recorded for /custom.json; only a custom mod folder's bad pack is refused
                            oc.note_pack(mod + "/" + name, r["path"], enforce=own_mod)
                        if self.cs_sharer and mod in csshare.MODS:     # CS-SHARE: offer a custom map (+ its custom files) to the guests
                            self.serve_share_key(mod, name, m)
                            self.cs_sharer.maybe_share(m["path"], e["game_root"], mod)
                    with self.lock:
                        superseded = self.jobs[slot] is not None
                    if not superseded:              # superseded: the status stays on the queued request (C-QUEUE)
                        self._set(slot, state="ready", map=f"{mod}/{name}", size=r["size"], key=r["key"],
                                  path=r["path"], seconds=r["seconds"])
                        try:
                            self.gp_failures.forget(progress_game_id(spec), spec)     # gameprogress: no longer failed
                        except Exception:           # noqa: BLE001
                            pass
                    log(f"{slot}: ready {mod}/{name} {r['size']} bytes ({'cache hit' if r['cached'] else 'built'}"
                        f" in {r['seconds']} s){' — superseded, rebuilding' if superseded else ''}")
                    if not superseded and slot == "current":
                        prewarm.save_last(self.args.cache_dir, mod, name)   # default/last-played for a later prewarm
                    if slot == "current" and mod != war3.MOD and getattr(plugins.game(mod), "NEIGHBOURS", True) and not superseded:
                        nb = [(mod, n) for n in changelevel_targets(m["path"]) if n != name]
                        with self.lock:
                            self.neighbors = nb
                        if nb:
                            log(f"  neighbours to pre-convert: {', '.join(n for _m, n in nb)}")
                except Exception as ex:                     # noqa: BLE001 — surface any failure in status
                    with self.lock:
                        superseded = self.jobs[slot] is not None
                    if not superseded:
                        self._set(slot, state="error", error=str(ex)[:300], size=0, key=None, path=None)
                    log(f"{slot}: ERROR {spec}: {ex}")
                    try:                            # gameprogress: remembered failure for the Games overview
                        self.gp_failures.remember(progress_game_id(spec), spec, str(ex)[:200])
                    except Exception:               # noqa: BLE001
                        pass
                if slot == "current":
                    buildsched.SCHED.request_done("map", spec, req)
                if any(self.jobs.values()):
                    self.wake.set()
            # idle: pre-convert one neighbouring level into the cache (a later map= / next= request is a cache hit)
            with self.lock:
                # comp-scheduler: the remaining levels of the game being played are P3 (throttled, not during play=1, only when a converter slot is free:
                # this thread also serves the live requests, it must never wait in the scheduler)
                go = self.neighbors and not any(self.jobs.values()) and buildsched.SCHED.admissible(buildsched.game_id(self.neighbors[0][0])) \
                    and not State.game_paused(self, progress_game_id(self.neighbors[0][0] + "/" + self.neighbors[0][1]))
                nb = self.neighbors.pop(0) if go else None
            if nb:
                try:
                    mod, name, e, m = self.resolve(nb[0] + "/" + nb[1])
                    with buildsched.SCHED.scope(buildsched.BG, buildsched.game_id(mod)):
                        r = conv.build(self.args.cache_dir, mod, name, m["path"], e["game_root"],
                                       os.path.join(e["game_root"], m["dir"]), log=log)
                    log(f"pre-converted {mod}/{name} ({'already cached' if r['cached'] else 'built in ' + str(r['seconds']) + ' s'})")
                except Exception as ex:                     # noqa: BLE001 — best effort
                    log(f"pre-convert {nb[0]}/{nb[1]} skipped: {ex}")
                with self.lock:
                    if self.neighbors:
                        self.wake.set()

    # ---- comp-scheduler: what the central build scheduler (buildsched.py) asks the companion --------------------------------
    WORLD_GAME = {"rose": "rose", "hl": "hl", "war3": "war3", "cs": "cs", "ro": "ro"}

    WHEEL_GAMES = ("nfsu2",)

    def wheel_allowed(self):
        """OSC wheel input only inside an allowed driving world (NFS; GTA VC worlds): everywhere else the axes would move the avatar"""
        if not (self.world_ok and self.world):
            return False
        if self.game_now() in self.WHEEL_GAMES:
            return True
        try:
            import gtavc
            return self.world in gtavc._world_ids(getattr(self.args, "gtavc_world", None))
        except Exception:                                       # noqa: BLE001
            return False

    def _wheel_drive(self, on):
        w = self.wheel
        if w is not None:
            w.set_drive(on)

    def osc_listen(self):
        """VRChat OSC-out listener for the drive gate (oscgate.py); a busy port leaves the gate on the world's log line"""
        if self.osc_listener is None and (getattr(self.args, "drive_gate", "log") != "log" or getattr(self.args, "osc_listen_log", None)):
            self.osc_listener = oscgate.Listener(self.drivegate, port=getattr(self.args, "osc_out_port", oscgate.OSC_OUT_PORT), log=log,
                                                 dump=getattr(self.args, "osc_listen_log", None))
            self.osc_listener.start()
        return self.osc_listener

    def wheel_ctl(self, create=True):
        if self.wheel is None and create:
            cal = None
            try:
                cal = json.loads(getattr(self.args, "wheel_cal", None) or "{}")
            except ValueError:
                pass
            self.wheel = wheel_osc.WheelOsc(allowed=self.wheel_allowed, cal=cal, log=log)
            self.wheel.set_drive(self.drivegate.value)
            self.osc_listen()
            self.wheel.start()
        return self.wheel

    def wheel_state(self):
        w = self.wheel_ctl(create=False)
        if w is None:
            return {"enabled": False, "state": "off", "axes": {}, "buttons": {}, "calibrated": [], "calibrating": "", "cal_msg": "", "sdl": True, "cal": {}}
        d = w.status()
        d["cal"] = dict(w.cal)
        return d

    def game_now(self):
        """game id of the world the player is in (None: no allowed world). An allowed world without a worlds.WORLDS row counts as the NFSU2
        world (same convention as nfsu2_track_pause_reason)"""
        if not (self.world_ok and self.world is not None):
            return None
        wk = self.world_key()
        if wk in self.WORLD_GAME:
            return self.WORLD_GAME[wk]
        if wk in worlds.WORLDS and worlds.WORLDS[wk][2]:     # a plug-in game's world (worlds.add_world): its first game id
            return worlds.WORLDS[wk][2][0]
        return nfsu2.MOD

    def sched_game_now(self):
        """game_now() as the scheduler sees it: the world stays 'current' after VRChat quit (no leave event in the log), and that stale world (GTA: 'other
        games wait for its tiles') held EVERY other game's background build for hours with VRChat closed (field log 2026-12-10: 12 jobs 'waits (idle
        only)', HL 48 of 422 packs ready). No VRChat process = no current world for the scheduler. An unreadable process list counts as running."""
        try:
            if not self.vr_probe.running():
                return None
        except Exception:                                   # noqa: BLE001 - a broken probe = the old behaviour
            pass
        return self.game_now()

    def sched_loading(self):
        """'the current world is loading' for the scheduler: never without a VRChat process (the GTA world counted as loading from a restart on, forever: cap 8 instead of the
        Max limit and other games' builds held as 'loading')"""
        try:
            if not self.vr_probe.running():
                return False
        except Exception:                                   # noqa: BLE001
            pass
        return State.loading(self)

    def vr_idle(self):
        """the idle rule (buildsched.idle_state): no play heartbeat and (VRChat not running or the player in the hub = the Half-Life world)"""
        return buildsched.idle_state(State.playing(self), self.vr_probe.running(), self.world_key() == "hl" and self.world_ok)

    def game_owned(self, game):
        """does the player own `game` (an install found / known)? P4 builds only owned games"""
        if game == "rose":
            return getattr(self.rosebuild, "install", None) is not None
        if game == "ro":
            return getattr(self.robuild, "install", None) is not None
        if game == "hl":
            return any(m in self.index for m in buildsched.HL_MODS)
        return {"cs": "cstrike"}.get(game, "unity" if game.startswith("unity.") else game) in self.index

    def game_rank(self, game):
        """P4 order: the game played last first (then the most played); never played = last"""
        n, last = self.played.get(game, (0, 0.0))
        return -(last or 0.0) - n * 1e-3 if last else 1e12

    def note_played(self, game):
        if not game:
            return
        n, _last = self.played.get(game, (0, 0.0))
        self.played[game] = (n + 1, time.time())
        try:
            fn = os.path.join(self.args.cache_dir, "sched_played.json")
            with open(fn + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(self.played, fh)
            os.replace(fn + ".tmp", fn)
        except OSError:
            pass

    def load_played(self):
        try:
            with open(os.path.join(self.args.cache_dir, "sched_played.json"), "r", encoding="utf-8") as fh:
                d = json.load(fh)
            self.played = {str(k): (int(v[0]), float(v[1])) for k, v in d.items()}
        except (OSError, ValueError, TypeError, IndexError, AttributeError):
            self.played = {}

    def sched_env(self):
        return buildsched.Env(playing=lambda: State.playing(self), idle=self.vr_idle, game_now=self.sched_game_now, owned=self.game_owned,
                              rank=self.game_rank, workers=self.worker_rule, speed=lambda: self.convert_speed,
                              world=lambda: self.world_key() if self.world_ok else None, loading=lambda: self.sched_loading())

    def hub_pause(self, game):
        """"world" (shown as paused in the hub board / no new ROSE / RO top-up) while the background build of `game` may not run now, else None"""
        if State.game_paused(self, game):                  # comp-game-progress: the player paused this game in the GUI
            return "user"
        if buildsched.SCHED.enabled:
            return "world" if buildsched.SCHED.hold_reason(game) else None
        return "world" if self.pause_background(game) else None

    def bg_allowed(self, mod):
        """may the shared models worker start a background build of this mod now? The scheduler decides (P3 / P4, play=1, idle, free slot);
        without it the old rule: not while playing and not in another game's world"""
        if buildsched.SCHED.enabled:
            return buildsched.SCHED.admissible(buildsched.game_id(mod))
        return not self.playing() and not self.pause_background(worlds.world_for_game(mod))

    def boost_same(self, spec, request=None):
        """a live models= request for a pack a pre-build converts right now (wait_same): that job takes live priority (no priority inversion)"""
        spec = (spec or "").lower()
        buildsched.SCHED.boost(spec, request=request)
        base = plugins.mod_of(spec)
        if base == nfsu2.MOD:
            for p in spec.split(","):
                buildsched.SCHED.boost(p)
        else:
            xg = plugins.game_of(spec)
            if xg is not None:
                plugins.call_game(xg, "boost_models", self, spec)     # optional: the plug-in game boosts its own pre-build job in buildsched

    def world_key(self):
        """worlds.WORLDS key of the world the player is in now (None: not in a GSVR world / not allowed)"""
        w = self.world
        for k, (wid, _n, _g) in worlds.WORLDS.items():
            if w == wid:
                return k
        return None

    PLAY_TTL_S = 40.0                                         # a heartbeat (every 10-15 s) stays valid this long: 2-3 missed ones end it

    def set_play(self, val, now=None):
        """comp-throttle: play=1 (heartbeat) / play=0 from the world. Logs only the changes."""
        now = time.monotonic() if now is None else now
        on = str(val).strip().lower() in ("1", "true", "yes")
        was = self.playing(now)
        self.play_until = now + self.PLAY_TTL_S if on else 0.0
        if on != was:
            log("play: " + ("in a match / driving - background builds wait" if on else "ended - background builds resume"))
            self.models_wake.set()
            if on:
                self.note_played(self.game_now())
            buildsched.SCHED.poke()                        # comp-scheduler: background converters are paused now (SIGSTOP), resumed after play=0
        return on

    LOAD_TIMEOUT_S = 1200.0         # a world that never says "complete" is treated as loaded after 20 minutes

    def loading(self, now=None):
        """True while the current world announced '[GSVR-LOAD] state=loading' (or the GTA 'loading' line) and has not said 'complete' yet. The GTA VC world counts as
        loading from the join until it says complete (its first line may come a moment later)."""
        now = time.monotonic() if now is None else now
        ls = getattr(self, "load_state", None)
        if ls is not None:
            return ls["state"] == "loading" and now - ls["t"] < self.LOAD_TIMEOUT_S
        try:
            import gtavc
            if self.world_ok and self.world and self.world in gtavc._world_ids(getattr(self.args, "gtavc_world", None)):
                wt = getattr(self, "world_t", None)
                return wt is None or time.time() - wt < self.LOAD_TIMEOUT_S
        except Exception:                                       # noqa: BLE001
            pass
        return False

    def playing(self, now=None):
        """True while a world's play heartbeat is valid (never without one: old worlds keep the old behaviour)"""
        now = time.monotonic() if now is None else now
        return now < getattr(self, "play_until", 0.0)

    # ---- per-game progress (gameprogress.py) + the GUI's Convert now / Pause toggle -------------------------
    def game_paused(self, game_id):
        """True = the player paused this game in the GUI: its background prebuilds / autorebuild wait, a live request still runs."""
        return game_id in getattr(self, "gp_paused", ())

    def set_game_paused(self, game_id, paused, log_fn=None):
        """POST /game/pause -> the schedule of one game. paused=True: background conversion waits; False ("Convert now"):
        resume + queue the game's missing packs. Returns {game, paused, priority, ok}."""
        gid = str(game_id or "").strip().lower()[:64]
        if not gid or not all(c.isalnum() or c in "._-" for c in gid):
            return {"ok": False, "reason": "bad game id"}
        if paused:
            self.gp_paused.add(gid)
            try:
                if gid == "rose":
                    self.rosebuild.cancel(batch_only=True)       # stop the running background zone + drop the queue
                elif gid == "ro":
                    self.robuild.cancel(batch_only=True)
                elif gid == nfsu2.MOD:
                    if self.nfspre is not None:
                        self.nfspre.pause()
                    if self.nfstracks is not None:
                        self.nfstracks.stop("paused in the GUI")
                    self.tileprebuild.queue = []                 # no new tile until Convert now
                    self.tileprebuild.need_plan = False
            except Exception as e:                        # noqa: BLE001
                log_fn = log_fn or log
                log_fn(f"game progress: pause {gid} failed: {e}")
            xg = plugins.game(gid)
            if xg is not None:
                try:
                    plugins.call_game(xg, "game_control", self, "pause")
                except Exception:                        # noqa: BLE001
                    pass
        else:
            self.gp_paused.discard(gid)
            self.resume_game(gid, log_fn)
        self._gp_cache = (0.0, None)                        # next status poll shows the new state at once
        return {"ok": True, "game": gid, "paused": bool(paused), "priority": "paused" if paused else "auto"}

    def resume_game(self, gid, log_fn=None):
        """Convert now: queue the missing background packs of that game (a live request always ran anyway)."""
        log_fn = log_fn or log
        try:
            if gid == "rose":
                queued = self.rosebuild.build_all()
                log_fn(f"game progress: ROSE resumed, {len(queued)} pack(s) queued")
            elif gid == "ro":
                queued = self.robuild.build_all()
                log_fn(f"game progress: Ragnarok resumed, {len(queued)} pack(s) queued")
            elif gid == nfsu2.MOD:
                if self.nfstracks is not None:
                    self.nfstracks.stopped = 0
                if self.nfspre is not None:
                    self.nfspre.paused = None
                if self.tileprebuild.enabled:
                    self.tileprebuild.need_plan = True           # rebuild the city plan, then the nearest tiles again
                log_fn("game progress: NFSU2 resumed")
            else:
                xg = plugins.game(gid)
                if xg is not None:
                    plugins.call_game(xg, "game_control", self, "convert")
                    log_fn(f"game progress: {gid} resumed")
        except Exception as e:                              # noqa: BLE001 - a broken game must not break the POST / status
            log_fn(f"game progress: resume {gid} failed: {e}")
        self.models_wake.set()
        self.warm_wake.set()
        try:
            self.wake.set()
        except Exception:                                   # noqa: BLE001
            pass

    def _unity_scene_scan(self):
        """background (never the status / GUI thread): scene list of every installed Unity game for gameprogress."""
        entry = self.index.get(unitygame.MOD) or {}
        out = {}
        for gid in entry.get("games") or []:
            root = (entry.get("roots") or {}).get(gid) or entry.get("game_root")
            try:
                data = unitygame.find_data_dir(root) if root else None
                paths = unitygame.cached_build_scene_paths(data, self.args.cache_dir, refresh=True) if data else []
                out[gid] = [os.path.splitext(os.path.basename(p.replace("\\", "/")))[0] for p in paths]
            except Exception:                               # noqa: BLE001 - a broken install must not stop other games
                out[gid] = []
        self._unity_levels_at = 0.0
        self.unity_scenes = out
        self._unity_scan_at = time.monotonic()

    # ---- pre-convert (preconvert.py): every pack a world can request is built in the background once a game is found ----
    def _load_game_order(self):
        try:
            with open(self.game_order_path, encoding="utf-8") as fh:
                d = json.load(fh)
            return [str(g) for g in d] if isinstance(d, list) else []
        except (OSError, ValueError, TypeError):
            return []

    def resource_notice_worker(self, stop):
        """Never run a process listing on the status HTTP thread."""
        while not stop.wait(2):
            if self.convert_speed == "max":
                self.game_probe.running()

    def set_convert_speed(self, level):
        if level not in convert_speed.LEVELS and level != convert_speed.DEFAULT:
            return {"ok": False}
        with self.lock:
            try:
                convert_speed.save(self.convert_speed_path, level)
            except OSError:
                return {"ok": False}
            self.convert_speed = level
            self.worker_rule.at = None
        buildsched.SCHED.speed_changed()
        return {"ok": True, "conversion_speed": level}

    def set_game_order(self, order):
        """POST /game/order: the player's order of the Games list = the queue order of the background pre-conversion (persisted)"""
        self.preconv.set_order([g for g in order if isinstance(g, str)])
        if self.game_order_path:
            try:
                os.makedirs(os.path.dirname(self.game_order_path), exist_ok=True)
                tmp = self.game_order_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self.preconv.order, fh)
                os.replace(tmp, self.game_order_path)
            except OSError:
                pass
        self._gp_cache = (0.0, None)
        self.models_wake.set()
        return {"ok": True, "order": list(self.preconv.order)}

    def preconv_paused_ids(self):
        """registry game ids whose background conversion the player paused (GUI pause toggles the progress row id: "hl" covers HL + CS)"""
        out = set()
        for g in gamereg.games():
            if g.id in self.gp_paused or any(p in self.gp_paused for p in g.progress) or (g.unity and "unity" in self.gp_paused):
                out.add(g.id)
        return out

    def unity_levels_scan(self):
        """Scene request keys of every installed Unity game, refreshed every 5 min."""
        if time.monotonic() - self._unity_levels_at < 300 and self.unity_levels:
            return self.unity_levels
        with self.lock:
            entry = dict(self.index.get(unitygame.MOD) or {})
        out = preconvert.unity_scene_catalogue(entry, self.args.cache_dir)
        self.unity_levels, self._unity_levels_at = out, time.monotonic()
        return out

    def preconv_jobs(self):
        with self.lock:
            index = dict(self.index)
        return preconvert.plan(index, models_mods=set(models.PREWARM_MODS) | set(self.prewarm_mods_plugins()),
                               unity_levels=self.unity_levels_scan() if index.get(unitygame.MOD) else None)

    def prewarm_mods_plugins(self):
        try:
            return [m for _g, ms in plugins.each_game("prewarm_mods", self) for m in (ms or ())]
        except Exception:                                       # noqa: BLE001
            return []

    def preconvert_worker(self, stop):
        """up to preconvert.background_workers() jobs from the shared pool (min(worker limit, 4); 1 while a world / play=
        heartbeat runs, 2 under 16 GB RAM), the player's game order as priority but dealt fairly (one pack per game first).
        A live world request / models request / play=1 / the player's pause / < 10 GB free stop every new background job; the
        central scheduler pauses a running converter for a live request, so nothing is lost and the world never waits.
        NFS garage / track / tile builds go through the same buildsched pool, so background_headroom() keeps the sum <= N."""
        active = {}                                       # job key -> thread of the background build running now
        while not stop.is_set():
            stop.wait(2.0)
            if stop.is_set():
                break
            try:
                for key, th in list(active.items()):
                    if not th.is_alive():
                        active.pop(key, None)
                self.preconv_cur = sorted(active) or None
                jobs = self.preconv_jobs()
                if not jobs:
                    continue
                present = {j.game for j in jobs}
                self.preconv.append_new([g for g in gamereg.ids() if g in present])      # a newly detected game goes to the bottom of the order
                files = sorted(gameprogress.scan_cache(self.args.cache_dir))
                with self.lock:
                    live = any(self.jobs.values()) or self.models_job is not None or self.models_warm_job is not None \
                        or any(d["state"] == "building" for d in self.slots.values()) \
                        or self.rose.get("state") == "building" or self.ro.get("state") == "building"
                held = {g for g in {j.game for j in jobs} if self.background_hold(gameprogress_row_of(g)) in ("world", "play")}
                paused = self.preconv_paused_ids() | held
                slots = self.worker_rule() - len(active)
                try:
                    head = buildsched.SCHED.background_headroom()       # the shared pool also holds NFS garage / track / tile builds
                except Exception:                                       # noqa: BLE001 - a broken probe falls back to our own count
                    head = None
                if head is not None:
                    slots = min(slots, head)
                if slots <= 0:
                    continue
                picked = self.preconv.next_many(jobs, files, paused, {"": getattr(self.conv, "version", "") or ""},
                                                live_busy=live, limit=slots, exclude=set(active))
                nun = sum(1 for k in active if k.split("|")[2:3] == ["unity"])      # Unity converts IN-PROCESS (threads of one Python process: the GIL makes more than two pointless
                keep = []                                                           # and they would only occupy pool slots that real converter processes could use)
                for job in picked:
                    if job.mod == unitygame.MOD:
                        if nun >= UNITY_PARALLEL_MAX:
                            continue
                        nun += 1
                    keep.append(job)
                picked = keep
                for job in picked:
                    log(f"preconvert: {job.game} {job.key}")
                    th = threading.Thread(target=self._preconvert_one, args=(job,), name="preconvert-" + job.game, daemon=True)
                    active[job.key] = th
                    th.start()
                self.preconv_cur = sorted(active) or None
                self._gp_cache = (0.0, None)              # a started job changes "queued" -> "building" at the next status poll
            except Exception as ex:                              # noqa: BLE001
                log(f"preconvert: loop error: {ex}")

    def _preconv_version(self, job):
        """converter version of a background job's pack: the models builder's (ut2004 / nfsu2 / unity ...) for spec / models jobs, else the map converter's"""
        if job.kind != "map":
            try:
                v = getattr(self.models_conv(job.spec or job.mod), "version", "")
                if v:
                    return str(v)
            except Exception:                            # noqa: BLE001
                pass
        return getattr(self.conv, "version", "") or ""

    def retry_game(self, game_id):
        """POST /game/retry: forget the give-up of this game's failed packs -> the background tries them again"""
        gid = str(game_id or "").strip().lower()[:64]
        if not gid or not all(c.isalnum() or c in "._-" for c in gid):
            return {"ok": False, "reason": "bad game id"}
        keys = self.preconv.retry_game(gid) if gid != "hl" else self.preconv.retry_game("hl") + self.preconv.retry_game("cs")
        for k in keys:
            try:
                g, _kind, mod, name = k.split("|", 3)
                self.gp_failures.forget(g if g != "cs" else "hl", mod + "/" + name)
            except Exception:                            # noqa: BLE001
                pass
        self._gp_cache = (0.0, None)
        return {"ok": True, "game": gid, "retried": len(keys)}

    def _preconvert_one(self, job):
        """one background build on its own thread (the pool of preconvert_worker); a failure is remembered, the queue moves on."""
        try:
            with buildsched.SCHED.scope(buildsched.BG, buildsched.game_id(job.mod)):
                self._preconvert_run(job)
            self.preconv.done_job(job)
            self.gp_failures.forget(job.game if job.game != "cs" else "hl", job.mod + "/" + job.name)
        except buildprog.NotApplicable as ex:
            self.preconv.skipped_job(job, ex)
            self.gp_failures.forget(job.game, job.mod + "/" + job.name)
            log(f"preconvert: {job.key} not applicable: {ex}")
        except Exception as ex:                          # noqa: BLE001 - one bad pack must not stop the queue
            gave_up = self.preconv.failed_job(job, str(ex), {"": getattr(self.conv, "version", "") or ""})
            reason = str(ex)[:200]
            if gave_up:                                  # same pack + same converter version failed twice: stop the 30 minute loop
                reason = (preconvert.GIVEUP_TEXT + ": " + preconvert.first_error_line(ex))[:200]
            self.gp_failures.remember(job.game if job.game != "cs" else "hl", job.mod + "/" + job.name, reason)
            log(f"preconvert: {job.key} failed: {ex}" + (" - given up for this converter version (retry in the GUI)" if gave_up else ""))
        finally:
            self._gp_cache = (0.0, None)

    def _preconvert_run(self, job):
        if job.kind == "map":
            prewarm._build_map(self, job.mod, job.name, log)
        elif job.kind == "models":
            res = models.prewarm(self, self.models_conv(job.mod), job.mod, log)
            if res.get("state") == "error":
                raise RuntimeError(res.get("error") or "models prewarm failed")
        else:
            with self.lock:
                e = dict(self.index.get(job.mod) or {})
            root = (e.get("roots") or {}).get(job.game.split(".", 1)[-1]) or e.get("game_root")
            if not root:
                raise RuntimeError("no install root for " + job.spec)
            self.models_conv(job.spec).build(self.args.cache_dir, job.spec, root, log=log)

    def game_progress(self, d=None, rb=None, rob=None, npub=None, tpub=None):
        """status.json "game_progress": cached 5 s. Never raises (a progress model error must not break status.json)."""
        now = time.monotonic()
        at, cached = getattr(self, "_gp_cache", (0.0, None))
        if cached is not None and now - at < GAMEPROGRESS_S:
            return cached
        if self.index.get(unitygame.MOD) and now - getattr(self, "_unity_scan_at", 0.0) > 300 and not self._unity_scan_running:
            self._unity_scan_running = True
            def scan():
                try:
                    self._unity_scene_scan()
                finally:
                    self._unity_scan_running = False
            threading.Thread(target=scan, daemon=True).start()
        try:
            failures = self.gp_failures.as_dict()
            for pb in (self.nfspre, self.nfstracks):
                if pb is not None and hasattr(pb, "failure_rows"):
                    failures.setdefault(nfsu2.MOD, []).extend(pb.failure_rows())
            plugin_entries = {}
            for _g, r in plugins.each_game("game_progress", self, d or {}):
                if isinstance(r, dict):
                    plugin_entries.update(r if "id" not in r else {str(r["id"]): r})
            for r in plugins.call("progress.collect", self, d or {}):
                if isinstance(r, dict):
                    plugin_entries.update(r)
            with self.lock:
                index = dict(self.index)
            holds = {}
            free = cachedir.free_bytes(self.args.cache_dir)
            for gid in list(gamereg.ids()) + ["hl", "rose", "ro", "nfsu2"]:
                row = gameprogress_row_of(gid)
                try:
                    hold = self.background_hold(row)
                except Exception:                                # noqa: BLE001 - a hold lookup must never break status.json
                    hold = ""
                holds[row] = hold or holds.get(row, "")
            if free is not None and free < preconvert.MIN_FREE_BYTES:                # nearly full drive: everything pauses with a clear message
                for k in list(holds) + [g.progress[0] for g in gamereg.games()]:
                    if holds.get(k) != "user":
                        holds[k] = "disk"
            out = gameprogress.build(
                index=index, cache_dir=self.args.cache_dir,
                hl_versions={"": getattr(self.conv, "version", "") or ""},
                history=buildprog.TRACKER.history, build_rows=buildprog.TRACKER.public(),
                rose_state=rb if rb is not None else self.rosebuild.state(cached=True),
                rose_conv=getattr(self.rosebuild, "conv", None),
                ro_state=rob if rob is not None else self.robuild.state(cached=True),
                ro_conv=getattr(self.robuild, "conv", None),
                nfsu2_state=npub if npub is not None else (self.nfspre.public() if self.nfspre is not None else None),
                nfsu2_tracks=tpub if tpub is not None else (self.nfstracks.public() if self.nfstracks is not None else None),
                tile_state=self.tileprebuild.status(),
                unity_games=(index.get(unitygame.MOD) or {}).get("games") or [],
                unity_scenes=self.unity_scenes,
                unity_names={gid: spec.get("name") or gid for gid, spec in unitygame.GAMES.items()},
                nfsu2_skipped={v["spec"]: v["reason"] for v in getattr(getattr(self, "preconv", None), "skipped", {}).values()},
                failures=failures, paused=self.gp_paused, plugin_entries=plugin_entries, holds=holds,
                unity_levels=self.unity_levels_scan() if index.get(unitygame.MOD) else None)
            try:
                jobs = preconvert.plan(index, models_mods=(), unity_levels=self.unity_levels_scan() if index.get(unitygame.MOD) else None)
                sizes = gameprogress.scan_cache(self.args.cache_dir)
                files = sorted(sizes)
                versions = {"": getattr(getattr(self, "conv", None), "version", "") or ""}
                if getattr(self, "nfsmodels", None) is not None:
                    versions["nfsu2"] = getattr(self.nfsmodels, "version", "") or ""
                if getattr(self, "w3conv", None) is not None:
                    versions["war3"] = getattr(self.w3conv, "version", "") or ""
                utb = (getattr(self, "xg", {}) or {}).get("ut2004", {}).get("builder")
                if utb is not None:
                    versions["ut2004"] = getattr(utb, "version", "") or ""
                for g in gamereg.games():
                    row = out["games"].get(g.progress[0])
                    if row is not None and g.parts is None:
                        c, tot = preconvert.expected_bytes(g.id, jobs, files, sizes, versions=versions, row=row, log=log)
                        row["expected_bytes"] = max(tot, c)
            except Exception as e:                              # noqa: BLE001
                log(f"preconvert info failed: {e}")
            self._gp_cache = (time.monotonic(), out)
            return out
        except Exception as e:                              # noqa: BLE001
            log(f"game progress failed: {e}")
            return {"rev": gameprogress.REV, "games": {}, "error": str(e)[:120]}

    def pause_background(self, game_world):
        """True while the player is in a GSVR world of ANOTHER game: background prebuilds of this game (prewarm, ROSE / RO autorebuild)
        wait, so they do not slow the PC / laptop down while the world of the other game runs (owner laptop, RO prebuilds in another game's world).
        Nothing is paused outside a GSVR world or in the game's own world; a real request of a world always runs."""
        if State.playing(self):
            return True                                       # comp-throttle: in a match / driving: every background build waits
        cur = self.world_key() if self.world_ok else None
        if cur is not None:
            try:
                if not self.vr_probe.running():                   # the world is only remembered after VRChat quit: nothing to protect
                    cur = None
            except Exception:                                     # noqa: BLE001
                pass
        return cur is not None and game_world is not None and cur != game_world

    def background_hold(self, game_id):
        """None / "user" / "world" / "play": why this game's BACKGROUND conversion must wait (gameprogress's Pause toggle,
        the other game's world, the play heartbeat). Plug-in games can use the same rule for their own scheduler."""
        if State.game_paused(self, game_id):
            return "user"
        if State.playing(self):
            return "play"
        w = worlds.world_for_game(game_id)
        return "world" if (w is not None and State.pause_background(self, w)) else ""

    def nfsu2_ctx(self):
        """nfsprebuild: (index entry, PackBuilder) of the NFSU2 install, or None"""
        with self.lock:
            e = self.index.get(nfsu2.MOD)
        return (e, self.nfsmodels) if e and self.nfsmodels is not None else None

    def nfsu2_pause_reason(self):
        """nfsprebuild: "user" (the player paused NFSU2 in the GUI), "live" while any world request is pending / building (same rule as the plug-in pause rule), "world" while the player is in a GSVR world
        of ANOTHER game (the NFS world has no worlds.WORLDS row yet: every registered world is another game's), else None.
        comp-scheduler: the central scheduler's rule when it is on (a plug-in game's pause rule may call buildsched.SCHED.hold_reason(<mod>))"""
        if State.game_paused(self, nfsu2.MOD):
            return "user"
        if buildsched.SCHED.enabled:
            return buildsched.SCHED.hold_reason(nfsu2.MOD)
        with self.lock:
            live = (any(self.jobs.values()) or any(d["state"] == "building" for d in self.slots.values())
                    or self.models_job is not None or self.models_warm_job is not None
                    or self.models.get("state") in ("building", "queued")
                    or getattr(self, "nfstracks", None) is not None and getattr(self.nfstracks, "current", None) is not None)
        if live:
            return "live"
        if State.playing(self):                               # (unbound: tests call these with a stand-in object)
            return "play"
        own = worlds.world_for_game(nfsu2.MOD)
        if own is None:
            return "world" if (self.world_ok and self.world_key() is not None) else None
        return "world" if self.pause_background(own) else None

    def nfsu2_track_pause_reason(self):
        """nfsprebuild.TrackPrebuilder: only IN the NFSU2 world, idle from the world's point of view. "user" = the player paused NFSU2,
        "world" = not in the NFSU2 world (it has no
        worlds.WORLDS row yet: an allowed unregistered world counts; once it gets a row the usual world_for_game rule applies), "play" = play=1
        heartbeat (driving), "live" = a models request is pending / building or a garage pre-build runs, else None.
        comp-scheduler: scheduler rule (play=1 / other game only when idle) + the garage pre-build goes first (both are P3 in the NFSU2 world)."""
        if State.game_paused(self, nfsu2.MOD):
            return "user"
        if buildsched.SCHED.enabled:
            why = buildsched.SCHED.hold_reason(nfsu2.MOD)
            if why:
                return why
            gp = getattr(self, "nfspre", None)
            pub = getattr(gp, "public", None) if gp is not None else None
            if gp is not None and (getattr(gp, "current", None) is not None or (pub is not None and (pub() or {}).get("state") in ("building", "stuck", "idle", "paused"))):
                return "live"
            return None
        own = worlds.world_for_game(nfsu2.MOD)
        if not (self.world_ok and self.world is not None):
            return "world"
        cur = self.world_key()
        in_own = (cur is None) if own is None else (cur == own)     # unregistered world = the NFSU2 world (no WORLDS row yet)
        if not in_own:
            return "world"
        if State.playing(self):
            return "play"
        with self.lock:
            live = (self.models_job is not None or self.models_warm_job is not None
                    or self.models.get("state") in ("building", "queued")
                    or any(self.jobs.values()) or any(d["state"] == "building" for d in self.slots.values()))
        if live:
            return "live"
        gp = getattr(self, "nfspre", None)                       # review: the garage pre-build has priority - the tracks wait while it still has
        if gp is not None:                                       # work (not only while an item runs: between two garage items current is None)
            if getattr(gp, "current", None) is not None:
                return "live"
            pub = getattr(gp, "public", None)                    # outside self.lock (public() takes the pre-builder's own lock)
            if pub is not None and (pub() or {}).get("state") in ("building", "stuck", "idle", "paused"):
                return "live"
        return None

    def models_conv(self, mod):
        """the weapon pack builder of a mod: a plug-in game's own builder, everything else modelpack.py"""
        base = plugins.mod_of(mod)
        if (mod or "").split(".", 1)[0].lower() == unitygame.MOD and self.umodels is not None:     # unity.<game>.<scene> (unitygame.py)
            return self.umodels
        if base == nfsu2.MOD and self.nfsmodels is not None:      # nfsu2.car.<id> / nfsu2.room.<room> / nfsu2.track.<r><ev> (nfsu2.py)
            return self.nfsmodels
        xg = plugins.game_of(mod)
        return (plugins.call_game(xg, "models_conv", self) if xg is not None else None) or self.mconv

    # ---- status.json "models_queue": the last models= builds (live / warm / prewarm) -----------------------
    # One row per request: {req, spec, state: queued|building|ready|error, seconds, error?}. The queue lives under
    # self.lock (handle() adds requests there; models_worker AND models_bg_worker move them through their states).
    # spec = the models= value as requested, req = its req id (None for a background prewarm). Newest entry last;
    # only the last MODELS_QUEUE_MAX are kept. "seconds" is the build time once a row is ready / error.
    def _models_queue_add_locked(self, spec, req, kind, state="queued"):
        """append a row (oldest dropped beyond MODELS_QUEUE_MAX); caller holds self.lock"""
        e = {"req": req, "spec": spec, "state": state, "seconds": None, "_kind": kind,
             "_start": time.monotonic() if state == "building" else None}
        if kind == "live":
            buildsched.SCHED.request("models", spec, req)
        self.models_queue.append(e)
        del self.models_queue[:-MODELS_QUEUE_MAX]
        self.seq += 1
        return e

    def _models_queue_find_locked(self, spec, req, kind, states=("queued",)):
        """the newest row of this build that is in one of `states`; caller holds self.lock"""
        for e in reversed(self.models_queue):
            if requestids.key(e.get("_kind"), e.get("spec"), e.get("req")) == requestids.key(kind, spec, req) and e.get("state") in states:
                return e
        return None

    @staticmethod
    def _models_queue_elapsed(e):
        t0 = e.get("_start")
        return round(time.monotonic() - t0, 3) if t0 else None

    def _models_queue_fail_locked(self, spec, req, kind, error):
        """a queued row that will never be built (superseded / no converter): error + message; caller holds self.lock"""
        if kind == "live":
            buildsched.SCHED.request_done("models", spec, req)
        e = self._models_queue_find_locked(spec, req, kind, ("queued",))
        if e is not None:
            e.update(state="error", error=str(error)[:300], seconds=self._models_queue_elapsed(e))
            self.seq += 1

    def _models_queue_start_locked(self, spec, req, kind):
        """the worker took this build: queued -> building; caller holds self.lock"""
        e = self._models_queue_find_locked(spec, req, kind, ("queued",))
        if e is None:                                   # a job set directly (tools / old tests): still show it
            return self._models_queue_add_locked(spec, req, kind, "building")
        e.update(state="building", seconds=None)
        e.pop("error", None)
        e["_start"] = time.monotonic()
        self.seq += 1
        return e

    def _models_queue_finish_locked(self, spec, req, kind, state, seconds=None, error=None):
        """building / queued -> ready | error (+ seconds, + error message); caller holds self.lock"""
        if kind == "live":
            buildsched.SCHED.request_done("models", spec, req)
        e = self._models_queue_find_locked(spec, req, kind, ("building", "queued"))
        if e is None:
            return
        if seconds is None:
            seconds = self._models_queue_elapsed(e)
        e["state"] = state
        e["seconds"] = round(seconds, 3) if isinstance(seconds, (int, float)) else seconds
        if error:
            e["error"] = str(error)[:300]
        else:
            e.pop("error", None)
        self.seq += 1

    def _models_queue_job_done_locked(self, spec, req, kind, cancel=None):
        """models.run_job returned: mirror the models slot (or the warm abort) into the queue row; caller holds self.lock"""
        if kind == "live":
            buildsched.SCHED.request_done("models", spec, req)
        e = self._models_queue_find_locked(spec, req, kind, ("building",))
        if e is None:
            return
        st, err, secs = self.models.get("state"), self.models.get("error"), self.models.get("seconds")
        if st in ("ready", "error") and self.models.get("req") == req and self.models.get("mod") == spec:
            self._models_queue_finish_locked(spec, req, kind, st, seconds=secs, error=err)
        elif st in ("ready", "error"):
            self._models_queue_finish_locked(spec, req, kind, "ready")   # built, but the slot belongs to a newer request
        elif kind == "warm" and cancel is not None and cancel.is_set():
            self._models_queue_finish_locked(spec, req, kind, "error", error="aborted: a live request goes first")
        elif kind == "warm" and self.models.get("req") != req:
            self._models_queue_finish_locked(spec, req, kind, "ready")   # built, but the slot belongs to a live request
        else:
            self._models_queue_finish_locked(spec, req, kind, "error", error="no result from the model builder")

    def _models_queue_prewarm_done_locked(self, mod, result):
        """models.prewarm returned {state, seconds?, error?}: finish the background row; caller holds self.lock"""
        result = result or {"state": "ready"}
        self._models_queue_finish_locked(mod, None, "prewarm", result.get("state", "ready"),
                                         seconds=result.get("seconds"), error=result.get("error"))

    def _start_models_thread(self, mjob, wjob, tok):
        """live-progress: run one in-process Unity build on its own thread. The models worker stays free, so a live request from the CURRENT
        world can start while the previous world's build is paused (buildsched set_world / newest-live rule) instead of waiting for it."""
        spec = (mjob or wjob)[0]
        kind = "live" if mjob else "warm"
        with self.lock:
            self.models_gen = getattr(self, "models_gen", 0) + 1
            gen = self.models_gen

        def run():
            try:
                if mjob:
                    with buildsched.SCHED.scope(buildsched.LIVE, buildsched.game_id(mjob[0]), request=("models", mjob[0], mjob[1])):     # P1: what the current world needs now
                        models.run_job(self, self.models_conv(mjob[0]), mjob, log, build_id=gen)
                    with self.lock:
                        self._models_queue_job_done_locked(mjob[0], mjob[1], "live")
                else:
                    try:
                        with buildsched.SCHED.scope(buildsched.HINT, buildsched.game_id(wjob[0])):     # P2: warm=1 (next pack)
                            models.run_job(self, self.models_conv(wjob[0]), wjob, log, cancel=tok, build_id=gen)
                    finally:
                        with self.lock:
                            self.models_warm_cancel, self.models_warm_mod = None, None
                    with self.lock:
                        self._models_queue_job_done_locked(wjob[0], wjob[1], "warm", tok)
            except Exception as e:                         # noqa: BLE001 - models.run_job already reports; never kill the worker thread
                log(f"models: {kind} {spec} thread failed: {e}")
            finally:
                if mjob:
                    buildsched.SCHED.request_done("models", mjob[0], mjob[1])
                with self.lock:
                    if self.models_build_threads.get(spec) is threading.current_thread():
                        self.models_build_threads.pop(spec, None)
                self.models_wake.set()
        th = threading.Thread(target=run, name="models-" + kind, daemon=True)
        with self.lock:
            self.models_build_threads[spec] = th
        th.start()

    def models_worker(self, stop, with_bg=True):
        """Own thread for the model packs (a first build takes about a minute): map requests never wait behind it.
        After the first index scan it prewarms the pack of every installed mod that has a model profile, so the
        first visit after an update finds it in the cache; a real request always goes first.
        with_bg=False: the background prewarm / NFSU2 tile pre-build run on models_bg_worker's own thread (main() starts both). A background converter
        that the scheduler PAUSED (play=1, another game's world, a live job) would otherwise block this thread, and the live request behind it
        (a plug-in game's models= request) would wait until the paused tile build is resumed and finished (field log 2026-12-04, 4 minutes)."""
        while not stop.is_set():
            self.models_wake.wait(2.0)
            self.models_wake.clear()
            with self.lock:
                mjob, self.models_job = self.models_job, None
                mflags, self.models_flags = (getattr(self, "models_flags", None) or {}), None
                wjob = None
                if mjob is None:  # explicit warm world demand is P2 even during play; live requests still go first
                    wjob, self.models_warm_job = self.models_warm_job, None
                warm = None
                if with_bg and mjob is None and wjob is None:        # background prewarm: skip the games of other worlds / paused games
                    for i, m in enumerate(self.prewarm):
                        if self.bg_allowed(m) and not self.game_paused(m):
                            warm = self.prewarm.pop(i)
                            break
                tile = None
                if with_bg and mjob is None and wjob is None and warm is None and self.tileprebuild.active() and self.nfsmodels is not None \
                        and self.bg_allowed(nfsu2.MOD) and not self.game_paused(nfsu2.MOD):
                    tile = True                          # NFSU2 city prebuild: lowest priority (after a live request, warm request and prewarm)
                tok = None
                if wjob is not None:
                    tok = self.models_warm_cancel = buildprog.CancelToken()
                    self.models_warm_mod = wjob[0]
                if mjob is not None:
                    self._models_queue_start_locked(mjob[0], mjob[1], "live")
                if wjob is not None:
                    self._models_queue_start_locked(wjob[0], wjob[1], "warm")
                if warm is not None:
                    self._models_queue_start_locked(warm, None, "prewarm")
            xg = plugins.game_of((mjob or wjob)[0]) if (mjob or wjob) else None
            if xg is not None:
                plugins.call_game(xg, "before_models", self, (mjob or wjob), tok)   # plug-in game: rescan if the install appeared late, wait for its running pre-build item
            if mjob or wjob:
                self.boost_same((mjob or wjob)[0])        # comp-scheduler: a pre-build converting this very pack takes the request's priority
            if (mjob or wjob) and self.nfspre is not None and plugins.mod_of((mjob or wjob)[0]) == nfsu2.MOD:
                self.nfspre.wait_same((mjob or wjob)[0], cancel=tok)    # nfsu2-preload: the pre-build converts exactly this pack now: wait, then a cache hit
            if (mjob or wjob) and getattr(self, "nfstracks", None) is not None and plugins.mod_of((mjob or wjob)[0]) == nfsu2.MOD:
                self.nfstracks.wait_same((mjob or wjob)[0], cancel=tok)  # nfsu2-tracks: the track pre-build converts exactly this track now: wait, then a cache hit (never convert it twice)
            if (mjob or wjob) and plugins.mod_of((mjob or wjob)[0]) == unitygame.MOD and self.umodels is not None:
                # live-progress: Unity conversion is IN-PROCESS. Run it on its own thread so this worker can take the next live request at
                # once; the scheduler pauses / demotes the previous world's build (world change) instead of making the new world wait for it.
                uspec = (mjob or wjob)[0]
                with self.lock:
                    uth = self.models_build_threads.get(uspec)
                if uth is not None and uth.is_alive():
                    # the very same pack is already converting (same cache key): do not run it twice, let that build finish (a cache hit next)
                    with self.lock:
                        if mjob is not None and self.models_job is None:
                            self.models_job = mjob
                        if wjob is not None and self.models_warm_job is None:
                            self.models_warm_job = wjob
                    buildsched.SCHED.boost(uspec, buildsched.LIVE if mjob else buildsched.HINT)
                    stop.wait(0.5)
                    continue
                self._start_models_thread(mjob, wjob, tok)
                with self.lock:
                    more = self.models_job is not None or (self.models_warm_job is not None) or (with_bg and (any(self.bg_allowed(m) and not self.game_paused(m) for m in self.prewarm) or (self.tileprebuild.active() and self.bg_allowed(nfsu2.MOD))))
                if more:
                    self.models_wake.set()
                continue
            if mjob and self.mconv is not None:
                with buildsched.SCHED.scope(buildsched.LIVE, buildsched.game_id(mjob[0]), request=("models", mjob[0], mjob[1])):     # P1: what the world needs now
                    nfsu2.REQUEST.clear(); nfsu2.REQUEST.update(mflags or {})
                    try:
                        models.run_job(self, self.models_conv(mjob[0]), mjob, log)
                    finally:
                        nfsu2.REQUEST.clear()
                with self.lock:
                    self._models_queue_job_done_locked(mjob[0], mjob[1], "live")
            elif wjob and self.mconv is not None:
                try:
                    with buildsched.SCHED.scope(buildsched.HINT, buildsched.game_id(wjob[0])):     # P2: warm=1 = what it needs next (next music track ...)
                        models.run_job(self, self.models_conv(wjob[0]), wjob, log, cancel=tok)
                finally:
                    with self.lock:
                        self.models_warm_cancel, self.models_warm_mod = None, None
                with self.lock:
                    self._models_queue_job_done_locked(wjob[0], wjob[1], "warm", tok)
            elif warm and self.mconv is not None:
                with buildsched.SCHED.scope(buildsched.BG, buildsched.game_id(warm)):              # P3 / P4: the remaining packs
                    res = models.prewarm(self, self.models_conv(warm), warm, log)
                with self.lock:
                    self._models_queue_prewarm_done_locked(warm, res)
            elif tile:
                with buildsched.SCHED.scope(buildsched.BG, nfsu2.MOD):
                    self.tileprebuild.step(self, self.nfsmodels, log=log)
            elif warm:                                            # a background prewarm without a converter
                with self.lock:
                    self._models_queue_prewarm_done_locked(warm, {"state": "error", "error": "no model converter"})
            elif mjob or wjob:                                     # no converter at all (e.g. --prebuilt-dir without a builder)
                kind = "live" if mjob else "warm"
                spec, req = mjob or wjob
                with self.lock:
                    self._models_queue_finish_locked(spec, req, kind, "error", error="no model converter")
            with self.lock:
                more = self.models_job is not None or (self.models_warm_job is not None) or (with_bg and (any(self.bg_allowed(m) and not self.game_paused(m) for m in self.prewarm) or (self.tileprebuild.active() and self.bg_allowed(nfsu2.MOD))))
            if more:
                self.models_wake.set()

    def models_bg_worker(self, stop):
        """Own thread for the BACKGROUND model work (prewarm of installed mods, NFSU2 city tile pre-build): see models_worker(with_bg=False).
        It polls every 2 s (no wake event of its own needed: a background item may start a little later, never earlier than before)."""
        while not stop.is_set():
            stop.wait(2.0)
            if stop.is_set():
                break
            while not stop.is_set():
                warm = tile = None
                with self.lock:
                    if self.models_job is None:          # a live request pending: it goes first, background work waits for the next round
                        for i, m in enumerate(self.prewarm):
                            if self.bg_allowed(m) and not self.game_paused(m):
                                warm = self.prewarm.pop(i)
                                break
                        if warm is None and self.tileprebuild.active() and self.nfsmodels is not None and self.bg_allowed(nfsu2.MOD) and not self.game_paused(nfsu2.MOD):
                            tile = True
                        if warm is not None:
                            self._models_queue_start_locked(warm, None, "prewarm")
                if warm and self.mconv is not None:
                    with buildsched.SCHED.scope(buildsched.BG, buildsched.game_id(warm)):              # P3 / P4: the remaining packs
                        res = models.prewarm(self, self.models_conv(warm), warm, log)
                    with self.lock:
                        self._models_queue_prewarm_done_locked(warm, res)
                elif warm:                                      # no converter: do not leave the row building forever
                    with self.lock:
                        self._models_queue_prewarm_done_locked(warm, {"state": "error", "error": "no model converter"})
                    break
                elif tile:
                    with buildsched.SCHED.scope(buildsched.BG, nfsu2.MOD):
                        did = self.tileprebuild.step(self, self.nfsmodels, log=log)
                    if not did:
                        break
                else:
                    break

    def holo_worker(self, stop):
        """Own thread for the hologram bundles (a first build of a big series takes some seconds to a minute): map requests
        and model packs never wait behind it."""
        while not stop.is_set():
            self.holo_wake.wait(2.0)
            self.holo_wake.clear()
            with self.lock:
                job, self.holo_job = self.holo_job, None
            if job and self.hconv is not None:
                holo.run_job(self, self.hconv, job, log)
            with self.lock:
                more = self.holo_job is not None
            if more:
                self.holo_wake.set()

    def warm_worker(self, stop):
        """Own thread for the hub portal prewarm (companion/prewarm.py): a cold map takes seconds, so map requests,
        model packs and holograms never wait behind it. The newest `prewarm=` request wins (the hub sends max one)."""
        while not stop.is_set():
            self.warm_wake.wait(2.0)
            self.warm_wake.clear()
            with self.lock:
                job, self.warm_job = self.warm_job, None
            if job:
                with buildsched.SCHED.scope(buildsched.HINT, None):       # P2: the hub portal the player hovers = what the next world needs
                    prewarm.run_job(self, job, log)
            with self.lock:
                more = self.warm_job is not None
            if more:
                self.warm_wake.set()

    def log_loop(self, stop):
        d = self.args.vrchat_log_dir
        if not d:
            log("WARNING: no VRChat log dir (use --vrchat-log-dir); map requests from the world disabled")
            return
        if getattr(self.args, "vrchat_log_auto", False) and not logwatch.newest_log(d):
            while not stop.wait(5):                             # VRChat may start later: look again until a log shows up
                nd = logwatch.default_log_dir()
                if nd and logwatch.newest_log(nd):
                    d = self.args.vrchat_log_dir = nd
                    plugins.call("log_dir", d)
                    break
                if nd and nd != d:
                    d = self.args.vrchat_log_dir = nd
                    plugins.call("log_dir", d)
        plugins.call("log_dir", d)
        log(f"watching VRChat logs in {d}")
        tailer = logwatch.MultiTailer(d) if getattr(self.args, "follow_all_logs", False) else logwatch.LogTailer(d)
        for line in tailer.lines(stop):
            if line.startswith("__OPENED__"):
                log("following another log → " + line.split(" ", 1)[1])
                continue
            if line.startswith("__ROTATED__"):
                log("log rotated → " + line.split(" ", 1)[1])
                with self.lock:                             # new VRChat session: forget world
                    self.world, self.world_ok, self.world_t = None, not self.args.world_allow, None
                    self.load_state = None
                self.drivegate.on_world()
                continue
            p = logwatch.parse_line(line)
            if not p:
                continue
            self.handle(*p)


def local_request_status(client, headers):
    """Strict loopback/DNS-rebinding boundary, shared by all HTTP methods."""
    if client not in ("127.0.0.1", "::1"):
        return 403
    values = headers.get_all("Host") if hasattr(headers, "get_all") else [headers.get("Host")]
    if not values or len(values) != 1:
        return 421
    host = (values[0] or "").strip().lower()
    if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host):
        return 421
    if ":" in host and not 1 <= int(host.rsplit(":", 1)[1]) <= 65535:
        return 421
    return None


def make_handler(state):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "GSVR"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="text/plain; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            try:
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            except CONN_DROPPED:                    # the client gave up (GUI poll timeout, world left): no traceback
                self.close_connection = True
                conn_dropped(self.path)

        def _route(self):
            """every endpoint: an unexpected exception answers 500 + a JSON error body (code E_INTERNAL) instead of closing
            the connection (beta.20: index.json died with a KeyError and the world only saw 'no data in response')."""
            try:
                return self._route_inner()
            except CONN_DROPPED:
                raise
            except Exception as ex:                       # noqa: BLE001
                path = self.path.split("?", 1)[0]
                _index_warn(f"handler {path}", ex)
                log(f"ERROR: {self.command} {path}: {type(ex).__name__}: {ex}")
                try:
                    return self._send(500, json.dumps({"error": "internal", "code": "E_INTERNAL", "path": path}), "application/json")
                except Exception:                         # noqa: BLE001
                    self.close_connection = True

        def _route_inner(self):
            ua = self.headers.get("User-Agent", "-")
            host = (self.headers.get("Host") or "").strip().lower()
            path = self.path.split("?", 1)[0]
            client = self.client_address[0]
            gui = self.headers.get(GUI_HEADER) == "1"         # the GUI / tray / a second companion's probe mark their requests
            gui_rose = self.headers.get("X-GSVR-Rose") == "1"  # GET /rose/state (GUI) is not world contact either
            # status polls (the GUI every 2 s, the world's wait loop) are logged once per client/agent, not per request
            if path not in QUIET_PATHS or _first_poll(client, ua, path):
                log(f"HTTP {self.command} {self.path} from {client} Host={host or '-'} UA={ua}"
                    + (" (further polls of this path are not logged)" if path in QUIET_PATHS else ""))
            if state.args.http_log:
                with open(state.args.http_log, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{client}\t{self.command}\t{self.path}\t{host}\t{ua}\n")
            denied = local_request_status(client, self.headers)
            if denied:
                return self._send(denied, "loopback peer and local Host required\n")
            if not (gui or gui_rose):                         # any other loopback client = the VRChat world (UA differs per platform)
                state.note_world_contact(path, ua)
            if path == "/gui/status.json":                    # GUI only: the full status incl. install paths + host numbers
                if not gui:
                    return self._send(403, "forbidden\n")
                return self._send(200, json.dumps(state.status_snapshot(), separators=(",", ":")), "application/json")
            if path == "/ro/state":                           # GUI only (same custom header as /rose/state): no folder path even here
                if self.headers.get("X-GSVR-Rose") != "1":
                    return self._send(403, "forbidden\n")
                return self._send(200, json.dumps(ro_gui_state(state.robuild.state(cached=True)), separators=(",", ":")),
                                  "application/json")
            if path == "/rose/state":                        # GUI only: full build state incl. the install path (CSRF: custom header)
                if self.headers.get("X-GSVR-Rose") != "1":
                    return self._send(403, "forbidden\n")
                return self._send(200, json.dumps(state.rosebuild.state(cached=True), separators=(",", ":")),
                                  "application/json")
            if path not in ("/status.json", "/pack/wait.bin", "/save/import") and not state.world_ok:  # --world-allow: only serve data inside allowed worlds
                return self._send(403, "world not allowed\n")
            if path == "/pack/held.bin" or path.startswith("/u/"):   # load package (loadpkg.py): held GET, URL per pack / bundle - new request forms only
                loadpkg.route(self, state, path, log)
                return None
            if path == "/status.json":                        # worlds: no paths; outside an allowed world only MIN_STATUS_KEYS
                full = state.status_snapshot()
                return self._send(200, json.dumps(full if gui else world_status(full), separators=(",", ":")), "application/json")
            if path == "/save/inbox.txt":                    # the pending import for the world (GsvrSaveIo pulls it on a button press)
                t = state.save_inbox.get()
                return self._send(200 if t else 404, t or "no import pending\n")
            if path == "/save/import":                       # GUI only (custom header = CSRF guard): ?file=<envelope path>[&slot=n] -> pending import
                if not gui:
                    return self._send(403, "forbidden\n")
                q = urllib.parse.parse_qs(self.path.partition("?")[2])
                try:
                    meta = state.save_inbox.set_from_file(q.get("file", [""])[0], (q.get("slot") or [None])[0])
                except (OSError, ValueError) as e:
                    return self._send(400, "import failed: %s\n" % e)
                return self._send(200, json.dumps(meta, separators=(",", ":")), "application/json")
            if path == "/index.json":
                return self._send(200, json.dumps(state.index_json(), separators=(",", ":")), "application/json")
            if path == "/custom.json":                       # OWN-CONTENT: the custom group (additive endpoint; index.json is unchanged)
                oc = getattr(state, "own_content", None)
                body = oc.custom_json() if oc is not None else {"v": owncontent.V, "rev": 0, "pending": 0, "groups": []}
                return self._send(200, json.dumps(body, separators=(",", ":")), "application/json")
            if path == "/pack/wait.bin":
                return self._wait_pack()
            if path in ("/music/a.mp3", "/music/b.mp3"):     # W3VR S5: the requested mp3, unchanged
                with state.lock:
                    _p, data = state.music[path[7]]
                    source = getattr(state, "music_sources", {}).get(path[7])
                if not data:
                    return self._send(404, "no music in this slot\n")
                try:
                    cacheguard.verify(source)
                except cacheguard.CacheDenied as e:
                    return self._send(403, str(e) + "\n")
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return
            if path == "/stream/gtavc/radio/catalog.json":
                # Separate stable URL: other pack requests cannot replace the
                # radio catalogue while a world is downloading it. Build via
                # the normal models request queue, never on this HTTP thread.
                import gtavc
                with state.lock:
                    gent = state.index.get("gtavc")
                gb = state.xg.get("gtavc", {}).get("builder")
                if not gent or gb is None:
                    return self._send(404, "no GTA VC install\n")
                hit = gb.hit(state.args.cache_dir, "gtavc.radioinfo.a", gent["game_root"])
                if hit is None:
                    return self._send(404, "request gtavc.radioinfo.a first\n")
                with gtavc.open(hit["path"], "r", encoding="utf-8") as fh:
                    return self._send(200, fh.read(), "application/json")
            gm = re.match(r"^/stream/gtavc/radio/([a-z0-9]{1,16})(?:\.mp3)?$", path)
            if gm:                                              # gtavc: the station's .adf (MP3 XOR 0x22) decoded on the fly, audio/mpeg with Range (VRChat video player)
                with state.lock:
                    gent = state.index.get("gtavc")
                import gtavc
                return gtavc.send_radio(self, (gent or {}).get("game_root"), gm.group(1), self._send)
            if path.startswith("/image/gtavc/"):                # gtavc: atlas of a built pack as PNG (VRCImageDownloader instead of Udon texture decode)
                import gtavc
                with state.lock:
                    gent = state.index.get("gtavc")
                gb = state.xg.get("gtavc", {}).get("builder")
                try:
                    data, why = gtavc.image_for(gb, state.args.cache_dir, (gent or {}).get("game_root"), path) if gent else (None, "no GTA VC install")
                except Exception as ex:                      # noqa: BLE001
                    return self._send(500, json.dumps({"error": "image", "detail": str(ex)[:120]}), "application/json")
                if data is None:
                    return self._send(404, json.dumps({"error": why}), "application/json")
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return
            sm = re.match(r"^/stream/nfsu2/music/t(\d{2})\.wav$", path)
            if sm:                                              # nfsu2-load: the EA Trax track as a PCM16 WAV for the world's AVPro player (Range requests)
                return self._send_music_stream(sm.group(1))
            model_part = 0
            mp = re.match(r"^/pack/models\.(\d{1,2})\.bin$", path)
            if mp:
                model_part = int(mp.group(1))                  # GsvrUnityPack partUrls: /pack/models.1.bin, .2, ...
            if model_part or path in ("/pack/current.bin", "/pack/next.bin", "/pack/models.bin", "/pack/previews.bin", "/pack/hologram.bin",
                                      "/pack/tram.bin", "/pack/rose.rpg1", "/pack/ro.pack"):
                s = None
                if model_part:
                    with state.lock:
                        s = dict(state.models)
                if path == "/pack/tram.bin":                  # built outside the lock; 404 when valve/c0a0 is not installed
                    s = state.tram_slot()
                    if s["state"] == "missing":
                        return self._send(404, "no c0a0 tram (Half-Life not installed or not allowed)\n")
                if path == "/pack/previews.bin":              # the WC3 lobby's map previews (built on first use,
                    with state.lock:                          # outside the lock: ~3 s for 150 maps)
                        ent = state.index.get(war3.MOD)
                    s = {"state": "missing", "path": None}
                    if ent:
                        try:
                            with state.preview_lock:
                                pv = war3.previews(ent, state.args.cache_dir, log=log)
                                s = {"state": "ready", "path": pv, "key": os.path.basename(pv)[:-4]}
                        except Exception as e:          # noqa: BLE001 — e.g. no Pillow in a source install
                            log(f"previews failed: {e}")
                            s = {"state": "failed", "path": None}
                with state.lock:
                    if s is not None:
                        pass
                    elif path == "/pack/models.bin":
                        s = None
                    elif path == "/pack/hologram.bin":
                        s = dict(state.holo)
                    elif path == "/pack/rose.rpg1":
                        s = dict(state.rose)
                    elif path == "/pack/ro.pack":
                        s = dict(state.ro)
                    else:
                        s = dict(state.slots["current" if path == "/pack/current.bin" else "next"])
                if path == "/pack/models.bin" and s is None:
                    s = state.wait_models() if state.args.wait_max and self.command != "HEAD" else None
                    if s is None:
                        with state.lock:
                            s = dict(state.models)
                    if s.get("_parts"):                                  # nfsu2 box: GSB1 head + the cached packs, streamed (no box file)
                        return self._send_box(s)
                if path == "/pack/rose.rpg1" and s["state"] == "error" and "no rose__" in (s["error"] or ""):
                    return self._send(404, "no such rose pack file\n")
                if path == "/pack/ro.pack" and s["state"] == "error" and "no ro__" in (s["error"] or ""):
                    return self._send(404, "no such ro pack file\n")
                if model_part:
                    parts = s.get("parts") or []
                    if model_part > len(parts):
                        return self._send(404, "no such extra pack\n")
                    s = dict(s, path=parts[model_part - 1]["path"])
                if s["state"] != "ready" or not s["path"]:
                    return self._send(503, f"pack not ready ({s['state']})\n")
                if path == "/pack/models.bin" and self.command != "HEAD":
                    state.models_served = s.get("req")
                try:
                    fh = cacheguard.served(s["path"])
                except cacheguard.CacheDenied as e:
                    return self._send(403, str(e) + "\n")
                except OSError:
                    return self._send(503, "pack vanished\n")
                with fh:
                    size = cacheguard.stream_size(fh)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-GSVR-Key", s["key"] or "")
                    self.end_headers()
                    if self.command != "HEAD":
                        while True:
                            b = fh.read(1 << 20)
                            if not b:
                                break
                            self.wfile.write(b)
                return
            return self._send(404, "not found\n")

        def _send_music_stream(self, num):
            """GET /stream/nfsu2/music/tNN.wav: the WAV a warm request (models.run_job) made from the cached GSNM pack. 404 = not prepared (the world asks warm first)."""
            with state.lock:
                ent = state.index.get(nfsu2.MOD)
            nm = state.nfsmodels
            if ent is None or nm is None:
                return self._send(404, "no NFSU2 install\n")
            try:
                gsm = nm.cache_path(state.args.cache_dir, "nfsu2.music.t" + num, ent["game_root"])
            except (RuntimeError, ValueError, OSError):
                return self._send(404, "no such track\n")
            wav = nfsu2.music_wav_path(state.args.cache_dir, gsm)
            try:
                fh = cacheguard.served(wav)
            except cacheguard.CacheDenied as e:
                return self._send(403, str(e) + "\n")
            except OSError:
                return self._send(404, "track not prepared\n")
            with fh:
                size = cacheguard.stream_size(fh)
                a, b = 0, size - 1
                rng = self.headers.get("Range")
                code = 200
                if rng:
                    m = re.match(r"^bytes=(\d*)-(\d*)$", rng.strip())
                    if m and (m.group(1) or m.group(2)):
                        if m.group(1):
                            a = int(m.group(1))
                            b = int(m.group(2)) if m.group(2) else size - 1
                        else:                                   # suffix range: the last N bytes
                            a = max(0, size - int(m.group(2)))
                        b = min(b, size - 1)
                        if a > b or a >= size:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        code = 206
                self.send_response(code)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                if code == 206:
                    self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    fh.seek(a)
                    left = b - a + 1
                    try:
                        while left > 0:
                            chunk = fh.read(min(left, 1 << 18))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                    except CONN_DROPPED:                        # the player seeks / stops: a normal end
                        self.close_connection = True

        def _send_box(self, s):
            if s["state"] != "ready":
                return self._send(503, f"pack not ready ({s['state']})\n")
            if self.command != "HEAD":
                state.models_served = s.get("req")
            fhs = []
            try:
                for p in s["_parts"]:
                    fhs.append(cacheguard.served(p))
            except (OSError, cacheguard.CacheDenied) as e:
                for f in fhs:
                    f.close()
                return self._send(403 if isinstance(e, cacheguard.CacheDenied) else 503, str(e) + "\n")
            try:
                head = s["_head"]
                total = len(head) + sum(cacheguard.stream_size(f) for f in fhs)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(total))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-GSVR-Key", s["key"] or "")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(head)
                    for f in fhs:
                        while True:
                            b = f.read(1 << 18)                 # 256 KiB chunks: the file read and the socket write both release the GIL between chunks
                            if not b:
                                break
                            self.wfile.write(b)
            finally:
                for f in fhs:
                    f.close()

        def _wait_pack(self):
            """BUGS L-SLOT: held until the build is ready -> pack + trailer, else the status JSON (200 both)."""
            t0 = time.monotonic()
            s, st = state.wait_current()
            held = time.monotonic() - t0
            st = world_status(st)                             # the world's copy: no paths (minimal outside an allowed world)
            meta = json.dumps(st, separators=(",", ":")).encode()
            fh = None
            if st["world_ok"] and s["state"] == "ready" and s["path"]:
                try:
                    fh = cacheguard.served(s["path"])
                except cacheguard.CacheDenied as e:
                    return self._send(403, str(e) + "\n")
                except OSError:
                    fh = None
            if fh is None:
                log(f"wait.bin: status after {held:.1f} s (state={s['state']} req={s['req']})")
                return self._send(200, meta, "application/json")
            if s["map"] == war3.MOD + "/__glue":              # W3VR menu: the map list rides along (one slot less)
                st = dict(st, index_json=json.dumps(state.index_json(), separators=(",", ":")))
                meta = json.dumps(st, separators=(",", ":")).encode()
            trailer = meta + struct.pack("<I", len(meta)) + WAIT_MAGIC
            with fh:
                size = cacheguard.stream_size(fh)
                log(f"wait.bin: pack {s['map']} req={s['req']} {size} bytes after {held:.1f} s")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size + len(trailer)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-GSVR-Key", s["key"] or "")
                self.end_headers()
                if self.command != "HEAD":
                    while True:
                        b = fh.read(1 << 20)
                        if not b:
                            break
                        self.wfile.write(b)
                    self.wfile.write(trailer)

        do_GET = do_HEAD = _route

        def _reject(self):
            self._send(405, "method not allowed\n")

        def do_POST(self):
            """POST /ask?sha=<16 hex>&answer=yes|no — the GUI's answer to the 'ask' prompt (map_autodownload=ask).
            POST /rose/install?dir=<path> (empty = clear), POST /rose/build_all[?force=1] — the GUI's ROSE folder field and
            "Build all ROSE zones now" (header X-GSVR-Rose: 1); answer = JSON {ok, reason | queued, rose_build}."""
            q = urllib.parse.urlsplit(self.path)
            denied = local_request_status(self.client_address[0], self.headers)
            if denied:
                return self._send(denied, "loopback peer and local Host required\n")
            if q.path in ("/rose/install", "/rose/build_all", "/rose/cancel") and self.headers.get("X-GSVR-Rose") == "1":
                return self._rose_post(q)
            if q.path.startswith("/wheel/") and self.headers.get("X-GSVR-Rose") == "1":
                return self._wheel_post(q)
            if q.path in ("/ro/install", "/ro/build_all", "/ro/cancel") and self.headers.get("X-GSVR-Rose") == "1":
                return self._rose_post(q, ro_flavor=True)
            if q.path == "/game/pause" and self.headers.get(GUI_HEADER) == "1":
                qs = urllib.parse.parse_qs(q.query)
                gid = (qs.get("game") or [""])[0]
                paused = (qs.get("paused") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
                body = state.set_game_paused(gid, paused, log_fn=log)
                body["game_progress"] = (state.status_json() or {}).get("game_progress")
                return self._send(200 if body.get("ok") else 400, json.dumps(body, separators=(",", ":")), "application/json")
            if q.path == "/game/retry" and self.headers.get(GUI_HEADER) == "1":
                gid = (urllib.parse.parse_qs(q.query).get("game") or [""])[0]
                body = state.retry_game(gid)
                return self._send(200 if body.get("ok") else 400, json.dumps(body, separators=(",", ":")), "application/json")
            if q.path == "/conversion/speed" and self.headers.get(GUI_HEADER) == "1":
                level = (urllib.parse.parse_qs(q.query).get("level") or [""])[0]
                body = state.set_convert_speed(level)
                return self._send(200 if body["ok"] else 400, json.dumps(body), "application/json")
            if q.path == "/game/order" and self.headers.get(GUI_HEADER) == "1":
                qs = urllib.parse.parse_qs(q.query)
                order = [x for x in (qs.get("order") or [""])[0].split(",") if x and len(x) < 40]
                body = state.set_game_order(order)
                return self._send(200, json.dumps(body, separators=(",", ":")), "application/json")
            if q.path != "/ask" or self.headers.get("X-GSVR-Ask") != "1":
                return self._reject()
            qs = urllib.parse.parse_qs(q.query)
            key, ans = (qs.get("sha") or [""])[0], (qs.get("answer") or [""])[0]
            if not re.match(r"^[0-9a-f]{16}$", key) or ans not in ("yes", "no"):
                return self._send(400, "bad request\n")
            return self._send(200 if state.answer_ask(key, ans == "yes") else 404, "ok\n")

        def _wheel_post(self, q):
            """POST /wheel/enable?on=0|1, /wheel/state, /wheel/cal?role=<steer|throttle|brake|clutch|shift_up|shift_down|btn1|btn2|cancel|reset> (GUI only)"""
            qs = urllib.parse.parse_qs(q.query, keep_blank_values=True)
            if q.path == "/wheel/enable":
                on = (qs.get("on") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
                w = state.wheel_ctl(create=on)
                if w is not None:
                    w.set_enabled(on)
            elif q.path == "/wheel/cal":
                role = (qs.get("role") or [""])[0]
                w = state.wheel_ctl(create=False)
                if w is not None:
                    if role == "cancel":
                        w.cal_cancel()
                    elif role == "reset":
                        w.cal_reset()
                    else:
                        w.cal_start(role)
            elif q.path != "/wheel/state":
                return self._send(404, "not found\n")
            return self._send(200, json.dumps(state.wheel_state(), separators=(",", ":")), "application/json")

        def _rose_post(self, q, ro_flavor=False):
            qs = urllib.parse.parse_qs(q.query, keep_blank_values=True)
            log(f"HTTP POST {q.path} from {self.client_address[0]}")
            mgr = state.robuild if ro_flavor else state.rosebuild
            if q.path in ("/rose/install", "/ro/install"):
                d = (qs.get("dir") or [""])[0].strip()
                if len(d) > 1024 or "\0" in d:
                    return self._send(400, "bad request\n")
                ok, why = mgr.set_install(d or None)
                body = {"ok": bool(ok), "reason": why}
            elif q.path in ("/rose/cancel", "/ro/cancel"):                    # first-run "Cancel": stop the running build, drop the queue (?scope=batch: only the background batch, not an on-demand build)
                mgr.cancel(batch_only=(qs.get("scope") or [""])[0] == "batch")
                body = {"ok": True}
            else:
                body = {"ok": True, "queued": mgr.build_all(force=(qs.get("force") or ["0"])[0] == "1")}
            if ro_flavor:
                body["ro_build"] = ro_gui_state(mgr.state(cached=True))
            else:
                body["rose_build"] = mgr.state(cached=True)
            return self._send(200, json.dumps(body, separators=(",", ":")), "application/json")

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject

    return Handler


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second socket silently share a port that another program listens on →
    # use SO_EXCLUSIVEADDRUSE there instead, so a taken port fails loudly and we move to the next candidate.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if self.server_address[0] != "127.0.0.1":
            raise ValueError("companion must bind to 127.0.0.1")
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        """a client that hung up mid-answer (pack streams, the final flush) -> one short line, not socketserver's traceback"""
        if isinstance(sys.exc_info()[1], CONN_DROPPED):
            conn_dropped("-")
            return
        super().handle_error(request, client_address)


# ConnectionAbortedError = WinError 10053 (the client closed: the GUI's poll timed out), reset, broken pipe
CONN_DROPPED = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)
_drops = {"n": 0, "t": None}
_drops_lock = threading.Lock()


def conn_dropped(path):
    """count a dropped client connection; at most one short log line per 60 s (never a traceback)"""
    now = time.monotonic()
    with _drops_lock:
        _drops["n"] += 1
        if _drops["t"] is not None and now - _drops["t"] < 60.0:
            return
        n, _drops["n"], _drops["t"] = _drops["n"], 0, now
    log(f"HTTP client closed the connection early ({path}; {n} since the last note)")


class _NoHandler(http.server.BaseHTTPRequestHandler):      # placeholder until the state exists
    pass


def bind_reason(e):
    """OSError from bind() → one short human-readable reason."""
    w = getattr(e, "winerror", None)
    if w in (10013, 10048) or (sys.platform == "win32" and e.errno in (errno.EACCES, errno.EADDRINUSE)):
        return f"port in use or reserved by Windows (WinError {w or e.errno})"
    if e.errno == errno.EADDRINUSE:
        return "port in use by another program"
    if e.errno == errno.EACCES:
        return "permission denied (port reserved?)"
    return f"{type(e).__name__}: {e}"


QUIET_PATHS = {"/status.json", "/gui/status.json", "/pack/wait.bin", "/rose/state", "/ro/state"}
_polls_seen = set()


def _first_poll(client, ua, path):
    key = (client, ua, path)
    if key in _polls_seen:
        return False
    _polls_seen.add(key)
    return True


def probe(port, timeout=0.5):
    """Something listening on 127.0.0.1:port? → None (free), "gsvr" (a GSVR companion) or "foreign"."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=timeout).close()
    except OSError:
        return None
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/status.json", headers={"Host": "127.0.0.1", GUI_HEADER: "1"})
        with urllib.request.urlopen(req, timeout=1.0) as r:
            d = json.loads(r.read(65536).decode("utf-8"))
        if isinstance(d, dict) and d.get("app") == APP:
            return "gsvr"
    except (OSError, ValueError):
        pass
    return "foreign"


def no_port_help(ports):
    p = ports[0]
    return [f"ERROR: could not open any companion port on 127.0.0.1 (tried {', '.join(map(str, ports))}).",
            "  The VRChat world only looks on these ports, so the companion can't run until one is free.",
            f"  Find the program holding a port (cmd):  netstat -ano | findstr :{p}",
            "                                     then:  tasklist /fi \"PID eq <PID from the last column>\"",
            "  Close that program, or reserve the port for the companion (cmd as Administrator):",
            f"    netsh int ipv4 add excludedportrange protocol=tcp startport={p} numberofports=1",
            "  (if that says the port is in use by Hyper-V/WSL: net stop winnat, run the line above, net start winnat)",
            "  Windows-reserved ranges:  netsh int ipv4 show excludedportrange protocol=tcp"]


def bind_server(ports):
    """Bind the first usable port → (server, port), or (None, message lines). One log line per failed port."""
    for p in ports:
        found = probe(p)
        if found == "gsvr":
            return None, [f"ERROR: another GSVR companion is already running on 127.0.0.1:{p} — "
                          "close its window (or the GUI's Stop) first; the world would talk to that one."]
        if found == "foreign":
            log(f"port {p}: in use — another program answers there (not the GSVR companion), trying the next one")
            continue
        try:
            return Server(("127.0.0.1", p), _NoHandler), p              # loopback ONLY
        except OSError as e:
            log(f"port {p}: {bind_reason(e)}, trying the next one" if p != ports[-1] else f"port {p}: {bind_reason(e)}")
    return None, no_port_help(list(ports))


def parse_ports(port_arg, cand_arg):
    cands = tuple(int(x) for x in cand_arg.split(",") if x.strip()) if cand_arg else PORT_CANDIDATES
    if port_arg in (None, "", "auto"):
        return cands, True
    return (int(port_arg),), False


def rose_summary(slot, rb):
    """status.json "rose" extras for the GUI status line: text (one short line) + all_ready (every PACKS entry fresh)."""
    packs = {n: p for n, p in (rb.get("packs") or {}).items() if not (p.get("ondemand") and p["state"] != "fresh")}   # on-demand packs (NO_PREBUILD) are not background work
    all_ready = bool(packs) and all(p["state"] == "fresh" for p in packs.values())
    cur = rb.get("current")
    if slot.get("state") == "building":
        text = f"building {slot.get('name')} {int((slot.get('progress') or 0) * 100)}%"
    elif cur:
        text = f"building {cur['name']} {int(cur['progress'] * 100)}% (background)"
    elif slot.get("state") == "error":
        text = slot.get("error") or "error"
    elif not rb.get("install"):
        text = "ROSE folder not set" if rb.get("conv") else "ready packs only"
    elif not rb.get("install_ok"):
        text = f"ROSE folder not usable: {rb.get('install_reason')}"
    elif all_ready:
        text = "all ROSE zones ready"
    else:
        n = sum(1 for p in packs.values() if p["state"] == "fresh")
        text = f"{n}/{len(packs)} ROSE packs ready"
    return {"text": text[:160], "all_ready": all_ready}


def ro_public_state(st):
    """status.json "ro_build": rosebuild.public_state() of the RO manager WITHOUT the install folder (status.json is readable by any world
    and, per the 0.9.60 privacy rules, never carries a path): "install" -> install_set (bool). Per pack rows keep state / bytes / built / label."""
    out = rosebuild.public_state(st)
    if isinstance(out, dict):
        out["install_set"] = bool(out.pop("install", None))
    return out


def ro_gui_state(st):
    """GET /ro/state + the POST answers (GUI only): same as ro_public_state - the GUI keeps the chosen folder in its own settings (gui.json)"""
    return ro_public_state(st)


def ro_summary(slot, rb):
    """status.json "ro" extras for the GUI status line: text (one short line, no paths) + all_ready (every PACKS entry fresh)."""
    packs = {n: p for n, p in (rb.get("packs") or {}).items() if not (p.get("ondemand") and p["state"] != "fresh")}   # on-demand packs (NO_PREBUILD) are not background work
    all_ready = bool(packs) and all(p["state"] == "fresh" for p in packs.values())
    cur = rb.get("current")
    if slot.get("state") == "building":
        text = f"building {slot.get('name')} {int((slot.get('progress') or 0) * 100)}%"
    elif cur:
        text = f"building {cur['name']} {int(cur['progress'] * 100)}% (background)"
    elif slot.get("state") == "error":
        text = slot.get("error") or "error"
    elif not rb.get("install"):
        text = "Ragnarok folder not set" if rb.get("conv") else "ready packs only"
    elif not rb.get("install_ok"):
        text = f"Ragnarok folder not usable: {rb.get('install_reason')}"
    elif all_ready:
        text = "all Ragnarok maps ready"
    else:
        n = sum(1 for p in packs.values() if p["state"] == "fresh")
        text = f"{n}/{len(packs)} Ragnarok packs ready"
    return {"text": text[:160], "all_ready": all_ready, "maps": ro_maps(rb)}


def ro_maps(rb):
    """status.json "ro".maps: one row per RO map pack (the world keeps every map loaded, docs/design/ro_multimap.md) in build order:
    {name: {state: ready | building | queued | stale | missing | error, progress 0..1}}. No paths (names come from ro_conv.PACKS)."""
    packs = rb.get("packs") or {}
    run = {c["name"]: c for c in (rb.get("running") or [])}
    queue = list(rb.get("queue") or [])
    out = {}
    for n, p in packs.items():
        if n in run:
            st, pr = "building", round(float(run[n].get("progress") or 0.0), 3)
        elif p.get("error"):
            st, pr = "error", 0.0
        elif p.get("state") == "fresh":
            st, pr = "ready", 1.0
        elif n in queue:
            st, pr = "queued", 0.0
        else:
            st, pr = (p.get("state") or "missing"), 0.0
        out[n] = {"state": st, "progress": pr}
    return out


AUTOREBUILD_S = 15.0


def autorebuild_loop(managers, stop, interval=None, skip=None):
    """ROSE / RO: stale or missing packs rebuild by themselves while the companion runs (game patched, converter updated, first
    prebuild dropped). The on-demand request of the world still goes first (rosebuild.request); this only tops up the background queue.
    `skip(m)` returns why the background work of that manager waits ("user" / "world" / "play" / "disk"); a low disk (disk) also
    drops its background queue (a running live request keeps going)."""
    while not stop.wait(AUTOREBUILD_S if interval is None else interval):
        for m in managers:
            try:
                wd = getattr(m, "watchdog", None)
                if wd is not None:
                    wd()                                         # comp-status: heartbeat + one warning per stalled build (also while paused)
                why = skip(m) if skip is not None else None
                if why:                                     # the player paused it / another game's world / play / disk: no new background build
                    if why == "disk" and hasattr(m, "cancel"):
                        m.cancel(batch_only=True)            # disk guard: drop the background queue (resumable), never a live request
                    continue
                m.ensure_fresh()
            except Exception as e:                               # noqa: BLE001 - never kill the watchdog
                log(f"[autorebuild] {e}")


def find_ro_install(rb):
    """no --ro-install: the GUI's saved folder (gui.json ro_install) or the auto search of rofind.py (registry, Steam, default folders, drives)"""
    try:
        import rofind
        configured = rofind.load_config(rofind.settings_file())
        found = rofind.find(configured or None)
    except Exception as e:                                       # noqa: BLE001 - a failing search = no install
        log(f"[ro] install search failed: {e}")
        return
    if found:
        rb.set_install(found[0])
    else:
        log("[ro] no Ragnarok Online install found (set the folder with data.grf in the companion)")


def find_rose_install(rb):
    """no --rose-install: the GUI's saved folder (gui.json rose_install) or the auto search of rosefind.py (lane A)"""
    try:
        import rosefind
        configured = rosefind.load_config(rosefind.settings_file())        # -> str ("" = not set)
        found = rosefind.find(configured or None)
    except Exception as e:                                       # noqa: BLE001 - missing / failing search = no install
        log(f"[rose] install search failed: {e}")
        return
    if found:
        rb.set_install(found[0])
    else:
        log("[rose] no ROSE install found (set the ROSE folder in the companion)")


def index_smoke(out_path):
    """win_smoke item `index` (gsvr-cli.exe --index-smoke <out.json>): scan the real installs the way State.rescan does (no hashing,
    no conversions, no server) and build /index.json from them. rc 1 + no file when index_json() raises or an entry lost its shape
    (beta.20: a plug-in game's bare {"title": n} entry -> KeyError -> index.json closed the connection)."""
    plugins.load_all()
    a = types.SimpleNamespace(steam_root=None, game_root=None, mods=None, war3_root=None, war3_maps=[], no_war3=True,
                              no_nfsu2=False, no_unity=False, nfsu2_root=None, unity_root=None, cache_dir=tempfile.gettempdir())
    own = steam.ownership_from_steam(steam.find_steam_root())
    idx = steam.build_index(own)
    for _g, (x_own, x_idx) in plugins.each_game("scan", a):
        own.update(x_own)
        idx.update(x_idx)
    st = State.__new__(State)
    st.lock, st.index, st.index_rev = threading.RLock(), idx, 1
    j = json.loads(json.dumps(st.index_json()))
    rows = [r for e in j["mods"].values() for r in e["maps"]]
    n_in = sum(len(e.get("maps") or {}) for e in idx.values())
    ok = len(rows) == n_in and all(isinstance(r.get("size"), (int, float)) and isinstance(r.get("dir"), str)
                                   and isinstance(r.get("title"), str) for r in rows)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"ok": ok, "mods": len(j["mods"]), "maps": len(rows), "maps_in": n_in}, fh)
    print(f"index smoke: {len(j['mods'])} mods, {len(rows)}/{n_in} maps -> {'OK' if ok else 'FAIL'}")
    return 0 if ok else 1


@instance_guard.guarded("service")
def main(argv=None):
    plugins.load_all()                         # optional plug-in modules (plugins.py); none in a public build
    ap = argparse.ArgumentParser(description="GSVR companion v0")
    ap.add_argument("--game-root", help="manual override: GoldSrc game dir containing valve/, cstrike/ … (skips Steam ownership check)")
    ap.add_argument("--prebuilt-dir", help="serve pre-built packs <mod>__<map>.bin from this dir (no game files, no converter)")
    ap.add_argument("--convert-speed", choices=convert_speed.LEVELS, default=None,
                    help="conversion resources (explicit choice): eco, balanced or max (uses most CPU/disk; games and VR may stutter). "
                         "Omitted = the beta.19 policy: 1 converter while VRChat/a game runs, otherwise the idle pool")
    ap.add_argument("--no-preconvert", action="store_true", help="don't pre-convert every pack of the found games in the background (only on request)")
    ap.add_argument("--no-prewarm", action="store_true", help="don't build the model packs of installed mods in the background at start")
    ap.add_argument("--prebuilt-mod", help="with --prebuilt-dir: treat bare <map>.bin files as this mod (e.g. cstrike)")
    ap.add_argument("--mods", help="with --game-root: comma list of mods to allow (default: all present)")
    ap.add_argument("--steam-root", help="Steam install dir (default: auto-detect)")
    ap.add_argument("--vrchat-log-dir", default=None,
                    help="VRChat log folder (overrides auto-detection; Linux/Proton: .../steamapps/compatdata/438100/pfx/drive_c/users/steamuser/AppData/LocalLow/VRChat/VRChat)")
    ap.add_argument("--wheel-osc", action="store_true", help="steering wheel (SDL2) -> VRChat OSC input, only in driving worlds (NFS / GTA); GUI: 'Lenkrad \u00fcber Companion'")
    ap.add_argument("--wheel-cal", default="", help=argparse.SUPPRESS)      # JSON calibration kept by the GUI settings
    ap.add_argument("--drive-gate", choices=oscgate.MODES, default="log", help="wheel drive gate (default log until client test T7 passed): auto = the world's '[GSVR-WHEEL] drive=' line, or VRChat's OSC-out InStation in a world that writes none; log = lines only; osc = InStation whenever OSC-out is heard")
    ap.add_argument("--osc-out-port", type=int, default=oscgate.OSC_OUT_PORT, help=argparse.SUPPRESS)
    ap.add_argument("--osc-listen-log", help="append every OSC-out message VRChat sends (time, address, value) to this file (client test T7); starts the listener without a wheel")
    ap.add_argument("--follow-all-logs", action="store_true", help=argparse.SUPPRESS)  # tests only: two VRChat clients, follow every log
    ap.add_argument("--port", default="auto",
                    help="'auto' (default): first free of " + ",".join(map(str, PORT_CANDIDATES)) + "; or a fixed port")
    ap.add_argument("--port-candidates", help=argparse.SUPPRESS)       # tests only: replaces PORT_CANDIDATES
    ap.add_argument("--cache-dir", default=default_cache_dir())
    ap.add_argument("--save-dir", default=None, help="folder for exported world saves (.gsvrsave envelopes; default <Documents>/GSVR/Saves)")
    ap.add_argument("--import-save", help="a .gsvrsave envelope - or an original Half-Life / Opposing Force / Blue Shift .sav - to serve to the world as the pending import (GET /save/inbox.txt)")
    ap.add_argument("--rose-dir", help="folder with ready ROSE packs rose__<name>.rpg1 served as GET /pack/rose.rpg1 "
                    "(default: <cache dir>/rose; the converter lives in the rose-vrchat repo, tools/rose_pack.py)")
    ap.add_argument("--rose-install", help="the player's own ROSE install folder: rosebuild.py builds the ROSE packs from it "
                    "(default: the GUI's saved folder / auto search, rosefind.py)")
    ap.add_argument("--no-rose-find", action="store_true", help=argparse.SUPPRESS)   # tests: no ROSE auto search
    ap.add_argument("--ro-dir", help="folder with ready Ragnarok packs ro__<name>.pack served as GET /pack/ro.pack (default: <cache dir>/ro)")
    ap.add_argument("--ro-install", help="the player's own Ragnarok Online client folder (the one with data.grf): rosebuild.py builds the RO "
                    "packs from it (default: the GUI's saved folder / auto search, rofind.py)")
    ap.add_argument("--no-ro-find", action="store_true", help=argparse.SUPPRESS)     # tests: no RO auto search
    ap.add_argument("--converter", default=os.path.join(runtime.tools_dir(), "pack.py"))
    ap.add_argument("--pack-cmd", help="converter command template, e.g. '{python} -I {converter} --bsp {bsp} {out}'")
    ap.add_argument("--model-converter", default=os.path.join(runtime.tools_dir(), "modelpack.py"))
    ap.add_argument("--models-cmd", help="model converter template, placeholders {python} {converter} {game_root} {mod} {out}")
    ap.add_argument("--holo-converter", default=os.path.join(runtime.tools_dir(), "previewpack.py"))
    ap.add_argument("--holo-cmd", help="hologram converter template, placeholders {python} {converter} {game_root} {mod} {bsps} {out}")
    ap.add_argument("--build-timeout", type=int, default=600)
    ap.add_argument("--wait-max", type=float, default=WAIT_MAX_S,
                    help="longest hold of /pack/wait.bin in seconds (status.json 'wait'; 0 = the world polls as before)")
    ap.add_argument("--wait-debug-delay", type=float, default=0, help=argparse.SUPPRESS)  # measurement: first hold
    ap.add_argument("--world-allow", help="comma list of wrld_ ids; requests from other worlds are ignored")
    ap.add_argument("--war3-root", action="append", help="Warcraft III install folder; repeat for several versions "
                    "(added to the registry / usual folders)")
    ap.add_argument("--no-war3", action="store_true", help="do not look for Warcraft III")
    ap.add_argument("--unity-root", action="append", help="Unity game install folder (e.g. CloverPit, the folder holding CloverPit_Data); "
                    "repeatable. Default: the Steam installs of the known games (unitygame.GAMES)")
    ap.add_argument("--no-unity", action="store_true", help="do not look for Unity game installs")
    ap.add_argument("--no-nfsu2-prebuild", action="store_true", help="do not build the car + tune packs of all 29 NFSU2 garage cars in the background")
    ap.add_argument("--no-nfsu2-tracks", action="store_true", help="do not build the missing NFSU2 track packs in the background "
                    "(the world's requests still build them on demand)")
    ap.add_argument("--nfsu2-root", action="append", help="Need for Speed Underground 2 install folder (SPEED2.EXE + GLOBAL/ + CARS/); "
                    "default: the EA registry keys and Program Files\\EA GAMES")
    ap.add_argument("--no-nfsu2", action="store_true", help="do not look for Need for Speed Underground 2")
    ap.add_argument("--no-nfsu2-tile-prebuild", action="store_true",
                    help="don't prebuild the open-city tiles of Need for Speed Underground 2 in the background (the world then waits for each tile build)")
    ap.add_argument("--nfsu2-converter", help=argparse.SUPPRESS)         # tests: another pack converter than tools/nfsu2_pack.py
    ap.add_argument("--war3-maps", action="append", help="fan-map folder (maps you got yourself, matched by SHA-256: "
                    "key sha-<16 hex>); repeatable")
    ap.add_argument("--war3-converter", default=os.path.join(runtime.tools_dir(), "w3pack.py"))
    ap.add_argument("--relay-url", default="", help="MAP-RELAY: base URL of the map relay (https://...; empty = off): "
                    "share the maps you host and fetch missing ones the host shared")
    ap.add_argument("--map-autodownload", choices=("on", "ask", "off"), default="on",
                    help="with --relay-url: fetch a missing map from the relay automatically (on), after asking in the "
                    "GUI (ask) or never (off)")
    ap.add_argument("--no-status-snapshot", action="store_true", help=argparse.SUPPRESS)      # tests: every status.json request builds live (old behaviour)
    ap.add_argument("--world-list", help="URL of the official world list; re-read when a world outside --world-allow joins")
    ap.add_argument("--http-log", help="append every HTTP request (TSV, incl. User-Agent) to this file")
    plugins.each_game("add_args", ap)
    a = ap.parse_args(argv)
    i18n.set_lang(os.environ.get("GSVR_LANG") or i18n.resolve("auto"))   # status.json hint texts (games.py) in the GUI's language
    a.world_allow = set(a.world_allow.split(",")) if a.world_allow else None
    a.cache_dir = os.path.abspath(a.cache_dir)
    a.rose_dir = os.path.abspath(a.rose_dir) if a.rose_dir else rose.default_dir(a.cache_dir)
    a.ro_dir = os.path.abspath(a.ro_dir) if a.ro_dir else ro.default_dir(a.cache_dir)
    if a.prebuilt_dir and a.game_root:
        ap.error("--prebuilt-dir and --game-root are mutually exclusive")
    if a.prebuilt_mod and not a.prebuilt_dir:
        ap.error("--prebuilt-mod needs --prebuilt-dir")
    if a.prebuilt_mod and not steam.SAFE_NAME.match(a.prebuilt_mod):
        ap.error("bad --prebuilt-mod")
    if a.prebuilt_mod:
        a.prebuilt_mod = a.prebuilt_mod.lower()
    try:
        ports, auto = parse_ports(a.port, a.port_candidates)
    except ValueError:
        ap.error("--port must be 'auto' or a number")
    if any(not 0 < p < 65536 for p in ports):
        ap.error("port out of range")

    a.vrchat_log_auto = not a.vrchat_log_dir
    if a.vrchat_log_auto:
        a.vrchat_log_dir = logwatch.default_log_dir()
    plugins.call("log_dir", a.vrchat_log_dir)           # plug-ins that read the VRChat log (the index scan below may need the folder NOW)
    log(f"GSVR companion {VERSION} (python {sys.version.split()[0]}, {sys.platform}, {runtime.install_kind()})")
    buildprog.TRACKER.set_history_file(os.path.join(a.cache_dir, "build_times.json"))     # status.json "build": eta of the last build
    srv, port = bind_server(ports)           # bind first: a port problem shows up at once, before the Steam scan
    if srv is None:
        for line in port:
            log(line)
        return EXIT_NO_PORT
    if not auto and port not in PORT_CANDIDATES:
        log(f"WARNING: --port {port} is not one of {PORT_CANDIDATES} — the VRChat world will NOT find this companion")

    if a.prebuilt_dir:
        conv = prebuilt.Prebuilt(a.prebuilt_dir)
    else:
        conv = builder.Converter(a.converter, a.pack_cmd, timeout=a.build_timeout)
    log(f"converter: {conv.converter} version={conv.version}")
    log(f"command:   {conv.template}")
    log(f"cache:     {a.cache_dir}")
    log(f"rose dir:  {a.rose_dir}  (packs rose__<name>.rpg1)")
    st = State(a)
    if getattr(a, "import_save", None):
        try:
            log("save import pending: %s" % st.save_inbox.set_from_file(a.import_save))
        except (OSError, ValueError) as e:
            log("--import-save failed: %s" % e)
    rb = st.rosebuild
    log(f"rose conv: {getattr(rb.conv, 'VERSION', None) or 'not bundled (ready packs only)'}")
    if a.rose_install:
        rb.set_install(a.rose_install)
    elif rb.conv is not None and not a.no_rose_find:
        threading.Thread(target=find_rose_install, args=(rb,), daemon=True).start()   # time-boxed search, off the start path
    log(f"ro dir:    {a.ro_dir}  (packs ro__<map>.pack)")
    rob = st.robuild
    log(f"ro conv:   {getattr(rob.conv, 'VERSION', None) or 'not bundled (ready packs only)'}")
    if a.ro_install:
        rob.set_install(a.ro_install)
    elif rob.conv is not None and not a.no_ro_find:
        threading.Thread(target=find_ro_install, args=(rob,), daemon=True).start()
    st.port = port
    st.conv = conv
    st.mconv = (models.PrebuiltModels(a.prebuilt_dir) if a.prebuilt_dir
                else models.ModelBuilder(a.model_converter, a.models_cmd, timeout=a.build_timeout))
    log(f"models:    {st.mconv.converter} version={st.mconv.version}")
    st.ensure_plugin_games()                       # plug-in games found: their converters
    if not a.prebuilt_dir and nfsu2.MOD in st.index:   # NFSU2 found: the vendored converter (tools/nfsu2_pack.py)
        st.nfsmodels = nfsu2.PackBuilder(a.nfsu2_converter, timeout=a.build_timeout)
        ni = st.index[nfsu2.MOD]
        log(f"nfsu2:     {ni['game_root']} packs {st.nfsmodels.version} ({len(ni['cars'])} cars, rooms {', '.join(ni['rooms']) or '-'}, "
            f"tracks {', '.join(ni['tracks']) or '-'})")
        if not getattr(a, "no_prewarm", False) and not getattr(a, "no_nfsu2_tile_prebuild", False):
            st.tileprebuild.start()
            st.models_wake.set()
            log(f"nfsu2:     tile prebuild on: region {st.tileprebuild.region}, up to {st.tileprebuild.max_tiles} tiles nearest the city origin, "
                f"in the background (--no-nfsu2-tile-prebuild turns it off)")
        else:
            st.tileprebuild.enabled = False
    if not a.prebuilt_dir and unitygame.MOD in st.index:   # a Unity game found: the in-process converter (unitygame.py)
        st.umodels = unitygame.CompanionBuilder()
        ui = st.index[unitygame.MOD]
        log(f"unity:     {ui['game_root']} packs {st.umodels.version} ({', '.join(ui['games']) or '-'})")
    st.hconv = (holo.PrebuiltHolo(a.prebuilt_dir) if a.prebuilt_dir
                else holo.HoloBuilder(a.holo_converter, a.holo_cmd, timeout=a.build_timeout))
    log(f"hologram: {st.hconv.converter} version={st.hconv.version}")
    if not a.prebuilt_dir and war3.MOD in st.index and os.path.isfile(a.war3_converter):
        st.w3conv = builder.Converter(a.war3_converter, runtime.script_prefix() + " --map {bsp} --install {game_root} {out}",
                                      timeout=a.build_timeout)
        log(f"war3:      {st.w3conv.converter} version={st.w3conv.version}")
    if not a.prebuilt_dir:                          # packs of older converter versions are dead weight now
        builder.prune_cache(a.cache_dir, [conv.version, st.mconv.version,
                                          st.w3conv.version if st.w3conv else None], log=log,
                           spare=tuple(getattr(g, "spare_prefix", g.MOD + "-") for g in plugins.games()) + (nfsu2.MOD + "-",) + (() if st.w3conv else (war3.MOD + "-",)))
    if not a.prebuilt_dir:                          # every pack kind (gtavc, nfsu2, ut2004, unity ...): keep the newest version + the previous one, delete older (cacheprune.py)
        def _prune_versions():
            try:
                import cacheprune
                cacheprune.prune(a.cache_dir, log=log)
            except Exception as ex:                 # noqa: BLE001 - housekeeping only
                log(f"cache: version prune failed: {ex}")
        threading.Thread(target=_prune_versions, name="cache-prune", daemon=True).start()
    plugins.each_game("setup", st)                  # plug-in games: their pre-builders exist before the prewarm list is made
    if not a.prebuilt_dir and st.nfsmodels is not None:      # nfsu2-preload: car + tune pack of the 29 garage cars in the background (nfsprebuild.py)
        st.nfspre = nfsprebuild.Prebuilder(a.cache_dir, st.nfsu2_ctx, st.nfsu2_pause_reason, log=log,
                                           enabled=not getattr(a, "no_nfsu2_prebuild", False) and not getattr(a, "no_prewarm", False))
        st.nfstracks = nfsprebuild.TrackPrebuilder(a.cache_dir, st.nfsu2_ctx, st.nfsu2_track_pause_reason, log=log,   # nfsu2-tracks
                                                    enabled=not getattr(a, "no_nfsu2_tracks", False) and not getattr(a, "no_prewarm", False))
    stop = threading.Event()
    if not a.prebuilt_dir:                          # comp-scheduler: every converter process of every game goes through one scheduler
        st.load_played()
        buildsched.SCHED.configure(st.sched_env(), log=log)
        threading.Thread(target=buildsched.SCHED.tick_loop, args=(stop,), daemon=True).start()
        log("sched: central build scheduler on (P1 live, P2 next, P3 rest of the game played, P4 other games when idle; 1 converter while VRChat runs, "
            "up to min(cpu-2, free RAM/1.5, 6) when idle, re-checked every 30 s)")
    threading.Thread(target=st.resource_notice_worker, args=(stop,), daemon=True).start()
    threading.Thread(target=st.worker, args=(conv, stop), daemon=True).start()
    if not a.prebuilt_dir and not getattr(a, "no_prewarm", False):
        with st.lock:
            st.prewarm = [m for m in models.PREWARM_MODS + tuple(m for _g, ms in plugins.each_game("prewarm_mods", st) for m in (ms or ())) if m in st.index]
        if st.prewarm:
            log("models: prewarming " + ", ".join(st.prewarm) + " in the background")
    threading.Thread(target=st.models_worker, args=(stop, False), daemon=True).start()
    threading.Thread(target=st.models_bg_worker, args=(stop,), daemon=True).start()   # background prewarm / tile pre-build never block a live models= request
    threading.Thread(target=st.holo_worker, args=(stop,), daemon=True).start()
    if not getattr(a, "no_status_snapshot", False):
        try:
            import cpusample
            cpusample.start_from_env(log)                              # GSVR_CPU_SAMPLE_S=60: where the companion process burns CPU (log lines)
        except Exception:                                              # noqa: BLE001 - diagnostics only
            pass
        st.start_snapshots(stop)                                       # status endpoints answer from a snapshot (constant time under load)
    plugins.each_game("start", st, stop)
    if st.nfspre is not None:
        threading.Thread(target=st.nfspre.run, args=(stop,), daemon=True).start()
    if st.nfstracks is not None:
        threading.Thread(target=st.nfstracks.run, args=(stop,), daemon=True).start()
    threading.Thread(target=st.warm_worker, args=(stop,), daemon=True).start()
    if not a.prebuilt_dir and not getattr(a, "no_prewarm", False) and not getattr(a, "no_preconvert", False):
        threading.Thread(target=st.preconvert_worker, args=(stop,), daemon=True).start()     # pre-convert every pack of the found games (preconvert.py)
    threading.Thread(target=st.log_loop, args=(stop,), daemon=True).start()
    if getattr(a, "osc_listen_log", None):
        st.osc_listen()
    if getattr(a, "wheel_osc", False):
        st.wheel_ctl().set_enabled(True)
    def rose_ro_skip(m):
        """ROSE / RO background top-up: same holds as every other game (pause, other game's world, play) plus the disk guard."""
        return st.hub_pause("rose" if m is st.rosebuild else "ro") \
            or preconvert.hold_reason(cachedir.free_bytes(a.cache_dir)) or None
    threading.Thread(target=autorebuild_loop, args=((st.rosebuild, st.robuild), stop, None, rose_ro_skip), daemon=True).start()
    srv.RequestHandlerClass = make_handler(st)
    log(f"listening on http://127.0.0.1:{port}/  (status.json, index.json, pack/current.bin, pack/next.bin, pack/models.bin, pack/hologram.bin)")
    if sys.platform == "win32":
        import update_processes
        update_exit_event = update_processes.event(runtime.install_root())

        def update_shutdown():
            while not stop.wait(0.3):
                if update_processes.requested(update_exit_event):
                    srv.shutdown()
                    return
        threading.Thread(target=update_shutdown, daemon=True).start()
    instance_guard.active["service"].attach_service(srv.shutdown)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if st.wheel is not None:
            st.wheel.stop()                                            # zero axes before exit
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
