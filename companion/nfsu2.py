"""Need for Speed Underground 2 (BYOG) for the companion: install detection, the "nfsu2" game entry and the GSN1 packs of the NFS world
(GsvrNfsWorld / GsvrNfsPack). Stdlib only. The converter is the vendored nfsu2-decomp tool set in tools/ (tools/sync_nfsu2_converter.sh copies it
verbatim from ~/dev/decomp/nfsu2 = Gitea nfsu2-decomp, same author; tools/nfsu2_SOURCE.txt = source commit + sha256 per file).

Route (the existing model-pack route, nothing new for the world protocol):
  [GSVR-REQ] models=nfsu2.car.<id> req=<n>     -> GET /pack/models.bin = GSN1 car pack: body + glass + 4 hub-local wheels + PHYS (GLOBALB handling
                                                  record: mass, dims, inertia, torque curve, gears, wheel mounts), e.g. models=nfsu2.car.350z
  [GSVR-REQ] models=nfsu2.tune.<id> req=<n>    -> GSN1 kind 4 tune pack (garage options of the car: rims, spoilers, neon; docs/nfsu2_tuning.md), e.g. nfsu2.tune.350z
  [GSVR-REQ] models=nfsu2.room.<room> req=<n>  -> GSN1 room pack (FRONTEND/PLATFORMS/<Room>.BIN: atlas + prelight + turntable), e.g. nfsu2.room.crib01
  [GSVR-REQ] models=nfsu2.sound.<set> req=<n>   -> GSNS sound pack (tools/nfsu2_sound.py: mono float32 clips decoded from SOUND/**.abk; sets skid, nos, turbo,
                                                  shift, crash, env, fx, engine<NN>), e.g. models=nfsu2.sound.engine22
  [GSVR-REQ] models=nfsu2.art.ui req=<n>        -> GSNA menu skin atlas 512x256 (the front-end chyron panel + button glow of GlobalB.lzc; board skins in the garage)
  [GSVR-REQ] models=nfsu2.art.ui2 req=<n>       -> GSNU pack (tools/nfsu2_art.py build_ui2: the 34 front-end frame / icon textures of the garage-type screens + the menu font ConduitMdITC_TT21i atlas
                                                  with glyph metrics + kerning + the per-screen layout JSON, ~1.2 MB; GsvrNfsGlyph renders the board text with it)
  [GSVR-REQ] models=nfsu2.art.title req=<n>     -> GSNA image pack (tools/nfsu2_art.py: the key art "PC_LOAD" of GLOBAL/GlobalB.lzc, RGBA32 + mips; garage poster)
  [GSVR-REQ] models=nfsu2.music.index req=<n>   -> JSON track list of the EA Trax soundtrack (tools/nfsu2_music.py: SDATA/sdat.viv pfdata/MusicSFx.mus, 43 streams)
  [GSVR-REQ] models=nfsu2.music.t<NN> req=<n>   -> GSNM music pack of track NN (interleaved stereo float32, decoded on request ~1 min, cached; docs/nfsu2_music.md)
  [GSVR-REQ] models=nfsu2.track.<r><ev> req=<n> -> GSN1 track pack (TRACKS/STREAML4R<r>.BUN corridor of event <ev> + collision quads + lap path +
                                                  start line), e.g. nfsu2.track.c4301. track_ids() = the routes of the event catalogue
                                                  (nfsu2.events.all), so the track pre-build (nfsprebuild.TrackPrebuilder) can warm them all
  [GSVR-REQ] models=nfsu2.city.<r> req=<n>      -> GSC1 open-city index of region <r> (road graph of all event routes, streaming tiles with box / size /
                                                  neighbours, ambient traffic loop routes), e.g. nfsu2.city.a (docs/nfsu2_city.md)
  [GSVR-REQ] models=nfsu2.tile.<r><n> req=<n>   -> GSN1 track pack of streaming tile <n> of that city plan (shared city coordinate frame), e.g. nfsu2.tile.a17
  [GSVR-REQ] models=nfsu2.career.all req=<n>    -> the career pack (JSON, tools/nfsu2_career.py from GLOBALB: events with prize + route ids, car unlocks, part prices /
                                                  unlock rules, performance packages, stage rules; GsvrNfsCareer, docs/nfsu2_career.md)
  [GSVR-REQ] models=nfsu2.events.all req=<n>    -> the event catalogue (JSON, nfsu2-tracks: every race event of the install with kind, display name, laps,
                                                  route length, start grid / barrier groups, 64-point route outline; GsvrNfsTrackBoard)
TILE PREBUILD: nfsu2.TilePrebuild (companion.py models_worker) converts the first TILE_PREBUILD tiles nearest the city origin in the background at the
lowest priority, so the world's GSB1 tile boxes (several tiles per <= 100 MB download) are cache hits and it only instantiates them; the "tile"
kind has its own size budget, --no-nfsu2-tile-prebuild / --no-prewarm turns it off (docs/nfsu2_city.md).
status.json "ownership": {"nfsu2": true} once an install with SPEED2.EXE + GLOBAL/GLOBALB.BUN + CARS/ was found; /index.json "nfsu2" lists the
cars (lower-case ids of CARS/<NAME>/GEOMETRY.BIN with a physics record), ROOMS and TRACKS the install has.

An install is found, in this order:
  1. explicit roots (--nfsu2-root, also a folder the player chose), source "manual"
  2. the Windows registry keys of the EA installer (HKLM [WOW6432Node\\]EA GAMES\\Need for Speed Underground 2: "Install Dir"), source "registry"
  3. the default folder <Program Files (x86)>\\EA GAMES\\Need for Speed Underground 2 (and Program Files), source "default"
Nothing is copied or executed: the converter reads the files in place (SPEED2.EXE only for the negotiated MPHY numbers, nfsu2pack-16), the packs go to the companion cache.
"""

import cacheguard
from cacheguard import open_cache as open
import array, hashlib, json, os, re, shlex, struct, subprocess, sys, threading, time

import prebuildmemo, buildprog, builder, convequiv, runtime

MOD = "nfsu2"
NAME = "Need for Speed Underground 2"
CONVERTER = "nfsu2_pack.py"
SOURCE_FILE = "nfsu2_SOURCE.txt"
MAX_PACK = 100 * 1024 * 1024
ROOMS = ("crib01", "carlot01", "showroom", "paintshop01", "partsshop01", "perfshop01", "audioshop01", "megaloshop01")
TRACKS = ("c4301", "a4011")               # the first tracks of the world's list; tracks_in() lists every event route of the install (nfsu2-tracks)
REG = (("HKLM", r"SOFTWARE\WOW6432Node\EA GAMES\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\EA GAMES\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\WOW6432Node\Electronic Arts\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\WOW6432Node\EA GAMES\Need for Speed Underground 2", "InstallDir"))
DEFAULT_SUB = os.path.join("EA GAMES", "Need for Speed Underground 2")
SPEC = re.compile(r"^nfsu2\.(car|room|track|sound|tune|tunek|tunep|city|tile|catlas|sector|events|art|music|career|feng)\.([a-z0-9_]{1,16})$")
SOUND_SETS = ("skid", "nos", "turbo", "shift", "crash", "env", "fx")            # + engine<NN> (NN = 00..40: the car's 8 rpm loops + switch sounds)
SOUND_CONVERTER = "nfsu2_sound.py"
PACK_FILE = re.compile(r"^nfsu2-(car|room|track|sound|tune|tunek|tunep|city|tile|events|art|music|career)-([a-z0-9_]{1,16})-[0-9a-f]{16}-(v-[0-9a-f]{12}.*?)(?:-m2?)?\.gsn$")
# prune sees the music .gsm packs too (PACK_FILE is the .gsn catalogue / converter check)
CACHE_FILE = re.compile(r"^nfsu2-(car|room|track|sound|tune|tunek|tunep|city|tile|catlas|sector|events|art|music|career|feng)-([a-z0-9_]{1,16})-[0-9a-f]{16}-(v-[0-9a-f]{12}.*?)(?:-m2?)?(?:-vp1)?(?:-ca[0-9]+)?(?:-wc[0-9]+)?\.(?:gsn|gsm)$")   # -m / -m2 / -vp1: negotiated car variants (same converter version; without them here the prune took a fresh -vp1 pack for an old version and dropped it before the world's download, ClientSim 2026-12-10)
CACHE_FILE_LOOSE = re.compile(r"^nfsu2-(car|room|track|sound|tune|tunek|tunep|city|tile|catlas|sector|events|art|music|career|feng)-([a-z0-9_]{1,16})-.*\.(?:gsn|gsm)$")
BATCH_MAX = 90 * 1024 * 1024               # one GSB1 box (models=a,b,c) stays under VRChat's ~100 MB string download
BATCH_PARTS = 24
BOX_MAGIC = b"GSB1"
FENG_CONVERTER = "nfsu2_ui_pack.py"        # original FEng menus (nfsu2.feng.all, beta.25): FGUI pack of the install's own front-end screens (docs/nfsu2_feng_navigation.md)
FENG_SOURCES = ("nfsu2_feng.py", "nfsu2_feng_nav.py", "nfsu2_ui_pack.py", "nfsu2_feng_manifest.py", "../common/ui/feng_ui.py")   # part of the FGUI cache key (the pack has no converter version of its own)
ART_CONVERTER = "nfsu2_art.py"             # garage art (the title key art): GSNA image pack
CAREER_CONVERTER = "nfsu2_career.py"       # career pack (nfsu2.career.all): compact JSON of the career tables (docs/nfsu2_career.md)
MUSIC_CONVERTER = "nfsu2_music.py"         # EA Trax soundtrack (EALayer3 streams of SDATA/sdat.viv): JSON index + GSNM track packs
# nfsu2-prune: one cache budget per pack kind (GB), LRU only within that kind. A pack of a converter version older than the
# current one is dropped first (it can never become a cache hit again); only then are current-version packs evicted, oldest
# first, until that kind fits its budget. The old single KEEP=100 group mixed 105 track packs + 58 car/tune + rooms + events
# + sound sets (>180 packs), so the track pre-build churned packs forever and could even evict the event catalogue.
KIND_BUDGET_GB = {
    "car": 0.5,        # garage cars are pinned; fallback when the garage pre-build is off (car ~4.6 MB)
    "tunek": 0.6,      # nfsu2.tunek.<car> (tune + body kits, built on request only)
    "tunep": 0.6,      # nfsu2.tunep.<car> (tunek + hoods / lights / widebody, built on request only)
    "tune": 0.8,       # garage tunes are pinned; fallback (tune ~8.5 MB)
    "track": 3.0,      # every route of the event catalogue (105 tracks x ~8 MB = ~0.84 GB) fits, pre-build targets are pinned too
    "tile": 3.0,       # TILE_PREBUILD (128) city tiles; the planned tiles are pinned, too
    "sector": 1.2,     # nfsu2.sector.<r><n>: the whole city as 16 non-overlapping sector packs (~0.4 GB of them is the whole city); full-city preload
    "catlas": 0.25,    # the shared city atlas (one ~80 MB pack per converter version; the current one is pinned by the tile prebuild)
    "music": 0.4,      # ~8 GSNM tracks at ~38 MB; the music index is always pinned
}
DEFAULT_BUDGET_GB = 0.1
# Kinds/ids that are tiny metadata or the garage/world UI and must never disappear because of a size budget: rooms, the
# event catalogue (the world reports missing career files without it), art + font/ui packs, sound sets, career tables,
# the open-city index and the music index. Their old converter versions are kept as well (an update never leaves the
# world without career data before the next build).
ALWAYS_PINNED_KINDS = frozenset(("room", "events", "art", "sound", "career", "city", "feng"))   # feng: the menu pack (one ~2.3 MB file, 30 s to build)
ALWAYS_PINNED_IDS = frozenset((("music", "index"),))


