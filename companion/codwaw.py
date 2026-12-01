"""Call of Duty: World at War (BYOG) for the companion: install detection, the "codwaw" game entry, the weapon pack and the
map packs. Stdlib only. The converters are the vendored codwaw tools in tools/ (tools/sync_codwaw_converter.sh copies them
verbatim from the codwaw repo, GPL-3.0; tools/codwaw_SOURCE.txt = source commit + sha256 per file). The install finder below
is the codwaw repo's companion draft (companion/codwaw/install.py, same author, GPL-3.0), folded into one module.

Routes (the existing ones, nothing new for the world):
  [GSVR-REQ] models=codwaw req=<id>        -> GET /pack/models.bin = the weapon pack (GSM1 + CSK1 / WDF1 / WDJ1 / SAL1 / CHUD / CDUM / CUIM,
                                              tools/codwaw_pack.py: Thompson, Kar98k, M1 Garand + the MP soldier dummies)
  [GSVR-REQ] models=codwaw.<code>.<code>.. -> the same pack for ONE LOADOUT (weapon catalogue codes of tools/codwaw_pack.py CATALOG, e.g.
                                              models=codwaw.sprs.dp.colt.frag: scoped Springfield, DP-28 + its bipod twin, Colt, frag):
                                              a weapon costs ~13-20 MB, so the world asks for the weapons it wants instead of one pack
                                              with all 70 (VRChat 100 MB). Cached per loadout, the 6 newest loadout packs are kept.
  [GSVR-REQ] models=codwaw.snd_<nation>   -> the NATION pack (russian / german / marines / japanese: footsteps, leader dialog, battle
                                              chatter, music + CXAN body anims + CFX1 effects, PACK_REV 11, docs/nation_pack.md of the
                                              codwaw repo; tools/codwaw_pack.py --loadout snd_<nation> --fx-blood-images), asked for by the
                                              world's second model loader (GsvrCodAudio) while the weapon pack is not loading; ~60-67 MB,
                                              kept apart from the loadout packs (AUDIO_KEEP). Blood = the install's original blood images
                                              (NATION_ARGS); the player's in-world blood switch still turns it off. cod7: + the world models
                                              of the offhand gear (satchel, Bouncing Betty, molotov, tabun, flare, grenades; ~73 MB).
  [GSVR-REQ] models=codwaw.zm_<map>      -> the NAZI ZOMBIES pack of a zombie map (zm_asylum = Verrueckt, zm_sumpf = Shi No Numa: the zombies'
                                              body anims CZAN + meshes, zombie sounds, footsteps, CFX1 + the gear models; tools/codwaw_pack.py
                                              --loadout zm_<map>, codwaw docs/zombie_pack.md), asked for on the nation pack's loader while a
                                              zombie game runs; ~68 MB, kept apart from the loadout packs (ZOMBIE_KEEP), blood as NATION_ARGS
  [GSVR-REQ] map=codwaw/mp_dome req=<id>   -> GET /pack/current.bin = the map as GSV3 (tools/waw_mappack.py, GsvrPackLoader reads it)
status.json "ownership": {"codwaw": true} once an install with zone/<lang>/common_mp.ff + main/iw_00.iwd was found;
/index.json lists the maps of MAPS that the install has (mp_dome first; docs/codwaw_maps.md).

An install = main/iw_00.iwd + zone/<language>/common_mp.ff (any language folder: English, German, ...). Places tried, in order:
  1. explicit roots (--codwaw-root), source "manual"
  2. Steam: every library of every Steam install (libraryfolders.vdf), appmanifest_10090.acf (fully installed) ->
     steamapps/common/<installdir>; without a manifest the default folder "Call of Duty World at War", source "steam"
  3. the Windows registry keys of the retail / Activision installer, source "registry"
Nothing is copied: the converters read the files in place, the packs go to the companion cache.
"""
import hashlib, os, re, shlex, subprocess, sys, time

import builder, buildprog, runtime

