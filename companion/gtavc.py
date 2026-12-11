"""Grand Theft Auto: Vice City game module (BYOG) for the GSVR companion: install detection, the "gtavc" game entry, GSN1 packs (NFSU2 pack formats)
and the radio stream of the GTA VC VRChat world. Stdlib only. The converter is tools/gtavc_pack.py (reads the player's OWN install in place, with the
RenderWare readers of tools/gta_rw); nothing of the game is stored in any repo, the packs live in the companion cache.

Requests (the existing model-pack route, spec = the `models=` value of the world's request line):
  [GSVR-REQ] models=gtavc.city.<r> req=<n>    -> JSON tile index of region <r> (format gtavc-city-tiles: tiles[] with id, bounds [minx, minz, maxx, maxz] in Unity metres,
                                                  neighbours, estimate_bytes, counts; spawn points; same fields as the NFSU2 city index), e.g. gtavc.city.a
  [GSVR-REQ] models=gtavc.tile.<r><n> req=<n> -> GSN1 kind 3 pack of one streaming tile (world roles 3 / 5, ATLS atlas, PATH + TRAK), shared city frame, e.g. gtavc.tile.a17
  [GSVR-REQ] models=gtavc.car.<name> req=<n>  -> GSN1 kind 1 car pack (body / glass / 4 hub-local wheels + PHYS from handling.cfg), e.g. gtavc.car.infernus
  [GSVR-REQ] models=gtavc.wanted.a req=<n> -> JSON wanted, restart, respray and parked-car registrations
  GET /stream/gtavc/radio/<station>[.mp3]     -> audio/mpeg, the station's .adf XOR-decoded on the fly (Range supported), e.g. /stream/gtavc/radio/flash
Coordinates: Unity = (gta x, gta z, gta y) (x east, y up, z north), metres; triangle winding reversed (a reflection), like the NFSU2 packs.

An install is found, in this order: --gtavc-root / gui.json gtavc_root (manual), the Rockstar registry key, Steam (appid 12110), the usual folders
(<Program Files>\\Rockstar Games\\Grand Theft Auto Vice City, D:\\Games\\GTA Vice City, ...). An install = data/gta_vc.dat + models/gta3.img.
"""
import cacheguard
from cacheguard import open_cache as open
import argparse, builtins, hashlib, json, math, os, re, shlex, struct, subprocess, sys, time, uuid

import buildprog, convequiv, runtime

MOD = "gtavc"
NAME = "Grand Theft Auto: Vice City"
CONVERTER = "gtavc_pack.py"
CONVERTER_FILES = ("gtavc_pack.py", "gtavc_loot_pack.py", "gta_scm/format.py", "gta_scm/opcodes.json", "gtavc_world/wanted_profile.json", "gtavc_car.py")
GTA_FILES = ("__init__.py", "binary.py", "col.py", "dff.py", "img.py", "rw.py", "text.py", "txd.py", "vehicle.py", "world_formats.py", "ambient.py", "ifp.py", "ped.py", "weapon.py", "loot.py", "hud.py", "effects.py", "night.py", "radio.py", "ifp_complete.py", "animation.py", "ped_vat.py", "carfx.py", "wanted.py", "scm.py", "opcodes.json")
STEAM_APPID = 12110
SETTING = "gtavc_root"
WORLD_SETTING = "gtavc_world_id"
SETTINGS = {SETTING: "", WORLD_SETTING: ""}
ROOT_SETTING = SETTING
FIRSTRUN = False
NEIGHBOURS = False
SPARE_PREFIX = "gtavc"
HINT = "GTA Vice City not found: install it or start the companion with --gtavc-root <folder> (data/gta_vc.dat + models/gta3.img)"
SPEC_RE = re.compile(r"^gtavc\.(city|city2|night|nighttile|radioinfo|ped2|hud|radar|car2|citylod|water|wanted|sidejobs|weapons|pickups|tile|tile2|tile3|car|radio|paths|paths2|pop|ped)\.([a-z0-9][a-z0-9_\-]{0,31})$")
TILE_RE = re.compile(r"^[a-z][0-9]{1,4}$")
CITY_RE = re.compile(r"^[a-z]$")
MAX_PACK = 100 * 1024 * 1024
COLL_MIN_PERCENT = 1                     # a tile needs >= 1 % collision triangles per render triangle (checked on every pack, built or cached)
WORLD_ID_RE = re.compile(r"^wrld_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# the nine radio stations of the install: adf file stem -> (station id in the URL, display name)
STATIONS = {"wild": ("wildstyle", "Wildstyle"), "flash": ("flash", "Flash FM"), "kchat": ("kchat", "K-Chat"), "fever": ("fever", "Fever 105"),
            "vrock": ("vrock", "V-Rock"), "vcpr": ("vcpr", "VCPR"), "espant": ("espantoso", "Radio Espantoso"), "emotion": ("emotion", "Emotion 98.3"),
            "wave": ("wave", "Wave 103")}
ADF_KEY = 0x22
REQUEST_ROOT = {}                       # world id chosen by --gtavc-world / env GSVR_GTAVC_WORLD (a placeholder world is registered only when one is known)


def _gui_world():
    """gtavc_world_id of gui.json (the companion reads it itself: it must not depend on the GUI passing the option)"""
    try:
        import rosefind
        with builtins.open(rosefind.settings_file(), "r", encoding="utf-8") as fh:
            return str(json.load(fh).get(WORLD_SETTING) or "")
    except Exception:                                    # noqa: BLE001
        return ""


DEFAULT_WORLD = "wrld_64700693-3a93-4964-84c4-4c43b4f29945"      # built-in default (public worlds.txt): the plug-in works without --gtavc-world / gui.json


def _world_ids(extra=None):
    out = []
    for v in [extra, os.environ.get("GSVR_GTAVC_WORLD"), os.environ.get("GSVR_GTAVC_WORLD_ID"), _gui_world(), DEFAULT_WORLD]:
        for w in re.split(r"[,\s]+", v or ""):
            if WORLD_ID_RE.match(w) and w not in out:
                out.append(w)
    return out


_W = _world_ids()
if _W:                                                   # only defined when known: firstrun does getattr(g, "WORLD", (None,))[0], so never None
    WORLD = ("gtavc", _W[0], "GSVR - GTA Vice City (private test)", (MOD,))     # plugins.register_game -> worlds.WORLDS (no UI row)


CAR_ALIASES = {"phoenix": "pheonix", "hotring": "hotring", "sentinel": "sentinel", "hunter": "hunter"}      # the game's own spelling: 'pheonix'


SIDEJOB_IDENTS = ("a", "b")     # a = schema gtavc-side-jobs-1 (unchanged, old worlds), b = gtavc-side-jobs-2 (additive: a world asks for it by name)


def key_kind(kind, ident):
    """the kind whose code closure and install inputs make the cache key. gtavc.sidejobs.b has its own entry ('sidejobs2'): work on the v2 exporter never
    moves the gtavc.sidejobs.a key, and a v1 change never moves the v2 key."""
    return "sidejobs2" if kind == "sidejobs" and ident == "b" else kind


def parse_spec(spec):
    """'gtavc.tile.a17' -> ('tile', 'a17'); anything else (also a malformed id) -> None. The request text is untrusted."""
    m = SPEC_RE.fullmatch((spec or "").lower())
    if not m:
        return None
    kind, ident = m.groups()
    if kind in ("paths", "paths2", "pop", "citylod", "city2", "water", "weapons", "pickups", "hud", "radar", "radioinfo", "night") and ident != "a":
        return None
    if kind == "sidejobs" and ident not in SIDEJOB_IDENTS:
        return None
    if kind in ("tile", "tile2", "tile3", "nighttile") and not TILE_RE.match(ident):
        return None
    if kind == "nighttile" and not re.fullmatch(r"a[0-9]{1,4}", ident):
        return None
    if kind in ("city", "wanted") and not CITY_RE.match(ident):
        return None
    if kind in ("car", "car2", "ped", "ped2") and not re.match(r"^[a-z0-9_\-]{1,24}$", ident):
        return None
    if kind in ("car", "car2"):
        ident = CAR_ALIASES.get(ident, ident)
    if kind == "radio" and ident not in {v[0] for v in STATIONS.values()}:
        return None
    return kind, ident


def owns(spec):
    return (spec or "").lower().split(".", 1)[0] == MOD


# ---------------------------------------------------------------------------------------------------------------- install detection
def is_install(root):
    try:
        return bool(root) and os.path.isfile(_ci(root, "data", "gta_vc.dat")) and os.path.isfile(_ci(root, "models", "gta3.img"))
    except OSError:
        return False


def _ci(root, *parts):
    """path below root with case-insensitive parts (a Mac / Linux copy of the Windows install may differ in case)"""
    p = root
    for part in parts:
        q = os.path.join(p, part)
        if not os.path.exists(q):
            try:
                hit = [n for n in os.listdir(p) if n.lower() == part.lower()]
            except OSError:
                hit = []
            q = os.path.join(p, hit[0]) if hit else q
        p = q
    return p


def _registry_roots():
    out = []
    if sys.platform != "win32":
        return out
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (r"SOFTWARE\WOW6432Node\Rockstar Games\Grand Theft Auto Vice City", r"SOFTWARE\Rockstar Games\Grand Theft Auto Vice City",
                        r"SOFTWARE\WOW6432Node\Rockstar Games\Grand Theft Auto: Vice City", r"SOFTWARE\Rockstar Games\Grand Theft Auto: Vice City"):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        for name in ("InstallFolder", "Install Dir", "InstallPath"):
                            try:
                                out.append(str(winreg.QueryValueEx(k, name)[0]))
                            except OSError:
                                pass
                except OSError:
                    pass
    except Exception:                                    # noqa: BLE001 - a broken registry never stops the scan
        pass
    return out


def find_installs(manual=None, steam_root=None):
    out, seen = [], set()

    def add(p, src):
        if p and os.path.normcase(os.path.abspath(p)) not in seen and is_install(p):
            seen.add(os.path.normcase(os.path.abspath(p))); out.append((os.path.abspath(p), src))
    for m in ([manual] if isinstance(manual, str) else list(manual or [])):
        add(m, "manual")
    for p in _registry_roots():
        add(p, "registry")
    try:
        import steam
        root = steam_root if steam_root is not None else steam.find_steam_root()
        for lib in steam.library_folders(root) if root else []:
            mf = steam.read_manifest(lib, STEAM_APPID)
            if mf and mf["installed"]:
                add(os.path.join(lib, "steamapps", "common", mf["installdir"] or "Grand Theft Auto Vice City"), "steam")
    except Exception:                                    # noqa: BLE001
        pass
    pf = [os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")]
    for base in [b for b in pf if b]:
        add(os.path.join(base, "Rockstar Games", "Grand Theft Auto Vice City"), "install-folder")
    for p in (r"D:\Games\GTA Vice City", r"C:\Games\GTA Vice City", r"E:\Games\GTA Vice City", r"D:\Games\Grand Theft Auto Vice City",
              r"C:\GOG Games\GTA Vice City", r"D:\GTA Vice City", r"C:\GTA Vice City", "/Volumes/Daten/gta_vc/install"):
        add(p, "install-folder")
    return out


def ownership(manual=None, steam_root=None):
    found = find_installs(manual, steam_root)
    ent = {"appid": STEAM_APPID, "name": NAME, "allowed": False, "source": "none", "game_root": None,
           "reason": "no GTA Vice City install found (data/gta_vc.dat + models/gta3.img; --gtavc-root)"}
    if found:
        ent.update(allowed=True, game_root=found[0][0], source="manual-override" if found[0][1] == "manual" else found[0][1], reason="%s install" % found[0][1])
    return {MOD: ent}


# ---------------------------------------------------------------------------------------------------------------- index
def mp3_info(path):
    """(bitrate kbps, sample rate) of the first MPEG audio frame of an XOR-0x22 .adf, or (0, 0)"""
    try:
        with builtins.open(path, "rb") as fh:
            b = bytes(c ^ ADF_KEY for c in fh.read(8192))
    except OSError:
        return 0, 0
    for i in range(len(b) - 4):
        if b[i] == 0xFF and (b[i + 1] & 0xE0) == 0xE0:
            ver, layer, br, sr = (b[i + 1] >> 3) & 3, (b[i + 1] >> 1) & 3, b[i + 2] >> 4, (b[i + 2] >> 2) & 3
            if ver == 1 or layer != 1 or br in (0, 15) or sr == 3:
                continue
            srs = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
            if ver == 3:
                kbps = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320][br]
            else:
                kbps = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160][br]
            return kbps, srs[ver][sr]
    return 0, 0