def kind_budget_bytes(kind):
    """cache budget of one pack kind in bytes (KIND_BUDGET_GB; DEFAULT_BUDGET_GB for a kind without an entry)."""
    return int(KIND_BUDGET_GB.get(kind, DEFAULT_BUDGET_GB) * 1024 ** 3)


def cache_file_parts(filename):
    """'nfsu2-<kind>-<ident>-<hash>-<version>.gsn|gsm' -> (kind, ident, version); None for anything else. The loose fallback keeps a
    synthetic / hand-made cache file (tests, old tooling) in its kind's budget as a current-version pack (version "")."""
    m = CACHE_FILE.match(filename)
    if m:
        return m.group(1), m.group(2), m.group(3)
    m = CACHE_FILE_LOOSE.match(filename)
    if m:
        return m.group(1), m.group(2), ""
    return None


def _drop_pack(cache_dir, filename, log=print):
    try:
        os.remove(os.path.join(cache_dir, filename))
    except OSError:
        return False
    log(f"nfsu2: dropped old pack {filename}")
    return True


# nfsu2-preload: the cars of the world's car lot (GsvrNfsCarLot.Rows; test_nfsu2_prebuild checks the list against the world source). The background pre-build
# (nfsprebuild.py) builds car + tune pack of each of them (29 x 4.6 + 29 x 8.5 MB = ~380 MB) and PackBuilder.pinned keeps them out of the prune.
GARAGE_CARS = ("3000gt", "eclipse", "lancerevo8", "240sx", "350z", "sentra", "skyline", "g35", "celica", "corolla", "supra", "is300", "civic", "rsx", "miata",
               "rx7", "rx8", "imprezawrx", "tiburon", "focus", "mustanggt", "navigator", "escalade", "gto", "hummer", "a3", "tt", "golf", "peugot")


def _reg_read(hive, key, value):
    if sys.platform != "win32":
        return None
    try:
        import winreg
        h = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        with winreg.OpenKey(h, key) as k:
            v = winreg.QueryValueEx(k, value)[0]
        return v if isinstance(v, str) else None
    except (OSError, ImportError):
        return None


reg_read = _reg_read          # tests replace this
DEFAULT_ROOTS = None          # tests: a list of default folders instead of the Program Files ones


_LS = {}                                            # folder -> (mtime_ns, {lower name: name}); a changed folder (mtime) is listed again
_LS_LOCK = threading.Lock()


def _names_ci(folder):
    """{lower-case name: real name} of a folder, memoised on its mtime: input_files() resolved ~70 path parts per pack key with a full os.listdir
    each (the routes / tracks folders hold hundreds of entries) - a cache-hit tile cost 0.5 s of CPU and 128 of them kept the companion busy"""
    mt = os.stat(folder).st_mtime_ns
    with _LS_LOCK:
        hit = _LS.get(folder)
    if hit is not None and hit[0] == mt:
        return hit[1]
    names = {}
    for e in os.listdir(folder):
        names.setdefault(e.lower(), e)                   # the first entry of a case clash wins, as the old linear search did
    with _LS_LOCK:
        if len(_LS) > 512:
            _LS.clear()
        _LS[folder] = (mt, names)
    return names


def ci_path(root, *names):
    """case-insensitive path below root (None when a part is missing): installs copied off Windows keep their case, the GSVR cache may sit on
    a case-sensitive file system."""
    cur = root
    for n in names:
        try:
            hit = _names_ci(cur).get(n.lower())
        except (OSError, TypeError):
            return None
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur


def is_install(root):
    return bool(root) and os.path.isdir(root) and bool(ci_path(root, "SPEED2.EXE")) and bool(ci_path(root, "GLOBAL", "GLOBALB.BUN")) \
        and bool(ci_path(root, "CARS"))


def default_roots():
    if DEFAULT_ROOTS is not None:
        return list(DEFAULT_ROOTS)
    if sys.platform != "win32":
        return []
    out = []
    for env, dflt in (("ProgramFiles(x86)", r"C:\Program Files (x86)"), ("ProgramFiles", r"C:\Program Files")):
        out.append(os.path.join(os.environ.get(env, dflt), DEFAULT_SUB))
    return out


def find_installs(manual=()):
    """-> [{root, source}] every distinct install, manual roots first."""
    found, seen = [], set()

    def add(root, source):
        if not root:
            return
        root = os.path.normpath(root.strip().strip('"'))
        k = os.path.normcase(os.path.realpath(root))
        if k in seen or not is_install(root):
            return
        seen.add(k)
        found.append({"root": root, "source": source})

    for r in manual or ():
        add(r, "manual")
    for hive, key, val in REG:
        add(reg_read(hive, key, val), "registry")
    for r in default_roots():
        add(r, "default")
    return found


def ownership(manual=None):
    """-> {"nfsu2": {...}} in the shape of the other games' ownership entries (+ "installs")."""
    ent = {"appid": 0, "name": NAME, "allowed": False, "source": "manual-override" if manual else "install", "game_root": None,
           "reason": "no Need for Speed Underground 2 install found (EA registry key, Program Files\\EA GAMES or --nfsu2-root)", "installs": []}
    try:
        found = find_installs(manual or ())
    except Exception as e:                       # noqa: BLE001 - a broken folder must not stop the other games
        found = []
        ent["reason"] = f"install search failed: {str(e)[:120]}"
    if found:
        f = found[0]
        ent.update(allowed=True, game_root=f["root"], installs=found, source="manual-override" if f["source"] == "manual" else f["source"],
                   reason=f"{f['source']} install")
    return {MOD: ent}


def cars_in(root):
    """lower-case ids of CARS/<NAME>/ folders that hold a GEOMETRY.BIN (the converter still needs the GLOBALB physics record)."""
    cd = ci_path(root, "CARS")
    out = []
    try:
        names = sorted(os.listdir(cd))
    except (OSError, TypeError):
        return out
    for n in names:
        if re.match(r"^[A-Za-z0-9_]{1,16}$", n) and ci_path(cd, n, "GEOMETRY.BIN"):
            out.append(n.lower())
    return out


def car_classes(root):
    return _load_tool('carparts.py', 'carparts').classify(root)


_CLASS_CACHE = {}                                           # game_root -> classified rows (legacy index fallback, one conversion per install)


def entry_car_classes(entry):
    """car_classes of an index entry; a legacy index (before nfsu2-cap-index) is classified once from its game_root so tuning
    capability is still original-data evidence and no tune job is scheduled for a car without tuning parts."""
    classes = (entry or {}).get('car_classes')
    if isinstance(classes, dict):
        return classes
    root = (entry or {}).get('game_root')
    if not root:
        return None
    key = os.path.normcase(os.path.abspath(root))
    if key not in _CLASS_CACHE:
        try:
            _CLASS_CACHE[key] = car_classes(root)
        except Exception:                                  # noqa: BLE001 - an unreadable install keeps the legacy car list usable
            _CLASS_CACHE[key] = None
    return _CLASS_CACHE[key]