MOD = "codwaw"
NAME = "Call of Duty: World at War"
APPID = 10090
STEAM_DIR = "Call of Duty World at War"
# maps the world can load (GSV3 <= 100 MB each with the converter's static model instancing + atlas fit; sizes and the
# ones that do not fit: docs/codwaw_maps.md). Same order as the TDM board (GsvrSceneBuilder.CodMaps); mp_dome first.
MAPS = ("mp_dome", "mp_makin", "mp_courtyard", "mp_asylum", "mp_castle", "mp_roundhouse", "mp_downfall", "mp_seelow",
        "mp_airfield", "mp_hangar", "mp_suburban", "mp_subway", "mp_outskirts", "mp_kneedeep", "mp_nachtfeuer", "mp_kwai",
        "mp_stalingrad", "mp_docks", "mp_drum", "mp_bgate", "mp_vodka", "mp_shrine", "mp_makin_day")
# Nazi Zombies (docs/codwaw_zombies.md): the SP zombie maps, same map route (map=codwaw/<name>); converter 5 adds the zombie sections
# (codwaw-zmaps: + Nacht der Untoten = nazi_zombie_prototype; served only when the install has its zone - the German retail install has not)
ZOMBIE_MAPS = ("nazi_zombie_asylum", "nazi_zombie_sumpf", "nazi_zombie_prototype")
TITLES = {"nazi_zombie_asylum": "Verr\u00fcckt", "nazi_zombie_sumpf": "Shi No Numa", "nazi_zombie_prototype": "Nacht der Untoten"}
STATE_UNINSTALLED, STATE_FULLY_INSTALLED = 1, 4
RETAIL_REG = (("HKLM", r"SOFTWARE\WOW6432Node\Activision\Call of Duty WAW", "InstallPath"),
              ("HKLM", r"SOFTWARE\Activision\Call of Duty WAW", "InstallPath"),
              ("HKLM", r"SOFTWARE\WOW6432Node\Activision\Call of Duty World at War", "InstallPath"),
              ("HKLM", r"SOFTWARE\WOW6432Node\Activision\Call of Duty WAW", "InstallDir"))