def radio_files(root):
    """{station id: (adf path, display name)} of the stations the install has"""
    out = {}
    d = _ci(root, "audio")
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        stem, ext = os.path.splitext(n)
        if ext.lower() == ".adf" and stem.lower() in STATIONS:
            sid, title = STATIONS[stem.lower()]
            out[sid] = (os.path.join(d, n), title)
    return out


def radio_rows(root):
    rows = {}
    for sid, (p, title) in sorted(radio_files(root).items()):
        try:
            size = os.stat(p).st_size
        except OSError:
            continue
        kbps, rate = mp3_info(p)
        row = {"title": title, "size": size, "dir": "audio", "url": "/stream/gtavc/radio/" + sid}
        if kbps:
            row.update(bitrate=kbps, rate=rate, seconds=int(size * 8 / (kbps * 1000)))
        rows[sid] = row
    return rows


def cars_in(root):
    """{name: {title, size, dir}} of the vehicle rows (section cars) of data/default.ide + data/vehicles"""
    out = {}
    try:
        with builtins.open(_ci(root, "data", "default.ide"), "r", encoding="latin-1") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return out
    sec = None
    for ln in lines:
        s = ln.split("#", 1)[0].strip()
        if not s:
            continue
        low = s.lower()
        if low in ("cars", "objs", "tobj", "peds", "weap", "hier", "2dfx", "path", "anim"):
            sec = low
            continue
        if low == "end":
            sec = None
            continue
        if sec == "cars":
            f = [x.strip() for x in s.split(",")]
            if len(f) >= 5 and re.match(r"^[A-Za-z0-9_\-]{1,24}$", f[1]):
                out[f[1].lower()] = {"title": f[5] if len(f) > 5 and f[5] else f[1], "size": 0, "dir": "models/gta3.img", "type": f[3] if len(f) > 3 else ""}
    return out


def build_index(own):
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    root = e["game_root"]
    cars = cars_in(root)
    for n, row in cars.items():
        row["size"] = 0
    try:
        img_size = os.stat(_ci(root, "models", "gta3.img")).st_size
    except OSError:
        img_size = 0
    radio = radio_rows(root)
    maps = {"city.a": {"title": "Vice City open-world tile index (gtavc.city.a)", "size": img_size, "dir": "city"}}
    for kind in ("weapons", "pickups"):
        maps[kind + ".a"] = {"title": "Vice City " + kind, "size": 0, "dir": kind}
    for kind in ("paths", "pop"):
        maps[kind + ".a"] = {"title": "Vice City " + kind, "size": 0, "dir": "ambient"}
    maps["night.a"] = {"title": "Vice City night lights and timed meshes", "size": 0, "dir": "night"}
    maps["sidejobs.a"] = {"title": "Vice City side jobs (taxi, vigilante, paramedic, firefighter, rampage, stunts)", "size": 0, "dir": "data"}
    maps["sidejobs.b"] = {"title": "Vice City side job rules v2 (taxi, paramedic, firefighter, vigilante)", "size": 0, "dir": "data"}
    maps["radioinfo.a"] = {"title": "Vice City radio stations and original logos", "size": 0, "dir": "radio"}
    maps["wanted.a"] = {"title": "Vice City wanted and parked-car data", "size": 0, "dir": "data"}
    for kind in ("hud", "radar"):
        maps[kind + ".a"] = {"title": "Vice City " + kind, "size": 0, "dir": kind}
    # Population supplies every peds.ide model; Tommy is the implicit player model.
    try:
        tool_root = runtime.tools_dir()
        if tool_root not in sys.path:
            sys.path.insert(0, tool_root)
        from gta_rw.ambient import population
        from gtavc_pack import Install
        install = Install(root)
        names = {p["model"] for p in population(install)["ped_models"]} | {"player"}
        install.open_img()
        names = {name for name in names if name+".dff" in install.names}
        for name in sorted(names):
            maps["ped2."+name] = {"title": "VC character "+name, "size": 0, "dir": "ped"}
    except (OSError, ValueError):
        pass
    for n, row in sorted(cars.items()):
        maps["car." + n] = {"title": row["title"], "size": 0, "dir": "car"}
        if row.get("type") == "car" and n not in ("rcbaron", "rcraider"):
            maps["car2." + n] = {"title": row["title"] + " (car v2)", "size": 0, "dir": "car"}
    for n, row in sorted(radio.items()):
        maps["radio." + n] = {"title": row["title"], "size": row["size"], "dir": "radio"}
    return {MOD: {"appid": STEAM_APPID, "name": NAME, "game_root": root, "maps": maps, "cars": cars, "radio": radio,
                  "city": {"regions": ["a"], "specs": "gtavc.city.a", "tile_spec": "gtavc.tile.<id>", "size": img_size, "dir": "models"},
                  "converter": CONVERTER}}


def game_entry(own):
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [], "setting": SETTING, "hint": ""}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "steam": "steam-manifest", "registry": "registry"}.get(e.get("source"), "install-folder")
    else:
        g["hint"] = HINT
    return g


# ---------------------------------------------------------------------------------------------------------------- radio stream
def radio_path(root, station):
    """adf path of a station id of the URL, or None"""
    return (radio_files(root).get(station) or (None,))[0]


def xor_block(b):
    """bytes XOR 0x22 (big integer trick: fast without numpy)"""
    n = len(b)
    if not n:
        return b
    return (int.from_bytes(b, "big") ^ int.from_bytes(bytes([ADF_KEY]) * n, "big")).to_bytes(n, "big")


def send_radio(handler, root, station, send_text):
    """GET / HEAD /stream/gtavc/radio/<station>[.mp3]: the .adf decoded on the fly. Range requests (VRChat / AVPro seek) are honoured."""
    p = radio_path(root, station) if root else None
    if not p:
        return send_text(404, "no such station\n")
    try:
        size = os.stat(p).st_size
    except OSError:
        return send_text(404, "station not readable\n")
    a, b, code = 0, size - 1, 200
    rng = handler.headers.get("Range")
    if rng:
        m = re.match(r"^bytes=(\d*)-(\d*)$", rng.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                a = int(m.group(1))
                b = int(m.group(2)) if m.group(2) else size - 1
            else:
                a = max(0, size - int(m.group(2)))
            b = min(b, size - 1)
            if a > b or a >= size:
                handler.send_response(416)
                handler.send_header("Content-Range", "bytes */%d" % size)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            code = 206
    handler.send_response(code)
    handler.send_header("Content-Type", "audio/mpeg")
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(b - a + 1))
    if code == 206:
        handler.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, size))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    if handler.command == "HEAD":
        return
    left = b - a + 1
    with builtins.open(p, "rb") as fh:
        fh.seek(a)
        while left > 0:
            chunk = fh.read(min(65536, left))
            if not chunk:
                break
            handler.wfile.write(xor_block(chunk))
            left -= len(chunk)


# ---------------------------------------------------------------------------------------------------------------- atlas images (VRCImageDownloader)
IMAGE_RE = re.compile(r"^/image/gtavc/(citylod|a[0-9]{1,4})(\.lod|\.s[0-9a-f])?\.png$")


def atlas_png(pack_path, which="ATLB"):
    """GSN1 pack -> PNG bytes of its level-0 atlas (DXT5 ATLB or RGBA32 ATLS / ATLL); None when the pack has no such atlas. Pure python (tools/dxt.py + gta_rw.txd.png)."""
    tools = runtime.tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import dxt
    from gta_rw import txd as rwtxd
    with builtins.open(pack_path, "rb") as fh:
        d = fh.read()
    n = struct.unpack_from("<i", d, 12)[0]
    for i in range(n):
        tag, off, sz, _c = struct.unpack_from("<4s3i", d, 32 + 16 * i)
        if tag.decode("latin-1").strip() == which:
            w, h, _m = struct.unpack_from("<3i", d, off)
            body = d[off + 12:]
            if which in ("ATLB", "ATLL"):
                rgba = bytes(dxt.decode_dxt(body[:w * h], w, h, 5))
            else:
                rgba = bytes(body[:w * h * 4])
            return rwtxd.png(w, h, rgba)
    return None