def car_jobs(entry):
    """One shared capability plan for queues and progress. Legacy indexes only
    advertise known garage cars; a fresh index supplies original-data evidence.
    """
    classes = entry_car_classes(entry)
    for car in (entry or {}).get('cars') or ():
        row = (classes or {}).get(car)
        if row is None:
            if car in GARAGE_CARS and classes is None:
                yield 'car', car
                yield 'tune', car
            continue
        if row['vehicle_class'] == 'non_vehicle' or row.get('not_buildable'):
            continue
        yield 'car', car
        if row.get('tuning'):
            yield 'tune', car


def rooms_in(root):
    return [r for r in ROOMS if ci_path(root, "FRONTEND", "PLATFORMS", r + ".bin")]


def tracks_in(root):
    """every event route of the install (nfsu2-tracks): <region><event> for each TRACKS/ROUTESL4R<r>/Paths<4 digits>.bin whose STREAML4R<r>.BUN exists;
    TRACKS first (the world's first entries), then by event id."""
    out = []
    td = ci_path(root, "TRACKS")
    try:
        dirs = sorted(os.listdir(td)) if td else []
    except OSError:
        dirs = []
    for d in dirs:
        m = re.match(r"^ROUTESL4R([A-Za-z])$", d, re.I)
        if not m or not ci_path(root, "TRACKS", "STREAML4R%s.BUN" % m.group(1)):
            continue
        try:
            names = os.listdir(os.path.join(td, d))
        except OSError:
            continue
        for f in names:
            fm = re.match(r"^paths(\d{4})\.bin$", f, re.I)
            if fm:
                out.append(m.group(1).lower() + fm.group(1))
    return [t for t in TRACKS if t in out] + sorted((t for t in out if t not in TRACKS), key=lambda t: (t[1:], t[0]))


TRACK_ID = re.compile(r"^[abcdfghr][0-9]{4}$")
CATALOGUE_MAX = 4 * 1024 * 1024