STEAM_REG = (("HKCU", r"Software\Valve\Steam", "SteamPath"),
             ("HKLM", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
             ("HKLM", r"SOFTWARE\Valve\Steam", "InstallPath"))
LANG_ORDER = ("english", "german", "french", "italian", "spanish", "russian", "polish", "japanese")
WEAPON_CONVERTER = "codwaw_pack.py"
MAP_CONVERTER = "waw_mappack.py"
SOURCE_FILE = "codwaw_SOURCE.txt"
LOADOUT_CODE = re.compile(r"^[a-z0-9_]{1,16}$")   # cod11: 16 (zmw_prototype = 13: the zombie weapons pack code zmw_<map>)
LOADOUT_MAX_CODES = 6           # codes in one request (primary, secondary, grenades; bipod twins are added by the converter)
LOADOUT_KEEP = 6                # loadout packs kept in the cache (~70 MB each)
AUDIO_KEEP = 4                  # nation packs (loadout code snd_<nation>, one per nation) kept besides them
ZOMBIE_KEEP = 2                 # zombie packs (loadout code zm_<map>) kept apart from both; cod11: the zombie WEAPONS packs (zmw_<map>) are a group of their own, also ZOMBIE_KEEP
AUDIO_LOADOUT = re.compile(r"^(snd|zm)_[a-z]+$")      # nation + zombie packs (both carry CFX1, the zombie pack replaces the nation pack in a zombie game)
NATION_ARGS = "--fx-blood-images"   # owner decision cod6: nation packs carry the original blood images of the install's iwds (cod7: zombie packs too)


def split_mod(mod):
    """'codwaw.sprs.dp' -> ('codwaw', 'sprs.dp'); 'codwaw' -> ('codwaw', ''). The base is lower-cased; the loadout part is NOT validated."""
    base, _, spec = (mod or "").lower().partition(".")
    return base, spec


def loadout_codes(spec):
    """'sprs.dp.colt' -> ['sprs', 'dp', 'colt'] (validated: 1..6 codes of [a-z0-9_], no duplicates); '' -> [] (the starter pack)."""
    if not spec:
        return []
    codes = spec.split(".")
    if len(codes) > LOADOUT_MAX_CODES or any(not LOADOUT_CODE.match(c) for c in codes) or len(set(codes)) != len(codes):
        raise RuntimeError("bad loadout")
    return codes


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
STEAM_ROOTS = None            # tests: a list of Steam roots instead of the detected ones


# ---- minimal KeyValues (VDF / ACF) parser: quoted / bare tokens, nested blocks, // comments; keys lower-cased
def _tokens(text):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif c in "{}":
            yield c
            i += 1
        elif c == '"':
            j, out = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    out.append({"n": "\n", "t": "\t"}.get(text[j + 1], text[j + 1]))
                    j += 2
                else:
                    out.append(text[j])
                    j += 1
            yield ("s", "".join(out))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '{}"':
                j += 1
            yield ("s", text[i:j])
            i = j


def parse_vdf(text):
    stack, cur, key = [], {}, None
    for t in _tokens(text):
        if t == "{":
            if key is None:
                raise ValueError("block without key")
            new = {}
            cur[key] = new
            stack.append(cur)
            cur, key = new, None
        elif t == "}":
            if not stack:
                raise ValueError("unbalanced }")
            cur, key = stack.pop(), None
        elif key is None:
            key = t[1].lower()
        else:
            cur[key] = t[1]
            key = None
    return cur


def load_vdf(path):
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse_vdf(fh.read())


# ---- installs
def languages(root):
    """zone/<lang> folders that hold common_mp.ff, sorted by LANG_ORDER then name."""
    zd = os.path.join(root, "zone")
    try:
        names = [d for d in os.listdir(zd) if os.path.isfile(os.path.join(zd, d, "common_mp.ff"))]
    except OSError:
        return []
    return sorted(names, key=lambda d: (LANG_ORDER.index(d.lower()) if d.lower() in LANG_ORDER else 99, d.lower()))


def is_install(root):
    return bool(root) and os.path.isfile(os.path.join(root, "main", "iw_00.iwd")) and bool(languages(root))


def steam_roots():
    if STEAM_ROOTS is not None:
        return list(STEAM_ROOTS)
    out = []
    for hive, key, val in STEAM_REG:
        v = reg_read(hive, key, val)
        if v:
            out.append(os.path.normpath(v.strip().strip('"')))
    if sys.platform == "win32":
        out.append(os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam"))
    elif sys.platform == "darwin":
        out.append(os.path.expanduser("~/Library/Application Support/Steam"))
    else:
        out += [os.path.expanduser(p) for p in ("~/.steam/steam", "~/.local/share/Steam")]
    seen, res = set(), []
    for p in out:
        k = os.path.normcase(p)
        if k not in seen and os.path.isdir(os.path.join(p, "steamapps")):
            seen.add(k)
            res.append(p)
    return res


def library_folders(steam_root):
    libs = [os.path.normpath(steam_root)]
    p = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    if os.path.isfile(p):
        try:
            lf = load_vdf(p).get("libraryfolders") or {}
        except (OSError, ValueError):
            lf = {}
        for k, v in lf.items():
            if k.isdigit():
                path = v.get("path") if isinstance(v, dict) else v
                if path and os.path.normpath(path) not in libs:
                    libs.append(os.path.normpath(path))
    return [d for d in libs if os.path.isdir(os.path.join(d, "steamapps"))]


def common_candidates(common):
    """folders of steamapps/common whose name looks like Call of Duty: World at War (any case, '-' / ':' / spaces / underscores)."""
    try:
        names = sorted(os.listdir(common))
    except OSError:
        return []
    out = []
    for n in names:
        k = re.sub(r"[^a-z0-9]+", " ", n.lower()).strip()
        if k in ("cod waw", "cod world at war", "call of duty waw") or ("call of duty" in k and "world at war" in k):
            out.append(os.path.join(common, n))
    return out


def find_installs(manual=()):
    """-> [{root, source, languages}] every distinct install, manual roots first."""
    found, seen = [], set()

    def add(root, source):
        if not root:
            return
        root = os.path.normpath(root)
        k = os.path.normcase(os.path.realpath(root))
        if k in seen or not is_install(root):
            return
        seen.add(k)
        found.append({"root": root, "source": source, "languages": languages(root)})

    for r in manual or ():
        add(r, "manual")
    for sr in steam_roots():
        for lib in library_folders(sr):
            mf = os.path.join(lib, "steamapps", f"appmanifest_{APPID}.acf")
            if os.path.isfile(mf):
                try:
                    st = load_vdf(mf).get("appstate", {})
                    flags = int(st.get("stateflags", "0") or 0)
                except (OSError, ValueError):
                    st, flags = {}, 0
                if flags & STATE_FULLY_INSTALLED and not flags & STATE_UNINSTALLED:
                    add(os.path.join(lib, "steamapps", "common", st.get("installdir") or STEAM_DIR), "steam")
            # no appmanifest (copied / moved install, manifest of another account): the folder itself counts, at startup too. The exact
            # folder name first, then any folder of common/ that looks like it ("Call of Duty - World at War", "CoD WaW", ...).
            add(os.path.join(lib, "steamapps", "common", STEAM_DIR), "steam")
            for d in common_candidates(os.path.join(lib, "steamapps", "common")):
                add(d, "steam")
    for hive, key, val in RETAIL_REG:
        add(reg_read(hive, key, val), "registry")
    return found


def pick_language(langs, want="auto"):
    if want and want != "auto":
        for d in langs:
            if d.lower() == want.lower():
                return d
        raise RuntimeError(f"language '{want}' not installed (have: {', '.join(langs)})")
    if not langs:
        raise RuntimeError("no zone/<language>/common_mp.ff in this install")
    return langs[0]


def ownership(manual=None, lang="auto"):
    """-> {"codwaw": {...}} in the shape of steam.ownership_* entries (+ "installs", "lang")."""
    ent = {"appid": APPID, "name": NAME, "allowed": False, "source": "manual-override" if manual else "install",
           "game_root": None, "reason": "no Call of Duty: World at War install found (Steam app 10090 or --codwaw-root)",
           "installs": [], "lang": None}
    try:
        found = find_installs(manual or ())
    except Exception as e:                       # noqa: BLE001 - a broken Steam library must not stop the other games
        found = []
        ent["reason"] = f"install search failed: {str(e)[:120]}"
    for f in found:
        try:
            lang = pick_language(f["languages"], lang)
        except RuntimeError as e:
            ent["reason"] = str(e)
            continue
        ent.update(allowed=True, game_root=f["root"], lang=lang, installs=found,
                   source="manual-override" if f["source"] == "manual" else f["source"],
                   reason=f"{f['source']} install, zone/{lang} ({', '.join(f['languages'])})")
        break
    return {MOD: ent}


def build_index(own):
    """-> {"codwaw": {appid, name, game_root, lang, maps: {name: {path, size, dir}}}} for an allowed install. dir = "main" (the
    iwd folder the map converter reads besides the map's fastfile). Paths come from the install only, never from requests."""
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    zd = os.path.join(e["game_root"], "zone", e["lang"])
    maps = {}
    for name in MAPS + ZOMBIE_MAPS:
        p = os.path.join(zd, name + ".ff")
        if os.path.isfile(p):
            maps[name] = {"path": p, "size": os.path.getsize(p), "dir": "main", "title": map_title(name)}
    return {MOD: {"appid": APPID, "name": NAME, "game_root": e["game_root"], "lang": e["lang"], "maps": maps}}


def map_title(name):
    """"mp_makin_day" -> "Makin Day" (index / GUI title); the zombie maps by their game names."""
    if name in TITLES:
        return TITLES[name]
    t = name[3:] if name.startswith("mp_") else name
    return " ".join(w[:1].upper() + w[1:] for w in t.split("_")) or name


def source_version(tools=None):
    """sha1 over tools/codwaw_SOURCE.txt (codwaw commit + per-file sha256 of the vendored converter) -> 'c-<12 hex>'; the cache
    version of both codwaw packs, so only a converter sync rebuilds them (not an unrelated tools/ change).
    The frozen build did not bundle codwaw_SOURCE.txt (0.9.67-beta.5: the key was the constant 'c-unknown', every converter update
    was a cache hit on the packs of the older converter: no CGRP grip frames); without the file the converter files themselves are
    hashed (codwaw_pack.py, waw_*.py, t4_schema.py), so a changed converter always changes the key."""
    tools = tools or runtime.tools_dir()
    try:
        with open(os.path.join(tools, SOURCE_FILE), "rb") as fh:
            return "c-" + hashlib.sha1(fh.read()).hexdigest()[:12]
    except OSError:
        pass
    try:
        names = sorted(f for f in os.listdir(tools) if f == WEAPON_CONVERTER or f == "t4_schema.py" or (f.startswith("waw_") and f.endswith(".py")))
        if WEAPON_CONVERTER not in names:
            return "c-unknown"
        h = hashlib.sha1()
        for f in names:
            with open(os.path.join(tools, f), "rb") as fh:
                h.update(f.encode() + b"\0" + hashlib.sha256(fh.read()).digest())
        return "c-" + h.hexdigest()[:12]
    except OSError:
        return "c-unknown"


def conv_rev(tools=None):
    """comp-conv: the converter's pack revision (tools/codwaw_pack.py PACK_REV, 19 in 0.9.67-beta.6) = what a world can require with
    "[GSVR-REQ] ... minrev=<n>": 0 = unknown. Read from the bundled converter source (frozen: tools/ is a real folder in _internal/)."""
    try:
        with open(os.path.join(tools or runtime.tools_dir(), WEAPON_CONVERTER), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r"PACK_REV\s*=\s*(\d+)", line)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return 0


class MapConverter(builder.Converter):
    """tools/waw_mappack.py <map.ff> <out> --iwd <install>/main through builder.Converter (cache, progress tracker, validate_pack
    GSV3 check). mod_dir = <install>/main (index "dir")."""

    def __init__(self, converter=None, timeout=900, frozen=None, python=None):
        conv = converter or os.path.join(runtime.tools_dir(), MAP_CONVERTER)
        frozen = runtime.FROZEN if frozen is None else frozen
        super().__init__(conv, runtime.script_prefix(frozen) + " {bsp} {out} --iwd {mod_dir}", python=python,
                         timeout=timeout, frozen=frozen)

    def _version(self):
        return "v-" + hashlib.sha1((source_version() + "|" + self.template).encode()).hexdigest()[:12]


def weapon_input_files(root, lang):
    """Files the weapon converter reads (cache key): zone/<lang>/common_mp.ff + localized_mp_*.ff + the localized UI texts of the host panel
    (localized_code_post_gfx_mp.ff, localized_common_mp.ff: CUIM; code_post_gfx_mp.ff: the string tables + icon materials of the team /
    class menus, CUIM PACK_REV 9) + the tank maps (CVEH: mp_roundhouse, mp_downfall, mp_seelow, mp_outskirts),
    main/*.iwd -> [(rel, size, mtime)]."""
    out = []
    zd = os.path.join(root, "zone", lang)
    tank_maps = ("mp_roundhouse.ff", "mp_downfall.ff", "mp_seelow.ff", "mp_outskirts.ff")
    ui = ("common_mp.ff", "localized_code_post_gfx_mp.ff", "localized_common_mp.ff", "code_post_gfx_mp.ff")
    ui += tuple(z + ".ff" for z in ZOMBIE_MAPS)          # the zombie packs (zm_<map>) read the zombie map zones
    for d, test in ((zd, lambda n: n in ui or n in tank_maps or (n.startswith("localized_mp_") and n.endswith(".ff"))),
                    (os.path.join(root, "main"), lambda n: n.endswith(".iwd"))):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for fn in names:
            if not test(fn.lower()):
                continue
            pth = os.path.join(d, fn)
            try:
                st = os.stat(pth)
            except OSError:
                continue
            out.append((os.path.relpath(pth, root).replace("\\", "/"), st.st_size, st.st_mtime_ns))
    return out


REQUIRED_CHUNKS = (b"CSK1", b"WDF1", b"SAL1")


def validate_weapons(path):
    """GSM1 arithmetic (models.validate_models) + the GSX1 block with the CoD chunks -> size."""
    import models, struct
    size = models.validate_models(path)
    with open(path, "rb") as fh:
        head = fh.read(80)
        hdr, ver, w, m, s, e, u, i, p, n, aw, ah, mips, nb, _f = struct.unpack_from("<15i", head, 4)
        atlas = sum((aw >> l) * (ah >> l) * 4 for l in range(mips))
        pre = hdr + 4 * (w * 32 + m * 8 + s * 6 + e * 4 + i + u * 2 + p * 6 + n) + atlas
        if nb < 8:
            raise RuntimeError("GSX1 block missing (not a CoD pack)")
        fh.seek(pre + nb - 8)
        tail = fh.read(8)
        blk = struct.unpack_from("<i", tail, 0)[0]
        if tail[4:] != b"GSX1" or not 8 <= blk <= nb or blk % 4:
            raise RuntimeError("GSX1 block missing (not a CoD pack)")
        fh.seek(pre + nb - blk)
        body = fh.read(blk - 8)
    tags, o = set(), 0
    while o + 8 <= len(body):
        sz = struct.unpack_from("<i", body, o + 4)[0]
        if sz < 0 or sz % 4 or o + 8 + sz > len(body):
            raise RuntimeError("GSX1 chunk size invalid")
        tags.add(body[o:o + 4])
        o += 8 + sz
    miss = [t.decode() for t in REQUIRED_CHUNKS if t not in tags]
    if miss:
        raise RuntimeError(f"CoD chunk(s) missing: {', '.join(miss)}")
    return size


def pack_spec(fn):
    """cache file name -> its loadout spec: codwaw-weapons-<lang>-<inputs>-l-<spec>-v-<12 hex>.gsm -> '<spec>' ('' = the starter pack)"""
    if "-l-" not in fn:
        return ""
    return re.sub(r"-v-[0-9a-f]{12}\.gsm$", "", fn.split("-l-", 1)[1])


class WeaponBuilder:
    """tools/codwaw_pack.py build --game-root <install> --lang <lang> <out> as a subprocess, cached per install language + input
    state + converter source. Same build() signature as models.ModelBuilder, so models.run_job / prewarm drive it."""

    def __init__(self, converter=None, timeout=900, frozen=None, python=None, lang="auto"):
        self.converter = os.path.abspath(converter or os.path.join(runtime.tools_dir(), WEAPON_CONVERTER))
        self.python = python or sys.executable
        self.frozen = runtime.FROZEN if frozen is None else frozen
        self.timeout = timeout
        self.lang = lang
        self.pinned = frozenset()   # cod8: loadout specs the background pre-build keeps (codprebuild.pinned_specs): never pruned
        self.template = runtime.script_prefix(self.frozen) + " build --game-root {game_root} --lang {lang} {out}"
        self.version = "v-" + hashlib.sha1((source_version() + "|" + self.template + "|" + NATION_ARGS).encode()).hexdigest()[:12]

    def mod_version(self, mod):
        return self.version

    def argv(self, **kw):
        loadout = kw.pop("loadout", "")
        extra = (" " + NATION_ARGS) if AUDIO_LOADOUT.match(loadout) and NATION_ARGS else ""
        tmpl = self.template.replace("{out}", "--loadout {loadout}" + extra + " {out}") if loadout else self.template
        out = [tok.format(python=self.python, converter=self.converter, loadout=loadout, **kw) for tok in shlex.split(tmpl, posix=True)]
        if out and out[0] == self.python and "-X" not in out[1:3] and not self.frozen:
            out[1:1] = ["-X", "utf8"]
        return out

    def prune_loadouts(self, cache_dir, keep_path, log=print):
        """Old loadout packs (codwaw-weapons-<lang>-<inputs>-l-<spec>-<version>.gsm) beyond the LOADOUT_KEEP newest are deleted; the nation
        packs (spec snd_<nation>) are counted apart (AUDIO_KEEP), so changing loadouts never drops the nation's sounds. cod8: packs whose
        spec is in self.pinned (the background pre-build's default class / nation / zombie packs) are never dropped and not counted."""
        try:
            packs = sorted((os.path.getmtime(os.path.join(cache_dir, f)), f) for f in os.listdir(cache_dir)
                           if f.startswith("codwaw-weapons-") and "-l-" in f and f.endswith(".gsm"))
        except OSError:
            return
        packs = [p for p in packs if pack_spec(p[1]) not in self.pinned]      # cod8: the pre-built packs are kept (codprebuild)
        audio = [p for p in packs if "-l-snd_" in p[1]]
        zombies = [p for p in packs if "-l-zm_" in p[1]]                           # cod7: Nazi Zombies packs apart too
        zweapons = [p for p in packs if "-l-zmw_" in p[1]]                         # cod11: zombie weapons packs zmw_<map> (codwaw-zwd) apart too
        weapons = [p for p in packs if "-l-snd_" not in p[1] and "-l-zm_" not in p[1] and "-l-zmw_" not in p[1]]
        for _m, f in weapons[:-LOADOUT_KEEP] + audio[:-AUDIO_KEEP] + zombies[:-ZOMBIE_KEEP] + zweapons[:-ZOMBIE_KEEP]:
            if os.path.join(cache_dir, f) != keep_path:
                try:
                    os.remove(os.path.join(cache_dir, f))
                    log(f"codwaw: dropped old loadout pack {f}")
                except OSError:
                    pass

    def build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        os.makedirs(cache_dir, exist_ok=True)
        codes = loadout_codes(split_mod(mod)[1])
        loadout = ".".join(codes)
        lang = pick_language(languages(game_root), self.lang)
        files = weapon_input_files(game_root, lang)
        if not any(r.lower().endswith("/common_mp.ff") for r, _s, _m in files):
            raise RuntimeError(f"zone/{lang}/common_mp.ff not found")
        h = hashlib.sha1()
        for rel, size, mtime in files:
            h.update(f"{rel}\0{size}\0{mtime}\n".encode())
        key = f"codwaw-weapons-{lang.lower()}-{h.hexdigest()[:16]}-" + (f"l-{loadout}-" if loadout else "") + self.version
        final = os.path.join(cache_dir, key + ".gsm")
        if os.path.isfile(final):
            try:
                size = validate_weapons(final)
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log(f"codwaw: cached weapon pack rejected ({e}), rebuilding")
                os.remove(final)
        tmp = os.path.join(cache_dir, key + ".tmp")
        argv = self.argv(game_root=game_root, lang=lang, out=tmp, loadout=loadout)
        log("codwaw weapons build: " + " ".join(shlex.quote(a) for a in argv))
        try:
            with buildprog.TRACKER.job("models", MOD, "weapons" + (" " + loadout if loadout else "")) as job:
                r = buildprog.run(argv, self.timeout, on_line=job.feed, **runtime.low_priority_kwargs(),
                                  cwd=cache_dir, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"codwaw converter timeout after {self.timeout}s")
        except OSError as e:
            raise RuntimeError(f"codwaw converter failed to start: {e}")
        for line in [x for x in (r.stdout + r.stderr).strip().splitlines() if not x.startswith("@")][-4:]:
            log("  codwaw_pack: " + line)
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
            raise RuntimeError(f"codwaw converter exit {r.returncode}: {tail[0][:200]}")
        if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            raise RuntimeError("codwaw converter produced no output")
        try:
            size = validate_weapons(tmp)
        except RuntimeError as e:
            os.remove(tmp)
            raise RuntimeError(f"codwaw weapon pack rejected: {e}")
        os.replace(tmp, final)
        if loadout:
            self.prune_loadouts(cache_dir, final, log)
        return dict(path=final, size=size, key=key, cached=False, seconds=round(time.monotonic() - t0, 3))


def game_entry(own):
    """GAME-FOLDERS row (games.py) for the GUI table: found / root / source."""
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [],
         "setting": "codwaw_root", "hint": ""}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "steam": "steam-manifest", "registry": "registry"}.get(e.get("source"), "install-folder")
        g["mods"] = [e.get("lang") or ""]
    else:
        g["hint"] = "Call of Duty: World at War (Steam) not found: install it or start the companion with --codwaw-root <folder>"
    return g