def image_for(builder, cache_dir, root, path):
    """/image/gtavc/<tile>.png (HD atlas of the tile2 pack), /image/gtavc/<tile>.lod.png (its LOD atlas), /image/gtavc/citylod.png (the city LOD atlas)
    -> (png bytes, None) | (None, reason). Built from the cached pack (never starts a converter) and memoised as a png file next to it."""
    m = IMAGE_RE.match(path)
    if not m or builder is None:
        return None, "bad image path"
    what, sub = m.group(1), m.group(2) or ""
    lod = sub == ".lod"
    spec = "gtavc.citylod.a" if what == "citylod" else ("gtavc.tile3." if sub.startswith(".s") else "gtavc.tile2.") + what
    try:
        key, final = builder.cache_key(cache_dir, spec, root)
    except RuntimeError:
        return None, "bad spec"
    if not os.path.isfile(final):
        return None, "pack not built yet (request %s first)" % spec
    png = os.path.join(cache_dir, key + sub + ".png")
    if os.path.isfile(png):
        with builtins.open(png, "rb") as fh:
            return fh.read(), None
    data = atlas_png(final, "ATLL" if lod else ("ATB" + sub[2:].upper()) if sub.startswith(".s") else "ATLB")
    if data is None:
        return None, "no atlas"
    tmp = png + ".tmp"
    with builtins.open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, png)
    return data, None


# ---------------------------------------------------------------------------------------------------------------- converter version / cache keys
def source_version(tools=None):
    tools = tools or runtime.tools_dir()
    h = hashlib.sha1()
    files = [os.path.join(tools, f) for f in CONVERTER_FILES] + [os.path.join(tools, "gta_rw", f) for f in GTA_FILES]
    for p in files:
        try:
            with open(p, "rb") as fh:
                h.update(os.path.basename(p).encode() + b"\0" + hashlib.sha256(fh.read()).digest())
        except OSError:
            return "g-unknown"
    return "g-" + h.hexdigest()[:12]


KIND_ENTRIES = {            # converter functions that produce a kind (their transitive closure inside tools/gtavc_pack.py is hashed)
    "tile": ("build_tile",), "tile2": ("build_tile",), "tile3": ("build_tile",), "citylod": ("build_citylod",), "city": ("build_city",), "city2": ("build_city2",),
    "water": ("build_water",), "paths2": ("build_paths2",), "car": ("build_car",), "car2": (), "hud": (), "radar": (), "ped2": (), "radioinfo": (), "night": (), "nighttile": (), "sidejobs": ("build_sidejobs",), "weapons": ("build_loot",), "pickups": ("build_loot",),
    "sidejobs2": ("build_sidejobs2",),                    # key_kind(): gtavc.sidejobs.b
    "wanted": (), "paths": (), "pop": (), "ped": (), "radio": ()}