def cached_catalogue(cache_dir, version):
    """track ids of the newest cached event catalogue (nfsu2.events.all) built by this converter version, in catalogue order (the world's
    track board order); None when no catalogue is cached (the pre-build then uses the install's route list)."""
    if not cache_dir or not version:
        return None
    best = None
    try:
        for fn in os.listdir(cache_dir):
            m = PACK_FILE.match(fn)
            if not m or m.group(1) != "events" or m.group(3) != version:
                continue
            p = os.path.join(cache_dir, fn)
            try:
                t = os.path.getmtime(p)
            except OSError:
                continue
            if best is None or t > best[0]:
                best = (t, p)
    except OSError:
        return None
    if best is None:
        return None
    try:
        with open(best[1], "rb") as fh:
            d = json.loads(fh.read(CATALOGUE_MAX).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    out = []
    for e in d.get("events") or ():
        i = str((e or {}).get("id") or "").lower() if isinstance(e, dict) else ""
        if TRACK_ID.match(i) and i not in out:
            out.append(i)
    return out or None


def track_ids(entry, cache_dir=None, version=None):
    """the track / route ids of an index entry in the order the world's track board lists them: the cached event catalogue
    (nfsu2.events.all -> route ids) when there is one, else the index's tracks, else the install's route list (tracks_in)."""
    if cache_dir and version:
        ids = cached_catalogue(cache_dir, version)
        if ids:
            return ids
    if isinstance(entry, dict) and entry.get("tracks"):
        return [t for t in entry["tracks"] if TRACK_ID.match(str(t))]
    return tracks_in((entry or {}).get("game_root") if isinstance(entry, dict) else entry)



def sounds_in(root):
    """sound set ids the install can build: engineNN for every CAR_NN_ENG bank, plus the fixed sets whose folder exists"""
    sd = ci_path(root, "SOUND")
    if not sd:
        return []
    out = []
    ed = ci_path(sd, "ENGINE")
    if ed:
        out += sorted({"engine" + m.group(1) for f in os.listdir(ed) for m in [re.match(r"^CAR_(\d\d)_ENG_MB_EE\.abk$", f, re.I)] if m})
    for sid, fo in (("skid", "SKIDS"), ("nos", "NOS"), ("turbo", "TURBO"), ("shift", "SHIFTING"), ("crash", "IG_GLOBAL"), ("env", "IG_GLOBAL"), ("fx", "IG_GLOBAL")):
        if ci_path(sd, fo):
            out.append(sid)
    return out


def arts_in(root):
    """art ids the install can build (title = the key art in GLOBAL/GlobalB.lzc)"""
    return ["title", "ui", "ui2"] if ci_path(root, "GLOBAL", "GlobalB.lzc") else []


def music_in(root):
    """music ids the install can build: 'index' + one 'tNN' per stream of SDATA/sdat.viv pfdata/MusicSFx.mus (via tools/nfsu2_music.py; [] without it)"""
    try:
        mod = _load_tool(MUSIC_CONVERTER, "nfsu2_music")
        return list(mod.tracks_in(root))
    except Exception:
        return []


def _load_tool(script, name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(runtime.tools_dir(), script))
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


def build_index(own):
    """-> {"nfsu2": {appid, name, game_root, maps: {}, cars, rooms, tracks}} for an allowed install (no map route: the packs go through models=)."""
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    root = e["game_root"]
    return {MOD: {"appid": 0, "name": NAME, "game_root": root, "maps": {}, "cars": cars_in(root), "car_classes": car_classes(root), "rooms": rooms_in(root), "tracks": tracks_in(root), "sounds": sounds_in(root), "art": arts_in(root), "music": music_in(root)}}


# per-request negotiation flags of the models job being built (set by companion.State.models_worker around run_job, one job at a time; nothing else sets them)
class _RequestFlags(threading.local):
    """thread-local: the live models worker sets them around its job; a pre-build / warm thread never sees them (it builds the plain pack)."""
    def __init__(self):
        self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def update(self, other):
        self.d.update(other)

    def clear(self):
        self.d.clear()


REQUEST = _RequestFlags()


def parse_spec(mod):
    """'nfsu2.car.350z' -> ('car', '350z'); anything else -> RuntimeError (the request text is untrusted)."""
    m = SPEC.match((mod or "").lower())
    if not m:
        raise RuntimeError("bad nfsu2 pack spec (nfsu2.car.<id> / nfsu2.tune.<id> / nfsu2.room.<room> / nfsu2.track.<region><event>)")
    kind, ident = m.group(1), m.group(2)
    if kind == "feng" and ident != "all":
        raise RuntimeError("bad FEng pack id")
    if kind == "room" and ident not in ROOMS:
        raise RuntimeError(f"unknown room '{ident}'")
    if kind == "track" and not re.match(r"^[abcdfghr][0-9]{4}$", ident):
        raise RuntimeError(f"bad track '{ident}'")
    if kind == "sound" and ident not in SOUND_SETS and not re.match(r"^engine(?:[0-3][0-9]|40)$", ident):
        raise RuntimeError(f"unknown sound set '{ident}'")
    if kind == "art" and ident not in ("title", "ui", "ui2"):
        raise RuntimeError(f"unknown art '{ident}'")
    if kind == "music" and not re.match(r"^(index|t[0-9]{2})$", ident):
        raise RuntimeError(f"bad music id '{ident}' (index / t00..t99)")
    if kind == "city" and not re.match(r"^[abcdfghr]$", ident):
        raise RuntimeError(f"bad city region '{ident}'")
    if kind == "tile" and not re.match(r"^[abcdfghr][0-9]{1,4}$", ident):
        raise RuntimeError(f"bad city tile '{ident}'")
    if kind == "sector" and not re.match(r"^[abcdfghr][0-9]{1,2}$", ident):
        raise RuntimeError(f"bad city sector '{ident}'")
    if kind == "catlas" and not re.match(r"^[abcdfghr]$", ident):
        raise RuntimeError(f"bad city atlas region '{ident}'")
    if kind == "career" and ident != "all":
        raise RuntimeError(f"bad career pack '{ident}'")
    if kind == "events" and ident != "all":
        raise RuntimeError(f"bad event catalogue '{ident}'")
    return kind, ident


def parse_batch(mod):
    """'nfsu2.car.supra,tune.supra,nfsu2.room.crib01,' -> ['nfsu2.car.supra', 'nfsu2.tune.supra', 'nfsu2.room.crib01'] (items after the first may
    drop the 'nfsu2.' prefix; empty items ignored, so a trailing comma = a one-item box). RuntimeError on a bad item / too many / duplicates."""
    out = []
    for it in (mod or "").lower().split(","):
        it = it.strip()
        if not it:
            continue
        if not it.startswith(MOD + "."):
            it = MOD + "." + it
        parse_spec(it)
        if it in out:
            raise RuntimeError(f"duplicate pack {it} in a batch")
        out.append(it)
    if not out:
        raise RuntimeError("empty batch")
    if len(out) > BATCH_PARTS:
        raise RuntimeError(f"batch too long ({len(out)} > {BATCH_PARTS})")
    return out


def box_head(req, sizes):
    """GSB1 box header: 'GSB1', i32 version 1, i32 count, i32 len(req), req ASCII padded to 4, count x i32 part size; the parts follow in order.
    The req inside lets a world that fetched /pack/models.bin without a status poll reject a stale answer."""
    rb = (req or "").encode("ascii", "replace")[:32]
    rb += b"\0" * (-len(rb) % 4)
    return BOX_MAGIC + struct.pack("<iii", 1, len(sizes), len(rb)) + rb + b"".join(struct.pack("<i", z) for z in sizes)


# ─────────────────────────────── open-city tile prebuild (docs/nfsu2_city.md) ───────────────────────────────
TILE_REGION = "a"          # the world's GsvrNfsCityStream.region default
TILE_PARALLEL_MAX = 6      # tiles built at once by the prebuild (also bounded by the scheduler's free pool slots; a city tile peaks near 0.9 GB)
WALLCLIP_REV = 2            # = tools/nfsu2_pack.py WALLCLIP_REV: the content revision of the deck-clipped walls / sloped synthetic ground (bump it when that logic changes; never the shared converter version)
CATLAS_REV = 1             # = tools/nfsu2_pack.py CITY_ATLAS_REV (the cache key suffix -ca<REV> of the shared city atlas + its tiles; a test keeps them equal)
TILE_PREBUILD = 128        # tiles the companion keeps prebuilt around the city origin (stops there; KIND_BUDGET_GB["tile"] holds them)
SECTOR_PREBUILD = 11       # nfsu2.sector.<r>0..10 queued after the nearest tiles (nfsu2-city-fullload; tools/nfsu2_city.py SECTOR_K grid: 11 cells with road)
TILE_MAX_STREAK = 4        # failed builds in a row stop the prebuild queue


def tile_prebuild_order(data, region, max_tiles=TILE_PREBUILD):
    """GSC1 city index -> the tile specs the companion prebuilds, nearest the city origin (Unity 0,0) first, then lower id.
    The city plan recentres every tile on the road-graph centre (tools/nfsu2_city.py build_plan), so the garage / start of
    the world sits near the origin and the world's LPreloadOrder ring (nearest the spawn first) matches this order. Raises
    RuntimeError on an index that is not GSC1 / has no TILE table."""
    if not data or len(data) < 32 or data[:4] != b"GSC1":
        raise RuntimeError("not a GSC1 city index")
    ver, kind, n, doff = struct.unpack_from("<4i", data, 4)
    if ver != 1 or kind != 10 or not 1 <= n <= 32 or doff != 32:
        raise RuntimeError("bad GSC1 header")
    if doff + 16 * n > len(data):
        raise RuntimeError("GSC1 directory truncated")
    secs = {}
    for i in range(n):
        tag, off, sz, _c = struct.unpack_from("<4s3i", data, 32 + 16 * i)
        if off % 4 or off < 32 + 16 * n or sz < 0 or off + sz > len(data):
            raise RuntimeError(f"GSC1 section {tag!r} out of bounds")
        secs[tag] = (off, sz, _c)
    if b"TILE" not in secs:
        raise RuntimeError("GSC1 index has no TILE table")
    off, sz, cnt = secs[b"TILE"]
    if sz != cnt * 40 or off + cnt * 40 > len(data):
        raise RuntimeError("GSC1 TILE record count does not match its size")
    order = []
    for i in range(cnt):
        t = struct.unpack_from("<ii4f2f2i", data, off + 40 * i)
        tid = t[0]
        x0, y0, x1, y1 = t[2:6]
        cx, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        order.append((cx * cx + cz * cz, tid))
    order.sort(key=lambda e: (e[0], e[1]))
    if max_tiles and max_tiles > 0:
        order = order[:max_tiles]
    return [f"{MOD}.tile.{region}{tid}" for _d, tid in order]


class TilePrebuild:
    """Background prebuild of the open-city tiles (nfsu2.tile.<r><n>): the world then only instantiates a tile pack, no
    8-20 s converter build on the garage / driving request path (docs/nfsu2_city.md).

    Lowest priority: companion.State.models_worker runs one step only while no live models= request and no model prewarm
    waits; a live request therefore waits at most one tile build (the builder subprocess is not killed). The plan starts
    when the companion starts / finds the NFSU2 install: it builds the city index (nfsu2.city.<r>) once, then the tiles
    nearest the city origin first (tile_prebuild_order), up to TILE_PREBUILD. `--no-nfsu2-tile-prebuild` / --no-prewarm
    turns it off; the prebuilt packs are ordinary cache hits for every later request / box.

    Failed specs (prebuildmemo.FailureMemo, persisted in the cache dir per converter version): a tile whose converter
    timed out / failed is not retried in this session - it stays out of the queue and out of every later plan. After
    a converter update (new PackBuilder.version) each spec is retried once. One log line per spec: the old retry loop
    spent the same 600 s timeout on a4023 / a4083 every cycle and starved every other tile."""

    def __init__(self, region=TILE_REGION, max_tiles=TILE_PREBUILD):
        self.region, self.max_tiles = region, max_tiles
        self.queue = []
        self.total = self.done = self.failed = self.skipped = 0
        self.current = None
        self.streak = 0
        self.bad = []                       # tiles that failed (skipped)
        self.sectors_queued = False         # nfsu2-city-fullload: the whole-city sector packs are queued ONCE, after the nearest tiles, when a world negotiated catlas=1
        self.need_plan = False
        self.enabled = False
        self.memo = None
        self.memo_version = None
        self.running = set()                # tiles being built right now (parallel builds, status "running")
        self.catlas = False                 # set when a live request negotiated catlas=1: the prebuild then builds the shared-atlas variant (and the atlas pack first)
        self.atlas_state = None             # None = not tried, True = built / cached, False = failed (tiles then stay plain)
        self._lock = threading.Lock()

    def start(self):
        self.enabled = True
        self.need_plan = True

    def active(self):
        return self.enabled and (self.need_plan or bool(self.queue))

    def _memo(self, cache_dir, builder, log=print):
        """FailureMemo of the builder's converter version (a version change gets a clean view: one retry)."""
        version = getattr(builder, "version", "?") or "?"
        if self.memo is None or self.memo_version != version:
            self.memo = prebuildmemo.memo_for(cache_dir, version, log=log)
            self.memo_version = version
        return self.memo

    def plan(self, data, log=print, memo=None):
        specs = tile_prebuild_order(data, self.region, self.max_tiles)
        self.queue = []
        self.skipped = 0
        for spec in specs:
            if memo is not None and memo.failed(spec):
                self.skipped += 1
            else:
                self.queue.append(spec)
        self.total, self.done, self.failed = len(specs), 0, 0
        self.current, self.streak, self.need_plan = None, 0, False
        extra = f", {self.skipped} skipped (failed earlier with this converter)" if self.skipped else ""
        log(f"nfsu2: tile prebuild queue: {len(self.queue)} tiles (region {self.region}, nearest the city origin first{extra})")

    def pop(self):
        self.current = self.queue.pop(0) if self.queue else None
        return self.current

    def pop_one(self):
        """next queued tile marked as running (several can run at once); `current` stays the first of them for the status line"""
        with self._lock:
            spec = self.queue.pop(0) if self.queue else None
            if spec:
                self.running.add(spec)
                if self.current is None:
                    self.current = spec
            return spec

    def finish(self, ok, log=print, error=None, spec=None):
        with self._lock:
            if spec is None:
                spec, self.current = self.current, None
            self.running.discard(spec)
            if self.current == spec:
                self.current = next(iter(sorted(self.running)), None)
        if not spec:
            return
        if ok:
            with self._lock:
                self.done += 1
                self.streak = 0
            if self.memo is not None:
                self.memo.clear(spec)                   # a live request built it in the meantime
            return
        with self._lock:
            self.failed += 1
            self.bad.append(spec)                   # skipped cleanly: never retried by this plan
            self.streak += 1
            streak = self.streak
        first = self.memo.record(spec, error) if self.memo is not None else True
        if first:                                       # one line per spec, not one per retry cycle
            log(f"nfsu2: tile prebuild {spec} failed: {str(error or 'converter error')[:200]} "
                f"(not retried until the converter changes)")
        if streak >= TILE_MAX_STREAK * 2:        # a broken install / converter: stop this plan, keep the companion alive
            log(f"nfsu2: tile prebuild: {streak} different tiles failed in a row, queue dropped")
            self.queue = []

    def parallel(self):
        """tiles to build at once: the free slots of the shared background pool (Max = cpu - 1 builds, RAM bounded by the scheduler),
        at most TILE_PARALLEL_MAX; 1 without a scheduler / a pool reading (the old one-tile-per-step behaviour)."""
        try:
            import buildsched
            head = buildsched.SCHED.background_headroom()
        except Exception:                                    # noqa: BLE001 - a broken probe = the serial answer
            head = None
        if head is None:
            return 1
        return max(1, min(int(head), TILE_PARALLEL_MAX, len(self.queue)))

    def _build_one(self, spec, state, builder, root, log):
        """one tile on the calling thread; the result is counted + logged here. The scheduler scope is per thread: re-entered by every worker."""
        try:
            import buildsched
            with buildsched.SCHED.scope(buildsched.BG, MOD):
                if self.catlas and self.atlas_state:
                    REQUEST.update({"catlas": True})                 # this prebuild thread only (thread-local): the shared-atlas variant of the tile
                try:
                    r = builder.build(state.args.cache_dir, spec, root, log=log)
                finally:
                    REQUEST.clear()
            self.finish(True, log=log, spec=spec)
            log(f"nfsu2: prebuilt {spec} ({r['size']} bytes, {'cache hit' if r['cached'] else 'built'} in {r['seconds']} s, "
                f"{self.done}/{self.total})")
        except Exception as ex:                              # noqa: BLE001 - a bad tile must not stop the companion
            self.finish(False, log=log, error=ex, spec=spec)

    def step(self, state, builder, log=print):
        """One background step: build the city index and plan once, or build the next tile. -> True when it did work."""
        if not self.enabled:
            return False
        entry = None
        with state.lock:
            entry = state.index.get(MOD)
        if entry is None:
            self.queue = []
            self.need_plan = False
            return False
        memo = self._memo(state.args.cache_dir, builder, log=log)
        if self.need_plan:
            spec = f"{MOD}.city.{self.region}"
            if memo.failed(spec):
                self.need_plan = False
                self.skipped += 1
                log(f"nfsu2: tile prebuild plan skipped ({spec} failed earlier with this converter)")
                return False
            try:
                r = builder.build(state.args.cache_dir, spec, entry["game_root"], log=log)
                with open(r["path"], "rb") as fh:
                    data = fh.read()
                self.plan(data, log=log, memo=memo)
                pin = getattr(builder, "pin", None)
                if callable(pin):
                    pin([parse_spec(s) for s in self.queue])    # nfsu2-prune: the planned tiles are never evicted by a later build of this pass
            except Exception as ex:                          # noqa: BLE001 - missing files / converter error: no prebuild
                self.need_plan = False
                if memo.record(spec, ex):
                    log(f"nfsu2: tile prebuild plan failed: {ex} (not retried until the converter changes)")
            return True
        if self.catlas and self.atlas_state is None:         # the shared city atlas first (one build, ~17 s, ~1.8 GB peak), alone: then the tiles of this variant
            spec = f"{MOD}.catlas.{self.region}"
            try:
                import buildsched
                with buildsched.SCHED.scope(buildsched.BG, MOD):
                    r = builder.build(state.args.cache_dir, spec, entry["game_root"], log=log)
                self.atlas_state = True
                pin = getattr(builder, "pin", None)
                if callable(pin):
                    pin([("catlas", self.region)])
                log(f"nfsu2: prebuilt {spec} ({r['size']} bytes, {'cache hit' if r['cached'] else 'built'} in {r['seconds']} s)")
            except Exception as ex:                          # noqa: BLE001 - no atlas: the tiles stay plain (old format), nothing is lost
                self.atlas_state = False
                log(f"nfsu2: shared city atlas prebuild failed: {str(ex)[:200]} (tiles stay plain)")
            return True
        if self.catlas and self.atlas_state and not self.sectors_queued and not self.queue and not self.running:
            self.sectors_queued = True                       # the 128 nearest tiles are done: now the 11 whole-city sectors (low priority like the tiles; ~1 min of converter time in total)
            sec = [f"{MOD}.sector.{self.region}{i}" for i in range(SECTOR_PREBUILD)]
            with self._lock:
                self.queue += [x for x in sec if not memo.failed(x)]
                self.total += len(sec)
            pin = getattr(builder, "pin", None)
            if callable(pin):
                pin([("sector", f"{self.region}{i}") for i in range(SECTOR_PREBUILD)])
            log(f"nfsu2: tile prebuild: {len(sec)} whole-city sector packs queued after the tiles")
            return True
        n = self.parallel()
        specs = []
        while len(specs) < n:
            spec = self.pop_one()
            if not spec:
                break
            if memo.failed(spec):
                self.skipped += 1                            # a live failure after the plan was made: skip it, next tile
                continue
            specs.append(spec)
        if not specs:
            self.current = None
            return False
        root = entry["game_root"]
        if len(specs) == 1:
            self._build_one(specs[0], state, builder, root, log)
        else:
            ths = [threading.Thread(target=self._build_one, args=(sp, state, builder, root, log), name="nfsu2-tile", daemon=True) for sp in specs]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        return True

    def status(self):
        return {"enabled": self.enabled, "region": self.region, "planned": not self.need_plan and self.total > 0,
                "total": self.total, "done": self.done, "failed": self.failed, "skipped": self.skipped,
                "queued": len(self.queue), "current": self.current or "", "cap": self.max_tiles, "running": len(self.running)}


def input_files(root, kind, ident, mphy=False):
    """files the converter reads for one pack (cache key) -> [(rel, size, mtime)]; RuntimeError when the pack's own file is missing."""
    if kind == "feng":                                   # the front-end files the generated bindings name (FRONTEND/*.bin, LANGUAGES/*)
        mod = _load_tool(FENG_CONVERTER, "nfsu2_ui_pack")
        try:
            _, paths = mod.manifest_inputs(root)
            return [(os.path.relpath(p, root).replace("\\", "/"), os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in paths]
        except (OSError, ValueError, KeyError) as exc:
            raise RuntimeError("FEng menu inputs: " + str(exc)) from exc
    if kind == "sound":                                  # whole SOUND/<folder>s of the set: size + mtime of every .abk in them (cheap, no GLOBALB needed)
        sd = ci_path(root, "SOUND")
        if not sd:
            raise RuntimeError("SOUND/ not in this install")
        out = []
        folders = ("ENGINE",) if ident.startswith("engine") else {"skid": ("SKIDS",), "nos": ("NOS",), "turbo": ("TURBO",), "shift": ("SHIFTING",)}.get(ident, ("IG_GLOBAL",))
        for fo in folders:
            fp = ci_path(sd, fo)
            for f in sorted(os.listdir(fp)) if fp else ():
                if f.lower().endswith(".abk") and (not ident.startswith("engine") or ident[6:] in f):
                    st = os.stat(os.path.join(fp, f))
                    out.append((f"SOUND/{fo}/{f}", st.st_size, st.st_mtime_ns))
        if not out:
            raise RuntimeError(f"no sound files for '{ident}' in this install")
        return out
    if kind in ("art", "music"):                         # one source file: the art lives in GlobalB.lzc, the music in SDATA/sdat.viv (size + mtime = the cache key)
        main = ("GLOBAL", "GlobalB.lzc") if kind == "art" else ("SDATA", "sdat.viv")
        p = ci_path(root, *main)
        if not p:
            raise RuntimeError(f"{'/'.join(main)} not in this install")
        st = os.stat(p)
        return [("/".join(main), st.st_size, st.st_mtime_ns)]
    want = [("GLOBAL", "GLOBALB.BUN")]
    if kind in ("car", "tune", "tunek", "tunep"):
        want += [("CARS", ident, "TEXTURES.BIN"), ("CARS", "TEXTURES.BIN"), ("CARS", "PLATES", "GEOMETRY.BIN")]
    if kind in ("tune", "tunek", "tunep"):
        main = ("CARS", ident, "GEOMETRY.BIN")
        want += [("CARS", "SPOILER", "GEOMETRY.BIN")]
        wd = ci_path(root, "CARS", "WHEELS")
        if wd:
            want += [("CARS", os.path.basename(wd), f) for f in sorted(os.listdir(wd)) if f.upper().startswith("GEOMETRY_") and f.upper().endswith(".BIN")]
    elif kind == "car":
        main = ("CARS", ident, "GEOMETRY.BIN")
        want += [("GLOBAL", "InGameRace.bun"), ("GLOBAL", "InGameCommon.bun"), ("GLOBAL", "HUD_CustomTextures_00.bin")]   # HUD atlas (optional)
        if mphy:
            want += [("SPEED2.EXE",)]                     # nfsu2pack-16: the negotiated MPHY section (race-type handling) is read from the player's own executable
    elif kind == "room":
        main = ("FRONTEND", "PLATFORMS", ident + ".bin")
    elif kind == "career":                                           # career tables: GLOBALB only (names, prices, rules)
        main = ("GLOBAL", "GLOBALB.BUN")
    elif kind == "events":                                           # event catalogue: the catalog + every route / start marker / barrier table
        main = ("GLOBAL", "GLOBALB.BUN")
        td = ci_path(root, "TRACKS")
        for d in sorted(os.listdir(td)) if td else ():
            dp = os.path.join(td, d)
            if re.match(r"^ROUTESL4R[A-Za-z]$", d, re.I) and os.path.isdir(dp):
                want += [("TRACKS", d, f) for f in sorted(os.listdir(dp)) if re.match(r"^(paths\d{4}|trackposmarkersall)\.bin$", f, re.I)]
            elif re.match(r"^L4R[A-Za-z]\.BUN$", d, re.I):
                want.append(("TRACKS", d))
    elif kind in ("city", "tile", "catlas", "sector"):
        main = ("TRACKS", "STREAML4R%s.BUN" % ident[0])
        want += [("TRACKS", "L4R%s.BUN" % ident[0]), ("TRACKS", "LOC4DYNTEX.BIN"), ("GLOBAL", "InGameCommon.bun")]
        rdir = ci_path(root, "TRACKS", "ROUTESL4R%s" % ident[0])              # every event route of the region is an input of the road graph
        if rdir:
            want += [("TRACKS", os.path.basename(rdir), f) for f in sorted(os.listdir(rdir)) if f.lower().startswith("paths") and f.lower().endswith(".bin")]
    else:
        main = ("TRACKS", "STREAML4R%s.BUN" % ident[0])
        want += [("TRACKS", "ROUTESL4R%s" % ident[0], "Paths%s.bin" % ident[1:]), ("TRACKS", "LOC4DYNTEX.BIN"), ("GLOBAL", "InGameCommon.bun"),
                 ("TRACKS", "TRACKMAP%s.BIN" % ident[1:])]                                                                   # minimap (optional)
    if not ci_path(root, *main):
        raise RuntimeError(f"{'/'.join(main)} not in this install")
    out = []
    for parts in [main] + want:
        p = ci_path(root, *parts)
        if p:
            st = os.stat(p)
            out.append((os.path.relpath(p, root).replace("\\", "/"), st.st_size, st.st_mtime_ns))
    return out


def validate_pack(path):
    """independent GSN1 check (header, directory, sections in bounds, required tags, size) -> size."""
    size = cacheguard.size(path)
    if size > MAX_PACK:
        raise RuntimeError(f"pack too large for VRChat ({size} > {MAX_PACK} bytes)")
    with open(path, "rb") as fh:
        b = fh.read(32)
        if b[:1] == b"{" and b[:10] != b'{"gsnm":1,':                                                     # event catalogue / career pack (JSON)
            fh.seek(0)
            raw = fh.read()
            return _validate_career(raw, size) if raw[:12] == b'{"career":1,' else _validate_events(raw, size)
        if b[:4] == b"FGUI":                                                  # FEng menu pack (tools/nfsu2_ui_pack.py)
            fh.close()
            return _validate_tool(path, FENG_CONVERTER, "nfsu2_ui_pack", "LayoutError")
        if b[:4] == b"GSNS":                                                  # sound pack (tools/nfsu2_sound.py): its own header / directory / bounds check
            fh.close()
            return _validate_sound(path)
        if b[:4] in (b"GSNA", b"GSNU"):                                       # art pack (tools/nfsu2_art.py; GSNU = nfsu2.art.ui2: original font + frame kit + layouts)
            fh.close()
            return _validate_tool(path, ART_CONVERTER, "nfsu2_art", "ArtError")
        if b[:4] == b"GSNM" or b[:10] == b'{"gsnm":1,':                      # music pack / index (tools/nfsu2_music.py)
            fh.close()
            return _validate_tool(path, MUSIC_CONVERTER, "nfsu2_music", "MusicError")
        if b[:4] == b"GSC1":
            fh.seek(0)
            return _validate_city(fh.read(), size)
        if len(b) < 32 or b[:4] != b"GSN1":
            raise RuntimeError("not a GSN1 pack")
        ver, kind, n, doff = struct.unpack_from("<4i", b, 4)
        if ver != 1 or kind not in (1, 2, 3, 4) or not 1 <= n <= 64 or doff != 32:
            raise RuntimeError("bad GSN1 header")
        d = fh.read(16 * n)
    if len(d) != 16 * n:
        raise RuntimeError("GSN1 directory truncated")
    tags = set()
    for i in range(n):
        tag, off, sz, _c = struct.unpack_from("<4s3i", d, 16 * i)
        if off % 4 or off < 32 + 16 * n or sz < 0 or off + sz > size:
            raise RuntimeError(f"GSN1 section {tag!r} out of bounds")
        tags.add(tag)
    need = [b"NAME", b"MESH", b"VPOS", b"VUV0", b"VREC", b"VCOL", b"IDX "] + ([b"PHYS"] if kind == 1 else []) + ([b"PATH", b"TRAK"] if kind == 3 else []) + ([b"TUNE", b"TMNT"] if kind == 4 else [])
    miss = [t.decode() for t in need if t not in tags]
    if miss:
        raise RuntimeError(f"GSN1 section(s) missing: {', '.join(miss)}")
    return size


def _validate_events(b, size):
    """the event catalogue (nfsu2_pack.build_events): JSON object with v and an events list of dicts with id / kind / name / ok."""
    import json
    try:
        d = json.loads(b.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise RuntimeError(f"event catalogue is not JSON: {e}")
    if not isinstance(d, dict) or not isinstance(d.get("events"), list) or not d["events"]:
        raise RuntimeError("event catalogue without events")
    for e in d["events"]:
        if not isinstance(e, dict) or not all(k in e for k in ("id", "kind", "name", "ok")):
            raise RuntimeError("event catalogue entry malformed")
    return size


def _validate_career(b, size):
    """the career pack (tools/nfsu2_career.py): JSON object with career = 1, the event table, stage targets, cars, categories and packages in sane shapes."""
    import json
    try:
        d = json.loads(b.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise RuntimeError(f"career pack is not JSON: {e}")
    if not isinstance(d, dict) or d.get("career") != 1:
        raise RuntimeError("not a career pack")
    for k, n in (("ev", 100), ("cats", 50), ("packs", 30), ("tg", 6), ("close", 6), ("shops", 10)):
        if not isinstance(d.get(k), list) or len(d[k]) < n:
            raise RuntimeError(f"career pack: '{k}' missing or too short")
    for e in d["ev"]:
        if not isinstance(e, dict) or not all(k in e for k in ("n", "k", "c", "s", "p", "r")) or not isinstance(e["r"], list):
            raise RuntimeError("career pack: event entry malformed")
    return size


def _validate_sound(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("nfsu2_sound", os.path.join(runtime.tools_dir(), SOUND_CONVERTER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        return cacheguard.validate_reader(mod.validate_header, path)
    except mod.SoundError as e:
        raise RuntimeError(str(e))
def _validate_tool(path, script, name, err):
    mod = _load_tool(script, name)
    try:
        return cacheguard.validate_reader(mod.validate_header, path)
    except getattr(mod, err) as e:
        raise RuntimeError(str(e))


def _validate_city(b, size):
    """independent GSC1 (open-city index) check: header, directory in bounds, required tags, fixed record sizes."""
    ver, kind, n, doff = struct.unpack_from("<4i", b, 4)
    if ver != 1 or kind != 10 or not 1 <= n <= 32 or doff != 32 or doff + 16 * n > len(b):
        raise RuntimeError("bad GSC1 header")
    secs = {}
    for i in range(n):
        tag, off, sz, c = struct.unpack_from("<4s3i", b, 32 + 16 * i)
        if off % 4 or off < 32 + 16 * n or sz < 0 or off + sz > len(b):
            raise RuntimeError(f"GSC1 section {tag!r} out of bounds")
        secs[tag] = (off, sz, c)
    miss = [t.decode() for t in (b"NAME", b"CITY", b"NODE", b"EDGE", b"TILE", b"TNBR", b"TRFC") if t not in secs]
    if miss:
        raise RuntimeError(f"GSC1 section(s) missing: {', '.join(miss)}")
    city = struct.unpack_from("<16f", b, secs[b"CITY"][0])
    if secs[b"NODE"][1] != int(city[9]) * 16 or secs[b"EDGE"][1] != int(city[10]) * 16 or secs[b"TILE"][1] != int(city[8]) * 40:
        raise RuntimeError("GSC1 record counts do not match CITY")
    return size


# The career pack converter files are versioned by their OWN content hash in the career pack key (like the feng files in _build), not by the shared converter
# version: changing career.py / nfsu2_career.py must not move the cache key of any car / track / tile / room pack (Bestandsschutz). source_version() therefore
# hashes the manifest with these two lines pinned to their 0.9.67-beta.26 values.
CAREER_FILES = ("career.py", "nfsu2_career.py")
CAREER_PINNED = {"career.py": "b6f6c2a65498c31425ea648d9ce075494e00b99a0e48ec54b086c003c09705bb",
                 "nfsu2_career.py": "37d632ab2303d01d490f0a9670c0bfc6dccfa63ca278056c78087a5a5c4436d8"}


def _pin_career(raw):
    out = []
    for ln in raw.decode("utf-8", "replace").split("\n"):
        for name, pin in CAREER_PINNED.items():
            if ln.endswith("  " + name):
                ln = pin + "  " + name
        out.append(ln)
    return "\n".join(out).encode("utf-8")


def source_version(tools=None):
    """sha1 over tools/nfsu2_SOURCE.txt (nfsu2-decomp commit + per-file sha256) -> 'n-<12 hex>': only a converter sync rebuilds the packs.
    The frozen build did not bundle the file (constant 'n-unknown' = stale cached packs after a converter update): without it the
    nfsu2_*.py converter files are hashed instead."""
    tools = tools or runtime.tools_dir()
    try:
        with open(os.path.join(tools, SOURCE_FILE), "rb") as fh:
            return "n-" + hashlib.sha1(_pin_career(fh.read())).hexdigest()[:12]
    except OSError:
        pass
    try:
        names = sorted(f for f in os.listdir(tools) if f.startswith("nfsu2_") and f.endswith(".py"))
        if not names:
            return "n-unknown"
        h = hashlib.sha1()
        for f in names:
            with open(os.path.join(tools, f), "rb") as fh:
                h.update(f.encode() + b"\0" + hashlib.sha256(fh.read()).digest())
        return "n-" + h.hexdigest()[:12]
    except OSError:
        return "n-unknown"


def conv_rev(tools=None):
    """comp-conv: the converter's content revision (tools/nfsu2_pack.py VERSION = "nfsu2pack-<n>", 5 in 0.9.67-beta.6; the GSN1 header's PACK_REV is
    the constant 1 = the layout) = what a world can require with "[GSVR-REQ] ... minrev=<n>": 0 = unknown."""
    try:
        with open(os.path.join(tools or runtime.tools_dir(), CONVERTER), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r"VERSION\s*=\s*[\"']nfsu2pack-(\d+)", line)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return 0


class PackBuilder:
    """tools/nfsu2_pack.py build <kind> <id> --game-root <install> --out <tmp> as a subprocess, cached per pack spec + input files + converter source.
    Same build() signature as models.ModelBuilder, so models.run_job drives it."""

    def __init__(self, converter=None, timeout=600, frozen=None, python=None):
        self.converter = os.path.abspath(converter or os.path.join(runtime.tools_dir(), CONVERTER))
        self.python = python or sys.executable
        self.frozen = runtime.FROZEN if frozen is None else frozen
        self.timeout = timeout
        self.template = runtime.script_prefix(self.frozen) + " build {kind} {ident} --game-root {game_root} --out {out}"
        self.raw_version = "v-" + hashlib.sha1((source_version() + "|" + self.template).encode()).hexdigest()[:12]
        self.version = convequiv.canonical(CONVERTER, self.raw_version)      # a byte-identical converter update keeps the packs (convequiv.py)
        self.pinned = frozenset()          # nfsu2-preload: {(kind, ident)} the background pre-builds keep (nfsprebuild.pinned_specs): never pruned, not counted in a budget
        self._pin_lock = threading.Lock()
        self.zfix = builder.zfix_version(os.path.dirname(self.converter))       # z-fighting pass (docs/zfix.md): part of the cache key
        if self.zfix:
            self.version += "-" + self.zfix

    def mod_version(self, mod):
        return self.version

    def argv(self, **kw):
        out = [tok.format(python=self.python, converter=self.converter, **kw) for tok in shlex.split(self.template, posix=True)]
        if out and out[0] == self.python and "-X" not in out[1:3] and not self.frozen:
            out[1:1] = ["-X", "utf8"]
        return out

    def pin(self, specs):
        """Add specs {(kind, ident)} the background pre-builds are targeting: they are exempt from prune for the CURRENT converter
        version. Union (never replace): the garage, track and tile pre-builds run on different threads against this one builder."""
        with self._pin_lock:
            self.pinned = frozenset(self.pinned) | frozenset(specs)

    def prune(self, cache_dir, keep_path, log=print):
        """Drop cache packs by KIND, never across kinds. Per kind:
          1. packs of a converter version other than this builder's are dead weight (the version is part of the cache key): drop
             them first - except ALWAYS_PINNED_KINDS / ALWAYS_PINNED_IDS, which never go;
          2. current-version packs of a pinned spec (self.pinned: garage / track / tile pre-build targets) are exempt;
          3. current-version packs then fall to an LRU size budget (KIND_BUDGET_GB): oldest mtime first until the kind fits.
        keep_path (the pack just built) is never removed. A single group mixing tracks, cars, rooms and events - the old KEEP=100 -
        let the track pre-build evict its own packs and even the event catalogue."""
        try:
            names = os.listdir(cache_dir)
        except OSError:
            return
        keep = os.path.abspath(keep_path) if keep_path else ""
        with self._pin_lock:
            pinned = frozenset(self.pinned)
        groups = {}
        for f in names:
            parsed = cache_file_parts(f)
            if parsed is None:
                continue
            kind, ident, version = parsed
            p = os.path.join(cache_dir, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            groups.setdefault(kind, []).append((st.st_mtime, st.st_size, f, ident, version, p))
        for kind, entries in groups.items():
            if kind in ALWAYS_PINNED_KINDS:
                continue                                   # rooms / events / art / sound / career / city index: never pruned
            current = []
            for ent in entries:
                _mtime, _size, f, ident, version, p = ent
                if (kind, ident) in ALWAYS_PINNED_IDS or os.path.abspath(p) == keep:
                    continue
                if version and version != self.version:     # superseded by the current converter key: drop before any LRU
                    _drop_pack(cache_dir, f, log)
                else:
                    current.append(ent)
            budget = kind_budget_bytes(kind)
            live = [ent for ent in current if (kind, ent[3]) not in pinned]
            used = sum(ent[1] for ent in live)
            if used <= budget:
                continue
            for _mtime, size, f, _ident, _version, _p in sorted(live, key=lambda e: (e[0], e[2])):
                if used <= budget:
                    break
                if _drop_pack(cache_dir, f, log):
                    used -= size

    def is_pinned(self, filename):
        """nfsu2-<kind>-<ident>-<inputhash16>-<version>[-zfix].gsn of a pinned spec and of this converter version"""
        m = CACHE_FILE.match(filename)           # also the negotiated variants (-m / -m2 / -vp1) of a pinned garage car
        return bool(m) and (m.group(1), m.group(2)) in self.pinned and m.group(3) == self.version

    def build_batch(self, cache_dir, mod, game_root, log=print):
        """models=a,b,c: every part built / cached like a single request (the converter ran per part, so a part is reused by later single or
        batch requests); -> dict(parts=[path..], sizes=[..], size=total, cached, seconds). The companion streams head + parts (no box file on disk)."""
        t0 = time.monotonic()
        specs = parse_batch(mod)
        parts, sizes, cached, got = [], [], True, []
        for sp in specs:
            r = self.build(cache_dir, sp, game_root, log=log)
            if parts and sum(sizes) + r["size"] > BATCH_MAX:       # the box is full: the rest is not built now; the box carries fewer packs (head count),
                log(f"nfsu2: box full at {len(parts)} of {len(specs)} packs ({sum(sizes)} bytes): the world asks for the rest again")   # the world requests the missing ones (single / next box)
                break
            parts.append(r["path"]); sizes.append(r["size"]); got.append(sp); cached = cached and r["cached"]
        total = sum(sizes)
        key = MOD + "-box-" + hashlib.sha1("|".join(os.path.basename(x) for x in parts).encode()).hexdigest()[:16]
        return dict(path=None, parts=parts, sizes=sizes, specs=got, size=total, key=key, cached=cached, seconds=round(time.monotonic() - t0, 3))

    def cache_key(self, cache_dir, mod, game_root):
        """(key, final path) of a pack spec for the CURRENT input files + converter version (the same key build() uses); a cheap stat-only
        check, so a background pre-build can skip packs that are already cached without running the converter."""
        kind, ident = parse_spec(mod)
        mphy = kind == "car" and REQUEST.get("mphy", False)      # nfsu2pack-16 negotiation: only a request line with mphy=1 gets the MPHY section; every other request = the old pack, byte for byte
        h = hashlib.sha1()
        for rel, size, mtime in input_files(game_root, kind, ident, mphy or (kind == "car" and REQUEST.get("vphy", False))):
            h.update(f"{rel}\0{size}\0{mtime}\n".encode())
        if kind == "feng":
            for rel in FENG_SOURCES:
                with open(os.path.join(runtime.tools_dir(), rel), "rb") as source:
                    h.update(source.read())
        if kind == "career":                                  # own revision: the two career converter files (see CAREER_PINNED)
            for rel in CAREER_FILES:
                with open(os.path.join(runtime.tools_dir(), rel), "rb") as source:
                    h.update(source.read())
        key = f"{MOD}-{kind}-{ident}-{h.hexdigest()[:16]}-{self.version}" + ("-m2" if mphy == 2 else "-m" if mphy else "") + ("-vp1" if kind == "car" and REQUEST.get("vphy", False) else "") + self.catlas_suffix(kind) + self.wallclip_suffix(kind)
        return key, os.path.join(cache_dir, key + (".gsm" if kind == "music" and ident != "index" else ".gsn"))

    @staticmethod
    def catlas_suffix(kind):
        """shared city atlas (tools/shared_atlas.py): the atlas pack and a tile built with the negotiated token catlas=1 carry the layout revision in the
        cache key; every other pack (and every request without the token) keeps its key byte for byte."""
        return f"-ca{CATLAS_REV}" if kind in ("catlas", "sector") or (kind == "tile" and REQUEST.get("catlas", False)) else ""

    @staticmethod
    def wallclip_suffix(kind):
        """nfsu2-city-fullload content hash of the deck-clipped infinite walls (tools/nfsu2_pack.py WALLCLIP): a city tile built with the negotiated token wc=1 and every
        sector pack carry -wc<REV> in their cache key; every request WITHOUT the token keeps its key (and bytes). No shared converter version bump."""
        return f"-wc{WALLCLIP_REV}" if kind == "sector" or (kind == "tile" and REQUEST.get("wc", False)) else ""

    def cache_path(self, cache_dir, mod, game_root):
        """the cache file build() would serve for this spec (it may not exist yet)"""
        return self.cache_key(cache_dir, mod, game_root)[1]

    FAIL_TTL = 900.0        # a tile whose converter failed is not tried again for this long (the open-city stream and the prebuild asked a bad tile 7 x 20 s in front of live requests)

    @cacheguard.protected_build
    def build(self, cache_dir, mod, game_root, log=print):
        """_build + a negative cache for tiles: the same failing tile (converter exit 1) answers at once for FAIL_TTL seconds instead of another 8-20 s
        subprocess (docs/nfsu2_city.md)."""
        failed = self.__dict__.setdefault("_failed", {})
        is_tile = mod.startswith(MOD + ".tile.") or mod.startswith(MOD + ".sector.")
        fkey = mod + ("|catlas" if is_tile and REQUEST.get("catlas", False) else "") + ("|wc" if is_tile and REQUEST.get("wc", False) else "")      # a failing shared-atlas tile must not hide the plain one (and vice versa)
        if is_tile:
            bad = failed.get(fkey)
            if bad is not None and time.monotonic() - bad[0] < self.FAIL_TTL:
                raise RuntimeError(bad[1])
        try:
            return self._build(cache_dir, mod, game_root, log)
        except RuntimeError as e:
            if is_tile:
                failed[fkey] = (time.monotonic(), str(e))
            raise

    def _build_mphy(self, cache_dir, mod, game_root, ident, log, t0):
        saved = dict(REQUEST.d); REQUEST.clear()
        try:
            base = self.build(cache_dir, mod, game_root, log)
        finally:
            REQUEST.update(saved)
        key, final = self.cache_key(cache_dir, mod, game_root)
        if os.path.isfile(final):
            try:
                size = validate_pack(final)
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log(f"nfsu2: cached mphy pack rejected ({e}), rebuilding")
                os.remove(final)
        tmp = os.path.join(cache_dir, key + ".tmp")
        # Derive in memory: a subprocess cannot consume an encrypted cache path.
        tool = _load_tool(CONVERTER, "nfsu2_pack")
        vals = None
        mphy, vphy = REQUEST.get("mphy", False), bool(REQUEST.get("vphy", False))      # beta.25: vphy=1 = the 26-float vehicle profile (evidenced GLOBALB brakes) in its own VPHY section;
        vtool = _load_tool("nfsu2_vphy.py", "nfsu2_vphy") if vphy else None             # independent of mphy (a later world may ask for both). tools/nfsu2_vphy.py is not part of the vendored converter
        prof = None
        try:
            rec = tool.carparts.phys_record(game_root, ident.upper())
            with open(tool.find_dir(game_root, 'SPEED2.EXE'), 'rb') as fh:
                exe = fh.read()
            if mphy:
                vals = tool.nfsu2_physics.mphy_values(exe, struct.unpack_from('<f', rec, 0x2D0)[0], version=2 if mphy == 2 else 1)
            if vphy:
                prof = vtool.profile_values(rec, exe)
        except (OSError, struct.error, KeyError, ValueError):
            pass
        with open(base["path"], "rb") as fh:
            derived = tool.add_mphy(fh.read(), vals)                                     # vals None (no mphy / unsupported build) = the plain bytes
        if vphy:
            derived = vtool.add_profile(derived, prof)
        with open(tmp, "wb") as fh:
            fh.write(derived)
        size = validate_pack(tmp)
        os.replace(tmp, final)
        self.prune(cache_dir, final, log)
        return dict(path=final, size=size, key=key, cached=False, seconds=round(time.monotonic() - t0, 3))

    def _build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        os.makedirs(cache_dir, exist_ok=True)
        kind, ident = parse_spec(mod)
        mphy = kind == "car" and (REQUEST.get("mphy", False) or REQUEST.get("vphy", False))      # mphy=1 preserves v1; mphy=2 adds Drift curves; vphy=1 adds the brake profile; none = plain pack
        if mphy:                                    # serve-time derivation: the PLAIN pack (cache hit of the background pre-build, else built once) + the MPHY section; no rebuild per request
            return self._build_mphy(cache_dir, mod, game_root, ident, log, t0)
        key, final = self.cache_key(cache_dir, mod, game_root)
        if os.path.isfile(final):
            try:
                size = validate_pack(final)
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log(f"nfsu2: cached pack rejected ({e}), rebuilding")
                os.remove(final)
        skip = final + '.not-applicable'
        if os.path.isfile(skip):
            with open(skip, encoding='utf-8') as fh:
                raise buildprog.NotApplicable(fh.read())
        tmp = os.path.join(cache_dir, key + ".tmp")
        argv = self.argv(kind=kind, ident=ident, game_root=game_root, out=tmp)
        if kind == "tile" and REQUEST.get("catlas", False):
            argv.append("--catlas")                                       # negotiated: geometry only, rectangles into the shared city atlas
        if kind == "tile" and REQUEST.get("wc", False):
            argv.append("--wallclip")                                     # negotiated wc=1: infinite walls clipped to their own deck, sloped synthetic ground
        if kind in ("sound", "art", "music", "career", "feng"):               # tools/nfsu2_<x>.py build <id> (own converter script, same low priority subprocess)
            sc = os.path.join(os.path.dirname(self.converter), {"sound": SOUND_CONVERTER, "art": ART_CONVERTER, "music": MUSIC_CONVERTER, "career": CAREER_CONVERTER, "feng": FENG_CONVERTER}[kind])
            argv = [tok.format(python=self.python, converter=sc, ident=ident, game_root=game_root, out=tmp)
                    for tok in shlex.split(runtime.script_prefix(self.frozen) + " build {ident} --game-root {game_root} --out {out}", posix=True)]
            if argv and argv[0] == self.python and "-X" not in argv[1:3] and not self.frozen:
                argv[1:1] = ["-X", "utf8"]
        log("nfsu2 build: " + " ".join(shlex.quote(a) for a in argv))
        try:
            with buildprog.TRACKER.job("models", MOD, f"{kind} {ident}") as job:
                r = buildprog.run(argv, max(self.timeout, 1800) if kind == "music" else self.timeout, on_line=job.feed, **runtime.low_priority_kwargs(), cwd=cache_dir, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"nfsu2 converter timeout after {self.timeout}s")
        except OSError as e:
            raise RuntimeError(f"nfsu2 converter failed to start: {e}")
        for line in [x for x in (r.stdout + r.stderr).strip().splitlines() if not x.startswith("@")]:
            log("  nfsu2_pack: " + line)
        if r.returncode == 3:
            reason = (r.stderr or r.stdout).strip() or 'not applicable'
            with open(skip, 'w', encoding='utf-8') as fh:
                fh.write(reason)
            if os.path.exists(tmp):
                os.remove(tmp)
            raise buildprog.NotApplicable(reason)
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
            raise RuntimeError(f"nfsu2 converter exit {r.returncode}: {tail[0][:200]}")
        if not os.path.isfile(tmp) or cacheguard.size(tmp) == 0:
            raise RuntimeError("nfsu2 converter produced no output")
        try:
            size = validate_pack(tmp)
        except RuntimeError as e:
            os.remove(tmp)
            raise RuntimeError(f"nfsu2 pack rejected: {e}")
        if self.zfix and os.environ.get("GSVR_ZFIX_NFSU2") == "1":      # 2026-12-02: OFF by default for NFSU2 packs (a zfix pass ate 22 GB on a 277k-triangle track); the cache key keeps the zfix part, so cached packs stay valid
            builder.zfix_postpass(tmp, os.path.dirname(self.converter), self.python, self.frozen, log, self.timeout, validate=validate_pack)
            size = cacheguard.size(tmp)
        os.replace(tmp, final)
        self.prune(cache_dir, final, log)
        return dict(path=final, size=size, key=key, cached=False, seconds=round(time.monotonic() - t0, 3))


def game_entry(own):
    """GAME-FOLDERS row (games.py) for the GUI table: found / root / source."""
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [], "setting": "nfsu2_root", "hint": ""}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "registry": "registry", "default": "install-folder"}.get(e.get("source"), "install-folder")
    else:
        g["hint"] = "Need for Speed Underground 2 (PC) not found: install it or start the companion with --nfsu2-root <folder>"
    return g


# ---------------------------------------------------------------------------------------------------------------- music stream (nfsu2-load)
STREAM_DIR = "nfsu2_stream"          # <cache>/nfsu2_stream/<pack key>.wav : PCM16 WAV of a cached GSNM music pack, served at /stream/nfsu2/music/tNN.wav (world's AVPro player)
STREAM_KEEP = 12                     # WAV files kept (about 40 MB each)
MUSIC_TRACK = re.compile(r"^nfsu2\.music\.t(\d{2})$")


def wav_header(channels, rate, frames):
    """44 byte RIFF/WAVE header of a PCM16 stream with `frames` samples per channel."""
    data = frames * channels * 2
    return (b"RIFF" + struct.pack("<I", 36 + data) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16)
            + b"data" + struct.pack("<I", data))


def music_wav_path(cache_dir, gsm_path):
    return os.path.join(cache_dir, STREAM_DIR, os.path.basename(gsm_path) + ".wav")


def ensure_music_wav(cache_dir, gsm_path, log=print):
    """GSNM music pack (float32 interleaved) -> PCM16 WAV next to the cache (once; a repeat is a stat). Returns the wav path."""
    out = music_wav_path(cache_dir, gsm_path)
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(gsm_path):
        cacheguard.inherit(out, gsm_path)
        return out
    t0 = time.monotonic()
    with open(gsm_path, "rb") as f:
        head = f.read(32)
        if len(head) < 32 or head[:4] != b"GSNM":
            raise ValueError("not a GSNM music pack")
        _m, ver, ch, rate, frames, off, _flags, _crc = struct.unpack("<4sIIIIIII", head)
        if ver != 1 or ch not in (1, 2) or not (8000 <= rate <= 192000) or off != 32:
            raise ValueError("unsupported GSNM header")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = out + ".part"
        with open(tmp, "wb") as o:
            o.write(wav_header(ch, rate, frames))
            left = frames * ch
            while left > 0:
                n = min(left, 1 << 20)
                raw = f.read(n * 4)
                if len(raw) < n * 4:
                    raise ValueError("truncated GSNM pack")
                a = array.array("f")
                a.frombytes(raw)
                if sys.byteorder != "little":
                    a.byteswap()
                if max(a) > 1.0 or min(a) < -1.0:
                    a = array.array("f", [-1.0 if x < -1.0 else 1.0 if x > 1.0 else x for x in a])
                h = array.array("h", [int(x * 32767.0) for x in a])
                if sys.byteorder != "little":
                    h.byteswap()
                o.write(h.tobytes())
                left -= n
    os.replace(tmp, out)
    cacheguard.inherit(out, gsm_path)
    # keep the newest STREAM_KEEP files
    d = os.path.dirname(out)
    try:
        files = sorted((os.path.join(d, x) for x in os.listdir(d) if x.endswith(".wav")), key=os.path.getmtime, reverse=True)
        for old in files[STREAM_KEEP:]:
            os.remove(old)
    except OSError:
        pass
    log(f"nfsu2: music stream wav {os.path.basename(out)} ({cacheguard.size(out)} bytes) in {time.monotonic() - t0:.1f} s")
    return out