_WORLD_MODS = ("gta_rw/binary.py", "gta_rw/col.py", "gta_rw/dff.py", "gta_rw/img.py", "gta_rw/rw.py", "gta_rw/text.py", "gta_rw/txd.py", "gta_rw/world_formats.py", "dxt.py")
KIND_MODULES = {            # other files that produce it (a change to an unrelated pack kind's modules never touches these)
    "tile": _WORLD_MODS, "tile2": _WORLD_MODS, "tile3": _WORLD_MODS, "citylod": _WORLD_MODS, "city": _WORLD_MODS + ("gta_rw/ambient.py",), "city2": _WORLD_MODS + ("gta_rw/ambient.py",),
    "water": _WORLD_MODS, "car": _WORLD_MODS + ("gta_rw/vehicle.py",),
    "car2": _WORLD_MODS + ("gta_rw/vehicle.py", "gta_rw/carfx.py", "gtavc_car.py"),
    "ped2": ("gta_rw/ped.py", "gta_rw/ped_vat.py", "gta_rw/animation.py", "gta_rw/ifp_complete.py", "gta_rw/ifp.py", "gta_rw/ambient.py", "gta_rw/dff.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "gta_rw/text.py", "dxt.py"),
    "night": _WORLD_MODS + ("gta_rw/effects.py", "gta_rw/night.py"), "nighttile": _WORLD_MODS + ("gta_rw/effects.py", "gta_rw/night.py"),
    "radioinfo": ("gta_rw/radio.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "gta_rw/text.py"),
    "hud": ("gta_rw/hud.py", "gta_rw/text.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "dxt.py"), "radar": ("gta_rw/hud.py", "gta_rw/text.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "dxt.py"),
    "paths2": ("gta_rw/ambient.py", "gta_rw/binary.py", "gta_rw/text.py", "gta_rw/world_formats.py"),
    "paths": ("gta_rw/ambient.py", "gta_rw/binary.py", "gta_rw/text.py", "gta_rw/world_formats.py"), "pop": ("gta_rw/ambient.py", "gta_rw/binary.py", "gta_rw/text.py", "gta_rw/world_formats.py"),
    "ped": ("gta_rw/ambient.py", "gta_rw/ifp.py", "gta_rw/ped.py", "gta_rw/dff.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "gta_rw/text.py"),
    "weapons": ("gtavc_loot_pack.py", "gta_rw/weapon.py", "gta_rw/loot.py", "gta_rw/dff.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "gta_rw/text.py", "gta_scm/format.py", "gta_scm/opcodes.json", "dxt.py"),
    "pickups": ("gtavc_loot_pack.py", "gta_rw/weapon.py", "gta_rw/loot.py", "gta_rw/dff.py", "gta_rw/txd.py", "gta_rw/rw.py", "gta_rw/binary.py", "gta_rw/text.py", "gta_scm/format.py", "gta_scm/opcodes.json", "dxt.py"),
    "wanted": ("gta_rw/wanted.py", "gta_rw/scm.py", "gta_rw/opcodes.json", "gta_rw/text.py", "gtavc_world/wanted_profile.json"),
    "sidejobs": ("gta_rw/side_jobs.py", "gta_rw/text.py", "gta_scm/format.py", "gta_scm/opcodes.json"),
    "sidejobs2": ("gta_rw/side_jobs_v2.py", "gta_rw/side_jobs.py", "gta_rw/world_formats.py", "gta_rw/text.py", "gta_rw/binary.py", "gta_scm/format.py", "gta_scm/opcodes.json"),
    "radio": ()}


def _closure_source(src, entries):
    """source text of the top-level definitions of `src` that `entries` (function names) reach through names they use (functions, classes, constants)"""
    import ast
    tree = ast.parse(src)
    top = {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            top.setdefault(n.name, []).append(n)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        top.setdefault(x.id, []).append(n)
    done, todo = set(), list(entries)
    while todo:
        name = todo.pop()
        if name in done or name not in top:
            continue
        done.add(name)
        for node in top[name]:
            for x in ast.walk(node):
                if isinstance(x, ast.Name) and x.id in top and x.id not in done:
                    todo.append(x.id)
    return "\n".join(sorted(ast.get_source_segment(src, node) or "" for name in done for node in top[name]))


def kind_version(kind, tools):
    """'k-<12 hex>' hashing ONLY the code that produces `kind`: the closure of its builder functions in tools/gtavc_pack.py + its reader modules. Adding weapons / wanted /
    side-job code does not change the keys of tiles, cars or the city (and the other way round)."""
    h = hashlib.sha1()
    try:
        with builtins.open(os.path.join(tools, CONVERTER), "r", encoding="utf-8") as fh:
            h.update(_closure_source(fh.read(), KIND_ENTRIES.get(kind, ())).encode("utf-8"))
        for rel in KIND_MODULES.get(kind, ()):
            try:
                with builtins.open(os.path.join(tools, *rel.split("/")), "rb") as fh:
                    h.update(rel.encode() + b"\0" + hashlib.sha256(fh.read()).digest())
            except OSError:
                h.update(rel.encode() + b"\0missing")
    except (OSError, SyntaxError):
        return "k-unknown"
    return "k-" + h.hexdigest()[:12]


def conv_rev(tools=None):
    try:
        with open(os.path.join(tools or runtime.tools_dir(), CONVERTER), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r"VERSION\s*=\s*[\"']gtavcpack-(\d+)", line)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return 0


_INPUT_MEMO = {}
INPUT_TTL = 120.0


def invalidate_inputs():
    _INPUT_MEMO.clear()


def input_files(root, kind):
    """memoised INPUT_TTL s per (root, kind): the world kinds stat a few hundred install files and cache_key() runs several times per pack of every box
    (that walk was the 'read/validate 13-15 s' of an 8-tile box on the PC). The install does not change while the companion runs (a restart or
    invalidate_inputs() re-reads it)."""
    k = (root, kind)
    hit = _INPUT_MEMO.get(k)
    now = time.monotonic()
    if hit and now - hit[0] < INPUT_TTL:
        return hit[1]
    rows = _input_files(root, kind)
    _INPUT_MEMO[k] = (now, rows)
    return rows


def _input_files(root, kind):
    """(rel, size, mtime_ns) of the install files a pack depends on"""
    rels = [("data", "gta_vc.dat"), ("data", "default.dat"), ("data", "default.ide"), ("models", "gta3.img"), ("models", "gta3.dir")]
    if kind == "radioinfo":
        # Missing inputs are represented by their absence; adding/removing a
        # station or artwork therefore invalidates this key too.
        rels = [("audio", stem + ".adf") for stem in STATIONS]
        rels += [("models", name) for name in ("fronten2.txd", "frontend.txd", "fronten1.txd", "hud.txd")]
    if kind in ("car", "car2"):
        rels += [("data", "handling.cfg"), ("data", "carcols.dat"),
                 ("models", "generic", "wheels.dff"), ("models", "generic", "wheels.txd")]
    if kind == "car2":
        rels += [("audio", "sfx.SDT"), ("audio", "sfx.RAW"), ("data", "gsvr_car_audio.json")]
        # Car/wheel dictionaries can override IMG textures as loose files.
        for base, dirs, files in os.walk(_ci(root, "models")):
            dirs.sort()
            for name in sorted(files):
                if name.lower().endswith(".txd"):
                    rels.append(tuple(os.path.relpath(os.path.join(base, name), root).split(os.sep)))
    if kind in ("weapons", "pickups"):
        rels += [("data", "weapon.dat"), ("data", "main.scm")]
        for folder in ("data", "models"):
            for base, _dirs, names in os.walk(_ci(root, folder)):
                for name in sorted(names):
                    if name.lower().endswith((".ide", ".txd", ".dff")):
                        rels.append(tuple(os.path.relpath(os.path.join(base, name), root).split(os.sep)))
    if kind in ("city", "city2", "water", "tile", "tile2", "tile3", "citylod", "night", "nighttile"):
        rels.append(("data", "main.scm"))
        for directory in ("data", "models"):
            for base, dirs, files in os.walk(_ci(root, directory)):
                dirs.sort()
                for name in sorted(files):
                    if name.lower().endswith((".dat", ".ide", ".ipl", ".col", ".txd")):
                        rels.append(tuple(os.path.relpath(os.path.join(base, name), root).split(os.sep)))
    if kind in ("paths", "paths2", "pop", "ped", "ped2"):
        for directory in ("data", "anim"):
            for base, dirs, files in os.walk(_ci(root, directory)):
                dirs.sort()
                for name in sorted(files):
                    if name.lower().endswith((".dat", ".ide", ".ipl", ".zon", ".ifp")):
                        rels.append(tuple(os.path.relpath(os.path.join(base, name), root).split(os.sep)))
    if kind == "wanted":
        rels += [("data", "main.scm"), ("data", "vehicles.ide")]
    if kind == "sidejobs":
        rels += [("data", "main.scm"), ("TEXT", "american.gxt")]
    if kind == "sidejobs2":
        rels += [("data", "main.scm"), ("TEXT", "american.gxt"), ("data", "navig.zon")]
    if kind in ("hud", "radar"):
        rels += [("models", "fonts.txd"), ("models", "hud.txd"), ("TEXT", "american.gxt"), ("data", "main.scm"), ("data", "map.zon"), ("data", "navig.zon")]
    out = []
    for rel in rels:
        p = _ci(root, *rel)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append(("/".join(rel), st.st_size, st.st_mtime_ns))
    return out


def batch_result_id(spec):
    """the id the converter prints per item (@done / @fail): kind.ident. Kinds that share the ident 'a' must not satisfy or poison each other."""
    kind, ident = parse_spec(spec) or ("", "")
    return "%s.%s" % (kind, ident)


class PackBuilder:
    """tools/gtavc_pack.py build <kind> <id> --game-root <install> --out <tmp> as a subprocess; same build() signature as nfsu2.PackBuilder / ut2004.PackBuilder"""

    def __init__(self, converter=None, timeout=1800, frozen=None, python=None):
        self.converter = os.path.abspath(converter or os.path.join(runtime.tools_dir(), CONVERTER))
        self.python = python or sys.executable
        self.frozen = runtime.FROZEN if frozen is None else frozen
        self.timeout = timeout
        self.template = runtime.script_prefix(self.frozen) + " build {kind} {ident} --game-root {game_root} --out {out}"
        self.raw_version = "v-" + hashlib.sha1((source_version(os.path.dirname(self.converter)) + "|" + self.template).encode()).hexdigest()[:12]
        self.version = convequiv.canonical(CONVERTER, self.raw_version)      # a byte-identical converter update keeps the packs (convequiv.py)
        self._kv = {}
        self.workers_fn = lambda live=False: 1            # companion: 3 while the GTA world is the current world (ensure())
        import threading
        self._live_lock = threading.Lock()
        self._live_n = 0                       # live requests (models= of the world) being built now: the background pre-build yields at once
        self.live_specs = set()                # ... and skips the packs they contain
        self.done = {}                         # kind -> set of tile ids built / cached (status.json gtavc_cached*: in memory, no directory walk on the request path)
        self._done_ver = 0

    def kind_version(self, kind):
        v = self._kv.get(kind)
        if v is None:
            v = self._kv[kind] = convequiv.canonical(CONVERTER, kind_version(kind, os.path.dirname(self.converter)))
        return v

    def mod_version(self, mod):
        return self.version

    def argv(self, **kw):
        out = [tok.format(python=self.python, converter=self.converter, **kw) for tok in shlex.split(self.template, posix=True)]
        if out and out[0] == self.python and "-X" not in out[1:3] and not self.frozen:
            out[1:1] = ["-X", "utf8"]
        return out

    def cache_key(self, cache_dir, mod, game_root):
        sp = parse_spec(mod)
        if sp is None:
            raise RuntimeError("bad gtavc pack spec (gtavc.city.<r> / gtavc.tile.<r><n> / gtavc.car.<name> / gtavc.wanted.<r>)")
        kind, ident = sp
        h = hashlib.sha1()
        kk = key_kind(kind, ident)
        for rel, size, mtime in input_files(game_root, kk):
            h.update(("%s\0%d\0%d\n" % (rel, size, mtime)).encode())
        ext = "json" if kind in ("city", "city2", "wanted", "sidejobs", "paths", "pop", "ped", "ped2", "radioinfo", "night", "nighttile") else "gsn"
        key = "%s-%s-%s-%s-%s" % (MOD, kind, ident, h.hexdigest()[:16], self.kind_version(kk))
        return key, os.path.join(cache_dir, key + "." + ext)

    def cache_path(self, cache_dir, mod, game_root):
        return self.cache_key(cache_dir, mod, game_root)[1]

    def note_done(self, spec):
        sp = parse_spec(spec)
        if sp and sp[0] in ("tile", "tile2", "tile3"):
            s = self.done.setdefault(sp[0], set())
            if sp[1] not in s:
                s.add(sp[1])
                self._done_ver += 1

    def rescan(self, cache_dir, game_root):
        """ONE directory listing (a background thread at start): the tiles of the current converter version + input hash already in the cache"""
        for kind in ("tile", "tile2", "tile3"):
            try:
                key = self.cache_key(cache_dir, "gtavc.%s.a0" % kind, game_root)[0]
                tail = key[len("gtavc-%s-a0-" % kind):]
                rx = re.compile(r"^gtavc-%s-(a[0-9]{1,4})-" % kind + re.escape(tail) + r"\.gsn$")
                ids = {m.group(1) for m in (rx.match(f) for f in os.listdir(cache_dir)) if m}
            except (OSError, RuntimeError):
                continue
            self.done.setdefault(kind, set()).update(ids)
        self._done_ver += 1

    def is_cached(self, cache_dir, mod, game_root):
        try:
            return os.path.isfile(self.cache_key(cache_dir, mod, game_root)[1])
        except RuntimeError:
            return False

    def build_many(self, cache_dir, specs, game_root, log=print, workers=None, bg=False):
        """see _build_many; nothing missing = no install fingerprint walk, no process"""
        if all(self.hit(cache_dir, sp, game_root) is not None for sp in specs if (parse_spec(sp) or ("",))[0] in ("tile", "tile2", "tile3", "citylod", "car", "car2", "hud", "radar", "city", "city2", "water", "wanted", "sidejobs", "weapons", "pickups", "paths", "paths2", "pop", "ped", "ped2", "radioinfo", "night", "nighttile")):
            return {sp: None for sp in specs}
        return self._build_many(cache_dir, specs, game_root, log, workers, bg)

    @cacheguard.protected_build
    def _build_many(self, cache_dir, specs, game_root, log=print, workers=None, bg=False):
        """build the missing packs of `specs` with `workers` converter processes (tools/gtavc_pack.py batch: ONE process reads the IMG / IDE / IPL
        indexes once and builds its whole share, no per-pack spawn). -> {spec: error or None}; cached packs are not touched."""
        import threading, tempfile
        workers = max(1, int(workers or self.workers_fn(live=not bg)))
        todo = []
        for sp in specs:
            kind, ident = parse_spec(sp) or (None, None)
            if kind in ("tile", "tile2", "tile3", "citylod", "car", "car2", "hud", "radar", "city", "city2", "water", "wanted", "sidejobs", "weapons", "pickups", "paths", "paths2", "pop", "ped", "ped2", "radioinfo", "night", "nighttile") and self.hit(cache_dir, sp, game_root) is None:
                todo.append(sp)
        res = {sp: None for sp in specs}
        if not todo:
            return res
        os.makedirs(cache_dir, exist_ok=True)
        groups = [todo[i::workers] for i in range(min(workers, len(todo)))]
        t0 = time.monotonic()
        lists, outs = [], {}
        for gi, g in enumerate(groups):
            lines = []
            for sp in g:
                kind, ident = parse_spec(sp)
                key, final = self.cache_key(cache_dir, sp, game_root)
                tmp = os.path.join(cache_dir, key + ".tmp")
                outs[sp] = (tmp, final)
                lines.append("%s\t%s\t%s" % (kind, ident, tmp))
            lp = os.path.join(cache_dir, "gtavc-batch-%d-%s-%d.txt" % (os.getpid(), uuid.uuid4().hex[:8], gi))
            with builtins.open(lp, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            lists.append(lp)
        errors = {}

        done_ids = {}

        def run_proc(gi, first):
            """one converter process of a group: our own Popen (NOT a scheduler job: a live box never waits for a converter slot of another game's build).
            Background groups run at IDLE priority and are terminated within ~0.15 s of a live request (finished packs are kept); live groups run below normal."""
            argv = self.batch_argv(game_root, lists[gi])
            got = done_ids.setdefault(gi, set())
            try:
                p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", cwd=cache_dir, stdin=subprocess.DEVNULL,
                                     **(idle_priority_kwargs() if bg else runtime.low_priority_kwargs()))
            except OSError as e:
                for sp in groups[gi]:
                    errors[sp] = "gtavc batch converter: %s" % e
                return
            job = None
            if not bg:
                try:
                    import buildsched
                    buildsched.SCHED.note_external_start("models", MOD + ".")
                except Exception:                      # noqa: BLE001
                    pass
            if first and not bg:
                try:
                    job = buildprog.TRACKER.job("models", MOD, "batch.%d" % len(groups[gi]))
                    job.__enter__()
                except Exception:                      # noqa: BLE001
                    job = None

            tail = []

            def pump():
                for ln in p.stdout:
                    if not ln.startswith("@"):
                        tail.append(ln.rstrip()[:200])
                        del tail[:-6]
                    if job is not None:
                        try:
                            job.feed(ln)
                        except Exception:              # noqa: BLE001
                            pass
                    if ln.startswith("@done "):
                        got.add(ln.split()[1])
                    elif ln.startswith("@fail "):
                        ident, _, msg = ln[6:].rstrip().partition(" ")
                        for sp in groups[gi]:
                            if batch_result_id(sp) == ident:
                                errors[sp] = msg[:200]
            rt = threading.Thread(target=pump, daemon=True)
            rt.start()
            t_end = time.monotonic() + self.timeout
            preempted = False
            while p.poll() is None:
                if bg and self._live_n > 0:
                    preempted = True
                    p.terminate()
                    break
                if time.monotonic() > t_end:
                    p.kill()
                    for sp in groups[gi]:
                        errors.setdefault(sp, "gtavc converter timeout")
                    break
                time.sleep(0.05 if bg else 0.2)
            try:
                p.wait(10)
            except Exception:                          # noqa: BLE001
                p.kill()
            rt.join(2)
            if job is not None:
                try:
                    job.__exit__(None, None, None)
                except Exception:                      # noqa: BLE001
                    pass
            for sp in groups[gi]:
                if sp not in errors and batch_result_id(sp) not in got:
                    errors[sp] = "preempted" if preempted else "gtavc batch converter exit %s%s" % (p.returncode, (": " + tail[-1]) if tail else "")

        run_group = run_proc

        threads = [threading.Thread(target=run_group, args=(gi, gi == 0), daemon=True) for gi in range(len(groups))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for lp in lists:
            try:
                os.remove(lp)
            except OSError:
                pass
        for sp in todo:
            tmp, final = outs[sp]
            if sp in errors:
                res[sp] = errors[sp]
            else:
                try:
                    validate_pack(tmp, sp)
                    check_name(tmp, "gtavc.%s.%s" % parse_spec(sp))
                    os.replace(tmp, final)
                    self.mark_ok(final)
                    self.note_done(sp)
                except (RuntimeError, OSError) as e:
                    res[sp] = "pack rejected: %s" % e
            if res[sp] and os.path.isfile(tmp):
                os.remove(tmp)
        log("gtavc batch: %d packs, %d worker(s), %.1f s, %d failed" % (len(todo), len(groups), time.monotonic() - t0, sum(1 for v in res.values() if v)))
        return res

    def batch_argv(self, game_root, listfile):
        argv = [tok.format(python=self.python, converter=self.converter, kind="batch", ident="x", game_root=game_root, out="x") for tok in shlex.split(self.template, posix=True)]
        i = argv.index("build")
        argv[i:] = ["batch", "--game-root", game_root, "--list", listfile]
        if argv and argv[0] == self.python and "-X" not in argv[1:3] and not self.frozen:
            argv[1:1] = ["-X", "utf8"]
        return argv

    class _Live:
        def __init__(self, b, specs):
            self.b, self.specs = b, set(specs)

        def __enter__(self):
            with self.b._live_lock:
                self.b._live_n += 1
                self.b.live_specs |= self.specs
            return self

        def __exit__(self, *a):
            with self.b._live_lock:
                self.b._live_n -= 1
                self.b.live_specs -= self.specs
            return False

    def live_scope(self, specs):
        return PackBuilder._Live(self, specs)

    def build_batch(self, cache_dir, mod, game_root, log=print):
        items = parse_batch_lenient(mod)
        specs = list(dict.fromkeys(sp for sp, _t, _e in items if sp))
        if not specs:
            raise RuntimeError("no valid gtavc pack in the batch: " + ", ".join(t for _s, t, _e in items)[:120])
        with self.live_scope(specs):
            return self._build_batch(cache_dir, items, specs, game_root, log)

    def _build_batch(self, cache_dir, items, specs, game_root, log=print):
        """models=a,b,c: every part built / cached like a single request; -> dict(parts, sizes, specs, size, cached, seconds, errors) (GSB1 head by nfsu2.box_head).
        A bad or failing item keeps its position as an EMPTY part (size 0) and is listed in `errors`; the other packs are served."""
        t0 = time.monotonic()
        errs = self.build_many(cache_dir, specs, game_root, log=log)           # one process per worker builds all missing parts (no per-tile spawn)
        t_conv = time.monotonic() - t0
        parts, sizes, cached, got, errors = [], [], True, [], []
        empty = os.path.join(cache_dir, "gtavc-empty.part")
        for sp, text, perr in items:
            e = perr or (errs.get(sp) if sp else None)
            r = None
            if not e:
                try:
                    r = self.build(cache_dir, sp, game_root, log=log)
                except Exception as ex:                    # noqa: BLE001 - one broken pack must not fail the box
                    e = str(ex)[:160]
            if r is not None and parts and sum(sizes) + r["size"] > BATCH_MAX:
                log("gtavc: box full at %d of %d packs (%d bytes): the world asks for the rest again" % (len(parts), len(items), sum(sizes)))
                break
            if r is None:
                if not os.path.isfile(empty):
                    with builtins.open(empty, "wb"):
                        pass
                parts.append(empty); sizes.append(0); got.append(sp or text)
                errors.append("%s: %s" % (sp or text, e))
                log("gtavc box: %s -> empty part (%s)" % (sp or text, e))
                continue
            parts.append(r["path"]); sizes.append(r["size"]); got.append(sp); cached = cached and r["cached"]
        key = MOD + "-box-" + hashlib.sha1("|".join(os.path.basename(x) for x in parts).encode()).hexdigest()[:16]
        log("gtavc box timing: %d packs, convert %.1f s, read/validate %.1f s, %d bytes, %d error(s)" % (len(parts), t_conv, time.monotonic() - t0 - t_conv, sum(sizes), len(errors)))
        return dict(path=None, parts=parts, sizes=sizes, specs=got, size=sum(sizes), key=key, cached=cached, seconds=round(time.monotonic() - t0, 3), errors=errors)

    @staticmethod
    def _ok_path(final):
        return final + ".ok"

    def _read_ok(self, final, st):
        try:
            with builtins.open(self._ok_path(final), "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if d.get("size") == st.st_size and d.get("mtime_ns") == st.st_mtime_ns:
                return d
        except (OSError, ValueError):
            pass
        return None

    def mark_ok(self, final, sha=True):
        """sidecar `<pack>.ok` {size, mtime_ns, sha1} written after a pack passed validate_pack: later hits only compare size + mtime (no re-validation, no re-read)"""
        try:
            st = os.stat(final)
            d = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "v": 1}
            if sha:
                h = hashlib.sha1()
                with builtins.open(final, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                d["sha1"] = h.hexdigest()
            tmp = self._ok_path(final) + ".tmp"
            with builtins.open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(tmp, self._ok_path(final))
        except OSError:
            pass

    def hit(self, cache_dir, mod, game_root, log=print):
        """a cached, valid pack -> result dict, else None. No install fingerprint walk (cacheguard.fingerprint walks the whole install: ~0.4 s on Mac,
        10 s for a 24-part box on the PC) - a cache hit serves directly, no scheduler slot, no converter."""
        t0 = time.monotonic()
        try:
            key, final = self.cache_key(cache_dir, mod, game_root)
        except RuntimeError:
            return None
        try:
            st = os.stat(final)
        except OSError:
            return None
        if self._read_ok(final, st) is not None:         # validated once after the build: a cheap size + mtime check serves it (no header parse)
            self.note_done(mod)
            return dict(path=final, size=st.st_size, key=key, cached=True, parts=[], seconds=round(time.monotonic() - t0, 3))
        try:
            size = validate_pack(final, mod)
            parsed = parse_spec(mod)
            check_name(final, "gtavc.%s.%s" % parsed)           # a pack at the wrong key / spelling is never served
        except (RuntimeError, OSError):
            return None
        self.mark_ok(final, sha=False)
        self.note_done(mod)
        return dict(path=final, size=size, key=key, cached=True, parts=[], seconds=round(time.monotonic() - t0, 3))

    def build(self, cache_dir, mod, game_root, log=print):
        r = self.hit(cache_dir, mod, game_root, log)
        if r is not None:
            return r
        with self.live_scope([mod]):
            return self._build(cache_dir, mod, game_root, log)

    @cacheguard.protected_build
    def _build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        os.makedirs(cache_dir, exist_ok=True)
        sp = parse_spec(mod)
        if sp is None:
            raise RuntimeError("bad gtavc pack spec (gtavc.city.<r> / gtavc.tile.<r><n> / gtavc.car.<name> / gtavc.wanted.<r>)")
        kind, ident = sp
        if kind == "radio":
            raise RuntimeError("gtavc radio is a stream (/stream/gtavc/radio/<station>), not a pack")
        key, final = self.cache_key(cache_dir, mod, game_root)
        if os.path.isfile(final):
            try:
                size = validate_pack(final, mod)
                check_name(final, "gtavc.%s.%s" % (kind, ident))
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, parts=[], seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log("gtavc: cached pack rejected (%s), rebuilding" % e)
                os.remove(final)
        tmp = os.path.join(cache_dir, key + ".tmp")
        argv = self.argv(kind=kind, ident=ident, game_root=game_root, out=tmp)
        log("gtavc build: " + " ".join(shlex.quote(a) for a in argv))
        try:
            with buildprog.TRACKER.job("models", MOD, kind + "." + ident) as job:
                r = buildprog.run(argv, self.timeout, on_line=job.feed, **runtime.low_priority_kwargs(), cwd=cache_dir, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise RuntimeError("gtavc converter timeout after %ds" % self.timeout)
        except OSError as e:
            raise RuntimeError("gtavc converter failed to start: %s" % e)
        for line in [x for x in (r.stdout + r.stderr).strip().splitlines() if not x.startswith("@")][-3:]:
            log("  gtavc_pack: " + line[:300])
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
            raise RuntimeError("gtavc converter exit %d: %s" % (r.returncode, tail[0][:200]))
        if not os.path.isfile(tmp) or cacheguard.size(tmp) == 0:
            raise RuntimeError("gtavc converter produced no output")
        try:
            size = validate_pack(tmp, "gtavc.%s.%s" % (kind, ident))
            check_name(tmp, "gtavc.%s.%s" % (kind, ident))
        except RuntimeError as e:
            os.remove(tmp)
            raise RuntimeError("gtavc pack rejected: %s" % e)
        os.replace(tmp, final)
        self.mark_ok(final)
        self.note_done(mod)
        _prune(cache_dir, final, kind, ident, log)
        return dict(path=final, size=size, key=key, cached=False, parts=[], seconds=round(time.monotonic() - t0, 3))


BATCH_MAX = 90 * 1024 * 1024          # one GSB1 box (models=a,b,c) stays under VRChat's ~100 MB string download
BATCH_PARTS = 24


def parse_batch(mod):
    """'gtavc.tile.a1,tile.a2,gtavc.car.infernus,' -> full specs (items after the first may drop the 'gtavc.' prefix; empty items ignored)"""
    out = []
    for it in (mod or "").lower().split(","):
        it = it.strip()
        if not it:
            continue
        if not it.startswith(MOD + "."):
            it = MOD + "." + it
        if parse_spec(it) is None:
            raise RuntimeError("bad gtavc pack spec in a batch: " + it[:40])
        it = "gtavc.%s.%s" % parse_spec(it)
        if it in out:
            raise RuntimeError("duplicate pack %s in a batch" % it)
        out.append(it)
    if not out:
        raise RuntimeError("empty batch")
    if len(out) > BATCH_PARTS:
        raise RuntimeError("batch too long (%d > %d)" % (len(out), BATCH_PARTS))
    return out


def parse_batch_lenient(mod):
    """box items in request order -> [(spec or None, original text, error or None)]. A bad item (unknown kind, malformed id) does NOT fail the box: it
    keeps its position as an empty part and is reported in status.json models.box_errors (universal rule: serve the valid packs)."""
    out = []
    for raw in (mod or "").lower().split(","):
        it = raw.strip()
        if not it:
            continue
        full = it if it.startswith(MOD + ".") else MOD + "." + it
        if parse_spec(full) is None:
            out.append((None, it[:40], "bad gtavc pack spec"))
        else:
            out.append(("gtavc.%s.%s" % parse_spec(full), it[:40], None))
    if not out:
        raise RuntimeError("empty batch")
    if len(out) > BATCH_PARTS:
        raise RuntimeError("batch too long (%d > %d)" % (len(out), BATCH_PARTS))
    return out


def _prune(cache_dir, keep, kind, ident, log, keep_n=2):
    prefix = "%s-%s-%s-" % (MOD, kind, ident)
    try:
        names = [f for f in os.listdir(cache_dir) if f.startswith(prefix) and f.endswith((".gsn", ".json"))]
    except OSError:
        return
    ent = sorted(((os.stat(os.path.join(cache_dir, f)).st_mtime, f) for f in names), reverse=True)
    for _m, f in ent[keep_n:]:
        p = os.path.join(cache_dir, f)
        if os.path.abspath(p) != os.path.abspath(keep):
            try:
                os.remove(p)
            except OSError:
                pass


def pack_name_spec(path):
    """first line of the NAME section of a GSN1 pack (= the spec it was requested as), or None for a pack without NAME / not GSN1"""
    with open(path, "rb") as fh:
        head = fh.read(32)
        if head[:4] != b"GSN1":
            return None
        n = struct.unpack_from("<i", head, 12)[0]
        dd = fh.read(16 * n)
        for i in range(n):
            tag, off, sz, _c = struct.unpack_from("<4s3i", dd, 16 * i)
            if tag == b"NAME":
                fh.seek(off)
                return fh.read(min(sz, 200)).decode("utf-8", "replace").split("\n", 1)[0]
    return None


def check_name(path, spec):
    """universal rule: the first line of a pack's NAME is EXACTLY the request spec (the world compares it; a literal backslash-n or another spelling is a converter bug)"""
    with builtins.open(path, "rb") as fh:
        if fh.read(1) == b"{":
            fh.seek(0)
            doc = json.load(fh)
            if doc.get("format") in ("gtavc-night", "gtavc-nighttile") and doc.get("spec") != spec:
                raise RuntimeError("night pack spec differs from request")
    got = pack_name_spec(path)
    if got is not None and got != spec:
        raise RuntimeError("pack NAME %r does not equal the request spec %r" % (got, spec))


def validate_pack(path, expected_spec=None):
    """independent check -> size: GSN1, JSON city index or wanted registrations"""
    size = cacheguard.size(path)
    if size > MAX_PACK:
        raise RuntimeError("pack too large for VRChat (%d > %d bytes)" % (size, MAX_PACK))
    with open(path, "rb") as fh:
        head = fh.read(32)
        if expected_spec and expected_spec.lower().startswith("gtavc.ped2.") and head[:1] != b"{":
            raise RuntimeError("pedestrian request requires a VAT JSON pack")
        if head[:1] == b"{":
            fh.seek(0)
            try:
                d = json.loads(fh.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as e:
                raise RuntimeError("city index is not JSON: %s" % e)
            if isinstance(d, dict) and d.get("format") in ("gtavc-night", "gtavc-nighttile"):
                # Same validator as the converter; tools is already used by the pack readers.
                tool_dir = runtime.tools_dir()
                if tool_dir not in sys.path:
                    sys.path.insert(0, tool_dir)
                from gta_rw.night import validate
                try:
                    validate(d)
                except (ValueError, TypeError, KeyError) as exc:
                    raise RuntimeError(str(exc)) from exc
                return size
            if isinstance(d, dict) and d.get("format") == "gtavc-radio":
                tools = runtime.tools_dir()
                if tools not in sys.path:
                    sys.path.insert(0, tools)
                from gta_rw.radio import validate
                validate(d)
                return size
            if expected_spec and expected_spec.lower().startswith("gtavc.ped2."):
                if not isinstance(d, dict) or d.get("spec") != expected_spec.lower() or d.get("format") != "gtavc-ped-vat":
                    raise RuntimeError("pedestrian pack does not match request")
            if isinstance(d, dict) and d.get("format") == "gtavc-ped-vat":
                tool_root = runtime.tools_dir()
                if tool_root not in sys.path:
                    sys.path.insert(0, tool_root)
                from gta_rw.ped_vat import validate
                try:
                    validate(d)
                except (ValueError, TypeError, KeyError, OverflowError) as e:
                    raise RuntimeError(str(e)) from e
                return size
            if isinstance(d, dict) and d.get("format") in ("gtavc-paths", "gtavc-pop", "gtavc-ped"):
                if d.get("version") != 1:
                    raise RuntimeError("unknown ambient pack version")
                required = {"gtavc-paths": ("nodes", "links"), "gtavc-pop": ("zones", "ped_groups"), "gtavc-ped": ("clips", "triangles", "uv", "materials")}[d["format"]]
                if any(not isinstance(d.get(k), list) or not d[k] for k in required):
                    raise RuntimeError("incomplete ambient pack")
                return size
            if isinstance(d, dict) and d.get("format") == "gtavc-city2":
                n = d.get("n")
                if not isinstance(n, int) or n <= 0 or len(d.get("ids", ())) != n or len(d.get("b", ())) != 4 * n or len(d.get("nbo", ())) != n + 1 or len(d.get("est", ())) != n:
                    raise RuntimeError("city2 index arrays inconsistent")
                return size
            if expected_spec and expected_spec.lower().startswith("gtavc.sidejobs."):
                want = "gtavc-side-jobs-2" if expected_spec.lower() == "gtavc.sidejobs.b" else "gtavc-side-jobs-1"
                if not isinstance(d, dict) or d.get("schema") != want:
                    raise RuntimeError("side-jobs pack schema does not match the request (%s)" % want)
            if isinstance(d, dict) and d.get("schema") == "gtavc-side-jobs-2":
                t, pm, ff = d.get("taxi"), d.get("paramedic"), d.get("firefighter")
                if (not isinstance(t, dict) or len(t.get("destinationExclusions") or ()) != 30 or not t.get("factorsWest") or not t.get("factorsEast")
                        or not isinstance(pm, dict) or len(pm.get("hospitals") or ()) != 4
                        or not isinstance(ff, dict) or not ff.get("carModels") or not isinstance(d.get("pending"), list)
                        or ("vigilante" not in d["pending"] and not isinstance(d.get("vigilante"), dict))):
                    raise RuntimeError("incomplete side-jobs v2 data")
                return size
            if isinstance(d, dict) and d.get("schema") == "gtavc-side-jobs-1":
                if not isinstance(d.get("jobs"), dict) or len(d["jobs"]) != 6 or not isinstance(d.get("runtime"), list) or not d.get("stunts") or not d.get("rampages"):
                    raise RuntimeError("incomplete side-jobs data")
                return size
            if isinstance(d, dict) and d.get("format") == "gtavc-wanted":
                arrays = ("hospitals", "police_stations", "sprays", "car_generators", "generator_switches", "skipped")
                if (d.get("version") != 1 or d.get("frame") != "unity-xzy-metres"
                        or not all(isinstance(d.get(k), list) for k in arrays)
                        or not isinstance(d.get("rules"), dict)):
                    raise RuntimeError("invalid wanted data contract")
                return size
            if not isinstance(d, dict) or d.get("format") != "gtavc-city-tiles" or not isinstance(d.get("tiles"), list) or not d["tiles"]:
                raise RuntimeError("city index without tiles")
            return size
        if len(head) < 32 or head[:4] != b"GSN1":
            raise RuntimeError("not a GSN1 pack")
        ver, kind, n, doff = struct.unpack_from("<4i", head, 4)
        if ver != 1 or kind not in (1, 2, 3, 4, 7, 8, 9, 10) or not 1 <= n <= 64 or doff != 32:
            raise RuntimeError("bad GSN1 header")
        d = fh.read(16 * n)
    if len(d) != 16 * n:
        raise RuntimeError("GSN1 directory truncated")
    if kind in (9, 10):
        tool_dir = runtime.tools_dir()
        if tool_dir not in sys.path:
            sys.path.insert(0, tool_dir)
        from gta_rw import hud
        try:
            with open(path, "rb") as source:
                hud.validate(source.read())
        except (ValueError, TypeError, KeyError, IndexError, UnicodeError, struct.error) as e:
            raise RuntimeError("invalid HUD/radar pack: %s" % e) from e
        return size
    tags = set()
    sections = {}
    for i in range(n):
        tag, off, sz, _c = struct.unpack_from("<4s3i", d, 16 * i)
        if off % 4 or off < 32 + 16 * n or sz < 0 or off + sz > size:
            raise RuntimeError("GSN1 section %r out of bounds" % (tag,))
        if tag in tags:
            raise RuntimeError("duplicate GSN1 section")
        tags.add(tag)
        sections[tag] = (off, sz, _c)
    if kind == 7:                                         # gtavc.paths2.a: binary road graph (section sizes must match the counts in GTPH)
        with open(path, "rb") as fh3:
            fh3.seek(32)
            dd3 = fh3.read(16 * n)
            sec = {}
            for i in range(n):
                tg, off, sz, cnt = struct.unpack_from("<4s3i", dd3, 16 * i)
                sec[tg] = (off, sz, cnt)
            for tg in (b"NAME", b"GTPH", b"NODP", b"NODA", b"LNKS", b"LNKA"):
                if tg not in sec:
                    raise RuntimeError("paths2 section %s missing" % tg.decode())
            nn, nl = sec[b"NODP"][2], sec[b"LNKS"][2]
            need_sz = {b"NODP": 6 * nn, b"NODA": 8 * nn, b"LNKS": 4 * nl, b"LNKA": 4 * nl}
            if any(sec[tg][1] != sz or sec[tg][2] != (nn if tg in (b"NODP", b"NODA") else nl) for tg, sz in need_sz.items()) or nn <= 0 or nl <= 0:
                raise RuntimeError("paths2 section sizes do not match the node / link counts")
            fh3.seek(sec[b"LNKS"][0])
            ends = struct.unpack("<%dH" % (2 * nl), fh3.read(4 * nl))
            if max(ends) >= nn:
                raise RuntimeError("paths2 link points past the last node")
        return size
    if kind == 8:                                         # gtavc.water.a
        with open(path, "rb") as fh4:
            fh4.seek(32)
            dd4 = fh4.read(16 * n)
            sec = {}
            for i in range(n):
                tg, off, sz, cnt = struct.unpack_from("<4s3i", dd4, 16 * i)
                sec[tg] = (off, sz, cnt)
            for tg in (b"NAME", b"GTWT", b"WTEX", b"WVIS", b"WPHY"):
                if tg not in sec:
                    raise RuntimeError("water section %s missing" % tg.decode())
            if sec[b"WVIS"][1] != 64 * 64 or sec[b"WPHY"][1] != 128 * 128:
                raise RuntimeError("water grid sections have the wrong size")
            fh4.seek(sec[b"GTWT"][0])
            try:
                hdr = json.loads(fh4.read(sec[b"GTWT"][1]).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise RuntimeError("water header is not JSON")
            if hdr.get("format") != "gtavc-water" or not isinstance(hdr.get("rects_vis"), list):
                raise RuntimeError("water header incomplete")
        return size
    loot_tags = tags.intersection((b"WEAP", b"PICK"))
    if loot_tags:
        if kind != 3 or len(loot_tags) != 1:
            raise RuntimeError("invalid loot pack kind/sections")
        tag = next(iter(loot_tags))
        off, sz, count = sections[tag]
        with open(path, "rb") as fh:
            fh.seek(off)
            try:
                payload = json.loads(fh.read(sz).decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as e:
                raise RuntimeError("invalid loot JSON: " + str(e))
        key = "weapons" if tag == b"WEAP" else "pickups"
        if (not isinstance(payload, dict) or payload.get("schema") != "gtavc-" + key or
                payload.get("version") != 1 or not isinstance(payload.get(key), list) or len(payload[key]) != count):
            raise RuntimeError("invalid loot schema/count")
        if tag == b"WEAP" and b"ATLS" not in tags:
            raise RuntimeError("weapon atlas missing")
    need = [b"NAME", b"MESH", b"VPOS", b"VUV0", b"VREC", b"VCOL", b"IDX "] + ([b"PHYS"] if kind == 1 else []) + ([b"PATH", b"TRAK"] if kind == 3 and not loot_tags else [])
    miss = [t.decode() for t in need if t not in tags]
    if miss:
        raise RuntimeError("GSN1 section(s) missing: " + ", ".join(miss))
    if kind == 1:
        with open(path, "rb") as car_file:
            blob = car_file.read()
        is_car2 = (pack_name_spec(path) or "").startswith("gtavc.car2.")
        if b"GTC2" in tags or is_car2:
            tools_path = runtime.tools_dir()
            if tools_path not in sys.path:
                sys.path.insert(0, tools_path)
            from gtavc_car import validate
            try:
                validate(blob)
            except ValueError as exc:
                raise RuntimeError("invalid car2 pack: %s" % exc) from exc
    if kind == 3:                                         # universal collision check: a tile with render geometry needs collision (the player must not fall through)
        with open(path, "rb") as fh:
            tab = {}
            fh.seek(32)
            dd = fh.read(16 * n)
            for i in range(n):
                tag, off, sz, cnt = struct.unpack_from("<4s3i", dd, 16 * i)
                tab[tag] = (off, sz, cnt)
            off, sz, cnt = tab[b"MESH"]
            fh.seek(off)
            raw = fh.read(sz)
        if b"GTNT" in tab:
            tool_dir = runtime.tools_dir()
            if tool_dir not in sys.path:
                sys.path.insert(0, tool_dir)
            from gta_rw.night import validate_schedule
            with open(path, "rb") as schedules_file:
                try:
                    schedules_file.seek(tab[b"GTNT"][0])
                    schedule = json.loads(schedules_file.read(tab[b"GTNT"][1]).decode("utf-8"))
                    records = {}
                    for tag in (b"MESH", b"XMS2"):
                        if tag not in tab:
                            continue
                        offset, length, count = tab[tag]
                        if count < 0 or length != count * 48:
                            raise ValueError("bad scheduled mesh section size")
                        schedules_file.seek(offset)
                        data = schedules_file.read(length)
                        records[tag.decode()] = [struct.unpack_from("<i", data, i*48+16)[0] for i in range(count)]
                    validate_schedule(schedule, records)
                except (ValueError, TypeError, KeyError) as exc:
                    raise RuntimeError("invalid timed mesh schedule: " + str(exc)) from exc
        citylod = False
        if b"GTAD" in tab:                                # the city LOD pack (gtavc.citylod.a) has no collision by design
            with open(path, "rb") as fh2:
                fh2.seek(tab[b"GTAD"][0])
                try:
                    citylod = bool(json.loads(fh2.read(tab[b"GTAD"][1]).decode("utf-8")).get("citylod"))
                except (ValueError, UnicodeDecodeError):
                    citylod = False
        tris = {}
        for i in range(cnt):
            rec = struct.unpack_from("<6i3f3i", raw, 48 * i)
            tris[rec[4]] = tris.get(rec[4], 0) + rec[3] // 3
        explicit_collision = False
        if b"CSTA" in tab:
            with open(path, "rb") as fh2:
                fh2.seek(tab[b"CSTA"][0])
                try:
                    coverage = json.loads(fh2.read(tab[b"CSTA"][1]).decode("utf-8"))
                    keys = ("col", "fallback", "noncolliding", "instances", "triangles")
                    if any(type(coverage.get(k, 0)) is not int or coverage.get(k, 0) < 0 for k in keys):
                        raise ValueError("invalid counts")
                    explicit_collision = (coverage.get("instances", 0) > 0 and
                        sum(coverage.get(k, 0) for k in keys[:3]) == coverage["instances"] and
                        coverage.get("triangles") == tris.get(5, 0) and
                        (coverage.get("col", 0) + coverage.get("fallback", 0) == 0 or tris.get(5, 0) > 0))
                except (ValueError, UnicodeDecodeError, TypeError, AttributeError):
                    explicit_collision = False
            if not explicit_collision:
                raise RuntimeError("invalid explicit COL coverage")
        if not citylod and not explicit_collision and tris.get(3, 0) and tris.get(5, 0) * 100 < tris[3] * COLL_MIN_PERCENT:
            raise RuntimeError("tile has %d render triangles but only %d collision triangles (< %d %%)" % (tris[3], tris.get(5, 0), COLL_MIN_PERCENT))
    return size


# ---------------------------------------------------------------------------------------------------------------- plug-in game protocol (plugins.py)
def add_args(ap):
    ap.add_argument("--gtavc-root", default=None, help="Grand Theft Auto: Vice City install folder (data/gta_vc.dat + models/gta3.img)")
    ap.add_argument("--gtavc-converter", help=argparse.SUPPRESS)           # tests: another pack converter than tools/gtavc_pack.py
    ap.add_argument("--no-gtavc-prebuild", action="store_true", help="do not pre-build the Vice City tiles + cars in the background")
    ap.add_argument("--no-gtavc", action="store_true", help="do not look for GTA Vice City")
    ap.add_argument("--gtavc-world", "--gtavc-world-id", dest="gtavc_world", default=None, help="wrld_ id(s) of the GTA VC VRChat world (comma list), allowed besides --world-allow")


def gui_args(settings):
    out = []
    root = (settings or {}).get(SETTING)
    if root:
        out += ["--gtavc-root", root]
    w = (settings or {}).get(WORLD_SETTING)
    if w:
        out += ["--gtavc-world-id", w]
    return out


def scan(args):
    """-> (ownership, index) for the companion scan; also adds the GTA world id(s) to --world-allow"""
    extra = _world_ids(getattr(args, "gtavc_world", None))
    wa = getattr(args, "world_allow", None)
    if extra and wa is not None:
        wa.update(extra)
    if getattr(args, "no_gtavc", False):
        return {}, {}
    own = ownership(getattr(args, "gtavc_root", None), getattr(args, "steam_root", None))
    return own, build_index(own)


def conv_rev_all():
    return conv_rev()


WORLD_CARS = ("infernus", "cheetah", "banshee", "comet", "stinger", "admiral")    # the world's cars, pre-built after the spawn ring
PREBUILD_CHUNK = 4            # packs per converter process and round (a live request waits at most one round)


def idle_priority_kwargs():
    """Popen kwargs for the BACKGROUND pre-build: IDLE priority class on Windows (below the normal low-priority converters), nice 19 elsewhere"""
    kw = dict(runtime.low_priority_kwargs())
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000040                  # IDLE_PRIORITY_CLASS
    else:
        def _nice19():
            try:
                os.nice(19)
            except OSError:
                pass
        kw["preexec_fn"] = _nice19
    return kw


def vrchat_running(state):
    try:
        return bool(state.vr_probe.running())
    except Exception:                                    # noqa: BLE001
        return False


MAX_WORKERS = 8                # memory bound: every converter process loads the scene index


def _sched_cap():
    try:
        import buildsched
        if buildsched.SCHED.enabled:
            return max(1, int(buildsched.SCHED.cap()))
    except Exception:                                    # noqa: BLE001
        pass
    return max(1, (os.cpu_count() or 4) - 2)


def converter_workers(state, live=False):
    """converter processes at once.
    live (a request of the world is waiting): while the world is loading (until its 'complete' line) or VRChat is closed -> cpu - 2 (<= MAX_WORKERS);
      once loaded with VRChat running -> 2 (CPU spikes while playing).
    background pre-build: VRChat closed -> the scheduler's limit - 2 (>= 1, IDLE priority); VRChat running -> 2 in the GTA world, else 1."""
    vr = vrchat_running(state)
    if live:
        try:
            loading = bool(state.loading())              # '[GSVR-LOAD] state=loading' / '[GSVR-GTA] loading' until 'complete' (universal convention, reset on rejoin)
        except Exception:                                # noqa: BLE001
            loading = True
        if vr and not loading:
            return 2
        return max(2, min(MAX_WORKERS, (os.cpu_count() or 4) - 2))
    if not vr:
        return max(1, min(MAX_WORKERS, _sched_cap() - 2))
    return 2 if in_gta_world(state) else 1


# ---- CPU of the companion process tree (logged every 30 s while VRChat runs)
def _tree_cpu_seconds():
    """(seconds of CPU used by this process + all its descendants so far, number of descendants); stdlib only (ctypes toolhelp on Windows, ps elsewhere)"""
    me = os.getpid()
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
        snap = k.CreateToolhelp32Snapshot(0x2, 0)
        kids = {}
        pe = PE(); pe.dwSize = ctypes.sizeof(PE)
        ok = k.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            kids.setdefault(pe.th32ParentProcessID, []).append(pe.th32ProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(pe))
        k.CloseHandle(snap)
        tree, todo = [], [me]
        while todo:
            p = todo.pop()
            tree.append(p)
            todo += kids.get(p, [])
        total = 0.0
        for p in tree:
            h = k.OpenProcess(0x1000, False, p)                  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                continue
            c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
            if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                total += ((kt.dwHighDateTime << 32 | kt.dwLowDateTime) + (ut.dwHighDateTime << 32 | ut.dwLowDateTime)) / 1e7
            k.CloseHandle(h)
        return total, len(tree) - 1
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,time="], capture_output=True, text=True).stdout
    rows = {}
    for ln in out.splitlines():
        f = ln.split()
        if len(f) == 3:
            t = f[2].replace("-", ":").split(":")
            try:
                sec = sum(float(x) * m for x, m in zip(reversed(t), (1, 60, 3600, 86400)))
            except ValueError:
                continue
            rows[int(f[0])] = (int(f[1]), sec)
    tree = {me}
    grew = True
    while grew:
        grew = False
        for p, (pp, _s) in rows.items():
            if pp in tree and p not in tree:
                tree.add(p); grew = True
    return sum(rows[p][1] for p in tree if p in rows), len(tree) - 1


def cpu_logger(state, stop, interval=30.0):
    """while VRChat runs: one log line every `interval` s with the CPU % (of the whole machine) used by the companion process tree"""
    ncpu = os.cpu_count() or 1
    last = None
    while not stop.wait(interval):
        if not vrchat_running(state):
            last = None
            continue
        try:
            sec, kids = _tree_cpu_seconds()
        except Exception:                                # noqa: BLE001
            continue
        now = time.monotonic()
        if last is not None:
            pct = 100.0 * (sec - last[1]) / max(0.001, now - last[0]) / ncpu
            print("%s gtavc cpu: companion tree %.1f %% of the machine (%d child process(es), %d workers allowed, GTA world %s)" % (
                time.strftime("%H:%M:%S"), pct, kids, converter_workers(state), "yes" if in_gta_world(state) else "no"), flush=True)
        last = (now, sec)


def in_gta_world(state):
    """True while the player's current (allowed) world is the GTA VC world"""
    try:
        return bool(state.world_ok and state.world and state.world in _world_ids(getattr(state.args, "gtavc_world", None)))
    except Exception:                                    # noqa: BLE001
        return False


def ensure(state):
    with state.lock:
        have = MOD in state.index
    slot = state.xg.setdefault(MOD, {})
    if have and "builder" not in slot:
        b = slot["builder"] = PackBuilder(converter=getattr(state.args, "gtavc_converter", None))
        b.workers_fn = lambda live=False: converter_workers(state, live)
        with state.lock:
            root = state.index[MOD]["game_root"]
        import threading
        threading.Thread(target=b.rescan, args=(state.args.cache_dir, root), daemon=True, name="gtavc-rescan").start()


def prebuild_order(city, cars=WORLD_CARS):
    """city index dict -> pack specs: the city index first, then the tiles from the spawn tile outward (distance of the tile centre), then the world cars"""
    tiles = city.get("tiles") or []
    sp = city.get("spawn") or {}
    sx, sz = float(sp.get("x", 0.0)), float(sp.get("z", 0.0))

    def dist(t):
        b = t["bounds"]
        return math.hypot((b[0] + b[2]) / 2 - sx, (b[1] + b[3]) / 2 - sz)
    ids = [t["id"] for t in sorted(tiles, key=dist)]
    out = ["gtavc.citylod.a"]                                                # first: the whole city's LOD groups in one pack (far view before any HD tile is there)
    for i in ids:
        out += ["gtavc.tile3." + i, "gtavc.tile2." + i]                    # v3 (chunked, sub-atlases) + v2 (HD + LOD group); v1 only on demand
    return out + ["gtavc.car." + c for c in cars]


class Prebuild:
    """background pre-build of the whole city (index + 226 tiles + the world cars) into the cache, spawn ring first, started with the companion;
    up to 3 converter processes while the GTA world is current, else 1; pauses while a live request is pending (the scheduler's rule)."""

    def __init__(self, state, stop):
        self.state, self.stop = state, stop
        self.done = self.total = 0
        self.failed = {}
        self.active = 0                                  # converter processes of the running pre-build window (status: the scheduler shows them as 'external')

    def pause(self):
        """why the pre-build waits: "live" = a request of the world is being built (the pre-build yields its processes at once), "user" = paused in the GUI.
        Nothing else: one low-priority worker is VRChat-friendly, so the city warms up before the player enters the GTA world."""
        st = self.state
        b = st.xg.get(MOD, {}).get("builder")
        if b is not None and b._live_n > 0:
            return "live"
        with st.lock:
            live = (st.models_job is not None or st.models_warm_job is not None or st.models.get("state") in ("building", "queued"))
        if live:
            return "live"
        try:
            if st.game_paused(MOD):
                return "user"
        except Exception:                                # noqa: BLE001
            pass
        return None

    def run(self):
        st = self.state
        log = lambda m: print(time.strftime("%H:%M:%S") + " " + m, flush=True)            # noqa: E731
        while not self.stop.is_set():
            with st.lock:
                ent = st.index.get(MOD)
            b = st.xg.get(MOD, {}).get("builder")
            if ent and b is not None:
                break
            self.stop.wait(3)
        else:
            return
        root, cache = ent["game_root"], st.args.cache_dir
        try:
            self.wait_idle()
            if self.stop.is_set():
                return
            b.build(cache, "gtavc.city.a", root, log=log)
            with builtins.open(b.cache_path(cache, "gtavc.city.a", root), "r", encoding="utf-8") as fh:
                city = json.load(fh)
            import loadpkg
            specs = loadpkg.start_first(prebuild_order(city), city)      # load package: the start set (index, city LOD, spawn ring, cars, data, HUD) before the rest of the city
        except Exception as e:                           # noqa: BLE001
            log("gtavc pre-build: no city index: %s" % e)
            return
        self.total = len(specs)
        log("gtavc pre-build: %d packs in the background (spawn tile ring first; IDLE priority, scheduler limit - 2 workers while VRChat is closed, else 1-2; yields to live requests)" % self.total)
        i = 0
        while i < len(specs) and not self.stop.is_set():
            why = self.pause()
            if why:
                self.stop.wait(1.0)
                continue
            n = max(1, b.workers_fn(live=False)) * PREBUILD_CHUNK
            window = specs[i:i + n]
            chunk = [sp for sp in window if sp not in self.failed and sp not in b.live_specs]
            self.active = min(len(chunk), max(1, b.workers_fn(live=False)))
            try:
                errs = b.build_many(cache, chunk, root, log=log, bg=True)
            except Exception as e:                       # noqa: BLE001
                errs = {sp: str(e)[:200] for sp in chunk}
            finally:
                self.active = 0
            retry = False
            for sp, e in errs.items():
                if e == "preempted":
                    retry = True
                elif e:
                    self.failed[sp] = e
                    log("gtavc pre-build: %s failed: %s" % (sp, e))
            if retry:                                    # a live request took over: the unfinished packs of this window come again after it
                continue
            i += n
            self.done = min(self.total, i)
        log("gtavc pre-build: done (%d failed)" % len(self.failed))

    def wait_idle(self):
        self.stop.wait(5.0)                              # let the first requests of the world go first


def start(state, stop):
    import threading
    if getattr(state.args, "no_gtavc_prebuild", False) or getattr(state.args, "no_prewarm", False) or getattr(state.args, "no_gtavc", False):
        return
    threading.Thread(target=cpu_logger, args=(state, stop), daemon=True, name="gtavc-cpu").start()
    pb = Prebuild(state, stop)
    state.xg.setdefault(MOD, {})["prebuild"] = pb
    threading.Thread(target=pb.run, daemon=True, name="gtavc-prebuild").start()


def models_conv(state):
    return state.xg.get(MOD, {}).get("builder")


def validate_folder(path):
    return (True, path) if is_install(path) else (False, "not a GTA Vice City folder (data/gta_vc.dat + models/gta3.img)")


_CACHED = {}


def cached_tiles(state, kind="tile"):
    """'a1,a2,...' tiles (kind tile = v1, tile2 = v2, tile3) in the cache: from the builder's in-memory set (updated when a build finishes, scanned once at start),
    the joined string memoised per set version - nothing touches the disk on the status path"""
    b = state.xg.get(MOD, {}).get("builder")
    if b is None:
        return ""
    memo = _CACHED.get(kind)
    if memo is None or memo[0] != b._done_ver or memo[2] is not b:
        ids = sorted(b.done.get(kind, ()), key=lambda x: int(x[1:]))
        memo = _CACHED[kind] = (b._done_ver, ",".join(ids), b)
    return memo[1]


def status(state, d):
    if MOD in state.index:
        d["gtavc_cached"] = cached_tiles(state)
        d["gtavc_cached2"] = cached_tiles(state, "tile2")
        d["gtavc_cached3"] = cached_tiles(state, "tile3")
    pb = state.xg.get(MOD, {}).get("prebuild")
    if pb is not None:
        d["gtavc_prebuild"] = {"total": pb.total, "done": pb.done, "failed": len(pb.failed), "workers": pb.active}
    try:                                                   # the scheduler's status shows the converters this own-process builder runs (it never takes a pool slot)
        import buildsched
        b = state.xg.get(MOD, {}).get("builder")
        live = int(getattr(b, "_live_n", 0) or 0) if b is not None else 0
        buildsched.SCHED.set_external(MOD, (pb.active if pb is not None else 0) + live,
                                      queued=max(0, pb.total - pb.done) if pb is not None else 0,
                                      done=pb.done if pb is not None else 0, total=pb.total if pb is not None else 0)
    except Exception:                                      # noqa: BLE001 - status only
        pass
    return None
